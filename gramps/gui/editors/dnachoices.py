#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Populate native DNA choices without rewriting an unfamiliar stored value."""

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext


def recorded_dna_choice(
    combo: Gtk.ComboBoxText, choices: list[tuple[str, str]], value: str, readonly: bool
) -> None:
    """Select literal stored IDs before callers connect their change handlers."""
    combo.remove_all()
    for identifier, label in choices:
        combo.append(identifier, label)
    if value not in {identifier for identifier, _label in choices}:
        combo.append(value, _("Recorded value: %s") % (value or _("Not recorded")))
    combo.set_active_id(value)
    combo.set_sensitive(not readonly)
