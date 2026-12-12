#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (c) 2016 Gramps Development Team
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
Proxy class for the Gramps databases. Caches lookups from handles.
"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar, cast

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from ..db.base import DbReadBase
from ..lib.citation import Citation
from ..lib.event import Event
from ..lib.family import Family
from ..lib.media import Media
from ..lib.note import Note
from ..lib.person import Person
from ..lib.place import Place
from ..lib.repo import Repository
from ..lib.src import Source
from ..lib.tag import Tag
from ..types import (
    AnyHandle,
    CitationHandle,
    EventHandle,
    FamilyHandle,
    MediaHandle,
    NoteHandle,
    PersonHandle,
    PlaceHandle,
    RepositoryHandle,
    SourceHandle,
    TagHandle,
)
from ..utils.lru import LRU

_Record = TypeVar("_Record")
_Handle = TypeVar("_Handle", bound=AnyHandle)
_CATEGORIES = (
    Person,
    Event,
    Family,
    Repository,
    Place,
    Citation,
    Source,
    Note,
    Media,
    Tag,
)


class CacheProxyDb:
    """Cache read-only lookups by record type and handle for one database."""

    def __init__(self, database: DbReadBase) -> None:
        """Keep the original shared capacity across all cached record types."""
        self.db = database
        self.cache_handle: LRU[tuple[type, AnyHandle], object] = LRU(131071)

    def __del__(self) -> None:
        """Release linked entries when a report closes."""
        cache = self.__dict__.get("cache_handle")
        if cache is not None:
            cache.clear()

    def __getattr__(self, attr: str) -> Any:
        """Delegate operations outside the read cache to the original database."""
        return getattr(object.__getattribute__(self, "db"), attr)

    def clear_cache(self, handle: AnyHandle | None = None) -> None:
        """Invalidate a handle across record types, or the entire cache."""
        if handle is None:
            self.cache_handle.clear()
            return
        for category in _CATEGORIES:
            key = (category, handle)
            if key in self.cache_handle:
                del self.cache_handle[key]

    def _read(
        self,
        category: type[_Record],
        handle: _Handle,
        fetch: Callable[[_Handle], _Record | None],
    ) -> _Record | None:
        """Use the class as a namespace, including for missing results."""
        key = (category, handle)
        if key in self.cache_handle:
            return cast(_Record | None, self.cache_handle[key])
        value = fetch(handle)
        self.cache_handle[key] = value
        return value

    def get_person_from_handle(self, handle: PersonHandle) -> Person | None:
        """Return the cached person or read it from this database."""
        return self._read(Person, handle, self.db.get_person_from_handle)

    def get_event_from_handle(self, handle: EventHandle) -> Event | None:
        """Return the cached event or read it from this database."""
        return self._read(Event, handle, self.db.get_event_from_handle)

    def get_family_from_handle(self, handle: FamilyHandle) -> Family | None:
        """Return the cached family or read it from this database."""
        return self._read(Family, handle, self.db.get_family_from_handle)

    def get_repository_from_handle(self, handle: RepositoryHandle) -> Repository | None:
        """Return the cached repository or read it from this database."""
        return self._read(Repository, handle, self.db.get_repository_from_handle)

    def get_place_from_handle(self, handle: PlaceHandle) -> Place | None:
        """Return the cached place or read it from this database."""
        return self._read(Place, handle, self.db.get_place_from_handle)

    def get_citation_from_handle(self, handle: CitationHandle) -> Citation | None:
        """Return the cached citation or read it from this database."""
        return self._read(Citation, handle, self.db.get_citation_from_handle)

    def get_source_from_handle(self, handle: SourceHandle) -> Source | None:
        """Return the cached source or read it from this database."""
        return self._read(Source, handle, self.db.get_source_from_handle)

    def get_note_from_handle(self, handle: NoteHandle) -> Note | None:
        """Return the cached note or read it from this database."""
        return self._read(Note, handle, self.db.get_note_from_handle)

    def get_media_from_handle(self, handle: MediaHandle) -> Media | None:
        """Return the cached media or read it from this database."""
        return self._read(Media, handle, self.db.get_media_from_handle)

    def get_tag_from_handle(self, handle: TagHandle) -> Tag | None:
        """Return the cached tag or read it from this database."""
        return self._read(Tag, handle, self.db.get_tag_from_handle)
