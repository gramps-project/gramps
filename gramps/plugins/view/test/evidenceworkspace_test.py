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
"""Keep source-catalogue search status separate from selected-source history."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import unittest
from typing import Any
from unittest.mock import Mock

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.types import SourceHandle
from gramps.plugins.view.evidenceworkspace import EvidenceWorkspaceView


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class EvidenceWorkspaceCatalogueTest(unittest.TestCase):
    """Exercise filtering and status with fictional source rows only."""

    def setUp(self) -> None:
        """Create an isolated catalogue without a database or source reads."""
        self.view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        self.view.catalogue = Gtk.ListStore(str, str)
        self.view.filtered = self.view.catalogue.filter_new()
        self.view.search = Gtk.SearchEntry()
        self.view.filtered.set_visible_func(
            lambda model, node, _data: all(
                term in model[node][1].casefold()
                for term in self.view.search.get_text().casefold().split()
            )
        )
        self.view.catalogue_status = Gtk.Label()
        self.view.first_source = Gtk.Button()
        self.view.tabs = None
        self.view.catalogue_complete = True
        self.view.catalogue_rows = {}
        self.view.catalogue_iterator = None
        self.view.catalogue_idle = 0
        self.view.refreshing = False
        self.view.closing = False
        self.view.dbstate = Mock()
        self.view.source_tree = Gtk.TreeView(model=self.view.filtered)
        self.view.source_tree.get_selection().connect(
            "changed", self.view.cb_source_selected
        )
        self.change_active = Mock()
        setattr(self.view, "change_active", self.change_active)
        self.source_one = SourceHandle("fictional-source-one")
        self.source_two = SourceHandle("fictional-source-two")
        first = self.view.catalogue.append((self.source_one, "First source"))
        second = self.view.catalogue.append((self.source_two, "Second source"))
        self.view.catalogue_rows = {self.source_one: first, self.source_two: second}
        self.get_active = Mock(return_value=self.source_one)
        setattr(self.view, "get_active", self.get_active)
        self.view.search.connect("search-changed", self.view.cb_source_search)
        self.view.search.set_text("first")
        self.view.cb_source_search(self.view.search)
        self.view.source_tree.get_selection().select_path(
            Gtk.TreePath.new_from_indices([0])
        )
        self.change_active.reset_mock()

    def tearDown(self) -> None:
        """Release only the fictional GTK catalogue widgets."""
        self.view.source_tree.destroy()
        self.view.search.destroy()
        self.view.catalogue_status.destroy()
        self.view.first_source.destroy()

    def test_first_result_respects_current_filter_and_tree(self) -> None:
        """Never open a filtered-out record or follow a retired catalogue."""
        self.view.search.set_text("second")
        self.view.cb_source_search(self.view.search)
        self.view.cb_first_source(self.view.first_source)
        self.change_active.assert_called_once_with(self.source_two)
        self.change_active.reset_mock()
        self.view.search.set_text("unavailable")
        self.view.cb_source_search(self.view.search)
        self.assertFalse(self.view.first_source.get_sensitive())
        self.view.cb_first_source(self.view.first_source)
        self.view.search.set_text("")
        self.view.cb_source_search(self.view.search)
        self.view.closing = True
        self.view.cb_first_source(self.view.first_source)
        self.change_active.assert_not_called()

    def test_search_counts_matches_and_retains_selected_source_history(self) -> None:
        """Filtering updates counts without moving history or clearing evidence."""
        body = Gtk.Label(label="Existing fictional source evidence")
        self.view.body = Gtk.Box()
        self.view.body.pack_start(body, False, False, 0)
        self.view.search.set_text("second")
        self.view.cb_source_search(self.view.search)

        self.assertEqual(
            self.view.catalogue_status.get_text(), "Showing 1 of 2 sources."
        )
        self.assertEqual(len(self.view.filtered), 1)
        self.assertEqual(self.get_active.return_value, self.source_one)
        self.get_active.assert_not_called()
        self.change_active.assert_not_called()
        self.assertEqual(body.get_text(), "Existing fictional source evidence")
        self.view.dbstate.db.iter_source_handles.assert_not_called()

        self.view.search.set_text("no matching source")
        self.view.cb_source_search(self.view.search)
        self.assertEqual(
            self.view.catalogue_status.get_text(),
            "No sources match this search. Clear or change the search.",
        )
        self.assertEqual(self.get_active.return_value, self.source_one)
        self.get_active.assert_not_called()
        self.change_active.assert_not_called()
        self.assertEqual(body.get_text(), "Existing fictional source evidence")

        self.view.search.set_text("")
        self.view.cb_source_search(self.view.search)
        self.assertEqual(
            self.view.catalogue_status.get_text(), "Showing 2 of 2 sources."
        )
        self.change_active.assert_not_called()
        self.view.dbstate.db.iter_source_handles.assert_not_called()
        self.view.body.destroy()

    def test_pending_and_empty_catalogue_statuses_are_distinct(self) -> None:
        """Pending batches stay loading; a completed empty model is explicit."""
        self.view.catalogue_complete = False
        self.view.catalogue_status.set_text("Loading sources…")
        self.view.search.set_text("missing")
        self.view.cb_source_search(self.view.search)
        self.assertEqual(self.view.catalogue_status.get_text(), "Loading sources…")

        self.view.catalogue.clear()
        self.view.catalogue_rows.clear()
        self.view.catalogue_complete = True
        self.view.update_catalogue_status()
        self.assertEqual(
            self.view.catalogue_status.get_text(), "No sources in this catalogue."
        )
        self.change_active.assert_not_called()
        self.view.dbstate.db.iter_source_handles.assert_not_called()


if __name__ == "__main__":
    unittest.main()
