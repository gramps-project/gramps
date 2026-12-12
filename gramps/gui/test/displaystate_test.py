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
"""Exercise database-bound navigation and display-state logging."""

import logging
import unittest
from unittest.mock import Mock, patch

from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.dbstate import DbState
from gramps.gen.lib import Person
from gramps.gen.types import PersonHandle
from gramps.gui.displaystate import DisplayState, History, WarnHandler


# -------------------------------------------------------------------------
# NavigationLifetimeTest
# -------------------------------------------------------------------------
class NavigationLifetimeTest(unittest.TestCase):
    """Keep visits and ongoing operations scoped to their actual tree."""

    def setUp(self) -> None:
        """Open an isolated tree with an initial person."""
        self.state = DbState()
        self.database = make_database("sqlite")
        self.database.load(":memory:")
        self.addCleanup(self.close_tree)
        self.state.db = self.database
        person = Person()
        person.get_primary_name().set_first_name("Fictionalzz")
        with DbTxn("Fictional navigation", self.database) as transaction:
            self.handle = self.database.add_person(person, transaction)
        self.database.set_default_person_handle(self.handle)
        self.history = History(self.state, "Person")
        self.assertEqual(self.history.present(), self.handle)

    def close_tree(self) -> None:
        """Close only the disposable database, once."""
        if self.database.is_open():
            self.database.close()

    def test_close_does_not_reselect_person(self) -> None:
        """A no-database signal arrives before the old database closes."""
        changes: list[str] = []
        self.history.connect("active-changed", changes.append)
        self.state.no_database()
        self.assertEqual(changes, [""])
        self.assertFalse(
            self.history.present() or self.history.history or self.history.mru
        )

    def test_replacement_retires_previous_visits(self) -> None:
        """A replacement without an intermediate close also has a fresh history."""
        other = make_database("sqlite")
        other.load(":memory:")
        self.addCleanup(other.close)
        self.state.db = other
        self.state.signal_change()
        self.assertFalse(self.history.present() or self.history.mru)
        self.history.connect_signals(self.database)
        self.assertIs(self.history._signal_db, other)

    def test_close_during_recency_notification(self) -> None:
        """Do not publish a retired handle after a recency listener closed the tree."""
        changes: list[str] = []
        self.history.connect("active-changed", changes.append)
        key = self.history.connect("mru-changed", self.cb_close)
        self.history.push(PersonHandle("fictional-new-visit"))
        self.history.disconnect(key)
        self.assertEqual(changes, [""])

    def cb_close(self, recent: list[PersonHandle]) -> None:
        """Close the tree from an active navigation listener."""
        if recent and recent[-1] == "fictional-new-visit":
            self.state.no_database()

    def test_progress_binding_tracks_one_tree(self) -> None:
        """Rebinding the same database must not multiply progress subscriptions."""
        display = object.__new__(DisplayState)
        display.progress_monitor = Mock()
        display.history_lookup = {}
        first, second = Mock(), Mock()
        first.connect.return_value = 14
        display.db_changed(first)
        display.db_changed(first)
        display.db_changed(second)
        first.connect.assert_called_once_with(
            "long-op-start", display.progress_monitor.add_op
        )
        first.disconnect.assert_called_once_with(14)
        second.connect.assert_called_once_with(
            "long-op-start", display.progress_monitor.add_op
        )


class WarnHandlerTest(unittest.TestCase):
    """Verify warning-handler GTK work is deferred to the main loop."""

    def test_emit_defers_timer_and_button_updates(self) -> None:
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

    def test_main_loop_callbacks_update_timer_and_button(self) -> None:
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
