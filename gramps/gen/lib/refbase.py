#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2006  Donald N. Allingham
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
Base Reference class for Gramps.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from abc import ABCMeta, abstractmethod
from typing import TYPE_CHECKING, Generic, TypeVar

from ..const import GRAMPS_LOCALE as glocale
from ..errors import HandleError

if TYPE_CHECKING:
    from ..types import AnyHandle

_ = glocale.translation.gettext
ReferenceHandle = TypeVar("ReferenceHandle", bound="AnyHandle")


# -------------------------------------------------------------------------
#
# RefBase
#
# -------------------------------------------------------------------------
class RefBase(Generic[ReferenceHandle], metaclass=ABCMeta):
    """
    Base reference class to manage references to other objects.

    Any *Ref* classes should derive from this class.
    """

    def __init__(self, source: "RefBase[ReferenceHandle] | None" = None) -> None:
        """Copy a link or initialise an unassigned reference."""
        self.ref: ReferenceHandle | None
        if source:
            self.ref = source.ref
        else:
            self.ref = None

    def serialize(self):
        """
        Convert the object to a serialized tuple of data.
        """
        return self.ref

    def unserialize(self, data):
        """
        Convert a serialized tuple of data to an object.
        """
        self.ref = data
        return self

    @abstractmethod
    def get_referenced_handles(self):
        """
        Returns the list of (classname, handle) tuples for all directly
        referenced primary objects.

        :returns: Returns the list of (classname, handle) tuples for referenced
                  objects.
        :rtype: list
        """

    def set_reference_handle(self, handle: ReferenceHandle | None) -> None:
        """
        Set the reference handle.

        :param handle: The reference handle.
        :type handle: str
        """
        self.ref = handle

    def get_reference_handle(self) -> ReferenceHandle | None:
        """
        Return the reference handle.

        :returns: The reference handle.
        :rtype: str
        """
        return self.ref

    def require_reference_handle(self) -> ReferenceHandle:
        """Return an assigned handle for operations that require a live link."""
        if not self.ref:
            raise HandleError(_("No record is assigned to this reference."))
        return self.ref
