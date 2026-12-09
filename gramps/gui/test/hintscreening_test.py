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
import unittest
from unittest.mock import patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.utils.hints import HintFact, HintHistory, HintRecord, HintSettings
from gramps.gui.hintscreening import HintReview, screening_settings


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
        self.directory.cleanup()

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
