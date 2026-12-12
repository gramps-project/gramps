#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Nick Hall
# Copyright (C) 2011       Tim G L Lyons
# Copyright (C) 2026       ztlxltl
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

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import os
from io import StringIO
import html
from typing import Any, Literal, cast, overload

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

_LOG = logging.getLogger(".DisplayState")

# -------------------------------------------------------------------------
#
# GNOME python modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import GObject
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.utils.callback import Callback
from .utils import process_pending_events
from .views.navigationview import NavigationView
from gramps.gen.config import config
from gramps.gen.display.name import displayer as name_displayer
from .managedwindow import GrampsWindowManager
from gramps.gen.relationship import get_relationship_calculator
from .glade import Glade
from gramps.gen.utils.db import navigation_label
from gramps.gen.errors import HandleError
from gramps.gen.db import DbReadBase
from gramps.gen.dbstate import DbState
from gramps.gen.types import PersonHandle, PrimaryObjectHandle
from .widgets.progressdialog import ProgressMonitor, GtkProgressDialog
from .dialog import ErrorDialog, WarningDialog
from .uimanager import ActionGroup
from .utils import get_display_size
from ..version import VERSION_QUALIFIER, DEV_VERSION
from gramps.gen.const import VERSION

DISABLED = -1


# -------------------------------------------------------------------------
#
# History manager
#
# -------------------------------------------------------------------------
class History(Callback):
    """Keep typed navigation visits separate from unique most-recent recency."""

    __signals__ = {"active-changed": (str,), "mru-changed": (list,)}

    def __init__(self, dbstate: DbState, nav_type: str) -> None:
        """Retain the native navigation type and bind only the current database."""
        Callback.__init__(self)
        self.dbstate = dbstate
        self.nav_type = nav_type
        self._signal_db: DbReadBase | None = None
        self._db_signals: list[tuple[Callback, int | None]] = []
        self.signal_map = {
            nav_type.lower() + "-delete": self.handles_removed,
            nav_type.lower() + "-rebuild": self.history_changed,
        }
        self.clear()
        dbstate.connect("database-changed", self.connect_signals)
        dbstate.connect("no-database", self.cb_no_database)
        if dbstate.is_open():
            self.connect_signals(dbstate.db)

    def disconnect_signals(self) -> None:
        """Release subscriptions owned by the previous database or proxy."""
        for database, connection in self._db_signals:
            database.disconnect(connection)
        self._db_signals = []
        self._signal_db = None

    def connect_signals(self, database: DbReadBase) -> None:
        """Ignore late callbacks from a retired database instead of changing history."""
        if database is not self.dbstate.db:
            return
        self.disconnect_signals()
        if not self.dbstate.is_open():
            if self._owner is not None:
                self.clear(select_initial=False)
            return
        self._signal_db = database
        signals = cast(Callback, database)
        for signal, callback in self.signal_map.items():

            def cb_current(*args: Any, callback: Any = callback) -> None:
                """Dispatch only a signal belonging to the current bound database."""
                if (
                    self._signal_db is database
                    and self.dbstate.db is database
                    and self.dbstate.is_open()
                ):
                    callback(*args)

            self._db_signals.append((signals, signals.connect(signal, cb_current)))
        if self._owner is not database:
            self.clear()

    def cb_no_database(self) -> None:
        """Retire subscriptions and active identities when the tree closes."""
        self.disconnect_signals()
        self.clear(select_initial=False)

    def clear(self, *, select_initial: bool = True) -> None:
        """Reset native history, preserving the initial Person selection contract."""
        self._owner = (
            self.dbstate.db if select_initial and self.dbstate.is_open() else None
        )
        self.history: list[PrimaryObjectHandle] = []
        self.mru: list[PrimaryObjectHandle] = []
        self.index = -1
        self.lock = False
        if self._owner is not None and self.nav_type == "Person":
            initial_person = self._owner.find_initial_person()
            if initial_person:
                self.push(initial_person.get_handle())
                return
        self.emit("mru-changed", (list(self.mru),))
        self.emit("active-changed", ("",))

    def touch_mru(self, handle: PrimaryObjectHandle) -> None:
        """Keep one recency entry while retaining repeated navigation visits."""
        if handle in self.mru:
            self.mru.remove(handle)
        self.mru.append(handle)
        self.emit("mru-changed", (list(self.mru),))

    def push(self, handle: PrimaryObjectHandle) -> None:
        """Prune a future branch and activate the exact newly visited handle."""
        if not handle:
            return
        self.prune()
        if not self.history or handle != self.history[-1]:
            self.history.append(handle)
        self.index = len(self.history) - 1
        self.notify_visit(handle)

    def notify_visit(self, handle: PrimaryObjectHandle) -> str:
        """Do not announce a visit superseded inside a recency listener."""
        visits = self.history
        self.touch_mru(handle)
        if visits is not self.history or handle != self.present():
            return ""
        self.emit("active-changed", (str(handle),))
        return str(handle)

    def move(self, distance: int) -> str:
        """Reject an out-of-range move before changing cursor or recency."""
        target = self.index + distance
        if not (
            0 <= self.index < len(self.history) and 0 <= target < len(self.history)
        ):
            return ""
        self.index = target
        return self.notify_visit(self.history[target])

    def forward(self, step: int = 1) -> str:
        """Move forward within bounds, without changing a future branch."""
        return self.move(step)

    def back(self, step: int = 1) -> str:
        """Move backwards within bounds, without negative-index wrapping."""
        return self.move(-step)

    def present(self) -> PrimaryObjectHandle | Literal[""]:
        """Return the current typed handle or an explicit empty identity."""
        return self.history[self.index] if 0 <= self.index < len(self.history) else ""

    def at_end(self) -> bool:
        """Treat empty history as having no forward destination."""
        return not self.history or self.index >= len(self.history) - 1

    def at_front(self) -> bool:
        """Treat empty history as having no backward destination."""
        return not self.history or self.index <= 0

    def prune(self) -> None:
        """Discard only visits beyond the current position."""
        if not self.at_end():
            self.history = self.history[: max(0, self.index + 1)]

    def handles_removed(self, handle_list: list[PrimaryObjectHandle]) -> None:
        """Keep a surviving visit's position; choose a neighbour only if it is removed."""
        removed = set(handle_list)
        old_index = self.index
        surviving = [
            (position, handle)
            for position, handle in enumerate(self.history)
            if handle not in removed
        ]
        self.history = [handle for _position, handle in surviving]
        if not surviving:
            self.index = -1
        else:
            exact = next(
                (
                    index
                    for index, (position, _handle) in enumerate(surviving)
                    if position == old_index
                ),
                None,
            )
            if exact is not None:
                self.index = exact
            else:
                preceding = [
                    index
                    for index, (position, _handle) in enumerate(surviving)
                    if position < old_index
                ]
                self.index = preceding[-1] if preceding else 0
        self.mru = [handle for handle in self.mru if handle not in removed]
        self.emit("active-changed", (str(self.present()),))
        self.emit("mru-changed", (list(self.mru),))

    def history_changed(self, *args: Any) -> None:
        """Reset after a native rebuild, including an empty active identity."""
        self.clear()


# -------------------------------------------------------------------------
#
# Recent Docs Menu
#
# -------------------------------------------------------------------------

_RCT_TOP = '<placeholder id="OpenRecentMenu">'
_RCT_MENU = """
            <item>
              <attribute name="action">win.%s</attribute>
              <attribute name="label">%s</attribute>
            </item>"""
_RCT_BTM = "\n          </placeholder>\n"
_RCT_BAR_TOP = (
    '<object class="GtkMenu"  id="OpenBtnMenu">\n'
    '<property name="visible">True</property>\n'
    '<property name="can_focus">False</property>'
)
_RCT_BAR = """
<child>
    <object class="GtkMenuItem">
        <property name="action-name">win.%s</property>
        <property name="label">%s</property>
        <property name="use_underline">False</property>
        <property name="visible">True</property>
    </object>
</child>"""
_RCT_BAR_BTM = "\n</object>\n"


from gramps.gen.recentfiles import RecentFiles


class RecentDocsMenu:
    def __init__(self, uistate, state, fileopen):
        self.ui_xml = []
        self.action_group = ActionGroup("RecentFiles")
        self.active = DISABLED
        self.uistate = uistate
        self.uimanager = uistate.uimanager
        self.fileopen = fileopen
        self.state = state

    def load(self, item):
        filename = item.get_path()
        try:
            self.fileopen(filename)
        except Exception as err:
            ErrorDialog(_("Cannot load database"), str(err), parent=self.uistate.window)

    def build(self, update_menu=True):
        gramps_rf = RecentFiles()

        count = 0

        if self.active != DISABLED:
            self.uimanager.remove_ui(self.ui_xml)
            self.uimanager.remove_action_group(self.action_group)
            self.active = DISABLED

        actionlist = []
        menu = _RCT_TOP
        bar = _RCT_BAR_TOP
        rfiles = gramps_rf.gramps_recent_files
        rfiles.sort(key=lambda x: x.get_time(), reverse=True)

        # new_menu = Gtk.Menu()
        # new_menu.set_tooltip_text(_("Connect to a recent database"))

        for item in rfiles:
            try:
                title = item.get_name()
                menu_title = html.escape(title.replace("_", "__"))
                bar_title = html.escape(title)
                filename = os.path.basename(item.get_path())
                action_id = "RecentMenu%d" % count
                # add the menuitem for this file
                menu += _RCT_MENU % (action_id, menu_title)
                # add the action for this file
                actionlist.append((action_id, make_callback(item, self.load)))
                # add the toolbar menuitem
                bar += _RCT_BAR % (action_id, bar_title)
            except RuntimeError:
                # ignore no longer existing files
                _LOG.info("Ignoring the RecentItem %s (%s)" % (title, filename))

            count += 1
        menu += _RCT_BTM
        bar += _RCT_BAR_BTM
        self.ui_xml = [menu, bar]
        self.action_group.add_actions(actionlist)
        self.uimanager.insert_action_group(self.action_group)
        self.active = self.uimanager.add_ui_from_string(self.ui_xml)
        if update_menu:
            self.uimanager.update_menu()


def make_callback(val, func):
    return lambda x, y: func(val)


from .logger import RotateHandler


class WarnHandler(RotateHandler):
    def __init__(self, capacity, button, parent=None):
        RotateHandler.__init__(self, capacity)
        self.setLevel(logging.WARN)
        self.button = button
        button.on_clicked(self.display)
        self.timer = None
        self._timer_requested = False
        self.last_line = "-1"
        self.parent = parent

    def emit(self, record):
        """
        Record a warning and marshal all GTK updates to the main loop.
        """
        if self.timer is None and not self._timer_requested:
            self._timer_requested = True
            GLib.idle_add(self._start_warning_timer)
        RotateHandler.emit(self, record)
        GLib.idle_add(self._show_warning_button)

    def _start_warning_timer(self):
        """
        Start the warning-button cleanup timer on the GTK main thread.
        """
        self._timer_requested = False
        if self.timer is None:
            # check every 3 minutes if warn button can disappear
            self.timer = GLib.timeout_add(3 * 60 * 1000, self._check_clear)
        return False

    def _show_warning_button(self):
        """
        Show the warning button on the GTK main thread.
        """
        self.button.show()
        return False

    def _check_clear(self):
        buffer = self.get_buffer()
        if len(buffer) > 0:
            new_last_line = self.get_buffer()[-1]
            if self.last_line == new_last_line:
                # buffer has not changed for 3 minutes, let's clear it:
                self._clear()
                return False
            else:
                self.last_line = new_last_line
                return True
        else:
            return False

    def _clear(self):
        self.button.hide()
        self.set_capacity(self._capacity)
        self.last_line = "-1"
        self.timer = None

    def display(self, obj):
        obj.hide()
        self.glade = Glade(toplevel="displaystate")
        top = self.glade.toplevel
        msg = self.glade.get_object("msg")
        buf = msg.get_buffer()
        for i in self.get_formatted_log():
            buf.insert_at_cursor(i + "\n")
        if self.parent:
            top.set_transient_for(self.parent)
        top.run()
        top.destroy()


TOOL_UI = """  <child>
    <object class="GtkToolButton">
      <property name="icon-name">%s</property>
      <property name="action-name">%s</property>
      <property name="tooltip_text">%s</property>
      <property name="label">%s</property>
      <property name="use-underline">True</property>
    </object>
    <packing>
      <property name="homogeneous">False</property>
    </packing>
  </child>
"""

TOOLS = {
    "clipboard": (
        "edit-paste",
        "win.Clipboard",
        _("Open the Clipboard dialog"),
        _("Clip_board"),
    ),
    "reports": (
        "gramps-reports",
        "win.Reports",
        _("Open the reports dialog"),
        _("Reports"),
    ),
    "tools": ("gramps-tools", "win.Tools", _("Open the tools dialog"), _("Tools")),
    "addons": (
        "gramps-addon",
        "win.AddonManager",
        _("Open Addon Manager"),
        _("Addons"),
    ),
    "preference": (
        "gramps-preferences",
        "app.preferences",
        _("Open Preferences"),
        _("Preferences"),
    ),
}


class DisplayState(Callback):
    __signals__ = {
        "filters-changed": (str,),
        "filter-name-changed": (str, str, str),
        "nameformat-changed": None,
        "placeformat-changed": None,
        "grampletbar-close-changed": None,
        "update-available": (list,),
        "autobackup": None,
        "font-changed": None,
        "toolbar-changed": None,
    }

    # nav_type to message
    NAV2MES = {
        "Person": _("No active person"),
        "Family": _("No active family"),
        "Event": _("No active event"),
        "Place": _("No active place"),
        "Source": _("No active source"),
        "Citation": _("No active citation"),
        "Repository": _("No active repository"),
        "Media": _("No active media"),
        "Note": _("No active note"),
        "DNATest": _("No active DNA test"),
        "DNAMatch": _("No active DNA match"),
    }

    BUSY_CURSOR = Gdk.Cursor.new_for_display(
        Gdk.Display.get_default(), Gdk.CursorType.WATCH
    )

    _progress_binding: tuple[Callback, int | None] | None = None

    def __init__(self, window, status, uimanager, viewmanager=None):
        self.busy = False
        self.cursor = None
        self.viewmanager = viewmanager
        self.uimanager = uimanager
        self.progress_monitor = ProgressMonitor(GtkProgressDialog, ("", window))
        self.window = window
        Callback.__init__(self)
        self.status = status
        self.status_id = status.get_context_id("GRAMPS")
        self.progress = status.get_progress_bar()
        self.status_ver = status.get_version_btn()
        self.history_lookup: dict[tuple[str, int], History] = {}
        self.gwm = GrampsWindowManager(uimanager)
        self.widget = None
        self.disprel_old = ""
        self.disprel_defpers = None
        self.disprel_active = None
        self.set_relationship_class()
        self.export = False
        self.backup_timer = None
        self.symbols = config.get("utf8.in-use")
        self.death_symbol = config.get("utf8.death-symbol")

        formatter = logging.Formatter("%(levelname)s %(name)s: %(message)s")
        warnbtn = status.get_warning_button()
        self.rhandler = WarnHandler(capacity=400, button=warnbtn, parent=window)
        self.rhandler.setFormatter(formatter)
        self.rhandler.setLevel(logging.WARNING)
        self.log = logging.getLogger()
        self.log.addHandler(self.rhandler)
        # This call has been moved one level up,
        # but this connection is still made!
        # self.dbstate.connect('database-changed', self.db_changed)
        self.connect("toolbar-changed", self.set_toolbar)

        if DEV_VERSION or VERSION_QUALIFIER:
            ver_btn = status.get_version_btn()
            ver_btn.set_label(VERSION)
            if DEV_VERSION:
                msg = "master"
            else:
                msg = VERSION_QUALIFIER[1:]
            ver_btn.connect("clicked", self.__develop_warn, msg)
            ver_btn.show()

    def set_toolbar(self):
        ui = '<placeholder id="AfterTools">\n'
        for key in TOOLS.keys():
            if config.get("interface.toolbar-" + key):
                ui += TOOL_UI % TOOLS[key]
        ui += "</placeholder>"
        self.uimanager.add_ui_from_string([ui])
        self.uimanager.update_menu()

    def set_backup_timer(self):
        """
        Set the backup timer.
        """
        interval = config.get("database.autobackup")
        if self.backup_timer is not None:
            GLib.source_remove(self.backup_timer)
            self.backup_timer = None
        if interval == 1:
            minutes = 15
        elif interval == 2:
            minutes = 30
        elif interval == 3:
            minutes = 60
        elif interval == 4:
            minutes = 720
        elif interval == 5:
            minutes = 1440
        if interval > 0:
            self.backup_timer = GLib.timeout_add_seconds(
                minutes * 60, self.__emit_autobackup
            )

    def __emit_autobackup(self):
        """
        Emit an 'autobackup' signal.
        """
        self.emit("autobackup")
        return True

    def screen_width(self) -> int:
        """
        Return the width of the current screen.
        """
        width, _height = get_display_size(self.window)
        return width

    def screen_height(self) -> int:
        """
        Return the height of the current screen.
        """
        _width, height = get_display_size(self.window)
        return height

    def clear_history(self) -> None:
        """
        Clear all history objects.
        """
        for history in list(self.history_lookup.values()):
            history.clear()

    def get_history(self, nav_type: str, nav_group: int = 0) -> History | None:
        """
        Return the history object for the given navigation type and group.
        """
        return self.history_lookup.get((nav_type, nav_group))

    def register(self, dbstate: DbState, nav_type: str, nav_group: int) -> None:
        """
        Create a history and navigation object for the specified
        navigation type and group, if they don't exist.
        """
        if (nav_type, nav_group) not in self.history_lookup:
            history = History(dbstate, nav_type)
            self.history_lookup[(nav_type, nav_group)] = history

    @overload
    def get_active(
        self, nav_type: Literal["Person"], nav_group: int = 0
    ) -> PersonHandle | Literal[""] | None:
        """Return a person visit, an empty history or an unregistered group."""
        ...

    @overload
    def get_active(
        self, nav_type: str, nav_group: int = 0
    ) -> PrimaryObjectHandle | Literal[""] | None:
        """Resolve any registered navigation type."""
        ...

    def get_active(
        self, nav_type: str, nav_group: int = 0
    ) -> PrimaryObjectHandle | Literal[""] | None:
        """Preserve the distinction between an empty and an unregistered group."""
        history = self.get_history(nav_type, nav_group)
        return history.present() if history else None

    def set_active(
        self, handle: PrimaryObjectHandle, nav_type: str, nav_group: int = 0
    ) -> None:
        """
        Set the active object for the specified navigation type and group to
        the given handle.
        """
        history = self.get_history(nav_type, nav_group)
        if history:
            history.push(handle)

    def set_sensitive(self, state):
        tbar = self.uimanager.get_widget("ToolBar")
        tbar.set_sensitive(state)
        self.viewmanager.hpane.set_sensitive(state)
        self.viewmanager.workspace_header.set_sensitive(state)
        self.uimanager.enable_all_actions(state)

    def db_changed(self, db: Callback) -> None:
        """Own just one progress subscription across tree and proxy transitions."""
        binding = self._progress_binding
        if binding is None or binding[0] is not db:
            if binding is not None:
                binding[0].disconnect(binding[1])
            self._progress_binding = (
                db,
                db.connect("long-op-start", self.progress_monitor.add_op),
            )
        self.clear_history()

    def set_relationship_class(self):
        """method that rebinds the relationship to the current rel calc
        Should be called after load or reload of plugins
        """
        self.relationship = get_relationship_calculator(reinit=True)

    def set_gendepth(self, value):
        """Set the generations we search back for showing relationships
        on Gramps interface. Value must be integer > 0
        This method will be used by the preference editor when user changes
        the generations.
        """
        self.relationship.set_depth(value)

    def display_relationship(self, dbstate, active_handle):
        """Construct the relationship in order to show it in the statusbar
        This can be a time intensive calculation, so we only want to do
        it if persons are different than before.
        Eg: select a person, then double click, will result in calling
            three times to construct build the statusbar. We only want
            to obtain relationship once!
        This means the relationship part of statusbar only changes on
        change of row.
        """
        self.relationship.connect_db_signals(dbstate)
        default_person = dbstate.db.get_default_person()
        if default_person is None or active_handle is None:
            return ""
        if (
            default_person.handle == self.disprel_defpers
            and active_handle == self.disprel_active
        ):
            return self.disprel_old

        active = dbstate.db.get_person_from_handle(active_handle)
        if active is None:
            # During merger this method can be called at a time when treemodel
            # and database are not in sync, resulting in active_handle != None,
            # but active == None; see bug 5290 for the details.
            return ""
        name = self.relationship.get_one_relationship(
            dbstate.db, default_person, active
        )
        # store present call data
        self.disprel_old = name
        self.disprel_defpers = default_person.handle
        self.disprel_active = active_handle
        if name:
            return name
        else:
            return ""

    def set_export_mode(self, value):
        self.set_busy_cursor(value)
        if value == self.export:
            return
        else:
            self.export = value

    def get_export_mode(self):
        return self.export

    def set_busy_cursor(self, value):
        if value == self.busy:
            return
        else:
            self.busy = value
        if self.window.get_window():
            if value:
                self.cursor = self.window.get_window().get_cursor()
                self.window.get_window().set_cursor(self.BUSY_CURSOR)
            else:
                self.window.get_window().set_cursor(self.cursor)
                if self.window.get_window().is_visible():
                    # avoid critical gdk error:
                    # Gdk-CRITICAL **: gdk_error_trap_pop_internal: assertion `trap != NULL' failed
                    # only process events if window is actually visible
                    process_pending_events()

    def set_open_widget(self, widget):
        self.widget = widget

    def set_open_recent_menu(self, menu):
        self.widget.set_menu(menu)

    def push_message(self, dbstate, text):
        self.status_text(text)
        GLib.timeout_add(5000, self.modify_statusbar, dbstate)

    def show_filter_results(self, dbstate, matched, total):
        # nav_type = self.viewmanager.active_page.navigation_type()
        # text = ((_("%(nav_type)s View") % {"nav_type": _(nav_type)}) +
        text = self.viewmanager.active_page.get_title() + (": %d/%d" % (matched, total))
        self.status.set_filter(text)

    def clear_filter_results(self):
        self.status.clear_filter()

    def modify_statusbar(self, dbstate, active=None):
        """Update the status bar with current object info.

        Since this is called via GLib.timeout_add it can happen at any time
        Gtk is idle or processing pending events.  Even in the midst of a
        multiple delete, before the GUI has been updated for missing objects.
        So it is susceptible to HandleErrors for missing data, thus the 'try'.
        """
        try:
            view = self.viewmanager.active_page
            if not isinstance(view, NavigationView) or dbstate is None:
                return

            nav_type = view.navigation_type()
            active_handle = self.get_active(nav_type, view.navigation_group())

            self.status.pop(self.status_id)

            if active_handle and dbstate.is_open():
                name, _obj = navigation_label(dbstate.db, nav_type, active_handle)
                # Append relationship to default person if enabled.
                if nav_type == "Person" and config.get("interface.statusbar") > 1:
                    if active_handle != dbstate.db.get_default_handle():
                        msg = self.display_relationship(dbstate, active_handle)
                        if msg:
                            name = "%s (%s)" % (name, msg.strip())
            else:
                name = _("No active object")

            if not name:
                name = self.NAV2MES[nav_type]

            self.status.push(self.status_id, name)
            process_pending_events()
        except HandleError:
            return

    def pulse_progressbar(self, value, text=None):
        self.progress.set_fraction(min(value / 100.0, 1.0))
        if text:
            self.progress.set_text("%s: %d%%" % (text, value))
        else:
            self.progress.set_text("%d%%" % value)
        process_pending_events()

    def status_text(self, text):
        self.status.pop(self.status_id)
        self.status.push(self.status_id, text)
        process_pending_events()

    def reload_symbols(self):
        self.symbols = config.get("utf8.in-use")
        self.death_symbol = config.get("utf8.death-symbol")

    def __develop_warn(self, button, warning_type):
        """
        Display a development warning message to the user, with the
        warning_type in it.

        :param warning_type: the general name of the warning, e.g. "master"
        :type warning_type: str
        """
        WarningDialog(
            _("Danger: This is unstable code!"),
            _("This Gramps ('%s') is a development release.\n") % warning_type
            + _(
                "This version is not meant for normal usage. Use "
                "at your own risk.\n"
                "\n"
                "This version may:\n"
                "1) Work differently than you expect.\n"
                "2) Fail to run at all.\n"
                "3) Crash often.\n"
                "4) Corrupt your data.\n"
                "5) Save data in a format that is incompatible with the "
                "official release.\n"
                "\n"
                "%(bold_start)sBACKUP%(bold_end)s "
                "your existing databases before opening "
                "them with this version, and make sure to export your "
                "data to XML every now and then."
            )
            % {"bold_start": "<b>", "bold_end": "</b>"},
            parent=self.window,
        )
