#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
Pairing of an incoming person's events with the tree person's events.

The same event is often written differently on the two sides: FamilySearch
names a place "Philadelphia" and encloses it in Pennsylvania and the United
States, while a GEDCOM import holds the whole path in one name. Events are
therefore compared by what they say, not by how their text looks, so that an
event the tree already has (with as much detail, or more) is recognized.

The merge dialog and the apply step both pair events here, so an event is
merged into the one it was shown beside.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
import re
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.lib import Date, EventType
from gramps.gen.types import EventHandle
from .gwizard_base import (
    is_empty_event,
    normalize_source_text,
    place_covers,
    safe_get_event,
    safe_get_place,
    safe_get_source,
    source_signature,
)
from .gwizard_filemerge_media import same_media

# -------------------------------------------------------------------------
#
# Log
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
# Custom event types other programs write for a second birth or death, such
# as "Alt. Birth". They are data from the file, so they are not translated.
_ALTERNATE_RE = re.compile(r"^alt(?:\.|ernate|ernative)?\s+(birth|death)$")

# Event types that mark something for the program and are never shown.
_MARKER_TYPES = ("_PPEXCLUDE", "_FSLINK")

EventPair = tuple[EventHandle | None, EventHandle | None]


def _folded(text: Any) -> str:
    """Return text with its spaces collapsed and case folded."""
    return " ".join(str(text or "").split()).casefold()


def event_kind(event: Any) -> str:
    """
    Return what an event is about: "birth" or "death", alternate ones
    included, else its type name.
    """
    event_type = event.get_type()
    if event_type == EventType.BIRTH:
        return "birth"
    if event_type == EventType.DEATH:
        return "death"
    name = _folded(event_type)
    alternate = _ALTERNATE_RE.match(name)
    return alternate.group(1) if alternate else name


def person_event_handles(db: Any, person: Any) -> list[EventHandle]:
    """Return a person's events, without markers and empty events."""
    handles = []
    for ref in person.get_event_ref_list():
        event = safe_get_event(db, ref.ref)
        if event is None or str(event.get_type()) in _MARKER_TYPES:
            continue
        if not is_empty_event(event, db):
            handles.append(ref.ref)
    return handles


def event_match_key(db: Any, handle: EventHandle) -> tuple[Any, ...]:
    """Return the key two events share when they read the same."""
    event = safe_get_event(db, handle)
    if event is None:
        return (0, 0, 0, 0, "", "")
    date = event.get_date_object()
    place = safe_get_place(db, event.get_place_handle())
    # Include actual date components in the identity key. Using only
    # sort_value can pair a blank date with a year-only date, which is
    # unsafe for repeated Residence events at the same place.
    return (
        date.get_year(),
        date.get_month(),
        date.get_day(),
        date.get_modifier(),
        _folded(place.get_name().get_value()) if place is not None else "",
        _folded(event.get_description()),
    )


def _date_parts(date: Any) -> tuple[Any, ...]:
    """Return what makes two dates the same day, month, year or span."""
    parts: tuple[Any, ...] = (
        date.get_modifier(),
        date.get_calendar(),
        date.get_year(),
        date.get_month(),
        date.get_day(),
    )
    if date.is_compound():
        parts += tuple(date.get_stop_date())
    return parts


def same_known_date(first: Any, second: Any) -> bool:
    """Return True when two dates are equal and give at least a year."""
    return bool(first.get_year()) and _date_parts(first) == _date_parts(second)


def date_covers(tree_date: Any, incoming_date: Any) -> bool:
    """
    Return True when the tree's date says all the incoming one says: the
    same date, or a fuller one ("29 Oct 1888" covers "Oct 1888").
    """
    if incoming_date is None or incoming_date.is_empty():
        return True
    if tree_date is None or tree_date.is_empty():
        return False
    # An estimated or calculated date does not cover a plain one.
    if tree_date.get_quality() not in (
        Date.QUAL_NONE,
        incoming_date.get_quality(),
    ):
        return False
    if same_known_date(tree_date, incoming_date):
        return True
    if (
        tree_date.get_modifier() != Date.MOD_NONE
        or incoming_date.get_modifier() != Date.MOD_NONE
        or tree_date.get_calendar() != incoming_date.get_calendar()
        or not incoming_date.get_year()
    ):
        return False
    return (
        tree_date.get_year() == incoming_date.get_year()
        and incoming_date.get_month() in (0, tree_date.get_month())
        and incoming_date.get_day() in (0, tree_date.get_day())
    )


def event_covers(tree_db: Any, tree_event: Any, s_db: Any, s_event: Any) -> bool:
    """
    Return True when the tree's event has the incoming event's date, place
    and description, or more detailed ones.
    """
    description = _folded(s_event.get_description())
    return (
        event_kind(tree_event) == event_kind(s_event)
        and description in ("", _folded(tree_event.get_description()))
        and date_covers(tree_event.get_date_object(), s_event.get_date_object())
        and place_covers(
            safe_get_place(tree_db, tree_event.get_place_handle()),
            safe_get_place(s_db, s_event.get_place_handle()),
            tree_db,
            s_db,
        )
    )


def _citation_keys(db: Any, obj: Any) -> set[tuple[Any, ...]]:
    """Return the source and page of each citation of an object."""
    keys: set[tuple[Any, ...]] = set()
    for handle in obj.get_citation_list():
        citation = db.get_citation_from_handle(handle)
        source_handle = citation.get_reference_handle()
        source = safe_get_source(db, source_handle)
        signature = source_signature(source) if source is not None else None
        keys.add(
            (signature or source_handle, normalize_source_text(citation.get_page()))
        )
    return keys


def _note_texts(db: Any, obj: Any) -> set[str]:
    """Return the text of each note of an object."""
    return {
        _folded(db.get_note_from_handle(handle).get()) for handle in obj.get_note_list()
    }


def event_has_new_records(
    tree_db: Any, tree_event: Any, s_db: Any, s_event: Any
) -> bool:
    """
    Return True when the incoming event carries a citation, note or picture
    the tree's event does not have. In doubt, the answer is True.
    """
    try:
        if _citation_keys(s_db, s_event) - _citation_keys(tree_db, tree_event):
            return True
        if _note_texts(s_db, s_event) - _note_texts(tree_db, tree_event):
            return True
        tree_media = [
            tree_db.get_media_from_handle(ref.ref)
            for ref in tree_event.get_media_list()
        ]
        return any(
            not any(
                same_media(s_db.get_media_from_handle(ref.ref), s_db, media, tree_db)
                for media in tree_media
            )
            for ref in s_event.get_media_list()
        )
    except Exception:
        LOG.debug("Could not compare the records of two events", exc_info=True)
        return True


def adds_nothing(tree_db: Any, tree_event: Any, s_db: Any, s_event: Any) -> bool:
    """Return True when merging the incoming event would change nothing."""
    return event_covers(tree_db, tree_event, s_db, s_event) and not (
        event_has_new_records(tree_db, tree_event, s_db, s_event)
    )


def _pair_rank(tree_db: Any, tree_event: Any, s_db: Any, s_event: Any) -> int:
    """
    Return how well two events that read differently go together: 2 when
    the tree's has it all, 1 when the incoming one adds detail to the same
    event, 0 when they are not known to be the same event.

    The dates must be equal, since a person can have several residences in
    one year; only a birth or death may be covered by a fuller date.
    """
    if event_kind(tree_event) != event_kind(s_event):
        return 0
    same_date = same_known_date(tree_event.get_date_object(), s_event.get_date_object())
    if same_date or (
        event_kind(s_event) in ("birth", "death")
        and not s_event.get_date_object().is_empty()
    ):
        if event_covers(tree_db, tree_event, s_db, s_event):
            return 2
    if same_date and event_covers(s_db, s_event, tree_db, tree_event):
        return 1
    return 0


def pair_events(
    s_db: Any,
    s_handles: list[EventHandle],
    tree_db: Any,
    tree_handles: list[EventHandle],
) -> list[EventPair]:
    """
    Pair incoming events with the tree's, each event used once.

    Events that read the same pair first, then those where one side has
    the other's details and more. Returns (incoming, tree) handles, None
    for a missing side, by event type and then by date, place and
    description; a pair stands where its incoming event sorts.
    """

    def grouped(
        db: Any, handles: list[EventHandle]
    ) -> dict[tuple[Any, ...], list[EventHandle]]:
        """Return the events by type name and match key."""
        groups: dict[tuple[Any, ...], list[EventHandle]] = {}
        for handle in handles:
            event = safe_get_event(db, handle)
            if event is not None:
                key = (str(event.get_type()), event_match_key(db, handle))
                groups.setdefault(key, []).append(handle)
        return groups

    s_groups = grouped(s_db, s_handles)
    tree_groups = grouped(tree_db, tree_handles)
    rows: list[EventPair] = []
    for key in sorted(set(s_groups) | set(tree_groups)):
        s_items = s_groups.get(key, [])
        tree_items = tree_groups.get(key, [])
        for index in range(max(len(s_items), len(tree_items))):
            rows.append(
                (
                    s_items[index] if index < len(s_items) else None,
                    tree_items[index] if index < len(tree_items) else None,
                )
            )

    unpaired = [tree for s_handle, tree in rows if s_handle is None and tree]
    found: dict[EventHandle, EventHandle] = {}
    for wanted in (2, 1):
        for s_handle, tree_handle in rows:
            if s_handle is None or tree_handle is not None or s_handle in found:
                continue
            s_event = safe_get_event(s_db, s_handle)
            for candidate in unpaired:
                tree_event = safe_get_event(tree_db, candidate)
                if _pair_rank(tree_db, tree_event, s_db, s_event) == wanted:
                    found[s_handle] = candidate
                    unpaired.remove(candidate)
                    break
    taken = set(found.values())
    return [
        (s_handle, found.get(s_handle, tree) if s_handle else tree)
        for s_handle, tree in rows
        if s_handle is not None or tree not in taken
    ]
