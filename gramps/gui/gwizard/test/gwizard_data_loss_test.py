#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#

"""
Tests for the merge dialog's data-loss check (the "Confirm Data Loss" prompt).

An incoming non-vital event such as a Residence is always added to the tree
person (or merged into the same event without clearing anything), so it must
never be reported as losing a date, even when its date is blank and the tree
already has dated events of that type.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import unittest
from types import SimpleNamespace
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.lib import Name, Person, Surname
from gramps.gui.gwizard.gwizardmergedialog import (
    GWizardMergeDialog,
    known_first_name,
)


def _person(first: str, surname: str) -> Person:
    """
    Build a person with one primary name.
    """
    name = Name()
    name.first_name = first
    surn = Surname()
    surn.set_surname(surname)
    name.add_surname(surn)
    person = Person()
    person.set_primary_name(name)
    return person


def _dialog(resolutions: dict[str, str], source: Person, target: Person | None) -> Any:
    """
    Return a stand-in for the merge dialog holding only what the check reads.

    The check is called unbound on it, so no Gtk window is built.
    """
    return SimpleNamespace(
        _resolutions=resolutions,
        source_person=source,
        target_person=target,
        source_db=None,
        target_db=None,
    )


# ------------------------------------------------------------
#
# GWizardDataLossTest
#
# ------------------------------------------------------------
class GWizardDataLossTest(unittest.TestCase):
    """The Confirm Data Loss check only warns about data that would be lost."""

    def test_incoming_event_never_warns(self) -> None:
        """
        Accepting an incoming Residence with a blank date warns about nothing:
        it is added beside the tree's dated Residences, not put in their place.
        """
        dlg = _dialog(
            {"event:incoming-residence": "source"},
            _person("John", "Smith"),
            _person("John", "Smith"),
        )
        self.assertEqual(GWizardMergeDialog._check_data_loss(dlg), [])

    def test_later_fields_are_still_checked(self) -> None:
        """
        An accepted event does not stop the check: a nickname that replaces
        the tree's is still reported, with both values.
        """
        source, target = _person("John", "Smith"), _person("John", "Smith")
        source.get_primary_name().set_nick_name("Jack")
        target.get_primary_name().set_nick_name("Johnny")
        dlg = _dialog(
            {"event:incoming-residence": "source", "nickname": "source"},
            source,
            target,
        )
        warnings = GWizardMergeDialog._check_data_loss(dlg)
        self.assertEqual(len(warnings), 1)
        self.assertIn("Johnny", warnings[0])
        self.assertIn("Jack", warnings[0])

    def test_what_the_merge_keeps_is_not_reported(self) -> None:
        """
        Births, deaths and names are merged without losing the tree's values,
        and an empty incoming value clears nothing, so none of them warn.
        """
        source, target = _person("", "Smyth"), _person("John", "Smith")
        target.get_primary_name().set_suffix("Jr")
        keys = ("birth_event", "death_event", "given_name", "surname", "suffix")
        dlg = _dialog(dict.fromkeys(keys, "source"), source, target)
        self.assertEqual(GWizardMergeDialog._check_data_loss(dlg), [])

    def test_no_target_person_warns_nothing(self) -> None:
        """Adding as a new person cannot lose anything in the tree."""
        dlg = _dialog({"given_name": "source"}, _person("", "Smith"), None)
        self.assertEqual(GWizardMergeDialog._check_data_loss(dlg), [])


# ------------------------------------------------------------
#
# KnownFirstNameTest
#
# ------------------------------------------------------------
class KnownFirstNameTest(unittest.TestCase):
    """The remark on an incoming first name the tree lists as another name."""

    def setUp(self) -> None:
        """A Margaret with a nickname, a call name and an alternate name."""
        self.person = _person("Margaret Ann", "Brown")
        self.person.get_primary_name().set_nick_name("Peggy, Meg")
        self.person.get_primary_name().set_call_name("Ann")
        self.person.add_alternate_name(_person("Greta", "Brown").get_primary_name())

    def test_says_what_the_name_is(self) -> None:
        """A name the tree has is given with its kind."""
        for incoming, expected in (
            ("Peggy", '"Peggy" (nickname)'),
            ("MEG Louise", '"Meg" (nickname)'),
            ("Ann", '"Ann" (call name)'),
            ("Greta", '"Greta" (alternate name)'),
        ):
            self.assertEqual(known_first_name(incoming, self.person), expected)

    def test_nothing_for_other_names(self) -> None:
        """The person's own first name, a strange one and none say nothing."""
        for incoming in ("Margaret", "Margaret Louise", "Edith", ""):
            self.assertEqual(known_first_name(incoming, self.person), "")


if __name__ == "__main__":
    unittest.main()
