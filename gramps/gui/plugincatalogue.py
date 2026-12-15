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
"""Search native reports, tools and registered extensions without loading them."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import UnavailableError, WindowActiveError
from gramps.gen.plug import PluginRegister, PTYPE_STR, REPORT, TOOL
from gramps.gen.plug._pluginreg import (
    PluginData,
    PluginRegistrationIssue,
    VIEW,
    GRAMPLET,
    REPORT_MODE_GUI,
    REPORT_MODE_BKI,
    REPORT_MODE_CLI,
    TOOL_MODE_GUI,
    TOOL_MODE_CLI,
)
from gramps.gen.plug.report._constants import standalone_categories
from gramps.gui.display import display_help
from gramps.gui.dialog import ErrorDialog
from gramps.gui.plug.tool import tool_categories
from gramps.gui.pluginmanager import GuiPluginManager
from gramps.gui.recordworkspace import text_label
from gramps.gui.workspace import cb_workspace_pair, workspace_grid, workspace_icon
from gramps.gui.plugindiagnostic import PluginDiagnostic

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)

ISSUE_STATES = {
    "version": _("Incompatible Gramps version"),
    "requirements": _("Requirements unmet"),
    "policy": _("Excluded by release policy"),
    "registration": _("Invalid registration"),
    "missing": _("Implementation missing"),
    "unavailable": _("Unavailable"),
    "load": _("Load failed"),
}


# -------------------------------------------------------------------------
#
# PluginConfigurationOwner
#
# -------------------------------------------------------------------------
@dataclass(eq=False)
class PluginConfigurationOwner:
    """Identify a running extension by native ownership, never its title."""

    page: Any
    pane: object | None
    gramplet: object | None
    pane_title: str
    instance_title: str

    def matches(self, other: "PluginConfigurationOwner") -> bool:
        """Reject replacement instances even when plugin IDs and titles match."""
        return (
            self.page is other.page
            and self.pane is other.pane
            and self.gramplet is other.gramplet
        )


def configuration_owners(
    plugin: PluginData, manager: Any
) -> list[PluginConfigurationOwner]:
    """Discover already-running native owners without loading extension code."""
    owners = []
    seen = set()
    for page in list(manager.pages):
        if plugin.ptype == VIEW and page.pdata.id == plugin.id:
            owners.append(
                PluginConfigurationOwner(page, None, None, _("View"), page.get_title())
            )
        elif plugin.ptype == GRAMPLET:
            for pane, title, gramplet in page.get_gramplet_owners():
                if gramplet.gname != plugin.id or id(gramplet) in seen:
                    continue
                seen.add(id(gramplet))
                if any(item is gramplet for item in pane.detached_gramplets):
                    title = _("%(pane)s · Detached") % {"pane": title}
                owners.append(
                    PluginConfigurationOwner(
                        page, pane, gramplet, title, gramplet.title
                    )
                )
    return owners


def plugin_category(plugin: PluginData) -> str:
    """Resolve native categories while retaining unknown extension categories."""
    categories = standalone_categories if plugin.ptype == REPORT else tool_categories
    if plugin.ptype in (REPORT, TOOL):
        category = categories.get(plugin.category)
        if category:
            return category[1]
    return PTYPE_STR.get(plugin.ptype, _("Other"))


def plugin_modes(plugin: PluginData) -> str:
    """Keep desktop, book-section and command-line entry points distinct."""
    choices: tuple[tuple[int, str], ...]
    if plugin.ptype == REPORT:
        choices = (
            (REPORT_MODE_GUI, _("Desktop report")),
            (REPORT_MODE_BKI, _("Book section")),
            (REPORT_MODE_CLI, _("Command line")),
        )
        modes = plugin.report_modes
    elif plugin.ptype == TOOL:
        choices = (
            (TOOL_MODE_GUI, _("Desktop tool")),
            (TOOL_MODE_CLI, _("Command line")),
        )
        modes = plugin.tool_modes
    else:
        return PTYPE_STR.get(plugin.ptype, _("Other"))
    return " · ".join(title for mode, title in choices if mode in modes)


def launch_reason(plugin: PluginData, manager: Any, hidden: set[str]) -> str:
    """Apply the same tree/write prerequisites as the original native menus."""
    if plugin.id in hidden:
        return _("This plugin is hidden. Show it in menus before opening it.")
    if plugin.ptype not in (REPORT, TOOL):
        return _("Open this extension from its native view, editor or menu.")
    modes = plugin.report_modes if plugin.ptype == REPORT else plugin.tool_modes
    gui_mode = REPORT_MODE_GUI if plugin.ptype == REPORT else TOOL_MODE_GUI
    if gui_mode not in modes:
        if plugin.ptype == REPORT:
            has_book_mode = REPORT_MODE_BKI in modes
            has_cli_mode = REPORT_MODE_CLI in modes
            if has_book_mode and has_cli_mode:
                return _(
                    "Use Compose a book to add this report as a section, "
                    "or use the command line."
                )
            if has_book_mode:
                return _("Use Compose a book to add this report as a section.")
            if has_cli_mode:
                return _("Use the command line to run this report.")
        elif TOOL_MODE_CLI in modes:
            return _("Use the command line to run this tool.")
        return _("No supported launch route is declared for this entry.")
    if not manager.dbstate.is_open():
        return _("Open a family tree to use this entry.")
    if plugin.ptype == TOOL and manager.dbstate.db.readonly:
        return _("Open a writable family tree to use tools.")
    if (
        plugin.ptype == REPORT
        and plugin.require_active
        and not manager.uistate.get_active("Person")
    ):
        return _("Select a person before opening this report.")
    return ""


def scope_summary(plugin: PluginData) -> tuple[str, str]:
    """Describe known data scope without loading or executing a plugin."""
    if plugin.ptype == TOOL:
        if plugin.id in ("rebuild", "rebuild_refmap"):
            impact = {
                "rebuild": _(
                    "Scans all primary-record types to rebuild derived "
                    "secondary indexes and gender statistics; primary "
                    "record content is retained."
                ),
                "rebuild_refmap": _(
                    "Scans all primary-record types to rebuild reference "
                    "links; primary record content is retained."
                ),
            }[plugin.id]
            return (
                _("Current writable family tree"),
                impact,
            )
        if plugin.id == "rebuild_genstats":
            return (
                _("Current writable family tree"),
                _(
                    "Scans people to rebuild name and gender statistics; "
                    "person record content is retained."
                ),
            )
        if plugin.id == "check":
            return (
                _("Current writable family tree"),
                _(
                    "May edit or delete records and references across the "
                    "tree. Repairs are applied while the tool runs; no "
                    "pre-run change preview is provided."
                ),
            )
        if plugin.id == "remove_unused":
            return (
                _("Current writable family tree"),
                _(
                    "Finds unreferenced events, sources, citations, places, "
                    "media, repositories and notes. Only results you mark in "
                    "its review list are rechecked before deletion; newly "
                    "referenced or protected results stop the deletion and "
                    "require a fresh Find. To Do and Link notes are excluded."
                ),
            )
        if plugin.id == "mergecitations":
            return (
                _("Current writable family tree"),
                _(
                    "Merges citations that match the selected page, date and "
                    "confidence rules, combines their available evidence and "
                    "redirects references. Merges run immediately when "
                    "confirmed; review the matching options first."
                ),
            )
        if plugin.id == "reorder_ids":
            return (
                _("Current writable family tree"),
                _(
                    "Changes visible Record IDs for enabled record types "
                    "using the configured prefixes, formats and steps. "
                    "Record handles and content are retained."
                ),
            )
        if plugin.id == "sortevents":
            return (
                _("Current writable family tree"),
                _(
                    "Reorders event references for people matching the "
                    "selected filter and, optionally, their families. "
                    "Event records themselves are unchanged."
                ),
            )
        if plugin.id == "mediaman":
            return (
                _("Current writable family tree"),
                _(
                    "Previews old and proposed media paths before batch replacement "
                    "or absolute/relative conversion. Apply updates media-record "
                    "paths in one database batch transaction; it does not move or rewrite "
                    "files. The reviewed tree, settings and source paths are checked "
                    "again before any records are changed."
                ),
            )
        return (
            _("Current writable family tree"),
            _("Not declared in plugin metadata; see the tool description and options."),
        )
    if plugin.ptype == REPORT:
        scope = (
            _("Current family tree; selected person required")
            if plugin.require_active
            else _("Current family tree")
        )
        return (
            scope,
            _("Report output is determined by its options and filters."),
        )
    return (_("Native extension context"), _("Extension-defined"))


# -------------------------------------------------------------------------
# PluginCatalogue
# -------------------------------------------------------------------------
class PluginCatalogue(Gtk.Box):
    """A native searchable catalogue retaining every registered plugin and launcher."""

    def __init__(self, manager: Any, scope: str, launch: Callable[..., None]) -> None:
        """Build a task panel from metadata; plugin code loads only on activation."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.manager = manager
        self.launch = launch
        self.scope = scope
        self.navigation_destination = "plugins" if scope == "plugins" else "reports"
        self.plugin_manager = GuiPluginManager.get_instance()
        self.registry = PluginRegister.get_instance()
        self.selected: PluginData | PluginRegistrationIssue | None = None
        self.closed = False
        self.hidden: set[str] = set()
        self.failed: set[str] = set()
        self.unavailable: set[str] = set()
        self.set_border_width(16)
        self.get_style_context().add_class("gramps-person-workspace")
        titlebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        titlebar.connect("size-allocate", cb_workspace_pair, 940)
        titlebar.get_style_context().add_class("gramps-library-title")
        heading = Gtk.Box(spacing=12)
        heading.pack_start(
            workspace_icon(
                (
                    "application-x-addon-symbolic"
                    if scope == "plugins"
                    else "document-properties-symbolic"
                ),
                32,
            ),
            False,
            False,
            0,
        )
        self.title = text_label(
            _("Add-ons") if scope == "plugins" else _("Reports & tools"),
            "gramps-person-name",
        )
        heading.pack_start(self.title, True, True, 0)
        titlebar.pack_start(heading, True, True, 0)
        actions = workspace_grid(_("Publishing and extensions"), 3)
        for label, action in (
            (_("Compose a book"), "win.Books"),
            (_("Browse add-ons and updates"), "win.AddonManager"),
            (_("Plugin status"), "win.PluginStatus"),
        ):
            button = Gtk.Button(label=label)
            button.set_action_name(action)
            actions.add(button)
        titlebar.pack_start(actions, False, False, 0)
        self.pack_start(titlebar, False, False, 0)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(
            _("Search by name, purpose, author or plugin ID")
        )
        self.search.get_accessible().set_name(_("Search catalogue"))
        self.search.connect("search-changed", self.cb_filter)
        self.search.connect("activate", self.cb_search_activate)
        filters = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        filters.connect("size-allocate", cb_workspace_pair, 860)
        filters.pack_start(self.search, True, True, 0)
        controls = Gtk.Box(spacing=12)
        filters.pack_start(controls, False, False, 0)
        self.kind = Gtk.ComboBoxText()
        for ident, label in (
            ("all", _("Reports and tools")),
            ("reports", _("Reports")),
            ("tools", _("Tools")),
            ("plugins", _("All extensions")),
        ):
            self.kind.append(ident, label)
        self.kind.set_active_id(scope)
        self.kind.get_accessible().set_name(_("Catalogue type"))
        self.kind.connect("changed", self.cb_kind)
        controls.pack_start(self.kind, False, False, 0)
        self.include_hidden = Gtk.CheckButton(label=_("Include hidden"))
        self.include_hidden.set_active(scope == "plugins")
        self.include_hidden.connect("toggled", self.cb_filter)
        controls.pack_start(self.include_hidden, False, False, 0)
        self.attention = Gtk.CheckButton(label=_("Needs attention"))
        self.attention.connect("toggled", self.cb_filter)
        controls.pack_start(self.attention, False, False, 0)
        refresh = Gtk.Button.new_from_icon_name(
            "view-refresh-symbolic", Gtk.IconSize.BUTTON
        )
        refresh.set_tooltip_text(_("Refresh catalogue status"))
        refresh.connect("clicked", self.cb_reload)
        controls.pack_start(refresh, False, False, 0)
        self.pack_start(filters, False, False, 0)
        self.count = text_label("")
        self.pack_start(self.count, False, False, 0)
        self.split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.split.set_position(450)
        self.split.connect("size-allocate", self.cb_split_layout)
        self.pack_start(self.split, True, True, 0)
        self.store = Gtk.ListStore(object, str, str, str, str, str)
        self.filtered = self.store.filter_new()
        self.filtered.set_visible_func(self.cb_visible)
        self.tree = Gtk.TreeView(model=self.filtered)
        self.tree.set_headers_visible(True)
        self.tree.set_search_column(1)
        self.tree.get_accessible().set_name(_("Catalogue entries"))
        for index, label in ((1, _("Name")), (2, _("Category")), (5, _("Status"))):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ypad", 10)
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(label, renderer, text=index)
            column.set_resizable(True)
            column.set_expand(index == 1)
            column.set_min_width(140)
            self.tree.append_column(column)
        self.tree.set_tooltip_column(4)
        self.tree.get_selection().connect("changed", self.cb_selected)
        self.tree.connect("row-activated", self.cb_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(260, -1)
        scroll.add(self.tree)
        self.split.pack1(scroll, resize=True, shrink=True)
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.details.set_border_width(18)
        self.details.get_style_context().add_class("gramps-person-card")
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        detail_scroll.add(self.details)
        self.split.pack2(detail_scroll, resize=True, shrink=True)
        self.reload_signal = self.plugin_manager.connect(
            "plugins-reloaded", self.cb_reload
        )
        self.database_signals = [
            manager.dbstate.connect(signal, self.cb_database)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("destroy", self.cb_destroy)
        self.connect("map", self.cb_database)
        self.cb_reload()

    def cb_split_layout(self, split: Gtk.Paned, allocation: Gdk.Rectangle) -> None:
        """Preserve the chosen report, tool or extension when the view narrows."""
        unit = split.create_pango_layout("0").get_pixel_size()[0]
        narrow = allocation.width < max(800, unit * 96)
        orientation = Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL
        if allocation.width > 1 and split.get_orientation() != orientation:
            split.set_orientation(orientation)
            split.set_position(
                allocation.height * 2 // 5 if narrow else allocation.width // 2
            )

    def entry_state(self, entry: PluginData | PluginRegistrationIssue) -> str:
        """Keep hidden, unsupported, unavailable and rejected states distinct."""
        if isinstance(entry, PluginRegistrationIssue):
            return ISSUE_STATES.get(entry.code, _("Needs attention"))
        state = _("Hidden from menus") if entry.id in self.hidden else _("Registered")
        if entry.id in self.failed:
            state += " · " + (
                _("Unavailable")
                if entry.id in self.unavailable
                else _("Last load failed")
            )
        if not entry.supported:
            state += " · " + _("Unsupported")
        return state

    def cb_reload(self, *args: Any) -> None:
        """Refresh metadata after installation/hiding without importing plugin code."""
        previous = self.selected.id if self.selected else None
        self.hidden = self.plugin_manager.get_hidden_plugin_ids()
        failures = self.plugin_manager.get_fail_list()
        self.failed = {
            plugin.id for _filename, _error, plugin in failures if plugin is not None
        }
        self.unavailable = {
            plugin.id
            for _filename, error, plugin in failures
            if plugin is not None and isinstance(error[1], UnavailableError)
        }
        self.store.clear()
        plugins = [
            plugin for kind in PTYPE_STR for plugin in self.registry.type_plugins(kind)
        ]
        for plugin in sorted(plugins, key=lambda item: (item.name.casefold(), item.id)):
            category = plugin_category(plugin)
            search = " ".join(
                (
                    plugin.name,
                    plugin.id,
                    plugin.description or "",
                    category,
                    " ".join(plugin.authors),
                )
            ).casefold()
            state = self.entry_state(plugin)
            self.store.append(
                (
                    plugin,
                    plugin.name,
                    category,
                    search + " " + state.casefold(),
                    plugin.description or "",
                    state,
                )
            )
        issues = list(self.registry.get_registration_issues())
        registered_ids = {plugin.id for plugin in plugins}
        for filename, error, plugin in failures:
            if plugin is None or plugin.id not in registered_ids:
                issues.append(
                    PluginRegistrationIssue(
                        str(filename),
                        (
                            "unavailable"
                            if isinstance(error[1], UnavailableError)
                            else "load"
                        ),
                        _("Open Plugin status for the native diagnostic details."),
                        plugin,
                    )
                )
        for issue in issues:
            affected = issue.plugin
            name = affected.name if affected else Path(issue.path).name
            category = plugin_category(affected) if affected else _("Registration file")
            state = self.entry_state(issue)
            search = " ".join(
                (
                    name,
                    category,
                    state,
                    issue.message,
                    issue.path,
                    affected.id if affected else "",
                )
            ).casefold()
            self.store.append((issue, name, category, search, issue.message, state))
        self.cb_filter()
        if previous:
            for row in self.filtered:
                if row[0].id == previous:
                    self.tree.get_selection().select_iter(row.iter)
                    break

    def cb_kind(self, widget: Gtk.ComboBoxText) -> None:
        """Switch catalogue scope without rebuilding or loading extensions."""
        self.scope = widget.get_active_id() or "all"
        if self.scope == "plugins":
            self.include_hidden.set_active(True)
        self.cb_filter()

    def cb_visible(
        self, model: Gtk.TreeModel, node: Gtk.TreeIter, data: Any = None
    ) -> bool:
        """Search all metadata while honouring native hidden-plugin preferences."""
        return self.matches_filters(model, node, include_attention=True)

    def matches_filters(
        self, model: Gtk.TreeModel, node: Gtk.TreeIter, include_attention: bool
    ) -> bool:
        """Apply current catalogue filters, optionally ignoring attention status."""
        entry = model[node][0]
        plugin = entry.plugin if isinstance(entry, PluginRegistrationIssue) else entry
        kinds = {"reports": (REPORT,), "tools": (TOOL,), "all": (REPORT, TOOL)}
        if self.scope in kinds and (
            plugin is None or plugin.ptype not in kinds[self.scope]
        ):
            return False
        if plugin and plugin.id in self.hidden and not self.include_hidden.get_active():
            return False
        if (
            include_attention
            and self.attention.get_active()
            and not (
                isinstance(entry, PluginRegistrationIssue)
                or (plugin and (plugin.id in self.failed or not plugin.supported))
            )
        ):
            return False
        return all(
            word in model[node][3] for word in self.search.get_text().casefold().split()
        )

    def has_entries_without_attention(self) -> bool:
        """Check whether other active filters still have catalogue matches."""
        return any(
            self.matches_filters(self.store, row.iter, include_attention=False)
            for row in self.store
        )

    def cb_filter(self, *args: Any) -> None:
        """Keep an explicit empty result and select an available native entry."""
        self.filtered.refilter()
        count = len(self.filtered)
        self.count.set_text(
            ngettext("%d catalogue entry", "%d catalogue entries", count) % count
        )
        if self.tree.get_selection().get_selected()[1] is None:
            first = self.filtered.get_iter_first()
            if first is not None:
                self.tree.get_selection().select_iter(first)
            else:
                self.selected = None
                self.render_details()

    def cb_search_activate(self, *args: Any) -> None:
        """Apply the latest query before moving focus to a matching entry."""
        if self.closed:
            return
        self.cb_filter()
        first = self.filtered.get_iter_first()
        if first is None:
            self.search.grab_focus()
            return
        self.tree.get_selection().select_iter(first)
        self.tree.grab_focus()
        self.tree.scroll_to_cell(self.filtered.get_path(first))

    def cb_selected(self, selection: Gtk.TreeSelection) -> None:
        """Show full literal metadata and native entry-point prerequisites."""
        model, node = selection.get_selected()
        self.selected = model[node][0] if node is not None else None
        self.render_details()

    def render_details(self) -> None:
        """Keep options, formats, styles and tool-specific warnings with their owner."""
        for child in self.details.get_children():
            child.destroy()
        plugin = self.selected
        if plugin is None:
            if self.attention.get_active() and self.has_entries_without_attention():
                self.details.pack_start(
                    text_label(
                        _(
                            "No entries needing attention match these filters. "
                            "Turn off Needs attention to view other entries "
                            "within the current catalogue type and search."
                        )
                    ),
                    False,
                    False,
                    0,
                )
                show_all = Gtk.Button(label=_("Show all statuses"))
                show_all.connect("clicked", self.cb_show_all_statuses)
                self.details.pack_start(show_all, False, False, 0)
                self.details.show_all()
                return
            self.details.pack_start(
                text_label(
                    _("No matching entries. Change the search or catalogue type.")
                ),
                False,
                False,
                0,
            )
            self.details.show_all()
            return
        if isinstance(plugin, PluginRegistrationIssue):
            self.render_issue(plugin)
            return
        self.details.pack_start(
            text_label(plugin.name, "gramps-person-name"), False, False, 0
        )
        self.details.pack_start(
            text_label(plugin_category(plugin), "gramps-person-badge"), False, False, 0
        )
        self.details.pack_start(text_label(plugin.description), False, False, 0)
        state = self.entry_state(plugin)
        fields = [
            (_("Status"), state),
            (_("Entry points"), plugin_modes(plugin)),
            (_("Version"), plugin.version),
            (_("Authors"), ", ".join(plugin.authors)),
            (_("Plugin ID"), plugin.id),
        ]
        if plugin.ptype in (REPORT, TOOL):
            scope, impact = scope_summary(plugin)
            fields.extend(((_("Data scope"), scope), (_("Affected records"), impact)))
        for label, value in fields:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            row.pack_start(text_label(label, "gramps-person-section"), False, False, 0)
            row.pack_start(text_label(str(value or "—")), False, False, 0)
            self.details.pack_start(row, False, False, 0)
        reason = launch_reason(plugin, self.manager, self.hidden)
        if plugin.ptype in (REPORT, TOOL):
            action = Gtk.Button(
                label=(
                    _("Open report options")
                    if plugin.ptype == REPORT
                    else _("Open tool")
                )
            )
            action.set_sensitive(not reason)
            action.connect("clicked", self.cb_launch)
            action.get_style_context().add_class("suggested-action")
            self.details.pack_start(action, False, False, 0)
            self.details.reorder_child(action, 3)
        elif plugin.ptype in (VIEW, GRAMPLET):
            self.render_configuration_owners(plugin)
            reason = ""
        if reason:
            self.details.pack_start(text_label(reason), False, False, 0)
        if plugin.id in self.hidden:
            show = Gtk.Button(label=_("Show in menus"))
            show.connect("clicked", self.cb_unhide)
            self.details.pack_start(show, False, False, 0)
        if plugin.help_url:
            help_button = Gtk.Button(label=_("Plugin documentation"))
            help_button.connect("clicked", self.cb_help)
            self.details.pack_start(help_button, False, False, 0)
        technical = Gtk.Expander(label=_("Location and requirements"))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.pack_start(text_label(str(plugin.directory or "")), False, False, 0)
        for title, requirements in (
            (_("Required Python modules"), plugin.requires_mod),
            (_("Required GTK modules"), plugin.requires_gi),
            (_("Required programs"), plugin.requires_exe),
            (_("Required plugins"), plugin.depends_on),
        ):
            if requirements:
                content.pack_start(
                    text_label(
                        title + ": " + ", ".join(str(item) for item in requirements)
                    ),
                    False,
                    False,
                    0,
                )
        technical.add(content)
        self.details.pack_start(technical, False, False, 0)
        self.details.show_all()

    def render_configuration_owners(self, plugin: PluginData) -> None:
        """Offer explicit native-owner selection with no option construction."""
        self.details.pack_start(
            text_label(_("Running instances"), "gramps-person-section"), False, False, 0
        )
        owners = configuration_owners(plugin, self.manager)
        if not owners:
            self.details.pack_start(
                text_label(
                    _(
                        "No running instance is available. Open the extension from its native view or Research Widget menu, then refresh the catalogue to choose its settings."
                    )
                ),
                False,
                False,
                0,
            )
            return
        self.details.pack_start(
            text_label(
                _(
                    "Choose the exact owner to open its native configuration. Existing settings windows and unfinished controls are retained; this does not add, remove, dock or detach an instance."
                )
            ),
            False,
            False,
            0,
        )
        store = Gtk.ListStore(object, str, str, str, str)
        for owner in owners:
            view_title = _("%(category)s · %(view)s") % {
                "category": owner.page.get_translated_category(),
                "view": owner.page.get_title(),
            }
            store.append(
                (
                    owner,
                    view_title,
                    owner.pane_title,
                    owner.instance_title,
                    " · ".join((view_title, owner.pane_title, owner.instance_title)),
                )
            )
        tree = Gtk.TreeView(model=store)
        tree.get_accessible().set_name(_("Running extension owners"))
        tree.set_tooltip_column(4)
        for index, label in ((1, _("View")), (2, _("Pane")), (3, _("Instance"))):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(label, renderer, text=index)
            column.set_resizable(True)
            column.set_expand(True)
            tree.append_column(column)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(120)
        scroll.set_max_content_height(260)
        scroll.set_propagate_natural_height(True)
        scroll.add(tree)
        self.details.pack_start(scroll, False, False, 0)
        action = Gtk.Button(
            label=(
                _("Configure selected instance")
                if plugin.ptype == GRAMPLET
                else _("Configure selected view")
            )
        )
        action.set_sensitive(False)
        selection = tree.get_selection()
        selection.connect("changed", self.cb_configuration_selected, action)
        action.connect("clicked", self.cb_configure_owner, plugin, selection)
        self.details.pack_start(action, False, False, 0)
        if len(owners) == 1:
            selection.select_path(Gtk.TreePath.new_from_indices([0]))

    def cb_configuration_selected(
        self, selection: Gtk.TreeSelection, button: Gtk.Button
    ) -> None:
        """Enable configuration only after an exact native owner is selected."""
        button.set_sensitive(selection.get_selected()[1] is not None)

    def cb_configure_owner(
        self, button: Gtk.Button, plugin: PluginData, selection: Gtk.TreeSelection
    ) -> None:
        """Re-resolve registry and live ownership before native configuration."""
        if self.closed or self.selected is not plugin:
            return
        model, node = selection.get_selected()
        if node is None:
            return
        owner = model[node][0]
        current = next(
            (
                item
                for item in self.registry.type_plugins(plugin.ptype)
                if item.id == plugin.id
            ),
            None,
        )
        if current is not plugin or not any(
            owner.matches(item) for item in configuration_owners(plugin, self.manager)
        ):
            self.cb_reload()
            return
        location = next(
            (
                key
                for key, index in self.manager.page_lookup.items()
                if index < len(self.manager.pages)
                and self.manager.pages[index] is owner.page
            ),
            None,
        )
        if location is None:
            self.cb_reload()
            return
        try:
            page = self.manager.goto_page(*location)
            if page is not owner.page or not any(
                owner.matches(item)
                for item in configuration_owners(plugin, self.manager)
            ):
                if not self.closed:
                    self.cb_reload()
                return
            if owner.gramplet is None:
                page.configure()
            elif not page.configure_gramplet(owner.gramplet):
                ErrorDialog(
                    _("Instance settings are not available in this window"),
                    _(
                        "The native view settings remain open. This instance may have no options, or it may have been added after that settings window opened. Keep any unfinished input; close the settings window and open it again when ready to include the current instances."
                    ),
                    parent=self.manager.uistate.window,
                )
        except Exception:
            LOG.exception("Native extension configuration failed")
            ErrorDialog(
                _("Unable to open extension settings"),
                _(
                    "The selected native owner could not open its configuration. Existing windows and instance placement are retained. See the local error details before trying again."
                ),
                parent=self.manager.uistate.window,
            )
        if not self.closed:
            self.cb_reload()

    def cb_show_all_statuses(self, button: Gtk.Button) -> None:
        """Clear only the attention filter and return focus to its control."""
        self.attention.set_active(False)
        self.attention.grab_focus()

    def render_issue(self, issue: PluginRegistrationIssue) -> None:
        """Explain rejected local code without offering unsafe launch or unhide actions."""
        plugin = issue.plugin
        name = plugin.name if plugin else Path(issue.path).name
        for text, style in (
            (name, "gramps-person-name"),
            (self.entry_state(issue), "gramps-person-badge"),
            (issue.message, ""),
            (plugin.description if plugin else "", ""),
            (_("Location"), "gramps-person-section"),
            (issue.path, ""),
        ):
            if text:
                self.details.pack_start(text_label(text, style), False, False, 0)
        if plugin:
            for title, value in (
                (_("Plugin ID"), plugin.id),
                (_("Version"), plugin.version),
                (_("Required Python modules"), plugin.requires_mod),
                (_("Required GTK modules"), plugin.requires_gi),
                (_("Required programs"), plugin.requires_exe),
                (_("Required plugins"), plugin.depends_on),
            ):
                if value:
                    self.details.pack_start(
                        text_label(title + ": " + str(value)), False, False, 0
                    )
        status = Gtk.Button(label=_("Open Plugin status"))
        status.connect(
            "clicked", self.cb_issue_status, PluginDiagnostic.registration(issue)
        )
        self.details.pack_start(status, False, False, 0)
        addons = Gtk.Button(label=_("Browse add-ons and updates"))
        addons.set_action_name("win.AddonManager")
        self.details.pack_start(addons, False, False, 0)
        self.details.show_all()

    def cb_issue_status(self, button: Gtk.Button, diagnostic: PluginDiagnostic) -> None:
        """Hand the exact issue reading to native status without looking up its ID."""
        from gramps.gui.plug import PluginWindows

        try:
            PluginWindows.PluginStatus(
                self.manager.dbstate,
                self.manager.uistate,
                [],
                diagnostic=diagnostic,
            )
        except WindowActiveError:
            status = self.manager.uistate.gwm.get_item_from_id(
                PluginWindows.PluginStatus
            )
            if status is not None:
                status.focus_diagnostic(diagnostic)

    def cb_launch(self, *args: Any) -> None:
        """Recheck live tree, hidden state and registry identity before dispatch."""
        plugin = self.selected
        if plugin is None or isinstance(plugin, PluginRegistrationIssue):
            return
        current = next(
            (
                item
                for item in self.registry.type_plugins(plugin.ptype)
                if item.id == plugin.id
            ),
            None,
        )
        if current is None or current is not plugin:
            self.cb_reload()
            return
        if launch_reason(
            plugin, self.manager, self.plugin_manager.get_hidden_plugin_ids()
        ):
            self.cb_reload()
            return
        self.launch(plugin, self.manager.dbstate, self.manager.uistate)
        if not self.closed:
            self.cb_reload()

    def cb_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the selected native report or tool from keyboard or double click."""
        self.cb_launch()

    def cb_unhide(self, button: Gtk.Button) -> None:
        """Use the native plugin manager so menus and other views refresh together."""
        if (
            self.selected
            and not isinstance(self.selected, PluginRegistrationIssue)
            and self.selected.id in self.plugin_manager.get_hidden_plugin_ids()
        ):
            self.plugin_manager.unhide_plugin(self.selected.id)

    def cb_help(self, button: Gtk.Button) -> None:
        """Open the plugin's registered help using the native documentation route."""
        if (
            self.selected
            and not isinstance(self.selected, PluginRegistrationIssue)
            and self.selected.help_url
        ):
            display_help(self.selected.help_url)

    def cb_database(self, *args: Any) -> None:
        """Refresh prerequisites without retaining a database object."""
        self.cb_reload()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect observers when a task closes or its tree changes."""
        self.closed = True
        self.plugin_manager.disconnect(self.reload_signal)
        for signal in self.database_signals:
            self.manager.dbstate.disconnect(signal)
