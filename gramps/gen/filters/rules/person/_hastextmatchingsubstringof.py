#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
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

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from ....const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .. import Rule
from .._rule import resolve_link

# -------------------------------------------------------------------------
#
# Typing modules
#
# -------------------------------------------------------------------------
from ....lib import Person
from ....lib.baseobj import BaseObject
from ....db import DbReadBase
from ....types import (
    PersonHandle,
    EventHandle,
    PlaceHandle,
    MediaHandle,
    FamilyHandle,
    RepositoryHandle,
    SourceHandle,
)


# -------------------------------------------------------------------------
# "HasTextMatchingSubstringOf"
# -------------------------------------------------------------------------
class HasTextMatchingSubstringOf(Rule):
    """Rule that checks for string matches in any textual information"""

    labels = [_("Substring:"), _("Case sensitive:")]
    name = _("People with records containing <substring>")
    description = _("Matches people whose records contain text " "matching a substring")
    category = _("General filters")
    allow_regex = True

    def _init_maps(self, db: DbReadBase) -> None:
        """Scope both positive and negative lookups to a single filter run."""
        self.db = db
        self.person_map: set[PersonHandle] = set()
        self.event_map: dict[EventHandle, bool] = {}
        self.source_map: set[SourceHandle] = set()
        self.repo_map: set[RepositoryHandle] = set()
        self.family_map: dict[FamilyHandle, bool] = {}
        self.place_map: dict[PlaceHandle, bool] = {}
        self.media_map: dict[MediaHandle, bool] = {}

    def prepare(self, db: DbReadBase, user: object) -> None:
        """Preselect records connected to matching catalogue evidence."""
        self._init_maps(db)
        try:
            self.case_sensitive = bool(int(self.list[1]))
        except (IndexError, TypeError, ValueError):
            self.case_sensitive = False
        self.cache_repos()
        self.cache_sources()

    def reset(self) -> None:
        """Drop cached results before searching another tree or expression."""
        self.person_map.clear()
        self.event_map.clear()
        self.source_map.clear()
        self.repo_map.clear()
        self.family_map.clear()
        self.place_map.clear()
        self.media_map.clear()

    def apply_to_one(self, db: DbReadBase, person: Person) -> bool:
        """Check the person and shared records without editing their evidence."""
        if person.handle in self.person_map:  # Cached by matching Source?
            return True
        if self.match_object(person):  # first match the person itself
            return True

        # Look for matching events
        if any(self.search_event(event_ref.ref) for event_ref in person.event_ref_list):
            return True

        # Look for matching families
        if any(
            self.search_family(family_handle) for family_handle in person.family_list
        ):
            return True

        # Look for matching media objects
        if any(self.search_media(media_ref.ref) for media_ref in person.media_list):
            return True
        return False

    def search_family(self, family_handle: FamilyHandle | None) -> bool:
        """Cache a family match, including its events and attachments."""
        if not family_handle:
            return False
        if family_handle not in self.family_map:
            family = resolve_link(self.db.get_family_from_handle, family_handle)
            self.family_map[family_handle] = family is not None and (
                self.match_object(family)
                or any(self.search_event(link.ref) for link in family.event_ref_list)
                or any(self.search_media(link.ref) for link in family.media_list)
            )
        return self.family_map[family_handle]

    def search_event(self, event_handle: EventHandle | None) -> bool:
        """Read a shared event at most once, even when only its media matches."""
        if not event_handle:
            return False
        if event_handle not in self.event_map:
            event = resolve_link(self.db.get_event_from_handle, event_handle)
            self.event_map[event_handle] = event is not None and (
                self.match_object(event)
                or self.search_place(event.place or None)
                or any(self.search_media(link.ref) for link in event.media_list)
            )
        return self.event_map[event_handle]

    def search_place(self, place_handle: PlaceHandle | None) -> bool:
        """Cache matches and misses for shared places."""
        if not place_handle:
            return False
        if place_handle not in self.place_map:
            self.place_map[place_handle] = self.match_object(
                resolve_link(self.db.get_place_from_handle, place_handle)
            )
        return self.place_map[place_handle]

    def search_media(self, media_handle: MediaHandle | None) -> bool:
        """Ignore missing media links without discarding other search results."""
        if not media_handle:
            return False
        if media_handle not in self.media_map:
            self.media_map[media_handle] = self.match_object(
                resolve_link(self.db.get_media_from_handle, media_handle)
            )
        return self.media_map[media_handle]

    def cache_repos(self) -> None:
        """Index matching repositories in the current database view."""
        self.repo_map.update(
            repo.handle
            for repo in self.db.iter_repositories()
            if repo and self.match_object(repo)
        )

    def cache_sources(self) -> None:
        """Scan visible evidence once and look up backlinks only for matches."""
        visible: set[SourceHandle] = set()
        for source in self.db.iter_sources():
            if not source or not source.handle:
                continue
            visible.add(source.handle)
            if self.match_object(source) or any(
                link.ref in self.repo_map for link in source.get_reporef_list()
            ):
                self.source_map.add(source.handle)
        if not visible:
            return
        classes = ["Person", "Family", "Event", "Place", "Media"]
        for citation in self.db.iter_citations():
            if not citation or citation.source_handle not in visible:
                continue
            if citation.source_handle not in self.source_map and not self.match_object(
                citation
            ):
                continue
            for kind, handle in self.db.find_backlink_handles(citation.handle, classes):
                if kind == "Person":
                    self.person_map.add(PersonHandle(handle))
                elif kind == "Family":
                    self.family_map[FamilyHandle(handle)] = True
                elif kind == "Event":
                    self.event_map[EventHandle(handle)] = True
                elif kind == "Place":
                    self.place_map[PlaceHandle(handle)] = True
                elif kind == "Media":
                    self.media_map[MediaHandle(handle)] = True

    def match_object(self, obj: BaseObject | None) -> bool:
        """Apply the chosen text search only to visible records."""
        if not obj:
            return False
        if self.use_regex:
            return bool(obj.matches_regexp(self.list[0], self.case_sensitive))
        return bool(obj.matches_string(self.list[0], self.case_sensitive))
