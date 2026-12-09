#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2001-2006  Donald N. Allingham
# Copyright (C) 2010       Jakim Friant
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
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.plug.docgen import StyleSheet

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# StyleComboBox
#
# -------------------------------------------------------------------------
class StyleComboBox(Gtk.ComboBox):
    """
    Derived from the ComboBox, this widget provides handling of Report
    Styles.
    """

    def __init__(self, model=None):
        """
        Initialize the combobox, building the display column.
        """
        Gtk.ComboBox.__init__(self)
        self.set_model(model)
        cell = Gtk.CellRendererText()
        self.pack_start(cell, True)
        self.add_attribute(cell, "text", 0)

    def set(self, style_map: dict[str, StyleSheet], default: str | None) -> None:
        """
        Set the options for the ComboBox, using the passed style
        map as the data.

        @param style_map: dictionary of style names and the corresponding
            style sheet
        @type style_map: dictionary
        @param default: Default selection in the ComboBox
        @type default: str
        """
        self.store = Gtk.ListStore(GObject.TYPE_STRING, GObject.TYPE_STRING)
        self.set_model(self.store)
        self.style_map = style_map
        start_index = -1
        selected = default if default in style_map else "default"
        keys = sorted(key for key in style_map if key != "default")
        if "default" in style_map:
            keys.insert(0, "default")
        for index, key in enumerate(keys):
            label = _("default") if key == "default" else key
            if key == "default" and label in style_map and label != "default":
                label = _("%s (built-in)") % label
            self.store.append(row=[label, key])
            if key == selected:
                start_index = index

        self.set_active(start_index)

    def get_value(self) -> tuple[str, StyleSheet] | None:
        """
        Return the selected key (style sheet name).

        @returns: Returns the name of the selected style sheet
        @rtype: str
        """
        active = self.get_active()
        if active < 0:
            return None
        key = str(self.store[active][1])
        if key not in self.style_map:
            key = "default"
        sheet = self.style_map.get(key)
        return (key, sheet) if sheet is not None else None
