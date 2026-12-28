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
Unit tests for the GWizard Multi-Archive Record Scan window. The window tests need a
display and are skipped without one; cell_values runs everywhere.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import csv
import os
import sys
import tempfile
import time
import unittest
from typing import Any
from unittest.mock import patch

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.types import PersonHandle
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.gwizard.gwizard_base import (
    TIER_GMSB,
    TIER_GS,
    TIER_GSB,
    TIER_SCORE,
    RecordCandidate,
    RecordQuery,
)
from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
    STATUS_ERROR,
    STATUS_SKIPPED,
    STATUS_OK,
    PersonScan,
    RecordSource,
    ScanCache,
    SourceMatch,
    score_matches,
)
from gramps.gen.lib import Name, Person, Surname


def _has_gtk_display() -> bool:
    """Return True only if a real Gtk display is available."""
    if sys.platform not in ("win32", "darwin"):
        if not os.environ.get("DISPLAY") or os.environ.get("GDK_BACKEND") == "-":
            return False
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check([])[0])
    except Exception:
        return False


_HAS_GTK_DISPLAY = _has_gtk_display()


def _match(key: str, given: str, surname: str, birth: int | None) -> SourceMatch:
    """A match for a person."""
    return SourceMatch(
        key,
        f"{given} {surname}",
        RecordCandidate(
            given=given,
            surnames=[surname],
            birth_years=(birth, birth) if birth else None,
        ),
    )


# ------------------------------------------------------------
#
# FakeSource
#
# ------------------------------------------------------------
class FakeSource(RecordSource):
    """Answers from a dict and records merges opened."""

    source_id = "fake"
    title = "Fake"
    min_interval = 0.0

    def __init__(self) -> None:
        """Two candidates for Weaver, one for Parsons."""
        self.records = {
            "Weaver": [
                _match("W1", "Martin", "Weaver", 1948),
                _match("W2", "Martin", "Weaver", None),
            ],
            "Parsons": [_match("D1", "Thomas", "Parsons", 1842)],
        }
        self.opened: list[tuple[str, str]] = []
        self.delay = 0.0
        self.searched: list[str] = []

    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """Return the records for the first surname, a little slowly."""
        time.sleep(self.delay)
        return list(self.records.get(query.surnames[0] if query.surnames else "", []))

    def open_merge(
        self,
        dbstate: Any,
        uistate: Any,
        person_handle: PersonHandle,
        match: SourceMatch,
        parent: Any = None,
    ) -> bool:
        """Record the merge instead of opening a window."""
        self.opened.append((person_handle, match.key))
        return True

    def open_search(
        self,
        dbstate: Any,
        uistate: Any,
        person_handle: PersonHandle,
        parent: Any = None,
    ) -> bool:
        """Record the search instead of opening a window."""
        self.searched.append(person_handle)
        return False


# ------------------------------------------------------------
#
# FakeMeter
#
# ------------------------------------------------------------
class FakeMeter:
    """A ProgressMeter stand-in that can cancel after some steps."""

    def __init__(self, *_args: Any, cancel_after: int = 0, **_kwargs: Any) -> None:
        """Count steps."""
        self.steps = 0
        self.cancel_after = cancel_after
        self.closed = False

    def set_pass(self, _header: str = "", _total: int = 0) -> None:
        """Ignore."""

    def set_header(self, _text: str) -> None:
        """Ignore."""

    def step(self) -> bool:
        """Count; return True (cancel) after cancel_after steps."""
        self.steps += 1
        return bool(self.cancel_after) and self.steps >= self.cancel_after

    def get_cancelled(self) -> bool:
        """Cancelled after cancel_after steps."""
        return bool(self.cancel_after) and self.steps >= self.cancel_after

    def close(self) -> None:
        """Remember it was closed."""
        self.closed = True


# ------------------------------------------------------------
#
# PlaceSource
#
# ------------------------------------------------------------
class PlaceSource(FakeSource):
    """A source with one extra column."""

    extra_columns = (("place", "Place"),)

    def extra_text(
        self, key: str, query: RecordQuery, match: SourceMatch | None
    ) -> str:
        """Return the given name and the best match's key."""
        if match is not None and match.key == "bad":
            raise ValueError("no place")
        return f"{query.given}:{match.key if match else '-'}"


# ------------------------------------------------------------
#
# CellValuesTest
#
# ------------------------------------------------------------
class CellValuesTest(unittest.TestCase):
    """What a tier cell shows."""

    def test_cells(self) -> None:
        """Not scanned, error, below threshold and matched cells."""
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            cell_values,
        )

        query = RecordQuery(given="Martin", surnames=["Weaver"], birth_year=1948)
        scored = score_matches(query, [_match("W1", "Martin", "Weaver", 1948)])
        scan = PersonScan("fake", PersonHandle("h"), STATUS_OK, matches=[])
        self.assertEqual(cell_values(None, [], TIER_GS, 80)[0], "")
        self.assertEqual(cell_values(scan, [], TIER_GS, 80)[0], "–")
        error = PersonScan("fake", PersonHandle("h"), STATUS_ERROR, error="x")
        self.assertEqual(cell_values(error, [], TIER_GS, 80)[0], "error")
        text, sort, colour = cell_values(scan, scored, TIER_GSB, 80)
        self.assertEqual(text, "1 · 100%")
        self.assertEqual(sort, 100.0)
        self.assertIsNotNone(colour)
        self.assertEqual(cell_values(scan, scored, TIER_GSB, 101)[0], "0 · 100%")
        self.assertEqual(cell_values(scan, scored, TIER_GMSB, 80)[0], "n/a")
        skipped = PersonScan("fake", PersonHandle("h"), STATUS_SKIPPED)
        self.assertEqual(cell_values(skipped, [], TIER_GS, 80)[0], "skip")

    def test_help_explains_every_cell(self) -> None:
        """The Help text explains each value a score cell can show."""
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            help_text,
        )

        text = help_text()
        for word in ("n/a", "skip", "error", "cited", "Linked", "g/m/s/b"):
            self.assertIn(word, text)

    def test_extra_columns(self) -> None:
        """A source's extra columns show its text for the person and match."""
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            extra_columns,
            extra_value,
        )

        source = PlaceSource()
        self.assertEqual(extra_columns(source), (("place", "Place"),))
        self.assertEqual(extra_columns(FakeSource()), ())
        query = RecordQuery(given="Oswin", surnames=["Thackeray"], birth_year=1851)
        scored = score_matches(
            query,
            [
                _match("weak", "Oswin", "Thackery", 1820),
                _match("best", "Oswin", "Thackeray", 1851),
            ],
        )
        self.assertEqual(extra_value(source, "place", query, scored), "Oswin:best")
        self.assertEqual(extra_value(source, "place", query, []), "Oswin:-")
        failing = score_matches(query, [_match("bad", "Oswin", "Thackeray", 1851)])
        self.assertEqual(extra_value(source, "place", query, failing), "")
        self.assertEqual(extra_value(FakeSource(), "place", query, scored), "")

    def test_tier_gap(self) -> None:
        """The tooltip names what is missing, in the tree or the records."""
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import tier_gap

        query = RecordQuery(given="Martin", surnames=["Weaver"], birth_year=1948)
        scored = score_matches(query, [_match("W1", "Martin", "Weaver", 1948)])
        self.assertIn("no middle name in the tree", tier_gap(query, scored, TIER_GMSB))
        query.middle = "Lee"
        scored = score_matches(query, [_match("W1", "Martin", "Weaver", 1948)])
        self.assertIn("records found has a middle", tier_gap(query, scored, TIER_GMSB))
        query.birth_year = None
        self.assertIn("no birth year in the tree", tier_gap(query, scored, TIER_GSB))

    def test_tier_gap_parents(self) -> None:
        """Parent levels name missing parents, in the tree or the records."""
        from gramps.gen.gwizard.gwizard_base import (
            TIER_GMSB_BOTH_PARENTS,
            TIER_GMSB_ONE_PARENT,
        )
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import tier_gap

        query = RecordQuery(
            given="John", middle="Paul", surnames=["Smith"], birth_year=1850
        )
        match = _match("S1", "John", "Smith", 1850)
        match.candidate.middle = "Paul"
        scored = score_matches(query, [match])
        both, one = TIER_GMSB_BOTH_PARENTS, TIER_GMSB_ONE_PARENT
        self.assertIn("both parents in the tree", tier_gap(query, scored, both))
        self.assertIn("no parents in the tree", tier_gap(query, scored, one))
        query.father_first_name = "Peter"
        query.mother_first_name = "Mary"
        self.assertIn("names both parents", tier_gap(query, scored, both))
        self.assertIn("names a parent", tier_gap(query, scored, one))


# ------------------------------------------------------------
#
# DeferredTextTest
#
# ------------------------------------------------------------
class DeferredTextTest(unittest.TestCase):
    """The note on sources a scan stopped searching (runs without a display)."""

    def test_notes(self) -> None:
        """One note per source that left people, saying why."""
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
            STOP_ALLOWANCE,
            STOP_SCAN_LIMIT,
            RecordScanner,
        )
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            deferred_text,
        )

        # ------------------------------------------------------------
        #
        # Capped
        #
        # ------------------------------------------------------------
        class Capped(FakeSource):
            """A source with a usage limit."""

            source_id = "capped"
            title = "Capped"

        # ------------------------------------------------------------
        #
        # Metered
        #
        # ------------------------------------------------------------
        class Metered(FakeSource):
            """A source that counts its requests."""

            source_id = "metered"
            title = "Metered"

        scanner = RecordScanner()
        sources: list[RecordSource] = [Capped(), Metered(), FakeSource()]
        self.assertEqual(deferred_text(scanner, sources), "")
        scanner.searched = {"capped": 50, "metered": 7, "fake": 3}
        scanner.deferred = {"capped": 12, "metered": 4}
        scanner.stopped = {"capped": STOP_SCAN_LIMIT, "metered": STOP_ALLOWANCE}
        text = deferred_text(scanner, sources)
        self.assertIn("Capped: searched 50 people", text)
        self.assertIn("12 more are left", text)
        self.assertIn("Metered: stopped with 4 people left", text)
        self.assertNotIn("Fake", text)
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import STOP_UNAVAILABLE

        scanner.deferred = {"fake": 9}
        scanner.stopped = {"fake": STOP_UNAVAILABLE}
        text = deferred_text(scanner, sources)
        self.assertIn("stopped with 9 left, as the site is down", text)

    def test_wait_countdown_texts(self) -> None:
        """The countdown line and the summary note of waits."""
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import RecordScanner
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            WaitState,
            waits_text,
        )

        source = FakeSource()
        state = WaitState()
        self.assertEqual(state.header(), "")
        state.set(source, 125.4)
        header = state.header()
        self.assertIn(source.title, header)
        self.assertIn("2:05", header)
        self.assertIn("Cancel", header)
        state.set(source, 0.0)
        self.assertEqual(state.header(), "")

        scanner = RecordScanner()
        self.assertEqual(waits_text(scanner, [source]), "")
        scanner.waits = {source.source_id: 3}
        self.assertIn("3 times", waits_text(scanner, [source]))


# ------------------------------------------------------------
#
# RecordScanDialogTest
#
# ------------------------------------------------------------
@unittest.skipUnless(_HAS_GTK_DISPLAY, "needs a Gtk display")
class RecordScanDialogTest(unittest.TestCase):
    """The window with a fake source."""

    def setUp(self) -> None:
        """A tree with three people."""
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        self.handles: dict[str, PersonHandle] = {}
        with DbTxn("people", self.db) as trans:
            for given, surname in (
                ("Martin", "Weaver"),
                ("Thomas", "Parsons"),
                ("Ann", "Abbot"),
            ):
                person = Person()
                name = Name()
                name.set_first_name(given)
                surn = Surname()
                surn.set_surname(surname)
                name.add_surname(surn)
                person.set_primary_name(name)
                person.set_gender(Person.MALE)
                self.db.add_person(person, trans)
                self.handles[surname] = person.get_handle()

        # ------------------------------------------------------------
        #
        # DbState
        #
        # ------------------------------------------------------------
        class DbState:
            """Minimal dbstate."""

            db = self.db

        self.dbstate = DbState()
        self.source = FakeSource()
        self.tmp = tempfile.TemporaryDirectory()
        self.cache_path = os.path.join(self.tmp.name, "scan.json")

    def tearDown(self) -> None:
        """Close everything."""
        self.db.close()
        self.tmp.cleanup()

    def _dialog(self) -> Any:
        """Open the window on the fake source."""
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            RecordScanDialog,
        )

        dialog = RecordScanDialog(
            self.dbstate, sources=[self.source], cache=ScanCache(self.cache_path)
        )
        self.addCleanup(dialog.destroy)
        return dialog

    def _cell(self, dialog: Any, surname: str, tier: str) -> str:
        """Return a tier cell's text."""
        group = dialog.columns[0]
        return dialog.store.get_value(
            dialog.rows[self.handles[surname]], group.tiers[tier][0]
        )

    def test_scan_fills_cells_and_summary(self) -> None:
        """A scan fills the cells; the summary counts people per tier."""
        dialog = self._dialog()
        self.assertEqual(len(dialog.rows), 3)
        done = dialog.run_scan(
            [self.source], list(dialog.items.values()), True, FakeMeter
        )
        self.assertEqual(done, 3)
        self.assertEqual(self._cell(dialog, "Weaver", TIER_GS), "2 · 100%")
        self.assertEqual(self._cell(dialog, "Parsons", TIER_GS), "1 · 100%")
        self.assertEqual(self._cell(dialog, "Abbot", TIER_GS), "–")
        self.assertEqual(self._cell(dialog, "Weaver", TIER_GMSB), "n/a")
        self.assertIn("3 of 3 scanned", dialog.summary_label.get_text())
        self.assertIn("2 g/s", dialog.summary_label.get_text())

    def test_window_with_extra_column(self) -> None:
        """An extra column shows before and after a scan, and is exported."""
        self.source = PlaceSource()
        dialog = self._dialog()
        group = dialog.columns[0]
        column = group.extras["place"]
        row = dialog.rows[self.handles["Parsons"]]
        self.assertEqual(dialog.store.get_value(row, column), "Thomas:-")
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        text = dialog.store.get_value(row, column)
        self.assertTrue(text.startswith("Thomas:") and text != "Thomas:-", text)
        path = os.path.join(self.tmp.name, "scan.csv")
        dialog.export_csv(path)
        with open(path, encoding="utf-8") as handle:
            header = handle.readline()
        self.assertIn("Fake Place", header)

    def test_source_with_one_score_column(self) -> None:
        """A source can show one overall score column and a usage note."""

        # ------------------------------------------------------------
        #
        # OneColumnSource
        #
        # ------------------------------------------------------------
        class OneColumnSource(FakeSource):
            """A source with only the overall score column."""

            tiers = (TIER_SCORE,)

            def usage_text(self) -> str:
                """Return a fixed usage text."""
                return "7 of 10 queries used"

        self.source = OneColumnSource()
        dialog = self._dialog()
        self.assertEqual(list(dialog.columns[0].tiers), [TIER_SCORE])
        self.assertEqual(
            dialog.usage_labels["fake"].get_text(), "(7 of 10 queries used)"
        )
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        self.assertEqual(self._cell(dialog, "Weaver", TIER_SCORE), "2 · 100%")
        self.assertEqual(self._cell(dialog, "Abbot", TIER_SCORE), "–")
        self.assertIn("2 Match", dialog.summary_label.get_text())
        path = os.path.join(self.tmp.name, "scan.csv")
        dialog.export_csv(path)
        with open(path, encoding="utf-8") as handle:
            self.assertIn("Fake Match", handle.readline())

    def test_cited_records_hidden(self) -> None:
        """Records the person already cites are not counted or offered."""

        # ------------------------------------------------------------
        #
        # CitingSource
        #
        # ------------------------------------------------------------
        class CitingSource(FakeSource):
            """A source whose records the tree already cites."""

            def cited_keys(self, db: Any, person: Any) -> list[str]:
                """Return the records each surname already cites."""
                surname = person.get_primary_name().get_surname()
                return {"Weaver": ["W1"], "Parsons": ["D1"]}.get(surname, [])

        self.source = CitingSource()
        dialog = self._dialog()
        group = dialog.columns[0]
        row = dialog.rows[self.handles["Weaver"]]
        self.assertEqual(dialog.store.get_value(row, group.linked), "1 cited")
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        # Weaver: W2 is new, W1 is already cited.
        self.assertEqual(self._cell(dialog, "Weaver", TIER_GS), "1 · 100%")
        # Parsons: the only record found is already cited.
        self.assertEqual(self._cell(dialog, "Parsons", TIER_GS), "cited")
        self.assertEqual(self._cell(dialog, "Abbot", TIER_GS), "–")
        dialog.offer_matches(self.handles["Weaver"], self.source, TIER_GS)
        self.assertEqual(self.source.opened, [(self.handles["Weaver"], "W2")])
        dialog.offer_matches(self.handles["Parsons"], self.source, TIER_GS)
        self.assertIn("already cited", dialog.status_label.get_text())

    def test_skip_cited_people(self) -> None:
        """With skip_cited, people who cite the source are not searched."""

        # ------------------------------------------------------------
        #
        # SkippingSource
        #
        # ------------------------------------------------------------
        class SkippingSource(FakeSource):
            """A source that skips people who already cite it."""

            skip_cited = True

            def cited_keys(self, db: Any, person: Any) -> list[str]:
                """Return the record a Parsons already cites."""
                surname = person.get_primary_name().get_surname()
                return ["D1"] if surname == "Parsons" else []

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Record the surname searched for."""
                self.searched_names = getattr(self, "searched_names", [])
                self.searched_names.append(query.surnames[0])
                return super().search(query)

        self.source = SkippingSource()
        dialog = self._dialog()
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        self.assertNotIn("Parsons", self.source.searched_names)
        self.assertEqual(self._cell(dialog, "Parsons", TIER_GS), "cited")

    def test_saved_results_shown_on_open(self) -> None:
        """Results saved by one window are shown by the next."""
        first = self._dialog()
        first.run_scan([self.source], list(first.items.values()), True, FakeMeter)
        second = self._dialog()
        self.assertEqual(self._cell(second, "Weaver", TIER_GS), "2 · 100%")

    def test_threshold_and_filter(self) -> None:
        """A higher threshold redraws; matches-only hides empty rows."""
        dialog = self._dialog()
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        dialog.threshold_spin.set_value(100)
        self.assertEqual(self._cell(dialog, "Weaver", TIER_GS), "2 · 100%")
        dialog.matches_only_check.set_active(True)
        self.assertEqual(len(dialog.filter_model), 2)
        dialog.matches_only_check.set_active(False)
        self.assertEqual(len(dialog.filter_model), 3)

    def test_cancel(self) -> None:
        """Cancelling stops the scan early."""
        dialog = self._dialog()
        self.source.delay = 0.2
        meter = FakeMeter(cancel_after=1)
        done = dialog.run_scan(
            [self.source], list(dialog.items.values()), True, lambda *a, **k: meter
        )
        self.assertLess(done, 3)
        self.assertTrue(meter.closed)
        self.assertIn("cancelled", dialog.status_label.get_text())

    def test_open_merge_single_and_offer(self) -> None:
        """One match opens directly; the source records the merge."""
        dialog = self._dialog()
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        dialog.offer_matches(self.handles["Parsons"], self.source, TIER_GSB)
        self.assertEqual(self.source.opened, [(self.handles["Parsons"], "D1")])
        # Two matches for Weaver: a menu is offered and nothing opens yet.
        dialog.offer_matches(self.handles["Weaver"], self.source, TIER_GS)
        self.assertEqual(len(self.source.opened), 1)
        scored = dialog.scored[("fake", self.handles["Weaver"])]
        dialog.cb_menu_merge(None, self.handles["Weaver"], self.source, scored[0])
        self.assertEqual(self.source.opened[-1][0], self.handles["Weaver"])

    def test_action_buttons_keep_window_open(self) -> None:
        """
        Action buttons are dialog response buttons (so GTK orders them per
        platform), and pressing one does not end run(); Close does.
        """
        from gi.repository import GLib, Gtk

        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            RESPONSE_EXPORT,
            RESPONSE_MERGE,
            RESPONSE_SEARCH,
        )

        dialog = self._dialog()
        for response, button in (
            (RESPONSE_EXPORT, dialog.btn_export),
            (RESPONSE_SEARCH, dialog.btn_search),
            (RESPONSE_MERGE, dialog.btn_merge),
        ):
            self.assertIs(dialog.get_widget_for_response(response), button)
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        path = Gtk.TreePath(
            [r.path[0] for r in dialog.sort_model if r[1] == "Parsons"][0]
        )
        dialog.tree_view.get_selection().select_path(path)
        dialog.tree_view.set_cursor(path, None, False)
        steps = iter(
            [
                lambda: dialog.response(RESPONSE_SEARCH),
                lambda: dialog.response(RESPONSE_MERGE),
                lambda: dialog.response(Gtk.ResponseType.CLOSE),
            ]
        )

        def cb_step() -> bool:
            """Run the next step; return False when there are none left."""
            step = next(steps, None)
            if step is None:
                return False
            step()
            return True

        GLib.timeout_add(50, cb_step)
        self.assertEqual(dialog.run(), Gtk.ResponseType.CLOSE)
        self.assertEqual(self.source.searched, [self.handles["Parsons"]])
        self.assertEqual(self.source.opened, [(self.handles["Parsons"], "D1")])

    def test_merged_links_are_shown_and_updated(self) -> None:
        """
        A linked record the site merged into another: the notice counts it,
        and Update Links points the person at the surviving record.
        """
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import MERGED_FROM

        links = {self.handles["Weaver"]: "OLD-1"}

        # ------------------------------------------------------------
        #
        # LinkingSource
        #
        # ------------------------------------------------------------
        class LinkingSource(FakeSource):
            """Links Weaver to a record merged into NEW-1."""

            has_links = True

            def linked_key(self, db: Any, person: Any) -> str:
                """The person's link."""
                return links.get(person.get_handle(), "")

            def lookup(self, key: str) -> SourceMatch | None:
                """OLD-1 was merged into NEW-1."""
                survivor = _match("NEW-1", "Martin", "Weaver", 1948)
                if key == "OLD-1":
                    survivor.data = {MERGED_FROM: "OLD-1"}
                return survivor

            def update_link(self, db: Any, person_handle: Any, key: str) -> bool:
                """Change the link."""
                links[person_handle] = key
                return True

        self.source = LinkingSource()
        dialog = self._dialog()
        self.assertFalse(dialog.merged_bar.get_visible())
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        self.assertEqual(len(dialog.merged()), 1)
        self.assertTrue(dialog.merged_bar.get_visible())
        self.assertIn(
            "1 person is linked to a Fake record", dialog.merged_label.get_text()
        )

        asked: list[list[str]] = []

        def decline(lines: list[str]) -> bool:
            """Note what was asked, and say no."""
            asked.append(lines)
            return False

        self.assertEqual(dialog.update_merged_links(decline), 0)
        self.assertEqual(links[self.handles["Weaver"]], "OLD-1")
        self.assertEqual(dialog.update_merged_links(lambda lines: True), 1)
        self.assertIn("OLD-1 → NEW-1", asked[0][0])
        self.assertEqual(links[self.handles["Weaver"]], "NEW-1")
        self.assertEqual(dialog.merged(), [])
        self.assertFalse(dialog.merged_bar.get_visible())
        # The next scan looks up the new link: nothing merged any more.
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        self.assertEqual(dialog.merged(), [])

    def test_help_button(self) -> None:
        """Help is a dialog response button that keeps the window open."""
        from gi.repository import Gtk

        dialog = self._dialog()
        self.assertIs(
            dialog.get_widget_for_response(Gtk.ResponseType.HELP), dialog.btn_help
        )
        with patch.object(dialog, "cb_help") as cb_help:
            dialog.response(Gtk.ResponseType.HELP)
        cb_help.assert_called_once_with(dialog.btn_help)

    def test_unavailable_source_says_why(self) -> None:
        """
        A source that cannot be used greys out its Scan button with the
        reason, and says it if a scan is asked for anyway; once usable, the
        button comes back.
        """
        reason = "Sign in first."
        state = {"ok": False}
        patcher = patch.object(
            self.source,
            "available",
            side_effect=lambda: (state["ok"], "" if state["ok"] else reason),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        dialog = self._dialog()
        button = dialog.scan_buttons[self.source.source_id]
        self.assertFalse(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), reason)
        dialog.cb_scan(button, [self.source])
        self.assertEqual(dialog.status_label.get_text(), reason)
        state["ok"] = True
        dialog._update_buttons()
        self.assertTrue(button.get_sensitive())

    def test_export_csv(self) -> None:
        """The CSV has a header and one row per person."""
        dialog = self._dialog()
        dialog.run_scan([self.source], list(dialog.items.values()), True, FakeMeter)
        path = os.path.join(self.tmp.name, "out.csv")
        self.assertEqual(dialog.export_csv(path), 3)
        with open(path, encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(len(rows), 4)
        self.assertIn("Fake g/s", rows[0])
        self.assertEqual(rows[1][0], "Abbot")

    def test_show_check_boxes(self) -> None:
        """
        Each source has a "show" check box, on by default; unchecking one
        hides its columns and leaves it out of Scan All, the summary and
        the CSV.
        """
        from gramps.gui.gwizard.gwizard_filemerge_recordscandialog import (
            RecordScanDialog,
        )

        # ------------------------------------------------------------
        #
        # OtherSource
        #
        # ------------------------------------------------------------
        class OtherSource(FakeSource):
            """A second source, for a second check box."""

            source_id = "other"
            title = "Other"

        other = OtherSource()
        dialog = RecordScanDialog(
            self.dbstate,
            sources=[self.source, other],
            cache=ScanCache(self.cache_path),
        )
        self.addCleanup(dialog.destroy)
        self.assertTrue(all(c.get_active() for c in dialog.show_checks.values()))
        dialog.run_scan(
            [self.source, other], list(dialog.items.values()), True, FakeMeter
        )
        self.assertIn("Other:", dialog.summary_label.get_text())

        dialog.show_checks["other"].set_active(False)
        self.assertFalse(
            any(c.get_visible() for c in dialog.source_view_columns["other"])
        )
        self.assertTrue(
            all(c.get_visible() for c in dialog.source_view_columns["fake"])
        )
        self.assertNotIn("Other:", dialog.summary_label.get_text())
        self.assertFalse(dialog.scan_buttons["other"].get_sensitive())
        from unittest import mock

        with mock.patch.object(dialog, "run_scan") as run_scan:
            dialog.cb_scan(None, None)
        self.assertEqual([s.source_id for s in run_scan.call_args.args[0]], ["fake"])
        path = os.path.join(self.tmp.name, "shown.csv")
        dialog.export_csv(path)
        with open(path, encoding="utf-8") as handle:
            header = next(csv.reader(handle))
        self.assertIn("Fake g/s", header)
        self.assertFalse(any(name.startswith("Other") for name in header))

        dialog.show_checks["other"].set_active(True)
        self.assertTrue(
            all(c.get_visible() for c in dialog.source_view_columns["other"])
        )
        self.assertIn("Other:", dialog.summary_label.get_text())


if __name__ == "__main__":
    unittest.main()
