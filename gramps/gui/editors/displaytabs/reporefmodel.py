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
#
# Gramps classes
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# RepoRefModel
#
# -------------------------------------------------------------------------
class RepoRefModel(Gtk.ListStore):
    def __init__(self, ref_list, db):
        Gtk.ListStore.__init__(self, str, str, str, str, bool, object)
        self.db = db
        for ref in ref_list:
            try:
                repo = self.db.get_repository_from_handle(ref.ref)
            except HandleError:
                repo = None
            self.append(
                row=[
                    repo.gramps_id if repo else ref.ref,
                    repo.name if repo else _("Unavailable repository"),
                    ref.call_number,
                    str(repo.get_type()) if repo else "",
                    ref.get_privacy(),
                    ref,
                ]
            )
