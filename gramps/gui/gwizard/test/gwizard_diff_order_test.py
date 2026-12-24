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
Tests for the order the compare window's Next and Previous buttons step
through the people with differences: the order the left panel shows them.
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
from gramps.gen.types import PersonHandle
from gramps.gui.gwizard.gwizardcompare import GWizardCompareWindow

ADAMS = PersonHandle("a1")
BAKER_1 = PersonHandle("b1")
BAKER_2 = PersonHandle("b2")
WEAVER = PersonHandle("w1")


# ------------------------------------------------------------
#
# _Node
#
# ------------------------------------------------------------
class _Node:
    """One row of _Store: a handle and child rows."""

    def __init__(
        self, handle: PersonHandle | str, children: list[_Node] | None = None
    ) -> None:
        """Remember the handle, the children and the parent."""
        self.handle = handle
        self.children = children or []
        self.parent: _Node | None = None
        for child in self.children:
            child.parent = self


# ------------------------------------------------------------
#
# _Store
#
# ------------------------------------------------------------
class _Store:
    """Just enough of Gtk.TreeStore to walk the rows in display order."""

    def __init__(self, rows: list[_Node]) -> None:
        """Hold the top-level rows."""
        self.root = _Node("", rows)

    def iter_children(self, parent: _Node | None) -> _Node | None:
        """Return the first child of ``parent`` (or the first row)."""
        node = parent or self.root
        return node.children[0] if node.children else None

    def iter_next(self, node: _Node) -> _Node | None:
        """Return the next row at the same level."""
        siblings = (node.parent or self.root).children
        index = siblings.index(node) + 1
        return siblings[index] if index < len(siblings) else None

    @staticmethod
    def get_value(node: _Node, _column: int) -> PersonHandle | str:
        """Return the handle column."""
        return node.handle


def _window(diff_handles: list[PersonHandle], diff_index: int) -> Any:
    """
    Return a stand-in compare window whose left panel lists, by surname
    group, Adams (a1), Baker (b1, b2) and Weaver (w1).
    """
    store = _Store(
        [
            _Node("", [_Node(ADAMS)]),
            _Node("", [_Node(BAKER_1), _Node(BAKER_2)]),
            _Node("", [_Node(WEAVER)]),
        ]
    )
    return SimpleNamespace(
        current_category="person",
        left_panel={"store": store},
        diff_list=[{"source_handle": h, "target_handle": None} for h in diff_handles],
        diff_index=diff_index,
    )


def _handles(window: Any) -> list[PersonHandle]:
    """Return the source handles of the difference list, in order."""
    return [entry["source_handle"] for entry in window.diff_list]


# ------------------------------------------------------------
#
# GWizardDiffOrderTest
#
# ------------------------------------------------------------
class GWizardDiffOrderTest(unittest.TestCase):
    """Next and Previous follow the order of the left panel."""

    def test_list_follows_panel_order(self) -> None:
        """Differences found in database order are put in panel order."""
        window = _window([WEAVER, BAKER_2, ADAMS, BAKER_1], -1)
        GWizardCompareWindow._order_diff_list(window)
        self.assertEqual(_handles(window), [ADAMS, BAKER_1, BAKER_2, WEAVER])
        self.assertEqual(window.diff_index, -1)

    def test_current_entry_stays_current(self) -> None:
        """The person being shown is still the current one after ordering."""
        window = _window([WEAVER, BAKER_2, ADAMS, BAKER_1], 1)  # b2 is current
        GWizardCompareWindow._order_diff_list(window)
        self.assertEqual(window.diff_list[window.diff_index]["source_handle"], BAKER_2)

    def test_next_and_previous_step_in_panel_order(self) -> None:
        """Next from Baker b1 goes to Baker b2; Previous goes back to Adams."""
        window = _window([WEAVER, BAKER_1, ADAMS, BAKER_2], 1)  # b1 is current
        window._order_diff_list = lambda: GWizardCompareWindow._order_diff_list(window)
        window._highlight_diff = lambda: None
        GWizardCompareWindow.cb_next(window, None)
        self.assertEqual(window.diff_list[window.diff_index]["source_handle"], BAKER_2)
        GWizardCompareWindow.cb_previous(window, None)
        GWizardCompareWindow.cb_previous(window, None)
        self.assertEqual(window.diff_list[window.diff_index]["source_handle"], ADAMS)

    def test_other_category_is_left_alone(self) -> None:
        """Outside the People category the list is not reordered."""
        window = _window([WEAVER, ADAMS], 0)
        window.current_category = "family"
        GWizardCompareWindow._order_diff_list(window)
        self.assertEqual(_handles(window), [WEAVER, ADAMS])


if __name__ == "__main__":
    unittest.main()
