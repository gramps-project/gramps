#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010       Nick Hall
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


from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gi.repository import Gtk
    from gramps.gen.dbstate import DbState
    from .displaystate import DisplayState


# -------------------------------------------------------------------------
#
# BaseSidebar class
#
# -------------------------------------------------------------------------
class BaseSidebar:
    """
    The base class for all sidebar plugins.
    """

    def __init__(self, dbstate: DbState, uistate: DisplayState) -> None:
        """Initialise the sidebar for this database and display."""
        raise NotImplementedError

    def get_top(self) -> Gtk.Widget:
        """
        Return the top container widget for the GUI.
        """
        raise NotImplementedError

    def view_changed(self, cat_num: int | None, view_num: int | None) -> None:
        """
        Called when the active view is changed.
        """
        raise NotImplementedError

    def active(self, cat_num: int | None, view_num: int | None) -> None:
        """
        Called when the sidebar is made visible.
        """
        pass

    def inactive(self) -> None:
        """
        Called when the sidebar is hidden.
        """
        pass
