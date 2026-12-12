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
"""Exercise native merge decisions and rollback in disposable SQLite trees."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen import lib
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.errors import HandleError
from gramps.gui import merge
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.mergeworkspace import present_merge, value_text
from gramps.plugins.db.dbapi.sqlite import SQLite


# -------------------------------------------------------------------------
# MergeWorkspaceTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class MergeWorkspaceTest(unittest.TestCase):
    """Use the actual eleven controllers, field choices and native transactions."""

    def test_disconnected_parent_does_not_replace_saved_position(self) -> None:
        """Never move to or save an invalid Windows position."""
        controller = ManagedWindow.__new__(ManagedWindow)
        controller.parent_window = Mock()
        controller.parent_window.get_position.return_value = (-(2**31), -(2**31))
        controller.parent_window.get_size.return_value = (200, 200)
        controller.window = Mock()
        controller.window.get_position.return_value = (-(2**31), 0)
        controller.window.get_size.return_value = (700, 300)
        display = controller.window.get_display.return_value
        display.get_n_monitors.return_value = 0
        display.get_default_screen.return_value = None
        with patch("gramps.gui.managedwindow.config") as settings:
            settings.get.side_effect = [700, 300, -(2**31) - 3, 0]
            controller.setup_configs("interface.merge-dnamatch", 700, 300)
            settings.register.assert_any_call(
                "interface.merge-dnamatch-horiz-position", 162
            )
            controller.window.move.assert_not_called()
            controller.window.set_position.assert_called_once_with(
                Gtk.WindowPosition.CENTER_ON_PARENT
            )
            controller._save_position()
            settings.set.assert_not_called()
            settings.save.assert_not_called()

    def setUp(self) -> None:
        """Create isolated pairs and a mock window registry with real GTK widgets."""
        self.directory = TemporaryDirectory()
        (Path(self.directory.name) / "name.txt").write_text(
            "Merge test", encoding="utf-8"
        )
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.state = DbState()
        self.state.db = self.database
        self.modern = config.get("interface.modern-workspace")
        config.set("interface.modern-workspace", True)
        self.window = Gtk.Window()
        self.ui = Mock()
        self.ui.busy = False
        self.ui.window = self.window
        self.ui.gwm.get_item_from_id.return_value = None
        self.ui.gwm.add_item.return_value = []
        self.ui.gwm.find_modal_window.return_value = None
        self.dialogs: list[Any] = []
        self.records: dict[str, list[Any]] = {}
        with DbTxn("Fictional merge pairs", self.database) as txn:
            for kind in (
                "Person",
                "Family",
                "Event",
                "Place",
                "Source",
                "Citation",
                "Repository",
                "Media",
                "Note",
                "DNATest",
                "DNAMatch",
            ):
                pair = []
                for index in range(2):
                    record = getattr(lib, kind)()
                    if isinstance(record, lib.Person):
                        record.get_primary_name().set_first_name("Fictional %d" % index)
                    elif isinstance(record, lib.Source):
                        record.set_title("Source %d" % index)
                    elif isinstance(record, lib.Note):
                        record.set("Styled note %d" % index)
                    elif isinstance(record, lib.Citation):
                        record.set_reference_handle(
                            self.records["Source"][index].handle
                        )
                    self.database.method("add_%s", kind)(record, txn)
                    pair.append(record)
                self.records[kind] = pair

    def tearDown(self) -> None:
        """Release all windows and data without touching installed profiles."""
        self.database.readonly = False
        for dialog in self.dialogs:
            dialog.window.destroy()
        self.window.destroy()
        self.database.close()
        self.directory.cleanup()
        config.set("interface.modern-workspace", self.modern)

    def open_merge(self, kind: str) -> Any:
        """Open the production merge controller for a fictional pair."""
        first, second = self.records[kind]
        dialog = getattr(merge, "Merge" + kind)(
            self.state, self.ui, [], first.handle, second.handle
        )
        self.dialogs.append(dialog)
        return dialog

    def finish_reference_loading(self, panel: Any) -> None:
        """Run queued inventory slices synchronously for deterministic tests."""
        source = panel.reference_load_source
        if source:
            GLib.source_remove(source)
            panel.reference_load_source = 0
        turns = 0
        while panel.cb_reference_batch():
            turns += 1
            self.assertLess(turns, 100)

    def test_all_native_types_keep_choices_and_cancel(self) -> None:
        """All eleven comparisons retain fields and Cancel leaves records intact."""
        for kind, pair in self.records.items():
            with self.subTest(kind=kind):
                originals = [record.serialize() for record in pair]
                dialog = self.open_merge(kind)
                panel = dialog.merge_workspace
                self.assertTrue(panel.fields)
                for number in (1, 2):
                    identity = dialog.get_widget(f"handle_btn{number}")
                    self.assertIn(str(number), identity.get_accessible().get_name())
                for title, choice, left, right in panel.fields:
                    self.assertIn(title, choice.get_accessible().get_name())
                    for number, widget in enumerate((left, right), start=1):
                        if isinstance(widget, (Gtk.Entry, Gtk.TextView)):
                            name = widget.get_accessible().get_name()
                            self.assertIn(title, name)
                            self.assertIn(str(number), name)
                if kind in ("DNATest", "DNAMatch"):
                    self.assertEqual(len(panel.fields), 10)
                panel_id = id(panel)
                present_merge(dialog)
                self.assertEqual(id(dialog.merge_workspace), panel_id)
                dialog.get_widget("handle_btn2").set_active(True)
                self.assertIn("Keep record 2 identity", value_text(panel.proposed))
                panel.references.set_expanded(True)
                self.finish_reference_loading(panel)
                self.assertTrue(panel.references_loaded)
                cancel = ("object" if kind == "Media" else kind.lower()) + "_cancel"
                with patch.object(config, "save"):
                    dialog.get_widget(cancel).clicked()
                for record, original in zip(pair, originals):
                    self.assertEqual(
                        self.database.method("get_%s_from_handle", kind)(
                            record.handle
                        ).serialize(),
                        original,
                    )
                dialog.window.hide()

    def test_source_field_reference_merge_and_undo(self) -> None:
        """Chosen values, citation links and the surviving handle share one undo."""
        first, second = self.records["Source"]
        citation = self.records["Citation"][1]
        dialog = self.open_merge("Source")
        panel = getattr(dialog, "merge_workspace")
        panel.references.set_expanded(True)
        self.finish_reference_loading(panel)
        self.assertIn(citation.gramps_id, value_text(panel.reference_body))
        dialog.get_widget("title_btn2").set_active(True)
        self.assertIn("Title: Source 1", value_text(panel.proposed))
        with patch.object(config, "save"):
            dialog.get_widget("source_ok").clicked()
        self.assertEqual(
            self.database.get_source_from_handle(first.handle).get_title(), "Source 1"
        )
        self.assertFalse(self.database.has_source_handle(second.handle))
        self.assertEqual(
            self.database.get_citation_from_handle(
                citation.handle
            ).get_reference_handle(),
            first.handle,
        )
        self.database.undo()
        self.assertEqual(
            self.database.get_source_from_handle(first.handle).get_title(), "Source 0"
        )
        self.assertTrue(self.database.has_source_handle(second.handle))
        self.assertEqual(
            self.database.get_citation_from_handle(
                citation.handle
            ).get_reference_handle(),
            second.handle,
        )

    def test_reference_inventory_yields_and_renders_in_bounded_batches(self) -> None:
        """A large optional list yields to GTK and retains sorted unique rows."""
        first = self.records["Source"][0]
        with DbTxn("Fictional source references", self.database) as txn:
            for _index in range(75):
                citation = lib.Citation()
                citation.set_reference_handle(first.handle)
                self.database.add_citation(citation, txn)

        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        consumed: dict[str, list[tuple[str, str]]] = {}
        find_backlinks = self.database.find_backlink_handles

        def tracked_backlinks(handle: str, include_classes: Any = None) -> Any:
            for reference in find_backlinks(handle, include_classes):
                consumed.setdefault(handle, []).append(reference)
                yield reference
                if handle == first.handle and len(consumed[handle]) == 1:
                    consumed[handle].append(reference)
                    yield reference

        with (
            patch.object(
                self.database, "find_backlink_handles", side_effect=tracked_backlinks
            ),
            patch(
                "gramps.gui.mergeworkspace.navigation_label",
                side_effect=lambda _database, _kind, handle: (handle, None),
            ),
        ):
            panel.references.set_expanded(True)
            self.assertEqual(consumed, {})
            source = panel.reference_load_source
            GLib.source_remove(source)
            panel.reference_load_source = 0

            self.assertTrue(panel.cb_reference_batch())
            self.assertGreater(len(consumed[first.handle]), 0)
            self.assertLess(len(consumed[first.handle]), 75)
            self.assertFalse(panel.references_loaded)

            turns = 0
            while panel.cb_reference_batch():
                turns += 1
                self.assertLess(turns, 100)

        self.assertTrue(panel.references_loaded)
        section = panel.reference_sections[0]
        expected = [handle for _kind, handle in sorted(set(consumed[first.handle]))]
        rows = [child.get_text() for child in section["body"].get_children()]
        self.assertEqual(rows, expected)
        self.assertEqual(len(rows), len(set(rows)))

    def test_collapsing_during_load_does_not_start_duplicate_work(self) -> None:
        """Expansion and decision changes reuse the existing inventory loader."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        panel.references.set_expanded(True)
        source = panel.reference_load_source
        sections = len(panel.reference_sections)

        panel.references.set_expanded(False)
        panel.references.set_expanded(True)
        dialog.get_widget("title_btn2").set_active(True)

        self.assertEqual(panel.reference_load_source, source)
        self.assertEqual(len(panel.reference_sections), sections)
        self.assertTrue(panel.reference_loading)
        GLib.source_remove(source)
        panel.reference_load_source = 0

    def test_closing_cancels_pending_reference_reads(self) -> None:
        """A destroyed dialog cannot continue querying or updating its widgets."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        reads: list[str] = []

        def tracked_backlinks(handle: str, _include_classes: Any = None) -> Any:
            reads.append(handle)
            yield "Citation", "fictional-reference"

        with patch.object(
            self.database, "find_backlink_handles", side_effect=tracked_backlinks
        ):
            panel.references.set_expanded(True)
            dialog.window.destroy()
            self.assertEqual(reads, [])
            self.assertFalse(panel.cb_reference_batch())

        self.assertEqual(reads, [])
        self.assertFalse(panel.reference_loading)
        self.assertEqual(panel.reference_load_source, 0)
        self.assertEqual(panel.reference_sections, [])

    def test_empty_and_unavailable_references_have_distinct_states(self) -> None:
        """Only completed empty sections say none; stale handles stay visible."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        first, second = panel.records
        with (
            patch.object(
                self.database,
                "find_backlink_handles",
                side_effect=lambda *_args: iter(()),
            ),
            patch.object(first, "get_referenced_handles_recursively", return_value=[]),
            patch.object(second, "get_referenced_handles_recursively", return_value=[]),
        ):
            panel.references.set_expanded(True)
            source = panel.reference_load_source
            GLib.source_remove(source)
            panel.reference_load_source = 0
            while panel.cb_reference_batch():
                pass

        self.assertEqual(value_text(panel.reference_body).count("None recorded"), 4)

        dialog2 = self.open_merge("Source")
        panel2 = dialog2.merge_workspace
        first2, second2 = panel2.records

        def one_missing_reference(handle: str) -> Any:
            if handle == first2.handle:
                return iter((("Citation", "fictional-missing"),))
            return iter(())

        with (
            patch.object(
                self.database,
                "find_backlink_handles",
                side_effect=one_missing_reference,
            ),
            patch.object(first2, "get_referenced_handles_recursively", return_value=[]),
            patch.object(
                second2, "get_referenced_handles_recursively", return_value=[]
            ),
            patch(
                "gramps.gui.mergeworkspace.navigation_label",
                side_effect=HandleError("fictional-missing"),
            ),
        ):
            panel2.references.set_expanded(True)
            source = panel2.reference_load_source
            GLib.source_remove(source)
            panel2.reference_load_source = 0
            while panel2.cb_reference_batch():
                pass

        self.assertIn(
            "Unavailable record · fictional-missing", value_text(panel2.reference_body)
        )
        self.assertEqual(
            panel2.reference_sections[0]["progress"].get_text(),
            "References loaded: 1",
        )

    def test_reference_detail_failure_keeps_row_and_continues_loading(self) -> None:
        """A failed middle detail keeps its identity and does not stall later rows."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        panel.references.set_expanded(True)
        source = panel.reference_load_source
        GLib.source_remove(source)
        panel.reference_load_source = 0
        for section in panel.reference_sections:
            section["factory"] = lambda: iter(())
        panel.reference_sections[0]["factory"] = lambda: iter(
            (
                ("Citation", "fictional-first"),
                ("Citation", "fictional-middle"),
                ("Citation", "fictional-third"),
            )
        )

        def load_detail(_database: Any, kind: str, handle: str) -> tuple[str, None]:
            """Return first/third details while raising for the fictional middle."""
            if handle == "fictional-middle":
                raise RuntimeError("fictional formatter failure")
            return f"{kind} detail · {handle}", None

        with patch(
            "gramps.gui.mergeworkspace.navigation_label", side_effect=load_detail
        ):
            self.finish_reference_loading(panel)

        section = panel.reference_sections[0]
        self.assertTrue(panel.references_loaded)
        self.assertFalse(panel.reference_loading)
        self.assertEqual(panel.reference_load_source, 0)
        self.assertEqual(
            [child.get_text() for child in section["body"].get_children()],
            [
                "Citation detail · fictional-first",
                "Reference details unavailable · Citation · fictional-middle",
                "Citation detail · fictional-third",
            ],
        )
        self.assertEqual(
            section["progress"].get_text(),
            "Some reference details could not be loaded.",
        )
        self.assertFalse(section["failed"])
        self.assertTrue(section["details_failed"])
        self.assertTrue(panel.reference_retry_button.get_visible())
        self.assertTrue(all(item["prepared"] for item in panel.reference_sections))
        self.assertTrue(
            all(
                not item["progress"].get_text().startswith("Loading")
                for item in panel.reference_sections
            )
        )

    def test_reference_retry_replaces_failed_rows_and_preserves_merge_choices(
        self,
    ) -> None:
        """A successful retry clears errors without duplicate rows or writes."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        dialog.get_widget("handle_btn2").set_active(True)
        first_radio = panel.fields[0][1]
        radios = first_radio.get_group()
        radios[-1].set_active(True)
        choices_before = (
            dialog.get_widget("handle_btn1").get_active(),
            dialog.get_widget("handle_btn2").get_active(),
            tuple(button.get_active() for button in radios),
        )
        records_before = [record.serialize() for record in panel.records]
        first, _second = panel.records
        references = (
            ("Citation", "fictional-first"),
            ("Citation", "fictional-middle"),
            ("Citation", "fictional-third"),
        )
        fail_middle = True

        def backlinks(handle: str) -> Any:
            """Return the same fictional list on each read-only attempt."""
            return iter(references if handle == first.handle else ())

        def load_detail(_database: Any, kind: str, handle: str) -> tuple[str, None]:
            """Fail the middle detail once, then return all rows normally."""
            if handle == "fictional-middle" and fail_middle:
                raise RuntimeError("fictional transient failure")
            return f"{kind} detail · {handle}", None

        with (
            patch.object(self.database, "find_backlink_handles", side_effect=backlinks),
            patch.object(first, "get_referenced_handles_recursively", return_value=[]),
            patch.object(
                panel.records[1], "get_referenced_handles_recursively", return_value=[]
            ),
            patch(
                "gramps.gui.mergeworkspace.navigation_label", side_effect=load_detail
            ),
        ):
            panel.references.set_expanded(True)
            self.finish_reference_loading(panel)
            self.assertTrue(panel.reference_retry_button.get_visible())
            fail_middle = False
            panel.reference_retry_button.clicked()
            pending_source = panel.reference_load_source
            section_count = len(panel.reference_sections)
            panel.reference_retry_button.clicked()
            self.assertEqual(panel.reference_load_source, pending_source)
            self.assertEqual(len(panel.reference_sections), section_count)
            self.finish_reference_loading(panel)

        rows = [
            child.get_text()
            for child in panel.reference_sections[0]["body"].get_children()
        ]
        self.assertEqual(
            rows,
            [
                "Citation detail · fictional-first",
                "Citation detail · fictional-middle",
                "Citation detail · fictional-third",
            ],
        )
        self.assertEqual(len(rows), len(set(rows)))
        self.assertFalse(panel.reference_retry_button.get_visible())
        self.assertEqual(
            panel.reference_sections[0]["progress"].get_text(),
            "References loaded: 3",
        )
        self.assertEqual(
            choices_before,
            (
                dialog.get_widget("handle_btn1").get_active(),
                dialog.get_widget("handle_btn2").get_active(),
                tuple(button.get_active() for button in radios),
            ),
        )
        self.assertEqual(
            [record.serialize() for record in panel.records], records_before
        )

    def test_reference_retry_repeats_list_failure_and_close_cancels_retry(self) -> None:
        """Repeated errors stay retryable, and closing cancels queued reads."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        read_calls = 0

        def failed_backlinks(_handle: str) -> Any:
            """Raise an enumeration error for each fictional section."""
            nonlocal read_calls
            read_calls += 1
            raise RuntimeError("fictional backlink failure")

        with patch.object(
            self.database, "find_backlink_handles", side_effect=failed_backlinks
        ):
            panel.references.set_expanded(True)
            self.finish_reference_loading(panel)
            self.assertTrue(panel.reference_retry_button.get_visible())
            self.assertEqual(
                panel.reference_sections[0]["progress"].get_text(),
                "References could not be loaded.",
            )
            panel.reference_retry_button.clicked()
            self.finish_reference_loading(panel)
            self.assertEqual(
                panel.reference_sections[0]["progress"].get_text(),
                "References could not be loaded.",
            )
            self.assertTrue(panel.reference_retry_button.get_visible())
            self.assertGreaterEqual(read_calls, 2)

            panel.reference_retry_button.clicked()
            pending_source = panel.reference_load_source
            self.assertTrue(pending_source)
            dialog.window.destroy()

        self.assertTrue(panel.reference_cancelled)
        self.assertFalse(panel.reference_loading)
        self.assertEqual(panel.reference_load_source, 0)
        self.assertEqual(panel.reference_sections, [])

    def test_note_buffer_and_selected_body_survive(self) -> None:
        """The original styled note buffer stays mounted and chosen text is clear."""
        note = self.records["Note"][1]
        note.set("Styled note β <copy>")
        with DbTxn("Update fictional styled merge note", self.database) as txn:
            self.database.commit_note(note, txn)
        dialog = self.open_merge("Note")
        buffer = dialog.get_widget("text2").get_buffer()
        text_view = dialog.get_widget("text2")
        self.assertTrue(text_view.get_can_focus())
        dialog.get_widget("text_btn2").set_active(True)
        self.assertIs(dialog.get_widget("text2").get_buffer(), buffer)
        panel = getattr(dialog, "merge_workspace")
        self.assertIn("Styled note β <copy>", value_text(panel.proposed))
        self.assertIn("not concatenated", value_text(panel.proposed))
        self.assertTrue(
            str(buffer.get_text(*buffer.get_bounds(), True)).startswith(
                "Styled note β <copy>"
            )
        )

    def test_merge_tab_order_skips_static_captions_and_keeps_actions_reachable(
        self,
    ) -> None:
        """Captions remain accessible but do not interrupt forward/reverse Tab."""
        dialog = self.open_merge("Source")
        panel = dialog.merge_workspace
        panel.references.set_expanded(True)
        self.finish_reference_loading(panel)
        panel.reference_retry_button.show()
        dialog.window.show_all()
        panel.reference_retry_button.show()

        def descendants(widget: Gtk.Widget) -> list[Gtk.Widget]:
            """Collect native controls for focus and accessibility assertions."""
            result = [widget]
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    result.extend(descendants(child))
            return result

        widgets = descendants(dialog.window)
        static_captions = {
            "Field",
            "Record 1",
            "Record 2",
            "Status",
            "Decision",
            "Same",
            "Different",
            "Proposed result",
        }
        captions = [
            widget
            for widget in widgets
            if isinstance(widget, Gtk.Label) and widget.get_text() in static_captions
        ]
        self.assertTrue(captions)
        for caption in captions:
            self.assertFalse(caption.get_selectable())
            self.assertFalse(caption.get_can_focus())
            self.assertEqual(caption.get_accessible().get_name(), caption.get_text())

        def traverse(direction: Gtk.DirectionType) -> list[Gtk.Widget]:
            """Use GTK's native child-focus traversal until it cycles."""
            start = dialog.get_widget("handle_btn1")
            start.grab_focus()
            order: list[Gtk.Widget] = [start]
            for _index in range(len(widgets) * 2):
                if not dialog.window.child_focus(direction):
                    break
                focused = dialog.window.get_focus()
                if focused is None or focused in order:
                    break
                order.append(focused)
            return order

        forward = traverse(Gtk.DirectionType.TAB_FORWARD)
        backward = traverse(Gtk.DirectionType.TAB_BACKWARD)
        for order in (forward, backward):
            self.assertFalse(any(caption in order for caption in captions))
        merge_action = dialog.get_widget("source_ok")
        focus_targets = (
            panel.fields[0][1],
            panel.references,
            panel.reference_retry_button,
            merge_action,
        )
        for target in focus_targets:
            self.assertTrue(target.get_visible())
            self.assertTrue(target.get_sensitive())
            self.assertTrue(target.get_can_focus())
        reference_identity = next(
            widget
            for widget in widgets
            if isinstance(widget, Gtk.Label)
            and widget.get_text().startswith("Record 1 · ")
        )
        self.assertTrue(reference_identity.get_selectable())
        self.assertTrue(reference_identity.get_can_focus())
        value_widget = panel.fields[0][2]
        self.assertTrue(value_widget.get_can_focus())
        choices_before = tuple(
            widget.get_active()
            for widget in (
                dialog.get_widget("handle_btn1"),
                dialog.get_widget("handle_btn2"),
                panel.fields[0][1],
            )
        )
        records_before = [record.serialize() for record in panel.records]
        traverse(Gtk.DirectionType.TAB_FORWARD)
        traverse(Gtk.DirectionType.TAB_BACKWARD)
        self.assertEqual(
            tuple(
                widget.get_active()
                for widget in (
                    dialog.get_widget("handle_btn1"),
                    dialog.get_widget("handle_btn2"),
                    panel.fields[0][1],
                )
            ),
            choices_before,
        )
        self.assertEqual(
            [record.serialize() for record in panel.records], records_before
        )

    def test_readonly_disables_native_apply(self) -> None:
        """Read-only trees can be reviewed without enabling a write action."""
        self.database.readonly = True
        dialog = self.open_merge("Source")
        self.assertFalse(dialog.get_widget("source_ok").get_sensitive())

    def test_result_identifier_follows_its_independent_choice(self) -> None:
        """A surviving internal identity can take the other record's public ID."""
        dialog = self.open_merge("Source")
        dialog.get_widget("gramps_btn2").set_active(True)
        text = value_text(getattr(dialog, "merge_workspace").proposed)
        self.assertIn("Keep record 1 identity", text)
        self.assertIn("Resulting ID: " + self.records["Source"][1].gramps_id, text)

    def test_note_formatting_differences_have_distinct_status(self) -> None:
        """Identical words with different formatting are not equivalent notes."""
        first, second = self.records["Note"]
        first.set("Same text")
        second.set_styledtext(
            lib.StyledText(
                "Same text",
                [lib.StyledTextTag(lib.StyledTextTagType.BOLD, True, [(0, 4)])],
            )
        )
        with DbTxn("Fictional styled notes", self.database) as txn:
            self.database.commit_note(first, txn)
            self.database.commit_note(second, txn)
        dialog = self.open_merge("Note")
        self.assertEqual(
            dialog.get_widget("table1").get_child_at(3, 1).get_text(), "Different"
        )
        self.assertTrue(dialog.get_widget("text_btn2").get_sensitive())

    def test_automatic_place_title_stays_hidden(self) -> None:
        """Automatically derived Place titles must not become blank preview fields."""
        original = config.get("preferences.place-auto")
        self.addCleanup(config.set, "preferences.place-auto", original)
        config.set("preferences.place-auto", True)
        dialog = self.open_merge("Place")
        self.assertFalse(dialog.get_widget("title1").get_visible())
        panel = getattr(dialog, "merge_workspace")
        self.assertNotIn("Title", [field[0] for field in panel.fields])
        dialog.window.hide()
        config.set("preferences.place-auto", False)
        manual = self.open_merge("Place")
        self.assertTrue(manual.get_widget("title1").get_visible())
        self.assertIn(
            "Title", [field[0] for field in getattr(manual, "merge_workspace").fields]
        )

    def test_classic_and_addon_windows_are_untouched(self) -> None:
        """Classic and add-on controllers retain their original presentation."""
        config.set("interface.modern-workspace", False)
        dialog = self.open_merge("Source")
        self.assertFalse(hasattr(dialog, "merge_workspace"))
        config.set("interface.modern-workspace", True)
        original = type(dialog).__module__
        with patch.object(type(dialog), "__module__", "addon.custom_merge"):
            present_merge(dialog)
        self.assertFalse(hasattr(dialog, "merge_workspace"))
        self.assertEqual(type(dialog).__module__, original)


if __name__ == "__main__":
    unittest.main()
