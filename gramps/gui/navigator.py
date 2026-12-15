#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010 Nick Hall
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

"""
A module that provides pluggable sidebars.  These provide an interface to
manage pages in the main Gramps window.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from html import escape
from typing import TYPE_CHECKING

# -------------------------------------------------------------------------
#
# GNOME modules
#
# -------------------------------------------------------------------------
from gi.repository import Gio, GLib, GObject, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.plug import START
from gramps.gen.config import config
from .basesidebar import BaseSidebar
from .pluginmanager import GuiPluginManager
from .uimanager import ActionGroup

if TYPE_CHECKING:
    from gramps.gen.dbstate import DbState
    from .displaystate import DisplayState
    from .viewmanager import ViewManager

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
UICATEGORY = """      <section id="ViewsInCategory">
        %s
      </section>
    """
UICATEGORYBAR = """    <placeholder id='ViewsInCategoryBar'>
        %s
      </placeholder>
    """

CATEGORY_ICON = {
    "Dashboard": "gramps-gramplet",
    "People": "gramps-person",
    "Relationships": "gramps-relation",
    "Families": "gramps-family",
    "Events": "gramps-event",
    "Ancestry": "gramps-pedigree",
    "Places": "gramps-place",
    "Geography": "gramps-geo",
    "Sources": "gramps-source",
    "Repositories": "gramps-repository",
    "Media": "gramps-media",
    "Notes": "gramps-notes",
    "Citations": "gramps-citation",
    "DNA": "gramps-dna-test",
}


# -------------------------------------------------------------------------
#
# Navigator class
#
# -------------------------------------------------------------------------
class Navigator:
    """
    A class which defines the graphical representation of the Gramps navigator.
    """

    def __init__(self, viewmanager: ViewManager) -> None:
        """Share one live category toolbar between the installed sidebars."""
        self.viewmanager = viewmanager
        self.pages: dict[str, BaseSidebar] = {}
        self._active_page: str | None = None
        self.active_cat: int | None = None
        self.active_view: int | None = None

        self.ui_category: dict[int, list[str]] = {}
        self.cat_view_group: ActionGroup | None = None
        self.category_fragment: Sequence[str] | None = None
        self.sidebar_ids: dict[str, str] = {}
        self.research_sidebar: BaseSidebar | None = None

        self.config_name = "interface.favorite-menu"
        if not config.is_set(self.config_name):
            config.register(self.config_name, "")
        self.conf_ft = True
        self.loading_plugins = False

        self.top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.top.get_style_context().add_class("gramps-navigation")
        self.top.show()

        self.select_button = Gtk.ComboBoxText()
        self.select_button.hide()
        self.top.pack_end(self.select_button, False, True, 0)

        self.stack = Gtk.Stack(homogeneous=False)
        self.stack.show()
        self.stack.connect("notify::visible-child-name", self.cb_switch_page)
        self.top.pack_start(self.stack, True, True, 0)

        self.select_button.bind_property(
            "active-id",
            self.stack,
            "visible-child-name",
            GObject.BindingFlags.BIDIRECTIONAL,
        )

    def load_plugins(self, dbstate: DbState, uistate: DisplayState) -> None:
        """
        Load the sidebar plugins.
        """
        menuitem = """
            <item>
              <attribute name="action">win.ViewInCategory</attribute>
              <attribute name="label" translatable="yes">%s</attribute>
              <attribute name="target">%d %d</attribute>
            </item>
            """
        baritem = """
            <child>
              <object class="GtkToggleToolButton" id="bar%d">
                <property name="action-name">win.ViewInCategory</property>
                <property name="action-target">'%d %d'</property>
                <property name="icon-name">%s</property>
                <property name="tooltip_text" translatable="yes">%s</property>
                <property name="label" translatable="yes">%s</property>
              </object>
              <packing>
                <property name="homogeneous">False</property>
              </packing>
            </child>
            """

        plugman = GuiPluginManager.get_instance()

        categories = []
        views: dict[int, list[tuple[int, str, str]]] = {}
        for cat_num, cat_views in enumerate(self.viewmanager.get_views()):
            uimenuitems = ""
            uibaritems = ""
            for view_num, page in enumerate(cat_views):
                if view_num == 0:
                    views[cat_num] = []
                    cat_name = page[0].category[1]
                    cat_icon = CATEGORY_ICON.get(page[0].category[0])
                    if cat_icon is None:
                        try:
                            cat_icon = page[0].stock_category_icon
                        except AttributeError:
                            try:
                                cat_icon = page[0].stock_icon
                            except AttributeError:
                                cat_icon = "gramps-view"
                    if cat_icon is None:
                        cat_icon = "gramps-view"
                    categories.append([cat_num, cat_name, cat_icon])

                if view_num < 9:
                    accel = "<PRIMARY><ALT>%d" % ((view_num % 9) + 1)
                    self.viewmanager.uimanager.app.set_accels_for_action(
                        "win.ViewInCategory('%d %d')" % (cat_num, view_num), [accel]
                    )
                label = escape(page[0].name)
                uimenuitems += menuitem % (label, cat_num, view_num)

                stock_icon = page[0].stock_icon
                if stock_icon is None:
                    stock_icon = cat_icon
                uibaritems += baritem % (
                    view_num,
                    cat_num,
                    view_num,
                    escape(stock_icon),
                    label,
                    label,
                )

                views[cat_num].append((view_num, page[0].name, stock_icon))

            if len(cat_views) > 1:
                # allow for switching views in a category
                self.ui_category[cat_num] = [
                    UICATEGORY % uimenuitems,
                    UICATEGORYBAR % uibaritems,
                ]

        self.fav_menu = config.get(self.config_name)
        self.loading_plugins = True
        for pdata in plugman.get_reg_sidebars():
            module = plugman.load_plugin(pdata)
            if not module:
                LOG.warning("Error loading sidebar '%s': skipping content", pdata.name)
                continue

            sidebar_class = getattr(module, pdata.sidebarclass)
            sidebar_page = sidebar_class(dbstate, uistate, categories, views)
            self.sidebar_ids[pdata.menu_label] = pdata.id
            if pdata.id == "researchsidebar":
                self.research_sidebar = sidebar_page
            self.add(pdata.menu_label, sidebar_page, pdata.order)
        labels = {identity: title for title, identity in self.sidebar_ids.items()}
        selected = labels.get(self.fav_menu, self.fav_menu)
        if selected in self.pages:
            self.stack.set_visible_child_name(selected)
        elif config.get("interface.modern-workspace") and "researchsidebar" in labels:
            self.stack.set_visible_child_name(labels["researchsidebar"])
        self.loading_plugins = False
        self.conf_ft = False

    def get_top(self) -> Gtk.Box:
        """
        Return the top container widget for the GUI.
        """
        return self.top

    def add(self, title: str, sidebar: BaseSidebar, order: int) -> None:
        """
        Add a page to the sidebar for a plugin.
        """
        self.pages[title] = sidebar
        page = sidebar.get_top()
        self.stack.add_named(page, title)

        if order == START:
            self.select_button.prepend(id=title, text=title)
            self.select_button.set_active_id(title)
        else:
            self.select_button.append(id=title, text=title)

        if len(self.stack.get_children()) == 2:
            self.select_button.show_all()

    def view_changed(self, cat_num: int, view_num: int) -> None:
        """
        Called when a Gramps view is changed.
        """
        self.active_cat = cat_num
        self.active_view = view_num

        # Add buttons to the menu for the different view in the category
        uimanager = self.viewmanager.uimanager
        if self.cat_view_group:
            if self.cat_view_group in uimanager.get_action_groups():
                uimanager.remove_action_group(self.cat_view_group)

            self.cat_view_group = None
        if self.category_fragment is not None:
            uimanager.remove_ui(self.category_fragment)
            self.category_fragment = None

        if cat_num in self.ui_category:
            action = (
                "ViewInCategory",
                self.cb_view_clicked,
                "",
                str(cat_num) + " " + str(view_num),
            )
            self.cat_view_group = ActionGroup("viewmenu", [action])
            uimanager.insert_action_group(self.cat_view_group)
            self.category_fragment = uimanager.add_ui_from_string(
                self.ui_category[cat_num]
            )

        # Call the view_changed method for the active sidebar
        title = self.stack.get_visible_child_name()
        if title is None or title not in self.pages:
            return
        self.pages[title].view_changed(cat_num, view_num)

    def panel_changed(self, destination: str | None) -> None:
        """Notify supporting sidebars of task panels without changing native views."""
        for sidebar in self.pages.values():
            changed = getattr(sidebar, "panel_changed", None)
            if callable(changed):
                changed(destination)

    def cb_view_clicked(
        self, radioaction: Gio.SimpleAction, value: GLib.Variant
    ) -> None:
        """
        Called when a view is selected from the menu.
        """
        cat_num, view_num = value.get_string().split()
        self.viewmanager.goto_page(int(cat_num), int(view_num))

    def cb_switch_page(self, stack: Gtk.Stack, pspec: GObject.ParamSpec) -> None:
        """
        Called when the user has switched to a new sidebar plugin page.
        """
        old_page = self._active_page
        if old_page is not None:
            self.pages[old_page].inactive()

        title = stack.get_visible_child_name()
        if title is None:
            # May happen during the time that the widgets have been created, but the
            # pages haven't been added.
            return
        self.pages[title].active(self.active_cat, self.active_view)
        if self.active_view is not None:
            self.pages[title].view_changed(self.active_cat, self.active_view)
        self._active_page = title
        if self.loading_plugins:
            return
        if self.conf_ft:
            self.conf_ft = False
        else:
            config.set(self.config_name, self.sidebar_ids.get(title, title))
