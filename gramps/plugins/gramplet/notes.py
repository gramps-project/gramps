# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011 Nick Hall
# Copyright (C) 2011 Tim G L Lyons
# Copyright (C) 2020 Matthias Kemmer
# Copyright (C) 2024-2025 Steve Youngs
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

"""Read complete styled Notes and maintain their exact native attachments."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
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
from gramps.gen.lib import Note, NoteType, StyledText
from gramps.gui.evidenceinspector import (
    EvidenceAttachmentTarget,
    add_record_evidence,
    maintain_evidence_attachment,
)
from gramps.gui.listmodel import ListModel, NOSORT
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.gui.widgets.styledtexteditor import StyledTextEditor
from gramps.plugins.gramplet.referencegramplet import ReferenceGramplet

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# Notes
# -------------------------------------------------------------------------
class Notes(ReferenceGramplet):
    """Keep complete native styled previews beside exact attachment occurrences."""

    record_kind = "Note"
    edit_label = _("Edit shared Note")
    note_type: int | None = None
    observed_kinds: tuple[str, ...] = (
        "person",
        "family",
        "event",
        "place",
        "source",
        "citation",
        "repository",
        "media",
        "note",
    )

    def init(self) -> None:
        """Add original paging and full styled previews to the retained reading."""
        self.page_index = 0
        super().init()
        self.preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        controls = Gtk.Box(spacing=6)
        self.left = Gtk.Button.new_from_icon_name("go-previous", Gtk.IconSize.BUTTON)
        self.left.set_tooltip_text(_("Previous Note"))
        self.left.connect("clicked", self.cb_previous)
        self.right = Gtk.Button.new_from_icon_name("go-next", Gtk.IconSize.BUTTON)
        self.right.set_tooltip_text(_("Next Note"))
        self.right.connect("clicked", self.cb_next)
        self.page = Gtk.Label(xalign=0)
        self.ntype = Gtk.Label(xalign=0)
        for widget in (self.left, self.right, self.page, self.ntype):
            controls.pack_start(widget, False, False, 0)
        self.preview_box.pack_start(controls, False, False, 0)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.texteditor = StyledTextEditor()
        self.texteditor.set_editable(False)
        scrolled.add(self.texteditor)
        self.preview_box.pack_start(scrolled, True, True, 0)
        self.gui.WIDGET.pack_start(self.preview_box, True, True, 0)
        self.preview_box.show_all()
        self.clear_text()

    def build_gui(self) -> PersistentTreeView:
        """Expose saved order, literal ID, type and first line without truncating preview."""
        tree = PersistentTreeView(self.uistate, __name__ + "." + self.root_kind)
        self.model = ListModel(
            tree,
            [
                (_("Position"), NOSORT, 60),
                (_("ID"), 1, 80),
                (_("Type"), 2, 110),
                (_("First line"), 3, 220),
            ],
            right_click=self.cb_right_click,
        )
        return tree

    def accepts(self, note: Note | None) -> bool:
        """Use the native To Do code; unavailable links stay visible as unresolved."""
        return (
            self.note_type is None or note is None or note.get_type() == self.note_type
        )

    def read_rows(self, run: dict[str, Any], root: Any) -> Iterator[None]:
        """Retain full owner-list indices, repeated handles and detached rich text."""
        run["ordered"] = []
        if root is None:
            return
        owner = self.capture_owner(run, self.root_kind, root, None)
        handles = (
            tuple(root.get_note_list()) if self.root_kind != "Note" else (root.handle,)
        )
        for index, handle in enumerate(handles):
            note = self.record(self.db, "Note", handle)
            if self.accepts(note):
                self.append_note(run, note, handle, owner, index, handles)
            yield None

    def append_note(
        self,
        run: dict[str, Any],
        note: Note | None,
        handle: Any,
        owner: dict[str, Any],
        index: int,
        handles: tuple[Any, ...],
    ) -> None:
        """Copy complete Note content and exact attachment context for later actions."""
        target = (
            EvidenceAttachmentTarget(
                self.root_kind, owner["handle"], "Note", index, handles
            )
            if self.root_kind != "Note"
            else None
        )
        entry = {
            "handle": handle,
            "owner": owner,
            "target": target,
            "record_signature": deepcopy(note.serialize()) if note else None,
            "note": deepcopy(note) if note else None,
            "index": index,
            "page_index": len(run["ordered"]),
            "key": (owner["kind"], owner["handle"], index),
        }
        lines = [
            _("Owner: %s") % owner["label"],
            _("Note handle: %s") % (handle or _("Not recorded")),
        ]
        if target is not None:
            lines.append(
                _("Position in the owner's full Note list: %(position)d of %(total)d")
                % {"position": index + 1, "total": len(handles)}
            )
        if note is not None:
            lines.extend(
                [
                    _("Note: %s") % self.identity(self.db, "Note", note),
                    _("Privacy: %s")
                    % (_("Private") if note.get_privacy() else _("Public")),
                    _("Format: %s")
                    % (
                        _("Preformatted")
                        if note.get_format() == Note.FORMATTED
                        else _("Flowed")
                    ),
                ]
            )
        else:
            lines.append(
                _(
                    "Linked Note unavailable. Its attachment is retained; its To Do type cannot be determined."
                )
            )
        entry["detail"] = "\n".join(lines)
        text = note.get() if note else ""
        first_line = text.split("\n", 1)[0]
        self.append_row(
            run,
            [
                str(index + 1),
                (note.get_gramps_id() or "") if note else "",
                str(note.get_type()) if note else _("Unavailable"),
                first_line,
            ],
            entry,
        )
        run["ordered"].append(entry)

    def selection_signature(self, entry: dict[str, Any]) -> Any:
        """Keep paging selection only for unchanged saved Notes and attachment order."""
        target = entry["target"]
        return (entry["record_signature"], target.handles if target else None)

    def publish_content(self, run: dict[str, Any]) -> None:
        """Select the first saved occurrence when no exact prior selection survives."""
        if self.selected() is None and run["ordered"]:
            self.tree.get_selection().select_iter(run["rows"][run["ordered"][0]["key"]])

    def cb_selection(self, *args: Any) -> None:
        """Read only copied complete rich text, including a stale retained reading."""
        super().cb_selection(*args)
        if self._publishing or not hasattr(self, "texteditor"):
            return
        entry = self.selected()
        if entry is None:
            self.clear_text()
            return
        note = entry["note"]
        self.page_index = entry["page_index"]
        self.texteditor.set_wrap_mode(
            Gtk.WrapMode.NONE
            if note and note.get_format() == Note.FORMATTED
            else Gtk.WrapMode.WORD
        )
        self.texteditor.set_text(note.get_styledtext() if note else StyledText())
        self.ntype.set_text(str(note.get_type()) if note else _("Unavailable"))
        total = len(entry["snapshot"]["ordered"])
        self.page.set_text(
            _("%(current)d of %(total)d")
            % {"current": self.page_index + 1, "total": total}
        )
        self.left.set_sensitive(self.page_index > 0)
        self.right.set_sensitive(self.page_index + 1 < total)

    def clear_text(self) -> None:
        """Erase preview, paging and type together when no occurrence is selected."""
        if not hasattr(self, "texteditor"):
            return
        self.page_index = 0
        self.texteditor.set_text(StyledText())
        self.ntype.set_text("")
        self.page.set_text("")
        self.left.set_sensitive(False)
        self.right.set_sensitive(False)

    def select_page(self, offset: int) -> None:
        """Page in recorded order even when the keyboard table is sorted."""
        snapshot = self._snapshot
        index = self.page_index + offset
        if snapshot is not None and 0 <= index < len(snapshot["ordered"]):
            entry = snapshot["ordered"][index]
            node = snapshot["rows"][entry["key"]]
            self.tree.get_selection().select_iter(node)
            self.tree.scroll_to_cell(snapshot["model"].get_path(node))

    def cb_previous(self, button: Gtk.Button) -> None:
        """Show the previous captured Note occurrence."""
        self.select_page(-1)

    def cb_next(self, button: Gtk.Button) -> None:
        """Show the next captured Note occurrence."""
        self.select_page(1)

    def menu_actions(self, entry: dict[str, Any]) -> list[tuple[str, str, bool]]:
        """Maintain direct attachments without deleting the shared Note."""
        target = entry["target"]
        if target is None:
            return []
        return [
            (_("Remove attachment from owner"), "remove", True),
            (_("Move earlier in full Note list"), "up", target.index > 0),
            (
                _("Move later in full Note list"),
                "down",
                target.index + 1 < len(target.handles),
            ),
        ]

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Offer owner-specific creation and reuse even for an empty attachment list."""
        if self.root_kind == "Note" or not snapshot["owners"]:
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
            menu, _("Create Note for owner"), snapshot, None, "create", writable, owner
        )
        self.menu_item(
            menu,
            _("Reuse existing Note for owner"),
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
        """Keep separate Note saves and explicit native owner Save/Cancel boundaries."""
        if operation in ("create", "reuse"):
            return add_record_evidence(
                manager,
                snapshot["db"],
                target["kind"],
                target["handle"],
                "Note",
                operation == "reuse",
            )
        if operation in ("remove", "up", "down") and entry is not None:
            return maintain_evidence_attachment(
                manager, snapshot["db"], entry["target"], operation
            )
        return super().dispatch(manager, snapshot, entry, operation, target)

    def get_has_data(self, obj: Any) -> bool:
        """Retain missing links and the native To Do type filter for tab visibility."""
        if obj is None:
            return False
        if self.root_kind == "Note":
            return self.accepts(obj)
        for handle in obj.get_note_list():
            if self.accepts(self.record(self.dbstate.db, "Note", handle)):
                return True
        return False

    def retire_content(self) -> None:
        """Release private styled text and the retained occurrence inventory."""
        self.clear_text()

    def retire_results(self) -> None:
        """Erase copied Note contents before the shared tree retirement clears models."""
        if self._snapshot is not None:
            self._snapshot.get("ordered", []).clear()
        super().retire_results()


# -------------------------------------------------------------------------
# NotesOf
# -------------------------------------------------------------------------
class NotesOf(Notes):
    """Bind direct attachment authoring to the registration's fixed owner type."""

    def init(self, object_class: str | None = None) -> None:
        """Retain the original optional explicit owner initialisation contract."""
        if object_class is not None:
            self.root_kind = object_class
        self.object_class = self.root_kind
        super().init()


# -------------------------------------------------------------------------
# Typed native Notes registrations
# -------------------------------------------------------------------------
class PersonNotes(NotesOf):
    """Display direct Person Notes."""

    root_kind = "Person"


class EventNotes(NotesOf):
    """Display direct Event Notes."""

    root_kind = "Event"


class FamilyNotes(NotesOf):
    """Display direct Family Notes."""

    root_kind = "Family"


class PlaceNotes(NotesOf):
    """Display direct Place Notes."""

    root_kind = "Place"


class SourceNotes(NotesOf):
    """Display direct Source Notes."""

    root_kind = "Source"


class CitationNotes(NotesOf):
    """Display direct Citation Notes."""

    root_kind = "Citation"


class RepositoryNotes(NotesOf):
    """Display direct Repository Notes."""

    root_kind = "Repository"


class MediaNotes(NotesOf):
    """Display direct Media Notes."""

    root_kind = "Media"


class NoteNotes(Notes):
    """Preview the active Note itself, rather than an owner attachment list."""

    root_kind = "Note"
