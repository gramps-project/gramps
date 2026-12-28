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
Tests that people who differ only by a place are found by the comparison.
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
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import import_as_dict
from gramps.gen.gwizard.gwizardgedcom import GedGWizard
from gramps.gen.user import User


def person_ged(birth_place: str, residence: str) -> str:
    """A file with one person, born and living at these places."""
    return (
        "0 HEAD\n1 CHAR UTF-8\n"
        "0 @I1@ INDI\n1 NAME John /Smith/\n1 SEX M\n"
        "1 BIRT\n2 DATE 1900\n2 PLAC %s\n"
        "1 RESI\n2 DATE 1920\n%s0 TRLR\n"
        % (birth_place, "2 PLAC %s\n" % residence if residence else "")
    )


# ------------------------------------------------------------
#
# PlaceCompareTest
#
# ------------------------------------------------------------
class PlaceCompareTest(unittest.TestCase):
    """Comparing one person whose dates are the same on both sides."""

    def _load(self, text: str) -> Any:
        """Return an in-memory tree holding this GEDCOM text."""
        with tempfile.NamedTemporaryFile(
            suffix=".ged", mode="w", encoding="utf-8", delete=False
        ) as handle:
            handle.write(text)
        self.addCleanup(os.remove, handle.name)
        db = import_as_dict(handle.name, User())
        assert db is not None
        self.addCleanup(db.close)
        return db

    def _differences(
        self, incoming: str, tree: str, titles: bool = True
    ) -> list[tuple[str, str]]:
        """Return the (field type, status) of the rows that do not match."""
        source_db, db = self._load(incoming), self._load(tree)
        if not titles:
            # As hierarchical places are: a name, and no title.
            for each in (source_db, db):
                with DbTxn("titles", each) as trans:
                    for place in list(each.iter_places()):
                        place.set_title("")
                        each.commit_place(place, trans)
        gwizard = GedGWizard(db)
        gwizard.context["source_db"] = source_db
        rows = gwizard.run_step(
            "compare",
            source_person_handle=next(iter(source_db.iter_person_handles())),
            target_person_handle=next(iter(db.iter_person_handles())),
        )
        return [(row.field_type, row.status) for row in rows if row.status != "match"]

    def test_same_places_match(self) -> None:
        """Nothing differs."""
        text = person_ged("Boston", "Salem")
        self.assertEqual(self._differences(text, text), [])

    def test_birth_place_without_a_title(self) -> None:
        """Two untitled birth places are told apart by name."""
        found = self._differences(
            person_ged("Chicago", "Salem"), person_ged("Boston", "Salem"), titles=False
        )
        self.assertEqual(found, [("birth_event", "differ")])

    def test_events_that_differ_only_by_place(self) -> None:
        """A 1920 residence elsewhere is a difference."""
        found = self._differences(
            person_ged("Boston", "Chicago"), person_ged("Boston", "Salem")
        )
        self.assertEqual(found, [("event", "differ")])

    def test_a_missing_incoming_place_is_no_difference(self) -> None:
        """The file has nothing to add when only the tree names the place."""
        found = self._differences(
            person_ged("Boston", ""), person_ged("Boston", "Salem")
        )
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
