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
"""Keep native record tag membership separate from shared tag priority changes."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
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
    Media,
    Note,
    Person,
    Place,
    Repository,
    Source,
)
from gramps.gen.types import AnyHandle, TagHandle
from gramps.gui.editors import EDITORS
from gramps.gui.mediaattachments import attachment_edit_error

_ = glocale.translation.gettext
TagOwner = (
    Person
    | Family
    | Event
    | Place
    | Media
    | Source
    | Citation
    | Repository
    | Note
    | DNATest
    | DNAMatch
)
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
TAG_MONITORS = {
    "Person": "tags",
    "Family": "tags",
    "Event": "tags",
    "Place": "tags",
    "Media": "tags",
    "Source": "tags",
    "Citation": "tags2",
    "Repository": "tags",
    "Note": "tags",
    "DNATest": "tags",
    "DNAMatch": "tags",
}


def edit_record_tags(
    manager: Any,
    database: DbReadBase,
    kind: str,
    handle: AnyHandle,
    snapshot: tuple[TagHandle, ...],
) -> str:
    """Stage membership in the fresh native owner without saving global tag changes."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if kind not in TAG_MONITORS or not handle:
        return _("Tag assignment is unavailable for this record.")
    try:
        record = database.method("get_%s_from_handle", kind)(handle)
    except HandleError:
        record = None
    if record is None or tuple(record.get_tag_list()) != snapshot:
        return _("The record or its assigned tags changed. Refresh the record.")
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _("Finish the open owner editor before changing its tags.")
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if tuple(editor.obj.get_tag_list()) != snapshot:
        return _("The tag list changed. Select the tags in the open owner editor.")
    return getattr(editor, TAG_MONITORS[kind]).edit_tags()


def manage_shared_tags(manager: Any, database: DbReadBase) -> str:
    """Open native global tag management with its separate saves and priority order."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    tags = getattr(manager, "tags", None)
    if tags is None or tags.db is not database:
        return _("Native tag management is unavailable for this family tree.")
    try:
        tags.cb_organize_tags()
    except WindowActiveError:
        return _("Finish the open tag-management window before opening another.")
    return ""


def record_tag_panel(
    record: TagOwner, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Show all recorded tag assignments with native membership and priority actions."""
    from gramps.gui.evidenceinspector import action_button, evidence_label

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    page.pack_start(evidence_label(_("Tags"), True), False, False, 0)
    snapshot = tuple(record.get_tag_list())
    if snapshot:
        for index, handle in enumerate(snapshot, 1):
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            row.pack_start(
                evidence_label(_("Tag assignment %d") % index), False, False, 0
            )
            row.pack_start(links([("Tag", handle)]), False, False, 0)
            page.pack_start(row, False, False, 0)
    else:
        page.pack_start(evidence_label(_("No tags assigned")), False, False, 0)
    if manager is not None:
        database = manager.dbstate.db
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        controls.add(
            action_button(
                _("Assign or remove tags"),
                lambda: edit_record_tags(
                    manager,
                    database,
                    record.__class__.__name__,
                    record.handle,
                    snapshot,
                ),
                database.readonly,
            )
        )
        controls.add(
            action_button(
                _("Manage tags and priority"),
                lambda: manage_shared_tags(manager, database),
                database.readonly,
            )
        )
        page.pack_start(controls, False, False, 0)
        page.pack_start(
            evidence_label(
                _(
                    "Assignment changes stay in the owner editor until Save. Tag names, "
                    "colours and priority are shared changes with separate saves; cancelling "
                    "the owner does not undo them."
                )
            ),
            False,
            False,
            0,
        )
    return page
