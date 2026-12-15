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
"""Attach shared native research questions through their selected record owners."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
import logging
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
from gramps.gen.lib import Note, NoteType
from gramps.gen.types import AnyHandle, NoteHandle
from gramps.gui.editors import EDITORS, EditNote
from gramps.gui.evidenceinspector import EVIDENCE_TABS, evidence_label
from gramps.gui.mediaattachments import attachment_edit_error
from gramps.gui.selectors import SelectorFactory

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def attach_question_to_record(
    manager: Any, database: DbReadBase, handle: NoteHandle, snapshot: Any, kind: str
) -> str:
    """Stage an exact shared To Do note on a freshly selected native record owner."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    tab = EVIDENCE_TABS.get(kind, {}).get("Note")
    if tab is None:
        return _("Research questions cannot be attached to this record type.")
    try:
        note = database.get_note_from_handle(handle)
    except HandleError:
        note = None
    if note is None or note.get_type() != NoteType.TODO or note.serialize() != snapshot:
        return _("The research question changed or is unavailable. Refresh the desk.")
    selected = SelectorFactory(kind)(manager.dbstate, manager.uistate).run()
    if selected is None:
        return ""
    if isinstance(selected, list):
        return _("Select a single record for this research question.")
    owner_snapshot = deepcopy(selected.serialize())
    error = attachment_edit_error(manager, database)
    if error:
        return error
    try:
        note = database.get_note_from_handle(handle)
        owner = database.method("get_%s_from_handle", kind)(selected.handle)
    except HandleError:
        note, owner = None, None
    if note is None or note.serialize() != snapshot:
        return _("The research question changed during selection. Refresh the desk.")
    if owner is None or owner.serialize() != owner_snapshot:
        return _("The selected record changed or is unavailable. Select it again.")
    notes = tuple(owner.get_note_list())
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], owner)
    except WindowActiveError:
        return _("Finish the open owner editor before attaching this question.")
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if tuple(section.get_data()) != notes:
        return _("The owner's note list changed. Continue in the open owner editor.")
    section.capture_append(section.add_callback)(note)
    return _(
        "Review the attachment in the open owner editor, then save the owner to keep it."
    )


def create_question_for_record(manager: Any, database: DbReadBase, kind: str) -> str:
    """Create a shared To Do Note with an explicit staged native owner attachment."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    tab = EVIDENCE_TABS.get(kind, {}).get("Note")
    if tab is None:
        return _("Research questions cannot be attached to this record type.")
    selected = SelectorFactory(kind)(manager.dbstate, manager.uistate).run()
    if selected is None:
        return ""
    if isinstance(selected, list):
        return _("Select a single record for this research question.")
    snapshot = deepcopy(selected.serialize())
    error = attachment_edit_error(manager, database)
    if error:
        return error
    try:
        owner = database.method("get_%s_from_handle", kind)(selected.handle)
    except HandleError:
        owner = None
    if owner is None or owner.serialize() != snapshot:
        return _("The selected record changed or is unavailable. Select it again.")
    notes = tuple(owner.get_note_list())
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], owner)
    except WindowActiveError:
        return _("Finish the open owner editor before creating its research question.")
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if tuple(section.get_data()) != notes:
        return _("The owner's note list changed. Continue in the open owner editor.")
    note = Note()
    note.set_type(NoteType.TODO)
    try:
        EditNote(
            manager.dbstate,
            manager.uistate,
            editor.track,
            note,
            section.capture_append(section.add_callback),
            extratype=[NoteType.TODO],
        )
    except WindowActiveError:
        return _("Finish the open Note editor before creating this question.")
    return _(
        "Finish the Note editor, then save the owner to keep its attachment. "
        "A separately saved Note remains if the owner is cancelled."
    )


def question_owner_choices(
    manager: Any, database: DbReadBase, note: Note | None
) -> Gtk.Box:
    """Offer explicit native owner choices for creating or reusing a question."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    status = evidence_label("")
    status.set_no_show_all(True)
    live = True

    def cb_destroy(widget: Gtk.Widget) -> None:
        """Retire feedback when its row is rebuilt during an owner workflow."""
        nonlocal live
        live = False

    box.connect("destroy", cb_destroy)
    menu = Gtk.MenuButton(
        label=(
            _("Attach question to a record") if note else _("New question for a record")
        )
    )
    menu.get_accessible().set_name(
        _("Attach research question %s to a record") % note.get_gramps_id()
        if note
        else _("Create a research question for a selected record")
    )
    menu.set_sensitive(not database.readonly)
    popover = Gtk.Popover.new(menu)
    choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    choices.set_border_width(8)
    snapshot = deepcopy(note.serialize()) if note else None

    def cb_attach(button: Gtk.Button, kind: str) -> None:
        """Close the choice menu before opening the selected native owner workflow."""
        popover.popdown()
        try:
            message = (
                attach_question_to_record(
                    manager, database, note.handle, snapshot, kind
                )
                if note
                else create_question_for_record(manager, database, kind)
            )
        except Exception as error:
            LOG.exception("Could not open research question owner workflow %s", kind)
            message = _("Could not open the question workflow: %s") % (
                str(error) or type(error).__name__
            )
        if live:
            status.set_text(message)
            status.set_visible(bool(message))

    for kind, tabs in EVIDENCE_TABS.items():
        if "Note" not in tabs:
            continue
        button = Gtk.Button(
            label=((_("Attach to %s") if note else _("New question for %s")) % _(kind))
        )
        button.connect("clicked", cb_attach, kind)
        choices.pack_start(button, False, False, 0)
    popover.add(choices)
    menu.set_popover(popover)
    choices.show_all()
    box.pack_start(menu, False, False, 0)
    box.pack_start(status, False, False, 0)
    return box


def question_attachment_choices(
    manager: Any, database: DbReadBase, note: Note
) -> Gtk.Box:
    """Offer reuse of this exact shared question on another selected native owner."""
    return question_owner_choices(manager, database, note)


def new_question_choices(manager: Any, database: DbReadBase) -> Gtk.Box:
    """Keep standalone creation separate from explicit record-owned question entry."""
    return question_owner_choices(manager, database, None)


def question_context_panel(
    manager: Any,
    database: DbReadBase,
    note: Note,
    links: Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget],
) -> Gtk.Expander:
    """Read bounded primary-record contexts only when the question is expanded."""
    expander = Gtk.Expander(label=_("Linked record contexts"))
    snapshot = deepcopy(note.serialize())

    def cb_contexts(widget: Gtk.Expander, property_name: Any) -> None:
        """Distinguish direct attachments from references inside another record."""
        if not widget.get_expanded() or widget.get_child() is not None:
            return
        if manager.dbstate.db is not database or not database.is_open():
            widget.add(evidence_label(_("The original family tree is no longer open.")))
            widget.show_all()
            return
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        seen: set[tuple[str, AnyHandle]] = set()
        try:
            current = database.get_note_from_handle(note.handle)
            if current is None or current.serialize() != snapshot:
                widget.add(
                    evidence_label(
                        _(
                            "The research question changed or is unavailable. Refresh the desk."
                        )
                    )
                )
                widget.show_all()
                return
            for kind, handle in database.find_backlink_handles(note.handle):
                if (kind, handle) in seen:
                    continue
                if len(seen) == 8:
                    content.pack_start(
                        evidence_label(
                            _(
                                "More contexts are available in the question's Used by page."
                            )
                        ),
                        False,
                        False,
                        0,
                    )
                    break
                seen.add((kind, handle))
                try:
                    owner = database.method("get_%s_from_handle", kind)(handle)
                except HandleError:
                    owner = None
                if owner is None:
                    text = _("Linked record unavailable: %s") % handle
                else:
                    notes: list[NoteHandle] = getattr(owner, "get_note_list", list)()
                    count = notes.count(note.handle)
                    text = (
                        glocale.translation.ngettext(
                            "%d direct Note attachment",
                            "%d direct Note attachments",
                            count,
                        )
                        % count
                        if count
                        else _("Reference inside this record or its details")
                    )
                row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                row.pack_start(links([(kind, handle)]), False, False, 0)
                row.pack_start(evidence_label(text), False, False, 0)
                content.pack_start(row, False, False, 0)
        except NotImplementedError:
            content.pack_start(
                evidence_label(
                    _("Linked-record contexts are unavailable for this database view.")
                ),
                False,
                False,
                0,
            )
        except Exception as error:
            content.pack_start(
                evidence_label(
                    _("Some linked-record contexts could not be read: %s")
                    % (str(error) or type(error).__name__)
                ),
                False,
                False,
                0,
            )
        else:
            if not seen:
                content.pack_start(
                    evidence_label(
                        _(
                            "This question has no linked record context. Attach it to a record to retain that context."
                        )
                    ),
                    False,
                    False,
                    0,
                )
        widget.add(content)
        widget.show_all()

    expander.connect("notify::expanded", cb_contexts)
    return expander
