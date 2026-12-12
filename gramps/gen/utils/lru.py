#
# Gramps - a GTK+/GNOME based genealogy program
#
# This file is derived from the GPL program "PyPE"
#
# Copyright (C) 2003-2006  Josiah Carlson
# Copyright (C) 2009       Gary Burton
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
Least recently used algorithm
"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Hashable, Iterator
from typing import Generic, TypeVar

Key = TypeVar("Key", bound=Hashable)
Value = TypeVar("Value")


# -------------------------------------------------------------------------
# Node
# -------------------------------------------------------------------------
class Node(Generic[Key, Value]):
    """One cache entry, linked from least to most recently used."""

    __slots__ = ("prev", "value", "next")

    def __init__(self, prev: Node[Key, Value] | None, value: tuple[Key, Value]) -> None:
        """Create a detached entry or extend an existing chain."""
        self.prev = prev
        self.value = value
        self.next: Node[Key, Value] | None = None


# -------------------------------------------------------------------------
# LRU
# -------------------------------------------------------------------------
class LRU(Generic[Key, Value]):
    """Bounded cache with constant-time reads, promotion and eviction."""

    def __init__(self, count: int) -> None:
        """Use zero or one to disable caching, as in the original preferences."""
        self.count = count
        self.data: dict[Key, Node[Key, Value]] = {}
        self.first: Node[Key, Value] | None = None
        self.last: Node[Key, Value] | None = None

    def __contains__(self, obj: object) -> bool:
        """Check presence without changing recency."""
        return obj in self.data

    def _detach(self, node: Node[Key, Value]) -> None:
        """Remove both links, including the sole entry or either endpoint."""
        if node.prev is None:
            self.first = node.next
        else:
            node.prev.next = node.next
        if node.next is None:
            self.last = node.prev
        else:
            node.next.prev = node.prev
        node.prev = node.next = None

    def _append(self, node: Node[Key, Value]) -> None:
        """Record a new most-recent entry."""
        node.prev = self.last
        if self.last is None:
            self.first = node
        else:
            self.last.next = node
        self.last = node

    def __getitem__(self, obj: Key) -> Value:
        """Promote a successful read without allocating a replacement node."""
        node = self.data[obj]
        if node is not self.last:
            self._detach(node)
            self._append(node)
        return node.value[1]

    def __setitem__(self, obj: Key, val: Value) -> None:
        """Replace or insert an entry and enforce the configured bound."""
        if self.count <= 1:
            self.clear()
            return
        node = self.data.get(obj)
        if node is None:
            node = Node(None, (obj, val))
            self.data[obj] = node
        else:
            self._detach(node)
            node.value = (obj, val)
        self._append(node)
        while len(self.data) > self.count and self.first is not None:
            del self[self.first.value[0]]

    def __delitem__(self, obj: Key) -> None:
        """Forget a single entry."""
        self._detach(self.data.pop(obj))

    def __iter__(self) -> Iterator[Value]:
        """Iterate values from least to most recently used."""
        return self.itervalues()

    def iteritems(self) -> Iterator[tuple[Key, Value]]:
        """Allow reads and eviction during iteration without revisiting entries."""
        return iter(self.items())

    def iterkeys(self) -> Iterator[Key]:
        """Iterate a snapshot of cache keys."""
        return iter(self.keys())

    def itervalues(self) -> Iterator[Value]:
        """Iterate a snapshot of cached values."""
        return iter(self.values())

    def keys(self) -> list[Key]:
        """List cache keys in recency order."""
        return [key for key, _value in self.items()]

    def values(self) -> list[Value]:
        """List cached values in recency order."""
        return [value for _key, value in self.items()]

    def items(self) -> list[tuple[Key, Value]]:
        """Snapshot the linked entries without affecting recency."""
        entries = []
        node = self.first
        while node is not None:
            entries.append(node.value)
            node = node.next
        return entries

    def clear(self) -> None:
        """Release cached objects immediately, breaking all node cycles."""
        for node in self.data.values():
            node.prev = node.next = None
        self.first = self.last = None
        self.data.clear()
