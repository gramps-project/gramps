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

"""Keep native media attachments distinct from their reusable Media records."""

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
    Citation,
    DNAMatch,
    DNATest,
    Event,
    Family,
    Person,
    Place,
    Source,
)
from gramps.gen.types import AnyHandle
from gramps.gui.editors import EDITORS

_ = glocale.translation.gettext
MediaOwner = Person | Family | Event | Place | Source | Citation | DNATest | DNAMatch
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
GALLERY_TABS = {
    "Person": "gallery_tab",
    "Family": "gallery_tab",
    "Event": "gallery_list",
    "Place": "gallery_tab",
    "Source": "gallery_tab",
    "Citation": "gallery_tab",
    "DNATest": "gallery_list",
    "DNAMatch": "gallery_list",
}


# -------------------------------------------------------------------------
# MediaAttachmentTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class MediaAttachmentTarget:
    """Capture the entire ordered owner list, retaining equal-looking attachments."""

    kind: str
    owner_handle: AnyHandle
    index: int
    references: tuple[Any, ...]


def media_reference_snapshot(record: MediaOwner) -> tuple[Any, ...]:
    """Detach every reference field and nested evidence before offering an action."""
    return tuple(
        deepcopy(reference.serialize()) for reference in record.get_media_list()
    )


def attachment_edit_error(manager: Any, database: DbReadBase) -> str:
    """Keep native editing bound to the open writable tree and idle application."""
    if (
        manager.dbstate.db is not database
        or not manager.dbstate.is_open()
        or not database.is_open()
    ):
        return _("The original family tree is no longer open.")
    if database.readonly:
        return _("This family tree is read-only.")
    if not manager.hpane.get_sensitive():
        return _("Wait for the current operation to finish.")
    return ""


def read_media_owner(
    database: DbReadBase, kind: str, handle: AnyHandle
) -> MediaOwner | None:
    """Re-read a supported native owner without guessing an editor or attachment tab."""
    if kind not in GALLERY_TABS or not handle:
        return None
    try:
        return database.method("get_%s_from_handle", kind)(handle)
    except HandleError:
        return None


def add_media_attachment(
    manager: Any, database: DbReadBase, kind: str, handle: AnyHandle, reuse: bool
) -> str:
    """Create or reuse media through the native owner's Gallery and separate saves."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    record = read_media_owner(database, kind, handle)
    if record is None:
        return _("The attachment owner is unavailable. Refresh the record.")
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _("Finish the open owner editor before adding a media attachment.")
    section = getattr(editor, GALLERY_TABS[kind])
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if reuse:
        section.share_button_clicked(None)
    else:
        section.add_button_clicked(None)
    return ""


def edit_media_attachment(
    manager: Any,
    database: DbReadBase,
    target: MediaAttachmentTarget,
    action: str = "edit",
) -> str:
    """Stage exact reference editing, removal or ordering in the native Gallery."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    methods = {
        "edit": "edit_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    if action not in methods:
        return _("This media attachment action is unavailable.")
    record = read_media_owner(database, target.kind, target.owner_handle)
    if (
        record is None
        or media_reference_snapshot(record) != target.references
        or not 0 <= target.index < len(target.references)
    ):
        return _(
            "This media attachment has changed or is unavailable. Refresh the record."
        )
    if action == "edit":
        try:
            media = database.get_media_from_handle(
                record.get_media_list()[target.index].ref
            )
        except HandleError:
            media = None
        if media is None:
            return _(
                "The linked media record is unavailable. Its attachment details are retained."
            )
    try:
        editor = EDITORS[target.kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _("Finish the open owner editor before editing this media attachment.")
    section = getattr(editor, GALLERY_TABS[target.kind])
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    references = section.get_data()
    if (
        attachment_edit_error(manager, database)
        or tuple(reference.serialize() for reference in references) != target.references
    ):
        return _("The attachment list changed. Select it in the open owner editor.")
    reference = references[target.index]
    model = section.iconlist.get_model()
    paths = [row.path for row in model if row[2] is reference]
    if len(paths) == 1:
        section.iconlist.unselect_all()
        section.iconlist.select_path(paths[0])
        selected = section.get_selected()
        if (
            selected is reference
            and selected.serialize() == target.references[target.index]
        ):
            section.iconlist.scroll_to_path(paths[0], False, 0.0, 0.0)
            getattr(section, methods[action])(None)
            return ""
    return _("Select the attachment in the open owner editor to continue.")


def media_attachment_controls(
    manager: Any, database: DbReadBase, target: MediaAttachmentTarget
) -> Gtk.FlowBox:
    """Keep exact reference actions reusable across native Media owner inspectors."""
    from gramps.gui.evidenceinspector import action_button

    controls = Gtk.FlowBox()
    controls.set_selection_mode(Gtk.SelectionMode.NONE)
    controls.set_column_spacing(8)
    controls.set_row_spacing(6)
    for label, action, unavailable in (
        (_("Edit attachment"), "edit", False),
        (_("Remove from record"), "remove", False),
        (_("Move earlier"), "up", target.index == 0),
        (_("Move later"), "down", target.index == len(target.references) - 1),
    ):
        control = action_button(
            label,
            partial(edit_media_attachment, manager, database, target, action),
            database.readonly or unavailable,
        )
        control.get_children()[0].get_accessible().set_name(
            _("%(action)s: media attachment %(position)d on %(kind)s")
            % {"action": label, "position": target.index + 1, "kind": _(target.kind)}
        )
        controls.add(control)
    return controls


def media_attachment_panel(
    record: MediaOwner, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Show each reference's full metadata and native create, reuse and edit routes."""
    from gramps.gui.eventinspector import event_attributes, event_field, event_label
    from gramps.gui.evidenceinspector import action_button

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    kind = record.__class__.__name__
    database = manager.dbstate.db if manager is not None else None
    if manager is not None and database is not None:
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_column_spacing(8)
        actions.set_row_spacing(6)
        for title, reuse in ((_("New media"), False), (_("Use existing media"), True)):
            actions.add(
                action_button(
                    title,
                    partial(
                        add_media_attachment,
                        manager,
                        database,
                        kind,
                        record.handle,
                        reuse,
                    ),
                    database.readonly,
                )
            )
        box.pack_start(actions, False, False, 0)
        box.pack_start(
            event_label(
                _(
                    "Attachment changes are saved with their owning record. "
                    "Shared Media changes are saved separately and affect every "
                    "record that uses it."
                )
            ),
            False,
            False,
            0,
        )
    snapshot = media_reference_snapshot(record)
    for index, reference in enumerate(record.get_media_list(), 1):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("gramps-person-card")
        card.pack_start(
            event_label(_("Media reference %d") % index, True, False), False, False, 0
        )
        card.pack_start(
            (
                links([("Media", reference.ref)])
                if reference.ref
                else event_label(_("No media record assigned"))
            ),
            False,
            False,
            0,
        )
        if reference.get_privacy():
            card.pack_start(event_label(_("Private media reference")), False, False, 0)
        rectangle = reference.get_rectangle()
        region = (
            _("Whole image")
            if rectangle is None
            else _(
                "Left %(left)s%%, top %(top)s%%, right %(right)s%%, bottom %(bottom)s%%"
            )
            % dict(zip(("left", "top", "right", "bottom"), rectangle))
        )
        card.pack_start(event_field(_("Image region"), region), False, False, 0)
        for title, linked_kind, handles in (
            (_("Reference citations"), "Citation", reference.get_citation_list()),
            (_("Reference notes"), "Note", reference.get_note_list()),
        ):
            card.pack_start(event_label(title, True, False), False, False, 0)
            card.pack_start(
                links([(linked_kind, handle) for handle in handles]), False, False, 0
            )
        card.pack_start(
            event_attributes(reference.get_attribute_list(), links), False, False, 0
        )
        if manager is not None and database is not None:
            target = MediaAttachmentTarget(kind, record.handle, index - 1, snapshot)
            card.pack_start(
                media_attachment_controls(manager, database, target), False, False, 0
            )
        box.pack_start(card, False, False, 0)
    if not record.get_media_list():
        box.pack_start(event_label(_("No media references recorded")), False, False, 0)
    return box
