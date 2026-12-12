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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Keep unused-object review results safe when the tree changes."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from types import SimpleNamespace
from unittest.mock import patch

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError
from gramps.gen.lib import Event, EventRef, Note, Person, Source
from gramps.gen.types import EventHandle, NoteHandle, SourceHandle
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.gen.filters import rules
from gramps.plugins.tool.removeunused import RemoveUnused


# -------------------------------------------------------------------------
# RemoveUnusedSafetyTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class RemoveUnusedSafetyTest(unittest.TestCase):
    """Use an isolated in-memory tree and fictional review rows."""

    def setUp(self) -> None:
        """Create a writable in-memory SQLite tree and minimal tool state."""
        self.db = SQLite()
        self.db.load(":memory:")
        self.manager = RemoveUnused.__new__(RemoveUnused)
        self.manager.db = self.db
        self.manager.dbstate = SimpleNamespace(db=self.db, is_open=self.db.is_open)
        for name in (
            "events",
            "sources",
            "citations",
            "places",
            "media",
            "repos",
            "notes",
        ):
            setattr(self.manager, name + "_box", Gtk.CheckButton())
        self.manager.find_button = Gtk.Button()
        self.manager.remove_button = Gtk.Button()
        self.manager.sensitive_list = []
        self.manager.real_model = Gtk.ListStore(bool, str, str, str, str)
        self.manager.status_label = Gtk.Label()
        self.manager.uistate = SimpleNamespace(busy=False)
        self.manager._scan_generation = 0
        self.manager._scan_source = 0
        self.manager._scan_run = None
        self.manager._scan_in_callback = False
        self.manager._scan_closed = False
        self.manager._scan_progress = None
        self.manager._scan_busy = False
        self.manager._record_revision = 0
        self.manager._results_revision = 0
        self.manager._scan_db_handlers = []
        self.manager._scan_state_handlers = []
        self.manager._protected_note_rules = (
            rules.note.HasType(["To Do"]),
            rules.note.HasType(["Link"]),
        )
        for rule in self.manager._protected_note_rules:
            rule.prepare(self.db, None)
        self.manager.tables = {
            "events": {
                "get_func": self.db.get_event_from_handle,
                "remove": self.db.remove_event,
            },
            "sources": {
                "get_func": self.db.get_source_from_handle,
                "remove": self.db.remove_source,
            },
            "notes": {
                "get_func": self.db.get_note_from_handle,
                "remove": self.db.remove_note,
            },
        }

    def tearDown(self) -> None:
        """Close the isolated in-memory tree and GTK widgets."""
        self.manager.status_label.destroy()
        self.manager.real_model.clear()
        self.db.close()

    def add_event(self, event_id: str) -> EventHandle:
        """Add a fictional event and return its database handle."""
        event = Event()
        event.set_description("Fictional %s" % event_id)
        with DbTxn("Add fictional event", self.db) as transaction:
            return self.db.add_event(event, transaction)

    def add_source(self, source_id: str) -> SourceHandle:
        """Add a fictional source and return its database handle."""
        source = Source()
        source.set_title("Fictional %s" % source_id)
        with DbTxn("Add fictional source", self.db) as transaction:
            return self.db.add_source(source, transaction)

    def add_note(self, note_id: str, note_type: str) -> NoteHandle:
        """Add a fictional note of the requested type."""
        note = Note(text="Fictional note")
        note.set_type(note_type)
        with DbTxn("Add fictional note", self.db) as transaction:
            return self.db.add_note(note, transaction)

    def add_review_row(
        self, the_type: str, handle: str, record_id: str, marked: bool = True
    ) -> None:
        """Add one review snapshot without changing the stored record."""
        self.manager.real_model.append(
            [marked, record_id, "Fictional review row", the_type, handle]
        )

    def add_person_reference(self, event_handle: EventHandle) -> None:
        """Make a previously unused event current by linking a person."""
        person = Person()
        event_ref = EventRef()
        event_ref.ref = event_handle
        person.add_event_ref(event_ref)
        with DbTxn("Add fictional person reference", self.db) as transaction:
            self.db.add_person(person, transaction)

    def event_record(self, handle: EventHandle) -> Event | None:
        """Return an event or None when its typed handle no longer exists."""
        try:
            return self.db.get_event_from_handle(handle)
        except HandleError:
            return None

    def test_new_reference_rejects_stale_selection_and_preserves_marks(self) -> None:
        """A newly referenced event blocks all deletion and stays reviewable."""
        event_handle = self.add_event("E001")
        other_handle = self.add_event("E002")
        self.add_review_row("events", event_handle, "E001")
        self.add_review_row("events", other_handle, "E002")
        self.add_person_reference(event_handle)

        self.manager.do_remove(None)

        self.assertIsNotNone(self.event_record(event_handle))
        self.assertIsNotNone(self.event_record(other_handle))
        self.assertEqual(len(self.manager.real_model), 2)
        self.assertTrue(
            all(row[RemoveUnused.MARK_COL] for row in self.manager.real_model)
        )
        self.assertIn("E001 (events)", self.manager.status_label.get_text())
        self.assertIn("Nothing was deleted", self.manager.status_label.get_text())

    def test_protected_note_or_missing_handle_blocks_the_whole_attempt(self) -> None:
        """Protected or disappeared marks never allow other rows to be deleted."""
        for case in ("To Do", "Link", "missing"):
            with self.subTest(case=case):
                self.manager.real_model.clear()
                valid_handle = self.add_event("E-valid-%s" % case)
                self.add_review_row("events", valid_handle, "E-valid")
                if case == "missing":
                    stale_handle = self.add_event("E-missing")
                    with DbTxn("Remove fictional stale event", self.db) as transaction:
                        self.db.remove_event(stale_handle, transaction)
                    self.add_review_row("events", stale_handle, "E-gone")
                else:
                    note_handle = self.add_note("N001", case)
                    self.add_review_row("notes", note_handle, "N001")

                self.manager.do_remove(None)

                self.assertIsNotNone(self.event_record(valid_handle))
                self.assertEqual(len(self.manager.real_model), 2)
                self.assertTrue(
                    all(row[RemoveUnused.MARK_COL] for row in self.manager.real_model)
                )
                self.assertIn(
                    "Nothing was deleted", self.manager.status_label.get_text()
                )

    def test_valid_mixed_selection_deletes_only_marked_rows_and_one_undo_restores(
        self,
    ) -> None:
        """One non-batch transaction removes only marked rows and supports Undo."""
        event_handle = self.add_event("E-marked")
        source_handle = self.add_source("S-unmarked")
        self.add_review_row("events", event_handle, "E-marked")
        self.add_review_row("sources", source_handle, "S-unmarked", marked=False)

        self.manager.do_remove(None)

        self.assertIsNone(self.event_record(event_handle))
        self.assertIsNotNone(self.db.get_source_from_handle(source_handle))
        self.assertEqual(len(self.manager.real_model), 1)
        self.assertEqual(
            self.manager.real_model[0][RemoveUnused.OBJ_HANDLE_COL], source_handle
        )
        self.db.undo()
        self.assertIsNotNone(self.event_record(event_handle))
        self.assertIsNotNone(self.db.get_source_from_handle(source_handle))

    def test_failed_second_removal_aborts_and_restores_signals_and_rows(self) -> None:
        """A confirmed abort leaves all review rows and marks in place."""
        handles = [self.add_event("E001"), self.add_event("E002")]
        for offset, handle in enumerate(handles, start=1):
            self.add_review_row("events", handle, "E%03d" % offset)
        remove_event = self.manager.tables["events"]["remove"]
        calls = 0

        def fail_second(handle: str, transaction: DbTxn) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Fictional second removal failure")
            return remove_event(handle, transaction)

        self.manager.tables["events"]["remove"] = fail_second
        with (
            patch.object(
                self.db, "disable_signals", wraps=self.db.disable_signals
            ) as disable,
            patch.object(
                self.db, "enable_signals", wraps=self.db.enable_signals
            ) as enable,
        ):
            self.manager.do_remove(None)

        disable.assert_called_once_with()
        enable.assert_called_once_with()
        self.assertTrue(all(self.event_record(handle) for handle in handles))
        self.assertEqual(len(self.manager.real_model), 2)
        self.assertTrue(
            all(row[RemoveUnused.MARK_COL] for row in self.manager.real_model)
        )
        self.assertIn("rolled back", self.manager.status_label.get_text().lower())

    def test_post_commit_refresh_failure_reports_success_without_retry(self) -> None:
        """Committed removals stay removed while the UI asks for a fresh Find."""
        event_handle = self.add_event("E-refresh")
        self.add_review_row("events", event_handle, "E-refresh")
        with patch.object(
            self.db, "request_rebuild", side_effect=OSError("Refresh failed")
        ) as rebuild:
            self.manager.do_remove(None)

        rebuild.assert_called_once_with()
        self.assertIsNone(self.event_record(event_handle))
        self.assertEqual(len(self.manager.real_model), 0)
        self.assertIn("were deleted", self.manager.status_label.get_text())
        self.assertIn("Run Find again", self.manager.status_label.get_text())
        self.db.undo()
        self.assertIsNotNone(self.event_record(event_handle))

    def test_changed_or_readonly_tree_prevents_deletion(self) -> None:
        """The original writable tree is validated immediately before delete."""
        for mode in ("changed", "readonly"):
            with self.subTest(mode=mode):
                self.manager.real_model.clear()
                handle = self.add_event("E-%s" % mode)
                self.add_review_row("events", handle, "E001")
                if mode == "changed":
                    self.manager.dbstate.db = object()
                else:
                    self.db.readonly = True

                self.manager.do_remove(None)

                self.assertIsNotNone(self.event_record(handle))
                self.assertEqual(len(self.manager.real_model), 1)
                self.assertTrue(self.manager.real_model[0][RemoveUnused.MARK_COL])
                self.assertIn(
                    "Nothing was deleted", self.manager.status_label.get_text()
                )
                self.manager.dbstate.db = self.db
                self.db.readonly = False

    def test_glade_exposes_copyable_status_area(self) -> None:
        """The result guidance remains visible, wrapping and selectable."""
        builder = Gtk.Builder()
        builder.add_from_file("gramps/plugins/tool/removeunused.glade")
        status = builder.get_object("status_label")

        self.assertIsInstance(status, Gtk.Label)
        self.assertTrue(status.get_visible())
        self.assertTrue(status.get_selectable())
        self.assertTrue(status.get_line_wrap())
