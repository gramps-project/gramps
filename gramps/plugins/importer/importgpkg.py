#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License,  or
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

# Written by Alex Roitman, largely based on ReadNative.py by Don Allingham

"Import from Gramps package"

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import os
import ntpath
import gzip
import io
import math
import shutil
import tarfile
import time
from collections.abc import Callable
from contextlib import suppress
from typing import BinaryIO
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# ------------------------------------------------------------------------
#
# Set up logging
#
# ------------------------------------------------------------------------
import logging

log = logging.getLogger(".ReadPkg")

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import XMLFILE
from gramps.gen.utils.file import media_path
from gramps.gen.plug._importanalysis import (
    ImportAnalysis,
    ImportAnalysisCategory,
    ImportAnalysisLimits,
    ImportAnalysisStatus,
)

## we need absolute import as this is dynamically loaded:
from gramps.plugins.importer.importxml import analyse_import as analyse_xml
from gramps.plugins.importer.importxml import importData


def _member_path(directory: str, name: str) -> str:
    """Resolve a portable archive name without allowing directory escape.

    :param directory: Newly created media directory.
    :param name: Untrusted archive member or hard-link target name.
    :returns: Confined absolute destination.
    :raises ValueError: If the name is not a safe relative path.
    """
    portable = name.replace("\\", "/")
    parts = portable.split("/")
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    reserved.update(
        prefix + number
        for prefix in ("COM", "LPT")
        for number in "123456789\u00b9\u00b2\u00b3"
    )
    if (
        not portable
        or ntpath.isabs(portable)
        or ntpath.splitdrive(portable)[0]
        or ".." in parts
        or ":" in portable
        or any(
            part not in ("", ".")
            and (part.rstrip(" .") != part or part.split(".", 1)[0].upper() in reserved)
            for part in parts
        )
    ):
        raise ValueError(_("Unsafe path in native media package: %s") % name)
    target = os.path.realpath(os.path.join(directory, portable))
    if os.path.commonpath([directory, target]) != directory:
        raise ValueError(_("Unsafe path in native media package: %s") % name)
    return target


def analyse_import(
    source: BinaryIO,
    *,
    limits: ImportAnalysisLimits,
    cancelled: Callable[[], bool],
) -> ImportAnalysis:
    """Inspect a bounded Gramps package and its embedded XML without extraction."""
    scope = _(
        "Embedded XML records and archive entries are inspected without extracting files or comparing against a destination tree."
    )
    categories = {
        "records": ImportAnalysisCategory(
            ImportAnalysisStatus.INCOMPLETE,
            _("native media package contents were not completely assessed."),
            scope,
        ),
        "unsupported_content": ImportAnalysisCategory(
            ImportAnalysisStatus.NOT_ASSESSED,
            _("Unsupported content in the package or embedded XML was not assessed."),
        ),
        "duplicate_candidates": ImportAnalysisCategory(
            ImportAnalysisStatus.NOT_ASSESSED,
            _("Possible duplicate records were not assessed."),
        ),
        "media_availability": ImportAnalysisCategory(
            ImportAnalysisStatus.NOT_ASSESSED,
            _("Media references and availability were not assessed."),
        ),
        "privacy": ImportAnalysisCategory(
            ImportAnalysisStatus.NOT_ASSESSED,
            _("Privacy and living-person implications were not assessed."),
        ),
    }
    if (
        min(
            limits.source_bytes,
            limits.decompressed_bytes,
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
        categories["records"] = ImportAnalysisCategory(
            ImportAnalysisStatus.INCOMPLETE,
            _("native media package contents are incomplete."),
            scope,
            _("The analyzer received invalid work limits."),
        )
        return ImportAnalysis(None, categories)
    version = None

    def incomplete(reason: str) -> ImportAnalysis:
        """Return an incomplete package result without claiming a clean scan."""
        categories["records"] = ImportAnalysisCategory(
            ImportAnalysisStatus.INCOMPLETE,
            _("native media package contents are incomplete."),
            scope,
            reason[: limits.max_finding_length],
        )
        return ImportAnalysis(version, dict(categories))

    started = time.monotonic()
    expanded = io.BytesIO()
    try:
        initial = source.tell()
        source.seek(0, os.SEEK_END)
        source_size = source.tell() - initial
        source.seek(initial)
        if initial != 0:
            return incomplete(_("Analysis requires a stream positioned at its start."))
        if source_size > limits.source_bytes:
            return incomplete(_("The compressed package exceeds the analysis limit."))
        signature = source.read(2)
        source.seek(0)
        if signature == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=source, mode="rb") as compressed:
                while True:
                    if cancelled():
                        return incomplete(_("Analysis was cancelled."))
                    if time.monotonic() - started > limits.deadline_seconds:
                        return incomplete(_("The analysis time limit was reached."))
                    chunk = compressed.read(limits.chunk_bytes)
                    if not chunk:
                        break
                    if expanded.tell() + len(chunk) > limits.decompressed_bytes:
                        return incomplete(
                            _("The decompressed package exceeds the analysis limit.")
                        )
                    expanded.write(chunk)
        else:
            if source_size > limits.decompressed_bytes:
                return incomplete(_("The package exceeds the analysis limit."))
            expanded.write(source.read(limits.decompressed_bytes + 1))
            if expanded.tell() > limits.decompressed_bytes:
                return incomplete(_("The package exceeds the analysis limit."))
        expanded.seek(0)
        package_root = os.path.realpath(os.getcwd())
        package_files: dict[str, tarfile.TarInfo] = {}
        package_paths: set[str] = set()
        xml_member: tarfile.TarInfo | None = None
        media_entries = 0
        member_count = 0
        with tarfile.open(fileobj=expanded, mode="r:") as archive:
            for member in archive:
                if cancelled():
                    return incomplete(_("Analysis was cancelled."))
                if time.monotonic() - started > limits.deadline_seconds:
                    return incomplete(_("The analysis time limit was reached."))
                member_count += 1
                if member_count > limits.max_elements:
                    return incomplete(_("The package member limit was reached."))
                target = _member_path(package_root, member.name)
                normal_target = os.path.normcase(target)
                if member.isdir():
                    continue
                member_data: tarfile.TarInfo | None
                if member.isfile():
                    member_data = member
                elif member.islnk():
                    link = _member_path(package_root, member.linkname)
                    member_data = package_files.get(os.path.normcase(link))
                else:
                    return incomplete(
                        _(
                            "The package contains a symbolic link or unsupported file type."
                        )
                    )
                if member_data is None:
                    return incomplete(
                        _(
                            "A hard link does not refer to an earlier regular package file."
                        )
                    )
                if normal_target in package_paths:
                    return incomplete(_("The package contains duplicate file paths."))
                package_paths.add(normal_target)
                package_files[normal_target] = member_data
                if os.path.normcase(target) == os.path.normcase(
                    os.path.join(package_root, XMLFILE)
                ):
                    xml_member = member
                else:
                    media_entries += 1
            if xml_member is None:
                return incomplete(_("The package contains no data.gramps file."))
            xml_stream = archive.extractfile(xml_member)
            if xml_stream is None:
                return incomplete(
                    _("The embedded native XML (.gramps) could not be read.")
                )
            with xml_stream:
                xml_data = xml_stream.read(limits.decompressed_bytes + 1)
            if len(xml_data) > limits.decompressed_bytes:
                return incomplete(_("The embedded XML exceeds the analysis limit."))
        xml_analysis = analyse_xml(
            io.BytesIO(xml_data), limits=limits, cancelled=cancelled
        )
        version = xml_analysis.format_version
        xml_records = xml_analysis.categories["records"]
        categories.update(xml_analysis.categories)
        categories["records"] = ImportAnalysisCategory(
            xml_records.status,
            _("%s; %s additional package files.")
            % (xml_records.summary, media_entries),
            scope + " " + xml_records.scope,
            xml_records.reason,
            xml_records.findings,
        )
        return ImportAnalysis(version, dict(categories))
    except (OSError, EOFError, tarfile.TarError, ValueError) as error:
        return incomplete(str(error))
    finally:
        expanded.close()


def _extract_package(archive: tarfile.TarFile, directory: str) -> dict[str, str]:
    """Validate a package before copying regular files into its media folder.

    :param archive: Open package archive.
    :param directory: Newly created, empty extraction directory.
    :returns: Normalised archive names mapped to extracted regular files.
    :raises ValueError: If members contain unsafe paths, links or file types.
    """
    directory = os.path.realpath(directory)
    files: dict[str, tarfile.TarInfo] = {}
    members: list[tuple[str, tarfile.TarInfo | None]] = []
    for member in archive.getmembers():
        target = _member_path(directory, member.name)
        if member.isdir():
            members.append((target, None))
            continue
        if member.isfile():
            source = member
        elif member.islnk():
            # Older packages may deduplicate regular media with hard links.
            # Copy the earlier member's bytes instead of creating OS links.
            link = _member_path(directory, member.linkname)
            if os.path.normcase(link) not in files:
                raise ValueError(
                    _("Invalid hard link in native media package: %s") % member.name
                )
            source = files[os.path.normcase(link)]
        else:
            raise ValueError(
                _("Unsupported file type in native media package: %s") % member.name
            )
        files[os.path.normcase(target)] = source
        members.append((target, source))
    if os.path.normcase(os.path.join(directory, XMLFILE)) not in files:
        raise ValueError(_("native media package contains no data.gramps file"))
    for target, member_data in members:
        if member_data is None:
            os.makedirs(target, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            incoming = archive.extractfile(member_data)
            if incoming is None:
                raise tarfile.ExtractError(
                    _("Could not read native media package member")
                )
            with incoming, open(target, "wb") as output:
                shutil.copyfileobj(incoming, output)
    return {
        os.path.normcase(os.path.relpath(target, directory)): target
        for target, member_data in members
        if member_data is not None
    }


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
def impData(database, name, user):
    # Create tempdir, if it does not exist, then check for writability
    #     THE TEMP DIR is named as the filname.gpkg.media and is created
    #     in the mediapath dir of the family tree we import to
    oldmediapath = database.get_mediapath()
    # Use the pictures directory if no media path is set.
    my_media_path = media_path(database)
    media_dir = "%s.media" % os.path.basename(name)
    tmpdir_path = os.path.join(my_media_path, media_dir)
    if not os.path.isdir(tmpdir_path):
        try:
            os.mkdir(tmpdir_path, 0o700)
        except OSError:
            user.notify_error(_("Could not create media directory %s") % tmpdir_path)
            return
    elif not os.access(tmpdir_path, os.W_OK):
        user.notify_error(_("Media directory %s is not writable") % tmpdir_path)
        return
    else:
        # mediadir exists and writable -- User could have valuable stuff in
        # it, have him remove it!
        user.notify_error(
            _(
                "Media directory %s exists. Delete it first, then"
                " restart the import process"
            )
            % tmpdir_path
        )
        return
    try:
        with tarfile.open(name) as archive:
            media_paths = _extract_package(archive, tmpdir_path)
    except (OSError, EOFError, tarfile.TarError, ValueError) as error:
        # The directory was created by this import and contains no symlinks.
        shutil.rmtree(tmpdir_path)
        log.warning("Package extraction failed: %s", error)
        user.notify_error(_("Error extracting into %s") % tmpdir_path, str(error))
        return

    imp_db_name = os.path.join(tmpdir_path, XMLFILE)

    # Resolve only members actually extracted from this package. The existing
    # tree's media base and unrelated media records must retain their paths.
    try:
        info = importData(database, imp_db_name, user, media_paths=media_paths)
    finally:
        if database.get_mediapath() != oldmediapath:
            database.set_mediapath(oldmediapath)

    # Remove xml file extracted to media dir we imported from
    with suppress(FileNotFoundError):
        os.remove(imp_db_name)

    return info
