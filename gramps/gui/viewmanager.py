#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2005-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2009       Benny Malengier
# Copyright (C) 2010,2025  Nick Hall
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2012       Gary Burton
# Copyright (C) 2012       Doug Blank <doug.blank@gmail.com>
# Copyright (C) 2026       Gabriel Rios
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

"""
Manages the main window and the pluggable views
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
from collections import defaultdict
from collections.abc import Callable
import os
import tempfile
import time
import datetime
from io import StringIO
import gc
import html
import webbrowser
from typing import TYPE_CHECKING, Any

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

LOG = logging.getLogger(".")

# -------------------------------------------------------------------------
#
# GNOME modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import Gdk
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext
from gramps.cli.grampscli import CLIManager
from .user import User
from .plug import tool
from gramps.gen.plug import START
from gramps.gen.plug import REPORT
from gramps.gen.plug.report._constants import standalone_categories
from .plug import PluginWindows, ReportPluginDialog, ToolPluginDialog
from .plug.report import report, BookSelector
from .utils import AvailableUpdates, Popup, get_position_monitor
from .pluginmanager import GuiPluginManager
from gramps.gen.relationship import get_relationship_calculator
from .displaystate import DisplayState, RecentDocsMenu
from gramps.gen.const import (
    USER_DATA,
    ICON,
    URL_BUGTRACKER,
    URL_HOMEPAGE,
    URL_MAILINGLIST,
    URL_MANUAL_PAGE,
    URL_WIKISTRING,
    WIKI_EXTRAPLUGINS,
    URL_BUGHOME,
    DATA_DIR,
)
from gramps.gen.constfunc import is_quartz
from gramps.gen.config import config
from gramps.gen.errors import WindowActiveError
from .dialog import ErrorDialog, WarningDialog, QuestionDialog2, InfoDialog
from .widgets import Statusbar
from .undohistory import UndoHistory
from gramps.gen.utils.file import media_path_full
from .dbloader import DbLoader
from .display import display_help, display_url
from .configure import GrampsPreferences
from .aboutdialog import GrampsAboutDialog
from .navigator import Navigator
from .workspace import KeyboardShortcuts, WorkspaceHeader, WorkspaceTasks
from .fieldhelp import show_control_help
from .activity import show_activity
from .importresult import import_results_for, show_import_results
from .backupresult import SavedCopy, saved_copies_for, show_saved_copies
from .plugincatalogue import PluginCatalogue
from .views.tags import Tags
from .uimanager import ActionGroup, valid_action_name

if TYPE_CHECKING:
    from gramps.gen.plug import PluginData
    from .views.pageview import PageView

from gramps.gen.lib import (
    Person,
    Surname,
    Family,
    Media,
    Note,
    Place,
    Source,
    Repository,
    Citation,
    Event,
    EventType,
    ChildRef,
    DNATest,
    DNAMatch,
)
from gramps.gui.editors import (
    EditPerson,
    EditFamily,
    EditMedia,
    EditNote,
    EditPlace,
    EditSource,
    EditRepository,
    EditCitation,
    EditEvent,
    EditDNATest,
    EditDNAMatch,
)
from gramps.gui.editors.editprimary import EditPrimary
from gramps.gui.editors.editsecondary import EditSecondary
from gramps.gui.editors.editreference import EditReference
from gramps.gen.filters import reload_custom_filters
from .managedwindow import ManagedWindow
from .fs.manager import get_session, needs_access_code
from .fs.tools_window import close_tools_window, toggle_tools_window

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------

_UNSUPPORTED = ("Unsupported", _("Unsupported"))

WIKI_HELP_PAGE_FAQ = "%s_-_FAQ" % URL_MANUAL_PAGE
WIKI_HELP_PAGE_KEY = "%s_-_Keybindings" % URL_MANUAL_PAGE
WIKI_HELP_PAGE_MAN = "%s" % URL_MANUAL_PAGE

CSS_FONT = """
#view {
    font-family: %s;
  }
"""


# -------------------------------------------------------------------------
#
# _write_backup_atomically
#
# -------------------------------------------------------------------------
def _write_backup_atomically(
    filename: str, write_to: Callable[[str], object]
) -> tuple[bool, str | None]:
    """
    Run write_to(path) against a temporary file beside filename, then
    replace filename only when the write actually produced output.

    A writer that returns a falsy value, raises an exception, or leaves
    an empty file is treated as a failure; the previous contents of
    filename are left untouched in every failure case.

    :param filename: Final destination path for the backup file.
    :param write_to: Callable taking a temporary path and returning a
        truthy value on success, matching the writer's own return
        convention (PackageWriter.export/XmlWriter.write).
    :returns: A (success, error_message) tuple. error_message is only
        set when an unexpected exception was raised; a writer-reported
        failure returns (False, None) since the writer already showed
        its own error dialog.
    """
    directory = os.path.dirname(filename) or "."
    # Keep the real target name as the temp file's prefix (Gramps XML backups
    # are optionally gzip-compressed, and gzip embeds the path it was opened
    # with in its header) so an inspected header still points at a
    # recognisable name even though the file is renamed into place afterward.
    temp_prefix = os.path.basename(filename) + "."
    temp_path: str | None = None
    try:
        fd, temp_path = tempfile.mkstemp(
            dir=directory, prefix=temp_prefix, suffix=".tmp"
        )
        os.close(fd)
        try:
            result = write_to(temp_path)
        except Exception as err:
            # Warning, not LOG.exception/error: this failure is already
            # reported to the user via the caller's own dialog, and the
            # root logger's GtkHandler pops up its own bug-report dialog
            # for any ERROR-level record, which would otherwise duplicate
            # that message with an unrelated-looking crash prompt.
            LOG.warning("Backup writer failed while saving %s", filename, exc_info=True)
            return False, str(err)
        if not result:
            return False, None
        if not os.path.isfile(temp_path) or os.path.getsize(temp_path) == 0:
            return False, None
        os.replace(temp_path, filename)
        return True, None
    except Exception as err:
        # Covers failures outside the writer itself: creating the temp
        # file, or the final rename (e.g. the target is locked on Windows).
        # See the note above about using warning, not exception/error.
        LOG.warning(
            "Backup failed while preparing or finishing %s", filename, exc_info=True
        )
        return False, str(err)
    finally:
        if temp_path is not None and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


# -------------------------------------------------------------------------
#
# ViewManager
#
# -------------------------------------------------------------------------
class ViewManager(CLIManager):
    """
    **Overview**

    The ViewManager is the session manager of the program.
    Specifically, it manages the main window of the program. It is closely tied
    into the Gtk.UIManager to control all menus and actions.

    The ViewManager controls the various Views within the Gramps programs.
    Views are organised in categories. The categories can be accessed via
    a sidebar. Within a category, the different views are accesible via the
    toolbar of view menu.

    A View is a particular way of looking a information in the Gramps main
    window. Each view is separate from the others, and has no knowledge of
    the others.

    Examples of current views include:

    - Person View
    - Relationship View
    - Family View
    - Source View

    The View Manager does not have to know the number of views, the type of
    views, or any other details about the views. It simply provides the
    method of containing each view, and has methods for creating, deleting and
    switching between the views.

    """

    db_loader: DbLoader
    views: list[list[tuple["PluginData", type["PageView"]]]]
    pages: list["PageView"]

    def __init__(self, app, dbstate, view_category_order, user=None):
        """
        The viewmanager is initialised with a dbstate on which Gramps is
        working, and a fixed view_category_order, which is the order in which
        the view categories are accessible in the sidebar.
        """
        CLIManager.__init__(self, dbstate, setloader=False, user=user)

        self.view_category_order = view_category_order
        self.app = app

        # set pluginmanager to GUI one
        self._pmgr = GuiPluginManager.get_instance()
        self.merge_ids = []
        self.toolactions = None
        self.tool_menu_ui_id = None
        self.reportactions = None
        self.report_menu_ui_id = None

        self.active_page = None
        self.pages = []
        self.page_lookup = {}
        self.views = []
        self.current_views = []  # The current view in each category
        self.view_changing = False
        self.autobackup_time = time.time()  # time of start or last autobackup
        self.delay_timer = None  # autobackup delay timer for after wakeup
        self.prev_has_changed = 0  # db commit count at autobackup time

        self.show_navigator = config.get("interface.view")
        self.show_toolbar = config.get("interface.toolbar-on")
        self.fullscreen = config.get("interface.fullscreen")

        self.__build_main_window()  # sets self.uistate
        if self.user is None:
            self.user = User(
                error=ErrorDialog,
                parent=self.window,
                callback=self.uistate.pulse_progressbar,
                uistate=self.uistate,
                dbstate=self.dbstate,
            )
        self.__connect_signals()

        self.do_reg_plugins(self.dbstate, self.uistate)
        reload_custom_filters()
        # plugins loaded now set relationship class
        self.rel_class = get_relationship_calculator()
        self.uistate.set_relationship_class()
        # Need to call after plugins have been registered
        self.uistate.connect("update-available", self.process_updates)
        self.check_for_updates()
        # Set autobackup
        self.uistate.connect("autobackup", self.autobackup)
        self.uistate.set_backup_timer()
        self.uistate.set_toolbar()

    def check_for_updates(self):
        """
        Check for add-on updates.
        """
        howoften = config.get("behavior.check-for-addon-updates")
        update = False
        if howoften != 0:  # update never if zero
            year, mon, day = list(
                map(int, config.get("behavior.last-check-for-addon-updates").split("/"))
            )
            days = (datetime.date.today() - datetime.date(year, mon, day)).days
            if howoften == 1 and days >= 30:  # once a month
                update = True
            elif howoften == 2 and days >= 7:  # once a week
                update = True
            elif howoften == 3 and days >= 1:  # once a day
                update = True
            elif howoften == 4:  # always
                update = True

        if update:
            AvailableUpdates(self.uistate).start()

    def process_updates(self, addon_update_list: list[Any]) -> None:
        """
        Called when add-on updates are available.
        """
        updates = PluginWindows.UpdateAddons(
            self.uistate, [], addon_update_list, self.dbstate
        )
        if updates.rescan and not updates.registration_handled:
            self.do_reg_plugins(self.dbstate, self.uistate, rescan=True)

    def _errordialog(self, title, errormessage):
        """
        Show the error.
        In the GUI, the error is shown, and a return happens
        """
        ErrorDialog(title, errormessage, parent=self.uistate.window)
        return 1

    def __build_main_window(self):
        """
        Builds the GTK interface
        """
        width = config.get("interface.main-window-width")
        height = config.get("interface.main-window-height")
        horiz_position = config.get("interface.main-window-horiz-position")
        vert_position = config.get("interface.main-window-vert-position")
        font = config.get("utf8.selected-font")

        self.window = Gtk.ApplicationWindow(application=self.app)
        self.app.window = self.window
        self.window.set_icon_from_file(ICON)
        monitor = get_position_monitor(
            self.window, horiz_position, vert_position, width
        )
        restore_position = monitor is not None
        if monitor is None:
            display = self.window.get_display()
            if display is not None and display.get_n_monitors():
                monitor = display.get_monitor(0)
        if monitor is not None:
            workarea = monitor.get_workarea()
            if workarea and workarea.width > 30 and workarea.height > 60:
                width = min(width, workarea.width - 30)
                height = min(height, workarea.height - 60)
        self.window.set_default_size(width, height)
        if restore_position:
            self.window.move(horiz_position, vert_position)

        self.load_css()

        self.provider = Gtk.CssProvider()
        self.change_font(font)

        # Set the mnemonic modifier on Macs to alt-ctrl so that it
        # doesn't interfere with the extended keyboard, see
        # https://gramps-project.org/bugs/view.php?id=6943
        if is_quartz():
            self.window.set_mnemonic_modifier(
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK
            )
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(vbox)
        self.hpane = Gtk.Paned()
        self.ebox = Gtk.EventBox()
        self.ebox.get_accessible().set_name(_("Workspace navigation"))

        self.navigator = Navigator(self)
        self.ebox.add(self.navigator.get_top())
        self.hpane.pack1(self.ebox, False, False)
        self.hpane.show()

        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.notebook.set_show_tabs(False)
        self.notebook.show()
        self.__init_lists()
        self.__build_ui_manager()

        self.workspace_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.workspace_split = Gtk.Paned()
        self.workspace_split.pack1(self.notebook, True, False)
        self.workspace_host.pack_start(self.workspace_split, True, True, 0)
        self.workspace_split.show()
        self.hpane.add2(self.workspace_host)
        self.workspace_host.show()
        toolbar = self.uimanager.get_widget("ToolBar")
        toolbar.show_all()
        self.statusbar = Statusbar()
        self.statusbar.show()
        vbox.pack_end(self.statusbar, False, True, 0)
        self.workspace_header = WorkspaceHeader(self.window)
        self.workspace_header.bind_titlebar(vbox)
        self.workspace_header.menu_bar = Gtk.MenuBar.new_from_model(
            self.app.get_menubar()
        )
        self.workspace_header.menu_bar.set_no_show_all(True)
        vbox.pack_start(self.workspace_header.menu_bar, False, False, 0)
        toolbar_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        toolbar_holder.pack_start(toolbar, False, True, 0)
        toolbar_holder.show()
        vbox.pack_start(toolbar_holder, False, False, 0)
        self.workspace_header.bind_toolbar(toolbar_holder, vbox)
        vbox.pack_end(self.hpane, True, True, 0)
        vbox.show()

        self.uistate = DisplayState(self.window, self.statusbar, self.uimanager, self)
        try:
            fs_btn = self.statusbar.get_fs_status_button()
            fs_btn.set_tooltip_text(_("FamilySearch tools"))
            fs_btn.connect("clicked", self._on_fs_status_clicked)
        except Exception:
            LOG.warning("Failed to connect FamilySearch status button", exc_info=True)
        self._update_familysearch_ui()

        # Create history objects
        for nav_type in (
            "Person",
            "Family",
            "Event",
            "Place",
            "Source",
            "Citation",
            "Repository",
            "Note",
            "Media",
            "DNATest",
            "DNAMatch",
        ):
            self.uistate.register(self.dbstate, nav_type, 0)

        self.dbstate.connect("database-changed", self.uistate.db_changed)
        self.workspace_header.bind_manager(self)
        self.statusbar.bind_workspace(self)
        self.workspace_tasks = WorkspaceTasks(self)
        self.workspace_tasks.get_accessible().set_name(_("Open research tasks"))
        self.workspace_host.pack_start(self.workspace_tasks, False, False, 0)
        self.workspace_host.reorder_child(self.workspace_tasks, 0)
        from gramps.gui.recordworkspace import RecordInspector

        self.workspace_inspector = RecordInspector(self)
        self.workspace_inspector.get_accessible().set_name(_("Record inspector"))
        self.workspace_split.pack2(self.workspace_inspector, False, False)

        self.tags = Tags(self.uistate, self.dbstate)

        # handle OPEN Recent Menu, insert it into the toolbar.
        self.recent_manager = RecentDocsMenu(
            self.uistate, self.dbstate, self._read_recent_file
        )
        self.recent_manager.build(update_menu=False)

        self.db_loader = DbLoader(self.dbstate, self.uistate)

        self.__setup_navigator()

        # need to get toolbar again, because it is a new object now.
        toolbar = self.uimanager.get_widget("ToolBar")
        if self.show_toolbar:
            toolbar.show()
        else:
            toolbar.hide()

        if self.fullscreen:
            self.window.fullscreen()

        self.window.set_title("%s - Gramps" % _("No Family Tree"))
        self.window.show()

    def _on_fs_status_clicked(self, *_args):
        """
        Toggle the FamilySearch Tools window.
        Prompt for login when needed before opening the tools window.
        """
        if not self._familysearch_enabled():
            return

        sess = get_session(dbstate=self.dbstate, uistate=self.uistate)
        if not sess and self._familysearch_needs_access_code():
            self._show_preferences_panel(GrampsPreferences.PANEL_INTEGRATIONS)
            return

        if not sess or not (
            getattr(sess, "access_token", None) or getattr(sess, "connected", False)
        ):
            try:
                dialog = QuestionDialog2(
                    _("FamilySearch"),
                    _(
                        "You are not logged in to FamilySearch. Would you like "
                        "to sign in now?"
                    ),
                    _("Sign in"),
                    _("Cancel"),
                    parent=self.uistate.window,
                )
                if dialog.run():
                    self.login()
            except Exception:
                LOG.warning("Failed to show FamilySearch login dialog", exc_info=True)
            return

        toggle_tools_window(sess)

    def _familysearch_needs_access_code(self) -> bool:
        """
        Return whether foundation middleware is missing its access code.
        """
        return needs_access_code()

    def _show_preferences_panel(self, panel_name: str | None = None) -> None:
        """
        Open preferences and optionally select a panel.
        """
        try:
            gwm = getattr(getattr(self, "uistate", None), "gwm", None)
            preferences = None
            if gwm is not None:
                preferences = gwm.get_item_from_id(id(GrampsPreferences))
            if preferences is not None:
                if panel_name and hasattr(preferences, "select_panel"):
                    preferences.select_panel(panel_name)
                preferences._present()
                return
        except Exception:
            LOG.warning("Failed to select open preferences panel", exc_info=True)

        try:
            GrampsPreferences(self.uistate, self.dbstate, initial_panel=panel_name)
        except WindowActiveError:
            return

    def _familysearch_enabled(self):
        """
        Return whether the FamilySearch integration is enabled.
        """
        return bool(config.get("familysearch.enable"))

    def _update_familysearch_ui(self):
        """
        Update FamilySearch UI visibility to match configuration and db state.
        """
        enabled = self._familysearch_enabled()
        has_database = bool(getattr(self, "file_loaded", False))
        visible = enabled and has_database

        try:
            self.statusbar.set_fs_visible(visible)
            if not visible:
                self.statusbar.set_fs_online(False)
        except Exception:
            LOG.warning("Failed to update FamilySearch status button", exc_info=True)

        if not visible:
            close_tools_window()

        if hasattr(self, "uimanager"):
            if hasattr(self, "familysearchgroup"):
                self.uimanager.set_actions_visible(self.familysearchgroup, enabled)
                self.uimanager.set_actions_sensitive(self.familysearchgroup, visible)
            self.uimanager.update_menu()

    def __setup_navigator(self):
        """
        If we have enabled te sidebar, show it, and turn off the tabs. If
        disabled, hide the sidebar and turn on the tabs.
        """
        if self.show_navigator:
            self.ebox.show()
        else:
            self.ebox.hide()

    def __connect_signals(self):
        """
        Connects the signals needed
        """
        self.del_event = self.window.connect("delete-event", self.quit)
        self.notebook.connect("switch-page", self.view_changed)

    def cb_keyboard_shortcuts(self, *args: object) -> None:
        """Show the current native shortcuts while retaining the online reference."""
        dialog = KeyboardShortcuts(self.window)
        try:
            while dialog.run() == Gtk.ResponseType.HELP:
                key_bindings()
        finally:
            dialog.destroy()

    def cb_explain_control(self, *args: object) -> None:
        """Explain the current native field without reading its input or changing it."""
        show_control_help(self.uistate.gwm.contextual_help_window(self.window))

    def cb_local_activity(self, *args: object) -> None:
        """Inspect retained current-tree operations without restarting them."""
        show_activity(self.window, self.dbstate)

    def cb_import_results(self, *args: object) -> None:
        """Inspect private current-tree import reports without rerunning an import."""
        show_import_results(self.window, import_results_for(self.dbstate), self)

    def cb_saved_copies(self, *args: object) -> None:
        """Inspect generated native copies and deliberately start separate recovery."""
        show_saved_copies(self.window, self.dbstate, self)

    def restore_saved_copy(self, receipt: SavedCopy) -> None:
        """Reuse the Family Tree manager's explicit open/recovery protections."""
        if self.uistate.get_export_mode() or not self.hpane.get_sensitive():
            ErrorDialog(
                _("Recovery unavailable"),
                _("Finish the current native operation before restoring a saved copy."),
                parent=self.window,
            )
            return
        reason = receipt.unavailable_reason()
        if reason:
            ErrorDialog(_("Saved copy unavailable"), reason, parent=self.window)
            return
        self.open_tree_manager(restore_copy=receipt)

    def __init_lists(self):
        """
        Initialize the actions lists for the UIManager
        """
        self._app_actionlist = [
            ("quit", self.quit, None if is_quartz() else "<PRIMARY>q"),
            ("preferences", self.preferences_activate),
            ("about", self.display_about_box),
        ]

        self._file_action_list = [
            # ('FileMenu', None, _('_Family Trees')),
            ("Open", self.__open_activate, "<PRIMARY>o"),
            # ('OpenRecent'_("Open an existing database")),
            # ('quit', self.quit, "<PRIMARY>q"),
            # ('ViewMenu', None, _('_View')),
            ("Navigator", self.navigator_toggle, "<PRIMARY>m", self.show_navigator),
            ("Toolbar", self.toolbar_toggle, "", self.show_toolbar),
            ("Fullscreen", self.fullscreen_toggle, "F11", self.fullscreen),
            # ('EditMenu', None, _('_Edit')),
            # ('preferences', self.preferences_activate),
            # ('HelpMenu', None, _('_Help')),
            ("HomePage", home_page_activate),
            ("MailingLists", mailing_lists_activate),
            ("ReportBug", report_bug_activate),
            ("ExtraPlugins", extra_plugins_activate),
            # ('about', self.display_about_box),
            ("PluginStatus", self.__plugin_status),
            ("AddonManager", self.__addon_manager),
            ("FAQ", faq_activate),
            ("KeyBindings", self.cb_keyboard_shortcuts),
            ("ExplainControl", self.cb_explain_control, "<shift>F1"),
            ("LocalActivity", self.cb_local_activity),
            ("ImportResults", self.cb_import_results),
            ("SavedCopies", self.cb_saved_copies),
            ("UserManual", manual_activate, "F1"),
            ("TipOfDay", self.tip_of_day_activate),
        ]

        self._readonly_action_list = [
            ("Close", self.close_database, "<control>w"),
            ("Export", self.export_data, "<PRIMARY>e"),
            ("Backup", self.quick_backup),
            ("Abandon", self.abort),
            ("Reports", self.reports_clicked),
            # ('GoMenu', None, _('_Go')),
            # ('ReportsMenu', None, _('_Reports')),
            ("Books", self.run_book),
            # ('WindowsMenu', None, _('_Windows')),
            # ('F2', self.__keypress, 'F2'),   #pedigreeview
            # ('F3', self.__keypress, 'F3'),     # timelinepedigreeview
            # ('F4', self.__keypress, 'F4'),     # timelinepedigreeview
            # ('F5', self.__keypress, 'F5'),     # timelinepedigreeview
            # ('F6', self.__keypress, 'F6'),     # timelinepedigreeview
            # ('F7', self.__keypress, 'F7'),
            # ('F8', self.__keypress, 'F8'),
            # ('F9', self.__keypress, 'F9'),
            # ('F11', self.__keypress, 'F11'),  # used to go full screen
            # ('F12', self.__keypress, 'F12'),
            # ('<PRIMARY>BackSpace', self.__keypress, '<PRIMARY>BackSpace'),
            # ('<PRIMARY>Delete', self.__keypress, '<PRIMARY>Delete'),
            # ('<PRIMARY>Insert', self.__keypress, '<PRIMARY>Insert'),
            # ('<PRIMARY>J', self.__keypress, '<PRIMARY>J'),
            ("PRIMARY-1", self.__gocat, "<PRIMARY>1"),
            ("PRIMARY-2", self.__gocat, "<PRIMARY>2"),
            ("PRIMARY-3", self.__gocat, "<PRIMARY>3"),
            ("PRIMARY-4", self.__gocat, "<PRIMARY>4"),
            ("PRIMARY-5", self.__gocat, "<PRIMARY>5"),
            ("PRIMARY-6", self.__gocat, "<PRIMARY>6"),
            ("PRIMARY-7", self.__gocat, "<PRIMARY>7"),
            ("PRIMARY-8", self.__gocat, "<PRIMARY>8"),
            ("PRIMARY-9", self.__gocat, "<PRIMARY>9"),
            ("PRIMARY-0", self.__gocat, "<PRIMARY>0"),
            # NOTE: CTRL+ALT+NUMBER is set in gramps.gui.navigator
            ("PRIMARY-N", self.__next_view, "<PRIMARY>N"),
            # the following conflicts with PrintView!!!
            ("PRIMARY-P", self.__prev_view, "<PRIMARY>P"),
        ]

        self._action_action_list = [
            ("Clipboard", self.clipboard, "<PRIMARY>b"),
            # ('AddMenu', None, _('_Add')),
            # ('AddNewMenu', None, _('New')),
            ("PersonAdd", self.add_new_person, "<shift><Alt>p"),
            ("FamilyAdd", self.add_new_family, "<shift><Alt>f"),
            ("EventAdd", self.add_new_event, "<shift><Alt>e"),
            ("PlaceAdd", self.add_new_place, "<shift><Alt>l"),
            ("SourceAdd", self.add_new_source, "<shift><Alt>s"),
            ("CitationAdd", self.add_new_citation, "<shift><Alt>c"),
            ("RepositoryAdd", self.add_new_repository, "<shift><Alt>r"),
            ("MediaAdd", self.add_new_media, "<shift><Alt>m"),
            ("NoteAdd", self.add_new_note, "<shift><Alt>n"),
            ("DNATestAdd", self.add_new_dnatest),
            ("DNAMatchAdd", self.add_new_dnamatch),
            ("UndoHistory", self.undo_history, "<PRIMARY>H"),
            # --------------------------------------
            ("Import", self.import_data, "<PRIMARY>i"),
            ("Tools", self.tools_clicked),
            # ('BookMenu', None, _('_Bookmarks')),
            # ('ToolsMenu', None, _('_Tools')),
            ("ConfigView", self.config_view, "<shift><PRIMARY>c"),
        ]

        self._undo_action_list = [
            ("Undo", self.undo, "<PRIMARY>z"),
        ]

        self._redo_action_list = [
            ("Redo", self.redo, "<shift><PRIMARY>z"),
        ]

        self._familysearch_action_list = [
            ("Login", self.login, "<control>l"),
        ]

    def login(self, *action):
        """
        Login to FamilySearch.
        """
        if not self._familysearch_enabled():
            return

        session = get_session(dbstate=self.dbstate, uistate=self.uistate)
        if not session:
            ErrorDialog(
                _("FamilySearch"),
                _("FamilySearch is not configured (no session)."),
                parent=self.uistate.window,
            )
            return

        self.uistate.set_busy_cursor(True)
        self.statusbar.set_fs_online(False)

        try:
            auth_code = session.authorize()
            if not auth_code:
                ErrorDialog(
                    _("FamilySearch"),
                    _("User consent declined"),
                    parent=self.uistate.window,
                )
                return

            if not session.get_token(auth_code):
                ErrorDialog(
                    _("FamilySearch"),
                    _("Authorization error"),
                    parent=self.uistate.window,
                )
                return

        finally:
            self.uistate.set_busy_cursor(False)

        online = bool(
            getattr(session, "connected", False)
            or getattr(session, "access_token", None)
        )
        self.statusbar.set_fs_online(online)
        if online:
            self._maybe_offer_empty_tree_import(session)

    def _database_is_empty_tree(self) -> bool:
        """
        Return whether the active database has no people.
        """
        if not getattr(self, "file_loaded", False):
            return False

        dbstate = getattr(self, "dbstate", None)
        if dbstate is None:
            return False

        is_open = getattr(dbstate, "is_open", None)
        if callable(is_open):
            try:
                if not is_open():
                    return False
            except Exception:
                return False

        db = getattr(dbstate, "db", None)
        if db is None:
            return False

        count_people = getattr(db, "get_number_of_people", None)
        if callable(count_people):
            try:
                return int(count_people() or 0) == 0
            except Exception:
                pass

        get_person_handles = getattr(db, "get_person_handles", None)
        if callable(get_person_handles):
            try:
                return len(list(get_person_handles())) == 0
            except Exception:
                return False

        return False

    def _maybe_offer_empty_tree_import(self, session) -> None:
        """
        Offer a FamilySearch starter import after login for an empty tree.
        """
        if not self._familysearch_enabled():
            return
        if getattr(self, "_fs_empty_tree_import_prompted", False):
            return
        if not self._database_is_empty_tree():
            return

        self._fs_empty_tree_import_prompted = True
        try:
            from .fs.actions import offer_empty_tree_import

            offer_empty_tree_import(
                self.dbstate,
                self.uistate,
                getattr(self.uistate, "track", None),
                session,
                self.uistate.window,
            )
        except Exception:
            LOG.warning("Failed to show FamilySearch empty-tree import", exc_info=True)

    def run_book(self, *action):
        """
        Run a book.
        """
        try:
            BookSelector(self.dbstate, self.uistate)
        except WindowActiveError:
            return

    def __gocat(self, action, value):
        """
        Callback that is called on ctrl+number press. It moves to the
        requested category like __next_view/__prev_view. 0 is 10
        """
        cat = int(action.get_name()[-1])
        if cat == 0:
            cat = 10
        cat -= 1
        if cat >= len(self.current_views):
            # this view is not present
            return False
        self.goto_page(cat, None)

    def __next_view(self, action, value):
        """
        Callback that is called when the next category action is selected.  It
        selects the next category as the active category. If we reach the end,
        we wrap around to the first.
        """
        curpage = self.notebook.get_current_page()
        # find cat and view of the current page
        for key in self.page_lookup:
            if self.page_lookup[key] == curpage:
                cat_num, view_num = key
                break
        # now go to next category
        if cat_num >= len(self.current_views) - 1:
            self.goto_page(0, None)
        else:
            self.goto_page(cat_num + 1, None)

    def __prev_view(self, action, value):
        """
        Callback that is called when the previous category action is selected.
        It selects the previous category as the active category. If we reach
        the beginning of the list, we wrap around to the last.
        """
        curpage = self.notebook.get_current_page()
        # find cat and view of the current page
        for key in self.page_lookup:
            if self.page_lookup[key] == curpage:
                cat_num, view_num = key
                break
        # now go to next category
        if cat_num > 0:
            self.goto_page(cat_num - 1, None)
        else:
            self.goto_page(len(self.current_views) - 1, None)

    def init_interface(self):
        """
        Initialize the interface.
        """
        self.views = self.get_available_views()
        defaults = views_to_show(self.views, config.get("preferences.use-last-view"))
        self.current_views = defaults[2]

        self.navigator.load_plugins(self.dbstate, self.uistate)

        self.goto_page(defaults[0], defaults[1])

        self.uimanager.set_actions_sensitive(self.fileactions, False)
        self.__build_tools_menu(self._pmgr.get_reg_tools())
        self.__build_report_menu(self._pmgr.get_reg_reports())
        self._pmgr.connect("plugins-reloaded", self.__rebuild_report_and_tool_menus)
        self.uimanager.set_actions_sensitive(self.fileactions, True)
        if not self.file_loaded:
            self.uimanager.set_actions_visible(self.actiongroup, False)
            self.uimanager.set_actions_visible(self.readonlygroup, False)
            self.uimanager.set_actions_visible(self.undoactions, False)
            self.uimanager.set_actions_visible(self.redoactions, False)
        config.connect("interface.statusbar", self.__statusbar_key_update)
        config.connect("familysearch.enable", self.__familysearch_key_update)
        self._update_familysearch_ui()

    def __statusbar_key_update(self, client, cnxn_id, entry, data):
        """
        Callback function for statusbar key update
        """
        self.uistate.modify_statusbar(self.dbstate)

    def __familysearch_key_update(self, client, cnxn_id, entry, data):
        """
        Callback function for FamilySearch enablement changes.
        """
        self._update_familysearch_ui()

    def post_init_interface(self, show_manager=True):
        """
        Showing the main window is deferred so that
        ArgHandler can work without it always shown
        """
        self.window.show()
        if not self.dbstate.is_open() and show_manager:
            self.__open_activate(None, None)

    def do_reg_plugins(self, dbstate, uistate, rescan=False):
        """
        Register the plugins at initialization time. The plugin status window
        is opened on an error if the user has requested.
        """
        # registering plugins
        self.uistate.status_text(_("Registering plugins..."))
        error = CLIManager.do_reg_plugins(self, dbstate, uistate, rescan=rescan)

        #  get to see if we need to open the plugin status window
        if error and config.get("behavior.pop-plugin-status"):
            self.__plugin_status()

        self.uistate.push_message(self.dbstate, _("Ready"))

    def confirm_note_drafts(self, parent: Gtk.Window | None = None) -> bool:
        """Resolve research drafts before a tree or application can be closed."""
        inspector = getattr(self, "workspace_inspector", None)
        return inspector is None or inspector.note_drafts.confirm(parent)

    def confirm_tree_change(self, parent: Gtk.Window | None = None) -> bool:
        """Let native editors resolve their work before closing their database."""
        if getattr(self, "editor_transition_active", False):
            return False
        self.editor_transition_active = True
        try:
            database = self.dbstate.db
            windows = list(self.uistate.gwm.id2item.values())
            editors = [
                item
                for item in windows
                if isinstance(item, (EditPrimary, EditSecondary, EditReference))
                and item.opened
                and item.db is database
            ]
            editors.sort(key=lambda item: len(item.track), reverse=True)
            for editor in editors:
                if not editor.opened:
                    continue
                children = [
                    item
                    for item in windows
                    if item.opened
                    and len(item.track) > len(editor.track)
                    and item.track[: len(editor.track)] == editor.track
                ]
                if not isinstance(editor, EditPrimary) or children:
                    window = children[-1].window if children else editor.window
                    WarningDialog(
                        _("Finish the open editor first"),
                        _(
                            "Use Save or Cancel in the open detail editor before changing trees or closing Gramps. Your current work has been kept."
                        ),
                        parent=window,
                    )
                    if window is not None:
                        window.present()
                    return False
                # close() owns each editor's native validation and SaveDialog.
                # Never use close_track(): it destroys children after close(),
                # even when an editor has cancelled its close request.
                editor.close()
                if editor.opened:
                    return False
            return self.confirm_note_drafts(parent)
        finally:
            self.editor_transition_active = False

    def close_database(self, action=None, make_backup=True):
        """
        Close the database
        """
        if not self.confirm_tree_change():
            return False
        self.dbstate.no_database()
        self.post_close_db()

    def no_del_event(self, *obj):
        """Routine to prevent window destroy with default handler if user
        hits 'x' multiple times."""
        return True

    def quit(self, *obj):
        """
        Closes out the program, backing up data
        """
        if not self.confirm_tree_change():
            return True
        # mark interface insenstitive to prevent unexpected events
        self.uistate.set_sensitive(False)
        # the following prevents reentering quit if user hits 'x' again
        self.window.disconnect(self.del_event)
        # the following prevents premature closing of main window if user
        # hits 'x' multiple times.
        self.window.connect("delete-event", self.no_del_event)

        # backup data
        if config.get("database.backup-on-exit"):
            self.autobackup()

        # close the database
        if self.dbstate.is_open():
            self.dbstate.db.close(user=self.user)

        # have each page save anything, if they need to:
        self.__delete_pages()

        # save the current window size
        width, height = self.window.get_size()
        config.set("interface.main-window-width", width)
        config.set("interface.main-window-height", height)
        # save the current window position
        horiz_position, vert_position = self.window.get_position()
        if (
            get_position_monitor(self.window, horiz_position, vert_position, width)
            is not None
        ):
            config.set("interface.main-window-horiz-position", horiz_position)
            config.set("interface.main-window-vert-position", vert_position)
        config.save()
        self.app.quit()

    def abort(self, *obj):
        """
        Abandon changes and quit.
        """
        if self.dbstate.db.abort_possible:
            dialog = QuestionDialog2(
                _("Abort changes?"),
                _(
                    "Aborting changes will return the database to the state "
                    "it was before you started this editing session."
                ),
                _("Abort changes"),
                _("Cancel"),
                parent=self.uistate.window,
            )

            if dialog.run():
                if not self.confirm_tree_change():
                    return
                self.dbstate.db.disable_signals()
                while self.dbstate.db.undo():
                    pass
                self.quit()
        else:
            WarningDialog(
                _("Cannot abandon session's changes"),
                _(
                    "Changes cannot be completely abandoned because the "
                    "number of changes made in the session exceeded the "
                    "limit."
                ),
                parent=self.uistate.window,
            )

    def __init_action_group(self, name, actions, sensitive=True, toggles=None):
        """
        Initialize an action group for the UIManager
        """
        new_group = ActionGroup(name, actions)
        self.uimanager.insert_action_group(new_group)
        self.uimanager.set_actions_sensitive(new_group, sensitive)
        return new_group

    def __build_ui_manager(self):
        """
        Builds the action groups
        """
        self.uimanager = self.app.uimanager

        self.actiongroup = self.__init_action_group("RW", self._action_action_list)
        self.readonlygroup = self.__init_action_group("RO", self._readonly_action_list)
        self.familysearchgroup = self.__init_action_group(
            "FS", self._familysearch_action_list
        )
        self.fileactions = self.__init_action_group(
            "FileWindow", self._file_action_list
        )
        self.undoactions = self.__init_action_group(
            "Undo", self._undo_action_list, sensitive=False
        )
        self.redoactions = self.__init_action_group(
            "Redo", self._redo_action_list, sensitive=False
        )
        self.appactions = ActionGroup("AppActions", self._app_actionlist, "app")
        self.uimanager.insert_action_group(self.appactions, gio_group=self.app)

    def preferences_activate(self, *obj, initial_panel: str | None = None) -> None:
        """
        Open the preferences dialog.
        """
        self._show_preferences_panel(initial_panel)

    def load_css(self):
        for css_file in ("gramps.css", "familysearch.css"):
            css_path = os.path.join(DATA_DIR, css_file)
            if not os.path.isfile(css_path):
                continue
            provider = Gtk.CssProvider()
            provider.load_from_path(css_path)
            Gtk.StyleContext.add_provider_for_screen(
                self.window.get_screen(),
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def reset_font(self):
        """
        Reset to the default application font.
        """
        Gtk.StyleContext.remove_provider_for_screen(
            self.window.get_screen(), self.provider
        )

    def change_font(self, font):
        """
        Change the default application font.
        Only in the case we use symbols.
        """
        if config.get("utf8.in-use") and font != "":
            css_font = CSS_FONT % font
            try:
                self.provider.load_from_data(css_font.encode("UTF-8"))
                Gtk.StyleContext.add_provider_for_screen(
                    self.window.get_screen(),
                    self.provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )
                return True
            except:
                # Force gramps to use the standard font.
                print("I can't set the new font :", font)
                config.set("utf8.in-use", False)
                config.set("utf8.selected-font", "")
        return False

    def tip_of_day_activate(self, *obj):
        """
        Display Tip of the day
        """
        from .tipofday import TipOfDay

        TipOfDay(self.uistate)

    def __plugin_status(self, obj=None, data=None):
        """
        Display plugin status dialog
        """
        try:
            PluginWindows.PluginStatus(self.dbstate, self.uistate, [])
        except WindowActiveError:
            pass

    def __addon_manager(self, obj=None, data=None):
        """
        Display the addon manager dialog
        """
        try:
            PluginWindows.AddonManager(self.dbstate, self.uistate, [])
        except WindowActiveError:
            pass

    def navigator_toggle(self, action, value):
        """
        Set the sidebar based on the value of the toggle button. Save the
        results in the configuration settings
        """
        action.set_state(value)
        if value.get_boolean():
            self.ebox.show()
            config.set("interface.view", True)
            self.show_navigator = True
        else:
            self.ebox.hide()
            config.set("interface.view", False)
            self.show_navigator = False
        config.save()

    def toolbar_toggle(self, action, value):
        """
        Set the toolbar based on the value of the toggle button. Save the
        results in the configuration settings
        """
        action.set_state(value)
        toolbar = self.uimanager.get_widget("ToolBar")
        if value.get_boolean():
            toolbar.show_all()
            config.set("interface.toolbar-on", True)
        else:
            toolbar.hide()
            config.set("interface.toolbar-on", False)
        config.save()

    def fullscreen_toggle(self, action, value):
        """
        Set the main Gramps window fullscreen based on the value of the
        toggle button. Save the setting in the config file.
        """
        action.set_state(value)
        if value.get_boolean():
            self.window.fullscreen()
            config.set("interface.fullscreen", True)
        else:
            self.window.unfullscreen()
            config.set("interface.fullscreen", False)
        config.save()

    def get_views(self) -> list[list[tuple["PluginData", type["PageView"]]]]:
        """
        Return the view definitions.
        """
        return self.views

    def goto_page(self, cat_num: int, view_num: int | None) -> "PageView":
        """
        Create the page if it doesn't exist and make it the current page.
        """
        if view_num is None:
            view_num = self.current_views[cat_num]
        else:
            self.current_views[cat_num] = view_num

        page_num = self.page_lookup.get((cat_num, view_num))
        if page_num is None:
            page_def = self.views[cat_num][view_num]
            page_num = self.notebook.get_n_pages()
            self.page_lookup[(cat_num, view_num)] = page_num
            self.__create_page(page_def[0], page_def[1])

        self.notebook.set_current_page(page_num)
        try:
            return self.pages[page_num]
        except IndexError:
            # The following is to avoid 'IndexError: list index out of range'
            # Should solve bug 12636
            return self.pages[0]

    def get_category(self, cat_name):
        """
        Return the category number from the given category name.
        """
        for cat_num, cat_views in enumerate(self.views):
            if cat_name == cat_views[0][0].category[1]:
                return cat_num
        return None

    def __create_dummy_page(self, pdata, error):
        """Create a dummy page"""
        from .views.pageview import DummyPage

        return DummyPage(
            pdata.name,
            pdata,
            self.dbstate,
            self.uistate,
            _("View failed to load. Check error output."),
            error,
        )

    def __create_page(self, pdata, page_def):
        """
        Create a new page and set it as the current page.
        """
        try:
            page = page_def(pdata, self.dbstate, self.uistate)
        except:
            import traceback

            LOG.warning("View '%s' failed to load.", pdata.id)
            traceback.print_exc()
            page = self.__create_dummy_page(pdata, traceback.format_exc())

        try:
            page_display = page.get_display()
        except:
            import traceback

            print("ERROR: '%s' failed to create view" % pdata.name)
            traceback.print_exc()
            page = self.__create_dummy_page(pdata, traceback.format_exc())
            page_display = page.get_display()

        page.define_actions()
        page.post()

        self.pages.append(page)

        # create icon/label for notebook tab (useful for debugging)
        hbox = Gtk.Box()
        image = Gtk.Image()
        image.set_from_icon_name(page.get_stock(), Gtk.IconSize.MENU)
        hbox.pack_start(image, False, True, 0)
        hbox.add(Gtk.Label(label=pdata.name))
        hbox.show_all()
        page_num = self.notebook.append_page(page.get_display(), hbox)
        if self.active_page:
            self.active_page.post_create()
        if not self.file_loaded:
            self.uimanager.set_actions_visible(self.actiongroup, False)
            self.uimanager.set_actions_visible(self.readonlygroup, False)
            self.uimanager.set_actions_visible(self.undoactions, False)
            self.uimanager.set_actions_visible(self.redoactions, False)
            self.uimanager.set_actions_visible(self.familysearchgroup, False)
        return page

    def view_changed(self, notebook, page, page_num):
        """
        Called when the notebook page is changed.
        """
        if self.view_changing:
            return
        self.view_changing = True

        cat_num = view_num = None
        for key in self.page_lookup:
            if self.page_lookup[key] == page_num:
                cat_num, view_num = key
                break

        # Save last view in configuration
        view_id = self.views[cat_num][view_num][0].id
        config.set("preferences.last-view", view_id)
        last_views = config.get("preferences.last-views")
        if len(last_views) != len(self.views):
            # If the number of categories has changed then reset the defaults
            last_views = [""] * len(self.views)
        last_views[cat_num] = view_id
        config.set("preferences.last-views", last_views)
        config.save()

        self.navigator.view_changed(cat_num, view_num)
        metadata = self.views[cat_num][view_num][0]
        self.workspace_header.set_view(metadata.category[1], metadata.name)
        self.__change_page(page_num)
        self.workspace_tasks.update_view()
        self.workspace_inspector.update_view()
        self.view_changing = False

    def __change_page(self, page_num):
        """
        Perform necessary actions when a page is changed.
        """
        self.workspace_tasks.capture_current()
        self.workspace_tasks.cancel_restore()
        self.__disconnect_previous_page()

        # The following is to avoid 'IndexError: list index out of range'
        # Bugs: 12304, 12429, 12623, 12695
        try:
            self.active_page = self.pages[page_num]
        except IndexError:
            self.active_page = self.pages[0]
        self.__connect_active_page(page_num)
        self.active_page.set_active()
        target = self.active_page
        deadline = time.monotonic() + 0.016
        while time.monotonic() < deadline and Gtk.events_pending():
            Gtk.main_iteration_do(False)

        # bug 12048 this avoids crash if part of toolbar in view is not shown
        # because of a small screen when changing views.  Part of the Gtk code
        # was deleting a toolbar object too soon; and another part of Gtk still
        # had a reference.
        def cb_page_changed() -> bool:
            """Do not rebuild a new view's toolbar on behalf of a retired page."""
            if self.active_page is not target:
                return False
            self.uimanager.update_menu()
            target.change_page()
            return False

        GLib.idle_add(cb_page_changed, priority=GLib.PRIORITY_DEFAULT_IDLE - 10)

    def __delete_pages(self):
        """
        Calls on_delete() for each view
        """
        for page in self.pages:
            page.on_delete()

    def __disconnect_previous_page(self):
        """
        Disconnects the previous page, removing the old action groups
        and removes the old UI components.
        """
        list(map(self.uimanager.remove_ui, self.merge_ids))

        if self.active_page is not None:
            self.active_page.set_inactive()
            groups = self.active_page.get_actions()
            for grp in groups:
                if grp in self.uimanager.get_action_groups():
                    self.uimanager.remove_action_group(grp)
            self.active_page = None

    def __connect_active_page(self, page_num):
        """
        Inserts the action groups associated with the current page
        into the UIManager
        """
        for grp in self.active_page.get_actions():
            self.uimanager.insert_action_group(grp)

        uidef = self.active_page.ui_definition()
        self.merge_ids = [self.uimanager.add_ui_from_string(uidef)]

        for uidef in self.active_page.additional_ui_definitions():
            mergeid = self.uimanager.add_ui_from_string(uidef)
            self.merge_ids.append(mergeid)

        configaction = self.uimanager.get_action(self.actiongroup, "ConfigView")
        if self.active_page.can_configure():
            configaction.set_enabled(True)
        else:
            configaction.set_enabled(False)

    def import_data(self, *obj: object) -> None:
        """Refresh undo controls only for an actual import into this session."""
        if not self.dbstate.is_open():
            return
        database = self.dbstate.db
        history = import_results_for(self.dbstate)
        generation = history.generation
        previous = history.entries[-1] if history.entries else None
        if self.db_loader.import_file() is False:
            return
        if (
            not self.dbstate.is_open()
            or self.dbstate.db is not database
            or history.generation != generation
            or not history.entries
            or history.entries[-1] is previous
        ):
            return
        result = history.entries[-1]
        self.__post_load()
        if history.entries and history.entries[-1] is result:
            self.cb_import_results()

    def __open_activate(self, obj, value):
        """
        Called when the Open button is clicked, opens the DbManager
        """
        self.open_tree_manager()

    def open_tree_manager(self, restore_copy: SavedCopy | None = None) -> None:
        """Open native tree management with an optional exact-copy recovery handoff."""
        from .dbman import DbManager

        dialog = DbManager(self.uistate, self.dbstate, self, self.window)
        value = dialog.run(restore_copy=restore_copy)
        if value:
            filename, title = value
            if self.db_loader.read_file(filename, read_only=dialog.open_read_only):
                self._post_load_newdb(filename, "x-directory/normal", title)
        else:
            if dialog.after_change != "":
                # We change the title of the main window.
                old_title = self.uistate.window.get_title()
                if old_title:
                    delim = old_title.find(" - ")
                    tit1 = old_title[:delim]
                    tit2 = old_title[delim:]
                    new_title = dialog.after_change
                    if "<=" in tit2:
                        ## delim2 = tit2.find('<=') + 3
                        ## tit3 = tit2[delim2:-1]
                        new_title += tit2.replace("]", "") + " => " + tit1 + "]"
                    else:
                        new_title += tit2 + " <= [" + tit1 + "]"
                    self.uistate.window.set_title(new_title)

    def __post_load(self) -> None:
        """
        This method is for the common UI post_load, both new files
        and added data like imports.
        """
        self.dbstate.db.undo_callback = self.__change_undo_label
        self.dbstate.db.redo_callback = self.__change_redo_label
        self.__change_undo_label(None, update_menu=False)
        self.__change_redo_label(None, update_menu=False)
        self.dbstate.db.undo_history_callback = self.undo_history_update
        self.undo_history_close()

    def _post_load_newdb(self, filename, filetype, title=None):
        """
        The method called after load of a new database.
        Inherit CLI method to add GUI part
        """
        if self.dbstate.db.is_open():
            self._post_load_newdb_nongui(filename, title)
        self._post_load_newdb_gui(filename, filetype, title)

    def _post_load_newdb_gui(self, filename, filetype, title=None):
        """
        Called after a new database is loaded to do GUI stuff
        """
        # GUI related post load db stuff
        # Update window title
        if filename[-1] == os.path.sep:
            filename = filename[:-1]
        name = os.path.basename(filename)
        if title:
            name = title

        isopen = self.dbstate.is_open()
        if not isopen:
            rw = False
            msg = "Gramps"
        else:
            rw = not self.dbstate.db.readonly
            if rw:
                msg = "%s - Gramps" % name
            else:
                msg = "%s (%s) - Gramps" % (name, _("Read Only"))
        self.uistate.window.set_title(msg)

        if (
            rw
            and bool(config.get("behavior.runcheck"))
            and QuestionDialog2(
                _("Gramps had a problem the last time it was run."),
                _("Would you like to run the Check and Repair tool?"),
                _("Yes"),
                _("No"),
                parent=self.uistate.window,
            ).run()
        ):
            pdata = self._pmgr.get_plugin("check")
            mod = self._pmgr.load_plugin(pdata)
            tool.gui_tool(
                dbstate=self.dbstate,
                user=self.user,
                tool_class=getattr(mod, pdata.toolclass),
                options_class=getattr(mod, pdata.optionclass),
                translated_name=pdata.name,
                name=pdata.id,
                category=pdata.category,
                callback=self.dbstate.db.request_rebuild,
            )
        if rw:
            config.set("behavior.runcheck", False)
        self.__change_page(self.notebook.get_current_page())
        self.uimanager.set_actions_visible(self.actiongroup, rw)
        self.uimanager.set_actions_visible(self.readonlygroup, isopen)
        self.uimanager.set_actions_visible(self.undoactions, rw)
        self.uimanager.set_actions_visible(self.redoactions, rw)
        self._update_familysearch_ui()

        self.recent_manager.build()

        # Call common __post_load method for GUI update after a change
        self.__post_load()

    def post_close_db(self):
        """
        Called after a database is closed to do GUI stuff.
        """
        self._fs_empty_tree_import_prompted = False
        self.undo_history_close()
        self.uistate.window.set_title("%s - Gramps" % _("No Family Tree"))
        self.uistate.clear_filter_results()
        self.__disconnect_previous_page()
        self.uimanager.set_actions_visible(self.actiongroup, False)
        self.uimanager.set_actions_visible(self.readonlygroup, False)
        self.uimanager.set_actions_visible(self.undoactions, False)
        self.uimanager.set_actions_visible(self.redoactions, False)
        self.uimanager.set_actions_visible(self.familysearchgroup, False)
        self._update_familysearch_ui()
        config.set("paths.recent-file", "")
        config.save()

    def __change_undo_label(self, label, update_menu=True):
        """
        Change the UNDO label
        """
        _menu = """<placeholder id="undo">
        <item>
          <attribute name="action">win.Undo</attribute>
          <attribute name="label">%s</attribute>
        </item>
        </placeholder>
        """
        if not label:
            label = _("_Undo")
            self.uimanager.set_actions_sensitive(self.undoactions, False)
        else:
            self.uimanager.set_actions_sensitive(self.undoactions, True)
        self.uimanager.add_ui_from_string([_menu % html.escape(label)])
        if update_menu:
            self.uimanager.update_menu()

    def __change_redo_label(self, label, update_menu=True):
        """
        Change the REDO label
        """
        _menu = """<placeholder id="redo">
        <item>
          <attribute name="action">win.Redo</attribute>
          <attribute name="label">%s</attribute>
        </item>
        </placeholder>
        """
        if not label:
            label = _("_Redo")
            self.uimanager.set_actions_sensitive(self.redoactions, False)
        else:
            self.uimanager.set_actions_sensitive(self.redoactions, True)
        self.uimanager.add_ui_from_string([_menu % html.escape(label)])
        if update_menu:
            self.uimanager.update_menu()

    def undo_history_update(self):
        """
        This function is called to update both the state of
        the Undo History menu item (enable/disable) and
        the contents of the Undo History window.
        """
        window = getattr(self, "undo_history_window", None)
        if window is None or not getattr(window, "opened", False):
            return
        try:
            window.update()
        except Exception as error:
            window._set_operation_status(
                _(
                    "History display refresh failed: %s. Refresh the display before another history action."
                )
                % str(error),
                refresh_available=True,
            )
            window._update_action_buttons()

    def undo_history_close(self):
        """
        Closes the undo history
        """
        window = getattr(self, "undo_history_window", None)
        if window is not None and getattr(window, "opened", False):
            window.close()

    def quick_backup(self, *obj):
        """
        Make a quick XML back with or without media.
        """
        try:
            QuickBackup(self.dbstate, self.uistate, self.user)
        except WindowActiveError:
            return

    def autobackup(self):
        """
        Backup the current family tree.
        """
        if self.delay_timer is not None:
            GLib.source_remove(self.delay_timer)
            self.delay_timer = None
        interval = config.get("database.autobackup")
        if interval == 1:
            seconds = 900.0  # 15min *60
        elif interval == 2:
            seconds = 1800.0  # 30min *60
        elif interval == 3:
            seconds = 3600.0  # 60min *60
        elif interval == 4:
            seconds = 43200.0  # (12 hours) 720min *60
        elif interval == 5:
            seconds = 86400.0  # (24 hours) 1440min *60
        now = time.time()
        if interval and now > self.autobackup_time + seconds + 300.0:
            # we have been delayed by more than 5 minutes
            # so we have probably been awakened from sleep/hibernate
            # we should delay a bit more to let the system settle
            self.delay_timer = GLib.timeout_add_seconds(300, self.autobackup)
            self.autobackup_time = now
            return
        self.autobackup_time = now
        # Only backup if more commits since last time. The dummy database
        # used while no tree is open has no commit counter to read.
        if not self.dbstate.db.is_open():
            return
        has_changed = self.dbstate.db.has_changed
        if has_changed > self.prev_has_changed:
            message = _("Please wait for backup to complete.")
            message = '<span size="larger" weight="bold">%s</span>' % message
            pgr_title = _("Autobackup...")
            popup = Popup(pgr_title, message, parent=self.window)
            self.uistate.set_busy_cursor(True)
            self.uistate.progress.show()
            self.uistate.push_message(self.dbstate, _("Autobackup..."))
            try:
                success = self.__backup()
            except Exception:
                # Warning, not exception/error: already reported to the
                # user below, and ERROR would trigger the root logger's
                # GtkHandler bug-report dialog for an already-handled
                # failure.
                LOG.warning("Autobackup failed", exc_info=True)
                success = False
            finally:
                self.uistate.set_busy_cursor(False)
                popup.destroy()
                self.uistate.progress.hide()
            if success:
                # Only advance the watermark once the backup actually
                # succeeded, so a failure is retried at the next check
                # instead of waiting for further unrelated changes.
                self.prev_has_changed = has_changed
                self.uistate.push_message(self.dbstate, _("Autobackup complete"))
            else:
                self.uistate.push_message(self.dbstate, _("Error saving backup data"))

    def __backup(self) -> bool:
        """
        Backup database to a Gramps XML file.

        :returns: True if the backup file was written successfully.
        """
        from gramps.plugins.export.exportxml import XmlWriter

        backup_path = config.get("database.backup-path")
        compress = config.get("database.compress-backup")
        timestamp = "{0:%Y-%m-%d-%H-%M-%S}".format(datetime.datetime.now())
        backup_name = "%s-%s.gramps" % (self.dbstate.db.get_dbname(), timestamp)
        filename = os.path.join(backup_path, backup_name)

        def write_to(path: str) -> bool:
            writer = XmlWriter(
                self.dbstate.db, self.user, strip_photos=0, compress=compress
            )
            return bool(writer.write(path))

        success, _error_message = _write_backup_atomically(filename, write_to)
        return success

    def reports_clicked(self, *obj):
        """
        Displays the Reports dialog
        """
        if config.get("interface.modern-workspace"):
            self.open_catalogue("reports")
            return
        try:
            ReportPluginDialog(self.dbstate, self.uistate, [])
        except WindowActiveError:
            return

    def tools_clicked(self, *obj):
        """
        Displays the Tools dialog
        """
        if config.get("interface.modern-workspace"):
            self.open_catalogue("tools")
            return
        try:
            ToolPluginDialog(self.dbstate, self.uistate, [])
        except WindowActiveError:
            return

    def open_catalogue(self, scope: str = "all") -> None:
        """Keep registered reports, tools and extensions in a searchable task."""
        for task in self.workspace_tasks.tasks:
            if isinstance(task.panel, PluginCatalogue) and task.panel.scope == scope:
                self.workspace_tasks.cb_open(None, task)
                return
        panel = PluginCatalogue(self, scope, run_plugin)
        title = _("Add-ons") if scope == "plugins" else _("Reports & tools")
        self.workspace_tasks.open_panel(title, panel)

    def clipboard(self, *obj):
        """
        Displays the Clipboard
        """
        from .clipboard import ClipboardWindow

        try:
            ClipboardWindow(self.dbstate, self.uistate)
        except WindowActiveError:
            return

    # ---------------Add new xxx --------------------------------
    def add_new_person(self, *obj):
        """
        Add a new person to the database.  (Global keybinding)
        """
        person = Person()
        # the editor requires a surname
        person.primary_name.add_surname(Surname())
        person.primary_name.set_primary_surname(0)

        try:
            EditPerson(self.dbstate, self.uistate, [], person)
        except WindowActiveError:
            pass

    def add_new_family(self, *obj):
        """
        Add a new family to the database.  (Global keybinding)
        """
        family = Family()
        try:
            EditFamily(self.dbstate, self.uistate, [], family)
        except WindowActiveError:
            pass

    def add_new_event(self, *obj):
        """
        Add a new custom/unknown event (Note you type first letter of event)
        """
        try:
            event = Event()
            event.set_type(EventType.UNKNOWN)
            EditEvent(self.dbstate, self.uistate, [], event)
        except WindowActiveError:
            pass

    def add_new_place(self, *obj):
        """Add a new place to the place list"""
        try:
            EditPlace(self.dbstate, self.uistate, [], Place())
        except WindowActiveError:
            pass

    def add_new_source(self, *obj):
        """Add a new source to the source list"""
        try:
            EditSource(self.dbstate, self.uistate, [], Source())
        except WindowActiveError:
            pass

    def add_new_repository(self, *obj):
        """Add a new repository to the repository list"""
        try:
            EditRepository(self.dbstate, self.uistate, [], Repository())
        except WindowActiveError:
            pass

    def add_new_citation(self, *obj):
        """
        Add a new citation
        """
        try:
            EditCitation(self.dbstate, self.uistate, [], Citation())
        except WindowActiveError:
            pass

    def add_new_media(self, *obj):
        """Add a new media object to the media list"""
        try:
            EditMedia(self.dbstate, self.uistate, [], Media())
        except WindowActiveError:
            pass

    def add_new_note(self, *obj):
        """Add a new note to the note list"""
        try:
            EditNote(self.dbstate, self.uistate, [], Note())
        except WindowActiveError:
            pass

    def add_new_dnatest(self, *obj):
        """Add a new DNA test"""
        try:
            EditDNATest(self.dbstate, self.uistate, [], DNATest())
        except WindowActiveError:
            pass

    def add_new_dnamatch(self, *obj):
        """Add a new DNA match"""
        try:
            EditDNAMatch(self.dbstate, self.uistate, [], DNAMatch())
        except WindowActiveError:
            pass

    # ------------------------------------------------------------------------

    def config_view(self, *obj):
        """
        Displays the configuration dialog for the active view
        """
        self.active_page.configure()

    def undo(self, *obj):
        """
        Calls the undo function on the database
        """
        self.cb_history_step(True)

    def redo(self, *obj):
        """
        Calls the redo function on the database
        """
        self.cb_history_step(False)

    def cb_history_step(self, undo: bool) -> None:
        """Dispatch one native step without repeating saved or uncertain outcomes."""
        if not self.dbstate.is_open():
            return
        database = self.dbstate.db
        manager = database.undodb
        if (
            database.readonly
            or getattr(manager, "history_busy", False)
            or getattr(manager, "history_uncertain", False)
            or getattr(database, "_native_history_uncertain_manager", None) is manager
        ):
            self.uistate.push_message(
                self.dbstate,
                _("History changes are unavailable for the current tree session."),
            )
            return
        self.uistate.set_busy_cursor(True)
        message = None
        queue = manager.undoq if undo else manager.redoq
        target = queue[-1] if queue else None
        previous_result = getattr(manager, "history_result", None)
        try:
            result = database.undo(False) if undo else database.redo(False)
            if result is not True and result is not False:
                database._native_history_uncertain_manager = manager
                message = _(
                    "The history operation returned an unknown result. Further history changes are blocked for this tree session."
                )
            outcome = getattr(manager, "history_result", {})
            if (
                result is True
                and outcome is not previous_result
                and outcome.get("transaction") is target
                and outcome.get("notification_errors")
            ):
                message = _(
                    "The change was saved; display notifications failed. No operation will be repeated.\n%s"
                ) % "\n".join(outcome["notification_errors"])
        except Exception as error:
            outcome = getattr(manager, "history_result", {})
            known = (
                outcome.get("committed")
                if outcome is not previous_result
                and outcome.get("transaction") is target
                else None
            )
            if known is True:
                message = _(
                    "The change was saved, but its completion display failed: %s. No operation will be repeated."
                ) % str(error)
            elif known is False:
                message = _("The history change failed and was aborted: %s") % str(
                    error
                )
            else:
                database._native_history_uncertain_manager = manager
                message = _(
                    "The history result is uncertain: %s. Further history changes are blocked for this tree session."
                ) % str(error)
        finally:
            self.uistate.set_busy_cursor(False)
        if self.dbstate.db is database and database.undodb is manager:
            self.undo_history_update()
        if message:
            ErrorDialog(
                _("History operation result"), message, parent=self.uistate.window
            )

    def undo_history(self, *obj):
        """
        Displays the Undo history window
        """
        try:
            self.undo_history_window = UndoHistory(self.dbstate, self.uistate)
        except WindowActiveError:
            return

    def export_data(self, *obj):
        """
        Calls the ExportAssistant to export data
        """
        if self.dbstate.is_open():
            from .plug.export import ExportAssistant

            try:
                ExportAssistant(self.dbstate, self.uistate)
            except WindowActiveError:
                return

    def __rebuild_report_and_tool_menus(self):
        """
        Callback that rebuilds the tools and reports menu
        """
        self.__build_tools_menu(self._pmgr.get_reg_tools())
        self.__build_report_menu(self._pmgr.get_reg_reports())
        self.uistate.set_relationship_class()

    def __build_tools_menu(self, tool_menu_list):
        """
        Builds a new tools menu
        """
        if self.toolactions:
            self.uistate.uimanager.remove_action_group(self.toolactions)
            self.uistate.uimanager.remove_ui(self.tool_menu_ui_id)
        self.toolactions = ActionGroup(name="ToolWindow")
        uidef, actions = self.build_plugin_menu(
            "ToolsMenu", tool_menu_list, tool.tool_categories, make_plugin_callback
        )
        self.toolactions.add_actions(actions)
        self.tool_menu_ui_id = self.uistate.uimanager.add_ui_from_string(uidef)
        self.uimanager.insert_action_group(self.toolactions)

    def __build_report_menu(self, report_menu_list):
        """
        Builds a new reports menu
        """
        if self.reportactions:
            self.uistate.uimanager.remove_action_group(self.reportactions)
            self.uistate.uimanager.remove_ui(self.report_menu_ui_id)
        self.reportactions = ActionGroup(name="ReportWindow")
        udef, actions = self.build_plugin_menu(
            "ReportsMenu", report_menu_list, standalone_categories, make_plugin_callback
        )
        self.reportactions.add_actions(actions)
        self.report_menu_ui_id = self.uistate.uimanager.add_ui_from_string(udef)
        self.uimanager.insert_action_group(self.reportactions)

    def build_plugin_menu(self, text, item_list, categories, func):
        """
        Builds a new XML description for a menu based on the list of plugindata
        """
        menuitem = (
            "<item>\n"
            '<attribute name="action">win.%s</attribute>\n'
            '<attribute name="label">%s...</attribute>\n'
            "</item>\n"
        )

        actions = []
        ofile = StringIO()
        ofile.write('<section id="%s">' % ("P_" + text))

        hash_data = defaultdict(list)
        for pdata in item_list:
            if not pdata.supported:
                category = _UNSUPPORTED
            else:
                category = categories[pdata.category]
            hash_data[category].append(pdata)

        # Sort categories, skipping the unsupported
        catlist = sorted(item for item in hash_data if item != _UNSUPPORTED)

        for key in catlist:
            ofile.write(
                '<submenu>\n<attribute name="label"' ">%s</attribute>\n" % key[1]
            )
            pdatas = hash_data[key]
            pdatas.sort(key=lambda x: x.name)
            for pdata in pdatas:
                new_key = valid_action_name(pdata.id)
                name = html.escape(pdata.name.replace("_", "__"))
                ofile.write(menuitem % (new_key, name))
                actions.append((new_key, func(pdata, self.dbstate, self.uistate)))
            ofile.write("</submenu>\n")

        # If there are any unsupported items we add separator
        # and the unsupported category at the end of the menu
        if _UNSUPPORTED in hash_data:
            ofile.write(
                '<submenu>\n<attribute name="label"'
                ">%s</attribute>\n" % _UNSUPPORTED[1]
            )
            pdatas = hash_data[_UNSUPPORTED]
            pdatas.sort(key=lambda x: x.name)
            for pdata in pdatas:
                new_key = valid_action_name(pdata.id)
                name = html.escape(pdata.name.replace("_", "__"))
                ofile.write(menuitem % (new_key, name))
                actions.append((new_key, func(pdata, self.dbstate, self.uistate)))
            ofile.write("</submenu>\n")

        ofile.write("</section>\n")
        return ([ofile.getvalue()], actions)

    def display_about_box(self, *obj):
        """Display the About box."""
        about = GrampsAboutDialog(self.uistate.window)
        about.run()
        about.destroy()

    def get_available_views(self):
        """
        Query the views and determine what views to show and in which order

        :Returns: a list of lists containing tuples (view_id, viewclass)
        """
        pmgr = GuiPluginManager.get_instance()
        view_list = pmgr.get_reg_views()
        viewstoshow = defaultdict(list)
        for pdata in view_list:
            mod = pmgr.load_plugin(pdata)
            if not mod or not hasattr(mod, pdata.viewclass):
                # import of plugin failed
                try:
                    lasterror = pmgr.get_fail_list()[-1][1][1]
                except:
                    lasterror = "*** No error found, "
                    lasterror += "probably error in gpr.py file ***"
                ErrorDialog(
                    _("Failed Loading View"),
                    _(
                        "The view %(name)s did not load and reported an error."
                        "\n\n%(error_msg)s\n\n"
                        "If you are unable to fix the fault yourself then you "
                        "can submit a bug at %(gramps_bugtracker_url)s "
                        "or contact the view author (%(firstauthoremail)s).\n\n"
                        "If you do not want Gramps to try and load this view "
                        "again, you can hide it by using the Plugin Manager "
                        "on the Help menu."
                    )
                    % {
                        "name": pdata.name,
                        "gramps_bugtracker_url": URL_BUGHOME,
                        "firstauthoremail": (
                            pdata.authors_email[0] if pdata.authors_email else "..."
                        ),
                        "error_msg": lasterror,
                    },
                    parent=self.uistate.window,
                )
                continue
            viewclass = getattr(mod, pdata.viewclass)

            # pdata.category is (string, trans-string):
            if pdata.order == START:
                viewstoshow[pdata.category[0]].insert(0, (pdata, viewclass))
            else:
                viewstoshow[pdata.category[0]].append((pdata, viewclass))

        # First, get those in order defined, if exists:
        resultorder = [
            viewstoshow[cat]
            for cat in config.get("interface.view-categories")
            if cat in viewstoshow
        ]

        # Next, get the rest in some order:
        resultorder.extend(
            viewstoshow[cat]
            for cat in sorted(viewstoshow.keys())
            if viewstoshow[cat] not in resultorder
        )
        return resultorder


def key_bindings(*obj):
    """
    Display key bindings
    """
    display_help(webpage=WIKI_HELP_PAGE_KEY)


def manual_activate(*obj):
    """
    Display the Gramps manual
    """
    display_help(webpage=WIKI_HELP_PAGE_MAN)


def report_bug_activate(*obj):
    """
    Display the bug tracker web site
    """
    display_url(URL_BUGTRACKER)


def home_page_activate(*obj):
    """
    Display the Gramps home page
    """
    display_url(URL_HOMEPAGE)


def mailing_lists_activate(*obj):
    """
    Display the mailing list web page
    """
    display_url(URL_MAILINGLIST)


def extra_plugins_activate(*obj):
    """
    Display the wiki page with extra plugins
    """
    display_url(URL_WIKISTRING + WIKI_EXTRAPLUGINS)


def faq_activate(*obj):
    """
    Display FAQ
    """
    display_help(webpage=WIKI_HELP_PAGE_FAQ)


def plugin_failure_message(
    pdata: Any, failures: list[tuple[str, tuple[Any, ...], Any]]
) -> str:
    """Return the latest diagnostic for this plugin or its source module."""
    source = os.path.normcase(
        os.path.abspath(os.path.join(pdata.fpath or "", pdata.fname or ""))
    )
    for filename, error, failed_plugin in reversed(failures):
        same_plugin = failed_plugin is not None and failed_plugin.id == pdata.id
        same_source = False
        if failed_plugin is not None and filename == pdata.fname:
            failed_source = os.path.normcase(
                os.path.abspath(
                    os.path.join(failed_plugin.fpath or "", failed_plugin.fname or "")
                )
            )
            same_source = failed_source == source
        if not (same_plugin or same_source):
            continue
        diagnostic = error[1] if len(error) > 1 else None
        if diagnostic is not None and str(diagnostic):
            return str(diagnostic)
    return _(
        "No diagnostic details were recorded for this attempt. "
        "Check the Gramps error output for details."
    )


def run_plugin(pdata, dbstate, uistate):
    """
    run a plugin based on it's PluginData:
      1/ load plugin.
      2/ the report is run
    """
    pmgr = GuiPluginManager.get_instance()
    mod = pmgr.load_plugin(pdata)
    if not mod:
        # import of plugin failed
        error_msg = plugin_failure_message(pdata, pmgr.get_fail_list())
        ErrorDialog(
            _("Failed Loading Plugin"),
            _(
                "The plugin %(name)s did not load and reported an error.\n\n"
                "%(error_msg)s\n\n"
                "If you are unable to fix the fault yourself then you can "
                "submit a bug at %(gramps_bugtracker_url)s or contact "
                "the plugin author (%(firstauthoremail)s).\n\n"
                "If you do not want Gramps to try and load this plugin again, "
                "you can hide it by using the Plugin Manager on the "
                "Help menu."
            )
            % {
                "name": pdata.name,
                "gramps_bugtracker_url": URL_BUGHOME,
                "firstauthoremail": (
                    pdata.authors_email[0] if pdata.authors_email else "..."
                ),
                "error_msg": error_msg,
            },
            parent=uistate.window,
        )
        return

    if pdata.ptype == REPORT:
        report(
            dbstate,
            uistate,
            uistate.get_active("Person"),
            getattr(mod, pdata.reportclass),
            getattr(mod, pdata.optionclass),
            pdata.name,
            pdata.id,
            pdata.category,
            pdata.require_active,
        )
    else:
        tool.gui_tool(
            dbstate=dbstate,
            user=User(uistate=uistate),
            tool_class=getattr(mod, pdata.toolclass),
            options_class=getattr(mod, pdata.optionclass),
            translated_name=pdata.name,
            name=pdata.id,
            category=pdata.category,
            callback=dbstate.db.request_rebuild,
        )
    gc.collect(2)


def make_plugin_callback(pdata, dbstate, uistate):
    """
    Makes a callback for a report/tool menu item
    """
    return lambda x, y: run_plugin(pdata, dbstate, uistate)


def views_to_show(views, use_last=True):
    """
    Determine based on preference setting which views should be shown
    """
    current_cat = 0
    current_cat_view = 0
    default_cat_views = [0] * len(views)
    if use_last:
        current_page_id = config.get("preferences.last-view")
        default_page_ids = config.get("preferences.last-views")
        found = False
        for indexcat, cat_views in enumerate(views):
            cat_view = 0
            for pdata, page_def in cat_views:
                if not found:
                    if pdata.id == current_page_id:
                        current_cat = indexcat
                        current_cat_view = cat_view
                        default_cat_views[indexcat] = cat_view
                        found = True
                        break
                if pdata.id in default_page_ids:
                    default_cat_views[indexcat] = cat_view
                cat_view += 1
        if not found:
            current_cat = 0
            current_cat_view = 0
    return current_cat, current_cat_view, default_cat_views


class QuickBackup(ManagedWindow):  # TODO move this class into its own module
    def __init__(self, dbstate, uistate, user):
        """
        Make a quick XML back with or without media.
        """
        self.dbstate = dbstate
        self.user = user

        ManagedWindow.__init__(self, uistate, [], self.__class__)
        window = Gtk.Dialog(
            title="", transient_for=self.uistate.window, destroy_with_parent=True
        )
        self.set_window(window, None, _("native XML (.gramps) Backup"))
        self.setup_configs("interface.quick-backup", 500, 150)
        close_button = window.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        ok_button = window.add_button(_("_OK"), Gtk.ResponseType.APPLY)
        vbox = window.get_content_area()
        hbox = Gtk.Box()
        label = Gtk.Label(label=_("Path:"))
        label.set_justify(Gtk.Justification.LEFT)
        label.set_size_request(90, -1)
        label.set_halign(Gtk.Align.START)
        hbox.pack_start(label, False, True, 0)
        path_entry = Gtk.Entry()
        dirtext = config.get("paths.quick-backup-directory")
        path_entry.set_text(dirtext)
        hbox.pack_start(path_entry, True, True, 0)
        file_entry = Gtk.Entry()
        button = Gtk.Button()
        button.connect(
            "clicked", lambda widget: self.select_backup_path(widget, path_entry)
        )
        image = Gtk.Image()
        image.set_from_icon_name("document-open", Gtk.IconSize.BUTTON)
        image.show()
        button.add(image)
        hbox.pack_end(button, False, True, 0)
        vbox.pack_start(hbox, False, True, 0)
        hbox = Gtk.Box()
        label = Gtk.Label(label=_("File:"))
        label.set_justify(Gtk.Justification.LEFT)
        label.set_size_request(90, -1)
        label.set_halign(Gtk.Align.START)
        hbox.pack_start(label, False, True, 0)
        struct_time = time.localtime()
        file_entry.set_text(
            config.get("paths.quick-backup-filename")
            % {
                "filename": self.dbstate.db.get_dbname(),
                "year": struct_time.tm_year,
                "month": struct_time.tm_mon,
                "day": struct_time.tm_mday,
                "hour": struct_time.tm_hour,
                "minutes": struct_time.tm_min,
                "seconds": struct_time.tm_sec,
                "extension": "gpkg",
            }
        )
        hbox.pack_end(file_entry, True, True, 0)
        vbox.pack_start(hbox, False, True, 0)
        hbox = Gtk.Box()
        fbytes = 0
        mbytes = "0"
        for media in self.dbstate.db.iter_media():
            fullname = media_path_full(self.dbstate.db, media.get_path())
            try:
                fbytes += os.path.getsize(fullname)
                length = len(str(fbytes))
                if fbytes <= 999999:
                    mbytes = "< 1"
                else:
                    mbytes = str(fbytes)[: (length - 6)]
            except OSError:
                pass
        label = Gtk.Label(label=_("Media:"))
        label.set_justify(Gtk.Justification.LEFT)
        label.set_size_request(90, -1)
        label.set_halign(Gtk.Align.START)
        hbox.pack_start(label, False, True, 0)
        include = Gtk.RadioButton.new_with_mnemonic_from_widget(
            None, "%s (%s %s)" % (_("Include"), mbytes, _("MB", "Megabyte"))
        )
        exclude = Gtk.RadioButton.new_with_mnemonic_from_widget(include, _("Exclude"))
        include.connect("toggled", lambda widget: self.media_toggle(widget, file_entry))
        include_mode = config.get("preferences.quick-backup-include-mode")
        if include_mode:
            include.set_active(True)
        else:
            exclude.set_active(True)
        hbox.pack_start(include, False, True, 0)
        hbox.pack_end(exclude, False, True, 0)
        vbox.pack_start(hbox, False, True, 0)
        self.show()
        dbackup = window.run()
        if dbackup == Gtk.ResponseType.APPLY:
            # if file exists, ask if overwrite; else abort
            basefile = file_entry.get_text()
            basefile = basefile.replace("/", r"-")
            filename = os.path.join(path_entry.get_text(), basefile)
            if os.path.exists(filename):
                question = QuestionDialog2(
                    _("Backup file already exists! Overwrite?"),
                    _("The file '%s' exists.") % html.escape(filename),
                    _("Proceed and overwrite"),
                    _("Cancel the backup"),
                    parent=self.window,
                )
                yes_no = question.run()
                if not yes_no:
                    current_dir = path_entry.get_text()
                    if current_dir != dirtext:
                        config.set("paths.quick-backup-directory", current_dir)
                    self.close()
                    return
            left, top = self.window.get_position()
            width, _height = self.window.get_size()
            window.hide()
            if get_position_monitor(self.window, left, top, width) is not None:
                self.window.move(left, top)
            message = _("Please wait for backup to complete.")
            message = '<span size="larger" weight="bold">%s</span>' % message
            pgr_title = _("Making backup...")
            popup = Popup(pgr_title, message, parent=self.window)
            self.uistate.set_busy_cursor(True)
            self.uistate.pulse_progressbar(0)
            self.uistate.progress.show()
            self.uistate.push_message(self.dbstate, _("Making backup..."))
            missing_media = 0
            for media in self.dbstate.db.iter_media():
                mediapath = media_path_full(self.dbstate.db, media.get_path())
                if not (os.path.isfile(mediapath) and os.access(mediapath, os.R_OK)):
                    missing_media += 1
            if include.get_active():
                from gramps.plugins.export.exportpkg import PackageWriter

                def write_to(path: str) -> bool:
                    writer = PackageWriter(self.dbstate.db, path, self.user)
                    return bool(writer.export())

            else:
                from gramps.plugins.export.exportxml import XmlWriter

                def write_to(path: str) -> bool:
                    writer = XmlWriter(
                        self.dbstate.db, self.user, strip_photos=0, compress=1
                    )
                    return bool(writer.write(path))

            try:
                success, error_message = _write_backup_atomically(filename, write_to)
            finally:
                self.uistate.set_busy_cursor(False)
                popup.destroy()
                self.uistate.progress.hide()
            if success:
                if missing_media and include.get_active():
                    status = ngettext(
                        "Backup saved to '%(filename)s' "
                        "(%(count)d media file was missing and was not included)",
                        "Backup saved to '%(filename)s' "
                        "(%(count)d media files were missing and were not "
                        "included)",
                        missing_media,
                    ) % {"filename": filename, "count": missing_media}
                else:
                    status = _("Backup saved to '%s'") % filename
                self.uistate.push_message(self.dbstate, status)
                config.set("paths.quick-backup-directory", path_entry.get_text())
                receipt, receipt_error = saved_copies_for(self.dbstate).remember(
                    filename,
                    (
                        "gramps.plugins.export.exportpkg"
                        if include.get_active()
                        else "gramps.plugins.export.exportxml"
                    ),
                    (
                        _(
                            "This package contains the native records and readable media. "
                            "Missing or unreadable media were not included."
                        )
                        if include.get_active()
                        else _(
                            "This XML copy contains native records and media links. "
                            "Media file contents are external; keep them with this copy."
                        )
                    ),
                    status,
                )
                if receipt_error:
                    ErrorDialog(
                        _("Backup saved; recovery handoff unavailable"),
                        receipt_error,
                        parent=self.uistate.window,
                    )
                elif receipt is not None:
                    show_saved_copies(
                        self.uistate.window,
                        self.dbstate,
                        self.uistate.viewmanager,
                    )
            else:
                self.uistate.push_message(self.dbstate, _("Backup failed"))
                if error_message:
                    ErrorDialog(
                        _("Backup failed"),
                        error_message,
                        parent=self.window,
                    )
        else:
            self.uistate.push_message(self.dbstate, _("Backup aborted"))
        if dbackup != Gtk.ResponseType.DELETE_EVENT:
            self.close()

    def select_backup_path(self, widget, path_entry):
        """
        Choose a backup folder. Make sure there is one highlighted in
        right pane, otherwise FileChooserDialog will hang.
        """
        fdialog = Gtk.FileChooserDialog(
            title=_("Select backup directory"),
            transient_for=self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        fdialog.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Apply"), Gtk.ResponseType.OK
        )
        mpath = path_entry.get_text()
        if not mpath:
            mpath = USER_DATA
        fdialog.set_current_folder(os.path.dirname(mpath))
        fdialog.set_filename(os.path.join(mpath, "."))
        status = fdialog.run()
        if status == Gtk.ResponseType.OK:
            filename = fdialog.get_filename()
            if filename:
                path_entry.set_text(filename)
        fdialog.destroy()
        return True

    def media_toggle(self, widget, file_entry):
        """
        Toggles media include values in the quick backup dialog.
        """
        include = widget.get_active()
        config.set("preferences.quick-backup-include-mode", include)
        extension = "gpkg" if include else "gramps"
        filename = file_entry.get_text()
        if "." in filename:
            base, ext = filename.rsplit(".", 1)
            file_entry.set_text("%s.%s" % (base, extension))
        else:
            file_entry.set_text("%s.%s" % (filename, extension))
