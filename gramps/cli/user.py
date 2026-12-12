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

# ------------------------------------------------------------------------
#
# Gramps Modules
#
# ------------------------------------------------------------------------
from typing import Any

from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.const import URL_BUGHOME
from gramps.gen import user

# ------------------------------------------------------------------------
#
# Private Constants
#
# ------------------------------------------------------------------------
_SPINNER = ["|", "/", "-", "\\"]


# -------------------------------------------------------------------------
#
# User class
#
# -------------------------------------------------------------------------
class User(user.UserBase):
    """
    This class provides a means to interact with the user via CLI.
    It implements the interface in :class:`.gen.user.UserBase`
    """

    def __init__(
        self,
        callback: user.UserCallback | None = None,
        error: user.UserCallback | None = None,
        auto_accept: bool = False,
        quiet: bool = False,
        uistate: Any = None,
        dbstate: Any = None,
    ) -> None:
        """
        Init.

        :param error: If given, notify_error delegates to this callback
        :type error: function(title, error)
        """
        user.UserBase.__init__(self, callback, error, uistate, dbstate)
        self.steps = 0
        self.current_step = 0
        self._input = input
        self._print_func = lambda msg: self._fileout.write(msg + "\n")

        self._auto_accept = auto_accept
        self._quiet = quiet

    def _default_callback(self, percentage: float, text: str | None) -> None:
        """Keep callback output silent in quiet mode without replacing methods."""
        if not self._quiet:
            super()._default_callback(percentage, text)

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
        if self._quiet:
            return
        self.steps = steps
        self.current_step = 0
        self.display_progress()
        self._fileout.write(message)

    def step_progress(self) -> None:
        """
        Advance the progress meter.
        """
        if self._quiet:
            return
        self.current_step += 1
        self.display_progress()

    def end_progress(self) -> None:
        """
        Stop showing the progress indicator to the user.
        """
        if not self._quiet:
            self.display_progress(end=True)

    def display_progress(self, end: bool = False) -> None:
        """Render the current step or finish the terminal progress line."""
        if end:
            self.steps = self.current_step = 1
        if self.steps == 0:
            self.current_step %= 4
            self._fileout.write("\r  %s  " % _SPINNER[self.current_step])
        else:
            percent = int((float(self.current_step) / self.steps) * 100)
            self._fileout.write("\r%3d%% " % percent)
        if end:
            self._fileout.write("\n")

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
        :type reject_label: str
        :param default_label: the label of the default
        :type default_label: str or None
        :returns: the user's answer to the question
        :rtype: bool
        """
        if self._auto_accept:
            return True
        accept_text = (
            accept_label.replace("__", "\0").replace("_", "").replace("\0", "_")
        )
        reject_text = (
            reject_label.replace("__", "\0").replace("_", "").replace("\0", "_")
        )
        ambiguous = accept_text == reject_text or not accept_text
        choices = (accept_text, accept_label)
        default = not ambiguous and default_label == accept_label
        if default:
            accept_text = "[%s]" % accept_text
        else:
            reject_text = "[%s]" % reject_text
        text = "{t}\n{m} ({y}/{n}): ".format(
            t=title, m=message, y=accept_text, n=reject_text
        )
        print(text, file=self._fileout, flush=True)
        try:
            reply = self._input()
        except EOFError:
            return False
        if reply == "":
            return default
        return not ambiguous and reply != reject_label and reply in choices

    def warn(self, title: str, warning: str = "") -> None:
        """
        Warn the user.

        :param title: the title of the warning
        :type title: str
        :param warning: the warning
        :type warning: str
        :returns: none
        """
        self._fileout.write("%s\n%s\n" % (title, warning))

    def notify_error(self, title: str, error: str = "") -> None:
        """
        Notify the user of an error.

        :param title: the title of the error
        :type title: str
        :param error: the error message
        :type error: str
        :returns: none
        """
        if self.error_function:
            self.error_function(title, error)
        else:
            self._fileout.write("%s\n%s\n" % (title, error))

    def notify_db_error(self, error: str) -> None:
        """
        Notify the user of a DB error.

        :param error: the error message
        :type error: str
        :returns: none

        These exact strings are also in gui/dialog.py -- keep them in sync
        """
        self.notify_error(
            _("Low level database corruption detected"),
            _(
                "Gramps has detected a problem in the underlying "
                "database. This can sometimes be repaired from "
                "the Family Tree Manager. Select the database and "
                "click on the Repair button"
            )
            + "\n\n"
            + error,
        )

    def notify_db_repair(self, error: str) -> None:
        """
        Notify the user their DB might need repair.

        :param error: the error message
        :type error: str
        :returns: none

        These exact strings are also in gui/dialog.py -- keep them in sync
        """
        self.notify_error(
            _("Error detected in database"),
            _(
                "Gramps has detected an error in the database. This can "
                'usually be resolved by running the "Check and Repair Database" '
                "tool.\n\nIf this problem continues to exist after running this "
                "tool, please file a bug report at "
                "%(gramps_bugtracker_url)s\n\n"
            )
            % {"gramps_bugtracker_url": URL_BUGHOME}
            + error
            + "\n\n",
        )

    def info(
        self,
        msg1: str,
        infotext: str,
        parent: object | None = None,
        monospaced: bool = False,
    ) -> None:
        """
        Displays information to the CLI
        """
        self._fileout.write("{} {}\n".format(msg1, infotext))
