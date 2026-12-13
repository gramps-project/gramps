#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2008       Brian G. Matherly
# Copyright (C) 2008            Gary Burton
# Copyright (C) 2008            Robert Cheramy <robert@cheramy.net>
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
Proxy class for the Gramps databases. Apply filter
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
from collections.abc import Iterable, Iterator
from copy import copy, deepcopy
from typing import TYPE_CHECKING, TypeVar

# -------------------------------------------------------------------------
#
# Gramps libraries
#
# -------------------------------------------------------------------------
from .proxybase import ProxyDbBase
from ..db.base import DbReadBase
from ..lib import (
    Person,
    Family,
    Source,
    Citation,
    Event,
    EventRef,
    Media,
    Place,
    Repository,
    Note,
)
from ..const import GRAMPS_LOCALE as glocale
from ..lib.addressbase import AddressBase
from ..lib.notebase import NoteBase
from ..utils.grampslocale import GrampsLocale
from ..types import (
    PrimaryObjectHandle,
    PersonHandle,
    EventHandle,
    FamilyHandle,
    PlaceHandle,
    SourceHandle,
    RepositoryHandle,
    CitationHandle,
    MediaHandle,
    NoteHandle,
    PersonGrampsID,
    EventGrampsID,
    FamilyGrampsID,
    PlaceGrampsID,
    SourceGrampsID,
    RepositoryGrampsID,
    CitationGrampsID,
    MediaGrampsID,
    NoteGrampsID,
)

if TYPE_CHECKING:
    from ..filters._genericfilter import GenericFilter
    from ..user import UserBase

RecordHandle = TypeVar("RecordHandle", bound=PrimaryObjectHandle)
Record = TypeVar("Record", bound=NoteBase)


class FilterProxyDb(ProxyDbBase):
    """
    A proxy to a Gramps database. This proxy will act like a Gramps database,
    but all data that does not match the provided filters will be hidden from
    the user.
    """

    def __init__(
        self,
        db: DbReadBase,
        person_filter: GenericFilter | None = None,
        event_filter: GenericFilter | None = None,
        note_filter: GenericFilter | None = None,
        user: UserBase | None = None,
    ) -> None:
        """
        Create a new FilterProxyDb instance.
        """
        ProxyDbBase.__init__(self, db)
        self.person_filter = person_filter
        self.plist = self._selected(db.iter_person_handles(), person_filter, user)
        self.elist = self._selected(db.iter_event_handles(), event_filter, user)
        self.nlist = self._selected(db.iter_note_handles(), note_filter, user)

        families: set[FamilyHandle] = set()
        for handle in self.plist:
            person = db.get_person_from_handle(handle)
            if person:
                families.update(person.get_family_handle_list())
                families.update(person.get_parent_family_handle_list())
        if families:
            families.intersection_update(db.iter_family_handles())
        self.flist = frozenset(families)

    def _selected(
        self,
        handles: Iterable[RecordHandle],
        selection: GenericFilter | None,
        user: UserBase | None,
    ) -> frozenset[RecordHandle]:
        """A filter can narrow the parent view but cannot introduce records."""
        if not selection:
            return frozenset(handles)
        candidates = tuple(handles)
        selected = selection.apply(self.db, list(candidates), user=user)
        return frozenset(candidates).intersection(selected)

    @staticmethod
    def _note_owners(record: NoteBase) -> Iterator[NoteBase]:
        """Walk the same embedded record graph as native note removal."""
        yield record
        for child in record.get_note_child_list():
            if child is not None:
                yield from FilterProxyDb._note_owners(child)

    def _project(self, record: Record | None) -> Record | None:
        """Project one parent record without editing its cached or shared objects."""
        if record is None:
            return None
        if isinstance(record, (Person, Family)):
            record = copy(record)
        if isinstance(record, Person):
            if record.handle not in self.plist:
                return None
            record.set_person_ref_list(
                [
                    link
                    for link in record.get_person_ref_list()
                    if link.ref in self.plist
                ]
            )
            record.set_family_handle_list(
                [
                    handle
                    for handle in record.get_family_handle_list()
                    if handle in self.flist
                ]
            )
            record.set_parent_family_handle_list(
                [
                    handle
                    for handle in record.get_parent_family_handle_list()
                    if handle in self.flist
                ]
            )
            birth = death = -1
            retained: list[EventRef] = []
            for index, link in enumerate(record.get_event_ref_list()):
                if link.ref not in self.elist:
                    continue
                if index == record.birth_ref_index:
                    birth = len(retained)
                if index == record.death_ref_index:
                    death = len(retained)
                retained.append(link)
            record.set_event_ref_list(retained)
            record.birth_ref_index = birth
            record.death_ref_index = death
        elif isinstance(record, Family):
            if record.handle not in self.flist:
                return None
            record.set_event_ref_list(
                [link for link in record.get_event_ref_list() if link.ref in self.elist]
            )
            if record.get_father_handle() not in self.plist:
                record.set_father_handle(None)
            if record.get_mother_handle() not in self.plist:
                record.set_mother_handle(None)
            record.set_child_ref_list(
                [link for link in record.get_child_ref_list() if link.ref in self.plist]
            )
        elif isinstance(record, Event) and record.handle not in self.elist:
            return None

        if any(
            handle not in self.nlist
            for owner in self._note_owners(record)
            for handle in owner.get_note_list()
        ):
            record = deepcopy(record)
            self.sanitize_notebase(record)
        return record

    def _projected_records(self, records: Iterable[Record]) -> Iterator[Record]:
        """Filter embedded references without making another query per record."""
        for record in records:
            projected = self._project(record)
            if projected is not None:
                yield projected

    def include_person(self, handle: PersonHandle) -> bool:
        """Check person membership in the selection."""
        return handle in self.plist

    def include_family(self, handle: FamilyHandle) -> bool:
        """Check family membership in the selection."""
        return handle in self.flist

    def include_event(self, handle: EventHandle) -> bool:
        """Check event membership in the selection."""
        return handle in self.elist

    def include_note(self, handle: NoteHandle) -> bool:
        """Check note membership in the selection."""
        return handle in self.nlist

    def get_person_from_handle(self, handle: PersonHandle) -> Person | None:
        """Resolve the selected person by handle."""
        if handle not in self.plist:
            return None
        record: Person | None = self.db.get_person_from_handle(handle)
        return self._project(record)

    def get_family_from_handle(self, handle: FamilyHandle) -> Family | None:
        """Resolve the selected family by handle."""
        if handle not in self.flist:
            return None
        record: Family | None = self.db.get_family_from_handle(handle)
        return self._project(record)

    def get_event_from_handle(self, handle: EventHandle) -> Event | None:
        """Resolve the selected event by handle."""
        if handle not in self.elist:
            return None
        record: Event | None = self.db.get_event_from_handle(handle)
        return self._project(record)

    def get_source_from_handle(self, handle: SourceHandle) -> Source | None:
        """Resolve the selected source by handle."""
        record: Source | None = self.db.get_source_from_handle(handle)
        return self._project(record)

    def get_citation_from_handle(self, handle: CitationHandle) -> Citation | None:
        """Resolve the selected citation by handle."""
        record: Citation | None = self.db.get_citation_from_handle(handle)
        return self._project(record)

    def get_media_from_handle(self, handle: MediaHandle) -> Media | None:
        """Resolve the selected media by handle."""
        record: Media | None = self.db.get_media_from_handle(handle)
        return self._project(record)

    def get_place_from_handle(self, handle: PlaceHandle) -> Place | None:
        """Resolve the selected place by handle."""
        record: Place | None = self.db.get_place_from_handle(handle)
        return self._project(record)

    def get_repository_from_handle(self, handle: RepositoryHandle) -> Repository | None:
        """Resolve the selected repository by handle."""
        record: Repository | None = self.db.get_repository_from_handle(handle)
        return self._project(record)

    def get_note_from_handle(self, handle: NoteHandle) -> Note | None:
        """Resolve the selected note by handle."""
        if handle not in self.nlist:
            return None
        record: Note | None = self.db.get_note_from_handle(handle)
        return record if record and record.handle in self.nlist else None

    def get_person_from_gramps_id(self, gramps_id: PersonGrampsID) -> Person | None:
        """Resolve the selected person by Gramps ID."""
        record: Person | None = self.db.get_person_from_gramps_id(gramps_id)
        return self._project(record)

    def get_family_from_gramps_id(self, gramps_id: FamilyGrampsID) -> Family | None:
        """Resolve the selected family by Gramps ID."""
        record: Family | None = self.db.get_family_from_gramps_id(gramps_id)
        return self._project(record)

    def get_event_from_gramps_id(self, gramps_id: EventGrampsID) -> Event | None:
        """Resolve the selected event by Gramps ID."""
        record: Event | None = self.db.get_event_from_gramps_id(gramps_id)
        return self._project(record)

    def get_source_from_gramps_id(self, gramps_id: SourceGrampsID) -> Source | None:
        """Resolve the selected source by Gramps ID."""
        record: Source | None = self.db.get_source_from_gramps_id(gramps_id)
        return self._project(record)

    def get_citation_from_gramps_id(
        self, gramps_id: CitationGrampsID
    ) -> Citation | None:
        """Resolve the selected citation by Gramps ID."""
        record: Citation | None = self.db.get_citation_from_gramps_id(gramps_id)
        return self._project(record)

    def get_media_from_gramps_id(self, gramps_id: MediaGrampsID) -> Media | None:
        """Resolve the selected media by Gramps ID."""
        record: Media | None = self.db.get_media_from_gramps_id(gramps_id)
        return self._project(record)

    def get_place_from_gramps_id(self, gramps_id: PlaceGrampsID) -> Place | None:
        """Resolve the selected place by Gramps ID."""
        record: Place | None = self.db.get_place_from_gramps_id(gramps_id)
        return self._project(record)

    def get_repository_from_gramps_id(
        self, gramps_id: RepositoryGrampsID
    ) -> Repository | None:
        """Resolve the selected repository by Gramps ID."""
        record: Repository | None = self.db.get_repository_from_gramps_id(gramps_id)
        return self._project(record)

    def get_note_from_gramps_id(self, gramps_id: NoteGrampsID) -> Note | None:
        """Resolve the selected note by Gramps ID."""
        record: Note | None = self.db.get_note_from_gramps_id(gramps_id)
        return record if record and record.handle in self.nlist else None

    def iter_sources(self) -> Iterator[Source]:
        """Yield source records with only selected note references."""
        return self._projected_records(self.db.iter_sources())

    def iter_citations(self) -> Iterator[Citation]:
        """Yield citation records with only selected note references."""
        return self._projected_records(self.db.iter_citations())

    def iter_places(self) -> Iterator[Place]:
        """Yield place records with only selected note references."""
        return self._projected_records(self.db.iter_places())

    def iter_media(self) -> Iterator[Media]:
        """Yield media records with only selected note references."""
        return self._projected_records(self.db.iter_media())

    def iter_repositories(self) -> Iterator[Repository]:
        """Yield repository records with only selected note references."""
        return self._projected_records(self.db.iter_repositories())

    def get_person_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[PersonHandle]:
        """
        Return a list of database handles, one handle for each Person in
        the database.

        :param sort_handles: If True, the list is sorted by surnames.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            return [
                handle
                for handle in self.db.get_person_handles(True, locale)
                if handle in self.plist
            ]
        return list(self.plist)

    def iter_person_handles(self) -> frozenset[PersonHandle]:
        """
        Return an iterator over database handles, one handle for each Person in
        the database.
        """
        return self.plist

    def iter_people(self) -> Iterator[Person]:
        """
        Return an iterator over objects for Persons in the database
        """
        for handle in self.plist:
            person = self.get_person_from_handle(handle)
            if person is not None:
                yield person

    def get_event_handles(self) -> list[EventHandle]:
        """
        Return a list of database handles, one handle for each Event in
        the database.
        """
        return list(self.elist)

    def iter_event_handles(self) -> frozenset[EventHandle]:
        """
        Return an iterator over database handles, one handle for each Event in
        the database.
        """
        return self.elist

    def iter_events(self) -> Iterator[Event]:
        """
        Return an iterator over objects for Events in the database
        """
        for handle in self.elist:
            event = self.get_event_from_handle(handle)
            if event is not None:
                yield event

    def get_family_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[FamilyHandle]:
        """
        Return a list of database handles, one handle for each Family in
        the database.

        :param sort_handles: If True, the list is sorted by surnames.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            return [
                handle
                for handle in self.db.get_family_handles(True, locale)
                if handle in self.flist
            ]
        return list(self.flist)

    def iter_family_handles(self) -> frozenset[FamilyHandle]:
        """
        Return an iterator over database handles, one handle for each Family in
        the database.
        """
        return self.flist

    def iter_families(self) -> Iterator[Family]:
        """
        Return an iterator over objects for Families in the database
        """
        for handle in self.flist:
            family = self.get_family_from_handle(handle)
            if family is not None:
                yield family

    def get_note_handles(self) -> list[NoteHandle]:
        """
        Return a list of database handles, one handle for each Note in
        the database.
        """
        return list(self.nlist)

    def iter_note_handles(self) -> frozenset[NoteHandle]:
        """
        Return an iterator over database handles, one handle for each Note in
        the database.
        """
        return self.nlist

    def iter_notes(self) -> Iterator[Note]:
        """
        Return an iterator over objects for Notes in the database
        """
        for handle in self.nlist:
            note = self.get_note_from_handle(handle)
            if note is not None:
                yield note

    def get_default_person(self) -> Person | None:
        """Apply the same filters to the home person as to a direct lookup."""
        handle = self.get_default_handle()
        return self.get_person_from_handle(handle) if handle else None

    def get_default_handle(self) -> PersonHandle | None:
        """Return the home person handle only when selected."""
        handle: PersonHandle | None = self.db.get_default_handle()
        return handle if handle in self.plist else None

    def has_person_handle(self, handle: PersonHandle) -> bool:
        """
        returns True if the handle exists in the current Person database.
        """
        return handle in self.plist

    def has_event_handle(self, handle: EventHandle) -> bool:
        """
        returns True if the handle exists in the current Event database.
        """
        return handle in self.elist

    def has_family_handle(self, handle: FamilyHandle) -> bool:
        """
        returns True if the handle exists in the current Family database.
        """
        return handle in self.flist

    def has_note_handle(self, handle: NoteHandle) -> bool:
        """
        returns True if the handle exists in the current Note database.
        """
        return handle in self.nlist

    def sanitize_notebase(self, notebase: NoteBase | None) -> None:
        """Remove excluded note links from a detached record and its children."""
        if notebase is not None:
            for owner in self._note_owners(notebase):
                notes = owner.get_note_list()
                if notes:
                    owner.set_note_list(
                        [handle for handle in notes if handle in self.nlist]
                    )

    def sanitize_addressbase(self, addressbase: AddressBase | None) -> None:
        """Apply the selection to the addresses on a detached record."""
        if addressbase is not None:
            for address in addressbase.get_address_list():
                self.sanitize_notebase(address)

    def sanitize_person(self, person: Person | None) -> None:
        """Apply the note selection to a detached person and related details."""
        self.sanitize_notebase(person)
