#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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

"""unittest for grampstype"""

from __future__ import annotations
import unittest

from ..grampstype import GrampsType, GrampsTypeValue

# some simple map items to test with
vals = "zz ab cd ef".split()
keys = list(range(len(vals)))
MAP = [(k, v * 2, v) for (k, v) in zip(keys, vals)]
BLIST = [1, 3]


class GT0(GrampsType):
    _DEFAULT = 1  # just avoiding the pre-coded 0
    _CUSTOM = 3  # just avoiding the pre-coded 0
    _DATAMAP = MAP


# NOTE: this type of code might be used in a migration utility
#   to allow conversions or other handling of retired type-values
# A migration utility might instantiate several of these with
#   varying blacklist-specs
class GT1(GT0):
    _BLACKLIST: list[int] | None = BLIST


class GT2(GT1):
    _BLACKLIST = None


class Test1(unittest.TestCase):
    def test_custom_label_survives_all_representations(self) -> None:
        """Copy a custom code without falling back to a standard label."""
        custom = GT0("Fictional Ω")
        for source in (custom, custom.get_object_state(), custom.serialize()):
            with self.subTest(source=source):
                copy = GT0(source)
                self.assertEqual(copy, custom)
                self.assertEqual(copy.xml_str(), "Fictional Ω")
                self.assertEqual(copy.serialize(), (3, "Fictional Ω"))
        self.assertNotEqual(custom, None)
        self.assertNotEqual(GT0(), ())
        self.assertNotEqual(GT0(), object())

    # some basic tests
    def test_basic(self) -> None:
        """The concrete type receives all non-retired codes."""
        self.gt = GT0()
        self.assertTrue(isinstance(self.gt, GrampsType))
        # spot-check that MAPs get built
        e = len(keys)
        g = len(self.gt._E2IMAP)
        self.assertEqual(g, e)

    # init sets values for int, str, tuple
    # (we ignore instance here -- maybe SB tested, too?)
    # this test depends on having _DEFAULT=1, _CUSTOM=3
    # NB: tuple tests w/ lengths < 2 fail before release 10403
    def test_init_value(self) -> None:
        """Keep default, standard and custom codes distinguishable."""
        examples: tuple[tuple[GrampsTypeValue, int, str], ...] = (
            (None, 1, "abab"),  # all DEFAULT
            (0, 0, "zzzz"),
            (1, 1, "abab"),
            ("efef", 3, "efef"),  # matches CUSTOM
            ("zzzz", 0, "zzzz"),
            ("x", 3, "x"),  # nomatch gives CUSTOM
            ("", 3, ""),  # nomatch gives CUSTOM
            ((0, "zero"), 0, "zzzz"),  # normal behavior
            ((2,), 2, "cdcd"),  # DEFAULT-string, just like int
            ((), 1, "abab"),  # DEFAULT-pair
        )
        for source, code, label in examples:
            record = GT0(source)
            self.assertEqual(record.value, code)
            self.assertEqual(record.string, label)


# test blacklist functionality added to enable fix of bug #1680
class Test2(unittest.TestCase):
    def test_blacklist(self) -> None:
        """Type-specific exclusions must not be inherited when reset."""
        self.gt = GT1()
        # check that MAPs have lengths reduced by blacklist
        e = len(keys) - len(BLIST)
        g = len(self.gt._E2IMAP)
        self.assertEqual(g, e)

        self.ub = GT2()
        # check that these MAPS are now un-blacklisted
        e = len(keys)
        g = len(self.ub._E2IMAP)
        self.assertEqual(g, e)


if __name__ == "__main__":
    unittest.main()
