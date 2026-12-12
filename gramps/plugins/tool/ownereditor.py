#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2010       Nick Hall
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

"""Tools/Database Processing/Edit Database Owner Information"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import copy
from typing import Any

# -------------------------------------------------------------------------
#
# gnome/gtk
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.config import config
from gramps.gen.lib import Researcher
from gramps.gen.utils.config import get_researcher
from gramps.gui.display import display_help
from gramps.gui.widgets import MonitoredEntry
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.dialog import ErrorDialog, QuestionDialog2
from gramps.gui.plug import tool
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gui.glade import Glade

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Edit_Database_Owner_Information", "manual")

# -------------------------------------------------------------------------
#
# constants
#
# -------------------------------------------------------------------------
config_keys = (
    "researcher.researcher-name",
    "researcher.researcher-addr",
    "researcher.researcher-locality",
    "researcher.researcher-city",
    "researcher.researcher-state",
    "researcher.researcher-country",
    "researcher.researcher-postal",
    "researcher.researcher-phone",
    "researcher.researcher-email",
)


# -------------------------------------------------------------------------
#
# OwnerEditor
#
# -------------------------------------------------------------------------
class OwnerEditor(tool.Tool, ManagedWindow):
    """
    Allow editing database owner information.

    Provides a possibility to directly verify and edit the owner data of the
    current database. It also allows copying data from/to the preferences.
    """

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Capture this tree's owner and edit a detached researcher draft."""
        self.dbstate = dbstate
        self._db_signal = None
        self._apply_uncertain = False
        self._prefs_busy = False
        self._retire_requested = False
        uistate = user.uistate
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        tool.Tool.__init__(self, dbstate, options_class, name)
        self._db_path = self.db.get_save_path()
        original = self.db.get_researcher()
        self._owner_baseline = copy.deepcopy(original.serialize())
        self.owner: Researcher | None = Researcher(original)
        self.display()
        self._db_signal = dbstate.connect("database-changed", self.cb_tree_changed)

    def display(self) -> None:
        """Bind the original nine controls and separate tree/preference actions."""
        if self.owner is None:
            return
        # get the main window from glade
        topDialog = Glade()

        # set gramps style title for the window
        window = topDialog.toplevel
        self.set_window(
            window, topDialog.get_object("title"), _("Database Owner Editor")
        )
        self.setup_configs("interface.ownereditor", 500, 400)

        # move help button to the left side
        action_area = topDialog.get_object("action_area")
        help_button = topDialog.get_object("help_button")
        action_area.set_child_secondary(help_button, True)

        # connect signals
        topDialog.connect_signals(
            {
                "on_ok_button_clicked": self.cb_ok_button_clicked,
                "on_cancel_button_clicked": self.close,
                "on_help_button_clicked": self.cb_help_button_clicked,
                "on_copy_clicked": self.cb_copy_clicked,
            }
        )

        self.entries = []
        entry = [
            ("name", self.owner.set_name, self.owner.get_name),
            ("address", self.owner.set_address, self.owner.get_address),
            ("locality", self.owner.set_locality, self.owner.get_locality),
            ("city", self.owner.set_city, self.owner.get_city),
            ("state", self.owner.set_state, self.owner.get_state),
            ("country", self.owner.set_country, self.owner.get_country),
            ("zip", self.owner.set_postal_code, self.owner.get_postal_code),
            ("phone", self.owner.set_phone, self.owner.get_phone),
            ("email", self.owner.set_email, self.owner.get_email),
        ]

        for name, set_fn, get_fn in entry:
            self.entries.append(
                MonitoredEntry(
                    topDialog.get_object(name), set_fn, get_fn, self.db.readonly
                )
            )
        self._setters = [set_fn for name, set_fn, get_fn in entry]
        self.ok_button = topDialog.get_object("ok_button")
        self.copy_from_preferences = topDialog.get_object("copy_from_preferences_to_db")
        self.copy_to_preferences = topDialog.get_object("copy_from_db_to_preferences")
        self.ok_button.set_sensitive(not self.db.readonly)
        self.copy_from_preferences.set_sensitive(not self.db.readonly)
        self.status = Gtk.Label(
            label=_(
                "OK applies this draft to the current tree. Cancel discards it. Copy to Preferences is a separate application-wide change."
            )
        )
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_xalign(0)
        content = topDialog.get_object("vbox2")
        content.pack_start(self.status, False, False, 6)
        content.reorder_child(self.status, 1)
        # ok, let's see what we've done
        self.show()

    def _current(self, writable: bool = False) -> bool:
        """Require the original open tree and its current write permission."""
        try:
            return (
                self.opened
                and not self._retire_requested
                and self.dbstate.db is self.db
                and self.db.is_open()
                and self.db.get_save_path() == self._db_path
                and (not writable or not self.db.readonly)
            )
        except Exception:
            return False

    def cb_tree_changed(self, *args: Any) -> None:
        """Retire private drafts when their originating tree changes."""
        self.close()

    def cb_ok_button_clicked(self, obj: Gtk.Widget) -> None:
        """Apply only a fresh writable-tree draft through the native metadata API."""
        if self._prefs_busy or self._apply_uncertain:
            return
        if self.owner is None or not self._current(writable=True):
            ErrorDialog(
                _("Cannot update database owner"),
                _(
                    "The original tree is no longer available for editing. The draft has not been applied."
                ),
                parent=self.window,
            )
            return
        try:
            current = copy.deepcopy(self.db.get_researcher().serialize())
            if current != self._owner_baseline:
                ErrorDialog(
                    _("Database owner changed"),
                    _(
                        "The owner information has changed since this editor opened. Reopen the editor to read the current owner before applying changes."
                    ),
                    parent=self.window,
                )
                return
            candidate = Researcher(self.owner)
            intended = copy.deepcopy(candidate.serialize())
        except Exception:
            ErrorDialog(
                _("Cannot read database owner"),
                _(
                    "The owner could not be read completely. The draft remains open for an explicit retry."
                ),
                parent=self.window,
            )
            return
        try:
            self.db.set_researcher(candidate)
        except Exception:
            try:
                actual = self.db.get_researcher().serialize()
            except Exception:
                actual = None
            if actual == intended:
                self._owner_baseline = intended
                self._apply_uncertain = True
                self.ok_button.set_sensitive(False)
                self.status.set_text(
                    _(
                        "The tree owner matches the draft, but the backend reported an error. The change will not be applied again; close this editor and inspect the tree owner."
                    )
                )
            elif actual == self._owner_baseline:
                self.status.set_text(
                    _(
                        "The backend could not apply the owner information. The original owner is unchanged and the draft remains open; choose OK for an explicit retry."
                    )
                )
            else:
                self._apply_uncertain = True
                self.ok_button.set_sensitive(False)
                self.status.set_text(
                    _(
                        "The backend reported an error and the owner outcome is uncertain. The draft remains available, but another application is blocked. Reopen the editor to inspect the current tree owner."
                    )
                )
            return
        self.close()

    def cb_help_button_clicked(self, obj: Gtk.Widget) -> None:
        """Display the relevant portion of Gramps manual"""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC, parent=self.window)

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Retain the native tool's window-menu names."""
        return (_("Main window"), _("Edit database owner information"))

    def cb_copy_clicked(self, button: Gtk.Button) -> None:
        """Copy editable fields into the draft or explicitly save global preferences."""
        if self._prefs_busy or not self._current():
            return
        if button.props.name == "copy_from_preferences_to_db":
            if not self._current(writable=True):
                return
            try:
                values = get_researcher().get()
            except Exception:
                ErrorDialog(
                    _("Cannot read owner preferences"),
                    _(
                        "The application preferences could not be read. The draft is unchanged."
                    ),
                    parent=self.window,
                )
                return
            for setter, value in zip(self._setters, values):
                setter(value)
            for entry in self.entries:
                entry.update()
            self.status.set_text(
                _(
                    "Preferences were copied into this draft. Choose OK to apply them to this tree, or Cancel to discard the draft."
                )
            )
        elif button.props.name == "copy_from_db_to_preferences":
            self.copy_preferences()

    def copy_preferences(self) -> None:
        """Save the nine captured draft fields separately with bounded rollback."""
        if self.owner is None:
            return
        try:
            before = tuple(config.get(key) for key in config_keys)
            values = tuple(self.owner.get())
        except Exception:
            ErrorDialog(
                _("Cannot read owner preferences"),
                _("The draft remains unchanged."),
                parent=self.window,
            )
            return
        if not QuestionDialog2(
            _("Copy draft to Preferences?"),
            _(
                "Replace my application-wide researcher name and contact fields with this draft and save Preferences? This affects defaults for other trees. Cancel in Database Owner Editor will not undo this separate change."
            ),
            _("Copy and Save"),
            _("Keep Preferences"),
            parent=self.window,
        ).run():
            return
        if not self._current():
            return
        try:
            if (
                tuple(config.get(key) for key in config_keys) != before
                or tuple(self.owner.get()) != values
            ):
                ErrorDialog(
                    _("Owner information changed"),
                    _(
                        "The draft or Preferences changed while the decision was open. Review the current fields and choose Copy again."
                    ),
                    parent=self.window,
                )
                return
        except Exception:
            ErrorDialog(
                _("Cannot read owner preferences"),
                _("Preferences have not been copied."),
                parent=self.window,
            )
            return
        self._prefs_busy = True
        try:
            for key, value in zip(config_keys, values):
                if not self._current():
                    raise OSError("Owner editor retired during preference copy")
                config.set(key, value)
            if not self._current():
                raise OSError("Owner editor retired before preference save")
            if not config.save_with_result():
                raise OSError("Owner preferences were not saved")
        except Exception:
            restored = True
            for key, original, proposed in zip(config_keys, before, values):
                try:
                    current = config.get(key)
                    if current == proposed:
                        try:
                            config.set(key, original)
                        except Exception:
                            # A notification may fail after the original value is restored.
                            pass
                    if config.get(key) != original:
                        restored = False
                except Exception:
                    restored = False
            message = _(
                "Preferences could not be saved. The owner draft remains available for an explicit copy retry."
            )
            if restored:
                message += "\n" + _(
                    "The previous researcher fields were restored in this session."
                )
            else:
                message += "\n" + _(
                    "Some researcher fields could not be restored or changed independently. Review Preferences before retrying or closing this editor."
                )
            if self.opened:
                self.status.set_text(message)
        else:
            if self.opened:
                self.status.set_text(
                    _(
                        "Application-wide researcher Preferences were copied and saved. The tree owner is unchanged until I choose OK. Cancel discards only the tree draft."
                    )
                )
        finally:
            self._prefs_busy = False
            if self._retire_requested:
                self.close()

    def close(self, *args: Any) -> None:
        """Disconnect the original tree and release private draft fields."""
        if not self.opened:
            return
        if self._prefs_busy:
            # Do not let window-size persistence save a partially copied profile.
            self._retire_requested = True
            return
        if self._db_signal is not None:
            self.dbstate.disconnect(self._db_signal)
            self._db_signal = None
        try:
            super().close(*args)
        finally:
            self.entries.clear()
            self._setters.clear()
            self.owner = None
            self._owner_baseline = None


# -------------------------------------------------------------------------
#
# OwnerEditorOptions (None at the moment)
#
# -------------------------------------------------------------------------
class OwnerEditorOptions(tool.ToolOptions):
    """Defines options and provides handling interface."""

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)
