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
"""Keep native record attributes independently owned and exactly editable."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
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
from gramps.gen.lib import (
    Attribute,
    Citation,
    DNAMatch,
    DNATest,
    Event,
    Family,
    Media,
    Source,
)
from gramps.gen.lib.dnaattr import DNAAttribute
from gramps.gen.types import AnyHandle
from gramps.gui.editors import EDITORS
from gramps.gui.mediaattachments import attachment_edit_error

_ = glocale.translation.gettext
AttributeOwner = Family | Event | Media | Source | Citation | DNATest | DNAMatch
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
ATTRIBUTE_TABS = {
    "Family": ("attr_list", 4),
    "Event": ("attr_list", 4),
    "Media": ("attr_tab", 4),
    "Source": ("attr_tab", 3),
    "Citation": ("attr_tab", 3),
    "DNATest": ("attr_list", 3),
    "DNAMatch": ("attr_list", 3),
}


# -------------------------------------------------------------------------
# RecordAttributeTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class RecordAttributeTarget:
    """Bind an attribute to its original tree, owner and full ordered detail list."""

    kind: str
    owner_handle: AnyHandle
    index: int
    values: tuple[Any, ...]


def attribute_snapshot(record: AttributeOwner) -> tuple[Any, ...]:
    """Retain complete serialised attributes, including each supported evidence field."""
    return tuple(deepcopy(item.serialize()) for item in record.get_attribute_list())


def edit_record_attribute(
    manager: Any,
    database: DbReadBase,
    kind: str,
    handle: AnyHandle,
    target: RecordAttributeTarget | None = None,
    action: str = "edit",
) -> str:
    """Stage exact attribute maintenance in the native owner's real tab and model."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    methods = {
        "edit": "edit_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    if kind not in ATTRIBUTE_TABS or not handle or action not in (*methods, "manage"):
        return _("Attributes are unavailable for this record type.")
    if target is None and action not in ("edit", "manage"):
        return _("Select a recorded attribute before choosing this action.")
    try:
        record = database.method("get_%s_from_handle", kind)(handle)
    except HandleError:
        record = None
    if record is None:
        return _("The attribute owner is unavailable. Refresh the record.")
    if target is not None and (
        kind != target.kind
        or handle != target.owner_handle
        or attribute_snapshot(record) != target.values
        or not 0 <= target.index < len(target.values)
    ):
        return _("This attribute changed or is unavailable. Refresh the record.")
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _("Finish the open owner editor before changing its attributes.")
    tab, column = ATTRIBUTE_TABS[kind]
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if action == "manage":
        return ""
    if target is None:
        section.add_button_clicked(None)
        return ""
    attributes = section.get_data()
    if tuple(item.serialize() for item in attributes) != target.values:
        return _("The attribute list changed. Select it in the open owner editor.")
    attribute = attributes[target.index]
    paths = [row.path for row in section.model if row[column] is attribute]
    if len(paths) == 1:
        selection = section.tree.get_selection()
        selection.unselect_all()
        selection.select_path(paths[0])
        if section.get_selected() is attribute:
            section.tree.scroll_to_cell(paths[0])
            getattr(section, methods[action])(None)
            return ""
    return _("Select the attribute in the open owner editor to continue.")


def record_attribute_panel(
    record: AttributeOwner, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Render every attribute and only the evidence supported by its native type."""
    from gramps.gui.eventinspector import event_evidence, event_field, event_label
    from gramps.gui.evidenceinspector import action_button, evidence_card

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    kind = record.__class__.__name__
    database = manager.dbstate.db if manager is not None else None
    if manager is not None and database is not None:
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        for label, action in (
            (_("Add attribute"), "edit"),
            (_("Manage attributes"), "manage"),
        ):
            controls.add(
                action_button(
                    label,
                    partial(
                        edit_record_attribute,
                        manager,
                        database,
                        kind,
                        record.handle,
                        action=action,
                    ),
                    database.readonly,
                )
            )
        page.pack_start(controls, False, False, 0)
        page.pack_start(
            event_label(
                _(
                    "Attribute changes are saved with their owning record. "
                    "Shared citations and notes have separate saves."
                )
            ),
            False,
            False,
            0,
        )
    snapshot = attribute_snapshot(record)
    for index, attribute in enumerate(record.get_attribute_list(), 1):
        card = evidence_card(_("Attribute %d") % index)
        card.pack_start(
            event_field(
                str(attribute.get_type()), attribute.get_value(), title_selectable=True
            ),
            False,
            False,
            0,
        )
        if attribute.get_privacy():
            card.pack_start(event_label(_("Private attribute")), False, False, 0)
        if isinstance(attribute, (Attribute, DNAAttribute)):
            card.pack_start(event_evidence(attribute, links), False, False, 0)
        if manager is not None and database is not None:
            target = RecordAttributeTarget(kind, record.handle, index - 1, snapshot)
            controls = Gtk.FlowBox()
            controls.set_selection_mode(Gtk.SelectionMode.NONE)
            controls.set_column_spacing(8)
            controls.set_row_spacing(6)
            for label, action, unavailable in (
                (_("Edit this attribute"), "edit", False),
                (_("Remove from record"), "remove", False),
                (_("Move earlier"), "up", index == 1),
                (_("Move later"), "down", index == len(snapshot)),
            ):
                control = action_button(
                    label,
                    partial(
                        edit_record_attribute,
                        manager,
                        database,
                        kind,
                        record.handle,
                        target,
                        action,
                    ),
                    database.readonly or unavailable,
                )
                control.get_children()[0].get_accessible().set_name(
                    _("%(action)s: attribute %(number)d on this record")
                    % {"action": label, "number": index}
                )
                controls.add(control)
            card.pack_start(controls, False, False, 0)
        page.pack_start(card, False, False, 0)
    if not record.get_attribute_list():
        page.pack_start(event_label(_("No attributes recorded")), False, False, 0)
    return page
