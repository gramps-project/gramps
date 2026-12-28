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
Tests for the GWizard File Merge compare window: the candidate list on the
right, picking another candidate, Not a Match, and the difference list.

The window's logic is run against real databases without building any
widgets: its methods are bound to a plain object whose panels hold fake
stores and mock tree views.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import sys
import tempfile
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

try:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except (ImportError, ValueError):
    import html
    import types
    from unittest.mock import MagicMock

    # ------------------------------------------------------------
    #
    # _DummyBase
    #
    # ------------------------------------------------------------
    class _DummyBase:
        """Stand-in base class for GTK classes."""

    # ------------------------------------------------------------
    #
    # _DummyClass
    #
    # ------------------------------------------------------------
    class _DummyClass:
        """Stand-in for any GTK class, constant or instance."""

        FILL = 0
        START = 0
        END = 0
        CENTER = 0

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """Accept any arguments."""
            self._name = ""

        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            """Return the stand-in itself."""
            return self

        def __getattr__(self, name: str) -> Any:
            """Return a stand-in, or a getter of None for ``get_default``."""
            if name == "get_default":
                return lambda: None
            return self

        def __int__(self) -> int:
            """Return 0."""
            return 0

        def __mro_entries__(self, bases: tuple[Any, ...]) -> tuple[type, ...]:
            """Let the stand-in be used as a base class."""
            return (type(f"_DummyBase_{id(self)}", (), {}),)

        def set_name(self, name: str) -> None:
            """Remember a widget name."""
            self._name = name

        def get_name(self) -> str:
            """Return the widget name."""
            return self._name

        def add_pattern(self, pattern: str) -> None:
            """Ignore a file-filter pattern."""

    # ------------------------------------------------------------
    #
    # _GtkModule
    #
    # ------------------------------------------------------------
    class _GtkModule(types.ModuleType):
        """Stand-in for the Gtk module."""

        def __getattr__(self, name: str) -> Any:
            """Return a stand-in for any Gtk name."""
            return _DummyClass()

    _gtk = _GtkModule("gi.repository.Gtk")
    _glib = MagicMock()
    _glib.MAJOR_VERSION = 2
    _glib.MINOR_VERSION = 80
    _glib.MICRO_VERSION = 0
    _glib.markup_escape_text = html.escape

    _repo = types.ModuleType("gi.repository")
    _repo_attrs = vars(_repo)
    _repo_attrs.update(
        {
            "Gtk": _gtk,
            "GLib": _glib,
            "Gio": MagicMock(),
            "Gdk": _DummyClass(),
            "Pango": MagicMock(),
            "PangoCairo": MagicMock(),
            "GObject": _DummyClass(),
            "GdkPixbuf": MagicMock(),
        }
    )

    _gi = types.ModuleType("gi")
    vars(_gi).update({"repository": _repo, "require_version": lambda *args: None})

    sys.modules["gi"] = _gi
    sys.modules["gi.repository"] = _repo
    sys.modules["gi.repository.Gtk"] = _gtk
    sys.modules["gi.repository.GLib"] = _glib
    sys.modules["gi.repository.Gio"] = _repo_attrs["Gio"]
    sys.modules["gi.repository.Gdk"] = _repo_attrs["Gdk"]
    sys.modules["gi.repository.Pango"] = _repo_attrs["Pango"]
    sys.modules["gi.repository.PangoCairo"] = _repo_attrs["PangoCairo"]
    sys.modules["gi.repository.GObject"] = _repo_attrs["GObject"]
    sys.modules["gi.repository.GdkPixbuf"] = _repo_attrs["GdkPixbuf"]

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.gwizard.gwizard_filemerge_match import MatchSettings
from gramps.gen.gwizard.gwizardgedcom import GedGWizard
from gramps.gen.lib import Date, Event, EventRef, EventType, Name, Person, Surname
from gramps.gui.gwizard.gwizard_filemerge_compare import GWizardFileMergeCompareWindow
from gramps.gui.gwizard.gwizardcompare import GWizardCompareWindow

SOURCE_GED = """0 HEAD
1 CHAR UTF-8
0 @I1@ INDI
1 NAME John /Smith/
1 SEX M
1 BIRT
2 DATE 1900
0 @I2@ INDI
1 NAME Johnny /Smith/
1 SEX M
1 BIRT
2 DATE 1901
0 @I3@ INDI
1 NAME Mary /Jones/
1 SEX F
1 BIRT
2 DATE 1920
0 TRLR
"""


# ------------------------------------------------------------
#
# Fakes
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# _Row
#
# ------------------------------------------------------------
class _Row:
    """One row of FakeStore."""

    def __init__(self, parent: Any, values: list[str]) -> None:
        """Make a row under ``parent`` with these values."""
        self.parent = parent
        self.values = list(values)
        self.children: list[_Row] = []


# ------------------------------------------------------------
#
# FakeStore
#
# ------------------------------------------------------------
class FakeStore:
    """Just enough of Gtk.TreeStore for the compare window."""

    def __init__(self) -> None:
        """Start empty."""
        self.roots: list[_Row] = []
        self.live: set[int] = set()

    def append(self, parent: _Row | None, values: list[str]) -> _Row:
        """Add a row under ``parent`` and return it."""
        row = _Row(parent, values)
        (parent.children if parent else self.roots).append(row)
        self.live.add(id(row))
        return row

    def clear(self) -> None:
        """Remove every row."""
        self.roots = []
        self.live = set()

    def get_path(self, row: _Row) -> tuple[int, ...]:
        """Return a row's path as a tuple of indexes."""
        siblings = row.parent.children if row.parent else self.roots
        index = siblings.index(row)
        return (self.get_path(row.parent) if row.parent else ()) + (index,)

    def iter_is_valid(self, row: _Row) -> bool:
        """Return True when the row is still in the store."""
        return id(row) in self.live

    def set_value(self, row: _Row, column: int, value: str) -> None:
        """Set one column of a row."""
        row.values[column] = value

    def get_value(self, row: _Row, column: int) -> str:
        """Return one column of a row."""
        return row.values[column]

    def get_iter_first(self) -> _Row | None:
        """Return the first top-level row, or None."""
        return self.roots[0] if self.roots else None

    def iter_children(self, row: _Row) -> _Row | None:
        """Return a row's first child, or None."""
        return row.children[0] if row.children else None

    def iter_next(self, row: _Row) -> _Row | None:
        """Return the next row at the same level, or None."""
        siblings = row.parent.children if row.parent else self.roots
        index = siblings.index(row)
        return siblings[index + 1] if index + 1 < len(siblings) else None

    def set_sort_column_id(self, column: int, order: Any) -> None:
        """Ignore sorting."""
        pass

    def rows(self) -> list[list[str]]:
        """Return the values of the top-level rows."""
        return [row.values for row in self.roots]


def _panel() -> dict[str, Any]:
    """Return a panel dictionary with a fake store and mocked widgets."""
    return {
        "store": FakeStore(),
        "tree": MagicMock(),
        "frame": MagicMock(get_label=MagicMock(return_value="Tree")),
        "detail_texts": {},
        "match_ready": True,
        "base_title": "Tree",
    }


def _harness_class() -> type:
    """A plain class carrying the compare windows' methods, no widgets."""
    members: dict[str, Any] = {}
    for cls in (GWizardCompareWindow, GWizardFileMergeCompareWindow):
        for key, value in vars(cls).items():
            if not key.startswith("__"):
                members[key] = value
    # Widget-only work is not under test here.
    members["_set_detail_sections"] = lambda self, panel, handle: None
    members["_clear_details"] = lambda self, panel: None
    members["_update_diff_status"] = lambda self: None
    members["_schedule_reveal"] = lambda self: None
    return type("CompareHarness", (), members)


def make_person(db: Any, given: str, surname: str, gender: int, year: int) -> Person:
    """Add a person born in ``year`` to ``db``."""
    person = Person()
    name = Name()
    name.set_first_name(given)
    sur = Surname()
    sur.set_surname(surname)
    name.add_surname(sur)
    person.set_primary_name(name)
    person.set_gender(gender)
    with DbTxn("person", db) as trans:
        event = Event()
        event.set_type(EventType.BIRTH)
        date = Date()
        date.set_yr_mon_day(year, 0, 0)
        event.set_date_object(date)
        db.add_event(event, trans)
        ref = EventRef()
        ref.ref = event.handle
        person.set_birth_ref(ref)
        db.add_person(person, trans)
    return person


# ------------------------------------------------------------
#
# Tests
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# FileMergeCompareWindowTest
#
# ------------------------------------------------------------
class FileMergeCompareWindowTest(unittest.TestCase):
    """The compare window's matching and right-panel behaviour."""

    def setUp(self) -> None:
        """Load the test trees."""
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        self.t_exact = make_person(self.db, "John", "Smith", Person.MALE, 1900)
        self.t_near = make_person(self.db, "John", "Smith", Person.MALE, 1902)
        self.t_other = make_person(self.db, "Peter", "Brown", Person.MALE, 1850)

        handle = tempfile.NamedTemporaryFile(
            suffix=".ged", mode="w", encoding="utf-8", delete=False
        )
        handle.write(SOURCE_GED)
        handle.close()
        self._path = handle.name
        self.gwizard = GedGWizard(self.db)
        self.assertTrue(self.gwizard.run_step("connect", gedcom_path=self._path))
        self.gwizard.run_step("load")
        self.source_db = self.gwizard.context["source_db"]
        self.by_name = {}
        for source_handle in self.source_db.iter_person_handles():
            person = self.source_db.get_person_from_handle(source_handle)
            self.by_name[person.get_primary_name().first_name] = source_handle
        self.window = self._window(MatchSettings())

    def tearDown(self) -> None:
        """Close the databases and delete the temporary files."""
        os.unlink(self._path)
        try:
            self.source_db.close()
        except Exception:
            pass
        self.db.close()

    def _window(self, settings: MatchSettings) -> Any:
        """Return a compare window built without GTK."""
        window = _harness_class()()
        window.dbstate = MagicMock(db=self.db)
        window.gwizard = self.gwizard
        window.source_db = self.source_db
        window._progress_parent = None
        window._settings = settings
        window._rejected = {}
        window._syncing = False
        window.source_index = {}
        window.target_index = {}
        window.current_category = "person"
        window.diff_list = []
        window.diff_index = -1
        window.left_panel = _panel()
        window.right_panel = _panel()
        # Fill the left panel and match, as select_category does.
        GWizardFileMergeCompareWindow._populate_people(
            window, window.left_panel["store"], window.right_panel["store"]
        )
        return window

    def candidates(self) -> list[str]:
        """Return the handles listed in the candidate panel."""
        return [row[0] for row in self.window.right_panel["store"].rows()]

    def diff_sources(self) -> list[str]:
        """Return the incoming handles in the difference list."""
        return [entry["source_handle"] for entry in self.window.diff_list]

    def test_progress_meter_is_skipped_without_a_display(self) -> None:
        """Progress meter is skipped without a display."""
        from gramps.gui import utils
        from gramps.gui.gwizard import gwizardcompare

        with (
            patch.object(gwizardcompare, "has_display", return_value=False),
            patch.object(utils, "ProgressMeter") as progress_meter,
        ):
            progress = gwizardcompare._Progress("Loading", 1)
            progress.step()
            progress.close()

        progress_meter.assert_not_called()

    def test_left_panel_lists_every_incoming_person(self) -> None:
        """Left panel lists every incoming person."""
        self.assertEqual(
            set(self.window._source_order), set(self.source_db.iter_person_handles())
        )

    def test_closest_match_is_chosen_and_the_next_one_when_taken(self) -> None:
        """Closest match is chosen and the next one when taken."""
        pairs = self.window._pair_map
        self.assertEqual(pairs[self.by_name["John"]], self.t_exact.handle)
        self.assertEqual(pairs[self.by_name["Johnny"]], self.t_near.handle)
        self.assertIsNone(pairs[self.by_name["Mary"]])
        self.assertIs(self.gwizard.context["pair_map"], pairs)

    def test_differences_are_listed_in_file_order(self) -> None:
        """Differences are listed in file order."""
        self.assertIn(self.by_name["Johnny"], self.diff_sources())
        self.assertIn(self.by_name["Mary"], self.diff_sources())
        order = self.window._source_order
        positions = [order[handle] for handle in self.diff_sources()]
        self.assertEqual(positions, sorted(positions))

    def test_right_panel_lists_only_similar_people_closest_first(self) -> None:
        """Right panel lists only similar people closest first."""
        self.window._show_candidates(self.by_name["John"])
        self.assertEqual(self.candidates(), [self.t_exact.handle, self.t_near.handle])
        texts = [row[7] for row in self.window.right_panel["store"].rows()]
        # Same names, same birth year (no month known): 2.75 of 3.
        self.assertEqual(texts[0], "92%")
        self.assertTrue(texts[1].endswith("paired"))

    def test_closest_match_is_selected(self) -> None:
        """Closest match is selected."""
        tree = self.window.right_panel["tree"]
        self.window._show_candidates(self.by_name["John"])
        tree.set_cursor.assert_called_with((0,))

    def test_no_similar_people_leaves_nothing_selected(self) -> None:
        """No similar people leaves nothing selected."""
        tree = self.window.right_panel["tree"]
        self.window._show_candidates(self.by_name["Mary"])
        self.assertEqual(self.candidates(), [])
        tree.set_cursor.assert_not_called()

    def test_picking_another_candidate_pairs_with_it(self) -> None:
        """Picking another candidate pairs with it."""
        john = self.by_name["John"]
        johnny = self.by_name["Johnny"]
        self.window._show_candidates(john)
        self.window._choose_target(john, self.t_near.handle)
        pairs = self.window._pair_map
        self.assertEqual(pairs[john], self.t_near.handle)
        self.assertEqual(self.window._pair_map_rev[self.t_near.handle], john)
        # The tree person moved, so the other incoming person lost it.
        self.assertIsNone(pairs[johnny])
        self.assertNotIn(self.t_exact.handle, self.window._pair_map_rev)
        entry = next(e for e in self.window.diff_list if e["source_handle"] == john)
        self.assertEqual(entry["target_handle"], self.t_near.handle)
        johnny_entry = next(
            e for e in self.window.diff_list if e["source_handle"] == johnny
        )
        self.assertIsNone(johnny_entry["target_handle"])

    def test_clearing_the_choice_leaves_the_person_unmatched(self) -> None:
        """Clearing the choice leaves the person unmatched."""
        john = self.by_name["John"]
        self.window._show_candidates(john)
        selection = MagicMock()
        selection.get_tree_view.return_value = self.window.right_panel["tree"]
        selection.get_selected.return_value = (None, None)
        self.window.cb_record_selected(selection)
        self.assertIsNone(self.window._pair_map[john])
        self.assertIn(john, self.diff_sources())

    def test_not_a_match_drops_the_candidate(self) -> None:
        """Not a match drops the candidate."""
        john = self.by_name["John"]
        self.window._show_candidates(john)
        self.window._reject_pair(john, self.t_exact.handle)
        self.assertNotIn(self.t_exact.handle, self.candidates())
        self.assertIsNone(self.window._pair_map[john])
        self.assertIn(self.t_exact.handle, self.window._rejected[john])
        entry = next(e for e in self.window.diff_list if e["source_handle"] == john)
        self.assertIsNone(entry["target_handle"])

    def test_a_pair_without_differences_leaves_the_list(self) -> None:
        """A pair without differences leaves the list."""
        johnny = self.by_name["Johnny"]
        self.window.diff_index = len(self.window.diff_list) - 1
        before = self.window.diff_index
        self.window._pair_differs = lambda source, target: False
        self.window._set_diff_entry(johnny, self.t_near.handle)
        self.assertNotIn(johnny, self.diff_sources())
        self.assertEqual(self.window.diff_index, before - 1)

    def test_birth_window_setting_hides_people_born_too_far_apart(self) -> None:
        """Birth window setting hides people born too far apart."""
        self.window = self._window(MatchSettings(birth_window=1))
        self.window._show_candidates(self.by_name["John"])
        self.assertEqual(self.candidates(), [self.t_exact.handle])

    def test_without_one_to_one_both_get_the_closest(self) -> None:
        """Without one to one both get the closest."""
        self.window = self._window(MatchSettings(one_to_one=False))
        pairs = self.window._pair_map
        self.assertEqual(pairs[self.by_name["John"]], self.t_exact.handle)
        self.assertEqual(pairs[self.by_name["Johnny"]], self.t_exact.handle)

    # ------------------------------------------------------------------
    # Decisions kept when the lists are rebuilt (after any merge)
    # ------------------------------------------------------------------
    def _rebuild(self) -> None:
        """Match everyone again, as after a merge."""
        self.window._populate_people(
            self.window.left_panel["store"], self.window.right_panel["store"]
        )

    def test_a_picked_match_survives_a_rebuild(self) -> None:
        """The person the user picked stays, and is not paired twice."""
        john = self.by_name["John"]
        self.window._show_candidates(john)
        self.window._choose_target(john, self.t_near.handle)
        self._rebuild()
        self.assertEqual(self.window._pair_map[john], self.t_near.handle)
        self.assertNotEqual(
            self.window._pair_map[self.by_name["Johnny"]], self.t_near.handle
        )

    def test_not_a_match_survives_a_rebuild(self) -> None:
        """A person left unmatched is not paired with the next candidate."""
        john = self.by_name["John"]
        self.window._show_candidates(john)
        self.window._reject_pair(john, self.t_exact.handle)
        self._rebuild()
        self.assertIsNone(self.window._pair_map[john])

    def test_a_merged_person_stays_paired(self) -> None:
        """Whoever a person was merged into or added as is their match."""
        john = self.by_name["John"]
        self.window._reject_pair(john, self.t_exact.handle)
        self.gwizard.context["person_map"] = {john: self.t_near.handle}
        self._rebuild()
        self.assertEqual(self.window._pair_map[john], self.t_near.handle)

    def test_unlinked_relatives_message_is_escaped(self) -> None:
        """A name with "&" does not blank the message after Add as New."""
        window = self.window
        mary = self.by_name["Mary"]
        window.present = MagicMock()
        window._get_selected_pair = lambda: (mary, None)
        window.select_category = MagicMock()
        window._return_to_person = MagicMock(return_value=True)
        entry = {"status": "conflict", "family": "Smith & <Jones>", "detail": "no"}
        window.gwizard = MagicMock(context={"link_summary": [entry]})
        dialog = MagicMock()
        dialog.return_value.run.return_value = Gtk.ResponseType.OK
        with (
            patch("gramps.gui.gwizard.gwizardmergedialog.GWizardAddNewDialog", dialog),
            patch("gramps.gui.dialog.WarningDialog") as warning,
        ):
            window.cb_add_new(None)
        self.assertEqual(warning.call_args.args[1], "Smith &amp; &lt;Jones&gt;: no")

    def test_the_window_closes_with_its_tree(self) -> None:
        """Closing or switching trees closes it; a repeated signal does not."""
        window = self.window
        window.close = MagicMock()
        window._cancel_pending_scroll_sync = MagicMock()
        window._cancel_pending_reveal = MagicMock()
        window._dbstate_keys = [1, 2]
        window.dbstate.is_open.return_value = True
        window.cb_database_changed(self.db)
        window.close.assert_not_called()
        window.dbstate.db = MagicMock()
        window.cb_database_changed(window.dbstate.db)
        window.close.assert_called_once_with()


# ------------------------------------------------------------
#
# LauncherTest
#
# ------------------------------------------------------------
class LauncherTest(unittest.TestCase):
    """The File Merge launcher opens the compare window."""

    def test_opens_the_compare_window(self) -> None:
        """open_compare_window builds and shows the compare window."""
        from unittest import mock

        from gramps.gui.gwizard import gwizard_filemerge_launcher

        with (
            mock.patch(
                "gramps.gui.gwizard.gwizard_filemerge_compare.GWizardFileMergeCompareWindow"
            ) as window,
            mock.patch(
                "gramps.gui.gwizard.gwizardcompare.GWizardCompareWindow"
            ) as base,
        ):
            gwizard_filemerge_launcher.open_compare_window(
                "uistate", "dbstate", "gwizard", parent=None
            )
        window.assert_called_once_with("uistate", "dbstate", "gwizard", parent=None)
        window.return_value.show.assert_called_once_with()
        base.assert_not_called()


if __name__ == "__main__":
    unittest.main()
