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
Tests that merging a name never loses detail: the tree's fuller given name
or surname is kept, and a name that is replaced is kept as an "Also Known
As" name.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import tempfile
import unittest
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.utils import import_as_dict
from gramps.gen.gwizard.gwizard_base import name_covers
from gramps.gen.gwizard.gwizardgedcom import GedGWizard
from gramps.gen.lib import NameType
from gramps.gen.user import User

HEADER = "0 HEAD\n1 CHAR UTF-8\n"
TRLR = "0 TRLR\n"


def person_ged(name: str) -> str:
    """One person record; name is GEDCOM style ("Thomas Edward /Baker/")."""
    return HEADER + "0 @I1@ INDI\n1 NAME %s\n1 SEX M\n" % name + TRLR


# ------------------------------------------------------------
#
# NameCoversTest
#
# ------------------------------------------------------------
class NameCoversTest(unittest.TestCase):
    """name_covers: does one name already hold everything in another?"""

    def test_covers(self) -> None:
        """Covers."""
        self.assertTrue(name_covers("Thomas Edward", "Thomas"))
        self.assertTrue(name_covers("Thomas Edward", "Thomas E."))
        self.assertTrue(name_covers("Thomas Edward", "Thomas E"))
        self.assertTrue(name_covers("Thomas Edward", "thomas edward"))
        self.assertTrue(name_covers("Thomas Edward", ""))

    def test_does_not_cover(self) -> None:
        """Does not cover."""
        self.assertFalse(name_covers("Thomas Edward", "Tom"))
        self.assertFalse(name_covers("Thomas", "Thomas Edward"))
        self.assertFalse(name_covers("Thomas Edward", "Edward Thomas"))
        self.assertFalse(name_covers("", "Thomas"))


# ------------------------------------------------------------
#
# NameMergeTest
#
# ------------------------------------------------------------
class NameMergeTest(unittest.TestCase):
    """Merging the incoming name into the tree's Thomas Edward Baker."""

    def setUp(self) -> None:
        """Prepare the fixtures for each test."""
        self._paths: list[str] = []
        self.db: Any = None
        self.gwizard: GedGWizard | None = None

    def tearDown(self) -> None:
        """Close the databases and delete the temporary files."""
        if self.gwizard is not None:
            source_db = self.gwizard.context.get("source_db")
            if source_db is not None:
                source_db.close()
        if self.db is not None:
            self.db.close()
        for path in self._paths:
            if os.path.exists(path):
                os.remove(path)

    def _write(self, text: str) -> str:
        """Write GEDCOM text to a temporary file and return its path."""
        with tempfile.NamedTemporaryFile(
            suffix=".ged", mode="w", encoding="utf-8", delete=False
        ) as handle:
            handle.write(text)
        self._paths.append(handle.name)
        return handle.name

    def _merge(
        self,
        incoming: str,
        resolutions: dict[str, str],
        tree: str = "Thomas Edward /Baker/",
    ) -> Any:
        """Merge the incoming person's name; return the tree's person."""
        self.db = import_as_dict(self._write(person_ged(tree)), User())
        self.gwizard = GedGWizard(self.db)
        self.gwizard.run_step("connect", gedcom_path=self._write(person_ged(incoming)))
        self.gwizard.run_step("load")
        source_db = self.gwizard.context["source_db"]
        (s_handle,) = list(source_db.iter_person_handles())
        (t_handle,) = list(self.db.iter_person_handles())
        self.assertTrue(
            self.gwizard.run_step(
                "apply",
                source_person_handle=s_handle,
                target_person_handle=t_handle,
                resolutions=resolutions,
            )
        )
        return self.db.get_person_from_handle(t_handle)

    @staticmethod
    def _names(person: Any) -> list[tuple[str, str, int]]:
        """Return (given, surname, type) of a person's alternate names."""
        return [
            (n.get_first_name(), n.get_surname(), int(n.get_type()))
            for n in person.get_alternate_names()
        ]

    def test_shorter_given_name_keeps_the_middle_name(self) -> None:
        """Shorter given name keeps the middle name."""
        person = self._merge("Thomas /Baker/", {"given_name": "source"})
        self.assertEqual(person.get_primary_name().get_first_name(), "Thomas Edward")
        self.assertEqual(self._names(person), [])

    def test_initial_keeps_the_middle_name(self) -> None:
        """Initial keeps the middle name."""
        person = self._merge("Thomas E. /Baker/", {"given_name": "source"})
        self.assertEqual(person.get_primary_name().get_first_name(), "Thomas Edward")

    def test_fuller_given_name_is_taken(self) -> None:
        """Fuller given name is taken."""
        person = self._merge("Thomas Edward Lee /Baker/", {"given_name": "source"})
        self.assertEqual(
            person.get_primary_name().get_first_name(), "Thomas Edward Lee"
        )
        # The old name is part of the new one, so it is not kept again.
        self.assertEqual(self._names(person), [])

    def test_different_given_name_keeps_the_old_one(self) -> None:
        """Different given name keeps the old one."""
        person = self._merge("Tom /Baker/", {"given_name": "source"})
        self.assertEqual(person.get_primary_name().get_first_name(), "Tom")
        self.assertEqual(
            self._names(person), [("Thomas Edward", "Baker", NameType.AKA)]
        )

    def test_different_surname_keeps_the_old_one(self) -> None:
        """Different surname keeps the old one."""
        person = self._merge("Thomas Edward /Bakker/", {"surname": "source"})
        self.assertEqual(person.get_primary_name().get_surname(), "Bakker")
        self.assertEqual(
            self._names(person), [("Thomas Edward", "Baker", NameType.AKA)]
        )

    def test_a_replaced_surname_keeps_its_prefix(self) -> None:
        """Replacing "van Berg" keeps it, as the new name has no "van"."""
        person = self._merge(
            "Jan /Berg Larsen/\n2 GIVN Jan\n2 SURN Berg Larsen",
            {"surname": "source"},
            tree="Jan /van Berg/\n2 GIVN Jan\n2 SPFX van\n2 SURN Berg",
        )
        self.assertEqual(person.get_primary_name().get_surname(), "Berg Larsen")
        (kept,) = person.get_alternate_names()
        self.assertEqual(kept.get_surname_list()[0].get_prefix(), "van")

    def test_suffix_and_title_are_compared_and_merged(self) -> None:
        """Jr and Dr are differences, and merging takes them."""
        person = self._merge(
            "Thomas Edward /Baker/ Jr\n2 NPFX Dr\n2 NSFX Jr", {"suffix": "source"}
        )
        self.assertEqual(person.get_primary_name().get_suffix(), "Jr")
        self.assertEqual(person.get_primary_name().get_title(), "")
        assert self.gwizard is not None
        (s_handle,) = self.gwizard.context["source_db"].iter_person_handles()
        rows = {
            row.field_type: row.status
            for row in self.gwizard.run_step(
                "compare",
                source_person_handle=s_handle,
                target_person_handle=person.handle,
            )
        }
        self.assertEqual(rows["suffix"], "match")
        self.assertEqual(rows["title"], "source_only")

    def test_an_empty_suffix_does_not_clear_the_tree(self) -> None:
        """The tree's Jr stays when the incoming person has none."""
        person = self._merge(
            "Thomas Edward /Baker/",
            {"suffix": "source", "title": "source"},
            tree="Thomas Edward /Baker/ Jr\n2 NSFX Jr",
        )
        self.assertEqual(person.get_primary_name().get_suffix(), "Jr")


if __name__ == "__main__":
    unittest.main()
