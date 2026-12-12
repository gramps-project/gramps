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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Tag management keeps inspection available without writes in read-only trees."""

from __future__ import annotations

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from tempfile import TemporaryDirectory
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError
from gramps.gen.lib import DNAMatch, DNASegment, DNATest, Person, Tag
from gramps.gen.types import PersonHandle, TagHandle
from gramps.gui.recordworkspace import open_record
from gramps.gui.views.tags import EditTag, OrganizeTagsDialog, Tags
from gramps.plugins.db.dbapi.sqlite import SQLite


class TagListModel:
    """Provide the small ListModel contract used by OrganizeTagsDialog."""

    def __init__(self, selected_handle: str) -> None:
        self.rows: list[list[object]] = []
        self.selected_handle = selected_handle

    @property
    def model(self) -> list[list[object]]:
        """Expose mutable rows in organizer priority order."""
        return self.rows

    def clear(self) -> None:
        """Remove displayed rows before a database-backed rebuild."""
        self.rows.clear()

    def add(self, row: tuple[object, ...]) -> None:
        """Append a copied display row."""
        self.rows.append(list(row))

    def get_selected(self) -> tuple[TagListModel, int | None]:
        """Return the selected model index by stable tag handle."""
        index = next(
            (
                row_index
                for row_index, row in enumerate(self.rows)
                if row[1] == self.selected_handle
            ),
            None,
        )
        return self, index

    def get_value(self, iterator: int, column: int) -> object:
        """Return one typed display value."""
        return self.rows[iterator][column]

    def remove(self, iterator: int) -> None:
        """Remove the selected display row."""
        self.rows.pop(iterator)


class ReadOnlyTagManagementTest(unittest.TestCase):
    """Exercise guarded tag mutation paths without opening modal dialogs."""

    def organizer(self, readonly: bool) -> Mock:
        """Build a small dialog double for callback-level contract tests."""
        dialog = Mock(
            spec=OrganizeTagsDialog,
            db=SimpleNamespace(
                readonly=readonly,
                is_open=lambda: True,
                get_save_path=lambda: "fictional-tree",
                iter_tags=lambda: iter(()),
                commit_tag=Mock(),
            ),
            dbstate=None,
            _origin_path="fictional-tree",
            _priority_uncertain=False,
            _catalogue_loaded=True,
            _priority_baseline={},
            order_message=Gtk.Label(),
            mutation_buttons=[],
            readonly_label=None,
        )
        setattr(
            dialog,
            "_OrganizeTagsDialog__priorities_changed",
            Mock(return_value=False),
        )
        dialog._owner_available = MethodType(
            OrganizeTagsDialog._owner_available, dialog
        )
        dialog._refresh_readonly_state = MethodType(
            OrganizeTagsDialog._refresh_readonly_state, dialog
        )
        dialog._can_mutate = MethodType(OrganizeTagsDialog._can_mutate, dialog)
        return dialog

    def test_read_only_tag_results_still_open_inspection(self) -> None:
        """Show remains available from search when the tree cannot be edited."""
        manager = SimpleNamespace(
            hpane=Mock(),
            dbstate=SimpleNamespace(db=Mock(readonly=True)),
            tags=Mock(),
        )
        with patch("gramps.gui.recordworkspace.record_object", return_value=Mock()):
            self.assertTrue(open_record(manager, "Tag", TagHandle("tag-handle")))
        manager.tags.cb_organize_tags.assert_called_once_with(tag_handle="tag-handle")

    def test_tag_edit_search_action_dispatches_exact_handle(self) -> None:
        """Edit uses the selected Tag record instead of opening the organiser."""
        tag = Tag()
        database = SimpleNamespace(
            readonly=False, get_tag_from_handle=Mock(return_value=tag)
        )
        ui_state = SimpleNamespace(window=None)
        tags = Mock(spec=Tags, db=database, uistate=ui_state, dbstate=Mock())
        with patch("gramps.gui.views.tags.EditTag") as editor:
            self.assertTrue(Tags.cb_edit_tag(tags, TagHandle("selected-handle")))
        database.get_tag_from_handle.assert_called_once_with("selected-handle")
        editor.assert_called_once_with(
            database, ui_state, [], tag, dbstate=tags.dbstate
        )

    def test_tag_search_edit_refuses_readonly_and_deleted_targets(self) -> None:
        """Direct edit dispatch cannot open for a readonly or stale target."""
        readonly = Mock(
            spec=Tags,
            db=SimpleNamespace(readonly=True, get_tag_from_handle=Mock()),
            uistate=SimpleNamespace(window=None),
        )
        missing = Mock(
            spec=Tags,
            db=SimpleNamespace(
                readonly=False,
                get_tag_from_handle=Mock(side_effect=HandleError("missing")),
            ),
            uistate=SimpleNamespace(window=None),
        )
        with (
            patch("gramps.gui.views.tags.EditTag") as editor,
            patch("gramps.gui.views.tags.ErrorDialog") as warning,
        ):
            self.assertFalse(Tags.cb_edit_tag(readonly, TagHandle("tag-handle")))
            self.assertFalse(Tags.cb_edit_tag(missing, TagHandle("tag-handle")))
        readonly.db.get_tag_from_handle.assert_not_called()
        editor.assert_not_called()
        self.assertEqual(warning.call_count, 2)

    def test_tag_search_show_uses_handle_for_duplicate_names_and_focus(self) -> None:
        """The selected handle controls the row even when names are identical."""

        class Selection:
            path: Gtk.TreePath | None = None

            def select_path(self, path: Gtk.TreePath) -> None:
                self.path = path

        class Tree:
            def __init__(self) -> None:
                self.selection = Selection()
                self.scrolled: Gtk.TreePath | None = None
                self.focused = False

            def get_selection(self) -> Selection:
                return self.selection

            def scroll_to_cell(self, path: Gtk.TreePath) -> None:
                self.scrolled = path

            def grab_focus(self) -> None:
                self.focused = True

        tree = Tree()
        tags = [
            (0, "first-handle", "Same name", "#111111"),
            (1, "second-handle", "Same name", "#222222"),
            (2, "selected-handle", "Same name", "#333333"),
        ]
        dialog = Mock(
            spec=OrganizeTagsDialog,
            target_tag_handle="selected-handle",
            namemodel=SimpleNamespace(model=tags),
            namelist=tree,
        )

        self.assertTrue(OrganizeTagsDialog._select_target_tag(dialog))
        if tree.selection.path is None or tree.scrolled is None:
            self.fail("Expected selection and scrolling to the selected tag")
        self.assertEqual(tree.selection.path.get_indices(), [2])
        self.assertEqual(tree.scrolled.get_indices(), [2])
        self.assertTrue(tree.focused)

    def test_no_argument_organizer_entrypoint_remains_compatible(self) -> None:
        """Existing menu and add-on calls still open the general organiser."""
        tags = Mock(spec=Tags, db=Mock(), uistate=Mock(), dbstate=Mock())
        with patch("gramps.gui.views.tags.OrganizeTagsDialog") as organizer:
            self.assertTrue(Tags.cb_organize_tags(tags))
        organizer.assert_called_once_with(
            tags.db, tags.uistate, [], None, dbstate=tags.dbstate
        )

    def test_targeted_show_resolves_handle_before_opening_organizer(self) -> None:
        """Show validates and forwards the exact tag handle to the organiser."""
        tag = Tag()
        database = SimpleNamespace(
            readonly=True, get_tag_from_handle=Mock(return_value=tag)
        )
        tags = Mock(spec=Tags, db=database, uistate=Mock(), dbstate=Mock())
        with patch("gramps.gui.views.tags.OrganizeTagsDialog") as organizer:
            self.assertTrue(Tags.cb_organize_tags(tags, tag_handle="selected-handle"))
        database.get_tag_from_handle.assert_called_once_with("selected-handle")
        organizer.assert_called_once_with(
            database, tags.uistate, [], "selected-handle", dbstate=tags.dbstate
        )

    def test_stale_targeted_show_keeps_organizer_closed(self) -> None:
        """A tag deleted between lookup and dispatch receives recovery guidance."""
        database = SimpleNamespace(
            readonly=False,
            get_tag_from_handle=Mock(side_effect=HandleError("missing")),
        )
        tags = Mock(spec=Tags, db=database, uistate=SimpleNamespace(window=None))
        with (
            patch("gramps.gui.views.tags.OrganizeTagsDialog") as organizer,
            patch("gramps.gui.views.tags.ErrorDialog") as warning,
        ):
            self.assertFalse(Tags.cb_organize_tags(tags, tag_handle="deleted-handle"))
        organizer.assert_not_called()
        warning.assert_called_once()

    def test_deleted_tag_search_result_opens_neither_action(self) -> None:
        """A stale result remains in search without opening a dialog or editor."""
        manager = SimpleNamespace(
            hpane=Mock(),
            dbstate=SimpleNamespace(db=Mock(readonly=False)),
            tags=Mock(),
        )
        with patch("gramps.gui.recordworkspace.record_object", return_value=None):
            self.assertFalse(open_record(manager, "Tag", TagHandle("deleted-handle")))
            self.assertFalse(
                open_record(manager, "Tag", TagHandle("deleted-handle"), edit=True)
            )
        manager.tags.cb_organize_tags.assert_not_called()
        manager.tags.cb_edit_tag.assert_not_called()

    def test_canceling_tag_editor_leaves_record_unchanged(self) -> None:
        """Cancel exits the selected Tag editor without calling its save path."""
        tag = Tag()
        tag.set_name("Fictional unchanged tag")
        before = tag.serialize()
        editor = Mock(
            spec=EditTag,
            top=Mock(),
            _save=Mock(),
            close=Mock(),
        )
        editor.top.run.return_value = Gtk.ResponseType.CANCEL

        EditTag.run(editor)

        editor._save.assert_not_called()
        editor.close.assert_called_once_with()
        self.assertEqual(tag.serialize(), before)

    def test_read_only_organizer_callbacks_do_not_reach_models_or_writes(self) -> None:
        """Direct button and priority callbacks cannot bypass sensitivity."""
        dialog = self.organizer(readonly=True)
        dialog.namemodel = Mock()
        priorities_changed = Mock(return_value=True)
        setattr(dialog, "_OrganizeTagsDialog__priorities_changed", priorities_changed)

        with patch("gramps.gui.views.tags.DbTxn") as transaction:
            OrganizeTagsDialog.cb_up_clicked(dialog, None)
            OrganizeTagsDialog.cb_down_clicked(dialog, None)
            OrganizeTagsDialog.cb_add_clicked(dialog, None, None)
            OrganizeTagsDialog.cb_edit_clicked(dialog, None, None)
            OrganizeTagsDialog.cb_remove_clicked(dialog, None, None)
            getattr(OrganizeTagsDialog, "_OrganizeTagsDialog__change_tag_priority")(
                dialog, Mock()
            )
            OrganizeTagsDialog._save_priorities_on_close(dialog, Gtk.ResponseType.CLOSE)

        dialog.namemodel.assert_not_called()
        priorities_changed.assert_called_once_with()
        transaction.assert_not_called()

    def test_callbacks_recheck_when_tree_becomes_read_only(self) -> None:
        """A writable dialog cannot write after its tree switches to read-only."""
        dialog = self.organizer(readonly=False)
        dialog.namemodel = Mock()
        dialog.db.readonly = True
        OrganizeTagsDialog.cb_add_clicked(dialog, None, None)
        OrganizeTagsDialog.cb_edit_clicked(dialog, None, None)
        OrganizeTagsDialog.cb_remove_clicked(dialog, None, None)
        OrganizeTagsDialog._save_priorities_on_close(dialog, Gtk.ResponseType.CLOSE)
        dialog.namemodel.assert_not_called()

    def test_tag_list_write_callbacks_are_guarded(self) -> None:
        """Tag assignment and creation callbacks return before touching views."""
        tags = Mock(
            spec=Tags,
            db=SimpleNamespace(readonly=True),
            uistate=Mock(),
        )
        Tags.cb_new_tag(tags)
        Tags.tag_selected_rows(tags, "tag-handle")
        Tags.remove_tag_selected_rows(tags, "tag-handle")
        tags.uistate.assert_not_called()

    def test_readonly_state_updates_guidance_and_mutation_controls(self) -> None:
        """An organizer reflects a tree becoming read-only after it opens."""

        class Button:
            """Track the state set by the dialog without a visible window."""

            sensitive = True

            def set_sensitive(self, sensitive: bool) -> None:
                self.sensitive = sensitive

        class Label:
            """Track visibility and translated read-only guidance."""

            text = ""
            visible = False

            def set_text(self, text: str) -> None:
                self.text = text

            def show(self) -> None:
                self.visible = True

            def hide(self) -> None:
                self.visible = False

        button = Button()
        label = Label()
        dialog = Mock(
            spec=OrganizeTagsDialog,
            db=SimpleNamespace(
                readonly=False,
                is_open=lambda: True,
                get_save_path=lambda: "fictional-tree",
            ),
            dbstate=None,
            _origin_path="fictional-tree",
            _priority_uncertain=False,
            _catalogue_loaded=True,
            mutation_buttons=[button],
            readonly_label=label,
        )
        dialog._owner_available = MethodType(
            OrganizeTagsDialog._owner_available, dialog
        )

        OrganizeTagsDialog._refresh_readonly_state(dialog)
        self.assertTrue(button.sensitive)
        self.assertFalse(label.visible)
        dialog.db.readonly = True
        OrganizeTagsDialog._refresh_readonly_state(dialog)
        self.assertFalse(button.sensitive)
        self.assertTrue(label.visible)
        self.assertIn("read-only", label.text)
        dialog.db.readonly = False
        OrganizeTagsDialog._refresh_readonly_state(dialog)
        self.assertTrue(button.sensitive)
        self.assertFalse(label.visible)

    def test_direct_tag_editor_save_checks_readonly_before_mutating(self) -> None:
        """Calling the editor save path directly leaves a Tag unchanged."""
        tag = Tag()
        tag.set_name("Fictional unchanged tag")
        before = tag.serialize()
        entry = Gtk.Entry(text="Changed name")
        editor = Mock(
            spec=EditTag,
            db=SimpleNamespace(
                readonly=True,
                is_open=lambda: True,
                get_save_path=lambda: "fictional-tree",
            ),
            tag=tag,
            window=None,
            _save_uncertain=False,
            _baseline=before,
            _origin_path="fictional-tree",
            _dbstate=None,
            _append_new=False,
            entry=entry,
            color=Gtk.ColorButton(),
            message=Gtk.Label(),
        )
        self.addCleanup(entry.destroy)
        self.addCleanup(editor.color.destroy)
        self.addCleanup(editor.message.destroy)
        editor._require_owner = MethodType(EditTag._require_owner, editor)
        editor._draft = MethodType(EditTag._draft, editor)
        with patch("gramps.gui.views.tags.DbTxn") as transaction:
            self.assertFalse(EditTag._save(editor))

        self.assertIn("original writable", editor.message.get_text())
        transaction.assert_not_called()
        self.assertEqual(tag.serialize(), before)

    def test_readonly_tag_editor_disables_name_color_and_save(self) -> None:
        """A direct EditTag request clearly stays an inspection-only dialog."""

        def descendants(widget: Gtk.Widget) -> list[Gtk.Widget]:
            """Return nested dialog controls for targeted assertions."""
            result = [widget]
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    result.extend(descendants(child))
            return result

        dialog = EditTag._create_dialog(
            Mock(
                spec=EditTag,
                db=SimpleNamespace(readonly=True),
                tag=Tag(),
                parent_window=None,
                cb_reload_saved=Mock(),
            )
        )
        try:
            widgets = descendants(dialog)
            entry = next(widget for widget in widgets if isinstance(widget, Gtk.Entry))
            color = next(
                widget for widget in widgets if isinstance(widget, Gtk.ColorButton)
            )
            save = dialog.get_widget_for_response(Gtk.ResponseType.OK)
            self.assertFalse(entry.get_sensitive())
            self.assertFalse(color.get_sensitive())
            self.assertFalse(save.get_sensitive())
            labels = [
                widget.get_text() for widget in widgets if isinstance(widget, Gtk.Label)
            ]
            self.assertTrue(any("read-only" in label for label in labels))
        finally:
            dialog.destroy()

    def test_writable_close_still_persists_changed_priority_order(self) -> None:
        """Normal writable organizer close still writes through one Undo txn."""
        dialog = self.organizer(readonly=False)
        first = Tag()
        first.handle = "tag-a"
        first.set_priority(0)
        second = Tag()
        second.handle = "tag-b"
        second.set_priority(1)
        dialog.db.iter_tags = Mock(side_effect=lambda: iter([first, second]))
        dialog._priority_baseline = {"tag-a": 0, "tag-b": 1}
        dialog.namemodel = SimpleNamespace(model=[[0, "tag-b"], [1, "tag-a"]])
        priorities_changed = Mock(return_value=True)
        setattr(dialog, "_OrganizeTagsDialog__priorities_changed", priorities_changed)
        with patch("gramps.gui.views.tags.DbTxn") as transaction:
            OrganizeTagsDialog._save_priorities_on_close(dialog, Gtk.ResponseType.CLOSE)

        transaction.assert_called_once()
        trans = transaction.return_value.__enter__.return_value
        committed = [
            (call.args[0].get_handle(), call.args[0].get_priority(), call.args[1])
            for call in dialog.db.commit_tag.call_args_list
        ]
        self.assertEqual(committed, [("tag-b", 0, trans), ("tag-a", 1, trans)])
        self.assertEqual(dialog._priority_baseline, {"tag-b": 0, "tag-a": 1})


class TagRemovalTransactionTest(unittest.TestCase):
    """Use a disposable SQLite tree to verify complete tag-removal semantics."""

    def setUp(self) -> None:
        """Create fictional Person, DNA test, DNA match and tag records."""
        self.directory = TemporaryDirectory()
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.database.close)

        self.tag = Tag()
        self.tag.set_name("Fictional shared tag")
        self.tag.set_priority(2)
        self.other_tag = Tag()
        self.other_tag.set_name("Fictional retained tag")
        self.other_tag.set_priority(7)
        self.person = Person()
        self.dna_test = DNATest()
        self.dna_match = DNAMatch()
        segment = DNASegment()
        segment.set_chromosome("7")
        segment.set_genome_build("GRCh38")
        segment.set_start_bp(1000)
        segment.set_end_bp(2000)
        segment.set_shared_cm(12.5)
        self.dna_match.add_segment(segment)
        with DbTxn("Create fictional tagged records", self.database) as txn:
            self.database.add_tag(self.tag, txn)
            self.database.add_tag(self.other_tag, txn)
            self.person.add_tag(self.tag.handle)
            self.person.add_tag(self.other_tag.handle)
            self.dna_test.add_tag(self.tag.handle)
            self.dna_test.add_tag(self.other_tag.handle)
            self.dna_match.add_tag(self.tag.handle)
            self.dna_match.add_tag(self.other_tag.handle)
            self.database.add_person(self.person, txn)
            self.database.add_dnatest(self.dna_test, txn)
            self.database.add_dnamatch(self.dna_match, txn)

        self.tag_handle = self.tag.handle
        self.other_tag_handle = self.other_tag.handle
        self.owner_handles = {
            "Person": self.person.handle,
            "DNATest": self.dna_test.handle,
            "DNAMatch": self.dna_match.handle,
        }
        self.before = {
            "Person": deepcopy(self.person.serialize()),
            "DNATest": deepcopy(self.dna_test.serialize()),
            "DNAMatch": deepcopy(self.dna_match.serialize()),
        }
        self.original_records = {
            "Person": deepcopy(self.person),
            "DNATest": deepcopy(self.dna_test),
            "DNAMatch": deepcopy(self.dna_match),
        }
        self.other_priority_before = self.database.get_tag_from_handle(
            self.other_tag_handle
        ).get_priority()

    def organizer(self) -> Mock:
        """Bind dialog behavior to the disposable database and display model."""
        dialog = Mock(
            spec=OrganizeTagsDialog,
            db=self.database,
            dbstate=None,
            _origin_path=self.database.get_save_path(),
            _priority_uncertain=False,
            _catalogue_loaded=True,
            namemodel=TagListModel(self.tag_handle),
            namelist=None,
            target_tag_handle=None,
            window=None,
            parent_window=None,
            mutation_buttons=[],
            readonly_label=None,
            order_message=Gtk.Label(),
        )
        dialog._owner_available = MethodType(
            OrganizeTagsDialog._owner_available, dialog
        )
        dialog._refresh_readonly_state = MethodType(
            OrganizeTagsDialog._refresh_readonly_state, dialog
        )
        dialog._can_mutate = MethodType(OrganizeTagsDialog._can_mutate, dialog)
        dialog._populate_model = MethodType(OrganizeTagsDialog._populate_model, dialog)
        dialog._select_target_tag = MethodType(
            OrganizeTagsDialog._select_target_tag, dialog
        )
        setattr(
            dialog,
            "_OrganizeTagsDialog__change_tag_priority",
            MethodType(
                getattr(
                    OrganizeTagsDialog,
                    "_OrganizeTagsDialog__change_tag_priority",
                ),
                dialog,
            ),
        )
        dialog._populate_model()
        return dialog

    def confirm_and_progress(self) -> tuple[Mock, Mock, Mock]:
        """Patch modal feedback while retaining real database transactions."""
        question = patch("gramps.gui.views.tags.QuestionDialog2")
        question_dialog = question.start()
        question_dialog.return_value.run.return_value = True
        monitor = patch("gramps.gui.views.tags.progressdlg.ProgressMonitor")
        progress_monitor = monitor.start()
        status = patch("gramps.gui.views.tags.progressdlg.LongOpStatus")
        progress_status = status.start()
        self.addCleanup(question.stop)
        self.addCleanup(monitor.stop)
        self.addCleanup(status.stop)
        return question_dialog, progress_monitor, progress_status

    def bulk_tag_handler(self, selected: list[str]) -> tuple[Tags, SimpleNamespace]:
        """Bind the native bulk callback contract to this isolated SQLite tree."""
        database = self.database

        def apply_tag(
            transaction: DbTxn, handle: PersonHandle, tag_handle: TagHandle
        ) -> None:
            """Apply the selected tag in the existing transaction."""
            person = database.get_person_from_handle(handle)
            person.add_tag(tag_handle)
            database.commit_person(person, transaction)

        def discard_tag(
            transaction: DbTxn, handle: PersonHandle, tag_handle: TagHandle
        ) -> None:
            """Discard the selected tag in the existing transaction."""
            person = database.get_person_from_handle(handle)
            person.remove_tag(tag_handle)
            database.commit_person(person, transaction)

        view = SimpleNamespace(
            selected_handles=Mock(return_value=list(selected)),
            add_tag=Mock(side_effect=apply_tag),
            remove_tag=Mock(side_effect=discard_tag),
            grab_focus=Mock(),
        )
        state = SimpleNamespace(db=database, is_open=Mock(return_value=True))
        tags = Tags.__new__(Tags)
        tags.db = database
        tags.dbstate = state
        tags.uistate = SimpleNamespace(
            window=None, viewmanager=SimpleNamespace(active_page=view)
        )
        return tags, view

    def assert_owner_tags(self, tag_handles: list[str]) -> None:
        """Check all three owners retain only the requested saved tags."""
        for kind, handle in self.owner_handles.items():
            self.assertEqual(
                self.database.method("get_%s_from_handle", kind)(handle).get_tag_list(),
                tag_handles,
            )

    def test_remove_person_and_dna_tags_undoes_and_redoes_atomically(self) -> None:
        """One removal clears Person/DNA assignments and preserves DNA evidence."""
        dialog = self.organizer()
        _question, monitor, status = self.confirm_and_progress()
        changed_at = self.person.get_change_time() + 1
        with (
            patch("gramps.gui.views.tags.ErrorDialog") as error,
            patch("gramps.plugins.db.dbapi.dbapi.time") as clock,
        ):
            clock.time.return_value = changed_at
            OrganizeTagsDialog.cb_remove_clicked(dialog, None, None)

        error.assert_not_called()
        monitor.return_value.add_op.assert_called_once()
        status.return_value.heartbeat.assert_has_calls([unittest.mock.call()] * 3)
        status.return_value.end.assert_called_once()
        self.assertNotIn(self.tag_handle, [row[1] for row in dialog.namemodel.model])
        self.assertEqual(dialog.namemodel.model[0][0], 0)
        self.assertEqual(
            self.database.get_tag_from_handle(self.other_tag_handle).get_priority(), 0
        )
        with self.assertRaises(HandleError):
            self.database.get_tag_from_handle(self.tag_handle)
        self.assert_owner_tags([self.other_tag_handle])
        expected_after = {}
        for kind, handle in self.owner_handles.items():
            original = self.original_records[kind]
            expected = deepcopy(original)
            expected.remove_tag(self.tag_handle)
            expected.set_change_time(changed_at)
            expected_after[kind] = expected.serialize()
            current = self.database.method("get_%s_from_handle", kind)(handle)
            self.assertEqual(current.serialize(), expected_after[kind])

        self.database.undo()
        self.assertEqual(
            self.database.get_tag_from_handle(self.tag_handle).get_priority(), 2
        )
        self.assertEqual(
            self.database.get_tag_from_handle(self.other_tag_handle).get_priority(),
            self.other_priority_before,
        )
        for kind, handle in self.owner_handles.items():
            current = self.database.method("get_%s_from_handle", kind)(handle)
            self.assertEqual(current.serialize(), self.before[kind])

        self.database.redo()
        with self.assertRaises(HandleError):
            self.database.get_tag_from_handle(self.tag_handle)
        self.assert_owner_tags([self.other_tag_handle])
        self.assertEqual(
            self.database.get_tag_from_handle(self.other_tag_handle).get_priority(), 0
        )

    def test_unsupported_backlink_keeps_tag_and_row_unchanged(self) -> None:
        """Unknown backlink owners are reported before the UI or database changes."""
        dialog = self.organizer()
        _question, progress, _status = self.confirm_and_progress()
        with (
            patch.object(
                self.database,
                "find_backlink_handles",
                return_value=[("UnsupportedRecord", "fictional-handle")],
            ),
            patch("gramps.gui.views.tags.DbTxn") as transaction,
            patch("gramps.gui.views.tags.ErrorDialog") as error,
        ):
            OrganizeTagsDialog.cb_remove_clicked(dialog, None, None)

        transaction.assert_not_called()
        progress.return_value.add_op.assert_not_called()
        error.assert_called_once()
        self.assertEqual(
            [row[1] for row in dialog.namemodel.model],
            [self.tag_handle, self.other_tag_handle],
        )
        self.assertEqual(
            self.database.get_tag_from_handle(self.tag_handle).get_name(),
            "Fictional shared tag",
        )
        self.assert_owner_tags([self.tag_handle, self.other_tag_handle])

    def test_commit_failure_rolls_back_database_restores_row_and_closes_progress(
        self,
    ) -> None:
        """A late DNA failure rolls back earlier owners and restores the dialog."""
        dialog = self.organizer()
        _question, _monitor, status = self.confirm_and_progress()
        ordered_links = [
            ("Person", self.person.handle),
            ("DNATest", self.dna_test.handle),
            ("DNAMatch", self.dna_match.handle),
        ]
        with (
            patch.object(
                self.database,
                "find_backlink_handles",
                return_value=ordered_links,
            ),
            patch.object(
                self.database,
                "commit_dnamatch",
                side_effect=RuntimeError("fictional commit failure"),
            ),
            patch("gramps.gui.views.tags.ErrorDialog") as error,
        ):
            OrganizeTagsDialog.cb_remove_clicked(dialog, None, None)

        error.assert_called_once()
        status.return_value.end.assert_called_once()
        self.assertEqual(
            [row[1] for row in dialog.namemodel.model],
            [self.tag_handle, self.other_tag_handle],
        )
        self.assertEqual(
            self.database.get_tag_from_handle(self.tag_handle).get_priority(), 2
        )
        self.assertEqual(
            self.database.get_tag_from_handle(self.other_tag_handle).get_priority(),
            self.other_priority_before,
        )
        self.assert_owner_tags([self.tag_handle, self.other_tag_handle])
        for kind, handle in self.owner_handles.items():
            getter = self.database.method("get_%s_from_handle", kind)
            self.assertEqual(getter(handle).serialize(), self.before[kind])

    def test_canceling_removal_performs_no_write(self) -> None:
        """Cancel leaves all owner assignments, priorities and rows untouched."""
        dialog = self.organizer()
        question = patch("gramps.gui.views.tags.QuestionDialog2")
        question_dialog = question.start()
        question_dialog.return_value.run.return_value = False
        self.addCleanup(question.stop)
        with patch("gramps.gui.views.tags.DbTxn") as transaction:
            OrganizeTagsDialog.cb_remove_clicked(dialog, None, None)

        transaction.assert_not_called()
        self.assertEqual(
            [row[1] for row in dialog.namemodel.model],
            [self.tag_handle, self.other_tag_handle],
        )
        self.assert_owner_tags([self.tag_handle, self.other_tag_handle])

    def test_bulk_add_and_remove_use_one_undoable_transaction(self) -> None:
        """Both bulk actions retain native view dispatch and one-step Undo."""
        second = Person()
        with DbTxn("Create fictional second person", self.database) as txn:
            self.database.add_person(second, txn)
        tags, view = self.bulk_tag_handler([self.person.handle, second.handle])
        _question, _monitor, status = self.confirm_and_progress()
        with patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog:
            tags.tag_selected_rows(self.other_tag_handle)
            dialog.assert_not_called()
        status.return_value.end.assert_called_once()
        view.add_tag.assert_has_calls(
            [
                unittest.mock.call(
                    unittest.mock.ANY, self.person.handle, self.other_tag_handle
                ),
                unittest.mock.call(
                    unittest.mock.ANY, second.handle, self.other_tag_handle
                ),
            ]
        )
        self.assertIn(
            self.other_tag_handle,
            self.database.get_person_from_handle(second.handle).get_tag_list(),
        )
        self.database.undo()
        self.assertNotIn(
            self.other_tag_handle,
            self.database.get_person_from_handle(second.handle).get_tag_list(),
        )
        self.database.redo()
        self.assertIn(
            self.other_tag_handle,
            self.database.get_person_from_handle(second.handle).get_tag_list(),
        )

        tags.remove_tag_selected_rows(self.other_tag_handle)
        self.assertNotIn(
            self.other_tag_handle,
            self.database.get_person_from_handle(second.handle).get_tag_list(),
        )
        self.assertEqual(
            self.database.get_tag_from_handle(self.other_tag_handle).get_name(),
            "Fictional retained tag",
        )

    def test_bulk_empty_selection_and_missing_tag_open_no_progress(self) -> None:
        """An empty selection is inert and an unavailable tag fails before progress."""
        tags, _view = self.bulk_tag_handler([])
        with (
            patch("gramps.gui.views.tags.DbTxn") as transaction,
            patch("gramps.gui.views.tags.progressdlg.ProgressMonitor") as progress,
        ):
            tags.tag_selected_rows(self.tag_handle)
        transaction.assert_not_called()
        progress.assert_not_called()

        tags, view = self.bulk_tag_handler([self.person.handle])
        with (
            patch.object(
                self.database,
                "get_tag_from_handle",
                side_effect=HandleError("fictional deleted tag"),
            ),
            patch("gramps.gui.views.tags.DbTxn") as transaction,
            patch("gramps.gui.views.tags.progressdlg.ProgressMonitor") as progress,
            patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog,
        ):
            tags.tag_selected_rows(self.tag_handle)
        transaction.assert_not_called()
        progress.assert_not_called()
        self.assertTrue(dialog.return_value.get_message_area().pack_start.called)
        details = dialog.return_value.get_message_area().pack_start.call_args.args[0]
        self.assertTrue(details.get_selectable())
        self.assertIn(str(self.tag_handle), details.get_text())
        view.add_tag.assert_not_called()

    def test_bulk_second_record_failure_aborts_and_ends_progress(self) -> None:
        """A later record failure confirms abort and leaves earlier records intact."""
        second = Person()
        with DbTxn("Create fictional second person", self.database) as txn:
            self.database.add_person(second, txn)
        tags, view = self.bulk_tag_handler([self.person.handle, second.handle])
        original_commit = self.database.commit_person
        commits = 0

        def fail_second(record, transaction) -> None:
            nonlocal commits
            commits += 1
            if commits == 2:
                raise RuntimeError("fictional second-record failure")
            original_commit(record, transaction)

        _question, _monitor, status = self.confirm_and_progress()
        with (
            patch.object(self.database, "commit_person", side_effect=fail_second),
            patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog,
        ):
            tags.tag_selected_rows(self.other_tag_handle)

        status.return_value.end.assert_called_once()
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).get_tag_list(),
            [self.tag_handle, self.other_tag_handle],
        )
        self.assertNotIn(
            self.other_tag_handle,
            self.database.get_person_from_handle(second.handle).get_tag_list(),
        )
        self.assertTrue(view.grab_focus.called)
        details = dialog.return_value.get_message_area().pack_start.call_args.args[0]
        self.assertIn("transaction was aborted", details.get_text())
        self.assertIn("fictional second-record failure", details.get_text())

    def test_bulk_heartbeat_view_switch_aborts_before_next_write(self) -> None:
        """A progress heartbeat that changes views prevents writes to stale rows."""
        tags, view = self.bulk_tag_handler([self.person.handle])
        tags.uistate.viewmanager.active_page = view
        _question, _monitor, status = self.confirm_and_progress()
        other_view = SimpleNamespace(grab_focus=Mock())
        status.return_value.heartbeat.side_effect = lambda: setattr(
            tags.uistate.viewmanager, "active_page", other_view
        )
        with patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog:
            tags.tag_selected_rows(self.other_tag_handle)

        view.add_tag.assert_not_called()
        status.return_value.end.assert_called_once()
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).get_tag_list(),
            [self.tag_handle, self.other_tag_handle],
        )
        details = dialog.return_value.get_message_area().pack_start.call_args.args[0]
        self.assertIn("transaction was aborted", details.get_text())

    def test_bulk_readonly_transition_aborts_and_preserves_selection(self) -> None:
        """A tree that becomes read-only after a heartbeat cannot receive writes."""
        tags, view = self.bulk_tag_handler([self.person.handle])
        _question, _monitor, status = self.confirm_and_progress()

        def make_readonly() -> None:
            self.database.readonly = True

        status.return_value.heartbeat.side_effect = make_readonly
        try:
            with patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog:
                tags.tag_selected_rows(self.other_tag_handle)
            view.add_tag.assert_not_called()
            status.return_value.end.assert_called_once()
            self.assertEqual(view.selected_handles(), [self.person.handle])
            details = dialog.return_value.get_message_area().pack_start.call_args.args[
                0
            ]
            self.assertIn("transaction was aborted", details.get_text())
        finally:
            self.database.readonly = False

    def test_bulk_commit_error_reports_uncertain_outcome(self) -> None:
        """A commit exception is not described as rolled back or safely retryable."""
        tags, _view = self.bulk_tag_handler([self.person.handle])
        original_commit = self.database.transaction_commit

        def commit_then_fail(transaction) -> None:
            original_commit(transaction)
            raise RuntimeError("fictional post-commit failure")

        _question, _monitor, status = self.confirm_and_progress()
        with (
            patch.object(
                self.database, "transaction_commit", side_effect=commit_then_fail
            ),
            patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog,
        ):
            tags.tag_selected_rows(self.other_tag_handle)

        status.return_value.end.assert_called_once()
        self.assertIn(
            self.other_tag_handle,
            self.database.get_person_from_handle(self.person.handle).get_tag_list(),
        )
        details = dialog.return_value.get_message_area().pack_start.call_args.args[0]
        self.assertIn("could not be confirmed", details.get_text())
        self.assertIn("check them before trying again", details.get_text())

    def test_bulk_abort_error_reports_uncertain_outcome(self) -> None:
        """An abort exception remains uncertain even if records look unchanged."""
        tags, _view = self.bulk_tag_handler([self.person.handle])
        original_abort = self.database.transaction_abort
        _question, _monitor, status = self.confirm_and_progress()

        def abort_then_fail(transaction) -> None:
            original_abort(transaction)
            raise RuntimeError("fictional abort confirmation failure")

        status.return_value.heartbeat.side_effect = lambda: setattr(
            tags.uistate.viewmanager, "active_page", SimpleNamespace()
        )
        with (
            patch.object(
                self.database, "transaction_abort", side_effect=abort_then_fail
            ),
            patch("gramps.gui.views.tags.Gtk.MessageDialog") as dialog,
        ):
            tags.tag_selected_rows(self.other_tag_handle)

        status.return_value.end.assert_called_once()
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).get_tag_list(),
            [self.tag_handle, self.other_tag_handle],
        )
        details = dialog.return_value.get_message_area().pack_start.call_args.args[0]
        self.assertIn("may be partially changed", details.get_text())
        self.assertIn("fictional abort confirmation failure", details.get_text())


if __name__ == "__main__":
    unittest.main()
