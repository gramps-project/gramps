#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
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

# -------------------------------------------------------------------------
#
# GTK libraries
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# NoteModel
#
# -------------------------------------------------------------------------
class NoteModel(Gtk.ListStore):
    def __init__(self, note_list, db):
        Gtk.ListStore.__init__(self, str, str, bool, str, int)
        self.db = db
        for index, handle in enumerate(note_list):
            try:
                note = self.db.get_note_from_handle(handle)
            except HandleError:
                note = None
            if note is None:
                self.append(row=[_("Unavailable note"), handle, False, handle, index])
                continue
            text = note.get_preview()
            self.append(
                row=[
                    str(note.get_type()),
                    text,
                    note.get_privacy(),
                    handle,
                    index,
                ]
            )
