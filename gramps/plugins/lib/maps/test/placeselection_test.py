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
"""Test place choice origins and unchanged callback values."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import unittest
from typing import Any, cast

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.plugins.lib.maps.placechoices import (
    apply_place_choice_background,
    place_choice_background,
    place_choice_rows,
)


class _Renderer:
    """Capture renderer properties set by the GTK cell-data callback."""

    def __init__(self) -> None:
        self.properties: dict[str, object] = {}

    def set_property(self, name: str, value: object) -> None:
        """Store a property update for assertion without creating a window."""
        self.properties[name] = value


class PlaceSelectionOriginTest(unittest.TestCase):
    """Keep origin labels attached to place data across table sorting."""

    def test_all_origins_preserve_the_original_callback_fields(self) -> None:
        """Each choice gets an origin after its unchanged five-field payload."""
        current = ("<b>Current country</b>", "State", "County", "Other", "H1")
        nearby = ("Nearby country", "State", "County", "Place", "Other")
        geocoding = ("Geo country", "State", "Town", "Name", "")
        rows = place_choice_rows(current, [nearby], geocoding, "Create empty place")

        self.assertEqual(
            [row[5] for row in rows],
            [
                "Current values",
                "Nearby stored place",
                "Geocoding suggestion",
                "New blank place",
            ],
        )
        self.assertEqual(rows[0][:5], current)
        self.assertEqual(rows[1][:5], nearby)
        self.assertEqual(rows[2][:5], geocoding)
        self.assertEqual(rows[3][:5], ("Create empty place", "", "...", "", None))

        rows.sort(key=lambda row: row[0] or "")
        self.assertEqual(
            {row[0]: row[5] for row in rows},
            {
                current[0]: "Current values",
                nearby[0]: "Nearby stored place",
                geocoding[0]: "Geocoding suggestion",
                "Create empty place": "New blank place",
            },
        )

    def test_missing_geocoding_and_nearby_choices_stay_absent(self) -> None:
        """Unavailable services and empty local matches add no invented rows."""
        rows = place_choice_rows(None, [], None, "Create empty place")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][5], "New blank place")
        self.assertEqual(rows[0][:5], ("Create empty place", "", "...", "", None))

    def test_literal_place_names_remain_data_and_origin_highlights_are_separate(
        self,
    ) -> None:
        """Markup-like names stay literal while origin styling stays presentational."""
        current = ("North & South", "<Old Town>", '"The Bay"', "Harbour & Pier", "H1")
        nearby = ("<County>", "<b>Harbour</b>", "Côte d’Azur", "港町", "Other")
        geocoding = ("North & South", "<Old Town>", '"The Bay"', "Harbour & Pier", "")
        rows = place_choice_rows(current, [nearby], geocoding, "Create empty place")

        self.assertEqual(rows[0][:5], current)
        self.assertEqual(rows[1][:5], nearby)
        self.assertEqual(rows[2][:5], geocoding)
        self.assertEqual(rows[1][1], "<b>Harbour</b>")
        self.assertEqual(place_choice_background(rows[0][5]), "green")
        self.assertIsNone(place_choice_background(rows[1][5]))
        self.assertEqual(place_choice_background(rows[2][5]), "red")

        rows.sort(key=lambda row: row[0] or "")
        self.assertEqual(
            {row[5]: row[:5] for row in rows},
            {
                "Current values": current,
                "Nearby stored place": nearby,
                "Geocoding suggestion": geocoding,
                "New blank place": ("Create empty place", "", "...", "", None),
            },
        )

    def test_renderer_applies_origin_background_without_markup(self) -> None:
        """The renderer style depends on origin and never parses place text."""
        for origin, expected in (
            ("Current values", "green"),
            ("Geocoding suggestion", "red"),
            ("Nearby stored place", None),
        ):
            with self.subTest(origin=origin):
                renderer = _Renderer()
                apply_place_choice_background(cast(Any, renderer), origin)
                self.assertEqual(
                    renderer.properties["background-set"], expected is not None
                )
                if expected is not None:
                    self.assertEqual(renderer.properties["background"], expected)
                else:
                    self.assertNotIn("background", renderer.properties)


if __name__ == "__main__":
    unittest.main()
