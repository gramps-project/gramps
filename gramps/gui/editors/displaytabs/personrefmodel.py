#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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
#
# Gramps classes
#
# -------------------------------------------------------------------------
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# PersonRefModel
#
# -------------------------------------------------------------------------
class PersonRefModel(Gtk.ListStore):
    def __init__(self, obj_list, db):
        Gtk.ListStore.__init__(self, str, str, str, bool, bool, object)
        self.db = db
        for obj in obj_list:
            try:
                p = self.db.get_person_from_handle(obj.ref)
            except HandleError:
                p = None
            if p:
                data = [
                    name_displayer.display(p),
                    p.gramps_id,
                    obj.rel,
                    obj.has_citations(),
                    obj.get_privacy(),
                    obj,
                ]
            else:
                data = [
                    _("Unavailable person"),
                    obj.ref,
                    obj.rel,
                    obj.has_citations(),
                    obj.get_privacy(),
                    obj,
                ]
            self.append(row=data)
