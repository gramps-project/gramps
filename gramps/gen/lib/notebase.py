#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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
NoteBase class for Gramps.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from .refbase import merge_handles, replace_handle

if TYPE_CHECKING:
    from ..types import NoteHandle


# -------------------------------------------------------------------------
#
# NoteBase
#
# -------------------------------------------------------------------------
class NoteBase:
    """
    Base class for storing notes.

    Starting in 3.0 branch, the objects may have multiple notes.
    Internally, this class maintains a list of Note handles,
    as a note_list attribute of the NoteBase object.
    """

    def __init__(self, source: NoteBase | None = None) -> None:
        """
        Create a new NoteBase, copying from source if not None.

        :param source: Object used to initialize the new object
        :type source: NoteBase
        """
        self.note_list: list[NoteHandle] = list(source.note_list) if source else []

    def serialize(self) -> list[NoteHandle] | tuple[object, ...]:
        """Return direct links here; composite records serialise to a tuple."""
        return self.note_list

    def unserialize(self, data: Iterable[NoteHandle]) -> None:
        """
        Convert a serialized tuple of data to an object.
        """
        self.note_list = list(data)

    def add_note(self, handle: NoteHandle) -> bool:
        """
        Add the :class:`~.note.Note` handle to the list of note handles.

        :param handle: :class:`~.note.Note` handle to add the list of notes
        :type handle: str

        :returns: True if handle was added, False if it already was in the list
        :rtype: bool
        """
        if handle in self.note_list:
            return False
        self.note_list.append(handle)
        return True

    def remove_note(self, handle: NoteHandle) -> None:
        """
        Remove the specified handle from the list of note handles, and all
        secondary child objects.

        :param handle: :class:`~.note.Note` handle to remove from the list of
                       notes
        :type handle: str
        """
        self.remove_note_references((handle,))

    def get_note_child_list(self) -> list[NoteBase]:
        """
        Return the list of child secondary objects that may refer notes.

        All methods which inherit from NoteBase and have other child objects
        with notes, should return here a list of child objects which are
        NoteBase

        :returns: Returns the list of child secondary child objects that may
                refer notes.
        :rtype: list
        """
        return []

    def get_note_list(self) -> list[NoteHandle]:
        """
        Return the list of :class:`~.note.Note` handles associated with the
        object.

        :returns: The list of :class:`~.note.Note` handles
        :rtype: list
        """
        return self.note_list

    def has_note_reference(self, note_handle: NoteHandle) -> bool:
        """
        Return True if the object or any of its child objects has reference
        to this note handle.

        :param note_handle: The note handle to be checked.
        :type note_handle: str
        :returns: Returns whether the object or any of its child objects has
                  reference to this note handle.
        :rtype: bool
        """
        return note_handle in self.note_list or any(
            item.has_note_reference(note_handle) for item in self.get_note_child_list()
        )

    def remove_note_references(self, handle_list: Iterable[NoteHandle]) -> None:
        """Remove all occurrences using the same snapshot for every child."""
        removed = frozenset(handle_list)
        if not removed:
            return
        self.note_list[:] = [
            handle for handle in self.note_list if handle not in removed
        ]
        for item in self.get_note_child_list():
            item.remove_note_references(removed)

    def set_note_list(self, note_list: list[NoteHandle]) -> None:
        """
        Assign the passed list to be object's list of :class:`~.note.Note`
        handles.

        :param note_list: List of :class:`~.note.Note` handles to be set on the
                          object
        :type note_list: list
        """
        self.note_list = note_list

    def _merge_note_list(self, acquisition: NoteBase) -> None:
        """
        Merge the list of notes from acquisition with our own.

        :param acquisition: The note list of this object will be merged with
                            the current note list.
        :rtype acquisition: NoteBase
        """
        merge_handles(self.note_list, acquisition.note_list)

    def get_referenced_note_handles(self) -> list[tuple[str, NoteHandle]]:
        """
        Return the list of (classname, handle) tuples for all referenced notes.

        This method should be used to get the :class:`~.note.Note` portion of
        the list by objects that store note lists.

        :returns: List of (classname, handle) tuples for referenced objects.
        :rtype: list
        """
        return [("Note", handle) for handle in self.note_list]

    def replace_note_references(
        self, old_handle: NoteHandle, new_handle: NoteHandle
    ) -> None:
        """
        Replace references to note handles in the list of this object and
        all child objects and merge equivalent entries.

        :param old_handle: The note handle to be replaced.
        :type old_handle: str
        :param new_handle: The note handle to replace the old one with.
        :type new_handle: str
        """
        if old_handle == new_handle:
            return
        replace_handle(self.note_list, old_handle, new_handle)
        for item in self.get_note_child_list():
            item.replace_note_references(old_handle, new_handle)
