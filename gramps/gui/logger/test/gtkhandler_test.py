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
"""Tests for the GTK logging handler."""

import logging
import unittest
from unittest.mock import Mock, patch

from gramps.gui.logger._gtkhandler import GtkHandler


class GtkHandlerTest(unittest.TestCase):
    """Verify error windows are created on the GTK main loop."""

    def test_emit_defers_error_window_creation(self):
        """Worker-thread logging only schedules the GTK callback."""
        handler = GtkHandler()
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="background error",
            args=(),
            exc_info=None,
        )

        with patch("gramps.gui.logger._gtkhandler.GLib.idle_add") as idle_add:
            with patch("gramps.gui.logger._gtkhandler.ErrorView") as error_view:
                handler.emit(record)

        idle_add.assert_called_once_with(handler._show_error_view, record)
        error_view.assert_not_called()

    def test_main_loop_callback_creates_error_window(self):
        """The deferred callback stores the record and creates the view."""
        handler = GtkHandler(rotate_handler=Mock())
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="main-loop error",
            args=(),
            exc_info=None,
        )

        with patch("gramps.gui.logger._gtkhandler.ErrorView") as error_view:
            self.assertFalse(handler._show_error_view(record))

        self.assertIs(handler.get_record(), record)
        error_view.assert_called_once_with(
            error_detail=handler, rotate_handler=handler._rotate_handler
        )


if __name__ == "__main__":
    unittest.main()
