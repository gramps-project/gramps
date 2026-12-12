# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009  Douglas S. Blank <doug.blank@gmail.com>
# Copyright (C) 2013       Nick Hall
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

"""Read every whole-tree To Do Note, including shared and unattached Notes."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import WindowActiveError
from gramps.gen.lib import Note, NoteType
from gramps.gui.editors import EditNote
from gramps.gui.researchquestions import attach_question_to_record
from gramps.plugins.gramplet.notes import Notes

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# ToDoGramplet
# -------------------------------------------------------------------------
class ToDoGramplet(Notes):
    """Retain whole-tree scope and complete linked-owner contexts for each Note."""

    root_kind = "Note"
    note_type = NoteType.TODO
    edit_label = _("Edit shared To Do Note")
    observed_kinds = Notes.observed_kinds + ("dnatest", "dnamatch")

    def current(self, snapshot: dict[str, Any] | None) -> bool:
        """Whole-tree readings do not depend on any view's active record."""
        return bool(
            snapshot is not None
            and not self._closed
            and self.dbstate.is_open()
            and snapshot["db"] is self.dbstate.db
            and snapshot["db"].is_open()
            and snapshot["revision"] == self._revision
        )

    def read_rows(self, run: dict[str, Any], root: Any) -> Iterator[None]:
        """Capture all native To Do Notes and every returned backlink owner."""
        run["ordered"] = []
        run["root_label"] = _("Whole-tree To Do Notes")
        database = self.db
        if database is None:
            return
        for index, handle in enumerate(database.get_note_handles()):
            note = self.record(database, "Note", handle)
            if note is None or note.get_type() != NoteType.TODO:
                yield None
                continue
            owner = self.capture_owner(run, "Note", note, None)
            self.append_note(run, note, handle, owner, index, (handle,))
            entry = run["ordered"][-1]
            entry["contexts"] = []
            context_lines = []
            try:
                for occurrence, (kind, owner_handle) in enumerate(
                    database.find_backlink_handles(handle)
                ):
                    linked = self.record(database, kind, owner_handle)
                    if linked is None:
                        context_lines.append(
                            _("Linked owner unavailable: %(type)s %(handle)s")
                            % {"type": _(kind), "handle": owner_handle}
                        )
                    else:
                        target = self.capture_owner(run, kind, linked, occurrence)
                        entry["contexts"].append(target)
                        count = getattr(linked, "get_note_list", lambda: [])().count(
                            handle
                        )
                        label = self.identity(self.db, kind, linked)
                        context_lines.append(
                            _("%(owner)s: %(context)s")
                            % {
                                "owner": label,
                                "context": (
                                    glocale.translation.ngettext(
                                        "%d direct Note attachment",
                                        "%d direct Note attachments",
                                        count,
                                    )
                                    % count
                                    if count
                                    else _(
                                        "Reference inside this record or its details"
                                    )
                                ),
                            }
                        )
                    yield None
            except NotImplementedError:
                context_lines.append(
                    _("Linked owners are unavailable for this database view.")
                )
            entry["detail"] += "\n" + "\n".join(context_lines or [_("Unattached")])
            yield None

    def fresh_owner(self, snapshot: dict[str, Any], target: dict[str, Any]) -> Any:
        """Recheck the original tree and typed saved owner without an active-root test."""
        if not self.current(snapshot):
            self.status.set_text(
                _(
                    "This whole-tree reading is out of date. Refresh before opening records."
                )
            )
            return None
        if target["handle"] is None:
            return target
        record = self.record(snapshot["db"], target["kind"], target["handle"])
        if record is None or record.serialize() != target["signature"]:
            self.status.set_text(
                _(
                    "The captured record changed or is unavailable. Refresh the complete reading."
                )
            )
            return None
        return record

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Expose all linked owners and keep standalone creation independent of them."""
        manager = self.uistate.viewmanager
        readable = bool(
            self.current(snapshot)
            and manager is not None
            and manager.hpane.get_sensitive()
        )
        writable = readable and not snapshot["db"].readonly
        if entry is not None:
            for target in entry["contexts"]:
                self.menu_item(
                    menu,
                    _("Open linked owner: %s") % target["label"],
                    snapshot,
                    entry,
                    "owner",
                    readable,
                    target,
                )
            for kind in (
                "Person",
                "Family",
                "Event",
                "Place",
                "Source",
                "Citation",
                "Repository",
                "Media",
            ):
                self.menu_item(
                    menu,
                    _("Attach this To Do Note to %s") % _(kind),
                    snapshot,
                    entry,
                    "attach:" + kind,
                    writable,
                    entry["owner"],
                )
        target = {"kind": "Note", "handle": None, "signature": None}
        self.menu_item(
            menu,
            _("Create unattached To Do Note"),
            snapshot,
            None,
            "standalone",
            writable,
            target,
        )

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Keep shared Note editing, exact linked owners and explicit attachment separate."""
        if operation == "standalone":
            note = Note()
            note.set_type(NoteType.TODO)
            try:
                EditNote(
                    self.dbstate, self.uistate, [], note, extratype=[NoteType.TODO]
                )
            except WindowActiveError:
                return _("Finish the open Note editor before creating a To Do Note.")
            return _(
                "Save the native Note to keep it; it remains unattached until explicitly reused on an owner."
            )
        if operation.startswith("attach:") and entry is not None:
            return attach_question_to_record(
                manager,
                snapshot["db"],
                entry["handle"],
                entry["record_signature"],
                operation.split(":", 1)[1],
            )
        if operation == "owner" and entry is not None:
            note = self.record(snapshot["db"], "Note", entry["handle"])
            if note is None or note.serialize() != entry["record_signature"]:
                return _(
                    "The To Do Note changed or is unavailable. Refresh the reading."
                )
        return super().dispatch(manager, snapshot, entry, operation, target)

    def update_has_data(self) -> None:
        """Keep native dashboard visibility for unattached and shared whole-tree Notes."""
        if not self.dbstate.is_open():
            self.set_has_data(False)
            return
        for handle in self.dbstate.db.get_note_handles():
            note = self.record(self.dbstate.db, "Note", handle)
            if note is not None and note.get_type() == NoteType.TODO:
                self.set_has_data(True)
                return
        self.set_has_data(False)
