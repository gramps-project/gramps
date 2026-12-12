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
"""Exercise detached presets against native options and a disposable tree."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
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
from gramps.gen.dbstate import DbState
from gramps.gen.errors import ValidationError
from gramps.gen.filters import GenericFilter, FilterList
from gramps.gen.filters.rules.person import HasIdOf, MatchesFilter
from gramps.gen.lib import Person
from gramps.gen.plug.report import CATEGORY_TEXT
from gramps.gen.plug import _options as tool_options
from gramps.gen.plug.report import _options as report_options
from gramps.gen.plug.menu import (
    BooleanListOption,
    DestinationOption,
    EnumeratedListOption,
    FilterOption,
    Menu,
    NumberOption,
    PersonOption,
    TextOption,
)
from gramps.gui.plug._guioptions import (
    GuiBooleanListOption,
    GuiDestinationOption,
    GuiPersonOption,
    GuiTextOption,
)
from gramps.gui.plug.report._papermenu import PaperFrame
from gramps.gui.plug.report._fileentry import FileEntry
from gramps.gui.plug.report._presets import (
    PresetStore,
    ReportPresets,
    capture_report,
    decode_value,
    encode_value,
    restore_report,
)
from gramps.gui.plug.report._docreportdialog import DocReportDialog
from gramps.gui.plug.report._graphreportdialog import GraphReportDialog
from gramps.gui.plug.report._reportdialog import (
    ReportDialog,
    _show_report_failure,
    report,
)
from gramps.plugins.db.dbapi.sqlite import SQLite


# -------------------------------------------------------------------------
# SavedOptionsTest
# -------------------------------------------------------------------------
class SavedOptionsTest(unittest.TestCase):
    """Protect the option files shared by reports and plug-ins."""

    def test_partial_load_preserves_all_previous_options(self) -> None:
        """A damaged final module must not publish earlier modules or paper choices."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "report_options.xml")
            path.write_text(
                '<options><last-common><paper name="A4"/></last-common><module name="Original"/></options>',
                encoding="utf-8",
            )
            collection = report_options.OptionListCollection(str(path))
            for damaged in (
                '<options><last-common><paper name="A3"/></last-common><module name="Other"/>',
                '<options><last-common><margin number="9" value="10"/></last-common></options>',
                "<!DOCTYPE options><options/>",
                "<unrelated/>",
            ):
                path.write_text(damaged, encoding="utf-8")
                collection.parse()
                self.assertIsNotNone(collection.load_error)
                self.assertEqual(collection.get_last_paper_name(), "A4")
                self.assertEqual(collection.get_module_names(), ["Original"])
                collection.save()
                self.assertEqual(path.read_text(encoding="utf-8"), damaged)

    def test_stale_and_interrupted_writes_preserve_newer_settings(self) -> None:
        """Retry failed writes and never roll back another open editor's changes."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "options.xml")
            for collection_type in (
                tool_options.OptionListCollection,
                report_options.OptionListCollection,
                report_options.DocOptionListCollection,
            ):
                with self.subTest(collection=collection_type):
                    path.write_text(
                        '<options><module name="Fictional"/></options>',
                        encoding="utf-8",
                    )
                    first = collection_type(str(path))
                    second = collection_type(str(path))
                    values = ["Résumé & introduction", "Fictional <name>"]
                    first.get_option_list("Fictional").set_option("lines", values)
                    first.save()
                    saved = path.read_bytes()
                    self.assertEqual(
                        collection_type(str(path))
                        .get_option_list("Fictional")
                        .get_options()["lines"],
                        values,
                    )
                    second.save()
                    self.assertEqual(path.read_bytes(), saved)
                    first.get_option_list("Fictional").set_option(
                        "lines", ["New draft"]
                    )
                    with (
                        patch.object(
                            tool_options,
                            "replace_config_file",
                            side_effect=OSError("Fictional failure"),
                        ),
                        self.assertRaises(OSError),
                    ):
                        first.save()
                    self.assertEqual(path.read_bytes(), saved)
                    first.save()
                    self.assertNotEqual(path.read_bytes(), saved)
                    self.assertEqual(list(Path(folder).iterdir()), [path])


# -------------------------------------------------------------------------
# ReportPresetsTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ReportPresetsTest(unittest.TestCase):
    """Preserve typed options, record identities and failure atomicity."""

    def setUp(self) -> None:
        """Use isolated storage and real native controls with fictional records."""
        self.directory = TemporaryDirectory()
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.state = DbState()
        self.state.db = self.database
        self.person = Person()
        self.person.get_primary_name().set_first_name("Fictional preset person")
        with DbTxn("Fictional preset record", self.database) as txn:
            self.database.add_person(self.person, txn)
        self.menu = Menu()
        self.person_option = PersonOption("Person")
        self.person_option.set_value(self.person.gramps_id)
        self.number = NumberOption("Generations", 4, 1, 20)
        self.text = TextOption("Introduction", ["First line", "Second line"])
        self.flags = BooleanListOption("Events")
        self.flags.add_button("Birth", True)
        self.flags.add_button("Death", False)
        for name, option in (
            ("person", self.person_option),
            ("number", self.number),
            ("text", self.text),
            ("flags", self.flags),
        ):
            self.menu.add_option("Report", name, option)
        self.window = Gtk.Window()
        self.uistate = Mock()
        self.uistate.get_active.return_value = self.person.handle
        self.uistate.window = self.window
        self.widgets: list[Gtk.Widget] = [
            GuiBooleanListOption(self.flags, self.state, self.uistate, [], True),
            GuiTextOption(self.text, self.state, self.uistate, [], True),
            GuiPersonOption(self.person_option, self.state, self.uistate, [], True),
        ]
        self.dialog = SimpleNamespace(
            db=self.database,
            dbstate=self.state,
            raw_name="fictional-report",
            category=1,
            options=SimpleNamespace(menu=self.menu, options_dict={}),
            format_menu=None,
            window=self.window,
            on_ok_clicked=Mock(side_effect=AssertionError("Generation is forbidden")),
            make_document=Mock(side_effect=AssertionError("Generation is forbidden")),
            ok=Gtk.Button(),
        )
        self.store = PresetStore(Path(self.directory.name) / "presets.json")

    def tearDown(self) -> None:
        """Close only this test's widgets, database and files."""
        for widget in self.widgets:
            widget.destroy()
        self.window.destroy()
        self.database.close()
        self.directory.cleanup()

    def test_destination_mode_preserves_path_and_blocked_signals(self) -> None:
        """Folder mode with no extension must not erase a website destination."""
        target = str(Path(self.directory.name) / "Fictional Zoë")
        option = DestinationOption("Website", target)
        widget = GuiDestinationOption(option, self.state, self.uistate, [], True)
        self.widgets.append(widget)
        entry, button = widget.get_children()
        option.set_directory_entry(True)
        self.assertEqual(option.get_value(), target)
        self.assertEqual(entry.get_text(), target)
        self.assertEqual(entry.get_accessible().get_name(), "Website")
        folder_label = button.get_accessible().get_name()
        self.assertTrue(folder_label)
        option.set_extension(".tar.gz")
        option.set_directory_entry(False)
        self.assertNotEqual(button.get_accessible().get_name(), folder_label)
        self.assertEqual(entry.get_text(), target + ".tar.gz")
        option.set_directory_entry(True)
        self.assertEqual(entry.get_text(), target)
        option.disable_signals()
        entry.set_text("")
        self.assertFalse(option.signals_enabled())
        option.enable_signals()
        option.set_directory_entry(False)
        self.assertEqual(option.get_value(), "")
        widget.clean_up()

    def test_destination_confirmation_and_stale_response(self) -> None:
        """Notify exactly once, and never accept a response for a replaced target."""
        option = DestinationOption("Website", "Before.tar.gz")
        option.set_extension(".tar.gz")
        widget = GuiDestinationOption(option, self.state, self.uistate, [], True)
        self.widgets.append(widget)
        entry, button = widget.get_children()
        changed = Mock()
        option.connect("value-changed", changed)
        with patch("gramps.gui.dialog.Gtk.FileChooserDialog") as chooser:
            dialog = chooser.return_value
            dialog.run.return_value = Gtk.ResponseType.CANCEL
            button.clicked()
            dialog.get_filename.assert_not_called()
            changed.assert_not_called()
            dialog.run.return_value = Gtk.ResponseType.OK
            dialog.get_filename.return_value = "Chosen"
            button.clicked()
            self.assertEqual(entry.get_text(), "Chosen.tar.gz")
            changed.assert_called_once_with()

            def cb_replace_target() -> str:
                """Simulate a different report being selected during the modal loop."""
                option.set_value("Newer.tar.gz")
                return "Stale"

            dialog.get_filename.side_effect = cb_replace_target
            button.clicked()
            self.assertEqual(entry.get_text(), "Newer.tar.gz")
            self.assertEqual(dialog.destroy.call_count, 3)
        widget.clean_up()

    def test_report_chooser_uses_current_directory_and_bounds_parent_walk(self) -> None:
        """A missing root must terminate, even if no ancestor is accessible."""
        widget = FileEntry("initial.pdf", "Report", self.window)
        self.widgets.append(widget)
        edited = Path(self.directory.name) / "missing" / "edited.pdf"
        widget.entry.set_text(str(edited))
        with patch("gramps.gui.dialog.Gtk.FileChooserDialog") as chooser:
            dialog = chooser.return_value
            dialog.run.return_value = Gtk.ResponseType.CANCEL
            widget.button.clicked()
            dialog.set_current_folder.assert_called_once_with(self.directory.name)
            dialog.set_current_name.assert_called_once_with("edited.pdf")
            self.assertEqual(widget.get_full_path(0), str(edited))
            widget.set_directory_entry(True)
            dialog.reset_mock()
            with patch("gramps.gui.dialog.os.path.isdir", side_effect=[False] * 2):
                widget.entry.set_text(edited.anchor)
                widget.cb_select_file(widget.button)
            dialog.set_current_folder.assert_not_called()
            dialog.set_current_name.assert_not_called()
            dialog.destroy.assert_called_once_with()
            dialog.run.side_effect = RuntimeError("Chooser unavailable")
            with self.assertRaises(RuntimeError):
                widget.cb_select_file(widget.button)
            self.assertEqual(dialog.destroy.call_count, 2)
            self.assertEqual(widget.get_full_path(0), edited.anchor)

    def test_translated_options_are_replaced_together(self) -> None:
        """Keep report-language descriptions in sync with the displayed choices."""
        option = EnumeratedListOption("Privacy", 0)
        changed = Mock()
        option.connect("options-changed", changed)
        translation = "gramps.gen.plug.menu._enumeratedlist._"
        with patch(translation, side_effect=lambda text: "Translated " + text):
            option.add_item(0, "First", xml_item=True)
            option.set_items(iter([(1, "Second")]), xml_items=True)
        self.assertEqual(option.get_items(), [(1, "Translated Second")])
        self.assertEqual(option.get_items(True), [(1, "Second")])
        with patch(translation, side_effect=ValueError("Translation unavailable")):
            with self.assertRaises(ValueError):
                option.set_items([(2, "Third")], xml_items=True)
        self.assertEqual(option.get_items(), [(1, "Translated Second")])
        self.assertEqual(option.get_items(True), [(1, "Second")])
        self.assertEqual(changed.call_count, 2)
        option.set_items([(3, "Local")])
        self.assertEqual(option.get_items(True), [])
        option.add_item(4, "Fourth", xml_item=True)
        option.clear()
        self.assertEqual(option.get_items(), [])
        self.assertEqual(option.get_items(True), [])

    def test_typed_codec(self) -> None:
        """Nested values retain exact scalar, list and tuple types."""
        value: dict[str, Any] = {
            "sample": [None, True, 2, 2.5, "<literal>", (1, False)],
            "tuple": ([], {}),
        }
        self.assertEqual(
            decode_value(json.loads(json.dumps(encode_value(value)))), value
        )
        for invalid in (float("nan"), float("inf"), object(), {1: "invalid key"}):
            with self.assertRaises(ValidationError):
                encode_value(invalid)
        with self.assertRaises(ValidationError):
            decode_value(["int", True])

    def test_native_widgets_round_trip(self) -> None:
        """Saving and loading preserves native BooleanList, Person and Text values."""
        before = self.person.serialize()
        self.flags.set_value("False,True")
        self.text.set_value(["Preset line", "Second preset line"])
        self.number.set_available(False)
        saved = capture_report(self.dialog)
        self.store.save("Research", saved)
        self.flags.set_value("True,False")
        self.text.set_value(["Changed"])
        self.number.set_value(7)
        restore_report(self.dialog, self.store.read()[0]["snapshot"])
        self.assertEqual(capture_report(self.dialog), saved)
        self.assertEqual(self.flags.get_selected(), ["Death"])
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).serialize(), before
        )
        self.dialog.on_ok_clicked.assert_not_called()
        self.dialog.make_document.assert_not_called()

    def test_schema_tree_and_record_rejection(self) -> None:
        """Wrong trees, changed schemas and reused IDs fail before setting options."""
        saved = capture_report(self.dialog)
        wrong = deepcopy(saved)
        wrong["tree"] = ("other", "tree", "path")
        for snapshot in (wrong, {**saved, "options": {}}):
            with patch.object(self.number, "set_value") as setter:
                with self.assertRaises(ValidationError):
                    restore_report(self.dialog, snapshot)
                setter.assert_not_called()
        old_id = self.person.gramps_id
        with DbTxn("Replace fictional identity", self.database) as txn:
            self.database.remove_person(self.person.handle, txn)
            replacement = Person()
            replacement.gramps_id = old_id
            self.database.add_person(replacement, txn)
        with self.assertRaises(ValidationError):
            restore_report(self.dialog, saved)

    def test_rejected_value_rolls_back_controls(self) -> None:
        """A native setter rejecting one saved value restores the previous state."""
        saved = capture_report(self.dialog)
        self.number.set_value(7)
        before = capture_report(self.dialog)
        original = self.number.set_value

        def reject_saved(value: int) -> None:
            """Simulate an add-on refusing just the requested saved value."""
            original(6 if value == 4 else value)

        with patch.object(self.number, "set_value", side_effect=reject_saved):
            with self.assertRaises(ValidationError):
                restore_report(self.dialog, saved)
        self.assertEqual(capture_report(self.dialog), before)

    def test_swallowed_callback_failure_cannot_report_success(self) -> None:
        """Stored values alone cannot conceal a failing native option callback."""
        saved = capture_report(self.dialog)
        self.number.set_value(7)
        before = capture_report(self.dialog)

        def cb_fail_saved() -> None:
            """Fail after the native option already accepted the saved value."""
            if self.number.get_value() == 4:
                raise ValueError("Fictional callback failure")

        connection = self.number.connect("value-changed", cb_fail_saved)
        with patch.object(self.number, "_warn"):
            with self.assertRaises(ValidationError):
                restore_report(self.dialog, saved)
        self.number.disconnect(connection)
        self.assertEqual(capture_report(self.dialog), before)
        self.assertTrue(self.dialog.ok.get_sensitive())

    def test_failed_rollback_disables_generation(self) -> None:
        """An add-on that also fails rollback cannot leave an executable report."""
        saved = capture_report(self.dialog)
        self.number.set_value(7)

        def cb_fail() -> None:
            """Simulate a persistently broken extension callback."""
            raise ValueError("Fictional persistent failure")

        connection = self.number.connect("value-changed", cb_fail)
        with patch.object(self.number, "_warn"):
            with self.assertRaises(ValidationError):
                restore_report(self.dialog, saved)
        self.number.disconnect(connection)
        self.assertFalse(self.dialog.ok.get_sensitive())

    def test_gtk_format_callback_failure_rolls_back(self) -> None:
        """A swallowed GTK format error is detected even when values look valid."""
        combo = Gtk.ComboBoxText()
        combo.FORMATS = [
            {"type": "first", "class": str, "ext": "txt"},
            {"type": "second", "class": int, "ext": "txt"},
        ]
        combo.append_text("First")
        combo.append_text("Second")
        combo.set_active(0)
        self.widgets.append(combo)
        self.dialog.format_menu = combo
        saved = capture_report(self.dialog)
        combo.set_active(1)
        before = capture_report(self.dialog)

        def cb_fail_saved(widget: Gtk.ComboBox) -> None:
            """Simulate a document widget rebuild failing after a format change."""
            if widget.get_active() == 0:
                raise ValueError("Fictional GTK format failure")

        combo.connect("changed", cb_fail_saved)
        with patch("sys.excepthook") as diagnostic:
            with self.assertRaises(ValidationError):
                restore_report(self.dialog, saved)
            self.assertEqual(diagnostic.call_count, 1)
        self.assertEqual(capture_report(self.dialog), before)

    def test_filter_dependencies_and_reused_ids(self) -> None:
        """Nested filter edits and reused IDs invalidate saved selection identity."""
        outer, inner = GenericFilter(), GenericFilter()
        outer.set_name("Outer")
        inner.set_name("Inner")
        outer.add_rule(MatchesFilter(["Inner"]))
        inner.add_rule(HasIdOf([self.person.gramps_id]))
        registry = FilterList(str(Path(self.directory.name) / "filters.xml"))
        registry.filter_namespaces = {"Person": [outer, inner]}
        option = FilterOption("People", 0)
        option.set_filters([outer])
        self.menu.add_option("Report", "filter", option)
        self.person_option.set_value("")
        with patch("gramps.gen.filters.CustomFilters", registry):
            saved = capture_report(self.dialog)
            restore_report(self.dialog, saved)
            inner.set_invert(True)
            with patch.object(self.number, "set_value") as setter:
                with self.assertRaises(ValidationError):
                    restore_report(self.dialog, saved)
                setter.assert_not_called()
            inner.set_invert(False)
            with DbTxn("Reused filter identity", self.database) as txn:
                self.database.remove_person(self.person.handle, txn)
                replacement = Person()
                replacement.gramps_id = self.person.gramps_id
                self.database.add_person(replacement, txn)
            with self.assertRaises(ValidationError):
                restore_report(self.dialog, saved)

    def test_malformed_store_keeps_native_controls_available(self) -> None:
        """Bad preset contents never prevent opening the existing report dialog."""
        for content in (
            "[]",
            '{"version":1,"entries":[[],null]}',
            '{"version":1,"entries":["list",[["dict",{}]]]}',
        ):
            self.store.path.write_text(content, encoding="utf-8")
            panel = ReportPresets(self.dialog, self.store)
            try:
                self.assertIn("could not be read", panel.status.get_text())
                self.assertEqual(self.store.path.read_text(encoding="utf-8"), content)
            finally:
                panel.destroy()

    def test_filter_capture_does_not_load_or_mutate_addons(self) -> None:
        """Preset inspection preserves every loaded namespace without suppliers."""
        custom = GenericFilter()
        custom.set_name("Fictional extension filter")
        custom.add_rule(HasIdOf([self.person.gramps_id]))
        registry = FilterList(str(Path(self.directory.name) / "filters.xml"))
        registry.filter_namespaces = {"Extension records": [custom]}
        definitions = registry.filter_namespaces["Extension records"]
        option = FilterOption("People", 0)
        option.set_filters([custom])
        self.menu.add_option("Report", "filter", option)
        with (
            patch("gramps.gen.filters.CustomFilters", registry),
            patch.object(registry, "get_filters") as supplier,
            patch.object(registry, "get_filters_dict") as cached_supplier,
        ):
            saved = capture_report(self.dialog)
            restore_report(self.dialog, saved)
            self.assertIs(registry.filter_namespaces["Extension records"], definitions)
            self.assertEqual(definitions, [custom])
            self.assertEqual(registry._cached, {})
            supplier.assert_not_called()
            cached_supplier.assert_not_called()
            custom.set_invert(True)
            with self.assertRaises(ValidationError):
                restore_report(self.dialog, saved)

    def test_atomic_failure_and_unknown_version_preserve_bytes(self) -> None:
        """Failed writes and unsupported values never replace an existing store."""
        saved = capture_report(self.dialog)
        self.store.save("Original", saved)
        original = self.store.path.read_bytes()
        with patch(
            "gramps.gui.plug.report._presets.os.replace",
            side_effect=OSError("Fictional failure"),
        ):
            with self.assertRaises(OSError):
                self.store.save("Another", saved)
        self.assertEqual(self.store.path.read_bytes(), original)
        with self.assertRaises(ValidationError):
            self.store.save("Unsupported", {**saved, "unknown": object()})
        self.assertEqual(self.store.path.read_bytes(), original)
        self.store.path.write_text('{"version":99}', encoding="utf-8")
        with self.assertRaises(ValidationError):
            self.store.save("Another", saved)
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), '{"version":99}')

    def test_compare_and_replace_detects_stale_creation_and_deletion(self) -> None:
        """A reviewed entry cannot overwrite an intervening write or deletion."""
        other = PresetStore(self.store.path)
        baseline = capture_report(self.dialog)
        self.store.save("Changed", baseline)
        self.number.set_value(8)
        intervening = capture_report(self.dialog)
        other.save("Changed", intervening)
        self.number.set_value(6)
        stale = capture_report(self.dialog)

        with self.assertRaisesRegex(ValidationError, "changed after it was reviewed"):
            self.store.save("Changed", stale, expected_snapshot=baseline)
        self.assertEqual(other.read()[0]["snapshot"], intervening)
        self.assertFalse(self.store.path.with_suffix(".lock").exists())

        other.save("Created", intervening)
        with self.assertRaisesRegex(ValidationError, "changed after it was reviewed"):
            self.store.save("Created", stale, expected_snapshot=None)

        other.save("Deleted", baseline)
        remaining = [item for item in other.read() if item["name"] != "Deleted"]
        self.store.path.write_text(
            json.dumps({"version": 1, "entries": encode_value(remaining)}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValidationError, "changed after it was reviewed"):
            self.store.save("Deleted", stale, expected_snapshot=baseline)

    def test_compare_and_replace_keeps_unrelated_intervening_updates(self) -> None:
        """A current target can be replaced without losing another new entry."""
        other = PresetStore(self.store.path)
        target_before = capture_report(self.dialog)
        self.store.save("Target", target_before)
        self.store.save("Unrelated", target_before)
        self.number.set_value(8)
        unrelated_after = capture_report(self.dialog)
        other.save("Unrelated", unrelated_after)
        self.number.set_value(6)
        target_after = capture_report(self.dialog)

        self.store.save("Target", target_after, expected_snapshot=target_before)
        entries = {item["name"]: item["snapshot"] for item in other.read()}
        self.assertEqual(entries["Target"], target_after)
        self.assertEqual(entries["Unrelated"], unrelated_after)

    def test_save_confirmation_rejects_intervening_replacement(self) -> None:
        """A stale confirmation keeps the other window's value and controls."""
        original = capture_report(self.dialog)
        self.store.save("Research", original)
        self.number.set_value(6)
        reviewed_options = capture_report(self.dialog)
        panel = ReportPresets(self.dialog, self.store)
        self.widgets.append(panel)
        panel.name.set_text("Research")
        other = PresetStore(self.store.path)
        self.number.set_value(8)
        intervening = capture_report(self.dialog)
        self.number.set_value(6)

        def cb_confirm() -> Gtk.ResponseType:
            """Simulate a second report window saving before confirmation."""
            other.save("Research", intervening)
            return Gtk.ResponseType.OK

        with (
            patch.object(Gtk.MessageDialog, "run", side_effect=cb_confirm),
            patch("gramps.gui.plug.report._presets.ErrorDialog") as error,
        ):
            panel.cb_save(Gtk.Button())

        self.assertEqual(other.read()[0]["snapshot"], intervening)
        self.assertEqual(capture_report(self.dialog), reviewed_options)
        self.assertEqual(panel.name.get_text(), "Research")
        self.assertIn("changed after it was reviewed", error.call_args.args[1])
        self.dialog.on_ok_clicked.assert_not_called()
        self.dialog.make_document.assert_not_called()

    def test_paper_restore_and_invalid_capture(self) -> None:
        """Metric, paper and margins restore after native unit-change callbacks."""
        paper = PaperFrame(True, "A4", 0)
        self.widgets.append(paper)
        self.dialog.paper_frame = paper
        paper.lmargin.set_text("1.25")
        saved = capture_report(self.dialog)
        paper.metric.set_active(False)
        paper.lmargin.set_text("3.5")
        restore_report(self.dialog, saved)
        self.assertEqual(capture_report(self.dialog), saved)
        paper.pwidth.set_text("invalid")
        with self.assertRaises(ValueError):
            capture_report(self.dialog)

    def test_save_cancel_and_load_do_not_generate(self) -> None:
        """Named UI save/load and cancelled replacement leave output explicit."""
        panel = ReportPresets(self.dialog, self.store)
        self.widgets.append(panel)
        self.assertFalse(panel.load.get_sensitive())
        self.assertEqual(
            panel.status.get_text(),
            "No saved presets for this report and family tree. "
            "Enter a name to save the current options.",
        )
        panel.name.set_text("Research")
        panel.cb_save(Gtk.Button())
        original = self.store.path.read_bytes()
        self.assertTrue(panel.load.get_sensitive())
        initial_options = capture_report(self.dialog)
        panel.choices.set_active(-1)
        self.assertFalse(panel.load.get_sensitive())
        self.assertEqual(
            panel.status.get_text(), "Choose a saved preset, then select Load."
        )
        self.assertEqual(capture_report(self.dialog), initial_options)
        self.assertEqual(self.store.path.read_bytes(), original)
        self.number.set_value(7)
        changed_options = capture_report(self.dialog)
        with patch.object(
            Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.CANCEL
        ):
            panel.cb_save(Gtk.Button())
        self.assertEqual(self.store.path.read_bytes(), original)
        self.assertEqual(capture_report(self.dialog), changed_options)
        panel.choices.set_active_id("Research")
        self.assertTrue(panel.load.get_sensitive())
        self.assertEqual(capture_report(self.dialog), changed_options)
        panel.cb_load(Gtk.Button())
        self.assertEqual(self.number.get_value(), 4)
        self.assertNotEqual(capture_report(self.dialog), changed_options)
        self.dialog.on_ok_clicked.assert_not_called()
        self.dialog.make_document.assert_not_called()

    def test_saved_preset_refresh_failure_does_not_repeat_write(self) -> None:
        """A saved preset stays successful when only its list refresh fails."""
        panel = ReportPresets(self.dialog, self.store)
        self.widgets.append(panel)
        panel.name.set_text("Research")
        options = capture_report(self.dialog)
        with patch.object(panel.store, "save", wraps=panel.store.save) as save:
            with patch.object(
                panel,
                "refresh",
                side_effect=[None, OSError("Fictional refresh failure")],
            ):
                panel.cb_save(Gtk.Button())

            self.assertEqual(save.call_count, 1)
            self.assertIn("Preset saved", panel.status.get_text())
            self.assertIn("could not be refreshed", panel.status.get_text())
            self.assertIn("No report was generated", panel.status.get_text())
            self.assertTrue(panel.retry_refresh.get_visible())
            self.assertEqual(panel.name.get_text(), "Research")
            self.assertEqual(capture_report(self.dialog), options)
            self.assertEqual(len(self.store.read()), 1)

            panel.cb_refresh(Gtk.Button())

            self.assertEqual(save.call_count, 1)
            self.assertIn("list refreshed", panel.status.get_text())
            self.assertFalse(panel.retry_refresh.get_visible())
            self.assertEqual(panel.name.get_text(), "Research")
            self.assertEqual(capture_report(self.dialog), options)
            self.dialog.on_ok_clicked.assert_not_called()
            self.dialog.make_document.assert_not_called()

    def test_post_save_refresh_failure_blocks_stale_preset_load(self) -> None:
        """A failed list refresh cannot apply the replaced cached snapshot."""
        original_snapshot = capture_report(self.dialog)
        self.store.save("Research", original_snapshot)
        self.number.set_value(7)
        updated_snapshot = capture_report(self.dialog)
        panel = ReportPresets(self.dialog, self.store)
        self.widgets.append(panel)
        panel.name.set_text("Research")
        panel.choices.set_active_id("Research")

        with patch.object(panel.store, "save", wraps=panel.store.save) as save:
            with patch.object(
                panel,
                "refresh",
                side_effect=[None, OSError("Fictional post-save refresh failure")],
            ):
                with patch.object(
                    Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.OK
                ):
                    panel.cb_save(Gtk.Button())

            self.assertEqual(save.call_count, 1)
            self.assertEqual(self.store.read()[0]["snapshot"], updated_snapshot)
            self.assertEqual(panel.entries["Research"], original_snapshot)
            self.assertTrue(panel.store_unreadable)
            self.assertTrue(panel.retry_refresh.get_visible())
            self.assertIn("could not be refreshed", panel.status.get_text())

            panel.choices.set_active_id("Research")
            self.assertFalse(panel.load.get_sensitive())
            panel.cb_load(Gtk.Button())
            self.assertEqual(capture_report(self.dialog), updated_snapshot)

            with patch.object(
                panel.store,
                "read",
                side_effect=[OSError("Fictional retry failure"), self.store.read()],
            ):
                panel.cb_refresh(Gtk.Button())
                self.assertFalse(panel.load.get_sensitive())
                self.assertTrue(panel.retry_refresh.get_visible())
                self.assertIn("could not be refreshed", panel.status.get_text())

                panel.cb_refresh(Gtk.Button())

            self.assertFalse(panel.store_unreadable)
            self.assertTrue(panel.load.get_sensitive())
            self.number.set_value(9)
            panel.cb_load(Gtk.Button())
            self.assertEqual(capture_report(self.dialog), updated_snapshot)
            save.assert_called_once()
            self.dialog.on_ok_clicked.assert_not_called()
            self.dialog.make_document.assert_not_called()

    def test_preset_write_failure_remains_a_save_failure(self) -> None:
        """A failed write is not reported as a successful preset save."""
        panel = ReportPresets(self.dialog, self.store)
        self.widgets.append(panel)
        panel.name.set_text("Research")
        options = capture_report(self.dialog)

        with patch.object(
            panel.store, "save", side_effect=OSError("Fictional write failure")
        ):
            with patch("gramps.gui.plug.report._presets.ErrorDialog") as error:
                panel.cb_save(Gtk.Button())

        self.assertEqual(error.call_args.args[0], "Unable to save report preset")
        self.assertFalse(panel.retry_refresh.get_visible())
        self.assertEqual(capture_report(self.dialog), options)
        self.assertFalse(self.store.path.exists())
        self.dialog.on_ok_clicked.assert_not_called()
        self.dialog.make_document.assert_not_called()

    def test_unreadable_store_keeps_warning_and_disables_load(self) -> None:
        """Corrupt local data is not presented as an empty preset list."""
        self.store.path.write_text("not valid JSON", encoding="utf-8")
        panel = ReportPresets(self.dialog, self.store)
        self.widgets.append(panel)
        self.assertFalse(panel.load.get_sensitive())
        self.assertIn("could not be read", panel.status.get_text())
        self.assertNotIn("No saved presets", panel.status.get_text())

    def test_initial_read_failure_can_retry_without_writing_or_generating(self) -> None:
        """Initial and repeated read failures recover through the read-only action."""
        snapshot = capture_report(self.dialog)
        self.store.save("Existing", snapshot)
        saved_entries = self.store.read()
        options = capture_report(self.dialog)
        with patch.object(
            self.store,
            "read",
            side_effect=[
                OSError("Fictional initial read failure"),
                OSError("Fictional retry failure"),
                saved_entries,
            ],
        ) as read:
            with patch.object(self.store, "save", wraps=self.store.save) as save:
                panel = ReportPresets(self.dialog, self.store)
                self.widgets.append(panel)
                panel.name.set_text("Keep this name")
                self.assertTrue(panel.retry_refresh.get_visible())
                self.assertFalse(panel.load.get_sensitive())
                self.assertIn("could not be read", panel.status.get_text())
                self.assertNotIn("Preset saved", panel.status.get_text())

                panel.cb_refresh(Gtk.Button())

                self.assertTrue(panel.retry_refresh.get_visible())
                self.assertFalse(panel.load.get_sensitive())
                self.assertNotIn("Preset saved", panel.status.get_text())

                panel.cb_refresh(Gtk.Button())

                self.assertFalse(panel.retry_refresh.get_visible())
                self.assertEqual(panel.entries, {"Existing": snapshot})
                self.assertFalse(panel.load.get_sensitive())
                self.assertEqual(panel.name.get_text(), "Keep this name")
                self.assertEqual(capture_report(self.dialog), options)
                self.assertEqual(read.call_count, 3)
                save.assert_not_called()
                self.dialog.on_ok_clicked.assert_not_called()
                self.dialog.make_document.assert_not_called()

    def test_invalid_destination_stops_each_report_dialog_callback(self) -> None:
        """Rejected destinations never enter report preparation or save options."""
        for callback in (
            ReportDialog.on_ok_clicked,
            DocReportDialog.on_ok_clicked,
            GraphReportDialog.on_ok_clicked,
        ):
            dialog = Mock(
                spec=ReportDialog,
                _report_submission_ready=True,
                parse_target_frame=Mock(return_value=None),
                window=SimpleNamespace(run=Mock()),
            )
            dialog.validate_report_submission = lambda: (
                ReportDialog.validate_report_submission(dialog)
            )

            callback(dialog, Gtk.Button())

            self.assertFalse(dialog._report_submission_ready)
            dialog.window.run.assert_not_called()
            dialog.parse_target_frame.assert_called_once()

    def test_preparation_failure_keeps_submission_unready(self) -> None:
        """Parsing and document preparation must finish before readiness is set."""
        for callback, failure_name in (
            (ReportDialog.on_ok_clicked, "parse_style_frame"),
            (DocReportDialog.on_ok_clicked, "parse_format_frame"),
            (GraphReportDialog.on_ok_clicked, "parse_format_frame"),
        ):
            dialog = Mock(
                spec=ReportDialog,
                _report_submission_ready=True,
                parse_target_frame=Mock(return_value=1),
                options=SimpleNamespace(handler=SimpleNamespace(save_options=Mock())),
            )
            dialog.validate_report_submission = lambda: (
                ReportDialog.validate_report_submission(dialog)
            )
            setattr(dialog, failure_name, Mock(side_effect=ValueError("fictional")))

            with self.assertRaisesRegex(ValueError, "fictional"):
                callback(dialog, Gtk.Button())

            self.assertFalse(dialog._report_submission_ready)
            dialog.options.handler.save_options.assert_not_called()

    def test_overwrite_dialog_dismissal_does_not_authorise_replacement(self) -> None:
        """Only the explicit Overwrite response accepts an existing file."""
        dialog = Mock(
            spec=ReportDialog,
            target_fileentry=SimpleNamespace(
                get_full_path=lambda _index: "fictional-report.pdf"
            ),
            window=None,
            options=SimpleNamespace(handler=SimpleNamespace(output="unchanged")),
            set_default_directory=Mock(),
        )
        with (
            patch(
                "gramps.gui.plug.report._reportdialog.os.path.exists",
                return_value=True,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.os.path.isdir",
                return_value=False,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.os.path.isfile",
                return_value=True,
            ),
            patch("gramps.gui.plug.report._reportdialog.OptionDialog") as prompt,
        ):
            for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT):
                prompt.return_value.get_response.return_value = response
                self.assertIsNone(ReportDialog.parse_target_frame(dialog))
                self.assertEqual(dialog.options.handler.output, "unchanged")
                dialog.set_default_directory.assert_not_called()

            prompt.return_value.get_response.return_value = Gtk.ResponseType.NO
            self.assertEqual(ReportDialog.parse_target_frame(dialog), 1)
            self.assertEqual(dialog.options.handler.output, "fictional-report.pdf")
            dialog.set_default_directory.assert_called_once()

    def test_report_loop_rejects_unvalidated_ok_and_generates_once_when_valid(
        self,
    ) -> None:
        """Outer response handling requires successful validation before generation."""
        database = object()
        state = SimpleNamespace(db=database)
        uistate = Mock()

        def make_dialog(
            responses: list[int], parse_target: Mock, parse_style: Mock | None = None
        ) -> tuple[Any, Mock]:
            """Build a dialog whose actual OK GTK signal performs preparation."""
            handler = SimpleNamespace(save_options=Mock())
            dialog = Mock(
                spec=ReportDialog,
                db=database,
                options=SimpleNamespace(handler=handler),
                _report_submission_ready=False,
                close=Mock(),
                parse_target_frame=parse_target,
                parse_style_frame=parse_style or Mock(),
                parse_user_options=Mock(),
            )
            dialog.validate_report_submission = lambda: (
                ReportDialog.validate_report_submission(dialog)
            )
            dialog.ok = Gtk.Button()
            dialog.ok.connect(
                "clicked",
                lambda button: ReportDialog.on_ok_clicked(dialog, button),
            )

            def cb_run() -> int:
                """Emit OK through the GTK button before returning its response."""
                response = responses.pop(0)
                if response == Gtk.ResponseType.OK:
                    dialog.ok.clicked()
                return response

            dialog.window = SimpleNamespace(run=Mock(side_effect=cb_run))
            return dialog, handler.save_options

        invalid_dialog, invalid_save = make_dialog(
            [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL], Mock(return_value=None)
        )
        invalid_runs = invalid_dialog.window.run
        invalid_report = Mock(side_effect=AssertionError("Generation is forbidden"))
        with (
            patch(
                "gramps.gui.plug.report._textreportdialog.TextReportDialog",
                return_value=invalid_dialog,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.config.get", return_value=False
            ),
        ):
            report(
                state,
                uistate,
                None,
                invalid_report,
                object,
                "Fictional report",
                "fictional-report",
                CATEGORY_TEXT,
                False,
            )
        invalid_report.assert_not_called()
        invalid_dialog.close.assert_called_once()
        self.assertEqual(invalid_runs.call_count, 2)
        invalid_save.assert_not_called()

        failed_dialog, failed_save = make_dialog(
            [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL],
            Mock(return_value=1),
            Mock(side_effect=ValueError("fictional option failure")),
        )
        callback_report = Mock(side_effect=AssertionError("Generation is forbidden"))
        with (
            patch(
                "gramps.gui.plug.report._textreportdialog.TextReportDialog",
                return_value=failed_dialog,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.config.get", return_value=False
            ),
            patch("sys.excepthook") as callback_error,
        ):
            report(
                state,
                uistate,
                None,
                callback_report,
                object,
                "Fictional report",
                "fictional-report",
                CATEGORY_TEXT,
                False,
            )
        callback_report.assert_not_called()
        callback_error.assert_called_once()
        failed_save.assert_not_called()

        valid_dialog, valid_save = make_dialog(
            [Gtk.ResponseType.OK], Mock(return_value=1)
        )
        generated_report = SimpleNamespace(
            doc=SimpleNamespace(init=Mock()),
            begin_report=Mock(),
            write_report=Mock(),
            end_report=Mock(),
        )
        valid_report = Mock(return_value=generated_report)
        with (
            patch(
                "gramps.gui.plug.report._textreportdialog.TextReportDialog",
                return_value=valid_dialog,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.config.get", return_value=False
            ),
            patch("gramps.gui.plug.report._reportdialog.User", return_value=object()),
        ):
            report(
                state,
                uistate,
                None,
                valid_report,
                object,
                "Fictional report",
                "fictional-report",
                CATEGORY_TEXT,
                False,
            )

        valid_report.assert_called_once()
        generated_report.doc.init.assert_called_once()
        generated_report.begin_report.assert_called_once()
        generated_report.write_report.assert_called_once()
        generated_report.end_report.assert_called_once()
        valid_save.assert_called_once()

    def test_unexpected_generation_failures_show_diagnostics_and_stop(self) -> None:
        """Each unexpected generation stage reports once and never retries."""
        database = object()
        state = SimpleNamespace(db=database)
        uistate = Mock()
        for stage in ("constructor", "init", "begin", "write", "end"):
            dialog = SimpleNamespace(
                db=database,
                options=SimpleNamespace(get_output=Mock(return_value="fictional.pdf")),
                report_name="Fictional report",
                _report_submission_ready=True,
                window=SimpleNamespace(run=Mock(return_value=Gtk.ResponseType.OK)),
                close=Mock(),
            )
            failure = RuntimeError("Fictional <error> & detail")
            generated = SimpleNamespace(
                doc=SimpleNamespace(init=Mock()),
                begin_report=Mock(),
                write_report=Mock(),
                end_report=Mock(),
            )
            if stage == "constructor":
                report_class = Mock(side_effect=failure)
            else:
                report_class = Mock(return_value=generated)
                getattr(
                    generated.doc if stage == "init" else generated,
                    "init" if stage == "init" else stage + "_report",
                ).side_effect = failure
            with (
                patch(
                    "gramps.gui.plug.report._textreportdialog.TextReportDialog",
                    return_value=dialog,
                ),
                patch(
                    "gramps.gui.plug.report._reportdialog.config.get",
                    return_value=False,
                ),
                patch(
                    "gramps.gui.plug.report._reportdialog.User",
                    return_value=object(),
                ),
                patch(
                    "gramps.gui.plug.report._reportdialog._show_report_failure"
                ) as show_failure,
            ):
                report(
                    state,
                    uistate,
                    None,
                    report_class,
                    object,
                    "Fictional report",
                    "fictional-report",
                    CATEGORY_TEXT,
                    False,
                )

            report_class.assert_called_once()
            show_failure.assert_called_once()
            self.assertIs(show_failure.call_args.args[1], failure)
            self.assertEqual(
                show_failure.call_args.kwargs.get("incomplete", False),
                stage != "constructor",
            )
            if stage == "init":
                generated.begin_report.assert_not_called()
            elif stage == "begin":
                generated.write_report.assert_not_called()
            elif stage == "write":
                generated.end_report.assert_not_called()

    def test_viewer_failure_is_separate_after_one_completed_report(self) -> None:
        """A viewer error never retries or labels completed output incomplete."""
        database = object()
        state = SimpleNamespace(db=database)
        dialog = SimpleNamespace(
            db=database,
            options=SimpleNamespace(get_output=Mock(return_value="fictional.pdf")),
            report_name="Fictional report",
            _report_submission_ready=True,
            window=SimpleNamespace(run=Mock(return_value=Gtk.ResponseType.OK)),
            close=Mock(),
            open_with_app=SimpleNamespace(
                get_property=Mock(return_value=True), get_active=Mock(return_value=True)
            ),
        )
        generated = SimpleNamespace(
            doc=SimpleNamespace(init=Mock()),
            begin_report=Mock(),
            write_report=Mock(),
            end_report=Mock(),
        )
        report_class = Mock(return_value=generated)
        failure = RuntimeError("Fictional viewer launch failure")
        with (
            patch(
                "gramps.gui.plug.report._textreportdialog.TextReportDialog",
                return_value=dialog,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.config.get", return_value=False
            ),
            patch("gramps.gui.plug.report._reportdialog.User", return_value=object()),
            patch(
                "gramps.gui.plug.report._reportdialog.open_file_with_default_application",
                side_effect=failure,
            ) as open_viewer,
            patch(
                "gramps.gui.plug.report._reportdialog._show_report_failure"
            ) as show_failure,
        ):
            report(
                state,
                Mock(),
                None,
                report_class,
                object,
                "Fictional report",
                "fictional-report",
                CATEGORY_TEXT,
                False,
            )

        report_class.assert_called_once()
        generated.end_report.assert_called_once()
        open_viewer.assert_called_once_with("fictional.pdf", unittest.mock.ANY)
        show_failure.assert_called_once()
        self.assertIs(show_failure.call_args.args[1], failure)
        self.assertTrue(show_failure.call_args.kwargs["viewer_failure"])
        self.assertFalse(show_failure.call_args.kwargs.get("incomplete", False))

    def test_report_failure_dialog_keeps_literal_selectable_details(self) -> None:
        """Failure diagnostics are selectable literal text with path and type."""
        message = Mock()
        label = Mock()
        dialog = SimpleNamespace(
            report_name="Fictional <report>",
            options=SimpleNamespace(get_output=Mock(return_value="fictional &.pdf")),
        )
        uistate = SimpleNamespace(window=Mock())
        with (
            patch(
                "gramps.gui.plug.report._reportdialog.Gtk.MessageDialog",
                return_value=message,
            ) as message_dialog,
            patch(
                "gramps.gui.plug.report._reportdialog.Gtk.Label", return_value=label
            ) as label_factory,
        ):
            _show_report_failure(
                dialog, RuntimeError("<literal> & café"), uistate, incomplete=True
            )

        message_dialog.assert_called_once()
        self.assertIn("Fictional <report>", message_dialog.call_args.kwargs["text"])
        label_text = label_factory.call_args.kwargs["label"]
        self.assertIn("fictional &.pdf", label_text)
        self.assertIn("<literal> & café", label_text)
        self.assertIn("may be incomplete", label_text)
        label.set_selectable.assert_called_once_with(True)
        message.run.assert_called_once()
        message.destroy.assert_called_once()

        with (
            patch(
                "gramps.gui.plug.report._reportdialog.Gtk.MessageDialog",
                return_value=message,
            ),
            patch(
                "gramps.gui.plug.report._reportdialog.Gtk.Label", return_value=label
            ) as label_factory,
        ):
            _show_report_failure(dialog, RuntimeError(), uistate, viewer_failure=True)
        self.assertIn(
            "RuntimeError: RuntimeError", label_factory.call_args.kwargs["label"]
        )


if __name__ == "__main__":
    unittest.main()
