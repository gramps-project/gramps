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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"""Check native command discovery, permissions and presentation controls."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4
from unittest.mock import MagicMock, Mock, call, patch
from xml.etree import ElementTree

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Atk, Gdk, Gio, GLib, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.dbstate import DbState
from gramps.gen.errors import HandleError, UnavailableError
from gramps.gen.fs.credentials import LEGACY_KEY, STORE_KEY
from gramps.gen.utils.configmanager import ConfigManager
from gramps.gui.configure import GrampsPreferences, SYMBOL_RESET_VALUES
from gramps.gui.viewmanager import ViewManager
from gramps.gui.widgets.statusbar import Statusbar
from gramps.gui.editors.editprimary import EditPrimary
from gramps.gui.editors.editsecondary import EditSecondary
from gramps.gen.fs import session as fs_core
from gramps.gen.fs.credentials import AccessCode
from gramps.gui.fs.session import Session as GuiSession
from gramps.gen.lib import Person
from gramps.gen.types import PersonHandle
from gramps.gui.integrationstatus import (
    comparison_status_label,
    familysearch_account,
    familysearch_status,
    open_familysearch_comparison,
    provider_icon,
    show_stale_comparison,
)
from gramps.gui.navigator import Navigator
from gramps.gui.uimanager import UIManager, ActionGroup
from gramps.gui.filters import SearchBar
from gramps.gui.widgets.interactivesearchbox import InteractiveSearchBox
from gramps.gui.views.listview import ListView
from gramps.gui.taskstate import TaskDraftRegistry
from gramps.gui.test.taskstate_test import DraftObject, DraftOwner
from gramps.gui.widgets.grampletbar import TabGramplet
from gramps.gui.widgets.grampletpane import GuiGramplet
from gramps.gui.plug._windows import ToolManagedWindowBase
from gramps.gui.listlayouts import ListLayouts, layout_error, layout_summary
from gramps.gen.plug import START, END
from gramps.plugins.sidebar.researchsidebar import ResearchSidebar, grouped_categories
from gramps.plugins.view.connections import ConnectionsView
from gramps.plugins.view.personworkspace import PersonWorkspaceView
from gramps.gui.recordworkspace import RecordInspector
from gramps.gui.workspace import (
    PALETTES,
    ActionLabel,
    CommandPalette,
    KeyboardShortcuts,
    RecordListHeader,
    SectionNotebook,
    SectionSearch,
    WorkspaceHeader,
    WorkspaceTask,
    WorkspaceTasks,
    command_accelerators,
    menu_commands,
    menu_text,
    palette_css,
    resolve_action,
    shortcut_commands,
    text_scale_css,
)


# -------------------------------------------------------------------------
# NativeFormAccessibilityTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class NativeFormAccessibilityTest(unittest.TestCase):
    """Check native control names and keyboard targets using the shipped builders."""

    def test_builder_lookup_stays_in_selected_subtree(self) -> None:
        """Keep separately loaded controls isolated, including after reparenting."""
        from gramps.gui.glade import Glade, require_toplevel

        with TemporaryDirectory() as folder:
            filename = Path(folder) / "primary.glade"
            filename.write_text(
                '<interface><object class="GtkBox" id="primary">'
                '<child><object class="GtkButton" id="first"/></child></object>'
                '<object class="GtkBox" id="other">'
                '<child><object class="GtkButton" id="second"/></child></object>'
                '<object class="GtkAdjustment" id="limit"/></interface>',
                encoding="utf-8",
            )
            partial = Glade(filename.name, folder, "primary", ("limit",))
            self.assertIsNotNone(partial.get_object("limit"))
            self.assertIsNone(partial.get_object("other"))
            builder = Glade(filename.name, folder)
            self.assertIs(builder.toplevel, builder.get_object("primary"))
            self.assertIsNone(builder.get_child_object("second"))
            self.assertIsNone(builder.get_child_object("second", "missing"))
            second = builder.get_child_object("second", "other")
            self.assertIsNotNone(second)
            other = builder.get_object("other")
            other.remove(second)
            builder.get_object("primary").add(second)
            self.assertIsNone(builder.get_child_object("second", other))
            self.assertIs(builder.get_child_object("second"), second)
            self.assertIs(require_toplevel(builder), builder.get_object("primary"))
            builder.toplevel = "missing"
            with self.assertRaisesRegex(ValueError, "primary.glade"):
                require_toplevel(builder)

    def test_portable_startup_is_local_to_the_instance(self) -> None:
        """The portable session must not receive or redirect another desktop's files."""
        from gramps.gui import grampsgui

        parser = Mock()
        with patch.object(grampsgui, "GrampsApplication") as application:
            instance = application.return_value
            instance.get_flags.return_value = Gio.ApplicationFlags.HANDLES_OPEN
            instance.run.return_value = 0
            self.assertFalse(grampsgui.startgramps([], parser, portable=True))
            instance.set_flags.assert_called_once_with(
                Gio.ApplicationFlags.HANDLES_OPEN | Gio.ApplicationFlags.NON_UNIQUE
            )
            instance.reset_mock()
            self.assertFalse(grampsgui.startgramps([], parser))
            instance.set_flags.assert_not_called()
            instance.run.assert_called_once_with()

    def test_named_form_controls(self) -> None:
        """Load standard forms with their registered custom GTK widget types."""
        from gramps.gui.glade import Glade
        from gramps.gui.mergeworkspace import MERGE_RECORDS, name_comparison_fields
        from gramps.gui.widgets.persistenttreeview import PersistentTreeView
        from gramps.gui.widgets.styledtexteditor import StyledTextEditor
        from gramps.gui.widgets.undoableentry import UndoableEntry
        from gramps.gui.widgets.validatedmaskedentry import ValidatableMaskedEntry
        from gramps.plugins.importer.importprogen import ProgenOptions
        from gramps.plugins.tool.reorderids import ReorderIds

        controls = (
            Gtk.Entry,
            Gtk.ComboBox,
            Gtk.TextView,
            Gtk.TreeView,
            Gtk.Button,
            Gtk.FontButton,
            Gtk.ColorButton,
            Gtk.Scale,
            Gtk.Switch,
            Gtk.IconView,
            PersistentTreeView,
            StyledTextEditor,
            UndoableEntry,
            ValidatableMaskedEntry,
        )
        root = Path(__file__).parents[2]
        forms = sorted(root.rglob("*.glade")) + sorted(root.rglob("*.ui"))
        self.assertTrue(forms)
        for path in forms:
            if path.name in ("gramps.glade", "tipofday.glade"):
                continue
            with self.subTest(form=path.name):
                builder = Glade(filename=path.name, dirname=str(path.parent))
                try:
                    if path.stem.removeprefix("merge") in MERGE_RECORDS:
                        name_comparison_fields(builder)
                    elif path.stem == "reorderids":
                        ReorderIds.name_id_controls(builder)
                    elif path.stem == "importprogen":
                        ProgenOptions.name_tag_controls(builder)
                    for widget in builder.get_objects():
                        if not isinstance(widget, controls):
                            continue
                        key = Gtk.Buildable.get_name(widget)
                        if (
                            not key
                            or path.stem == "dialog"
                            and key in ("option1", "option2", "okbutton")
                        ):
                            continue
                        access = widget.get_accessible()
                        relations = access.ref_relation_set()
                        self.assertTrue(
                            (access.get_name() or "").strip()
                            or widget.list_mnemonic_labels()
                            or relations
                            and relations.contains(Atk.RelationType.LABELLED_BY),
                            f"{path.name}: {key}",
                        )
                    if path.stem in ("editlink", "editlocation"):
                        label, target = (
                            ("label591", "link_type")
                            if path.stem == "editlink"
                            else ("label663", "street")
                        )
                        self.assertIs(
                            builder.get_object(label).get_mnemonic_widget(),
                            builder.get_object(target),
                        )
                finally:
                    for widget in builder.get_objects():
                        if isinstance(widget, Gtk.Window):
                            widget.destroy()

    def test_dynamic_dialog_names_and_dismissal(self) -> None:
        """Closing a choice dialog never accepts either action."""
        from gramps.gui.dialog import OptionDialog, QuestionDialog2

        first, second = Mock(), Mock()
        parent = Gtk.Window(modal=True)
        self.addCleanup(parent.destroy)

        def cb_dismiss(dialog: Gtk.Dialog) -> int:
            """Inspect the actual action widgets before returning a window close."""
            for response, label in (
                (Gtk.ResponseType.NO, "First"),
                (Gtk.ResponseType.YES, "Second"),
            ):
                button = dialog.get_widget_for_response(response)
                self.assertEqual(button.get_accessible().get_name(), label)
            return Gtk.ResponseType.DELETE_EVENT

        with patch.object(Gtk.Dialog, "run", cb_dismiss):
            OptionDialog("A & B", "Choose", "First", first, "Second", second, parent)
        first.assert_not_called()
        second.assert_not_called()
        self.assertTrue(parent.get_modal())
        question = QuestionDialog2("A & B", "Choose", "First", "Second", parent)
        try:
            button = question.top.get_widget_for_response(Gtk.ResponseType.ACCEPT)
            self.assertEqual(button.get_accessible().get_name(), "First")
        finally:
            with patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.CANCEL):
                self.assertFalse(question.run())
        self.assertTrue(parent.get_modal())


# -------------------------------------------------------------------------
# ListLayoutTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ListLayoutTest(unittest.TestCase):
    """Validate persisted layouts and keep view settings isolated."""

    def setUp(self) -> None:
        """Use fictional columns and a private in-memory configuration store."""
        self.columns = [("Name", 1, None), ("ID", 1, None), ("Private", 3, "lock")]
        self.layout = {
            "version": 1,
            "view": "test-view",
            "columns": [list(c) for c in self.columns],
            "tree": False,
            "rank": [1, 0, 2],
            "visible": [1, 0],
            "widths": [100, 230, 40],
            "sort": 0,
            "direction": 1,
        }
        self.data: dict[str, Any] = {"layouts.saved": {}, "interface.media-grid": True}
        self.window = Gtk.Window()
        self.hpane = Gtk.Box()
        self.database = Mock()
        self.database.is_open.return_value = True
        self.settings = Mock()
        self.settings.get.side_effect = self.data.get
        self.settings.set.side_effect = self.data.__setitem__
        self.settings.save_with_result.return_value = True
        self.view = SimpleNamespace(
            _config=self.settings,
            COLUMNS=self.columns,
            active=True,
            dbstate=SimpleNamespace(db=self.database),
            uistate=SimpleNamespace(
                window=self.window, viewmanager=SimpleNamespace(hpane=self.hpane)
            ),
            layout_error=lambda data: layout_error(
                data, "test-view", self.columns, False
            ),
            capture_layout=Mock(side_effect=lambda: deepcopy(self.layout)),
            apply_layout=Mock(return_value=""),
        )
        self.dialog = ListLayouts(self.view)

    def tearDown(self) -> None:
        """Destroy only the disposable dialog and native widgets."""
        self.dialog.destroy()
        self.window.destroy()
        self.hpane.destroy()

    def test_valid_hidden_column_and_sort_identity(self) -> None:
        """The sort is a model column identity, independent of visible position."""
        self.assertEqual(
            layout_error(self.layout, "test-view", self.columns, False), ""
        )
        self.dialog.name.set_text("Research")
        self.dialog.cb_save(None)
        self.assertEqual(self.data["layouts.saved"]["Research"], self.layout)
        self.assertTrue(self.data["interface.media-grid"])
        self.dialog.cb_apply(None)
        self.view.apply_layout.assert_called_once_with(self.layout)

    def test_duplicate_name_retains_both_settings_and_original(self) -> None:
        """An accidental duplicate never replaces the previously saved preset."""
        self.dialog.name.set_text("Research")
        self.dialog.cb_save(None)
        self.layout["widths"] = [150, 250, 50]
        self.dialog.name.set_text("research")
        self.dialog.cb_save(None)
        self.assertEqual(
            self.data["layouts.saved"]["Research"]["widths"], [100, 230, 40]
        )
        self.assertIn("already exists", self.dialog.status.get_text())

    def test_failed_disk_write_retains_layout_and_allows_retry(self) -> None:
        """A real swallowed write error keeps the preset and permits retry."""
        with TemporaryDirectory() as directory:
            filename = Path(directory) / "settings.ini"
            filename.mkdir()
            settings = ConfigManager(str(filename))
            settings.register("layouts.saved", {})
            self.dialog.destroy()
            self.view._config = settings
            self.dialog = ListLayouts(self.view)
            self.dialog.name.set_text("Session layout")

            self.dialog.cb_save(None)

            self.assertIn("Session layout", settings.get("layouts.saved"))
            self.assertEqual(self.dialog.name.get_text(), "Session layout")
            self.assertEqual(
                self.dialog.pending_saves,
                {"Session layout": self.layout},
            )
            self.assertIn("could not be saved to disk", self.dialog.status.get_text())
            self.assertFalse(filename.is_file())

            filename.rmdir()
            self.dialog.cb_save(None)

            self.assertEqual(self.dialog.pending_saves, {})
            self.assertEqual(self.dialog.status.get_text(), "Layout saved.")
            restored = ConfigManager(str(filename))
            restored.load()
            self.assertEqual(
                restored.get("layouts.saved")["Session layout"], self.layout
            )

    def test_failed_save_retry_survives_reopening_with_original_snapshot(self) -> None:
        """Close and reopen preserve retry state and the captured column layout."""
        for close_route in ("close button", "window close"):
            with self.subTest(close_route=close_route):
                with TemporaryDirectory() as directory:
                    self.layout["widths"] = [100, 230, 40]
                    filename = Path(directory) / "settings.ini"
                    filename.mkdir()
                    settings = ConfigManager(str(filename))
                    settings.register("layouts.saved", {})
                    self.dialog.destroy()
                    self.view._config = settings
                    dialog = ListLayouts(self.view)
                    self.dialog = dialog
                    dialog.name.set_text("Research")
                    dialog.cb_save(None)
                    original = deepcopy(self.layout)

                    if close_route == "close button":
                        dialog.cb_close(dialog, Gtk.ResponseType.CLOSE)
                    else:
                        dialog.destroy()

                    self.layout["widths"] = [180, 280, 60]
                    reopened = ListLayouts(self.view)
                    self.dialog = reopened
                    self.assertEqual(reopened.name.get_text(), "Research")
                    self.assertEqual(
                        reopened.save_button.get_label(), "Retry saving layout"
                    )
                    self.assertIn(
                        "original captured columns", reopened.status.get_text()
                    )

                    reopened.cb_save(None)
                    self.assertEqual(
                        reopened.pending_saves,
                        {"Research": original},
                    )

                    filename.rmdir()
                    reopened.cb_save(None)
                    self.assertEqual(reopened.pending_saves, {})
                    restored = ConfigManager(str(filename))
                    restored.register("layouts.saved", {})
                    restored.load()
                    self.assertEqual(
                        restored.get("layouts.saved")["Research"], original
                    )

    def test_distinct_failed_saves_remain_recoverable_after_reopen(self) -> None:
        """A second failed preset cannot replace the first retry snapshot."""
        with TemporaryDirectory() as directory:
            filename = Path(directory) / "settings.ini"
            filename.mkdir()
            settings = ConfigManager(str(filename))
            settings.register("layouts.saved", {})
            self.dialog.destroy()
            self.view._config = settings
            self.dialog = ListLayouts(self.view)

            self.dialog.name.set_text("Research")
            self.dialog.cb_save(None)
            first = deepcopy(self.layout)
            self.layout["widths"] = [180, 280, 60]
            self.dialog.name.set_text("School")
            self.dialog.cb_save(None)
            second = deepcopy(self.layout)

            self.assertEqual(
                self.dialog.pending_saves,
                {"Research": first, "School": second},
            )
            self.dialog.destroy()
            self.dialog = ListLayouts(self.view)
            self.assertEqual(
                self.dialog.pending_saves,
                {"Research": first, "School": second},
            )

    def test_failed_layout_removal_restores_and_retries_to_disk(self) -> None:
        """Failed removal stays selected; retry persists only the requested change."""
        with TemporaryDirectory() as directory:
            filename = Path(directory) / "settings.ini"
            filename.mkdir()
            settings = ConfigManager(str(filename))
            retained = {"version": "legacy add-on value", "options": [1, 2]}
            settings.register(
                "layouts.saved",
                {"Research": deepcopy(self.layout), "Legacy": deepcopy(retained)},
            )
            self.dialog.destroy()
            self.view._config = settings
            self.dialog = ListLayouts(self.view)
            self.dialog.refresh("Research")

            self.dialog.cb_remove(None)

            self.assertEqual(
                settings.get("layouts.saved"),
                {"Research": self.layout, "Legacy": retained},
            )
            self.assertEqual(self.dialog.choices.get_active_id(), "Research")
            self.assertIn("remains available", self.dialog.status.get_text())
            self.assertTrue(self.dialog.remove_button.get_sensitive())

            filename.rmdir()
            self.dialog.cb_remove(None)

            self.assertEqual(settings.get("layouts.saved"), {"Legacy": retained})
            self.assertEqual(self.dialog.pending_saves, {})
            restored = ConfigManager(str(filename))
            restored.load()
            self.assertEqual(restored.get("layouts.saved"), {"Legacy": retained})

    def test_failed_removal_preserves_another_pending_layout_and_stale_apply_state(
        self,
    ) -> None:
        """A removal retry retains another draft and an incompatible preset state."""
        pending = deepcopy(self.layout)
        pending["widths"] = [140, 240, 50]
        stale = {"version": 2, "legacy": "kept"}
        self.data["layouts.saved"] = {
            "Research": deepcopy(self.layout),
            "Pending session layout": pending,
            "Legacy add-on": stale,
        }
        self.dialog.pending_saves["Pending session layout"] = deepcopy(pending)
        self.dialog.refresh("Legacy add-on")
        self.assertFalse(self.dialog.apply_button.get_sensitive())
        self.settings.save_with_result.return_value = False

        self.dialog.cb_remove(None)

        self.assertEqual(
            self.data["layouts.saved"],
            {
                "Research": self.layout,
                "Pending session layout": pending,
                "Legacy add-on": stale,
            },
        )
        self.assertEqual(self.dialog.pending_saves, {"Pending session layout": pending})
        self.assertEqual(self.dialog.choices.get_active_id(), "Legacy add-on")
        self.assertFalse(self.dialog.apply_button.get_sensitive())
        self.assertTrue(self.dialog.remove_button.get_sensitive())
        self.assertIn("remains available", self.dialog.status.get_text())

        self.settings.save_with_result.return_value = True
        self.dialog.cb_remove(None)

        self.assertEqual(
            self.data["layouts.saved"],
            {"Research": self.layout, "Pending session layout": pending},
        )
        self.assertEqual(self.dialog.pending_saves, {})

    def test_layout_removal_retry_rechecks_original_tree_guard(self) -> None:
        """A stale view cannot repeat a previously failed configuration write."""
        self.data["layouts.saved"] = {"Research": deepcopy(self.layout)}
        self.dialog.refresh("Research")
        self.settings.save_with_result.return_value = False
        self.dialog.cb_remove(None)
        self.settings.save_with_result.reset_mock()
        self.view.active = False

        self.dialog.cb_remove(None)

        self.settings.save_with_result.assert_not_called()
        self.assertEqual(self.data["layouts.saved"], {"Research": self.layout})
        self.assertEqual(self.dialog.choices.get_active_id(), "Research")
        self.assertIn("Return to the original list", self.dialog.status.get_text())

    def test_selected_layout_preview_uses_model_identities_without_applying(
        self,
    ) -> None:
        """Show visible, hidden and sort columns before explicit application."""
        self.data["layouts.saved"] = {"Fictional research": deepcopy(self.layout)}
        self.dialog.refresh("Fictional research")
        summary = self.dialog.summary.get_text()
        self.assertIn("Visible columns, left to right: ID, Name", summary)
        self.assertIn("Hidden columns: Private", summary)
        self.assertIn("Sort: Name — descending", summary)
        self.assertTrue(self.dialog.summary.get_visible())
        self.view.apply_layout.assert_not_called()
        self.settings.set.assert_not_called()
        self.assertEqual(
            summary,
            layout_summary(self.layout, self.columns),
        )

    def test_incompatible_layout_has_no_guessed_summary(self) -> None:
        """Stale schemas retain their error and disabled Apply without preview."""
        stale = deepcopy(self.layout)
        stale["columns"] = [["Removed add-on field", 1, None]]
        self.data["layouts.saved"] = {"Old add-on layout": stale}
        self.dialog.refresh("Old add-on layout")
        self.assertFalse(self.dialog.summary.get_visible())
        self.assertEqual(self.dialog.summary.get_text(), "")
        self.assertIn("different view columns", self.dialog.status.get_text())
        self.assertFalse(self.dialog.apply_button.get_sensitive())
        self.view.apply_layout.assert_not_called()
        self.settings.set.assert_not_called()

    def test_null_saved_layout_shows_validation_and_can_be_removed(self) -> None:
        """A named null value is invalid data, distinct from no selection."""
        valid = deepcopy(self.layout)
        self.data["layouts.saved"] = {"Empty saved value": None, "Valid": valid}
        before = deepcopy(self.data)
        self.dialog.refresh("Empty saved value")

        self.assertIn("unsupported format", self.dialog.status.get_text())
        self.assertFalse(self.dialog.apply_button.get_sensitive())
        self.assertTrue(self.dialog.remove_button.get_sensitive())
        self.assertFalse(self.dialog.summary.get_visible())
        self.assertEqual(self.dialog.summary.get_text(), "")
        self.assertEqual(self.data, before)
        self.settings.set.assert_not_called()
        self.view.apply_layout.assert_not_called()

        self.dialog.choices.set_active_id("Valid")
        self.assertEqual(self.dialog.status.get_text(), "")
        self.assertTrue(self.dialog.apply_button.get_sensitive())
        self.assertTrue(self.dialog.summary.get_visible())
        self.assertEqual(self.data, before)
        self.settings.set.assert_not_called()
        self.view.apply_layout.assert_not_called()

    def test_malformed_and_stale_layouts_are_retained(self) -> None:
        """Plugin schema changes disable Apply without deleting stored layouts."""
        self.layout["columns"] = [["Changed plugin column", 1, None]]
        self.data["layouts.saved"] = {"Old plugin": deepcopy(self.layout)}
        self.dialog.refresh()
        self.assertFalse(self.dialog.apply_button.get_sensitive())
        self.dialog.cb_apply(None)
        # The real view revalidates even if a disabled control is invoked in code.
        self.assertEqual(self.data["layouts.saved"]["Old plugin"], self.layout)
        self.data["layouts.saved"] = "Unsupported saved data"
        self.dialog.name.set_text("New")
        self.dialog.cb_save(None)
        self.assertEqual(self.data["layouts.saved"], "Unsupported saved data")

    def test_invalid_indices_widths_and_tree_anchor(self) -> None:
        """Reject unsafe arrays and fixed tree-column changes before mutation."""
        for key, value in (
            ("rank", [0, 0, 2]),
            ("visible", []),
            ("visible", [4]),
            ("widths", [-1, 100, 40]),
            ("widths", [False, 100, 40]),
            ("sort", 2),
            ("direction", 3),
            ("rank", None),
        ):
            with self.subTest(key=key, value=value):
                bad = dict(self.layout, **{key: value})
                self.assertTrue(layout_error(bad, "test-view", self.columns, False))
        tree = dict(self.layout, tree=True)
        self.assertIn("hierarchy", layout_error(tree, "test-view", self.columns, True))
        tree["rank"] = [0, 1, 2]
        self.assertEqual(layout_error(tree, "test-view", self.columns, True), "")

    def test_inactive_busy_and_tree_switch_are_blocked(self) -> None:
        """Stale layout dialogs cannot modify the newly active view or tree."""
        self.dialog.name.set_text("Research")
        self.view.active = False
        self.dialog.cb_save(None)
        self.view.active = True
        self.hpane.set_sensitive(False)
        self.dialog.cb_save(None)
        self.hpane.set_sensitive(True)
        self.view.dbstate.db = object()
        self.dialog.cb_save(None)
        self.assertEqual(self.data["layouts.saved"], {})
        self.settings.set.assert_not_called()


# -------------------------------------------------------------------------
# RecordListHeaderTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class RecordListHeaderTest(unittest.TestCase):
    """Keep native action ownership, selection and Classic layout semantics."""

    def setUp(self) -> None:
        """Use real GTK action binding without a family database."""
        self.modern = config.get("interface.modern-workspace")
        config.set("interface.modern-workspace", True)
        self.window = Gtk.Window()
        self.group = Gio.SimpleActionGroup()
        self.calls: list[str] = []
        self.native_actions = {}
        for name in (
            "Add",
            "Edit",
            "Merge",
            "Remove",
            "ExportTab",
            "FilterEdit",
            "ConfigView",
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", self.cb_action)
            self.group.add_action(action)
            self.native_actions[name] = action
        self.window.insert_action_group("win", self.group)
        self.header = RecordListHeader("DNA Tests", "Add a DNA test", "Edit DNA tests")
        self.window.add(self.header)
        self.window.show_all()
        self.header.update(2, 5, 2, True)

    def cb_action(
        self, action: Gio.SimpleAction, parameter: GLib.Variant | None
    ) -> None:
        """Record the original action dispatch."""
        self.calls.append(action.get_name())

    def tearDown(self) -> None:
        """Disconnect native widgets before restoring appearance."""
        self.window.destroy()
        config.set("interface.modern-workspace", self.modern)

    def test_native_readonly_and_busy_permissions(self) -> None:
        """Read-only still opens editors; disabled native actions stay disabled."""
        self.native_actions["Add"].set_enabled(False)
        self.assertFalse(self.header.add_button.is_sensitive())
        self.assertTrue(self.header.edit_button.is_sensitive())
        self.header.edit_button.clicked()
        self.assertEqual(self.calls, ["Edit"])
        self.native_actions["Edit"].set_enabled(False)
        self.header.update(2, 5, 2, True)
        self.assertFalse(self.header.edit_button.is_sensitive())

    def test_selection_and_inactive_gates_are_local(self) -> None:
        """Zero selection and inactive pages never alter shared action state."""
        self.header.update(2, 5, 0, True)
        self.assertFalse(self.header.edit_button.is_sensitive())
        self.assertTrue(self.native_actions["Edit"].get_enabled())
        self.header.update(2, 5, 2, False)
        self.assertFalse(self.header.add_button.is_sensitive())
        self.assertTrue(self.native_actions["Add"].get_enabled())
        self.header.update(2, 5, 2, True)
        self.assertTrue(self.header.edit_button.is_sensitive())
        self.assertEqual(self.header.selected.get_text(), "2 selected")
        self.assertEqual(self.header.count.get_text(), "2 of 5")

    def test_reactivation_uses_replaced_native_action(self) -> None:
        """Window action replacement must not leave callbacks from another view."""
        action = Gio.SimpleAction.new("Add", None)
        callback = Mock()
        action.connect("activate", callback)
        self.group.remove_action("Add")
        self.group.add_action(action)
        self.header.add_button.clicked()
        callback.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_classic_and_all_overflow_actions(self) -> None:
        """Classic hides the new strip; overflow preserves native menu routes."""
        actions = {
            command.action
            for command in menu_commands(self.header.more.get_menu_model())
        }
        self.assertEqual(
            actions,
            {
                "win.Merge",
                "win.Remove",
                "win.ConfigView",
                "win.ListLayouts",
                "win.FilterEdit",
                "win.Sidebar",
                "win.Bottombar",
                "win.ExportTab",
            },
        )
        config.set("interface.modern-workspace", False)
        self.window.show_all()
        self.assertFalse(self.header.get_visible())
        config.set("interface.modern-workspace", True)
        self.assertTrue(self.header.get_visible())

    def test_group_rows_and_closed_database(self) -> None:
        """Only record handles count as selection; a closed tree clears counts."""
        view = SimpleNamespace(
            dbstate=Mock(),
            model=Mock(),
            selected_handles=Mock(return_value=[]),
            record_header=self.header,
            active=True,
        )
        view.dbstate.is_open.return_value = True
        view.model.displayed.return_value = 2
        view.model.total.return_value = 5
        ListView.cb_record_header(cast(ListView, view))
        self.assertFalse(self.header.edit_button.is_sensitive())
        view.dbstate.is_open.return_value = False
        ListView.cb_record_header(cast(ListView, view))
        self.assertEqual(self.header.count.get_text(), "0 of 0")
        self.assertFalse(self.header.is_sensitive())


# -------------------------------------------------------------------------
# EditorTransitionTest
# -------------------------------------------------------------------------
class EditorTransitionTest(unittest.TestCase):
    """A tree transition must never destroy a cancelled or nested editor."""

    def setUp(self) -> None:
        """Create a native-window-manager boundary without user data."""
        self.database = object()
        self.editor = Mock(spec=EditPrimary)
        self.editor.opened = True
        self.editor.db = self.database
        self.editor.track = [0]
        self.editor.window = Mock()
        self.manager: Any = SimpleNamespace(
            dbstate=SimpleNamespace(db=self.database),
            uistate=SimpleNamespace(gwm=SimpleNamespace(id2item={1: self.editor})),
            confirm_note_drafts=Mock(return_value=True),
        )

    def test_cancelled_primary_keeps_tree_and_drafts(self) -> None:
        """Native close cancellation stops before dock prompts or database work."""
        self.assertFalse(ViewManager.confirm_tree_change(self.manager))
        self.editor.close.assert_called_once_with()
        self.manager.confirm_note_drafts.assert_not_called()
        self.assertFalse(self.manager.editor_transition_active)

    def test_successful_native_close_then_resolves_note_drafts(self) -> None:
        """Only a completed native close permits the remaining transition."""
        self.editor.close.side_effect = lambda: setattr(self.editor, "opened", False)
        self.assertTrue(ViewManager.confirm_tree_change(self.manager))
        self.manager.confirm_note_drafts.assert_called_once_with(None)

    def test_nested_secondary_is_not_forcibly_closed(self) -> None:
        """Secondary edits must finish through their own Save or Cancel controls."""
        child = Mock(spec=EditSecondary)
        child.opened, child.db, child.track = True, self.database, [0, 1]
        child.window = Mock()
        self.manager.uistate.gwm.id2item[2] = child
        with patch("gramps.gui.viewmanager.WarningDialog") as warning:
            self.assertFalse(ViewManager.confirm_tree_change(self.manager))
            warning.assert_called_once()
        child.window.present.assert_called_once()
        child.close.assert_not_called()
        self.editor.close.assert_not_called()

    def test_other_tree_and_reentrant_requests_do_not_close_editors(self) -> None:
        """An editor from another tree and an active decision retain ownership."""
        self.editor.db = object()
        self.assertTrue(ViewManager.confirm_tree_change(self.manager))
        self.editor.close.assert_not_called()
        self.manager.editor_transition_active = True
        self.assertFalse(ViewManager.confirm_tree_change(self.manager))
        self.editor.close.assert_not_called()


# -------------------------------------------------------------------------
# CredentialControlsTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class WorkspaceStatusTest(unittest.TestCase):
    """Check real footer controls without opening a family tree."""

    def setUp(self) -> None:
        """Use backend counts and native signal boundaries with fictional values."""
        self.modern = config.get("interface.modern-workspace")
        config.set("interface.modern-workspace", True)
        self.database = Mock()
        self.database.is_open.return_value = True
        self.database.readonly = False
        self.database.get_dbname.return_value = "Fictional tree"
        self.database.get_feature.return_value = "file"
        self.database.get_number_of_people.return_value = 6
        self.database.get_number_of_families.return_value = 2
        self.manager = SimpleNamespace(dbstate=Mock(db=self.database))
        self.footer = Statusbar()
        self.footer.workspace_width = 1586
        self.footer.bind_workspace(self.manager)
        self.flush()

    def flush(self) -> None:
        """Run only the queued native footer refresh."""
        while self.footer.workspace_idle:
            GLib.MainContext.default().iteration(False)

    def tearDown(self) -> None:
        """Release observers and restore this process's presentation preference."""
        self.footer.destroy()
        config.set("interface.modern-workspace", self.modern)

    def test_counts_native_status_and_compact_layout(self) -> None:
        """Tree context coexists with record status and the native Undo action."""
        self.assertEqual(self.footer.tree_counts.get_text(), "6 people · 2 families")
        self.assertEqual(
            self.footer.tree_context.get_text(), "Fictional tree / Local tree"
        )
        self.assertEqual(self.footer.undo_button.get_action_name(), "win.Undo")
        self.database.get_number_of_people.return_value = 7
        self.footer.cb_workspace_refresh()
        self.footer.cb_workspace_refresh()
        self.flush()
        self.assertIn("7 people", self.footer.tree_counts.get_text())
        self.footer.cb_workspace_size(self.footer, SimpleNamespace(width=1000))
        self.flush()
        self.assertFalse(self.footer.tree_counts.get_visible())
        self.assertTrue(self.footer.tree_context.get_visible())

    def test_classic_readonly_and_closed_tree_release_context(self) -> None:
        """Closing a tree cancels queued updates and disconnects its listeners."""
        self.database.readonly = True
        self.footer.cb_workspace_refresh()
        self.flush()
        self.assertIn("Read-only", self.footer.tree_context.get_text())
        self.assertFalse(self.footer.undo_button.get_visible())
        config.set("interface.modern-workspace", False)
        self.flush()
        self.assertFalse(self.footer.tree_context.get_visible())
        self.footer.cb_workspace_refresh()
        self.footer.cb_workspace_closed()
        self.assertFalse(self.footer.workspace_idle)
        self.assertIsNone(self.footer.workspace_calls)
        self.assertEqual(self.database.disconnect.call_count, 6)


# -------------------------------------------------------------------------
# CredentialControlsTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class CredentialControlsTest(unittest.TestCase):
    """Verify secret entry and failure feedback in real GTK controls."""

    def test_queued_status_cannot_restore_details_after_sign_out(self) -> None:
        """Apply a deferred worker update only after the active login has ended."""
        with patch.object(
            fs_core, "resolve_access_code", return_value=AccessCode("fictional-code")
        ):
            session = GuiSession()
        self.addCleanup(fs_core.release_session, session)
        widget = session.get_status_widget()
        self.addCleanup(widget.destroy)
        with (
            patch("gramps.gui.fs.session.threading.current_thread"),
            patch.object(GLib, "idle_add") as idle,
            patch.object(fs_core, "_dbg") as debug,
        ):
            session._set_status("CONNECTED", "SENTINEL-private-detail")
            callback = idle.call_args.args[0]
            self.assertNotIn("SENTINEL-private-detail", str(debug.call_args_list))
        session.begin_logout()
        callback()
        self.assertNotIn("SENTINEL-private-detail", widget.get_tooltip_text() or "")
        self.assertEqual(session.status_indicator._state, "DISCONNECTED")

    def test_export_picker_never_recreates_unverified_links(self) -> None:
        """Toggle the actual GTK rows and accept only one explicitly missing person."""
        from gramps.gui.fs import sync_directions as export

        def cb_run(dialog: Gtk.Dialog) -> int:
            """Exercise the toggle renderer, including the unavailable first row."""
            scroll = next(
                child
                for child in dialog.get_content_area().get_children()
                if isinstance(child, Gtk.ScrolledWindow)
            )
            tree = scroll.get_child()
            renderer = tree.get_column(0).get_cells()[0]
            renderer.emit("toggled", "0")
            self.assertFalse(tree.get_model()[0][0])
            return Gtk.ResponseType.OK

        linked = Person()
        linked.handle = PersonHandle("linked")
        missing = Person()
        missing.handle = PersonHandle("missing")
        database = Mock()
        database.get_person_from_handle.return_value = missing
        with (
            patch.object(
                export.fs_sync_core,
                "_collect_relatives",
                return_value=(["missing"], ["missing"], [], []),
            ),
            patch.object(
                export.fs_utilities,
                "get_fsftid",
                side_effect=lambda person: "TEST-1" if person is linked else "",
            ),
            patch.object(
                export.fs_sync_core,
                "_resolve_active_person",
                return_value=("TEST-1", "unknown"),
            ),
            patch.object(
                export.name_displayer, "display", return_value="Fictional Example"
            ),
            patch.object(Gtk.Dialog, "run", cb_run),
        ):
            result = export._export_picker_dialog(None, database, linked, Mock())
        if result is None:
            self.fail("The fictional selection was unexpectedly cancelled")
        self.assertEqual(result[3], ["missing"])

    def test_excluded_relatives_stay_excluded_after_select_all(self) -> None:
        """Changing scope must govern the GTK toggles and the accepted selection."""
        from gramps.gui.fs import sync_directions as export

        def cb_run(dialog: Gtk.Dialog) -> int:
            """Exercise actual group, bulk and row controls in the review."""
            controls = dialog.get_content_area().get_children()
            groups = [
                widget
                for row in controls
                if isinstance(row, Gtk.Box)
                for widget in row.get_children()
                if isinstance(widget, Gtk.CheckButton)
            ]
            groups[0].set_active(False)
            groups[2].set_active(False)
            actions = [
                widget
                for row in controls
                if isinstance(row, Gtk.Box)
                for widget in row.get_children()
                if type(widget) is Gtk.Button
            ]
            actions[0].clicked()
            tree = next(
                widget for widget in controls if isinstance(widget, Gtk.ScrolledWindow)
            ).get_child()
            tree.get_column(0).get_cells()[0].emit("toggled", "1")
            self.assertFalse(tree.get_model()[1][0])
            self.assertFalse(tree.get_model()[3][0])
            return Gtk.ResponseType.OK

        people = {handle: Person() for handle in ("me", "parent", "spouse", "child")}
        for handle, person in people.items():
            person.handle = PersonHandle(handle)
        database = Mock()
        database.get_person_from_handle.side_effect = people.get
        with (
            patch.object(
                export.fs_sync_core,
                "_collect_relatives",
                return_value=(["parent"], ["spouse"], ["child"], []),
            ),
            patch.object(Gtk.Dialog, "run", cb_run),
        ):
            result = export._export_picker_dialog(None, database, people["me"], Mock())
        self.assertEqual(result, (False, True, False, ["me", "spouse"]))

    def test_basic_export_revalidates_scope_and_retains_confirmed_links(self) -> None:
        """Check the saved tree, account change and ambiguous second POST together."""
        from gramps.gen.db import DbTxn
        from gramps.gen.db.utils import make_database
        from gramps.gen.fs import lifecycle, policy, tree, utils
        from gramps.gen.lib import Family
        from gramps.gui.fs import sync_directions as export

        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        state = SimpleNamespace(db=database)
        person, partner = Person(), Person()
        person.primary_name.set_first_name("Fictional")
        partner.primary_name.set_first_name("Example")
        with DbTxn("Fictional family", database) as transaction:
            database.add_person(person, transaction)
            database.add_person(partner, transaction)
            family = Family()
            family.set_father_handle(person.handle)
            family.set_mother_handle(partner.handle)
            database.add_family(family, transaction)
            for member in (person, partner):
                member.add_family_handle(family.handle)
                database.commit_person(member, transaction)

        session = Mock(logged=True, authorization_epoch=1)
        selection = (False, True, False, [person.handle, partner.handle])

        def switch_account(*args: Any) -> tuple[bool, bool, bool, list[PersonHandle]]:
            """Simulate a user changing provider accounts while the dialog is open."""
            session.authorization_epoch += 1
            return selection

        def change_person(*args: Any) -> tuple[bool, bool, bool, list[PersonHandle]]:
            """Simulate an edit to a different participant during the same review."""
            with DbTxn("Edit partner", database) as transaction:
                partner.primary_name.set_first_name("Changed")
                database.commit_person(partner, transaction)
            return selection

        def send() -> None:
            """Use the native export orchestration without opening a provider session."""
            export.export_basic_people_to_familysearch(
                state, None, [], person, session, None
            )

        with (
            patch.object(tree, "_fs_session", None),
            patch.object(lifecycle, "_database", None),
            patch.object(lifecycle, "_session", None),
            patch.object(lifecycle, "_epoch", None),
            patch.object(policy, "require_tree_connection"),
            patch.object(policy, "config") as settings,
            patch.object(export, "WarningDialog") as warning,
            patch.object(export, "_export_picker_dialog") as picker,
            patch.object(export, "_prime_person_cache"),
        ):
            settings.get.return_value = True
            picker.side_effect = switch_account
            send()
            picker.side_effect = change_person
            send()
            session.post.assert_not_called()
            self.assertEqual(warning.call_count, 2)
            picker.side_effect = None
            picker.return_value = selection
            session.post.side_effect = [
                Mock(status_code=201, headers={"X-Entity-Id": "TEST-1"}),
                TimeoutError(),
            ]
            send()
            self.assertEqual(session.post.call_count, 2)
            self.assertEqual(
                utils.get_fsftid(database.get_person_from_handle(person.handle)),
                "TEST-1",
            )
            self.assertFalse(
                utils.get_fsftid(database.get_person_from_handle(partner.handle))
            )
            self.assertIn("did not confirm", warning.call_args.args[0])
            lifecycle.invalidate()

    def test_linked_update_keeps_fact_meaning_and_reviewed_dates(self) -> None:
        """Carry structured dates, places and descriptions through the actual GTK model."""
        from gramps.gen.fs.compare.comparators import CompareRow
        from gramps.gen.lib import Event, EventType
        from gramps.gui.fs import sync_directions as export

        database = Mock()
        event = Event()
        event.set_type(EventType.OCCUPATION)
        database.get_event_from_handle.return_value = event
        model = export._make_overview_model()
        model.add(
            list(
                CompareRow(
                    "red",
                    "Occupation",
                    "+1900",
                    "Teacher @ Example",
                    "+1880",
                    "",
                    kind="fact",
                    gr_handle="event",
                    gr_extra="Example",
                    fs_extra="Teacher",
                )
            )
        )
        model.add(
            list(
                CompareRow(
                    "red",
                    "Other name",
                    "",
                    "Example, Alex",
                    "",
                    "",
                    kind="name",
                    gr_extra="Example",
                    fs_extra="Alex",
                )
            )
        )
        items = export._collect_overview_push_items(model, database)
        self.assertEqual([item["kind"] for item in items], ["fact", "name"])

        def descendants(container: Gtk.Container) -> list[Gtk.Widget]:
            """Visit the native controls in the review without depending on CSS."""
            result = []
            for widget in container.get_children():
                result.append(widget)
                if isinstance(widget, Gtk.Container):
                    result.extend(descendants(widget))
            return result

        def cb_run(dialog: Gtk.Dialog) -> int:
            """Choose both values and verify that reflow preserves the actions."""
            widgets = descendants(dialog.get_content_area())
            choices = [
                widget for widget in widgets if isinstance(widget, Gtk.ComboBoxText)
            ]
            self.assertEqual(len(choices), 2)
            apply = dialog.get_widget_for_response(Gtk.ResponseType.OK)
            self.assertFalse(apply.get_sensitive())
            for choice in choices:
                self.assertTrue(choice.get_can_focus() or choice.get_focus_on_click())
                self.assertEqual(choice.get_active(), 0)
                self.assertGreaterEqual(choice.get_size_request()[1], 44)
                choice.set_active(1)
            self.assertTrue(apply.get_sensitive())
            self.assertIn("+1900", choices[0].get_accessible().get_description())
            self.assertIn("+1880", choices[0].get_accessible().get_description())
            scroll = next(
                widget for widget in widgets if isinstance(widget, Gtk.ScrolledWindow)
            )
            size = Gdk.Rectangle()
            size.width, size.height = 320, 280
            scroll.emit("size-allocate", size)
            self.assertEqual(
                choices[0].get_parent().child_get_property(choices[0], "top-attach"), 3
            )
            size.width = 1800
            scroll.emit("size-allocate", size)
            self.assertEqual(
                choices[0].get_parent().child_get_property(choices[0], "top-attach"), 0
            )
            return Gtk.ResponseType.OK

        with patch.object(Gtk.Dialog, "run", cb_run):
            message, chosen = export._prompt(None, items)
        payload = export.fs_sync_core._build_person_payload("TEST-1", chosen, message)[
            "persons"
        ][0]
        self.assertFalse(payload["names"][0]["preferred"])
        fact = payload["facts"][0]
        self.assertEqual(fact["type"], "http://gedcomx.org/Occupation")
        self.assertEqual(fact["value"], "Teacher")
        self.assertEqual(fact["place"], {"original": "Example"})
        self.assertEqual(fact["date"]["formal"], "+1900")

    def test_linked_update_rechecks_privacy_account_and_attachment(self) -> None:
        """Review only public data and save a confirmed memory exactly once."""
        from gramps.gen.db import DbTxn
        from gramps.gen.db.utils import make_database
        from gramps.gen.fs import lifecycle, policy, tree, utils
        from gramps.gen.lib import Media, MediaRef, Note
        from gramps.gui.fs import sync_directions as export

        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        state = SimpleNamespace(db=database)
        person = Person()
        person.primary_name.set_first_name("Fictional")
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        attachment = Path(folder.name) / "example.jpg"
        attachment.write_bytes(b"Fictional image")
        media = Media()
        media.set_path(str(attachment))
        hidden = Media()
        hidden.set_privacy(True)
        hidden.set_path(str(attachment))
        note = Note()
        note.set("Fictional private note")
        note.set_privacy(True)
        with DbTxn("Fictional linked person", database) as transaction:
            database.add_note(note, transaction)
            person.add_note(note.handle)
            for item in (media, hidden):
                database.add_media(item, transaction)
                reference = MediaRef()
                reference.set_reference_handle(item.handle)
                person.add_media_reference(reference)
            database.add_person(person, transaction)
            utils.link_gramps_fs_id(database, person, "TEST-1")

        session = Mock(
            logged=True, authorization_epoch=1, api_url="https://fixture.invalid"
        )
        session.head_url.return_value = Mock(status_code=200, headers={"ETag": '"one"'})
        session.get_jsonurl.return_value = {
            "persons": [{"id": "TEST-1", "notes": [], "sources": []}]
        }
        mode = "account"

        def choose(
            parent: Any, items: list[dict[str, Any]]
        ) -> tuple[str, list[dict[str, Any]]]:
            """Change one part of the approval while the picker is open."""
            if mode == "account":
                session.authorization_epoch += 1
            elif mode == "tree":
                with DbTxn("Hide media", database) as transaction:
                    media.set_privacy(True)
                    database.commit_media(media, transaction)
            elif mode == "file":
                attachment.write_bytes(b"Substitution")
            elif mode == "remote":
                session.head_url.return_value.headers = {"ETag": '"two"'}
            return "Reviewed", items

        def prime(*args: Any, **kwargs: Any) -> None:
            """Supply just the reviewed remote person without a network request."""
            remote = export.deserialize.Person("TEST-1")
            remote._etag = '"one"'

        with (
            patch.object(tree, "_fs_session", None),
            patch.object(lifecycle, "_database", None),
            patch.object(lifecycle, "_session", None),
            patch.object(lifecycle, "_epoch", None),
            patch.object(policy, "require_tree_connection"),
            patch.object(policy, "config") as settings,
            patch.object(export, "WarningDialog") as warning,
            patch.object(export, "_prompt", side_effect=choose) as picker,
            patch.object(export, "_prime_person_cache", side_effect=prime),
            patch.object(export, "compare_fs_to_gramps") as compare,
        ):
            settings.get.return_value = True
            session.post.side_effect = [
                TimeoutError(),
                Mock(status_code=201, headers={"X-Entity-Id": "M-1"}),
            ]
            for mode in ("account", "remote", "file", "tree", "timeout", "confirmed"):
                session.head_url.return_value.headers = {"ETag": '"one"'}
                with self.subTest(mode=mode):
                    picker.reset_mock()
                    export.sync_to_familysearch(state, None, [], person, session, None)
                    picker.assert_called_once()
                    self.assertEqual(
                        [item["kind"] for item in picker.call_args.args[1]],
                        ["memory_create"],
                    )
                    self.assertFalse(compare.call_args.kwargs["persist"])
                    if mode == "tree":
                        with DbTxn("Restore media", database) as transaction:
                            media.set_privacy(False)
                            database.commit_media(media, transaction)
                    if mode == "confirmed":
                        self.assertEqual(session.post.call_count, 2)
                        self.assertEqual(
                            utils.get_fsftid(
                                database.get_media_from_handle(media.handle)
                            ),
                            "M-1",
                        )
                        self.assertIn("successfully", warning.call_args.args[0])
                    else:
                        self.assertEqual(
                            session.post.call_count, int(mode == "timeout")
                        )
                        self.assertNotIn("successfully", warning.call_args.args[0])
                        self.assertFalse(
                            utils.get_fsftid(
                                database.get_media_from_handle(media.handle)
                            )
                        )
            lifecycle.invalidate()

    def test_linked_notes_and_sources_require_matching_public_records(self) -> None:
        """A note title alone must not authorise replacement or expose a private citation."""
        from gramps.gen.db import DbTxn
        from gramps.gen.db.utils import make_database
        from gramps.gen.fs import utils
        from gramps.gen.fs.fs_import.notes import add_note
        from gramps.gen.lib import Citation, Note, Source
        from gramps.gui.fs import sync_directions as export

        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        person = Person()
        state = SimpleNamespace(db=database)
        source, citation = Source(), Citation()
        secret = Note()
        secret.set("Private title")
        secret.set_privacy(True)
        with DbTxn("Fictional references", database) as transaction:
            database.add_note(secret, transaction)
            database.add_source(source, transaction)
            citation.set_reference_handle(source.handle)
            citation.add_note(secret.handle)
            citation.set_page("Page 2")
            database.add_citation(citation, transaction)
            utils.link_gramps_fs_id(database, citation, "S-1")
            person.add_citation(citation.handle)
            for identifier in ("N-1", "N-MISSING", ""):
                entry = SimpleNamespace(
                    subject="Fictional", text="Local note", id=identifier
                )
                note = add_note(database, transaction, entry, [])
                person.add_note(note.handle)
        session = Mock()
        session.head_url.return_value = Mock(status_code=200, headers={})
        session.get_jsonurl.return_value = {
            "persons": [
                {
                    "id": "TEST-1",
                    "sources": [],
                    "notes": [
                        {"id": "N-2", "subject": "Fictional", "text": "Unrelated"},
                        {"id": "N-1", "subject": "Fictional", "text": "Earlier"},
                    ],
                }
            ]
        }
        notes = export._collect_note_push_items(state, person, session, "TEST-1")
        self.assertEqual(
            [(item["kind"], item["fs_id"]) for item in notes],
            [("note_update", "N-1"), ("note_create", "")],
        )
        sources = export._collect_source_push_items(state, person, session, "TEST-1")
        self.assertEqual([item["kind"] for item in sources], ["source_link"])
        self.assertNotIn("Private title", str(sources))
        with DbTxn("Protect source", database) as transaction:
            source.set_privacy(True)
            database.commit_source(source, transaction)
        self.assertFalse(
            export._collect_source_push_items(state, person, session, "TEST-1")
        )
        session.get_jsonurl.return_value = None
        self.assertFalse(
            export._collect_note_push_items(state, person, session, "TEST-1")
        )
        session.post.assert_not_called()

    def test_gui_callbacks_never_echo_provider_error_or_state(self) -> None:
        """Exercise actual GUI overrides with synthetic OAuth replies."""
        with patch.object(
            fs_core, "resolve_access_code", return_value=AccessCode("fictional-code")
        ):
            session = GuiSession()
        self.addCleanup(fs_core.release_session, session)
        secret = "SENTINEL-private-callback"
        uri = (
            "https://example.invalid/callback?state=expected&error_description="
            + secret
        )
        with patch.object(fs_core, "_dbg") as debug:
            session.capture_redirect_uri(uri, "expected")
            self.assertFalse(session._oauth_code)
            self.assertNotIn(secret, session._oauth_error)
            session.capture_redirect_uri(uri, secret)
            self.assertFalse(session._oauth_code)
            self.assertNotIn(secret, str(debug.call_args_list))
        with (
            patch.object(session, "_get_parent_window", return_value=None),
            patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.OK),
            patch.object(Gtk.Entry, "get_text", return_value=uri),
            patch.object(fs_core, "_dbg") as debug,
        ):
            self.assertFalse(session._prompt_for_auth_code("https://example.invalid"))
            self.assertNotIn(secret, str(debug.call_args_list) + session._status_detail)
        session.capture_redirect_uri(
            "https://example.invalid?state=expected&code=fictional-code", "expected"
        )
        self.assertEqual(session._oauth_code, "fictional-code")
        session.capture_redirect_uri(
            "https://example.invalid?state=expected&code=one&code=two", "expected"
        )
        self.assertFalse(session._oauth_code)
        fs_core.release_session(session)
        self.assertIsNot(GuiSession._shared, session)

    def test_masked_blank_entry_does_not_bind_or_lose_credentials(self) -> None:
        """Typing never persists a code, and failed storage preserves the input."""
        preferences = object.__new__(GrampsPreferences)
        grid = Gtk.Grid()
        self.addCleanup(grid.destroy)
        for key in (LEGACY_KEY, STORE_KEY):
            self.addCleanup(config.set, key, config.get(key))
        config.set(LEGACY_KEY, "fictional-old")
        config.set(STORE_KEY, "")
        preferences.add_credential_control(grid, 0)
        controls = grid.get_child_at(2, 0)
        entry, buttons, status = controls.get_children()
        save, migrate = buttons.get_children()
        self.assertEqual(entry.get_text(), "")
        self.assertFalse(entry.get_visibility())
        self.assertFalse(save.get_sensitive())
        entry.set_text("fictional-replacement")
        self.assertTrue(save.get_sensitive())
        self.assertEqual(config.get(LEGACY_KEY), "fictional-old")
        with patch(
            "gramps.gui.configure.store_access_code",
            side_effect=UnavailableError("Locked"),
        ):
            save.clicked()
        self.assertEqual(entry.get_text(), "fictional-replacement")
        self.assertEqual(status.get_text(), "Locked")
        self.assertTrue(migrate.get_sensitive())
        with patch("gramps.gui.configure.store_access_code") as store:
            save.clicked()
            store.assert_called_once_with("fictional-replacement")
        self.assertEqual(entry.get_text(), "")
        self.assertFalse(save.get_sensitive())


# -------------------------------------------------------------------------
# ConnectionsControlsTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ConnectionsControlsTest(unittest.TestCase):
    """Exercise real account controls without provider requests or user records."""

    def setUp(self) -> None:
        """Use an isolated view and restore the integration preference afterwards."""
        self.view = object.__new__(ConnectionsView)
        self.view.selected_provider = "FamilySearch"
        self.view.signing_out = False
        self.view.dbstate = Mock()
        self.view.uistate = Mock()
        enabled = config.get("familysearch.enable")
        self.addCleanup(config.set, "familysearch.enable", enabled)
        config.set("familysearch.enable", False)

    def test_website_write_control_saves_and_tracks_external_preferences(self) -> None:
        """Both account and preference controls reflect one enforced transport key."""
        key = "familysearch.website-writes"
        previous = config.get(key)
        self.addCleanup(config.set, key, previous)
        config.set(key, False)
        control = self.view.website_write_control()
        self.addCleanup(control.destroy)
        self.assertEqual(control.get_active_id(), "off")
        with patch.object(config, "save") as save:
            control.set_active_id("on")
            self.assertTrue(config.get(key))
            save.assert_called_once()
            save.reset_mock()
            config.set(key, False)
            self.assertEqual(control.get_active_id(), "off")
            save.assert_not_called()
        control.destroy()
        config.set(key, True)

    def test_provider_artwork_is_local_and_has_accessible_identity(self) -> None:
        """Render installed artwork at the requested size without fetching it."""
        for name in ("FamilySearch", "Geni", "MyHeritage", "Gramps Web"):
            with self.subTest(provider=name):
                icon = provider_icon(name, 44)
                self.addCleanup(icon.destroy)
                if name == "Gramps Web" and isinstance(icon, Gtk.Label):
                    self.assertEqual(icon.get_text(), "G")
                    self.assertIn(
                        "provider-gramps-web",
                        icon.get_style_context().list_classes(),
                    )
                    self.assertEqual(icon.get_accessible().get_name(), name)
                    continue
                self.assertIsInstance(icon, Gtk.Image)
                self.assertEqual(icon.get_accessible().get_name(), name)
                pixbuf = icon.get_pixbuf()
                self.assertIsNotNone(pixbuf)
                self.assertLessEqual(max(pixbuf.get_width(), pixbuf.get_height()), 44)

    def test_absent_provider_artwork_does_not_break_account_controls(self) -> None:
        """Missing optional artwork retains the provider's accessible identity."""
        with patch("gramps.gui.integrationstatus.IMAGE_DIR", "/missing-artwork"):
            for name in ("Geni", "MyHeritage", "Unknown provider"):
                icon = provider_icon(name)
                self.addCleanup(icon.destroy)
                self.assertIsInstance(icon, Gtk.Label)
                self.assertEqual(icon.get_accessible().get_name(), name)

    def test_disabled_provider_retains_separate_logout_control(self) -> None:
        """Disabling exchange must still leave a retained account able to sign out."""
        with (
            patch(
                "gramps.plugins.view.connections.familysearch_status",
                return_value=("Disabled", True),
            ),
            patch.object(
                self.view, "provider_mark", return_value=Gtk.Label(label="FS")
            ),
            patch.object(self.view, "cb_sign_out") as sign_out,
            patch.object(self.view, "cb_settings") as settings,
        ):
            row = self.view.provider_row("FamilySearch", "Disabled")
            self.addCleanup(row.destroy)
            manage, logout = row.get_children()[-1].get_children()
            self.assertTrue(logout.get_sensitive())
            manage.clicked()
            settings.assert_called_once()
            sign_out.assert_not_called()
            logout.clicked()
            sign_out.assert_called_once()

    def test_disabled_signed_out_provider_cannot_start_login(self) -> None:
        """An unavailable integration must not offer an enabled sign-in control."""
        with (
            patch(
                "gramps.plugins.view.connections.familysearch_status",
                return_value=("Disabled", False),
            ),
            patch.object(
                self.view, "provider_mark", return_value=Gtk.Label(label="FS")
            ),
        ):
            row = self.view.provider_row("FamilySearch", "Disabled")
            self.addCleanup(row.destroy)
            self.assertFalse(row.get_children()[-1].get_children()[-1].get_sensitive())

    def test_old_hint_control_cannot_open_a_different_tree(self) -> None:
        """A retained control is bound to its rendered tree and provider profile."""
        original = self.view.dbstate.db
        status = Gtk.Label()
        status_box = Gtk.Box()
        status_box.pack_start(status, False, False, 0)
        with patch(
            "gramps.plugins.view.connections.open_familysearch_comparison"
        ) as compare:
            self.view.cb_compare(
                Gtk.Button(),
                PersonHandle("person"),
                original,
                "FS-ORIGINAL",
                status,
            )
            compare.assert_called_once()
            self.assertIs(compare.call_args.args[0], self.view.dbstate)
            self.assertIs(compare.call_args.kwargs["expected_database"], original)
            self.assertEqual(compare.call_args.kwargs["expected_fsid"], "FS-ORIGINAL")
            compare.call_args.kwargs["on_stale"]()
            self.assertIn("comparison target changed", status.get_text())
            compare.reset_mock()
            self.view.dbstate.db = Mock()
            self.view.cb_compare(
                Gtk.Button(),
                PersonHandle("person"),
                original,
                "FS-ORIGINAL",
                status,
            )
            compare.assert_called_once()
            self.assertIs(compare.call_args.kwargs["expected_database"], original)
            self.assertEqual(compare.call_args.kwargs["expected_fsid"], "FS-ORIGINAL")

    def test_person_workspace_comparison_captures_tree_and_profile(self) -> None:
        """Person workspace comparison keeps the displayed target identity."""
        dbstate = Mock()
        uistate = Mock()
        database = Mock()
        status = Gtk.Label()
        status_box = Gtk.Box()
        status_box.pack_start(status, False, False, 0)
        target = Mock(spec=PersonWorkspaceView, dbstate=dbstate, uistate=uistate)
        with patch(
            "gramps.plugins.view.personworkspace.open_familysearch_comparison"
        ) as compare:
            PersonWorkspaceView.cb_compare_provider(
                target, Gtk.Button(), PersonHandle("person"), database, "FS-1", status
            )
        self.assertIs(compare.call_args.kwargs["expected_database"], database)
        self.assertEqual(compare.call_args.kwargs["expected_fsid"], "FS-1")
        compare.call_args.kwargs["on_stale"]()
        self.assertIn("comparison target changed", status.get_text())

    def test_record_workspace_comparison_captures_tree_and_profile(self) -> None:
        """Record workspace comparison keeps the displayed target identity."""
        dbstate = Mock()
        uistate = Mock()
        database = Mock()
        status = Gtk.Label()
        status_box = Gtk.Box()
        status_box.pack_start(status, False, False, 0)
        target = Mock(
            spec=RecordInspector,
            manager=SimpleNamespace(dbstate=dbstate, uistate=uistate),
        )
        with patch(
            "gramps.gui.recordworkspace.open_familysearch_comparison"
        ) as compare:
            RecordInspector.cb_compare(
                target, Gtk.Button(), PersonHandle("person"), database, "FS-2", status
            )
        self.assertIs(compare.call_args.kwargs["expected_database"], database)
        self.assertEqual(compare.call_args.kwargs["expected_fsid"], "FS-2")
        compare.call_args.kwargs["on_stale"]()
        self.assertIn("comparison target changed", status.get_text())


# -------------------------------------------------------------------------
#
# MenuCommandsTest
#
# -------------------------------------------------------------------------
class MenuCommandsTest(unittest.TestCase):
    """Exercise menu traversal without requiring a display or database."""

    def test_second_visible_group_preserves_commands(self) -> None:
        """A command belongs to every listed group, not just the first."""
        application = MagicMock()
        manager = UIManager(
            application,
            (
                '<interface><menu id="menubar"><section id="menubar-update">'
                '<placeholder id="items"><item groups="Editor   People">'
                '<attribute name="label">_Search</attribute>'
                '<attribute name="action">win.Search</attribute>'
                "</item></placeholder></section></menu></interface>"
            ),
        )
        manager.show_groups = ["People"]
        manager.update_menu(init=True)
        self.assertEqual(
            [item.label for item in menu_commands(application.menubar)], ["Search"]
        )
        manager.show_groups = []
        manager.update_menu(init=True)
        self.assertEqual(menu_commands(application.menubar), [])

    def test_failed_menu_batch_is_reversible(self) -> None:
        """A malformed add-on must not half-replace or half-remove a view menu."""
        manager = UIManager(
            MagicMock(),
            '<interface><placeholder id="slot"><item/></placeholder></interface>',
        )
        before = ElementTree.tostring(manager.et_xml)
        for operation in (manager.add_ui_from_string, manager.remove_ui):
            with (
                self.subTest(operation=operation),
                self.assertRaises(ElementTree.ParseError),
            ):
                operation(
                    [
                        '<placeholder id="slot"><section/></placeholder>',
                        '<!DOCTYPE item><item id="late"/>',
                    ]
                )
            self.assertEqual(ElementTree.tostring(manager.et_xml), before)

    def test_menu_fragment_identifiers_are_literal(self) -> None:
        """Punctuation in a generated ID is not an XPath expression."""
        manager = UIManager(
            MagicMock(), '<interface><placeholder id="O\'Brien"/></interface>'
        )
        changes = ['<placeholder id="O\'Brien"><item/></placeholder>']
        self.assertIs(manager.add_ui_from_string(changes), changes)
        self.assertEqual(len(manager.et_xml), 1)
        self.assertEqual(len(manager.et_xml[0]), 1)
        manager.remove_ui(changes)
        self.assertEqual(len(manager.et_xml[0]), 0)

    def test_empty_action_group_keeps_sensitivity(self) -> None:
        """Loading and filtered groups have a state before any actions exist."""
        manager = UIManager(MagicMock(), "<interface/>")
        group = ActionGroup("Empty")
        manager.set_actions_sensitive(group, False)
        self.assertFalse(manager.get_actions_sensitive(group))

    def test_reentrant_config_callbacks_are_dispatched_once(self) -> None:
        """Closing one native control during a setting change must not skip the next."""
        with TemporaryDirectory() as folder:
            settings = ConfigManager(str(Path(folder) / "fictional.ini"))
            settings.register("window.visible", False)
            calls: list[str] = []

            def cb_close(*args: object) -> None:
                """Retire one observer and attach its replacement during notification."""
                calls.append("closed")
                settings.disconnect(first)
                settings.connect("window.visible", lambda *_: calls.append("new"))

            first = settings.connect("window.visible", cb_close)
            settings.connect("window.visible", lambda *_: calls.append("other"))
            settings.set("window.visible", True)
            self.assertEqual(calls, ["closed", "other"])
            settings.set("window.visible", False)
            self.assertEqual(calls, ["closed", "other", "other", "new"])

    def test_nested_addon_target_and_search(self) -> None:
        """Preserve typed plug-in targets and search their full menu path."""
        submenu = Gio.Menu()
        item = Gio.MenuItem.new("_People", None)
        target = GLib.Variant("s", "1 2")
        item.set_action_and_target_value("win.ViewInCategory", target)
        submenu.append_item(item)
        menu = Gio.Menu()
        menu.append_submenu("_Add-on Views", submenu)
        command = menu_commands(menu)[0]
        self.assertEqual(command.label, "People")
        self.assertEqual(command.path, "Add-on Views")
        self.assertEqual(command.target, target)
        self.assertTrue(command.matches("PEOPLE add-on"))
        self.assertFalse(command.matches("people unknown"))

    def test_live_menu_changes_and_empty_sections(self) -> None:
        """Newly added and removed menu actions are reflected on each read."""
        section = Gio.Menu()
        menu = Gio.Menu()
        menu.append_section(None, section)
        self.assertEqual(menu_commands(menu), [])
        section.append("_Backup", "win.Backup")
        self.assertEqual(menu_commands(menu)[0].action, "win.Backup")
        section.remove_all()
        self.assertEqual(menu_commands(menu), [])

    def test_mnemonic_escaping(self) -> None:
        """Keep literal underscores in translated and add-on menu labels."""
        self.assertEqual(menu_text("_Export family__tree"), "Export family_tree")

    def test_system_and_unknown_palettes(self) -> None:
        """System colours remain the fallback for unknown saved preferences."""
        self.assertEqual(palette_css(0), b"")
        self.assertEqual(palette_css(42), b"")

    def test_workspace_colour_pairs_meet_enhanced_contrast(self) -> None:
        """Keep the base text, link and selection colours legible on every palette."""

        def luminance(colour: str) -> float:
            """Convert an sRGB triplet to relative luminance."""
            channels = [int(colour[start : start + 2], 16) / 255 for start in (1, 3, 5)]
            return sum(
                weight
                * (
                    channel / 12.92
                    if channel <= 0.04045
                    else ((channel + 0.055) / 1.055) ** 2.4
                )
                for channel, weight in zip(channels, (0.2126, 0.7152, 0.0722))
            )

        for background, surface, text, accent, selected in PALETTES.values():
            for foreground, base in (
                (text, background),
                (text, surface),
                (accent, background),
                (accent, surface),
                (selected, accent),
            ):
                with self.subTest(foreground=foreground, base=base):
                    dark, light = sorted(map(luminance, (foreground, base)))
                    self.assertGreaterEqual((light + 0.05) / (dark + 0.05), 7.0)

    def test_text_scale_uses_desktop_font_and_units(self) -> None:
        """Respect desktop point/pixel sizes and reject out-of-range settings."""
        self.assertEqual(text_scale_css(100, "Sans 10"), b"")
        self.assertEqual(text_scale_css(999, "Sans 10"), b"")
        self.assertIn(b"12.5pt", text_scale_css(125, "Sans 10"))
        self.assertIn(b"20px", text_scale_css(200, "Sans 10px"))


# -------------------------------------------------------------------------
#
# WorkspaceWidgetsTest
#
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class WorkspaceWidgetsTest(unittest.TestCase):
    """Exercise real GTK and Gio actions in an isolated application."""

    def setUp(self) -> None:
        """Create a window and two commands without loading any family data."""
        self.saved = {
            key: config.get(key)
            for key in (
                "interface.modern-workspace",
                "interface.compact-workspace",
                "interface.workspace-palette",
                "interface.workspace-text-scale",
                "interface.workspace-reduce-motion",
                "interface.workspace-large-controls",
            )
        }
        config.set("interface.modern-workspace", True)
        self.app = Gtk.Application(
            application_id="org.gramps_project.WorkspaceTest" + uuid4().hex,
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        self.app.register(None)
        self.window = Gtk.ApplicationWindow(application=self.app)
        self.calls: list[str] = []
        self.enabled = Gio.SimpleAction.new("Enabled", GLib.VariantType.new("s"))
        self.enabled.connect("activate", self.cb_record)
        self.window.add_action(self.enabled)
        self.disabled = Gio.SimpleAction.new("Disabled", None)
        self.disabled.set_enabled(False)
        self.window.add_action(self.disabled)
        menu = Gio.Menu()
        item = Gio.MenuItem.new("Run command", None)
        item.set_action_and_target_value("win.Enabled", GLib.Variant("s", "target"))
        menu.append_item(item)
        menu.append("Unavailable command", "win.Disabled")
        self.app.set_menubar(menu)
        self.palette: CommandPalette | None = None

    def tearDown(self) -> None:
        """Destroy only test windows and restore the appearance preferences."""
        if self.palette:
            self.palette.destroy()
        self.window.destroy()
        for key, value in self.saved.items():
            config.set(key, value)

    def cb_record(self, action: Gio.SimpleAction, parameter: GLib.Variant) -> None:
        """Record the value dispatched to the real action."""
        self.calls.append(parameter.get_string())

    def test_native_toolbar_rebuild_keeps_focus_and_accessible_name(self) -> None:
        """Actual main-window XML keeps the same keyboard target after a menu change."""
        from gramps.gui.grampsgui import UIDEFAULT

        self.window.add_action(Gio.SimpleAction.new("Open", None))
        manager = UIManager(self.app, UIDEFAULT)
        manager.update_menu(init=True)
        holder = Gtk.Box()
        self.window.add(holder)
        toolbar = manager.get_widget("ToolBar")
        if toolbar is None:
            self.fail("No main toolbar was built")
        holder.add(toolbar)
        self.window.show_all()
        control = manager._toolbar_controls(toolbar)["win.Open"]
        control.grab_focus()
        self.assertIs(self.window.get_focus(), control)
        self.assertTrue(control.get_accessible().get_name())
        manager.update_menu()
        rebuilt = manager.get_widget("ToolBar")
        self.assertIsNot(toolbar, rebuilt)
        self.assertIs(
            self.window.get_focus(), manager._toolbar_controls(rebuilt)["win.Open"]
        )
        self.assertEqual(len(holder.get_children()), 1)

    def test_invalid_shortcut_overrides_do_not_replace_working_map(self) -> None:
        """An invalid file must not stop startup or partially remap actions."""
        manager = UIManager(self.app, "<interface/>")
        with TemporaryDirectory() as folder:
            filename = Path(folder) / "gramps.accel"
            filename.write_text("{'win.Open':'<Primary>o'}", encoding="utf-8")
            manager.load_accels(str(filename))
            for invalid in (
                "{} bad",
                "[]",
                "{'win.Open':7}",
                "{'win.Open':'not a key'}",
            ):
                filename.write_text(invalid, encoding="utf-8")
                manager.load_accels(str(filename))
                self.assertEqual(manager.accel_dict, {"win.Open": "<Primary>o"})

    def test_target_activation(self) -> None:
        """Activating a result dispatches its original typed target exactly once."""
        self.palette = CommandPalette(self.window)
        self.palette.cb_activate_selected(self.palette.search)
        self.assertEqual(self.calls, ["target"])

    def test_accessible_command_search_and_keyboard_return(self) -> None:
        """Expose labels, paths and availability without revealing typed targets."""
        self.palette = CommandPalette(self.window)
        palette = self.palette
        selected = palette.results.get_selected_row()
        self.assertEqual(selected.get_accessible().get_name(), "Run command")
        self.assertNotIn("target", selected.get_accessible().get_description() or "")
        self.assertEqual(palette.status.get_accessible().get_role(), Atk.Role.STATUSBAR)
        self.assertIn("2", palette.status.get_text())
        self.assertIn("1", palette.status.get_text())
        selected.grab_focus()
        self.assertTrue(
            palette.cb_results_key(palette.results, SimpleNamespace(keyval=Gdk.KEY_Up))
        )
        self.assertIs(palette.get_focus(), palette.search)
        palette.search.set_text("Unavailable")
        palette.cb_activate_row(palette.results, selected)
        self.assertEqual(self.calls, [])
        self.assertIsNone(palette.results.get_selected_row())
        self.assertEqual(
            palette.status.get_accessible().get_name(), palette.status.get_text()
        )
        self.assertTrue(palette.get_visible())

    def test_command_shortcuts_stack_and_recover(self) -> None:
        """Resize without losing the full command label, shortcut or selection."""
        self.app.set_accels_for_action("win.Enabled::target", ["<Primary>r"])
        self.palette = CommandPalette(self.window)
        palette = self.palette
        selected = palette.results.get_selected_row()
        self.assertTrue(palette.headings)
        for width, orientation in (
            (180, Gtk.Orientation.VERTICAL),
            (2000, Gtk.Orientation.HORIZONTAL),
        ):
            palette.cb_results_size(
                palette.results.get_parent(), SimpleNamespace(width=width)
            )
            self.assertEqual(palette.headings[0].get_orientation(), orientation)
            self.assertTrue(palette.headings[0].get_children()[0].get_line_wrap())
            self.assertIs(palette.results.get_selected_row(), selected)
        self.assertEqual(self.calls, [])

    def test_disabled_and_stale_actions(self) -> None:
        """A stale activation disables its row without closing the palette."""
        self.palette = CommandPalette(self.window)
        rows = self.palette.results.get_children()
        self.assertFalse(rows[1].get_sensitive())
        self.enabled.set_enabled(False)
        self.palette.cb_activate_row(self.palette.results, rows[0])
        self.assertEqual(self.calls, [])
        self.assertFalse(rows[0].get_sensitive())
        self.assertTrue(self.palette.get_visible())

    def test_search_refreshes_action_availability_without_dispatch(self) -> None:
        """Filtering reflects current enablement without running any command."""
        self.palette = CommandPalette(self.window)
        rows = self.palette.results.get_children()
        self.assertFalse(rows[1].get_sensitive())

        self.disabled.set_enabled(True)
        self.palette.search.set_text("Unavailable command")
        self.palette.cb_search_changed(self.palette.search)
        self.assertIs(self.palette.results.get_selected_row(), rows[1])
        self.assertTrue(rows[1].get_sensitive())
        self.assertEqual(self.calls, [])

        self.enabled.set_enabled(False)
        self.palette.search.set_text("Run command")
        self.palette.cb_search_changed(self.palette.search)
        self.assertFalse(rows[0].get_sensitive())
        self.assertIsNone(self.palette.results.get_selected_row())
        self.assertEqual(self.calls, [])

    def test_search_empty_and_matching_results(self) -> None:
        """Enter on an empty search cannot activate the previous selection."""
        self.palette = CommandPalette(self.window)
        self.palette.search.set_text("no such command")
        self.palette.cb_search_changed(self.palette.search)
        self.assertIsNone(self.palette.results.get_selected_row())
        self.palette.cb_activate_selected(self.palette.search)
        self.assertEqual(self.calls, [])
        self.palette.search.set_text("RUN")
        self.palette.cb_search_changed(self.palette.search)
        self.assertIsNotNone(self.palette.results.get_selected_row())

    def test_enter_before_search_debounce(self) -> None:
        """Typing and immediately pressing Enter cannot run a stale result."""
        self.palette = CommandPalette(self.window)
        self.palette.search.set_text("unmatched search")
        self.palette.cb_activate_selected(self.palette.search)
        self.assertEqual(self.calls, [])

    def test_down_before_search_debounce_uses_latest_enabled_match(self) -> None:
        """Down refreshes current results but never runs the selected action."""
        self.palette = CommandPalette(self.window)
        self.palette.search.set_text("Run command")
        handled = self.palette.cb_search_key(
            self.palette.search, SimpleNamespace(keyval=Gdk.KEY_Down)
        )
        selected = self.palette.results.get_selected_row()
        self.assertTrue(handled)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(self.palette.commands[selected].label, "Run command")
        self.assertTrue(selected.get_sensitive())
        # GTK focus state is meaningful only after the dialog is activated.
        if self.palette.is_active():
            self.assertTrue(selected.has_focus())
        self.assertEqual(self.calls, [])

        self.palette.cb_activate_selected(self.palette.search)
        self.assertEqual(self.calls, ["target"])

        self.palette = CommandPalette(self.window)
        self.palette.search.set_text("no matching command")
        handled = self.palette.cb_search_key(
            self.palette.search, SimpleNamespace(keyval=Gdk.KEY_Down)
        )
        self.assertFalse(handled)
        self.assertIsNone(self.palette.results.get_selected_row())
        if self.palette.is_active():
            self.assertTrue(self.palette.search.has_focus())
        self.assertEqual(self.calls, ["target"])

        self.palette.search.set_text("Unavailable command")
        handled = self.palette.cb_search_key(
            self.palette.search, SimpleNamespace(keyval=Gdk.KEY_Down)
        )
        self.assertFalse(handled)
        self.assertIsNone(self.palette.results.get_selected_row())
        if self.palette.is_active():
            self.assertTrue(self.palette.search.has_focus())
        self.assertEqual(self.calls, ["target"])

    def test_appearance_toggle_and_compact_stylesheet(self) -> None:
        """Both spacing variants parse and classic appearance removes the provider."""
        header = WorkspaceHeader(self.window)
        self.window.add(header)
        self.assertIsNotNone(header.provider)
        for palette in (1, 2, 3, 4, 0):
            config.set("interface.workspace-palette", palette)
            self.assertIsNotNone(header.provider)
        config.set("interface.workspace-reduce-motion", True)
        self.assertIsNotNone(header.provider)
        config.set("interface.compact-workspace", True)
        self.assertIsNotNone(header.provider)
        config.set("interface.workspace-text-scale", 200)
        self.assertIsNotNone(header.provider)
        config.set("interface.modern-workspace", False)
        self.assertIsNone(header.provider)
        self.assertFalse(header.get_visible())
        config.set("interface.modern-workspace", True)
        self.assertTrue(header.get_visible())

    def test_header_reflows_without_losing_review_state_or_actions(self) -> None:
        """Keep the same labelled controls when text size or width changes."""
        header = WorkspaceHeader(self.window)
        self.window.add(header)
        header.manager = SimpleNamespace(
            dbstate=SimpleNamespace(
                db=SimpleNamespace(
                    is_open=lambda: True, readonly=True, get_dbname=lambda: "Fixture"
                )
            )
        )
        header.cb_tree_changed()
        header.set_view("Records", "People")
        config.set("interface.workspace-text-scale", 100)
        header.cb_header_size(header, SimpleNamespace(width=1200))
        self.assertTrue(header.view_context.get_visible())
        self.assertTrue(header.search_label.get_visible())
        config.set("interface.workspace-text-scale", 200)
        self.assertFalse(header.view_context.get_visible())
        self.assertFalse(header.search_label.get_visible())
        header.cb_header_size(header, SimpleNamespace(width=350))
        self.assertLessEqual(header.tool_scroll.get_min_content_width(), 350)
        self.assertTrue(header.review_icon.get_visible())
        self.assertIn("Read-only", header.tree_button.get_accessible().get_name())
        for button in (
            header.search_button,
            header.inspector_button,
            header.tree_button,
        ):
            self.assertTrue(button.get_visible())
            self.assertTrue(button.get_can_focus())
            self.assertTrue(button.get_accessible().get_name())
        header.cb_header_size(header, SimpleNamespace(width=2400))
        self.assertTrue(header.view_context.get_visible())
        self.assertEqual(header.title.get_text(), "People")

    def test_large_controls_override_compact_in_narrow_workspace(self) -> None:
        """Measure real button requests, including the icon-only header."""
        config.set("interface.compact-workspace", True)
        config.set("interface.workspace-large-controls", True)
        header = WorkspaceHeader(self.window)
        self.window.add(header)
        self.window.show_all()
        header.cb_header_size(header, SimpleNamespace(width=340))
        self.assertIsNotNone(header.provider)
        for button in (
            header.tree_button,
            header.search_button,
            header.inspector_button,
        ):
            with self.subTest(button=button.get_accessible().get_name()):
                minimum, _natural = button.get_preferred_size()
                self.assertGreaterEqual(minimum.width, 44)
                self.assertGreaterEqual(minimum.height, 44)
        config.set("interface.workspace-large-controls", False)
        self.assertIsNotNone(header.provider)

    def test_region_shortcuts_follow_visible_controls_without_activation(self) -> None:
        """Skip the hidden page, collapsed panels and disabled task strip."""
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(container)
        header = WorkspaceHeader(self.window)
        navigation = Gtk.Button(label="Navigation")
        tasks = Gtk.Button(label="Tasks", sensitive=False)
        notebook = Gtk.Notebook(show_tabs=False)
        notebook.append_page(Gtk.Entry(), None)
        active = Gtk.Entry()
        notebook.append_page(active, None)
        inspector = Gtk.Button(label="Inspect")
        for region in (header, navigation, tasks, notebook, inspector):
            container.add(region)
        header.manager = SimpleNamespace(
            notebook=notebook,
            ebox=navigation,
            workspace_tasks=tasks,
            workspace_inspector=inspector,
        )
        navigation.connect("clicked", lambda *_args: self.calls.append("navigation"))
        self.window.show_all()
        notebook.set_current_page(1)
        inspector.hide()
        header.search_button.grab_focus()
        forward = self.window.lookup_action("WorkspaceNextRegion")
        backward = self.window.lookup_action("WorkspacePreviousRegion")
        forward.activate(None)
        self.assertIs(self.window.get_focus(), navigation)
        forward.activate(None)
        self.assertIs(self.window.get_focus(), active)
        forward.activate(None)
        self.assertTrue(self.window.get_focus().is_ancestor(header))
        inspector.show()
        backward.activate(None)
        self.assertIs(self.window.get_focus(), inspector)
        backward.activate(None)
        self.assertIs(self.window.get_focus(), active)
        self.assertEqual(notebook.get_current_page(), 1)
        self.assertEqual(self.calls, [])

    def test_region_shortcuts_do_not_replace_custom_bindings(self) -> None:
        """Keep existing add-on keys and the user's previous-region binding."""
        self.app.set_accels_for_action("win.Existing", ["<Primary>F6"])
        self.app.set_accels_for_action("win.WorkspacePreviousRegion", ["<Shift>F8"])
        self.window.add(WorkspaceHeader(self.window))
        self.assertFalse(self.app.get_accels_for_action("win.WorkspaceNextRegion"))
        self.assertEqual(
            self.app.get_actions_for_accel("<Shift>F8"), ["win.WorkspacePreviousRegion"]
        )
        self.assertIn(
            "Move to the previous workspace region",
            [command.label for command in shortcut_commands(self.window)],
        )

    def test_titlebar_preserves_classic_title_and_fullscreen_commands(self) -> None:
        """Keep one native window while moving only its workspace controls."""
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(body)
        header = WorkspaceHeader(self.window)
        with patch("gramps.gui.workspace.is_quartz", return_value=False):
            header.bind_titlebar(body)
        chrome = self.window.get_titlebar()
        self.assertIs(chrome, header.titlebar)
        self.assertIs(header.get_parent(), header.title_stack)
        self.window.set_title("Fictional renamed tree")
        config.set("interface.modern-workspace", False)
        self.assertIs(self.window.get_titlebar(), chrome)
        assert header.title_stack is not None
        self.assertEqual(
            header.title_stack.get_visible_child().get_text(), "Fictional renamed tree"
        )
        config.set("interface.modern-workspace", True)
        event = Gdk.Event.new(Gdk.EventType.WINDOW_STATE)
        event.new_window_state = Gdk.WindowState.FULLSCREEN
        header.cb_window_state(self.window, event)
        self.assertIs(header.get_parent(), header.header_body)
        self.assertTrue(header.get_visible())
        event.new_window_state = Gdk.WindowState.MAXIMIZED
        header.cb_window_state(self.window, event)
        self.assertIs(header.get_parent(), header.title_stack)
        self.assertIs(self.window.get_titlebar(), chrome)

    def test_native_window_buttons_stay_in_titlebar(self) -> None:
        """The program HeaderBar keeps its own minimize, maximize and close buttons."""
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(body)
        header = WorkspaceHeader(self.window)
        with patch("gramps.gui.workspace.is_quartz", return_value=False):
            header.bind_titlebar(body)
        assert header.titlebar is not None
        self.assertIs(self.window.get_titlebar(), header.titlebar)
        self.assertEqual(
            header.titlebar.get_decoration_layout(), ":minimize,maximize,close"
        )
        self.assertTrue(header.titlebar.get_show_close_button())
        self.assertIsNone(getattr(header, "window_controls", None))
        for modern in (False, True):
            config.set("interface.modern-workspace", modern)
            self.assertEqual(
                header.titlebar.get_decoration_layout(), ":minimize,maximize,close"
            )
            self.assertTrue(header.titlebar.get_show_close_button())
            self.assertIsNone(getattr(header, "window_controls", None))

    def test_quartz_and_classic_start_keep_native_chrome(self) -> None:
        """Existing platform chrome remains the authority for Mac and classic start."""
        for quartz, modern in ((True, True), (False, False)):
            window = Gtk.ApplicationWindow(application=self.app)
            body = Gtk.Box()
            window.add(body)
            config.set("interface.modern-workspace", modern)
            header = WorkspaceHeader(window)
            with patch("gramps.gui.workspace.is_quartz", return_value=quartz):
                header.bind_titlebar(body)
            self.assertIsNone(window.get_titlebar())
            self.assertIs(header.get_parent(), body)
            window.destroy()

    def test_toolbar_drawer_preserves_native_actions_and_classic_mode(self) -> None:
        """Reparenting the toolbar retains live commands through repeated toggles."""
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(host)
        header = WorkspaceHeader(self.window)
        host.pack_start(header, False, False, 0)
        holder = Gtk.Box()
        host.pack_start(holder, False, False, 0)
        command = Gtk.Button(label="Native action")
        command.set_action_name("win.Enabled")
        command.set_action_target_value(GLib.Variant("s", "retained"))
        holder.add(command)
        header.bind_toolbar(holder, host)
        for _attempt in range(2):
            self.assertTrue(header.tool_scroll.is_ancestor(header.tool_popover))
            self.assertTrue(command.is_ancestor(header.tool_popover))
            command.clicked()
            config.set("interface.modern-workspace", False)
            self.assertIs(holder.get_parent(), host)
            self.assertIs(command.get_parent(), holder)
            config.set("interface.modern-workspace", True)
        self.assertEqual(self.calls, ["retained", "retained"])

    def test_existing_keyboard_binding_is_preserved(self) -> None:
        """Do not replace an existing application or add-on Ctrl+K shortcut."""
        self.app.set_accels_for_action("win.Existing", ["<Primary>k"])
        self.app.set_accels_for_action("win.Addon", ["<Primary><Shift>k"])
        header = WorkspaceHeader(self.window)
        self.assertFalse(self.app.get_accels_for_action("win.WorkspaceViews"))
        self.assertEqual(self.app.get_actions_for_accel("<Primary>k"), ["win.Existing"])
        self.assertFalse(header.search_shortcut.get_visible())
        self.assertNotIn("Ctrl+K", header.search_button.get_tooltip_text())

    def test_switch_views_with_hidden_sidebar_and_replaced_registration(self) -> None:
        """Resolve native layout targets without exposing similarly named menu actions."""
        metadata = SimpleNamespace(
            id="familyworkspaceview",
            name="Family focus",
            category=("Ancestry", "Ancestry"),
        )
        manager = Mock(dbstate=DbState())
        manager.get_views.return_value = [[(metadata, None)]]
        sidebar = ResearchSidebar(manager.dbstate, Mock(viewmanager=manager), [], {})
        self.addCleanup(sidebar.window.destroy)
        sidebar.window.hide()
        manager.navigator.research_sidebar = sidebar
        header = WorkspaceHeader(self.window)
        self.window.add(header)
        header.bind_manager(manager)
        choice = Gtk.ComboBoxText()
        self.addCleanup(choice.destroy)
        choice.append("left", "Left")
        manager.active_page = SimpleNamespace(pdata=metadata, layout_choice=choice)
        manager.goto_page.return_value = manager.active_page
        header.view_switcher.clicked()
        palette = header.palette
        if palette is None:
            self.fail("The header did not open the view directory")
        self.assertEqual(len(palette.commands), 7)
        self.assertTrue(palette.views_only)
        palette.search.set_text("left horizontal")
        palette.cb_activate_selected(palette.search)
        manager.goto_page.assert_called_once_with(0, 0)
        self.assertEqual(choice.get_active_id(), "left")
        self.assertFalse(sidebar.window.get_visible())
        self.assertIsNone(header.palette)
        manager.goto_page.reset_mock()
        self.app.get_menubar().append("Other command", "research.layout::left")
        header.cb_open_palette()
        combined = header.palette
        if combined is None:
            self.fail("The command catalogue did not open")
        combined.search.set_text("Other command")
        combined.cb_activate_selected(combined.search)
        self.assertIsNone(combined.results.get_selected_row())
        manager.get_views.return_value = [[(SimpleNamespace(id="replacement"), None)]]
        combined.search.set_text("Family focus")
        combined.cb_activate_selected(combined.search)
        manager.goto_page.assert_not_called()
        self.window.lookup_action("WorkspaceViews").activate(None)
        self.assertIsNotNone(header.palette)
        header.cb_tree_changed()
        self.assertIsNone(header.palette)
        self.assertEqual(self.calls, [])

    def test_shortcut_typed_targets_and_read_only_reference(self) -> None:
        """Distinct targets retain their own keys without invoking a command."""
        self.app.set_accels_for_action("win.Enabled::target", ["<Primary>e"])
        self.app.set_accels_for_action("win.Enabled::another", ["<Primary>r"])
        menu = self.app.get_menubar()
        item = Gio.MenuItem.new("Another target", None)
        item.set_action_and_target_value("win.Enabled", GLib.Variant("s", "another"))
        menu.append_item(item)
        self.app.set_accels_for_action("win.Disabled", ["F8"])
        bindings = shortcut_commands(self.window)
        by_label = {command.label: command for command in bindings}
        self.assertNotEqual(
            command_accelerators(self.app, by_label["Run command"]),
            command_accelerators(self.app, by_label["Another target"]),
        )
        dialog = KeyboardShortcuts(self.window)
        try:
            dialog.search.set_text("unavailable")
            dialog.cb_search()
            self.assertEqual(len(dialog.filtered), 1)
            self.assertEqual(dialog.filtered[0][0], "Unavailable command")
            dialog.search.set_text("no such shortcut")
            dialog.cb_search()
            self.assertTrue(dialog.empty.get_visible())
            self.assertEqual(self.calls, [])
        finally:
            dialog.destroy()

    def test_shortcut_refresh_retains_unlisted_addons_and_hides_targets(self) -> None:
        """No-menu add-on keys stay discoverable without exposing target values."""
        self.app.set_accels_for_action("win.Enabled::private-target", ["F9"])
        dialog = KeyboardShortcuts(self.window)
        try:
            text = " ".join(" ".join(row) for row in dialog.store)
            self.assertIn("Enabled", text)
            self.assertIn("F9", text)
            self.assertNotIn("private-target", text)
            self.window.remove_action("Enabled")
            dialog.cb_refresh()
            self.assertEqual(dialog.store[0][3], "Unavailable in this view")
            self.app.set_accels_for_action("win.Enabled::private-target", [])
            dialog.cb_refresh()
            self.assertEqual(len(dialog.store), 0)
            self.assertTrue(dialog.empty.get_visible())
            self.assertEqual(self.calls, [])
        finally:
            dialog.destroy()

    def test_shortcut_reference_tracks_remaps_and_announces_results(self) -> None:
        """Live remaps refresh search counts without losing valid selection."""
        self.app.set_accels_for_action("win.Enabled", ["F9"])
        dialog = KeyboardShortcuts(self.window)
        handler = dialog._keys_changed_handler
        try:
            self.window.show_all()
            self.window.present()
            dialog.present()
            for _ in range(10):
                GLib.MainContext.default().iteration(False)
            dialog.search.set_text("F9")
            dialog.cb_search()
            self.assertIn("1 matching shortcut", dialog.status.get_text())
            self.assertIn("1 registered shortcut", dialog.status.get_text())
            dialog.tree.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))
            selected_before = dialog.tree.get_selection().get_selected()[1]
            self.assertIsNotNone(selected_before)
            self.assertEqual(dialog.sorted[selected_before][2], "F9")

            dialog.cb_refresh()
            selected_after = dialog.tree.get_selection().get_selected()[1]
            self.assertIsNotNone(selected_after)
            self.assertEqual(dialog.sorted[selected_after][2], "F9")

            self.app.set_accels_for_action("win.Enabled", ["F10"])
            self.window.emit("keys-changed")
            self.assertEqual(len(dialog.store), 1)
            self.assertEqual(len(dialog.filtered), 0)
            self.assertTrue(dialog.empty.get_visible())
            self.assertIn("0 matching shortcuts", dialog.status.get_text())
            self.assertIn("1 registered shortcut", dialog.status.get_text())
            for _ in range(10):
                GLib.MainContext.default().iteration(False)
            self.assertTrue(dialog.search.has_focus())
            self.assertEqual(self.calls, [])
        finally:
            dialog.destroy()
        self.assertFalse(self.window.handler_is_connected(handler))

    def test_shortcut_application_commands_and_palette_labels(self) -> None:
        """Application bindings and command-palette key search use native labels."""
        action = Gio.SimpleAction.new("Preferences", None)
        self.app.add_action(action)
        self.app.get_menubar().append("Preferences", "app.Preferences")
        self.app.set_accels_for_action("app.Preferences", ["<Primary>p", "F10"])
        self.palette = CommandPalette(self.window)
        self.palette.search.set_text("F10")
        self.palette.cb_search_changed(self.palette.search)
        row = self.palette.results.get_selected_row()
        self.assertEqual(self.palette.commands[row].action, "app.Preferences")
        self.assertIn("F10", self.palette.shortcuts[row])
        self.assertEqual(self.calls, [])

    def test_shortcut_header_reflects_remapping(self) -> None:
        """A remapped search key replaces the header hint without stealing keys."""
        header = WorkspaceHeader(self.window)
        self.assertTrue(header.search_shortcut.get_visible())
        self.app.set_accels_for_action("win.WorkspaceSearch", ["<Primary>j"])
        header.cb_shortcuts_changed()
        self.assertIn("J", header.search_shortcut.get_text())
        self.app.set_accels_for_action("win.WorkspaceSearch", [])
        header.cb_shortcuts_changed()
        self.assertFalse(header.search_shortcut.get_visible())

    def test_settings_search_keeps_pages_and_never_reads_entry_values(self) -> None:
        """Finding a labelled option preserves native pages and excludes secrets."""
        notebook = Gtk.Notebook()
        self.window.add(notebook)
        page = Gtk.Box()
        label = Gtk.Label(label="Provider account")
        secret = Gtk.Entry()
        secret.set_visibility(False)
        secret.set_text("private-secret-value")
        page.pack_start(label, False, False, 0)
        page.pack_start(secret, False, False, 0)
        notebook.append_page(page, Gtk.Label(label="Integrations"))
        search = SectionSearch(notebook)
        search.search.set_text("private-secret-value")
        search.cb_search()
        self.assertEqual(len(search.results.get_children()), 1)
        self.assertEqual(
            search.results.get_children()[0].get_child().get_text(),
            "No matching options",
        )
        label.set_text("Provider permissions")
        search.search.set_text("permissions")
        search.cb_search()
        button = search.results.get_children()[0].get_child()
        self.assertIsInstance(button, Gtk.Button)
        button.clicked()
        self.assertEqual(notebook.get_n_pages(), 1)
        self.assertEqual(secret.get_text(), "private-secret-value")
        search.destroy()

    def test_settings_search_supports_down_and_enter(self) -> None:
        """Keyboard users can focus or open the first matching setting safely."""
        grid = Gtk.Grid()
        label = Gtk.Label(label="Provider permissions")
        control = Gtk.CheckButton(label="Allow fictional provider")
        grid.attach(label, 0, 0, 1, 1)
        grid.attach(control, 1, 0, 1, 1)
        notebook, search = self.settings_page(grid)
        search.search.set_text("permissions")
        search.cb_search()

        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_Down
        self.assertTrue(search.cb_search_key(search.search, event))
        self.assertTrue(search.result_buttons[0].has_focus())
        event.keyval = Gdk.KEY_Up
        self.assertFalse(search.cb_search_key(search.search, event))

        search.search.grab_focus()
        search.cb_activate_search(search.search)
        self.settle_settings()
        self.assertIs(search.search.get_parent(), search)
        self.assertIs(notebook.get_current_page(), 0)
        self.assertFalse(control.get_active())
        search.search.set_text("unmatched setting")
        search.cb_search()
        self.assertEqual(search.result_buttons, [])
        search.cb_activate_search(search.search)
        self.assertFalse(control.get_active())
        search.destroy()

    def test_settings_search_keeps_duplicate_labels_with_section_context(self) -> None:
        """Repeated labels remain distinct and focus their exact controls."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        controls = {}
        for section in ("Appearance", "Accessibility"):
            expander = Gtk.Expander(label=section)
            grid = Gtk.Grid()
            label = Gtk.Label(label="Font")
            control = Gtk.Entry()
            control.set_text(f"unchanged {section}")
            grid.attach(label, 0, 0, 1, 1)
            grid.attach(control, 1, 0, 1, 1)
            expander.add(grid)
            page.pack_start(expander, False, False, 0)
            controls[section] = (expander, control)
        nested_notebook = Gtk.Notebook()
        nested_page = Gtk.Grid()
        nested_control = Gtk.Entry()
        nested_page.attach(Gtk.Label(label="Font"), 0, 0, 1, 1)
        nested_page.attach(nested_control, 1, 0, 1, 1)
        nested_notebook.append_page(nested_page, Gtk.Label(label="Typography"))
        page.pack_start(nested_notebook, False, False, 0)
        notebook, search = self.settings_page(page)
        search.search.set_text("font")
        search.cb_search()

        labels = [button.get_label() for button in search.result_buttons]
        self.assertEqual(len(labels), 3)
        self.assertTrue(any("Appearance" in label for label in labels))
        self.assertTrue(any("Accessibility" in label for label in labels))
        self.assertTrue(any("Typography" in label for label in labels))
        self.assertTrue(all("› Font" in label for label in labels))

        target_button = next(
            button
            for button in search.result_buttons
            if "Accessibility" in button.get_label()
        )
        target_button.clicked()
        self.settle_settings()
        expander, control = controls["Accessibility"]
        self.assertTrue(expander.get_expanded())
        self.assertTrue(control.has_focus())
        self.assertEqual(control.get_text(), "unchanged Accessibility")
        self.assertEqual(controls["Appearance"][1].get_text(), "unchanged Appearance")
        search.destroy()

    def test_settings_search_deduplicates_labels_for_the_same_control(self) -> None:
        """Repeated static labels targeting one widget produce one result."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        control = Gtk.Entry()
        control.set_text("private-value-remains-unsearched")
        for _index in range(2):
            label = Gtk.Label(label="Font")
            label.set_mnemonic_widget(control)
            page.pack_start(label, False, False, 0)
        page.pack_start(control, False, False, 0)
        _notebook, search = self.settings_page(page)
        search.search.set_text("font")
        search.cb_search()

        self.assertEqual(len(search.result_buttons), 1)
        self.assertIn("Font", search.result_buttons[0].get_label())
        self.assertEqual(control.get_text(), "private-value-remains-unsearched")
        search.destroy()

    def test_settings_search_refreshes_rebuilt_result_before_navigation(self) -> None:
        """Stale result activation refreshes without changing or guessing a setting."""
        grid = Gtk.Grid()
        old_label = Gtk.Label(label="Narrative option")
        old_control = Gtk.Entry(text="old private value")
        grid.attach(old_label, 0, 0, 1, 1)
        grid.attach(old_control, 1, 0, 1, 1)
        _notebook, search = self.settings_page(grid)
        search.search.set_text("narrative option")
        search.cb_search()
        stale_button = search.result_buttons[0]

        grid.remove(old_label)
        grid.remove(old_control)
        replacement_label = Gtk.Label(label="Narrative option")
        replacement_control = Gtk.Entry(text="replacement private value")
        grid.attach(replacement_label, 0, 0, 1, 1)
        grid.attach(replacement_control, 1, 0, 1, 1)
        self.window.show_all()

        stale_button.clicked()

        self.assertEqual(search.search.get_text(), "narrative option")
        self.assertEqual(len(search.result_buttons), 1)
        self.assertTrue(search.guidance.get_visible())
        self.assertEqual(
            search.guidance.get_text(), "Options changed; choose a refreshed result."
        )
        self.assertEqual(old_control.get_text(), "old private value")
        self.assertEqual(replacement_control.get_text(), "replacement private value")
        search.result_buttons[0].clicked()
        self.settle_settings()
        self.assertTrue(replacement_control.has_focus())
        self.assertEqual(replacement_control.get_text(), "replacement private value")
        search.destroy()

    def test_settings_search_stale_result_with_no_replacement_shows_no_match(
        self,
    ) -> None:
        """A removed label refreshes to the ordinary no-match result state."""
        grid = Gtk.Grid()
        label = Gtk.Label(label="Narrative option")
        control = Gtk.Entry(text="unchanged private value")
        grid.attach(label, 0, 0, 1, 1)
        grid.attach(control, 1, 0, 1, 1)
        _notebook, search = self.settings_page(grid)
        search.search.set_text("narrative option")
        search.cb_search()
        stale_button = search.result_buttons[0]
        grid.remove(label)
        grid.remove(control)

        stale_button.clicked()

        self.assertEqual(search.search.get_text(), "narrative option")
        self.assertEqual(search.result_buttons, [])
        self.assertEqual(
            search.results.get_children()[0].get_child().get_text(),
            "No matching options",
        )
        self.assertTrue(search.guidance.get_visible())
        self.assertEqual(control.get_text(), "unchanged private value")
        search.destroy()

    def test_settings_search_detached_target_during_deferred_reveal_is_not_focused(
        self,
    ) -> None:
        """A replaced control is never focused by an already queued reveal."""
        grid = Gtk.Grid()
        label = Gtk.Label(label="Narrative option")
        detached = Gtk.Entry(text="unchanged")
        grid.attach(label, 0, 0, 1, 1)
        grid.attach(detached, 1, 0, 1, 1)
        _notebook, search = self.settings_page(grid)
        search.search.set_text("narrative option")
        search.cb_search()
        search.result_buttons[0].clicked()
        self.assertTrue(search.reveal_tick)
        grid.remove(label)
        grid.remove(detached)
        replacement_label = Gtk.Label(label="Narrative option")
        replacement = Gtk.Entry(text="replacement")
        grid.attach(replacement_label, 0, 0, 1, 1)
        grid.attach(replacement, 1, 0, 1, 1)
        self.window.show_all()

        self.settle_settings()

        self.assertFalse(detached.has_focus())
        self.assertFalse(replacement.has_focus())
        self.assertEqual(replacement.get_text(), "replacement")
        search.destroy()

    def test_action_owner_resolution(self) -> None:
        """Resolve application actions and reject unknown action namespaces."""
        action = Gio.SimpleAction.new("Preferences", None)
        self.app.add_action(action)
        self.assertEqual(resolve_action(self.window, "app.Preferences"), action)
        self.assertIsNone(resolve_action(self.window, "unknown.Preferences"))
        self.assertIsNone(resolve_action(self.window, "MissingPrefix"))

    def settings_page(self, page: Gtk.Widget) -> tuple[Gtk.Notebook, SectionSearch]:
        """Mount real settings controls in a bounded fictional window."""
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(host)
        notebook = Gtk.Notebook()
        notebook.append_page(page, Gtk.Label(label="Test options"))
        search = SectionSearch(notebook)
        host.pack_start(search, False, False, 0)
        host.pack_start(notebook, True, True, 0)
        self.window.set_default_size(460, 320)
        self.window.show_all()
        self.settle_settings()
        return notebook, search

    def settle_settings(self) -> None:
        """Allow queued GTK layout, focus and navigation to settle."""
        self.window.present()
        loop = GLib.MainLoop()
        completed = False

        def pending(widget: Gtk.Widget) -> bool:
            """Observe only queued settings navigation in this test window."""
            if isinstance(widget, SectionSearch) and widget.reveal_tick:
                return True
            return isinstance(widget, Gtk.Container) and any(
                pending(child) for child in widget.get_children()
            )

        def cb_settled() -> bool:
            """Finish once the requested native layout work has run."""
            nonlocal completed
            if pending(self.window):
                return True
            completed = True
            loop.quit()
            return False

        poll = GLib.timeout_add(60, cb_settled)
        deadline = GLib.timeout_add(3000, lambda: (loop.quit(), False)[1])
        loop.run()
        GLib.source_remove(deadline if completed else poll)
        self.assertTrue(completed, "Native settings navigation did not settle")

    def test_settings_result_focuses_grid_input_without_changing_values(self) -> None:
        """Unassociated native/add-on labels resolve only their adjacent cell."""
        grid = Gtk.Grid()
        label = Gtk.Label(label="Provider account")
        entry = Gtk.Entry(text="unchanged")
        heading = Gtk.Label(label="Section heading")
        grid.attach(heading, 0, 0, 2, 1)
        grid.attach(label, 0, 1, 1, 1)
        grid.attach(entry, 1, 1, 1, 1)
        _notebook, search = self.settings_page(grid)
        changed = Mock()
        entry.connect("changed", changed)
        self.assertIs(search.label_target(label), entry)
        self.assertIs(search.label_target(heading), heading)
        search.cb_select(Gtk.Button(), grid, search.label_target(label))
        self.settle_settings()
        self.assertIs(self.window.get_focus(), entry)
        self.assertEqual(entry.get_text(), "unchanged")
        changed.assert_not_called()
        entry.set_sensitive(False)
        search.cb_select(Gtk.Button(), grid, entry)
        self.settle_settings()
        self.assertFalse(entry.get_sensitive())
        changed.assert_not_called()

    def test_settings_explicit_target_and_button_focus_do_not_activate(self) -> None:
        """Mnemonic ownership wins; revealing a checkbutton never toggles it."""
        grid = Gtk.Grid()
        label = Gtk.Label(label="Explicit option")
        adjacent = Gtk.Entry()
        actual = Gtk.Entry()
        label.set_mnemonic_widget(actual)
        grid.attach(label, 0, 0, 1, 1)
        grid.attach(adjacent, 1, 0, 1, 1)
        grid.attach(actual, 1, 1, 1, 1)
        check = Gtk.CheckButton()
        nested = Gtk.Box()
        check_label = Gtk.Label(label="Existing add-on choice")
        nested.add(check_label)
        check.add(nested)
        grid.attach(check, 0, 2, 2, 1)
        _notebook, search = self.settings_page(grid)
        self.assertIs(search.label_target(label), actual)
        self.assertIs(search.label_target(check_label), check)
        activated = Mock()
        check.connect("toggled", activated)
        check.connect("clicked", activated)
        self.assertTrue(actual.get_mapped(), "The native test input is not mapped")
        search.cb_select(Gtk.Button(), grid, actual)
        self.settle_settings()
        self.assertEqual(search.reveal_tick, 0)
        self.assertIs(self.window.get_focus(), actual)
        search.cb_select(Gtk.Button(), grid, check)
        self.settle_settings()
        self.assertIs(self.window.get_focus(), check)
        self.assertFalse(check.get_active())
        activated.assert_not_called()

    def test_settings_result_reveals_nested_expanders_and_scrollers(self) -> None:
        """An off-screen match is visible inside every containing viewport."""
        page = Gtk.ScrolledWindow()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.add(outer)
        spacer = Gtk.Box()
        spacer.set_size_request(1, 600)
        outer.pack_start(spacer, False, False, 0)
        first = Gtk.Expander(label="Advanced")
        outer.pack_start(first, False, False, 0)
        inner_scroll = Gtk.ScrolledWindow()
        inner_scroll.set_size_request(250, 150)
        first.add(inner_scroll)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        inner_scroll.add(inner)
        second_spacer = Gtk.Box()
        second_spacer.set_size_request(1, 400)
        inner.pack_start(second_spacer, False, False, 0)
        second = Gtk.Expander(label="Detailed options")
        inner.pack_start(second, False, False, 0)
        entry = Gtk.Entry(text="kept")
        second.add(entry)
        _notebook, search = self.settings_page(page)
        search.cb_select(Gtk.Button(), page, entry)
        self.settle_settings()
        self.assertTrue(first.get_expanded())
        self.assertTrue(second.get_expanded())
        self.assertIs(self.window.get_focus(), entry)
        self.assertEqual(entry.get_text(), "kept")
        for scroll in (inner_scroll, page):
            viewport = scroll.get_child()
            coordinates = entry.translate_coordinates(viewport, 0, 0)
            self.assertIsNotNone(coordinates)
            self.assertGreater(scroll.get_vadjustment().get_value(), 0)
            self.assertGreaterEqual(coordinates[1], 0)
            self.assertLessEqual(
                coordinates[1] + entry.get_allocated_height(),
                viewport.get_allocated_height(),
            )

    def test_settings_removed_page_and_destroy_cancel_queued_navigation(self) -> None:
        """An old search result cannot select another page or retain callbacks."""
        page = Gtk.Box()
        entry = Gtk.Entry()
        page.add(entry)
        notebook, search = self.settings_page(page)
        search.cb_select(Gtk.Button(), page, entry)
        self.assertTrue(search.reveal_tick)
        notebook.remove_page(0)
        self.settle_settings()
        self.assertEqual(search.reveal_tick, 0)
        notebook.append_page(page, Gtk.Label(label="Returned"))
        search.cb_select(Gtk.Button(), page, entry)
        self.assertTrue(search.reveal_tick)
        search.destroy()
        self.assertEqual(search.reveal_tick, 0)

    def test_settings_nested_notebook_and_new_query_keep_current_destination(
        self,
    ) -> None:
        """Nested settings pages open, while a later query cancels queued focus."""
        nested = Gtk.Notebook()
        nested.append_page(Gtk.Box(), Gtk.Label(label="First"))
        entry = Gtk.Entry(text="unchanged")
        nested.append_page(entry, Gtk.Label(label="Second"))
        _notebook, search = self.settings_page(nested)
        self.assertEqual(nested.get_current_page(), 0)
        search.cb_select(Gtk.Button(), nested, entry)
        self.settle_settings()
        self.assertEqual(nested.get_current_page(), 1)
        self.assertIs(self.window.get_focus(), entry)
        search.cb_select(Gtk.Button(), nested, entry)
        search.search.grab_focus()
        search.search.set_text("new query")
        search.cb_search()
        self.assertEqual(search.reveal_tick, 0)
        self.settle_settings()
        self.assertIs(self.window.get_focus(), search.search)
        self.assertEqual(entry.get_text(), "unchanged")

    def test_settings_text_size_displays_and_saves_percentages(self) -> None:
        """Opening preserves the scale; choosing a row saves its value, not index."""
        preferences = object.__new__(GrampsPreferences)
        setattr(preferences, "_ConfigureDialog__config", config)
        preferences._preference_reset = None
        key = "interface.workspace-text-scale"
        for scale in (100, 125, 150, 175, 200, 133, 1):
            with self.subTest(scale=scale):
                config.set(key, scale)
                _title, grid = preferences.add_appearance_panel(preferences)
                control = grid.get_child_at(2, 4)
                self.assertIsInstance(control, Gtk.ComboBox)
                model = control.get_model()
                self.assertEqual(
                    model[control.get_active_iter()][0], scale if scale != 1 else 100
                )
                self.assertEqual(config.get(key), scale)
                for index, row in enumerate(model):
                    control.set_active(-1)
                    control.set_active(index)
                    self.assertEqual(config.get(key), row[0])
                control.set_active(-1)
                self.assertEqual(config.get(key), 200)
                grid.destroy()

    def test_settings_name_format_preview_uses_existing_example_name(self) -> None:
        """The inline preview callback uses the same sample as the name editor."""
        preferences = object.__new__(GrampsPreferences)
        preferences.examplename = Person().get_primary_name()
        preferences.examplename.set_first_name("Fictional")
        preferences._format_model = Gtk.ListStore(int, str, str, str)
        node = preferences._format_model.append([0, "Test", "Given", ""])
        path = preferences._format_model.get_path(node)
        preferences._format_draft = {
            "new": False,
            "row": Gtk.TreeRowReference.new(preferences._format_model, path),
            "original": (0, "Test", "Given", ""),
            "text": "Given",
        }
        preferences._format_editor_open = True
        preferences._format_status = Gtk.Label()
        preferences.cb_name_format_preview(Gtk.Entry(text="Given"))
        self.assertEqual(preferences._format_model[node][3], "Fictional")
        self.assertIn("Enter saves", preferences._format_status.get_text())

    def test_settings_colour_change_preserves_borrowed_list_for_notifications(
        self,
    ) -> None:
        """Config observers can distinguish the new colour from its old value."""
        preferences = object.__new__(GrampsPreferences)
        original = ["#112233", "#445566"]
        settings = Mock()
        settings.get.side_effect = {"colors.example": original, "colors.scheme": 0}.get
        setattr(preferences, "_ConfigureDialog__config", settings)
        rgba = Gdk.RGBA()
        rgba.parse("#778899")
        button = Gtk.ColorButton.new_with_rgba(rgba)
        self.addCleanup(button.destroy)
        caption = Gtk.Label()
        preferences.update_color(button, None, "colors.example", caption)
        self.assertEqual(original, ["#112233", "#445566"])
        settings.set.assert_called_once_with("colors.example", ["#778899", "#445566"])
        self.assertEqual(caption.get_text(), "#778899")

    def test_settings_colour_reset_preview_is_scoped_and_rejects_stale_values(
        self,
    ) -> None:
        """Cancel, changed settings and closing preferences cannot reset colours."""
        preferences = object.__new__(GrampsPreferences)
        preferences.window = self.window
        self.window.show()
        preferences.colors = {"colors.example": Gtk.ColorButton()}
        self.addCleanup(preferences.colors["colors.example"].destroy)
        preferences.color_labels = {"colors.example": "Custom <colour>"}
        settings = Mock()
        defaults = {"colors.example": ["#112233", "#445566"]}
        settings.get_default.side_effect = defaults.get
        original: dict[str, Any] = {
            "colors.scheme": 0,
            "colors.example": ["#778899", "#aabbcc"],
        }
        data = deepcopy(original)
        settings.get.side_effect = data.get

        def cb_response(dialog: Gtk.Dialog) -> int:
            """Read the displayed preview before returning the simulated decision."""
            self.assertEqual(data, original)
            self.assertTrue(dialog.get_destroy_with_parent())
            settings.set.assert_not_called()
            return Gtk.ResponseType.CANCEL

        with (
            patch("gramps.gui.configure.config", settings),
            patch.object(preferences, "restore_colors") as restore,
            patch.object(Gtk.Dialog, "run", cb_response),
        ):
            preferences.cb_preview_color_reset(Gtk.Button())
            restore.assert_not_called()
            self.assertEqual(data, original)
        for changed in ("scheme", "value", "default", "owner_closed", "accepted"):
            with self.subTest(changed=changed):
                data.clear()
                data.update(deepcopy(original))
                defaults["colors.example"] = ["#112233", "#445566"]

                def cb_accept(dialog: Gtk.Dialog) -> int:
                    """Simulate an independent change while the preview is open."""
                    if changed == "scheme":
                        data["colors.scheme"] = 1
                    elif changed == "value":
                        data["colors.example"][0] = "#abcdef"
                    elif changed == "default":
                        defaults["colors.example"][0] = "#abcdef"
                    elif changed == "owner_closed":
                        self.window.hide()
                    return Gtk.ResponseType.ACCEPT

                with (
                    patch("gramps.gui.configure.config", settings),
                    patch.object(preferences, "restore_colors") as restore,
                    patch("gramps.gui.configure.ErrorDialog") as error,
                    patch.object(Gtk.Dialog, "run", cb_accept),
                ):
                    preferences.cb_preview_color_reset(Gtk.Button())
                    if changed == "accepted":
                        restore.assert_called_once_with()
                    else:
                        restore.assert_not_called()
                    if changed in ("scheme", "value", "default"):
                        error.assert_called_once()
                self.window.show()
        self.assertEqual(defaults["colors.example"], ["#112233", "#445566"])

    def test_settings_colour_reset_with_no_changes_keeps_native_values(self) -> None:
        """Already-default colours need no reset or setting mutation."""
        preferences = object.__new__(GrampsPreferences)
        preferences.window = self.window
        preferences.colors = {"colors.example": Gtk.ColorButton()}
        self.addCleanup(preferences.colors["colors.example"].destroy)
        settings = Mock()
        settings.get.side_effect = {
            "colors.scheme": 0,
            "colors.example": ["#112233"],
        }.get
        settings.get_default.return_value = ["#112233"]
        with (
            patch("gramps.gui.configure.config", settings),
            patch("gramps.gui.configure.OkDialog") as information,
            patch.object(preferences, "restore_colors") as restore,
        ):
            preferences.cb_preview_color_reset(Gtk.Button())
            information.assert_called_once()
            restore.assert_not_called()
            settings.set.assert_not_called()

    def _symbol_reset_preferences(self) -> GrampsPreferences:
        """Create a preferences panel facade with fictional symbol settings."""
        preferences = object.__new__(GrampsPreferences)
        preferences.window = self.window
        preferences.symbol_list = [(key, key, 0, 0) for key in SYMBOL_RESET_VALUES]
        substitution = patch.object(preferences, "set_substitution_symbol")
        self.substitution = substitution.start()
        self.addCleanup(substitution.stop)
        defaults = patch.object(preferences, "show_default_symbols")
        self.defaults = defaults.start()
        self.addCleanup(defaults.stop)
        return preferences

    def _dialog_label_text(self, widget: Gtk.Widget) -> list[str]:
        """Collect plain text from the preview dialog's GTK label tree."""
        values = [widget.get_text()] if isinstance(widget, Gtk.Label) else []
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                values.extend(self._dialog_label_text(child))
        return values

    def test_symbol_reset_preview_shows_literal_values_and_targets(self) -> None:
        """The review shows Unicode, empty text and punctuation without markup."""
        preferences = self._symbol_reset_preferences()
        self.window.show()
        values = dict(SYMBOL_RESET_VALUES)
        values.update(
            {
                "utf8.birth-symbol": "<birth & sign>",
                "utf8.baptism-symbol": "",
                "utf8.dead-symbol": "⚰️",
            }
        )
        settings = Mock()
        settings.get.side_effect = values.get
        observed: list[str] = []

        def cb_preview(dialog: Gtk.Dialog) -> int:
            """Capture literal labels without changing any configuration."""
            observed.extend(self._dialog_label_text(dialog.get_content_area()))
            return Gtk.ResponseType.CANCEL

        with (
            patch("gramps.gui.configure.config", settings),
            patch("gramps.gui.configure.Gtk.Dialog.run", cb_preview),
        ):
            preferences.reset_substitution_symbol()

        self.assertIn("<birth & sign>", observed)
        self.assertIn("*", observed)
        self.assertIn("(empty string)", observed)
        self.assertIn("~", observed)
        self.assertIn("⚰️", observed)
        self.assertIn("+", observed)
        self.substitution.assert_not_called()
        self.defaults.assert_not_called()

    def test_symbol_reset_cancel_close_and_changed_settings_do_not_apply(self) -> None:
        """Cancel, parent closure and stale reviews leave substitutions intact."""
        preferences = self._symbol_reset_preferences()
        self.window.show()
        original = {key: "custom" for key in SYMBOL_RESET_VALUES}
        values = dict(original)
        settings = Mock()
        settings.get.side_effect = values.get

        with (
            patch("gramps.gui.configure.config", settings),
            patch(
                "gramps.gui.configure.Gtk.Dialog.run",
                return_value=Gtk.ResponseType.CANCEL,
            ),
        ):
            preferences.reset_substitution_symbol()
        self.substitution.assert_not_called()
        self.defaults.assert_not_called()
        self.assertEqual(values, original)

        def cb_close(dialog: Gtk.Dialog) -> int:
            """Simulate closing preferences while the review is open."""
            self.window.hide()
            return Gtk.ResponseType.ACCEPT

        with (
            patch("gramps.gui.configure.config", settings),
            patch("gramps.gui.configure.Gtk.Dialog.run", cb_close),
        ):
            preferences.reset_substitution_symbol()
        self.substitution.assert_not_called()
        self.window.show()

        values.update(original)

        def cb_changed(dialog: Gtk.Dialog) -> int:
            """Simulate another preference edit during the preview."""
            values["utf8.birth-symbol"] = "changed elsewhere"
            return Gtk.ResponseType.ACCEPT

        with (
            patch("gramps.gui.configure.config", settings),
            patch("gramps.gui.configure.ErrorDialog") as error,
            patch("gramps.gui.configure.Gtk.Dialog.run", cb_changed),
        ):
            preferences.reset_substitution_symbol()
        error.assert_called_once()
        self.substitution.assert_not_called()
        self.defaults.assert_not_called()

    def test_symbol_reset_accepts_only_changed_reviewed_values(self) -> None:
        """Acceptance applies changed entries and preserves the historical death value."""
        preferences = self._symbol_reset_preferences()
        self.window.show()
        values = {key: value for key, value in SYMBOL_RESET_VALUES.items()}
        values["utf8.birth-symbol"] = "custom birth"
        values["utf8.dead-symbol"] = "custom death"
        settings = Mock()
        settings.get.side_effect = values.get
        with (
            patch("gramps.gui.configure.config", settings),
            patch(
                "gramps.gui.configure.Gtk.Dialog.run",
                return_value=Gtk.ResponseType.ACCEPT,
            ),
        ):
            preferences.reset_substitution_symbol()

        self.substitution.assert_has_calls(
            [
                call("utf8.birth-symbol", "*"),
                call("utf8.dead-symbol", "+"),
            ]
        )
        self.assertEqual(self.substitution.call_count, 2)
        self.defaults.assert_called_once_with()

        values["utf8.birth-symbol"] = "*"
        values["utf8.dead-symbol"] = "+"
        with (
            patch("gramps.gui.configure.config", settings),
            patch("gramps.gui.configure.OkDialog") as information,
            patch("gramps.gui.configure.Gtk.Dialog.run") as run,
        ):
            preferences.reset_substitution_symbol()
        information.assert_called_once()
        run.assert_not_called()

    def test_dark_links_preserve_authored_colours(self) -> None:
        """Recolour generated links while leaving manually coloured text intact."""
        from gramps.gui.widgets.grampletpane import GridGramplet, LinkTag
        from gramps.gui.utils import get_link_color

        header = WorkspaceHeader(self.window)
        self.window.add(header)
        config.set("interface.workspace-palette", 2)
        view = Gtk.TextView()
        buffer = view.get_buffer()
        link = LinkTag(buffer)
        authored = buffer.create_tag("authored", foreground="red")
        original = authored.get_property("foreground-rgba")
        gramplet = cast(GridGramplet, SimpleNamespace(buffer=buffer))
        GridGramplet.cb_link_style_updated(gramplet, view)
        self.assertEqual(get_link_color(view.get_style_context()), "#8fd3df")
        self.assertEqual(authored.get_property("foreground-rgba"), original)
        colour = link.get_property("foreground-rgba")
        self.assertAlmostEqual(colour.red, 143 / 255, places=4)

    def test_sections_preserve_dynamic_pages_and_classic_layout(self) -> None:
        """Keep original labels and selection through insertion and live toggles."""
        notebook = Gtk.Notebook()
        notebook.set_tab_pos(Gtk.PositionType.BOTTOM)
        self.window.add(notebook)
        original = Gtk.Entry()
        label = Gtk.Label(label="_Notes", use_underline=True)
        notebook.append_page(original, label)
        SectionNotebook(notebook)
        self.window.show_all()
        self.assertEqual(notebook.get_tab_pos(), Gtk.PositionType.LEFT)
        extra = Gtk.Entry()
        notebook.insert_page(extra, Gtk.Label(label="Extension"), 0)
        notebook.set_current_page(1)
        label.set_label("_Notes (2)")
        config.set("interface.modern-workspace", False)
        self.assertEqual(notebook.get_tab_pos(), Gtk.PositionType.BOTTOM)
        self.assertFalse(notebook.get_scrollable())
        self.assertIs(notebook.get_nth_page(notebook.get_current_page()), original)
        self.assertIs(notebook.get_tab_label(original), label)
        self.assertEqual(label.get_label(), "_Notes (2)")
        notebook.remove_page(0)
        config.set("interface.modern-workspace", True)
        self.assertIs(notebook.get_nth_page(0), original)
        notebook.set_direction(Gtk.TextDirection.RTL)
        self.assertEqual(notebook.get_tab_pos(), Gtk.PositionType.RIGHT)

    def test_section_menu_rechecks_dynamic_pages(self) -> None:
        """Never switch to another tab after an add-on removes the selected one."""
        notebook = Gtk.Notebook()
        self.window.add(notebook)
        original = Gtk.Entry()
        temporary = Gtk.Entry()
        notebook.append_page(original, Gtk.Label(label="Name"))
        notebook.append_page(temporary, Gtk.Label(label="Other names"))
        presentation = SectionNotebook(notebook)
        self.window.show_all()
        menu = Gtk.Menu()
        self.addCleanup(menu.destroy)
        presentation.cb_menu(menu)
        self.assertEqual([item.get_label() for item in menu], ["Name", "Other names"])
        item = menu.get_children()[1]
        item.activate()
        self.assertEqual(notebook.get_current_page(), 1)
        notebook.remove_page(1)
        replacement = Gtk.Entry()
        replacement.show()
        notebook.append_page(replacement, Gtk.Label(label="New section"))
        item.activate()
        self.assertEqual(notebook.get_current_page(), 0)
        config.set("interface.modern-workspace", False)
        self.assertFalse(notebook.get_action_widget(Gtk.PackType.END).get_visible())

    def test_hidden_tabs_remain_hidden(self) -> None:
        """Never expose notebook pages owned by a rule-selector control."""
        notebook = Gtk.Notebook()
        self.window.add(notebook)
        notebook.set_show_tabs(False)
        SectionNotebook(notebook)
        config.set("interface.modern-workspace", False)
        config.set("interface.modern-workspace", True)
        self.assertFalse(notebook.get_show_tabs())

    def test_action_label_preserves_controls_and_compact_mode(self) -> None:
        """Caption changes keep the original icon, signal and sensitivity."""
        button = Gtk.Button()
        icon = Gtk.Image.new_from_icon_name("list-add", Gtk.IconSize.BUTTON)
        button.add(icon)
        button.set_tooltip_text("Select an existing citation")
        calls: list[Gtk.Button] = []
        button.connect("clicked", calls.append)
        self.window.add(button)
        config.set("interface.compact-workspace", False)
        caption = ActionLabel(button, "Select")
        self.window.show_all()
        self.assertTrue(caption.label.get_visible())
        self.assertIs(icon.get_parent(), button.get_child())
        self.assertEqual(button.get_accessible().get_name(), button.get_tooltip_text())
        button.clicked()
        self.assertEqual(calls, [button])
        button.set_sensitive(False)
        config.set("interface.compact-workspace", True)
        self.window.show_all()
        self.assertFalse(caption.label.get_visible())
        self.assertFalse(button.get_sensitive())
        config.set("interface.compact-workspace", False)
        config.set("interface.modern-workspace", False)
        self.window.show_all()
        self.assertFalse(caption.label.get_visible())

    def test_section_observer_is_disconnected_on_close(self) -> None:
        """Closed editors leave no configuration observer holding their widgets."""
        from unittest.mock import patch

        notebook = Gtk.Notebook()
        presentation = SectionNotebook(notebook)
        with patch.object(config, "disconnect", wraps=config.disconnect) as disconnect:
            notebook.destroy()
            disconnect.assert_called_once_with(presentation.callback)

    def test_existing_rule_selects_through_filtered_model(self) -> None:
        """Reopening a rule selects its row without mixing child/filter iters."""
        from gramps.gui.editors.filtereditor import EditRule

        store = Gtk.TreeStore(str, bool)
        parent = store.append(None, ["Category", True])
        child = store.append(parent, ["Existing rule", True])
        hidden = store.append(parent, ["Hidden rule", False])
        filtered = store.filter_new()
        filtered.set_visible_column(1)
        tree = Gtk.TreeView(model=filtered)
        self.window.add(tree)
        selection = tree.get_selection()
        editor = cast(
            EditRule,
            SimpleNamespace(
                store=store, ruletree_filter=filtered, rname=tree, selection=selection
            ),
        )
        for _attempt in range(2):
            EditRule.select_iter(editor, (parent, child))
            model, selected = selection.get_selected()
            self.assertIsNotNone(selected)
            self.assertEqual(model.get_value(selected, 0), "Existing rule")
            self.assertTrue(tree.row_expanded(Gtk.TreePath.new_from_indices([0])))
        selection.unselect_all()
        EditRule.select_iter(editor, (parent, hidden))
        self.assertIsNone(selection.get_selected()[1])


# -------------------------------------------------------------------------
# WorkspaceNavigationTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class WorkspaceNavigationTest(unittest.TestCase):
    """Protect native navigation, saved references and tree isolation."""

    def setUp(self) -> None:
        """Provide a minimal native catalogue with an unknown add-on category."""
        self.person = Person()
        self.person.handle = "person"
        self.person.gramps_id = "I0001"
        self.person.get_primary_name().set_first_name("Fictional record")
        self.manager = Mock()
        self.manager.dbstate.is_open.return_value = True
        self.manager.dbstate.db.method.return_value.return_value = self.person
        self.manager.uistate.get_active.return_value = self.person.handle
        self.manager.active_page = SimpleNamespace(
            pdata=SimpleNamespace(id="person-workspace", name="Person workspace"),
            navigation_type=lambda: "Person",
            nav_group=0,
        )
        self.views = [
            [
                (
                    SimpleNamespace(
                        id="person-workspace",
                        name="Person workspace",
                        category=("People", "People"),
                    ),
                    None,
                )
            ],
            [
                (
                    SimpleNamespace(
                        id="addon-view",
                        name="Add-on",
                        category=("Unknown addon", "Unknown addon"),
                    ),
                    None,
                )
            ],
        ]
        self.manager.get_views.return_value = self.views
        self.strip = WorkspaceTasks(self.manager)

    def tearDown(self) -> None:
        """Disconnect observers and release the native strip."""
        self.strip.destroy()

    def test_deleted_task_cannot_restore_missing_record(self) -> None:
        """A removed record becomes unavailable instead of activating a stale handle."""
        self.strip.update_view()
        self.assertEqual(len(self.strip.tasks), 1)
        task = self.strip.tasks[0]
        self.manager.dbstate.db.method.return_value.side_effect = HandleError("deleted")
        self.strip.cb_open(None, task)
        self.assertIsNone(task.handle)
        self.manager.uistate.set_active.assert_called_once_with(None, "Person", 0)
        self.strip.update_view()
        assert self.strip.current is not None
        self.assertIsNone(self.strip.current.handle)

    def test_addon_drafts_follow_pinned_tasks_without_view_overrides(self) -> None:
        """Task switching uses the registry beside untouched native view hooks."""
        page = DraftObject(**vars(self.manager.active_page))
        self.manager.active_page = page
        page.task_drafts = TaskDraftRegistry(page)
        page.capture_task_state = lambda: {"section": 1}
        page.restore_task_state = Mock()
        page.restore_task_position = Mock()
        owner = DraftOwner()
        page.task_drafts.register(owner, "fictional.control", 1)
        self.strip.update_view()
        original = self.strip.current
        self.strip.cb_pin(None)
        other = self.strip.current
        assert original is not None and other is not None
        owner.data["fields"][0] = "second draft"
        self.strip.cb_open(None, original)
        self.assertEqual(owner.data["fields"][0], "draft")
        self.assertTrue(self.strip.restore_source)
        owner.data["fields"][0] = "Edited before native geometry settles"
        self.strip.cb_open(None, other)
        self.assertEqual(owner.data["fields"][0], "second draft")
        self.assertEqual(
            original.addon_drafts[0].payload["fields"][0],
            "Edited before native geometry settles",
        )
        closed = original.addon_drafts[0]
        self.strip.cb_close_task(None, original)
        self.assertEqual(closed.payload, {})
        self.assertEqual(owner.data["fields"][0], "second draft")
        owner.on_save.assert_not_called()
        owner.execute.assert_not_called()

    def test_addon_drafts_cannot_reopen_closed_tree_or_task(self) -> None:
        """Old task objects cannot resurrect state after database object reuse."""
        page = DraftObject(**vars(self.manager.active_page))
        self.manager.active_page = page
        page.task_drafts = TaskDraftRegistry(page)
        owner = DraftOwner()
        page.task_drafts.register(owner, "fictional.control", 1)
        self.strip.update_view()
        self.strip.capture_current()
        task = self.strip.current
        assert task is not None
        snapshot = task.addon_drafts[0]
        self.strip.cb_database_changed()
        self.assertEqual(snapshot.payload, {})
        self.strip.cb_open(None, task)
        self.assertIsNone(self.strip.current)
        self.assertEqual(owner.restore_calls, 0)

    def test_native_addon_control_drafts_restore_without_autosave(self) -> None:
        """Opt-in controls round-trip through pinned tabs with native signals blocked."""
        page = DraftObject(**vars(self.manager.active_page))
        self.manager.active_page = page
        page.task_drafts = TaskDraftRegistry(page)
        owner = DraftOwner()
        entry, toggle = Gtk.Entry(), Gtk.CheckButton()
        autosave = Mock()
        entry_signal = entry.connect("changed", autosave)
        toggle_signal = toggle.connect("toggled", autosave)

        def capture(context: Any) -> dict[str, Any]:
            """Read only the add-on's explicitly supported non-secret controls."""
            return {"query": entry.get_text(), "checked": toggle.get_active()}

        def restore(payload: dict[str, Any], context: Any) -> None:
            """An opt-in add-on suppresses its own change handlers while restoring."""
            entry.handler_block(entry_signal)
            toggle.handler_block(toggle_signal)
            try:
                entry.set_text(payload["query"])
                toggle.set_active(payload["checked"])
            finally:
                entry.handler_unblock(entry_signal)
                toggle.handler_unblock(toggle_signal)

        cast(Any, owner).capture_task_draft = capture
        cast(Any, owner).restore_task_draft = restore
        page.task_drafts.register(owner, "fictional.controls", 1)
        entry.set_text("First draft")
        toggle.set_active(True)
        self.strip.update_view()
        task = self.strip.current
        assert task is not None
        self.strip.cb_pin(None)
        entry.set_text("Second draft")
        toggle.set_active(False)
        autosave.reset_mock()
        self.strip.cb_open(None, task)
        self.assertEqual(entry.get_text(), "First draft")
        self.assertTrue(toggle.get_active())
        autosave.assert_not_called()
        entry.set_text("Deliberate edit")
        autosave.assert_called_once()
        entry.destroy()
        toggle.destroy()

    def test_addon_callback_cannot_restore_a_task_after_tree_close(self) -> None:
        """A reentrant participant cannot publish outgoing state to a new tree."""
        page = DraftObject(**vars(self.manager.active_page))
        self.manager.active_page = page
        page.task_drafts = TaskDraftRegistry(page)
        owner = DraftOwner()
        page.task_drafts.register(owner, "fictional.control", 1)
        self.strip.update_view()
        task = self.strip.current
        assert task is not None

        def capture(context: Any) -> dict[str, bool]:
            """Model a trusted add-on callback which closes the tree."""
            self.strip.cb_tree_changed()
            return {"stale": True}

        cast(Any, owner).capture_task_draft = capture
        self.strip.cb_open(None, task)
        self.assertIsNone(self.strip.current)
        self.assertEqual(task.addon_drafts, [])
        self.assertEqual(owner.restore_calls, 0)

    def test_pinned_reference_and_tree_lifetime(self) -> None:
        """Pinning retains the previous record; tree change clears all references."""
        self.strip.update_view()
        self.strip.cb_pin(None)
        self.assertEqual(len(self.strip.tasks), 2)
        self.assertTrue(self.strip.tasks[0].pinned)
        self.strip.cb_tree_changed()
        self.assertEqual(self.strip.tasks, [])
        self.assertIsNone(self.strip.current)
        self.assertFalse(self.strip.pin.get_sensitive())

    def test_opted_in_gramplet_docked_detached_and_replaced_instances(self) -> None:
        """Native Gramplet containers bind drafts to the exact live plugin object."""
        page = DraftObject(**vars(self.manager.active_page))
        self.manager.active_page = page
        page.task_drafts = TaskDraftRegistry(page)
        page.register_task_state = page.task_drafts.register
        pane = Gtk.Notebook()
        pane.pageview, pane.detached_gramplets = page, []
        gui = TabGramplet(pane, self.manager.dbstate, self.manager.uistate, "Draft")
        owner = DraftOwner()
        gui.pui = owner
        pane.append_page(gui, Gtk.Label(label="Draft"))
        gui.register_task_state(owner, "fictional.gramplet", 1)
        self.strip.update_view()
        self.strip.capture_current()
        task = self.strip.current
        assert task is not None
        self.assertEqual(len(task.addon_drafts), 1)
        pane.detached_gramplets.append(gui)
        pane.remove_page(0)
        self.assertTrue(
            gui.task_draft_is_current(owner, page, self.strip.draft_context(task))
        )
        pane.append_page(gui, Gtk.Label(label="Draft"))
        pane.detached_gramplets.clear()
        self.assertTrue(
            gui.task_draft_is_current(owner, page, self.strip.draft_context(task))
        )
        old = task.addon_drafts[0]
        gui.pui = DraftOwner()
        page.task_drafts.restore(
            [old], self.strip.draft_context(task), self.manager.dbstate.db, lambda: True
        )
        self.assertEqual(old.payload, {})
        self.assertEqual(owner.restore_calls, 0)
        gui.destroy()
        pane.destroy()

    def test_dashboard_membership_and_tool_origin_lifetimes(self) -> None:
        """Dashboard frames and opt-in tool windows retain their real owners."""
        page = DraftObject(**vars(self.manager.active_page))
        self.manager.active_page = page
        page.task_drafts = TaskDraftRegistry(page)
        page.register_task_state = page.task_drafts.register
        self.strip.update_view()
        task = self.strip.current
        assert task is not None
        context = self.strip.draft_context(task)
        column, frame = Gtk.Box(), Gtk.Box()
        column.add(frame)
        owner = DraftOwner()
        pane = DraftObject(
            pageview=page, detached_gramplets=[], columns=[column], frame_map={}
        )
        gui = GuiGramplet(pane, self.manager.dbstate, self.manager.uistate, "Draft")
        gui.pui = owner
        cast(Any, gui).mainframe = frame
        pane.frame_map[str(frame)] = gui
        self.assertTrue(gui.task_draft_is_current(owner, page, context))
        column.remove(frame)
        self.assertFalse(gui.task_draft_is_current(owner, page, context))
        pane.detached_gramplets.append(gui)
        self.assertTrue(gui.task_draft_is_current(owner, page, context))
        pane.pageview = DraftObject()
        self.assertFalse(gui.task_draft_is_current(owner, page, context))
        column.destroy()
        frame.destroy()

        tool = cast(Any, object.__new__(ToolManagedWindowBase))
        tool.uistate, tool.opened, tool.window = (
            self.manager.uistate,
            True,
            Gtk.Window(),
        )
        self.manager.uistate.viewmanager = self.manager
        self.manager.workspace_tasks = self.strip
        tool.capture_task_draft = owner.capture_task_draft
        tool.restore_task_draft = owner.restore_task_draft
        tool.register_task_state("fictional.tool", 1)
        self.strip.cb_pin(None)
        self.assertEqual(len(task.addon_drafts), 1)
        assert self.strip.current is not None
        self.assertEqual(self.strip.current.addon_drafts, [])
        self.strip.cb_open(None, task)
        self.assertEqual(owner.restore_calls, 1)
        snapshot = task.addon_drafts[0]
        tool.window.destroy()
        self.assertEqual(snapshot.payload, {})
        owner.on_save.assert_not_called()
        owner.execute.assert_not_called()

    def test_task_controls_round_trip_without_replacing_the_native_page(self) -> None:
        """Pinned records retain distinct controls while sharing one native view."""
        page = self.manager.active_page
        live = {"section": 1, "scroll": (0, 40)}
        page.capture_task_state = lambda: dict(live)
        page.restore_task_state = lambda state: live.update(state)
        page.restore_task_position = Mock()
        self.strip.update_view()
        original = self.strip.current
        self.strip.cb_pin(None)
        other = self.strip.current
        assert original is not None and other is not None
        self.assertIsNot(original.state, other.state)
        live.update(section=5, scroll=(0, 120))
        self.strip.cb_open(None, original)
        self.assertEqual(live["section"], 1)
        self.assertEqual(other.state["section"], 5)
        self.strip.cancel_restore()
        self.strip.cb_restore_position(
            original, page, self.manager.dbstate.db, original.handle
        )
        page.restore_task_position.assert_called_once_with(original.state)
        self.strip.update_view()
        self.assertIs(self.strip.current, original)
        self.strip.cb_open(None, other)
        self.assertEqual(live["section"], 5)
        self.assertIs(self.manager.active_page, page)

    def test_task_strip_rebuild_restores_focused_task_control(self) -> None:
        """Rebuilt tabs retain focus by task identity without activating a tab."""
        window = Gtk.Window()
        window.add(self.strip)
        first = WorkspaceTask("person-workspace", "First", "Person", "person")
        second = WorkspaceTask("addon-view", "Second", None, None)
        self.strip.tasks = [first, second]
        self.strip.current = second
        self.strip.render()
        window.show_all()
        close = next(item[2] for item in self.strip.task_controls if item[0] is second)
        close.grab_focus()
        while Gtk.events_pending():
            Gtk.main_iteration()

        self.strip.render()
        while Gtk.events_pending():
            Gtk.main_iteration()
        replacement = next(
            item[2] for item in self.strip.task_controls if item[0] is second
        )
        self.assertIs(window.get_focus(), replacement)
        self.assertIs(self.strip.current, second)

        self.strip.cb_close_task(replacement, second)
        while Gtk.events_pending():
            Gtk.main_iteration()
        first_tab = next(
            item[1] for item in self.strip.task_controls if item[0] is first
        )
        self.assertIs(self.strip.current, first)
        self.assertIs(window.get_focus(), first_tab)
        window.destroy()

    def test_task_strip_keeps_outside_focus_and_returns_focus_when_empty(self) -> None:
        """Background rebuilds preserve editors; closing the last task returns focus."""
        window = Gtk.Window()
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outside = Gtk.Entry()
        page = Gtk.Box()
        page_entry = Gtk.Entry()
        page.pack_start(page_entry, False, False, 0)
        host.pack_start(outside, False, False, 0)
        host.pack_start(self.strip, False, False, 0)
        host.pack_start(page, True, True, 0)
        window.add(host)
        self.manager.active_page = page
        task = WorkspaceTask("person-workspace", "First", "Person", "person")
        self.strip.tasks = [task]
        self.strip.current = task
        self.strip.render()
        window.show_all()
        outside.grab_focus()
        self.strip.render()
        self.assertIs(window.get_focus(), outside)

        close = next(item[2] for item in self.strip.task_controls if item[0] is task)
        close.grab_focus()
        self.strip.cb_close_task(close, task)
        while Gtk.events_pending():
            Gtk.main_iteration()
        self.assertEqual(self.strip.tasks, [])
        self.assertIs(window.get_focus(), page_entry)
        window.destroy()

    def test_pending_position_cannot_cross_tasks_or_tree_lifetimes(self) -> None:
        """Rapid switching and tree closure reject stale geometry callbacks."""
        page = self.manager.active_page
        page.capture_task_state = lambda: {"section": 1}
        page.restore_task_state = Mock()
        page.restore_task_position = Mock()
        self.strip.update_view()
        original = self.strip.current
        self.strip.cb_pin(None)
        other = self.strip.current
        assert original is not None and other is not None
        self.strip.cb_open(None, original)
        self.assertTrue(self.strip.restore_source)
        self.strip.cb_open(None, other)
        self.strip.cancel_restore()
        self.strip.cb_restore_position(
            original, page, self.manager.dbstate.db, original.handle
        )
        page.restore_task_position.assert_not_called()
        self.strip.cb_open(None, original)
        database = self.manager.dbstate.db
        self.strip.cb_tree_changed()
        self.assertEqual(self.strip.restore_source, 0)
        self.strip.cb_restore_position(original, page, database, original.handle)
        page.restore_task_position.assert_not_called()

    def test_native_navigation_cancels_pending_selection_in_the_same_task(self) -> None:
        """Moving to another record cannot later select the restored task's old record."""
        page = self.manager.active_page
        page.capture_task_state = lambda: {"section": 1}
        page.restore_task_state = Mock()
        page.restore_task_position = Mock()
        self.strip.update_view()
        task = self.strip.current
        assert task is not None
        old_handle = task.handle
        self.strip.cb_open(None, task)
        self.assertTrue(self.strip.restore_source)
        self.manager.uistate.get_active.return_value = "another-person"
        self.strip.cb_active_changed("another-person")
        self.assertIs(self.strip.current, task)
        self.assertEqual(self.strip.restore_source, 0)
        self.strip.cb_restore_position(task, page, self.manager.dbstate.db, old_handle)
        page.restore_task_position.assert_not_called()

    def test_review_panel_retains_decisions_across_tabs_and_closes_with_tree(
        self,
    ) -> None:
        """Review state survives navigation but cannot leak into another tree."""
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        native = Gtk.Box()
        self.manager.workspace_host = host
        self.manager.workspace_split = native
        host.pack_start(native, True, True, 0)
        self.strip.update_view()
        original = self.strip.current
        assert original is not None
        panel = Gtk.Box()
        choice = Gtk.CheckButton(label="Use incoming value")
        panel.add(choice)
        closed = []
        panel.connect("destroy", lambda widget: closed.append(True))
        try:
            self.strip.open_panel("Review incoming changes", panel)
            review = self.strip.current
            assert review is not None
            choice.set_active(True)
            self.assertFalse(native.get_visible())
            self.strip.cb_open(None, original)
            self.assertTrue(native.get_visible())
            self.assertFalse(panel.get_visible())
            self.strip.cb_open(None, review)
            self.assertTrue(panel.get_visible())
            self.assertTrue(choice.get_active())
            self.strip.cb_tree_changed()
            self.assertEqual(closed, [True])
            self.assertFalse(self.strip.tasks)
            self.assertTrue(native.get_visible())
        finally:
            host.destroy()

    def test_closing_review_restores_native_task(self) -> None:
        """Closing a review restores its previous native view without closing Gramps."""
        host = Gtk.Box()
        self.manager.workspace_host = host
        self.strip.update_view()
        original = self.strip.current
        panel = Gtk.Box()
        try:
            self.strip.open_panel("Review", panel)
            assert self.strip.current is not None
            self.strip.cb_close_task(None, self.strip.current)
            self.assertIs(self.strip.current, original)
            self.assertEqual(self.strip.tasks, [original])
        finally:
            host.destroy()

    def test_all_addon_categories_and_live_dispatch(self) -> None:
        """Unknown add-on categories remain reachable through canonical view dispatch."""
        groups = grouped_categories(self.views)
        self.assertTrue(any(ids == [0, 1] for _title, _icon, ids in groups))
        state = Mock(viewmanager=self.manager)
        sidebar = ResearchSidebar(self.manager.dbstate, state, [], {})
        sidebar.window.get_action_group("research").activate_action(
            "select", GLib.Variant("(ii)", (1, 0))
        )
        self.manager.goto_page.assert_called_once_with(1, 0)
        sidebar.window.destroy()

    def test_directory_distinguishes_addons_and_rejects_replaced_views(self) -> None:
        """Filter the installed catalogue, not records, and reject a reused index."""
        state = DbState()
        sidebar = ResearchSidebar(state, Mock(viewmanager=self.manager), [], {})
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.add(sidebar.window)
        finder = sidebar.directory
        finder.search.set_text("Unknown ADD-on")
        self.assertEqual(len(finder.available), 1)
        result = finder.available[0]
        self.assertEqual(result.get_accessible().get_name(), "Add-on")
        self.assertEqual(result.get_accessible().get_description(), "Unknown addon")
        finder.search.emit("activate")
        self.assertIs(window.get_focus(), result)
        self.manager.goto_page.assert_not_called()
        result.clicked()
        self.manager.goto_page.assert_called_once_with(1, 0)
        self.views[1][0] = self.views[0][0]
        result.clicked()
        self.manager.goto_page.assert_called_once_with(1, 0)
        finder.search.set_text("Fictional record")
        self.assertFalse(finder.available)
        self.assertEqual(finder.status.get_accessible().get_role(), Atk.Role.STATUSBAR)
        self.assertIn("No matches", finder.status.get_text())
        state.emit("no-database", ())
        self.assertEqual(finder.search.get_text(), "")
        self.assertEqual(finder.stack.get_visible_child_name(), "shortcuts")

    def test_directory_routes_chart_names_and_guards_reentrant_navigation(self) -> None:
        """Use the registered branch and refuse to change another tree or view."""
        metadata = SimpleNamespace(
            id="familyworkspaceview",
            name="Family focus",
            category=("Ancestry", "Ancestry"),
        )
        self.views.append([(metadata, None)])
        sidebar = ResearchSidebar(DbState(), Mock(viewmanager=self.manager), [], {})
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.add(sidebar.window)
        finder = sidebar.directory
        for query in ("Family tree", "family focus", "ancestry"):
            finder.search.set_text(query)
            self.assertEqual(finder.available[0].get_action_name(), "research.select")
            finder.available[0].clicked()
            self.manager.goto_page.assert_called_with(2, 0)
        choice = Gtk.ComboBoxText()
        self.addCleanup(choice.destroy)
        page = SimpleNamespace(pdata=metadata, layout_choice=choice)
        self.manager.goto_page.return_value = page
        self.manager.active_page = page
        for query, mode in (
            ("horizontal right", "horizontal"),
            ("horizontal left", "left"),
            ("vertical above", "vertical"),
            ("vertical below", "down"),
            ("ancestor fan", "fan"),
            ("relationship list", "list"),
        ):
            choice.append(mode, query)
            finder.search.set_text(query)
            self.assertEqual(len(finder.available), 1)
            finder.available[0].clicked()
            self.assertEqual(choice.get_active_id(), mode)
        finder.search.set_text("horizontal right")
        self.manager.active_page = object()
        finder.available[0].clicked()
        self.assertEqual(choice.get_active_id(), "list")

        def change_tree(category: int, index: int) -> Any:
            """Simulate a reentrant tree switch during page creation."""
            self.manager.dbstate.db = object()
            return page

        self.manager.active_page = page
        self.manager.goto_page.side_effect = change_tree
        finder.available[0].clicked()
        self.assertEqual(choice.get_active_id(), "list")
        self.manager.goto_page.reset_mock()
        sidebar.window.get_action_group("research").activate_action(
            "layout", GLib.Variant("s", "unknown")
        )
        self.manager.goto_page.assert_not_called()

    def test_directory_respects_action_authority_and_returns_to_shortcuts(self) -> None:
        """A keyboard search cannot bypass an unavailable action or submit it."""
        sidebar = ResearchSidebar(DbState(), Mock(viewmanager=self.manager), [], {})
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        group = Gio.SimpleActionGroup()
        backup = Gio.SimpleAction.new("Backup", None)
        invoked = Mock()
        backup.connect("activate", invoked)
        backup.set_enabled(False)
        group.add_action(backup)
        window.insert_action_group("win", group)
        window.add(sidebar.window)
        finder = sidebar.directory
        finder.browse.set_active(True)
        self.assertEqual(len(finder.available), len(finder.commands))
        finder.search.set_text("tree files back")
        self.assertEqual(len(finder.available), 1)
        result = finder.available[0]
        self.assertFalse(result.is_sensitive())
        backup.set_enabled(True)
        self.assertTrue(result.is_sensitive())
        finder.search.grab_focus()
        self.assertTrue(finder.cb_key(finder, Mock(keyval=Gdk.KEY_Down)))
        self.assertIs(window.get_focus(), result)
        self.assertTrue(finder.cb_key(finder, Mock(keyval=Gdk.KEY_Up)))
        self.assertIs(window.get_focus(), finder.search)
        finder.search.emit("activate")
        self.assertIs(window.get_focus(), result)
        invoked.assert_not_called()
        result.clicked()
        invoked.assert_called_once()
        self.assertTrue(finder.cb_key(finder, Mock(keyval=Gdk.KEY_Escape)))
        self.assertIs(window.get_focus(), finder.search)
        self.assertFalse(finder.browse.get_active())
        self.assertEqual(finder.search.get_text(), "")
        sidebar.view_changed(0, 0)
        self.assertEqual(sidebar.location.get_text(), "Person workspace")
        self.assertEqual(
            sum(button.get_active() for button, _ids in sidebar.buttons), 1
        )
        self.manager.goto_page.assert_not_called()

    def test_research_destination_opens_modern_view_without_hiding_originals(
        self,
    ) -> None:
        """People enters the designed workspace while its menu keeps native lists."""
        modern = SimpleNamespace(
            id="personworkspaceview",
            name="Person workspace",
            category=("People", "People"),
        )
        self.views[0].append((modern, None))
        state = Mock(viewmanager=self.manager)
        sidebar = ResearchSidebar(self.manager.dbstate, state, [], {})
        try:
            button, ids = next(
                (button, ids)
                for button, ids in sidebar.buttons
                if sidebar.destinations.get(button) == modern.id
            )
            sidebar.cb_select_category(button, ids)
            self.manager.goto_page.assert_called_once_with(0, 1)
            self.assertEqual(len(sidebar.views[0]), 2)
        finally:
            sidebar.window.destroy()

    def test_sidebar_initialisation_preserves_saved_choice(self) -> None:
        """Adding a sidebar at the start cannot overwrite a user's saved choice."""
        config.register("interface.favorite-menu", "")
        saved = config.get("interface.favorite-menu")
        saved_modern = config.get("interface.modern-workspace")
        plugins = Mock()
        plugins.get_reg_sidebars.return_value = [
            SimpleNamespace(
                id="researchsidebar",
                menu_label="Research",
                sidebarclass="Sidebar",
                order=END,
            ),
            SimpleNamespace(
                id="categorysidebar",
                menu_label="Category",
                sidebarclass="Sidebar",
                order=START,
            ),
        ]

        def sidebar_factory(*args: Any) -> Any:
            """Return a native widget with the standard sidebar callbacks."""
            sidebar = Mock()
            sidebar.get_top.return_value = Gtk.Box()
            sidebar.get_top.return_value.show()
            return sidebar

        plugins.load_plugin.return_value = SimpleNamespace(Sidebar=sidebar_factory)
        try:
            for preference, expected in (
                ("Research", "Research"),
                ("Category", "Category"),
                ("", "Research"),
                ("researchsidebar", "Research"),
                ("removed-addon", "Research"),
            ):
                config.set("interface.modern-workspace", True)
                config.set("interface.favorite-menu", preference)
                manager = Mock()
                manager.get_views.return_value = []
                navigator = Navigator(manager)
                with patch(
                    "gramps.gui.navigator.GuiPluginManager.get_instance",
                    return_value=plugins,
                ):
                    navigator.load_plugins(Mock(), Mock())
                self.assertEqual(config.get("interface.favorite-menu"), preference)
                self.assertEqual(navigator.stack.get_visible_child_name(), expected)
                navigator.stack.set_visible_child_name(
                    "Category" if expected == "Research" else "Research"
                )
                self.assertEqual(
                    config.get("interface.favorite-menu"),
                    "categorysidebar" if expected == "Research" else "researchsidebar",
                )
                navigator.top.destroy()
        finally:
            config.set("interface.favorite-menu", saved)
            config.set("interface.modern-workspace", saved_modern)

    def test_category_changes_release_only_the_current_toolbar(self) -> None:
        """Keep menu updates linear and preserve literal add-on titles."""
        plugins = Mock()
        plugins.get_reg_sidebars.return_value = []
        metadata = SimpleNamespace(
            category=("People", "People"), name="A & B <notes>", stock_icon=None
        )
        self.manager.get_views.return_value = [[(metadata, None), (metadata, None)]]
        navigator = Navigator(self.manager)
        self.addCleanup(navigator.top.destroy)
        with patch(
            "gramps.gui.navigator.GuiPluginManager.get_instance", return_value=plugins
        ):
            navigator.load_plugins(Mock(), Mock())
        self.assertIn("A &amp; B &lt;notes&gt;", navigator.ui_category[0][0])
        ui = self.manager.uimanager
        ui.get_action_groups.return_value = []
        for index in range(100):
            navigator.view_changed(0, index % 2)
        navigator.view_changed(1, 0)
        navigator.view_changed(1, 0)
        self.assertEqual(ui.add_ui_from_string.call_count, 100)
        self.assertEqual(ui.remove_ui.call_count, 100)


# -------------------------------------------------------------------------
# ListViewContextMenuTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ListViewContextMenuTest(unittest.TestCase):
    """Keep keyboard context actions attached to the selected record row."""

    def setUp(self) -> None:
        """Create an isolated record-list controller with fictional rows."""
        self.view = Mock()
        self.view.dbstate.is_open.return_value = True
        self.view.get_active.return_value = True
        self.view.model = Mock()
        self.view.model.get_iter.return_value = object()
        self.view.model.get_handle_from_iter.return_value = "fictional-person"
        self.view.selection = Mock()
        self.view.list = Mock()
        self.row = Gtk.TreePath.new_from_indices([1])
        self.column = Mock()
        self.view.list.get_cursor.return_value = (self.row, self.column)
        self.view.selection.get_selected_rows.return_value = (
            self.view.model,
            [Gtk.TreePath.new_from_indices([0]), self.row],
        )
        self.view._show_context_menu.return_value = True

    def test_flat_and_grouped_cursor_row_preserves_multiple_selection(self) -> None:
        """The focused selected row anchors the menu without changing targets."""
        for flags in (Gtk.TreeModelFlags.LIST_ONLY, Gtk.TreeModelFlags(0)):
            with self.subTest(flags=flags):
                self.view.model.get_flags.return_value = flags
                self.view._show_context_menu.reset_mock()
                self.assertTrue(ListView.cb_popup_menu(self.view, self.view.list))
                self.view.selection.unselect_all.assert_not_called()
                self.view.selection.select_path.assert_not_called()
                self.view._show_context_menu.assert_called_once_with(
                    self.view.list, None, self.row
                )

    def test_group_heading_empty_selection_and_stale_cursor_do_not_open(self) -> None:
        """Invalid focus targets cannot fall back to another selected record."""
        self.view.model.get_handle_from_iter.return_value = None
        self.assertFalse(ListView.cb_popup_menu(self.view, self.view.list))
        self.view._show_context_menu.assert_not_called()

        self.view.model.get_handle_from_iter.return_value = "fictional-person"
        self.view.selection.get_selected_rows.return_value = (self.view.model, [])
        self.assertFalse(ListView.cb_popup_menu(self.view, self.view.list))
        self.view._show_context_menu.assert_not_called()

        self.view.list.get_cursor.return_value = (None, self.column)
        self.view.selection.get_selected_rows.return_value = (
            self.view.model,
            [self.row],
        )
        self.assertFalse(ListView.cb_popup_menu(self.view, self.view.list))
        self.view._show_context_menu.assert_not_called()

        self.view.selection.get_selected_rows.return_value = (
            self.view.model,
            [self.row],
        )
        self.view.model.get_iter.side_effect = ValueError("stale cursor")
        self.assertFalse(ListView.cb_popup_menu(self.view, self.view.list))
        self.view._show_context_menu.assert_not_called()

    def test_closed_tree_and_unselected_cursor_do_not_change_selection(self) -> None:
        """Popup access requires an open tree and a selected cursor record."""
        self.view.dbstate.is_open.return_value = False
        self.assertFalse(ListView.cb_popup_menu(self.view, self.view.list))
        self.view.dbstate.is_open.return_value = True
        self.view.selection.get_selected_rows.return_value = (
            self.view.model,
            [Gtk.TreePath.new_from_indices([0])],
        )
        self.assertFalse(ListView.cb_popup_menu(self.view, self.view.list))
        self.view.selection.unselect_all.assert_not_called()
        self.view.selection.select_path.assert_not_called()
        self.view._show_context_menu.assert_not_called()

    def test_read_only_tree_keeps_native_context_menu_route(self) -> None:
        """Read-only action sensitivity remains owned by the shared native menu."""
        self.view.dbstate.db.readonly = True
        self.assertTrue(ListView.cb_popup_menu(self.view, self.view.list))
        self.view._show_context_menu.assert_called_once_with(
            self.view.list, None, self.row
        )

    def test_dynamic_extensions_are_removed_before_each_rebuild(self) -> None:
        """Quick Report and Web Connect UI fragments never accumulate."""
        popup = Mock()
        menu_model = object()
        tree = Mock()
        tree.get_cursor.return_value = (self.row, self.column)
        tree.get_bin_window.return_value = "fictional-bin-window"
        tree.get_cell_area.return_value = "fictional-row-rectangle"
        manager = Mock()
        manager.get_widget.return_value = menu_model
        self.view.uimanager = manager
        self.view.QR_CATEGORY = "fictional-person-category"
        self.view.first_selected.return_value = "fictional-selected-handle"
        self.view.navigation_type.return_value = "Person"
        self.view.at_popup_menu = ["<ui id='old' />"]
        self.view.at_popup_action = "old-actions"
        groups = ["report-actions", "replacement-actions", "mouse-actions"]
        report_ui = "<ui id='QuickReport'><item /></ui>"
        web_ui = "<ui id='WebConnect'><item /></ui>"
        with (
            patch("gramps.gui.views.listview.ActionGroup", side_effect=groups) as group,
            patch(
                "gramps.gui.views.listview.create_quickreport_menu",
                side_effect=[
                    (report_ui, [("Report", None)]),
                    (report_ui, []),
                    (report_ui, []),
                ],
            ) as reports,
            patch(
                "gramps.gui.views.listview.create_web_connect_menu",
                side_effect=[
                    (web_ui, [("Connect", None)]),
                    (web_ui, []),
                    (web_ui, []),
                ],
            ) as web_connect,
            patch(
                "gramps.gui.views.listview.Gtk",
                SimpleNamespace(
                    Menu=SimpleNamespace(new_from_model=Mock(return_value=popup))
                ),
            ),
        ):
            self.assertTrue(
                ListView._show_context_menu(self.view, tree, None, self.row)
            )
            first_fragments = [
                "<placeholder id='QuickReport'>%s</placeholder>" % report_ui,
                web_ui,
            ]
            self.assertEqual(self.view.at_popup_menu, first_fragments)
            self.assertEqual(self.view.at_popup_action, groups[0])
            self.assertEqual(
                manager.add_ui_from_string.call_args.args[0], first_fragments
            )
            self.assertEqual(manager.remove_ui.call_args.args[0], ["<ui id='old' />"])
            self.assertEqual(
                manager.remove_action_group.call_args.args[0], "old-actions"
            )

            self.assertTrue(
                ListView._show_context_menu(self.view, tree, None, self.row)
            )
            self.assertEqual(manager.remove_ui.call_args.args[0], first_fragments)
            self.assertEqual(manager.remove_action_group.call_args.args[0], groups[0])
            self.assertEqual(manager.add_ui_from_string.call_count, 2)
            self.assertEqual(manager.add_ui_from_string.call_args.args[0], [])
            self.assertEqual(self.view.at_popup_menu, [])
            self.assertEqual(group.call_count, 2)
            self.assertEqual(reports.call_args.args[3], "fictional-selected-handle")
            self.assertEqual(web_connect.call_args.args[3], "fictional-selected-handle")
            self.assertEqual(popup.popup_at_rect.call_count, 2)
            self.assertEqual(
                popup.popup_at_rect.call_args.args[:2],
                ("fictional-bin-window", "fictional-row-rectangle"),
            )
            self.assertEqual(popup.popup_at_pointer.call_count, 0)
            self.assertEqual(popup.connect.call_count, 2)

            pointer_event = object()
            self.assertTrue(ListView._show_context_menu(self.view, tree, pointer_event))
            self.assertEqual(popup.popup_at_pointer.call_args.args, (pointer_event,))
            self.assertEqual(popup.popup_at_rect.call_count, 2)

    def test_mouse_path_and_focus_recovery_preserve_window_ownership(self) -> None:
        """Mouse remains pointer-anchored; focus returns only to an active list."""
        event = SimpleNamespace(type=Gdk.EventType.BUTTON_PRESS)
        with patch("gramps.gui.views.listview.is_right_click", return_value=True):
            self.assertTrue(ListView._button_press(self.view, self.view.list, event))
        self.view._show_context_menu.assert_called_once_with(self.view.list, event)

        window = Mock()
        self.view.list.get_toplevel.return_value = window
        self.view.list.get_mapped.return_value = True
        window.get_mapped.return_value = True
        window.is_active.return_value = True
        ListView.cb_context_menu_closed(self.view, Mock())
        self.view.list.grab_focus.assert_called_once_with()

        self.view.list.grab_focus.reset_mock()
        window.is_active.return_value = False
        ListView.cb_context_menu_closed(self.view, Mock())
        self.view.list.grab_focus.assert_not_called()


# -------------------------------------------------------------------------
# WorkspaceListStateTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class WorkspaceListStateTest(unittest.TestCase):
    """Keep saved list results, search drafts and record selections distinct."""

    def disable_timeout(self, box: InteractiveSearchBox) -> None:
        """Keep the fictional search active until its test finishes."""
        timeout = patch.object(box, "_renew_flush_timeout", return_value=None)
        timeout.start()
        self.addCleanup(timeout.stop)

    def _make_interactive_search(
        self,
        names: list[str],
        reverse: bool = False,
        compatible: bool | None = True,
        sort_keys: list[Any] | None = None,
        markup_columns: set[int] | None = None,
        cache_enabled: bool = False,
    ) -> tuple[Any, Any, Any]:
        """Build a fictional flat model with the native displayed-path mapping."""
        from gramps.gen.const import GRAMPS_LOCALE as glocale

        display_order = {"reverse": reverse}

        class NodeMap:
            """Map internal ascending indexes to the currently displayed rows."""

            _index2hndl = [
                (
                    (
                        sort_keys[index]
                        if sort_keys is not None
                        else glocale.sort_key(name.lower())
                    ),
                    f"person-{index}",
                )
                for index, name in enumerate(names)
            ]

            def real_path(self, index: int) -> int:
                """Return the displayed path for an internal sorted index."""
                return len(names) - index - 1 if display_order["reverse"] else index

            def real_index(self, path: int) -> int:
                """Return the internal sorted index for a displayed path."""
                return len(names) - path - 1 if display_order["reverse"] else path

        class Model:
            """Expose the flat TreeModel methods used by type-ahead search."""

            node_map = NodeMap()
            search_sort_compatible: Callable[[int], bool]

            def __init__(self) -> None:
                self.display_order = display_order
                self.signal_handlers: dict[int, tuple[str, Any]] = {}
                self.next_signal_id = 1
                self.value_reads = 0

            def connect(self, signal: str, callback: Any) -> int:
                """Provide mutation signals only when this fixture declares them."""
                if not cache_enabled:
                    raise RuntimeError("Fictional model has no mutation signals")
                handler_id = self.next_signal_id
                self.next_signal_id += 1
                self.signal_handlers[handler_id] = (signal, callback)
                return handler_id

            def disconnect(self, handler_id: int) -> None:
                """Release a connected fictional model signal."""
                self.signal_handlers.pop(handler_id, None)

            def emit_model_change(self, signal: str) -> None:
                """Notify cache listeners about a fictional row/sort mutation."""
                for connected_signal, callback in list(self.signal_handlers.values()):
                    if connected_signal == signal:
                        callback(self)

            def set_display_value(self, path: int, value: str) -> None:
                """Change the visible value at a displayed fictional path."""
                names[self.node_map.real_index(path)] = value

            def __getitem__(self, index: int) -> tuple[str, str]:
                """Resolve a displayed path to its internal sorted row."""
                internal_index = self.node_map.real_index(index)
                return names[internal_index], f"person-{internal_index}"

            def get_flags(self) -> Gtk.TreeModelFlags:
                """Identify this fixture as a flat list model."""
                return Gtk.TreeModelFlags.LIST_ONLY

            def get_iter_first(self) -> int | None:
                """Return a one-based iterator for a nonempty model."""
                return 1 if names else None

            def get_iter(self, path: Gtk.TreePath) -> int:
                """Resolve a displayed path."""
                return path.get_indices()[0] + 1

            def get_path(self, iter_: int) -> Gtk.TreePath:
                """Return the displayed path represented by the fixture iterator."""
                return Gtk.TreePath((iter_ - 1,))

            def get_value(self, iter_: int, column: int) -> str:
                """Count reads of displayed values."""
                self.value_reads += 1
                return self[iter_ - 1][column]

            def iter_next(self, iter_: int) -> int | bool:
                """Advance through displayed rows in order."""
                return iter_ + 1 if iter_ < len(names) else False

            def iter_parent(self, _iter: int) -> None:
                """Flat rows have no parent."""
                return None

            def iter_has_child(self, _iter: int) -> bool:
                """Flat rows have no children."""
                return False

        class Selection:
            """Record selected displayed paths for navigation assertions."""

            paths: list[Gtk.TreePath] = []

            def select_path(self, path: Gtk.TreePath) -> None:
                """Retain the selected displayed path."""
                self.paths.append(path.copy())

        class Tree:
            """Capture type-ahead model access and selected cursor paths."""

            def __init__(self) -> None:
                self.model = Model()
                self.selection = Selection()
                self.cursor_paths: list[Gtk.TreePath] = []
                self.search_column = 0

            def get_model(self) -> Model:
                """Return the current fictional model."""
                return self.model

            def get_selection(self) -> Selection:
                """Return the fictional record selection."""
                return self.selection

            def get_search_column(self) -> int:
                """Search the displayed name column."""
                return self.search_column

            def set_cursor(self, path: Gtk.TreePath) -> None:
                """Record the focused match path."""
                self.cursor_paths.append(path.copy())

            def expand_to_path(self, _path: Gtk.TreePath) -> None:
                """Accept the flat-model expansion request."""
                return None

            def scroll_to_cell(self, _path: Gtk.TreePath, *_args: Any) -> None:
                """Accept the native scroll request."""
                return None

        class Entry:
            """Supply mutable search text without opening a GTK popup."""

            text = ""

            def get_text(self) -> str:
                """Return the current fictional query."""
                return self.text

        tree = Tree()
        box = InteractiveSearchBox(tree, markup_columns or ())
        entry = Entry()
        box._search_entry = entry
        self.disable_timeout(box)

        def cb_compatible(_column: int) -> bool:
            """Declare whether this fixture's sort index matches its labels."""
            return bool(compatible)

        if compatible is not None:
            tree.model.search_sort_compatible = cb_compatible

        return box, entry, tree

    def _make_sort_controller(
        self,
        original: list[str],
        sorted_rows: list[str] | list[tuple[str, list[str]]],
        grouped: bool = False,
        columns: list[tuple[bool, int, int]] | None = None,
    ) -> tuple[Any, Any]:
        """Build a fictional list controller for direct column-click tests."""

        class Model:
            """Resolve only stable record handles in a fictional sorted model."""

            def __init__(self, handles: list[str]) -> None:
                self.handles = handles
                self.dont_change_active = False
                self.db: Any = object()
                self.paths = {
                    handle: ("group", index) if grouped else (index,)
                    for index, handle in enumerate(handles)
                }

            def destroy(self) -> None:
                """Retire this fictional model as native models do."""
                self.db = None

            def get_iter_from_handle(self, handle: str) -> str | None:
                """Return a row token only when the sorted model retains it."""
                return handle if handle in self.paths else None

            def get_path(self, handle: str) -> tuple[Any, ...] | None:
                """Return a new grouped or flat row path."""
                return self.paths.get(handle)

            def get_handle_from_iter(self, handle: str) -> str | None:
                """Expose record rows; group headings have no selectable token."""
                return handle if handle in self.paths else None

            def reverse_order(self) -> None:
                """Mimic model reversal without replacing the model object."""
                self.handles.reverse()
                self.paths = {
                    handle: ("group", index) if grouped else (index,)
                    for index, handle in enumerate(self.handles)
                }

            def displayed(self) -> int:
                """Report the fictional number of currently displayed rows."""
                return len(self.handles)

            def total(self) -> int:
                """Report the fictional total row count."""
                return len(self.handles)

        class Selection:
            """Keep handle selection attached to the current model."""

            def __init__(self, handles: list[str]) -> None:
                self.handles = handles[:]
                self.history_changes = 0

            def selected_foreach(self, callback: Any, data: Any) -> None:
                """Visit each selected record through the same handle callback."""
                for handle in self.handles:
                    callback(view.model, None, handle, data)

            def unselect_all(self) -> None:
                """Clear current handles and observe whether active history moves."""
                self.handles = []

            def select_path(self, path: tuple[Any, ...]) -> None:
                """Select a path only when it resolves to a current record."""
                model = view.model
                handle = next(
                    (
                        item
                        for item, item_path in model.paths.items()
                        if item_path == path
                    ),
                    None,
                )
                if handle is not None:
                    self.handles.append(handle)
                    if not model.dont_change_active:
                        self.history_changes += 1

        class Tree:
            """Capture model attachment and expansion requests."""

            def __init__(self) -> None:
                self.attached_models: list[Any] = []
                self.expanded_paths: list[tuple[Any, ...]] = []
                self.search_column = 0
                self.current_model: Any = None

            def set_model(self, model: Any) -> None:
                """Record each native model attachment."""
                self.attached_models.append(model)
                self.current_model = model

            def get_model(self) -> Any:
                """Return the model currently displayed by the tree."""
                return self.current_model

            def get_search_column(self) -> int:
                """Return the current type-ahead model column."""
                return self.search_column

            def expand_to_path(self, path: tuple[Any, ...]) -> None:
                """Record paths expanded before selecting grouped records."""
                self.expanded_paths.append(path)

            def set_search_column(self, column: int) -> None:
                """Accept the native search-column update."""
                self.search_column = column

        handles = (
            original
            if not grouped
            else [
                handle
                for _, group in cast(list[tuple[str, list[str]]], sorted_rows)
                for handle in group
            ]
        )
        column_settings = columns or [(True, 0, 100), (True, 1, 100)]
        visible_columns = [pair for pair in column_settings if pair[0]]
        model = Model(handles)
        selection = Selection(original)
        tree = Tree()
        tree.current_model = model
        model_searches: list[Any] = []
        view: Any = SimpleNamespace(
            model=model,
            selection=selection,
            list=tree,
            sort_col=0,
            sort_order=Gtk.SortType.ASCENDING,
            columns=[Mock() for _ in visible_columns],
            search_bar=SimpleNamespace(is_visible=lambda: False),
            generic_filter=None,
            applied_task_filter=None,
            dbstate=SimpleNamespace(db=object()),
            searchbox=SimpleNamespace(invalidate_search_cache=Mock()),
            uistate=SimpleNamespace(
                set_busy_cursor=Mock(),
                push_message=Mock(),
                viewmanager=Mock(),
                window=Mock(),
            ),
            column_order=lambda: column_settings,
            model_searches=model_searches,
        )
        view.blist = lambda store, path, iter_, data: ListView.blist(
            view, store, path, iter_, data
        )
        view.selected_handles = lambda: ListView.selected_handles(view)
        view.restore_selection = lambda selected: ListView.restore_selection(
            view, selected
        )
        view._show_sort_error = lambda error, parent: ListView._show_sort_error(
            error, parent
        )
        view._ListView__display_column_sort = lambda: getattr(
            ListView, "_ListView__display_column_sort"
        )(view)

        def make_model(*_args: Any, **kwargs: Any) -> Model:
            """Create the selected flat or grouped sort order."""
            model_searches.append(kwargs.get("search"))
            next_handles = (
                [
                    handle
                    for _, group in cast(list[tuple[str, list[str]]], sorted_rows)
                    for handle in group
                ]
                if grouped
                else cast(list[str], sorted_rows)
            )
            return Model(next_handles)

        view.make_model = make_model
        view.set_list_model = lambda model: ListView.set_list_model(view, model)
        view.exact_search = lambda: ()
        view.columns[0].get_sort_indicator.return_value = True
        view.columns[0].get_sort_order.return_value = Gtk.SortType.ASCENDING
        for column in view.columns:
            column.set_sort_indicator = Mock()
            column.set_sort_order = Mock()
        return view, tree

    def _make_layout_controller(
        self,
    ) -> tuple[Any, Any, Any, Gtk.ScrolledWindow, Gtk.Widget]:
        """Build a fictional list with hidden, reordered model columns."""

        class Config:
            """Keep only the list-column settings used by apply_layout()."""

            def __init__(self) -> None:
                self.values = {
                    "columns.rank": [4, 1, 5, 2],
                    "columns.visible": [1, 5, 2],
                    "columns.size": [100, 120, 140, 160],
                }

            def get(self, key: str) -> Any:
                """Return a stored fictional setting."""
                return self.values[key]

            def set(self, key: str, value: Any) -> None:
                """Store a copied setting as the native config manager does."""
                self.values[key] = value

            def save(self) -> None:
                """Accept the settings save after successful application."""
                return None

        bar = SearchBar(Mock(), Mock(), Mock())
        widget = bar.build()
        bar.setup_searches(
            [("Name", 1, False), ("Occupation", 5, False), ("ID", 2, True)]
        )
        bar.show()
        bar.search_list.set_active(0)
        bar.search_text.set_text("Ada")
        bar.apply_text = "Ada"
        view, tree = self._make_sort_controller(
            ["person-a"], ["person-a"], columns=[(True, 1, 100), (True, 5, 100)]
        )
        settings = Config()
        scroll = Gtk.ScrolledWindow()
        view.active = True
        view.search_bar = bar
        view.applied_task_filter = (False, (1, "Ada", False), False)
        view.generic_filter = None
        view.sort_col = 0
        view.sort_order = Gtk.SortType.ASCENDING
        view.task_scroll = scroll
        view.columns = [Mock(), Mock(), Mock()]
        view.column_order = lambda: [
            (identity in settings.values["columns.visible"], identity, width)
            for identity, width in zip(
                settings.values["columns.rank"], settings.values["columns.size"]
            )
        ]
        view._applying_layout = False
        view._config = settings
        view.dbstate.db = SimpleNamespace(
            __signals__=[],
            get_dbname=lambda: "fictional-tree",
            is_open=lambda: True,
            connect=lambda *_args: 1,
            disconnect=lambda *_args: None,
        )
        view.dbstate.is_open = lambda: True
        view.uistate.viewmanager.hpane = SimpleNamespace(get_sensitive=lambda: True)
        view.list.config_name = "spacing.fictional-list"
        if not config.is_set(view.list.config_name):
            config.register(view.list.config_name, [])
        view.list.restore_column_size = Mock()
        view.restore_task_position = Mock()
        view.layout_error = lambda _layout: ""
        view.setup_searches = Mock()
        view.capture_task_state = lambda: ListView.capture_task_state(view)
        view.restore_task_state = lambda state: ListView.restore_task_state(view, state)
        view.apply_layout = lambda layout: ListView.apply_layout(view, layout)

        def build_tree() -> None:
            """Install a staged layout model as the native build does."""
            prepared = getattr(view, "_prepared_layout_model", None)
            if prepared is not None:
                view.model = prepared
                view._prepared_layout_model = None
                view.set_list_model(view.model)
            getattr(ListView, "_ListView__display_column_sort")(view)

        view.build_tree = build_tree
        return view, bar, tree, scroll, widget

    def test_column_sort_preserves_selection_when_reversing_current_order(self) -> None:
        """Reversing the current sort retains every selected record handle."""
        view, tree = self._make_sort_controller(
            ["person-a", "person-b", "person-c"],
            ["person-a", "person-b", "person-c"],
        )
        ListView.column_clicked(view, Mock(), 0)
        self.assertEqual(
            set(view.selected_handles()), {"person-a", "person-b", "person-c"}
        )
        self.assertEqual(view.selection.history_changes, 0)
        self.assertEqual(tree.attached_models, [None, view.model])
        self.assertEqual(tree.search_column, 0)
        view.searchbox.invalidate_search_cache.assert_called()

    def test_column_sort_preserves_selection_across_new_order_and_missing_rows(
        self,
    ) -> None:
        """A new sort resolves surviving selections by handle, never old paths."""
        view, tree = self._make_sort_controller(
            ["person-a", "person-b", "person-c"], ["person-c", "person-a"]
        )
        ListView.column_clicked(view, Mock(), 1)
        self.assertEqual(set(view.selected_handles()), {"person-a", "person-c"})
        self.assertEqual(view.selection.history_changes, 0)
        self.assertEqual(tree.attached_models, [view.model])

    def test_failed_column_sort_restores_state_and_retries_on_next_click(self) -> None:
        """A failed replacement leaves the old sort intact for explicit retry."""
        view, tree = self._make_sort_controller(
            ["person-a", "person-b"], ["person-b", "person-a"]
        )
        applied = (False, (1, "Bennett", False), False)
        draft = (False, (2, "I0042", False), False)
        bar = SearchBar(Mock(), Mock(), Mock())
        widget = bar.build()
        bar.setup_searches([("Name", 1, False), ("ID", 2, True)])
        bar.show()
        bar.search_list.set_active(2)
        bar.search_text.set_text("I0042")
        view.applied_task_filter = applied
        view.search_bar = bar
        original_model = view.model
        original_handles = set(view.selected_handles())
        make_model = view.make_model
        attempts = []
        failure = ValueError("Fictional sort construction failure")

        def cb_make_model(*args: Any, **kwargs: Any) -> Any:
            """Fail once before creating a model, then permit an explicit retry."""
            attempts.append((args, kwargs))
            if len(attempts) == 1:
                raise failure
            return make_model(*args, **kwargs)

        view.make_model = cb_make_model
        try:
            with patch.object(ListView, "_show_sort_error") as show_error:
                ListView.column_clicked(view, Mock(), 1)

                self.assertIs(view.model, original_model)
                self.assertIs(tree.get_model(), original_model)
                self.assertEqual(view.sort_col, 0)
                self.assertEqual(view.sort_order, Gtk.SortType.ASCENDING)
                self.assertEqual(view.applied_task_filter, applied)
                self.assertEqual(bar.get_value(), draft)
                self.assertEqual(tree.search_column, 0)
                self.assertEqual(set(view.selected_handles()), original_handles)
                self.assertEqual(view.selection.history_changes, 0)
                self.assertEqual(
                    view.uistate.set_busy_cursor.call_args_list,
                    [call(True), call(False)],
                )
                show_error.assert_called_once_with(failure, view.uistate.window)

                # Since the failed sort did not become current, the next click
                # constructs the requested column sort instead of reversing it.
                ListView.column_clicked(view, Mock(), 1)

            self.assertEqual(bar.get_value(), draft)
        finally:
            widget.destroy()

        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0][0][2:4], (1, Gtk.SortType.ASCENDING))
        self.assertEqual(attempts[1][0][2:4], (1, Gtk.SortType.ASCENDING))
        self.assertEqual(attempts[0][1]["search"], applied)
        self.assertEqual(attempts[1][1]["search"], applied)
        self.assertIs(tree.get_model(), view.model)
        self.assertEqual(view.sort_col, 1)
        self.assertEqual(tree.search_column, 1)
        self.assertEqual(set(view.selected_handles()), original_handles)
        self.assertEqual(view.selection.history_changes, 0)
        self.assertEqual(
            view.uistate.set_busy_cursor.call_args_list,
            [call(True), call(False), call(True), call(False)],
        )

    def test_sort_error_dialog_has_selectable_literal_diagnostics(self) -> None:
        """Sort failures use the translated title and selectable error text."""
        dialog = Mock()
        message_area = Mock()
        dialog.get_message_area.return_value = message_area
        parent = Mock()
        error = ValueError("<fictional & literal>")
        with (
            patch(
                "gramps.gui.views.listview.Gtk.MessageDialog", return_value=dialog
            ) as dialog_factory,
            patch("gramps.gui.views.listview.Gtk.Label") as label_factory,
        ):
            ListView._show_sort_error(error, parent)

        self.assertEqual(
            dialog_factory.call_args.kwargs["text"], "Could not sort this list"
        )
        label_factory.assert_called_once_with(label=str(error))
        label = label_factory.return_value
        label.set_selectable.assert_called_once_with(True)
        message_area.pack_start.assert_called_once_with(label, True, True, 0)
        dialog.run.assert_called_once_with()
        dialog.destroy.assert_called_once_with()

    def test_column_sort_preserves_grouped_selection_without_selecting_headers(
        self,
    ) -> None:
        """Grouped reordering expands record paths and never selects group rows."""
        groups = [("Family one", ["person-a"]), ("Family two", ["person-b"])]
        view, tree = self._make_sort_controller(
            ["person-a", "person-b"], groups, grouped=True
        )
        ListView.column_clicked(view, Mock(), 1)
        self.assertEqual(set(view.selected_handles()), {"person-a", "person-b"})
        self.assertTrue(all(len(path) == 2 for path in tree.expanded_paths))
        self.assertEqual(view.selection.history_changes, 0)
        self.assertEqual(tree.search_column, 1)

    def test_header_sort_keeps_applied_search_and_leaves_drafts_pending(self) -> None:
        """Sort and reverse preserve applied results until explicit Find submits draft."""
        uistate = SimpleNamespace(
            status_text=Mock(),
            modify_statusbar=Mock(),
            show_filter_results=Mock(),
            window=Mock(),
        )
        bar = SearchBar(Mock(), uistate, lambda: ListView.build_tree(view))
        widget = bar.build()
        bar.setup_searches([("Name", 1, False), ("ID", 2, True)])
        view, tree = self._make_sort_controller(
            ["person-a", "person-b"], ["person-b", "person-a"]
        )
        applied = (False, (1, "Bennett", False), False)
        bar.show()
        bar.search_list.set_active(0)
        bar.search_text.set_text("Bennett")
        bar.apply_text = "Bennett"
        view.applied_task_filter = applied
        view.search_bar = bar
        view.active = True
        view._applying_layout = False
        view.task_filter_override = None
        view.dirty = True
        view.generic_filter = None
        view.exact_search = lambda: (2,)
        view.uistate.show_filter_results = Mock()
        view.list.get_columns = lambda: [SimpleNamespace(get_width=lambda: 0)]
        view.list.restore_column_size = Mock()
        view.build_columns = Mock()
        view.goto_active = Mock()
        view.cb_record_header = Mock()
        view.build_tree = lambda: ListView.build_tree(view)

        try:
            # A different header and its reverse both leave the ID draft unsubmitted.
            bar.search_list.set_active(2)
            bar.search_text.set_text("I0042")
            self.assertTrue(bar.find_button.get_sensitive())
            ListView.column_clicked(view, Mock(), 1)
            self.assertEqual(view.model_searches[-1], applied)
            self.assertEqual(bar.get_value(), (False, (2, "I0042", False), False))
            self.assertEqual(bar.search_text.get_text(), "I0042")
            self.assertEqual(view.applied_task_filter, applied)
            ListView.column_clicked(view, Mock(), 1)
            self.assertEqual(tree.search_column, 1)
            self.assertEqual(view.applied_task_filter, applied)
            self.assertEqual(bar.search_text.get_text(), "I0042")

            # A drafted negation or saved filter also remains pending on a new sort.
            bar.search_list.set_active(3)
            bar.search_text.set_text("I9999")
            ListView.column_clicked(view, Mock(), 0)
            self.assertEqual(view.model_searches[-1], applied)
            self.assertEqual(bar.get_value(), (False, (2, "I9999", True), False))
            self.assertEqual(view.applied_task_filter, applied)

            from gramps.gen.filters import GenericFilterFactory

            saved_filter = GenericFilterFactory("Person")()
            bar.append_filter("Saved people", saved_filter)
            bar.search_list.set_active(4)
            ListView.column_clicked(view, Mock(), 1)
            self.assertEqual(view.model_searches[-1], applied)
            self.assertEqual(bar.get_value(), (True, saved_filter, False))
            self.assertEqual(view.applied_task_filter, applied)

            # Explicit Find runs the native build path using the selected sort.
            bar.search_list.set_active(2)
            bar.search_text.set_text("I0042")
            view.model = None
            view.dirty = True
            bar.apply_search()
            self.assertEqual(view.sort_col, 1)
            self.assertEqual(
                view.applied_task_filter, (False, (2, "I0042", False), True)
            )
            self.assertEqual(view.model_searches[-1], view.applied_task_filter)
            self.assertFalse(bar.find_button.get_sensitive())
        finally:
            widget.destroy()

    def test_header_sort_uses_native_search_value_before_applied_state_exists(
        self,
    ) -> None:
        """The first sort retains native initialization when no applied state exists."""
        bar = SearchBar(Mock(), Mock(), Mock())
        widget = bar.build()
        bar.setup_searches([("Name", 1, False), ("ID", 2, True)])
        bar.show()
        bar.search_list.set_active(0)
        bar.search_text.set_text("Initial query")
        view, _tree = self._make_sort_controller(["person-a"], ["person-a"])
        view.search_bar = bar
        view.applied_task_filter = None
        try:
            ListView.column_clicked(view, Mock(), 1)
            self.assertEqual(
                view.model_searches[-1], (False, (1, "Initial query", False), False)
            )
        finally:
            widget.destroy()

    def test_restored_layout_syncs_typeahead_and_failed_layout_rolls_back(
        self,
    ) -> None:
        """Restored sort identity selects its model field and rollback restores it."""
        view, bar, tree, scroll, widget = self._make_layout_controller()
        occupation_layout = {
            "rank": [4, 5, 2, 1],
            "visible": [5, 2, 1],
            "widths": [100, 120, 140, 160],
            "sort": 5,
            "direction": int(Gtk.SortType.DESCENDING),
        }
        name_layout = {
            "rank": [4, 2, 1, 5],
            "visible": [2, 1, 5],
            "widths": [100, 120, 140, 160],
            "sort": 1,
            "direction": int(Gtk.SortType.ASCENDING),
        }
        try:
            with (
                patch("gramps.gui.views.listview.config.set"),
                patch("gramps.gui.views.listview.GLib.idle_add", return_value=1),
            ):
                self.assertEqual(view.apply_layout(occupation_layout), "")
                self.assertEqual(tree.search_column, 5)
                self.assertEqual(view.sort_col, 0)
                self.assertEqual(bar.get_value(), (False, (1, "Ada", False), False))
                rows = Gtk.ListStore(str, str, str, str, str, str)
                row = rows.append(["Ada Lovelace", "P100", "", "", "", "Archivist"])
                self.assertTrue(
                    InteractiveSearchBox.search_equal_func(
                        rows, tree.search_column, "Arch", row
                    )
                )
                self.assertFalse(
                    InteractiveSearchBox.search_equal_func(
                        rows, tree.search_column, "Ada", row
                    )
                )

                original_columns = dict(view._config.values)
                view.restore_task_position.side_effect = [
                    RuntimeError("fictional layout restore failure"),
                    None,
                ]
                failure = view.apply_layout(name_layout)

            self.assertIn("previous layout has been restored", failure)
            self.assertEqual(view._config.values, original_columns)
            self.assertEqual(view.sort_col, 0)
            self.assertEqual(tree.search_column, 5)
            self.assertEqual(bar.get_value(), (False, (1, "Ada", False), False))
        finally:
            widget.destroy()
            scroll.destroy()

    def test_type_ahead_uses_visible_name_after_hidden_id(self) -> None:
        """Clicking Name searches its own values when the earlier ID is hidden."""
        view, tree = self._make_sort_controller(
            ["person-a"],
            ["person-a"],
            columns=[(False, 0, 100), (True, 1, 100)],
        )
        ListView.column_clicked(view, Mock(), 0)
        rows = Gtk.ListStore(str, str)
        row = rows.append(["ID-NOBODY", "Ada Lovelace"])
        self.assertEqual(tree.search_column, 1)
        self.assertTrue(
            InteractiveSearchBox.search_equal_func(rows, tree.search_column, "Ada", row)
        )

    def test_type_ahead_maps_later_visible_column_after_hidden_column(self) -> None:
        """Hiding a middle column keeps search aligned with the clicked value."""
        view, tree = self._make_sort_controller(
            ["person-a"],
            ["person-a"],
            columns=[(True, 1, 100), (False, 2, 100), (True, 3, 100)],
        )
        ListView.column_clicked(view, Mock(), 1)
        rows = Gtk.ListStore(str, str, str, str)
        row = rows.append(["Unused", "Other", "Matching surname", "Ada"])
        self.assertEqual(tree.search_column, 3)
        self.assertTrue(
            InteractiveSearchBox.search_equal_func(rows, tree.search_column, "Ada", row)
        )

    def test_type_ahead_follows_reordered_visible_column_when_sort_reversed(
        self,
    ) -> None:
        """A reversed sort retains the same model-column search identity."""
        view, tree = self._make_sort_controller(
            ["person-a", "person-b"],
            ["person-b", "person-a"],
            columns=[(False, 0, 100), (True, 2, 100), (True, 1, 100)],
        )
        ListView.column_clicked(view, Mock(), 0)
        ListView.column_clicked(view, Mock(), 0)
        rows = Gtk.ListStore(str, str, str)
        row = rows.append(["Unrelated ID", "Other", "Ada Lovelace"])
        self.assertEqual(tree.search_column, 2)
        self.assertTrue(
            InteractiveSearchBox.search_equal_func(rows, tree.search_column, "Ada", row)
        )
        self.assertEqual(set(view.selected_handles()), {"person-a", "person-b"})

    def test_typeahead_moves_between_flat_prefix_matches_in_display_order(self) -> None:
        """Repeated Down/Up visits each flat-list prefix match exactly once."""
        box, entry, tree = self._make_interactive_search(
            ["Smith, Ada", "Smith, Ben", "Smith, Cara"]
        )
        entry.text = "Smith"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [2])
        self.assertTrue(box._move(up=True))
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
        self.assertTrue(box._move(up=True))
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertFalse(box._move(up=True))
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        popup = Mock()
        popup.get_modifier_mask.return_value = Gdk.ModifierType.CONTROL_MASK
        event = SimpleNamespace(keyval=Gdk.KEY_Up, state=Gdk.ModifierType(0))
        box._key_press_event(popup, event)
        popup.error_bell.assert_called_once_with()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])

    def test_typeahead_uses_reversed_display_order_and_resets_query(self) -> None:
        """Descending rows navigate visibly and a new query starts at one."""
        box, entry, tree = self._make_interactive_search(
            ["Smith, Ada", "Smith, Ben", "Smith, Cara"], reverse=True
        )
        entry.text = "Smith"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [2])
        self.assertTrue(box._move(up=True))
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])

        entry.text = "Smith, B"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
        self.assertFalse(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])

    def test_typeahead_navigation_flushes_pending_query_without_late_reset(
        self,
    ) -> None:
        """Immediate keyboard/scroll navigation uses the latest query position."""
        box, entry, tree = self._make_interactive_search(
            [
                "Jones, Ada",
                "Jones, Ben",
                "Smith, Ada",
                "Smith, Ben",
                "Smith, Cara",
            ]
        )
        entry.text = "Smith"
        box.search_init()
        self.assertTrue(box._move())
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [4])

        pending = {}
        next_source_id = 10

        def cb_timeout(_delay: int, callback: Any) -> int:
            """Retain only currently scheduled search callbacks."""
            nonlocal next_source_id
            source_id = next_source_id
            next_source_id += 1
            pending[source_id] = callback
            return source_id

        def cb_remove(source_id: int) -> bool:
            """Cancel a pending callback as GLib would."""
            pending.pop(source_id, None)
            return True

        popup = Mock()
        popup.get_modifier_mask.return_value = Gdk.ModifierType.CONTROL_MASK
        down_event = SimpleNamespace(keyval=Gdk.KEY_Down, state=Gdk.ModifierType(0))
        up_event = SimpleNamespace(keyval=Gdk.KEY_Up, state=Gdk.ModifierType(0))
        with (
            patch(
                "gramps.gui.widgets.interactivesearchbox.GLib.timeout_add",
                side_effect=cb_timeout,
            ),
            patch(
                "gramps.gui.widgets.interactivesearchbox.GLib.source_remove",
                side_effect=cb_remove,
            ),
        ):
            entry.text = "Jones"
            box.delayed_changed(entry)
            self.assertEqual(len(pending), 1)
            self.assertTrue(box._key_press_event(popup, down_event))
            self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
            self.assertEqual(pending, {})

            # Normal subsequent movement uses the same query and match index.
            self.assertTrue(box._key_press_event(popup, down_event))
            self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
            box._scroll_event(Mock(), SimpleNamespace(direction=Gdk.ScrollDirection.UP))
            self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
            box._scroll_event(
                Mock(), SimpleNamespace(direction=Gdk.ScrollDirection.DOWN)
            )
            self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])

            # An unmatched pending query clears the old ordinal; the next
            # immediate query starts from its first result, not match three.
            entry.text = "Zamora"
            box.delayed_changed(entry)
            self.assertFalse(box._move())
            self.assertEqual(pending, {})
            entry.text = "Jones"
            box.delayed_changed(entry)
            self.assertTrue(box._move())
            self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
            self.assertEqual(pending, {})

    def test_typeahead_falls_back_for_formatted_dates_and_reversed_order(
        self,
    ) -> None:
        """Formatted dates match visible prefixes despite chronological gaps."""
        names = ["1 Jan 1900", "2 Jan 1900", "1 Jan 1901"]
        keys = [19000101, 19000102, 19010101]
        box, entry, tree = self._make_interactive_search(
            names, compatible=False, sort_keys=keys
        )
        entry.text = "1 Jan"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [2])
        self.assertFalse(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [2])

        reverse_box, reverse_entry, reverse_tree = self._make_interactive_search(
            names, reverse=True, compatible=False, sort_keys=keys
        )
        reverse_entry.text = "1 Jan"
        reverse_box.search_init()
        self.assertEqual(reverse_tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(reverse_box._move())
        self.assertEqual(reverse_tree.cursor_paths[-1].get_indices(), [2])

    def test_flat_prefix_index_requires_the_displayed_sort_mapper(self) -> None:
        """Only identical displayed/sort mappers enable the prefix index."""
        from gramps.gui.views.treemodels.flatbasemodel import FlatBaseModel

        class Mapper:
            """Supply stable bound methods like native FlatBaseModel columns."""

            def text(self, _data: Any) -> str:
                """Return the shared visible text."""
                return "visible text"

            def encoded(self, _data: Any) -> str:
                """Return a distinct encoded sort representation."""
                return "encoded value"

        mapper = Mapper()
        sort_map: list[Callable[[Any], str] | None] = [None] * 6
        display_map: list[Callable[[Any], str] | None] = [None] * 6
        sort_map[5] = mapper.text
        display_map[5] = mapper.text
        model = Mock(
            spec=FlatBaseModel,
            sort_map=[(True, 5, 100)],
            sort_col=0,
            smap=sort_map,
            fmap=display_map,
        )
        self.assertTrue(FlatBaseModel.search_sort_compatible(model, 5))
        self.assertFalse(FlatBaseModel.search_sort_compatible(model, 4))
        display_map[5] = mapper.encoded
        self.assertFalse(FlatBaseModel.search_sort_compatible(model, 5))

    def test_typeahead_falls_back_for_formatted_last_changed_and_addons(
        self,
    ) -> None:
        """Encoded timestamps and add-on sort keys search displayed labels."""
        box, entry, tree = self._make_interactive_search(
            ["2026-10-09 12:00", "2026-10-10 09:30"],
            compatible=False,
            sort_keys=["00000010", "00000011"],
        )
        entry.text = "2026-10"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])

        addon_box, addon_entry, addon_tree = self._make_interactive_search(
            ["Ada Lovelace", "Grace Hopper"], compatible=None
        )
        addon_entry.text = "Grace"
        addon_box.search_init()
        self.assertEqual(addon_tree.cursor_paths[-1].get_indices(), [1])

    def test_typeahead_matches_markup_text_and_preserves_literal_text(self) -> None:
        """Search visible markup text while leaving plain text values literal."""
        box, entry, tree = self._make_interactive_search(
            ["<i>1 Jan 1900</i>", "<i>2 Jan 1900</i>", "<i>1 Jan 1901</i>"],
            compatible=True,
            sort_keys=[19000101, 19000102, 19010101],
            markup_columns={0},
        )
        entry.text = "1 Jan"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [2])

        place_box, place_entry, place_tree = self._make_interactive_search(
            ["<b>St Mary &amp; St John</b>"],
            compatible=False,
            markup_columns={0},
        )
        place_entry.text = "St Mary &"
        place_box.search_init()
        self.assertEqual(place_tree.cursor_paths[-1].get_indices(), [0])

        literal_box, literal_entry, literal_tree = self._make_interactive_search(
            ["<i>1 Jan</i>", "St Mary &amp; St John"], compatible=False
        )
        literal_entry.text = "<i>"
        literal_box.search_init()
        self.assertEqual(literal_tree.cursor_paths[-1].get_indices(), [0])
        literal_entry.text = "St Mary &amp;"
        self.assertTrue(literal_box.search_init())
        self.assertEqual(literal_tree.cursor_paths[-1].get_indices(), [1])
        self.assertFalse(
            InteractiveSearchBox.search_equal_func(
                literal_tree.model, 0, "St Mary &amp;", 2, True
            )
        )

    def test_typeahead_skips_malformed_markup_and_searches_reversed_rows(self) -> None:
        """Malformed markup cannot abort traversal or select its invalid row."""
        box, entry, tree = self._make_interactive_search(
            ["<i>Malformed", "<b>St Mary &amp; St John</b>"],
            reverse=True,
            compatible=False,
            markup_columns={0},
        )
        entry.text = "St Mary &"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])

    def test_typeahead_normalizes_unicode_prefixes_without_folding_accents(
        self,
    ) -> None:
        """Canonical forms and Unicode casefolds match without accent removal."""
        box, entry, tree = self._make_interactive_search(
            ["José C", "Joseph B", "Jose\u0301 A"],
            reverse=True,
            compatible=True,
            markup_columns={0},
        )
        box.search_iter_sorted_column_flat = Mock(
            side_effect=AssertionError("raw sort index cannot prove normalized order")
        )
        entry.text = "José"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [2])

        inverse_box, inverse_entry, inverse_tree = self._make_interactive_search(
            ["José"], compatible=True
        )
        inverse_box.search_iter_sorted_column_flat = Mock(
            side_effect=AssertionError("normalized query requires safe traversal")
        )
        inverse_entry.text = "Jose\u0301"
        inverse_box.search_init()
        self.assertEqual(inverse_tree.cursor_paths[-1].get_indices(), [0])

        straße_box, straße_entry, straße_tree = self._make_interactive_search(
            ["Straße"], compatible=True
        )
        straße_box.search_iter_sorted_column_flat = Mock(
            side_effect=AssertionError("Unicode casefold requires safe traversal")
        )
        straße_entry.text = "STRASSE"
        straße_box.search_init()
        self.assertEqual(straße_tree.cursor_paths[-1].get_indices(), [0])

        for value, query in (("Jose", "José"), ("José", "Jose")):
            unmatched_box, unmatched_entry, unmatched_tree = (
                self._make_interactive_search([value], compatible=True)
            )
            unmatched_box.search_iter_sorted_column_flat = Mock(
                side_effect=AssertionError("unproven sort keys must not be used")
            )
            unmatched_entry.text = query
            self.assertFalse(unmatched_box.search_init())
            self.assertEqual(unmatched_tree.cursor_paths, [])

    def test_typeahead_caches_scanned_rows_and_invalidates_after_model_changes(
        self,
    ) -> None:
        """Next/previous reuse matches; row changes and reorder restart safely."""
        box, entry, tree = self._make_interactive_search(
            ["Alpha", "Target A", "Middle", "Target B", "Tail"],
            compatible=None,
            cache_enabled=True,
        )
        entry.text = "Target"
        box.search_init()
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
        self.assertEqual(tree.model.value_reads, 2)

        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [3])
        self.assertEqual(tree.model.value_reads, 4)
        self.assertTrue(box._move(up=True))
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])
        self.assertEqual(tree.model.value_reads, 4)

        tree.model.set_display_value(0, "Target Start")
        tree.model.emit_model_change("row-changed")
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [0])
        self.assertEqual(tree.model.value_reads, 5)

        tree.model.display_order["reverse"] = True
        tree.model.emit_model_change("rows-reordered")
        self.assertTrue(box._move())
        self.assertEqual(tree.cursor_paths[-1].get_indices(), [1])

        box._search_window = SimpleNamespace(get_visible=lambda: False)
        box._dialog_hide(None)
        self.assertEqual(tree.model.signal_handlers, {})

    def test_typeahead_cache_uses_native_gtk_model_mutation_signals(self) -> None:
        """Gtk.ListStore changes and reorders never reuse cached row paths."""
        model = Gtk.ListStore(str)
        for name in ("Alpha", "Target A", "Middle", "Target B"):
            model.append([name])
        tree = Gtk.TreeView(model=model)
        tree.append_column(Gtk.TreeViewColumn("Name", Gtk.CellRendererText(), text=0))
        tree.set_search_column(0)
        box = InteractiveSearchBox(tree)
        entry = Gtk.Entry()
        box._search_entry = entry
        self.disable_timeout(box)

        entry.set_text("Target")
        self.assertTrue(box.search_init())
        self.assertIs(box._search_cache_model, model)
        self.assertEqual(tree.get_cursor()[0].get_indices(), [1])
        self.assertTrue(box._move())
        self.assertEqual(tree.get_cursor()[0].get_indices(), [3])

        first_iter = model.get_iter(Gtk.TreePath((0,)))
        model.set_value(first_iter, 0, "Target Start")
        self.assertTrue(box._move())
        self.assertEqual(tree.get_cursor()[0].get_indices(), [0])

        model.reorder([3, 2, 1, 0])
        self.assertTrue(box._move())
        self.assertEqual(tree.get_cursor()[0].get_indices(), [0])

        entry.set_text("Target")
        self.assertTrue(box.search_init())
        self.assertTrue(box._move())
        tree.set_model(None)
        tree.set_model(model)
        self.assertIsNone(box._search_cache_model)
        self.assertTrue(box._move())
        self.assertEqual(tree.get_cursor()[0].get_indices(), [0])

    def test_typeahead_search_column_change_restarts_cached_matches(self) -> None:
        """Changing the GTK search field resets cached paths and match ordinal."""
        model = Gtk.ListStore(str, str)
        for row in (
            ("Target A", "No match"),
            ("No match", "Target B"),
            ("Target C", "Target D"),
        ):
            model.append(row)
        tree = Gtk.TreeView(model=model)
        tree.append_column(Gtk.TreeViewColumn("Name", Gtk.CellRendererText(), text=0))
        tree.set_search_column(0)
        box = InteractiveSearchBox(tree)
        entry = Gtk.Entry()
        box._search_entry = entry
        self.disable_timeout(box)

        entry.set_text("Target")
        self.assertTrue(box.search_init())
        self.assertTrue(box._move())
        self.assertEqual(tree.get_cursor()[0].get_indices(), [2])

        tree.set_search_column(1)
        self.assertIsNone(box._search_cache_model)
        self.assertTrue(box._move())
        self.assertEqual(tree.get_cursor()[0].get_indices(), [1])

        tree.destroy()
        self.assertEqual(box._treeview_handlers, [])
        self.assertIsNone(box._search_cache_model)

    def test_typeahead_empty_or_unmatched_query_selects_no_record(self) -> None:
        """Empty and unmatched queries never focus an unrelated row."""
        box, entry, tree = self._make_interactive_search(["Smith, Ada", "Smith, Ben"])
        entry.text = "Zamora"
        box.search_init()
        self.assertEqual(tree.cursor_paths, [])
        self.assertFalse(box._move())
        self.assertEqual(tree.cursor_paths, [])
        entry.text = ""
        self.assertFalse(box._move())
        self.assertEqual(tree.cursor_paths, [])

    def _make_rebuild_controller(
        self,
        original: list[str],
        rebuilt: list[str] | list[tuple[str, list[str]]],
        grouped: bool = False,
    ) -> tuple[Any, Gtk.TreeView, Gtk.ScrolledWindow]:
        """Build a fictional ListView whose model can be replaced in place."""

        def make_store(rows: list[str] | list[tuple[str, list[str]]]) -> Any:
            """Create a flat record list or a grouped list with group-only rows."""
            if not grouped:
                store = Gtk.ListStore(str)
                for handle in rows:
                    store.append([handle])
                return store
            store = Gtk.TreeStore(str, str)
            for title, handles in cast(list[tuple[str, list[str]]], rows):
                parent = store.append(None, [title, None])
                for handle in handles:
                    store.append(parent, [handle, handle])
            return store

        class Model:
            """Expose only the native row-handle contract used by ListView."""

            def __init__(self, store: Any) -> None:
                self.store = store
                self.dont_change_active = False
                self.paths: dict[str, Gtk.TreePath] = {}
                self.handle_column = 1 if grouped else 0

                def cb_collect(
                    model: Any, path: Gtk.TreePath, iter_: Any, _data: Any
                ) -> bool:
                    """Index real record rows; structural group rows have no handle."""
                    handle = model.get_value(iter_, self.handle_column)
                    if handle is not None:
                        self.paths[handle] = path.copy()
                    return False

                store.foreach(cb_collect, None)

            def get_iter_from_handle(self, handle: str) -> Any:
                """Resolve the new row position by its stable fictional handle."""
                path = self.paths.get(handle)
                return self.store.get_iter(path) if path is not None else None

            def get_handle_from_iter(self, iter_: Any) -> str | None:
                """Return record handles while leaving group headings unselectable."""
                return self.store.get_value(iter_, self.handle_column)

            def get_path(self, iter_: Any) -> Gtk.TreePath:
                """Return the native row path."""
                return self.store.get_path(iter_)

            def get_flags(self) -> Gtk.TreeModelFlags:
                """Report the shape of the current model."""
                return (
                    Gtk.TreeModelFlags(0) if grouped else Gtk.TreeModelFlags.LIST_ONLY
                )

            def iter_parent(self, iter_: Any) -> Any:
                """Return the containing group row when this model is grouped."""
                return self.store.iter_parent(iter_)

        old_store = make_store(original if not grouped else [("Old group", original)])
        old_model = Model(old_store)
        tree = Gtk.TreeView(model=old_store)
        tree.expand_all()
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        for handle in original:
            selection.select_path(old_model.paths[handle])
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)

        database = object()
        view: Any = SimpleNamespace(
            active=True,
            dirty=False,
            model=old_model,
            selection=selection,
            list=tree,
            task_scroll=scroll,
            dbstate=SimpleNamespace(db=database),
            bookmarks=SimpleNamespace(redraw=Mock()),
            uistate=SimpleNamespace(viewmanager=SimpleNamespace(active_page=None)),
            applied_task_filter=(True, None, False),
            task_filter_override=None,
            change_active=Mock(),
            drag_info=Mock(return_value=None),
            drag_list_info=Mock(return_value=None),
            _restoring_object_selection=False,
        )

        def selected_handles() -> list[str]:
            """Read the current selection from the currently installed model."""
            handles = []
            for path in selection.get_selected_rows()[1]:
                iter_ = view.model.store.get_iter(path)
                handle = view.model.get_handle_from_iter(iter_)
                if handle is not None:
                    handles.append(handle)
            return handles

        view.selected_handles = selected_handles
        view.restore_selection = lambda handles: ListView.restore_selection(
            view, handles
        )
        view.capture_task_state = lambda: {
            "filter": view.applied_task_filter,
            "selected": tuple(selected_handles()),
            "scroll": (0.0, 0.0),
        }
        view.restore_task_position = lambda state: ListView.restore_task_position(
            view, state
        )

        def install_rows(rows: list[str] | list[tuple[str, list[str]]]) -> None:
            """Install fixture rows and mimic the default native selection."""
            new_store = make_store(rows)
            view.model = Model(new_store)
            tree.set_model(new_store)
            tree.expand_all()
            view.dirty = False
            first_record = next(iter(view.model.paths.values()), None)
            if first_record is not None:
                selection.select_path(first_record)

        view.install_rows = install_rows

        def cb_build() -> None:
            """Replace rows in another order and mimic goto_active selection."""
            install_rows(rebuilt)

        view.build_tree = cb_build
        selection.connect(
            "changed", lambda changed: ListView.row_changed(view, changed)
        )
        return view, tree, scroll

    def test_saved_search_applies_with_searchbar_visible_or_hidden(self) -> None:
        """Use one definition in both native presentations without duplicate rows."""
        from gramps.gen.filters import GenericFilterFactory

        apply_filter = Mock()
        bar = SearchBar(Mock(), Mock(), apply_filter)
        widget = bar.build()
        bar.setup_searches([("Name", 1, False)])
        view: Any = SimpleNamespace(
            active=True, dbstate=Mock(), search_bar=bar, list=Mock()
        )
        definition = GenericFilterFactory("Person")()
        definition.set_name("Saved example")
        try:
            for visible in (True, False):
                bar.show() if visible else bar.hide()
                self.assertTrue(ListView.apply_saved_search(view, definition))
                self.assertIs(view.generic_filter, definition)
                self.assertEqual(bar.get_value(), (True, definition, False))
            self.assertEqual(len(bar.search_model), 3)
            self.assertEqual(apply_filter.call_count, 2)
            view.dbstate.is_open.return_value = False
            self.assertFalse(ListView.apply_saved_search(view, definition))
            self.assertEqual(apply_filter.call_count, 2)
        finally:
            widget.destroy()

    def test_restore_does_not_submit_draft_search(self) -> None:
        """Restoring controls uses the applied criteria, including an unapplied choice."""
        apply_filter = Mock()
        bar = SearchBar(Mock(), Mock(), apply_filter)
        widget = bar.build()
        bar.setup_searches([("Name", 1, False), ("ID", 2, True)])
        scroll = Gtk.ScrolledWindow()
        view: Any = SimpleNamespace(
            search_bar=bar,
            applied_task_filter=(False, (1, "Bennett", False), False),
            generic_filter=None,
            sort_col=0,
            sort_order=Gtk.SortType.DESCENDING,
            column_order=lambda: [(False, 3, 100), (True, 1, 200), (True, 2, 100)],
            selected_handles=lambda: ["person-a", "person-b"],
            task_scroll=scroll,
        )
        observed = []
        view.build_tree = lambda: observed.append(view.task_filter_override)
        try:
            bar.apply_text = "Bennett"
            bar.search_list.set_active(2)
            bar.search_text.set_text("Unsubmitted ID")
            saved = ListView.capture_task_state(view)
            bar.search_text.set_text("Other task")
            bar.search_list.set_active(0)
            ListView.restore_task_state(view, saved)
            self.assertEqual(observed, [saved["filter"]])
            self.assertEqual(bar.search_list.get_active(), 2)
            self.assertEqual(bar.search_text.get_text(), "Unsubmitted ID")
            self.assertEqual(bar.apply_text, "Bennett")
            self.assertTrue(bar.find_button.get_sensitive())
            self.assertIsNone(view.task_filter_override)
            apply_filter.assert_not_called()
            view.column_order = lambda: [
                (True, 2, 100),
                (False, 3, 100),
                (True, 1, 200),
            ]
            ListView.restore_task_state(view, saved)
            self.assertEqual(view.sort_col, 1)
            view.column_order = lambda: [
                (False, 1, 200),
                (False, 3, 100),
                (True, 2, 100),
            ]
            ListView.restore_task_state(view, saved)
            self.assertEqual(view.sort_col, 0)
        finally:
            widget.destroy()
            scroll.destroy()

    def test_restore_selection_ignores_deleted_handles_and_keeps_history(self) -> None:
        """Selection restores by surviving handle without activating another person."""
        rows = Gtk.ListStore(str)
        rows.append(["person-a"])
        rows.append(["person-b"])
        tree = Gtk.TreeView(model=rows)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)
        model = SimpleNamespace(
            dont_change_active=False,
            get_iter_from_handle=lambda handle: next(
                (row.iter for row in rows if row[0] == handle), None
            ),
            get_path=rows.get_path,
        )
        activated = []

        def cb_selection(changed: Gtk.TreeSelection) -> None:
            """Model the native row callback's history guard."""
            if not model.dont_change_active:
                activated.append(True)

        selection.connect("changed", cb_selection)
        view: Any = SimpleNamespace(
            model=model, selection=selection, list=tree, task_scroll=scroll
        )
        view.restore_selection = lambda handles: ListView.restore_selection(
            view, handles
        )
        try:
            ListView.restore_task_position(
                view,
                {"selected": ("person-a", "deleted", "person-b"), "scroll": (0, 0)},
            )
            self.assertEqual(selection.count_selected_rows(), 2)
            self.assertFalse(activated)
            self.assertFalse(model.dont_change_active)
        finally:
            scroll.destroy()

    def test_object_build_restores_all_selected_handles_after_reordering(self) -> None:
        """A rebuild keeps batch selection on the same records in a new order."""
        view, _tree, scroll = self._make_rebuild_controller(
            ["person-a", "person-b", "person-c"],
            ["person-c", "person-a", "person-b"],
        )
        try:
            ListView.object_build(view)
            self.assertEqual(
                set(view.selected_handles()),
                {"person-a", "person-b", "person-c"},
            )
            self.assertEqual(view.change_active.call_count, 0)
            self.assertFalse(view._restoring_object_selection)
            self.assertFalse(view.dirty)
            view.bookmarks.redraw.assert_called_once_with()
            self.assertGreater(view.drag_list_info.call_count, 0)
        finally:
            scroll.destroy()

    def test_object_build_clears_when_no_previous_handle_survives(self) -> None:
        """Deleted or filtered rows leave no newly active replacement selected."""
        view, _tree, scroll = self._make_rebuild_controller(
            ["person-a", "person-b"], ["different-person"]
        )
        try:
            ListView.object_build(view)
            self.assertEqual(view.selected_handles(), [])
            self.assertEqual(view.change_active.call_count, 0)
            self.assertFalse(view.model.dont_change_active)
            self.assertFalse(view._restoring_object_selection)
        finally:
            scroll.destroy()

    def test_object_build_restores_grouped_records_without_group_rows(self) -> None:
        """Moved records restore by handle under new groups, never by old path."""
        view, tree, scroll = self._make_rebuild_controller(
            ["person-a", "person-b"],
            [("New group one", ["person-b"]), ("New group two", ["person-a"])],
            grouped=True,
        )
        try:
            ListView.object_build(view)
            paths = tree.get_selection().get_selected_rows()[1]
            self.assertEqual(len(paths), 2)
            self.assertTrue(all(len(path.get_indices()) == 2 for path in paths))
            self.assertEqual(set(view.selected_handles()), {"person-a", "person-b"})
            self.assertEqual(view.change_active.call_count, 0)
        finally:
            scroll.destroy()

    def test_object_build_keeps_applied_filter_and_rechecks_changed_records(
        self,
    ) -> None:
        """Passive database rebuilds use applied criteria, not search drafts."""
        from gramps.gen.filters import GenericFilterFactory

        applied = (False, (1, "Bennett", False), False)
        latest_names = {
            "person-a": "Adams",
            "person-b": "Carter",
            "person-c": "Bennett",
        }
        apply_filter = Mock()
        bar = SearchBar(Mock(), Mock(), apply_filter)
        widget = bar.build()
        bar.setup_searches([("Name", 1, False), ("ID", 2, True)])
        bar.show()
        view, _tree, scroll = self._make_rebuild_controller(
            ["person-a", "person-b"], ["person-a", "person-b", "person-c"]
        )
        view.search_bar = bar
        view.applied_task_filter = applied
        observed = []

        def cb_filtered_build() -> None:
            """Build the current records selected by the unchanged filter."""
            observed.append(view.task_filter_override)
            self.assertEqual(view.task_filter_override, applied)
            matching = [
                handle
                for handle, name in latest_names.items()
                if name == view.task_filter_override[1][1]
            ]
            view.install_rows(matching)

        view.build_tree = cb_filtered_build
        bar.search_list.set_active(2)
        bar.search_text.set_text("I0042")
        try:
            ListView.object_build(view)
            self.assertEqual(view.model.paths.keys(), {"person-c"})
            self.assertEqual(observed, [applied])
            self.assertEqual(bar.get_value(), (False, (2, "I0042", False), False))
            self.assertTrue(bar.find_button.get_sensitive())
            self.assertIsNone(view.task_filter_override)

            # A pending negation and saved-filter choice remain drafts too.
            bar.search_list.set_active(3)
            bar.search_text.set_text("I9999")
            draft = bar.get_value()
            ListView.object_build(view)
            self.assertEqual(observed[-1], applied)
            self.assertEqual(bar.get_value(), draft)

            saved_filter = GenericFilterFactory("Person")()
            saved_filter.set_name("Saved people")
            bar.append_filter("Saved people", saved_filter)
            bar.search_list.set_active(4)
            draft = bar.get_value()
            ListView.object_build(view)
            self.assertEqual(observed[-1], applied)
            self.assertEqual(bar.get_value(), draft)
            apply_filter.assert_not_called()
        finally:
            widget.destroy()
            scroll.destroy()

    def test_object_build_restores_filter_override_and_history_guard_on_failure(
        self,
    ) -> None:
        """A failed passive rebuild restores enclosing filter/history state."""
        view, _tree, scroll = self._make_rebuild_controller(["person-a"], ["person-a"])
        applied = (False, (1, "Bennett", False), False)
        prior_override = (False, (2, "I0001", False), True)
        view.applied_task_filter = applied
        view.task_filter_override = prior_override
        view._restoring_object_selection = True

        def cb_fail() -> None:
            """Confirm the applied criteria are active during the rebuild."""
            self.assertEqual(view.task_filter_override, applied)
            self.assertTrue(view._restoring_object_selection)
            raise RuntimeError("fictional model rebuild failure")

        view.build_tree = cb_fail
        try:
            with self.assertRaisesRegex(RuntimeError, "fictional model"):
                ListView.object_build(view)
            self.assertEqual(view.task_filter_override, prior_override)
            self.assertTrue(view._restoring_object_selection)
        finally:
            scroll.destroy()

    def test_inactive_object_build_keeps_lazy_rebuild_behavior(self) -> None:
        """An inactive list remains dirty without reading or restoring selection."""
        view = Mock()
        view.active = False
        ListView.object_build(view)
        self.assertTrue(view.dirty)
        view.capture_task_state.assert_not_called()
        view.bookmarks.redraw.assert_not_called()
        view.build_tree.assert_not_called()


# -------------------------------------------------------------------------
# ListViewSpreadsheetExportTest
# -------------------------------------------------------------------------
class ListViewSpreadsheetExportTest(unittest.TestCase):
    """Confirm the final CSV/ODS destination before any writer opens it."""

    def _run_export(
        self,
        directory: str,
        filename: str,
        formats: list[int],
        responses: list[int],
        overwrite_answers: list[bool],
        filenames: list[str] | None = None,
        writer_results: list[Any] | None = None,
    ) -> tuple[Any, Any, Any, Any, Any]:
        """Run the chooser flow with fictional responses and filesystem paths."""
        chooser = Mock()
        response_iter = iter(responses)
        format_iter = iter(formats)

        def cb_run() -> int:
            """Select the fictional format before each chooser response."""
            combo = chooser.extra_widget.get_children()[1]
            combo.set_active(next(format_iter))
            return next(response_iter)

        chooser.run.side_effect = cb_run
        if filenames is None:
            chooser.get_filename.return_value = filename
        else:
            chooser.get_filename.side_effect = filenames
        chooser.set_extra_widget.side_effect = lambda widget: setattr(
            chooser, "extra_widget", widget
        )
        view: Any = SimpleNamespace(
            uistate=SimpleNamespace(window=Mock()), write_tabbed_file=Mock()
        )
        if writer_results is not None:
            view.write_tabbed_file.side_effect = writer_results
        with (
            patch(
                "gramps.gui.views.listview.Gtk.FileChooserDialog", return_value=chooser
            ),
            patch("gramps.gui.views.listview.config.get", return_value=directory),
            patch("gramps.gui.views.listview.config.set"),
            patch.object(
                ListView,
                "_confirm_spreadsheet_overwrite",
                side_effect=overwrite_answers,
            ) as confirm,
            patch.object(ListView, "_show_spreadsheet_export_error") as show_error,
        ):
            ListView.export(view)
        combo = chooser.extra_widget.get_children()[1]
        return view, chooser, combo, confirm, show_error

    def test_declining_csv_and_ods_replacement_preserves_existing_bytes(self) -> None:
        """Declining either resolved extension leaves data untouched and skips writing."""
        for file_type, extension in ((0, ".csv"), (1, ".ods")):
            with self.subTest(extension=extension), TemporaryDirectory() as directory:
                existing = Path(directory) / f"research{extension}"
                original = b"fictional original spreadsheet bytes"
                existing.write_bytes(original)
                view, chooser, combo, confirm, _show_error = self._run_export(
                    directory,
                    str(Path(directory) / "research"),
                    [file_type, file_type],
                    [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL],
                    [False],
                )
                confirm.assert_called_once_with(str(existing), view.uistate.window)
                view.write_tabbed_file.assert_not_called()
                chooser.set_do_overwrite_confirmation.assert_called_once_with(False)
                chooser.run.assert_has_calls([call(), call()])
                self.assertEqual(combo.get_active(), file_type)
                self.assertEqual(existing.read_bytes(), original)

    def test_accepting_replacement_passes_only_the_confirmed_final_path(self) -> None:
        """The writer receives the same exact suffixed destination that was confirmed."""
        for file_type, extension in ((0, ".csv"), (1, ".ods")):
            with self.subTest(extension=extension), TemporaryDirectory() as directory:
                existing = Path(directory) / f"research{extension}"
                existing.write_bytes(b"fictional existing file")
                view, _chooser, _combo, confirm, _show_error = self._run_export(
                    directory,
                    str(Path(directory) / "research"),
                    [file_type],
                    [Gtk.ResponseType.OK],
                    [True],
                )
                confirm.assert_called_once_with(str(existing), view.uistate.window)
                view.write_tabbed_file.assert_called_once_with(str(existing), file_type)

    def test_existing_suffix_is_not_duplicated(self) -> None:
        """CSV and ODS suffix rules stay consistent with their native writers."""
        self.assertEqual(
            ListView._resolve_tabbed_export_filename("research.csv", 0),
            "research.csv",
        )
        self.assertEqual(
            ListView._resolve_tabbed_export_filename("research.ods", 1),
            "research.ods",
        )

    def test_changing_format_after_declined_replacement_checks_new_path(self) -> None:
        """Returning to the chooser recalculates the destination for its current format."""
        with TemporaryDirectory() as directory:
            csv_path = Path(directory) / "research.csv"
            csv_path.write_bytes(b"fictional original CSV")
            view, _chooser, _combo, confirm, _show_error = self._run_export(
                directory,
                str(Path(directory) / "research"),
                [0, 1],
                [Gtk.ResponseType.OK, Gtk.ResponseType.OK],
                [False],
            )
            confirm.assert_called_once_with(str(csv_path), view.uistate.window)
            view.write_tabbed_file.assert_called_once_with(
                str(Path(directory) / "research.ods"), 1
            )
            self.assertEqual(csv_path.read_bytes(), b"fictional original CSV")

    def test_overwrite_prompt_names_exact_path_and_defaults_to_no(self) -> None:
        """The replacement question names the resolved file and requires an explicit Yes."""
        with patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog:
            dialog.return_value.run.return_value = Gtk.ResponseType.NO
            self.assertFalse(
                ListView._confirm_spreadsheet_overwrite(
                    "C:/fictional/research.csv", Mock()
                )
            )
        message = dialog.return_value.format_secondary_text.call_args.args[0]
        self.assertIn("C:/fictional/research.csv", message)
        dialog.return_value.set_default_response.assert_called_once_with(
            Gtk.ResponseType.NO
        )
        dialog.return_value.destroy.assert_called_once_with()

    def test_write_failure_shows_details_and_requires_another_save(self) -> None:
        """A failed attempt returns to the chooser; retry occurs only on another Save."""
        with TemporaryDirectory() as directory:
            first = Path(directory) / "failed.csv"
            first.write_bytes(b"fictional original")
            retry = Path(directory) / "retry.csv"
            error = OSError("fictional <disk full>")
            view, chooser, _combo, confirm, show_error = self._run_export(
                directory,
                str(first),
                [0, 0],
                [Gtk.ResponseType.OK, Gtk.ResponseType.OK],
                [True],
                filenames=[str(first), str(retry)],
                writer_results=[error, None],
            )
            confirm.assert_called_once_with(str(first), view.uistate.window)
            self.assertEqual(
                view.write_tabbed_file.call_args_list,
                [call(str(first), 0), call(str(retry), 0)],
            )
            show_error.assert_called_once_with(str(first), error, view.uistate.window)
            self.assertEqual(chooser.run.call_count, 2)
            self.assertEqual(first.read_bytes(), b"fictional original")

    def test_writer_open_row_and_ods_finalization_errors_abort_without_masking(
        self,
    ) -> None:
        """Each writer stage aborts temporary resources and preserves its first error."""
        from gramps.gen.utils.docgen import CSVTab, ODSTab

        model = Gtk.ListStore(str)
        model.append(["Fictional row"])
        view: Any = SimpleNamespace(
            column_order=lambda: [(True, 0, 100)],
            COLUMNS=[("Fictional column", 0, None)],
            model=model,
        )
        cases = (
            (0, "open", OSError("fictional open failure")),
            (0, "write_cell", OSError("fictional CSV row failure")),
            (1, "close", OSError("fictional ODS finalization failure")),
        )
        for file_type, failing_method, error in cases:
            with self.subTest(stage=failing_method):
                writer = Mock()
                if failing_method == "write_cell":
                    writer.write_cell.side_effect = [None, error]
                else:
                    getattr(writer, failing_method).side_effect = error
                with patch(
                    (
                        "gramps.gen.utils.docgen.CSVTab"
                        if file_type == 0
                        else "gramps.gen.utils.docgen.ODSTab"
                    ),
                    return_value=writer,
                ):
                    with self.assertRaises(OSError) as raised:
                        ListView.write_tabbed_file(view, "fictional-output", file_type)
                self.assertIs(raised.exception, error)
                writer.abort.assert_called_once_with()

        cleanup_error = RuntimeError("fictional cleanup failure")
        write_error = OSError("fictional write failure")
        writer = Mock()
        writer.write_cell.side_effect = write_error
        writer.abort.side_effect = cleanup_error
        with patch("gramps.gen.utils.docgen.CSVTab", return_value=writer):
            with self.assertRaises(OSError) as raised:
                ListView.write_tabbed_file(view, "fictional-output", 0)
        self.assertIs(raised.exception, write_error)

    def test_spreadsheet_exports_visible_markup_and_literal_text(self) -> None:
        """CSV and ODS contain visible MARKUP text and unchanged TEXT values."""
        import csv
        import xml.etree.ElementTree as ET
        import zipfile

        from gramps.gui.views.listview import MARKUP, TEXT

        model = Gtk.ListStore(str, str, str)
        model.append(["<i>1 Jan 1900</i>", "<b>St Mary &amp; St John</b>", "<i> &amp;"])
        view: Any = SimpleNamespace(
            column_order=lambda: [(True, index, 100) for index in range(3)],
            COLUMNS=[
                ("Date", MARKUP, None),
                ("Place", MARKUP, None),
                ("Text", TEXT, None),
            ],
            model=model,
        )

        with TemporaryDirectory() as directory:
            csv_path = Path(directory) / "visible.csv"
            ListView.write_tabbed_file(view, str(csv_path), 0)
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(rows[1], ["1 Jan 1900", "St Mary & St John", "<i> &amp;"])

            ods_path = Path(directory) / "visible.ods"
            ListView.write_tabbed_file(view, str(ods_path), 1)
            with zipfile.ZipFile(ods_path) as archive:
                content = ET.fromstring(archive.read("content.xml"))
            namespaces = {
                "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
                "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
            }
            table_rows = content.findall(".//table:table-row", namespaces)
            cells = table_rows[1].findall("table:table-cell", namespaces)
            exported = [
                "".join(cell.findall("text:p", namespaces)[0].itertext())
                for cell in cells
            ]
            self.assertEqual(exported, ["1 Jan 1900", "St Mary & St John", "<i> &amp;"])

    def test_malformed_markup_aborts_spreadsheet_export_with_column_context(
        self,
    ) -> None:
        """Malformed MARKUP fails explicitly rather than exporting empty text."""
        from gramps.gui.views.listview import MARKUP

        model = Gtk.ListStore(str)
        model.append(["<i>unfinished"])
        view: Any = SimpleNamespace(
            column_order=lambda: [(True, 0, 100)],
            COLUMNS=[("Date", MARKUP, None)],
            model=model,
        )
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "Date.*malformed markup"):
                ListView.write_tabbed_file(view, str(Path(directory) / "bad.csv"), 0)

    def test_grouped_export_keeps_hierarchy_and_converts_markup(self) -> None:
        """Grouped exports preserve paths while converting visible cell text."""
        import csv

        from gramps.gui.views.listview import MARKUP, TEXT

        class TreeModel:
            """Provide a fictional parent and child for recursive list export."""

            rows = {
                "parent": [
                    "<b>Family &amp; Home</b>",
                    "<i>1 Jan 1900</i>",
                    "<literal> &amp;",
                ],
                "child": ["<b>Ada &amp; Ben</b>", "<i>2 Feb 1900</i>", "<child> &amp;"],
            }

            def get_flags(self) -> Gtk.TreeModelFlags:
                """Expose this fixture as a hierarchical tree model."""
                return Gtk.TreeModelFlags(0)

            def get_tree_levels(self) -> list[str]:
                """Provide two hierarchy headings for parent and child labels."""
                return ["Name", "Related"]

            def get_iter(self, _path: tuple[int]) -> str:
                """Return the fictional root row."""
                return "parent"

            def get_iter_first(self) -> str:
                """Return the same root row through GTK's empty-safe API."""
                return "parent"

            def get_value(self, iter_: str, column: int) -> str:
                """Return the saved fixture cell value."""
                return self.rows[iter_][column]

            def get_handle_from_iter(self, iter_: str) -> str:
                """Mark each fictional row as a record rather than a group."""
                return iter_

            def iter_children(self, iter_: str) -> str | None:
                """Return the child row only for its parent."""
                return "child" if iter_ == "parent" else None

            def iter_next(self, _iter: str) -> None:
                """Expose one row per hierarchy level."""
                return None

        view: Any = SimpleNamespace(
            column_order=lambda: [(True, index, 100) for index in range(3)],
            COLUMNS=[
                ("Name", MARKUP, None),
                ("Date", MARKUP, None),
                ("Text", TEXT, None),
            ],
            model=TreeModel(),
        )
        view.write_node = lambda *args: ListView.write_node(view, *args)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "grouped.csv"
            ListView.write_tabbed_file(view, str(path), 0)
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
        self.assertEqual(
            rows,
            [
                ["Name", "Related", "Date", "Text"],
                ["Family & Home", "", "1 Jan 1900", "<literal> &amp;"],
                ["Family & Home", "Ada & Ben", "2 Feb 1900", "<child> &amp;"],
            ],
        )

    def test_empty_grouped_export_writes_headings_only(self) -> None:
        """Empty filtered trees create valid CSV and ODS headings-only files."""
        import csv
        import xml.etree.ElementTree as ET
        import zipfile

        from gramps.gui.views.listview import MARKUP, TEXT

        model = Gtk.TreeStore(str, str, str)
        model.get_tree_levels = lambda: ["Name", "Related"]
        self.assertIsNone(model.get_iter_first())
        self.assertEqual(model.iter_n_children(None), 0)
        view: Any = SimpleNamespace(
            column_order=lambda: [(True, index, 100) for index in range(3)],
            COLUMNS=[
                ("Name", MARKUP, None),
                ("Date", MARKUP, None),
                ("Text", TEXT, None),
            ],
            model=model,
        )

        with TemporaryDirectory() as directory:
            csv_path = Path(directory) / "empty.csv"
            ListView.write_tabbed_file(view, str(csv_path), 0)
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(
                    list(csv.reader(stream)), [["Name", "Related", "Date", "Text"]]
                )

            ods_path = Path(directory) / "empty.ods"
            ListView.write_tabbed_file(view, str(ods_path), 1)
            with zipfile.ZipFile(ods_path) as archive:
                content = ET.fromstring(archive.read("content.xml"))
            namespaces = {
                "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
                "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
            }
            rows = content.findall(".//table:table-row", namespaces)
            self.assertEqual(len(rows), 1)
            self.assertEqual(
                [
                    "".join(cell.findall("text:p", namespaces)[0].itertext())
                    for cell in rows[0].findall("table:table-cell", namespaces)
                ],
                ["Name", "Related", "Date", "Text"],
            )

    def test_csv_and_ods_abort_release_partial_resources(self) -> None:
        """CSV closes its partial output; ODS removes temporary parts, not destination."""
        from gramps.gen.utils.docgen import CSVTab, ODSTab

        with TemporaryDirectory() as directory:
            csv_path = Path(directory) / "partial.csv"
            csv = CSVTab(1)
            csv.open(str(csv_path))
            csv.start_row()
            csv.write_cell("Fictional partial content")
            csv.end_row()
            csv.abort()
            self.assertTrue(csv.f.closed)
            self.assertTrue(csv_path.exists())

            ods_path = Path(directory) / "partial.ods"
            ods = ODSTab(1)
            ods.open(str(ods_path))
            content_part = Path(ods.content_xml)
            ods.abort()
            self.assertFalse(content_part.exists())
            self.assertFalse(ods_path.exists())

    def test_successful_csv_and_ods_writers_still_finalize(self) -> None:
        """Normal CSV and ODS exports retain their content and close resources."""
        import csv
        import zipfile

        from gramps.gen.utils.docgen import CSVTab, ODSTab

        with TemporaryDirectory() as directory:
            csv_path = Path(directory) / "successful.csv"
            csv_writer = CSVTab(1)
            csv_writer.open(str(csv_path))
            csv_writer.start_page()
            csv_writer.start_row()
            csv_writer.write_cell("Fictional CSV cell")
            csv_writer.end_row()
            csv_writer.end_page()
            csv_writer.close()
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(list(csv.reader(stream)), [["Fictional CSV cell"]])

            ods_path = Path(directory) / "successful.ods"
            ods_writer = ODSTab(1)
            ods_writer.open(str(ods_path))
            ods_writer.start_page()
            ods_writer.start_row()
            ods_writer.write_cell("Fictional ODS cell")
            ods_writer.end_row()
            ods_writer.end_page()
            ods_writer.close()
            with zipfile.ZipFile(ods_path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("content.xml", archive.namelist())
                self.assertIn(
                    "Fictional ODS cell", archive.read("content.xml").decode("utf-8")
                )

    def test_failure_details_are_selectable_and_literal(self) -> None:
        """Failure guidance exposes copyable path and unescaped writer diagnostics."""
        error = OSError("permission denied: <fictional path>")
        with patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog:
            ListView._show_spreadsheet_export_error(
                "C:/fictional/output.csv", error, Mock()
            )
        details = (
            dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                0
            ]
        )
        self.assertTrue(details.get_selectable())
        self.assertIn("C:/fictional/output.csv", details.get_text())
        self.assertIn("may be incomplete", details.get_text())
        self.assertIn("<fictional path>", details.get_text())
        dialog.return_value.destroy.assert_called_once_with()


# -------------------------------------------------------------------------
# ListViewBatchDeleteRecoveryTest
# -------------------------------------------------------------------------
class ListViewBatchDeleteRecoveryTest(unittest.TestCase):
    """Keep database and progress state recoverable after batch deletion errors."""

    def _view(self, database: Any, removal: Any) -> Any:
        """Build a minimal list view with fictional database and UI state."""
        progress = Mock()
        uistate = SimpleNamespace(
            progress=progress,
            set_busy_cursor=Mock(),
            push_message=Mock(),
            pulse_progressbar=Mock(),
            window=Mock(),
        )
        return SimpleNamespace(
            dbstate=SimpleNamespace(db=database),
            uistate=uistate,
            remove_object_from_handle=Mock(side_effect=removal),
            _show_batch_delete_error=ListView._show_batch_delete_error,
        )

    def _dialog_text(self, dialog: Any) -> str:
        """Return the selectable diagnostic label text from a mocked dialog."""
        label = (
            dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                0
            ]
        )
        self.assertTrue(label.get_selectable())
        return label.get_text()

    def test_lookup_failure_aborts_and_restores_database_and_progress(self) -> None:
        """A failed lookup aborts the batch and restores signal and UI state."""
        database = Mock()
        error = HandleError("fictional second record disappeared")
        view = self._view(database, [None, error])

        with patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog:
            ListView.delete_multi_object_response(
                view,
                [("Person", "fictional-first"), ("Person", "fictional-second")],
            )

        database.transaction_begin.assert_called_once()
        database.transaction_abort.assert_called_once()
        database.transaction_commit.assert_not_called()
        database.disable_signals.assert_called_once()
        database.enable_signals.assert_called_once()
        database.request_rebuild.assert_not_called()
        self.assertEqual(view.remove_object_from_handle.call_count, 2)
        view.uistate.progress.hide.assert_called_once()
        view.uistate.set_busy_cursor.assert_has_calls([call(True), call(False)])
        text = self._dialog_text(dialog)
        self.assertIn("transaction was aborted", text)
        self.assertIn("fictional second record disappeared", text)

    def test_transaction_start_and_commit_fail_without_success_claim(self) -> None:
        """Startup and commit errors restore controls without asserting rollback."""
        for stage in ("transaction_begin", "transaction_commit"):
            with self.subTest(stage=stage):
                database = Mock()
                error = OSError(f"fictional {stage} failure")
                getattr(database, stage).side_effect = error
                view = self._view(database, [None])
                with patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog:
                    ListView.delete_multi_object_response(
                        view, [("Person", "fictional-person")]
                    )

                database.disable_signals.assert_called_once()
                database.enable_signals.assert_called_once()
                database.request_rebuild.assert_not_called()
                view.uistate.progress.hide.assert_called_once()
                view.uistate.set_busy_cursor.assert_has_calls([call(True), call(False)])
                text = self._dialog_text(dialog)
                self.assertIn("Deletion did not complete", text)
                self.assertIn(f"fictional {stage} failure", text)
                self.assertNotIn("transaction was aborted", text)

    def test_signal_cleanup_failure_keeps_original_delete_error_visible(self) -> None:
        """A cleanup failure is shown alongside, not instead of, lookup failure."""
        database = Mock()
        database.enable_signals.side_effect = OSError(
            "fictional signal restoration failure"
        )
        view = self._view(database, [HandleError("fictional lookup failure")])

        with patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog:
            ListView.delete_multi_object_response(
                view, [("Person", "fictional-person")]
            )

        database.transaction_abort.assert_called_once()
        database.enable_signals.assert_called_once()
        view.uistate.progress.hide.assert_called_once()
        view.uistate.set_busy_cursor.assert_has_calls([call(True), call(False)])
        text = self._dialog_text(dialog)
        self.assertIn("fictional lookup failure", text)
        self.assertIn("fictional signal restoration failure", text)
        self.assertIn("transaction was aborted", text)

    def test_success_keeps_undo_label_and_rebuilds_after_signal_restore(self) -> None:
        """Success retains its Undo description and refresh ordering."""
        database = Mock()
        transaction = MagicMock()
        transaction.__enter__.return_value = transaction
        transaction.__exit__.return_value = False
        view = self._view(database, [None, None])

        with (
            patch(
                "gramps.gui.views.listview.DbTxn", return_value=transaction
            ) as transaction_factory,
            patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog,
        ):
            ListView.delete_multi_object_response(
                view,
                [("Person", "fictional-first"), ("Person", "fictional-second")],
            )

        transaction_factory.assert_called_once_with("", database)
        transaction.set_description.assert_called_once_with("Multiple Selection Delete")
        self.assertLess(
            database.mock_calls.index(call.enable_signals()),
            database.mock_calls.index(call.request_rebuild()),
        )
        database.transaction_abort.assert_not_called()
        database.request_rebuild.assert_called_once()
        dialog.assert_not_called()
        view.uistate.progress.hide.assert_called_once()
        view.uistate.set_busy_cursor.assert_has_calls([call(True), call(False)])

    def test_rebuild_failure_reports_committed_deletion_and_cleans_progress(
        self,
    ) -> None:
        """A refresh failure reports committed data and leaves the UI responsive."""
        database = Mock()
        database.request_rebuild.side_effect = OSError(
            "fictional rebuild notification failure"
        )
        transaction = MagicMock()
        transaction.__enter__.return_value = transaction
        transaction.__exit__.return_value = False
        view = self._view(database, [None])

        with (
            patch("gramps.gui.views.listview.DbTxn", return_value=transaction),
            patch("gramps.gui.views.listview.Gtk.MessageDialog") as dialog,
        ):
            ListView.delete_multi_object_response(
                view, [("Person", "fictional-person")]
            )

        transaction.set_description.assert_called_once_with("Multiple Selection Delete")
        database.enable_signals.assert_called_once()
        database.request_rebuild.assert_called_once()
        view.uistate.progress.hide.assert_called_once()
        view.uistate.set_busy_cursor.assert_has_calls([call(True), call(False)])
        text = self._dialog_text(dialog)
        self.assertIn("records were deleted", text)
        self.assertIn("could not be refreshed", text)
        self.assertIn("fictional rebuild notification failure", text)


# -------------------------------------------------------------------------
# MultiSelectDialogCancellationTest
# -------------------------------------------------------------------------
class MultiSelectDialogCancellationTest(unittest.TestCase):
    """Make cancellation safe across keyboard and window-close responses."""

    def _builder(self, responses: list[int]) -> tuple[Any, Any, dict[str, Any]]:
        """Create a fictional Glade dialog whose responses are deterministic."""
        from gramps.gui.dialog import MultiSelectDialog

        top = Mock()
        top.run.side_effect = responses
        widgets = {
            "label6": Mock(),
            "label5": Mock(),
            "apply_to_rest": Mock(),
            "button183": Mock(),
        }
        builder = Mock(toplevel=top)
        builder.get_object.side_effect = widgets.__getitem__
        return MultiSelectDialog, builder, widgets

    def _run_dialog(
        self,
        responses: list[int],
        items: list[str],
        *,
        checked: bool = False,
        parent: Any = None,
        cancel_func: Any = None,
        yes_func: Any = None,
        multi_yes_func: Any = None,
    ) -> tuple[Any, Any, Any, Any]:
        """Run the dialog with mocked GTK widgets and return its observable state."""
        MultiSelectDialog, builder, widgets = self._builder(responses)
        top = builder.toplevel
        widgets["apply_to_rest"].get_active.return_value = checked
        callbacks: dict[str, Callable[..., Any]] = {}
        top.connect.side_effect = lambda signal, callback: callbacks.__setitem__(
            signal, callback
        )
        if parent is not None:
            parent.get_modal.return_value = True
        with (
            patch("gramps.gui.dialog.Glade", return_value=builder),
            patch("gramps.gui.dialog.WarningDialog") as warning,
        ):
            MultiSelectDialog(
                str,
                str,
                items,
                lambda item: item,
                cancel_func=cancel_func,
                yes_func=yes_func,
                multi_yes_func=multi_yes_func,
                parent=parent,
            )
        return top, widgets, callbacks, warning

    def test_enter_uses_cancel_and_escape_and_window_close_cancel_once(self) -> None:
        """Default Enter, Escape and closing each cancel without reopening a prompt."""
        from gramps.gui.dialog import Gtk

        for key_response in ("enter", "close"):
            with self.subTest(response=key_response):
                cancel = Mock()
                responses = [
                    Gtk.ResponseType.DELETE_EVENT if key_response == "close" else 1
                ]
                top, widgets, _callbacks, warning = self._run_dialog(
                    responses, ["A", "B"], cancel_func=cancel
                )
                self.assertEqual(top.run.call_count, 1)
                top.set_default_response.assert_called_once_with(1)
                widgets["button183"].grab_focus.assert_called_once_with()
                cancel.assert_called_once_with("A", parent=top)
                warning.assert_not_called()
                top.destroy.assert_called_once_with()

    def test_native_dialog_layout_uses_cancel_as_default(self) -> None:
        """The shipped Glade dialog parses with Cancel as its default widget."""
        builder = Gtk.Builder()
        glade_path = Path(__file__).parents[1] / "glade" / "dialog.glade"
        builder.add_from_file(str(glade_path))
        dialog = builder.get_object("multiselectdialog")
        cancel = builder.get_object("button183")
        yes = builder.get_object("button185")
        self.assertIs(dialog.get_default_widget(), cancel)
        self.assertNotEqual(dialog.get_default_widget(), yes)

    def test_record_headings_render_literal_identifiers_once_in_gtk(self) -> None:
        """Custom markup-like types, IDs, Unicode and entities remain literal."""
        from gramps.gui.dialog import Gtk, MultiSelectDialog

        top = Mock()
        widgets = {
            "label6": Gtk.Label(),
            "label5": Gtk.Label(),
            "apply_to_rest": Mock(),
            "button183": Mock(),
        }
        widgets["apply_to_rest"].get_active.return_value = False
        builder = Mock(toplevel=top)
        builder.get_object.side_effect = widgets.__getitem__
        headings = {
            "A": "<b>Review</b> & follow-up — Åsa &amp; E<42>&",
            "B": "Witness <Review> & notes — Émile E<43>&",
        }
        responses = iter([2, 1])
        displayed_headings = []

        def record_heading_then_respond() -> int:
            """Record the displayed heading text, then return the next response."""
            displayed_headings.append(widgets["label6"].get_text())
            return next(responses)

        top.run.side_effect = record_heading_then_respond
        yes = Mock()
        no = Mock()
        cancel = Mock()

        with patch("gramps.gui.dialog.Glade", return_value=builder):
            MultiSelectDialog(
                lambda item: headings[item],
                str,
                ["A", "B"],
                lambda item: item,
                yes_func=yes,
                no_func=no,
                cancel_func=cancel,
            )

        self.assertEqual(displayed_headings, [headings["A"], headings["B"]])
        self.assertEqual(widgets["label6"].get_text(), headings["B"])
        self.assertEqual(
            top.set_title.call_args_list,
            [call(f"{headings['A']} - Gramps"), call(f"{headings['B']} - Gramps")],
        )
        no.assert_called_once_with("A", parent=top)
        cancel.assert_called_once_with("B", parent=top)
        yes.assert_not_called()

    def test_escape_triggers_cancel_response(self) -> None:
        """Escape is explicitly routed to the existing Cancel button response."""
        callbacks: dict[str, Any] = {}
        cancel = Mock()
        MultiSelectDialog, builder, widgets = self._builder([1])
        top = builder.toplevel
        top.connect.side_effect = lambda signal, callback: callbacks.__setitem__(
            signal, callback
        )
        top.run.side_effect = lambda: (
            callbacks["key-press-event"](top, SimpleNamespace(keyval=Gdk.KEY_Escape)),
            1,
        )[-1]
        widgets["apply_to_rest"].get_active.return_value = False
        with patch("gramps.gui.dialog.Glade", return_value=builder):
            MultiSelectDialog(str, str, ["A"], str, cancel_func=cancel)
        top.response.assert_called_once_with(1)
        cancel.assert_called_once_with("A", parent=top)
        self.assertEqual(top.run.call_count, 1)

    def test_dismissing_second_item_stops_without_reversing_first_action(self) -> None:
        """Closing item B cancels B and C after the accepted A callback only."""
        from gramps.gui.dialog import Gtk

        parent = Mock()
        yes = Mock()
        cancel = Mock()
        MultiSelectDialog, builder, widgets = self._builder(
            [3, Gtk.ResponseType.DELETE_EVENT]
        )
        top = builder.toplevel
        widgets["apply_to_rest"].get_active.return_value = False
        with (
            patch("gramps.gui.dialog.Glade", return_value=builder),
            patch("gramps.gui.dialog.WarningDialog") as warning,
        ):
            MultiSelectDialog(
                str,
                str,
                ["A", "B", "C"],
                str,
                yes_func=yes,
                cancel_func=cancel,
                parent=parent,
            )
        yes.assert_called_once_with("A", parent=top)
        cancel.assert_called_once_with("B", parent=top)
        self.assertEqual(top.run.call_count, 2)
        warning.assert_not_called()
        parent.set_modal.assert_has_calls([call(False), call(True)])
        top.destroy.assert_called_once_with()

    def test_apply_to_rest_cancel_stays_cancel_and_explicit_yes_is_preserved(
        self,
    ) -> None:
        """The checkbox cannot turn dismissal into Yes, while explicit Yes batches."""
        from gramps.gui.dialog import Gtk

        cancel = Mock()
        yes = Mock()
        multi_yes = Mock()
        top, _widgets, _callbacks, warning = self._run_dialog(
            [Gtk.ResponseType.DELETE_EVENT],
            ["A", "B"],
            checked=True,
            cancel_func=cancel,
            yes_func=yes,
            multi_yes_func=multi_yes,
        )
        cancel.assert_called_once_with("A", parent=top)
        yes.assert_not_called()
        multi_yes.assert_not_called()
        warning.assert_not_called()

        cancel.reset_mock()
        yes.reset_mock()
        multi_yes.reset_mock()
        top, _widgets, _callbacks, _warning = self._run_dialog(
            [3],
            ["A", "B", "C"],
            checked=True,
            cancel_func=cancel,
            yes_func=yes,
            multi_yes_func=multi_yes,
        )
        multi_yes.assert_called_once_with(["A", "B", "C"], parent=top)
        yes.assert_not_called()
        cancel.assert_not_called()


# -------------------------------------------------------------------------
# IntegrationStatusTest
# -------------------------------------------------------------------------
class IntegrationStatusTest(unittest.TestCase):
    """Render account state without network activity or credential inspection."""

    def test_account_label_uses_only_verified_current_user(self) -> None:
        """Unknown identity remains explicit and provider text is never markup."""
        session = SimpleNamespace(
            logged=True, username="unverified@example.invalid", account_identity=None
        )
        with patch(
            "gramps.gui.integrationstatus.get_active_session", return_value=session
        ):
            self.assertIn("identity not verified", familysearch_account())
            self.assertNotIn(session.username, familysearch_account())
            session.account_identity = fs_core.AccountIdentity(
                "https://api.example.invalid", "cis.FICTIONAL", "<Researcher & family>"
            )
            label = familysearch_account()
            self.assertIn("<Researcher & family>", label)
            self.assertIn("cis.FICTIONAL", label)
            session.logged = False
            self.assertEqual(familysearch_account(), "Not signed in")

    def test_disabled_integration_still_allows_signout(self) -> None:
        """Disabled capability and retained account credentials are separate states."""
        with (
            patch("gramps.gui.integrationstatus.config.get", return_value=False),
            patch(
                "gramps.gui.integrationstatus.get_active_session",
                return_value=SimpleNamespace(logged=True),
            ),
        ):
            self.assertTrue(familysearch_status()[1])
            database = Mock()
            database.db.readonly = False
            self.assertIsNone(
                open_familysearch_comparison(database, Mock(), PersonHandle("person"))
            )
            database.db.get_person_from_handle.assert_not_called()

    def _comparison_state(self, person: Any) -> tuple[Any, Any, Any]:
        """Create an isolated open-tree target for comparison guard tests."""
        database = Mock()
        database.readonly = False
        database.get_person_from_handle.return_value = person
        dbstate = Mock()
        dbstate.is_open.return_value = True
        dbstate.db = database
        return dbstate, database, person

    def test_comparison_rejects_tree_change_before_session_acquisition(self) -> None:
        """A same-handle person in another tree cannot acquire a provider session."""
        dbstate, old_database, _person = self._comparison_state(object())
        dbstate.db = Mock()
        stale = Mock()
        with (
            patch("gramps.gui.integrationstatus.config.get", return_value=True),
            patch(
                "gramps.gui.integrationstatus.familysearch_status",
                return_value=("Connected", True),
            ),
            patch("gramps.gui.fs.manager.get_session") as get_session,
            patch("gramps.gui.fs.actions.compare_person") as compare,
        ):
            result = open_familysearch_comparison(
                dbstate,
                Mock(),
                PersonHandle("fictional-person"),
                expected_database=old_database,
                expected_fsid="FS-1",
                on_stale=stale,
            )
        self.assertIsNone(result)
        stale.assert_called_once_with()
        get_session.assert_not_called()
        compare.assert_not_called()

    def test_comparison_rejects_changed_or_removed_provider_link(self) -> None:
        """Changed profiles and deleted people are rejected before session work."""
        for person, linked_id in ((object(), "FS-NEW"), (None, "FS-1")):
            with self.subTest(linked_id=linked_id):
                dbstate, database, _person = self._comparison_state(person)
                stale = Mock()
                with (
                    patch(
                        "gramps.gui.integrationstatus.get_fsftid",
                        return_value=linked_id,
                    ),
                    patch("gramps.gui.integrationstatus.config.get", return_value=True),
                    patch(
                        "gramps.gui.integrationstatus.familysearch_status",
                        return_value=("Connected", True),
                    ),
                    patch("gramps.gui.fs.manager.get_session") as get_session,
                    patch("gramps.gui.fs.actions.compare_person") as compare,
                ):
                    result = open_familysearch_comparison(
                        dbstate,
                        Mock(),
                        PersonHandle("fictional-person"),
                        expected_database=database,
                        expected_fsid="FS-1",
                        on_stale=stale,
                    )
                self.assertIsNone(result)
                stale.assert_called_once_with()
                get_session.assert_not_called()
                compare.assert_not_called()

    def test_comparison_rejects_deleted_handle_before_session_acquisition(self) -> None:
        """A handle that disappears from its captured tree cannot launch login."""
        dbstate, database, _person = self._comparison_state(None)
        stale = Mock()
        with (
            patch("gramps.gui.integrationstatus.config.get", return_value=True),
            patch(
                "gramps.gui.integrationstatus.familysearch_status",
                return_value=("Connected", True),
            ),
            patch("gramps.gui.fs.manager.get_session") as get_session,
            patch("gramps.gui.fs.actions.compare_person") as compare,
        ):
            result = open_familysearch_comparison(
                dbstate,
                Mock(),
                PersonHandle("fictional-person"),
                expected_database=database,
                expected_fsid="FS-1",
                on_stale=stale,
            )
        self.assertIsNone(result)
        stale.assert_called_once_with()
        get_session.assert_not_called()
        compare.assert_not_called()

    def test_comparison_rechecks_tree_after_session_acquisition(self) -> None:
        """A tree switch during session lookup stops before comparison dispatch."""
        dbstate, database, _person = self._comparison_state(object())
        replacement = Mock()
        stale = Mock()
        session = SimpleNamespace(logged=True)

        def acquire_session(*_args: Any) -> Any:
            dbstate.db = replacement
            return session

        with (
            patch("gramps.gui.integrationstatus.get_fsftid", return_value="FS-1"),
            patch("gramps.gui.integrationstatus.config.get", return_value=True),
            patch(
                "gramps.gui.integrationstatus.familysearch_status",
                return_value=("Connected", True),
            ),
            patch("gramps.gui.fs.manager.get_session", side_effect=acquire_session),
            patch("gramps.gui.fs.actions.compare_person") as compare,
        ):
            result = open_familysearch_comparison(
                dbstate,
                Mock(),
                PersonHandle("fictional-person"),
                expected_database=database,
                expected_fsid="FS-1",
                on_stale=stale,
            )
        self.assertIsNone(result)
        stale.assert_called_once_with()
        compare.assert_not_called()

    def test_comparison_rechecks_provider_profile_after_session_acquisition(
        self,
    ) -> None:
        """A relink during session lookup cannot compare the replacement profile."""
        dbstate, database, _person = self._comparison_state(object())
        stale = Mock()
        session = SimpleNamespace(logged=True)
        with (
            patch(
                "gramps.gui.integrationstatus.get_fsftid",
                side_effect=("FS-1", "FS-2"),
            ),
            patch("gramps.gui.integrationstatus.config.get", return_value=True),
            patch(
                "gramps.gui.integrationstatus.familysearch_status",
                return_value=("Connected", True),
            ),
            patch("gramps.gui.fs.manager.get_session", return_value=session),
            patch("gramps.gui.fs.actions.compare_person") as compare,
        ):
            result = open_familysearch_comparison(
                dbstate,
                Mock(),
                PersonHandle("fictional-person"),
                expected_database=database,
                expected_fsid="FS-1",
                on_stale=stale,
            )
        self.assertIsNone(result)
        stale.assert_called_once_with()
        compare.assert_not_called()

    def test_comparison_dispatches_unchanged_target_once_when_returning_none(
        self,
    ) -> None:
        """Native comparison returning None still means it was dispatched once."""
        dbstate, database, person = self._comparison_state(object())
        session = SimpleNamespace(logged=True)
        uistate = Mock()
        with (
            patch("gramps.gui.integrationstatus.get_fsftid", return_value="FS-1"),
            patch("gramps.gui.integrationstatus.config.get", return_value=True),
            patch(
                "gramps.gui.integrationstatus.familysearch_status",
                return_value=("Connected", True),
            ),
            patch("gramps.gui.fs.manager.get_session", return_value=session),
            patch("gramps.gui.fs.actions.compare_person", return_value=None) as compare,
        ):
            result = open_familysearch_comparison(
                dbstate,
                uistate,
                PersonHandle("fictional-person"),
                expected_database=database,
                expected_fsid="FS-1",
            )
        self.assertIsNone(result)
        compare.assert_called_once_with(
            dbstate, uistate, [], person, session, uistate.window, editor=None
        )

    def test_stale_comparison_status_ignores_detached_label(self) -> None:
        """A destroyed status label is never updated by a retained callback."""
        box = Gtk.Box()
        label = comparison_status_label()
        box.pack_start(label, False, False, 0)
        show_stale_comparison(label)
        self.assertIn("comparison target changed", label.get_text())
        box.remove(label)
        label.set_text("")
        show_stale_comparison(label)
        self.assertEqual(label.get_text(), "")

    def test_absent_and_unverified_sessions(self) -> None:
        """An absent or unverified session is never described as connected."""
        with patch("gramps.gui.integrationstatus.config.get", return_value=True):
            with patch(
                "gramps.gui.integrationstatus.get_active_session", return_value=None
            ):
                self.assertFalse(familysearch_status()[1])
            with patch(
                "gramps.gui.integrationstatus.get_active_session",
                return_value=SimpleNamespace(logged=True, connected=False),
            ):
                self.assertIn("not verified", familysearch_status()[0])

    def test_logout_detaches_credentials_before_network_work(self) -> None:
        """Local sign-out completes before revocation and cannot clear a later login."""
        from gramps.gen.fs.session import Session
        from gramps.gen.fs.fs_import import deserializer

        session = Mock()
        session.authorization_epoch = 0
        session.foundation_base_url = "https://example.invalid"
        session.foundation_access_code = "fictional-code"
        session.foundation_session_token = "fictional-session"
        session.foundation_login_id = "fictional-login"
        session._profile.env = "beta"
        session.verify = True
        session._foundation_url.return_value = "https://example.invalid/logout"
        session._foundation_headers.return_value = {
            "Authorization": "fictional-session"
        }
        deserializer.Person.index["TEST-LOGOUT"] = deserializer.Person()
        with patch("gramps.gen.fs.session.requests.post") as post:
            request = Session.begin_logout(session)
            post.assert_not_called()
            self.assertIsNone(session.access_token)
            self.assertEqual(session.foundation_session_token, "")
            self.assertFalse(session.connected)
            self.assertEqual(session.authorization_epoch, 1)
            self.assertNotIn("TEST-LOGOUT", deserializer.Person.index)
            session.access_token = "new-fictional-login"
            post.return_value.status_code = 204
            assert request is not None
            self.assertTrue(request.revoke())
            self.assertEqual(session.access_token, "new-fictional-login")
            self.assertEqual(post.call_args.kwargs["timeout"], (5, 15))
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertNotIn("fictional-session", repr(request))

    def test_logout_timeout_is_not_reported_as_revocation_success(self) -> None:
        """A network timeout preserves the distinction between local and remote logout."""
        import requests
        from gramps.gen.fs.session import LogoutRequest

        request = LogoutRequest("https://example.invalid/logout", {}, {}, True)
        with patch("gramps.gen.fs.session.requests.post", side_effect=requests.Timeout):
            self.assertFalse(request.revoke())


if __name__ == "__main__":
    unittest.main()
