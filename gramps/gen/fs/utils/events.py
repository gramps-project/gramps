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
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Optional

from gramps.gen.lib import Event, Person
from gramps.gen.lib import EventRoleType


# -------------------------------------------------------------------------
# SourceAttachment
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceAttachment:
    """An incoming source reference with its explicit owner and conclusion."""

    owner_kind: str
    owner_id: str
    conclusion_id: str
    conclusion_type: str
    reference: Any
    parent_id: str = ""


def source_attachments(person: Any) -> Iterator[SourceAttachment]:
    """Read profile, name and fact sources without inferring field-level support."""
    if person is None:
        return
    owners = [("Person", person)] + [
        ("Relationship", relationship)
        for relationship in sorted(
            getattr(person, "_spouses", []) or [],
            key=lambda item: getattr(item, "id", "") or "",
        )
    ]
    parent_links = {
        getattr(link, "id", ""): link
        for collection in ("_parentsCP", "_childrenCP")
        for link in getattr(person, collection, []) or []
    }
    owners.extend(
        ("ChildAndParentsRelationship", link)
        for _identifier, link in sorted(parent_links.items())
    )
    for kind, owner in owners:
        conclusions = [(owner, "")]
        for collection in ("names", "facts"):
            conclusions.extend(
                (item, "")
                for item in sorted(
                    getattr(owner, collection, []) or [],
                    key=lambda item: getattr(item, "id", "") or "",
                )
            )
        for key in ("parent1", "parent2"):
            parent_id = getattr(getattr(owner, key, None), "resourceId", "") or ""
            conclusions.extend(
                (item, parent_id)
                for item in sorted(
                    getattr(owner, key + "Facts", []) or [],
                    key=lambda item: getattr(item, "id", "") or "",
                )
            )
        for conclusion, parent_id in conclusions:
            for reference in sorted(
                getattr(conclusion, "sources", []) or [],
                key=lambda item: getattr(item, "descriptionId", "") or "",
            ):
                if getattr(reference, "descriptionId", ""):
                    yield SourceAttachment(
                        kind,
                        getattr(owner, "id", "") or "",
                        (
                            (getattr(conclusion, "id", "") or "")
                            if conclusion is not owner
                            else ""
                        ),
                        (
                            (getattr(conclusion, "type", "") or "")
                            if conclusion is not owner
                            else ""
                        ),
                        reference,
                        parent_id,
                    )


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
