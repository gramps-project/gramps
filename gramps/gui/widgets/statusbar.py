#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013,2025  Nick Hall
# Copyright (C) 2025-2026  Gabriel Rios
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
import logging
from typing import Any

_LOG = logging.getLogger(".widgets.statusbar")

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from . import WarnButton
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.utils.callman import CallbackManager

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext


# -------------------------------------------------------------------------
#
# Statusbar class
#
# -------------------------------------------------------------------------
class Statusbar(Gtk.Box):
    """
    A status bar
    """

    def __init__(self) -> None:
        """Build native status controls with optional modern tree context."""
        Gtk.Box.__init__(self)
        self.set_spacing(4)
        self.set_border_width(2)
        self.get_style_context().add_class("gramps-workspace-status")
        self.workspace_manager: Any = None
        self.workspace_calls: CallbackManager | None = None
        self.workspace_signals: list[Any] = []
        self.workspace_idle = 0
        self.workspace_config: Any = None
        self.workspace_width = 0

        self.tree_context = Gtk.Label(xalign=0)
        self.tree_context.set_ellipsize(Pango.EllipsizeMode.END)
        self.tree_context.set_max_width_chars(28)
        self.tree_context.set_no_show_all(True)
        self.tree_counts = Gtk.Label(xalign=0)
        self.tree_counts.set_no_show_all(True)
        self.tree_context.get_style_context().add_class("gramps-tree-context")
        self.undo_button = Gtk.Button(label=_("Undo"))
        self.undo_button.set_action_name("win.Undo")
        self.undo_button.set_tooltip_text(_("Undo the last saved change"))
        self.undo_button.set_no_show_all(True)
        self.undo_button.get_style_context().add_class("flat")

        self.__progress = Gtk.ProgressBar()
        self.__progress.set_valign(Gtk.Align.CENTER)
        self.__progress.set_size_request(100, -1)
        self.__progress.hide()

        self.__warnbtn = WarnButton()

        self.__fs_offline = Gtk.Image.new_from_icon_name(
            "FS-BLA-16", Gtk.IconSize.BUTTON
        )
        self.__fs_online = Gtk.Image.new_from_icon_name("FS-G-16", Gtk.IconSize.BUTTON)
        self.__fs_status = Gtk.Button()
        self.__fs_status.set_relief(Gtk.ReliefStyle.NONE)
        self.__fs_status.set_image(self.__fs_offline)
        self.__fs_status.show()

        self.__version = Gtk.Button()
        self.__version.set_relief(Gtk.ReliefStyle.NONE)
        self.__version.get_style_context().add_class("destructive-action")

        self.__status = Gtk.Statusbar()
        for child in self.__status.get_message_area().get_children():
            if isinstance(child, Gtk.Label):
                child.set_ellipsize(Pango.EllipsizeMode.END)
                child.set_max_width_chars(40)
        self.__status.show()

        self.__filter = Gtk.Label()
        self.__filter.set_halign(Gtk.Align.END)
        self.__filter.show()

        self.pack_start(self.__warnbtn, False, True, 4)
        self.pack_start(self.__fs_status, False, True, 4)
        self.pack_start(self.__progress, False, True, 4)
        self.pack_start(self.tree_context, False, False, 4)
        self.pack_start(self.tree_counts, False, False, 4)
        self.pack_start(self.__status, True, True, 4)
        self.pack_end(self.__filter, False, True, 4)
        self.pack_end(self.__version, False, True, 4)
        self.pack_end(self.undo_button, False, False, 4)
        self.connect("destroy", self.cb_workspace_destroy)
        self.connect("size-allocate", self.cb_workspace_size)

    def bind_workspace(self, manager: Any) -> None:
        """Add live tree context while preserving every native status control."""
        self.workspace_manager = manager
        self.workspace_signals = [
            manager.dbstate.connect("database-changed", self.cb_workspace_database),
            manager.dbstate.connect("no-database", self.cb_workspace_closed),
        ]
        self.workspace_config = config.connect(
            "interface.modern-workspace", self.cb_workspace_refresh
        )
        self.cb_workspace_database()

    def cb_workspace_database(self, *args: Any) -> None:
        """Follow only the current database and coalesce record count changes."""
        self.cb_workspace_closed()
        database = self.workspace_manager.dbstate.db
        self.workspace_calls = CallbackManager(database)
        if database.is_open():
            for kind in ("person", "family"):
                for change in ("add", "delete", "rebuild"):
                    self.workspace_calls.add_db_signal(
                        kind + "-" + change, self.cb_workspace_refresh
                    )
        self.cb_workspace_refresh()

    def cb_workspace_closed(self, *args: Any) -> None:
        """Release old-tree listeners before closure and remove stale context."""
        if self.workspace_calls is not None:
            if self.workspace_calls.database.is_open():
                self.workspace_calls.disconnect_all()
            self.workspace_calls = None
        if self.workspace_idle:
            GLib.source_remove(self.workspace_idle)
            self.workspace_idle = 0
        for widget in (self.tree_context, self.tree_counts, self.undo_button):
            widget.hide()

    def cb_workspace_refresh(self, *args: Any) -> None:
        """Schedule one footer refresh for a batch of native record signals."""
        if not self.workspace_idle:
            self.workspace_idle = GLib.idle_add(self.cb_workspace_update)

    def cb_workspace_update(self) -> bool:
        """Read counts through the active backend without enumerating records."""
        self.workspace_idle = 0
        modern = config.get("interface.modern-workspace")
        database = self.workspace_manager.dbstate.db
        opened = database.is_open() and self.workspace_calls is not None
        self.tree_context.set_visible(modern and opened)
        self.tree_counts.set_visible(modern and opened and self.workspace_width >= 1200)
        self.undo_button.set_visible(modern and opened and not database.readonly)
        if modern and opened:
            name = database.get_dbname()
            state = (
                _("Read-only")
                if database.readonly
                else (
                    _("Local tree")
                    if database.get_feature("storage-kind") == "file"
                    else _("Tree open")
                )
            )
            self.tree_context.set_text(name + " / " + state)
            self.tree_context.set_tooltip_text(name + " / " + state)
            people = database.get_number_of_people()
            families = database.get_number_of_families()
            self.tree_counts.set_text(
                (ngettext("%d person", "%d people", people) % people)
                + " · "
                + (ngettext("%d family", "%d families", families) % families)
            )
        return False

    def cb_workspace_size(self, widget: Gtk.Widget, allocation: Any) -> None:
        """Keep record status readable when the desktop window is narrow."""
        before = self.workspace_width >= 1200
        self.workspace_width = allocation.width
        if self.workspace_manager is not None and before != (allocation.width >= 1200):
            self.cb_workspace_refresh()

    def cb_workspace_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect configuration and tree observers when the window closes."""
        self.cb_workspace_closed()
        if self.workspace_manager is not None:
            for signal in self.workspace_signals:
                self.workspace_manager.dbstate.disconnect(signal)
        if self.workspace_config is not None:
            config.disconnect(self.workspace_config)

    def get_warning_button(self):
        """Return the warning button widget."""
        return self.__warnbtn

    def get_fs_status_button(self):
        """Return the FamilySearch status button widget."""
        return self.__fs_status

    def set_fs_online(self, status):
        """Set the FamilySearch online status."""
        if status:
            self.__fs_status.set_image(self.__fs_online)
        else:
            self.__fs_status.set_image(self.__fs_offline)

    def set_fs_visible(self, visible):
        """Set the FamilySearch status button visibility."""
        self.__fs_status.set_visible(bool(visible))

    def get_progress_bar(self):
        """Return the progress bar widget."""
        return self.__progress

    def get_version_btn(self):
        """Return the version button widget."""
        return self.__version

    def get_context_id(self, context_description):
        """Return a new or existing context identifier."""
        return self.__status.get_context_id(context_description)

    def push(self, context_id, text):
        """Push message onto a statusbar's stack."""
        return self.__status.push(context_id, text)

    def pop(self, context_id):
        """Remove the top message from a statusbar's stack."""
        self.__status.pop(context_id)

    def remove(self, context_id, message_id):
        """Remove the message with the specified message_id."""
        self.__status.remove(context_id, message_id)

    def set_filter(self, text):
        """Set the filter status text."""
        self.__filter.set_text(text)

    def clear_filter(self):
        """Clear the filter status text."""
        self.__filter.set_text("")
