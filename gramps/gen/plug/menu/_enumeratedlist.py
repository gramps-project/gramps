#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2008  Brian G. Matherly
# Copyright (C) 2008       Gary Burton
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
Option class representing an enumerated list of possible values.
"""

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from collections.abc import Iterable
import logging

from ._option import Option, OptionValue
from ...const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# EnumeratedListOption class
#
# -------------------------------------------------------------------------
class EnumeratedListOption(Option[OptionValue]):
    """
    This class describes an option that provides a finite number of values.
    Each possible value is assigned a value and a description.
    """

    __signals__ = {"options-changed": None}

    def __init__(self, label: str, value: OptionValue) -> None:
        """
        :param label: A friendly label to be applied to this option.
            Example: "Paper Size"
        :type label: string
        :param value: An initial value for this option.
            Example: 5
        :type value: int
        :return: nothing
        """
        self.ini_value = value
        Option.__init__(self, label, value)
        self.__items: list[tuple[OptionValue, str]] = []
        self.__xml_items: list[tuple[OptionValue, str]] = []

    def add_item(
        self, value: OptionValue, description: str, xml_item: bool = False
    ) -> None:
        """
        Add an item to the list of possible values.

        :param value: The value that corresponds to this item.
            Example: 5
        :type value: int
        :param description: A description of this value.
            Example: "8.5 x 11"
        :type description: string
        :param xml_item: allow deferred translation of item description
        :type _xml_item: Boolean
        :return: nothing
        """
        label = _(description) if xml_item else description
        if xml_item:
            self.__xml_items.append((value, description))
        self.__items.append((value, label))
        self.emit("options-changed")

    def set_items(
        self, items: Iterable[tuple[OptionValue, str]], xml_items: bool = False
    ) -> None:
        """
        Replace both sets of descriptions before notifying the controls.

        :param items: A list of tuples containing value, description pairs.
            Example: [ (5,"8.5 x 11"), (6,"11 x 17")]
        :type items: array
        :param xml_items: allow deferred translation of item descriptions
        :type _xml_items: Boolean
        :return: nothing
        """
        choices = list(items)
        labels = (
            [(value, _(description)) for value, description in choices]
            if xml_items
            else choices
        )
        self.__items = labels
        self.__xml_items = choices if xml_items else []
        self.emit("options-changed")

    def get_items(self, xml_items: bool = False) -> list[tuple[OptionValue, str]]:
        """
        Get all the possible values for this option.

        :param xml_items: allow deferred translation of item descriptions
        :type _xml_items: Boolean
        :return: an array of tuples containing (value,description) pairs.
        """
        if not xml_items:  # localized item descriptions are wanted
            return self.__items
        return self.__xml_items  # English item descriptions are wanted

    def clear(self) -> None:
        """
        Clear all possible values from this option.

        :return: nothing.
        """
        self.set_items([])

    def set_value(self, value: OptionValue) -> None:
        """
        Set the value of this option.

        :param value: A value for this option.
            Example: True
        :type value: The type will depend on the type of option.
        :return: nothing
        """
        if value in (choice for choice, _label in self.__items):
            Option.set_value(self, value)
        elif value != self.ini_value:
            LOG.warning(_("The selected value is unavailable for this report option."))
