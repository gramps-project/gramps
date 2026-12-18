#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2024-2025  Gabriel Rios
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

from __future__ import annotations
from typing import Optional

from gramps.gen.db.base import DbReadBase
from gramps.gen.lib import Event, Person
from gramps.gen.utils.location import get_location_list
from gramps.gen.lib import EventRoleType


def get_fs_fact(person, fact_type):
    # Return the first FamilySearch fact on person matching fact_type
    if not person:
        return None
    for fact in getattr(person, "facts", []) or []:
        if getattr(fact, "type", None) == fact_type:
            return fact
    return None


def get_gramps_event(db, person: Optional[Person], event_type) -> Optional[Event]:
    # return the first Gramps Event of event_type where role is PRIMARY
    if not person:
        return None
    for event_ref in person.get_event_ref_list():
        try:
            if int(event_ref.get_role()) != EventRoleType.PRIMARY:
                continue
        except Exception:
            continue
        event = db.get_event_from_handle(event_ref.ref)
        if event and event.get_type() == event_type:
            return event
    return None


def get_event_place_text(db: DbReadBase, event: Event) -> str:
    """
    Return the full place hierarchy at the event date for FamilySearch.

    :param db: The database containing the event's place hierarchy.
    :param event: The event whose historical place names are required.
    :returns: The place text, independent of display preferences.
    """
    if not event.place:
        return ""
    place = db.get_place_from_handle(event.place)
    if place is None:
        return ""
    if not place.get_name().get_value() and not place.get_placeref_list():
        return place.get_title()
    date = event.get_date_object()
    return ", ".join(
        name
        for name, _place_type in get_location_list(
            db, place, date if not date.is_empty() else None
        )
    )
