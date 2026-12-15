#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Local, evidence-led research planning for one recorded person.

The plan is computed only from the open tree.  It never contacts a
provider, never decides identity or relationships and never changes a
record.  Suggestions are leads for the researcher to investigate in
original records; recorded tree values remain assertions that can be
wrong, and missing values remain unknown rather than negative proof.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Callable, Generator
from contextlib import closing
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import stat
import tempfile
import unicodedata
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.base import DbReadBase
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.lib import Event, EventRef, EventType, Family, Person
from gramps.gen.types import AnyHandle, EventHandle, FamilyHandle, PersonHandle
from gramps.gen.utils.alive import probably_alive
from gramps.gen.utils.configmanager import (
    preserve_config_permissions,
    replace_config_file,
)

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
METHOD = "native-local-research-plan-1"
PRIORITIES = ("high", "medium", "low")
PRIORITY_LABELS = {
    "high": _("High priority"),
    "medium": _("Medium priority"),
    "low": _("Lower priority"),
}
_WITHHELD = _("Living or private person — details withheld")
MAX_PLAUSIBLE_LIFESPAN = 115
_POST_MORTEM_EVENT_TYPES = frozenset(
    {
        EventType.BURIAL,
        EventType.CREMATION,
        EventType.PROBATE,
        EventType.WILL,
        EventType.CAUSE_DEATH,
    }
)


def _normal(value: str) -> str:
    """Normalise case and spacing for comparison without changing records."""
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _date_text(event: Event) -> str:
    """Return the recorded event date in the user's display format."""
    date = event.get_date_object()
    if date is None or date.is_empty():
        return ""
    try:
        return str(glocale.date_displayer.display(date) or "")
    except Exception:
        year = date.get_year()
        return str(year) if year else ""


def _year(event: Event | None) -> int:
    """Return a recorded event year, or zero when no year is recorded."""
    if event is None:
        return 0
    date = event.get_date_object()
    if date is None or date.is_empty():
        return 0
    return date.get_year()


def _place_text(database: DbReadBase, event: Event) -> str:
    """Return the recorded event place name, or an empty string."""
    handle = event.get_place_handle()
    if not handle:
        return ""
    place = database.get_place_from_handle(handle)
    if place is None:
        return ""
    try:
        return place_displayer.display(database, place, event.get_date_object())
    except Exception:
        return place.get_title()


def _cited(record: Any, reference: Any = None) -> bool:
    """Report whether a record or its participation carries any citation."""
    if record is not None and record.get_citation_list():
        return True
    return reference is not None and bool(reference.get_citation_list())


def _event_for_ref(database: DbReadBase, reference: EventRef | None) -> Event | None:
    """Resolve one event reference, treating a missing event as unavailable."""
    if reference is None:
        return None
    handle = reference.get_reference_handle()
    return database.get_event_from_handle(handle) if handle else None


# -------------------------------------------------------------------------
#
# ResearchTask
#
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class ResearchTask:
    """One suggested investigation with its recorded reason and next evidence."""

    key: str
    title: str
    reason: str
    priority: str = "medium"
    category: str = "research"
    suggested_records: tuple[str, ...] = ()
    searches: tuple[str, ...] = ()
    resolving_evidence: str = ""
    target_kind: str = "Person"
    target_handle: AnyHandle | None = None


# -------------------------------------------------------------------------
#
# Coverage
#
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class Coverage:
    """Counted recorded claims and how many carry at least one citation."""

    total_claims: int = 0
    cited_claims: int = 0

    @property
    def percent(self) -> int:
        """Reserve 100% for records with a citation on every counted claim."""
        if not self.total_claims:
            return 0
        if self.cited_claims == self.total_claims:
            return 100
        return min(99, round(100 * self.cited_claims / self.total_claims))


# -------------------------------------------------------------------------
#
# ResearchPlan
#
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class ResearchPlan:
    """A complete local plan; rendering decides what may leave the tree."""

    person_handle: PersonHandle
    gramps_id: str
    display_name: str
    known: tuple[str, ...] = ()
    tasks: tuple[ResearchTask, ...] = ()
    conflicts: tuple[str, ...] = ()
    coverage: Coverage = field(default_factory=Coverage)
    name_variants: tuple[str, ...] = ()
    place_variants: tuple[str, ...] = ()
    associates: tuple[str, ...] = ()
    living_or_private: bool = False
    duplicate_scan_limited: bool = False
    method: str = METHOD


def _search_text(name: str, claim: str, year: int, place: str) -> str:
    """Build one catalogue-neutral search string from recorded values only."""
    parts = [f'"{name}"' if name else "", claim]
    if year:
        parts.append(f"~{year}")
    if place:
        parts.append(place)
    return " ".join(part for part in parts if part)


def _native_reader(
    database: DbReadBase, name: str
) -> Callable[[], Generator[Any, None, None]] | None:
    """Never take raw readers forwarded by a filtering proxy's __getattr__."""
    if not callable(getattr(type(database), name, None)):
        return None
    reader = getattr(database, name, None)
    return reader if callable(reader) else None


# -------------------------------------------------------------------------
#
# CoverageCache
#
# -------------------------------------------------------------------------
class CoverageCache:
    """Per-tree cache of event and family citation flags for fast scans."""

    def __init__(self, database: DbReadBase, *, preload: bool = False) -> None:
        """Prepare a read-only coverage cache bound to one open database."""
        self._database = database
        self._events: dict[EventHandle, tuple[bool, bool] | None] = {}
        self._families: dict[
            FamilyHandle,
            tuple[
                tuple[tuple[PersonHandle, bool], ...],
                tuple[tuple[EventHandle, bool], ...],
            ]
            | None,
        ] = {}
        self._events_complete = False
        self._families_complete = False
        if preload:
            self.preload()

    def preload(self) -> None:
        """Bulk-load event and family citation flags when raw iterators exist."""
        raw_events = _native_reader(self._database, "_iter_raw_event_data")
        if callable(raw_events) and not self._events_complete:
            with closing(raw_events()) as iterator:
                for handle, raw in iterator:
                    ev_type = raw.get("type")
                    type_val = (
                        ev_type.get("value") if isinstance(ev_type, dict) else ev_type
                    )
                    self._events[handle] = (
                        bool(raw.get("citation_list")),
                        type_val == EventType.MARRIAGE,
                    )
            self._events_complete = True
        raw_families = _native_reader(self._database, "_iter_raw_family_data")
        if callable(raw_families) and not self._families_complete:
            with closing(raw_families()) as iterator:
                for handle, raw in iterator:
                    children = tuple(
                        (child["ref"], bool(child.get("citation_list")))
                        for child in (raw.get("child_ref_list") or ())
                        if child.get("ref")
                    )
                    events = tuple(
                        (ref["ref"], bool(ref.get("citation_list")))
                        for ref in (raw.get("event_ref_list") or ())
                        if ref.get("ref")
                    )
                    self._families[handle] = (children, events)
            self._families_complete = True

    def event_info(self, handle: EventHandle) -> tuple[bool, bool] | None:
        """Return (has_citation, is_marriage) for an event handle, or None."""
        if handle in self._events:
            return self._events[handle]
        if self._events_complete:
            return None
        event = self._database.get_event_from_handle(handle)
        if event is None:
            self._events[handle] = None
            return None
        info = (
            bool(event.get_citation_list()),
            event.get_type() == EventType.MARRIAGE,
        )
        self._events[handle] = info
        return info

    def family_info(self, handle: FamilyHandle) -> (
        tuple[
            tuple[tuple[PersonHandle, bool], ...],
            tuple[tuple[EventHandle, bool], ...],
        ]
        | None
    ):
        """Return ((child_handle, cited), ...), ((event_handle, cited), ...) or None."""
        if handle in self._families:
            return self._families[handle]
        if self._families_complete:
            return None
        family = self._database.get_family_from_handle(handle)
        if family is None:
            self._families[handle] = None
            return None
        children = tuple(
            (child_handle, bool(child_ref.get_citation_list()))
            for child_ref in family.get_child_ref_list()
            if (child_handle := child_ref.get_reference_handle())
        )
        events = tuple(
            (event_handle, bool(ref.get_citation_list()))
            for ref in family.get_event_ref_list()
            if (event_handle := ref.get_reference_handle())
        )
        info = (children, events)
        self._families[handle] = info
        return info

    def coverage_for_raw_person(
        self, person_handle: PersonHandle, raw_person: Any
    ) -> Coverage:
        """Compute citation coverage directly from raw person data."""
        primary_name = raw_person.get("primary_name") or {}
        total = 1
        cited = 1 if primary_name.get("citation_list") else 0
        seen: set[AnyHandle] = set()
        event_refs = raw_person.get("event_ref_list") or ()
        birth_idx = raw_person.get("birth_ref_index", -1)
        death_idx = raw_person.get("death_ref_index", -1)
        for index in (birth_idx, death_idx):
            if 0 <= index < len(event_refs):
                ref = event_refs[index]
                ev_handle = ref.get("ref")
                if ev_handle and ev_handle not in seen:
                    ev_info = self.event_info(ev_handle)
                    if ev_info is not None:
                        seen.add(ev_handle)
                        total += 1
                        if ev_info[0] or bool(ref.get("citation_list")):
                            cited += 1
        for ref in event_refs:
            ev_handle = ref.get("ref")
            if not ev_handle or ev_handle in seen:
                continue
            ev_info = self.event_info(ev_handle)
            if ev_info is None:
                continue
            seen.add(ev_handle)
            total += 1
            if ev_info[0] or bool(ref.get("citation_list")):
                cited += 1
        for fam_handle in raw_person.get("parent_family_list") or ():
            fam_info = self.family_info(fam_handle)
            if fam_info is None:
                continue
            for child_handle, child_cited in fam_info[0]:
                if child_handle == person_handle:
                    total += 1
                    if child_cited:
                        cited += 1
        for fam_handle in raw_person.get("family_list") or ():
            fam_info = self.family_info(fam_handle)
            if fam_info is None:
                continue
            for ev_handle, ref_cited in fam_info[1]:
                if ev_handle in seen:
                    continue
                ev_info = self.event_info(ev_handle)
                if ev_info is None or not ev_info[1]:
                    continue
                seen.add(ev_handle)
                total += 1
                if ev_info[0] or ref_cited:
                    cited += 1
        return Coverage(total_claims=total, cited_claims=cited)


def _claim_citations(
    database: DbReadBase,
    person: Person,
    *,
    cache: CoverageCache | None = None,
) -> list[bool]:
    """List counted recorded claims as cited/uncited, each event once.

    Claims are the primary name, each distinct recorded event (birth and
    death included once however they are referenced), each recorded
    entry as a child in a parent family, and each distinct recorded
    marriage in the person's own families.
    """
    claims: list[bool] = [bool(person.get_primary_name().get_citation_list())]
    seen: set[AnyHandle] = set()
    if cache is not None:
        for reference in (person.get_birth_ref(), person.get_death_ref()):
            if reference is None:
                continue
            ev_handle = reference.get_reference_handle()
            if not ev_handle or ev_handle in seen:
                continue
            ev_info = cache.event_info(ev_handle)
            if ev_info is not None:
                seen.add(ev_handle)
                claims.append(ev_info[0] or bool(reference.get_citation_list()))
        for reference in person.get_event_ref_list():
            ev_handle = reference.get_reference_handle()
            if not ev_handle or ev_handle in seen:
                continue
            ev_info = cache.event_info(ev_handle)
            if ev_info is None:
                continue
            seen.add(ev_handle)
            claims.append(ev_info[0] or bool(reference.get_citation_list()))
        for handle in person.get_parent_family_handle_list():
            fam_info = cache.family_info(handle)
            if fam_info is None:
                continue
            for child_handle, child_cited in fam_info[0]:
                if child_handle == person.handle:
                    claims.append(child_cited)
        for handle in person.get_family_handle_list():
            fam_info = cache.family_info(handle)
            if fam_info is None:
                continue
            for ev_handle, ref_cited in fam_info[1]:
                if ev_handle in seen:
                    continue
                ev_info = cache.event_info(ev_handle)
                if ev_info is None or not ev_info[1]:
                    continue
                seen.add(ev_handle)
                claims.append(ev_info[0] or ref_cited)
        return claims

    for reference in (person.get_birth_ref(), person.get_death_ref()):
        event = _event_for_ref(database, reference)
        if event is not None and event.handle not in seen:
            seen.add(event.handle)
            claims.append(_cited(event, reference))
    for reference in person.get_event_ref_list():
        event = _event_for_ref(database, reference)
        if event is None or event.handle in seen:
            continue
        seen.add(event.handle)
        claims.append(_cited(event, reference))
    for handle in person.get_parent_family_handle_list():
        family = database.get_family_from_handle(handle)
        if family is None:
            continue
        for child_ref in family.get_child_ref_list():
            if child_ref.get_reference_handle() == person.handle:
                claims.append(bool(child_ref.get_citation_list()))
    for handle in person.get_family_handle_list():
        family = database.get_family_from_handle(handle)
        if family is None:
            continue
        for reference in family.get_event_ref_list():
            event = _event_for_ref(database, reference)
            if (
                event is None
                or event.handle in seen
                or event.get_type() != EventType.MARRIAGE
            ):
                continue
            seen.add(event.handle)
            claims.append(_cited(event, reference))
    return claims


def person_coverage(
    database: DbReadBase,
    person: Person,
    *,
    cache: CoverageCache | None = None,
) -> Coverage:
    """Count citation coverage for one person without building tasks."""
    claims = _claim_citations(database, person, cache=cache)
    return Coverage(
        total_claims=len(claims),
        cited_claims=sum(1 for cited in claims if cited),
    )


def iter_person_coverage(
    database: DbReadBase,
) -> Generator[tuple[PersonHandle, Coverage | None], None, None]:
    """Stream visible claims, counting unreadable people without hiding cursor errors."""
    raw_people = _native_reader(database, "_iter_raw_person_data")
    rows = raw_people() if raw_people else iter(database.iter_person_handles())
    try:
        for index, item in enumerate(rows):
            if index % 2000 == 0:
                cache = CoverageCache(database)
            handle = item[0] if raw_people else item
            coverage = None
            try:
                if raw_people:
                    coverage = cache.coverage_for_raw_person(handle, item[1])
                else:
                    person = database.get_person_from_handle(handle)
                    if person is not None:
                        coverage = person_coverage(database, person, cache=cache)
            except Exception:
                LOG.debug("Unable to count coverage for a person", exc_info=True)
            yield handle, coverage
    finally:
        close = getattr(rows, "close", None)
        if callable(close):
            close()


def _find_possible_duplicates(
    database: DbReadBase,
    person_handle: PersonHandle,
    wanted_name: str,
    birth_year: int,
    birth_place: str,
    duplicate_scan_limit: int,
) -> tuple[list[Person], bool]:
    """Scan up to duplicate_scan_limit people for matching name and birth."""
    if not wanted_name or duplicate_scan_limit <= 0 or not (birth_year or birth_place):
        return [], False
    wanted_place = _normal(birth_place) if birth_place else ""
    candidates: list[Person] = []
    scan_limited = False
    scanned = 0

    def _matches_birth(other: Person) -> bool:
        other_birth = _event_for_ref(database, other.get_birth_ref())
        if other_birth is None:
            return False
        other_year = _year(other_birth)
        same_place = bool(
            wanted_place and _normal(_place_text(database, other_birth)) == wanted_place
        )
        return same_place or bool(
            birth_year and other_year and abs(birth_year - other_year) <= 2
        )

    raw_iter_fn = _native_reader(database, "_iter_raw_person_data")
    if callable(raw_iter_fn):
        with closing(raw_iter_fn()) as raw_people:
            for handle, raw_person in raw_people:
                if handle == person_handle:
                    continue
                scanned += 1
                if scanned > duplicate_scan_limit:
                    scan_limited = True
                    break
                birth_idx = raw_person.get("birth_ref_index", -1)
                event_refs = raw_person.get("event_ref_list") or ()
                if not (0 <= birth_idx < len(event_refs)):
                    continue
                raw_name = raw_person.get("primary_name")
                if raw_name is None:
                    continue
                try:
                    other_display = name_displayer.raw_display_name(raw_name)
                except Exception:
                    other = database.get_person_from_handle(handle)
                    if other is None:
                        continue
                    other_display = name_displayer.display(other)
                    if _normal(other_display) == wanted_name and _matches_birth(other):
                        candidates.append(other)
                        if len(candidates) >= 3:
                            break
                    continue
                if _normal(other_display) != wanted_name:
                    continue
                other = database.get_person_from_handle(handle)
                if other is not None and _matches_birth(other):
                    candidates.append(other)
                    if len(candidates) >= 3:
                        break
        return candidates, scan_limited

    for handle in database.iter_person_handles():
        if handle == person_handle:
            continue
        scanned += 1
        if scanned > duplicate_scan_limit:
            scan_limited = True
            break
        other = database.get_person_from_handle(handle)
        if other is None or _normal(name_displayer.display(other)) != wanted_name:
            continue
        if _matches_birth(other):
            candidates.append(other)
        if len(candidates) >= 3:
            break
    return candidates, scan_limited


def build_research_plan(
    database: DbReadBase,
    person_handle: PersonHandle,
    *,
    max_tasks: int = 8,
    duplicate_scan_limit: int = 1500,
) -> ResearchPlan | None:
    """Build a bounded research plan for one person in the open tree.

    Only recorded values are used.  A missing event, parent or citation
    is reported as not recorded here; it is never presented as proof
    that the event or relationship did not happen.
    """
    if not database.is_open():
        return None
    person = database.get_person_from_handle(person_handle)
    if person is None:
        return None
    display_name = name_displayer.display(person)
    variants: list[str] = []
    for name in [person.get_primary_name(), *person.get_alternate_names()]:
        text = name_displayer.display_name(name)
        if text and text not in variants:
            variants.append(text)
    try:
        living_or_private = bool(person.get_privacy()) or bool(
            probably_alive(person, database)
        )
    except Exception:
        # Privacy fails safe: an unreadable living estimate withholds details.
        LOG.exception("Unable to assess living status for research plan")
        living_or_private = True

    known: list[str] = []
    conflicts: list[str] = []
    tasks: list[ResearchTask] = []
    places: list[str] = []

    def remember_place(text: str) -> None:
        """Collect each recorded place once for search suggestions."""
        if text and text not in places:
            places.append(text)

    birth_ref = person.get_birth_ref()
    birth = _event_for_ref(database, birth_ref)
    death_ref = person.get_death_ref()
    death = _event_for_ref(database, death_ref)
    birth_year, death_year = _year(birth), _year(death)
    birth_place = _place_text(database, birth) if birth else ""
    death_place = _place_text(database, death) if death else ""
    remember_place(birth_place)
    remember_place(death_place)
    if birth is not None:
        known.append(
            _("Birth: %(date)s%(place)s")
            % {
                "date": _date_text(birth) or _("date not recorded"),
                "place": f", {birth_place}" if birth_place else "",
            }
        )
    if death is not None:
        known.append(
            _("Death: %(date)s%(place)s")
            % {
                "date": _date_text(death) or _("date not recorded"),
                "place": f", {death_place}" if death_place else "",
            }
        )
    birth_death_conflict = False
    if birth_year and death_year and death_year < birth_year:
        birth_death_conflict = True
        conflicts.append(
            _(
                "The recorded death year (%(death)d) is before the recorded "
                "birth year (%(birth)d). One or both recorded dates, or the "
                "identity connecting them, needs review."
            )
            % {"death": death_year, "birth": birth_year}
        )
    elif birth_year and death_year and death_year - birth_year > MAX_PLAUSIBLE_LIFESPAN:
        conflicts.append(
            _(
                "The recorded span between birth (%(birth)d) and death "
                "(%(death)d) is %(span)d years. Check whether one date is "
                "misrecorded or two people were combined."
            )
            % {
                "birth": birth_year,
                "death": death_year,
                "span": death_year - birth_year,
            }
        )

    events: list[tuple[Any, Event]] = []
    seen_events: set[AnyHandle] = set()
    event_conflicts = 0
    vital_event_handles = {
        event.handle for event in (birth, death) if event is not None
    }
    for reference in person.get_event_ref_list():
        event = _event_for_ref(database, reference)
        if event is None or event.handle in seen_events:
            continue
        seen_events.add(event.handle)
        events.append((reference, event))
        remember_place(_place_text(database, event))
        if event.handle not in vital_event_handles and event_conflicts < 3:
            event_year = _year(event)
            if birth_year and event_year and event_year < birth_year:
                event_conflicts += 1
                conflicts.append(
                    _(
                        "A recorded %(event)s (%(year)d) is before the "
                        "recorded birth year (%(birth)d). Check the recorded "
                        "dates or whether this event belongs to another person."
                    )
                    % {
                        "event": str(event.get_type()),
                        "year": event_year,
                        "birth": birth_year,
                    }
                )
            elif (
                death_year
                and event_year
                and event_year > death_year
                and int(event.get_type()) not in _POST_MORTEM_EVENT_TYPES
            ):
                event_conflicts += 1
                conflicts.append(
                    _(
                        "A recorded %(event)s (%(year)d) is after the "
                        "recorded death year (%(death)d). Check the recorded "
                        "dates or whether this event belongs to another person."
                    )
                    % {
                        "event": str(event.get_type()),
                        "year": event_year,
                        "death": death_year,
                    }
                )
    uncited_events = [
        event for reference, event in events if not _cited(event, reference)
    ]
    events_without_place = [
        event for _reference, event in events if not event.get_place_handle()
    ]

    parent_families: list[Family] = []
    missing_parent_slot = False
    parent_link_cited = False
    parent_child_claims: list[bool] = []
    for handle in person.get_parent_family_handle_list():
        family = database.get_family_from_handle(handle)
        if family is None:
            continue
        parent_families.append(family)
        if not family.get_father_handle() or not family.get_mother_handle():
            missing_parent_slot = True
        for child_ref in family.get_child_ref_list():
            if child_ref.get_reference_handle() == person_handle:
                cited = bool(child_ref.get_citation_list())
                parent_child_claims.append(cited)
                parent_link_cited = parent_link_cited or cited
    own_families: list[Family] = []
    marriage_events: list[tuple[Any, Event]] = []
    uncited_marriages = 0
    for handle in person.get_family_handle_list():
        family = database.get_family_from_handle(handle)
        if family is None:
            continue
        own_families.append(family)
        for reference in family.get_event_ref_list():
            event = _event_for_ref(database, reference)
            if event is None:
                continue
            remember_place(_place_text(database, event))
            if event.get_type() == EventType.MARRIAGE:
                marriage_events.append((reference, event))
                cited = _cited(event, reference)
                uncited_marriages += 0 if cited else 1
    known.append(
        _("Recorded parent families: %(parents)d · recorded partner families: %(own)d")
        % {"parents": len(parent_families), "own": len(own_families)}
    )
    known.append(
        _("Recorded events: %(events)d · attached media references: %(media)d")
        % {"events": len(events), "media": len(person.get_media_list())}
    )

    if conflicts:
        tasks.append(
            ResearchTask(
                key="resolve-date-conflict",
                title=(
                    _("Resolve the recorded birth/death date conflict")
                    if birth_death_conflict
                    else _("Resolve the recorded timeline conflict")
                ),
                reason=conflicts[0],
                priority="high",
                category="identity",
                suggested_records=(
                    _("Birth or baptism record"),
                    _("Death, burial or probate record"),
                    _("An original record naming the same person at both ends of life"),
                ),
                searches=(
                    _search_text(display_name, _("birth"), birth_year, birth_place),
                    _search_text(display_name, _("death"), death_year, death_place),
                ),
                resolving_evidence=_(
                    "Independent originals that separately identify the birth "
                    "and death, checked against relatives and places."
                ),
                target_handle=person_handle,
            )
        )
    if birth is None:
        tasks.append(
            ResearchTask(
                key="find-birth",
                title=_("Find birth or baptism evidence"),
                reason=_("No birth event is recorded for this person in this tree."),
                priority="high",
                category="vital",
                suggested_records=(
                    _("Civil birth registration"),
                    _("Baptism or christening register"),
                    _("Census, directory or newspaper notice naming age and family"),
                ),
                searches=(
                    _search_text(
                        display_name, _("birth"), 0, places[0] if places else ""
                    ),
                ),
                resolving_evidence=_(
                    "A record created near the birth that names the child "
                    "with parents, date and place together."
                ),
                target_handle=person_handle,
            )
        )
    elif not _cited(birth, birth_ref):
        tasks.append(
            ResearchTask(
                key="cite-birth",
                title=_("Add a source citation for the recorded birth"),
                reason=_(
                    "A birth is recorded (%(date)s) but neither the event nor "
                    "this person's participation carries a citation."
                )
                % {"date": _date_text(birth) or _("date not recorded")},
                priority="high",
                category="evidence",
                suggested_records=(
                    _("The original register or certificate behind the recorded date"),
                    _("An independently created record stating age or birthplace"),
                ),
                searches=(
                    _search_text(display_name, _("birth"), birth_year, birth_place),
                ),
                resolving_evidence=_(
                    "An inspected original (or best available reproduction) "
                    "whose citation can be attached to the birth event."
                ),
                target_kind="Event",
                target_handle=birth.handle,
            )
        )
    if not parent_families or missing_parent_slot:
        tasks.append(
            ResearchTask(
                key="identify-parents",
                title=_("Identify the recorded parents"),
                reason=(
                    _("No parent family is recorded for this person in this tree.")
                    if not parent_families
                    else _(
                        "A recorded parent family has an empty father or "
                        "mother position in this tree."
                    )
                ),
                priority="high",
                category="parents",
                suggested_records=(
                    _("Birth or baptism record naming parents"),
                    _("Marriage record naming parents"),
                    _("Death record, will or obituary naming parents"),
                    _("Household records for the family, neighbours and associates"),
                ),
                searches=(
                    _search_text(display_name, _("parents"), birth_year, birth_place),
                ),
                resolving_evidence=_(
                    "At least one record that explicitly connects this "
                    "person to a parent, correlated with date and place."
                ),
                target_handle=person_handle,
            )
        )
    elif not parent_link_cited:
        tasks.append(
            ResearchTask(
                key="cite-parent-link",
                title=_("Cite the parent–child relationship"),
                reason=_(
                    "Parent families are recorded, but this child's entry in "
                    "them carries no citation in this tree."
                ),
                priority="medium",
                category="evidence",
                suggested_records=(
                    _("Birth, baptism or marriage record naming the relationship"),
                ),
                searches=(
                    _search_text(display_name, _("parents"), birth_year, birth_place),
                ),
                resolving_evidence=_(
                    "An inspected record that states the relationship, "
                    "attached to the child entry in the family."
                ),
                target_handle=person_handle,
            )
        )
    if death is None and not living_or_private:
        tasks.append(
            ResearchTask(
                key="find-death",
                title=_("Find death, burial or probate evidence"),
                reason=_(
                    "No death is recorded, and this person is not assessed "
                    "as probably living from the recorded evidence."
                ),
                priority="medium",
                category="vital",
                suggested_records=(
                    _("Civil death registration"),
                    _("Burial, cemetery or funeral record"),
                    _("Will, probate or administration file"),
                    _("Newspaper death or funeral notice"),
                ),
                searches=(
                    _search_text(
                        display_name,
                        _("death"),
                        birth_year,
                        places[-1] if places else "",
                    ),
                ),
                resolving_evidence=_(
                    "A record created after the death that identifies the "
                    "same person through age, family or place."
                ),
                target_handle=person_handle,
            )
        )
    elif death is not None and not _cited(death, death_ref):
        tasks.append(
            ResearchTask(
                key="cite-death",
                title=_("Add a source citation for the recorded death"),
                reason=_(
                    "A death is recorded (%(date)s) but neither the event "
                    "nor this person's participation carries a citation."
                )
                % {"date": _date_text(death) or _("date not recorded")},
                priority="medium",
                category="evidence",
                suggested_records=(_("The original death, burial or probate record"),),
                searches=(
                    _search_text(display_name, _("death"), death_year, death_place),
                ),
                resolving_evidence=_(
                    "An inspected original whose citation can be attached "
                    "to the death event."
                ),
                target_kind="Event",
                target_handle=death.handle,
            )
        )
    vital_handles = {event.handle for event in (birth, death) if event is not None}
    other_uncited = [
        event for event in uncited_events if event.handle not in vital_handles
    ]
    if other_uncited:
        labels = ", ".join(str(event.get_type()) for event in other_uncited[:4])
        tasks.append(
            ResearchTask(
                key="cite-events",
                title=_("Cite the remaining recorded events"),
                reason=_(
                    "%(count)d recorded event(s) carry no citation: %(events)s. "
                    "Work through them in date order, starting with the "
                    "earliest identifying record."
                )
                % {"count": len(other_uncited), "events": labels},
                priority="medium",
                category="evidence",
                suggested_records=(
                    _("The original record behind each recorded event"),
                ),
                resolving_evidence=_(
                    "One inspected source per event, attached at the event "
                    "or at this person's participation in it."
                ),
                target_handle=person_handle,
            )
        )
    if uncited_marriages:
        tasks.append(
            ResearchTask(
                key="cite-marriage",
                title=_("Cite the recorded marriage evidence"),
                reason=_(
                    "%d recorded marriage event(s) in this person's "
                    "families carry no citation."
                )
                % uncited_marriages,
                priority="medium",
                category="evidence",
                suggested_records=(
                    _("Marriage register, certificate, banns or licence"),
                ),
                searches=(
                    _search_text(
                        display_name, _("marriage"), 0, places[-1] if places else ""
                    ),
                ),
                resolving_evidence=_(
                    "An inspected marriage record naming both parties, "
                    "attached to the family event."
                ),
                target_handle=person_handle,
            )
        )

    candidates, scan_limited = _find_possible_duplicates(
        database,
        person_handle,
        _normal(display_name) if display_name else "",
        birth_year,
        birth_place,
        duplicate_scan_limit,
    )
    if candidates:
        tasks.append(
            ResearchTask(
                key="review-duplicates",
                title=_("Review possible duplicate entries before any merge"),
                reason=_(
                    "%(count)d other entr%(suffix)s share this recorded "
                    "name with a close birth year or the same birth "
                    "place: %(ids)s. Same name alone does not establish "
                    "the same person."
                )
                % {
                    "count": len(candidates),
                    "suffix": _("y") if len(candidates) == 1 else _("ies"),
                    "ids": ", ".join(
                        candidate.get_gramps_id() or _("No ID")
                        for candidate in candidates
                    ),
                },
                priority="medium",
                category="identity",
                suggested_records=(
                    _(
                        "Compare parents, partners, children, events and sources side by side"
                    ),
                ),
                resolving_evidence=_(
                    "Correlated identifying details across independent "
                    "records — or a recorded decision that they are "
                    "different people. Decide before merging anything."
                ),
                target_handle=candidates[0].handle,
            )
        )

    uncited_media = sum(
        1 for media_ref in person.get_media_list() if not media_ref.get_citation_list()
    )
    if uncited_media:
        tasks.append(
            ResearchTask(
                key="cite-media",
                title=_("Record where attached media came from"),
                reason=_(
                    "%d media reference(s) on this person carry no citation, "
                    "so their provenance cannot be checked later."
                )
                % uncited_media,
                priority="low",
                category="media",
                suggested_records=(
                    _("The album, archive, donor or publication the image came from"),
                ),
                resolving_evidence=_(
                    "A citation or note recording who supplied each item, "
                    "when, and what the original is."
                ),
                target_handle=person_handle,
            )
        )
    if (
        events_without_place
        and birth is not None
        and death is not None
        and len(events) < 4
    ):
        tasks.append(
            ResearchTask(
                key="build-timeline",
                title=_("Build a fuller timeline between birth and death"),
                reason=_(
                    "Only %(count)d event(s) are recorded for this person's "
                    "lifetime, and %(places)d have no place. A dated "
                    "timeline exposes migration, occupation and household "
                    "changes that suggest the next records."
                )
                % {"count": len(events), "places": len(events_without_place)},
                priority="low",
                category="timeline",
                suggested_records=(
                    _("Census or electoral rolls across the lifetime"),
                    _(
                        "Directories, newspapers and local histories for recorded places"
                    ),
                    _(
                        "Employment, military, school or church records suggested by gaps"
                    ),
                ),
                searches=(
                    _search_text(display_name, _("residence"), birth_year, birth_place),
                ),
                resolving_evidence=_(
                    "Dated records spread across the lifetime that place "
                    "the same person with family or associates."
                ),
                target_handle=person_handle,
            )
        )

    # Family, associates and neighbours (FAN): recorded cluster members
    # are research leads for identity work, never proof by themselves.
    associates: list[str] = []
    associate_handles: set[PersonHandle] = set()

    def add_associate(handle: PersonHandle | None, role: str) -> None:
        """Collect each recorded cluster member once, with their role."""
        if not handle or handle == person_handle or handle in associate_handles:
            return
        other = database.get_person_from_handle(handle)
        if other is None:
            return
        associate_handles.add(handle)
        associates.append(
            "%(role)s: %(name)s [%(id)s]"
            % {
                "role": role,
                "name": name_displayer.display(other),
                "id": other.get_gramps_id() or _("No ID"),
            }
        )

    for family in parent_families:
        add_associate(family.get_father_handle(), _("Father (recorded)"))
        add_associate(family.get_mother_handle(), _("Mother (recorded)"))
        for child_ref in family.get_child_ref_list():
            add_associate(child_ref.get_reference_handle(), _("Sibling (recorded)"))
    for family in own_families:
        for partner in (family.get_father_handle(), family.get_mother_handle()):
            add_associate(partner, _("Partner (recorded)"))
        for child_ref in family.get_child_ref_list():
            add_associate(child_ref.get_reference_handle(), _("Child (recorded)"))
    for _reference, event in events:
        try:
            backlinks = database.find_backlink_handles(
                event.handle, include_classes=["Person"]
            )
            for kind, participant in backlinks:
                if kind == "Person":
                    add_associate(
                        PersonHandle(participant), _("Event participant (recorded)")
                    )
        except Exception:
            LOG.debug("Event participant lookup unavailable", exc_info=True)
    if len(associates) > 20:
        associates = associates[:20] + [
            _("More recorded cluster members exist (local limit shown)")
        ]

    order = {name: index for index, name in enumerate(PRIORITIES)}
    tasks.sort(key=lambda task: order.get(task.priority, 1))
    coverage_claims: list[bool] = [bool(person.get_primary_name().get_citation_list())]
    seen_coverage: set[AnyHandle] = set()
    for vital_ref, vital_event in ((birth_ref, birth), (death_ref, death)):
        if vital_event is not None and vital_event.handle not in seen_coverage:
            seen_coverage.add(vital_event.handle)
            coverage_claims.append(_cited(vital_event, vital_ref))
    for reference, event in events:
        if event.handle not in seen_coverage:
            seen_coverage.add(event.handle)
            coverage_claims.append(_cited(event, reference))
    coverage_claims.extend(parent_child_claims)
    for reference, event in marriage_events:
        if event.handle not in seen_coverage:
            seen_coverage.add(event.handle)
            coverage_claims.append(_cited(event, reference))
    coverage = Coverage(
        total_claims=len(coverage_claims),
        cited_claims=sum(1 for cited in coverage_claims if cited),
    )
    return ResearchPlan(
        person_handle=person_handle,
        gramps_id=person.get_gramps_id() or _("No ID"),
        display_name=display_name,
        known=tuple(known),
        tasks=tuple(tasks[: max(1, max_tasks)]),
        conflicts=tuple(conflicts),
        coverage=coverage,
        name_variants=tuple(variants),
        place_variants=tuple(places),
        associates=tuple(associates),
        living_or_private=living_or_private,
        duplicate_scan_limited=scan_limited,
    )


def _text_destination(target: Path) -> os.stat_result | None:
    """Only replace writable text documents without aliases or redirection."""
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if (
        target.suffix.casefold() != ".txt"
        or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not info.st_mode & stat.S_IWUSR
        or not os.access(target, os.W_OK)
    ):
        raise OSError(
            _("Choose a new file or a writable .txt document that is not a link.")
        )
    return info


def save_research_text(database: DbReadBase, filename: str, text: str) -> None:
    """Publish complete UTF-8 text beside the chosen file, outside tree storage."""
    requested = Path(filename)
    if not requested.is_absolute() or (
        os.name == "nt"
        and (requested.drive.startswith("\\\\") or ":" in requested.name)
    ):
        raise OSError(_("Choose a local document path."))
    target = requested.parent.resolve(strict=True) / requested.name
    tree = database.get_save_path()
    if tree and tree != ":memory:" and target.is_relative_to(Path(tree).resolve()):
        raise OSError(_("Save the document outside the open family tree folder."))
    original = _text_destination(target)
    descriptor, staged = tempfile.mkstemp(prefix=".gramps-research-", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            if original is not None and os.name == "nt":
                preserve_config_permissions(staged, str(target))
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        if original is None:
            if os.name == "nt":
                os.rename(staged, target)
            else:
                os.link(staged, target)
        else:
            current = _text_destination(target)
            if (
                current is None
                or not os.path.samestat(original, current)
                or original.st_mtime_ns != current.st_mtime_ns
                or original.st_size != current.st_size
                or original.st_ctime_ns != current.st_ctime_ns
            ):
                raise OSError(_("The destination changed. Choose the file again."))
            replace_config_file(staged, str(target))
    finally:
        Path(staged).unlink(missing_ok=True)


def render_research_brief(
    plan: ResearchPlan, *, shareable: bool = False, include_living: bool = False
) -> str:
    """Render a plain-text brief the user may keep, copy or paste elsewhere.

    A shareable brief withholds a living or private person's recorded
    details unless the user has explicitly enabled their inclusion.
    Nothing is sent anywhere by rendering a brief.
    """
    withheld = shareable and plan.living_or_private and not include_living
    lines = [
        _("Family history research brief"),
        _("Person: %s") % (_WITHHELD if withheld else plan.display_name),
    ]
    if not withheld:
        lines.append(_("Tree identifier: %s") % plan.gramps_id)
    lines.append(
        _(
            "Citation coverage in this tree: %(cited)d of %(total)d counted "
            "recorded claims (%(percent)d%%). Coverage counts citations; it "
            "does not grade whether a cited claim is correct."
        )
        % {
            "cited": plan.coverage.cited_claims,
            "total": plan.coverage.total_claims,
            "percent": plan.coverage.percent,
        }
    )
    lines.append("")
    lines.append(_("Recorded in this tree (assertions to verify, not settled facts):"))
    if withheld:
        lines.append(_("- Recorded details withheld for privacy."))
    else:
        lines.extend(f"- {item}" for item in plan.known)
        if plan.name_variants:
            lines.append(_("- Recorded name forms: %s") % "; ".join(plan.name_variants))
        if plan.place_variants:
            lines.append(_("- Recorded places: %s") % "; ".join(plan.place_variants))
    if plan.associates and not shareable:
        lines.append("")
        lines.append(
            _("Family, associates and neighbours (FAN) recorded in this tree:")
        )
        lines.extend(f"- {item}" for item in plan.associates)
        lines.append(
            _(
                "Cluster members are leads for identity correlation; "
                "shared events or households do not by themselves prove "
                "a relationship."
            )
        )
    if plan.conflicts and not withheld:
        lines.append("")
        lines.append(_("Conflicts to resolve:"))
        lines.extend(f"- {item}" for item in plan.conflicts)
    lines.append("")
    lines.append(_("Suggested next investigations (leads only — not conclusions):"))
    if not plan.tasks:
        lines.append(
            _(
                "- No gap was detected by these local checks. Review the "
                "quality and independence of the existing citations, then "
                "extend the timeline or research siblings and associates."
            )
        )
    for index, task in enumerate(plan.tasks, start=1):
        lines.append(
            f"{index}. [{PRIORITY_LABELS.get(task.priority, task.priority)}] {task.title}"
        )
        if withheld:
            lines.append(_("   Category: %s") % task.category)
            continue
        lines.append(_("   Why: %s") % task.reason)
        if task.suggested_records:
            lines.append(_("   Records to try: %s") % "; ".join(task.suggested_records))
        if task.searches:
            lines.append(
                _("   Example catalogue searches: %s") % "; ".join(task.searches)
            )
        if task.resolving_evidence:
            lines.append(
                _("   Evidence that would resolve it: %s") % task.resolving_evidence
            )
    lines.append("")
    lines.append(_("Search log (keep the searches that found nothing, too):"))
    lines.append(
        _(
            "- Repository / catalogue | date searched | names and places tried | date range | result"
        )
    )
    lines.append(_("- "))
    lines.append("")
    lines.append(
        _(
            "Method notes: indexes, transcripts, hints, other people's trees "
            "and AI answers are leads to investigate, not evidence. Inspect "
            "the original record or the best available reproduction, keep "
            "exact citations and provenance, compare competing identities, "
            "and record negative searches with the collection coverage. A "
            "missing result only has meaning within the search actually made."
        )
    )
    if plan.duplicate_scan_limited:
        lines.append(
            _(
                "The possible-duplicate scan stopped at its local limit, so "
                "it is not a complete duplicate check for this tree."
            )
        )
    lines.append(
        _("Prepared locally by Gramps (%s). No data was sent anywhere.") % plan.method
    )
    return "\n".join(lines)
