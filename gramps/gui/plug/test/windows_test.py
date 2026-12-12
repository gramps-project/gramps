#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Eduard Ralph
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

"""Unit test for ``AddonManager.install_addon`` — Mantis 13736.

Mantis 0013736: when an addon's project (under
Edit → Preferences → Addon Manager → Projects) targets a different
Gramps major.minor than the running Gramps (e.g. a 5.2 project carried
over from a pre-6.0 ``gramps.ini``), ``reg_plugins`` rejects the addon
on the ``valid_plugin_version`` check and ``self.__preg.get_plugin``
returns ``None`` in ``install_addon``. The pre-fix dialog said only
"The addon will be unavailable in your current configuration" — no
addon name, no hint at the target-version mismatch as the likely cause.

This test asserts the post-fix dialog includes:

1. The actual ``addon_id`` that failed, so the user knows which one.
2. The running Gramps ``major_version`` so they can compare against
   the project URL.
3. A pointer at ``Edit → Preferences → Addon Manager → Projects`` —
   where the user actually fixes the mismatch.

The test runs headless via ``__new__``-bypass on ``AddonManager``,
patches ``OkDialog`` in the module so the dialog text is captured
instead of rendered, and stubs the plugin manager / registry so the
``pdata is None`` failure branch is forced deterministically.
"""

from __future__ import annotations

import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, Mock, call, patch

# Pin GTK 3 BEFORE any gramps.gui import; the widgets module chain
# expects Gtk 3 enums (Gtk.IconSize.MENU etc.) and otherwise hits a
# version-mismatch import error.
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")  # noqa: E402

from gi.repository import Gtk  # noqa: E402

from gramps.gui.plug import _windows as plug_windows  # noqa: E402
from gramps.gui.plug._windows import AddonManager, AddonRow, GetAddons  # noqa: E402


# -----------------------------------------------------------
#
# AddonManagerInstallAddonFailureDialogTest
#
# -----------------------------------------------------------
class AddonManagerInstallAddonFailureDialogTest(unittest.TestCase):
    """Regression test for Mantis 13736 — failure-dialog content."""

    def _make_addon_manager(self) -> AddonManager:
        """Construct an ``AddonManager`` via ``__new__`` (bypass
        ``__init__`` which builds the live Gtk dialog tree). The
        ``install_addon`` method only reads a handful of attributes;
        wire those, leave the rest unset.

        The pmgr/preg attributes are name-mangled (defined inside
        ``AddonManager.__init__`` as ``self.__pmgr`` / ``self.__preg``).
        mypy can't see them as class attributes when set via __new__
        bypass, hence the targeted ``attr-defined`` ignores — the same
        pattern other gramps GUI tests use for ``__new__``-built fixtures.
        """
        am = AddonManager.__new__(AddonManager)
        am._AddonManager__pmgr = MagicMock()  # type: ignore[attr-defined]
        am._AddonManager__preg = MagicMock()  # type: ignore[attr-defined]
        # ``install_addon`` passes ``self.dbstate`` / ``self.uistate``
        # as positional args to ``pmgr.reg_plugins``; pmgr is mocked but
        # the attribute access itself still has to resolve.
        am.dbstate = MagicMock()
        am.uistate = MagicMock()
        # ``self.window`` is passed as ``parent=`` to ``OkDialog``;
        # the patched OkDialog ignores it. Any object works.
        am.window = MagicMock()
        return am

    def test_failure_dialog_names_the_addon_and_points_at_projects(self) -> None:
        """When ``reg_plugins`` rejects an addon (``get_plugin`` returns
        ``None``), the dialog must include the addon id, the running
        Gramps major.minor, and a Projects-panel pointer.
        """
        am = self._make_addon_manager()
        am._AddonManager__preg.get_plugin.return_value = None  # type: ignore[attr-defined]

        addon_id = "SomeFifty2EraAddon"
        with patch.object(plug_windows, "OkDialog") as mock_dialog:
            result = am.install_addon(addon_id)

        self.assertFalse(result)
        mock_dialog.assert_called_once()
        # OkDialog(title, message, parent=...) -- args are positional.
        title = mock_dialog.call_args.args[0]
        message = mock_dialog.call_args.args[1]
        self.assertEqual(title, "Addon Registration Failed")

        # 1. The addon's id appears in the message.
        self.assertIn(
            addon_id,
            message,
            f"failure dialog message should name the addon ({addon_id!r}); "
            f"got: {message!r}",
        )

        # 2. The running Gramps major.minor appears in the message.
        self.assertIn(
            plug_windows.major_version,
            message,
            f"failure dialog message should include the running Gramps "
            f"version ({plug_windows.major_version!r}); got: {message!r}",
        )

        # 3. Points the user at the Projects panel (substring match
        #    on "Projects" — the localized arrow / preferences path
        #    around it varies but the panel name doesn't).
        self.assertIn(
            "Projects",
            message,
            "failure dialog message should point the user at the "
            "Addon Manager Projects panel where the mismatch is fixed; "
            f"got: {message!r}",
        )

    def test_failure_dialog_not_shown_on_success(self) -> None:
        """Sanity check that the dialog is NOT raised when the addon
        does register (``get_plugin`` returns a non-None pdata).
        """
        am = self._make_addon_manager()
        am._AddonManager__preg.get_plugin.return_value = MagicMock()  # type: ignore[attr-defined]

        with patch.object(plug_windows, "OkDialog") as mock_dialog:
            result = am.install_addon("SomeWorkingAddon")

        self.assertTrue(result)
        mock_dialog.assert_not_called()
        am._AddonManager__pmgr.load_plugin.assert_called_once()  # type: ignore[attr-defined]
        am._AddonManager__pmgr.emit.assert_called_with("plugins-reloaded")  # type: ignore[attr-defined]


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class AddonManagerAccessibilityTest(unittest.TestCase):
    """Filter controls keep distinct accessible purposes and values."""

    def test_local_preview_is_selectable_and_owned_by_its_request(self) -> None:
        """A delayed review may not overwrite a newer one or update a closed window."""
        status = plug_windows.PluginStatus.__new__(plug_windows.PluginStatus)
        page = status._archive_page()
        self.addCleanup(page.destroy)
        token = status._archive_request = object()
        reading = plug_windows.AddonArchiveReview(
            "Fictional.zip", "a" * 64, 3, (), ("<example>\n.txt",)
        )
        self.assertFalse(status.cb_archive_read(object(), reading))
        buffer = status._archive_text.get_buffer()
        self.assertEqual(buffer.get_char_count(), 0)
        self.assertFalse(status.cb_archive_read(token, reading))
        result = buffer.get_text(*buffer.get_bounds(), True)
        self.assertIn("a" * 64, result)
        self.assertIn("<example>\\n.txt", result)
        self.assertFalse(status._archive_text.get_editable())
        self.assertTrue(status._archive_text.get_cursor_visible())
        self.assertIn("No add-on registration", status._archive_status.get_text())
        status._archive_request = token
        status._status_retired = True
        self.assertFalse(status.cb_archive_read(token, None))
        self.assertIn("No add-on registration", status._archive_status.get_text())

    def test_search_mnemonic_and_filter_names_preserve_selected_values(self) -> None:
        """Search mnemonic focuses its entry without resetting any filter."""
        manager = AddonManager.__new__(AddonManager)
        manager.addon_combo = Gtk.ComboBoxText()
        manager.addon_combo.append_text("All addons")
        manager.addon_combo.append_text("Installed")
        manager.addon_combo.set_active(1)
        manager.project_combo = Gtk.ComboBoxText()
        manager.project_combo.append_text("Fictional project")
        manager.project_combo.set_active(0)
        manager.type_combo = Gtk.ComboBoxText()
        manager.type_combo.append_text("Fictional type")
        manager.type_combo.set_active(0)
        manager.audience_combo = Gtk.ComboBoxText()
        manager.audience_combo.append_text("Fictional audience")
        manager.audience_combo.set_active(0)
        manager.status_combo = Gtk.ComboBoxText()
        manager.status_combo.append_text("Fictional status")
        manager.status_combo.set_active(0)
        controls = (
            manager.addon_combo,
            manager.project_combo,
            manager.type_combo,
            manager.audience_combo,
            manager.status_combo,
        )
        values_before = [control.get_active() for control in controls]

        row = manager._create_search_control()
        manager._set_filter_accessible_names()
        window = Gtk.Window()
        window.add(row)
        window.show_all()
        self.addCleanup(window.destroy)

        self.assertIs(manager.search_label.get_mnemonic_widget(), manager.search)
        self.assertEqual(manager.search.get_accessible().get_name(), "Search add-ons")
        self.assertTrue(manager.search_label.mnemonic_activate(False))
        self.assertIs(window.get_focus(), manager.search)
        self.assertEqual(
            [control.get_accessible().get_name() for control in controls],
            [
                "Installation state",
                "Project",
                "Add-on type",
                "Audience",
                "Development status",
            ],
        )
        self.assertEqual([control.get_active() for control in controls], values_before)
        manager.addon_combo.set_active(0)
        manager.project_combo.set_active(-1)
        self.assertEqual(
            [control.get_accessible().get_name() for control in controls],
            [
                "Installation state",
                "Project",
                "Add-on type",
                "Audience",
                "Development status",
            ],
        )


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class AddonManagerVersionOrderingTest(unittest.TestCase):
    """Updates reflect numeric catalogue ordering without hiding old entries."""

    def make_addon(self, installed: str, catalogue: str) -> dict:
        """Create a fictional local catalogue entry without network metadata."""
        return {
            "i": "fictional.addon",
            "n": "Fictional add-on",
            "_p": "Fictional project",
            "t": next(iter(plug_windows.PTYPE_STR)),
            "a": next(iter(plug_windows.AUDIENCETEXT)),
            "s": next(iter(plug_windows.STATUSTEXT)),
            "v": catalogue,
            "_v": installed,
            "d": "Fictional description",
            "h": "",
        }

    def make_manager(self, filter_name: str) -> AddonManager:
        """Prepare filter controls with all non-version restrictions disabled."""
        manager = AddonManager.__new__(AddonManager)
        manager.search = SimpleNamespace(get_text=lambda: "")
        manager.addon_combo = SimpleNamespace(get_active_text=lambda: filter_name)
        manager.project_combo = SimpleNamespace(
            get_active_text=lambda: plug_windows._("All projects")
        )
        for attribute in ("type_combo", "audience_combo", "status_combo"):
            setattr(
                manager,
                attribute,
                SimpleNamespace(
                    get_active_iter=lambda: 0,
                    get_model=lambda: SimpleNamespace(get_value=lambda _iter, _col: -1),
                ),
            )
        return manager

    def row_buttons(self, addon: dict) -> list[str]:
        """Build the real add-on row and return its visible button labels."""
        manager = MagicMock()
        manager._addon_recovery = {}
        row = AddonRow(
            manager,
            addon,
            SimpleNamespace(check_addon=lambda *_args, **_kwargs: True),
            Mock(),
        )
        button_box = row.vbox.get_children()[-1]
        return [child.get_label() for child in button_box.get_children()]

    def test_update_button_and_filter_follow_numeric_version_order(self) -> None:
        """Newer catalogue versions update; older/equivalent versions do not."""
        newer = self.make_addon("1.9.0", "1.10.0")
        older = self.make_addon("2.0.0", "1.9.0")
        equivalent = self.make_addon("1.2", "1.2.0")

        self.assertIn("Update", self.row_buttons(newer))
        self.assertNotIn("Update", self.row_buttons(older))
        self.assertNotIn("Update", self.row_buttons(equivalent))
        update_manager = self.make_manager(plug_windows._("Updates"))
        all_manager = self.make_manager(plug_windows._("All addons"))
        installed_manager = self.make_manager(plug_windows._("Installed"))
        self.assertTrue(update_manager.cb_filter_addon(SimpleNamespace(addon=newer)))
        self.assertFalse(update_manager.cb_filter_addon(SimpleNamespace(addon=older)))
        self.assertFalse(
            update_manager.cb_filter_addon(SimpleNamespace(addon=equivalent))
        )
        self.assertTrue(all_manager.cb_filter_addon(SimpleNamespace(addon=older)))
        self.assertTrue(installed_manager.cb_filter_addon(SimpleNamespace(addon=older)))


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class AddonUpdateFailureTest(unittest.TestCase):
    """Update actions delegate to the manager pipeline, which retains recovery."""

    def make_addon_row(self) -> tuple[AddonRow, MagicMock]:
        """Create a fictional installed add-on row with a newer catalogue version."""
        addon = {
            "i": "fictional.addon",
            "n": "Fictional add-on",
            "_p": "Fictional project",
            "t": next(iter(plug_windows.PTYPE_STR)),
            "a": next(iter(plug_windows.AUDIENCETEXT)),
            "s": next(iter(plug_windows.STATUSTEXT)),
            "v": "2.0.0",
            "_v": "1.0.0",
            "_u": "https://example.invalid/addons",
            "z": "fictional.zip",
            "d": "Fictional description",
            "h": "",
        }
        manager = MagicMock()
        manager._addon_recovery = {}
        row = AddonRow(
            manager,
            addon,
            SimpleNamespace(check_addon=lambda *_args, **_kwargs: True),
            Gtk.Window(),
        )
        self.addCleanup(row.window.destroy)
        return row, manager

    def test_update_delegates_to_manager_operation(self) -> None:
        """The row starts one manager update and downloads nothing itself."""
        row, manager = self.make_addon_row()
        with patch.object(plug_windows, "load_addon_file") as load:
            row.cb_update(None, row.addon)

        manager.run_addon_operation.assert_called_once_with(row.addon, update=True)
        load.assert_not_called()
        manager.update_addon.assert_not_called()
        manager.refresh.assert_not_called()

    def test_retry_delegates_retained_attempt(self) -> None:
        """Retry repeats the exact retained selection after a failure."""
        row, manager = self.make_addon_row()
        captured = dict(row.addon)
        identity = plug_windows._addon_source_identity(row.addon)
        manager._addon_recovery = {identity: (captured, True)}
        row.update_recovery()
        self.assertTrue(row.retry.get_visible())

        row.cb_retry(None, row.addon)

        manager.run_addon_operation.assert_called_once_with(captured, True)

    def make_operation_manager(self) -> AddonManager:
        """Create the minimum real GTK controls used by ``run_addon_operation``."""
        manager = AddonManager.__new__(AddonManager)
        manager.lb = Gtk.ListBox()
        manager.window = Gtk.Window()
        manager.operation_details = Gtk.TextView()
        manager.operation_expander = Gtk.Expander()
        manager.operation_retry = Gtk.Button()
        manager._addon_window_open = True
        manager._addon_refresh_request = None
        manager._addon_operation = None
        manager._addon_attempt = None
        manager._addon_completed = {}
        manager._addon_recovery = {}
        manager._addon_files_attempted = False
        manager._addon_stage = ""
        manager._AddonManager__pmgr = MagicMock()  # type: ignore[attr-defined]
        self.addCleanup(manager.window.destroy)
        return manager

    def test_manager_failure_retains_recovery_and_details(self) -> None:
        """A pipeline failure stops with details and an explicit retry retained."""
        manager = self.make_operation_manager()
        addon = self.make_addon_row()[0].addon
        dialog = MagicMock()
        manager.execute_addon = MagicMock(  # type: ignore[method-assign]
            side_effect=RuntimeError("Fictional loader exception")
        )
        with patch.object(
            plug_windows, "_create_addon_error_dialog", return_value=dialog
        ) as show_error:
            manager.run_addon_operation(addon, update=True)

        identity = plug_windows._addon_source_identity(addon)
        self.assertIn(identity, manager._addon_recovery)
        self.assertIsNotNone(manager._addon_attempt)
        buffer = manager.operation_details.get_buffer()
        details = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        self.assertIn("Fictional loader exception", details)
        self.assertIn("explicitly choose Retry", details)
        self.assertTrue(manager.operation_retry.get_sensitive())
        show_error.assert_called_once()
        self.assertIn("Fictional add-on", show_error.call_args.args[2])
        dialog.run.assert_called_once()
        dialog.destroy.assert_called_once()

    def test_manager_success_clears_recovery_then_refreshes(self) -> None:
        """A successful operation clears recovery and refreshes through the manager."""
        manager = self.make_operation_manager()
        addon = self.make_addon_row()[0].addon
        identity = plug_windows._addon_source_identity(addon)
        manager._addon_recovery = {identity: (dict(addon), True)}

        def succeed(_captured, _token, _report) -> None:
            manager._addon_files_attempted = True

        manager.execute_addon = MagicMock(side_effect=succeed)  # type: ignore[method-assign]
        manager.refresh = MagicMock()  # type: ignore[method-assign]
        manager.run_addon_operation(addon, update=True)

        self.assertNotIn(identity, manager._addon_recovery)
        self.assertIsNone(manager._addon_attempt)
        self.assertFalse(manager.operation_retry.get_sensitive())
        manager._AddonManager__pmgr.emit.assert_called_once_with(  # type: ignore[attr-defined]
            "plugins-reloaded"
        )
        manager.refresh.assert_called_once_with()

    def test_failure_dialog_marks_message_labels_selectable(self) -> None:
        """The real GTK error dialog exposes copyable failure details."""
        dialog = plug_windows._create_addon_error_dialog(
            None, "Fictional title", "Fictional add-on", "Fictional diagnostic"
        )
        try:
            labels = [
                child
                for child in dialog.get_message_area().get_children()
                if isinstance(child, Gtk.Label)
            ]
            self.assertTrue(labels)
            self.assertTrue(all(label.get_selectable() for label in labels))
            self.assertTrue(
                any("Fictional diagnostic" in label.get_text() for label in labels)
            )
        finally:
            dialog.destroy()


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class AddonCatalogueLoadingTest(unittest.TestCase):
    """Catalogue retrieval failures are visible and recoverable."""

    def make_manager(self) -> AddonManager:
        """Create the minimum real GTK controls used by loading and refresh."""
        manager = AddonManager.__new__(AddonManager)
        manager.lb = Gtk.ListBox()
        manager.window = Gtk.Window()
        manager._addon_window_open = True
        manager._addon_refresh_request = None
        manager._addon_operation = None
        manager._addon_attempt = None
        manager._addon_completed = {}
        manager._addon_recovery = {}
        manager._addon_files_attempted = False
        manager._addon_stage = ""
        manager.catalogue_status = Gtk.Label()
        manager.catalogue_status.set_selectable(True)
        manager.operation_details = Gtk.TextView()
        manager.operation_expander = Gtk.Expander()
        manager.operation_retry = Gtk.Button()
        manager.window.connect(
            "destroy", manager._AddonManager__on_window_destroyed  # type: ignore[attr-defined]
        )
        manager.search = Gtk.Entry()
        scroll_view = Gtk.ScrolledWindow()
        scroll_view.add(manager.lb)
        contents = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        contents.pack_start(manager.search, False, False, 0)
        contents.pack_start(scroll_view, True, True, 0)
        manager.window.add(contents)
        adjustment = Gtk.Adjustment(
            value=0,
            lower=0,
            upper=200,
            step_increment=1,
            page_increment=20,
            page_size=50,
        )
        manager.scroller = SimpleNamespace(get_vadjustment=lambda: adjustment)
        manager.req = Mock(
            spec=plug_windows.Requirements, check_addon=Mock(return_value=True)
        )
        manager._addon_list = []
        manager.addon_combo = Gtk.ComboBoxText()
        manager.addon_combo.append_text("All addons")
        manager.addon_combo.append_text("Installed")
        manager.addon_combo.set_active(1)
        manager.project_combo = Gtk.ComboBoxText()
        manager.project_combo.append_text("All projects")
        manager.project_combo.append_text("Fictional project")
        manager.project_combo.set_active(1)
        self.addCleanup(manager.window.destroy)
        return manager

    def drain_gtk_events(self) -> None:
        """Process pending events so visibility and mapping assertions are real."""
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def make_addon(
        self,
        addon_id: str = "fictional.catalogue.addon",
        origin: str = "https://example.invalid/addons",
    ) -> dict:
        """Return a local fictional installed catalogue row."""
        return {
            "i": addon_id,
            "n": addon_id,
            "_p": "Fictional project",
            "t": next(iter(plug_windows.PTYPE_STR)),
            "a": next(iter(plug_windows.AUDIENCETEXT)),
            "s": next(iter(plug_windows.STATUSTEXT)),
            "v": "1.0.0",
            "_v": "1.0.0",
            "_u": origin,
            "z": "fictional.zip",
            "d": "Fictional description",
            "h": "",
        }

    def test_retrieval_exception_shows_selectable_guidance(
        self,
    ) -> None:
        """Worker errors reach GTK as selectable status guidance, preserving rows."""
        manager = self.make_manager()
        manager._AddonManager__placeholder(plug_windows._("Loading..."))  # type: ignore[attr-defined]
        manager.window.show_all()
        self.drain_gtk_events()
        worker = GetAddons(manager.load_addons)
        with (
            patch.object(
                worker,
                "_GetAddons__get_addon_list",
                side_effect=ValueError("Fictional invalid catalogue data"),
            ),
            patch.object(plug_windows.GLib, "idle_add") as idle_add,
            patch.object(plug_windows.LOG, "warning") as log_warning,
        ):
            worker.run()
            # Nothing may touch the (root-logger-connected, GTK-popup
            # capable) logger from the background thread itself; it must
            # only be reached once emit_signal() runs on the main thread,
            # which idle_add schedules but does not itself invoke here.
            log_warning.assert_not_called()
            idle_add.assert_called_once_with(worker.emit_signal)
            idle_add.call_args.args[0]()
            log_warning.assert_called_once_with(
                "Unable to retrieve the add-on catalogue", exc_info=worker.error
            )
        self.assertIsInstance(worker.error, ValueError)
        self.drain_gtk_events()
        status = manager.catalogue_status
        self.assertTrue(status.get_selectable())
        self.assertIn("Could not load add-on catalogue", status.get_text())
        self.assertIn("Fictional invalid catalogue data", status.get_text())
        self.assertIn("Choose Refresh to try again", status.get_text())
        self.assertIn("previous complete catalogue", status.get_text())
        self.assertEqual(manager._placeholder.get_text(), "Loading...")
        self.assertEqual(manager._addon_list, [])

    def test_refresh_success_clears_failure_and_preserves_filter_state(self) -> None:
        """An explicit successful refresh displays rows without resetting filters."""
        manager = self.make_manager()
        manager.search.set_text("fictional query")
        manager.window.show_all()
        self.drain_gtk_events()
        manager.load_addons([], RuntimeError("Fictional temporary failure"))
        self.drain_gtk_events()
        self.assertIn(
            "Could not load add-on catalogue", manager.catalogue_status.get_text()
        )
        self.assertIn(
            "Fictional temporary failure", manager.catalogue_status.get_text()
        )
        addon = self.make_addon()

        def create_successful_worker(callback):
            return SimpleNamespace(start=lambda: callback([addon], None))

        with patch.object(
            plug_windows, "GetAddons", side_effect=create_successful_worker
        ):
            manager.refresh()
        self.drain_gtk_events()

        self.assertEqual(len(manager.lb.get_children()), 1)
        self.assertEqual(
            manager.catalogue_status.get_text(), "Catalogue reading updated."
        )
        placeholder = manager._placeholder
        self.assertIsInstance(placeholder, Gtk.Label)
        self.assertEqual(placeholder.get_text(), "No matching addons found.")
        self.assertEqual(manager.search.get_text(), "fictional query")
        self.assertEqual(manager.addon_combo.get_active(), 1)
        self.assertEqual(manager.project_combo.get_active(), 1)

    def test_only_latest_overlapping_refresh_can_replace_rows(self) -> None:
        """A late older result cannot append stale catalogue entries."""
        manager = self.make_manager()
        callbacks = []
        with patch.object(
            plug_windows,
            "GetAddons",
            side_effect=lambda callback: SimpleNamespace(
                start=lambda: callbacks.append(callback)
            ),
        ):
            manager.refresh()
            manager.refresh()

        callbacks[1]([self.make_addon("fictional.newer")], None)
        callbacks[0]([self.make_addon("fictional.older")], None)

        self.assertEqual(
            [addon["i"] for addon in manager._addon_list], ["fictional.newer"]
        )
        self.assertEqual(len(manager.lb.get_children()), 1)

    def test_older_failure_cannot_replace_newer_success(self) -> None:
        """A stale worker error cannot hide the latest successful catalogue."""
        manager = self.make_manager()
        callbacks = []
        with patch.object(
            plug_windows,
            "GetAddons",
            side_effect=lambda callback: SimpleNamespace(
                start=lambda: callbacks.append(callback)
            ),
        ):
            manager.refresh()
            manager.refresh()

        callbacks[1]([self.make_addon("fictional.current")], None)
        callbacks[0]([], RuntimeError("Fictional stale failure"))

        self.assertEqual(
            [addon["i"] for addon in manager._addon_list], ["fictional.current"]
        )
        self.assertNotIn("Could not load", manager._placeholder.get_text())
        self.assertEqual(len(manager.lb.get_children()), 1)

    def test_pending_result_after_window_close_is_ignored(self) -> None:
        """A completed worker cannot mutate a closed catalogue manager."""
        manager = self.make_manager()
        callbacks = []
        with patch.object(
            plug_windows,
            "GetAddons",
            side_effect=lambda callback: SimpleNamespace(
                start=lambda: callbacks.append(callback)
            ),
        ):
            manager.refresh()

        manager.window.destroy()
        callbacks[0]([self.make_addon("fictional.after-close")], None)

        self.assertFalse(manager._addon_window_open)
        self.assertIsNone(manager._addon_refresh_request)
        self.assertEqual(manager._addon_list, [])
        self.assertEqual(manager.lb.get_children(), [])

    def test_latest_refresh_restores_selected_origin_and_scroll_position(self) -> None:
        """Reordered results restore the same selected add-on and viewport."""
        manager = self.make_manager()
        target = self.make_addon("fictional.selected")
        manager.load_addons([self.make_addon("fictional.before"), target], None)
        selected = next(
            row for row in manager.lb.get_children() if row.addon["i"] == target["i"]
        )
        manager.lb.select_row(selected)
        manager.scroller.get_vadjustment().set_value(37)
        callbacks = []
        with patch.object(
            plug_windows,
            "GetAddons",
            side_effect=lambda callback: SimpleNamespace(
                start=lambda: callbacks.append(callback)
            ),
        ):
            manager.refresh()

        reordered = [
            self.make_addon("fictional.after"),
            self.make_addon("fictional.selected"),
            self.make_addon("fictional.before"),
        ]
        callbacks[0](reordered, None)

        restored = manager.lb.get_selected_row()
        self.assertIsNotNone(restored)
        self.assertEqual(restored.addon["i"], target["i"])
        self.assertEqual(restored.addon["_u"], target["_u"])
        self.assertEqual(manager.scroller.get_vadjustment().get_value(), 37)

    def test_filtered_out_selection_does_not_match_same_id_from_other_project(
        self,
    ) -> None:
        """A hidden original does not select another catalogue's same ID."""
        manager = self.make_manager()
        target = self.make_addon("fictional.shared", origin="fictional-origin-a")
        manager.load_addons([target], None)
        manager.lb.select_row(manager.lb.get_children()[0])
        callbacks = []
        with patch.object(
            plug_windows,
            "GetAddons",
            side_effect=lambda callback: SimpleNamespace(
                start=lambda: callbacks.append(callback)
            ),
        ):
            manager.refresh()

        manager.lb.set_filter_func(lambda row: row.addon["_u"] != "fictional-origin-a")
        callbacks[0](
            [
                self.make_addon("fictional.shared", origin="fictional-origin-a"),
                self.make_addon("fictional.shared", origin="fictional-origin-b"),
            ],
            None,
        )

        self.assertIsNone(manager.lb.get_selected_row())

    def test_refresh_does_not_steal_search_focus(self) -> None:
        """Restoring a selection does not move focus from Search."""
        manager = self.make_manager()
        target = self.make_addon("fictional.focus")
        manager.load_addons([target], None)
        manager.lb.select_row(manager.lb.get_children()[0])
        manager.window.show_all()
        self.drain_gtk_events()
        manager.search.grab_focus()
        self.drain_gtk_events()
        self.assertIs(manager.window.get_focus(), manager.search)
        callbacks = []
        with patch.object(
            plug_windows,
            "GetAddons",
            side_effect=lambda callback: SimpleNamespace(
                start=lambda: callbacks.append(callback)
            ),
        ):
            manager.refresh()

        callbacks[0]([target], None)
        self.drain_gtk_events()

        self.assertIs(manager.window.get_focus(), manager.search)
        self.assertEqual(manager.lb.get_selected_row().addon["i"], target["i"])

    def test_successful_empty_catalogue_keeps_normal_empty_state(self) -> None:
        """An empty successful result is distinct from a retrieval failure."""
        manager = self.make_manager()
        manager.load_addons([], None)

        placeholder = manager._placeholder
        self.assertIsInstance(placeholder, Gtk.Label)
        self.assertEqual(placeholder.get_text(), "No matching addons found.")
        self.assertNotIn("Could not load", placeholder.get_text())


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class AddonInstallDependencyRetryTest(unittest.TestCase):
    """Install actions delegate dependency work to the manager pipeline."""

    def make_install_row(
        self, dependencies: list[str] | None = None
    ) -> tuple[AddonRow, MagicMock, Gtk.Button]:
        """Create a fictional uninstalled add-on row with one dependency."""
        addon = {
            "i": "fictional.installable",
            "n": "Fictional installable add-on",
            "_p": "Fictional project",
            "t": next(iter(plug_windows.PTYPE_STR)),
            "a": next(iter(plug_windows.AUDIENCETEXT)),
            "s": next(iter(plug_windows.STATUSTEXT)),
            "v": "1.0.0",
            "_u": "https://example.invalid/addons",
            "z": "fictional.zip",
            "d": "Fictional description",
            "h": "",
        }
        if dependencies:
            addon["do"] = dependencies
        manager = MagicMock()
        manager._addon_recovery = {}
        requirements = MagicMock()
        requirements.install.return_value = ["FictionalDependency"]
        row = AddonRow(manager, addon, requirements, Gtk.Window())
        self.addCleanup(row.window.destroy)
        action_box = row.vbox.get_children()[-1]
        install_button = next(
            child
            for child in action_box.get_children()
            if child.get_label() == "Install"
        )
        return row, manager, install_button

    def test_install_delegates_to_manager_operation(self) -> None:
        """The row starts one manager install; dependencies are resolved there."""
        row, manager, button = self.make_install_row(["fictional.dependency"])
        with patch.object(plug_windows, "load_addon_file") as load:
            row.cb_install(button, row.addon)

        manager.run_addon_operation.assert_called_once_with(row.addon, update=False)
        load.assert_not_called()
        manager.install_addon.assert_not_called()
        manager.refresh.assert_not_called()
        self.assertTrue(button.get_sensitive())


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class AddonRequiredDependencyTest(unittest.TestCase):
    """A parent with required add-ons still delegates as one operation."""

    def test_parent_install_is_one_manager_operation(self) -> None:
        """Dependency resolution happens in the manager, not in the row."""
        addon = {
            "i": "fictional.parent-addon",
            "n": "Fictional parent add-on",
            "_p": "Fictional project",
            "t": next(iter(plug_windows.PTYPE_STR)),
            "a": next(iter(plug_windows.AUDIENCETEXT)),
            "s": next(iter(plug_windows.STATUSTEXT)),
            "v": "1.0.0",
            "_u": "https://example.invalid/addons",
            "z": "parent.zip",
            "d": "Fictional description",
            "h": "",
            "do": ["fictional.required-dependency"],
        }
        manager = MagicMock()
        manager._addon_recovery = {}
        row = AddonRow(manager, addon, MagicMock(), Gtk.Window())
        self.addCleanup(row.window.destroy)

        with patch.object(plug_windows, "load_addon_file") as load:
            row.cb_install(None, row.addon)

        manager.run_addon_operation.assert_called_once_with(row.addon, update=False)
        load.assert_not_called()
        manager.install_addon.assert_not_called()
        manager.refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
