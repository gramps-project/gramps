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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Tests for error-report copying and truthful manual-submission guidance."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gui.logger._errorreportassistant import ErrorReportAssistant


# -------------------------------------------------------------------------
#
# ErrorReportAssistantTest
#
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ErrorReportAssistantTest(unittest.TestCase):
    """Exercise clipboard recovery and final manual-submission guidance."""

    def setUp(self) -> None:
        """Create the assistant with fictional diagnostics."""
        self.display_url_patcher = patch(
            "gramps.gui.logger._errorreportassistant.display_url"
        )
        self.display_url = self.display_url_patcher.start()
        self.launch_url_patcher = patch(
            "gramps.gui.logger._errorreportassistant.launch_url"
        )
        self.launch_url = self.launch_url_patcher.start()
        self.launch_url.return_value.accepted = True
        rotate_handler = Mock()
        rotate_handler.get_formatted_log.return_value = ["Fictional log entry"]
        self.assistant = ErrorReportAssistant("Fictional error", rotate_handler)

    def tearDown(self) -> None:
        """Destroy the assistant and its GTK pages."""
        self.assistant.destroy()
        self.display_url_patcher.stop()
        self.launch_url_patcher.stop()

    def set_report(self, text: str) -> None:
        """Set exact fictional report text in the visible report buffer."""
        self.assistant._final_report_text_buffer.set_text(text)

    def test_copy_preserves_exact_unicode_and_redacted_report(self) -> None:
        """Copy uses the exact visible report, including Unicode and redactions."""
        report = "Fictional person: Zoë\nEmail: [REDACTED]\nLiteral <&>"
        self.set_report(report)
        standard = Mock()
        primary = Mock()
        with (
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get_for_display",
                return_value=standard,
            ),
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get",
                return_value=primary,
            ),
        ):
            self.assertTrue(self.assistant._copy_to_clipboard())

        standard.set_text.assert_called_once_with(report, -1)
        primary.set_text.assert_called_once_with(report, -1)
        self.assertEqual(self.assistant._last_copied_report_text, report)
        self.assertEqual(
            self.assistant._copy_status_label.get_text(),
            "Report copied to the clipboard.",
        )
        self.assertTrue(self.assistant._copy_status_label.get_selectable())

    def test_standard_clipboard_failure_shows_details_and_retries(self) -> None:
        """A failed copy leaves the report available and an explicit retry works."""
        self.set_report("Fictional retry report")
        standard = Mock()
        standard.set_text.side_effect = [OSError("Access <denied> & locked"), None]
        primary = Mock()
        with (
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get_for_display",
                return_value=standard,
            ),
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get",
                return_value=primary,
            ),
        ):
            self.assertFalse(self.assistant._copy_to_clipboard())
            status = self.assistant._copy_status_label.get_text()
            self.assertIn("OSError: Access <denied> & locked", status)
            self.assertIn("retry", status.lower())
            self.assertIsNone(self.assistant._last_copied_report_text)

            self.assertTrue(self.assistant._copy_to_clipboard())

        standard.set_text.assert_any_call("Fictional retry report", -1)
        primary.set_text.assert_called_once_with("Fictional retry report", -1)
        self.assertEqual(
            self.assistant._copy_status_label.get_text(),
            "Report copied to the clipboard.",
        )

    def test_primary_selection_failure_keeps_standard_copy_success(self) -> None:
        """Optional PRIMARY failure never misreports a successful normal copy."""
        self.set_report("Fictional standard clipboard report")
        standard = Mock()
        with (
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get_for_display",
                return_value=standard,
            ),
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get",
                side_effect=OSError("PRIMARY unavailable"),
            ),
        ):
            self.assertTrue(self.assistant._copy_to_clipboard())

        standard.set_text.assert_called_once_with(
            "Fictional standard clipboard report", -1
        )
        self.assertEqual(
            self.assistant._last_copied_report_text,
            "Fictional standard clipboard report",
        )
        status = self.assistant._copy_status_label.get_text()
        self.assertIn("Report copied to the clipboard", status)
        self.assertIn("PRIMARY selection was unavailable", status)
        self.assertNotIn("Copy failed", status)

    def test_report_edit_after_copy_requires_recopy(self) -> None:
        """Changing the prepared report marks the prior clipboard copy stale."""
        self.set_report("Fictional first version")
        with (
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get_for_display",
                return_value=Mock(),
            ),
            patch(
                "gramps.gui.logger._errorreportassistant.Gtk.Clipboard.get",
                return_value=Mock(),
            ),
        ):
            self.assistant._copy_to_clipboard()

        self.set_report("Fictional corrected version")
        self.assertEqual(
            self.assistant._copy_status_label.get_text(),
            "Report changed; copy again.",
        )

    def test_completion_requires_manual_copy_open_and_submission(self) -> None:
        """Completion copy does not imply clipboard use, browser launch or filing."""
        self.assertIsNone(self.assistant._last_copied_report_text)
        self.assertIn("Paste it there", self.assistant._completion_label.get_text())
        self.assertIn("submit it", self.assistant._completion_label.get_text())
        self.assertEqual(self.assistant._tracker_button.get_label(), "Open bug tracker")
        self.assertEqual(self.assistant._copy_button.get_label(), "Copy to clipboard")
        self.display_url.assert_not_called()

    def test_tracker_action_only_requests_browser_open(self) -> None:
        """The button opens the tracker but does not claim it filed the report."""
        original_guidance = self.assistant._completion_label.get_text()
        self.assistant._start_gramps_bts_in_browser()

        self.launch_url.assert_called_once()
        self.assertIn("bugs", self.launch_url.call_args.args[0].lower())
        self.display_url.assert_not_called()
        self.assertEqual(self.assistant._completion_label.get_text(), original_guidance)


if __name__ == "__main__":
    unittest.main()
