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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Build geography choices without changing the place-selection callback row."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterable
from typing import Any

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

ChoiceField = str | None
ChoiceValues = tuple[ChoiceField, ChoiceField, ChoiceField, ChoiceField, ChoiceField]
PlaceChoiceRow = tuple[
    ChoiceField, ChoiceField, ChoiceField, ChoiceField, ChoiceField, str
]


def place_choice_background(origin: str) -> str | None:
    """Return highlight colors separately from literal place data."""
    return {
        _("Current values"): "green",
        _("Geocoding suggestion"): "red",
    }.get(origin)


def apply_place_choice_background(renderer: Any, origin: str) -> None:
    """Apply the origin highlight without interpreting the place text."""
    color = place_choice_background(origin)
    renderer.set_property("background-set", color is not None)
    if color is not None:
        renderer.set_property("background", color)


def place_choice_rows(
    current: ChoiceValues | None,
    nearby: Iterable[ChoiceValues],
    geocoding: ChoiceValues | None,
    blank_label: str,
) -> list[PlaceChoiceRow]:
    """Add a translated origin while retaining the original five callback fields."""
    rows = []
    if current is not None:
        rows.append((*current, _("Current values")))
    rows.extend((*values, _("Nearby stored place")) for values in nearby)
    if geocoding is not None:
        rows.append((*geocoding, _("Geocoding suggestion")))
    rows.append((blank_label, "", "...", "", None, _("New blank place")))
    return rows
