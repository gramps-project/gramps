#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2010       Michiel D. Nauta
# Copyright (C) 2011       Tim G L Lyons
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
CitationBase class for Gramps.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from .refbase import merge_handles, replace_handle

if TYPE_CHECKING:
    from ..types import CitationHandle


def _citation_lists(
    owner: CitationBase | IndirectCitationBase,
) -> Iterator[list[CitationHandle]]:
    """Walk in encounter order, skipping cycles but preserving shared contexts."""
    active: set[int] = set()
    pending = [(owner, False)]
    while pending:
        item, leaving = pending.pop()
        if leaving:
            active.remove(id(item))
        elif id(item) not in active:
            yield item.get_citation_list()
            children = item.get_citation_child_list()
            if children:
                active.add(id(item))
                pending.append((item, True))
                pending.extend((child, False) for child in reversed(children))


def _remove_citations(
    owner: CitationBase | IndirectCitationBase, handles: Iterable[CitationHandle]
) -> None:
    """Snapshot removals before editing any aliased list; keep legacy source data."""
    removed = {handle for handle in handles if isinstance(handle, (str, bytes))}
    if removed:
        for links in _citation_lists(owner):
            if links:
                links[:] = [
                    handle
                    for handle in links
                    if not isinstance(handle, (str, bytes)) or handle not in removed
                ]


# -------------------------------------------------------------------------
#
# CitationBase
#
# -------------------------------------------------------------------------
class CitationBase:
    """
    Base class for storing citations.

    Starting in 3.4, the objects may have multiple citations.
    Internally, this class maintains a list of Citation handles,
    as a citation_list attribute of the CitationBase object.
    This class is analogous to the notebase class.
    Both these have no attributes of their own; in this respect, they differ
    from classes like MediaRef, which does have attributes (in that case,
    privacy, sources, notes and attributes).

    This class, together with the Citation class, replaces the old SourceRef
    class. I.e. SourceRef = CitationBase + Citation
    """

    def __init__(self, source: CitationBase | None = None) -> None:
        """
        Create a new CitationBase, copying from source if not None.

        :param source: Object used to initialize the new object
        :type source: CitationBase
        """
        self.citation_list: list[CitationHandle] = (
            list(source.citation_list) if source else []
        )

    def serialize(self) -> list[CitationHandle] | tuple[object, ...]:
        """Return direct links here; composite records serialise to a tuple."""
        return self.citation_list

    def unserialize(self, data: Iterable[CitationHandle]) -> None:
        """
        Convert a serialized tuple of data to an object.
        """
        self.citation_list = list(data)

    def add_citation(self, handle: CitationHandle) -> bool:
        """
        Add the :class:`~.citation.Citation` handle to the list of citation
        handles.

        :param handle: :class:`~.citation.Citation` handle to add the list of
                       citations
        :type handle: str

        :returns: True if handle was added, False if it already was in the list
        :rtype: bool
        """
        if handle in self.citation_list:
            return False
        self.citation_list.append(handle)
        return True

    def remove_citation_references(
        self, citation_handle_list: Iterable[CitationHandle]
    ) -> None:
        """Remove every requested link, even when passed our own live list."""
        _remove_citations(self, citation_handle_list)

    def get_citation_child_list(self) -> list[CitationBase]:
        """
        Return the list of child secondary objects that may refer citations.

        All methods which inherit from CitationBase and have other child objects
        with citations, should return here a list of child objects which are
        CitationBase

        :returns: Returns the list of child secondary child objects that may
                  refer citations.
        :rtype: list
        """
        return []

    def get_citation_list(self) -> list[CitationHandle]:
        """
        Return the list of :class:`~.citation.Citation` handles associated with
        the object.

        :returns: The list of :class:`~.citation.Citation` handles
        :rtype: list
        """
        return self.citation_list

    def has_citations(self) -> bool:
        """
        Return True if citations exist for this object.

        :returns: Returns whether citations exist for this object.
        :rtype: bool
        """
        return bool(self.get_citation_list())

    def get_all_citation_lists(self) -> list[CitationHandle]:
        """
        Return the list of :class:`~.citation.Citation` handles associated with
        the object or with child objects.

        :returns: The list of :class:`~.citation.Citation` handles
        :rtype: list
        """
        return [link for links in _citation_lists(self) for link in links]

    def has_citation_reference(self, citation_handle: CitationHandle) -> bool:
        """
        Return True if the object or any of its child objects has reference
        to this citation handle.

        :param citation_handle: The citation handle to be checked.
        :type citation_handle: str
        :returns: Returns whether the object or any of its child objects has
                  reference to this citation handle.
        :rtype: bool
        """
        return any(citation_handle in links for links in _citation_lists(self))

    def set_citation_list(self, citation_list: list[CitationHandle]) -> None:
        """
        Assign the passed list to be object's list of
        :class:`~.citation.Citation` handles.

        :param citation_list: List of :class:`~.citation.Citation` handles to
                              be set on the object
        :type citation_list: list
        """
        self.citation_list = citation_list

    def _merge_citation_list(self, acquisition: CitationBase) -> None:
        """
        Merge the list of citations from acquisition with our own.

        :param acquisition: The citation list of this object will be merged
                            with the current citation list.
        :type acquisition: CitationBase
        """
        merge_handles(self.citation_list, acquisition.citation_list)

    def get_referenced_citation_handles(self) -> list[tuple[str, CitationHandle]]:
        """
        Return the list of (classname, handle) tuples for all referenced
        citations.

        This method should be used to get the :class:`~.citation.Citation`
        portion of the list by objects that store citation lists.

        :returns: List of (classname, handle) tuples for referenced objects.
        :rtype: list
        """
        return [("Citation", handle) for handle in self.citation_list]

    def replace_citation_references(
        self, old_handle: CitationHandle, new_handle: CitationHandle
    ) -> None:
        """
        Replace references to citation handles in the list of this object and
        all child objects and merge equivalent entries.

        :param old_handle: The citation handle to be replaced.
        :type old_handle: str
        :param new_handle: The citation handle to replace the old one with.
        :type new_handle: str
        """
        if old_handle == new_handle:
            return
        for links in _citation_lists(self):
            replace_handle(links, old_handle, new_handle)


class IndirectCitationBase:
    """
    Citation management logic for objects that don't have citations
    for the primary objects, but only for the child (secondary) ones.

    The derived class must implement the
    :meth:`~CitationBase.get_citation_child_list` method to return the list of
    child secondary objects that may refer citations.

    .. note:: for most objects, this functionality is inherited from
              :class:`CitationBase`, which checks both the object and the child
              objects.
    """

    def has_citation_reference(self, citation_handle: CitationHandle) -> bool:
        """
        Return True if any of the child objects has reference to this citation
        handle.

        :param citation_handle: The citation handle to be checked.
        :type citation_handle: str
        :returns: Returns whether any of it's child objects has reference to
                  this citation handle.
        :rtype: bool
        """
        return any(citation_handle in links for links in _citation_lists(self))

    def replace_citation_references(
        self, old_handle: CitationHandle, new_handle: CitationHandle
    ) -> None:
        """
        Replace references to citation handles in all child objects and merge
        equivalent entries.

        :param old_handle: The citation handle to be replaced.
        :type old_handle: str
        :param new_handle: The citation handle to replace the old one with.
        :type new_handle: str
        """
        if old_handle != new_handle:
            for links in _citation_lists(self):
                replace_handle(links, old_handle, new_handle)

    def remove_citation_references(
        self, citation_handle_list: Iterable[CitationHandle]
    ) -> None:
        """
        Remove references to all citation handles in the list in all child
        objects.

        :param citation_handle_list: The list of citation handles to be removed.
        :type citation_handle_list: list
        """
        _remove_citations(self, citation_handle_list)

    def get_citation_list(self) -> list[CitationHandle]:
        """
        Return the list of :class:`~gen.lib.citation.Citation` handles
        associated with the object. For an IndirectCitationBase this is always
        the empty list
        :returns: The list of :class:`~gen.lib.citation.Citation` handles
        :rtype: list
        """
        return []

    def get_citation_child_list(self) -> list[CitationBase]:
        """
        Return the list of child secondary objects that may refer citations.

        All methods which inherit from CitationBase and have other child objects
        with citations, should return here a list of child objects which are
        CitationBase

        :returns: Returns the list of child secondary child objects that may
                  refer citations.
        :rtype: list
        """
        return []
