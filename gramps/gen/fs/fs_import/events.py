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

from typing import Any
from urllib.parse import unquote

from gramps.gen.db.base import DbWriteBase
from gramps.gen.db.txn import DbTxn
from gramps.gen.errors import ValidationError
from gramps.gen.lib import Event, Attribute, Family, Person

from . import _
from .places import get_place_by_id, add_place
from .notes import add_note
from gramps.gen.fs.utils import fs_date_to_gramps_date, get_fsftid
from gramps.gen.fs.constants import GEDCOMX_TO_GRAMPS_FACTS


def update_event(db: DbWriteBase, txn: DbTxn, fs_fact: Any, gr_event: Event) -> None:
    """Update the event only after resolving the incoming place."""
    if fs_fact.place:
        gr_place = add_place(db, txn, fs_fact.place)
        if gr_place is None:
            raise ValidationError(_("The incoming event place could not be resolved."))
        gr_event.set_place_handle(gr_place.handle)

    gr_date = fs_date_to_gramps_date(fs_fact.date)
    if gr_date:
        gr_event.set_date_object(gr_date)
    gr_event.set_description(fs_fact.value or "")
    db.commit_event(gr_event, txn)


def add_event(db: DbWriteBase, txn: DbTxn, fs_fact: Any, obj: Person | Family) -> Event:
    """Match a real provider ID first, then compare unlinked facts by value."""
    evt_type = GEDCOMX_TO_GRAMPS_FACTS.get(unquote(fs_fact.type))
    if not evt_type:
        if fs_fact.type[:6] == "data:,":
            evt_type = unquote(fs_fact.type[6:])
        else:
            evt_type = fs_fact.type

    place_handle = None
    if fs_fact.place:
        gr_place = get_place_by_id(db, fs_fact.place)
        if gr_place:
            place_handle = gr_place.handle
        else:
            gr_place = add_place(db, txn, fs_fact.place)
            if gr_place:
                place_handle = gr_place.handle

    fs_desc = fs_fact.value or ""
    gr_date = fs_date_to_gramps_date(fs_fact.date)

    equivalent = None
    for reference in obj.get_event_ref_list():
        if not reference.ref:
            continue
        candidate = db.get_event_from_handle(reference.ref)
        if candidate is None:
            continue
        identifier = get_fsftid(candidate)
        if identifier and identifier == fs_fact.id:
            return candidate
        if identifier or equivalent is not None or candidate.get_type() != evt_type:
            continue
        same_place = (candidate.get_place_handle() or None) == (place_handle or None)
        same_desc = (candidate.description or "") == fs_desc
        date = candidate.get_date_object()
        if (
            same_place
            and same_desc
            and (date == gr_date or (date.is_empty() and not gr_date))
        ):
            equivalent = candidate
    if equivalent is not None:
        return equivalent

    event = Event()
    event.set_type(evt_type)
    if place_handle:
        event.set_place_handle(place_handle)
    if gr_date:
        event.set_date_object(gr_date)
    event.set_description(fs_desc)
    if fs_fact.id:
        attribute = Attribute()
        attribute.set_type("_FSFTID")
        attribute.set_value(fs_fact.id)
        event.add_attribute(attribute)

    # notes on the event
    for fs_note in fs_fact.notes:
        note = add_note(db, txn, fs_note, event.note_list)
        event.add_note(note.handle)

    db.add_event(event, txn)
    db.commit_event(event, txn)
    return event
