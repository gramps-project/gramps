#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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

"Handle bookmarks for the gramps interface."

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
from abc import ABCMeta, abstractmethod
from io import StringIO
import html
from typing import Any

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from ..display import display_help
from ..listmodel import ListModel
from ..managedwindow import ManagedWindow
from ..uimanager import ActionGroup
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.gen.utils.db import navigation_label
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError
from gramps.gen.config import config
from gramps.gen.types import PrimaryObjectHandle

_ = glocale.translation.sgettext

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(".Bookmarks")
WIKI_HELP_PAGE = "%s_-_Navigation" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Bookmarks", "manual")

# -------------------------------------------------------------------------
#
# Bookmarks
#
# -------------------------------------------------------------------------

DISABLED = -1


class Bookmarks(metaclass=ABCMeta):
    "Handle the bookmarks interface for Gramps."

    def __init__(self, dbstate, uistate, callback=None):
        """
        Create the bookmark editor.

        bookmarks - list of People
        menu - parent menu to attach users
        callback - task to connect to the menu item as a callback
        """
        self.dbstate = dbstate
        self.uistate = uistate
        self.bookmarks = None
        self._database = None
        self._connections = []
        self._config_connections = []
        self._displayed = False
        self._disposed = False
        self._generation = 0
        self.bkm_dialog = None
        self.active = DISABLED
        self.action_group = ActionGroup(name="Bookmarks")
        if self.dbstate.is_open():
            self.update_bookmarks()
        self._state_connections = [
            self.dbstate.connect("database-changed", self.db_changed),
            self.dbstate.connect("no-database", self.cb_no_database),
        ]
        self.name = None

    def db_changed(self, data):
        """
        Reconnect the signals on a database changed.
        """
        self.disconnect_database()
        self.remove_menu()
        self.bookmarks = None
        if not self._disposed and self.dbstate.is_open():
            self.update_bookmarks()
            self.redraw()

    def cb_no_database(self, *args: Any) -> None:
        """Retire the previous tree without changing which view owns the menu."""
        self.disconnect_database()
        self.remove_menu()
        self.bookmarks = None

    def disconnect_database(self) -> None:
        """Release every observer belonging to the previous tree."""
        for owner, key in self._connections:
            owner.disconnect(key)
        self._connections = []
        for key in self._config_connections:
            config.disconnect(key)
        self._config_connections = []
        self._database = None

    def connect_database_signal(self, signal: str, callback: Any) -> None:
        """Bind a subclass hook to its exact current database."""
        database = self._database

        def cb_current(*args: Any) -> None:
            """Ignore an observer retired during database replacement."""
            if self.is_current() and self._database is database:
                callback(*args)

        self._connections.append((database, database.connect(signal, cb_current)))

    def is_current(self) -> bool:
        """Return whether this manager still owns the open tree's collection."""
        return (
            not self._disposed
            and self._database is not None
            and self.dbstate.is_open()
            and self.dbstate.db is self._database
            and self.bookmarks is not None
        )

    def cb_labels_changed(self, *args: Any) -> None:
        """Refresh dependent labels only for the displayed manager."""
        if self.is_current():
            self.redraw()

    def dispose(self) -> None:
        """Release the manager's menu, tree observers and state subscriptions."""
        if self._disposed:
            return
        if self.bkm_dialog is not None:
            self.bkm_dialog.cb_tree_retired()
        self.undisplay()
        self.disconnect_database()
        for key in self._state_connections:
            self.dbstate.disconnect(key)
        self._state_connections = []
        self.bookmarks = None
        self._disposed = True

    @abstractmethod
    def connect_signals(self):
        """
        Connect the person-delete signal
        """

    @abstractmethod
    def get_bookmarks(self):
        """
        Retrieve bookmarks from the database.
        """

    def update_bookmarks(self):
        """
        Assign bookmarks
        """
        self.bookmarks = self.get_bookmarks()
        self._database = self.dbstate.db
        self.connect_signals()
        # Labels can depend on linked people, sources, places and DNA tests.
        for kind in (
            "person",
            "family",
            "event",
            "place",
            "source",
            "citation",
            "repository",
            "media",
            "note",
            "dnatest",
            "dnamatch",
        ):
            for event in ("add", "update", "delete", "rebuild"):
                self.connect_database_signal(
                    "%s-%s" % (kind, event), self.cb_labels_changed
                )
        self._connections.append(
            (
                self.uistate,
                self.uistate.connect("nameformat-changed", self.cb_labels_changed),
            )
        )
        self._config_connections = [
            config.connect(key, self.cb_labels_changed)
            for key in (
                "preferences.date-format",
                "preferences.invalid-date-format",
                "preferences.place-format",
            )
        ]

    def display(self):
        """
        Redraw the display.
        """
        # used by navigationview; other updates follow
        self._displayed = True
        self.redraw(update_menu=False)

    def undisplay(self):
        """
        Update the uimanager.
        """
        self._displayed = False
        self.remove_menu()

    def remove_menu(self) -> None:
        """Invalidate captured callbacks and remove this manager's own UI."""
        self._generation += 1
        if self.active != DISABLED:
            self.uistate.uimanager.remove_ui(self.active)
            self.uistate.uimanager.remove_action_group(self.action_group)
            self.action_group = ActionGroup(name="Bookmarks")
            self.active = DISABLED

    def redraw_and_report_change(self):
        """Create the pulldown menu and set bookmarks to changed."""
        if self.is_current():
            self._database.report_bm_change()
            self.redraw()

    def redraw(self, update_menu=True):
        """Create the pulldown menu."""
        if not self._displayed or not self.is_current():
            return
        menuitem = (
            "<item>\n"
            '<attribute name="action">win.%s</attribute>\n'
            '<attribute name="label">%s</attribute>\n'
            "</item>\n"
        )
        text = StringIO()

        actions = []
        availability = []
        database, bookmarks = self._database, self.bookmarks
        generation = self._generation + 1
        if len(bookmarks.get()) > 0:
            text.write('<section id="GoToBook">\n')
            for index, item in enumerate(tuple(bookmarks.get())):
                label, record = self.label_details(item)
                func = self.callback(item)
                action_id = "BM.%d" % index

                def cb_activate(
                    action: Any,
                    parameter: Any,
                    handle: PrimaryObjectHandle = item,
                    callback: Any = func,
                ) -> None:
                    """Dispatch the captured bookmark only while its owner remains current."""
                    if (
                        not self._displayed
                        or not self.is_current()
                        or self._database is not database
                        or self.bookmarks is not bookmarks
                        or self._generation != generation
                        or handle not in bookmarks.get()
                    ):
                        return
                    manager = self.uistate.viewmanager
                    if manager is None or not manager.hpane.get_sensitive():
                        return
                    _label, target = self.label_details(handle)
                    if target is None:
                        self.uistate.push_message(
                            self.dbstate, _("The bookmarked record is unavailable.")
                        )
                        return
                    callback(action, parameter)

                actions.append((action_id, cb_activate))
                availability.append((action_id, record is not None))
                text.write(
                    menuitem % (action_id, html.escape(label.replace("_", "__")))
                )
            text.write("</section>\n")

        if (
            not self.is_current()
            or self._database is not database
            or not self._displayed
        ):
            text.close()
            return
        self.remove_menu()
        self.action_group.add_actions(actions)
        self.uistate.uimanager.insert_action_group(self.action_group)
        self.active = self.uistate.uimanager.add_ui_from_string([text.getvalue()])
        for action_id, available in availability:
            action = self.uistate.uimanager.get_action(self.action_group, action_id)
            if action is not None:
                action.set_enabled(available)
        if update_menu:
            self.uistate.uimanager.update_menu()
        text.close()

    def label_details(self, handle: PrimaryObjectHandle) -> tuple[str, Any]:
        """Render an unavailable target or dependent label without editing bookmarks."""
        if not getattr(self, "record_type", None):
            try:
                label, record = self.make_label(handle)
                return label or _("Unnamed bookmark"), record
            except Exception:
                return _("Unavailable bookmark (%s)") % handle, None
        try:
            record = self._database.method("get_%s_from_handle", self.record_type)(
                handle
            )
        except HandleError:
            record = None
        except Exception:
            LOG.warning("Could not read a bookmarked record")
            return _("Unreadable bookmark (%s)") % handle, None
        if record is None:
            return _("Unavailable bookmark (%s)") % handle, None
        try:
            label, _record = self.make_label(handle)
        except Exception:
            label = _("Label unavailable [%s]") % record.get_gramps_id()
        return label or _("Unnamed record [%s]") % record.get_gramps_id(), record

    @abstractmethod
    def make_label(self, handle):
        """
        Returns a  (label, object) tuple appropriate to the type of the object
        that the handle refers to. The label is a text for the object, e.g. the
        object name.
        """

    @abstractmethod
    def callback(self, handle):
        """
        Returns a unique call to a function with the associated handle. The
        function that will be called is defined in the derived class
        """

    def add(self, person_handle: PrimaryObjectHandle) -> bool:
        """Append the person to the bottom of the bookmarks."""
        if not self.is_current():
            return False
        _label, record = self.label_details(person_handle)
        if record is None:
            return False
        if person_handle not in self.bookmarks.get():
            self.bookmarks.append(person_handle)
            self.redraw_and_report_change()
        return True

    def remove_handles(self, handle_list):
        """
        Remove people from the list of bookmarked people.

        This function is for use *outside* the bookmark editor
        (removal when person is deleted or merged away).
        """

        modified = False
        if not self.is_current():
            return
        for handle in handle_list:
            if handle in self.bookmarks.get():
                self.bookmarks.remove(handle)
                modified = True
        if modified:
            self.redraw_and_report_change()

    def edit(self):
        """
        Display the bookmark editor.

        The current bookmarked people are inserted into the namelist,
        attaching the person object to the corresponding row. The currently
        selected row is attached to the name list. This is either 0 if the
        list is not empty, or -1 if it is.
        """
        if self.is_current():
            if self.bkm_dialog is not None and self.bkm_dialog.opened:
                self.bkm_dialog.window.present()
                return
            BookmarksDialog(self)

    def set_config_name(self, name):
        """
        Set the config name used to have persistent column size.
        """
        self.name = name


class BookmarksDialog(ManagedWindow):
    """
    A dialog to enable the user to organize bookmarks.
    """

    def __init__(self, bm_class):
        self.bm_class = bm_class
        self.bookmarks = bm_class.bookmarks
        self.dbstate = bm_class.dbstate
        self.database = bm_class._database
        self.make_label = bm_class.label_details
        self.uistate = bm_class.uistate
        self._connections = []
        self._retired = False
        bm_class.bkm_dialog = self

        self.namemodel = None
        self.top = None
        self.modified = None
        self.finalized = False
        self.response = None
        self.namelist = None

        ManagedWindow.__init__(self, self.uistate, [], self.__class__, modal=True)
        # the self.top.run() below makes Gtk make it modal, so any change to
        # the previous line's "modal" would require that line to be changed

        self.draw_window()
        self.set_window(self.top, None, _("Organize Bookmarks"))
        # Remove the "bkm_" prefix to the config class name and add it to the
        # bookmarksdialog config name.
        # This allow to have different widget size depending on the class.
        config_name = "interface.bookmarksdialog-" + bm_class.name[4:]
        self.setup_configs(config_name, 400, 350)
        self._connections = [
            (self.dbstate, self.dbstate.connect(signal, self.cb_tree_retired))
            for signal in ("database-changed", "no-database")
        ]
        for kind in (
            "person",
            "family",
            "event",
            "place",
            "source",
            "citation",
            "repository",
            "media",
            "note",
            "dnatest",
            "dnamatch",
        ):
            for event in ("add", "update", "delete", "rebuild"):
                self._connections.append(
                    (
                        self.database,
                        self.database.connect(
                            "%s-%s" % (kind, event), self.cb_records_changed
                        ),
                    )
                )
        self._connections.append(
            (
                self.uistate,
                self.uistate.connect("nameformat-changed", self.cb_records_changed),
            )
        )
        for key in (
            "preferences.date-format",
            "preferences.invalid-date-format",
            "preferences.place-format",
        ):
            self._connections.append(
                (config, config.connect(key, self.cb_records_changed))
            )
        self.show()
        self.edit()

    def is_current(self) -> bool:
        """Protect every organiser action with its original collection and tree."""
        return (
            not self._retired
            and self.bm_class.is_current()
            and self.bm_class._database is self.database
            and self.bm_class.bookmarks is self.bookmarks
        )

    def cb_tree_retired(self, *args: Any) -> None:
        """Retire the old organiser without reporting changes on a different tree."""
        if self._retired:
            return
        self._retired = True
        self.finalize_changes()
        if getattr(self, "opened", False):
            self.top.response(Gtk.ResponseType.CANCEL)
            self.close()

    def cb_records_changed(self, *args: Any) -> None:
        """Keep every bookmark row visible after target or dependent-record changes."""
        if self.is_current():
            selected = self.get_row_handle(self.namemodel.get_selected_row())
            self.refresh_model(selected)

    def clean_up(self) -> None:
        """Finalise all title-bar, Escape and managed-window close routes once."""
        self.finalize_changes()

    def draw_window(self):
        """Draw the bookmark dialog box."""
        self.top = Gtk.Dialog(transient_for=self.parent_window)
        self.top.vbox.set_spacing(5)
        label = Gtk.Label(
            label='<span size="larger" weight="bold">%s</span>'
            % _("Organize Bookmarks")
        )
        label.set_use_markup(True)
        self.top.vbox.pack_start(label, 0, 0, 5)
        box = Gtk.Box()
        self.top.vbox.pack_start(box, 1, 1, 5)

        name_titles = [(_("Name"), -1, 200), (_("ID"), -1, 50), ("", -1, 0)]
        self.namelist = PersistentTreeView(self.uistate, self.bm_class.name)
        self.namemodel = ListModel(self.namelist, name_titles)

        slist = Gtk.ScrolledWindow()
        slist.add(self.namelist)
        slist.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        box.pack_start(slist, 1, 1, 5)
        bbox = Gtk.ButtonBox(orientation=Gtk.Orientation.VERTICAL)
        bbox.set_layout(Gtk.ButtonBoxStyle.START)
        bbox.set_spacing(6)
        up = Gtk.Button.new_with_mnemonic(_("_Up"))
        down = Gtk.Button.new_with_mnemonic(_("_Down"))
        delete = Gtk.Button.new_with_mnemonic(_("_Remove"))
        up.connect("clicked", self.up_clicked)
        down.connect("clicked", self.down_clicked)
        delete.connect("clicked", self.delete_clicked)
        self.top.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.top.add_button(_("_Help"), Gtk.ResponseType.HELP)
        bbox.add(up)
        bbox.add(down)
        bbox.add(delete)
        box.pack_start(bbox, 0, 0, 5)
        self.namelist.restore_column_size()

    def edit(self):
        """
        Display the bookmark editor.

        The current bookmarked people are inserted into the namelist,
        attaching the person object to the corresponding row. The currently
        selected row is attached to the name list. This is either 0 if the
        list is not empty, or -1 if it is.
        """
        for handle in self.bookmarks.get():
            name, obj = self.make_label(handle)
            gramps_id = obj.get_gramps_id() if obj else ""
            self.namemodel.add([name, gramps_id, handle])
        self.namemodel.connect_model()

        self.modified = False
        self.finalized = False
        while True:
            # the self.top.run() makes Gtk make it modal, so any change to that
            # line would require the ManagedWindow.__init__ to be changed also
            self.response = self.top.run()
            if self.response == Gtk.ResponseType.HELP:
                self.help_clicked()
            else:
                self.finalize_changes()
                # ManagedWindow may already have closed the window for a
                # title-bar delete event.
                if getattr(self, "opened", False):
                    self.close()
                break

    def finalize_changes(self):
        """Refresh bookmarks once when any dialog close route finishes edits."""
        if self.finalized:
            return
        self.finalized = True
        if self.modified and self.is_current():
            self.bm_class.redraw_and_report_change()
        for owner, key in self._connections:
            owner.disconnect(key)
        self._connections = []
        if self.bm_class.bkm_dialog is self:
            self.bm_class.bkm_dialog = None

    def refresh_model(self, selected_handle=None):
        """Rebuild visible rows from the current bookmark collection."""
        if not self.is_current():
            return
        self.namemodel.clear()
        selected_row = -1
        for handle in self.bookmarks.get():
            name, obj = self.make_label(handle)
            gramps_id = obj.get_gramps_id() if obj else ""
            node = self.namemodel.add([name, gramps_id, handle])
            if handle == selected_handle:
                selected_row = self.namemodel.get_row(node)
        if selected_row >= 0:
            self.namemodel.select_row(selected_row)

    def get_row_handle(self, row):
        """Return the bookmark handle stored in a visible row."""
        if row < 0:
            return None
        if row >= self.namemodel.count:
            return None
        node = self.namemodel.model.get_iter((row,))
        return self.namemodel.model.get_value(node, 2)

    def find_bookmark_position(self, handle, selected_handle):
        """Resolve a displayed handle against the live bookmark collection."""
        if not self.is_current():
            return None
        handles = self.bookmarks.get()
        if handle not in handles:
            self.refresh_model(selected_handle)
            return None
        return handles.index(handle)

    def delete_clicked(self, obj):
        """Remove the current selection from the list."""
        if not self.is_current():
            return
        dummy_store, the_iter = self.namemodel.get_selected()
        if not the_iter:
            return
        row = self.namemodel.get_selected_row()
        handle = self.get_row_handle(row)
        position = self.find_bookmark_position(handle, handle)
        if position is None:
            return
        self.bookmarks.pop(position)
        self.namemodel.remove(the_iter)
        self.modified = True
        if row > 0:
            row -= 1
        self.namemodel.select_row(row)

    def up_clicked(self, obj):
        """Move the current selection up one row."""
        if not self.is_current():
            return
        row = self.namemodel.get_selected_row()
        if row < 1:
            return
        handle = self.get_row_handle(row)
        neighbour = self.get_row_handle(row - 1)
        position = self.find_bookmark_position(handle, handle)
        neighbour_position = self.find_bookmark_position(neighbour, handle)
        if position is None or neighbour_position is None:
            return
        handles = self.bookmarks.get()
        handles[position], handles[neighbour_position] = (
            handles[neighbour_position],
            handles[position],
        )
        self.bookmarks.set(handles)
        self.namemodel.move_up(row)
        self.modified = True

    def down_clicked(self, obj):
        """Move the current selection down one row."""
        if not self.is_current():
            return
        row = self.namemodel.get_selected_row()
        if row < 0 or row >= self.namemodel.count - 1:
            return
        handle = self.get_row_handle(row)
        neighbour = self.get_row_handle(row + 1)
        position = self.find_bookmark_position(handle, handle)
        neighbour_position = self.find_bookmark_position(neighbour, handle)
        if position is None or neighbour_position is None:
            return
        handles = self.bookmarks.get()
        handles[position], handles[neighbour_position] = (
            handles[neighbour_position],
            handles[position],
        )
        self.bookmarks.set(handles)
        self.namemodel.move_down(row)
        self.modified = True

    def help_clicked(self):
        """Display the relevant portion of Gramps manual."""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def build_menu_names(self, obj):  # this is meaningless while it's modal
        return (_("Organize Bookmarks"), None)


class ListBookmarks(Bookmarks):
    """Derived class from which all the specific type bookmark handlers are in
    turn derived"""

    def __init__(self, dbstate, uistate, change_active):
        self.change_active = change_active
        Bookmarks.__init__(self, dbstate, uistate)
        self.set_config_name(self.get_config_name())

    def callback(self, handle):
        return make_callback(handle, self.do_callback)

    def do_callback(self, handle):
        """Callback routine"""
        self.change_active(handle)


class PersonBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Person"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Person", handle)

    def connect_signals(self):
        self.connect_database_signal("person-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_bookmarks()

    def get_config_name(self):
        return __name__


class FamilyBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Family"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Family", handle)

    def connect_signals(self):
        self.connect_database_signal("family-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_family_bookmarks()

    def get_config_name(self):
        return __name__


class EventBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Event"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Event", handle)

    def connect_signals(self):
        self.connect_database_signal("event-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_event_bookmarks()

    def get_config_name(self):
        return __name__


class SourceBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Source"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Source", handle)

    def connect_signals(self):
        self.connect_database_signal("source-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_source_bookmarks()

    def get_config_name(self):
        return __name__


class CitationBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Citation"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Citation", handle)

    # Override add from ListBookmarks, so that when self.bookmarks.add is called
    # from ListView.add_bookmark, it will not add a Source bookmark to a
    # Citation view.
    def add(self, handle: PrimaryObjectHandle) -> bool:
        """Append the citation to the bottom of the bookmarks."""
        if not self.is_current():
            return False
        try:
            citation = self._database.get_citation_from_handle(handle)
        except HandleError:
            citation = None
        if citation:
            return ListBookmarks.add(self, handle)
        else:
            # Probably trying to bookmark a source when the navigation type is
            # citation. This can occur when in the Citation Tree View and we
            # bookmark a source.

            # FIXME: See https://www.gramps-project.org/bugs/view.php?id=6352 a
            # more comprehensive solution is needed in the long term. See also
            # change_active in CitatinTreeView
            from ..dialog import WarningDialog

            WarningDialog(
                _("Cannot bookmark this reference"),
                _(
                    "Only Citations can be bookmarked in this view. "
                    "You are probably trying to bookmark a Source in the "
                    "Citation Tree View. In this view, only Citations "
                    "can be bookmarked. To bookmark a Source, switch to "
                    "the Source View"
                ),
                parent=self.uistate.window,
            )
            return False

    def connect_signals(self):
        self.connect_database_signal("citation-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_citation_bookmarks()

    def get_config_name(self):
        return __name__


class MediaBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Media"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Media", handle)

    def connect_signals(self):
        self.connect_database_signal("media-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_media_bookmarks()

    def get_config_name(self):
        return __name__


class RepoBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Repository"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Repository", handle)

    def connect_signals(self):
        self.connect_database_signal("repository-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_repo_bookmarks()

    def get_config_name(self):
        return __name__


class PlaceBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Place"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Place", handle)

    def connect_signals(self):
        self.connect_database_signal("place-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_place_bookmarks()

    def get_config_name(self):
        return __name__


class NoteBookmarks(ListBookmarks):
    "Handle the bookmarks interface for Gramps."

    record_type = "Note"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "Note", handle)

    def connect_signals(self):
        self.connect_database_signal("note-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_note_bookmarks()

    def get_config_name(self):
        return __name__


class DNATestBookmarks(ListBookmarks):
    "Handle the bookmarks interface for DNA tests."

    record_type = "DNATest"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "DNATest", handle)

    def connect_signals(self):
        self.connect_database_signal("dnatest-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_dnatest_bookmarks()

    def get_config_name(self):
        return __name__


class DNAMatchBookmarks(ListBookmarks):
    "Handle the bookmarks interface for DNA matches."

    record_type = "DNAMatch"

    def __init__(self, dbstate, uistate, change_active):
        ListBookmarks.__init__(self, dbstate, uistate, change_active)

    def make_label(self, handle):
        return navigation_label(self.dbstate.db, "DNAMatch", handle)

    def connect_signals(self):
        self.connect_database_signal("dnamatch-delete", self.remove_handles)

    def get_bookmarks(self):
        return self.dbstate.db.get_dnamatch_bookmarks()

    def get_config_name(self):
        return __name__


def make_callback(handle, function):
    """
    Build a unique call to the function with the associated handle.
    """
    return lambda x, y: function(handle)
