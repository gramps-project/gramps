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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Preserve native extension identity, hidden state and launch prerequisites."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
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
from gramps.gen.plug import REPORT, TOOL
from gramps.gen.plug._pluginreg import (
    GRAMPLET,
    REPORT_MODE_BKI,
    REPORT_MODE_CLI,
    REPORT_MODE_GUI,
    TOOL_MODE_CLI,
    TOOL_MODE_GUI,
)
from gramps.gen.plug._pluginreg import PluginRegistrationIssue
from gramps.gen.errors import UnavailableError
from gramps.gui.plugincatalogue import PluginCatalogue, launch_reason, scope_summary
from gramps.plugins.sidebar.researchsidebar import ResearchSidebar
from gramps.gui.viewmanager import run_plugin


def fixture_plugin(ident: str, kind: int) -> Any:
    """Create isolated metadata without registering or importing plugin code."""
    return SimpleNamespace(
        id=ident,
        name=ident,
        ptype=kind,
        category=0,
        description="Fictional catalogue fixture",
        authors=["Fixture author"],
        authors_email=["fixture@example.invalid"],
        report_modes=[1],
        tool_modes=[1],
        require_active=True,
        supported=True,
        version="1.0",
        directory="fixture",
        help_url=None,
        requires_mod=[],
        requires_gi=[],
        requires_exe=[],
        depends_on=[],
        fname=ident.lower().replace(" ", "_") + ".py",
        fpath="C:/fictional/plugins",
        reportclass="FictionalReport",
        optionclass="FictionalOptions",
        toolclass="FictionalTool",
    )


# -------------------------------------------------------------------------
# PluginCatalogueTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class PluginCatalogueTest(unittest.TestCase):
    """Exercise a catalogue without touching plugin preferences or a real tree."""

    def setUp(self) -> None:
        """Substitute only registry/provider boundaries; render real native controls."""
        self.report = fixture_plugin("Report", REPORT)
        self.tool = fixture_plugin("Tool", TOOL)
        self.addon = fixture_plugin("Local-only Gramplet", GRAMPLET)
        self.plugins = [self.report, self.tool, self.addon]
        self.registry = Mock()
        self.registry.type_plugins.side_effect = self.entries
        self.registry.get_registration_issues.return_value = ()
        self.plugin_manager = Mock()
        self.hidden = {self.tool.id}
        self.plugin_manager.get_hidden_plugin_ids.side_effect = (
            lambda: self.hidden.copy()
        )
        self.plugin_manager.get_fail_list.return_value = []
        self.manager = SimpleNamespace(dbstate=Mock(), uistate=Mock(), pages=[])
        self.manager.dbstate.is_open.return_value = True
        self.manager.dbstate.db.readonly = False
        self.manager.uistate.get_active.return_value = "fictional-person"
        self.launch = Mock()
        with (
            patch(
                "gramps.gui.plugincatalogue.PluginRegister.get_instance",
                return_value=self.registry,
            ),
            patch(
                "gramps.gui.plugincatalogue.GuiPluginManager.get_instance",
                return_value=self.plugin_manager,
            ),
        ):
            self.panel = PluginCatalogue(self.manager, "all", self.launch)

    def tearDown(self) -> None:
        """Release native controls and their observers."""
        self.panel.destroy()

    def entries(self, kind: int) -> list[Any]:
        """Return the current registration list, including replacement metadata."""
        return [item for item in self.plugins if item.ptype == kind]

    def visible_ids(self) -> set[str]:
        """Read what the native filtered view actually presents."""
        return {row[0].id for row in self.panel.filtered}

    def test_scopes_retain_hidden_and_local_only_entries(self) -> None:
        """All registered extensions includes entries absent from remote catalogues."""
        self.assertEqual(self.visible_ids(), {self.report.id})
        self.panel.include_hidden.set_active(True)
        self.assertEqual(self.visible_ids(), {self.report.id, self.tool.id})
        self.panel.kind.set_active_id("plugins")
        self.assertEqual(self.visible_ids(), {item.id for item in self.plugins})
        self.plugin_manager.load_plugin.assert_not_called()

    def test_search_and_empty_state_do_not_launch_plugins(self) -> None:
        """Search uses metadata and clears stale selection when nothing matches."""
        self.panel.kind.set_active_id("plugins")
        self.panel.search.set_text("LOCAL-only fixture")
        self.panel.cb_filter()
        self.assertEqual(self.visible_ids(), {self.addon.id})
        self.panel.search.set_text("missing entry")
        self.panel.cb_filter()
        self.assertFalse(self.visible_ids())
        self.assertIsNone(self.panel.selected)
        self.panel.cb_launch()
        self.launch.assert_not_called()

    def test_enter_applies_latest_query_and_focuses_matching_entry(self) -> None:
        """Enter bypasses search debounce without changing filters or launching."""
        window = Gtk.Window()
        window.add(self.panel)
        window.show_all()
        self.panel.kind.set_active_id("plugins")
        self.panel.attention.set_active(False)
        self.panel.search.set_text("LOCAL-only fixture")
        self.panel.search.emit("activate")

        model, node = self.panel.tree.get_selection().get_selected()
        self.assertIsNotNone(node)
        self.assertEqual(model[node][0].id, self.addon.id)
        self.assertIs(window.get_focus(), self.panel.tree)
        self.assertEqual(self.panel.kind.get_active_id(), "plugins")
        self.assertTrue(self.panel.include_hidden.get_active())
        self.assertFalse(self.panel.attention.get_active())
        self.plugin_manager.load_plugin.assert_not_called()
        self.launch.assert_not_called()

        self.panel.search.set_text("no matching catalogue entry")
        self.panel.search.emit("activate")
        self.assertIs(window.get_focus(), self.panel.search)
        self.assertIsNone(self.panel.tree.get_selection().get_selected()[1])
        self.assertEqual(self.panel.kind.get_active_id(), "plugins")
        self.assertTrue(self.panel.include_hidden.get_active())
        self.assertFalse(self.panel.attention.get_active())
        self.plugin_manager.load_plugin.assert_not_called()
        self.launch.assert_not_called()
        window.destroy()

    def test_enter_does_nothing_after_catalogue_closes(self) -> None:
        """A late search activation does not refilter or focus a closed view."""
        self.panel.closed = True
        self.panel.tree.grab_focus = Mock()
        self.panel.search.grab_focus = Mock()

        with patch.object(self.panel, "cb_filter") as filter_callback:
            self.panel.cb_search_activate()
            filter_callback.assert_not_called()
        self.panel.tree.grab_focus.assert_not_called()
        self.panel.search.grab_focus.assert_not_called()
        self.plugin_manager.load_plugin.assert_not_called()
        self.launch.assert_not_called()

    def test_launch_rechecks_tree_readonly_hidden_and_person(self) -> None:
        """A changed tree state cannot dispatch through stale enabled controls."""
        self.panel.selected = self.tool
        self.panel.cb_launch()
        self.launch.assert_not_called()
        self.hidden.clear()
        self.panel.selected = self.tool
        self.manager.dbstate.db.readonly = True
        self.panel.cb_launch()
        self.launch.assert_not_called()
        self.manager.dbstate.db.readonly = False
        self.manager.dbstate.is_open.return_value = False
        self.panel.selected = self.report
        self.panel.cb_launch()
        self.launch.assert_not_called()
        self.manager.dbstate.is_open.return_value = True
        self.manager.uistate.get_active.return_value = None
        self.panel.selected = self.report
        self.panel.cb_launch()
        self.launch.assert_not_called()
        self.manager.uistate.get_active.return_value = "fictional-person"
        self.panel.selected = self.report
        self.panel.cb_launch()
        self.launch.assert_called_once_with(
            self.report, self.manager.dbstate, self.manager.uistate
        )

    def test_scope_summary_discloses_tool_impact_boundary(self) -> None:
        """Catalogue separates known tree scope from undeclared record impact."""
        scope, impact = scope_summary(self.tool)
        self.assertIn("writable family tree", scope.lower())
        self.assertIn("not declared", impact.lower())
        report_scope, report_impact = scope_summary(self.report)
        self.assertIn("selected person required", report_scope.lower())
        self.assertIn("options and filters", report_impact.lower())

    def test_rebuild_tool_discloses_derived_index_impact(self) -> None:
        """Known native tool impact is precise without loading its implementation."""
        rebuild = fixture_plugin("rebuild", TOOL)
        scope, impact = scope_summary(rebuild)
        self.assertIn("writable family tree", scope.lower())
        self.assertIn("all primary-record types", impact.lower())
        self.assertIn("secondary indexes", impact.lower())
        self.assertIn("gender statistics", impact.lower())
        self.assertIn("primary record content is retained", impact.lower())

    def test_rebuild_reference_map_discloses_derived_impact(self) -> None:
        """Reference-map rebuild discloses that it reads all record types."""
        rebuild = fixture_plugin("rebuild_refmap", TOOL)
        _, impact = scope_summary(rebuild)
        self.assertIn("all primary-record types", impact.lower())
        self.assertIn("reference links", impact.lower())
        self.assertIn("primary record content is retained", impact.lower())

    def test_rebuild_gender_statistics_discloses_person_scope(self) -> None:
        """Gender-statistics rebuild discloses its people-only read scope."""
        rebuild = fixture_plugin("rebuild_genstats", TOOL)
        _, impact = scope_summary(rebuild)
        self.assertIn("scans people", impact.lower())
        self.assertIn("name and gender statistics", impact.lower())
        self.assertIn("person record content is retained", impact.lower())

    def test_database_repair_discloses_immediate_tree_changes(self) -> None:
        """Repair tool details warn that records can change without preview."""
        repair = fixture_plugin("check", TOOL)
        _, impact = scope_summary(repair)
        self.assertIn("edit or delete records and references", impact.lower())
        self.assertIn("across the tree", impact.lower())
        self.assertIn("while the tool runs", impact.lower())
        self.assertIn("no pre-run change preview", impact.lower())

    def test_remove_unused_discloses_reviewed_deletion_scope(self) -> None:
        """Unused-object deletion applies only to selected review results."""
        remove_unused = fixture_plugin("remove_unused", TOOL)
        _, impact = scope_summary(remove_unused)
        self.assertIn("unreferenced events, sources, citations", impact.lower())
        self.assertIn("only results you mark", impact.lower())
        self.assertIn("to do and link notes are excluded", impact.lower())
        self.assertIn("rechecked before deletion", impact.lower())
        self.assertIn("fresh find", impact.lower())

    def test_merge_citations_discloses_immediate_consolidation(self) -> None:
        """Citation consolidation warns that the configured merge runs on confirm."""
        merge = fixture_plugin("mergecitations", TOOL)
        _, impact = scope_summary(merge)
        self.assertIn("selected page, date and confidence rules", impact.lower())
        self.assertIn("combines their available evidence", impact.lower())
        self.assertIn("redirects references", impact.lower())
        self.assertIn("merges run immediately", impact.lower())

    def test_reorder_ids_discloses_enabled_record_scope(self) -> None:
        """ID reordering distinguishes visible IDs from stable handles."""
        reorder = fixture_plugin("reorder_ids", TOOL)
        _, impact = scope_summary(reorder)
        self.assertIn("visible record ids for enabled record types", impact.lower())
        self.assertIn("record handles and content are retained", impact.lower())

    def test_sort_events_discloses_filtered_owner_scope(self) -> None:
        """Event sorting discloses selected owners and family option."""
        sort_events = fixture_plugin("sortevents", TOOL)
        _, impact = scope_summary(sort_events)
        self.assertIn("people matching the selected filter", impact.lower())
        self.assertIn("optionally, their families", impact.lower())
        self.assertIn("event records themselves are unchanged", impact.lower())

    def test_media_manager_discloses_reviewed_path_changes(self) -> None:
        """Path operations disclose exact preview and file-preservation scope."""
        media_manager = fixture_plugin("mediaman", TOOL)
        scope, impact = scope_summary(media_manager)
        self.assertIn("writable family tree", scope.lower())
        self.assertIn("old and proposed media paths", impact.lower())
        self.assertIn("one database batch transaction", impact.lower())
        self.assertIn("does not move or rewrite files", impact.lower())
        self.assertIn("source paths are checked", impact.lower())

    def test_cli_and_book_only_entries_remain_visible_without_gui_dispatch(
        self,
    ) -> None:
        """Modes are preserved; book-only metadata cannot be launched as GUI reports."""
        self.report.report_modes = [REPORT_MODE_BKI, REPORT_MODE_CLI]
        self.panel.cb_reload()
        self.assertIn(self.report.id, self.visible_ids())
        self.panel.selected = self.report
        self.panel.cb_launch()
        self.launch.assert_not_called()
        self.assertTrue(launch_reason(self.addon, self.manager, set()))

    def test_non_gui_guidance_matches_declared_report_and_tool_modes(self) -> None:
        """Only metadata-supported book and command-line routes are offered."""
        book_only = fixture_plugin("Book-only report", REPORT)
        book_only.report_modes = [REPORT_MODE_BKI]
        cli_only_report = fixture_plugin("CLI-only report", REPORT)
        cli_only_report.report_modes = [REPORT_MODE_CLI]
        both_report_routes = fixture_plugin("Book and CLI report", REPORT)
        both_report_routes.report_modes = [REPORT_MODE_BKI, REPORT_MODE_CLI]
        cli_only_tool = fixture_plugin("CLI-only tool", TOOL)
        cli_only_tool.tool_modes = [TOOL_MODE_CLI]
        unknown_report = fixture_plugin("Unknown-mode report", REPORT)
        unknown_report.report_modes = []
        unknown_tool = fixture_plugin("Unknown-mode tool", TOOL)
        unknown_tool.tool_modes = []
        gui_report = fixture_plugin("GUI report", REPORT)
        gui_report.report_modes = [REPORT_MODE_GUI]
        gui_tool = fixture_plugin("GUI tool", TOOL)
        gui_tool.tool_modes = [TOOL_MODE_GUI]
        entries = (
            (book_only, "compose a book", "command line"),
            (cli_only_report, "command line", "compose a book"),
            (both_report_routes, "compose a book", ""),
            (cli_only_tool, "command line", "compose a book"),
            (unknown_report, "no supported launch route", "command line"),
            (unknown_tool, "no supported launch route", "compose a book"),
        )
        self.plugins.extend(plugin for plugin, _expected, _excluded in entries)
        self.panel.cb_reload()

        for plugin, expected_route, excluded_route in entries:
            with self.subTest(plugin=plugin.id):
                reason = launch_reason(plugin, self.manager, set()).casefold()
                self.assertIn(expected_route, reason)
                if excluded_route:
                    self.assertNotIn(excluded_route, reason)
                self.assertIn(plugin.id, self.visible_ids())
                self.panel.selected = plugin
                self.panel.render_details()
                button = next(
                    child
                    for child in self.panel.details.get_children()
                    if isinstance(child, Gtk.Button)
                    and child.get_label() in ("Open report options", "Open tool")
                )
                self.assertFalse(button.get_sensitive())
                self.panel.cb_launch()
                self.launch.assert_not_called()

        self.assertEqual(launch_reason(gui_report, self.manager, set()), "")
        self.assertEqual(launch_reason(gui_tool, self.manager, set()), "")

    def test_registry_replacement_rejects_old_plugin_object(self) -> None:
        """Reloading an extension cannot execute a previously selected registration."""
        self.panel.selected = self.report
        replacement = fixture_plugin(self.report.id, REPORT)
        self.plugins[0] = replacement
        self.panel.cb_launch()
        self.launch.assert_not_called()
        self.assertIs(self.panel.selected, replacement)

    def test_rejected_and_unregistered_extensions_remain_inspectable(self) -> None:
        """Rejected replacement IDs cannot displace or launch accepted metadata."""
        replacement = fixture_plugin(self.report.id, REPORT)
        issue = PluginRegistrationIssue(
            "fictional/rejected.gpr.py", "version", "Wrong version", replacement
        )
        broken = PluginRegistrationIssue(
            "fictional/broken.gpr.py", "registration", "Invalid registration"
        )
        self.registry.get_registration_issues.return_value = (issue, broken)
        self.panel.kind.set_active_id("plugins")
        self.panel.cb_reload()
        self.assertTrue({issue.id, broken.id, self.report.id} <= self.visible_ids())
        for rejected in (issue, broken):
            self.panel.selected = rejected
            self.panel.render_details()
            self.panel.cb_launch()
            self.panel.cb_unhide(None)
            self.panel.cb_help(None)
        self.launch.assert_not_called()
        self.plugin_manager.unhide_plugin.assert_not_called()
        self.panel.attention.set_active(True)
        self.assertEqual(self.visible_ids(), {issue.id, broken.id})
        self.registry.get_registration_issues.return_value = ()
        self.panel.cb_reload()
        self.assertFalse(self.visible_ids())
        self.assertIsNone(self.panel.selected)

    def test_empty_attention_filter_explains_and_recovers_without_losing_filters(
        self,
    ) -> None:
        """The empty attention state clears only itself and does not load plugins."""
        self.panel.kind.set_active_id("plugins")
        self.panel.search.set_text("report")
        self.panel.attention.set_active(True)
        window = Gtk.Window()
        window.add(self.panel)
        window.show_all()
        self.assertFalse(self.visible_ids())
        self.assertIsNone(self.panel.selected)

        labels = [
            child.get_label()
            for child in self.panel.details.get_children()
            if isinstance(child, Gtk.Button)
        ]
        self.assertEqual(labels, ["Show all statuses"])
        self.assertIn(
            "No entries needing attention match these filters",
            " ".join(
                child.get_text()
                for child in self.panel.details.get_children()
                if isinstance(child, Gtk.Label)
            ),
        )
        recovery = next(
            child
            for child in self.panel.details.get_children()
            if isinstance(child, Gtk.Button)
        )
        recovery.clicked()

        self.assertFalse(self.panel.attention.get_active())
        self.assertEqual(self.panel.search.get_text(), "report")
        self.assertEqual(self.panel.kind.get_active_id(), "plugins")
        self.assertTrue(self.panel.include_hidden.get_active())
        self.assertEqual(self.visible_ids(), {self.report.id})
        self.assertIs(window.get_focus(), self.panel.attention)
        self.plugin_manager.load_plugin.assert_not_called()
        self.launch.assert_not_called()

        self.panel.attention.set_active(True)
        self.panel.search.set_text("no-such-entry-12345")
        self.panel.cb_filter()
        self.assertTrue(
            any(
                isinstance(child, Gtk.Label)
                and child.get_text()
                == "No matching entries. Change the search or catalogue type."
                for child in self.panel.details.get_children()
            )
        )
        self.assertFalse(
            any(
                isinstance(child, Gtk.Button)
                and child.get_label() == "Show all statuses"
                for child in self.panel.details.get_children()
            )
        )
        window.destroy()

    def test_unavailable_and_unregistered_load_failure_are_distinct(self) -> None:
        """Failure-only metadata is retained without presenting it as registered."""
        missing = fixture_plugin("Failed unregistered plugin", GRAMPLET)
        self.plugin_manager.get_fail_list.return_value = [
            (
                "report.py",
                (UnavailableError, UnavailableError("Requirement missing"), None),
                self.report,
            ),
            (
                "missing.py",
                (ValueError, ValueError("Fictional load failure"), None),
                missing,
            ),
        ]
        self.panel.kind.set_active_id("plugins")
        self.panel.cb_reload()
        self.panel.attention.set_active(True)
        self.assertEqual(len(self.panel.filtered), 2)
        self.assertIn("Unavailable", self.panel.entry_state(self.report))
        issue = next(
            row[0]
            for row in self.panel.filtered
            if isinstance(row[0], PluginRegistrationIssue)
        )
        self.assertEqual(self.panel.entry_state(issue), "Load failed")
        self.panel.selected = issue
        self.panel.cb_launch()
        self.launch.assert_not_called()

    def test_failed_plugin_does_not_show_another_plugins_diagnostic(self) -> None:
        """A missing per-plugin failure never borrows stale global details."""
        requested = fixture_plugin("Requested report", REPORT)
        previous = fixture_plugin("Previously failed report", REPORT)
        diagnostic = "Previous plugin has a fictional missing module"
        self.plugin_manager.load_plugin.return_value = None
        self.plugin_manager.get_fail_list.return_value = [
            (
                previous.fname,
                (ImportError, ImportError(diagnostic), None),
                previous,
            )
        ]
        with (
            patch(
                "gramps.gui.viewmanager.GuiPluginManager.get_instance",
                return_value=self.plugin_manager,
            ),
            patch("gramps.gui.viewmanager.ErrorDialog") as error_dialog,
            patch("gramps.gui.viewmanager.report") as report_dispatch,
            patch("gramps.gui.viewmanager.tool.gui_tool") as tool_dispatch,
        ):
            run_plugin(requested, self.manager.dbstate, self.manager.uistate)

        message = error_dialog.call_args.args[1]
        self.assertNotIn(diagnostic, message)
        self.assertIn("No diagnostic details were recorded for this attempt", message)
        self.assertIn("Check the Gramps error output", message)
        report_dispatch.assert_not_called()
        tool_dispatch.assert_not_called()

    def test_failed_plugin_uses_latest_matching_diagnostic_literally(self) -> None:
        """The latest matching source diagnostic wins over later unrelated errors."""
        requested = fixture_plugin("Requested report", REPORT)
        other = fixture_plugin("Other report", REPORT)
        latest = "Fictional plugin error: café & <record>"
        self.plugin_manager.load_plugin.return_value = None
        self.plugin_manager.get_fail_list.return_value = [
            (
                requested.fname,
                (ImportError, ImportError("Older matching failure"), None),
                requested,
            ),
            (
                other.fname,
                (ImportError, ImportError("Later unrelated failure"), None),
                other,
            ),
            (
                requested.fname,
                (ImportError, ImportError(latest), None),
                requested,
            ),
        ]
        with (
            patch(
                "gramps.gui.viewmanager.GuiPluginManager.get_instance",
                return_value=self.plugin_manager,
            ),
            patch("gramps.gui.viewmanager.ErrorDialog") as error_dialog,
            patch("gramps.gui.viewmanager.report") as report_dispatch,
            patch("gramps.gui.viewmanager.tool.gui_tool") as tool_dispatch,
        ):
            run_plugin(requested, self.manager.dbstate, self.manager.uistate)

        message = error_dialog.call_args.args[1]
        self.assertIn(latest, message)
        self.assertNotIn("Older matching failure", message)
        self.assertNotIn("Later unrelated failure", message)
        report_dispatch.assert_not_called()
        tool_dispatch.assert_not_called()

    def test_failed_plugin_matches_its_registered_source_module(self) -> None:
        """A failure for a sibling entry in the same module remains relevant."""
        requested = fixture_plugin("Requested report", REPORT)
        sibling = fixture_plugin("Sibling report", REPORT)
        sibling.fname = requested.fname
        sibling.fpath = requested.fpath
        diagnostic = "Fictional shared module failure"
        self.plugin_manager.load_plugin.return_value = None
        self.plugin_manager.get_fail_list.return_value = [
            (
                sibling.fname,
                (ImportError, ImportError(diagnostic), None),
                sibling,
            )
        ]
        with (
            patch(
                "gramps.gui.viewmanager.GuiPluginManager.get_instance",
                return_value=self.plugin_manager,
            ),
            patch("gramps.gui.viewmanager.ErrorDialog") as error_dialog,
            patch("gramps.gui.viewmanager.report") as report_dispatch,
            patch("gramps.gui.viewmanager.tool.gui_tool") as tool_dispatch,
        ):
            run_plugin(requested, self.manager.dbstate, self.manager.uistate)

        self.assertIn(diagnostic, error_dialog.call_args.args[1])
        report_dispatch.assert_not_called()
        tool_dispatch.assert_not_called()

    def test_successful_plugin_launch_keeps_native_report_and_tool_dispatch(
        self,
    ) -> None:
        """Correctly loaded reports and tools retain their existing entry points."""
        report_plugin = fixture_plugin("Successful report", REPORT)
        report_module = SimpleNamespace(FictionalReport=object, FictionalOptions=object)
        tool_plugin = fixture_plugin("Successful tool", TOOL)
        tool_module = SimpleNamespace(FictionalTool=object, FictionalOptions=object)
        self.plugin_manager.load_plugin.side_effect = [report_module, tool_module]
        with (
            patch(
                "gramps.gui.viewmanager.GuiPluginManager.get_instance",
                return_value=self.plugin_manager,
            ),
            patch("gramps.gui.viewmanager.report") as report_dispatch,
            patch("gramps.gui.viewmanager.tool.gui_tool") as tool_dispatch,
        ):
            run_plugin(report_plugin, self.manager.dbstate, self.manager.uistate)
            run_plugin(tool_plugin, self.manager.dbstate, self.manager.uistate)

        report_dispatch.assert_called_once()
        tool_dispatch.assert_called_once()

    def test_sidebar_highlights_do_not_trigger_navigation(self) -> None:
        """Programmatic toggle updates must not open tasks or switch native views."""
        manager = Mock()
        metadata = SimpleNamespace(
            category=("People", "People"), id="personworkspaceview", name="Person"
        )
        manager.get_views.return_value = [[(metadata, None)]]
        sidebar = ResearchSidebar(
            self.manager.dbstate, Mock(viewmanager=manager), [], {}
        )
        try:
            sidebar.view_changed(0, 0)
            sidebar.panel_changed("reports")
            self.assertTrue(sidebar.catalogue_buttons["reports"].get_active())
            sidebar.panel_changed("plugins")
            self.assertTrue(sidebar.catalogue_buttons["plugins"].get_active())
            sidebar.panel_changed(None)
            manager.open_catalogue.assert_not_called()
            manager.goto_page.assert_not_called()
        finally:
            sidebar.window.destroy()

    def test_close_during_native_dialog_does_not_rebuild_destroyed_panel(self) -> None:
        """Native dialogs can outlive the catalogue tab that opened them."""
        self.panel.selected = self.report
        self.launch.side_effect = lambda *args: self.panel.destroy()
        with patch.object(self.panel, "cb_reload") as reload_panel:
            self.panel.cb_launch()
            reload_panel.assert_not_called()
        self.assertTrue(self.panel.closed)


if __name__ == "__main__":
    unittest.main()
