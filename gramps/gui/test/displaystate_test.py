#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 or 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Tests for the display-state logging handlers."""

import logging
import unittest
from unittest.mock import Mock, patch

from gramps.gui.displaystate import WarnHandler


class WarnHandlerTest(unittest.TestCase):
    """Verify warning-handler GTK work is deferred to the main loop."""

    def test_emit_defers_timer_and_button_updates(self):
        """Worker-thread logging schedules both GTK operations."""
        button = Mock()
        handler = WarnHandler(capacity=4, button=button)
        record = logging.LogRecord(
            name="test",
            level=logging.WARNING,
            pathname=__file__,
            lineno=1,
            msg="background warning",
            args=(),
            exc_info=None,
        )

        with patch("gramps.gui.displaystate.GLib.idle_add") as idle_add:
            handler.emit(record)

        self.assertEqual(idle_add.call_count, 2)
        scheduled = [call.args[0] for call in idle_add.call_args_list]
        self.assertIn(handler._start_warning_timer, scheduled)
        self.assertIn(handler._show_warning_button, scheduled)
        button.show.assert_not_called()

    def test_main_loop_callbacks_update_timer_and_button(self):
        """The deferred callbacks perform GTK work on the main loop."""
        button = Mock()
        handler = WarnHandler(capacity=4, button=button)

        with patch(
            "gramps.gui.displaystate.GLib.timeout_add", return_value=17
        ) as timeout_add:
            self.assertFalse(handler._start_warning_timer())

        timeout_add.assert_called_once_with(3 * 60 * 1000, handler._check_clear)
        self.assertEqual(handler.timer, 17)
        self.assertFalse(handler._show_warning_button())
        button.show.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
