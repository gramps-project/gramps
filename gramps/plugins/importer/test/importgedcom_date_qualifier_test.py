#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2027  Kevin White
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

"""Tests for the EST, CAL and INT date qualifiers in GEDCOM import."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import io
import os
import tempfile
import unittest

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.cli.user import User as CliUser
from gramps.gen.db.utils import import_as_dict
from gramps.gen.lib import Date

GEDCOM = """\
0 HEAD
1 SOUR Test
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
0 @I1@ INDI
1 NAME John /Smith/
1 BIRT
2 DATE %s
0 TRLR
"""


# ------------------------------------------------------------
#
# GedcomDateQualifierTest
#
# ------------------------------------------------------------
class GedcomDateQualifierTest(unittest.TestCase):
    """
    GEDCOM writes the qualifiers in capitals, but some programs, such as
    Legacy Family Tree, write "Est 1844".
    """

    def import_date(self, text: str) -> Date:
        """Import a birth with this DATE value and return its date."""
        handle, path = tempfile.mkstemp(suffix=".ged", text=True)
        self.addCleanup(os.unlink, path)
        with os.fdopen(handle, "w", encoding="utf-8") as gedcom:
            gedcom.write(GEDCOM % text)
        user = CliUser(error=io.StringIO(), callback=lambda *args: None)
        user._fileout = io.StringIO()
        db = import_as_dict(path, user)
        self.assertIsNotNone(db)
        (event,) = db.iter_events()
        return event.get_date_object()

    def check(
        self, text: str, quality: int, modifier: int = Date.MOD_NONE, year: int = 1844
    ) -> None:
        """Check the quality, modifier and year of an imported date."""
        with self.subTest(text=text):
            date = self.import_date(text)
            self.assertEqual(date.get_quality(), quality)
            self.assertEqual(date.get_modifier(), modifier)
            self.assertEqual(date.get_year(), year)

    def test_estimated(self) -> None:
        """An estimated date stays estimated in any case."""
        for text in ("EST 1844", "Est 1844", "est 1844"):
            self.check(text, Date.QUAL_ESTIMATED)

    def test_calculated(self) -> None:
        """A calculated date is a usable, calculated date in any case."""
        for text in ("CAL 1844", "Cal 1844", "cal 3 MAR 1844"):
            self.check(text, Date.QUAL_CALCULATED)

    def test_interpreted(self) -> None:
        """An interpreted date is a usable, calculated date in any case."""
        for text in ("INT 1844", "Int 1844"):
            self.check(text, Date.QUAL_CALCULATED)

    def test_with_modifier(self) -> None:
        """A qualifier before a modifier or a range is kept as well."""
        self.check("Est Bef 1844", Date.QUAL_ESTIMATED, Date.MOD_BEFORE)
        self.check("Est Bet 1840 and 1844", Date.QUAL_ESTIMATED, Date.MOD_RANGE, 1840)

    def test_no_qualifier(self) -> None:
        """A date without a qualifier is not changed."""
        self.check("1844", Date.QUAL_NONE)
        self.check("Abt 1844", Date.QUAL_NONE, Date.MOD_ABOUT)


if __name__ == "__main__":
    unittest.main()
