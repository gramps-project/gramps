#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2010       Michiel D. Nauta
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
MediaBase class for Gramps.
"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .mediaref import MediaRef
from .refbase import merge_equivalent

if TYPE_CHECKING:
    from ..types import MediaHandle


# -------------------------------------------------------------------------
#
# MediaBase
#
# -------------------------------------------------------------------------
class MediaBase:
    """
    Base class for storing media references.
    """

    def __init__(self, source: MediaBase | None = None) -> None:
        """
        Create a new MediaBase, copying from source if not None.

        :param source: Object used to initialize the new object
        :type source: MediaBase
        """
        self.media_list: list[MediaRef] = (
            list(map(MediaRef, source.media_list)) if source else []
        )

    def serialize(self):
        """
        Convert the object to a serialized tuple of data.
        """
        return [mref.serialize() for mref in self.media_list]

    def unserialize(self, data):
        """
        Convert a serialized tuple of data to an object.
        """
        self.media_list = [MediaRef().unserialize(item) for item in data]
        return self

    def add_media_reference(self, media_ref: MediaRef) -> None:
        """
        Add a :class:`~.mediaref.MediaRef` instance to the object's media list.

        :param media_ref: :class:`~.mediaref.MediaRef` instance to be added to
                          the object's media list.
        :type media_ref: :class:`~.mediaref.MediaRef`
        """
        self.media_list.append(media_ref)

    def get_media_list(self) -> list[MediaRef]:
        """
        Return the list of :class:`~.mediaref.MediaRef` instances associated
        with the object.

        :returns: list of :class:`~.mediaref.MediaRef` instances associated
                  with the object
        :rtype: list
        """
        return self.media_list

    def set_media_list(self, media_ref_list: list[MediaRef]) -> None:
        """
        Set the list of :class:`~.mediaref.MediaRef` instances associated with
        the object. It replaces the previous list.

        :param media_ref_list: list of :class:`~.mediaref.MediaRef` instances
                               to be assigned to the object.
        :type media_ref_list: list
        """
        self.media_list = media_ref_list

    def _merge_media_list(self, acquisition: MediaBase) -> None:
        """
        Merge the list of media references from acquisition with our own.

        :param acquisition: the media list of this object will be merged with
                            the current media reference list.
        :rtype acquisition: MediaBase
        """
        existing: dict[MediaHandle | None, list[MediaRef]] = {}
        for media in self.media_list:
            existing.setdefault(media.ref, []).append(media)
        for addendum in acquisition.get_media_list():
            candidates = existing.setdefault(addendum.ref, [])
            if not merge_equivalent(candidates, addendum):
                added = MediaRef(addendum)
                self.media_list.append(added)
                candidates.append(added)

    def has_media_reference(self, obj_handle: MediaHandle) -> bool:
        """
        Return True if the object or any of it's child objects has reference
        to this media object handle.

        :param obj_handle: The media handle to be checked.
        :type obj_handle: str
        :returns: Returns whether the object or any of it's child objects has
                  reference to this media handle.
        :rtype: bool
        """
        return any(media.ref == obj_handle for media in self.media_list)

    def remove_media_references(self, obj_handle_list: Iterable[MediaHandle]) -> None:
        """
        Remove references to all media handles in the list.

        :param obj_handle_list: The list of media handles to be removed.
        :type obj_handle_list: list
        """
        removed = frozenset(obj_handle_list)
        self.media_list[:] = [
            media for media in self.media_list if media.ref not in removed
        ]

    def replace_media_references(
        self, old_handle: MediaHandle, new_handle: MediaHandle
    ) -> None:
        """
        Replace all references to old media handle with the new handle and
        merge equivalent entries.

        :param old_handle: The media handle to be replaced.
        :type old_handle: str
        :param new_handle: The media handle to replace the old one with.
        :type new_handle: str
        """
        if old_handle == new_handle:
            return
        targets = [media for media in self.media_list if media.ref == new_handle]
        retained = []
        for media in self.media_list:
            if media.ref == old_handle:
                media.ref = new_handle
                if merge_equivalent(targets, media):
                    continue
                targets.append(media)
            retained.append(media)
        self.media_list[:] = retained
