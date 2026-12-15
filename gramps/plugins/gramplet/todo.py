# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013 Nick Hall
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

"""Read owner To Do Notes and safely retain native immediate attachment saves."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.errors import WindowActiveError
from gramps.gen.lib import Note, NoteType
from gramps.gui.dialog import WarningDialog
from gramps.gui.editors import EDITORS, EditNote
from gramps.gui.evidenceinspector import EVIDENCE_TABS
from gramps.gui.mediaattachments import attachment_edit_error
from gramps.gui.selectors import SelectorFactory
from gramps.plugins.gramplet.notes import NotesOf

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# ToDo
# -------------------------------------------------------------------------
class ToDo(NotesOf):
    """Keep original Note Save then immediate Attach Note as separate transactions."""

    note_type = NoteType.TODO
    edit_label = _("Edit shared To Do Note")

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Capture the fixed registration owner rather than the active view's type."""
        if not snapshot["owners"]:
            return
        manager = self.uistate.viewmanager
        writable = bool(
            self.current(snapshot)
            and manager is not None
            and manager.hpane.get_sensitive()
            and not snapshot["db"].readonly
        )
        owner = snapshot["owners"][0]
        self.menu_item(
            menu,
            _("Create To Do Note for owner"),
            snapshot,
            None,
            "create",
            writable,
            owner,
        )
        self.menu_item(
            menu,
            _("Reuse existing To Do Note for owner"),
            snapshot,
            None,
            "reuse",
            writable,
            owner,
        )

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Create with captured immediate persistence; stage new reuse in native owner."""
        if operation == "create":
            return self.create_for_owner(manager, snapshot, target)
        if operation == "reuse":
            return self.reuse_for_owner(manager, snapshot, target)
        return super().dispatch(manager, snapshot, entry, operation, target)

    def create_for_owner(
        self, manager: Any, snapshot: dict[str, Any], target: dict[str, Any]
    ) -> str:
        """Attach a separately saved Note only to its original freshly read owner."""
        database = snapshot["db"]
        owner = self.fresh_owner(snapshot, target)
        if owner is None:
            return _("The original owner changed. Refresh before creating a Note.")
        kind, handle = target["kind"], target["handle"]
        handles = tuple(owner.get_note_list())
        note = Note()
        note.set_type(NoteType.TODO)
        uistate = self.uistate

        def cb_created(saved: Note) -> None:
            """Never commit the mutable displayed owner or a replacement tree."""
            error = attachment_edit_error(manager, database)
            if not error:
                fresh = self.record(database, kind, handle)
                linked = self.record(database, "Note", saved.handle)
                if fresh is None:
                    error = _("The original owner is unavailable.")
                elif tuple(fresh.get_note_list()) != handles:
                    error = _(
                        "The original owner's Note list changed while the Note was being edited."
                    )
                elif linked is None or linked.serialize() != saved.serialize():
                    error = _("The separately saved Note changed or is unavailable.")
                else:
                    try:
                        with DbTxn(_("Attach Note"), database) as transaction:
                            fresh = self.record(database, kind, handle)
                            if fresh is None or tuple(fresh.get_note_list()) != handles:
                                error = _(
                                    "The original owner's Note list changed before attachment."
                                )
                            else:
                                fresh.add_note(saved.handle)
                                database.method("commit_%s", kind)(fresh, transaction)
                    except Exception:
                        error = _(
                            "The attachment save could not finish. Inspect the original owner before retrying."
                        )
            if error:
                WarningDialog(
                    _("Note attachment not completed"),
                    error
                    + "\n"
                    + _(
                        "The Note was saved separately. Reuse it from the original tree after reviewing the owner."
                    ),
                    parent=uistate.window,
                )
            elif not self._closed:
                self.update()

        try:
            EditNote(
                self.dbstate, uistate, [], note, cb_created, extratype=[NoteType.TODO]
            )
        except WindowActiveError:
            return _("Finish the open Note editor before creating a To Do Note.")
        return _(
            "Saving the Note attaches it immediately to the captured owner in a separate native transaction. "
            "If the owner or tree becomes unavailable, the separately saved Note remains unattached."
        )

    def reuse_for_owner(
        self, manager: Any, snapshot: dict[str, Any], target: dict[str, Any]
    ) -> str:
        """Select an exact saved To Do Note and stage reuse with explicit owner Save."""
        database = snapshot["db"]
        selected = SelectorFactory("Note")(self.dbstate, self.uistate).run()
        if selected is None or isinstance(selected, list):
            return ""
        signature = deepcopy(selected.serialize())
        error = attachment_edit_error(manager, database)
        if error:
            return error
        owner = self.fresh_owner(snapshot, target)
        note = self.record(database, "Note", selected.handle)
        if owner is None:
            return _(
                "The captured owner changed during selection. Refresh the reading."
            )
        if (
            note is None
            or note.serialize() != signature
            or note.get_type() != NoteType.TODO
        ):
            return _(
                "Select a saved native To Do Note; the selected Note changed or has another type."
            )
        handles = tuple(owner.get_note_list())
        try:
            editor = EDITORS[target["kind"]](self.dbstate, self.uistate, [], owner)
        except WindowActiveError:
            return _("Finish the open owner editor before reusing a To Do Note.")
        section = getattr(editor, EVIDENCE_TABS[target["kind"]]["Note"])
        notebook = section.parent_notebook
        notebook.set_current_page(notebook.page_num(section))
        error = attachment_edit_error(manager, database)
        if error:
            return error
        if tuple(section.get_data()) != handles:
            return _(
                "The owner's Note list changed. Continue in the open native owner editor."
            )
        section.capture_append(section.add_callback)(note)
        return _(
            "Review the exact reused Note in the owner editor, then save the owner to keep its attachment."
        )


# -------------------------------------------------------------------------
# Typed native To Do registrations
# -------------------------------------------------------------------------
class PersonToDo(ToDo):
    """Display direct Person To Do Notes."""

    root_kind = "Person"


class EventToDo(ToDo):
    """Display direct Event To Do Notes."""

    root_kind = "Event"


class FamilyToDo(ToDo):
    """Display direct Family To Do Notes."""

    root_kind = "Family"


class PlaceToDo(ToDo):
    """Display direct Place To Do Notes."""

    root_kind = "Place"


class SourceToDo(ToDo):
    """Display direct Source To Do Notes."""

    root_kind = "Source"


class CitationToDo(ToDo):
    """Display direct Citation To Do Notes."""

    root_kind = "Citation"


class RepositoryToDo(ToDo):
    """Display direct Repository To Do Notes."""

    root_kind = "Repository"


class MediaToDo(ToDo):
    """Display direct Media To Do Notes."""

    root_kind = "Media"
