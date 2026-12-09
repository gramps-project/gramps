#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"Import from GEDCOM"

# ------------------------------------------------------------------------
#
# Standard Python modules
#
# ------------------------------------------------------------------------
import math
import io
import time
from collections.abc import Callable
from typing import BinaryIO

# ------------------------------------------------------------------------
#
# Set up logging
#
# ------------------------------------------------------------------------
import logging

LOG = logging.getLogger(".GedcomImport")

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.errors import DbError, GedcomError
from gramps.plugins.lib.libmixin import DbMixin
from gramps.plugins.lib import libgedcom
from gramps.gen.utils.libformatting import ImportInfo
from gramps.gen.plug._importanalysis import (
    ImportAnalysis,
    ImportAnalysisCategory,
    ImportAnalysisLimits,
    ImportAnalysisStatus,
)

# The following code is necessary to ensure that when Help->Plugin
# Manager->Reload is executed, not only is the top-level exportgedcom file
# reloaded, but also the dependent libgedcom. This ensures that testing can have
# a quick turnround, without having to restart Gramps.
module = __import__(
    "gramps.plugins.lib.libgedcom", fromlist=["gramps.plugins.lib"]
)  # why o why ?? as above!
import importlib

importlib.reload(module)

from gramps.gen.config import config


def analyse_import(
    source: BinaryIO,
    *,
    limits: ImportAnalysisLimits,
    cancelled: Callable[[], bool],
) -> ImportAnalysis:
    """Count supported top-level GEDCOM records in a bounded read-only scan."""
    labels = {
        "INDI": "People",
        "FAM": "Families",
        "SOUR": "Sources",
        "REPO": "Repositories",
        "SUBM": "Submitters",
        "SUBN": "Submissions",
        "OBJE": "Media records",
        "NOTE": "Notes",
        "EVEN": "Events",
    }
    counts = dict.fromkeys(labels.values(), 0)
    version: str | None = None
    errors: list[str] = []
    unknown_root_tags: set[str] = set()
    seen_xrefs: set[str] = set()
    repeated_xrefs: set[str] = set()
    records_complete = False

    def result() -> ImportAnalysis:
        """Return counts only when the bounded scan completed successfully."""
        if records_complete:
            status = ImportAnalysisStatus.COMPLETE
            summary = "; ".join(f"{name}: {count}" for name, count in counts.items())
            reason = ""
        else:
            status = ImportAnalysisStatus.INCOMPLETE
            summary = _("GEDCOM record counts are incomplete.")
            reason = errors[-1] if errors else _("The GEDCOM scan did not complete.")
        if unknown_root_tags:
            unsupported = ImportAnalysisCategory(
                ImportAnalysisStatus.INCOMPLETE,
                _("Unrecognized top-level GEDCOM records were found."),
                scope=_(
                    "Top-level record names only; nested extension content was not checked."
                ),
                findings=tuple(sorted(unknown_root_tags)[: limits.max_findings]),
            )
        else:
            unsupported = ImportAnalysisCategory(
                ImportAnalysisStatus.NOT_ASSESSED,
                _("Unsupported GEDCOM content was not fully assessed."),
            )
        if records_complete:
            duplicate_status = ImportAnalysisStatus.COMPLETE
            if repeated_xrefs:
                duplicate_summary = _(
                    "%d repeated record identifier(s) were found in this file."
                ) % len(repeated_xrefs)
            else:
                duplicate_summary = _(
                    "No repeated record identifiers were found in this file."
                )
        else:
            duplicate_status = ImportAnalysisStatus.INCOMPLETE
            duplicate_summary = _(
                "The scan did not complete, so repeated record identifiers could not be fully assessed."
            )
        return ImportAnalysis(
            version,
            {
                "records": ImportAnalysisCategory(
                    status,
                    summary,
                    scope=_(
                        "Recognized genealogical record types; HEAD and TRLR are excluded."
                    ),
                    reason=reason,
                ),
                "unsupported_content": unsupported,
                "duplicate_candidates": ImportAnalysisCategory(
                    duplicate_status,
                    duplicate_summary,
                    scope=_(
                        "Repeated top-level GEDCOM cross-reference IDs within this file only; the destination tree and genealogical fields were not compared."
                    ),
                    reason=(errors[-1] if not records_complete and errors else ""),
                    findings=tuple(sorted(repeated_xrefs)[: limits.max_findings]),
                ),
                "media_availability": ImportAnalysisCategory(
                    ImportAnalysisStatus.NOT_ASSESSED,
                    _("Referenced media availability was not assessed."),
                ),
                "privacy": ImportAnalysisCategory(
                    ImportAnalysisStatus.NOT_ASSESSED,
                    _("Privacy and living-person implications were not assessed."),
                ),
            },
        )

    try:
        if (
            min(
                limits.source_bytes,
                limits.chunk_bytes,
                limits.max_records,
                limits.max_elements,
                limits.max_findings,
                limits.max_finding_length,
            )
            <= 0
            or not math.isfinite(limits.deadline_seconds)
            or limits.deadline_seconds <= 0
        ):
            errors.append(_("The analyzer received invalid work limits."))
            return result()
        start = source.tell()
        source.seek(0, 2)
        size = source.tell()
        source.seek(start)
        if start != 0:
            errors.append(_("Analysis requires a stream positioned at its start."))
            return result()
        if size > limits.source_bytes:
            errors.append(_("The GEDCOM file exceeds the analysis size limit."))
            return result()
        signature = source.read(3)
        source.seek(0)
        if signature[:2] in (b"\xff\xfe", b"\xfe\xff"):
            encoding = "utf-16"
        elif signature == b"\xef\xbb\xbf":
            encoding = "utf-8-sig"
        else:
            encoding = "utf-8"
        reader = io.TextIOWrapper(
            source, encoding=encoding, errors="replace", newline=None
        )
        deadline = time.monotonic() + limits.deadline_seconds
        element_count = 0
        record_count = 0
        found_header = False
        found_trailer = False
        parent_tag = ""
        parent_level = -1
        previous_level = -1
        for line in reader:
            if cancelled():
                errors.append(_("Analysis was cancelled."))
                break
            if time.monotonic() >= deadline:
                errors.append(_("The GEDCOM analysis time limit was reached."))
                break
            if len(line.encode(encoding, errors="replace")) > limits.chunk_bytes:
                errors.append(_("A GEDCOM line exceeds the analysis line limit."))
                break
            parts = line.strip().split(None, 2)
            if not parts:
                continue
            element_count += 1
            if element_count > limits.max_elements:
                errors.append(_("The GEDCOM line limit was reached."))
                break
            if len(parts) < 2 or not parts[0].isdigit():
                errors.append(_("A GEDCOM line has an invalid level or tag."))
                break
            level = int(parts[0])
            if level > limits.max_depth:
                errors.append(_("The GEDCOM nesting limit was reached."))
                break
            if level > previous_level + 1:
                errors.append(_("A GEDCOM line skips a nesting level."))
                break
            if level == 0:
                if found_trailer:
                    errors.append(_("Content follows the GEDCOM trailer."))
                    break
                if len(parts) == 3 and parts[1].startswith("@"):
                    if len(parts[1]) <= 2 or not parts[1].endswith("@"):
                        errors.append(
                            _("A GEDCOM record has an invalid cross-reference.")
                        )
                        break
                    tag = parts[2].split(None, 1)[0]
                    if tag not in ("HEAD", "TRLR"):
                        xref = parts[1]
                        if xref in seen_xrefs:
                            repeated_xrefs.add(xref)
                        else:
                            seen_xrefs.add(xref)
                else:
                    tag = parts[1]
                    if tag not in ("HEAD", "TRLR"):
                        errors.append(_("A GEDCOM data record has no cross-reference."))
                        break
                if tag == "HEAD":
                    if found_header or element_count != 1:
                        errors.append(_("The GEDCOM header is missing or repeated."))
                        break
                    found_header = True
                elif not found_header:
                    errors.append(_("The GEDCOM header is missing."))
                    break
                elif tag == "TRLR":
                    found_trailer = True
                elif tag in labels:
                    counts[labels[tag]] += 1
                    record_count += 1
                    if record_count > limits.max_records:
                        errors.append(_("The GEDCOM record limit was reached."))
                        break
                if tag not in labels and tag not in ("HEAD", "TRLR"):
                    if len(unknown_root_tags) < limits.max_findings:
                        unknown_root_tags.add(tag[: limits.max_finding_length])
            elif (
                len(parts) == 3
                and level == 2
                and parent_level == 1
                and parent_tag == "GEDC"
                and parts[1] == "VERS"
            ):
                version = parts[2][: limits.max_finding_length]
            parent_level, parent_tag = level, parts[1] if len(parts) > 1 else ""
            previous_level = level
        else:
            if found_header and found_trailer and not errors:
                records_complete = True
            elif not found_header or not found_trailer:
                errors.append(_("The GEDCOM header or trailer is missing."))
        reader.detach()
    except (OSError, UnicodeError, ValueError, TypeError) as error:
        errors.append(_("The GEDCOM file could not be fully scanned: %s") % str(error))
    return result()


# -------------------------------------------------------------------------
#
# importData
#
# -------------------------------------------------------------------------
def importData(database, filename, user):
    """
    Try to handle ANSEL encoded files that are not really ANSEL encoded
    """

    if DbMixin not in database.__class__.__bases__:
        database.__class__.__bases__ = (DbMixin,) + database.__class__.__bases__
    try:
        # Opening in utf-8 with universal newline to allow cr, lf, and crlf
        # If the file is really UTF16 or a varient, the next block code will not
        # find anything even if it is there, but this is ok since it won't be
        # ANSEL, or is inconsistent...
        with open(
            filename, "r", encoding="utf-8", errors="replace", newline=None
        ) as ifile:
            ansel = False
            gramps = False
            for index in range(50):
                # Treat the file as though it is UTF-8 since this is the more
                # modern option; and anyway it doesn't really matter as we are
                # only trying to detect a CHAR or SOUR line which is only
                # 7-bit ASCII anyway,  and we ignore anything that can't be
                # translated.
                line = ifile.readline()
                line = line.split()
                if len(line) == 0:
                    break
                if len(line) > 2 and line[1][0:4] == "CHAR" and line[2] == "ANSEL":
                    ansel = True
                if len(line) > 2 and line[1][0:4] == "SOUR" and line[2] == "GRAMPS":
                    gramps = True
    except IOError:
        return

    if not gramps and ansel and user.uistate:
        from gramps.gui.glade import Glade

        top = Glade()
        code = top.get_object("codeset")
        code.set_active(0)
        dialog = top.toplevel
        dialog.set_transient_for(user.uistate.window)
        dialog.run()
        enc = ["ANSEL", "ANSEL", "ANSI", "ASCII", "UTF-8"]
        code_set = enc[code.get_active()]
        dialog.destroy()
    else:
        code_set = ""

    assert isinstance(code_set, str)

    try:
        ifile = open(filename, "rb")
        stage_one = libgedcom.GedcomStageOne(ifile)
        stage_one.parse()

        if code_set:
            stage_one.set_encoding(code_set)
        ifile.seek(0)
        if database.get_feature("skip-import-additions"):  # don't add source or tags
            gedparse = libgedcom.GedcomParser(
                database, ifile, filename, user, stage_one, None, None
            )
        else:
            gedparse = libgedcom.GedcomParser(
                database,
                ifile,
                filename,
                user,
                stage_one,
                config.get("preferences.default-source"),
                (
                    config.get("preferences.tag-on-import-format")
                    if config.get("preferences.tag-on-import")
                    else None
                ),
            )
    except IOError as msg:
        user.notify_error(_("%s could not be opened\n") % filename, str(msg))
        return
    except GedcomError as msg:
        user.notify_error(
            _("Invalid GEDCOM file"),
            _("%s could not be imported") % filename + "\n" + str(msg),
        )
        return

    try:
        read_only = database.readonly
        database.readonly = False
        gedparse.parse_gedcom_file(False)
        database.readonly = read_only
        ifile.close()
    except IOError as msg:
        msg = _("%s could not be opened\n") % filename
        user.notify_error(msg, str(msg))
        return
    except DbError as msg:
        user.notify_db_error(str(msg.value))
        return
    except GedcomError as msg:
        user.notify_error(_("Error reading GEDCOM file"), str(msg))
        return
    ## a "GEDCOM import report" happens in GedcomParser so this is not needed:
    ## (but the imports_test.py unittest currently requires it, so here it is)
    return ImportInfo({_("Results"): _("done")})
