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
"""Retained, explicitly saved rich-note drafts for the native research dock."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gio, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.lib import Note, Person, StyledText, StyledTextTag, StyledTextTagType
from gramps.gui.notedock import NoteDrafts
from gramps.gui.uimanager import UIManager
from gramps.gui.viewmanager import ViewManager
from gramps.gui.dbloader import DbLoader
from gramps.plugins.db.dbapi.sqlite import SQLite


# -------------------------------------------------------------------------
# NoteDockTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class NoteDockTest(unittest.TestCase):
    """Exercise native rich text and SQLite transactions without user records."""

    def setUp(self) -> None:
        """Create isolated widgets, actions and a linked note in a temporary tree."""
        self.directory = TemporaryDirectory()
        Path(self.directory.name, "name.txt").write_text("Fictional note tests")
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.state = DbState()
        self.state.db = self.database
        self.note = Note()
        self.note.set("Fictional research note")
        self.note.set_privacy(True)
        self.note.set_type("Research")
        self.person = Person()
        with DbTxn("Seed fictional note", self.database) as txn:
            self.person.add_note(self.database.add_note(self.note, txn))
            self.database.add_person(self.person, txn)
        self.app = Gtk.Application(
            application_id="org.gramps.Notes" + uuid4().hex,
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self.app.register(None)
        self.window = Gtk.ApplicationWindow(application=self.app)
        self.ui = UIManager(self.app, "<interface/>")
        self.gwm = Mock()
        self.gwm.get_item_from_id.return_value = None
        self.manager = SimpleNamespace(
            dbstate=self.state,
            window=self.window,
            uistate=SimpleNamespace(uimanager=self.ui, gwm=self.gwm),
        )
        self.drafts = NoteDrafts(self.manager)
        self.draft = self.drafts.get(self.note)

    def tearDown(self) -> None:
        """Release application actions and the disposable tree."""
        self.drafts.detach()
        self.drafts.destroy()
        self.window.destroy()
        self.app.quit()
        self.database.close()
        self.directory.cleanup()

    def edit(self) -> None:
        """Set a formatted fictional draft without writing to the tree."""
        self.draft.editor.set_text(
            StyledText(
                "Changed research note",
                [StyledTextTag(StyledTextTagType.BOLD, True, [(0, 7)])],
            )
        )

    def test_formatted_draft_survives_detached_navigation(self) -> None:
        """Detached widgets retain styled content, independent of transient panels."""
        self.edit()
        panel = Gtk.Box()
        panel.add(self.draft)
        self.drafts.detach()
        panel.destroy()
        self.drafts.prune()
        self.assertIs(self.drafts.get(self.note), self.draft)
        self.assertTrue(self.draft.dirty())
        self.assertTrue(self.draft.editor.get_text().tags)
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).get(), self.note.get()
        )

    def test_save_preserves_metadata_backlinks_and_native_undo(self) -> None:
        """Only text changes, and the backend can undo the complete save."""
        self.edit()
        self.assertTrue(self.draft.save())
        saved = self.database.get_note_from_handle(self.note.handle)
        self.assertTrue(saved.get_privacy())
        self.assertEqual(saved.get_type(), self.note.get_type())
        self.assertEqual(saved.gramps_id, self.note.gramps_id)
        self.assertEqual(
            saved.get_styledtext().serialize(), self.draft.editor.get_text().serialize()
        )
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).get_note_list(),
            [self.note.handle],
        )
        self.database.undo()
        self.draft.refresh()
        self.assertEqual(
            self.draft.editor.get_text().serialize(),
            self.note.get_styledtext().serialize(),
        )

    def test_cancel_and_discard_do_not_write(self) -> None:
        """Cancel retains the buffer; explicit discard restores the saved note."""
        self.edit()
        with patch("gramps.gui.notedock.Gtk.MessageDialog") as dialog:
            dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
            self.assertFalse(self.drafts.confirm())
            self.assertTrue(self.draft.dirty())
            dialog.return_value.run.return_value = Gtk.ResponseType.REJECT
            self.assertTrue(self.drafts.confirm())
        self.assertFalse(self.draft.dirty())
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).get(), self.note.get()
        )

    def test_readonly_confirmation_disables_save_and_keeps_explicit_choices(
        self,
    ) -> None:
        """Cancel retains drafts; discard stays local and writable Save still works."""
        self.edit()
        formatted_draft = self.draft.editor.get_text().serialize()
        baseline = self.draft.baseline
        saved = self.database.get_note_from_handle(self.note.handle).serialize()
        self.database.readonly = True
        with patch("gramps.gui.notedock.Gtk.MessageDialog") as dialog:
            dialog.return_value.run.side_effect = [
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.REJECT,
            ]
            self.assertFalse(self.draft.confirm())
            self.assertEqual(dialog.call_args.kwargs["text"], "This tree is read-only")
            self.assertIn(
                "Save is unavailable here",
                dialog.return_value.format_secondary_text.call_args.args[0],
            )
            dialog.return_value.set_response_sensitive.assert_called_with(
                Gtk.ResponseType.ACCEPT, False
            )
            dialog.return_value.set_default_response.assert_called_with(
                Gtk.ResponseType.CANCEL
            )
        self.assertEqual(self.draft.editor.get_text().serialize(), formatted_draft)
        self.assertEqual(self.draft.baseline, baseline)
        self.assertTrue(self.draft.dirty())
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).serialize(), saved
        )

        with patch("gramps.gui.notedock.Gtk.MessageDialog") as dialog:
            dialog.return_value.run.return_value = Gtk.ResponseType.REJECT
            self.assertTrue(self.draft.confirm())
        self.assertFalse(self.draft.dirty())
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).serialize(), saved
        )

        self.database.readonly = False
        self.edit()
        with patch("gramps.gui.notedock.Gtk.MessageDialog") as dialog:
            dialog.return_value.run.return_value = Gtk.ResponseType.ACCEPT
            self.assertTrue(self.draft.confirm())
        self.assertFalse(self.draft.dirty())
        self.assertNotEqual(
            self.database.get_note_from_handle(self.note.handle).serialize(), saved
        )

    def test_concurrent_text_change_is_not_overwritten(self) -> None:
        """Conflicting native changes retain the draft for review."""
        self.edit()
        note = Note.create(self.note.serialize())
        note.set("Other editor's saved text")
        with DbTxn("Concurrent edit", self.database) as txn:
            self.database.commit_note(note, txn)
        self.assertFalse(self.draft.save())
        self.assertTrue(self.draft.dirty())
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).get(), note.get()
        )

    def test_conflict_warning_survives_edits_and_refresh_until_discard(self) -> None:
        """A retained conflict explains why saving stays unsafe until reload."""
        self.edit()
        original_baseline = self.draft.baseline
        note = Note.create(self.note.serialize())
        note.set("Other editor's saved text")
        with DbTxn("Concurrent edit", self.database) as txn:
            self.database.commit_note(note, txn)
        saved_snapshot = self.database.get_note_from_handle(note.handle).serialize()

        self.assertFalse(self.draft.save())
        self.assertIn("saved text changed elsewhere", self.draft.status.get_text())

        self.draft.editor.set_text(
            StyledText(
                "Revised fictional draft",
                [StyledTextTag(StyledTextTagType.ITALIC, True, [(0, 7)])],
            )
        )
        formatted_draft = self.draft.editor.get_text().serialize()
        self.assertIn("saved text changed elsewhere", self.draft.status.get_text())
        self.draft.refresh()

        self.assertIn("saved text changed elsewhere", self.draft.status.get_text())
        self.assertEqual(self.draft.editor.get_text().serialize(), formatted_draft)
        self.assertEqual(self.draft.baseline, original_baseline)
        self.assertTrue(self.draft.dirty())
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).serialize(), saved_snapshot
        )

        self.draft.discard()
        self.assertFalse(self.draft.conflicted)
        self.assertEqual(self.draft.status.get_text(), "Saved note")
        self.assertEqual(
            self.draft.editor.get_text().serialize(),
            self.database.get_note_from_handle(note.handle)
            .get_styledtext()
            .serialize(),
        )
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).serialize(), saved_snapshot
        )

    def test_conflict_clears_when_saved_text_matches_baseline_again(self) -> None:
        """A refresh resolves a conflict if another editor restores the baseline."""
        self.edit()
        changed = Note.create(self.note.serialize())
        changed.set("Other editor's temporary text")
        with DbTxn("Concurrent edit", self.database) as txn:
            self.database.commit_note(changed, txn)
        self.assertFalse(self.draft.save())
        self.assertTrue(self.draft.conflicted)

        restored = Note.create(self.note.serialize())
        with DbTxn("Restore original note", self.database) as txn:
            self.database.commit_note(restored, txn)
        self.draft.refresh()

        self.assertFalse(self.draft.conflicted)
        self.assertIn("Unsaved changes", self.draft.status.get_text())
        self.assertTrue(self.draft.save())
        self.assertEqual(
            self.database.get_note_from_handle(restored.handle)
            .get_styledtext()
            .serialize(),
            self.draft.editor.get_text().serialize(),
        )

    def test_native_editor_ownership_released_on_cancel(self) -> None:
        """A managed editor excludes a second writer until its window closes."""
        window = Gtk.Window()
        self.gwm.get_item_from_id.return_value = SimpleNamespace(
            get_window=lambda: window, _present=Mock()
        )
        self.draft.refresh()
        self.assertFalse(self.draft.editor.get_editable())
        self.assertFalse(self.draft.save())
        self.gwm.get_item_from_id.return_value = None
        window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        self.assertTrue(self.draft.editor.get_editable())

    def test_original_tree_and_readonly_guards(self) -> None:
        """A stale handle can never be saved against a different database."""
        self.edit()
        self.state.db = Mock()
        self.assertFalse(self.draft.save())
        self.state.db.commit_note.assert_not_called()
        self.state.db = self.database
        self.database.readonly = True
        try:
            self.assertFalse(self.draft.save())
        finally:
            self.database.readonly = False

    def test_readonly_status_explains_disabled_editor_and_retains_draft(self) -> None:
        """Read-only clean and dirty states explain controls without losing text."""
        before = self.database.get_note_from_handle(self.note.handle).serialize()
        self.database.readonly = True
        try:
            self.draft.refresh()
            self.assertIn("tree is read-only", self.draft.status.get_text())
            self.assertFalse(self.draft.editor.get_editable())
            self.assertFalse(self.draft.save_button.get_sensitive())
            self.assertTrue(self.draft.controls.get_visible())

            self.edit()
            formatted_draft = self.draft.editor.get_text().serialize()
            baseline = self.draft.baseline
            self.draft.refresh()
            self.assertIn("draft changes are retained", self.draft.status.get_text())
            self.assertEqual(self.draft.editor.get_text().serialize(), formatted_draft)
            self.assertEqual(self.draft.baseline, baseline)
            self.assertTrue(self.draft.dirty())
            self.assertFalse(self.draft.save_button.get_sensitive())
            self.assertEqual(
                self.database.get_note_from_handle(self.note.handle).serialize(),
                before,
            )

            self.draft.discard()
            self.assertIn("tree is read-only", self.draft.status.get_text())
            self.assertNotIn("draft changes are retained", self.draft.status.get_text())
        finally:
            self.database.readonly = False

        self.draft.refresh()
        self.assertTrue(self.draft.editor.get_editable())
        self.assertFalse(self.draft.controls.get_visible())
        self.assertEqual(self.draft.status.get_text(), "Saved note")

    def test_formatting_only_changes_mark_dirty(self) -> None:
        """Applying a native format enables explicit saving without changing words."""
        buffer = self.draft.editor.get_buffer()
        buffer.select_range(buffer.get_start_iter(), buffer.get_end_iter())
        actions = self.draft.actions.act_group
        if actions is None:
            self.fail("No formatting actions attached to the note")
        actions.lookup_action("BOLD").change_state(GLib.Variant.new_boolean(True))
        self.assertTrue(self.draft.dirty())
        self.assertTrue(self.draft.save_button.get_sensitive())

    def test_scoped_toolbar_keeps_original_shortcuts(self) -> None:
        """Destroying an embedded toolbar must leave native editor accelerators."""
        self.app.set_accels_for_action("ste.BOLD", ["<Primary>b"])
        before = self.app.get_accels_for_action("ste.BOLD")
        self.assertFalse(self.app.get_accels_for_action(self.draft.prefix + ".BOLD"))
        self.drafts.destroy()
        self.assertEqual(self.app.get_accels_for_action("ste.BOLD"), before)

    def test_font_controls_are_named_without_editing_note(self) -> None:
        """Shared note formatting controls expose names without changing a draft."""
        self.window.add(self.draft)
        self.window.show_all()
        styled_text = self.draft.editor.get_text().serialize()
        saved_note = self.database.get_note_from_handle(self.note.handle).serialize()
        controls = (
            (
                self.draft.editor.fontface_combo,
                self.draft.editor.fontface,
                "Font family",
            ),
            (self.draft.editor.fontsize_combo, self.draft.editor.fontsize, "Font size"),
        )

        for combo, entry, name in controls:
            with self.subTest(name=name):
                self.assertEqual(combo.get_accessible().get_name(), name)
                self.assertEqual(entry.get_accessible().get_name(), name)

        self.assertEqual(self.draft.editor.get_text().serialize(), styled_text)
        self.assertFalse(self.draft.dirty())
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).serialize(),
            saved_note,
        )

    def test_font_controls_can_take_focus_when_window_is_active(self) -> None:
        """Live focus traversal is checked only when GTK activates the window."""
        self.window.add(self.draft)
        self.window.show_all()
        self.window.present()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if not self.window.is_active():
            self.skipTest("The GTK window manager did not activate the test window.")

        for combo, entry in (
            (self.draft.editor.fontface_combo, self.draft.editor.fontface),
            (self.draft.editor.fontsize_combo, self.draft.editor.fontsize),
        ):
            with self.subTest(entry=entry):
                combo.grab_focus()
                while GLib.MainContext.default().pending():
                    GLib.MainContext.default().iteration(False)
                self.assertIn(self.window.get_focus(), (combo, entry))
                entry.grab_focus()
                while GLib.MainContext.default().pending():
                    GLib.MainContext.default().iteration(False)
                self.assertIs(self.window.get_focus(), entry)

    def test_window_routes_only_focused_draft_keys_before_global_actions(self) -> None:
        """Ctrl+B and Ctrl+Z stay local, even when the local undo stack is empty."""
        self.window.add(self.draft)
        self.window.show_all()
        self.draft.editor.grab_focus()
        buffer = self.draft.editor.get_buffer()
        buffer.select_range(buffer.get_start_iter(), buffer.get_end_iter())
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.state = Gdk.ModifierType.CONTROL_MASK
        event.keyval = Gdk.KEY_b
        self.assertTrue(self.window.emit("key-press-event", event))
        self.assertTrue(self.draft.dirty())
        self.assertTrue(self.window.emit("key-press-event", event))
        self.assertFalse(self.draft.dirty())
        buffer.place_cursor(buffer.get_end_iter())
        buffer.insert_at_cursor(" addition")
        event.keyval = Gdk.KEY_z
        self.assertTrue(self.window.emit("key-press-event", event))
        self.assertFalse(self.draft.dirty())
        self.assertTrue(self.window.emit("key-press-event", event))
        self.window.set_focus(None)
        self.assertFalse(self.drafts.cb_window_key(self.window, event))

    def test_cancel_guards_quit_close_and_loader_before_side_effects(self) -> None:
        """Cancellation occurs before UI shutdown, backup, or database replacement."""
        manager = Mock()
        manager.confirm_tree_change.return_value = False
        self.assertTrue(ViewManager.quit(manager))
        manager.uistate.set_sensitive.assert_not_called()
        self.assertFalse(ViewManager.close_database(manager))
        manager.dbstate.no_database.assert_not_called()
        loader = Mock()
        loader.uistate.viewmanager = manager
        self.assertFalse(DbLoader.read_file(loader, "unused-fictional-path"))
        loader.dbstate.no_database.assert_not_called()
