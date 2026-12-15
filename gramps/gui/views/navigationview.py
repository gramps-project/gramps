#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2001-2007  Donald N. Allingham
# Copyright (C) 2009-2010  Nick Hall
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
Provide the base classes for GRAMPS' DataView classes
"""

# ----------------------------------------------------------------
#
# python modules
#
# ----------------------------------------------------------------
from abc import abstractmethod
import html
import logging
from typing import Any

_LOG = logging.getLogger(".navigationview")

# ----------------------------------------------------------------
#
# gtk
#
# ----------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk

# ----------------------------------------------------------------
#
# Gramps
#
# ----------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from .pageview import PageView
from ..uimanager import ActionGroup
from gramps.gen.utils.db import navigation_label
from gramps.gen.constfunc import mod_key
from gramps.gen.config import config
from gramps.gen.errors import HandleError
from gramps.gen.types import PrimaryObjectHandle
from ..utils import match_primary_mask

DISABLED = -1
MRU_SIZE = 10

MRU_TOP = '<section id="CommonHistory">'
MRU_BTM = "</section>"


# ------------------------------------------------------------------------------
#
# NavigationView
#
# ------------------------------------------------------------------------------
class NavigationView(PageView):
    """
    The NavigationView class is the base class for all Data Views that require
    navigation functionalilty. Views that need bookmarks and forward/backward
    should derive from this class.
    """

    def __init__(self, title, pdata, state, uistate, bm_type, nav_group):
        self._mru_generation = 0
        self._mru_connections = []
        self._mru_config_signals = []
        self._mru_db = None
        PageView.__init__(self, title, pdata, state, uistate)
        self.bookmarks = bm_type(self.dbstate, self.uistate, self.change_active)

        self.fwd_action = None
        self.back_action = None
        self.book_action = None
        self.other_action = None
        self.active_signal = None
        self.mru_signal = None
        self.nav_group = nav_group
        self.mru_active = DISABLED
        self.uimanager = uistate.uimanager

        self.uistate.register(state, self.navigation_type(), self.nav_group)

    def navigation_type(self):
        """
        Indictates the navigation type. Navigation type can be the string
        name of any of the primary Objects. A History object will be
        created for it, see DisplayState.History
        """
        return None

    def define_actions(self):
        """
        Define menu actions.
        """
        PageView.define_actions(self)
        self.bookmark_actions()
        self.navigation_actions()

    def disable_action_group(self):
        """
        Normally, this would not be overridden from the base class. However,
        in this case, we have additional action groups that need to be
        handled correctly.
        """
        self.disconnect_mru_records()
        self.mru_disable()
        PageView.disable_action_group(self)

        self.uimanager.set_actions_visible(self.fwd_action, False)
        self.uimanager.set_actions_visible(self.back_action, False)

    def enable_action_group(self, obj):
        """
        Normally, this would not be overridden from the base class. However,
        in this case, we have additional action groups that need to be
        handled correctly.
        """
        PageView.enable_action_group(self, obj)

        self.uimanager.set_actions_visible(self.fwd_action, True)
        self.uimanager.set_actions_visible(self.back_action, True)
        hobj = self.get_history()
        self.uimanager.set_actions_sensitive(self.fwd_action, not hobj.at_end())
        self.uimanager.set_actions_sensitive(self.back_action, not hobj.at_front())
        if self.active:
            self.connect_mru_records()
            self.update_mru_menu(hobj.mru)

    def change_page(self):
        """
        Called when the page changes.
        """
        hobj = self.get_history()
        self.uimanager.set_actions_sensitive(self.fwd_action, not hobj.at_end())
        self.uimanager.set_actions_sensitive(self.back_action, not hobj.at_front())
        self.uimanager.set_actions_sensitive(
            self.other_action, not self.dbstate.db.readonly
        )
        self.uistate.modify_statusbar(self.dbstate)

    def set_active(self):
        """
        Called when the page becomes active (displayed).
        """
        PageView.set_active(self)
        self.bookmarks.display()

        hobj = self.get_history()
        self.active_signal = hobj.connect("active-changed", self.goto_active)
        self.mru_signal = hobj.connect("mru-changed", self.update_mru_menu)
        self.connect_mru_records()
        self.update_mru_menu(hobj.mru, update_menu=False)

        self.goto_active(None)

    def set_inactive(self):
        """
        Called when the page becomes inactive (not displayed).
        """
        if self.active:
            PageView.set_inactive(self)
            self.bookmarks.undisplay()
            hobj = self.get_history()
            hobj.disconnect(self.active_signal)
            hobj.disconnect(self.mru_signal)
            self.disconnect_mru_records()
            self.mru_disable()

    def navigation_group(self):
        """
        Return the navigation group.
        """
        return self.nav_group

    def get_history(self):
        """
        Return the history object.
        """
        return self.uistate.get_history(self.navigation_type(), self.navigation_group())

    def goto_active(self, active_handle):
        """
        Callback (and usable function) that selects the active person
        in the display tree.
        """
        active_handle = self.uistate.get_active(
            self.navigation_type(), self.navigation_group()
        )
        if not active_handle and self.selection is not None:
            self.selection.unselect_all()
        self.goto_handle(active_handle or None)

        hobj = self.get_history()
        self.uimanager.set_actions_sensitive(self.fwd_action, not hobj.at_end())
        self.uimanager.set_actions_sensitive(self.back_action, not hobj.at_front())

    def get_active(self) -> PrimaryObjectHandle | None:
        """
        Return the handle of the active object.
        """
        hobj = self.uistate.get_history(self.navigation_type(), self.navigation_group())
        return hobj.present()

    def change_active(self, handle: PrimaryObjectHandle | None) -> None:
        """Navigate only to a freshly available record of this view's native type."""
        hobj = self.get_history()
        if (
            not handle
            or hobj.lock
            or handle == hobj.present()
            or not self.dbstate.is_open()
        ):
            return
        try:
            record = getattr(
                self.dbstate.db, "get_%s_from_handle" % self.navigation_type().lower()
            )(handle)
        except HandleError:
            record = None
        except Exception:
            _LOG.warning("Could not resolve native navigation target")
            self.uistate.push_message(
                self.dbstate,
                _(
                    "The navigation target could not be read. Refresh before trying again."
                ),
            )
            return
        if record is None:
            self.uistate.push_message(
                self.dbstate, _("The selected record is unavailable.")
            )
            return
        hobj.push(handle)

    @abstractmethod
    def goto_handle(self, handle):
        """
        Needs to be implemented by classes derived from this.
        Used to move to the given handle.
        """

    def selected_handles(self):
        """
        Return the active person's handle in a list. Used for
        compatibility with those list views that can return multiply
        selected items.
        """
        active_handle = self.uistate.get_active(
            self.navigation_type(), self.navigation_group()
        )
        return [active_handle] if active_handle else []

    ####################################################################
    # BOOKMARKS
    ####################################################################
    def add_bookmark(self, *obj):
        """
        Add a bookmark to the list.
        """
        active_handle = self.uistate.get_active(
            self.navigation_type(), self.navigation_group()
        )
        if active_handle and self.dbstate.is_open():
            if self.bookmarks.add(active_handle) is False:
                return
            try:
                name, _record = self.bookmarks.make_label(active_handle)
            except Exception:
                name = _("The selected record")
            self.uistate.push_message(
                self.dbstate,
                _("%s has been bookmarked") % (name or _("The selected record")),
            )
        else:
            from ..dialog import WarningDialog

            WarningDialog(
                _("Could Not Set a Bookmark"),
                _("A bookmark could not be set because no record was selected."),
                parent=self.uistate.window,
            )

    def edit_bookmarks(self, *obj):
        """
        Call the bookmark editor.
        """
        self.bookmarks.edit()

    def bookmark_actions(self):
        """
        Define the bookmark menu actions.
        """
        self.book_action = ActionGroup(name=self.title + "/Bookmark")
        self.book_action.add_actions(
            [
                ("AddBook", self.add_bookmark, "<PRIMARY>d"),
                ("EditBook", self.edit_bookmarks, "<shift><PRIMARY>D"),
            ]
        )

        self._add_action_group(self.book_action)

    ####################################################################
    # NAVIGATION
    ####################################################################
    def navigation_actions(self):
        """
        Define the navigation menu actions.
        """
        # add the Forward action group to handle the Forward button
        self.fwd_action = ActionGroup(name=self.title + "/Forward")
        self.fwd_action.add_actions(
            [("Forward", self.fwd_clicked, "%sRight" % mod_key())]
        )

        # add the Backward action group to handle the Forward button
        self.back_action = ActionGroup(name=self.title + "/Backward")
        self.back_action.add_actions(
            [("Back", self.back_clicked, "%sLeft" % mod_key())]
        )

        self._add_action("HomePerson", self.home, "%sHome" % mod_key())

        self.other_action = ActionGroup(name=self.title + "/PersonOther")
        self.other_action.add_actions([("SetActive", self.set_default_person)])

        self._add_action_group(self.back_action)
        self._add_action_group(self.fwd_action)
        self._add_action_group(self.other_action)

    def set_default_person(self, *obj):
        """
        Set the default person.
        """
        active = self.uistate.get_active("Person")
        if active:
            self.dbstate.db.set_default_person_handle(active)

    def home(self, *obj):
        """
        Move to the default person.
        """
        defperson = self.dbstate.db.get_default_person()
        if defperson:
            self.change_active(defperson.get_handle())
        else:
            from ..dialog import WarningDialog

            WarningDialog(
                _("No Home Person"),
                _(
                    "You need to set a 'Home Person' to go to. "
                    "Select the People View, select the person you want as "
                    "'Home Person', then confirm your choice "
                    "via the menu Edit -> Set Home Person."
                ),
                parent=self.uistate.window,
            )

    def jump(self, *obj):
        """
        A dialog to move to a Gramps ID entered by the user.
        """
        dialog = Gtk.Dialog(
            title=_("Jump to by Record ID"), transient_for=self.uistate.window
        )
        dialog.set_border_width(12)
        label = Gtk.Label(
            label='<span weight="bold" size="larger">%s</span>'
            % _("Jump to by Record ID")
        )
        label.set_use_markup(True)
        dialog.vbox.add(label)
        dialog.vbox.set_spacing(10)
        dialog.vbox.set_border_width(12)
        hbox = Gtk.Box()
        hbox.pack_start(Gtk.Label(label=_("%s: ") % _("ID")), True, True, 0)
        text = Gtk.Entry()
        text.set_activates_default(True)
        hbox.pack_start(text, False, True, 0)
        dialog.vbox.pack_start(hbox, False, True, 0)
        dialog.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Jump to"), Gtk.ResponseType.OK
        )
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.vbox.show_all()

        if dialog.run() == Gtk.ResponseType.OK:
            gid = text.get_text()
            handle = self.get_handle_from_gramps_id(gid)
            if handle is not None:
                self.change_active(handle)
            else:
                self.uistate.push_message(
                    self.dbstate, _("Error: %s is not a valid Record ID") % gid
                )
        dialog.destroy()

    def get_handle_from_gramps_id(self, gid):
        """
        Get an object handle from its Gramps ID.
        Needs to be implemented by the inheriting class.
        """
        pass

    def fwd_clicked(self, *obj: Any) -> None:
        """Move forward and release the navigation lock even if a view fails."""
        hobj = self.get_history()
        if hobj.lock:
            return
        hobj.lock = True
        try:
            if not hobj.at_end():
                hobj.forward()
                self.uistate.modify_statusbar(self.dbstate)
        finally:
            hobj.lock = False
            self.uimanager.set_actions_sensitive(self.fwd_action, not hobj.at_end())
            self.uimanager.set_actions_sensitive(self.back_action, not hobj.at_front())

    def back_clicked(self, *obj: Any) -> None:
        """Move backward without leaving navigation locked after an exception."""
        hobj = self.get_history()
        if hobj.lock:
            return
        hobj.lock = True
        try:
            if not hobj.at_front():
                hobj.back()
                self.uistate.modify_statusbar(self.dbstate)
        finally:
            hobj.lock = False
            self.uimanager.set_actions_sensitive(self.back_action, not hobj.at_front())
            self.uimanager.set_actions_sensitive(self.fwd_action, not hobj.at_end())

    ####################################################################
    # MRU functions
    ####################################################################

    def mru_disable(self):
        """
        Remove the UI and action groups for the MRU list.
        """
        self._mru_generation += 1
        if self.mru_active != DISABLED:
            self.uimanager.remove_ui(self.mru_active)
            self.uimanager.remove_action_group(self.mru_action)
            self.mru_active = DISABLED

    def mru_enable(self, update_menu=False):
        """
        Enables the UI and action groups for the MRU list.
        """
        if self.mru_active == DISABLED:
            self.uimanager.insert_action_group(self.mru_action)
            self.mru_active = self.uimanager.add_ui_from_string(self.mru_ui)
            if update_menu:
                self.uimanager.update_menu()

    def disconnect_mru_records(self) -> None:
        """Retire label observers belonging to a previous active view or tree."""
        for owner, connection in self._mru_connections:
            owner.disconnect(connection)
        self._mru_connections = []
        for connection in self._mru_config_signals:
            config.disconnect(connection)
        self._mru_config_signals = []
        self._mru_db = None

    def connect_mru_records(self) -> None:
        """Refresh current typed labels without letting hidden views publish menus."""
        self.disconnect_mru_records()
        if not self.active or not self.dbstate.is_open():
            return
        database = self.dbstate.db
        self._mru_db = database
        kind = self.navigation_type().lower()
        dependencies = {
            "family": ("person",),
            "event": ("place",),
            "citation": ("source",),
            "dnatest": ("person",),
            "dnamatch": ("person", "dnatest"),
        }
        for namespace in (kind, *dependencies.get(kind, ())):
            for event in ("add", "update", "delete", "rebuild"):

                def cb_saved(*args: Any) -> None:
                    """Ignore callbacks retired by view or database replacement."""
                    if (
                        self.active
                        and self._mru_db is database
                        and self.dbstate.db is database
                    ):
                        self.cb_recent_labels()

                self._mru_connections.append(
                    (database, database.connect("%s-%s" % (namespace, event), cb_saved))
                )
        self._mru_connections.append(
            (
                self.uistate,
                self.uistate.connect("nameformat-changed", self.cb_recent_labels),
            )
        )
        self._mru_config_signals = [
            config.connect(key, self.cb_recent_labels)
            for key in (
                "preferences.date-format",
                "preferences.invalid-date-format",
                "preferences.place-format",
            )
        ]

    def cb_recent_labels(self, *args: Any) -> None:
        """Rebuild only the active view's current typed recent-record menu."""
        if self.active and self.dbstate.is_open() and self._mru_db is self.dbstate.db:
            self.update_mru_menu(self.get_history().mru)

    def recent_label(
        self,
        database: Any,
        kind: str,
        handle: PrimaryObjectHandle,
    ) -> tuple[str, bool]:
        """Keep missing targets and dependent labels distinct without altering history."""
        try:
            record = getattr(database, "get_%s_from_handle" % kind.lower())(handle)
        except HandleError:
            record = None
        except Exception:
            _LOG.warning("Could not read a native recent-record label")
            return (
                _("Unreadable %(type)s (%(handle)s)")
                % {"type": _(kind), "handle": handle},
                False,
            )
        if record is None:
            return (
                _("Unavailable %(type)s (%(handle)s)")
                % {"type": _(kind), "handle": handle},
                False,
            )
        try:
            label, _record = navigation_label(database, kind, record)
        except Exception:
            label = _("Label unavailable for %(type)s [%(id)s]") % {
                "type": _(kind),
                "id": record.get_gramps_id(),
            }
        return label or _("Unnamed %s") % _(kind), True

    def update_mru_menu(
        self, items: list[PrimaryObjectHandle], update_menu: bool = True
    ) -> None:
        """Publish the newest ten prior records with captured tree/type/group callbacks."""
        if not self.active or not self.dbstate.is_open():
            return
        database = self.dbstate.db
        kind, group = self.navigation_type(), self.navigation_group()
        history = self.get_history()
        prior = [
            handle for handle in reversed(tuple(items)) if handle != history.present()
        ][:MRU_SIZE]
        generation = self._mru_generation + 1
        menus, actions, availability = [], [], []
        for index, handle in enumerate(prior):
            label, available = self.recent_label(database, kind, handle)
            action_id = "%s%02d" % (kind, index)

            def cb_activate(
                action: Any,
                parameter: Any,
                handle: PrimaryObjectHandle = handle,
                available: bool = available,
            ) -> None:
                """Resolve the exact captured recent target again before navigation."""
                if (
                    not self.active
                    or generation != self._mru_generation
                    or self.dbstate.db is not database
                    or not self.dbstate.is_open()
                    or (self.navigation_type(), self.navigation_group())
                    != (kind, group)
                    or self.get_history() is not history
                ):
                    return
                manager = self.uistate.viewmanager
                if manager is None or not manager.hpane.get_sensitive() or history.lock:
                    return
                _label, present = self.recent_label(database, kind, handle)
                if not present:
                    self.uistate.push_message(
                        self.dbstate,
                        _(
                            "The recent record is unavailable. Refresh the recent-record menu."
                        ),
                    )
                    return
                self.change_active(handle)

            menus.append(
                '<item><attribute name="action">win.%s</attribute>'
                '<attribute name="label">%s</attribute></item>'
                % (action_id, html.escape(label))
            )
            actions.append((action_id, cb_activate, "%s%d" % (mod_key(), index)))
            availability.append((action_id, available))
        if (
            not self.active
            or self.dbstate.db is not database
            or self.get_history() is not history
        ):
            return
        self.mru_disable()
        self.mru_ui = [MRU_TOP + "".join(menus) + MRU_BTM]
        self.mru_action = ActionGroup(name=self.title + "/MRU")
        self.mru_action.add_actions(actions)
        self.mru_enable(update_menu)
        for action_id, available in availability:
            action = self.uimanager.get_action(self.mru_action, action_id)
            if action is not None:
                action.set_enabled(available)

    def on_delete(self) -> None:
        """Release recent-menu ownership before the native view shuts down."""
        self.disconnect_mru_records()
        self.mru_disable()
        if hasattr(self.bookmarks, "dispose"):
            self.bookmarks.dispose()
        super().on_delete()

    ####################################################################
    # Template functions
    ####################################################################
    @abstractmethod
    def build_tree(self):
        """
        Rebuilds the current display. This must be overridden by the derived
        class.
        """

    @abstractmethod
    def build_widget(self):
        """
        Builds the container widget for the interface. Must be overridden by the
        the base class. Returns a gtk container widget.
        """

    def key_press_handler(self, widget, event):
        """
        Handle the control+c (copy) and control+v (paste), or pass it on.
        """
        if self.active:
            if event.type == Gdk.EventType.KEY_PRESS:
                if event.keyval == Gdk.KEY_c and match_primary_mask(event.get_state()):
                    self.call_copy()
                    return True
        return super(NavigationView, self).key_press_handler(widget, event)

    def button_press_handler(self, widget, event):
        """
        Handle forward and backward buttons, or pass it on.
        """
        if self.active:
            if event.button == 8:
                self.back_clicked()
                return True
            elif event.button == 9:
                self.fwd_clicked()
                return True
        return super(NavigationView, self).button_press_handler(widget, event)

    def call_copy(self):
        """
        Navigation specific copy (control+c) hander. If the
        copy can be handled, it returns true, otherwise false.

        The code brings up the Clipboard (if already exists) or
        creates it. The copy is handled through the drag and drop
        system.
        """
        nav_type = self.navigation_type()
        handles = self.selected_handles()
        return self.copy_to_clipboard(nav_type, handles)


def make_callback(func, handle):
    """
    Generates a callback function based off the passed arguments
    """
    return lambda x, y: func(handle)
