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
"""Native integration accounts, capabilities and provider workflow discovery."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any
from threading import Thread
import os

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config
from gramps.gen.db import DbReadBase
from gramps.gen.dbstate import DbState
from gramps.gen.fs.hints import review_history
from gramps.gen.fs.policy import ORIGIN_TAG
from gramps.gen.plug._pluginreg import PluginData
from gramps.gen.types import PersonHandle
from gramps.gen.utils.services import SERVICES_BY_NAME, ServiceTask
from gramps.gui.configure import GrampsPreferences
from gramps.gui.hintscreening import HintQueue, HistoricalHints
from gramps.gui.recordsearch import RecordSearch, ServiceDirectory
from gramps.gui.displaystate import DisplayState
from gramps.gui.fs.session import get_active_session
from gramps.gui.integrationstatus import (
    comparison_status_label,
    desktop_bridge_status,
    familysearch_account,
    familysearch_status,
    linked_familysearch_id,
    open_familysearch_comparison,
    provider_icon,
    show_stale_comparison,
)
from gramps.gui.views.pageview import PageView
from gramps.gui.workspace import workspace_icon

_ = glocale.translation.gettext


def connection_text(value: str, style: str = "") -> Gtk.Label:
    """Wrap even long account identifiers without interpreting them as markup."""
    label = Gtk.Label(label=value, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(40)
    label.set_selectable(False)
    if style:
        label.get_style_context().add_class(style)
    return label


def connection_button(title: str) -> Gtk.Button:
    """Keep the complete action available at large text sizes."""
    button = Gtk.Button(label=title)
    button.set_size_request(-1, 44)
    label = button.get_child()
    if isinstance(label, Gtk.Label):
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_justify(Gtk.Justification.CENTER)
    return button


# -------------------------------------------------------------------------
# ConnectionsView
# -------------------------------------------------------------------------
class ConnectionsView(PageView):
    """Keep real account status distinct from unavailable provider capabilities."""

    def __init__(
        self, pdata: PluginData, dbstate: DbState, uistate: DisplayState
    ) -> None:
        """Observe tree changes while retaining native account/settings entrypoints."""
        self.body: Gtk.Box | None = None
        self.tabs: Gtk.Notebook | None = None
        self.activity: list[str] = []
        self.signing_out = False
        self.selected_provider = "FamilySearch"
        super().__init__(_("Connections"), pdata, dbstate, uistate)
        dbstate.connect("database-changed", self.cb_database_changed)
        dbstate.connect("no-database", self.cb_database_closed)

    def navigation_type(self) -> None:
        """Account settings do not create a separate record history."""
        return None

    def get_stock(self) -> str:
        """Return a native integration icon."""
        return "network-workgroup-symbolic"

    def get_viewtype_stock(self) -> str:
        """Return the account view's icon."""
        return self.get_stock()

    def build_widget(self) -> Gtk.Widget:
        """Build a native, keyboard-accessible account settings surface."""
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.set_border_width(16)
        self.body.set_name("integration-accounts")
        self.body.connect("destroy", self.cb_destroy_body)
        scroll = Gtk.ScrolledWindow()
        backdrop = Gtk.EventBox()
        backdrop.get_style_context().add_class("gramps-person-backdrop")
        backdrop.add(self.body)
        scroll.add(backdrop)
        self.build_tree()
        return scroll

    def cb_database_changed(self, database: DbReadBase) -> None:
        """Clear tree-specific transient activity and refresh current context."""
        self._change_db(database)
        self.activity.clear()
        self.build_tree()

    def build_interface(self) -> Gtk.Paned:
        """Keep account details visible while preserving saved add-on panel layouts."""
        widget = super().build_interface()
        for bar in (self.sidebar, self.bottombar):
            if bar is not None and bar.empty and not os.path.exists(bar.configfile):
                bar.hide()
        return widget

    def cb_database_closed(self, *args: Any) -> None:
        """Remove the prior tree's transient information on close."""
        self.activity.clear()
        self.build_tree()

    def card(self, title: str, text: str) -> Gtk.Box:
        """Create a provider section with a clear heading and explanation."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("gramps-person-card")
        box.pack_start(connection_text(title, "gramps-person-section"), False, False, 0)
        box.pack_start(connection_text(text), False, False, 0)
        return box

    def build_tree(self) -> None:
        """Read local status only; never sign in, probe or download while rendering."""
        if self.body is None:
            return
        selected = self.tabs.get_current_page() if self.tabs else 0
        for child in self.body.get_children():
            child.destroy()
        heading = connection_text(_("Connections"), "gramps-person-name")
        heading.set_selectable(False)
        titlebar = Gtk.Box(spacing=16)
        titlebar.pack_start(heading, True, True, 0)
        add = Gtk.MenuButton(label=_("Add"))
        add.get_accessible().set_name(_("Add integration"))
        add.set_size_request(-1, 44)
        add.set_image(
            Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.MENU)
        )
        add.set_always_show_image(True)
        add.get_style_context().add_class("suggested-action")
        menu = Gtk.Menu()
        browse = Gtk.MenuItem(label=_("Browse services"))
        menu.append(browse)
        for label, callback in (
            (_("FamilySearch account"), self.cb_sign_in),
            (_("Integration settings"), self.cb_settings),
        ):
            item = Gtk.MenuItem(label=label)
            if callback == self.cb_sign_in:
                item.set_sensitive(
                    bool(config.get("familysearch.enable")) and not self.signing_out
                )
            item.connect("activate", callback)
            menu.append(item)
        addons_item = Gtk.MenuItem(label=_("Manage integration add-ons"))
        addons_item.set_action_name("win.AddonManager")
        menu.append(addons_item)
        menu.show_all()
        add.set_popup(menu)
        titlebar.pack_end(add, False, False, 0)
        self.body.pack_start(titlebar, False, False, 0)
        self.body.pack_start(
            connection_text(
                _("Manage integration accounts, capabilities and data access.")
            ),
            False,
            False,
            0,
        )
        tree = (
            self.dbstate.db.get_dbname() or _("Unnamed family tree")
            if self.dbstate.is_open()
            else _("No family tree open")
        )
        tabs = Gtk.Notebook()
        tabs.get_style_context().add_class("gramps-person-tabs")
        tabs.set_scrollable(True)
        self.body.pack_start(tabs, True, True, 0)
        self.tabs = tabs
        search_panel = RecordSearch(self.dbstate, self.uistate)

        def cb_open_search(method: str) -> None:
            """Reject retired pages and never carry consent between searches."""
            if (
                self.tabs is None
                or self.tabs is not tabs
                or not search_panel.select_method(method)
            ):
                return
            tabs.set_current_page(tabs.page_num(search_panel))
            search_panel.entries.get("terms", search_panel.method).grab_focus()

        def cb_open_section(section: ServiceTask) -> None:
            """Navigate to the real account or hints page, never an authentication flow."""
            if self.tabs is None or self.tabs is not tabs:
                return
            if section is ServiceTask.ACCOUNT:
                tabs.set_current_page(tabs.page_num(accounts))
                self.select_provider("FamilySearch")
            elif section is ServiceTask.HINTS:
                tabs.set_current_page(tabs.page_num(hints))
                tabs.grab_focus()

        directory = ServiceDirectory(
            self.dbstate, self.uistate, cb_open_search, cb_open_section
        )

        def cb_open_service(widget: Gtk.Widget, provider: str = "") -> None:
            """Reveal a specific service even when the previous filters exclude it."""
            if (
                self.tabs is None
                or self.tabs is not tabs
                or provider
                and provider not in SERVICES_BY_NAME
            ):
                return
            if provider and not directory.choice.set_active_id(provider):
                directory.task.set_active_id(ServiceTask.ALL.value)
                directory.filter.set_text("")
                directory.choice.set_active_id(provider)
            tabs.set_current_page(tabs.page_num(directory))
            if provider:
                directory.focus_service()
            else:
                directory.filter.grab_focus()

        browse.connect("activate", cb_open_service)
        accounts = Gtk.FlowBox()
        accounts.set_selection_mode(Gtk.SelectionMode.NONE)
        accounts.set_homogeneous(False)
        accounts.set_min_children_per_line(1)
        accounts.set_max_children_per_line(2)
        accounts.set_column_spacing(14)
        accounts.set_row_spacing(14)
        catalogue = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        catalogue.set_valign(Gtk.Align.START)
        details.set_valign(Gtk.Align.START)
        accounts.add(catalogue)
        accounts.add(details)
        status, logged = familysearch_status()
        account_list = self.card(
            _("Accounts and searches"),
            _("Choose a service to see its available actions."),
        )
        catalogue.pack_start(account_list, False, False, 0)
        self.provider_rows: dict[str, Gtk.Box] = {}
        for provider, state in (
            ("FamilySearch", status),
            ("Open Archives / Open Archieven", _("Records and matches · no key")),
            ("WikiTree", _("Public profiles · no key")),
            ("Geni", _("Public profiles · token required")),
            (
                "Genealogy Online / Genealogie Online",
                _("Publication comparison · token required"),
            ),
            ("Gramps Web", _("Synchronisation via add-on")),
        ):
            row = self.provider_row(provider, state)
            self.provider_rows[provider] = row
            account_list.pack_start(row, False, False, 0)
        all_services = connection_button(_("Browse all services"))
        all_services.connect("clicked", cb_open_service)
        account_list.pack_start(all_services, False, False, 0)
        partners = self.card(
            _("Manual file exchange"),
            _("Online hints and account access require separate provider approval."),
        )
        for provider in ("MyHeritage", "Ancestry", "Findmypast"):
            row = self.provider_row(provider, _("Compare or prepare GEDCOM"))
            self.provider_rows[provider] = row
            partners.pack_start(row, False, False, 0)
        catalogue.pack_start(partners, False, False, 0)
        familysearch = self.card("FamilySearch", status)
        familysearch.get_style_context().add_class("gramps-account-detail")
        name, status_label = familysearch.get_children()
        familysearch.remove(name)
        familysearch.remove(status_label)
        provider_heading = Gtk.Box(spacing=16)
        provider_heading.pack_start(
            self.provider_mark("FamilySearch", 48), False, False, 0
        )
        provider_name = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        name.get_style_context().add_class("gramps-account-name")
        provider_name.pack_start(name, False, False, 0)
        provider_name.pack_start(status_label, False, False, 0)
        provider_heading.pack_start(provider_name, True, True, 0)
        familysearch.pack_start(provider_heading, False, False, 0)
        account_grid = Gtk.Grid(column_spacing=28, row_spacing=10)
        for index, (title, value) in enumerate(
            (
                (_("Account"), familysearch_account()),
                (_("Linked to"), tree),
                (_("Hints"), _("Application approval required")),
                (_("Review local changes"), _("Individual choices in comparison")),
            )
        ):
            account_grid.attach(connection_text(title), 0, index, 1, 1)
            value_label = connection_text(value)
            value_label.set_hexpand(True)
            account_grid.attach(value_label, 1, index, 1, 1)
        account_grid.attach(connection_text(_("Website writes")), 0, 4, 1, 1)
        writes = self.website_write_control()
        account_grid.attach(writes, 1, 4, 1, 1)
        familysearch.pack_start(Gtk.Separator(), False, False, 6)
        familysearch.pack_start(account_grid, False, False, 8)
        controls = Gtk.FlowBox()
        controls.get_style_context().add_class("gramps-account-actions")
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_homogeneous(True)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        controls.set_max_children_per_line(2)
        controls.set_min_children_per_line(1)
        for label, callback in (
            (_("Sign in"), self.cb_sign_in),
            (_("Sign out of Gramps"), self.cb_sign_out),
            (_("Integration settings"), self.cb_settings),
            (_("Refresh status"), self.cb_refresh),
        ):
            button = connection_button(label)
            button.connect("clicked", callback)
            if callback == self.cb_sign_out:
                button.set_sensitive(logged and not self.signing_out)
                button.get_style_context().add_class("destructive-action")
            elif callback == self.cb_sign_in:
                button.set_sensitive(
                    bool(config.get("familysearch.enable")) and not self.signing_out
                )
                button.set_image(workspace_icon("external-link-symbolic", 18))
                button.set_always_show_image(True)
            controls.add(button)
        familysearch.pack_start(Gtk.Separator(), False, False, 6)
        familysearch.pack_start(controls, False, False, 0)
        notice = Gtk.Box(spacing=12)
        notice.get_style_context().add_class("gramps-account-notice")
        notice.pack_start(
            workspace_icon("dialog-information-symbolic", 20),
            False,
            False,
            0,
        )
        notice.pack_start(
            connection_text(
                _(
                    "Compare tree profiles and import selected sources. Approved applications can check record hints in Hints."
                ),
                "gramps-caption",
            ),
            True,
            True,
            0,
        )
        familysearch.pack_start(notice, False, False, 6)
        self.provider_cards = Gtk.Stack()
        self.provider_cards.set_homogeneous(False)
        self.provider_cards.add_named(familysearch, "FamilySearch")
        for provider in self.provider_rows:
            service = SERVICES_BY_NAME[provider]
            if provider == "FamilySearch":
                provider_detail = familysearch
                review = connection_button(_("Review FamilySearch hints"))
                review.connect(
                    "clicked", lambda button: cb_open_section(ServiceTask.HINTS)
                )
                provider_detail.pack_start(review, False, False, 0)
            else:
                provider_detail = self.card(service.name, service.guidance)
                if service.methods:
                    provider_detail.pack_start(
                        directory.provider_actions(service), False, False, 0
                    )
                self.provider_cards.add_named(provider_detail, provider)
            options = connection_button(_("View service options"))
            options.get_accessible().set_description(service.name)
            options.connect("clicked", cb_open_service, provider)
            provider_detail.pack_start(options, False, False, 0)
            if provider != "FamilySearch":
                provider_detail.pack_start(
                    self.native_action(
                        _("Manage integration add-ons"), "win.AddonManager"
                    ),
                    False,
                    False,
                    0,
                )
                settings = connection_button(_("Integration settings"))
                settings.connect("clicked", self.cb_settings)
                provider_detail.pack_start(settings, False, False, 0)
        details.pack_start(self.provider_cards, False, False, 0)
        automation = self.card(
            _("AI & automation"), _("Review approved local data with scoped tools.")
        )
        bridge = Gtk.Box(spacing=12)
        bridge.get_style_context().add_class("gramps-provider-row")
        bridge.pack_start(
            workspace_icon("computer-symbolic", 24),
            False,
            False,
            0,
        )
        bridge_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        bridge_text.pack_start(
            connection_text(_("Gramps AI Desktop / MCP"), "gramps-person-section"),
            False,
            False,
            0,
        )
        bridge_text.pack_start(
            connection_text(desktop_bridge_status(), "dim-label"), False, False, 0
        )
        bridge.pack_start(bridge_text, True, True, 0)
        automation.pack_start(bridge, False, False, 4)
        automation.pack_start(
            connection_text(
                _("Review and data access: managed by the desktop add-on.")
            ),
            False,
            False,
            0,
        )
        restriction = Gtk.Expander(label=_("Provider restrictions"))
        restriction.add(
            connection_text(
                _(
                    "FamilySearch-supplied content must not be passed to AI tools. Enforcement by the external desktop add-on has not been verified here."
                )
            )
        )
        automation.pack_start(restriction, False, False, 0)
        details.pack_start(automation, False, False, 0)
        addons = Gtk.Button(label=_("Manage add-ons"))
        addons.set_action_name("win.AddonManager")
        addons.set_valign(Gtk.Align.CENTER)
        addons.get_style_context().add_class("gramps-account-secondary")
        automation_title = automation.get_children()[0]
        automation.remove(automation_title)
        automation_header = Gtk.Box(spacing=12)
        automation_header.pack_start(automation_title, True, True, 0)
        automation_header.pack_end(addons, False, False, 0)
        automation.pack_start(automation_header, False, False, 0)
        automation.reorder_child(automation_header, 0)
        hints = self.card(
            _("Hints and matches"),
            _(
                "Look for records on Open Archives using a name and birth year you enter. No tree details are sent automatically."
            ),
        )
        matches = connection_button(_("Find Open Archives matches"))
        matches.connect("clicked", lambda button: cb_open_search("match"))
        hints.pack_start(matches, False, False, 0)
        hints.pack_start(
            connection_text(_("FamilySearch"), "gramps-person-section"), False, False, 0
        )
        hints.pack_start(
            connection_text(
                _(
                    "Compare a linked profile, look for duplicate profiles or review historical records. Each online lookup requires approved access and sign-in."
                )
            ),
            False,
            False,
            0,
        )
        database = self.dbstate.db
        active_handle = (
            (self.uistate.get_active("Person") or None)
            if self.dbstate.is_open()
            else None
        )
        fsid = linked_familysearch_id(self.dbstate, active_handle)
        hints.pack_start(
            connection_text(
                _("Linked FamilySearch profile: %s") % fsid
                if fsid
                else _(
                    "Select a person with a linked profile to compare their records."
                )
            ),
            False,
            False,
            0,
        )
        compare = connection_button(_("Compare tree record"))
        compare.set_sensitive(
            bool(
                fsid
                and logged
                and config.get("familysearch.enable")
                and not self.dbstate.db.readonly
            )
        )
        stale_status = comparison_status_label()
        compare.connect(
            "clicked",
            self.cb_compare,
            active_handle,
            database,
            fsid,
            stale_status,
        )
        hints.pack_start(compare, False, False, 0)
        if active_handle and fsid:
            hints.pack_start(
                HistoricalHints(self.dbstate, self.uistate, active_handle, fsid),
                False,
                False,
                0,
            )
        identity = connection_button(_("Review a FamilySearch identity"))
        identity.set_sensitive(
            bool(logged and self.dbstate.is_open() and not database.readonly)
        )
        identity.connect("clicked", self.cb_identity)
        hints.pack_start(identity, False, False, 0)
        hints.pack_start(stale_status, False, False, 0)
        hints.pack_start(
            self.native_action(_("Manage hint connectors"), "win.AddonManager"),
            False,
            False,
            0,
        )
        activity = self.card(
            _("Activity in this session"),
            "\n".join(self.activity)
            or _("No account actions from this workspace in the current tree session."),
        )
        hints.pack_start(HintQueue(self.dbstate, self.uistate), False, False, 0)
        activity.pack_start(
            HintQueue(self.dbstate, self.uistate, activity=True), False, False, 0
        )
        controls_page = self.card(
            _("Data controls"),
            _(
                "Existing record privacy and import/export filters remain in force. FamilySearch-supplied content must not be passed to AI tools. This account screen does not enable unrestricted automation or change existing add-on permissions."
            ),
        )
        controls_page.pack_start(
            connection_text(
                _(
                    "Signing out clears the native session credentials. Your browser may remain signed in. Imported local records are not deleted by signing out."
                )
            ),
            False,
            False,
            0,
        )
        data_actions = Gtk.FlowBox()
        data_actions.set_selection_mode(Gtk.SelectionMode.NONE)
        data_actions.set_min_children_per_line(1)
        data_actions.set_max_children_per_line(3)
        for title, action in (
            (_("Import records"), "win.Import"),
            (_("Export and privacy filters"), "win.Export"),
            (_("Manage add-ons"), "win.AddonManager"),
        ):
            data_actions.add(self.native_action(title, action))
        settings = Gtk.Button(label=_("Integration settings"))
        settings.connect("clicked", self.cb_settings)
        data_actions.add(settings)
        controls_page.pack_start(data_actions, False, False, 0)
        controls_session = (
            get_active_session() if self.dbstate.is_open() and logged else None
        )
        if controls_session is not None and controls_session.logged:
            controls_epoch = controls_session.authorization_epoch
            try:
                connected = review_history(database, controls_session).connected()
                connection_state = (
                    _("Native FamilySearch requests enabled for this tree/account")
                    if connected
                    else _("This tree is disconnected from this FamilySearch account")
                )
            except (OSError, ValueError):
                connected = False
                connection_state = _("Tree connection policy could not be read")
            controls_page.pack_start(connection_text(connection_state), False, False, 0)
            if not connected:
                compare.set_sensitive(False)
                identity.set_sensitive(False)
            lifecycle_actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            connection = Gtk.Button(
                label=(
                    _("Disconnect this tree") if connected else _("Reconnect this tree")
                )
            )
            connection.connect(
                "clicked",
                self.cb_tree_connection,
                not connected,
                database,
                controls_session,
                controls_epoch,
            )
            lifecycle_actions.pack_start(connection, False, False, 0)
            forget = Gtk.Button(label=_("Review transient provider data to forget"))
            forget.connect(
                "clicked",
                self.cb_forget_cache,
                database,
                controls_session,
                controls_epoch,
            )
            lifecycle_actions.pack_start(forget, False, False, 0)
            remove = Gtk.Button(label=_("Remove selected person's FamilySearch link"))
            remove.set_sensitive(bool(fsid and not database.readonly))
            remove.connect(
                "clicked", self.cb_remove_link, database, active_handle, fsid
            )
            lifecycle_actions.pack_start(remove, False, False, 0)
            controls_page.pack_start(lifecycle_actions, False, False, 0)
        controls_page.pack_start(
            connection_text(
                _(
                    "Native imports mark affected records with ‘%(tag)s’. The marker "
                    "follows native copies, merges and XML backups. Treat the whole "
                    "marked record as restricted; the marker does not grant permission "
                    "to send individual fields to AI tools. Plain GEDCOM cannot retain "
                    "every native tag; keep the native recovery copy."
                )
                % {"tag": ORIGIN_TAG}
            ),
            False,
            False,
            0,
        )
        for title, content in (
            (_("Accounts"), accounts),
            (_("Hints"), hints),
            (_("Activity"), activity),
            (_("Data controls"), controls_page),
            (_("Record search"), search_panel),
            (_("Services"), directory),
        ):
            self.tabs.append_page(content, Gtk.Label(label=title))
        self.body.show_all()
        self.provider_cards.set_visible_child_name(self.selected_provider)
        self.tabs.set_current_page(max(0, selected))
        self.dirty = False

    def website_write_control(self) -> Gtk.ComboBoxText:
        """Keep the live transport preference consistent with the settings editor."""
        writes = Gtk.ComboBoxText()
        writes.get_accessible().set_name(_("Website writes"))
        for renderer in writes.get_cells():
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        writes.set_name("familysearch-website-writes")
        writes.append("off", _("Off"))
        writes.append("on", _("Allow native push/export"))
        writes.set_active_id(
            "on" if config.get("familysearch.website-writes") else "off"
        )
        writes.set_tooltip_text(
            _(
                "Controls native FamilySearch uploads and changes. Reading, comparison and sign-in remain available. Existing push/export reviews still apply."
            )
        )
        changed = writes.connect("changed", self.cb_website_writes)

        def cb_policy_changed(*args: Any) -> None:
            """Reflect changes from preferences without saving a second time."""
            with writes.handler_block(changed):
                writes.set_active_id(
                    "on" if config.get("familysearch.website-writes") else "off"
                )

        def cb_destroy_policy(widget: Gtk.Widget) -> None:
            """Release the configuration subscription when this card is rebuilt."""
            config.disconnect(subscription)

        subscription = config.connect("familysearch.website-writes", cb_policy_changed)
        writes.connect("destroy", cb_destroy_policy)
        return writes

    def cb_website_writes(self, choice: Gtk.ComboBoxText) -> None:
        """Persist the native transport policy without sending any provider data."""
        config.set("familysearch.website-writes", choice.get_active_id() == "on")
        config.save()

    @staticmethod
    def native_action(label: str, action: str) -> Gtk.Button:
        """Share the native action's availability, permissions and configuration."""
        button = connection_button(label)
        button.set_action_name(action)
        return button

    def cb_compare(
        self,
        button: Gtk.Button,
        handle: PersonHandle | None,
        database: DbReadBase,
        expected_fsid: str | None = None,
        status_label: Gtk.Label | None = None,
    ) -> None:
        """Recheck the rendered tree, person and profile before comparison."""
        open_familysearch_comparison(
            self.dbstate,
            self.uistate,
            handle,
            expected_database=database,
            expected_fsid=expected_fsid,
            on_stale=lambda: show_stale_comparison(status_label),
        )

    def cb_identity(self, button: Gtk.Button) -> None:
        """Enter duplicate-aware single-person retrieval without linking first."""
        from gramps.gui.fs.actions import review_incoming_identity

        review_incoming_identity(
            self.dbstate, self.uistate, get_active_session(), "", self.uistate.window
        )
        self.build_tree()

    def cb_tree_connection(
        self,
        button: Gtk.Button,
        connected: bool,
        database: DbReadBase,
        session: Any,
        epoch: int,
    ) -> None:
        """Change only the account/tree represented by this controls page."""
        if (
            self.dbstate.db is database
            and get_active_session() is session
            and session is not None
            and session.logged
            and session.authorization_epoch == epoch
        ):
            from gramps.gui.fs.actions import change_tree_connection

            change_tree_connection(
                self.dbstate, session, self.uistate.window, connected
            )
        self.build_tree()

    def cb_forget_cache(
        self,
        button: Gtk.Button,
        database: DbReadBase,
        session: Any,
        epoch: int,
    ) -> None:
        """Preview volatile provider content before expiring active reviews."""
        if (
            self.dbstate.db is database
            and get_active_session() is session
            and session is not None
            and session.logged
            and session.authorization_epoch == epoch
        ):
            from gramps.gui.fs.actions import clear_cache

            clear_cache(
                self.dbstate, self.uistate, [], None, session, self.uistate.window
            )
        self.build_tree()

    def cb_remove_link(
        self,
        button: Gtk.Button,
        database: DbReadBase,
        handle: PersonHandle | None,
        identifier: str,
    ) -> None:
        """Recheck the selected record's exact mapping before its local removal."""
        if (
            self.dbstate.db is database
            and linked_familysearch_id(self.dbstate, handle) == identifier
        ):
            from gramps.gui.fs.actions import remove_provider_link

            remove_provider_link(
                self.dbstate, get_active_session(), handle, self.uistate.window
            )
        self.build_tree()

    def provider_row(self, provider: str, status: str) -> Gtk.Box:
        """Keep provider selection and independent account actions keyboard accessible."""
        row = Gtk.Box(spacing=8)
        row.get_style_context().add_class("gramps-provider-row")
        if provider == self.selected_provider:
            row.get_style_context().add_class("gramps-provider-selected")
        content = Gtk.Box(spacing=12)
        title = provider.partition(" / ")[0]
        content.pack_start(self.provider_mark(title), False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.pack_start(
            connection_text(title, "gramps-person-section"), False, False, 0
        )
        text.pack_start(connection_text(status, "dim-label"), False, False, 0)
        content.pack_start(text, True, True, 0)
        select = Gtk.Button()
        select.set_relief(Gtk.ReliefStyle.NONE)
        select.get_style_context().add_class("gramps-provider-select")
        select.add(content)
        select.get_accessible().set_name(_("Show %s actions") % title)
        select.get_accessible().set_description(status)
        select.set_tooltip_text(_("Show %s actions") % title)
        select.connect("clicked", self.cb_provider, provider)
        row.pack_start(select, True, True, 0)
        if provider == "FamilySearch":
            row.set_orientation(Gtk.Orientation.VERTICAL)
            actions = Gtk.Box(spacing=8, homogeneous=True)
            row.pack_start(actions, False, False, 0)
            manage = connection_button(_("Manage"))
            manage.connect("clicked", self.cb_settings)
            actions.pack_start(manage, True, True, 0)
            logged = familysearch_status()[1]
            account = connection_button(_("Sign out") if logged else _("Sign in"))
            account.set_valign(Gtk.Align.CENTER)
            account.set_sensitive(
                not self.signing_out and (logged or config.get("familysearch.enable"))
            )
            account.connect("clicked", self.cb_sign_out if logged else self.cb_sign_in)
            if logged:
                account.get_style_context().add_class("destructive-action")
            actions.pack_start(account, True, True, 0)
        elif provider == "Gramps Web":
            row.pack_start(
                self.native_action(_("Manage add-on"), "win.AddonManager"),
                False,
                False,
                0,
            )
        else:
            content.pack_end(workspace_icon("go-next-symbolic", 16), False, False, 0)
        for child in row.get_children():
            if child is not select:
                child.set_valign(Gtk.Align.CENTER)
        return row

    @staticmethod
    def provider_mark(provider: str, size: int = 44) -> Gtk.Widget:
        """Use the bundled FamilySearch emblem and local identifiers for providers."""
        return provider_icon(provider, size)

    def cb_provider(self, button: Gtk.Button, provider: str) -> None:
        """Display provider information without opening a network connection."""
        self.select_provider(provider)

    def select_provider(self, provider: str) -> None:
        """Switch just the detail pane and take keyboard users to the actions."""
        if self.body is None or provider not in self.provider_rows:
            return
        self.provider_rows[self.selected_provider].get_style_context().remove_class(
            "gramps-provider-selected"
        )
        self.selected_provider = provider
        self.provider_rows[provider].get_style_context().add_class(
            "gramps-provider-selected"
        )
        self.provider_cards.set_visible_child_name(provider)
        selected = self.provider_cards.get_visible_child()
        if selected is not None:
            selected.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def cb_sign_in(self, button: Gtk.Button) -> None:
        """Use the established interactive authentication flow."""
        self.uistate.viewmanager.login()
        self.activity.append(_("Sign-in flow finished. %s") % familysearch_status()[0])
        self.build_tree()

    def cb_sign_out(self, button: Gtk.Button) -> None:
        """End the current native session without deleting local records."""
        session = get_active_session()
        if session is None or self.signing_out:
            return
        request = session.begin_logout()
        self.activity.append(_("Signed out locally. Imported records are retained."))
        if request is not None:
            self.signing_out = True
            database = self.dbstate.db
            self.activity.append(_("Ending the provider session…"))

            def revoke() -> None:
                """Use only detached credentials off the GTK/database thread."""
                success = request.revoke()
                GLib.idle_add(self.cb_revoked, database, success)

            Thread(target=revoke, name="gramps-provider-signout", daemon=True).start()
        self.build_tree()

    def cb_revoked(self, database: DbReadBase, success: bool) -> bool:
        """Return to GTK without putting the old tree's activity into a new tree."""
        self.signing_out = False
        if self.body is not None and self.dbstate.db is database:
            self.activity.append(
                _("Provider session ended.")
                if success
                else _(
                    "Local sign-out is complete. Provider revocation could not be confirmed."
                )
            )
            self.build_tree()
        return False

    def cb_destroy_body(self, widget: Gtk.Widget) -> None:
        """Prevent a completed network request from touching a destroyed view."""
        self.body = None
        self.tabs = None

    def cb_settings(self, button: Gtk.Button) -> None:
        """Open every existing integration preference in its native editor."""
        self.uistate.viewmanager._show_preferences_panel(
            GrampsPreferences.PANEL_INTEGRATIONS
        )

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Refresh local account state without a network probe."""
        self.build_tree()
