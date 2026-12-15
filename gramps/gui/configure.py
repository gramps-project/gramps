#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Raphael Ackermann
# Copyright (C) 2010       Benny Malengier
# Copyright (C) 2010,2025  Nick Hall
# Copyright (C) 2012       Doug Blank <doug.blank@gmail.com>
# Copyright (C) 2015-      Serge Noiraud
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
import random
import os
import re
import logging
from copy import copy, deepcopy
from typing import Any
from collections import abc

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GObject
from gi.repository import Gdk
from gi.repository import GdkPixbuf
from gi.repository import Gtk
from gi.repository import Pango

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.errors import UnavailableError, ValidationError
from gramps.gen.fs.credentials import LEGACY_KEY, STORE_KEY, store_access_code
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.const import USER_DATA, URL_WIKISTRING, URL_MANUAL_PAGE
from gramps.gen.datehandler import get_date_formats
from gramps.gen.db.generic import DbGeneric
from gramps.gen.display.name import displayer as _nd
from gramps.gen.display.name import NameDisplayError
from gramps.gen.display.place import displayer as _pd
from gramps.gen.utils.alive import update_constants
from gramps.gen.utils.file import media_path
from gramps.gen.utils.place import coord_formats, coord_formats_desc
from gramps.gen.utils.keyword import (
    get_keywords,
    get_translations,
    get_translation_from_keyword,
    get_keyword_from_translation,
)
from gramps.gen.lib import Date, FamilyRelType
from gramps.gen.lib import Name, Surname, NameOriginType
from .managedwindow import ManagedWindow
from .workspace import SectionNotebook, SectionSearch
from .fieldhelp import set_control_help
from .preferencesreset import PreferenceResetDesk
from .hintscreening import screening_settings
from .widgets import MarkupLabel, BasicLabel
from .dialog import ErrorDialog, OkDialog
from .editors.editplaceformat import EditPlaceFormat
from .display import display_help
from gramps.gen.plug.utils import available_updates
from .plug import PluginWindows

# from gramps.gen.errors import WindowActiveError
from .spell import HAVE_GSPELL
from gramps.gen.constfunc import win

_ = glocale.translation.gettext

LOG = logging.getLogger(__name__)
from gramps.gen.utils.symbols import Symbols
from gramps.gen.constfunc import get_env_var

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------

_surname_styles = [
    _("Father's surname"),
    _("None"),
    _("Combination of mother's and father's surname"),
    _("Icelandic style"),
]

# column numbers for the 'name format' model
COL_NUM = 0
COL_NAME = 1
COL_FMT = 2
COL_EXPL = 3

WIKI_HELP_PAGE = URL_MANUAL_PAGE + "_-_Settings"
WIKI_HELP_SEC = _("Preferences")

SYMBOL_RESET_VALUES = {
    "utf8.birth-symbol": "*",
    "utf8.baptism-symbol": "~",
    "utf8.marriage-symbol": "oo",
    "utf8.engaged-symbol": "o",
    "utf8.divorce-symbol": "o|o",
    "utf8.partner-symbol": "o-o",
    "utf8.dead-symbol": "+",
    "utf8.buried-symbol": "[]",
    "utf8.cremated-symbol": "⚱",
    "utf8.killed-symbol": "x",
}


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
class DisplayNameEditor(ManagedWindow):
    def __init__(self, uistate, dbstate, track, dialog):
        # Assumes that there are two methods: dialog.name_changed_check(),
        # and dialog._build_custom_name_ui()
        ManagedWindow.__init__(self, uistate, track, DisplayNameEditor)
        self.dialog = dialog
        self.dbstate = dbstate
        self.set_window(
            Gtk.Dialog(title=_("Display Name Editor")),
            None,
            _("Display Name Editor"),
            None,
        )
        self.window.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.setup_configs("interface.displaynameeditor", 820, 550)
        self.dialog._format_window = self.window
        grid = self.dialog._build_custom_name_ui()
        label = Gtk.Label(
            label=_(
                """The following keywords are replaced with the appropriate name parts:<tt>
  <b>Given</b>   - given name (first name)     <b>Surname</b>  - surnames (with prefix and connectors)
  <b>Title</b>   - title (Dr., Mrs.)           <b>Suffix</b>   - suffix (Jr., Sr.)
  <b>Call</b>    - call name                   <b>Nickname</b> - nick name
  <b>Initials</b>- first letters of given      <b>Common</b>   - nick name, call, or first of given
  <b>Prefix</b>  - all prefixes (von, de)
Surnames:
  <b>Rest</b>      - non primary surnames    <b>Notpatronymic</b>- all surnames, except pa/matronymic &amp; primary
  <b>Familynick</b>- family nick name        <b>Rawsurnames</b>  - surnames (no prefixes and connectors)
  <b>Primary, Primary[pre] or [sur] or [con]</b>- full primary surname, prefix, surname only, connector
  <b>Patronymic, or [pre] or [sur] or [con]</b> - full pa/matronymic surname, prefix, surname only, connector
</tt>
UPPERCASE keyword forces uppercase. Extra parentheses, commas are removed. Other text appears literally.

<b>Example</b>: Dr. Edwin Jose von der Smith and Weston Wilson Sr ("Ed") - Underhills
     <i>Edwin Jose</i>: Given, <i>von der</i>: Prefix, <i>Smith</i> and <i>Weston</i>: Primary, <i>and</i>: [con], <i>Wilson</i>: Patronymic,
     <i>Dr.</i>: Title, <i>Sr</i>: Suffix, <i>Ed</i>: Nickname, <i>Underhills</i>: Familynick, <i>Jose</i>: Call.
"""
            )
        )
        label.set_use_markup(True)
        self.window.vbox.pack_start(label, False, True, 0)
        self.window.vbox.pack_start(grid, True, True, 0)
        self.window.connect("response", self.close)
        self.window.connect("destroy", self.cb_retire)
        self.show()

    def close(self, *obj: Any) -> None:
        """Discard unfinished inline drafts before notifying accepted changes."""
        if hasattr(self, "opened") and not self.opened:
            return
        current = self.dialog._name_format_owner_current()
        self.dialog._retire_name_format_editor()
        if current:
            self.dialog.name_changed_check()
        ManagedWindow.close(self, *obj)

    def build_menu_names(self, obj):
        return (_(" Name Editor"), None)

    def cb_retire(self, widget: Gtk.Widget) -> None:
        """Release the inline draft if the window is destroyed by its owner."""
        self.dialog._retire_name_format_editor()


# -------------------------------------------------------------------------
#
# ConfigureDialog
#
# -------------------------------------------------------------------------


class ConfigureDialog(ManagedWindow):
    """
    Base class for configuration dialogs. They provide a Notebook, to which
    pages are added with configuration options, and a Cancel and Save button.
    On save, a config file on which the dialog works, is saved to disk, and
    a callback called.
    """

    def __init__(
        self,
        uistate,
        dbstate,
        configure_page_funcs,
        configobj,
        configmanager,
        dialogtitle=_("Preferences"),
        on_close=None,
        reset_preview: bool = False,
        persist_on_close: bool = False,
        persistence_owner: object | None = None,
    ):
        """
        Set up a configuration dialog
        :param uistate: a DisplayState instance
        :param dbstate: a DbState instance
        :param configure_page_funcs: a list of function that return a tuple
            (str, Gtk.Widget). The string is used as label for the
            configuration page, and the widget as the content of the
            configuration page
        :param configobj: the unique object that is configured, it must be
            identifiable (id(configobj)). If the configure dialog of the
            configobj is already open, a WindowActiveError will be
            raised. Grab this exception in the calling method
        :param configmanager: a configmanager object. Several convenience
            methods are present in ConfigureDialog to set up widgets that
            write changes directly via this configmanager.
        :param dialogtitle: the title of the configuration dialog
        :param on_close: callback that is called on close
        """
        self.dbstate = dbstate
        self.__config = configmanager
        self.__persist_on_close = persist_on_close
        self.__persistence_owner = persistence_owner
        self.__closing = False
        self.__close_notified = False
        self.__saved_snapshots: dict[int, object] = {}
        ManagedWindow.__init__(self, uistate, [], configobj)
        self.set_window(Gtk.Dialog(title=dialogtitle), None, dialogtitle, None)
        self.window.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.panel = Gtk.Notebook()
        self.panel.set_scrollable(True)
        SectionNotebook(self.panel)
        self.window.vbox.pack_start(
            SectionSearch(self.panel, dialogtitle), False, False, 0
        )
        self.window.vbox.pack_start(self.panel, True, True, 0)
        self.__save_notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.__save_notice.set_border_width(8)
        self.__save_message = Gtk.Label(xalign=0)
        self.__save_message.set_line_wrap(True)
        self.__save_notice.pack_start(self.__save_message, False, False, 0)
        save_actions = Gtk.Box(spacing=8)
        retry = Gtk.Button(label=_("Retry saving settings"))
        retry.connect("clicked", self.cb_retry_configuration_save)
        save_actions.pack_start(retry, False, False, 0)
        keep_session = Gtk.Button(label=_("Close with session settings"))
        keep_session.connect("clicked", self.cb_close_session_settings)
        save_actions.pack_start(keep_session, False, False, 0)
        self.__save_notice.pack_start(save_actions, False, False, 0)
        self.__save_notice.set_no_show_all(True)
        self.window.vbox.pack_start(self.__save_notice, False, False, 0)
        self.__on_close = on_close
        self.window.connect("response", self.done)
        if not config.get("behavior.immediate-warn"):
            self.window.set_tooltip_text(_("Any changes are saved immediately"))

        self._preference_reset = (
            PreferenceResetDesk(self, configmanager) if reset_preview else None
        )
        if self._preference_reset is not None:
            self.window.vbox.pack_start(self._preference_reset.button, False, False, 8)
        self.__setup_pages(configure_page_funcs)
        if self._preference_reset is not None:
            self._preference_reset.cb_switch_page(
                self.panel, self.panel.get_nth_page(0), 0
            )

        self.show()

    def __setup_pages(self, configure_page_funcs):
        """
        This method builds the notebook pages in the panel
        """
        if isinstance(configure_page_funcs, abc.Callable):
            pages = configure_page_funcs()
        else:
            pages = configure_page_funcs
        for func in pages:
            if self._preference_reset is not None:
                self._preference_reset.begin_page()
            labeltitle, widget = func(self)
            if config.get("interface.modern-workspace") and isinstance(
                widget, Gtk.ScrolledWindow
            ):
                horizontal, vertical = widget.get_policy()
                if horizontal == Gtk.PolicyType.NEVER:
                    widget.set_policy(Gtk.PolicyType.AUTOMATIC, vertical)
            self.panel.append_page(widget, MarkupLabel(labeltitle))
            if self._preference_reset is not None:
                self._preference_reset.finish_page(widget)

    def register_reset_choice(
        self,
        widget: Gtk.ComboBox,
        label: str,
        key: str,
        values: tuple[object, ...],
        text_column: int = 0,
    ) -> None:
        """Register the exact stored meanings of a supported native combo."""
        if self._preference_reset is not None:
            self._preference_reset.register_choice(
                widget, key, label, values, text_column
            )

    def register_reset_entry(
        self,
        widget: Gtk.Entry,
        label: str,
        key: str,
        manager: object,
    ) -> None:
        """Register safe text/integer entries without discarding unfinished input."""
        desk = self._preference_reset
        if desk is None or manager is not self.__config or not manager.has_default(key):
            return
        default = manager.get_default(key)

        def read() -> object:
            """Read the original entry's typed value; retain invalid drafts."""
            if type(default) is int:
                try:
                    return int(widget.get_text())
                except ValueError:
                    return None
            return widget.get_text()

        desk.register(
            widget,
            key,
            label,
            read,
            lambda value: widget.set_text(str(value)),
            lambda value: type(value) is type(default),
            token=widget.get_text,
        )

    def add_setting_help(
        self,
        widget: Gtk.Widget,
        label: str,
        setting: str,
        manager: object,
    ) -> None:
        """Expose setting scope and existing tooltip without inspecting its value."""
        scope = (
            _("Application preferences")
            if manager is config
            else _("View or add-on configuration")
        )
        description = widget.get_tooltip_text() or _(
            "This control changes its existing configuration setting through the "
            "native dialog. The dialog's current saving rules and callbacks apply. "
            "Opening this explanation does not change or reset the setting."
        )
        set_control_help(
            widget, label or _("Configuration field"), description, scope, setting
        )

    def done(self, obj, value):
        if value == Gtk.ResponseType.HELP:
            return
        self.close()

    def _save_size(self) -> None:
        """Retain geometry without a second unreported save after confirmed persistence."""
        if not self.__persist_on_close:
            ManagedWindow._save_size(self)
        elif self.width_key is not None and self.height_key is not None:
            width, height = self.window.get_size()
            config.set(self.width_key, width)
            config.set(self.height_key, height)

    def _finish_configuration_close(self, save_callback_changes: bool = True) -> None:
        """Notify the native owner once, then close through ManagedWindow."""
        if not self.__close_notified and self.__on_close is not None:
            self.__on_close()
            self.__close_notified = True
        if self.__persist_on_close and save_callback_changes:
            # Third-party native close hooks may change settings. Save those
            # changes before closing, without replaying the hook on retry.
            managers = [self.__config]
            if self.__config is not config:
                managers.append(config)
            for manager in managers:
                actual_manager = getattr(manager, "CONFIGMAN", manager)
                snapshot = deepcopy(actual_manager.data)
                if self.__saved_snapshots.get(id(manager)) != snapshot:
                    if not manager.save_with_result():
                        self._show_save_failure(
                            _(
                                "The native close callback finished, but its settings "
                                "could not be saved. Current controls remain open. "
                                "Retry saving without repeating that callback, or "
                                "close with session settings."
                            )
                        )
                        return
                    self.__saved_snapshots[id(manager)] = snapshot
        ManagedWindow.close(self)

    def close(self, *args: object) -> bool:
        """Save the exact manager or retain its live controls for deliberate retry."""
        if self.__closing or not getattr(self, "opened", False):
            return True
        self.__closing = True
        try:
            if not self.__persist_on_close:
                self._finish_configuration_close()
                return True
            owner = self.__persistence_owner
            if (
                owner is not None
                and getattr(owner, "_config", None) is not self.__config
            ):
                self._show_save_failure(
                    _(
                        "The configuration owner changed. These session settings were "
                        "not saved to a different owner. Close this window and reopen "
                        "the current owner's configuration."
                    )
                )
                return True
            self._save_position(save_config=False)
            self._save_size()
            managers = [
                (
                    self.__config,
                    (
                        _("Application preferences")
                        if self.__config is config
                        else _("View configuration")
                    ),
                )
            ]
            if self.__config is not config:
                managers.append(
                    (config, _("Application preferences and window placement"))
                )
            failed = []
            for manager, label in managers:
                actual_manager = getattr(manager, "CONFIGMAN", manager)
                try:
                    snapshot = deepcopy(actual_manager.data)
                    if self.__saved_snapshots.get(id(manager)) == snapshot:
                        continue
                    if manager.save_with_result():
                        self.__saved_snapshots[id(manager)] = snapshot
                    else:
                        failed.append(label)
                except Exception:
                    LOG.warning("Could not save native configuration (%s)", label)
                    failed.append(label)
            if failed:
                self._show_save_failure(
                    _(
                        "Could not confirm a saved file for: %(scope)s. "
                        "Current controls and session settings are retained. "
                        "Retry saving without replaying setting changes, or close "
                        "with session settings. Previously confirmed saves remain saved."
                    )
                    % {"scope": ", ".join(failed)}
                )
                return True
            self._finish_configuration_close()
        except Exception:
            LOG.exception("Could not finish the native configuration close workflow")
            self._show_save_failure(
                _(
                    "The native close workflow could not finish. Current controls "
                    "remain open. Retry saving, or close with session settings."
                )
            )
        finally:
            self.__closing = False
        return True

    def _show_save_failure(self, message: str) -> None:
        """Keep persistence failure visible in the existing native owner window."""
        self.__save_message.set_text(message)
        self.__save_notice.set_no_show_all(False)
        self.__save_notice.show_all()

    def cb_retry_configuration_save(self, button: Gtk.Button) -> None:
        """Retry persistence alone, retaining controls and native setting callbacks."""
        self.close()

    def cb_close_session_settings(self, button: Gtk.Button) -> None:
        """Deliberately close after failure without pretending session values were saved."""
        if self.__closing or not getattr(self, "opened", False):
            return
        self.__closing = True
        try:
            self._finish_configuration_close(save_callback_changes=False)
        except Exception:
            LOG.exception("Could not close native configuration with session settings")
            self._show_save_failure(_("The native close workflow could not finish."))
        finally:
            self.__closing = False

    def select_gramplet(self, gramplet: object) -> bool:
        """Focus an exact existing options page without replacing its controls."""
        for index in range(self.panel.get_n_pages()):
            page = self.panel.get_nth_page(index)
            if getattr(page, "_gramps_config_gramplet", None) is gramplet:
                self.panel.set_current_page(index)
                page.child_focus(Gtk.DirectionType.TAB_FORWARD)
                return True
        return False

    def update_int_entry(self, obj, constant):
        """
        :param obj: an object with get_text method that should contain an
            integer
        :param constant: the config setting to which the integer value must be
            saved
        """
        try:
            self.__config.set(constant, int(obj.get_text()))
        except:
            print("WARNING: ignoring invalid value for '%s'" % constant)

    def update_markup_entry(self, obj, constant):
        """
        :param obj: an object with get_text method
        :param constant: the config setting to which the text value must be
            saved
        """
        try:
            obj.get_text() % "test_markup"
        except TypeError:
            print("WARNING: ignoring invalid value for '%s'" % constant)
            ErrorDialog(
                _("Invalid or incomplete format definition."),
                obj.get_text(),
                parent=self.window,
            )
            obj.set_text("<b>%s</b>")
        except ValueError:
            print("WARNING: ignoring invalid value for '%s'" % constant)
            ErrorDialog(
                _("Invalid or incomplete format definition."),
                obj.get_text(),
                parent=self.window,
            )
            obj.set_text("<b>%s</b>")

        self.__config.set(constant, obj.get_text())

    def update_entry(self, obj, constant):
        """
        :param obj: an object with get_text method
        :param constant: the config setting to which the text value must be
            saved
        """
        self.__config.set(constant, obj.get_text())

    def update_color(self, obj, pspec, constant, color_hex_label):
        """
        Called on changing some color.
        Either on programmatically color change.
        """
        rgba = obj.get_rgba()
        hexval = "#%02x%02x%02x" % (
            int(rgba.red * 255),
            int(rgba.green * 255),
            int(rgba.blue * 255),
        )
        color_hex_label.set_text(hexval)
        colors = self.__config.get(constant)
        if isinstance(colors, list):
            colors = list(colors)
            scheme = self.__config.get("colors.scheme")
            colors[scheme] = hexval
            self.__config.set(constant, colors)
        else:
            self.__config.set(constant, hexval)

    def update_checkbox(self, obj, constant, config=None):
        """
        :param obj: the CheckButton object
        :param constant: the config setting to which the value must be saved
        """
        if not config:
            config = self.__config
        config.set(constant, obj.get_active())

    def update_radiobox(self, obj, constant):
        """
        :param obj: the RadioButton object
        :param constant: the config setting to which the value must be saved
        """
        self.__config.set(constant, obj.get_active())

    def update_combo(self, obj, constant):
        """
        :param obj: the ComboBox object
        :param constant: the config setting to which the value must be saved
        """
        self.__config.set(constant, obj.get_active())

    def update_slider(self, obj, constant):
        """
        :param obj: the HScale object
        :param constant: the config setting to which the value must be saved
        """
        self.__config.set(constant, int(obj.get_value()))

    def update_spinner(self, obj, constant):
        """
        :param obj: the SpinButton object
        :param constant: the config setting to which the value must be saved
        """
        self.__config.set(constant, int(obj.get_value()))

    def add_checkbox(
        self,
        grid,
        label,
        index,
        constant,
        start=1,
        stop=9,
        config=None,
        extra_callback=None,
        tooltip="",
    ):
        """
        Adds checkbox option with tooltip.
        """
        if not config:
            config = self.__config
        checkbox = Gtk.CheckButton(label=label)
        checkbox.set_active(config.get(constant))
        checkbox.connect("toggled", self.update_checkbox, constant, config)
        if extra_callback:
            checkbox.connect("toggled", extra_callback)
        if tooltip:
            checkbox.set_tooltip_text(tooltip)
        self.add_setting_help(checkbox, label, constant, config)
        grid.attach(checkbox, start, index, stop - start, 1)
        if self._preference_reset is not None and config is self.__config:
            self._preference_reset.register(
                checkbox,
                constant,
                label,
                checkbox.get_active,
                checkbox.set_active,
                lambda value: type(value) is bool,
                lambda value: _("On") if value else _("Off"),
            )
        return checkbox

    def add_radiobox(self, grid, label, index, constant, group, column, config=None):
        """
        Adds radiobox option.
        """
        if not config:
            config = self.__config
        radiobox = Gtk.RadioButton.new_with_mnemonic_from_widget(group, label)
        if config.get(constant):
            radiobox.set_active(True)
        radiobox.connect("toggled", self.update_radiobox, constant)
        self.add_setting_help(radiobox, label, constant, config)
        grid.attach(radiobox, column, index, 1, 1)
        return radiobox

    def add_text(
        self,
        grid,
        label,
        index,
        config=None,
        line_wrap=True,
        start=1,
        stop=9,
        justify=Gtk.Justification.LEFT,
        align=Gtk.Align.START,
        bold=False,
    ):
        """
        Adds text with specified parameters.
        """
        if not config:
            config = self.__config
        text = Gtk.Label()
        text.set_line_wrap(line_wrap)
        text.set_halign(Gtk.Align.START)
        if bold:
            text.set_markup("<b>%s</b>" % label)
        else:
            text.set_text(label)
        text.set_halign(align)
        text.set_justify(justify)
        grid.attach(text, start, index, stop - start, 1)
        return text

    def add_button(
        self, grid, label, index, constant, extra_callback=None, config=None
    ):
        if not config:
            config = self.__config
        button = Gtk.Button(label=label)
        button.connect("clicked", extra_callback)
        grid.attach(button, 1, index, 1, 1)
        return button

    def add_path_box(
        self, grid, label, index, entry, path, callback_label, callback_sel, config=None
    ):
        """
        Add an entry to give in path and a select button to open a dialog.
        Changing entry calls callback_label
        Clicking open button call callback_sel
        """
        if not config:
            config = self.__config
        lwidget = BasicLabel(_("%s: ") % label)  # needed for French
        hbox = Gtk.Box()
        if path:
            entry.set_text(path)
        entry.connect("changed", callback_label)
        btn = Gtk.Button()
        btn.connect("clicked", callback_sel)
        image = Gtk.Image()
        image.set_from_icon_name("document-open", Gtk.IconSize.BUTTON)
        image.show()
        btn.add(image)
        hbox.pack_start(entry, True, True, 0)
        hbox.pack_start(btn, False, False, 0)
        hbox.set_hexpand(True)
        grid.attach(lwidget, 1, index, 1, 1)
        grid.attach(hbox, 2, index, 1, 1)

    def add_entry(
        self,
        grid,
        label,
        index,
        constant,
        callback=None,
        config=None,
        col_attach=0,
        localized_config=True,
    ):
        """
        Adds entry field.
        """
        if not config:
            config = self.__config
        if not callback:
            callback = self.update_entry
        if label:
            lwidget = BasicLabel(_("%s: ") % label)  # Translators: for French
        entry = Gtk.Entry()
        if localized_config:
            entry.set_text(config.get(constant))
        else:  # it needs localizing
            entry.set_text(_(config.get(constant)))
        entry.connect("changed", callback, constant)
        entry.set_hexpand(True)
        self.add_setting_help(entry, label, constant, config)
        if label:
            grid.attach(lwidget, col_attach, index, 1, 1)
            grid.attach(entry, col_attach + 1, index, 1, 1)
        else:
            grid.attach(entry, col_attach, index, 1, 1)
        self.register_reset_entry(entry, label, constant, config)
        return entry

    def add_pos_int_entry(
        self,
        grid,
        label,
        index,
        constant,
        callback=None,
        config=None,
        col_attach=1,
        helptext="",
    ):
        """
        Adds entry field for positive integers.
        """
        if not config:
            config = self.__config
        lwidget = BasicLabel(_("%s: ") % label)  # needed for French
        entry = Gtk.Entry()
        entry.set_text(str(config.get(constant)))
        entry.set_tooltip_markup(helptext)
        entry.set_hexpand(True)
        if callback:
            entry.connect("changed", callback, constant)
        self.add_setting_help(entry, label, constant, config)
        grid.attach(lwidget, col_attach, index, 1, 1)
        grid.attach(entry, col_attach + 1, index, 1, 1)
        self.register_reset_entry(entry, label, constant, config)

    def add_color(self, grid, label, index, constant, config=None, col=0):
        """
        Add color chooser widget with label and hex value to the grid.
        """
        if not config:
            config = self.__config
        lwidget = BasicLabel(_("%s: ") % label)  # needed for French
        colors = config.get(constant)
        if isinstance(colors, list):
            scheme = config.get("colors.scheme")
            hexval = colors[scheme]
        else:
            hexval = colors
        rgba = Gdk.RGBA()
        rgba.parse(hexval)
        entry = Gtk.ColorButton.new_with_rgba(rgba)
        color_hex_label = BasicLabel(hexval)
        color_hex_label.set_hexpand(True)
        entry.connect("notify::color", self.update_color, constant, color_hex_label)
        self.add_setting_help(entry, label, constant, config)
        grid.attach(lwidget, col, index, 1, 1)
        grid.attach(entry, col + 1, index, 1, 1)
        grid.attach(color_hex_label, col + 2, index, 1, 1)
        return entry

    def add_combo(
        self,
        grid,
        label,
        index,
        constant,
        opts,
        callback=None,
        config=None,
        valueactive=False,
        setactive=None,
        reset_values: tuple[object, ...] | None = None,
    ):
        """
        A drop-down list allowing selection from a number of fixed options.
        :param opts: A list of options.  Each option is a tuple containing an
        integer code and a textual description.
        If valueactive = True, the constant stores the value, not the position
        in the list
        """
        if not config:
            config = self.__config
        if not callback:
            callback = self.update_combo
        lwidget = BasicLabel(_("%s: ") % label)  # needed for French
        store = Gtk.ListStore(int, str)
        for item in opts:
            store.append(item)
        combo = Gtk.ComboBox(model=store)
        cell = Gtk.CellRendererText()
        combo.pack_start(cell, True)
        combo.add_attribute(cell, "text", 1)
        if valueactive:
            val = config.get(constant)
            pos = 0
            for nr, item in enumerate(opts):
                if item[-1] == val:
                    pos = nr
                    break
            combo.set_active(pos)
        else:
            if setactive is None:
                combo.set_active(config.get(constant))
            else:
                combo.set_active(setactive)
        combo.connect("changed", callback, constant)
        combo.set_hexpand(True)
        self.add_setting_help(combo, label, constant, config)
        grid.attach(lwidget, 1, index, 1, 1)
        grid.attach(combo, 2, index, 1, 1)
        if config is self.__config:
            if reset_values is not None:
                self.register_reset_choice(combo, label, constant, reset_values, 1)
            elif (
                not valueactive and setactive is None and callback == self.update_combo
            ):
                self.register_reset_choice(
                    combo,
                    label,
                    constant,
                    tuple(range(len(opts))),
                    1,
                )
        return combo

    def add_slider(
        self, grid, label, index, constant, range, callback=None, config=None, width=1
    ):
        """
        Slider allowing the selection of an integer within a specified range.
        :param range: Tuple containing the minimum and maximum allowed values.
        """
        if not config:
            config = self.__config
        if not callback:
            callback = self.update_slider
        lwidget = BasicLabel(_("%s: ") % label)  # needed for French
        adj = Gtk.Adjustment(
            value=config.get(constant),
            lower=range[0],
            upper=range[1],
            step_increment=1,
            page_increment=0,
            page_size=0,
        )
        slider = Gtk.Scale(adjustment=adj)
        slider.set_digits(0)
        slider.set_value_pos(Gtk.PositionType.BOTTOM)
        slider.connect("value-changed", callback, constant)
        self.add_setting_help(slider, label, constant, config)
        grid.attach(lwidget, 1, index, 1, 1)
        grid.attach(slider, 2, index, width, 1)
        if self._preference_reset is not None and config is self.__config:
            self._preference_reset.register(
                slider,
                constant,
                label,
                lambda: int(slider.get_value()),
                slider.set_value,
                lambda value: type(value) is int and range[0] <= value <= range[1],
            )
        return slider

    def add_spinner(
        self,
        grid,
        label,
        index,
        constant,
        range,
        callback=None,
        config=None,
        tooltip=None,
    ):
        """
        Spinner allowing the selection of an integer within a specified range.
        :param range: Tuple containing the minimum and maximum allowed values.
        """
        if not config:
            config = self.__config
        if not callback:
            callback = self.update_spinner
        lwidget = BasicLabel(_("%s: ") % label)  # needed for French
        adj = Gtk.Adjustment(
            value=config.get(constant),
            lower=range[0],
            upper=range[1],
            step_increment=1,
            page_increment=0,
            page_size=0,
        )
        spinner = Gtk.SpinButton(adjustment=adj, climb_rate=0.0, digits=0)
        spinner.connect("value-changed", callback, constant)
        if tooltip:
            lwidget.set_tooltip_text(tooltip)
            spinner.set_tooltip_text(tooltip)
        spinner.set_hexpand(True)
        self.add_setting_help(spinner, label, constant, config)
        grid.attach(lwidget, 1, index, 1, 1)
        grid.attach(spinner, 2, index, 1, 1)
        if self._preference_reset is not None and config is self.__config:
            self._preference_reset.register(
                spinner,
                constant,
                label,
                spinner.get_value_as_int,
                spinner.set_value,
                lambda value: type(value) is int and range[0] <= value <= range[1],
            )
        return spinner


# -------------------------------------------------------------------------
#
# GrampsPreferences
#
# -------------------------------------------------------------------------
class GrampsPreferences(ConfigureDialog):
    _format_db: DbGeneric | None = None
    _format_editor_open = False
    _format_uncertain = False
    _updating_formats = False
    _format_catalogue: list[tuple[Any, ...]]
    _format_preference: int
    fmt_model: Gtk.ListStore
    _format_draft: dict[str, Any] | None = None
    _format_model: Gtk.ListStore
    _format_status: Gtk.Label
    format_list: Gtk.TreeView
    name_column: Gtk.TreeViewColumn
    name_renderer: Gtk.CellRendererText
    insert_button: Gtk.Button
    edit_button: Gtk.Button
    remove_button: Gtk.Button

    PANEL_INTEGRATIONS = "integrations"
    _PANEL_IDS = (
        "data",
        "general",
        "family_tree",
        "import",
        "limits",
        "colors",
        "symbols",
        "id_formats",
        "text",
        "warnings",
        "researcher",
        PANEL_INTEGRATIONS,
        "appearance",
        "research_assistance",
    )

    def __init__(self, uistate, dbstate, initial_panel: str | None = None) -> None:
        page_funcs = (
            self.add_data_panel,
            self.add_general_panel,
            self.add_famtree_panel,
            self.add_import_panel,
            self.add_limits_panel,
            self.add_color_panel,
            self.add_symbols_panel,
            self.add_idformats_panel,
            self.add_text_panel,
            self.add_warnings_panel,
            self.add_researcher_panel,
            self.add_integrations_panel,
            self.add_appearance_panel,
            self.add_research_assistance_panel,
        )
        ConfigureDialog.__init__(
            self,
            uistate,
            dbstate,
            page_funcs,
            GrampsPreferences,
            config,
            on_close=update_constants,
            reset_preview=True,
            persist_on_close=True,
        )
        help_btn = self.window.add_button(_("_Help"), Gtk.ResponseType.HELP)
        help_btn.connect(
            "clicked", lambda x: display_help(WIKI_HELP_PAGE, WIKI_HELP_SEC)
        )
        self.setup_configs("interface.grampspreferences", 700, 450)
        if initial_panel:
            self.select_panel(initial_panel)

    def select_panel(self, panel_name: str) -> None:
        """
        Select a preferences panel by identifier.
        """
        try:
            page_num = self._PANEL_IDS.index(panel_name)
        except ValueError:
            return
        self.panel.set_current_page(page_num)

    def add_appearance_panel(
        self, configdialog: ConfigureDialog
    ) -> tuple[str, Gtk.Grid]:
        """Offer live native workspace presentation without removing legacy views."""
        grid = self.create_grid()
        self.add_text(grid, _("Desktop appearance"), 0, bold=True, start=0, stop=3)
        self.add_checkbox(
            grid,
            _("Use the modern workspace"),
            1,
            "interface.modern-workspace",
            start=0,
            stop=3,
            tooltip=_("Show view headings, command search and modern native styling."),
        )
        self.add_checkbox(
            grid,
            _("Use compact spacing"),
            2,
            "interface.compact-workspace",
            start=0,
            stop=3,
            tooltip=_("Fit more rows and navigation buttons in the modern workspace."),
        )
        self.add_combo(
            grid,
            _("Colour palette"),
            3,
            "interface.workspace-palette",
            [
                (0, _("Follow desktop theme")),
                (1, _("Heritage light")),
                (2, _("Heritage dark")),
                (3, _("High contrast light")),
                (4, _("High contrast dark")),
            ],
        )
        self.add_text(
            grid,
            _(
                "Fonts and high-contrast colours follow your desktop theme. Text scaling "
                "applies to native controls; charts keep their own font options. Existing views, "
                "editor fields, filters, reports and add-ons remain available."
            ),
            5,
            line_wrap=True,
            start=0,
            stop=3,
        )
        text_sizes = [
            (100, _("Desktop default")),
            (125, "125%"),
            (150, "150%"),
            (175, "175%"),
            (200, "200%"),
        ]
        current_scale = config.get("interface.workspace-text-scale")
        if 100 <= current_scale <= 200 and current_scale not in {
            value for value, _title in text_sizes
        }:
            text_sizes.append((current_scale, _("%d%%") % current_scale))
            text_sizes.sort()
        self.add_combo(
            grid,
            _("Text size"),
            4,
            "interface.workspace-text-scale",
            text_sizes,
            callback=self.cb_text_scale,
            setactive=next(
                (
                    index
                    for index, (value, _title) in enumerate(text_sizes)
                    if value == current_scale
                ),
                0,
            ),
            reset_values=tuple(value for value, _title in text_sizes),
        )
        self.add_checkbox(
            grid,
            _("Show the record inspector"),
            6,
            "interface.workspace-inspector",
            start=0,
            stop=3,
            tooltip=_(
                "Follow or pin record details beside native views and Research Widgets."
            ),
        )
        self.add_checkbox(
            grid,
            _("Reduce workspace motion"),
            7,
            "interface.workspace-reduce-motion",
            start=0,
            stop=3,
            tooltip=_(
                "Turn off workspace style transitions without changing GTK settings."
            ),
        )
        self.add_checkbox(
            grid,
            _("Use larger controls"),
            8,
            "interface.workspace-large-controls",
            start=0,
            stop=3,
            tooltip=_(
                "Give buttons, entries and tabs more room for touch or reduced "
                "dexterity. This takes priority over compact spacing."
            ),
        )
        return _("Appearance"), grid

    def cb_text_scale(self, control: Gtk.ComboBox, setting: str) -> None:
        """Save the selected percentage rather than the drop-down row number."""
        selected = control.get_active_iter()
        if selected is not None:
            config.set(setting, int(control.get_model()[selected][0]))

    def create_grid(self):
        """
        Gtk.Grid for config panels (tabs).
        """
        grid = Gtk.Grid()
        grid.set_border_width(12)
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        return grid

    def add_research_assistance_panel(
        self, configdialog: ConfigureDialog
    ) -> tuple[str, Gtk.Grid]:
        """Control local research suggestions without enabling any service."""
        grid = self.create_grid()
        self.add_text(grid, _("Research assistance"), 0, bold=True, start=0, stop=3)
        self.add_text(
            grid,
            _(
                "The Research desk can build a local research plan from what "
                "is recorded in the open tree: missing or uncited births, "
                "deaths and relationships, conflicts and possible duplicates. "
                "Suggestions are leads to investigate in original records. "
                "Nothing is sent to an AI service or any other provider; a "
                "research brief only leaves the program if you copy it yourself."
            ),
            1,
            line_wrap=True,
            start=0,
            stop=3,
        )
        self.add_checkbox(
            grid,
            _("Show the research assistant on the Research desk"),
            2,
            "research-assistant.enabled",
            start=0,
            stop=3,
            tooltip=_(
                "Hide the panel without removing research questions, saved searches or hints."
            ),
        )
        self.add_combo(
            grid,
            _("Suggestions per plan"),
            3,
            "research-assistant.max-tasks",
            [(5, "5"), (8, "8"), (12, "12")],
        )
        self.add_checkbox(
            grid,
            _("Offer a shareable / AI-ready brief"),
            4,
            "research-assistant.shareable-briefs",
            start=0,
            stop=3,
            tooltip=_(
                "Adds a privacy-checked brief you can copy into a catalogue, "
                "message or AI tool of your choice. The program never sends it."
            ),
        )
        self.add_checkbox(
            grid,
            _("Include living or private details in shareable briefs"),
            5,
            "research-assistant.include-living",
            start=0,
            stop=3,
            tooltip=_(
                "Off by default. Only enable this for people whose recorded "
                "details you have permission to share."
            ),
        )
        self.add_text(
            grid,
            _(
                "Treat indexes, hints, other people's trees and AI answers as "
                "leads. Inspect original records, keep exact citations and "
                "record searches that found nothing before changing the tree."
            ),
            6,
            line_wrap=True,
            start=0,
            stop=3,
        )
        return _("Research assistance"), grid

    def add_researcher_panel(self, configdialog):
        """
        Add the Researcher tab to the preferences.
        """
        scroll_window = Gtk.ScrolledWindow()
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = self.create_grid()
        scroll_window.add(grid)

        label = self.add_text(
            grid, _("Researcher"), 0, line_wrap=True, bold=True, start=0, stop=7
        )
        label.set_margin_top(10)

        row = 1
        self.add_entry(grid, _("Name"), row, "researcher.researcher-name", col_attach=1)
        row += 1
        self.add_entry(
            grid, _("Address"), row, "researcher.researcher-addr", col_attach=1
        )
        row += 1
        self.add_entry(
            grid, _("Locality"), row, "researcher.researcher-locality", col_attach=1
        )
        row += 1
        self.add_entry(grid, _("City"), row, "researcher.researcher-city", col_attach=1)
        row += 1
        self.add_entry(
            grid, _("State/County"), row, "researcher.researcher-state", col_attach=1
        )
        row += 1
        self.add_entry(
            grid, _("Country"), row, "researcher.researcher-country", col_attach=1
        )
        row += 1
        self.add_entry(
            grid,
            _("ZIP/Postal Code"),
            row,
            "researcher.researcher-postal",
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid, _("Phone"), row, "researcher.researcher-phone", col_attach=1
        )
        row += 1
        self.add_entry(
            grid, _("Email"), row, "researcher.researcher-email", col_attach=1
        )

        row += 1
        label = self.add_text(
            grid,
            _(
                "Enter information about yourself so people can contact "
                "you when you distribute your Family Tree."
            ),
            row,
            line_wrap=True,
            start=0,
            stop=9,
        )
        label.set_margin_top(10)

        return _("Researcher"), scroll_window

    def add_idformats_panel(self, configdialog):
        """
        Add the ID prefix tab to the preferences.
        """
        scroll_window = Gtk.ScrolledWindow()
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = self.create_grid()
        scroll_window.add(grid)

        label = self.add_text(
            grid, _("ID Formats"), 0, line_wrap=True, bold=True, start=0, stop=7
        )
        label.set_margin_top(10)

        row = 1
        self.add_entry(
            grid,
            _("Person"),
            row,
            "preferences.iprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Family"),
            row,
            "preferences.fprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Place"),
            row,
            "preferences.pprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Source"),
            row,
            "preferences.sprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Citation"),
            row,
            "preferences.cprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Media Object"),
            row,
            "preferences.oprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Event"),
            row,
            "preferences.eprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Repository"),
            row,
            "preferences.rprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("Note"),
            row,
            "preferences.nprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("DNA Test"),
            row,
            "preferences.tprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid,
            _("DNA Match"),
            row,
            "preferences.mprefix",
            self.update_idformat_entry,
            col_attach=1,
        )
        row += 1
        label = self.add_text(
            grid,
            _(  # xgettext: no-python-format
                "Default Record ID formats containing a letter prefix"
                ' followed by a numerical string. "I%05d" creates IDs'
                " from I00000 to I99999. Large databases may need larger"
                ' IDs. "I%06d" creates IDs from I000000 to I999999.\n'
            ),
            row,
            line_wrap=True,
            start=0,
            stop=9,
        )
        label.set_margin_top(10)

        return _("ID Formats"), scroll_window

    def add_color_panel(self, configdialog):
        """
        Add the tab to set defaults colors for graph boxes.
        """
        grid = self.create_grid()

        label = self.add_text(
            grid,
            _("Colors used for boxes in the graphical views"),
            0,
            line_wrap=True,
            start=0,
            stop=7,
            bold=True,
        )
        label.set_margin_top(10)

        hbox = Gtk.Box(spacing=12)
        self.color_scheme_box = Gtk.ComboBoxText()
        formats = [_("Light colors"), _("Dark colors")]
        list(map(self.color_scheme_box.append_text, formats))
        scheme = config.get("colors.scheme")
        self.color_scheme_box.set_active(scheme)
        self.color_scheme_box.connect("changed", self.color_scheme_changed)
        lwidget = BasicLabel(_("%s: ") % _("Color scheme"))
        lwidget.set_mnemonic_widget(self.color_scheme_box)
        hbox.pack_start(lwidget, False, False, 0)
        hbox.pack_start(self.color_scheme_box, False, False, 0)

        restore_btn = Gtk.Button(label=_("Restore to defaults"))
        restore_btn.set_tooltip_text(_("Restore colors for current theme to default."))
        restore_btn.connect("clicked", self.cb_preview_color_reset)
        hbox.pack_start(restore_btn, False, False, 0)
        hbox.set_margin_start(6)
        grid.attach(hbox, 0, 1, 7, 1)

        color_type = {
            "Male": _("Colors for Male persons"),
            "Female": _("Colors for Female persons"),
            "Other": _("Colors for people who are neither male nor female"),
            "Unknown": _("Colors for Unknown persons"),
            "Family": _("Colors for Family nodes"),
            "Misc": _("Other colors"),
        }

        bg_alive_text = _("Background for Alive")
        bg_dead_text = _("Background for Dead")
        brd_alive_text = _("Border for Alive")
        brd_dead_text = _("Border for Dead")

        # color label, config constant, group grid row, column, color type
        color_list = [
            # for male
            (bg_alive_text, "male-alive", 1, 1, "Male"),
            (bg_dead_text, "male-dead", 2, 1, "Male"),
            (brd_alive_text, "border-male-alive", 1, 4, "Male"),
            (brd_dead_text, "border-male-dead", 2, 4, "Male"),
            # for female
            (bg_alive_text, "female-alive", 1, 1, "Female"),
            (bg_dead_text, "female-dead", 2, 1, "Female"),
            (brd_alive_text, "border-female-alive", 1, 4, "Female"),
            (brd_dead_text, "border-female-dead", 2, 4, "Female"),
            # for other
            (bg_alive_text, "other-alive", 1, 1, "Other"),
            (bg_dead_text, "other-dead", 2, 1, "Other"),
            (brd_alive_text, "border-other-alive", 1, 4, "Other"),
            (brd_dead_text, "border-other-dead", 2, 4, "Other"),
            # for unknown
            (bg_alive_text, "unknown-alive", 1, 1, "Unknown"),
            (bg_dead_text, "unknown-dead", 2, 1, "Unknown"),
            (brd_alive_text, "border-unknown-alive", 1, 4, "Unknown"),
            (brd_dead_text, "border-unknown-dead", 2, 4, "Unknown"),
            # for family
            (_("Default background"), "family", 1, 1, "Family"),
            (_("Background for Married"), "family-married", 3, 1, "Family"),
            (_("Background for Unmarried"), "family-unmarried", 4, 1, "Family"),
            (_("Background for Civil union"), "family-civil-union", 5, 1, "Family"),
            (_("Background for Unknown"), "family-unknown", 6, 1, "Family"),
            (_("Background for Divorced"), "family-divorced", 7, 1, "Family"),
            (_("Default border"), "border-family", 1, 4, "Family"),
            (_("Border for Divorced"), "border-family-divorced", 7, 4, "Family"),
            # for other
            (_("Background for Home Person"), "home-person", 1, 1, "Misc"),
        ]

        # prepare scrolled window for colors settings
        scroll_window = Gtk.ScrolledWindow()
        colors_grid = self.create_grid()
        colors_grid.set_border_width(0)
        scroll_window.add(colors_grid)
        scroll_window.set_vexpand(True)
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid.attach(scroll_window, 0, 3, 7, 1)

        # add color settings to scrolled window by groups
        row = 0
        self.colors = {}
        self.color_labels: dict[str, str] = {}
        for key, frame_lbl in color_type.items():
            group_label = Gtk.Label()
            group_label.set_halign(Gtk.Align.START)
            group_label.set_margin_top(12)
            group_label.set_markup(_("<b>%s</b>") % frame_lbl)
            colors_grid.attach(group_label, 0, row, 6, 1)

            row_added = 0
            for color in color_list:
                if color[4] == key:
                    pref_name = "colors." + color[1]
                    self.color_labels[pref_name] = frame_lbl + " · " + color[0]
                    self.colors[pref_name] = self.add_color(
                        colors_grid, color[0], row + color[2], pref_name, col=color[3]
                    )
                    row_added += 1
            row += row_added + 1

        return _("Colors"), grid

    def cb_preview_color_reset(self, widget: Gtk.Button) -> None:
        """Preview this scheme's displayed colour changes before native reset."""
        scheme = config.get("colors.scheme")
        before = {key: config.get(key)[scheme] for key in self.colors}
        defaults = {key: config.get_default(key)[scheme] for key in self.colors}
        controls = dict(self.colors)
        changes = []
        for key, previous in before.items():
            current = Gdk.RGBA()
            default = Gdk.RGBA()
            current.parse(previous)
            default.parse(defaults[key])
            if not current.equal(default):
                changes.append(key)
        if not changes:
            OkDialog(
                _("Colours already use their defaults"),
                _("The displayed colours in this scheme are unchanged."),
                parent=self.window,
            )
            return
        dialog = Gtk.Dialog(
            title=_("Review colour reset"),
            transient_for=self.window,
            destroy_with_parent=True,
        )
        dialog.set_modal(True)
        dialog.set_default_size(700, 500)
        dialog.get_style_context().add_class("gramps-managed-window")
        dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Restore these colours"), Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        content = dialog.get_content_area()
        content.set_border_width(16)
        content.set_spacing(12)
        scope = Gtk.Label(
            label=_("Restore the displayed graph colours for %(scheme)s.")
            % {"scheme": _("Light colors") if scheme == 0 else _("Dark colors")},
            xalign=0,
        )
        scope.set_line_wrap(True)
        content.pack_start(scope, False, False, 0)
        grid = Gtk.Grid(column_spacing=18, row_spacing=8)
        for column, title in enumerate((_("Setting"), _("Current"), _("Default"))):
            heading = Gtk.Label(label=title, xalign=0)
            heading.get_style_context().add_class("gramps-person-section")
            grid.attach(heading, column, 0, 1, 1)
        for row, key in enumerate(changes, 1):
            caption = Gtk.Label(label=self.color_labels.get(key, key), xalign=0)
            caption.set_line_wrap(True)
            caption.set_max_width_chars(36)
            caption.set_hexpand(True)
            grid.attach(caption, 0, row, 1, 1)
            for column, value in ((1, before[key]), (2, defaults[key])):
                colour = Gdk.RGBA()
                colour.parse(value)
                pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 32, 24)
                channels = (colour.red, colour.green, colour.blue, colour.alpha)
                packed = 0
                for channel in channels:
                    packed = (packed << 8) | round(channel * 255)
                pixels.fill(packed)
                sample = Gtk.Image.new_from_pixbuf(pixels)
                sample.set_valign(Gtk.Align.CENTER)
                box = Gtk.Box(spacing=6)
                box.pack_start(sample, False, False, 0)
                box.pack_start(Gtk.Label(label=value, xalign=0), False, False, 0)
                grid.attach(box, column, row, 1, 1)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(grid)
        content.pack_start(scroll, True, True, 0)
        dialog.show_all()
        try:
            response = dialog.run()
        finally:
            dialog.destroy()
        if response != Gtk.ResponseType.ACCEPT or not self.window.get_visible():
            return
        if (
            config.get("colors.scheme") != scheme
            or self.colors != controls
            or any(
                config.get(key)[scheme] != before[key]
                or config.get_default(key)[scheme] != defaults[key]
                for key in before
            )
        ):
            ErrorDialog(
                _("Colour settings changed"),
                _("Review the reset again before restoring these colours."),
                parent=self.window,
            )
            return
        self.restore_colors()

    def restore_colors(self, widget=None):
        """
        Restore colors of selected scheme to default.
        """
        scheme = config.get("colors.scheme")
        for key, widget in self.colors.items():
            color = Gdk.RGBA()
            hexval = config.get_default(key)[scheme]
            Gdk.RGBA.parse(color, hexval)
            widget.set_rgba(color)

    def add_warnings_panel(self, configdialog):
        """
        Config tab for Warnings and Error dialogs.
        """
        grid = self.create_grid()

        label = self.add_text(
            grid,
            _("Warnings and Error dialogs"),
            0,
            line_wrap=True,
            bold=True,
            start=0,
            stop=9,
        )
        label.set_margin_top(10)

        row = 1
        self.add_checkbox(
            grid,
            _("Suppress warning when adding parents to a child"),
            row,
            "preferences.family-warn",
            start=1,
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Suppress warning when canceling with changed data"),
            row,
            "interface.dont-ask",
            start=1,
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Suppress warning about missing researcher when" " exporting to GEDCOM"),
            row,
            "behavior.owner-warn",
            start=1,
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Suppress tooltip warnings about data being saved" " immediately"),
            row,
            "behavior.immediate-warn",
            start=1,
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Show plugin status dialog on plugin load error"),
            row,
            "behavior.pop-plugin-status",
            start=1,
        )

        return _("Warnings"), grid

    def add_integrations_panel(self, configdialog):
        """
        Config tab for integrations.
        """
        scroll_window = Gtk.ScrolledWindow()
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = self.create_grid()
        scroll_window.add(grid)

        grid.attach(screening_settings(), 0, 0, 4, 1)
        label = self.add_text(
            grid, _("FamilySearch"), 1, line_wrap=True, bold=True, start=0, stop=3
        )
        label.set_margin_top(10)

        row = 2
        obox = Gtk.ComboBoxText()
        options = [_("Beta"), _("Live")]
        for option in options:
            obox.append_text(option)
        active = config.get("familysearch.server")
        if active >= len(options):
            active = 0
        obox.set_active(active)
        obox.connect("changed", self._server_changed)
        lwidget = BasicLabel(_("%s: ") % _("Server"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)
        row += 1

        self._fs_direct_mode_enabled = os.environ.get(
            "GRAMPS_FS_ENABLE_DIRECT", ""
        ).strip().lower() in ("1", "true", "yes", "on")
        provider_box = Gtk.ComboBoxText()
        provider_options = [(_("Foundation middleware"), "foundation")]
        if self._fs_direct_mode_enabled:
            provider_options.insert(0, (_("Direct FamilySearch"), "direct"))
        active_provider = str(config.get("familysearch.auth-provider") or "foundation")
        if (not self._fs_direct_mode_enabled) and active_provider == "direct":
            active_provider = "foundation"
            try:
                config.set("familysearch.auth-provider", "foundation")
            except Exception:
                pass
        active_provider_index = 0
        for index, (label_text, provider_value) in enumerate(provider_options):
            provider_box.append_text(label_text)
            if active_provider == provider_value:
                active_provider_index = index
        provider_box.set_active(active_provider_index)
        provider_box.connect("changed", self._auth_provider_changed)
        lwidget = BasicLabel(_("%s: ") % _("Auth provider"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(provider_box, 2, row, 2, 1)
        row += 1

        if self._fs_direct_mode_enabled:
            # App key (no defaults / no hardcoding)
            self.add_entry(
                grid,
                _("App key (direct mode only)"),
                row,
                "familysearch.app-key",
                col_attach=1,
            )
            row += 1

            # Redirect URL (default loopback if empty)
            default_redirect = "http://127.0.0.1:57938/familysearch-auth"
            try:
                cur = config.get("familysearch.redirect")
            except Exception:
                cur = ""
            if not (cur or "").strip():
                try:
                    config.set("familysearch.redirect", default_redirect)
                except Exception:
                    pass

            self.add_entry(
                grid,
                _("Redirect URL (direct mode only)"),
                row,
                "familysearch.redirect",
                col_attach=1,
            )
            row += 1

        self.add_entry(
            grid,
            _("Middleware base URL"),
            row,
            "familysearch.middleware.base-url",
            col_attach=1,
        )
        row += 1

        self.add_credential_control(grid, row)
        row += 1

        self.add_checkbox(
            grid,
            _("Enable FamilySearch integration"),
            row,
            "familysearch.enable",
            start=1,
            stop=4,
        )
        row += 1

        self.add_checkbox(
            grid,
            _("Allow FamilySearch website writes from native push/export tools"),
            row,
            "familysearch.website-writes",
            start=1,
            stop=4,
        )

        return _("Integrations"), scroll_window

    def add_credential_control(self, grid: Gtk.Grid, row: int) -> None:
        """Enter a replacement secret without exposing or binding the saved value."""
        grid.attach(BasicLabel(_("Middleware access code")), 1, row, 1, 1)
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        entry.set_placeholder_text(_("Enter a new access code"))
        entry.set_hexpand(True)
        entry.set_tooltip_text(
            _(
                "Saved codes are never displayed here. Your operating system stores new codes securely."
            )
        )
        status = Gtk.Label(xalign=0)
        status.set_line_wrap(True)
        status.set_max_width_chars(55)
        buttons = Gtk.Box(spacing=8)
        save = Gtk.Button(label=_("Save securely"))
        save.set_sensitive(False)
        entry.connect("changed", self.cb_credential_changed, save)
        save.connect("clicked", self.cb_save_credential, entry, status, False)
        migrate = Gtk.Button(label=_("Move existing code to secure storage"))
        migrate.set_sensitive(bool(config.get(LEGACY_KEY)))
        migrate.connect("clicked", self.cb_save_credential, entry, status, True)
        self._credential_migrate_button = migrate
        buttons.pack_start(save, False, False, 0)
        buttons.pack_start(migrate, False, False, 0)
        controls.pack_start(entry, False, False, 0)
        controls.pack_start(buttons, False, False, 0)
        controls.pack_start(status, False, False, 0)
        grid.attach(controls, 2, row, 2, 1)
        if os.environ.get("GRAMPS_FS_FOUNDATION_ACCESS_CODE", "").strip():
            message = _(
                "An environment access code is active and overrides saved codes."
            )
        elif config.get(STORE_KEY):
            message = _(
                "A code is saved in this computer's credential store. Enter a new code only to replace it."
            )
        elif config.get(LEGACY_KEY):
            message = _(
                "An older code remains in the settings file until secure migration succeeds."
            )
        else:
            message = _("No access code saved.")
        status.set_text(message)

    def cb_credential_changed(self, entry: Gtk.Entry, button: Gtk.Button) -> None:
        """Keep a blank replacement entry from clearing existing credentials."""
        button.set_sensitive(bool(entry.get_text().strip()))

    def cb_save_credential(
        self, button: Gtk.Button, entry: Gtk.Entry, status: Gtk.Label, migrate: bool
    ) -> None:
        """Save explicitly and retain both entry and old settings if verification fails."""
        value = str(config.get(LEGACY_KEY) or "") if migrate else entry.get_text()
        try:
            if migrate:
                store_access_code(value, migrate=True)
            else:
                store_access_code(value)
        except (UnavailableError, ValidationError) as error:
            status.set_text(str(error))
            return
        entry.set_text("")
        self._credential_migrate_button.set_sensitive(False)
        status.set_text(
            _(
                "Saved securely. The access code has been removed from the settings file."
            )
        )

    def _server_changed(self, obj):
        config.set("familysearch.server", obj.get_active())

    def _auth_provider_changed(self, obj):
        options = ["foundation"]
        if getattr(self, "_fs_direct_mode_enabled", False):
            options.insert(0, "direct")
        active = obj.get_active()
        if 0 <= active < len(options):
            config.set("familysearch.auth-provider", options[active])

    def _build_name_format_model(
        self, active: int, displayer: Any = _nd
    ) -> tuple[Gtk.ListStore, int]:
        """
        Create a common model for ComboBox and TreeView
        """
        name_format_model = Gtk.ListStore(
            GObject.TYPE_INT,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
        )
        index = 0
        the_index = 0
        found = False
        for num, name, fmt_str, act in displayer.get_name_format():
            translation = re.sub(
                "|".join(re.escape(k) for k in get_keywords()),
                lambda m: get_translation_from_keyword(m.group()),
                fmt_str,
            )
            self.examplename.set_display_as(num)
            name_format_model.append(
                row=[
                    num,
                    translation,
                    fmt_str,
                    displayer.display_name(self.examplename),
                ]
            )
            if num == active:
                the_index = index
                found = True
            index += 1
        if not found:
            saved = next(
                (
                    item
                    for item in displayer.get_name_format(only_active=False)
                    if item[0] == active
                ),
                None,
            )
            label = (
                _("Inactive name format %(id)s: %(name)s")
                % {"id": active, "name": saved[1]}
                if saved is not None
                else _("Unavailable name format %(id)s") % {"id": active}
            )
            name_format_model.append(
                [active, label, saved[2] if saved is not None else "", ""]
            )
            the_index = index
        return name_format_model, the_index

    def cb_new_name_format(self, obj: Gtk.Button) -> None:
        """Seed a provisional format row outside the live registry and choices."""
        if not self._name_format_owner_current() or self._format_draft is not None:
            self._refresh_name_format_controls()
            return

        def formats(translate: bool = True) -> list[str]:
            """
            Return a translated or untranslated list of name formats.

            :param translate: If True, return translated format strings; otherwise untranslated.
            :type translate: bool
            :returns: A list of name format strings.
            :rtype: list[str]

            """
            if translate:
                _ = glocale.translation.gettext
            else:

                def _(string, context=""):
                    return string

            return [
                "%s, %s %s (%s)"
                % (_("Surname"), _("Given"), _("Suffix"), _("Common", "Name")),
                "%s, %s %s (%s)"
                % (_("Surname"), _("Given"), _("Suffix"), _("Nickname")),
                "%s, %s %s (%s)"
                % (_("Surname"), _("Common", "Name"), _("Suffix"), _("Nickname")),
                "%s, %s %s" % (_("Surname"), _("Common", "Name"), _("Suffix")),
                "%s, %s %s (%s)" % (_("SURNAME"), _("Given"), _("Suffix"), _("Call")),
                "%s, %s (%s)" % (_("Surname"), _("Given"), _("Common", "Name")),
                "%s, %s (%s)" % (_("Surname"), _("Common", "Name"), _("Nickname")),
                "%s %s" % (_("Given"), _("Surname")),
                "%s %s, %s" % (_("Given"), _("Surname"), _("Suffix")),
                "%s %s %s" % (_("Given"), _("NotPatronymic"), _("Patronymic")),
                "%s, %s %s (%s)"
                % (_("SURNAME"), _("Given"), _("Suffix"), _("Common", "Name")),
                "%s, %s (%s)" % (_("SURNAME"), _("Given"), _("Common", "Name")),
                "%s, %s (%s)" % (_("SURNAME"), _("Given"), _("Nickname")),
                "%s %s" % (_("Given"), _("SURNAME")),
                "%s %s, %s" % (_("Given"), _("SURNAME"), _("Suffix")),
                "%s /%s/" % (_("Given"), _("SURNAME")),
                "%s %s, %s" % (_("Given"), _("Rawsurnames"), _("Suffix")),
            ]

        lyst = formats()
        fmtlyst = formats(translate=False)

        rand = int(random.random() * len(lyst))
        f = lyst[rand]
        fmt = fmtlyst[rand]
        fmt_str = _nd.validate_format(self.examplename, fmt)
        node = self._format_model.append(row=[0, f, fmt, fmt_str])
        path = self._format_model.get_path(node)
        self._format_draft = {
            "new": True,
            "row": Gtk.TreeRowReference.new(self._format_model, path),
            "original": (0, f, fmt, fmt_str),
            "text": f,
        }
        self.format_list.set_cursor(path, self.name_column, True)
        self._refresh_name_format_controls()

    def cb_edit_name_format(self, obj: Gtk.Button) -> None:
        """Start a detached inline edit of the selected custom identity."""
        if not self._name_format_owner_current() or self._format_draft is not None:
            self._refresh_name_format_controls()
            return
        store, node = self.format_list.get_selection().get_selected()
        if node is None or store.get_value(node, COL_NUM) >= 0:
            return
        path = store.get_path(node)
        self.format_list.set_cursor(path, self.name_column, True)

    @staticmethod
    def _name_format_pattern(text: str) -> tuple[str, str]:
        """Retain quoted templates and the native translated keyword conversion."""
        if len(text) > 2 and text[0] == text[-1] == '"':
            return text, text
        pattern = re.sub(
            "|".join(re.escape(key) for key in get_translations()),
            lambda match: get_keyword_from_translation(match.group()),
            text,
        )
        translation = re.sub(
            "|".join(re.escape(key) for key in get_keywords()),
            lambda match: get_translation_from_keyword(match.group()),
            pattern,
        )
        return pattern, translation

    def cb_start_name_format(
        self, renderer: Gtk.CellRendererText, editable: Gtk.Entry, path: str
    ) -> None:
        """Capture inline identity and wire a private canonical-template preview."""
        if not self._name_format_owner_current():
            renderer.stop_editing(True)
            self._refresh_name_format_controls()
            return
        if self._format_draft is None:
            node = self._format_model.get_iter(path)
            original = self._format_model.get(node, 0, 1, 2, 3)
            if original[0] >= 0:
                renderer.stop_editing(True)
                return
            self._format_draft = {
                "new": False,
                "row": Gtk.TreeRowReference.new(
                    self._format_model, Gtk.TreePath.new_from_string(path)
                ),
                "original": original,
                "text": original[1],
            }
        elif str(self._format_draft["row"].get_path()) != path:
            renderer.stop_editing(True)
            return
        self._release_name_format_entry()
        self._format_entry = editable
        editable.set_text(self._format_draft["text"])
        self._format_preview_handler = editable.connect(
            "changed", self.cb_name_format_preview
        )
        self.format_list.set_tooltip_text(_("Enter to save, Esc to cancel editing"))
        self.cb_name_format_preview(editable)
        self._refresh_name_format_controls()

    def _release_name_format_entry(self) -> None:
        """Disconnect the retired inline preview before releasing its entry."""
        entry = getattr(self, "_format_entry", None)
        handler = getattr(self, "_format_preview_handler", None)
        if entry is not None and handler is not None:
            entry.disconnect(handler)
        self._format_entry = None
        self._format_preview_handler = None

    def cb_name_format_preview(self, entry: Gtk.Entry) -> None:
        """Preview the literal canonical draft without touching live definitions."""
        if not self._format_editor_open or self._format_draft is None:
            return
        self._format_draft["text"] = entry.get_text()
        path = self._format_draft["row"].get_path()
        if path is None:
            return
        try:
            pattern, translation = self._name_format_pattern(entry.get_text())
            preview = _nd.validate_format(self.examplename, pattern)
            self._format_status.set_text(
                _("Enter saves this format; Escape discards this draft.")
            )
        except NameDisplayError as error:
            preview = _("Invalid or incomplete format definition.")
            self._format_status.set_text(str(error))
        self._format_model.set(self._format_model.get_iter(path), COL_EXPL, preview)

    def cb_cancel_name_format(self, renderer: Gtk.CellRendererText) -> None:
        """Discard only this inline draft and restore all accepted controls."""
        if not self._format_editor_open:
            return
        self._release_name_format_entry()
        draft = self._format_draft
        self._format_draft = None
        if draft is not None:
            path = draft["row"].get_path()
            if path is not None:
                node = self._format_model.get_iter(path)
                if draft["new"]:
                    self._format_model.remove(node)
                else:
                    for column, value in enumerate(draft["original"]):
                        self._format_model.set_value(node, column, value)
        self.format_list.set_tooltip_text("")
        self._format_status.set_text(_("Unpublished format draft discarded."))
        self._refresh_name_format_controls()

    def cb_accept_name_format(
        self, renderer: Gtk.CellRendererText, path: str, text: str
    ) -> None:
        """Prepare and publish a complete accepted format without provisional IDs."""
        if not self._format_editor_open:
            return
        self._release_name_format_entry()
        draft = self._format_draft
        if draft is None or str(draft["row"].get_path()) != path:
            return
        draft["text"] = text
        if not self._name_format_owner_current():
            self._refresh_name_format_controls()
            return
        try:
            pattern, translation = self._name_format_pattern(text)
            _nd.validate_format(self.examplename, pattern)
            candidate = copy(_nd)
            candidate.name_formats = _nd.name_formats.copy()
            if draft["new"]:
                number = candidate.add_name_format(translation, pattern)
                definition = candidate.name_formats[number]
                if number < 0 and not definition[2]:
                    candidate.edit_name_format(number, translation, pattern)
            else:
                number = draft["original"][0]
                if any(
                    item[0] != number and (item[1] == translation or item[2] == pattern)
                    for item in self._format_catalogue
                ):
                    raise NameDisplayError(
                        _(
                            "This format exists already. Choose its existing "
                            "entry or enter a different format."
                        )
                    )
                candidate.edit_name_format(number, translation, pattern)
        except NameDisplayError as error:
            node = self._format_model.get_iter(draft["row"].get_path())
            self._format_model.set_value(node, COL_NAME, text)
            self.format_list.set_cursor(draft["row"].get_path(), self.name_column, True)
            self._format_status.set_text(str(error))
            return
        self._publish_name_formats(candidate, number)

    def _name_format_owner_current(self) -> bool:
        """Require the original writable tree and exact accepted catalogue."""
        if not getattr(self, "_format_editor_open", False) or self._format_uncertain:
            return False
        current = (
            self._format_db is not None
            and self.dbstate.db is self._format_db
            and self._format_db.is_open()
            and not self._format_db.readonly
            and self._format_db.get_dbname() == self._format_db_path
            and self._format_db.name_formats == self._format_metadata
            and _nd.get_name_format(also_default=True, only_active=False)
            == self._format_catalogue
            and _nd.get_default_format() == self._format_default
            and config.get("preferences.name-format") == self._format_preference
        )
        if not current:
            self._format_status.set_text(
                _(
                    "The original writable tree or name formats changed. The draft "
                    "is retained; close and reopen the editor to review current formats."
                )
            )
        return current

    @staticmethod
    def _copy_name_format_model(model: Gtk.ListStore) -> Gtk.ListStore:
        """Copy accepted rows into a model used only by the inline editor."""
        detached = Gtk.ListStore(int, str, str, str)
        for row in model:
            detached.append(list(row))
        return detached

    def _refresh_name_format_controls(self) -> None:
        """Restore selection and action sensitivity without changing saved values."""
        if not getattr(self, "_format_editor_open", False):
            return
        store, node = self.format_list.get_selection().get_selected()
        self.iter = node
        self.selected_fmt = store.get(node, 0, 1, 2, 3) if node is not None else ()
        current = self._name_format_owner_current() and not self._updating_formats
        editing = self._format_draft is not None
        custom = bool(
            self.selected_fmt
            and self.selected_fmt[0] < 0
            and any(item[0] == self.selected_fmt[0] for item in self._format_catalogue)
        )
        self.insert_button.set_sensitive(current and not editing)
        self.edit_button.set_sensitive(current and not editing and custom)
        self.remove_button.set_sensitive(current and not editing and custom)
        self.name_renderer.set_property("editable", current and (custom or editing))

    def _publish_name_formats(
        self, candidate: Any, selected_id: int, new_default: int | None = None
    ) -> None:
        """Publish accepted definitions, then rebuild complete choices by identity."""
        database = self._format_db
        if database is None or not self._name_format_owner_current():
            self._refresh_name_format_controls()
            return
        active_iter = self.fmt_obox.get_active_iter()
        default_id = (
            self.fmt_model.get_value(active_iter, COL_NUM)
            if active_iter is not None
            else self._format_preference
        )
        if new_default is not None:
            default_id = new_default
        definitions = candidate.get_name_format(also_default=True, only_active=False)
        metadata = candidate.get_name_format(only_custom=True, only_active=False)
        try:
            prepared_model, active = self._build_name_format_model(
                default_id, candidate
            )
            prepared_editor = self._copy_name_format_model(prepared_model)
        except Exception:
            LOG.exception("Unable to prepare accepted name format choices")
            self._format_status.set_text(
                _(
                    "The format choices could not be prepared. Accepted formats and the draft remain unchanged."
                )
            )
            return
        if not self._name_format_owner_current():
            self._refresh_name_format_controls()
            return
        original_registry = _nd.name_formats.copy()
        original_default = _nd.get_default_format()
        original_metadata = deepcopy(database.name_formats)
        failed_text = (
            self._format_draft["text"] if self._format_draft is not None else ""
        )
        published = False
        self._updating_formats = True
        try:
            _nd.set_name_format(definitions)
            _nd.set_default_format(candidate.get_default_format())
            database.name_formats = metadata
            published = True
            self._format_draft = None
            self.fmt_model = prepared_model
            self.fmt_obox.set_model(prepared_model)
            self.fmt_obox.set_active(active)
            self._format_model = prepared_editor
            self.format_list.set_model(prepared_editor)
            for row in prepared_editor:
                if row[COL_NUM] == selected_id:
                    self.format_list.get_selection().select_iter(row.iter)
                    break
            if new_default is not None:
                config.set("preferences.name-format", new_default)
            self._format_catalogue = _nd.get_name_format(
                also_default=True, only_active=False
            )
            self._format_metadata = deepcopy(metadata)
            self._format_default = _nd.get_default_format()
            self._format_preference = config.get("preferences.name-format")
            self.format_list.set_tooltip_text("")
            self._format_status.set_text(
                _("Accepted name formats updated for this tree.")
            )
            if new_default is not None:
                self.uistate.emit("nameformat-changed")
        except Exception:
            LOG.exception("Name format publication did not complete")
            if not published:
                try:
                    _nd.name_formats.clear()
                    _nd.name_formats.update(original_registry)
                    _nd.default_format = original_default
                    database.name_formats = original_metadata
                except Exception:
                    LOG.exception("Name format snapshot restoration is unconfirmed")
                    self._format_uncertain = True
            else:
                self._format_uncertain = True
            message = (
                _(
                    "Name format completion is unconfirmed. Close and inspect "
                    "current formats before another change; this acceptance "
                    "will not be repeated."
                )
                if self._format_uncertain
                else _(
                    "The accepted formats were restored. The draft is retained; "
                    "close to discard it or edit it again."
                )
            )
            if failed_text:
                message += "\n" + _("Retained draft: %s") % failed_text
            self.fmt_obox.set_sensitive(not self._format_uncertain)
            if self._format_editor_open:
                self._format_status.set_text(message)
            else:
                ErrorDialog(
                    _("Name format completion is unconfirmed"),
                    message,
                    parent=self.window,
                )
        finally:
            self._updating_formats = False
            self._refresh_name_format_controls()

    def _retire_name_format_editor(self) -> None:
        """Discard unfinished inline state and release its private model."""
        if not getattr(self, "_format_editor_open", False):
            return
        self.name_renderer.stop_editing(True)
        if self._format_draft is not None:
            self.cb_cancel_name_format(self.name_renderer)
        self._release_name_format_entry()
        self._format_editor_open = False
        self._format_model = None
        self._format_draft = None
        self._format_db = None
        self._format_catalogue = []
        self._format_metadata = []
        self._format_window = None
        self.format_list = None
        self.name_renderer = None
        self._format_status = None
        self.iter = None
        self.selected_fmt = ()
        self.insert_button = None
        self.edit_button = None
        self.remove_button = None

    def _build_custom_name_ui(self) -> Gtk.Grid:
        """
        UI to manage the custom name formats
        """
        grid = Gtk.Grid()
        grid.set_border_width(6)
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        self._format_editor_open = True
        self._format_uncertain = False
        self.fmt_obox.set_sensitive(True)
        self._updating_formats = False
        self._format_draft = None
        self._format_entry = None
        self._format_preview_handler = None
        database = self.dbstate.db
        self._format_db = database
        self._format_db_path = database.get_dbname()
        self._format_catalogue = _nd.get_name_format(
            also_default=True, only_active=False
        )
        self._format_metadata = deepcopy(database.name_formats)
        self._format_default = _nd.get_default_format()
        self._format_preference = config.get("preferences.name-format")
        self._format_model = self._copy_name_format_model(self.fmt_model)
        self._format_status = Gtk.Label()
        self._format_status.set_xalign(0)
        self._format_status.set_line_wrap(True)
        self._format_status.set_selectable(True)
        self._format_status.set_text(
            _(
                "Add or edit a custom format. Enter accepts the complete draft; "
                "Escape discards it."
            )
        )

        # make a treeview for listing all the name formats
        format_tree = Gtk.TreeView(model=self._format_model)
        name_renderer = Gtk.CellRendererText()
        name_column = Gtk.TreeViewColumn(_("Format"), name_renderer, text=COL_NAME)
        name_renderer.set_property("editable", False)
        name_renderer.connect("editing-started", self.cb_start_name_format)
        name_renderer.connect("edited", self.cb_accept_name_format)
        name_renderer.connect("editing-canceled", self.cb_cancel_name_format)
        self.name_renderer = name_renderer
        format_tree.append_column(name_column)
        example_renderer = Gtk.CellRendererText()
        example_column = Gtk.TreeViewColumn(
            _("Example"), example_renderer, text=COL_EXPL
        )
        format_tree.append_column(example_column)
        format_tree.get_selection().connect("changed", self.cb_format_tree_select)

        # ... and put it into a scrolled win
        format_sw = Gtk.ScrolledWindow()
        format_sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        format_sw.add(format_tree)
        format_sw.set_shadow_type(Gtk.ShadowType.IN)
        format_sw.set_hexpand(True)
        format_sw.set_vexpand(True)
        grid.attach(format_sw, 0, 0, 3, 1)

        # to hold the values of the selected row of the tree and the iter
        self.selected_fmt = ()
        self.iter = None

        self.insert_button = Gtk.Button.new_with_mnemonic(_("_Add"))
        self.insert_button.connect("clicked", self.cb_new_name_format)

        self.edit_button = Gtk.Button.new_with_mnemonic(_("_Edit"))
        self.edit_button.connect("clicked", self.cb_edit_name_format)
        self.edit_button.set_sensitive(False)

        self.remove_button = Gtk.Button.new_with_mnemonic(_("_Remove"))
        self.remove_button.connect("clicked", self.cb_del_fmt_str)
        self.remove_button.set_sensitive(False)

        grid.attach(self.insert_button, 0, 1, 1, 1)
        grid.attach(self.remove_button, 1, 1, 1, 1)
        grid.attach(self.edit_button, 2, 1, 1, 1)
        grid.attach(self._format_status, 0, 2, 3, 1)
        self.format_list = format_tree
        self.name_column = name_column
        self._refresh_name_format_controls()
        return grid

    def name_changed_check(self) -> None:
        """
        Method to check for a name change. Called by Name Edit Dialog.
        """
        obj = self.fmt_obox
        the_list = obj.get_model()
        the_iter = obj.get_active_iter()
        if the_iter is None:
            return
        format = the_list.get_value(the_iter, COL_FMT)
        if format != self.old_format:
            # Yes a change; call the callback
            self.cb_name_changed(obj)

    def cb_name_changed(self, obj: Gtk.ComboBox) -> None:
        """
        Preset name format ComboBox callback
        """
        if getattr(self, "_updating_formats", False) or getattr(
            self, "_format_uncertain", False
        ):
            return
        the_list = obj.get_model()
        the_iter = obj.get_active_iter()
        if the_iter is None:
            return
        new_idx = the_list.get_value(the_iter, COL_NUM)
        if not any(item[0] == new_idx for item in _nd.get_name_format()):
            return
        config.set("preferences.name-format", new_idx)
        _nd.set_default_format(new_idx)
        self.uistate.emit("nameformat-changed")

    def cb_place_fmt_changed(self, obj: Gtk.ComboBox) -> None:
        """
        Called when the place format is changed.
        """
        if getattr(self, "_updating_place_formats", False):
            return
        node = obj.get_active_iter()
        if node is None:
            return
        selected = obj.get_model().get_value(node, 1)
        if not 0 <= selected < len(_pd.get_formats()):
            return
        config.set("preferences.place-format", selected)
        self.uistate.emit("placeformat-changed")

    def cb_coord_fmt_changed(self, obj):
        """
        Called when the coordinates format is changed.
        """
        config.set("preferences.coord-format", obj.get_active())
        self.uistate.emit("placeformat-changed")  # Do we need to add a new signal ?

    def cb_coord_fmt_rebuild(self):
        """
        Called to rebuild the coordinates format list.
        """
        model = Gtk.ListStore(str)
        for number, fmt in enumerate(coord_formats):
            model.append([fmt + "\t" + coord_formats_desc[number]])
        self.cformat.set_model(model)
        self.cformat.set_active(0)

    def cb_pa_sur_changed(self, *args):
        """
        Checkbox patronymic as surname changed, propagate to namedisplayer
        """
        _nd.change_pa_sur()
        self.uistate.emit("nameformat-changed")

    def cb_format_tree_select(self, tree_selection: Gtk.TreeSelection) -> None:
        """
        Name format editor TreeView callback

        Remember the values of the selected row (self.selected_fmt, self.iter)
        and set the Remove and Edit button sensitivity
        """
        self._refresh_name_format_controls()

    def cb_del_fmt_str(self, obj: Gtk.Button) -> None:
        """
        Name format editor Remove button callback
        """
        if not self._name_format_owner_current() or self._format_draft is not None:
            self._refresh_name_format_controls()
            return
        if not self.selected_fmt or self.selected_fmt[COL_NUM] >= 0:
            return
        number = self.selected_fmt[COL_NUM]
        candidate = copy(_nd)
        candidate.name_formats = _nd.name_formats.copy()
        candidate.set_format_inactive(number)
        new_default = None
        if candidate.get_default_format() == number:
            candidate.set_default_format(Name.LNFN)
            new_default = Name.LNFN
        self._publish_name_formats(
            candidate, candidate.get_default_format(), new_default
        )

    def cb_grampletbar_close(self, obj):
        """
        Gramplet bar close button preference callback
        """
        self.uistate.emit("grampletbar-close-changed")

    def cb_toolbar_changed(self, obj):
        """
        Called when the toolbar is changed.
        """
        self.uistate.emit("toolbar-changed")

    def cb_toolbar_style_changed(self, obj):
        """
        Called when the toolbar style is changed.
        """
        config.set("interface.toolbar-style", obj.get_active())
        self.uistate.uimanager.update_menu()

    def add_data_panel(self, configdialog):
        """
        Config tab with user Appearance and format settings.
        """
        scroll_window = Gtk.ScrolledWindow()
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = self.create_grid()
        scroll_window.add(grid)

        label = self.add_text(
            grid, _("Display Options"), 0, line_wrap=True, bold=True, start=0, stop=3
        )
        label.set_margin_top(10)

        row = 1
        # Place format:
        self.pformat = Gtk.ComboBox()
        self.pformat.set_hexpand(True)
        renderer = Gtk.CellRendererText()
        self.pformat.pack_start(renderer, True)
        self.pformat.add_attribute(renderer, "text", 0)
        self.cb_place_fmt_rebuild()
        self.pformat.connect("changed", self.cb_place_fmt_changed)
        hbox = Gtk.Box()
        self.fmt_btn = Gtk.Button(label=("%s..." % _("Edit")))
        self.fmt_btn.connect("clicked", self.cb_place_fmt_dialog)
        cb_widget = self.add_checkbox(
            grid,
            _("%s: ") % _("Automate Place format"),
            row,
            "preferences.place-auto",
            start=1,
            stop=2,
            extra_callback=self.auto_title_changed,
            tooltip=_(
                "Enables automatic place title generation " "using specified format."
            ),
        )
        self.auto_title_changed(cb_widget)
        hbox.pack_start(self.pformat, True, True, 0)
        hbox.pack_start(self.fmt_btn, False, False, 0)
        grid.attach(hbox, 2, row, 2, 1)

        row += 1
        # Coordinates display format:
        self.cformat = Gtk.ComboBox()
        self.cformat.set_hexpand(True)
        renderer = Gtk.CellRendererText()
        self.cformat.pack_start(renderer, True)
        self.cformat.add_attribute(renderer, "text", 0)
        self.cb_coord_fmt_rebuild()
        active = config.get("preferences.coord-format")
        self.cformat.set_active(active)
        self.cformat.connect("changed", self.cb_coord_fmt_changed)
        self.register_reset_choice(
            self.cformat,
            _("Coordinates format"),
            "preferences.coord-format",
            tuple(range(len(coord_formats))),
        )
        hbox = Gtk.Box()
        lwidget = BasicLabel(_("%s: ") % _("Coordinates format"))
        lwidget.set_use_underline(True)
        lwidget.set_mnemonic_widget(self.cformat)
        hbox.pack_start(self.cformat, True, True, 0)
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(hbox, 2, row, 2, 1)

        row += 1
        # Display name:
        self.examplename = Name()
        examplesurname = Surname()
        examplesurnamesecond = Surname()
        examplesurnamepat = Surname()
        self.examplename.set_title("Dr.")
        self.examplename.set_first_name("Edwin Jose")
        examplesurname.set_prefix("von der")
        examplesurname.set_surname("Smith")
        examplesurname.set_connector("and")
        self.examplename.add_surname(examplesurname)
        examplesurnamesecond.set_surname("Weston")
        self.examplename.add_surname(examplesurnamesecond)
        examplesurnamepat.set_surname("Wilson")
        examplesurnamepat.set_origintype(NameOriginType(NameOriginType.PATRONYMIC))
        self.examplename.add_surname(examplesurnamepat)
        self.examplename.set_primary_surname(0)
        self.examplename.set_suffix("Sr")
        self.examplename.set_call_name("Jose")
        self.examplename.set_nick_name("Ed")
        self.examplename.set_family_nick_name("Underhills")
        # get the model for the combo and the treeview
        active = config.get("preferences.name-format")
        self.fmt_model, active = self._build_name_format_model(active)
        # set up the combo to choose the preset format
        self.fmt_obox = Gtk.ComboBox()
        cell = Gtk.CellRendererText()
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        self.fmt_obox.pack_start(cell, True)
        self.fmt_obox.add_attribute(cell, "text", 1)
        self.fmt_obox.set_model(self.fmt_model)
        # set the default value as active in the combo
        self.fmt_obox.set_active(active)
        self.fmt_obox.connect("changed", self.cb_name_changed)
        # label for the combo
        lwidget = BasicLabel(_("%s: ") % _("Name format"))
        lwidget.set_use_underline(True)
        lwidget.set_mnemonic_widget(self.fmt_obox)
        hbox = Gtk.Box()
        btn = Gtk.Button(label=("%s..." % _("Edit")))
        btn.connect("clicked", self.cb_name_dialog)
        hbox.pack_start(self.fmt_obox, True, True, 0)
        hbox.pack_start(btn, False, False, 0)
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(hbox, 2, row, 2, 1)

        row += 1
        label = self.add_text(
            grid,
            _("Custom name display options are unique to" " each family tree."),
            row,
            line_wrap=True,
            start=2,
            stop=9,
        )
        # label.set_margin_top(6)

        row += 1
        # Pa/Matronymic surname handling
        self.add_checkbox(
            grid,
            _("Consider single pa/matronymic as surname"),
            row,
            "preferences.patronimic-surname",
            start=2,
            stop=3,
            extra_callback=self.cb_pa_sur_changed,
        )

        row += 1
        # Date format:
        obox = Gtk.ComboBoxText()
        formats = get_date_formats()
        list(map(obox.append_text, formats))
        active = config.get("preferences.date-format")
        if active >= len(formats):
            active = 0
        obox.set_active(active)
        obox.connect("changed", self.date_format_changed)
        self.register_reset_choice(
            obox,
            _("Date format *"),
            "preferences.date-format",
            tuple(range(len(formats))),
        )
        lwidget = BasicLabel(_("%s: ") % _("Date format *"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        # Age precision:
        # precision=1 for "year", 2: "year, month" or 3: "year, month, days"
        obox = Gtk.ComboBoxText()
        age_precision = [_("Years"), _("Years, Months"), _("Years, Months, Days")]
        list(map(obox.append_text, age_precision))
        # Combo_box active index is from 0 to 2, we need values from 1 to 3
        active = config.get("preferences.age-display-precision") - 1
        if active >= 0 and active <= 2:
            obox.set_active(active)
        else:
            obox.set_active(0)
        obox.connect(
            "changed",
            lambda obj: config.set(
                "preferences.age-display-precision", obj.get_active() + 1
            ),
        )
        self.register_reset_choice(
            obox,
            _("Age display precision *"),
            "preferences.age-display-precision",
            (1, 2, 3),
        )
        lwidget = BasicLabel(_("%s: ") % _("Age display precision *"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        # Display rounded year
        self.add_checkbox(
            grid,
            _("Round the year"),
            row,
            "preferences.age-rounded-year",
            start=2,
            stop=3,
        )

        row += 1
        # Display ages for events after death
        self.add_checkbox(
            grid,
            _("Display ages for events after death *"),
            row,
            "preferences.age-after-death",
            start=2,
            stop=3,
        )

        row += 1
        # Calendar format on report:
        obox = Gtk.ComboBoxText()
        list(map(obox.append_text, Date.ui_calendar_names))
        active = config.get("preferences.calendar-format-report")
        if active >= len(formats):
            active = 0
        obox.set_active(active)
        obox.connect("changed", self.date_calendar_changed)
        self.register_reset_choice(
            obox,
            _("Calendar on reports"),
            "preferences.calendar-format-report",
            tuple(range(len(Date.ui_calendar_names))),
        )
        lwidget = BasicLabel(_("%s: ") % _("Calendar on reports"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        # Calendar format on input:
        obox = Gtk.ComboBoxText()
        list(map(obox.append_text, Date.ui_calendar_names))
        active = config.get("preferences.calendar-format-input")
        if active >= len(formats):
            active = 0
        obox.set_active(active)
        obox.connect("changed", self.date_calendar_for_input_changed)
        self.register_reset_choice(
            obox,
            _("Calendar on input"),
            "preferences.calendar-format-input",
            tuple(range(len(Date.ui_calendar_names))),
        )
        lwidget = BasicLabel(_("%s: ") % _("Calendar on input"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        # Birthday on february 29
        feb29 = Gtk.ComboBoxText()
        show_on = [
            _("On the previous day"),
            _("On the next day"),
            _("Only on leap years"),
        ]
        list(map(feb29.append_text, show_on))
        active = config.get("preferences.february-29")
        feb29.set_active(active)
        feb29.connect("changed", self.date_february_29_display_on)
        self.register_reset_choice(
            feb29,
            _("Show leap day anniversaries"),
            "preferences.february-29",
            (0, 1, 2),
        )
        ttip = _(
            "For non leap years, anniversaries are displayed on either "
            "February 28, March 1 or not at all in Gregorian calendars"
        )
        feb29.set_tooltip_text(ttip)
        lwidget = BasicLabel(_("%s: ") % _("Show leap day anniversaries"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(feb29, 2, row, 2, 1)

        row += 1
        # Status bar:
        obox = Gtk.ComboBoxText()
        formats = [_("Active person's name and ID"), _("Relationship to home person")]
        list(map(obox.append_text, formats))
        active = config.get("interface.statusbar")
        if active < 2:
            obox.set_active(0)
        else:
            obox.set_active(1)
        obox.connect(
            "changed",
            lambda obj: config.set("interface.statusbar", 2 * obj.get_active()),
        )
        self.register_reset_choice(obox, _("Status bar"), "interface.statusbar", (0, 2))
        lwidget = BasicLabel(_("%s: ") % _("Status bar"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        lwidget = BasicLabel(_("%s: ") % _("Citation formatter"))
        grid.attach(lwidget, 1, row, 1, 1)
        obox = self.__create_cite_combo()
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        label = self.add_text(
            grid, _("\nInput Options"), row, line_wrap=True, bold=True, start=0, stop=3
        )
        label.set_margin_top(10)

        row += 1
        # Surname guessing:
        obox = Gtk.ComboBoxText()
        formats = _surname_styles
        list(map(obox.append_text, formats))
        obox.set_active(config.get("behavior.surname-guessing"))
        obox.connect(
            "changed",
            lambda obj: config.set("behavior.surname-guessing", obj.get_active()),
        )
        self.register_reset_choice(
            obox,
            _("Surname guessing"),
            "behavior.surname-guessing",
            tuple(range(len(formats))),
        )
        lwidget = BasicLabel(_("%s: ") % _("Surname guessing"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        # Default Family Relationship
        obox = Gtk.ComboBoxText()
        formats = FamilyRelType().get_standard_names()
        list(map(obox.append_text, formats))
        obox.set_active(config.get("preferences.family-relation-type"))
        obox.connect(
            "changed",
            lambda obj: config.set(
                "preferences.family-relation-type", obj.get_active()
            ),
        )
        self.register_reset_choice(
            obox,
            _("Default family relationship"),
            "preferences.family-relation-type",
            tuple(range(len(formats))),
        )
        lwidget = BasicLabel(_("%s: ") % _("Default family relationship"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 2, 1)

        row += 1
        self.add_checkbox(
            grid,
            _("Hide LDS tab in person and family editors"),
            row,
            "interface.hide-lds",
        )

        row += 1
        label = self.add_text(
            grid,
            _("* Requires Restart"),
            row,
            line_wrap=True,
            bold=True,
            start=0,
            stop=3,
        )
        label.set_margin_top(10)

        return _("Data"), scroll_window

    def auto_title_changed(self, obj):
        """
        Update sensitivity of place format widget.
        """
        state = obj.get_active()
        self.pformat.set_sensitive(state)
        self.fmt_btn.set_sensitive(state)

    def add_text_panel(self, configdialog):
        """
        Config tab for Text settings.
        """
        grid = self.create_grid()

        label = self.add_text(
            grid,
            _("Conditional Text Replacements"),
            0,
            line_wrap=True,
            bold=True,
            start=0,
            stop=7,
        )
        label.set_margin_top(10)

        row = 1
        self.add_entry(
            grid, _("Missing surname"), row, "preferences.no-surname-text", col_attach=1
        )
        row += 1
        self.add_entry(
            grid,
            _("Missing given name"),
            row,
            "preferences.no-given-text",
            col_attach=1,
        )
        row += 1
        self.add_entry(
            grid, _("Missing record"), row, "preferences.no-record-text", col_attach=1
        )
        row += 1
        self.add_entry(
            grid,
            _("Private surname"),
            row,
            "preferences.private-surname-text",
            col_attach=1,
            localized_config=False,
        )
        row += 1
        self.add_entry(
            grid,
            _("Private given name"),
            row,
            "preferences.private-given-text",
            col_attach=1,
            localized_config=False,
        )
        row += 1
        self.add_entry(
            grid,
            _("Private record"),
            row,
            "preferences.private-record-text",
            col_attach=1,
        )
        row += 1
        return _("Text"), grid

    def cb_name_dialog(self, obj: Gtk.Button) -> None:
        """Open a fresh format catalogue without publishing a selection change."""
        self._updating_formats = True
        try:
            self.fmt_model, active = self._build_name_format_model(
                config.get("preferences.name-format")
            )
            self.fmt_obox.set_model(self.fmt_model)
            self.fmt_obox.set_active(active)
        finally:
            self._updating_formats = False
        the_iter = self.fmt_obox.get_active_iter()
        self.old_format = (
            self.fmt_model.get_value(the_iter, COL_FMT) if the_iter is not None else ""
        )
        win = DisplayNameEditor(self.uistate, self.dbstate, self.track, self)

    def color_scheme_changed(self, obj):
        """
        Called on switching color scheme.
        """
        scheme = obj.get_active()
        config.set("colors.scheme", scheme)
        for key, widget in self.colors.items():
            color = Gdk.RGBA()
            hexval = config.get(key)[scheme]
            Gdk.RGBA.parse(color, hexval)
            widget.set_rgba(color)

    def cb_place_fmt_dialog(self, button: Gtk.Button) -> None:
        """
        Called to invoke the place format editor.
        """
        EditPlaceFormat(
            self.uistate, self.dbstate, self.track, self.cb_place_fmt_rebuild
        )

    def cb_place_fmt_rebuild(self) -> None:
        """
        Called to rebuild the place format list.
        """
        selected = config.get("preferences.place-format")
        model = Gtk.ListStore(str, int)
        for index, fmt in enumerate(_pd.get_formats()):
            model.append([fmt.name, index])
        active = selected
        if not 0 <= selected < len(_pd.get_formats()):
            model.append(
                [_("Unavailable Place format %s (uses Full)") % selected, selected]
            )
            active = len(_pd.get_formats())
        self._updating_place_formats = True
        try:
            self.pformat.set_model(model)
            self.pformat.set_active(active)
        finally:
            self._updating_place_formats = False
        if self.pformat.get_visible():
            self.uistate.emit("placeformat-changed")

    def toggle_tag_on_import(self, obj):
        """
        Update Entry sensitive for tag on import.
        """
        self.tag_format_entry.set_sensitive(obj.get_active())

    def date_format_changed(self, obj):
        """
        Save "Date format" option.
        And show notify message to restart Gramps.
        """
        config.set("preferences.date-format", obj.get_active())
        OkDialog(
            _("Change is not immediate"),
            _(
                "Changing the date format will not take "
                "effect until the next time Gramps is started."
            ),
            parent=self.window,
        )

    def date_calendar_changed(self, obj):
        """
        Save "Date calendar" option.
        """
        config.set("preferences.calendar-format-report", obj.get_active())

    def date_calendar_for_input_changed(self, obj):
        """
        Save "Date calendar for input" option.
        """
        config.set("preferences.calendar-format-input", obj.get_active())

    def date_february_29_display_on(self, obj):
        """
        Save "February 29 display on " option.
        """
        config.set("preferences.february-29", obj.get_active())

    def autobackup_changed(self, obj):
        """
        Save "Autobackup" option on change.
        """
        active = obj.get_active()
        config.set("database.autobackup", active)
        self.uistate.set_backup_timer()

    def add_limits_panel(self, configdialog):
        """
        Config tab with 'about, before, after' limitation settings.
        """
        grid = self.create_grid()

        label = self.add_text(
            grid, _("Calculation limits"), 0, line_wrap=True, bold=True, start=0, stop=7
        )
        label.set_margin_top(10)

        row = 1
        self.add_spinner(
            grid,
            _("Date 'about' year range: (date ± #)"),
            row,
            "behavior.date-about-range",
            (1, 9999),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Date 'after' year range:  (date + #)"),
            row,
            "behavior.date-after-range",
            (1, 9999),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Date 'before' year range: (date - #)"),
            row,
            "behavior.date-before-range",
            (1, 9999),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Maximum age probably alive"),
            row,
            "behavior.max-age-prob-alive",
            (80, 140),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Maximum generations to estimate age"),
            row,
            "behavior.max-gen-estimate",
            (1, 10),
            tooltip=_(
                "Limits ancestor/descendant estimation depth. Increase if "
                "estimates are missing when dates are only in distant generations."
            ),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Maximum sibling age difference"),
            row,
            "behavior.max-sib-age-diff",
            (10, 30),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Minimum years between generations"),
            row,
            "behavior.min-generation-years",
            (5, 20),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Average years between generations"),
            row,
            "behavior.avg-generation-gap",
            (10, 30),
        )
        row += 1
        self.add_spinner(
            grid,
            _("Max generations for relationships"),
            row,
            "behavior.generation-depth",
            (5, 50),
            self.update_gendepth,
        )

        return _("Limits"), grid

    def add_general_panel(self, configdialog):
        """
        Config tab with 'General' Gramps settings.
        """
        scroll_window = Gtk.ScrolledWindow()
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = self.create_grid()
        scroll_window.add(grid)

        label = self.add_text(
            grid,
            _("Environment Settings"),
            0,
            line_wrap=True,
            bold=True,
            start=0,
            stop=7,
        )
        label.set_margin_top(10)

        row = 1
        self.add_checkbox(
            grid,
            _("Display Tip of the Day"),
            row,
            "behavior.use-tips",
            start=1,
            stop=3,
            tooltip=_("Show useful information about using " "Gramps on startup."),
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Remember last Family Tree"),
            row,
            "behavior.autoload",
            start=1,
            stop=3,
            tooltip=_(
                "Don't open dialog to choose family "
                "tree to load on startup, "
                "just load last used."
            ),
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Remember last view displayed"),
            row,
            "preferences.use-last-view",
            start=1,
            stop=3,
            tooltip=_("Remember last view displayed " "and open it next time."),
        )
        row += 1
        obj = self.add_checkbox(
            grid,
            _("Enable spell checker"),
            row,
            "behavior.spellcheck",
            start=1,
            stop=3,
            tooltip=_("Enable the spelling checker" " for notes."),
        )
        if not HAVE_GSPELL:
            obj.set_sensitive(False)
            spell_dict = {
                "gramps_wiki_build_spell_url": URL_WIKISTRING
                + "GEPS_029:_GTK3-GObject_introspection"
                "_Conversion#Spell_Check_Install"
            }
            obj.set_tooltip_text(
                _(
                    "Gspell not loaded. "
                    "Spell checking will not be available.\n"
                    "To build it for Gramps see "
                    "%(gramps_wiki_build_spell_url)s"
                )
                % spell_dict
            )

        row += 1
        # Text in sidebar:
        self.add_checkbox(
            grid,
            _("Show text label beside Navigator buttons *"),
            row,
            "interface.sidebar-text",
            start=1,
            stop=3,
            tooltip=_(
                "Show or hide text beside Navigator buttons "
                "(People, Families, Events...).\n"
                "Requires Gramps restart to apply."
            ),
        )

        row += 1
        # Show Tools Icon:
        self.add_checkbox(
            grid,
            _("Show Clipboard icon on toolbar"),
            row,
            "interface.toolbar-clipboard",
            start=1,
            stop=3,
            tooltip=_("Show or hide the Clipboard icon on the toolbar."),
            extra_callback=self.cb_toolbar_changed,
        )

        row += 1
        # Show Tools Icon:
        self.add_checkbox(
            grid,
            _("Show Reports icon on toolbar"),
            row,
            "interface.toolbar-reports",
            start=1,
            stop=3,
            tooltip=_("Show or hide the Reports icon on the toolbar."),
            extra_callback=self.cb_toolbar_changed,
        )

        row += 1
        # Show Tools Icon:
        self.add_checkbox(
            grid,
            _("Show Tools icon on toolbar"),
            row,
            "interface.toolbar-tools",
            start=1,
            stop=3,
            tooltip=_("Show or hide the Tools icon on the toolbar."),
            extra_callback=self.cb_toolbar_changed,
        )

        row += 1
        # Show Addons Icon:
        self.add_checkbox(
            grid,
            _("Show Addons icon on toolbar"),
            row,
            "interface.toolbar-addons",
            start=1,
            stop=3,
            tooltip=_("Show or hide the Addons icon on the toolbar."),
            extra_callback=self.cb_toolbar_changed,
        )

        row += 1
        # Show Preferences icon:
        self.add_checkbox(
            grid,
            _("Show Preferences icon on toolbar"),
            row,
            "interface.toolbar-preference",
            start=1,
            stop=3,
            tooltip=_("Show or hide the Preferences icon on the toolbar."),
            extra_callback=self.cb_toolbar_changed,
        )

        row += 1
        # Toolbar styles:
        obox = Gtk.ComboBoxText()
        formats = [
            _("Both text and icons"),
            _("Text only"),
            _("Icons only"),
        ]
        list(map(obox.append_text, formats))
        active = config.get("interface.toolbar-style")
        obox.set_active(active)
        obox.set_tooltip_text(_("Display text, icons or both on the toolbar buttons."))
        obox.connect("changed", self.cb_toolbar_style_changed)
        self.register_reset_choice(
            obox,
            _("Toolbar Style"),
            "interface.toolbar-style",
            (0, 1, 2),
        )
        lwidget = BasicLabel(_("%s: ") % _("Toolbar Style"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 1, 1)

        row += 1
        # Gramplet bar close buttons:
        self.add_checkbox(
            grid,
            _("Show close button in research widget bar tabs"),
            row,
            "interface.grampletbar-close",
            start=1,
            stop=3,
            extra_callback=self.cb_grampletbar_close,
            tooltip=_(
                "Show close button to simplify removing research widgets " "from bars."
            ),
        )

        row += 1
        # Markup for invalid date format
        self.add_pos_int_entry(
            grid,
            _("Markup for invalid date format"),
            row,
            "preferences.invalid-date-format",
            self.update_markup_entry,
            col_attach=1,
            helptext=_(
                "Convenience markups are:\n"
                "<b>&lt;b&gt;Bold&lt;/b&gt;</b>\n"
                "<big>&lt;big&gt;"
                "Makes font relatively larger&lt;/big&gt;</big>\n"
                "<i>&lt;i&gt;Italic&lt;/i&gt;</i>\n"
                "<s>&lt;s&gt;Strikethrough&lt;/s&gt;</s>\n"
                "<sub>&lt;sub&gt;Subscript&lt;/sub&gt;</sub>\n"
                "<sup>&lt;sup&gt;Superscript&lt;/sup&gt;</sup>\n"
                "<small>&lt;small&gt;"
                "Makes font relatively smaller&lt;/small&gt;</small>\n"
                "<tt>&lt;tt&gt;Monospace font&lt;/tt&gt;</tt>\n"
                "<u>&lt;u&gt;Underline&lt;/u&gt;</u>\n\n"
                "For example: &lt;u&gt;&lt;b&gt;%s&lt;/b&gt;&lt;/u&gt;\n"
                "will display <u><b>Underlined bold date</b></u>.\n"
            ),
        )

        row += 1
        # height multiple surname table
        self.add_pos_int_entry(
            grid,
            _("Multiple surname box height"),
            row,
            "interface.surname-box-height",
            self.update_surn_height,
            col_attach=1,
            helptext=_(
                "Enter height in pixels. When multiple surnames are"
                " entered, these names display in a box. This"
                " setting sets the size of this box."
            ),
        )

        row += 1
        # Maximum visible length of a note in characters.
        self.add_spinner(
            grid,
            _("Note preview length"),
            row,
            "interface.note-preview-length",
            (80, 2000),
        )

        row += 1
        label = self.add_text(
            grid,
            _("* Requires Restart"),
            row,
            line_wrap=True,
            bold=True,
            start=0,
            stop=3,
        )
        label.set_margin_top(10)

        return _("General"), scroll_window

    def database_backend_changed(self, obj):
        """
        Update Database Backend.
        """
        the_list = obj.get_model()
        the_iter = obj.get_active_iter()
        db_choice = the_list.get_value(the_iter, 2)
        config.set("database.backend", db_choice)
        self.set_connection_widgets(db_choice)

    def set_connection_widgets(self, db_choice):
        """
        Sets the connection widgets insensitive for embedded databases.
        """
        for widget in self.connection_widgets:
            if db_choice in ("bsddb", "sqlite"):
                widget.set_sensitive(False)
            else:
                widget.set_sensitive(True)

    def cite_changed(self, obj):
        """
        Update Database Backend.
        """
        the_list = obj.get_model()
        the_iter = obj.get_active_iter()
        cite_choice = the_list.get_value(the_iter, 2)
        config.set("preferences.cite-plugin", cite_choice)

    def add_famtree_panel(self, configdialog):
        """
        Config tab for family tree, backup and Media path settings.
        """
        scroll_window = Gtk.ScrolledWindow()
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = self.create_grid()
        scroll_window.add(grid)

        label = self.add_text(
            grid, _("Database Setting"), 0, line_wrap=True, bold=True, start=0, stop=7
        )
        label.set_margin_top(10)

        row = 1
        lwidget = BasicLabel(_("%s: ") % _("Database backend"))
        grid.attach(lwidget, 1, row, 1, 1)
        obox = self.__create_backend_combo()
        grid.attach(obox, 2, row, 1, 1)

        row += 1
        label = self.add_text(
            grid,
            _("\nDatabase Location"),
            row,
            line_wrap=True,
            bold=True,
            start=0,
            stop=7,
        )
        label.set_margin_top(10)

        row += 1
        self.connection_widgets = []
        entry = self.add_entry(grid, _("Host"), row, "database.host", col_attach=1)
        self.connection_widgets.append(entry)

        row += 1
        entry = self.add_entry(grid, _("Port"), row, "database.port", col_attach=1)
        self.connection_widgets.append(entry)

        row += 1
        self.set_connection_widgets(config.get("database.backend"))

        self.dbpath_entry = Gtk.Entry()
        self.add_path_box(
            grid,
            _("Database path"),
            row,
            self.dbpath_entry,
            config.get("database.path"),
            self.set_dbpath,
            self.select_dbpath,
        )

        row += 1
        label = self.add_text(
            grid,
            _("\nBackup Management"),
            row,
            line_wrap=True,
            bold=True,
            start=0,
            stop=7,
        )
        label.set_margin_top(10)

        row += 1
        self.backup_path_entry = Gtk.Entry()
        self.add_path_box(
            grid,
            _("Backup path"),
            row,
            self.backup_path_entry,
            config.get("database.backup-path"),
            self.set_backup_path,
            self.select_backup_path,
        )
        row += 1
        self.add_checkbox(
            grid,
            _("Backup on exit"),
            row,
            "database.backup-on-exit",
            stop=3,
            tooltip=_(
                "Backup Your family tree on exit " "to Backup path specified above."
            ),
        )
        row += 1
        # Check for updates:
        obox = Gtk.ComboBoxText()
        formats = [
            _("Never"),
            _("Every 15 minutes"),
            _("Every 30 minutes"),
            _("Every hour"),
            _("Every 12 hours"),
            _("Every day"),
        ]
        list(map(obox.append_text, formats))
        active = config.get("database.autobackup")
        obox.set_active(active)
        obox.connect("changed", self.autobackup_changed)
        lwidget = BasicLabel(_("%s: ") % _("Autobackup"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 1, 1)

        row += 1
        label = self.add_text(
            grid,
            _("\nFamily Tree's Media path"),
            row,
            line_wrap=True,
            bold=True,
            start=0,
            stop=7,
        )
        label.set_margin_top(10)

        row += 1
        self.path_entry = Gtk.Entry()
        self.add_path_box(
            grid,
            _("Base media path"),
            row,
            self.path_entry,
            self.dbstate.db.get_mediapath(),
            self.set_mediapath,
            self.select_mediapath,
        )

        row += 1
        label = self.add_text(
            grid,
            _(
                "The base relative media path is specific to the active"
                " family tree. It is not a global setting. Each family"
                " tree is able to have a unique relative media path that"
                " is stored with the database."
            ),
            row,
            line_wrap=True,
            start=1,
            stop=3,
        )
        label.set_margin_top(10)

        return _("Family Tree"), scroll_window

    def add_import_panel(self, configdialog):
        """
        Config tab for Import settings.
        """
        grid = self.create_grid()

        label = self.add_text(
            grid, _("Tag Records"), 0, line_wrap=True, bold=True, start=0, stop=7
        )
        label.set_margin_top(10)

        row = 1
        cb_const = "preferences.tag-on-import"
        # tag Entry
        self.tag_format_entry = Gtk.Entry()
        tag_const = "preferences.tag-on-import-format"
        tag_data = _(config.get(tag_const))
        if not tag_data:
            # set default value if Entry is empty
            tag_data = config.get_default(tag_const)
            config.set(cb_const, False)
            config.set(tag_const, tag_data)
        self.tag_format_entry.set_text(tag_data)
        self.tag_format_entry.connect("changed", self.update_entry, tag_const)
        self.tag_format_entry.set_hexpand(True)
        self.tag_format_entry.set_sensitive(config.get(cb_const))
        self.register_reset_entry(
            self.tag_format_entry, _("Import tag format"), tag_const, config
        )

        self.add_checkbox(
            grid,
            _("Add tag on import"),
            row,
            cb_const,
            start=1,
            stop=2,
            extra_callback=self.toggle_tag_on_import,
            tooltip=_(
                "Specified tag will be added to all records on import.\n"
                "Clear to set default value."
            ),
        )
        grid.attach(self.tag_format_entry, 2, row, 1, 1)

        row += 1
        label = self.add_text(
            grid,
            _("\nSource GEDCOM import"),
            row,
            line_wrap=True,
            bold=True,
            start=0,
            stop=7,
        )
        label.set_margin_top(10)

        row += 1
        self.add_checkbox(
            grid,
            _("Add default source on GEDCOM import"),
            row,
            "preferences.default-source",
            start=1,
            stop=3,
        )

        return _("Import"), grid

    def __create_backend_combo(self):
        """
        Create backend selection widget.
        """
        backend_plugins = self.uistate.viewmanager._pmgr.get_reg_databases()
        obox = Gtk.ComboBox()
        cell = Gtk.CellRendererText()
        obox.pack_start(cell, True)
        obox.add_attribute(cell, "text", 1)
        # Build model:
        model = Gtk.ListStore(
            GObject.TYPE_INT, GObject.TYPE_STRING, GObject.TYPE_STRING
        )
        count = 0
        active = 0
        default = config.get("database.backend")
        for plugin in sorted(backend_plugins, key=lambda plugin: plugin.name):
            if plugin.id == default:
                active = count
            if plugin.id == "bsddb":
                continue  # dsddb is deprecated, so don't allow setting
            model.append(row=[count, plugin.name, plugin.id])
            count += 1
        obox.set_model(model)
        # set the default value as active in the combo
        obox.set_active(active)
        obox.connect("changed", self.database_backend_changed)
        return obox

    def __create_cite_combo(self):
        """
        Create cite selection widget.
        """
        backend_plugins = self.uistate.viewmanager._pmgr.get_reg_cite()
        obox = Gtk.ComboBox()
        cell = Gtk.CellRendererText()
        obox.pack_start(cell, True)
        obox.add_attribute(cell, "text", 1)
        # Build model:
        model = Gtk.ListStore(
            GObject.TYPE_INT, GObject.TYPE_STRING, GObject.TYPE_STRING
        )
        count = 0
        active = 0
        default = config.get("preferences.cite-plugin")
        for plugin in sorted(backend_plugins, key=lambda plugin: plugin.name):
            if plugin.id == default:
                active = count
            model.append(row=[count, plugin.name, plugin.id])
            count += 1
        obox.set_model(model)
        # set the default value as active in the combo
        obox.set_active(active)
        obox.connect("changed", self.cite_changed)
        return obox

    def set_mediapath(self, *obj):
        if self.path_entry.get_text().strip():
            self.dbstate.db.set_mediapath(self.path_entry.get_text())
        else:
            self.dbstate.db.set_mediapath(None)

    def select_mediapath(self, *obj):
        """
        Show dialog to choose media directory.
        """
        f = Gtk.FileChooserDialog(
            title=_("Select media directory"),
            parent=self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            buttons=(
                _("_Cancel"),
                Gtk.ResponseType.CANCEL,
                _("_Apply"),
                Gtk.ResponseType.OK,
            ),
        )
        mpath = media_path(self.dbstate.db)
        f.set_current_folder(os.path.dirname(mpath))

        status = f.run()
        if status == Gtk.ResponseType.OK:
            val = f.get_filename()
            if val:
                self.path_entry.set_text(val)
        f.destroy()

    def set_dbpath(self, *obj):
        path = self.dbpath_entry.get_text().strip()
        config.set("database.path", path)

    def select_dbpath(self, *obj):
        """
        Show dialog to choose database directory.
        """
        f = Gtk.FileChooserDialog(
            title=_("Select database directory"),
            transient_for=self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        f.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Apply"), Gtk.ResponseType.OK
        )
        dbpath = config.get("database.path")
        if not dbpath:
            dbpath = os.path.join(USER_DATA, "grampsdb")
        f.set_current_folder(os.path.dirname(dbpath))

        status = f.run()
        if status == Gtk.ResponseType.OK:
            val = f.get_filename()
            if val:
                self.dbpath_entry.set_text(val)
        f.destroy()

    def set_backup_path(self, *obj):
        path = self.backup_path_entry.get_text().strip()
        config.set("database.backup-path", path)

    def select_backup_path(self, *obj):
        """
        Show dialog to choose backup directory.
        """
        f = Gtk.FileChooserDialog(
            title=_("Select backup directory"),
            parent=self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            buttons=(
                _("_Cancel"),
                Gtk.ResponseType.CANCEL,
                _("_Apply"),
                Gtk.ResponseType.OK,
            ),
        )
        backup_path = config.get("database.backup-path")
        if not backup_path:
            backup_path = config.get("database.path")
        f.set_current_folder(os.path.dirname(backup_path))

        status = f.run()
        if status == Gtk.ResponseType.OK:
            val = f.get_filename()
            if val:
                self.backup_path_entry.set_text(val)
        f.destroy()

    def update_idformat_entry(self, obj, constant):
        config.set(constant, obj.get_text())
        self.dbstate.db.set_prefixes(
            config.get("preferences.iprefix"),
            config.get("preferences.oprefix"),
            config.get("preferences.fprefix"),
            config.get("preferences.sprefix"),
            config.get("preferences.cprefix"),
            config.get("preferences.pprefix"),
            config.get("preferences.eprefix"),
            config.get("preferences.rprefix"),
            config.get("preferences.nprefix"),
            config.get("preferences.tprefix"),
            config.get("preferences.mprefix"),
        )

    def update_gendepth(self, obj, constant):
        """
        Called when the generation depth setting is changed.
        """
        intval = int(obj.get_value())
        config.set(constant, intval)
        # immediately use this value in displaystate.
        self.uistate.set_gendepth(intval)

    def update_surn_height(self, obj, constant):
        ok = True
        if not obj.get_text():
            return
        try:
            intval = int(obj.get_text())
        except:
            intval = config.get(constant)
            ok = False
        if intval < 0:
            intval = config.get(constant)
            ok = False
        if ok:
            config.set(constant, intval)
        else:
            obj.set_text(str(intval))

    def build_menu_names(self, obj):
        return (_("Preferences"), _("Preferences"))

    def add_symbols_panel(self, configdialog):
        self.grid = Gtk.Grid()
        self.grid.set_border_width(12)
        self.grid.set_column_spacing(6)
        self.grid.set_row_spacing(6)
        self.combo = None
        self.choosefont = None
        self.symbols_grid = self.create_grid()

        message = _(
            "If checked, use the standard genealogic symbols (death "
            "symbol is user selectable).\n"
            "If not checked, you can use the lower panel to customize "
            "the symbols yourself."
        )
        message += "\n\n"
        message += _(
            "This can be useful if you want to add phonetic in "
            "a note to show how to pronounce a name or if you mix"
            " multiple languages like greek and russian."
        )
        self.add_checkbox(
            self.grid,
            _("Use symbols"),
            0,
            "utf8.in-use",
            extra_callback=self.activate_change_font,
            tooltip=message,
        )
        symbols = Symbols()
        all_sbls = symbols.get_death_symbols()
        all_symbols = []
        for symbol in all_sbls:
            all_symbols.append(symbol[1] + " " + symbol[0])
        self.all_death_symbols = list(enumerate(all_symbols))
        self.combo = self.add_combo(
            self.grid,
            _("Select default death symbol"),
            4,
            "utf8.death-symbol",
            self.all_death_symbols,
            callback=self.utf8_update_death_symbol,
            valueactive=False,
        )
        self.utf8_show_example()
        self.show_default_symbols()

        return _("Genealogical Symbols"), self.grid

    def activate_change_font(self, obj=None):
        self.uistate.reload_symbols()
        self.show_default_symbols()
        self.uistate.emit("font-changed")

    def utf8_show_example(self):
        try:
            # remove the old messages with old font
            self.grid.remove_row(7)
            self.grid.remove_row(6)
            self.grid.remove_row(5)
        except:
            pass
        font = config.get("utf8.selected-font")
        symbols = Symbols()

        self.sym_buf = Gtk.TextBuffer()
        self.sym_text = Gtk.TextView.new_with_buffer(self.sym_buf)
        self.sym_text.set_has_tooltip(True)
        self.sym_text.props.halign = Gtk.Align.START
        self.sym_text.connect("query_tooltip", self.sym_tooltip)
        for tooltip, text, _tsym in symbols.all_symbols:
            text = " " + text + " "
            tag = self.sym_buf.create_tag(tag_name=tooltip, font=font, size_points=16.0)
            _iter = self.sym_buf.get_end_iter()
            self.sym_buf.insert_with_tags(_iter, text, tag)

        death_symbl = config.get("utf8.death-symbol")
        text = " " + symbols.get_death_symbol_for_char(death_symbl) + " "
        tooltip = _("Death:") + "\n" + symbols.get_death_symbol_name(death_symbl)
        tag = self.sym_buf.create_tag(tag_name=tooltip, font=font, size_points=14.0)
        _iter = self.sym_buf.get_end_iter()
        self.sym_buf.insert_with_tags(_iter, text, tag)
        self.sym_text.set_editable(False)
        self.grid.attach(self.sym_text, 1, 6, 8, 1)
        self.sym_text.show()
        self.show_default_symbols()

    def sym_tooltip(self, widget, w_x, w_y, key_mode, tooltip):
        """show a tooltip for each genealogic symbol"""
        if key_mode:
            offset = self.sym_buf.props.cursor_position
            iter_ = self.sym_buf.get_iter_at_offset(offset)
        else:
            # x. y are valid
            b_x, b_y = self.sym_text.window_to_buffer_coords(
                Gtk.TextWindowType.TEXT, w_x, w_y
            )
            iter_ = self.sym_text.get_iter_at_position(b_x, b_y)
            if isinstance(iter_, tuple):
                iter_ = iter_.iter
        tags = iter_.get_tags()
        if tags:
            tooltip.set_text(tags[0].props.name)
            return True  # if tooltip is to be shown
        return False

    def utf8_update_death_symbol(self, obj, constant):
        entry = obj.get_active()
        config.set(constant, entry)
        self.utf8_show_example()
        self.uistate.emit("font-changed")

    def symbol_value_change(self, obj, constant):
        entry = obj.get_text()
        config.set(constant, entry)
        idx = 0
        for symbol in self.symbols:
            if obj == self.symbols[symbol]:
                self.set_substitution_symbol(self.symbol_list[idx][1], entry)
            idx += 1

    def reset_substitution_symbol(self, *args):
        """Preview symbol substitutions before restoring their reset values."""
        before = {key: config.get(key) for key in SYMBOL_RESET_VALUES}
        labels = {key: label for label, key, _, _ in self.symbol_list}
        changes = [
            (labels[key], key, before[key], value)
            for key, value in SYMBOL_RESET_VALUES.items()
            if before[key] != value
        ]
        if not changes:
            OkDialog(
                _("Genealogical symbols already use their reset values"),
                _("The displayed symbol substitutions are unchanged."),
                parent=self.window,
            )
            return

        dialog = Gtk.Dialog(
            title=_("Review genealogical symbol reset"),
            transient_for=self.window,
            destroy_with_parent=True,
        )
        dialog.set_modal(True)
        dialog.set_default_size(620, 460)
        dialog.get_style_context().add_class("gramps-managed-window")
        dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Restore these symbols"), Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        content = dialog.get_content_area()
        content.set_border_width(16)
        content.set_spacing(12)
        content.pack_start(
            Gtk.Label(
                label=_("Review the current and proposed text for each substitution."),
                xalign=0,
            ),
            False,
            False,
            0,
        )
        grid = Gtk.Grid(column_spacing=18, row_spacing=8)
        for column, title in enumerate(
            (_("Event"), _("Current text"), _("Proposed text"))
        ):
            heading = Gtk.Label(label=title, xalign=0)
            heading.get_style_context().add_class("gramps-person-section")
            grid.attach(heading, column, 0, 1, 1)
        for row, (label, _key, current, proposed) in enumerate(changes, 1):
            for column, text in enumerate(
                (
                    label,
                    current if current else _("(empty string)"),
                    proposed if proposed else _("(empty string)"),
                )
            ):
                value = Gtk.Label(label=text, xalign=0)
                value.set_selectable(True)
                value.set_line_wrap(True)
                value.set_max_width_chars(32)
                value.set_hexpand(True)
                grid.attach(value, column, row, 1, 1)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(grid)
        content.pack_start(scroll, True, True, 0)
        dialog.show_all()
        try:
            response = dialog.run()
        finally:
            dialog.destroy()
        if response != Gtk.ResponseType.ACCEPT or not self.window.get_visible():
            return
        if any(config.get(key) != value for key, value in before.items()):
            ErrorDialog(
                _("Genealogical symbol settings changed"),
                _("Review the reset again before restoring these symbols."),
                parent=self.window,
            )
            return
        for _label, key, _current, proposed in changes:
            self.set_substitution_symbol(key, proposed)
        self.show_default_symbols()

    def show_default_symbols(self):
        # prepare scrolled window for symbols
        try:
            self.grid.remove_row(7)
            self.symbols_grid.remove_row(5)
            self.symbols_grid.remove_row(4)
            self.symbols_grid.remove_row(3)
            self.symbols_grid.remove_row(2)
            self.symbols_grid.remove_row(1)
            self.symbols_grid.remove_row(0)
        except:
            pass

        scroll_window = Gtk.ScrolledWindow()
        scroll_window.add(self.symbols_grid)
        scroll_window.set_vexpand(True)
        scroll_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.grid.attach(scroll_window, 0, 7, 5, 1)
        if self.symbols_grid and self.uistate.symbols:
            self.symbols_grid.set_sensitive(False)
        else:
            self.symbols_grid.set_sensitive(True)
        self.symbol_list = [
            (_("Birth"), "utf8.birth-symbol", 1, 1),
            (_("Baptism"), "utf8.baptism-symbol", 1, 3),
            (_("Engaged"), "utf8.engaged-symbol", 2, 1),
            (_("Marriage"), "utf8.marriage-symbol", 2, 3),
            (_("Partner"), "utf8.partner-symbol", 3, 1),
            (_("Divorce"), "utf8.divorce-symbol", 3, 3),
            (_("Death"), "utf8.dead-symbol", 4, 1),
            (_("Killed"), "utf8.killed-symbol", 4, 3),
            (_("Buried"), "utf8.buried-symbol", 5, 1),
            (_("Cremated/Funeral urn"), "utf8.cremated-symbol", 5, 3),
        ]
        symbol_title = _("Default genealogy symbols replacement")

        symbol_label = Gtk.Label()
        symbol_label.set_halign(Gtk.Align.START)
        symbol_label.set_markup(_("<b>%s</b>") % symbol_title)
        self.symbols_grid.attach(symbol_label, 0, 0, 3, 1)

        symbol_reset = _("Restore to defaults")
        button = Gtk.Button(label=symbol_reset)
        button.connect("clicked", self.reset_substitution_symbol)
        self.symbols_grid.attach(button, 4, 0, 4, 1)

        symbol_tooltip = _(
            "You can set any text you want for this field."
            "\nYou can drag and drop a symbol from the symbol "
            "list above.\nIt will be visible only if your font "
            "contains this glyph."
        )

        # add symbols values to scrolled window
        self.symbols = {}
        for symbol in self.symbol_list:
            self.symbols[symbol[0]] = entry = self.add_entry(
                self.symbols_grid,
                symbol[0],
                symbol[2],
                symbol[1],
                self.symbol_value_change,
                col_attach=symbol[3],
            )
            entry.set_tooltip_text(symbol_tooltip)
            entry.set_max_width_chars(12)
            entry.set_width_chars(12)
            entry.set_halign(Gtk.Align.START)
        scroll_window.show_all()

    def set_substitution_symbol(self, symbol, value):
        """set the substitution symbol to string"""
        config.set(symbol, value)
        self.uistate.emit("font-changed")
