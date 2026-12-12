#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2004-2007  Donald N. Allingham
# Copyright (C) 2013       Vassilii Khachaturov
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

# Written by Alex Roitman

# -------------------------------------------------------------------------
#
# Standard Python Modules
#
# -------------------------------------------------------------------------
import os
import time
import logging
import re
import stat
import sys
import tempfile
from xml.parsers.expat import ParserCreate, ExpatError

try:
    import fcntl

    USE_LOCK = True
except ImportError:
    USE_LOCK = False

from .const import USER_DATA, GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
GRAMPS_FILENAME = os.path.join(USER_DATA, "recent-files-gramps.xml")
MAX_GRAMPS_ITEMS = 10
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _cdata(text: str) -> str:
    """Encode a name or path losslessly, or abort before replacing the list."""
    if _INVALID_XML.search(text):
        raise OSError(_("The recent tree list contains invalid XML characters."))
    return text.replace("]]>", "]]]]><![CDATA[>").replace("\r", "]]>&#13;<![CDATA[")


# -------------------------------------------------------------------------
#
# RecentItem
#
# -------------------------------------------------------------------------
class RecentItem:
    """
    Interface to a single Gramps recent-items item
    """

    def __init__(self, p: str = "", n: str = "", t: int = 0) -> None:
        """Retain the tree directory, display name and last use time."""
        self.path = p
        self.name = n
        self.time = t

    def set_path(self, val: str) -> None:
        """
        Set the file path.
        """
        self.path = val

    def get_path(self) -> str:
        """
        Get the file path.
        """
        return self.path

    def set_name(self, val: str) -> None:
        """
        Set the file name.
        """
        self.name = val

    def get_name(self) -> str:
        """
        Get the file name.
        """
        return self.name

    def set_time(self, val: int | str) -> None:
        """
        Set the file timestamp.
        """
        self.time = int(val)

    def get_time(self) -> int:
        """
        Get the file timestamp.
        """
        return self.time

    def __eq__(self, other_item):
        return self.time == other_item.time

    def __ne__(self, other_item):
        return self.time != other_item.time

    def __lt__(self, other_item):
        return self.time < other_item.time

    def __gt__(self, other_item):
        return self.time > other_item.time

    def __le__(self, other_item):
        return self.time <= other_item.time

    def __ge__(self, other_item):
        return self.time >= other_item.time


# -------------------------------------------------------------------------
#
# RecentFiles
#
# -------------------------------------------------------------------------
class RecentFiles:
    """
    Interface to a RecentFiles collection
    """

    def __init__(self) -> None:
        """Read the current profile's recent tree list."""
        gramps_parser = RecentParser()
        self.gramps_recent_files = gramps_parser.get()

    def add(self, item2add: RecentItem) -> None:
        """
        Add a file to the recent files list.
        """
        for index, item in enumerate(self.gramps_recent_files):
            if item.get_path() == item2add.get_path():
                item.set_time(item2add.get_time())
                item2add = self.gramps_recent_files.pop(index)
                break
        self.gramps_recent_files.insert(0, item2add)

    def rename_filename(self, filename: str, new_filename: str) -> bool:
        """
        Rename a file in the recent files list and report whether it existed.
        """
        for recent_file in self.gramps_recent_files:
            if recent_file.get_name() == filename:
                recent_file.set_name(new_filename)
                return True
        return False

    def remove_filename(self, filename: str) -> None:
        """
        Remove a file from the recent files list.
        """
        for index, recent_file in enumerate(self.gramps_recent_files):
            if recent_file.get_name() == filename:
                self.gramps_recent_files.pop(index)
                return

    def check_if_recent(self, filename: str) -> bool:
        """
        Check if a file is present in the recent files list.
        """
        return any(
            filename == recent_file.get_name()
            for recent_file in self.gramps_recent_files
        )

    def save(self) -> tuple[bool, str]:
        """
        Attempt saving into XML and return an error without hiding failure.
        The trick is not to fail under any circumstances.
        """
        fname = os.path.expanduser(GRAMPS_FILENAME)
        try:
            self.do_save(fname)
        except IOError as err:
            logging.warning(
                _("Unable to save list of recent DBs file {fname}: {error}").format(
                    fname=fname, error=err
                )
            )
            return False, str(err)
        return True, ""

    def do_save(self, fname: str) -> None:
        """
        Atomically save the recent tree list, preserving the previous XML on error.
        """
        temporary_path = None
        lock_file = None
        try:
            directory = os.path.dirname(os.path.abspath(fname))
            lock_file = open(fname + ".lock", "a+b")
            if sys.platform != "win32" and USE_LOCK:
                fcntl.lockf(lock_file, fcntl.LOCK_EX)
            try:
                original_mode = stat.S_IMODE(os.stat(fname).st_mode)
            except FileNotFoundError:
                original_mode = None
            temporary_fd, temporary_path = tempfile.mkstemp(
                prefix=f".{os.path.basename(fname)}.", suffix=".tmp", dir=directory
            )
            with os.fdopen(temporary_fd, "w", encoding="utf8") as xml_file:
                xml_file.write('<?xml version="1.0" encoding="utf-8"?>\n')
                xml_file.write("<RecentFiles>\n")
                for item in self.gramps_recent_files[:MAX_GRAMPS_ITEMS]:
                    xml_file.write("  <RecentItem>\n")
                    xml_file.write(
                        "    <Path><![CDATA[%s]]></Path>\n" % _cdata(item.get_path())
                    )
                    xml_file.write(
                        "    <Name><![CDATA[%s]]></Name>\n" % _cdata(item.get_name())
                    )
                    xml_file.write("    <Timestamp>%d</Timestamp>\n" % item.get_time())
                    xml_file.write("  </RecentItem>\n")
                xml_file.write("</RecentFiles>\n")
                xml_file.flush()
                os.fsync(xml_file.fileno())
            if original_mode is not None:
                os.chmod(temporary_path, original_mode)
            os.replace(temporary_path, fname)
            temporary_path = None
        finally:
            if lock_file is not None:
                lock_file.close()
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass


# -------------------------------------------------------------------------
#
# RecentParser
#
# -------------------------------------------------------------------------
class RecentParser:
    """
    Parsing class for the RecentFiles collection.
    """

    def __init__(self) -> None:
        """Keep only completed entries that point to existing directories."""
        self.recent_files: list[RecentItem] = []
        self.tlist: list[str] = []
        self.item: RecentItem | None = None

        fname = os.path.expanduser(GRAMPS_FILENAME)
        if not os.path.exists(fname):
            return  # it's the first time gramps has ever been run

        try:
            with open(fname, "rb") as xml_file:
                if sys.platform != "win32" and USE_LOCK:
                    fcntl.lockf(xml_file, fcntl.LOCK_SH)

                parser = ParserCreate()
                parser.StartElementHandler = self.start_element
                parser.EndElementHandler = self.end_element
                parser.CharacterDataHandler = self.characters
                parser.ParseFile(xml_file)
            # all advisory locks on a file are released on close
        except IOError as err:
            logging.warning(
                _("Unable to open list of recent DBs file {fname}: {error}").format(
                    fname=fname, error=err
                )
            )
        except ExpatError as err:
            logging.error(
                _(
                    "Error parsing list of recent DBs from file {fname}: "
                    "{error}.\nThis might indicate a damage to your files.\n"
                    "If you're sure there is no problem with other files, "
                    "delete it, and restart Gramps."
                ).format(fname=fname, error=err)
            )

    def get(self) -> list[RecentItem]:
        """
        Return a list of recent files.
        """
        return self.recent_files

    def start_element(self, tag: str, attrs: dict[str, str]) -> None:
        """
        Handler for XML start element.
        """
        self.tlist = []
        if tag == "RecentItem":
            self.item = RecentItem()

    def end_element(self, tag: str) -> None:
        """
        Handler for XML end element.
        """
        if self.item is None:
            return
        text = "".join(self.tlist)
        if tag == "RecentItem":
            if os.path.isdir(self.item.get_path()):
                self.recent_files.append(self.item)
            self.item = None
        elif tag == "Path":
            self.item.set_path(text)
        elif tag == "Name":
            self.item.set_name(text)
        elif tag == "Timestamp":
            try:
                self.item.set_time(text)
            except ValueError:
                self.item.set_time(0)

    def characters(self, data: str) -> None:
        """
        Handler for XML character data.
        """
        self.tlist.append(data)


# -------------------------------------------------------------------------
#
# Helper functions
#
# -------------------------------------------------------------------------
def recent_files(filename: str, name: str) -> None:
    """
    Add an entry to the Gramps recent items list.
    """
    the_time = int(time.time())
    gramps_rf = RecentFiles()
    gramps_item = RecentItem(p=filename, n=name, t=the_time)
    gramps_rf.add(gramps_item)
    gramps_rf.save()


def remove_filename(filename: str) -> None:
    """
    Remove an entry from the Gramps recent items list.
    """
    gramps_rf = RecentFiles()
    gramps_rf.remove_filename(filename)
    gramps_rf.save()


def rename_filename(filename: str, new_filename: str) -> tuple[bool, str]:
    """
    Rename an entry in the Gramps recent items list.
    """
    gramps_rf = RecentFiles()
    if not gramps_rf.rename_filename(filename, new_filename):
        return True, ""
    return gramps_rf.save()


def check_if_recent(filename: str) -> bool:
    """
    Check if an entry is present in Gramps recent items list.
    """
    gramps_rf = RecentFiles()
    return gramps_rf.check_if_recent(filename)
