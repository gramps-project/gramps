#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010  Nick Hall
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
TagBase class for Gramps.
"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from typing import TYPE_CHECKING

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from .refbase import merge_handles, replace_handle

if TYPE_CHECKING:
    from ..types import TagHandle


# -------------------------------------------------------------------------
#
# TagBase
#
# -------------------------------------------------------------------------
class TagBase:
    """
    Base class for tag-aware objects.
    """

    def __init__(self, source: TagBase | None = None) -> None:
        """
        Initialize a TagBase.

        If the source is not None, then object is initialized from values of
        the source object.

        :param source: Object used to initialize the new object
        :type source: TagBase
        """
        self.tag_list: list[TagHandle] = list(source.tag_list) if source else []

    def serialize(self) -> list[TagHandle] | tuple[object, ...]:
        """Return direct links here; composite records serialise to a tuple."""
        return self.tag_list

    def unserialize(self, data: list[TagHandle]) -> TagBase:
        """
        Convert a serialized tuple of data to an object.
        """
        self.tag_list = data
        return self

    def add_tag(self, tag: TagHandle) -> None:
        """
        Add the tag to the object's list of tags.

        :param tag: unicode tag to add.
        :type tag: unicode
        """
        if tag not in self.tag_list:
            self.tag_list.append(tag)

    def remove_tag(self, tag: TagHandle) -> bool:
        """
        Remove the specified tag from the tag list.

        If the tag does not exist in the list, the operation has no effect.

        :param tag: tag to remove from the list.
        :type tag: unicode

        :returns: True if the tag was removed, False if it was not in the list.
        :rtype: bool
        """
        if tag in self.tag_list:
            self.tag_list.remove(tag)
            return True
        return False

    def get_tag_list(self) -> list[TagHandle]:
        """
        Return the list of tags associated with the object.

        :returns: Returns the list of tags.
        :rtype: list
        """
        return self.tag_list

    def set_tag_list(self, tag_list: list[TagHandle]) -> None:
        """
        Assign the passed list to the objects's list of tags.

        :param tag_list: List of tags to ba associated with the object.
        :type tag_list: list
        """
        self.tag_list = tag_list

    def get_referenced_tag_handles(self) -> list[tuple[str, TagHandle]]:
        """
        Return the list of (classname, handle) tuples for all referenced tags.

        This method should be used to get the :class:`~.tag.Tag` portion
        of the list by objects that store tag lists.

        :returns: List of (classname, handle) tuples for referenced objects.
        :rtype: list
        """
        return [("Tag", handle) for handle in self.tag_list]

    def _merge_tag_list(self, acquisition: TagBase) -> None:
        """
        Merge the list of tag from acquisition with our own.

        :param acquisition: The tag list of this object will be merged with
                            the current tag list.
        :type acquisition: TagBase
        """
        merge_handles(self.tag_list, acquisition.get_tag_list())

    def replace_tag_references(
        self, old_handle: TagHandle, new_handle: TagHandle
    ) -> None:
        """Replace a tag link without changing unrelated tags or their order."""
        replace_handle(self.tag_list, old_handle, new_handle)
