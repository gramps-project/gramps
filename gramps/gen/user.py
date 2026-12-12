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

import sys
from abc import ABCMeta, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

UserCallback = Callable[..., object]


class UserBase(metaclass=ABCMeta):
    """
    This class provides a means to interact with the user in an abstract way.
    This class should be overridden by each respective user interface to
    provide the appropriate interaction (eg. dialogs for GTK, prompts for CLI).
    """

    def __init__(
        self,
        callback: UserCallback | None = None,
        error: UserCallback | None = None,
        uistate: Any = None,
        dbstate: Any = None,
    ) -> None:
        """Initialise the interaction adapter without opening an interface."""
        self.callback_function = callback
        self.error_function = error
        self._fileout = sys.stderr  # redirected to mocks by unit tests
        self.uistate = uistate
        self.dbstate = dbstate
        self._print_func: Callable[[str], object] = lambda msg: None

    @abstractmethod
    def begin_progress(self, title: str, message: str, steps: int) -> None:
        """
        Start showing a progress indicator to the user.

        Don't use this method directly, use progress instead.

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

    @abstractmethod
    def step_progress(self) -> None:
        """
        Advance the progress meter.

        Don't use this method directly, use progress instead.
        """

    def callback(self, percentage: float, text: str | None = None) -> None:
        """
        Display the percentage.
        """
        if self.callback_function:
            if text:
                self.callback_function(percentage, text)
            else:
                self.callback_function(percentage)
        else:
            self._default_callback(percentage, text)

    def _default_callback(self, percentage: float, text: str | None) -> None:
        """Report progress on the configured stream."""
        if text is None:
            self._fileout.write("\r%02d%%" % percentage)
        else:
            self._fileout.write("\r%02d%% %s" % (percentage, text))

    @abstractmethod
    def end_progress(self) -> None:
        """
        Stop showing the progress indicator to the user.

        Don't use this method directly, use progress instead.
        """

    # Context-manager wrapper of the begin/step/end_progress above
    @contextmanager
    def progress(self, *args: Any, **kwargs: Any) -> Iterator[Callable[[], None]]:
        """
        Preferred form of progress reporting.

        Parameters: same as for begin_progress.

        Usage example (see gramps/cli/test/user_test.py)::

            with self.user.progress("Foo", "Bar", 0) as step:
                for i in range(10):
                    step()

        Ensures end_progress will be called even if an exception was thrown.
        """
        self.begin_progress(*args, **kwargs)
        try:
            yield self.step_progress
        finally:
            self.end_progress()

    @abstractmethod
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
        :param message: the message, e.g.: "Proceeding with the tool will
            erase the undo history. If you think you may want to revert
            running this tool, please stop here and make a backup of the DB."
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

    @abstractmethod
    def warn(self, title: str, warning: str = "") -> None:
        """
        Warn the user.

        :param title: the title of the warning
        :type title: str
        :param warning: the warning
        :type warning: str
        :returns: none
        """

    @abstractmethod
    def notify_error(self, title: str, error: str = "") -> None:
        """
        Notify the user of an error.

        :param title: the title of the error
        :type title: str
        :param error: the error message
        :type error: str
        :returns: none
        """

    @abstractmethod
    def notify_db_error(self, error: str) -> None:
        """
        Notify the user of a DB error.

        :param error: the error message
        :type error: str
        :returns: none
        """

    @abstractmethod
    def notify_db_repair(self, error: str) -> None:
        """
        Notify the user their DB might need repair.

        :param error: the error message
        :type error: str
        :returns: none
        """

    @abstractmethod
    def info(
        self,
        msg1: str,
        infotext: str,
        parent: object | None = None,
        monospaced: bool = False,
    ) -> None:
        """
        Displays information to the user
        """

    def notify(self, msg: str) -> None:
        """Display an informational message via the current print function."""
        self._print_func(msg)

    @contextmanager
    def notifying(self, func: Callable[[str], object]) -> Iterator[None]:
        """Temporarily override the print function for this User instance."""
        old = self._print_func
        self._print_func = func
        try:
            yield
        finally:
            self._print_func = old


class User(UserBase):
    """
    An implementation of the :class:`.gen.user.UserBase` class which supresses
    output and accepts prompts.  This is useful for unit tests.
    """

    def __init__(
        self,
        callback: UserCallback | None = None,
        error: UserCallback | None = None,
        uistate: Any = None,
        dbstate: Any = None,
    ) -> None:
        """Initialise the interaction adapter without opening an interface."""
        UserBase.__init__(self, callback=self.__cb)

    def __cb(self, percent: float, text: str | None = None) -> None:
        """Discard progress for the non-interactive implementation."""
        return

    def begin_progress(self, title: str, message: str, steps: int) -> None:
        """Suppress output in the non-interactive implementation."""

    def step_progress(self) -> None:
        """Suppress output in the non-interactive implementation."""

    def end_progress(self) -> None:
        """Suppress output in the non-interactive implementation."""

    def prompt(
        self,
        title: str,
        message: str,
        accept_label: str,
        reject_label: str,
        parent: object | None = None,
        default_label: str | None = None,
    ) -> bool:
        """Accept prompts in the non-interactive implementation."""
        return True

    def warn(self, title: str, warning: str = "") -> None:
        """Suppress output in the non-interactive implementation."""

    def notify_error(self, title: str, error: str = "") -> None:
        """Suppress output in the non-interactive implementation."""

    def notify_db_error(self, error: str) -> None:
        """Suppress output in the non-interactive implementation."""

    def notify_db_repair(self, error: str) -> None:
        """Suppress output in the non-interactive implementation."""

    def info(
        self,
        msg1: str,
        infotext: str,
        parent: object | None = None,
        monospaced: bool = False,
    ) -> None:
        """Suppress output in the non-interactive implementation."""
