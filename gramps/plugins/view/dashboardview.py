#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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
DashboardView interface.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gui.views.pageview import PageView
from gramps.gui.recordworkspace import ResearchDesk
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gui.widgets.grampletpane import GrampletPane


class DashboardView(PageView):
    """
    DashboardView interface
    """

    def __init__(self, pdata, dbstate, uistate):
        """
        Create a DashboardView, with the current dbstate and uistate
        """
        PageView.__init__(self, _("Dashboard"), pdata, dbstate, uistate)
        self.ui_def = []  # No special menu for Dashboard, Popup in GrampletPane

    def build_interface(self):
        """
        Builds the container widget for the interface.
        Returns a gtk container widget.
        """
        top = self.build_widget()
        top.show_all()
        return top

    def build_widget(self):
        """
        Builds the container widget for the interface. Must be overridden by the
        the base class. Returns a gtk container widget.
        """
        # load the user's gramplets and set columns, etc
        self.widget = GrampletPane(
            "Gramplets_dashboardview_gramplets", self, self.dbstate, self.uistate
        )
        host = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        host.set_wide_handle(True)
        self.research_desk = ResearchDesk(self.uistate.viewmanager)
        desk_scroll = Gtk.ScrolledWindow()
        desk_scroll.set_no_show_all(True)
        desk_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        desk_scroll.get_accessible().set_name(_("Research desk"))
        desk_scroll.add(self.research_desk)
        desk_scroll.get_child().show()
        host.pack1(desk_scroll, True, True)
        host.pack2(self.widget, True, True)
        self.widget.show_all()
        self.widget.set_no_show_all(True)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.desk_scroll = desk_scroll
        self.switcher = Gtk.Box(spacing=4)
        self.switcher.get_style_context().add_class("gramps-desk-switcher")
        self.switcher.get_accessible().set_name(_("Dashboard layout"))
        self.switcher.set_no_show_all(True)
        self.modes: dict[str, Gtk.RadioButton] = {}
        previous = None
        for key, label in (
            ("desk", _("Research desk")),
            ("widgets", _("Research Widgets")),
            ("split", _("Split view")),
        ):
            choice = Gtk.RadioButton.new_with_label_from_widget(previous, label)
            choice.set_mode(False)
            self.modes[key] = choice
            self.switcher.pack_start(choice, False, False, 0)
            choice.show_all()
            previous = choice
        selected = config.get("interface.desk-layout")
        self.modes.get(selected, self.modes["desk"]).set_active(True)
        for key, choice in self.modes.items():
            choice.connect("toggled", self.cb_layout, key)
        root.pack_start(self.switcher, False, False, 0)
        root.pack_start(host, True, True, 0)
        self.research_desk.connect("notify::visible", self.cb_desk_visibility)
        self.cb_desk_visibility()
        return root

    def cb_layout(self, choice: Gtk.RadioButton, key: str) -> None:
        """Retain the active Gramplets and their state across layout switches."""
        if choice.get_active():
            config.set("interface.desk-layout", key)
            self.cb_desk_visibility()

    def cb_desk_visibility(self, *args: object) -> None:
        """Classic mode still shows the original configurable Gramplet grid."""
        modern = self.research_desk.get_visible()
        self.switcher.set_visible(modern)
        self.desk_scroll.set_visible(modern and not self.modes["widgets"].get_active())
        if self.widget is not None:
            self.widget.set_visible(not modern or not self.modes["desk"].get_active())

    def build_tree(self):
        """
        Rebuilds the current display.
        """
        pass

    def get_title(self):
        """
        Used to set the titlebar in the configuration window.
        """
        return _("Dashboard")

    def get_stock(self):
        """
        Return image associated with the view, which is used for the
        icon for the button.
        """
        return "gramps-gramplet"

    def get_viewtype_stock(self):
        """Type of view in category"""
        return "gramps-gramplet"

    def define_actions(self):
        """
        Defines the UIManager actions. Called by the ViewManager to set up the
        View. The user typically defines self.action_list and
        self.action_toggle_list in this function.
        """
        pass

    def set_inactive(self):
        self.active = False
        self.widget.set_inactive()

    def set_active(self):
        self.research_desk.refresh()
        new_title = "%s - %s - Gramps" % (
            self.dbstate.db.get_dbname(),
            self.get_title(),
        )
        self.uistate.window.set_title(new_title)
        self.active = True
        self.widget.set_active()

    def on_delete(self):
        self.widget.on_delete()
        self._config.save()

    def can_configure(self):
        """
        See :class:`~gui.views.pageview.PageView
        :return: bool
        """
        return self.widget.can_configure()

    def _get_configure_page_funcs(self):
        """
        Return a list of functions that create gtk elements to use in the
        notebook pages of the Configure dialog

        :return: list of functions
        """
        return self.widget._get_configure_page_funcs()

    def navigation_type(self):
        """
        Return a description of the specific nav_type items that are
        associated with this view. None means that there is no specific
        type.
        """
        return None
