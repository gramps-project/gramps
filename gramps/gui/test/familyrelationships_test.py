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
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Guard and selection tests for contextual family relationship staging."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from functools import partial
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.dbstate import DbState
from gramps.gen.errors import HandleError
from gramps.gen.lib import Family, Person
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gui.familyrelationships import add_person_relationship


# ------------------------------------------------------------
#
# AddPersonRelationshipTest
#
# ------------------------------------------------------------
class AddPersonRelationshipTest(unittest.TestCase):
    """Relationship staging rechecks the tree, person and exact family."""

    def setUp(self) -> None:
        """Build fictional records behind a lookup-only database."""
        self.records: dict[tuple[str, str], Person | Family] = {}
        self.database = Mock()
        self.database.is_open.return_value = True
        self.database.readonly = False
        self.database.get_person_from_handle.side_effect = partial(
            self.lookup, "Person"
        )
        self.database.get_family_from_handle.side_effect = partial(
            self.lookup, "Family"
        )
        self.person = Person()
        self.person.handle = PersonHandle("person")
        self.person.gramps_id = "I00001"
        self.records[("Person", "person")] = self.person
        self.family = Family()
        self.family.handle = FamilyHandle("parents")
        self.family.gramps_id = "F00001"
        self.records[("Family", "parents")] = self.family
        state = DbState()
        state.db = self.database
        self.manager = SimpleNamespace(
            dbstate=state,
            uistate=SimpleNamespace(window=None),
            hpane=SimpleNamespace(get_sensitive=lambda: True),
        )

    def lookup(self, kind: str, handle: str) -> Person | Family:
        """Match the database contract for a missing handle."""
        try:
            return self.records[kind, handle]
        except KeyError as error:
            raise HandleError(str(error)) from error

    def test_readonly_tree_is_rejected_before_selection(self) -> None:
        """A read-only tree never opens a selector or editor."""
        self.database.readonly = True
        with patch("gramps.gui.familyrelationships.SelectorFactory") as factory:
            error = add_person_relationship(
                self.manager, self.database, self.person.handle, "existing-parents"
            )
        self.assertIn("read-only", error)
        factory.assert_not_called()

    def test_unavailable_person_is_rejected(self) -> None:
        """A missing captured person is reported instead of staged."""
        error = add_person_relationship(
            self.manager, self.database, PersonHandle("missing"), "parents"
        )
        self.assertIn("unavailable", error)

    def test_existing_parents_cancel_writes_nothing(self) -> None:
        """Cancelling the family selector is silent and stages nothing."""
        with (
            patch("gramps.gui.familyrelationships.SelectorFactory") as factory,
            patch("gramps.gui.familyrelationships.review_relationship") as review,
        ):
            factory.return_value.return_value.run.return_value = None
            error = add_person_relationship(
                self.manager, self.database, self.person.handle, "existing-parents"
            )
        self.assertEqual(error, "")
        review.assert_not_called()

    def test_existing_parents_duplicate_is_rejected(self) -> None:
        """A family already linked to the person cannot be staged again."""
        self.person.add_parent_family_handle(self.family.handle)
        with (
            patch("gramps.gui.familyrelationships.SelectorFactory") as factory,
            patch("gramps.gui.familyrelationships.review_relationship") as review,
        ):
            factory.return_value.return_value.run.return_value = self.family
            error = add_person_relationship(
                self.manager, self.database, self.person.handle, "existing-parents"
            )
        self.assertIn("already linked", error)
        review.assert_not_called()

    def test_existing_parents_success_reviews_exact_family(self) -> None:
        """A selected family is reviewed for reuse without writing records."""
        with (
            patch("gramps.gui.familyrelationships.SelectorFactory") as factory,
            patch(
                "gramps.gui.familyrelationships.review_relationship", return_value=""
            ) as review,
        ):
            factory.return_value.return_value.run.return_value = self.family
            error = add_person_relationship(
                self.manager, self.database, self.person.handle, "existing-parents"
            )
        self.assertEqual(error, "")
        self.assertEqual(review.call_args.args[2], "existing-parents")
        self.assertIs(review.call_args.args[3], self.person)
        self.assertEqual(review.call_args.args[4], [self.family])
        self.assertTrue(review.call_args.args[5])

    def test_new_parents_reviews_a_new_empty_family(self) -> None:
        """New parents stage one unsaved family for the native editor."""
        with patch(
            "gramps.gui.familyrelationships.review_relationship", return_value=""
        ) as review:
            error = add_person_relationship(
                self.manager, self.database, self.person.handle, "parents"
            )
        self.assertEqual(error, "")
        families = review.call_args.args[4]
        self.assertEqual(len(families), 1)
        self.assertFalse(families[0].handle)

    def test_child_in_unrelated_family_is_rejected(self) -> None:
        """A captured family the person no longer belongs to is not reused."""
        with patch("gramps.gui.familyrelationships.review_relationship") as review:
            error = add_person_relationship(
                self.manager,
                self.database,
                self.person.handle,
                "child",
                self.family.handle,
            )
        self.assertIn("changed", error)
        review.assert_not_called()


if __name__ == "__main__":
    unittest.main()
