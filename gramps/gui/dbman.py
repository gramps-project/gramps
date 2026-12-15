#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2009       Brian G. Matherly
# Copyright (C) 2009       Gary Burton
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
Provide the management of databases. This includes opening, renaming,
creating, and deleting of databases.
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import os
import shutil
import time
import subprocess
from tempfile import TemporaryDirectory
import html
from urllib.parse import urlparse
import logging
import re
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from threading import Event
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import GLib
from gi.repository import Gtk
from gi.repository import Pango

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from .display import display_help
from gramps.gen.const import URL_WIKISTRING, URL_MANUAL_PAGE
from .user import User
from gramps.gen.user import UserBase
from .importresult import (
    ImportResult,
    ImportResults,
    ImportResultUser,
    show_import_results,
)
from .backupresult import SavedCopy, saved_copies_for
from .dialog import ErrorDialog, InfoDialog, QuestionDialog, QuestionDialog2, ICON
from .dbloader import (
    format_maker,
    icase,
    GrampsLoginDialog,
    import_file_identity,
    review_importer_file,
    ImportFileIdentity,
)
from .pluginmanager import GuiPluginManager
from gramps.cli.clidbman import CLIDbManager, NAME_FILE, time_val, UNAVAILABLE
from .managedwindow import ManagedWindow
from .ddtargets import DdTargets
from gramps.gen.recentfiles import (
    RecentFiles,
    check_if_recent,
    rename_filename,
    remove_filename,
)
from .glade import Glade, require_toplevel
from gramps.gen.db.exceptions import DbException
from gramps.gen.dbstate import DbState
from gramps.gen.db.utils import (
    TreeCheck,
    TreeRemoval,
    check_sqlite_tree,
    get_dbid_from_path,
    make_database,
    open_database,
)
from gramps.gen.config import config
from .listmodel import ListModel
from gramps.gen.constfunc import win
from gramps.gen.plug import BasePluginManager
from gramps.gen.plug._import import ImportPlugin
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.gui.recordworkspace import text_label
from gramps.gui.workspace import (
    cb_workspace_pair,
    workspace_grid,
    workspace_icon,
    workspace_status,
)

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(".DbManager")

# -------------------------------------------------------------------------
#
# constants
#
# -------------------------------------------------------------------------
_RCS_EXECUTABLE = shutil.which("rcs")
_RCS_UTILITIES = ("rlog", "ci", "co")
_RCS_DISPATCH = bool(
    win()
    and _RCS_EXECUTABLE
    and all(
        os.path.isfile(os.path.join(os.path.dirname(_RCS_EXECUTABLE), utility))
        for utility in _RCS_UTILITIES
    )
)
_RCS_FOUND = _RCS_DISPATCH or bool(
    _RCS_EXECUTABLE and all(shutil.which(name) for name in _RCS_UTILITIES)
)
_ARCHIVE_REVISION = re.compile(r"[0-9]+\.[0-9]+(?:\.[0-9]+\.[0-9]+)*")

_RETURN = Gdk.keyval_from_name("Return")
_KP_ENTER = Gdk.keyval_from_name("KP_Enter")

WIKI_HELP_PAGE = _("%s_-_Manage_Family_Trees") % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Family_Trees_manager_window")

ARCHIVE = "rev.gramps"
ARCHIVE_V = "rev.gramps,v"

NAME_COL = 0
PATH_COL = 1
FILE_COL = 2
DATE_COL = 3
DSORT_COL = 4
OPEN_COL = 5
ICON_COL = 6
BACKEND_COL = 7

RCS_BUTTON = {True: _("_Extract"), False: _("_Archive")}
OPEN_READ_ONLY = 1001


def tree_check_message(result: TreeCheck) -> str:
    """Describe storage evidence without suggesting that a backup was verified."""
    return {
        TreeCheck.OK: _(
            "No storage errors found in this check. Relationships, media and "
            "backups were not checked."
        ),
        TreeCheck.BUSY: _(
            "The tree is busy. Wait for other saves to finish and try again."
        ),
        TreeCheck.CHANGED: _("The tree changed during the check. Check it again."),
        TreeCheck.MISSING: _(
            "A database file is missing. Check the location or restore a backup "
            "as a separate tree."
        ),
        TreeCheck.UNSUPPORTED: _("This check is available only for SQLite trees."),
        TreeCheck.UNRECOGNISED: _(
            "This file was not recognised as a Gramps SQLite tree. Check the "
            "location before opening it."
        ),
        TreeCheck.DAMAGED: _(
            "SQLite reported a storage error. Keep the original files, avoid "
            "editing and restore a known backup as a separate tree."
        ),
        TreeCheck.CANCELLED: _("Check cancelled. No result is available."),
        TreeCheck.UNAVAILABLE: _(
            "Could not complete the check. Check folder access and try again."
        ),
    }[result]


def _tree_removal_key(path: str) -> str:
    """Normalize a tree folder path for the manager's in-memory recovery map."""
    return os.path.normcase(os.path.abspath(path))


def _show_tree_deletion_result(
    tree_name: str,
    tree_path: str,
    operation_path: str,
    error: Exception,
    parent: Gtk.Window,
    tree_removed: bool = False,
) -> None:
    """Show copyable details for an incomplete deletion or recent-list failure."""
    if tree_removed:
        title = _("Family Tree removed, but its recent-list entry remains")
        guidance = _(
            "The tree folder was removed. Refresh the Family Tree list; do not retry deletion."
        )
        warning = ""
    else:
        title = _("Family Tree removal is incomplete")
        guidance = _(
            "Review the remaining files, then choose Remove again to retry. The normal removal confirmation will appear."
        )
        warning = _(
            "Some files may already have been removed. Remaining files have been left in place."
        )
    details = [
        _("Family Tree: %s") % tree_name,
        _("Tree location: %s") % tree_path,
        _("Operation path: %s") % operation_path,
        _("Error: %s: %s")
        % (type(error).__name__, str(error).strip() or type(error).__name__),
    ]
    if warning:
        details.append(warning)
    details.append(guidance)
    message = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
        text=title,
    )
    details_label = Gtk.Label(label="\n".join(details))
    details_label.set_selectable(True)
    details_label.set_line_wrap(True)
    details_label.set_halign(Gtk.Align.START)
    message.get_message_area().pack_start(details_label, False, False, 0)
    details_label.show()
    message.run()
    message.destroy()


def _show_rename_recent_list_warning(
    tree_name: str,
    error: str,
    parent: Gtk.Window,
    retry_save: Callable[[], tuple[bool, str]],
) -> None:
    """Keep a successful rename distinct from a failed recent-list update."""
    message = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text=_("Tree renamed to “%s”.") % tree_name,
    )
    message.format_secondary_text(
        _(
            "The recent-tree list could not be saved. It may not show the updated "
            "name when Gramps next starts. Your genealogy records were not affected."
        )
    )
    message.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
    retry_response = Gtk.ResponseType.ACCEPT
    message.add_button(_("_Retry saving recent list"), retry_response)
    message.set_default_response(Gtk.ResponseType.CLOSE)
    details = Gtk.Label(label=_("Recent-list save error: %s") % error)
    details.set_selectable(True)
    details.set_line_wrap(True)
    details.set_halign(Gtk.Align.START)
    message.get_message_area().pack_start(details, False, False, 0)
    details.show()
    try:
        while True:
            response = message.run()
            if response != retry_response:
                return
            saved, retry_error = retry_save()
            if saved:
                return
            details.set_text(_("Recent-list save error: %s") % (retry_error or error))
    finally:
        message.destroy()


def _show_repair_result(
    tree_name: str,
    tree_path: str,
    outcome: str,
    error: Exception | None,
    parent: Gtk.Window,
    moved: list[str] | None = None,
    quarantine_dir: str | None = None,
) -> None:
    """Show copyable details for every Repair outcome without silent file loss."""
    moved = moved or []
    if outcome == "repaired":
        message_type = Gtk.MessageType.INFO
        title = _("Family Tree repaired")
        details = [
            _("Family Tree: %s") % tree_name,
            _("Tree location: %s") % tree_path,
            _("The tree was rebuilt from its backup files."),
        ]
    elif outcome == "unsupported":
        message_type = Gtk.MessageType.WARNING
        title = _("This Family Tree could not be repaired automatically")
        details = [
            _("Family Tree: %s") % tree_name,
            _("Tree location: %s") % tree_path,
            _(
                "The current database type cannot rebuild a Family Tree "
                "from its backup files. No file in the tree was changed "
                "or removed."
            ),
            _(
                'Use "Restore backup into a new tree" instead, or see '
                "the recovery wiki page for other options:\n"
                "%(gramps_wiki_recover_url)s"
            )
            % {
                "gramps_wiki_recover_url": URL_WIKISTRING
                + "Recover_corrupted_family_tree"
            },
        ]
    else:
        message_type = Gtk.MessageType.ERROR
        title = _("Family Tree repair is incomplete")
        details = [
            _("Family Tree: %s") % tree_name,
            _("Tree location: %s") % tree_path,
        ]
        if error is not None:
            details.append(
                _("Error: %(kind)s: %(message)s")
                % {
                    "kind": type(error).__name__,
                    "message": str(error).strip() or type(error).__name__,
                }
            )
        if moved:
            details.append(
                _("Files moved out of the tree folder: %s") % ", ".join(moved)
            )
        if quarantine_dir:
            details.append(_("Moved files location: %s") % quarantine_dir)
        details.append(
            _(
                "Review the moved files, then try Repair again, or restore "
                "from a separate backup. Nothing was deleted; moved files "
                "remain in the location above."
            )
        )
    message = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=message_type,
        buttons=Gtk.ButtonsType.CLOSE,
        text=title,
    )
    details_label = Gtk.Label(label="\n".join(details))
    details_label.set_selectable(True)
    details_label.set_line_wrap(True)
    details_label.set_halign(Gtk.Align.START)
    message.get_message_area().pack_start(details_label, False, False, 0)
    details_label.show()
    message.run()
    message.destroy()


# -------------------------------------------------------------------------
# TreeImportUser
# -------------------------------------------------------------------------
class TreeImportUser(ImportResultUser):
    """Retain native importer error notifications for the separate-tree result."""

    def __init__(
        self,
        errors: list[str],
        result: ImportResult | None = None,
        **kwargs: Any,
    ) -> None:
        """Share the import result's error collection with native notifications."""
        super().__init__(result or ImportResult(None, "", "", ""), **kwargs)
        self.errors = errors

    def info(
        self,
        msg1: str,
        infotext: Any,
        parent: Gtk.Window | None = None,
        monospaced: bool = False,
    ) -> None:
        """Keep complete importer information in the single retained result desk."""
        if isinstance(infotext, str):
            detail = infotext
        else:
            lines: list[str] = []
            for item in infotext:
                if isinstance(item, (list, tuple)):
                    lines.extend("\t".join(str(value) for value in row) for row in item)
                else:
                    lines.append(str(item))
            detail = "\n".join(lines)
        self.import_result.add_notice("information", msg1, detail)

    def notify_db_error(self, error: str) -> None:
        """Record database failure before opening the native error dialog."""
        self.errors.append(error)
        super().notify_db_error(error)

    def notify_db_repair(self, error: str) -> None:
        """Record recovery advice before opening the native repair guidance."""
        self.errors.append(error)
        super().notify_db_repair(error)


class Information(ManagedWindow):
    def __init__(self, uistate, data, track):
        super().__init__(uistate, track, self, modal=True)
        self.window = Gtk.Dialog()
        self.set_window(self.window, None, _("Database Information"))
        self.setup_configs("interface.information", 600, 400)
        self.ok = self.window.add_button(_("_OK"), Gtk.ResponseType.OK)
        self.ok.connect("clicked", self.on_ok_clicked)
        s = Gtk.ScrolledWindow()
        titles = [(_("Setting"), 0, 150), (_("Value"), 1, 400)]
        treeview = Gtk.TreeView()
        model = ListModel(treeview, titles)
        for key, value in sorted(data.items()):
            model.add(
                (
                    key,
                    str(value),
                ),
                key,
            )
        s.add(treeview)
        self.window.vbox.pack_start(s, True, True, 0)
        self.show()

    def on_ok_clicked(self, obj):
        self.window.close()

    def build_menu_names(self, obj):
        return (_("Database Information"), None)


class DbManager(CLIDbManager, ManagedWindow):
    """
    Database Manager. Opens a database manager window that allows users to
    create, rename, delete and open databases.
    """

    connect_btn: Gtk.Button
    new_btn: Gtk.Button
    rename_btn: Gtk.Button
    convert_btn: Gtk.Button
    remove_btn: Gtk.Button
    repair_btn: Gtk.Button
    info_btn: Gtk.Button
    close_btn: Gtk.Button
    rcs_btn: Gtk.Button
    tree_pages: Gtk.Stack | None = None
    _tree_worker: ThreadPoolExecutor | None = None

    ICON_MAP = {
        CLIDbManager.ICON_NONE: None,
        CLIDbManager.ICON_RECOVERY: "dialog-error",
        CLIDbManager.ICON_LOCK: "gramps-lock",
        CLIDbManager.ICON_OPEN: "document-open",
    }

    BUSY_CURSOR = Gdk.Cursor.new_for_display(
        Gdk.Display.get_default(), Gdk.CursorType.WATCH
    )

    def __init__(self, uistate, dbstate, viewmanager, parent=None):
        """
        Create the top level window from the glade description, and extracts
        the GTK widgets that are needed.
        """
        window_id = self
        ManagedWindow.__init__(self, uistate, [], window_id, modal=True)
        CLIDbManager.__init__(self, dbstate)
        self.glade = Glade(toplevel="dbmanager")
        self.top = require_toplevel(self.glade)
        self.set_window(self.top, None, None)
        self.setup_configs("interface.dbmanager", 780, 350)
        self.viewmanager = viewmanager

        for attr in [
            "connect_btn",
            "cancel_btn",
            "new_btn",
            "remove_btn",
            "info_btn",
            "rename_btn",
            "convert_btn",
            "repair_btn",
            "rcs_btn",
            "msg",
            "close_btn",
        ]:
            setattr(self, attr, self.glade.get_object(attr))

        self.model = None
        self.column = None
        self.data_to_delete = None
        self.incomplete_tree_removals: dict[str, tuple[str, str, str]] = {}
        self.removal_identities: dict[str, TreeRemoval] = {}

        self.dblist = PersistentTreeView(uistate, "dbman")
        self.dblist.set_vexpand(True)
        scrolledwindow = self.glade.get_object("scrolledwindow")
        scrolledwindow.add(self.dblist)
        self.selection = self.dblist.get_selection()

        # For already loaded database:
        self._current_node = None
        self.__connect_signals()
        self.__build_interface()
        self._populate_model()
        self.before_change = ""
        self.after_change = ""
        self.open_read_only = False
        self._select_default()
        self.user = User(
            error=ErrorDialog,
            parent=parent,
            callback=self.uistate.pulse_progressbar,
            uistate=self.uistate,
        )
        if config.get("interface.modern-workspace"):
            self.build_workspace()

    def build_workspace(self) -> None:
        """Arrange existing tree controls beside readable location and status details."""
        self.top.set_default_size(1100, 650)
        self.top.resize(1100, 650)
        content = self.top.get_content_area()
        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        header.set_border_width(12)
        titlebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        titlebar.connect("size-allocate", cb_workspace_pair, 650)
        titlebar.get_style_context().add_class("gramps-library-title")
        title = Gtk.Box(spacing=14)
        title.pack_start(workspace_icon("view-family-symbolic", 36), False, False, 0)
        title.pack_start(
            text_label(_("Family trees"), "gramps-person-name"), True, True, 0
        )
        titlebar.pack_start(title, True, True, 0)
        header.pack_start(titlebar, False, False, 0)
        content.pack_start(header, False, False, 0)
        content.reorder_child(header, 0)
        body = self.glade.get_object("hbox138")
        content.set_child_packing(body, True, True, 0, Gtk.PackType.START)
        button_box = self.glade.get_object("vbuttonbox2")
        body.remove(button_box)
        self.new_btn.set_label(_("New tree"))
        self.new_btn.get_style_context().add_class("suggested-action")
        self.info_btn.set_label(_("Tree information"))
        self.close_btn.set_label(_("Close tree"))
        self.connect_btn.set_label(_("Open selected tree"))
        self.connect_btn.get_style_context().add_class("suggested-action")
        for button in button_box.get_children():
            button_box.remove(button)
        self.tree_search = search = Gtk.SearchEntry()
        search.set_width_chars(26)
        search.set_valign(Gtk.Align.CENTER)
        search.set_no_show_all(True)
        search.set_placeholder_text(_("Find a family tree by name"))
        search.get_accessible().set_name(_("Find a family tree"))
        self.dblist.set_search_column(NAME_COL)
        self.dblist.set_search_entry(search)
        titlebar.pack_end(search, False, False, 0)
        transfer = workspace_grid(_("Family tree actions"), 4)
        transfer.add(self.new_btn)
        for title, restore in ((_("Import tree"), False), (_("Restore backup"), True)):
            button = Gtk.Button(label=title)
            button.set_tooltip_text(
                _("Create a separate tree from a file; keep the currently open tree.")
            )
            button.connect("clicked", self.cb_import_tree, restore)
            transfer.add(button)
        header.pack_start(transfer, False, False, 0)
        self.tree_import_results = ImportResults()
        results_button = Gtk.Button(label=_("Import results"))
        results_button.connect("clicked", self.cb_tree_import_results)
        transfer.add(results_button)
        self.import_status = text_label("")
        workspace_status(self.import_status)
        header.pack_start(self.import_status, False, False, 0)
        list_box = self.glade.get_object("vbox133")
        body.remove(list_box)
        split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        split.set_position(600)
        split.connect("size-allocate", self.cb_tree_layout)
        split.pack1(list_box, resize=True, shrink=True)
        self.tree_summary = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.tree_summary.set_border_width(16)
        self.tree_summary.get_style_context().add_class("gramps-person-card")
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        actions = workspace_grid(_("Selected tree"), 2)
        for button in (self.info_btn, self.rename_btn, self.close_btn, self.rcs_btn):
            if button is not self.rcs_btn or _RCS_FOUND:
                actions.add(button)
        maintenance = Gtk.Expander(label=_("Maintenance and removal"))
        operations = workspace_grid(_("Maintenance and removal"), 3)
        for button in (self.convert_btn, self.repair_btn, self.remove_btn):
            operations.add(button)
        maintenance.add(operations)
        self.selection_tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.selection_tools.set_border_width(16)
        self.selection_tools.pack_start(actions, False, False, 0)
        self.selection_tools.pack_start(maintenance, False, False, 0)
        self.selection_tools.set_no_show_all(True)
        actions.show_all()
        maintenance.show_all()
        details.pack_start(self.selection_tools, False, False, 0)
        details.pack_start(self.tree_summary, False, False, 0)
        detail_scroll.add(details)
        split.pack2(detail_scroll, resize=True, shrink=True)
        self.tree_pages = Gtk.Stack()
        self.tree_pages.set_transition_type(Gtk.StackTransitionType.NONE)
        self.tree_pages.add_named(split, "library")
        welcome = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        welcome.get_style_context().add_class("gramps-library-empty")
        welcome.set_valign(Gtk.Align.CENTER)
        welcome.set_halign(Gtk.Align.CENTER)
        welcome.pack_start(workspace_icon("view-family-symbolic", 68), False, False, 0)
        for message, style in (
            (_("Start your first family tree"), "gramps-card-title"),
            (
                _(
                    "Choose New tree to start with a person, Import tree to use a genealogy file, or Restore backup to recover a saved copy."
                ),
                "",
            ),
            (
                _("Imports and restores create a separate tree."),
                "gramps-person-section",
            ),
        ):
            label = text_label(message, style)
            label.set_max_width_chars(52)
            label.set_halign(Gtk.Align.CENTER)
            label.set_justify(Gtk.Justification.CENTER)
            welcome.pack_start(label, False, False, 0)
        welcome_scroll = Gtk.ScrolledWindow()
        welcome_scroll.add(welcome)
        self.tree_pages.add_named(welcome_scroll, "welcome")
        body.pack_start(self.tree_pages, True, True, 0)
        self.selection.connect("changed", self.cb_tree_summary)
        self.dblist.connect("notify::model", self.cb_tree_model)
        self.tree_summary_model: Gtk.TreeModel | None = None
        self.tree_summary_signals: list[int] = []
        self.tree_summary_signal = 0
        self.tree_workspace_closed = False
        self.tree_saved_copies = saved_copies_for(self.dbstate)
        self.tree_copy_signal = self.tree_saved_copies.connect(
            "changed", self.cb_tree_summary
        )
        self.top.connect("destroy", self.cb_tree_workspace_destroy)
        self.dblist.connect("destroy", self.cb_tree_workspace_destroy)
        header.show_all()
        body.show_all()
        self.cb_tree_model(self.dblist)
        if not _RCS_FOUND:
            self.rcs_btn.set_no_show_all(True)
            self.rcs_btn.hide()
        self._select_default()

    def cb_tree_layout(self, split: Gtk.Paned, allocation: Gdk.Rectangle) -> None:
        """Stack the catalogue and details at narrow widths or larger text sizes."""
        unit = split.create_pango_layout("0").get_pixel_size()[0]
        narrow = allocation.width < max(760, unit * 88)
        orientation = Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL
        if split.get_orientation() != orientation:
            split.set_orientation(orientation)
            split.set_position(
                allocation.height * 2 // 5 if narrow else allocation.width * 6 // 11
            )

    def cb_import_tree(self, button: Gtk.Button, restore: bool = False) -> None:
        """Choose a local backup/import file and retain every registered format."""
        chooser = Gtk.FileChooserDialog(
            title=(
                _("Restore backup into a new tree")
                if restore
                else _("Import into a new tree")
            ),
            transient_for=self.top,
            modal=True,
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_buttons(
            _("_Cancel"),
            Gtk.ResponseType.CANCEL,
            _("Restore") if restore else _("Import"),
            Gtk.ResponseType.OK,
        )
        chooser.set_local_only(True)
        known = Gtk.FileFilter()
        known.set_name(
            _("Gramps backups") if restore else _("Supported family tree files")
        )
        plugins = GuiPluginManager.get_instance().get_import_plugins()
        for plugin in plugins:
            extension = plugin.get_extension()
            if not restore or extension in ("gramps", "gpkg"):
                known.add_pattern("*." + icase(extension))
        chooser.add_filter(known)
        for plugin in plugins:
            file_filter = Gtk.FileFilter()
            file_filter.set_name(
                "%s (.%s)" % (plugin.get_name(), plugin.get_extension())
            )
            file_filter.add_pattern("*." + icase(plugin.get_extension()))
            chooser.add_filter(file_filter)
        all_files = Gtk.FileFilter()
        all_files.set_name(_("All files"))
        all_files.add_pattern("*")
        chooser.add_filter(all_files)
        extra, formats = format_maker()
        chooser.set_extra_widget(extra)
        folder = config.get(
            "database.backup-path" if restore else "paths.recent-import-dir"
        )
        if folder and os.path.isdir(folder):
            chooser.set_current_folder(folder)
        try:
            if chooser.run() != Gtk.ResponseType.OK:
                return
            filename = chooser.get_filename()
            extension = formats.get_value()
            get_plugin = getattr(formats, "get_plugin", None)
            selected_plugin = get_plugin() if callable(get_plugin) else None
        finally:
            chooser.destroy()
        if not filename or not os.path.isfile(filename):
            ErrorDialog(
                _("Cannot import file"),
                _("Choose an existing local file."),
                parent=self.top,
            )
            return
        if extension == "auto":
            extension = os.path.splitext(filename)[1][1:].lower()
        plugin = selected_plugin or next(
            (item for item in plugins if item.get_extension() == extension), None
        )
        if plugin is None:
            ErrorDialog(
                _("Unknown file type"),
                _("Select a supported file type or install its importer add-on."),
                parent=self.top,
            )
            return
        self.import_selected_file(filename, plugin)

    def import_selected_file(self, filename: str, plugin: ImportPlugin) -> str | None:
        """Review an exact registered importer before creating a separate tree."""
        importer = plugin.get_import_function()
        identity = review_importer_file(
            filename,
            plugin,
            _("A new family tree (current tree stays open)"),
            self.top,
        )
        if identity is None:
            return None
        return self.import_tree_file(
            filename, importer, reviewed_file=identity, importer_name=plugin.get_name()
        )

    def restore_saved_copy(self, receipt: SavedCopy) -> str | None:
        """Review the writer-declared file using its exact registered native importer."""
        reason = receipt.unavailable_reason()
        if reason:
            ErrorDialog(_("Saved copy unavailable"), reason, parent=self.top)
            return None
        manager = GuiPluginManager.get_instance()
        plugin_data = manager.get_plugin(receipt.importer_id)
        if (
            plugin_data is None
            or plugin_data not in manager.get_reg_importers()
            or plugin_data.id in config.get("plugin.hiddenplugins")
            or plugin_data.fname != receipt.importer_module + ".py"
        ):
            ErrorDialog(
                _("Native recovery importer unavailable"),
                _("Enable the registered importer '%s' before restoring this copy.")
                % receipt.importer_id,
                parent=self.top,
            )
            return None
        try:
            module = manager.load_plugin(plugin_data)
            importer = getattr(module, plugin_data.import_function, None)
            if not callable(importer):
                raise ValueError(_("The native recovery importer could not be loaded."))
            plugin = ImportPlugin(
                plugin_data.name,
                plugin_data.description,
                importer,
                plugin_data.extension,
                (
                    getattr(module, plugin_data.import_analyser, None)
                    if plugin_data.import_analyser
                    else None
                ),
                plugin_data.import_analysis_unavailable_reason,
            )
            identity = review_importer_file(
                receipt.identity.path,
                plugin,
                _("A new recovery tree (current tree stays open)"),
                self.top,
            )
            if identity is None:
                return None
            if identity != receipt.identity:
                ErrorDialog(
                    _("Saved copy changed"),
                    _(
                        "The generated copy changed before review. Use Restore backup to select and review the current file."
                    ),
                    parent=self.top,
                )
                return None
            return self.import_tree_file(
                identity.path,
                importer,
                reviewed_file=identity,
                importer_name=plugin.get_name(),
            )
        except Exception as error:
            LOG.exception("Could not prepare native copy restoration")
            ErrorDialog(_("Could not prepare recovery"), str(error), parent=self.top)
            return None

    def cb_tree_import_results(self, *args: Any) -> None:
        """Inspect separate-tree reports without opening any database."""
        show_import_results(
            self.top,
            self.tree_import_results,
            select_destination=self.select_import_destination,
        )

    def select_import_destination(self, result: ImportResult) -> str:
        """Select the exact retained tree; opening it remains a native explicit action."""
        if self.tree_workspace_closed or self.tree_import_active:
            return _("The Family Tree manager is unavailable.")
        for row in self.model:
            if row[PATH_COL] == result.destination_path:
                self.selection.select_iter(row.iter)
                self.dblist.scroll_to_cell(row.path, None, False, 0.0, 0.0)
                return _(
                    "Destination selected. Choose Open selected tree to inspect it."
                )
        return _("The recorded destination is no longer in the Family Tree list.")

    def import_tree_file(
        self,
        filename: str,
        importer: Callable[..., Any],
        reviewed_file: ImportFileIdentity | None = None,
        importer_name: str = "",
    ) -> str | None:
        """Import into a separate database and leave opening it an explicit action."""
        if getattr(self, "tree_import_active", False):
            return None
        if (
            reviewed_file is not None
            and import_file_identity(filename) != reviewed_file
        ):
            ErrorDialog(
                _("Import file changed"),
                _(
                    "The selected file changed after review. Review it again before importing."
                ),
                parent=self.top,
            )
            return None
        self.tree_import_active = True
        path: str | None = None
        database = None
        load_started = False
        user = None
        sensitive = self.top.get_sensitive()
        deletable = self.top.get_deletable()
        errors: list[str] = []
        result: ImportResult | None = None

        def cb_import_error(title: str, message: str = "", **kwargs: Any) -> None:
            """Retain a reported failure even when an importer catches its exception."""
            errors.append(title)
            ErrorDialog(title, message, parent=self.top)

        try:
            backend = config.get("database.backend")
            database = make_database(backend)
            login = None
            if database.requires_login():
                login = GrampsLoginDialog(self.uistate).run()
                if login is None:
                    return None
            if (
                reviewed_file is not None
                and import_file_identity(filename) != reviewed_file
            ):
                ErrorDialog(
                    _("Import file changed"),
                    _(
                        "The selected file changed after review. Review it again before importing."
                    ),
                    parent=self.top,
                )
                return None
            path, name = self._create_new_db(
                os.path.splitext(os.path.basename(filename))[0],
                dbid=backend,
                edit_entry=False,
            )
            self.top.set_sensitive(False)
            self.top.set_deletable(False)
            result = ImportResult(
                database,
                filename,
                importer_name or _("Native importer"),
                name,
                path,
            )
            result.implementation = "%s.%s" % (
                getattr(importer, "__module__", ""),
                getattr(importer, "__qualname__", type(importer).__name__),
            )
            state = DbState()
            state.db = database
            user = TreeImportUser(
                errors,
                result=result,
                error=cb_import_error,
                parent=self.top,
                uistate=self.uistate,
                dbstate=state,
            )
            load_started = True
            if login is None:
                database.load(path, user.callback)
            else:
                database.load(path, user.callback, username=login[0], password=login[1])
            state.change_database_noclose(database)
            result.capture_counts(before=True)
            reason = ""
            if state.db is not database or not state.is_open() or database.readonly:
                reason = _("The new tree is no longer open for editing.")
            elif (
                reviewed_file is not None
                and import_file_identity(filename) != reviewed_file
            ):
                reason = _("The selected file changed after review.")
            if reason:
                title = _("Import not started")
                message = _(
                    "%(reason)s The new tree has been retained for inspection. "
                    "Review the file again before importing."
                ) % {"reason": reason}
                result.add_notice("error", title, message)
                self.import_status.set_text(message)
                ErrorDialog(title, message, parent=self.top)
                return path
            information = importer(database, filename, user)
            result.returned(information)
            if information is False:
                errors.append(_("The importer did not complete."))
            config.set("paths.recent-import-dir", os.path.dirname(filename))
            if errors or any(
                kind != "information" for kind, _title, _detail in result.notices
            ):
                self.import_status.set_text(
                    _(
                        "The import reported a problem. The separate tree has been retained for inspection."
                    )
                )
            elif result.report_error:
                self.import_status.set_text(result.outcome_text())
                ErrorDialog(
                    _("Import report unavailable"),
                    result.report_error,
                    parent=self.top,
                )
            elif result.report:
                self.import_status.set_text(
                    _(
                        "The importer returned into %s. Review Import results, then choose Open selected tree."
                    )
                    % name
                )
            else:
                self.import_status.set_text(
                    _(
                        "The importer returned without a completion report. Inspect the new tree before using it."
                    )
                )
        except Exception as error:
            if result is not None:
                result.failed(error)
            LOG.exception("Import into a separate tree failed")
            self.import_status.set_text(
                _("Import failed. Any new tree has been retained for inspection.")
            )
            ErrorDialog(_("Could not import family tree"), str(error), parent=self.top)
        finally:
            if result is not None:
                result.capture_counts(before=False)
            try:
                if user is not None:
                    user.end_progress()
            finally:
                try:
                    if database is not None and load_started:
                        try:
                            if database.is_open():
                                database.close()
                            else:
                                # A load may acquire resources before is_open()
                                # becomes true. Avoid persisting incomplete metadata.
                                database.close(update=False)
                        except Exception as error:
                            if result is not None:
                                result.add_notice(
                                    "database",
                                    _("Could not close imported tree"),
                                    str(error),
                                )
                            LOG.exception("Could not close separate import database")
                            self.import_status.set_text(
                                _(
                                    "The imported tree could not be closed cleanly. Check its recovery status before opening it."
                                )
                            )
                            ErrorDialog(
                                _("Could not close imported tree"),
                                str(error),
                                parent=self.top,
                            )
                finally:
                    self.tree_import_active = False
                    self.top.set_sensitive(sensitive)
                    self.top.set_deletable(deletable)
                    if path and self.model is not None:
                        self._populate_cli()
                        self._populate_model()
                        for row in self.model:
                            if row[PATH_COL] == path:
                                self.selection.select_iter(row.iter)
                                break
                    if result is not None:
                        result.ended = datetime.now()
                        self.tree_import_results.add(result)
                        self.cb_tree_import_results()
        return path

    def cb_tree_model(self, tree: Gtk.TreeView, specification: Any = None) -> None:
        """Refresh the details when creation, conversion or deletion replaces the list."""
        if self.tree_workspace_closed:
            return
        if self.tree_summary_model is not None:
            for signal in self.tree_summary_signals:
                self.tree_summary_model.disconnect(signal)
        self.tree_summary_model = tree.get_model()
        self.tree_summary_signals = []
        if self.tree_summary_model is not None:
            self.tree_summary_signals = [
                self.tree_summary_model.connect(signal, self.cb_tree_summary)
                for signal in ("row-changed", "row-inserted", "row-deleted")
            ]
        self.tree_summary_signal = (
            self.tree_summary_signals[0] if self.tree_summary_signals else 0
        )
        self.cb_tree_summary()

    def cb_tree_summary(self, *args: Any) -> None:
        """Read catalogue metadata without opening, unlocking or repairing a tree."""
        if self.tree_workspace_closed:
            return
        self._cancel_tree_check()
        for child in self.tree_summary.get_children():
            child.destroy()
        model = self.dblist.get_model()
        store, node = (
            self.selection.get_selected() if model is not None else (None, None)
        )
        if self.tree_pages is not None:
            populated = model is not None and model.get_iter_first() is not None
            self.tree_pages.set_visible_child_name(
                "library" if populated else "welcome"
            )
            self.tree_search.set_visible(populated)
            self.selection_tools.set_visible(node is not None)
            if not populated:
                self.new_btn.grab_focus()
        if model is not None and model.get_iter_first() is None:
            self.tree_summary.pack_start(
                text_label(
                    _(
                        "No family trees are listed. Choose New tree to begin, "
                        "Import tree to use a genealogy file, or Restore backup."
                    )
                ),
                False,
                False,
                0,
            )
        elif node is None or store is None:
            self.tree_summary.pack_start(
                text_label(_("Select a family tree to see its location and status.")),
                False,
                False,
                0,
            )
        else:
            name = store.get_value(node, NAME_COL)
            icon = store.get_value(node, ICON_COL)
            backend = store.get_value(node, BACKEND_COL)
            archived_revision = len(store.get_path(node).get_indices()) > 1
            if archived_revision:
                parent = store.iter_parent(node)
                parent_name = (
                    store.get_value(parent, NAME_COL)
                    if parent is not None
                    else _("Unknown family tree")
                )
                status = _("Archived revision")
                details = (
                    (_("Family tree"), parent_name),
                    (_("Revision"), store.get_value(node, PATH_COL)),
                    (
                        _("Archive location"),
                        os.path.join(store.get_value(node, FILE_COL), ARCHIVE_V),
                    ),
                    (_("Archived on"), store.get_value(node, DATE_COL)),
                )
            else:
                removal = getattr(self, "incomplete_tree_removals", {}).get(
                    _tree_removal_key(store.get_value(node, PATH_COL))
                )
                status = (
                    _("Removal incomplete")
                    if removal
                    else {
                        "document-open": _("Open in this window"),
                        "dialog-error": _("Recovery required"),
                    }.get(icon, _("Closed"))
                )
                if backend == UNAVAILABLE:
                    status = _("Database backend unavailable")
                if removal:
                    status = _("Removal incomplete")
                details = (
                    (_("Location"), store.get_value(node, PATH_COL)),
                    (_("Database type"), backend),
                    (
                        _("Last opened"),
                        self.tree_last_opened(store.get_value(node, PATH_COL)),
                    ),
                    (
                        _("Configured backup folder"),
                        config.get("database.backup-path"),
                    ),
                )
            self.tree_summary.pack_start(
                text_label(name, "gramps-person-name"), False, False, 0
            )
            self.tree_summary.pack_start(
                text_label(status, "gramps-person-badge"), False, False, 0
            )
            if not archived_revision and not removal and backend == _("SQLite"):
                self._add_storage_controls(
                    store.get_value(node, PATH_COL), icon == "document-open"
                )
            for title, value in details:
                self.tree_summary.pack_start(
                    text_label(title, "gramps-person-section"), False, False, 0
                )
                self.tree_summary.pack_start(
                    text_label(str(value or "—")), False, False, 0
                )
            if not archived_revision:
                self.tree_summary.pack_start(
                    text_label(
                        _(
                            "Some files may already have been removed. Remaining "
                            "files have been left in place. Choose Remove to "
                            "review and retry the confirmed removal."
                        )
                        if removal
                        else self.tree_backup_status(store.get_value(node, PATH_COL))
                    ),
                    False,
                    False,
                    0,
                )
            if archived_revision:
                self.tree_summary.pack_start(
                    text_label(
                        _("Archived revision. Use Extract to create a separate copy.")
                    ),
                    False,
                    False,
                    0,
                )
        self.tree_summary.show_all()

    def _add_storage_controls(self, path: str, is_open: bool) -> None:
        """Offer explicit, non-writing actions without opening files on selection."""
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        panel.pack_start(
            text_label(_("Tree storage"), "gramps-person-section"), False, False, 0
        )
        status = text_label(_("Check the SQLite file without changing any records."))
        status.get_accessible().set_description(_("Storage check result"))
        panel.pack_start(status, False, False, 0)
        check = Gtk.Button.new_with_mnemonic(_("Check _storage"))
        check.set_size_request(-1, 44)
        check.connect("clicked", self.cb_check_tree, path, status)
        panel.pack_start(check, False, False, 0)
        if not is_open:
            review = Gtk.Button.new_with_mnemonic(_("Open _read-only"))
            review.set_size_request(-1, 44)
            review.set_tooltip_text(
                _("Review this tree without editing or upgrading it.")
            )
            review.connect("clicked", self.cb_open_read_only, path)
            panel.pack_start(review, False, False, 0)
        self.tree_summary.pack_start(panel, False, False, 0)

    def _cancel_tree_check(self) -> None:
        """Invalidate queued callbacks before replacing or destroying the selection."""
        cancel = getattr(self, "_tree_check_cancel", None)
        if cancel is not None:
            cancel.set()
        self._tree_check_cancel: Event | None = None

    def cb_check_tree(self, button: Gtk.Button, path: str, status: Gtk.Label) -> None:
        """Check one file on a worker; deliver only to the requesting selection."""
        if self._tree_check_cancel is not None:
            self._cancel_tree_check()
            status.set_text(tree_check_message(TreeCheck.CANCELLED))
            button.set_label(_("Check _storage"))
            return
        cancel = Event()
        self._tree_check_cancel = cancel
        button.set_label(_("_Cancel check"))
        status.set_text(_("Checking tree storage…"))

        def cb_finish(result: TreeCheck) -> bool:
            """Ignore late results for cancelled checks and old catalogue rows."""
            if self._tree_check_cancel is cancel and not self.tree_workspace_closed:
                self._tree_check_cancel = None
                button.set_label(_("Check _storage"))
                status.set_text(tree_check_message(result))
            return GLib.SOURCE_REMOVE

        def cb_done(future: Future[TreeCheck]) -> None:
            """Marshal the worker result without touching GTK on its thread."""
            if cancel.is_set():
                return
            try:
                result = future.result()
            except Exception:
                LOG.warning("Tree storage check failed")
                result = TreeCheck.UNAVAILABLE
            GLib.idle_add(cb_finish, result)

        try:
            if self._tree_worker is None:
                self._tree_worker = ThreadPoolExecutor(max_workers=1)
            future = self._tree_worker.submit(check_sqlite_tree, path, cancel)
            future.add_done_callback(cb_done)
        except RuntimeError:
            cb_finish(TreeCheck.UNAVAILABLE)

    def cb_open_read_only(self, button: Gtk.Button, path: str) -> None:
        """Keep the usual open handoff, with explicit read-only intent."""
        model, node = self.selection.get_selected()
        if node is not None and model.get_value(node, PATH_COL) == path:
            self.top.response(OPEN_READ_ONLY)

    def tree_last_opened(self, path: str) -> str:
        """Use the recorded open event rather than filesystem modification time."""
        try:
            key = _tree_removal_key(path)
            stamps = [
                item.get_time()
                for item in RecentFiles().gramps_recent_files
                if _tree_removal_key(item.get_path()) == key and item.get_time()
            ]
            if stamps:
                return datetime.fromtimestamp(max(stamps)).strftime("%x %X")
        except (OSError, ValueError, OverflowError):
            LOG.warning("Could not read recorded tree opening time")
        return _("Not recorded in recent history")

    def tree_backup_status(self, path: str) -> str:
        """Describe exact current-session receipts without guessing file ownership."""
        if not self.dbstate.is_open() or _tree_removal_key(path) != _tree_removal_key(
            self.dbstate.db.get_save_path()
        ):
            return _(
                "Saved-copy history is available for the currently open tree in "
                "this session. Use Restore backup to choose a copy of this tree."
            )
        entries = self.tree_saved_copies.entries
        if not entries:
            return _(
                "No saved copies were recorded for this tree in this session. "
                "Earlier backups may exist; use Restore backup to choose one."
            )
        values = [_("Saved copies recorded in this session: %d") % len(entries)]
        for receipt in reversed(entries[-8:]):
            values.append(
                "%s\n%s"
                % (
                    receipt.identity.path,
                    receipt.unavailable_reason()
                    or _("File unchanged since writing · %s")
                    % receipt.started.strftime("%x %X"),
                )
            )
        values.append(_("A saved file has not been verified as a complete recovery."))
        return "\n\n".join(values)

    def cb_tree_workspace_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect model observers when the native manager closes."""
        self.tree_workspace_closed = True
        self._cancel_tree_check()
        worker = getattr(self, "_tree_worker", None)
        if worker is not None:
            worker.shutdown(wait=False, cancel_futures=True)
            self._tree_worker = None
        if self.tree_copy_signal:
            self.tree_saved_copies.disconnect(self.tree_copy_signal)
            self.tree_copy_signal = 0
        self.tree_import_results.cb_clear()
        if self.tree_summary_model is not None:
            for signal in self.tree_summary_signals:
                self.tree_summary_model.disconnect(signal)
            self.tree_summary_signals = []
            self.tree_summary_model = None

    def build_menu_names(self, obj):
        """This window can have children, but they are modal so no submenu
        is visible"""
        submenu_label = " "
        menu_label = _("Family Trees")
        return (menu_label, submenu_label)

    def _select_default(self):
        """
        Select the current, or latest, tree.
        """
        # If already loaded database, center on it:
        if self._current_node:
            store, node = self.selection.get_selected()
            tree_path = store.get_path(self._current_node)
            self.selection.select_path(tree_path)
            self.dblist.scroll_to_cell(tree_path, None, 1, 0.5, 0)

    def __connect_signals(self):
        """
        Connects the signals to the buttons on the interface.
        """
        ddtarget = DdTargets.URI_LIST
        self.top.drag_dest_set(
            Gtk.DestDefaults.ALL, [DdTargets.URI_LIST.target()], Gdk.DragAction.COPY
        )

        self.remove_btn.connect("clicked", self.__remove_db)
        self.new_btn.connect("clicked", self.__new_db)
        self.rename_btn.connect("clicked", self.__rename_db)
        self.convert_btn.connect("clicked", self.__convert_db_ask)
        self.info_btn.connect("clicked", self.__info_db)
        self.close_btn.connect("clicked", self.__close_db)
        self.repair_btn.connect("clicked", self.__repair_db)
        self.selection.connect("changed", self.__selection_changed)
        self.dblist.connect("button-press-event", self.__button_press)
        self.dblist.connect("key-press-event", self.__key_press)
        self.top.connect("drag_data_received", self.__drag_data_received)
        self.top.connect("drag_motion", drag_motion)
        self.top.connect("drag_drop", drop_cb)
        self.define_help_button(
            self.glade.get_object("help_btn"), WIKI_HELP_PAGE, WIKI_HELP_SEC
        )

        if _RCS_FOUND:
            self.rcs_btn.connect("clicked", self.__rcs)

    def define_help_button(self, button, webpage="", section=""):
        button.connect("clicked", lambda x: display_help(webpage, section))

    def __button_press(self, obj, event):
        """
        Checks for a double click event. In the tree view, we want to
        treat a double click as if it was OK button press. However, we have
        to make sure that an item was selected first.
        """
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            if self.connect_btn.get_property("sensitive"):
                self.top.response(Gtk.ResponseType.OK)
                return True
        return False

    def __key_press(self, obj, event):
        """
        Grab ENTER so it does not start editing the cell, but behaves
        like double click instead
        """
        if event.keyval in (_RETURN, _KP_ENTER):
            if self.connect_btn.get_property("sensitive"):
                self.top.response(Gtk.ResponseType.OK)
                return True
        return False

    def __selection_changed(self, selection):
        """
        Called when the selection is changed in the TreeView.
        """
        self.__update_buttons(selection)

    def __update_buttons(self, selection):
        """
        What we are trying to detect is the selection or unselection of a row.
        When a row is unselected, the Open, Rename, and Remove buttons
        are set insensitive. If a row is selected, the rename and remove
        buttons are disabled, and the Open button is disabled if the
        row represents a open database.
        """

        # Get the current selection
        store, node = selection.get_selected()

        if not _RCS_FOUND:
            self.rcs_btn.set_visible(False)

        # if nothing is selected
        if not node:
            self.connect_btn.set_sensitive(False)
            self.rename_btn.set_sensitive(False)
            self.convert_btn.set_sensitive(False)
            self.info_btn.set_sensitive(False)
            self.close_btn.set_sensitive(False)
            self.rcs_btn.set_sensitive(False)
            self.repair_btn.set_sensitive(False)
            self.remove_btn.set_sensitive(False)
            return

        path = self.model.get_path(node)
        if path is None:
            return

        tree_path = store.get_value(node, PATH_COL)
        if _tree_removal_key(tree_path) in getattr(
            self, "incomplete_tree_removals", {}
        ):
            self.connect_btn.set_sensitive(False)
            self.close_btn.set_sensitive(False)
            self.rename_btn.set_sensitive(False)
            self.convert_btn.set_sensitive(False)
            self.rcs_btn.set_sensitive(False)
            self.repair_btn.set_sensitive(False)
            self.info_btn.set_sensitive(True)
            self.remove_btn.set_sensitive(True)
            return

        is_rev = len(path.get_indices()) > 1
        self.rcs_btn.set_label(RCS_BUTTON[is_rev])

        if store.get_value(node, ICON_COL) == "document-open":
            self.close_btn.set_sensitive(True)
            self.convert_btn.set_sensitive(False)
            self.connect_btn.set_sensitive(False)
            if _RCS_FOUND:
                self.rcs_btn.set_sensitive(True)
        elif store.get_value(node, BACKEND_COL) == UNAVAILABLE:
            self.close_btn.set_sensitive(False)
            self.convert_btn.set_sensitive(False)
            self.connect_btn.set_sensitive(False)
            self.rcs_btn.set_sensitive(False)
            self.repair_btn.set_sensitive(False)
        else:
            self.close_btn.set_sensitive(False)
            dbid = config.get("database.backend")
            backend_type = self.get_backend_name_from_dbid(dbid)
            if (
                store.get_value(node, ICON_COL) in [None, ""]
                and store.get_value(node, BACKEND_COL) != backend_type
            ):
                self.convert_btn.set_sensitive(True)
            else:
                self.convert_btn.set_sensitive(False)
            self.connect_btn.set_sensitive(not is_rev)
            if _RCS_FOUND and is_rev:
                self.rcs_btn.set_sensitive(True)
            else:
                self.rcs_btn.set_sensitive(False)

        if store.get_value(node, ICON_COL) == "dialog-error":
            path = store.get_value(node, PATH_COL)
            backup = os.path.join(path, "person.gbkp")
            self.repair_btn.set_sensitive(os.path.isfile(backup))
        else:
            self.repair_btn.set_sensitive(False)

        self.rename_btn.set_sensitive(True)
        self.info_btn.set_sensitive(True)
        self.remove_btn.set_sensitive(True)
        self.new_btn.set_sensitive(True)

    def __build_interface(self):
        """
        Builds the columns for the TreeView. The columns are:

        Icon, Database Name, Last Modified, Backend Type

        The Icon column gets its data from column 6 of the database model.
        It is expecting either None, or a GTK stock icon name

        The Database Name column is an editable column. We connect to the
        'edited' signal, so that we can change the name when the user changes
        the column.

        The last accessed column simply displays the last time famtree was
        opened.

        The Backend Type column is a string based on database backend.
        """
        # Put some help on the buttons:
        dbid = config.get("database.backend")
        backend_type = self.get_backend_name_from_dbid(dbid)
        if backend_type == UNAVAILABLE:
            dbid = "sqlite"
            config.set("database.backend", dbid)
            backend_type = self.get_backend_name_from_dbid(dbid)
        self.new_btn.set_tooltip_text(backend_type)

        # build the database name column
        render = Gtk.CellRendererText()
        render.set_property("ellipsize", Pango.EllipsizeMode.END)
        render.connect("edited", self.__change_name)
        render.connect("editing-canceled", self.__stop_edit)
        render.connect("editing-started", self.__start_edit)
        self.column = Gtk.TreeViewColumn(_("Family Tree name"), render, text=NAME_COL)
        self.column.set_sort_column_id(NAME_COL)
        self.column.set_sort_indicator(True)
        self.column.set_resizable(True)
        self.column.set_min_width(250)
        self.dblist.append_column(self.column)
        self.name_renderer = render

        # build the icon column
        render = Gtk.CellRendererPixbuf()
        # icon_column = Gtk.TreeViewColumn(_('Status'), render,
        # icon_name=ICON_COL)
        icon_column = Gtk.TreeViewColumn(_("Status"), render)
        icon_column.set_cell_data_func(render, bug_fix)
        icon_column.set_sort_column_id(ICON_COL)
        self.dblist.append_column(icon_column)

        # build the backend column
        render = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn(_("Database Type"), render, text=BACKEND_COL)
        column.set_sort_column_id(BACKEND_COL)
        column.set_sort_indicator(True)
        column.set_resizable(True)
        self.dblist.append_column(column)

        # build the last accessed column
        render = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn(_("Last accessed"), render, text=DATE_COL)
        column.set_sort_column_id(DSORT_COL)
        self.dblist.append_column(column)
        self.dblist.restore_column_size()

    def __populate(self) -> None:
        """
        Builds the data and the display model.
        """
        self._populate_cli()
        self._populate_model()

    def _populate_model(self):
        """
        Builds the display model.
        """
        self.model = Gtk.TreeStore(str, str, str, str, int, bool, str, str)

        # use current names to set up the model
        self._current_node = None
        last_accessed_node = None
        last_accessed = 0
        for items in self.current_names:
            data = list(items[:8])
            backend_type = self.get_backend_name_from_dbid(data[BACKEND_COL])
            node = self.model.append(None, data[:-1] + [backend_type])
            # For already loaded database, set current_node:
            if self.dbstate.is_open() and self.dbstate.db.get_save_path() == data[1]:
                self._current_node = node
            if data[DSORT_COL] > last_accessed:
                last_accessed = data[DSORT_COL]
                last_accessed_node = node
            for rdata in find_revisions(os.path.join(items[1], ARCHIVE_V)):
                data = [
                    rdata[2],
                    rdata[0],
                    items[1],
                    rdata[1],
                    0,
                    False,
                    "",
                    backend_type,
                ]
                self.model.append(node, data)
        incomplete_removals = getattr(self, "incomplete_tree_removals", {})
        visible_paths = set()
        node = self.model.get_iter_first()
        while node:
            tree_path = self.model.get_value(node, PATH_COL)
            key = _tree_removal_key(tree_path)
            visible_paths.add(key)
            if key in incomplete_removals:
                self.model.set_value(node, ICON_COL, "dialog-error")
            node = self.model.iter_next(node)
        for key, (tree_name, _recent_name, tree_path) in incomplete_removals.items():
            if key not in visible_paths:
                self.model.append(
                    None,
                    [
                        tree_name,
                        tree_path,
                        os.path.join(tree_path, NAME_FILE),
                        _("Removal incomplete"),
                        0,
                        False,
                        "dialog-error",
                        UNAVAILABLE,
                    ],
                )
        if self._current_node is None:
            self._current_node = last_accessed_node
        self.model.set_sort_column_id(NAME_COL, Gtk.SortType.ASCENDING)
        self.dblist.set_model(self.model)

    def _select_tree_path(self, tree_path: str) -> bool:
        """Select and scroll to a tree or in-memory removal recovery row."""
        node = self.model.get_iter_first()
        key = _tree_removal_key(tree_path)
        while node:
            if _tree_removal_key(self.model.get_value(node, PATH_COL)) == key:
                self.selection.select_iter(node)
                self.dblist.scroll_to_cell(
                    self.model.get_path(node), None, False, 0.5, 0.5
                )
                self.__update_buttons(self.selection)
                return True
            node = self.model.iter_next(node)
        return False

    def existing_name(self, name, skippath=None):
        """
        Return true if a name is present in the model already.
        If skippath given, the name of skippath is not considered
        """
        iter = self.model.get_iter_first()
        while iter:
            path = self.model.get_path(iter)
            if path == skippath:
                pass
            else:
                itername = self.model.get_value(iter, NAME_COL)
                if itername.strip() == name.strip():
                    return True
            iter = self.model.iter_next(iter)
        return False

    def run(self, restore_copy: SavedCopy | None = None):
        """
        Runs the dialog, returning None if nothing has been chosen,
        or the path and name if something has been selected
        """
        self.show()
        if restore_copy is not None:
            self.restore_saved_copy(restore_copy)
        self.__update_buttons(self.selection)
        while True:
            value = self.top.run()
            if value in (Gtk.ResponseType.OK, OPEN_READ_ONLY):
                store, node = self.selection.get_selected()
                if node is None:
                    continue
                if _tree_removal_key(store.get_value(node, PATH_COL)) in getattr(
                    self, "incomplete_tree_removals", {}
                ):
                    continue
                # don't open a version
                if len(store.get_path(node).get_indices()) > 1:
                    continue
                self.open_read_only = value == OPEN_READ_ONLY
                path = store.get_value(node, PATH_COL)
                name = store.get_value(node, NAME_COL)
                del self.selection
                del self.name_renderer
                self.close()
                return (path, name)
            else:
                del self.selection
                del self.name_renderer
                if value != Gtk.ResponseType.DELETE_EVENT:
                    self.close()
                return None

    def __stop_edit(self, *args):
        self.name_renderer.set_property("editable", False)
        self.__update_buttons(self.selection)

    def __start_edit(self, *args):
        """
        Do not allow to click Load while changing name, to force users to finish
        the action of renaming. Hack around the fact that clicking button
        sends a 'editing-canceled' signal loosing the new name
        """
        self.connect_btn.set_sensitive(False)
        self.rename_btn.set_sensitive(False)
        self.convert_btn.set_sensitive(False)
        self.info_btn.set_sensitive(False)
        self.rcs_btn.set_sensitive(False)
        self.repair_btn.set_sensitive(False)
        self.remove_btn.set_sensitive(False)
        self.new_btn.set_sensitive(False)

    def __change_name(self, renderer_sel, path, new_text):
        """
        Change the name of the database. This is a callback from the
        column, which has been marked as editable.

        If the new string is empty, do nothing. Otherwise, renaming the
        database is simply changing the contents of the name file.
        """
        # kill special characters so can use as file name in backup.
        new_text = re.sub(r"[':<>|,;=\"\[\]\.\+\*\/\?\\]", "_", new_text)
        # path is a string, convert to TreePath first
        path = Gtk.TreePath(path=path)
        if len(new_text) > 0:
            node = self.model.get_iter(path)
            old_text = self.model.get_value(node, NAME_COL)
            if self.model.get_value(node, ICON_COL) == "document-open":
                # this database is loaded. We must change the title
                # in case we change the name several times before quitting,
                # we save the first old name.
                if self.before_change == "":
                    self.before_change = old_text
                self.after_change = new_text
            if not old_text.strip() == new_text.strip():
                if len(path.get_indices()) > 1:
                    self.__rename_revision(path, new_text)
                else:
                    self.__rename_database(path, new_text)

        self.name_renderer.set_property("editable", False)
        self.__update_buttons(self.selection)

    def __rename_revision(self, path, new_text):
        """
        Renames the RCS revision using the rcs command. The rcs command
        is in the format of:

           rcs -mREV:NEW_NAME archive

        """
        node = self.model.get_iter(path)
        db_dir = self.model.get_value(node, FILE_COL)
        rev = self.model.get_value(node, PATH_COL)
        archive = os.path.join(db_dir, ARCHIVE_V)

        cmd = ["rcs", "-x,v", "-m%s:%s" % (rev, new_text), archive]

        try:
            if not _ARCHIVE_REVISION.fullmatch(rev):
                raise OSError(_("Invalid archive revision."))
            _run_rcs(cmd)
        except OSError as error:
            ErrorDialog(
                _("Rename failed"),
                _(
                    "An attempt to rename a version failed "
                    "with the following message:\n\n%s"
                )
                % error,
                parent=self.top,
            )
        else:
            self.model.set_value(node, NAME_COL, new_text)
            # scroll to new position
            store, node = self.selection.get_selected()
            tree_path = store.get_path(node)
            self.dblist.scroll_to_cell(tree_path, None, False, 0.5, 0.5)

    def __rename_database(self, path, new_text):
        """
        Renames the database by writing the new value to the name.txt file
        """
        new_text = new_text.strip()
        node = self.model.get_iter(path)
        filename = self.model.get_value(node, FILE_COL)
        if self.existing_name(new_text, skippath=path):
            ErrorDialog(
                _("Could not rename the Family Tree."),
                _("Family Tree already exists, choose a unique name."),
                parent=self.top,
            )
            return
        old_text, new_text = self.rename_database(filename, new_text)
        if old_text is not None:
            self.model.set_value(node, NAME_COL, new_text)
            saved, error = rename_filename(old_text, new_text)
            if not saved:
                _show_rename_recent_list_warning(
                    new_text,
                    error,
                    self.top,
                    lambda: rename_filename(old_text, new_text),
                )
        # scroll to new position
        store, node = self.selection.get_selected()
        tree_path = store.get_path(node)
        self.dblist.scroll_to_cell(tree_path, None, False, 0.5, 0.5)

    def __rcs(self, obj):
        """
        Callback for the RCS button. If the tree path is > 1, then we are
        on an RCS revision, in which case we can check out. If not, then
        we can only check in.
        """
        store, node = self.selection.get_selected()
        tree_path = store.get_path(node)
        if len(tree_path.get_indices()) > 1:
            parent_node = store.get_iter((tree_path[0],))
            parent_name = store.get_value(parent_node, NAME_COL)
            name = store.get_value(node, NAME_COL)
            revision = store.get_value(node, PATH_COL)
            db_path = store.get_value(node, FILE_COL)

            self.__checkout_copy(parent_name, name, revision, db_path)
        else:
            base_path = self.dbstate.db.get_save_path()
            archive = os.path.join(base_path, ARCHIVE)
            try:
                _check_in(
                    self.dbstate.db,
                    archive,
                    self.user,
                    self.__start_cursor,
                    parent=self.window,
                )
            finally:
                self.__end_cursor()

        self.__populate()
        self._select_default()

    def __checkout_copy(self, parent_name, name, revision, db_path):
        """
        Create a new database, then extracts a revision from RCS and
        imports it into the db
        """
        dbid = config.get("database.backend")
        new_path, newname = self._create_new_db(
            "%s : %s" % (parent_name, name), dbid=dbid
        )

        self.__start_cursor(_("Extracting archive..."))

        try:
            dbase = make_database(dbid)
            dbase.load(new_path)
            try:
                self.__start_cursor(_("Importing archive..."))
                check_out(dbase, revision, db_path, self.user)
            finally:
                dbase.close(user=self.user)
        finally:
            self.__end_cursor()

    def __remove_db(self, obj: Gtk.Widget) -> None:
        """
        Callback associated with the Remove button. Get the selected
        row and data, then call the verification dialog.
        """
        store, node = self.selection.get_selected()
        if node is None:
            return
        path = store.get_path(node)
        self.data_to_delete = tuple(store[path])

        tree_path = str(self.data_to_delete[PATH_COL])
        tree_name = str(self.data_to_delete[NAME_COL])
        if len(path.get_indices()) != 1:
            parent = store[(path[0],)][0]
            directory = str(self.data_to_delete[FILE_COL])
            try:
                owner = TreeRemoval.capture(directory)
                archive_id = owner.member_identity(ARCHIVE_V)
                revision = (tree_path, str(self.data_to_delete[DATE_COL]), tree_name)
                if owner.name != parent or revision not in find_revisions(
                    str(owner.folder / ARCHIVE_V)
                ):
                    raise OSError(_("The selected archive revision has changed."))
            except (OSError, UnicodeError) as error:
                ErrorDialog(_("Deletion failed"), str(error), parent=self.top)
                return
            QuestionDialog(
                _("Remove the '%(revision)s' version " "of '%(database)s'")
                % {"revision": tree_name, "database": parent},
                _(
                    "Removing this version will prevent you from "
                    "extracting it in the future."
                ),
                _("Remove version"),
                lambda: self.__really_delete_version(owner, archive_id, tree_path),
                parent=self.top,
            )
            return
        key = _tree_removal_key(tree_path)
        previous = self.incomplete_tree_removals.get(key)
        try:
            target = TreeRemoval.capture(tree_path)
            original = self.removal_identities.get(key)
            if (
                previous
                and (
                    original is None
                    or original.folder_id != target.folder_id
                    or original.parent_id != target.parent_id
                    or (target.name is not None and original != target)
                )
            ) or (target.name != tree_name and not (previous and target.name is None)):
                raise OSError(
                    _("The selected Family Tree has changed. Select it again.")
                )
        except (OSError, UnicodeError) as error:
            ErrorDialog(_("Cannot remove Family Tree"), str(error), parent=self.top)
            return
        if previous:
            QuestionDialog(
                _("Continue removing files from '%s'?") % tree_name,
                _(
                    "The earlier removal was incomplete. Some files may already "
                    "have been removed; remaining files will be permanently "
                    "removed only after you confirm again."
                ),
                _("Retry removal"),
                lambda: self.__really_delete_db(target, tree_name),
                parent=self.top,
            )
            return

        QuestionDialog(
            _("Remove the '%s' Family Tree?") % tree_name,
            _("Removing this Family Tree will permanently destroy " "the data."),
            _("Remove Family Tree"),
            lambda: self.__really_delete_db(target, tree_name),
            parent=self.top,
        )

    def __really_delete_db(self, target: TreeRemoval, tree_name: str) -> None:
        """
        Delete the confirmed tree and retain an actionable row after partial failure.
        """

        tree_path = str(target.folder)
        removal_key = _tree_removal_key(tree_path)
        removals = self.incomplete_tree_removals
        previous_attempt = removals.get(removal_key)
        recent_name = previous_attempt[1] if previous_attempt else tree_name
        try:
            target.verify()
        except (OSError, UnicodeError) as error:
            ErrorDialog(_("Cannot remove Family Tree"), str(error), parent=self.top)
            self.__populate()
            return

        # Close the exact confirmed target before touching its files.
        active = (
            self.dbstate.db.get_save_path() if self.dbstate.is_open() else self.active
        )
        if active and removal_key == _tree_removal_key(active):
            if not self.viewmanager.confirm_tree_change(self.top):
                return
            if self.uistate.viewmanager.close_database() is False:
                return

        try:
            original = self.removal_identities.get(removal_key)
            if previous_attempt and original and target.name is None:
                target.finish_empty_retry(original)
            else:
                target.remove()
        except (OSError, UnicodeError) as error:
            operation_path = getattr(error, "filename", None) or tree_path
            removals[removal_key] = (tree_name, recent_name, tree_path)
            self.removal_identities.setdefault(removal_key, target)
            LOG.exception("Family Tree removal was incomplete")
            _show_tree_deletion_result(
                tree_name, tree_path, operation_path, error, self.top
            )
            self.__populate()
            self._select_tree_path(tree_path)
            return

        removals.pop(removal_key, None)
        self.removal_identities.pop(removal_key, None)
        try:
            remove_filename(recent_name)
        except Exception as error:
            LOG.exception("Family Tree was removed but its recent-list entry remains")
            _show_tree_deletion_result(
                tree_name, tree_path, recent_name, error, self.top, tree_removed=True
            )
        else:
            try:
                if check_if_recent(recent_name):
                    recent_error = OSError(
                        "The recent Family Tree entry is still present"
                    )
                    _show_tree_deletion_result(
                        tree_name,
                        tree_path,
                        recent_name,
                        recent_error,
                        self.top,
                        tree_removed=True,
                    )
            except Exception as error:
                LOG.exception(
                    "Family Tree was removed but its recent-list status is unknown"
                )
                _show_tree_deletion_result(
                    tree_name,
                    tree_path,
                    recent_name,
                    error,
                    self.top,
                    tree_removed=True,
                )
        self.__populate()
        self._select_default()

    def __really_delete_version(
        self, owner: TreeRemoval, archive_id: tuple[int, int, int, int], rev: str
    ) -> None:
        """Remove only the explicitly confirmed archive revision."""
        archive = str(owner.folder / ARCHIVE_V)

        cmd = ["rcs", "-x,v", "-o%s" % rev, "-q", archive]

        try:
            if (
                not _ARCHIVE_REVISION.fullmatch(rev)
                or owner.member_identity(ARCHIVE_V) != archive_id
            ):
                raise OSError(_("Invalid archive revision."))
            _run_rcs(cmd)
        except (OSError, UnicodeError) as error:
            ErrorDialog(
                _("Deletion failed"),
                _(
                    "An attempt to delete a version failed "
                    "with the following message:\n\n%s"
                )
                % error,
                parent=self.top,
            )

        # rebuild the display
        self.__populate()
        self._select_default()

    def __convert_db_ask(self, obj):
        """
        Ask to convert a closed family tree into the default database backend.
        """
        store, node = self.selection.get_selected()
        name = store[node][0]
        dirname = store[node][1]
        dbid = config.get("database.backend")
        backend_type = self.get_backend_name_from_dbid(dbid)
        QuestionDialog(
            _("Convert the '%s' database?") % name,
            _(
                "Do you wish to convert this family tree into a "
                "%(database_type)s database?"
            )
            % {"database_type": backend_type},
            _("Convert"),
            lambda: self.__convert_db(name, dirname),
            parent=self.top,
        )

    def __convert_db(self, name, dirname):
        """
        Actually convert the family tree into the default database backend.
        """
        try:
            db = open_database(name)
        except:
            ErrorDialog(
                _("Opening the '%s' database") % name,
                _(
                    "An attempt to convert the database failed. "
                    "Perhaps it needs updating."
                ),
                parent=self.top,
            )
            return
        plugin_manager = GuiPluginManager.get_instance()
        export_function = None
        for plugin in plugin_manager.get_export_plugins():
            if plugin.get_extension() == "gramps":
                export_function = plugin.get_export_function()
                break
        ## Next, get an XML dump:
        if export_function is None:
            ErrorDialog(
                _("Converting the '%s' database") % name,
                _("An attempt to export the database failed."),
                parent=self.top,
            )
            db.close(user=self.user)
            return
        self.__start_cursor(_("Converting data..."))
        xml_file = os.path.join(dirname, "backup.gramps")
        export_function(db, xml_file, self.user)
        db.close(user=self.user)
        count = 1
        new_text = "%s %s" % (name, _("(Converted #%d)") % count)
        while self.existing_name(new_text):
            count += 1
            new_text = "%s %s" % (name, _("(Converted #%d)") % count)
        dbid = config.get("database.backend")
        new_path, newname = self._create_new_db(new_text, dbid=dbid, edit_entry=False)
        ## Create a new database of correct type:
        dbase = make_database(dbid)
        dbase.load(new_path)
        ## import from XML
        import_function = None
        for plugin in plugin_manager.get_import_plugins():
            if plugin.get_extension() == "gramps":
                import_function = plugin.get_import_function()
        if import_function is None:
            ErrorDialog(
                _("Converting the '%s' database") % name,
                _("An attempt to import into the database failed."),
                parent=self.top,
            )
        else:
            import_function(dbase, xml_file, self.user)
        self.__end_cursor()
        dbase.close(user=self.user)
        self.__populate()
        self._select_default()

    def __rename_db(self, obj):
        """
        Start the rename process by calling the start_editing option on
        the line with the cursor.
        """
        store, node = self.selection.get_selected()
        path = self.model.get_path(node)
        self.name_renderer.set_property("editable", True)
        self.dblist.set_cursor(path, self.column, True)

    def __close_db(self, obj):
        """
        Close the database. Set the displayed line correctly, set the dbstate to
        no_database, update the sensitivity of the buttons in this dialogue box
        and get viewmanager to manage the main window and plugable views.
        """
        if not self.viewmanager.confirm_tree_change(self.top):
            return
        store, node = self.selection.get_selected()
        dbpath = store.get_value(node, PATH_COL)
        tval, last = time_val(dbpath)
        store.set_value(node, OPEN_COL, 0)
        store.set_value(node, ICON_COL, "")  # see bug_fix
        store.set_value(node, DATE_COL, last)
        store.set_value(node, DSORT_COL, tval)
        self.dbstate.no_database()
        self.__update_buttons(self.selection)
        self.viewmanager.post_close_db()

    def __info_db(self, obj):
        """
        Show info on this database.
        """
        store, node = self.selection.get_selected()
        name = store[node][0]
        dirname = store[node][1]
        # if this is open, get info from there, otherwise, temp open?
        summary = self.get_dbdir_summary(dirname, name)
        Information(self.uistate, summary, track=self.track)

    def __repair_db(self, obj):
        """
        Confirm, then rebuild a Family Tree from its backup files only when
        the current backend can actually restore one. Replaced files are
        quarantined, never deleted, and every outcome is reported.
        """
        store, node = self.selection.get_selected()
        tree_path = store.get_value(node, PATH_COL)
        tree_name = store.get_value(node, NAME_COL)
        dirname = tree_path

        # Check restore support before showing any destructive warning or
        # touching the active tree: an unsupported backend should explain
        # itself immediately, not after the user has already confirmed a
        # backup, dismissed an unsaved-changes prompt and closed their own
        # open tree for nothing.
        try:
            dbase = make_database(get_dbid_from_path(tree_path))
        except Exception as error:
            # Warning, not exception/error: this is already reported to
            # the user via _show_repair_result below, and the root
            # logger's GtkHandler pops up its own bug-report dialog for
            # any ERROR-level record, which would otherwise duplicate
            # that message with an unrelated-looking crash prompt.
            LOG.warning("Family Tree repair could not start", exc_info=True)
            _show_repair_result(tree_name, tree_path, "incomplete", error, self.top)
            return
        if not hasattr(dbase, "restore"):
            # This backend cannot rebuild from backup files at all. Explain
            # the limitation and stop; no file in the tree is touched, and
            # the destructive warning below is never shown.
            _show_repair_result(tree_name, tree_path, "unsupported", None, self.top)
            return

        # First ask user if he is really sure :-)
        yes_no = QuestionDialog2(
            _("Repair Family Tree?"),
            _(
                "If you click %(bold_start)sProceed%(bold_end)s, Gramps will "
                "attempt to recover your Family Tree from the last good "
                "backup. There are several ways this can cause unwanted "
                "effects, so %(bold_start)sbackup%(bold_end)s the "
                "Family Tree first.\nThe Family Tree you have selected "
                "is stored in %(dirname)s.\n\n"
                "Before doing a repair, verify that the Family Tree can "
                "really no longer be opened, as the database back-end can "
                "recover from some errors automatically.\n\n"
                "%(bold_start)sDetails:%(bold_end)s Repairing a Family Tree "
                "actually uses the last backup of the Family Tree, which "
                "Gramps stored on last use. If you have worked for "
                "several hours/days without closing Gramps, then all "
                "this information will be lost! If the repair fails, then "
                "the original Family Tree will be lost forever, hence "
                "a backup is needed. If the repair fails, or too much "
                "information is lost, you can fix the original "
                "Family Tree manually. For details, see the webpage\n"
                "%(gramps_wiki_recover_url)s\n"
                "Before doing a repair, try to open the Family Tree "
                "in the normal manner. Several errors that trigger the "
                "repair button can be fixed automatically. "
                "If this is the case, you can disable the repair button "
                "by removing the file %(recover_file)s in the "
                "Family Tree directory."
            )
            % {
                "bold_start": "<b>",
                "bold_end": "</b>",
                "recover_file": "<i>need_recover</i>",
                "gramps_wiki_recover_url": URL_WIKISTRING
                + "Recover_corrupted_family_tree",
                "dirname": html.escape(dirname),
            },
            _("Proceed, I have taken a backup"),
            _("Stop"),
            parent=self.top,
        )
        # Repair is destructive to deleted/replaced files, so Stop (not
        # Proceed) is the default and focused button; Enter cancels.
        yes_no.top.set_default_response(-6)
        yes_no.xml.get_object("no").grab_focus()
        prompt = yes_no.run()
        if not prompt:
            return

        # Only the tree that is actually open needs an unsaved-changes
        # prompt and a close; repairing an unrelated tree must not ask
        # about, or touch, whatever tree the user currently has open.
        is_active_tree = tree_path == self.active
        if is_active_tree:
            if not self.viewmanager.confirm_tree_change(self.top):
                return
            if self.viewmanager.close_database() is False:
                return

        # Recheck every precondition after the dialogs and any close; the
        # row, the backend, the backup or a lock may have changed.
        self.__populate()
        if not self._select_tree_path(tree_path):
            return
        store, node = self.selection.get_selected()
        if store.get_value(node, PATH_COL) != tree_path:
            return
        if store.get_value(node, ICON_COL) != "dialog-error":
            return
        backup_file = os.path.join(tree_path, "person.gbkp")
        if not os.path.isfile(backup_file):
            return
        if _tree_removal_key(tree_path) in getattr(
            self, "incomplete_tree_removals", {}
        ):
            return

        self.connect_btn.set_sensitive(False)
        self.rename_btn.set_sensitive(False)
        self.convert_btn.set_sensitive(False)
        self.info_btn.set_sensitive(False)
        self.rcs_btn.set_sensitive(False)
        self.repair_btn.set_sensitive(False)
        self.remove_btn.set_sensitive(False)
        self.new_btn.set_sensitive(False)

        # Re-resolve and re-check capability: state may have changed while
        # the dialogs were open and the active tree (if any) was closed.
        try:
            dbase = make_database(get_dbid_from_path(tree_path))
        except Exception as error:
            LOG.warning("Family Tree repair could not start", exc_info=True)
            _show_repair_result(tree_name, tree_path, "incomplete", error, self.top)
            self.__populate()
            self._select_tree_path(tree_path)
            return

        if not hasattr(dbase, "restore"):
            # This backend cannot rebuild from backup files at all. Explain
            # the limitation and stop; no file in the tree is touched.
            _show_repair_result(tree_name, tree_path, "unsupported", None, self.top)
            self.__populate()
            self._select_tree_path(tree_path)
            return

        # Quarantine files the backend is about to replace instead of
        # deleting them, so a failed or unsupported restore never destroys
        # the original data. need_recover is excluded along with .gbkp/.txt:
        # it is the marker that puts the dialog-error icon on this row, and
        # quarantining it would make a tree whose restore failed look like a
        # normal, healthy tree -- the next Load would then silently create a
        # fresh empty database instead of showing that the real data is
        # sitting in the quarantine folder.
        moved: list[str] = []
        quarantine_dir = os.path.join(
            tree_path, "repair-quarantine-" + time.strftime("%Y%m%d-%H%M%S")
        )
        try:
            entries = os.listdir(tree_path)
            targets = [
                name
                for name in entries
                if os.path.splitext(name)[1] not in (".gbkp", ".txt")
                and name not in ("rev.gramps", "rev.gramps,v", "need_recover")
                and not os.path.isdir(os.path.join(tree_path, name))
            ]
            if targets:
                os.makedirs(quarantine_dir, exist_ok=True)
            for filename in targets:
                shutil.move(
                    os.path.join(tree_path, filename),
                    os.path.join(quarantine_dir, filename),
                )
                moved.append(filename)
        except OSError as error:
            LOG.warning(
                "Family Tree repair could not quarantine replaced files",
                exc_info=True,
            )
            _show_repair_result(
                tree_name,
                tree_path,
                "incomplete",
                error,
                self.top,
                moved=moved,
                quarantine_dir=quarantine_dir if moved else None,
            )
            self.__populate()
            self._select_tree_path(tree_path)
            return

        self.__start_cursor(_("Rebuilding database from backup files"))
        restore_error: Exception | None = None
        try:
            dbase.load(tree_path, None)
            dbase.restore()
        except Exception as error:
            restore_error = error
            LOG.warning(
                "Family Tree repair failed while rebuilding from backup",
                exc_info=True,
            )
        finally:
            self.__end_cursor()
            try:
                dbase.close(user=self.user)
            except Exception:
                LOG.warning(
                    "Family Tree repair could not close the rebuilt database",
                    exc_info=True,
                )

        if restore_error is not None:
            _show_repair_result(
                tree_name,
                tree_path,
                "incomplete",
                restore_error,
                self.top,
                moved=moved,
                quarantine_dir=quarantine_dir,
            )
        else:
            # The tree is rebuilt: clear the recovery marker so this row no
            # longer shows the dialog-error icon on the next population.
            need_recover_path = os.path.join(tree_path, "need_recover")
            try:
                if os.path.isfile(need_recover_path):
                    os.remove(need_recover_path)
            except OSError:
                LOG.warning(
                    "Family Tree repair could not clear the recovery marker",
                    exc_info=True,
                )
            _show_repair_result(tree_name, tree_path, "repaired", None, self.top)

        if is_active_tree:
            self.dbstate.no_database()
        self.__populate()
        self._select_tree_path(tree_path)

    def __start_cursor(self, msg):
        """
        Set the cursor to the busy state, and displays the associated
        message
        """
        self.msg.set_label(msg)
        self.top.get_window().set_cursor(self.BUSY_CURSOR)
        while Gtk.events_pending():
            Gtk.main_iteration()

    def __end_cursor(self):
        """
        Set the cursor back to normal and clears the message
        """
        self.top.get_window().set_cursor(None)
        self.msg.set_label("")

    def __new_db(self, obj):
        """
        Callback wrapper around the actual routine that creates the
        new database. Catch OSError and IOError and display a warning
        message.
        """
        self.new_btn.set_sensitive(False)
        dbid = config.get("database.backend")
        if dbid:
            try:
                self._create_new_db(dbid=dbid)
            except (OSError, IOError) as msg:
                ErrorDialog(
                    _("Could not create Family Tree"), str(msg), parent=self.top
                )
        self.new_btn.set_sensitive(True)

    def _create_new_db(self, title=None, create_db=True, dbid=None, edit_entry=True):
        """
        Create a new database, append to model
        """
        if create_db and dbid is None:
            dbid = config.get("database.backend")
        new_path, title = self.create_new_db_cli(title, create_db, dbid)
        path_name = os.path.join(new_path, NAME_FILE)
        tval, last = time_val(new_path)
        backend_type = self.get_backend_name_from_dbid(dbid)
        node = self.model.append(
            None, [title, new_path, path_name, last, tval, False, "", backend_type]
        )
        self.selection.select_iter(node)
        path = self.model.get_path(node)
        if edit_entry:
            self.name_renderer.set_property("editable", True)
            self.dblist.set_cursor(path, self.column, True)
        return new_path, title

    def __drag_data_received(self, widget, context, xpos, ypos, selection, info, rtime):
        """
        Handle the reception of drag data
        """
        drag_value = selection.get_data().decode().strip(" \r\n\x00")
        fname = None
        type = None
        title = None
        # Allow any type of URL ("file://", "http://", etc):
        if drag_value and urlparse(drag_value).scheme != "":
            fname, title = [], []
            for treename in [
                v.strip() for v in drag_value.split("\n") if v.strip() != ""
            ]:
                f, t = self.import_new_db(treename, self.user)
                fname.append(f)
                title.append(t)
        return fname, title


def drag_motion(wid, context, xpos, ypos, time_stamp):
    """
    DND callback that is called on a DND drag motion begin
    """
    Gdk.drag_status(context, Gdk.DragAction.COPY, time_stamp)
    return True


def drop_cb(wid, context, xpos, ypos, time_stamp):
    """
    DND callback that finishes the DND operation
    """
    Gtk.drag_finish(context, True, False, time_stamp)
    return True


def _run_rcs(command: list[str], output: Any = subprocess.DEVNULL) -> bytes:
    """Run one noninteractive archive command and drain both streams together."""
    environment = os.environ.copy()
    environment.pop("RCSINIT", None)
    if _RCS_DISPATCH and _RCS_EXECUTABLE:
        utility, *arguments = command
        command = [
            _RCS_EXECUTABLE,
            {"rcs": "frob", "rlog": "log"}.get(utility, utility),
        ]
        command.extend(
            argument if argument.startswith("-") else argument.replace(os.sep, "/")
            for argument in arguments
        )
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.PIPE,
            env=environment,
            check=False,
        )
    except OSError as error:
        raise OSError(_("The archive tool could not be started: %s") % error) from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise OSError(
            detail or _("Archive command failed with status %d.") % result.returncode
        )
    return result.stdout or b""


def find_revisions(name: str) -> list[tuple[str, str, str]]:
    """
    Finds all the revisions of the specified RCS archive.
    """
    rev = re.compile(
        rf"\s*revision\s+({_ARCHIVE_REVISION.pattern})(?:\s+locked by:.*)?\s*$"
    )
    date = re.compile(r"date:\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[-+]\d\d(?::?\d\d)?;")

    if not os.path.isfile(name) or not _RCS_FOUND:
        return []

    rlog = ["rlog", "-x,v", "-zLT", name]

    try:
        output = _run_rcs(rlog, subprocess.PIPE)
    except OSError:
        LOG.warning("Could not list archive revisions")
        return []

    revlist = []
    lines = iter(output.decode("utf-8", errors="replace").splitlines())
    for line in lines:
        revision = rev.match(line)
        if not revision:
            continue
        timestamp = date.match(next(lines, ""))
        if not timestamp:
            continue
        try:
            date_str = time.strftime(
                "%x %X", time.strptime(timestamp[1], "%Y-%m-%d %H:%M:%S")
            )
        except ValueError:
            continue
        comment = next(lines, "").strip()
        if re.fullmatch(r"branches:(?:\s+[0-9.]+;)+", comment):
            comment = next(lines, "").strip()
        revlist.append((revision[1], date_str, comment))
    return revlist


def check_out(dbase: Any, rev: str, path: str, user: UserBase) -> None:
    """
    Checks out the revision from rcs, and loads the resulting XML file
    into the database.
    """
    archive = os.path.join(path, ARCHIVE_V)
    if not _ARCHIVE_REVISION.fullmatch(rev) or not any(
        number == rev for number, _date, _label in find_revisions(archive)
    ):
        user.notify_error(_("Retrieve failed"), _("Invalid archive revision."))
        return
    pmgr = GuiPluginManager.get_instance()
    for plugin in pmgr.get_import_plugins():
        if plugin.get_extension() == "gramps":
            rdr = plugin.get_import_function()
            break
    else:
        user.notify_error(
            _("Retrieve failed"), _("The Gramps XML importer is unavailable.")
        )
        return
    try:
        with TemporaryDirectory(prefix="gramps-revision-") as working:
            xml_file = os.path.join(working, ARCHIVE)
            with open(xml_file, "xb") as stream:
                _run_rcs(["co", "-x,v", "-q", "-kb", "-p%s" % rev, archive], stream)
            if not os.path.getsize(xml_file):
                raise OSError(_("The archive returned an empty revision."))
            rdr(dbase, xml_file, user)
    except OSError as error:
        user.notify_error(_("Retrieve failed"), str(error))


def _check_in(
    dbase: Any,
    filename: str,
    user: UserBase,
    cursor_func: Callable[[str], None] | None = None,
    parent: Gtk.Window | None = None,
) -> None:
    """
    Checks in the specified file into RCS
    """
    init = ["rcs", "-x,v", "-i", "-U", "-q", "-kb", "-t-Gramps database"]
    ci_cmd = ["ci", "-x,v", "-q", "-f"]
    archive_name = filename + ",v"

    glade = Glade(toplevel="comment")
    top = require_toplevel(glade)
    text = glade.get_object("description")
    top.set_transient_for(parent)
    try:
        if top.run() != Gtk.ResponseType.OK:
            return
        comment = text.get_text().strip() or _("Archived revision")
    finally:
        top.destroy()

    if cursor_func:
        cursor_func(_("Creating data to be archived..."))

    plugin_manager = GuiPluginManager.get_instance()
    for plugin in plugin_manager.get_export_plugins():
        if plugin.get_extension() == "gramps":
            export_function = plugin.get_export_function()
            break
    else:
        ErrorDialog(
            _("Archiving failed"),
            _("The Gramps XML exporter is unavailable."),
            parent=parent,
        )
        return
    try:
        with TemporaryDirectory(
            prefix="gramps-checkin-", dir=os.path.dirname(filename)
        ) as working:
            staged = os.path.join(working, os.path.basename(filename))
            if not export_function(dbase, staged, user) or not os.path.getsize(staged):
                raise OSError(
                    _("The XML export did not finish. No revision was saved.")
                )
            if cursor_func:
                cursor_func(_("Saving archive..."))
            if not os.path.isfile(archive_name):
                _run_rcs(init + [archive_name])
            _run_rcs(ci_cmd + ["-m%s" % comment, staged, archive_name])
    except OSError as error:
        ErrorDialog(_("Archiving failed"), str(error), parent=parent)


def bug_fix(column, renderer, model, iter_, data):
    """
    Cell data function to set the status column.

    There is a bug in pygobject which prevents us from setting a value to
    None using the TreeModel set_value method.  Instead we set it to an empty
    string and convert it to None here.
    """
    icon_name = model.get_value(iter_, ICON_COL)
    if icon_name == "":
        icon_name = None
    renderer.set_property("icon-name", icon_name)
