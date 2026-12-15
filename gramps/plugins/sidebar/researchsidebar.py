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
"""Research navigation retaining every registered native and add-on view."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gio, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.dbstate import DbState
from gramps.gui.basesidebar import BaseSidebar
from gramps.gui.displaystate import DisplayState
from gramps.gui.workspace import workspace_icon, workspace_label

_ = glocale.translation.gettext


def grouped_categories(views: list[Any]) -> list[tuple[str, str, list[int]]]:
    """Group known destinations and retain all categories in the Records chooser."""
    groups = (
        (_("Research desk"), "go-home-symbolic", ("Dashboard",)),
        (_("People"), "avatar-default-symbolic", ("People",)),
        (
            _("Family tree"),
            "view-grid-symbolic",
            ("Ancestry", "Relationships", "Families"),
        ),
        (
            _("Evidence"),
            "text-x-generic-symbolic",
            ("Sources", "Citations", "Repositories"),
        ),
        (_("Records"), "view-list-symbolic", None),
        (_("Media"), "image-x-generic-symbolic", ("Media",)),
        (_("Places"), "mark-location-symbolic", ("Places", "Geography")),
        (_("DNA"), "applications-science-symbolic", ("DNA",)),
        (_("Integrations"), "network-workgroup-symbolic", ("Integrations",)),
    )
    result = []
    for title, icon, keys in groups:
        categories = [
            index
            for index, entries in enumerate(views)
            if entries and (keys is None or entries[0][0].category[0] in keys)
        ]
        if categories:
            result.append((title, icon, categories))
    return result


# -------------------------------------------------------------------------
# ResearchSidebar
# -------------------------------------------------------------------------
class ResearchSidebar(BaseSidebar):
    """Native grouped navigation with complete view menus and original dispatch."""

    def __init__(
        self,
        dbstate: DbState,
        uistate: DisplayState,
        categories: list[Any],
        views: dict,
    ) -> None:
        """Build from the live plugin catalogue, including unknown categories."""
        self.viewmanager = uistate.viewmanager
        self.views = self.viewmanager.get_views()
        self.buttons: list[tuple[Gtk.ToggleButton, list[int]]] = []
        self.destinations: dict[Gtk.ToggleButton, str] = {}
        self.current: tuple[int | None, int | None] = (None, None)
        self.panel_destination: str | None = None
        self.updating_selection = False
        self.catalogue_buttons: dict[str, Gtk.ToggleButton] = {}
        self.window = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.window.set_name("research-navigation")
        self.window.set_size_request(212, -1)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        scroll.add(box)
        self.window.pack_start(scroll, True, True, 0)
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        footer.set_margin_top(10)
        footer.pack_start(Gtk.Separator(), False, False, 8)
        self.routes = {
            meta.id: (category, index, meta.name)
            for category, entries in enumerate(self.views)
            for index, (meta, _factory) in enumerate(entries)
            if getattr(meta, "id", None)
        }
        self.pinned = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.pinned.get_accessible().set_name(_("Pinned views"))
        self.pinned.set_no_show_all(True)
        box.pack_start(self.pinned, False, False, 0)
        heading = Gtk.Box(spacing=6)
        heading.pack_start(
            workspace_label(_("Workspace"), "gramps-nav-group"), True, True, 0
        )
        self.pin = Gtk.Button()
        self.pin.connect("clicked", self.cb_pin)
        self.pin.get_style_context().add_class("gramps-pin-view")
        heading.pack_end(self.pin, False, False, 0)
        box.pack_start(heading, False, False, 0)
        self.refresh_pins()
        self.update_pin()
        actions = Gio.SimpleActionGroup()
        select = Gio.SimpleAction.new("select", GLib.VariantType.new("(ii)"))
        select.connect("activate", self.cb_select_view)
        actions.add_action(select)
        self.window.insert_action_group("research", actions)
        for title, icon, category_ids in grouped_categories(self.views):
            row = Gtk.Box(spacing=0)
            button = Gtk.ToggleButton()
            button.set_relief(Gtk.ReliefStyle.NONE)
            content = Gtk.Box(spacing=16)
            image = workspace_icon(icon)
            content.pack_start(image, False, False, 0)
            content.pack_start(Gtk.Label(label=title, xalign=0), True, True, 0)
            button.add(content)
            button.get_accessible().set_name(title)
            button.set_tooltip_text(title)
            button.connect("clicked", self.cb_select_category, category_ids)
            button.drag_dest_set(0, [], 0)
            button.connect("drag-motion", self.cb_drag_category, category_ids)
            self.buttons.append((button, category_ids))
            primary = {
                _("Research desk"): "dashboardview",
                _("People"): "personworkspaceview",
                _("Family tree"): "familyworkspaceview",
                _("Evidence"): "evidenceworkspaceview",
                _("Records"): "personlistview",
            }.get(title)
            if primary:
                self.destinations[button] = primary
            row.pack_start(button, True, True, 0)
            chooser = Gtk.MenuButton()
            chooser.get_style_context().add_class("gramps-view-chooser")
            chooser.set_relief(Gtk.ReliefStyle.NONE)
            chooser.set_tooltip_text(_("Choose any view in %s") % title)
            chooser.get_accessible().set_name(chooser.get_tooltip_text())
            menu = Gio.Menu()
            for cat_num in category_ids:
                section = Gio.Menu()
                for view_num, (pdata, _viewclass) in enumerate(self.views[cat_num]):
                    item = Gio.MenuItem.new(pdata.name, None)
                    item.set_action_and_target_value(
                        "research.select", GLib.Variant("(ii)", (cat_num, view_num))
                    )
                    section.append_item(item)
                menu.append_section(self.views[cat_num][0][0].category[1], section)
            chooser.set_menu_model(menu)
            row.pack_end(chooser, False, False, 0)
            target = footer if title == _("Integrations") else box
            target.pack_start(row, False, False, 0)
        reports = Gio.Menu()
        for label, action in (
            (_("Reports"), "win.Reports"),
            (_("Books"), "win.Books"),
            (_("Tools"), "win.Tools"),
        ):
            reports.append(label, action)
        report_button = Gtk.ToggleButton()
        self.catalogue_buttons["reports"] = report_button
        report_button.add(
            self.action_label(_("Reports & tools"), "document-properties-symbolic")
        )
        report_button.connect("clicked", self.cb_catalogue, "all")
        report_row = Gtk.Box()
        report_row.pack_start(report_button, True, True, 0)
        report_menu = Gtk.MenuButton()
        report_menu.set_tooltip_text(_("Reports, books and tools"))
        report_menu.set_menu_model(reports)
        report_row.pack_end(report_menu, False, False, 0)
        box.pack_start(report_row, False, False, 0)
        transfer = Gtk.MenuButton()
        transfer.add(self.action_label(_("Tree files"), "computer-symbolic"))
        transfer.get_accessible().set_name(_("Import, export and recovery"))
        files = Gio.Menu()
        for label, action in (
            (_("Manage family trees"), "Open"),
            (_("Import records…"), "Import"),
            (_("Import results"), "ImportResults"),
            (_("Export with filters…"), "Export"),
            (_("Back up tree…"), "Backup"),
            (_("Saved copies"), "SavedCopies"),
        ):
            files.append(label, "win." + action)
        transfer.set_menu_model(files)
        box.pack_start(transfer, False, False, 0)
        footer.pack_start(
            workspace_label(_("Manage"), "gramps-nav-group"), False, False, 0
        )
        footer.reorder_child(footer.get_children()[-1], 1)
        box.pack_start(footer, False, False, 0)
        addons = Gio.Menu()
        addons.append(_("Add-on manager"), "win.AddonManager")
        addons.append(_("Plugin status"), "win.PluginStatus")
        addon_button = Gtk.ToggleButton()
        self.catalogue_buttons["plugins"] = addon_button
        addon_button.add(
            self.action_label(_("Add-ons"), "application-x-addon-symbolic")
        )
        addon_button.connect("clicked", self.cb_catalogue, "plugins")
        addon_row = Gtk.Box()
        addon_row.pack_start(addon_button, True, True, 0)
        addon_menu = Gtk.MenuButton()
        addon_menu.set_tooltip_text(_("Add-on management and plugin status"))
        addon_menu.set_menu_model(addons)
        addon_row.pack_end(addon_menu, False, False, 0)
        footer.pack_start(addon_row, False, False, 0)
        settings = Gtk.Button()
        settings.add(self.action_label(_("Settings"), "emblem-system-symbolic"))
        settings.set_action_name("app.preferences")
        footer.pack_start(settings, False, False, 0)
        support = Gtk.MenuButton()
        support.add(
            self.action_label(_("Help & activity"), "dialog-information-symbolic")
        )
        help_menu = Gio.Menu()
        for label, action in (
            (_("Change history"), "UndoHistory"),
            (_("Clipboard"), "Clipboard"),
            (_("Recent operations"), "LocalActivity"),
            (_("Keyboard shortcuts"), "KeyBindings"),
            (_("Plugin status"), "PluginStatus"),
            (_("User manual"), "UserManual"),
        ):
            help_menu.append(label, "win." + action)
        support.set_menu_model(help_menu)
        footer.pack_start(support, False, False, 0)
        self.window.show_all()

    def current_view(self) -> str | None:
        """Only pin a registered view, never a record, task title or query."""
        if self.panel_destination is not None:
            return None
        category, index = self.current
        if category is None:
            return None
        if index is None and 0 <= category < len(self.viewmanager.current_views):
            index = self.viewmanager.current_views[category]
        return next(
            (
                key
                for key, route in self.routes.items()
                if route[:2] == (category, index)
            ),
            None,
        )

    def update_pin(self) -> None:
        """Reflect the current destination without making selection a write."""
        key = self.current_view()
        pinned = key in config.get("interface.workspace-pins")
        label = _("Unpin current view") if pinned else _("Pin current view")
        if key:
            label += ": " + self.routes[key][2]
        self.pin.set_sensitive(bool(key))
        self.pin.set_tooltip_text(label)
        self.pin.get_accessible().set_name(label)
        self.pin.set_image(
            Gtk.Image.new_from_icon_name(
                "starred-symbolic" if pinned else "non-starred-symbolic",
                Gtk.IconSize.MENU,
            )
        )

    def cb_pin(self, button: Gtk.Button) -> None:
        """Preserve unavailable add-on pins and toggle just the current page."""
        key = self.current_view()
        if not key:
            return
        pins = list(config.get("interface.workspace-pins"))
        if key in pins:
            pins.remove(key)
        else:
            pins.append(key)
        config.set("interface.workspace-pins", pins)
        self.refresh_pins()
        self.update_pin()

    def refresh_pins(self) -> None:
        """Rebuild shortcut buttons from the available native view catalogue."""
        for child in self.pinned.get_children():
            child.destroy()
        for key in config.get("interface.workspace-pins"):
            if not isinstance(key, str) or key not in self.routes:
                continue
            category, index, title = self.routes[key]
            button = Gtk.Button()
            content = Gtk.Box(spacing=10)
            content.add(
                Gtk.Image.new_from_icon_name("starred-symbolic", Gtk.IconSize.MENU)
            )
            content.pack_start(
                workspace_label(title, "gramps-pin-label", 16), True, True, 0
            )
            button.add(content)
            button.set_action_target_value(GLib.Variant("(ii)", (category, index)))
            button.set_action_name("research.select")
            button.get_accessible().set_name(_("Pinned view: %s") % title)
            self.pinned.pack_start(button, False, False, 0)
            button.show_all()
        self.pinned.set_visible(bool(self.pinned.get_children()))

    @staticmethod
    def action_label(title: str, icon: str) -> Gtk.Box:
        """Align footer actions with the main navigation destinations."""
        content = Gtk.Box(spacing=16)
        image = workspace_icon(icon)
        content.pack_start(image, False, False, 0)
        content.pack_start(Gtk.Label(label=title, xalign=0), True, True, 0)
        return content

    def cb_catalogue(self, button: Gtk.Button, scope: str) -> None:
        """Open searchable native metadata without changing plugin registrations."""
        if not self.updating_selection:
            self.viewmanager.open_catalogue(scope)

    def get_top(self) -> Gtk.Widget:
        """Return the native sidebar container."""
        return self.window

    def view_changed(self, cat_num: int | None, view_num: int | None) -> None:
        """Mark the specific destination; Records remains the complete catalogue."""
        self.current = (cat_num, view_num)
        self.update_pin()
        exact = [ids for _button, ids in self.buttons if cat_num in ids]
        smallest = min((len(ids) for ids in exact), default=0)
        self.updating_selection = True
        try:
            for button, ids in self.buttons:
                button.set_active(
                    self.panel_destination is None
                    and cat_num in ids
                    and len(ids) == smallest
                )
            for destination, button in self.catalogue_buttons.items():
                button.set_active(destination == self.panel_destination)
        finally:
            self.updating_selection = False

    def panel_changed(self, destination: str | None) -> None:
        """Highlight native task catalogues without changing the underlying view."""
        self.panel_destination = destination
        self.view_changed(*self.current)

    def cb_select_category(self, button: Gtk.ToggleButton, ids: list[int]) -> None:
        """Open a research destination; its chooser retains every original view."""
        if self.updating_selection:
            return
        preferred = self.destinations.get(button)
        for category in ids:
            for index, (pdata, _factory) in enumerate(self.views[category]):
                if pdata.id == preferred:
                    self.viewmanager.goto_page(category, index)
                    self.view_changed(*self.current)
                    return
        category = self.current[0] if self.current[0] in ids else ids[0]
        self.viewmanager.goto_page(category, None)
        self.view_changed(*self.current)

    def cb_select_view(self, action: Gio.SimpleAction, value: GLib.Variant) -> None:
        """Open any registered view through the native lazy page lifecycle."""
        category, view = value.unpack()
        self.viewmanager.goto_page(category, view)

    def cb_drag_category(
        self,
        widget: Gtk.Widget,
        context: Any,
        x: int,
        y: int,
        time: int,
        ids: list[int],
    ) -> bool:
        """Retain drag-and-drop navigation without confusing page and category IDs."""
        category = self.current[0] if self.current[0] in ids else ids[0]
        if category != self.current[0]:
            self.viewmanager.goto_page(category, None)
        return False
