#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2008-2009  Gary Burton
# Copyright (C) 2008       Robert Cheramy <robert@cheramy.net>
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2010       Nick Hall
# Copyright (C) 2011       Tim G L Lyons
# Copyright (C) 2012       Doug Blank <doug.blank@gmail.com>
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

"Export to GEDCOM"

# -------------------------------------------------------------------------
#
# Standard Python Modules
#
# -------------------------------------------------------------------------
from copy import deepcopy
import os
import time
import hashlib
import json
import re
import shutil
import tarfile
import tempfile
import zlib
import zipfile
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from gi.repository import Gtk
from collections.abc import Generator

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.lib import (
    AttributeType,
    ChildRefType,
    Citation,
    Date,
    Event,
    EventRef,
    EventRoleType,
    EventType,
    LdsOrd,
    NameType,
    PlaceType,
    NoteType,
    Person,
    UrlType,
)
from gramps.version import VERSION
import gramps.plugins.lib.libgedcom as libgedcom
from gramps.gen.errors import DatabaseError
from gramps.gen.db.base import DbReadBase
from gramps.gen.types import MediaHandle
from gramps.gen.user import UserBase
from gramps.plugins.export.exportxml import MediaPathProxy, XmlWriter

# keep the following line even though not obviously used (works on import)
from gramps.gui.plug.export import WriterOptionBox
from gramps.gen.updatecallback import UpdateCallback
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.place import conv_lat_lon
from gramps.gen.utils.location import get_main_location
from gramps.gen.display.place import displayer as _pd

# -------------------------------------------------------------------------
#
# GEDCOM tags representing attributes that may take a parameter, value or
# description on the same line as the tag
#
# -------------------------------------------------------------------------
NEEDS_PARAMETER = set(
    [
        "CAST",
        "DSCR",
        "EDUC",
        "IDNO",
        "NATI",
        "NCHI",
        "NMR",
        "OCCU",
        "PROP",
        "RELI",
        "SSN",
        "TITL",
    ]
)

LDS_ORD_NAME = {
    LdsOrd.BAPTISM: "BAPL",
    LdsOrd.ENDOWMENT: "ENDL",
    LdsOrd.SEAL_TO_PARENTS: "SLGC",
    LdsOrd.SEAL_TO_SPOUSE: "SLGS",
    LdsOrd.CONFIRMATION: "CONL",
    LdsOrd.INITIATORY: "INIL",
}

LDS_STATUS = {
    LdsOrd.STATUS_BIC: "BIC",
    LdsOrd.STATUS_CANCELED: "CANCELED",
    LdsOrd.STATUS_CHILD: "CHILD",
    LdsOrd.STATUS_CLEARED: "CLEARED",
    LdsOrd.STATUS_COMPLETED: "COMPLETED",
    LdsOrd.STATUS_DNS: "DNS",
    LdsOrd.STATUS_INFANT: "INFANT",
    LdsOrd.STATUS_PRE_1970: "PRE-1970",
    LdsOrd.STATUS_QUALIFIED: "QUALIFIED",
    LdsOrd.STATUS_DNS_CAN: "DNS/CAN",
    LdsOrd.STATUS_STILLBORN: "STILLBORN",
    LdsOrd.STATUS_SUBMITTED: "SUBMITTED",
    LdsOrd.STATUS_UNCLEARED: "UNCLEARED",
}

LANGUAGES = {
    "cs": "Czech",
    "da": "Danish",
    "nl": "Dutch",
    "en": "English",
    "eo": "Esperanto",
    "fi": "Finnish",
    "fr": "French",
    "de": "German",
    "hu": "Hungarian",
    "it": "Italian",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "no": "Norwegian",
    "po": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "sk": "Slovak",
    "es": "Spanish",
    "sv": "Swedish",
    "ru": "Russian",
}

# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------

QUALITY_MAP = {
    Citation.CONF_VERY_HIGH: "3",
    Citation.CONF_HIGH: "2",
    Citation.CONF_LOW: "1",
    Citation.CONF_VERY_LOW: "0",
}

PEDIGREE_TYPES = {
    ChildRefType.BIRTH: "birth",
    ChildRefType.STEPCHILD: "Step",
    ChildRefType.ADOPTED: "Adopted",
    ChildRefType.FOSTER: "Foster",
}

NOTES_PER_PERSON = 104  # fudge factor to make progress meter a bit smoother


# -------------------------------------------------------------------------
# GedcomOptionBox
# -------------------------------------------------------------------------
class GedcomOptionBox(WriterOptionBox):
    """Offer the normal tree filters and a checked-by-default media choice."""

    export_message: str = ""
    export_outputs: dict[str, str]

    def __init__(
        self,
        person: Any,
        dbstate: Any,
        uistate: Any,
        track: list[Any] | None = None,
        window: Any | None = None,
    ) -> None:
        """Set up GEDCOM controls without changing the standard tree filters."""
        super().__init__(
            person,
            dbstate,
            uistate,
            track=[] if track is None else track,
            window=window,
        )
        self.media_check: Gtk.CheckButton | None = None
        self.export_outputs = {}
        self.export_message = ""

    def get_option_box(self) -> Any:
        """Add an option to include copies of all local media."""
        from gi.repository import Gtk

        widget = super().get_option_box()
        self.media_check = Gtk.CheckButton.new_with_label(
            _("Include copies of all local media files")
        )
        self.media_check.set_active(not self.exchange)
        self.media_check.set_sensitive(not self.exchange)
        self.media_check.set_tooltip_text(
            _("Copy each selected tree media file into the export.")
        )
        widget.pack_start(self.media_check, False, False, 0)
        widget.show_all()
        return widget

    def includes_media(self) -> bool:
        """Return whether portable media copies were selected."""
        return not self.exchange and (
            self.media_check is None or self.media_check.get_active()
        )

    def get_review_summary(self) -> list[tuple[str, str]]:
        """Distinguish files prepared for a service from private recovery data."""
        rows = super().get_review_summary()
        rows.append(
            (
                _("Media copies"),
                _("Included") if self.includes_media() else _("Excluded"),
            )
        )
        if self.exchange:
            rows.append(
                (_("Share only"), _("The .ged file, never the recovery folder"))
            )
        return rows


# -------------------------------------------------------------------------
#
# sort_handles_by_id
#
# -------------------------------------------------------------------------
def sort_handles_by_id(handle_list, handle_to_object):
    """
    Sort a list of handles by the Gramps ID.

    The function that returns the object from the handle needs to be supplied
    so that we get the right object.

    """
    sorted_list = []
    for handle in handle_list:
        obj = handle_to_object(handle)
        if obj:
            data = (obj.get_gramps_id(), handle)
            sorted_list.append(data)
    sorted_list.sort()
    return sorted_list


# -------------------------------------------------------------------------
#
# breakup
#
# -------------------------------------------------------------------------
def breakup(txt, limit):
    """
    Break a line of text into a list of strings that conform to the
    maximum length specified, while breaking words in the middle of a word
    to avoid issues with spaces.
    """
    if limit < 1:
        raise ValueError("breakup: unexpected limit: %r" % limit)
    data = []
    while len(txt) > limit:
        # look for non-space pair to break between
        # fix issue #0012709 by removing Python2 code obsoleted by Python3
        idx = limit
        while idx > 0 and (txt[idx - 1].isspace() or txt[idx].isspace()):
            idx -= 1
        if idx == 0:
            # no words to break on, just break at limit anyway
            idx = limit
        data.append(txt[:idx])
        txt = txt[idx:]
    if len(txt) > 0:
        data.append(txt)
    return data


# -------------------------------------------------------------------------
#
# event_has_subordinate_data
#   may want to compare description w/ auto-generated one, and
#   if so, treat it same as if it were empty for this purpose
#
# -------------------------------------------------------------------------
def event_has_subordinate_data(event, event_ref):
    """determine if event is empty or not"""
    if event and event_ref:
        return (
            event.get_description().strip()
            or not event.get_date_object().is_empty()
            or event.get_place_handle()
            or event.get_attribute_list()
            or event_ref.get_attribute_list()
            or event.get_note_list()
            or event.get_citation_list()
            or event.get_media_list()
        )
    else:
        return False


# -------------------------------------------------------------------------
#
# GedcomWriter class
#
# -------------------------------------------------------------------------
class GedcomWriter(UpdateCallback):
    """
    The GEDCOM writer creates a GEDCOM file that contains the exported
    information from the database. It derives from UpdateCallback
    so that it can provide visual feedback via a progress bar if needed.
    """

    def __init__(
        self,
        database: DbReadBase,
        user: UserBase,
        option_box: WriterOptionBox | None = None,
    ) -> None:
        """Select the data to export without modifying the source database.

        :param database: Source family tree.
        :param user: Export progress and error interface.
        :param option_box: Optional privacy and selection controls.
        """
        UpdateCallback.__init__(self, user.callback)
        self.dbase = database
        self.user = user
        self.option_box = option_box
        self.exchange = getattr(option_box, "exchange", False) is True
        self.media_paths: dict[MediaHandle, str] = {}
        self.companion = ""
        self.include_media = (
            not isinstance(option_box, GedcomOptionBox) or option_box.includes_media()
        )
        self.dirname: str | None = None
        self.gedcom_file: TextIO | None = None
        self.progress_cnt = 0
        self.setup(option_box)

    def setup(self, option_box):
        """
        If the option_box is present (GUI interface), then we check the
        "private", "restrict", and "cfilter" arguments to see if we need
        to apply proxy databases.
        """
        if option_box:
            option_box.parse_options()
            self.dbase = option_box.get_filtered_database(self.dbase, self)

    def write_gedcom_file(
        self,
        filename: str,
        header_filename: str | None = None,
        protected_destination: str | None = None,
    ) -> bool:
        """Publish GEDCOM only after its media and recovery package are complete.

        :param filename: Destination GEDCOM filename.
        :returns: True after all export files have been written successfully.
        """
        filename = os.path.abspath(filename)
        parent = os.path.dirname(filename)
        # Each export owns a new directory. Previous exports, original media and
        # unrelated files are never overwritten or removed during preparation.
        prefix = "gramps-gedcom-private-" if self.exchange else "gramps-gedcom-"
        companion = tempfile.mkdtemp(prefix=prefix, dir=parent)
        self.companion = os.path.basename(companion)
        self.media_paths = {}
        if isinstance(self.option_box, GedcomOptionBox):
            self.option_box.export_outputs = {}
            self.option_box.export_message = ""
        try:
            paths, manifest = self._copy_media(
                companion, protected_destination or filename
            )
            self._write_recovery(companion, paths)
            with open(
                os.path.join(companion, "manifest.json"), "w", encoding="utf-8"
            ) as output:
                json.dump(manifest, output, ensure_ascii=False, indent=2)
                output.write("\n")
            with open(
                os.path.join(companion, "README.txt"), "w", encoding="utf-8"
            ) as output:
                media_readme = (
                    _("The GEDCOM contains links to copied media in this folder. ")
                    if self.include_media
                    else _(
                        "Media copying was not selected; the GEDCOM has no media links. "
                    )
                )
                native_readme = (
                    _("The native recovery package includes the copied media. ")
                    if self.include_media
                    else _("The native recovery package does not include media files. ")
                )
                instructions = (
                    _(
                        "Private recovery folder. Do not upload or share this folder. "
                        "It may contain original media paths. Review and share only "
                        "the separate .ged file. "
                    )
                    if self.exchange
                    else _(
                        "Keep this folder beside the GEDCOM file when moving or "
                        "sharing the export. The .ged file contains standard "
                        "genealogy data. "
                    )
                )
                output.write(
                    instructions
                    + media_readme
                    + _(
                        "Family "
                        "Tree Maker and other genealogy programs can import the "
                        ".ged file; they cannot read the restore.gpkg file. "
                        "Import restore.gpkg into Gramps to recover "
                        "selected native data, including details that GEDCOM "
                        "cannot represent. "
                    )
                    + native_readme
                    + _(
                        "Original files and the source family tree have not been "
                        "changed.\n"
                    )
                )
            staged = os.path.join(companion, "export.ged")
            self._write_gedcom_file(staged, header_filename or filename)
            if self.exchange:
                if self.option_box is None:
                    raise OSError(
                        _("Reopen the service copy to review its privacy filters.")
                    )
                self.option_box.require_exchange_current()
                try:
                    os.link(staged, filename)
                except FileExistsError as error:
                    raise OSError(
                        _("Choose a new filename for the service copy.")
                    ) from error
                os.unlink(staged)
            else:
                os.replace(staged, filename)
        except BaseException:
            # Only this newly created directory is ours to remove.
            shutil.rmtree(companion)
            raise
        if isinstance(self.option_box, GedcomOptionBox):
            self.option_box.export_outputs = {
                "gedcom": filename,
                "companion": companion,
                "manifest": os.path.join(companion, "manifest.json"),
                "recovery": os.path.join(companion, "restore.gpkg"),
            }
            if self.exchange:
                self.option_box.export_message = (
                    _(
                        "Review and share only the .ged file. The local recovery folder can contain sensitive data and must not be uploaded:\n%s"
                    )
                    % companion
                )
                return True
            self.option_box.export_message = (
                _(
                    "A Gramps recovery package and the export files "
                    "are saved in:\n%s\n\nKeep this folder beside the GEDCOM when "
                    "moving or sharing it."
                )
                % companion
                + (
                    " "
                    + _(
                        "The GEDCOM includes links to the copied media; other "
                        "genealogy programs can read those files but cannot read "
                        "restore.gpkg."
                    )
                    if self.include_media
                    else " "
                    + _(
                        "Media was not copied and the GEDCOM contains no media "
                        "links. Other genealogy programs cannot read restore.gpkg."
                    )
                )
                + " "
                + _(
                    "Import restore.gpkg into Gramps to restore "
                    "selected native data and details that GEDCOM cannot represent."
                )
            )
        return True

    def write_gedcom_bundle(self, filename: str) -> bool:
        """Write one ZIP containing GEDCOM, copied media and native recovery.

        :param filename: Destination ZIP filename.
        :returns: True after the complete ZIP has been published.
        """
        if self.exchange:
            raise OSError(_("Service copies cannot include a private recovery folder."))
        filename = os.path.abspath(filename)
        parent = os.path.dirname(filename)
        staging = tempfile.mkdtemp(prefix="gramps-gedcom-bundle-", dir=parent)
        archive_path = ""
        gedcom_name = os.path.splitext(os.path.basename(filename))[0] + ".ged"
        try:
            archive_fd, archive_path = tempfile.mkstemp(
                prefix=".gramps-gedcom-", suffix=".zip.tmp", dir=parent
            )
            os.close(archive_fd)
            self.write_gedcom_file(
                os.path.join(staging, gedcom_name),
                header_filename=gedcom_name,
                protected_destination=filename,
            )
            with open(
                os.path.join(staging, "README.txt"), "w", encoding="utf-8"
            ) as readme:
                media_instructions = (
                    _(
                        "Keep the companion folder beside the GEDCOM so its "
                        "relative media links work. "
                    )
                    if self.include_media
                    else _(
                        "Media was not selected, so the GEDCOM has no media "
                        "links and the companion contains no media files. "
                    )
                )
                readme.write(
                    _(
                        "Extract this ZIP before importing %(gedcom)s into "
                        "Family Tree Maker. Keep the %(companion)s folder beside "
                        "the GEDCOM. "
                    )
                    % {"gedcom": gedcom_name, "companion": self.companion}
                    + media_instructions
                    + _(
                        "Family Tree Maker cannot read %(companion)s/restore.gpkg; "
                        "that package restores Gramps-specific data in Trace My "
                        "Family Tree.\n"
                    )
                    % {"companion": self.companion}
                )
            with zipfile.ZipFile(
                archive_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
            ) as archive:
                for root, directories, files in os.walk(staging):
                    directories.sort()
                    for name in sorted(files):
                        path = os.path.join(root, name)
                        arcname = os.path.relpath(path, staging).replace(os.sep, "/")
                        archive.write(path, arcname)
            os.replace(archive_path, filename)
        except BaseException:
            if archive_path and os.path.exists(archive_path):
                os.remove(archive_path)
            raise
        finally:
            shutil.rmtree(staging)

        if isinstance(self.option_box, GedcomOptionBox):
            self.option_box.export_outputs = {}
            self.option_box.export_message = _(
                "One ZIP file was saved to:\n%s\n\nIt contains the GEDCOM and "
                "a Gramps recovery package. Extract the ZIP "
                "before importing its GEDCOM into Family Tree Maker. "
                "Family Tree Maker cannot read the Gramps "
                "recovery package."
            ) % filename + (
                " " + _("The ZIP also contains copied media linked by the GEDCOM.")
                if self.include_media
                else " "
                + _(
                    "Media copying was not selected, so the ZIP contains no "
                    "media files and the GEDCOM has no media links."
                )
            )
        return True

    def _copy_media(
        self, companion: str, filename: str
    ) -> tuple[dict[MediaHandle, str], list[dict[str, str | int]]]:
        """Copy and verify every selected local media file.

        :param companion: Newly created export companion directory.
        :param filename: GEDCOM destination, protected from media overwrite.
        :returns: Portable media paths and their checksum manifest.
        """
        paths: dict[MediaHandle, str] = {}
        manifest: list[dict[str, str | int]] = []
        handles = sort_handles_by_id(
            self.dbase.get_media_handles(), self.dbase.get_media_from_handle
        )
        if os.path.exists(filename):
            for _gramps_id, handle in handles:
                media = self.dbase.get_media_from_handle(handle)
                source = media_path_full(self.dbase, media.get_path())
                if os.path.isfile(source) and os.path.samefile(source, filename):
                    raise OSError(
                        _("The export destination is an original media file.")
                    )
        if (
            isinstance(self.option_box, GedcomOptionBox)
            and not self.option_box.includes_media()
        ):
            return paths, manifest
        if handles:
            os.mkdir(os.path.join(companion, "media"))
        self.set_text(_("Copying media"))
        self.set_total(max(1, len(handles)))
        for index, (_gramps_id, handle) in enumerate(handles, 1):
            media = self.dbase.get_media_from_handle(handle)
            source = media_path_full(self.dbase, media.get_path())
            if not media.get_path() or source.startswith(("http://", "https://")):
                raise OSError(
                    _(
                        "Media %s has no local file. A complete export requires local media."
                    )
                    % media.get_gramps_id()
                )
            if os.path.exists(filename) and os.path.samefile(source, filename):
                raise OSError(_("The export destination is an original media file."))
            before = os.stat(source)
            suffix = os.path.splitext(source)[1].lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,16}", suffix):
                suffix = ".bin"
            relative = "media/%06d%s" % (index, suffix)
            target = os.path.join(companion, *relative.split("/"))
            shutil.copyfile(source, target)
            source_hash = self._checksum(source)
            after = os.stat(source)
            if self._checksum(target) != source_hash or (
                before.st_size,
                before.st_mtime_ns,
                before.st_ino,
                before.st_dev,
            ) != (after.st_size, after.st_mtime_ns, after.st_ino, after.st_dev):
                raise OSError(_("Media changed while exporting: %s") % source)
            paths[handle] = relative
            self.media_paths[handle] = self.companion + "/" + relative
            manifest.append(
                {
                    "gramps_id": media.get_gramps_id(),
                    "path": relative,
                    "sha256": source_hash,
                    "size": os.path.getsize(target),
                }
            )
            self.update()
        return paths, manifest

    @staticmethod
    def _checksum(filename: str) -> str:
        """Calculate a SHA-256 checksum without loading the whole file.

        :param filename: File whose contents should be checked.
        :returns: Hexadecimal checksum.
        """
        digest = hashlib.sha256()
        with open(filename, "rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def _write_recovery(self, companion: str, paths: dict[MediaHandle, str]) -> None:
        """Save selected native data and portable media in a Gramps package.

        :param companion: Directory containing verified media copies.
        :param paths: Relative paths within the recovery package.
        """
        recovery_paths = paths
        if not self.include_media:
            recovery_paths = {
                handle: self.dbase.get_media_from_handle(handle).get_path()
                for handle in self.dbase.get_media_handles()
            }
        proxy = MediaPathProxy(self.dbase, recovery_paths)
        with tarfile.open(os.path.join(companion, "restore.gpkg"), "w:gz") as archive:
            for relative in paths.values():
                archive.add(
                    os.path.join(companion, *relative.split("/")), arcname=relative
                )
            with tempfile.TemporaryFile() as output:
                writer = XmlWriter(proxy, self.user, 0)
                writer.exchange = self.exchange
                writer.write_handle(output)
                member = tarfile.TarInfo("data.gramps")
                member.size = output.seek(0, os.SEEK_END)
                output.seek(0)
                archive.addfile(member, output)

    def _write_gedcom_file(self, filename: str, header_filename: str) -> bool:
        """
        Write a staged GEDCOM using the final destination in its header.

        :param filename: Temporary file inside the companion directory.
        :param header_filename: Final GEDCOM destination.
        :returns: True once the GEDCOM trailer has been written.
        """

        self.dirname = os.path.dirname(filename)
        with open(filename, "w", encoding="utf-8") as self.gedcom_file:
            person_len = self.dbase.get_number_of_people()
            family_len = self.dbase.get_number_of_families()
            source_len = self.dbase.get_number_of_sources()
            repo_len = self.dbase.get_number_of_repositories()
            note_len = self.dbase.get_number_of_notes() / NOTES_PER_PERSON

            total_steps = person_len + family_len + source_len + repo_len + note_len
            self.set_total(total_steps)
            self._header(header_filename)
            if not self.exchange:
                self._writeln(
                    1,
                    "NOTE",
                    _(
                        "Keep the companion folder %(folder)s beside this GEDCOM. "
                        "Import %(folder)s/restore.gpkg into Gramps to restore "
                        "the selected native data and media."
                    )
                    % {"folder": self.companion},
                )
            self._submitter()
            self._individuals()
            self._families()
            self._sources()
            self._repos()
            self._notes()
            self._all_media()

            self._writeln(0, "TRLR")

        return True

    def _writeln(self, level, token, textlines="", limit=72):
        """
        Write a line of text to the output file in the form of:

            LEVEL TOKEN text

        If the line contains newlines, it is broken into multiple lines using
        the CONT token. If any line is greater than the limit, it will broken
        into multiple lines using CONC.

        """
        assert token
        if textlines:
            # break the line into multiple lines if a newline is found
            textlines = textlines.replace("\n\r", "\n")
            textlines = textlines.replace("\r", "\n")
            # Need to double '@' See Gedcom 5.5 spec 'any_char'
            # but avoid xrefs and escapes
            if not textlines.startswith("@") and "@#" not in textlines:
                textlines = textlines.replace("@", "@@")
            textlist = textlines.split("\n")
            token_level = level
            for text in textlist:
                # make it unicode so that breakup below does the right thin.
                text = str(text)
                if limit:
                    prefix = "\n%d CONC " % (level + 1)
                    txt = prefix.join(breakup(text, limit))
                else:
                    txt = text
                self.gedcom_file.write("%d %s %s\n" % (token_level, token, txt))
                token_level = level + 1
                token = "CONT"
        else:
            self.gedcom_file.write("%d %s\n" % (level, token))

    def _header(self, filename):
        """
        Write the GEDCOM header.

            HEADER:=
            n HEAD {1:1}
            +1 SOUR <APPROVED_SYSTEM_ID> {1:1}
            +2 VERS <VERSION_NUMBER> {0:1}
            +2 NAME <NAME_OF_PRODUCT> {0:1}
            +2 CORP <NAME_OF_BUSINESS> {0:1}           # Not used
            +3 <<ADDRESS_STRUCTURE>> {0:1}             # Not used
            +2 DATA <NAME_OF_SOURCE_DATA> {0:1}        # Not used
            +3 DATE <PUBLICATION_DATE> {0:1}           # Not used
            +3 COPR <COPYRIGHT_SOURCE_DATA> {0:1}      # Not used
            +1 DEST <RECEIVING_SYSTEM_NAME> {0:1*}     # Not used
            +1 DATE <TRANSMISSION_DATE> {0:1}
            +2 TIME <TIME_VALUE> {0:1}
            +1 SUBM @XREF:SUBM@ {1:1}
            +1 SUBN @XREF:SUBN@ {0:1}
            +1 FILE <FILE_NAME> {0:1}
            +1 COPR <COPYRIGHT_GEDCOM_FILE> {0:1}
            +1 GEDC {1:1}
            +2 VERS <VERSION_NUMBER> {1:1}
            +2 FORM <GEDCOM_FORM> {1:1}
            +1 CHAR <CHARACTER_SET> {1:1}
            +2 VERS <VERSION_NUMBER> {0:1}
            +1 LANG <LANGUAGE_OF_TEXT> {0:1}
            +1 PLAC {0:1}
            +2 FORM <PLACE_HIERARCHY> {1:1}
            +1 NOTE <GEDCOM_CONTENT_DESCRIPTION> {0:1}
            +2 [CONT|CONC] <GEDCOM_CONTENT_DESCRIPTION> {0:M}

        """
        local_time = time.localtime(time.time())
        year, mon, day, hour, minutes, sec = local_time[0:6]
        date_str = "%d %s %d" % (day, libgedcom.MONTH[mon], year)
        time_str = "%02d:%02d:%02d" % (hour, minutes, sec)
        self._writeln(0, "HEAD")
        self._writeln(1, "SOUR", "Gramps")
        self._writeln(2, "VERS", VERSION)
        self._writeln(2, "NAME", "Gramps")
        self._writeln(1, "DATE", date_str)
        self._writeln(2, "TIME", time_str)
        self._writeln(1, "SUBM", "@SUBM@")
        if not self.exchange:
            rname = self.dbase.get_researcher().get_name()
            self._writeln(1, "FILE", filename, limit=255)
            self._writeln(1, "COPR", "Copyright (c) %d %s." % (year, rname))
        self._writeln(1, "GEDC")
        self._writeln(2, "VERS", "5.5.1")
        self._writeln(2, "FORM", "LINEAGE-LINKED")
        self._writeln(1, "CHAR", "UTF-8")

        # write the language string if the current LANG variable
        # matches something we know about.

        lang = glocale.language[0]
        if lang and len(lang) >= 2:
            lang_code = LANGUAGES.get(lang[0:2])
            if lang_code:
                self._writeln(1, "LANG", lang_code)

    def _submitter(self):
        """
        n @<XREF:SUBM>@ SUBM {1:1}
        +1 NAME <SUBMITTER_NAME> {1:1}
        +1 <<ADDRESS_STRUCTURE>> {0:1}
        +1 <<MULTIMEDIA_LINK>> {0:M}              # not used
        +1 LANG <LANGUAGE_PREFERENCE> {0:3}       # not used
        +1 RFN <SUBMITTER_REGISTERED_RFN> {0:1}   # not used
        +1 RIN <AUTOMATED_RECORD_ID> {0:1}        # not used
        +1 <<CHANGE_DATE>> {0:1}                  # not used
        """
        self._writeln(0, "@SUBM@", "SUBM")
        if self.exchange:
            self._writeln(1, "NAME", _("Anonymous"))
            return
        owner = deepcopy(self.dbase.get_researcher())
        name = owner.get_name()
        phon = owner.get_phone()
        mail = owner.get_email()

        self._writeln(1, "NAME", name)

        # Researcher is a sub-type of LocationBase, so get_city etc. which are
        # used in __write_addr work fine. However, the database owner street is
        # stored in address, so we need to temporarily copy it into street so
        # __write_addr works properly
        owner.set_street(owner.get_address())
        self.__write_addr(1, owner)

        if phon:
            self._writeln(1, "PHON", phon)
        if mail:
            self._writeln(1, "EMAIL", mail)

    def _individuals(self):
        """
        Write the individual people to the gedcom file.

        Since people like to have the list sorted by ID value, we need to go
        through a sorting step. We need to reset the progress bar, otherwise,
        people will be confused when the progress bar is idle.

        """
        self.set_text(_("Writing individuals"))
        phandles = self.dbase.iter_person_handles()

        sorted_list = []
        for handle in phandles:
            person = self.dbase.get_person_from_handle(handle)
            if person:
                data = (person.get_gramps_id(), handle)
                sorted_list.append(data)
        sorted_list.sort()

        for data in sorted_list:
            self.update()
            self._person(self.dbase.get_person_from_handle(data[1]))

    def _person(self, person):
        """
        Write out a single person.

        n @XREF:INDI@ INDI {1:1}
        +1 RESN <RESTRICTION_NOTICE> {0:1}            # not used
        +1 <<PERSONAL_NAME_STRUCTURE>> {0:M}
        +1 SEX <SEX_VALUE> {0:1}
        +1 <<INDIVIDUAL_EVENT_STRUCTURE>> {0:M}
        +1 <<INDIVIDUAL_ATTRIBUTE_STRUCTURE>> {0:M}
        +1 <<LDS_INDIVIDUAL_ORDINANCE>> {0:M}
        +1 <<CHILD_TO_FAMILY_LINK>> {0:M}
        +1 <<SPOUSE_TO_FAMILY_LINK>> {0:M}
        +1 SUBM @<XREF:SUBM>@ {0:M}
        +1 <<ASSOCIATION_STRUCTURE>> {0:M}
        +1 ALIA @<XREF:INDI>@ {0:M}
        +1 ANCI @<XREF:SUBM>@ {0:M}
        +1 DESI @<XREF:SUBM>@ {0:M}
        +1 <<SOURCE_CITATION>> {0:M}
        +1 <<MULTIMEDIA_LINK>> {0:M} ,*
        +1 <<NOTE_STRUCTURE>> {0:M}
        +1 RFN <PERMANENT_RECORD_FILE_NUMBER> {0:1}
        +1 AFN <ANCESTRAL_FILE_NUMBER> {0:1}
        +1 REFN <USER_REFERENCE_NUMBER> {0:M}
        +2 TYPE <USER_REFERENCE_TYPE> {0:1}
        +1 RIN <AUTOMATED_RECORD_ID> {0:1}
        +1 <<CHANGE_DATE>> {0:1}
        """
        if person is None:
            return
        self._writeln(0, "@%s@" % person.get_gramps_id(), "INDI")

        self._names(person)
        self._gender(person)
        self._person_event_ref("BIRT", person.get_birth_ref())
        self._person_event_ref("DEAT", person.get_death_ref())
        self._remaining_events(person)
        self._attributes(person)
        self._lds_ords(person, 1)
        self._child_families(person)
        self._parent_families(person)
        self._assoc(person, 1)
        self._person_sources(person)
        self._addresses(person)
        self._photos(person.get_media_list(), 1)
        self._url_list(person, 1)
        self._note_references(person.get_note_list(), 1)
        self._change(person.get_change_time(), 1)

    def _assoc(self, person, level):
        """
        n ASSO @<XREF:INDI>@ {0:M}
        +1 RELA <RELATION_IS_DESCRIPTOR> {1:1}
        +1 <<NOTE_STRUCTURE>> {0:M}
        +1 <<SOURCE_CITATION>> {0:M}
        """
        for ref in person.get_person_ref_list():
            person = self.dbase.get_person_from_handle(ref.ref)
            if person:
                self._writeln(level, "ASSO", "@%s@" % person.get_gramps_id())
                self._writeln(level + 1, "RELA", ref.get_relation())
                self._note_references(ref.get_note_list(), level + 1)
                self._source_references(ref.get_citation_list(), level + 1)

    def _note_references(self, notelist, level):
        """
        Write out the list of note handles to the current level.

        We use the Gramps ID as the XREF for the GEDCOM file.

        """
        for note_handle in notelist:
            note = self.dbase.get_note_from_handle(note_handle)
            if note:
                self._writeln(level, "NOTE", "@%s@" % note.get_gramps_id())

    def _names(self, person):
        """
        Write the names associated with the person to the current level.

        Since nicknames in version < 3.3 are separate from the name structure,
        we search the attribute list to see if we can find a nickname.
        Because we do not know the mappings, we just take the first nickname
        we find, and add it to the primary name.
        If a nickname is present in the name structure, it has precedence

        """
        nicknames = [
            attr.get_value()
            for attr in person.get_attribute_list()
            if int(attr.get_type()) == AttributeType.NICKNAME
        ]
        if len(nicknames) > 0:
            nickname = nicknames[0]
        else:
            nickname = ""

        self._person_name(person.get_primary_name(), nickname)
        for name in person.get_alternate_names():
            self._person_name(name, "")

    def _gender(self, person):
        """
        Write out the gender of the person to the file.

        If the gender is not male or female, simply do not output anything.
        The only valid values are M (male), F (female) and X (other). So if
        the gender is unknown, we output nothing.

        """
        if person.get_gender() == Person.MALE:
            self._writeln(1, "SEX", "M")
        elif person.get_gender() == Person.FEMALE:
            self._writeln(1, "SEX", "F")
        elif person.get_gender() == Person.OTHER:
            self._writeln(1, "SEX", "X")

    def _lds_ords(self, obj, level):
        """
        Simply loop through the list of LDS ordinances, and call the function
        that writes the LDS ordinance structure.
        """
        for lds_ord in obj.get_lds_ord_list():
            self.write_ord(lds_ord, level)

    def _remaining_events(self, person: Person) -> None:
        """
        Output all events associated with the person that are not BIRTH or
        DEATH events.

        Because all we have are event references, we have to
        extract the real event to discover the event type.

        """
        adoption_linked = False
        for event_ref in person.get_event_ref_list():
            if not event_ref.ref:
                continue
            event = self.dbase.get_event_from_handle(event_ref.ref)
            if not event:
                continue
            if (
                self._process_person_event(person, event, event_ref)
                and not adoption_linked
            ):
                self._adoption_records(person, True)
                adoption_linked = True
        if not adoption_linked:
            self._adoption_records(person, False)

    def _process_person_event(
        self, person: Person, event: Event, event_ref: EventRef
    ) -> bool:
        """Write a primary event and report whether it accepts adoption links."""
        etype = int(event.get_type())
        # if the event is a birth or death, skip it.
        if etype in (EventType.BIRTH, EventType.DEATH):
            return False

        role = int(event_ref.get_role())

        # if the event role is not primary, skip the event.
        if role != EventRoleType.PRIMARY:
            return False

        val = libgedcom.PERSONALCONSTANTEVENTS.get(etype, "").strip()

        if val and val.strip():
            if val in NEEDS_PARAMETER:
                if event.get_description().strip():
                    self._writeln(1, val, event.get_description())
                else:
                    self._writeln(1, val)
            else:
                if event_has_subordinate_data(event, event_ref):
                    self._writeln(1, val)
                else:
                    self._writeln(1, val, "Y")
                if event.get_description().strip():
                    self._writeln(2, "TYPE", event.get_description())
        else:
            descr = event.get_description()
            if descr:
                self._writeln(1, "EVEN", descr)
            else:
                self._writeln(1, "EVEN")
            if val.strip():
                self._writeln(2, "TYPE", val)
            else:
                self._writeln(2, "TYPE", event.get_type().xml_str())
        self._dump_event_stats(event, event_ref)
        return etype == EventType.ADOPT

    def _adoption_records(self, person: Person, adop_written: bool) -> None:
        """
        Write Adoption events for each child that has been adopted.

        n ADOP
        +1 <<INDIVIDUAL_EVENT_DETAIL>>
        +1 FAMC @<XREF:FAM>@
        +2 ADOP <ADOPTED_BY_WHICH_PARENT>

        """

        adoptions = []

        for family in [
            self.dbase.get_family_from_handle(fh)
            for fh in person.get_parent_family_handle_list()
        ]:
            if family is None:
                continue
            for child_ref in [
                ref for ref in family.get_child_ref_list() if ref.ref == person.handle
            ]:
                if (
                    child_ref.mrel == ChildRefType.ADOPTED
                    or child_ref.frel == ChildRefType.ADOPTED
                ):
                    adoptions.append((family, child_ref.frel, child_ref.mrel))

        for fam, frel, mrel in adoptions:
            if not adop_written:
                self._writeln(1, "ADOP", "Y")
            self._writeln(2, "FAMC", "@%s@" % fam.get_gramps_id())
            if mrel == frel:
                self._writeln(3, "ADOP", "BOTH")
            elif mrel == ChildRefType.ADOPTED:
                self._writeln(3, "ADOP", "WIFE")
            else:
                self._writeln(3, "ADOP", "HUSB")

    def _attributes(self, person):
        """
        Write out the attributes to the GEDCOM file.

        Since we have already looked at nicknames when we generated the names,
        we filter them out here.

        We use the GEDCOM 5.5.1 FACT command to write out attributes not
        built in to GEDCOM.

        """

        # filter out the nicknames
        attr_list = [
            attr
            for attr in person.get_attribute_list()
            if attr.get_type() != AttributeType.NICKNAME
        ]

        for attr in attr_list:
            attr_type = int(attr.get_type())
            name = libgedcom.PERSONALCONSTANTATTRIBUTES.get(attr_type)
            key = attr.get_type().xml_str()
            value = attr.get_value().strip().replace("\r", " ")

            if key in ("AFN", "RFN", "REFN", "_UID", "_FSFTID"):
                self._writeln(1, key, value)
                continue

            if key == "Occupation":
                self._writeln(1, "OCCU", value)
                continue

            if key == "RESN":
                self._writeln(1, "RESN")
                continue

            if name and name.strip():
                self._writeln(1, name, value)
            elif value:
                self._writeln(1, "FACT", value)
                self._writeln(2, "TYPE", key)
            else:
                continue
            self._note_references(attr.get_note_list(), 2)
            self._source_references(attr.get_citation_list(), 2)

    def _source_references(self, citation_list, level):
        """
        Loop through the list of citation handles, writing the information
        to the file.
        """
        for citation_handle in citation_list:
            self._source_ref_record(level, citation_handle)

    def _addresses(self, person):
        """
        Write out the addresses associated with the person as RESI events.
        """
        for addr in person.get_address_list():
            self._writeln(1, "RESI")
            self._date(2, addr.get_date_object())
            self.__write_addr(2, addr)
            if addr.get_phone():
                self._writeln(2, "PHON", addr.get_phone())

            self._note_references(addr.get_note_list(), 2)
            self._source_references(addr.get_citation_list(), 2)

    def _photos(self, media_list, level):
        """
        Loop through the list of media objects, writing the information
        to the file.
        """
        for photo in media_list:
            self._photo(photo, level)

    def _child_families(self, person):
        """
        Write the Gramps ID as the XREF for each family in which the person
        is listed as a child.
        """

        # get the list of familes from the handle list
        family_list = [
            self.dbase.get_family_from_handle(hndl)
            for hndl in person.get_parent_family_handle_list()
        ]

        for family in family_list:
            if family:
                self._writeln(1, "FAMC", "@%s@" % family.get_gramps_id())
                for child in family.get_child_ref_list():
                    if child.get_reference_handle() == person.get_handle():
                        if (
                            child.frel == ChildRefType.ADOPTED
                            and child.mrel == ChildRefType.ADOPTED
                        ):
                            self._writeln(2, "PEDI adopted")
                        elif (
                            child.frel == ChildRefType.BIRTH
                            and child.mrel == ChildRefType.BIRTH
                        ):
                            self._writeln(2, "PEDI birth")
                        elif (
                            child.frel == ChildRefType.STEPCHILD
                            and child.mrel == ChildRefType.STEPCHILD
                        ):
                            self._writeln(2, "PEDI stepchild")
                        elif (
                            child.frel == ChildRefType.FOSTER
                            and child.mrel == ChildRefType.FOSTER
                        ):
                            self._writeln(2, "PEDI foster")
                        elif child.frel == child.mrel:
                            self._writeln(2, "PEDI %s" % child.frel.xml_str())
                        else:
                            self._writeln(
                                2,
                                "_FREL %s"
                                % PEDIGREE_TYPES.get(
                                    child.frel.value, child.frel.xml_str()
                                ),
                            )
                            self._writeln(
                                2,
                                "_MREL %s"
                                % PEDIGREE_TYPES.get(
                                    child.mrel.value, child.mrel.xml_str()
                                ),
                            )

    def _parent_families(self, person):
        """
        Write the Gramps ID as the XREF for each family in which the person
        is listed as a parent.
        """

        # get the list of familes from the handle list
        family_list = [
            self.dbase.get_family_from_handle(hndl)
            for hndl in person.get_family_handle_list()
        ]

        for family in family_list:
            if family:
                self._writeln(1, "FAMS", "@%s@" % family.get_gramps_id())

    def _person_sources(self, person):
        """
        Loop through the list of citations, writing the information
        to the file.
        """
        for citation_handle in person.get_citation_list():
            self._source_ref_record(1, citation_handle)

    def _url_list(self, obj, level):
        """
        For Person's FAX, PHON, EMAIL, WWW lines;
        n PHON <PHONE_NUMBER> {0:3}
        n EMAIL <ADDRESS_EMAIL> {0:3}
        n FAX <ADDRESS_FAX> {0:3}
        n WWW <ADDRESS_WEB_PAGE> {0:3}

        n OBJE {1:1}
        +1 FORM <MULTIMEDIA_FORMAT> {1:1}
        +1 TITL <DESCRIPTIVE_TITLE> {0:1}
        +1 FILE <MULTIMEDIA_FILE_REFERENCE> {1:1}
        +1 <<NOTE_STRUCTURE>> {0:M}
        """
        for url in obj.get_url_list():
            if url.get_type() == UrlType.EMAIL:
                self._writeln(level, "EMAIL", url.get_path())
            elif url.get_type() == UrlType.WEB_HOME:
                self._writeln(level, "WWW", url.get_path())
            elif url.get_type() == _("Phone"):
                self._writeln(level, "PHON", url.get_path())
            elif url.get_type() == _("FAX"):
                self._writeln(level, "FAX", url.get_path())
            else:
                self._writeln(level, "OBJE")
                self._writeln(level + 1, "FORM", "URL")
                if url.get_description():
                    self._writeln(level + 1, "TITL", url.get_description())
                if url.get_path():
                    self._writeln(level + 1, "FILE", url.get_path(), limit=255)

    def _families(self):
        """
        Write out the list of families, sorting by Gramps ID.
        """
        self.set_text(_("Writing families"))
        # generate a list of (GRAMPS_ID, HANDLE) pairs. This list
        # can then be sorted by the sort routine, which will use the
        # first value of the tuple as the sort key.
        sorted_list = sort_handles_by_id(
            self.dbase.get_family_handles(), self.dbase.get_family_from_handle
        )

        # loop through the sorted list, pulling of the handle. This list
        # has already been sorted by GRAMPS_ID
        for family_handle in [hndl[1] for hndl in sorted_list]:
            self.update()
            self._family(self.dbase.get_family_from_handle(family_handle))

    def _family(self, family):
        """
        n @<XREF:FAM>@ FAM {1:1}
        +1 RESN <RESTRICTION_NOTICE> {0:1)
        +1 <<FAMILY_EVENT_STRUCTURE>> {0:M}
        +1 HUSB @<XREF:INDI>@ {0:1}
        +1 WIFE @<XREF:INDI>@ {0:1}
        +1 CHIL @<XREF:INDI>@ {0:M}
        +1 NCHI <COUNT_OF_CHILDREN> {0:1}
        +1 SUBM @<XREF:SUBM>@ {0:M}
        +1 <<LDS_SPOUSE_SEALING>> {0:M}
        +1 REFN <USER_REFERENCE_NUMBER> {0:M}
        """
        if family is None:
            return
        gramps_id = family.get_gramps_id()

        self._writeln(0, "@%s@" % gramps_id, "FAM")

        self._family_reference("HUSB", family.get_father_handle())
        self._family_reference("WIFE", family.get_mother_handle())

        self._lds_ords(family, 1)
        self._family_events(family)
        self._family_attributes(family.get_attribute_list(), 1)
        self._family_child_list(family.get_child_ref_list())
        self._source_references(family.get_citation_list(), 1)
        self._photos(family.get_media_list(), 1)
        self._note_references(family.get_note_list(), 1)
        self._change(family.get_change_time(), 1)

    def _family_child_list(self, child_ref_list):
        """
        Write the child XREF values to the GEDCOM file.
        """
        child_list = [
            self.dbase.get_person_from_handle(cref.ref).get_gramps_id()
            for cref in child_ref_list
        ]

        for gid in child_list:
            if gid is None:
                continue
            self._writeln(1, "CHIL", "@%s@" % gid)

    def _family_reference(self, token, person_handle):
        """
        Write the family reference to the file.

        This is either 'WIFE' or 'HUSB'. As usual, we use the Gramps ID as the
        XREF value.

        """
        if person_handle:
            person = self.dbase.get_person_from_handle(person_handle)
            if person:
                self._writeln(1, token, "@%s@" % person.get_gramps_id())

    def _family_events(self, family):
        """
        Output the events associated with the family.

        Because all we have are event references, we have to extract the real
        event to discover the event type.

        """
        for event_ref in family.get_event_ref_list():
            event = self.dbase.get_event_from_handle(event_ref.ref)
            if event is None:
                continue
            self._process_family_event(event, event_ref)
            self._dump_event_stats(event, event_ref)

    def _process_family_event(self, event, event_ref):
        """
        Process a single family event.
        """
        etype = int(event.get_type())
        val = libgedcom.FAMILYCONSTANTEVENTS.get(etype)

        if val:
            if event_has_subordinate_data(event, event_ref):
                self._writeln(1, val)
            else:
                self._writeln(1, val, "Y")

            if event.get_type() == EventType.MARRIAGE:
                self._family_event_attrs(event.get_attribute_list(), 2)

            if event.get_description().strip() != "":
                self._writeln(2, "TYPE", event.get_description())
        else:
            descr = event.get_description()
            if descr:
                self._writeln(1, "EVEN", descr)
            else:
                self._writeln(1, "EVEN")
            the_type = event.get_type()
            if the_type:
                self._writeln(2, "TYPE", the_type.xml_str())

    def _family_event_attrs(self, attr_list, level):
        """
        Write the attributes associated with the family event.

        The only ones we really care about are FATHER_AGE and MOTHER_AGE which
        we translate to WIFE/HUSB AGE attributes.

        """
        for attr in attr_list:
            if attr.get_type() == AttributeType.FATHER_AGE:
                self._writeln(level, "HUSB")
                self._writeln(level + 1, "AGE", attr.get_value())
            elif attr.get_type() == AttributeType.MOTHER_AGE:
                self._writeln(level, "WIFE")
                self._writeln(level + 1, "AGE", attr.get_value())

    def _family_attributes(self, attr_list, level):
        """
        Write out the attributes associated with a family to the GEDCOM file.

        Since we have already looked at nicknames when we generated the names,
        we filter them out here.

        We use the GEDCOM 5.5.1 FACT command to write out attributes not
        built in to GEDCOM.

        """

        for attr in attr_list:
            attr_type = int(attr.get_type())
            name = libgedcom.FAMILYCONSTANTATTRIBUTES.get(attr_type)
            key = attr.get_type().xml_str()
            value = attr.get_value().replace("\r", " ")

            if key in ("AFN", "RFN", "REFN", "_UID"):
                self._writeln(1, key, value)
                continue

            if name and name.strip():
                self._writeln(1, name, value)
                continue
            else:
                self._writeln(1, "FACT", value)
                self._writeln(2, "TYPE", key)

            self._note_references(attr.get_note_list(), level + 1)
            self._source_references(attr.get_citation_list(), level + 1)

    def _sources(self):
        """
        Write out the list of sources, sorting by Gramps ID.
        """
        self.set_text(_("Writing sources"))
        sorted_list = sort_handles_by_id(
            self.dbase.get_source_handles(), self.dbase.get_source_from_handle
        )

        for source_id, handle in sorted_list:
            self.update()
            source = self.dbase.get_source_from_handle(handle)
            if source is None:
                continue
            self._writeln(0, "@%s@" % source_id, "SOUR")
            if source.get_title():
                self._writeln(1, "TITL", source.get_title())

            if source.get_author():
                self._writeln(1, "AUTH", source.get_author())

            if source.get_publication_info():
                self._writeln(1, "PUBL", source.get_publication_info())

            if source.get_abbreviation():
                self._writeln(1, "ABBR", source.get_abbreviation())

            self._photos(source.get_media_list(), 1)

            for reporef in source.get_reporef_list():
                self._reporef(reporef, 1)
                # break

            self._note_references(source.get_note_list(), 1)
            self._change(source.get_change_time(), 1)

            for srcattr in source.get_attribute_list():
                if str(srcattr.type) == "_APID":
                    self._writeln(1, "_APID", srcattr.value)
                    break

    def _notes(self):
        """
        Write out the list of notes, sorting by Gramps ID.
        """
        self.set_text(_("Writing notes"))
        note_cnt = 0
        sorted_list = sort_handles_by_id(
            self.dbase.get_note_handles(), self.dbase.get_note_from_handle
        )

        for note_handle in [hndl[1] for hndl in sorted_list]:
            # the following makes the progress bar a bit smoother
            if not note_cnt % NOTES_PER_PERSON:
                self.update()
            note_cnt += 1
            note = self.dbase.get_note_from_handle(note_handle)
            if note is None:
                continue
            self._note_record(note)

    def _note_record(self, note):
        """
        n @<XREF:NOTE>@ NOTE <SUBMITTER_TEXT> {1:1}
        +1 [ CONC | CONT] <SUBMITTER_TEXT> {0:M}
        +1 <<SOURCE_CITATION>> {0:M}
        +1 REFN <USER_REFERENCE_NUMBER> {0:M}
        +2 TYPE <USER_REFERENCE_TYPE> {0:1}
        +1 RIN <AUTOMATED_RECORD_ID> {0:1}
        +1 <<CHANGE_DATE>> {0:1}
        """
        if note:
            self._writeln(0, "@%s@" % note.get_gramps_id(), "NOTE " + note.get())

    def _repos(self):
        """
        Write out the list of repositories, sorting by Gramps ID.

        REPOSITORY_RECORD:=
        n @<XREF:REPO>@ REPO {1:1}
        +1 NAME <NAME_OF_REPOSITORY> {1:1}
        +1 <<ADDRESS_STRUCTURE>> {0:1}
        +1 <<NOTE_STRUCTURE>> {0:M}
        +1 REFN <USER_REFERENCE_NUMBER> {0:M}
        +2 TYPE <USER_REFERENCE_TYPE> {0:1}
        +1 RIN <AUTOMATED_RECORD_ID> {0:1}
        +1 <<CHANGE_DATE>> {0:1}
        """
        self.set_text(_("Writing repositories"))
        sorted_list = sort_handles_by_id(
            self.dbase.get_repository_handles(), self.dbase.get_repository_from_handle
        )

        # GEDCOM only allows for a single repository per source

        for repo_id, handle in sorted_list:
            self.update()
            repo = self.dbase.get_repository_from_handle(handle)
            if repo is None:
                continue
            self._writeln(0, "@%s@" % repo_id, "REPO")
            if repo.get_name():
                self._writeln(1, "NAME", repo.get_name())
            for addr in repo.get_address_list():
                self.__write_addr(1, addr)
                if addr.get_phone():
                    self._writeln(1, "PHON", addr.get_phone())
            for url in repo.get_url_list():
                if url.get_type() == UrlType.EMAIL:
                    self._writeln(1, "EMAIL", url.get_path())
                elif url.get_type() == UrlType.WEB_HOME:
                    self._writeln(1, "WWW", url.get_path())
                elif url.get_type() == _("FAX"):
                    self._writeln(1, "FAX", url.get_path())
            self._note_references(repo.get_note_list(), 1)

    def _reporef(self, reporef, level):
        """
        n REPO [ @XREF:REPO@ | <NULL>] {1:1}
        +1 <<NOTE_STRUCTURE>> {0:M}
        +1 CALN <SOURCE_CALL_NUMBER> {0:M}
        +2 MEDI <SOURCE_MEDIA_TYPE> {0:1}
        """

        if reporef.ref is None:
            return

        repo = self.dbase.get_repository_from_handle(reporef.ref)
        if repo is None:
            return

        repo_id = repo.get_gramps_id()

        self._writeln(level, "REPO", "@%s@" % repo_id)

        self._note_references(reporef.get_note_list(), level + 1)

        if reporef.get_call_number():
            self._writeln(level + 1, "CALN", reporef.get_call_number())
            if reporef.get_media_type():
                self._writeln(level + 2, "MEDI", reporef.get_media_type().xml_str())

    def _person_event_ref(self, key, event_ref):
        """
        Write out the BIRTH and DEATH events for the person.
        """
        if event_ref:
            event = self.dbase.get_event_from_handle(event_ref.ref)
            if event_has_subordinate_data(event, event_ref):
                self._writeln(1, key)
            else:
                self._writeln(1, key, "Y")
            if event.get_description().strip() != "":
                self._writeln(2, "TYPE", event.get_description())
            self._dump_event_stats(event, event_ref)

    def _change(self, timeval, level):
        """
        CHANGE_DATE:=
            n CHAN {1:1}
            +1 DATE <CHANGE_DATE> {1:1}
            +2 TIME <TIME_VALUE> {0:1}
            +1 <<NOTE_STRUCTURE>>          # not used
        """
        self._writeln(level, "CHAN")
        time_val = time.localtime(timeval)
        self._writeln(
            level + 1,
            "DATE",
            "%d %s %d" % (time_val[2], libgedcom.MONTH[time_val[1]], time_val[0]),
        )
        self._writeln(
            level + 2,
            "TIME",
            "%02d:%02d:%02d" % (time_val[3], time_val[4], time_val[5]),
        )

    def _dump_event_stats(self, event, event_ref):
        """
        Write the event details for the event, using the event and event
        reference information.

        GEDCOM does not make a distinction between the two.

        """
        dateobj = event.get_date_object()
        self._date(2, dateobj)
        if self._datewritten:
            # write out TIME if present
            times = [
                attr.get_value()
                for attr in event.get_attribute_list()
                if int(attr.get_type()) == AttributeType.TIME
            ]
            # Not legal, but inserted by PhpGedView
            if len(times) > 0:
                self._writeln(3, "TIME", times[0])

        place = None

        if event.get_place_handle():
            place = self.dbase.get_place_from_handle(event.get_place_handle())
            self._place(place, dateobj, 2)

        for attr in event.get_attribute_list():
            attr_type = attr.get_type()
            if attr_type == AttributeType.CAUSE:
                self._writeln(2, "CAUS", attr.get_value())
            elif attr_type == AttributeType.AGENCY:
                self._writeln(2, "AGNC", attr.get_value())
            elif attr_type == _("Phone"):
                self._writeln(2, "PHON", attr.get_value())
            elif attr_type == _("FAX"):
                self._writeln(2, "FAX", attr.get_value())
            elif attr_type == _("EMAIL"):
                self._writeln(2, "EMAIL", attr.get_value())
            elif attr_type == _("WWW"):
                self._writeln(2, "WWW", attr.get_value())

        for attr in event_ref.get_attribute_list():
            attr_type = attr.get_type()
            if attr_type == AttributeType.AGE:
                self._writeln(2, "AGE", attr.get_value())
            elif attr_type == AttributeType.FATHER_AGE:
                self._writeln(2, "HUSB")
                self._writeln(3, "AGE", attr.get_value())
            elif attr_type == AttributeType.MOTHER_AGE:
                self._writeln(2, "WIFE")
                self._writeln(3, "AGE", attr.get_value())

        self._note_references(event.get_note_list(), 2)
        self._note_references(event_ref.get_note_list(), 2)

        self._source_references(event.get_citation_list(), 2)
        self._source_references(event_ref.get_citation_list(), 2)

        self._photos(event.get_media_list(), 2)
        if place:
            self._photos(place.get_media_list(), 2)

    def write_ord(self, lds_ord, index):
        """
        LDS_INDIVIDUAL_ORDINANCE:=
        [
           n [ BAPL | CONL ] {1:1}
          +1 DATE <DATE_LDS_ORD> {0:1}
          +1 TEMP <TEMPLE_CODE> {0:1}
          +1 PLAC <PLACE_LIVING_ORDINANCE> {0:1}
          +1 STAT <LDS_BAPTISM_DATE_STATUS> {0:1}
            +2 DATE <CHANGE_DATE> {1:1}
          +1 <<NOTE_STRUCTURE>> {0:M}
          +1 <<SOURCE_CITATION>> {0:M} p.39
        |
           n ENDL {1:1}
          +1 DATE <DATE_LDS_ORD> {0:1}
          +1 TEMP <TEMPLE_CODE> {0:1}
          +1 PLAC <PLACE_LIVING_ORDINANCE> {0:1}
          +1 STAT <LDS_ENDOWMENT_DATE_STATUS> {0:1}
            +2 DATE <CHANGE_DATE> {1:1}
          +1 <<NOTE_STRUCTURE>> {0:M}
          +1 <<SOURCE_CITATION>> {0:M}
        |
           n SLGC {1:1}
          +1 DATE <DATE_LDS_ORD> {0:1}
          +1 TEMP <TEMPLE_CODE> {0:1}
          +1 PLAC <PLACE_LIVING_ORDINANCE> {0:1}
          +1 FAMC @<XREF:FAM>@ {1:1}
          +1 STAT <LDS_CHILD_SEALING_DATE_STATUS> {0:1}
            +2 DATE <CHANGE_DATE> {1:1}
          +1 <<NOTE_STRUCTURE>> {0:M}
          +1 <<SOURCE_CITATION>> {0:M}
        ]
        """

        self._writeln(index, LDS_ORD_NAME[lds_ord.get_type()])
        self._date(index + 1, lds_ord.get_date_object())
        if lds_ord.get_family_handle():
            family_handle = lds_ord.get_family_handle()
            family = self.dbase.get_family_from_handle(family_handle)
            if family:
                self._writeln(index + 1, "FAMC", "@%s@" % family.get_gramps_id())
        if lds_ord.get_temple():
            self._writeln(index + 1, "TEMP", lds_ord.get_temple())
        if lds_ord.get_place_handle():
            place = self.dbase.get_place_from_handle(lds_ord.get_place_handle())
            self._place(place, lds_ord.get_date_object(), 2)
        if lds_ord.get_status() != LdsOrd.STATUS_NONE:
            self._writeln(2, "STAT", LDS_STATUS[lds_ord.get_status()])

        self._note_references(lds_ord.get_note_list(), index + 1)
        self._source_references(lds_ord.get_citation_list(), index + 1)

    def _date(self, level, date):
        """
        Write the 'DATE' GEDCOM token, along with the date in GEDCOM's
        expected format.
        """
        self._datewritten = True
        start = date.get_start_date()
        if start != Date.EMPTY:
            cal = date.get_calendar()
            mod = date.get_modifier()
            quality = None if mod else date.get_quality()
            if mod == Date.MOD_SPAN:
                val = "FROM %s TO %s" % (
                    libgedcom.make_gedcom_date(start, cal, mod, None),
                    libgedcom.make_gedcom_date(date.get_stop_date(), cal, mod, None),
                )
            elif mod == Date.MOD_RANGE:
                val = "BET %s AND %s" % (
                    libgedcom.make_gedcom_date(start, cal, mod, None),
                    libgedcom.make_gedcom_date(date.get_stop_date(), cal, mod, None),
                )
            else:
                val = libgedcom.make_gedcom_date(start, cal, mod, quality)
            self._writeln(level, "DATE", val)
        elif date.get_text():
            self._writeln(level, "DATE", date.get_text())
        else:
            self._datewritten = False

    def _person_name(self, name, attr_nick):
        """
        n NAME <NAME_PERSONAL> {1:1}
        +1 NPFX <NAME_PIECE_PREFIX> {0:1}
        +1 GIVN <NAME_PIECE_GIVEN> {0:1}
        +1 NICK <NAME_PIECE_NICKNAME> {0:1}
        +1 SPFX <NAME_PIECE_SURNAME_PREFIX {0:1}
        +1 SURN <NAME_PIECE_SURNAME> {0:1}
        +1 NSFX <NAME_PIECE_SUFFIX> {0:1}
        +1 <<SOURCE_CITATION>> {0:M}
        +1 <<NOTE_STRUCTURE>> {0:M}
        """
        gedcom_name = name.get_gedcom_name()

        firstname = name.get_first_name().strip()
        surns = []
        surprefix = ""
        for surn in name.get_surname_list():
            surns.append(surn.get_surname().replace("/", "?"))
            if surn.get_connector():
                # we store connector with the surname
                surns[-1] = surns[-1] + " " + surn.get_connector()
        surname = ", ".join(surns)
        if name.get_surname_list():
            # GEDCOM only supports a single surname prefix
            surn = name.get_surname_list()[0]
            surprefix = surn.get_prefix().replace("/", "?")
        suffix = name.get_suffix()
        title = name.get_title()
        nick = name.get_nick_name()
        call = name.get_call_name()
        if nick.strip() == "":
            nick = attr_nick

        self._writeln(1, "NAME", gedcom_name)
        if int(name.get_type()) == NameType.BIRTH:
            self._writeln(2, "TYPE", "birth")
        elif int(name.get_type()) == NameType.MARRIED:
            self._writeln(2, "TYPE", "married")
        elif int(name.get_type()) == NameType.AKA:
            self._writeln(2, "TYPE", "aka")
        else:
            self._writeln(2, "TYPE", name.get_type().xml_str())

        if firstname:
            self._writeln(2, "GIVN", firstname)
        if surprefix:
            self._writeln(2, "SPFX", surprefix)
        if surname:
            self._writeln(2, "SURN", surname)
        if call:
            self._writeln(2, "_RUFNAME", call)
        if name.get_suffix():
            self._writeln(2, "NSFX", suffix)
        if name.get_title():
            self._writeln(2, "NPFX", title)
        if nick:
            self._writeln(2, "NICK", nick)

        self._source_references(name.get_citation_list(), 2)
        self._note_references(name.get_note_list(), 2)

    def _source_ref_record(self, level, citation_handle):
        """
        n SOUR @<XREF:SOUR>@ /* pointer to source record */ {1:1}
        +1 PAGE <WHERE_WITHIN_SOURCE> {0:1}
        +1 EVEN <EVENT_TYPE_CITED_FROM> {0:1}
        +2 ROLE <ROLE_IN_EVENT> {0:1}
        +1 DATA {0:1}
        +2 DATE <ENTRY_RECORDING_DATE> {0:1}
        +2 TEXT <TEXT_FROM_SOURCE> {0:M}
        +3 [ CONC | CONT ] <TEXT_FROM_SOURCE> {0:M}
        +1 QUAY <CERTAINTY_ASSESSMENT> {0:1}
        +1 <<MULTIMEDIA_LINK>> {0:M} ,*
        +1 <<NOTE_STRUCTURE>> {0:M}
        """

        citation = self.dbase.get_citation_from_handle(citation_handle)
        if citation is None:  # removed by proxy
            return

        src_handle = citation.get_reference_handle()
        if src_handle is None:
            return

        src = self.dbase.get_source_from_handle(src_handle)
        if src is None:
            return

        # Reference to the source
        self._writeln(level, "SOUR", "@%s@" % src.get_gramps_id())
        if citation.get_page() != "":
            # PAGE <WHERE_WITHIN_SOURCE> can not have CONC lines.
            # WHERE_WITHIN_SOURCE:= {Size=1:248}
            # Maximize line to 248 and set limit to 248, for no line split
            self._writeln(level + 1, "PAGE", citation.get_page()[0:248], limit=248)

        conf = min(citation.get_confidence_level(), Citation.CONF_VERY_HIGH)
        if conf != Citation.CONF_NORMAL and conf != -1:
            self._writeln(level + 1, "QUAY", QUALITY_MAP[conf])

        if not citation.get_date_object().is_empty():
            self._writeln(level + 1, "DATA")
            self._date(level + 2, citation.get_date_object())

        if len(citation.get_note_list()) > 0:
            note_list = [
                self.dbase.get_note_from_handle(h) for h in citation.get_note_list()
            ]
            note_list = [n for n in note_list if n.get_type() == NoteType.SOURCE_TEXT]

            if note_list:
                ref_text = note_list[0].get()
            else:
                ref_text = ""

            if ref_text != "" and citation.get_date_object().is_empty():
                self._writeln(level + 1, "DATA")
            if ref_text != "":
                self._writeln(level + 2, "TEXT", ref_text)

            note_list = [
                self.dbase.get_note_from_handle(h) for h in citation.get_note_list()
            ]
            note_list = [
                n.handle
                for n in note_list
                if n and n.get_type() != NoteType.SOURCE_TEXT
            ]
            self._note_references(note_list, level + 1)

        self._photos(citation.get_media_list(), level + 1)

        even = None
        for srcattr in citation.get_attribute_list():
            if str(srcattr.type) == "EVEN":
                even = srcattr.value
                self._writeln(level + 1, "EVEN", even)
                break
        if even:
            for srcattr in citation.get_attribute_list():
                if str(srcattr.type) == "EVEN:ROLE":
                    self._writeln(level + 2, "ROLE", srcattr.value)
                    break

        for srcattr in citation.get_attribute_list():
            if str(srcattr.type) == "_APID":
                self._writeln(level + 1, "_APID", srcattr.value)
                break

    def _photo(self, photo, level):
        """
        n OBJE @<XREF:OBJE>@ {1:1}
        """
        photo_obj_id = photo.get_reference_handle()
        photo_obj = self.dbase.get_media_from_handle(photo_obj_id)
        if photo_obj and self.include_media:
            # if not os.path.isfile(path):
            # return
            self._writeln(level, "OBJE @%s@" % photo_obj.get_gramps_id())

    def _all_media(self):
        """
        Write out the list of media, sorting by Gramps ID.
        """
        if not self.include_media:
            return
        self.set_text(_("Writing media"))
        # generate a list of (GRAMPS_ID, HANDLE) pairs. This list
        # can then be sorted by the sort routine, which will use the
        # first value of the tuple as the sort key.
        sorted_list = sort_handles_by_id(
            self.dbase.get_media_handles(), self.dbase.get_media_from_handle
        )

        # loop through the sorted list, pulling of the handle. This list
        # has already been sorted by GRAMPS_ID
        for media_handle in [hndl[1] for hndl in sorted_list]:
            self.update()
            self._media(self.dbase.get_media_from_handle(media_handle))

    def _media(self, media):
        """
        n @XREF:OBJE@ OBJE {1:1}
        +1 FILE <MULTIMEDIA_FILE_REFN> {1:M}
        +2 FORM <MULTIMEDIA_FORMAT> {1:1}
        +3 TYPE <SOURCE_MEDIA_TYPE> {0:1}
        +2 TITL <DESCRIPTIVE_TITLE> {0:1} p.48
        +1 REFN <USER_REFERENCE_NUMBER> {0:M}
        +2 TYPE <USER_REFERENCE_TYPE> {0:1}
        +1 RIN <AUTOMATED_RECORD_ID> {0:1}
        +1 <<NOTE_STRUCTURE>> {0:M}
        +1 <<SOURCE_CITATION>> {0:M}
        +1 <<CHANGE_DATE>> {0:1}
        """
        if media is None:
            return
        gramps_id = media.get_gramps_id()

        self._writeln(0, "@%s@" % gramps_id, "OBJE")
        form = os.path.splitext(media.get_path())[1][1:]
        path = self.media_paths[media.get_handle()]
        self._writeln(1, "FILE", path, limit=255)
        if form:
            self._writeln(2, "FORM", form)
        self._writeln(2, "TITL", media.get_description())

        for attr in media.get_attribute_list():
            key = str(attr.get_type())
            value = attr.get_value().replace("\r", " ")
            if key in ("RIN", "RFN", "REFN"):
                self._writeln(1, key, value)
                continue
        self._note_references(media.get_note_list(), 1)
        self._source_references(media.get_citation_list(), 1)
        self._change(media.get_change_time(), 1)

    def _place(self, place, dateobj, level):
        """
        PLACE_STRUCTURE:=
            n PLAC <PLACE_NAME> {1:1}
            +1 FORM <PLACE_HIERARCHY> {0:1}
            +1 FONE <PLACE_PHONETIC_VARIATION> {0:M}  # not used
            +2 TYPE <PHONETIC_TYPE> {1:1}
            +1 ROMN <PLACE_ROMANIZED_VARIATION> {0:M} # not used
            +2 TYPE <ROMANIZED_TYPE> {1:1}
            +1 MAP {0:1}
            +2 LATI <PLACE_LATITUDE> {1:1}
            +2 LONG <PLACE_LONGITUDE> {1:1}
            +1 <<NOTE_STRUCTURE>> {0:M}
        """
        if place is None:
            return
        place_name = _pd.display(self.dbase, place, dateobj)
        self._writeln(level, "PLAC", place_name.replace("\r", " "), limit=120)
        longitude = place.get_longitude()
        latitude = place.get_latitude()
        if longitude and latitude:
            latitude, longitude = conv_lat_lon(latitude, longitude, "GEDCOM")
        if longitude and latitude:
            self._writeln(level + 1, "MAP")
            self._writeln(level + 2, "LATI", latitude)
            self._writeln(level + 2, "LONG", longitude)
        self._note_references(place.get_note_list(), level + 1)

    def __write_addr(self, level, addr):
        """
        n ADDR <ADDRESS_LINE> {0:1}
        +1 CONT <ADDRESS_LINE> {0:M}
        +1 ADR1 <ADDRESS_LINE1> {0:1}  (Street)
        +1 ADR2 <ADDRESS_LINE2> {0:1}  (Locality)
        +1 CITY <ADDRESS_CITY> {0:1}
        +1 STAE <ADDRESS_STATE> {0:1}
        +1 POST <ADDRESS_POSTAL_CODE> {0:1}
        +1 CTRY <ADDRESS_COUNTRY> {0:1}

        This is done along the lines suggested by Tamura Jones in
        https://www.tamurajones.net/GEDCOMADDR.xhtml as a result of bug 6382.
        "GEDCOM writers should always use the structured address format,
        and it use it for all addresses, including the submitter address and
        their own corporate address." "Vendors that want their product to pass
        even the strictest GEDCOM validation, should include export to the old
        free-form format..." [This goes on to say the free-form should be an
        option, but we have not made it an option in Gramps].

        @param level: The level number for the ADDR tag
        @type level: Integer
        @param addr: The location or address
        @type addr: [a super-type of] LocationBase
        """
        addr_lines = addr.get_address_lines()
        if addr_lines:
            self._writeln(level, "ADDR", addr_lines[0])
            for line in addr_lines[1:]:
                self._writeln(level + 1, "CONT", line)

            if addr.get_street():
                self._writeln(level + 1, "ADR1", addr.get_street())
            if addr.get_locality():
                self._writeln(level + 1, "ADR2", addr.get_locality())
            if addr.get_city():
                self._writeln(level + 1, "CITY", addr.get_city())
            if addr.get_state():
                self._writeln(level + 1, "STAE", addr.get_state())
            if addr.get_postal_code():
                self._writeln(level + 1, "POST", addr.get_postal_code())
            if addr.get_country():
                self._writeln(level + 1, "CTRY", addr.get_country())


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
def verify_companion_files(
    gedcom_path: str, companion_path: str
) -> Generator[dict[str, str | int], None, dict[str, bool | list[str]]]:
    """Stream-check GEDCOM, manifest media and recovery archive without extraction.

    Progress dictionaries are yielded between bounded reads. The generator's
    return value contains ``complete``, ``checked`` and ``errors``; closing it
    cancels open file and archive readers without changing any export files.
    """
    checked: list[str] = []
    errors: list[str] = []

    def read_file(
        path: str,
    ) -> Generator[dict[str, str | int], None, tuple[int, str]]:
        digest = hashlib.sha256()
        size = 0
        with open(path, "rb") as stream:
            while True:
                block = stream.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
                size += len(block)
                yield {"state": "progress", "path": path, "bytes": size}
        return size, digest.hexdigest()

    gedcom_path = os.path.abspath(gedcom_path)
    companion_path = os.path.abspath(companion_path)
    yield {"state": "checking", "path": gedcom_path}
    try:
        yield from read_file(gedcom_path)
        checked.append(gedcom_path)
    except (OSError, ValueError) as error:
        errors.append("%s: %s" % (gedcom_path, str(error) or type(error).__name__))

    manifest_path = os.path.join(companion_path, "manifest.json")
    manifest: list[dict[str, str | int]] = []
    yield {"state": "checking", "path": manifest_path}
    try:
        if os.path.getsize(manifest_path) > 8 * 1024 * 1024:
            raise ValueError("manifest exceeds the 8 MiB safety limit")
        with open(manifest_path, encoding="utf-8") as stream:
            manifest_value = json.load(stream)
        if not isinstance(manifest_value, list):
            raise ValueError("manifest root must be a list")
        manifest = manifest_value
        checked.append(manifest_path)
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as error:
        errors.append("%s: %s" % (manifest_path, str(error) or type(error).__name__))

    expected_archive_members = {"data.gramps"}
    seen_media: set[str] = set()
    if not errors or manifest:
        for entry in manifest:
            if not isinstance(entry, dict):
                errors.append("%s: each media entry must be an object" % manifest_path)
                continue
            relative = entry.get("path")
            expected_hash = entry.get("sha256")
            expected_size = entry.get("size")
            if (
                not isinstance(relative, str)
                or relative.startswith(("/", "\\"))
                or "\\" in relative
                or any(part in ("", ".", "..") for part in relative.split("/"))
                or not isinstance(expected_hash, str)
                or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
                or not isinstance(expected_size, int)
                or isinstance(expected_size, bool)
                or expected_size < 0
                or relative in seen_media
            ):
                errors.append(
                    "%s: invalid or duplicate media manifest entry" % manifest_path
                )
                continue
            seen_media.add(relative)
            expected_archive_members.add(relative)
            path = os.path.join(companion_path, *relative.split("/"))
            yield {"state": "checking", "path": path}
            try:
                root = os.path.realpath(companion_path)
                resolved = os.path.realpath(path)
                if os.path.commonpath((root, resolved)) != root:
                    raise ValueError("media path escapes the companion folder")
                size, digest = yield from read_file(path)
                if size != expected_size:
                    raise ValueError("size does not match manifest")
                if digest != expected_hash:
                    raise ValueError("SHA-256 does not match manifest")
                checked.append(path)
            except (OSError, ValueError) as error:
                errors.append("%s: %s" % (path, str(error) or type(error).__name__))

    recovery_path = os.path.join(companion_path, "restore.gpkg")
    yield {"state": "checking", "path": recovery_path}
    try:
        with tarfile.open(recovery_path, "r:gz") as archive:
            found: set[str] = set()
            for member in archive:
                name = member.name
                if name in found:
                    errors.append(
                        "%s: duplicate archive member %s" % (recovery_path, name)
                    )
                    continue
                if not member.isfile():
                    errors.append(
                        "%s: non-regular archive member %s" % (recovery_path, name)
                    )
                    continue
                found.add(name)
                source = archive.extractfile(member)
                if source is None:
                    errors.append(
                        "%s: cannot read archive member %s" % (recovery_path, name)
                    )
                    continue
                with source:
                    while True:
                        block = source.read(1024 * 1024)
                        if not block:
                            break
                        yield {
                            "state": "progress",
                            "path": recovery_path,
                            "bytes": len(block),
                        }
            missing = expected_archive_members - found
            if missing:
                errors.append(
                    "%s: missing archive members %s"
                    % (recovery_path, ", ".join(sorted(missing)))
                )
            unexpected = found - expected_archive_members
            if unexpected:
                errors.append(
                    "%s: unexpected archive members %s"
                    % (recovery_path, ", ".join(sorted(unexpected)))
                )
        checked.append(recovery_path)
    except (OSError, EOFError, tarfile.TarError, ValueError, zlib.error) as error:
        errors.append("%s: %s" % (recovery_path, str(error) or type(error).__name__))

    return {"complete": not errors, "checked": checked, "errors": errors}


def export_data(
    database: DbReadBase,
    filename: str,
    user: UserBase,
    option_box: WriterOptionBox | None = None,
) -> bool:
    """
    External interface used to register with the plugin system.

    :param database: Source family tree.
    :param filename: Destination GEDCOM filename.
    :param user: Export progress and error interface.
    :param option_box: Optional privacy and selection controls.
    :returns: True only if the complete export succeeds.
    """
    ret = False
    try:
        ged_write = GedcomWriter(database, user, option_box)
        ret = ged_write.write_gedcom_file(filename)
    except IOError as msg:
        msg2 = _("Could not create %s") % filename
        user.notify_error(msg2, str(msg))
    except DatabaseError as msg:
        user.notify_db_error("%s\n%s" % (_("GEDCOM Export failed"), str(msg)))
    return ret


def export_bundle_data(
    database: DbReadBase,
    filename: str,
    user: UserBase,
    option_box: WriterOptionBox | None = None,
) -> bool:
    """Export GEDCOM, media and native recovery data as one ZIP file.

    :param database: Source family tree.
    :param filename: Destination ZIP filename.
    :param user: Export progress and error interface.
    :param option_box: Optional privacy, selection and media controls.
    :returns: True only if the complete ZIP succeeds.
    """
    try:
        writer = GedcomWriter(database, user, option_box)
        return writer.write_gedcom_bundle(filename)
    except IOError as error:
        user.notify_error(_("Could not create %s") % filename, str(error))
    except DatabaseError as error:
        user.notify_db_error("%s\n%s" % (_("GEDCOM Export failed"), str(error)))
    return False
