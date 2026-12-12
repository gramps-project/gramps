#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2001-2006  Donald N. Allingham
# Copyright (C) 2009       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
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

import os
from gi.repository import Gtk

from gramps.gen.constfunc import get_curr_dir
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gui.dialog import choose_destination

_ = glocale.translation.gettext


class FileEntry(Gtk.Box):
    """A widget that allows the user to select a file from the file system"""

    def __init__(
        self, defname: str, title: str, parent: Gtk.Window | None = None
    ) -> None:
        """Create a labelled destination entry and keyboard-accessible chooser."""
        Gtk.Box.__init__(self)

        self.title = title
        self.parent = parent
        self.entry = Gtk.Entry()
        self.set_filename(defname)
        self.set_spacing(6)
        self.set_homogeneous(False)
        self.button = Gtk.Button()
        image = Gtk.Image()
        image.set_from_icon_name("document-open", Gtk.IconSize.BUTTON)
        self.button.add(image)
        self.button.set_size_request(44, 44)
        self.button.connect("clicked", self.cb_select_file)
        self.set_directory_entry(False)
        self.pack_start(self.entry, True, True, 0)
        self.pack_end(self.button, False, False, 0)

    def cb_select_file(self, button: Gtk.Button) -> None:
        """Start from the current text, including edits made since the last choice."""
        path = choose_destination(
            self.parent, self.title, self.entry.get_text(), self.dir
        )
        if path:
            self.set_filename(path)

    def set_filename(self, path: str) -> None:
        """Set the currently selected dialog."""
        if not path:
            return
        if not os.path.dirname(path):
            path = os.path.join(get_curr_dir(), path)
        self.entry.set_text(path)

    def get_full_path(self, val: object) -> str:
        """Get the full path of the currently selected file."""
        return str(self.entry.get_text())

    def set_directory_entry(self, opt: bool) -> None:
        """
        Configure the FileEntry to either select a directory or a file.
        Set it to True to select a directory.
        Set it to False to select a file.
        """
        self.dir = opt
        label = _("Choose report folder") if opt else _("Choose report file")
        self.entry.get_accessible().set_name(
            _("Report folder") if opt else _("Report filename")
        )
        self.button.get_accessible().set_name(label)
        self.button.set_tooltip_text(label)
