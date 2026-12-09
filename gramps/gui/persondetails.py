#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Open exact Person-owned details without depending on a navigation view."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import Person
from gramps.gen.types import PersonHandle
from gramps.gui.editors import EditPerson
from gramps.gui.editors.displaytabs.namemodel import NameModel
from gramps.gui.mediaattachments import attachment_edit_error

_ = glocale.translation.gettext
PERSON_DETAIL_GETTERS = {
    "attr_list": "get_attribute_list",
    "addr_list": "get_address_list",
    "web_list": "get_url_list",
    "person_ref_list": "get_person_ref_list",
    "lds_list": "get_lds_ord_list",
}


# -------------------------------------------------------------------------
# PersonDetailTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class PersonDetailTarget:
    """Bind a secondary object to its full ordered native Person detail list."""

    owner_handle: PersonHandle
    tab: str
    index: int
    values: tuple[Any, ...]


def person_detail_objects(person: Person, tab: str) -> list[Any]:
    """Use the actual objects behind the original Person editor tabs."""
    if tab == "name_list":
        return [person.get_primary_name(), *person.get_alternate_names()]
    return getattr(person, PERSON_DETAIL_GETTERS[tab])()


def person_detail_snapshot(person: Person, tab: str) -> tuple[Any, ...]:
    """Keep equal-looking details separate and detach all their evidence fields."""
    return tuple(
        deepcopy(item.serialize()) for item in person_detail_objects(person, tab)
    )


def edit_person_detail(
    manager: Any,
    database: DbReadBase,
    target: PersonDetailTarget,
    action: str = "edit",
) -> str:
    """Select an exact native row by payload identity before staging its action."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    methods = {
        "edit": "edit_button_clicked",
        "promote": "name_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    if (
        target.tab not in ("name_list", *PERSON_DETAIL_GETTERS)
        or action not in methods
        or (target.tab == "name_list" and target.index == 0 and action != "edit")
        or (action == "promote" and target.tab != "name_list")
    ):
        return _("This Person detail action is unavailable.")
    try:
        person = database.get_person_from_handle(target.owner_handle)
    except HandleError:
        person = None
    if (
        person is None
        or person_detail_snapshot(person, target.tab) != target.values
        or not 0 <= target.index < len(target.values)
    ):
        return _("This detail has changed or is unavailable. Refresh the reading.")
    try:
        editor = EditPerson(manager.dbstate, manager.uistate, [], person)
    except WindowActiveError:
        return _("Finish the open Person editor before editing this detail.")
    section = getattr(editor, target.tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if person_detail_snapshot(editor.obj, target.tab) != target.values:
        return _("The details changed. Select the detail in the open Person editor.")
    detail = person_detail_objects(editor.obj, target.tab)[target.index]
    group = NameModel.DEFINDEX if target.index == 0 else NameModel.ALTINDEX
    paths = []

    def cb_match(model: Any, path: Gtk.TreePath, iterator: Gtk.TreeIter) -> bool:
        """Match the native object rather than a sorted visual row number."""
        payload = model.get_value(iterator, section._HANDLE_COL)
        if target.tab == "name_list":
            matches = payload[0] == group and payload[1] is detail
        else:
            matches = payload is detail
        if matches:
            paths.append(path.copy())
        return False

    section.tree.get_model().foreach(cb_match)
    if len(paths) == 1:
        section.tree.expand_to_path(paths[0])
        selection = section.tree.get_selection()
        selection.unselect_all()
        selection.select_path(paths[0])
        selected = section.get_selected()
        if target.tab == "name_list":
            selected = selected[1] if selected and selected[0] == group else None
        if selected is detail and selected.serialize() == target.values[target.index]:
            section.tree.scroll_to_cell(paths[0])
            getattr(section, methods[action])(None)
            return ""
    return _("Select the detail in the open Person editor to continue.")
