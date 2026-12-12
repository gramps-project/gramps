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
"""Dispatch exact native contact, ordinance and retained-location maintenance."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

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
from gramps.gen.lib import DNAMatch, Family, Place, Repository
from gramps.gen.types import AnyHandle
from gramps.gui.editors import EDITORS
from gramps.gui.mediaattachments import attachment_edit_error

_ = glocale.translation.gettext
DetailOwner = DNAMatch | Family | Place | Repository
DetailAction = Literal["add", "edit", "remove", "up", "down"]
DETAIL_TABS = {
    ("Repository", "addresses"): ("get_address_list", "addr_tab", 10),
    ("Repository", "websites"): ("get_url_list", "url_tab", 4),
    ("Place", "websites"): ("get_url_list", "web_list", 4),
    ("Place", "locations"): ("get_alternate_locations", "loc_list", 6),
    ("Family", "ordinances"): ("get_lds_ord_list", "lds_embed", 7),
    ("DNAMatch", "segments"): ("get_segment_list", "segment_list", 7),
    ("DNAMatch", "predictions"): (
        "get_predicted_relationship_list",
        "predicted_relationship_list",
        6,
    ),
    ("DNAMatch", "ancestors"): ("get_shared_ancestor_list", "shared_ancestor_list", 4),
}
DETAIL_METHODS = {
    "add": "add_button_clicked",
    "edit": "edit_button_clicked",
    "remove": "del_button_clicked",
    "up": "up_button_clicked",
    "down": "down_button_clicked",
}


# -------------------------------------------------------------------------
# RecordDetailTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class RecordDetailTarget:
    """Capture the full ordered list and true position of an individually owned detail."""

    kind: str
    owner_handle: AnyHandle
    category: str
    index: int
    values: tuple[Any, ...]


def detail_snapshot(record: DetailOwner, category: str) -> tuple[Any, ...]:
    """Detach every saved field without deduplicating equal-looking details."""
    getter = DETAIL_TABS[(record.__class__.__name__, category)][0]
    return tuple(deepcopy(item.serialize()) for item in getattr(record, getter)())


def maintain_record_detail(
    manager: Any,
    database: DbReadBase,
    kind: str,
    handle: AnyHandle,
    category: str,
    action: DetailAction,
    target: RecordDetailTarget | None = None,
) -> str:
    """Stage the selected native action in its owner editor after exact revalidation."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    mapping = DETAIL_TABS.get((kind, category))
    if mapping is None or action not in DETAIL_METHODS or not handle:
        return _("This detail action is unavailable for the selected record.")
    try:
        record = database.method("get_%s_from_handle", kind)(handle)
    except HandleError:
        record = None
    if record is None:
        return _("The detail owner is unavailable. Refresh the record.")
    getter, tab, column = mapping
    details = getattr(record, getter)()
    if target is not None and (
        (target.kind, target.owner_handle, target.category) != (kind, handle, category)
        or detail_snapshot(record, category) != target.values
        or not 0 <= target.index < len(target.values)
    ):
        return _("This detail list changed or is unavailable. Refresh the record.")
    if category == "locations" and not details:
        return _("This Place no longer has retained alternative locations.")
    if action != "add" and target is None:
        return _("Select a recorded detail before choosing this action.")
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _("Finish the open owner editor before changing its details.")
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if action == "add":
        section.add_button_clicked(None)
        return ""
    assert target is not None
    details = section.get_data()
    if tuple(item.serialize() for item in details) != target.values:
        return _("The detail list changed. Select it in the open owner editor.")
    detail = details[target.index]
    paths = [row.path for row in section.model if row[column] is detail]
    if len(paths) == 1:
        selection = section.tree.get_selection()
        selection.unselect_all()
        selection.select_path(paths[0])
        if section.get_selected() is detail:
            section.tree.scroll_to_cell(paths[0])
            getattr(section, DETAIL_METHODS[action])(None)
            return ""
    return _("Select the detail in the open owner editor to continue.")


def detail_controls(
    manager: Any,
    database: DbReadBase,
    target: RecordDetailTarget,
    description: str,
) -> Gtk.FlowBox:
    """Offer explicit edit, removal and stored-order changes for the captured detail."""
    from gramps.gui.evidenceinspector import action_button

    controls = Gtk.FlowBox()
    controls.set_selection_mode(Gtk.SelectionMode.NONE)
    controls.set_column_spacing(8)
    controls.set_row_spacing(6)
    actions: tuple[tuple[str, DetailAction, bool], ...] = (
        (_("Edit detail"), "edit", False),
        (_("Remove from owner"), "remove", False),
        (_("Move earlier"), "up", target.index == 0),
        (_("Move later"), "down", target.index == len(target.values) - 1),
    )
    for title, action, unavailable in actions:
        control = action_button(
            title,
            partial(
                maintain_record_detail,
                manager,
                database,
                target.kind,
                target.owner_handle,
                target.category,
                action,
                target,
            ),
            database.readonly or unavailable,
        )
        control.get_children()[0].get_accessible().set_name(
            _("%(action)s: %(detail)s") % {"action": title, "detail": description}
        )
        controls.add(control)
    return controls
