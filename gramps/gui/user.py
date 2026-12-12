#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010  Brian G. Matherly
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

"""
The User class provides basic interaction with the user.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from typing import Any
import time

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

from gramps.gen import user
from .utils import ProgressMeter
from .activity import ActivityOperation
from .dialog import (
    WarningDialog,
    ErrorDialog,
    DBErrorDialog,
    RunDatabaseRepair,
    InfoDialog,
    QuestionDialog2,
)


# -------------------------------------------------------------------------
#
# User class
#
# -------------------------------------------------------------------------
class User(user.UserBase):
    """
    This class provides a means to interact with the user via GTK.
    It implements the interface in :class:`.gen.user.UserBase`
    """

    def __init__(
        self,
        callback: user.UserCallback | None = None,
        error: user.UserCallback | None = None,
        parent: object | None = None,
        uistate: Any = None,
        dbstate: Any = None,
        activity: ActivityOperation | None = None,
    ) -> None:
        """Connect GTK feedback to the active parent and optional activity."""
        user.UserBase.__init__(self, callback, error, uistate, dbstate)
        self._progress: ProgressMeter | None = None
        self._last_pump = 0.0
        self._pulse_progress = False
        self.activity = activity
        self._activity_steps = 0
        self._activity_index = 0
        self._print_func = self._gui_print

        if parent:
            self.parent = parent
        elif uistate:
            self.parent = uistate.window
        else:
            self.parent = None

    def begin_filter_progress(self) -> None:
        """Start pulsing the status bar progress indicator during filter application."""
        self._pulse_progress = True
        if self.uistate is not None:
            self.uistate.progress.show()

    def end_filter_progress(self) -> None:
        """Stop pulsing the status bar progress indicator after filter application."""
        self._pulse_progress = False
        if self.uistate is not None:
            self.uistate.progress.hide()

    def _gui_print(self, msg: str) -> None:
        """Route filter messages to their owner or the configured stream."""
        if self.uistate is not None:
            hook = getattr(self.uistate, "filter_print_func", None)
            if hook is not None:
                hook(msg)
                return
        self._fileout.write(msg + "\n")

    def begin_progress(self, title: str, message: str, steps: int) -> None:
        """
        Start showing a progress indicator to the user.

        :param title: the title of the progress meter
        :type title: str
        :param message: the message associated with the progress meter
        :type message: str
        :param steps: the total number of steps for the progress meter.
                      a value of 0 indicates that the ending is unknown and the
                      meter should just show activity.
        :type steps: int
        :returns: none
        """
        self._activity_steps = steps
        self._activity_index = 0
        self._progress = ProgressMeter(title, parent=self.parent)
        if steps > 0:
            self._progress.set_pass(message, steps, ProgressMeter.MODE_FRACTION)
        else:
            self._progress.set_pass(message, mode=ProgressMeter.MODE_ACTIVITY)

    def step_progress(self) -> None:
        """
        Advance the progress meter.
        """
        if self.activity is not None and self._activity_steps > 0:
            self._activity_index += 1
            self.activity.update(100.0 * self._activity_index / self._activity_steps)
        if self._progress:
            self._progress.step()
        else:
            now = time.monotonic()
            if now - self._last_pump > 0.1:  # at most ~10 pumps/s
                self._last_pump = now
                if self._pulse_progress and self.uistate is not None:
                    self.uistate.progress.pulse()
                if self.uistate is not None:
                    step_hook = getattr(self.uistate, "filter_step_func", None)
                    if step_hook is not None:
                        step_hook()
                while Gtk.events_pending():
                    Gtk.main_iteration()

    def end_progress(self) -> None:
        """
        Stop showing the progress indicator to the user.
        """
        if self._progress:
            self._progress.close()
            self._progress = None
        self._activity_steps = 0
        self._activity_index = 0

    def prompt(
        self,
        title: str,
        message: str,
        accept_label: str,
        reject_label: str,
        parent: object | None = None,
        default_label: str | None = None,
    ) -> bool:
        """
        Prompt the user with a message to select an alternative.

        :param title: the title of the question, e.g.: "Undo history warning"
        :type title: str
        :param message: the message, e.g.: "Proceeding with the tool will erase
                        the undo history. If you think you may want to revert
                        running this tool, please stop here and make a backup
                        of the DB."
        :type question: str
        :param accept_label: what to call the positive choice, e.g.: "Proceed"
        :type accept_label: str
        :param reject_label: what to call the negative choice, e.g.: "Stop"
        :param default_label: the label of the default
        :type default_label: str or None
        :type reject_label: str
        :returns: the user's answer to the question
        :rtype: bool
        """
        dialog = QuestionDialog2(
            title, message, accept_label, reject_label, parent=parent
        )
        if default_label == accept_label and accept_label != reject_label:
            choice = dialog.top.get_widget_for_response(Gtk.ResponseType.ACCEPT)
            choice.grab_default()
            choice.grab_focus()
        return bool(dialog.run())

    def warn(self, title: str, warning: str = "") -> None:
        """
        Warn the user.

        :param title: the title of the warning
        :type title: str
        :param warning: the warning
        :type warning: str
        :returns: none
        """
        if self.activity is not None:
            self.activity.mark_problem()
        WarningDialog(title, warning, parent=self.parent)

    def notify_error(self, title: str, error: str = "") -> None:
        """
        Notify the user of an error.

        :param title: the title of the error
        :type title: str
        :param error: the error message
        :type error: str
        :returns: none
        """
        if self.activity is not None:
            self.activity.mark_problem()
        if self.error_function:
            self.error_function(title, error, parent=self.parent)
        else:
            ErrorDialog(title, error, parent=self.parent)

    def notify_db_error(self, error: str) -> None:
        """
        Notify the user of a DB error.

        :param error: the DB error message
        :type error: str
        :returns: none
        """
        if self.activity is not None:
            self.activity.mark_problem()
        DBErrorDialog(error, parent=self.parent)

    def notify_db_repair(self, error: str) -> None:
        """
        Notify the user their DB might need repair.

        :param error: the DB error message
        :type error: str
        :returns: none
        """
        if self.activity is not None:
            self.activity.mark_problem()
        RunDatabaseRepair(error, parent=self.parent)

    def info(
        self,
        msg1: str,
        infotext: str,
        parent: object | None = None,
        monospaced: bool = False,
    ) -> None:
        """
        Calls the GUI InfoDialog
        """
        InfoDialog(msg1, infotext, parent, monospaced)
