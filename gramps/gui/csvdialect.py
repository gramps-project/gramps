#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2021-      Serge Noiraud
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
# gui/csvdialect.py

"""
Choose the shared CSV format for import and export.
"""

# -------------------------------------------------------------------------
#
# python modules
#
# -------------------------------------------------------------------------
import logging
import csv

# -------------------------------------------------------------------------
#
# GTK modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
#  -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.utils.csvdialect import (
    CUSTOM_DIALECT,
    normalise_csv_dialect,
    resolve_csv_dialect,
)

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(".CsvDialect")

CSV_DELIMITERS = {
    ",": ",",
    ";": ";",
    ":": ":",
    "|": "|",
    "\t": _("Tab", "character"),
}


# -------------------------------------------------------------------------
#
# CsvDialect
#
# -------------------------------------------------------------------------
class CsvDialect(Gtk.Box):
    """
    Choose a registered CSV dialect or a custom delimiter.
    """

    def __init__(self) -> None:
        """Display saved choices without publishing changes during construction."""
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)
        hbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        hbox.set_spacing(10)
        hbox.pack_start(Gtk.Label(label=_("Choose your dialect")), False, False, 0)
        comment = Gtk.Label(
            label=_(
                "Changes are immediate.\n"
                "These settings are used for CSV import, import review, "
                "list export and genealogy export."
            )
        )
        comment.set_justify(Gtk.Justification.LEFT)
        comment.set_line_wrap(True)
        comment.set_xalign(0)
        hbox.pack_start(comment, False, False, 0)
        hbox.pack_start(Gtk.Label(label=" "), False, True, 0)

        self.pack_start(hbox, True, True, 0)

        self.dialect = config.get("csv.dialect")
        self.delimiter = config.get("csv.delimiter")

        self.dialects = [key for key in csv.list_dialects() if key != CUSTOM_DIALECT]
        self.dialects.append(CUSTOM_DIALECT)
        self.buttons = []
        self._button_keys = {}
        button = None
        self.entry = Gtk.ComboBox()
        try:
            selected_key = normalise_csv_dialect(self.dialect)
        except ValueError:
            selected_key = None

        if selected_key not in self.dialects:
            button = Gtk.RadioButton.new_with_label_from_widget(
                None, _("Unavailable saved format: %s") % repr(self.dialect)
            )
            button.set_active(True)
            button.set_sensitive(False)
            hbox.pack_start(button, False, True, 0)
            self.buttons.append(button)

        for dialect in self.dialects:
            title = _("Custom") if dialect == CUSTOM_DIALECT else dialect
            button = Gtk.RadioButton.new_with_label_from_widget(button, title)
            self.buttons.append(button)
            self._button_keys[button] = dialect
            hbox.pack_start(button, False, True, 0)
            if dialect == selected_key:
                button.set_active(True)

        lwidget = Gtk.Label(label=_("_Delimiter:"), use_underline=True)
        lwidget.set_mnemonic_widget(self.entry)
        hbox.pack_start(lwidget, False, False, 0)

        store = Gtk.ListStore(object, str)
        default = -1
        for index, (key, value) in enumerate(CSV_DELIMITERS.items()):
            store.append((key, value))
            if key == self.delimiter:
                default = index
        if default == -1:
            default = len(store)
            store.append(
                (self.delimiter, _("Saved delimiter: %s") % repr(self.delimiter))
            )
        self.entry.set_model(store)
        cell = Gtk.CellRendererText()
        self.entry.pack_start(cell, True)
        self.entry.add_attribute(cell, "text", 1)
        self.entry.set_active(default)
        self.entry.set_hexpand(False)
        hbox.pack_start(self.entry, False, True, 0)
        self.entry.set_sensitive(selected_key == CUSTOM_DIALECT)
        self.message = Gtk.Label()
        self.message.set_xalign(0)
        self.message.set_line_wrap(True)
        self.message.set_selectable(True)
        hbox.pack_start(self.message, False, False, 0)
        self._show_current_settings()
        for radio, key in self._button_keys.items():
            radio.connect("toggled", self.cb_dialect_toggled, key)
        self.entry.connect("changed", self.cb_delimiter_changed)

    def _show_current_settings(self, detail: str = "") -> None:
        """Explain unresolved preferences without substituting another format."""
        self.dialect = config.get("csv.dialect")
        self.delimiter = config.get("csv.delimiter")
        try:
            key = normalise_csv_dialect(self.dialect)
            self.entry.set_sensitive(key == CUSTOM_DIALECT)
            resolve_csv_dialect(self.dialect, self.delimiter)
        except ValueError as error:
            detail = str(error) if not detail else detail + "\n" + str(error)
        self.message.set_text(detail)

    def _set_setting(self, key: str, value: str) -> bool:
        """Publish one deliberate choice and retain notification failures."""
        try:
            config.set(key, value)
        except Exception as error:
            LOG.exception("Could not finish updating CSV setting %s", key)
            applied = config.get(key) == value
            detail = (
                _(
                    "The CSV choice is applied for this session, but a settings "
                    "notification failed: %s"
                )
                if applied
                else _("The CSV choice could not be applied: %s")
            ) % str(error)
            self._show_current_settings(detail)
            return False
        self._show_current_settings()
        return True

    def cb_delimiter_changed(self, obj: Gtk.ComboBox) -> None:
        """Apply an explicitly selected valid delimiter through the native keys."""
        sep_iter = obj.get_active_iter()
        if sep_iter is not None:
            model = obj.get_model()
            sep = model[sep_iter][0]
            try:
                resolve_csv_dialect(CUSTOM_DIALECT, sep)
            except ValueError as error:
                self.message.set_text(str(error))
                return
            if self._set_setting("csv.delimiter", sep):
                try:
                    key = normalise_csv_dialect(config.get("csv.dialect"))
                except ValueError:
                    return
                if key == CUSTOM_DIALECT:
                    self._set_setting("csv.dialect", CUSTOM_DIALECT)

    def cb_dialect_toggled(self, obj: Gtk.RadioButton, key: str) -> None:
        """Apply a stable format identity instead of its translated button label."""
        if obj.get_active():
            if key == CUSTOM_DIALECT:
                self._set_setting("csv.dialect", key)
                return
            try:
                resolve_csv_dialect(key, config.get("csv.delimiter"))
            except ValueError as error:
                self.entry.set_sensitive(key == CUSTOM_DIALECT)
                self.message.set_text(str(error))
                return
            self._set_setting("csv.dialect", key)

    def on_changed(self, obj: Gtk.ComboBox) -> None:
        """Retain the original delimiter callback entry point for extensions."""
        self.cb_delimiter_changed(obj)

    def on_toggled(self, obj: Gtk.RadioButton, entry: Gtk.ComboBox) -> None:
        """Retain the original radio callback without persisting display text."""
        key = self._button_keys.get(obj)
        if key is not None:
            self.cb_dialect_toggled(obj, key)
