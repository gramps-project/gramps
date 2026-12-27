#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Tobias Svensson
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
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#

"""Regression tests for the Swedish relationship calculator."""

# -------------------------------------------------------------------------
# Python modules
# -------------------------------------------------------------------------
import unittest

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.lib import Person
from gramps.plugins.rel.rel_sv import RelationshipCalculator


# -------------------------------------------------------------------------
#
# SwedishRelationshipTest
#
# -------------------------------------------------------------------------
class SwedishRelationshipTest(unittest.TestCase):
    """Test direct ancestor labels, including a partner's ancestors."""

    def test_partner_ancestors(self) -> None:
        """A partner's ancestors have the partner prefix at the start."""
        calculator = RelationshipCalculator()
        cases = (
            ("ff", Person.MALE, "partners farfar"),
            ("fm", Person.FEMALE, "partners farmor"),
            ("mmm", Person.FEMALE, "partners mormors mor"),
            ("ffff", Person.MALE, "partners farfars farfar"),
        )
        for path, gender, expected in cases:
            with self.subTest(path=path):
                self.assertEqual(
                    calculator.get_single_relationship_string(
                        len(path), 0, Person.MALE, gender, path, "", in_law_a=True
                    ),
                    expected,
                )

    def test_partner_parents(self) -> None:
        """The conventional labels svärfar and svärmor remain unchanged."""
        calculator = RelationshipCalculator()
        for path, gender, expected in (
            ("f", Person.MALE, "svärfar"),
            ("m", Person.FEMALE, "svärmor"),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    calculator.get_single_relationship_string(
                        1, 0, Person.MALE, gender, path, "", in_law_a=True
                    ),
                    expected,
                )

    def test_own_ancestors(self) -> None:
        """Biological ancestor labels do not gain the partner prefix."""
        calculator = RelationshipCalculator()
        for path, gender, expected in (
            ("ff", Person.MALE, "farfar"),
            ("fm", Person.FEMALE, "farmor"),
            ("ffff", Person.MALE, "farfars farfar"),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    calculator.get_single_relationship_string(
                        len(path), 0, Person.MALE, gender, path, ""
                    ),
                    expected,
                )


if __name__ == "__main__":
    unittest.main()
