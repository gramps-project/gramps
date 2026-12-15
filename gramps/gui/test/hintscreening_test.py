#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Native settings-to-review checks using fictional records only."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from pathlib import Path
from tempfile import TemporaryDirectory
from collections.abc import Iterator
from threading import Event, get_ident
from time import monotonic, sleep
from typing import Any
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.fs.recordhints import HistoricalHint, TreeMatch
from gramps.gen.types import PersonHandle
from gramps.gen.utils.hints import HintFact, HintHistory, HintRecord, HintSettings
from gramps.gui.hintscreening import (
    HintQueue,
    HintReview,
    HistoricalHints,
    screening_settings,
)


def descendants(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    """Find named controls without tying tests to layout coordinates."""
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)


# -------------------------------------------------------------------------
# HintScreeningWidgetsTest
# -------------------------------------------------------------------------
class HintScreeningWidgetsTest(unittest.TestCase):
    """Native controls use the same assessment and independent display settings."""

    def setUp(self) -> None:
        """Retain preferences and use a disposable journal."""
        self.saved = {
            key: config.get("hints." + key) for key in HintSettings.__dataclass_fields__
        }
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.history = HintHistory(
            "fictional-settings-fixture", Path(self.directory.name)
        )
        config.set("hints.mode", "basic")
        self.settings = screening_settings()
        self.review = HintReview(None, HintRecord("Example", "FICTIONAL"), self.history)

    def tearDown(self) -> None:
        """Disconnect native callbacks before restoring the isolated profile."""
        self.settings.destroy()
        self.review.destroy()
        for key, value in self.saved.items():
            config.set("hints." + key, value)

    def test_comparison_is_scoped_and_cancellable(self) -> None:
        """Compare a fictional match without disclosing it after navigation."""
        state, ui, session = Mock(), Mock(), Mock()
        handle = PersonHandle("fictional-local")
        ui.get_active.return_value = handle
        local = HintRecord("Gramps", handle, names=("Local Fictional",))
        remote = HintRecord("FamilySearch", "ZZZZ-ABC", names=("Robin Fictional",))
        other = HintRecord("FamilySearch", "ZZZZ-DEF", names=("Other Fictional",))
        with (
            patch("gramps.gui.hintscreening.get_active_session", return_value=session),
            patch("gramps.gui.hintscreening.hints_enabled", return_value=True),
            patch("gramps.gui.hintscreening.require_hint_scope"),
            patch("gramps.gui.hintscreening.local_record", return_value=local),
            patch("gramps.gui.hintscreening.TreeMatchRequest.prepare") as prepare,
            patch("gramps.gui.hintscreening.Thread") as worker,
        ):
            panel = HistoricalHints(state, ui, handle, "ZZZ-ZZZ")
            self.addCleanup(panel.destroy)
            panel.show_all()
            self.assertFalse(panel.clear.get_visible())
            panel.duplicates.clicked()
            prepare.assert_called_once()
            token = panel.pending
            self.assertIsNotNone(token)
            panel.clear.clicked()
            self.assertTrue(token and token.is_set())
            self.assertFalse(panel.results.get_children())
            self.assertTrue(panel.start.get_sensitive())
            worker.return_value.start.assert_called_once()
            panel.show_candidates((TreeMatch(remote, 5), TreeMatch(other, None)), "")
            selector = next(
                item
                for item in descendants(panel)
                if isinstance(item, Gtk.ComboBoxText)
            )
            self.assertTrue(selector.get_accessible().get_name())
            for index, name in enumerate(("Robin Fictional", "Other Fictional")):
                selector.set_active(index)
                text = " ".join(
                    item.get_text()
                    for item in descendants(panel.results)
                    if isinstance(item, Gtk.Label)
                )
                self.assertIn(name, text)
                self.assertIn("Local Fictional", text)
            ui.get_active.return_value = PersonHandle("someone-else")
            selector.set_active(0)
            self.assertFalse(panel.results.get_children())
            self.assertFalse(panel.duplicates.get_sensitive())

    def test_historical_links_retire_with_results(self) -> None:
        """Offer both contextual views and refuse stale browser actions."""
        state, ui, session = Mock(), Mock(), Mock()
        handle = PersonHandle("fictional-local")
        ui.get_active.return_value = handle
        base = "https://beta.familysearch.org/tree-page-links/trees/GLOBAL/persons/ZZZ-ZZZ/records/ZZZZ-XYZ?view="
        with (
            patch("gramps.gui.hintscreening.get_active_session", return_value=session),
            patch("gramps.gui.hintscreening.require_hint_scope"),
        ):
            panel = HistoricalHints(state, ui, handle, "ZZZ-ZZZ")
            self.addCleanup(panel.destroy)
            panel.show_hints(
                (HistoricalHint("Fictional", None, 4, base + "sourceLinker"),), ""
            )
            links = [
                item
                for item in descendants(panel.results)
                if isinstance(item, Gtk.LinkButton)
            ]
            self.assertEqual(
                [link.get_uri() for link in links],
                [base + "recordDetails", base + "sourceLinker"],
            )
            self.assertFalse(panel.cb_review(links[0]))
            panel.discard_results()
            self.assertTrue(panel.cb_review(links[0]))

    def open_queue(self) -> HintQueue:
        """Open an isolated account scope without logging in or contacting a service."""
        self.history.set_enabled(True)
        self.history.offer("FamilySearch", "SYNTHETIC-123", "local")
        self.session = Mock(logged=True, authorization_epoch=4)
        state = Mock()
        state.is_open.return_value = True
        state.db.get_person_from_handle.return_value = None
        for name, value in (
            ("get_active_session", self.session),
            ("review_history", self.history),
        ):
            replacement = patch("gramps.gui.hintscreening." + name, return_value=value)
            replacement.start()
            self.addCleanup(replacement.stop)
        settings = patch("gramps.gui.hintscreening.config", wraps=config)
        settings.start().get.return_value = True
        self.addCleanup(settings.stop)
        queue = HintQueue(state, Mock(), person="local")
        self.addCleanup(queue.destroy)
        return queue

    def wait_queue(self, queue: HintQueue) -> None:
        """Wait for the real GTK-thread handoff with a bounded deadline."""
        deadline = monotonic() + 5
        while queue.pending is not None and monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            sleep(0.002)
        self.assertIsNone(queue.pending)

    def test_journal_worker_and_local_filter(self) -> None:
        """A slow journal read does not block GTK or repeat when filtering."""
        started, release = Event(), Event()
        threads = []
        read = self.history.entries

        def delayed(*args: Any, **kwargs: Any) -> tuple[list[dict[str, Any]], bool]:
            """Wait until the loading state has been inspected on the main thread."""
            threads.append(get_ident())
            started.set()
            release.wait(5)
            return read(*args, **kwargs)

        with patch.object(self.history, "entries", side_effect=delayed) as scan:
            try:
                queue = self.open_queue()
                self.assertTrue(started.wait(2))
                self.assertNotIn(get_ident(), threads)
                self.assertIsNotNone(queue.pending)
                self.assertFalse(queue.dbstate.db.get_person_from_handle.called)
            finally:
                release.set()
            self.wait_queue(queue)
            self.assertIsNotNone(queue.page)
            queue.dbstate.db.get_person_from_handle.assert_called_once_with("local")
            filters = next(
                widget
                for widget in descendants(queue)
                if isinstance(widget, Gtk.ComboBoxText)
            )
            filters.set_active_id("rejected")
            self.assertFalse(
                any(
                    isinstance(widget, Gtk.Label)
                    and "SYNTHETIC-123" in widget.get_text()
                    for widget in descendants(queue)
                )
            )
            filters.set_active_id("all")
            self.assertTrue(
                any(
                    isinstance(widget, Gtk.Label)
                    and "SYNTHETIC-123" in widget.get_text()
                    for widget in descendants(queue)
                )
            )
            self.assertLessEqual(queue.get_preferred_width()[0], 320)
            scan.assert_called_once()

    def test_late_journal_page_is_not_shared_across_accounts(self) -> None:
        """Refresh, authorisation expiry and destruction all retire pending pages."""
        queue = self.open_queue()
        retired = queue.pending
        assert retired is not None
        queue.refresh()
        self.assertTrue(retired.cancelled.is_set())
        queue.cb_loaded(retired)
        self.session.authorization_epoch += 1
        self.wait_queue(queue)
        self.assertIsNone(queue.page)
        queue.dbstate.db.get_person_from_handle.assert_not_called()
        other = self.open_queue()
        final = other.pending
        assert final is not None
        other.destroy()
        self.assertTrue(final.cancelled.is_set())
        with patch.object(other, "retire_page") as retire:
            other.cb_destroy_queue(other)
            retire.assert_not_called()
        if not final.future.cancelled():
            final.future.result(timeout=5)
        other.cb_loaded(final)
        self.assertIsNone(other.page)

    def test_journal_read_failure_offers_local_retry(self) -> None:
        """A failed scan is not an empty review queue."""
        with patch.object(self.history, "entries", side_effect=PermissionError):
            with self.assertLogs("gramps.gui.hintscreening", level="WARNING"):
                queue = self.open_queue()
                self.wait_queue(queue)
        retry = next(
            widget
            for widget in descendants(queue)
            if isinstance(widget, Gtk.Button)
            and widget.get_label() == "Retry local history"
        )
        retry.clicked()
        self.wait_queue(queue)
        self.assertIsNotNone(queue.page)

    def test_mode_and_display_changes_refresh_the_open_review(self) -> None:
        """Off is visibly unscreened; presentation changes preserve assessment basis."""
        mode = next(
            widget
            for widget in descendants(self.settings)
            if isinstance(widget, Gtk.ComboBoxText)
        )
        mode.set_active_id("off")
        self.assertEqual(config.get("hints.mode"), "off")
        self.assertEqual(self.review.assessment["outcome"], "unscreened")
        self.assertIn("Unscreened", self.review.get_label())
        mode.set_active_id("standard")
        before = self.review.assessment["version"]
        uncertain = next(
            widget
            for widget in descendants(self.settings)
            if isinstance(widget, Gtk.CheckButton)
            and widget.get_name() == "hint-screening-show_uncertain"
        )
        uncertain.set_active(False)
        self.assertEqual(self.review.assessment["version"], before)
        self.assertIn("Hidden hint", self.review.get_label())
        self.assertIsNotNone(self.review.get_child())

    def test_retired_review_does_not_rebuild_from_a_queued_change(self) -> None:
        """A queued notification after destroy must not touch native child widgets."""
        self.review.destroy()
        with patch.object(self.review, "refresh") as refresh:
            self.review.cb_changed()
            refresh.assert_not_called()

    def test_dismissal_can_be_restored_in_the_same_review(self) -> None:
        """Feedback never changes the recommendation or requires another workflow."""
        before = self.review.assessment.copy()
        dismiss = next(
            widget
            for widget in descendants(self.review)
            if isinstance(widget, Gtk.Button) and widget.get_label() == "Dismiss hint"
        )
        dismiss.clicked()
        self.assertTrue(self.history.get(self.review.key)["dismissed"])
        restore = next(
            widget
            for widget in descendants(self.review)
            if isinstance(widget, Gtk.Button)
            and widget.get_label() == "Restore dismissed hint"
        )
        restore.clicked()
        self.assertFalse(self.history.get(self.review.key)["dismissed"])
        self.assertEqual(self.review.assessment, before)

    def test_history_failure_is_visible_even_when_uncertain_hints_are_hidden(
        self,
    ) -> None:
        """A failed journal read leaves review available without false dismissal."""
        with patch.object(self.history, "remember", side_effect=OSError("fixture")):
            config.set("hints.show_uncertain", False)
            self.review.refresh()
        self.assertIn("needs attention", self.review.get_label())
        self.assertFalse(self.review.assessment["hidden"])
        text = "\n".join(
            widget.get_text()
            for widget in descendants(self.review)
            if isinstance(widget, Gtk.Label)
        )
        self.assertIn("earlier files have been retained", text)
        self.assertFalse(
            any(
                isinstance(widget, Gtk.Button) and widget.get_label() == "Dismiss hint"
                for widget in descendants(self.review)
            )
        )

    def test_each_claim_keeps_visible_values_and_source_references(self) -> None:
        """Contradictory births remain individually inspectable in one review."""
        self.review.local = HintRecord(
            "Gramps",
            "LOCAL",
            names=("Fictional",),
            facts=(HintFact("birth:date", "1900", (1900, 1900)),),
        )
        self.review.incoming = HintRecord(
            "Example",
            "FICTIONAL",
            names=("Fictional",),
            facts=(
                HintFact("birth:date", "1900", (1900, 1900), ("SOURCE-A",), "FIRST"),
                HintFact("birth:date", "1940", (1940, 1940), ("SOURCE-B",), "SECOND"),
            ),
        )
        self.review.refresh()
        text = "\n".join(
            widget.get_text()
            for widget in descendants(self.review)
            if isinstance(widget, Gtk.Label)
        )
        for expected in (
            "1900",
            "1940",
            "SOURCE-A",
            "SOURCE-B",
            "FIRST",
            "SECOND",
            "Conflicts",
        ):
            self.assertIn(expected, text)
