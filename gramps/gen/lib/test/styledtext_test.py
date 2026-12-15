#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2017  Paul Culley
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

"""unittest for styledtext"""

import unittest
from copy import deepcopy

from ..note import Note
from ..styledtext import StyledText
from ..styledtexttag import StyledTextTag
from ..styledtexttagtype import StyledTextTagType


class Test1(unittest.TestCase):
    T1 = StyledTextTag(StyledTextTagType(1), "v1", [(0, 2), (2, 4), (4, 6)])
    T2 = StyledTextTag(StyledTextTagType(2), "v2", [(1, 3), (3, 5), (0, 7)])
    T3 = StyledTextTag(StyledTextTagType(0), "v3", [(0, 1)])
    T4 = StyledTextTag(StyledTextTagType(2), "v2", [(8, 10), (10, 12), (7, 14)])
    T5 = StyledTextTag(StyledTextTagType(2), "v2", [(19, 21), (21, 23), (18, 25)])

    A = StyledText("123X456", [T1])
    B = StyledText("abcXdef", [T2])

    C = StyledText("\n")

    S = "cleartext"

    def test_join(self) -> None:
        """Retain the original style ranges across mixed text fragments."""
        C = self.C.join([self.A, self.S, deepcopy(self.B)])
        _C = StyledText("123X456\ncleartext\nabcXdef", [self.T1, self.T5])
        self.assertEqual(C.serialize(), _C.serialize())

    def test_split(self) -> None:
        """Translate tag ranges back to each line's origin."""
        C = self.C.join([self.A, self.S, deepcopy(self.B)])
        L = C.split()
        self.assertEqual(L[0].serialize(), self.A.serialize())
        self.assertEqual(str(L[1]), self.S)
        self.assertEqual(L[2].serialize(), self.B.serialize())

    def test_replace(self) -> None:
        """Keep both fragments and the replacement's formatting."""
        C = self.C.join([self.A, self.S, deepcopy(self.B)])
        C = C.replace("X", StyledText("_", [self.T3]))
        _C = (
            "123_456\ncleartext\nabc_def",
            [
                ((0, ""), "v3", [(3, 4)]),
                ((0, ""), "v3", [(21, 22)]),
                ((1, ""), "v1", [(0, 2), (2, 3)]),
                ((1, ""), "v1", [(4, 6)]),
                ((2, ""), "v2", [(19, 21), (18, 21)]),
                ((2, ""), "v2", [(22, 23), (22, 25)]),
            ],
        )
        self.assertEqual(C.serialize(), _C)

    def test_add(self) -> None:
        """Shift the second note by the length of the first."""
        A = deepcopy(self.A) + deepcopy(self.B)
        _A = StyledText("123X456abcXdef", [self.T1, self.T4])
        self.assertEqual(A.serialize(), _A.serialize())

    def test_append_preserves_both_shared_notes(self) -> None:
        """Appending twice must not relocate either source's formatting or links."""
        first = deepcopy(self.A)
        second = deepcopy(self.B)
        note = Note()
        note.set_styledtext(first)
        note.append(second)
        note.append(second)
        self.assertEqual(second.serialize(), self.B.serialize())
        result = note.get_styledtext()
        self.assertEqual(note.get(), "123X456abcXdefabcXdef")
        self.assertEqual(result.tags[1].ranges, self.T4.ranges)
        self.assertEqual(result.tags[2].ranges, [(15, 17), (17, 19), (14, 21)])
        result.tags[0].ranges.clear()
        result.tags[1].ranges.clear()
        self.assertEqual(first.serialize(), self.A.serialize())
        self.assertEqual(second.serialize(), self.B.serialize())
        self.assertEqual(result.tags[2].ranges, [(15, 17), (17, 19), (14, 21)])

    def test_iterator_join_keeps_separator_and_note_ranges(self) -> None:
        """A one-pass iterator must give the same formatted result as a list."""
        separator = StyledText("Ω", [deepcopy(self.T3)])
        parts = [self.A, "", self.B]
        expected = separator.join(parts)
        result = separator.join(iter(parts))
        self.assertEqual(result.serialize(), expected.serialize())
        self.assertEqual(result.tags[1].ranges, [(7, 8)])
        self.assertEqual(result.tags[2].ranges, [(8, 9)])

    def test_repeat_delimiter_cannot_move_a_link(self) -> None:
        """A later field can also be the first character of the separator."""
        text = StyledText("Ω::Ω", [StyledTextTag(1, None, [(3, 4)])])
        pieces = text.split("Ω:")
        self.assertEqual(str(pieces[1]), ":Ω")
        self.assertEqual(pieces[1].tags[0].ranges, [(1, 2)])
        same = StyledText("aaa", [StyledTextTag(1, None, [(2, 3)])])
        self.assertEqual(same.split("aa")[1].tags[0].ranges, [(0, 1)])

    def test_reload_replaces_old_formatting(self) -> None:
        """Reusing an object cannot carry old link targets into another note."""
        loaded = deepcopy(self.A)
        loaded.unserialize(deepcopy(self.B.serialize()))
        self.assertEqual(loaded.serialize(), self.B.serialize())
        self.assertEqual(loaded, self.B)
        self.assertNotEqual(loaded, StyledText(str(loaded)))
        self.assertNotEqual(loaded, str(loaded))
        self.assertNotEqual(str(loaded), loaded)

    def test_shared_link_survives_repeated_plain_replacements(self) -> None:
        """The original snapshot cannot inherit an edit to the replacement."""
        link = StyledTextTag(
            StyledTextTagType.LINK, "gramps://Note/handle/fiction", [(3, 4)]
        )
        original = StyledText("Ω::Ω", [link])
        snapshot = original.serialize()
        replaced = original.replace(":", "", 1)
        self.assertEqual(str(replaced), "Ω:Ω")
        self.assertEqual(replaced.tags[0].ranges, [(2, 3)])
        original.tags[0].ranges.clear()
        self.assertEqual(snapshot[1][0][2], [(3, 4)])
        self.assertEqual(replaced.tags[0].ranges, [(2, 3)])


if __name__ == "__main__":
    unittest.main()
