#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Read-only FamilySearch adapter for the shared native screening contract."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any
from uuid import uuid4
import logging

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.datehandler import displayer as date_display
from gramps.gen import lib
from gramps.gen.lib.json_utils import object_to_dict
from gramps.gen.lib.serialize import BlobSerializer
from gramps.gen.db import KEY_TO_CLASS_MAP
from gramps.gen.errors import ValidationError
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.fs.fs_import import deserializer
from gramps.gen.fs.session import AccountIdentity
from gramps.gen.fs.utils import fs_date_to_gramps_date
from gramps.gen.lib import Date, EventType, Person
from gramps.gen.utils.hints import (
    HintFact,
    HintHistory,
    HintRecord,
    HintSource,
    fingerprint,
)

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def transaction_receipt(transaction: Any) -> list[dict[str, str]]:
    """Describe changed objects and field names without retaining field content."""
    states: dict[tuple[str, str], list[Any]] = {}
    for number in transaction.get_recnos():
        kind, operation, handle, before, after = transaction.get_record(number)
        name = KEY_TO_CLASS_MAP.get(kind)
        if name is None or name == "Tag":
            continue
        state = states.setdefault((name, handle), [before, after])
        state[1] = after
    records = []
    for (name, handle), (before, after) in states.items():
        if before is None and after is None:
            continue
        fields = []
        if before is not None and after is not None:
            record_class = getattr(lib, name)
            serializer = getattr(transaction.db, "serializer", BlobSerializer)
            previous = serializer.data_to_object(before, record_class)
            current = serializer.data_to_object(after, record_class)
            left, right = object_to_dict(previous), object_to_dict(current)
            schema = current.get_schema()["properties"]
            fields = sorted(
                schema.get(key, {}).get("title", key)
                for key in left.keys() | right.keys()
                if key not in {"change", "_class", "tag_list"}
                and left.get(key) != right.get(key)
            )
            if not fields:
                continue
        records.append(
            {
                "record_type": name,
                "handle": str(handle),
                "operation": (
                    "created"
                    if before is None
                    else "removed" if after is None else "updated"
                ),
                "fields": ", ".join(fields),
            }
        )
    return records


def save_local_receipt(
    database: Any,
    session: Any,
    identifier: str,
    person: str,
    action: str,
    items: list[dict[str, str]],
    *,
    history: HintHistory | None = None,
) -> str:
    """Save after the database outcome; journal failure cannot undo committed data."""
    try:
        (history or review_history(database, session)).record_action(
            "FamilySearch", identifier, person, action, items
        )
    except (OSError, ValueError, TypeError, KeyError):
        LOG.warning("Local import receipt could not be saved", exc_info=True)
        return _(
            "The local operation finished, but its review receipt could not be "
            "saved. Inspect the tree and native change history before retrying."
        )
    return ""


def require_review_open(
    database: Any,
    session: Any,
    identifier: str,
    person: str,
) -> None:
    """Require deliberate re-review after a local identity rejection."""
    history = review_history(database, session)
    try:
        actions = history.actions(history.key("FamilySearch", identifier, person))
    except (OSError, ValueError, TypeError) as error:
        raise ValidationError(
            _(
                "Local identity feedback could not be read. Reopen review before applying."
            )
        ) from error
    identity_actions = [
        item for item in actions if item["action"] in {"rejected", "reopened"}
    ]
    if identity_actions and identity_actions[-1]["action"] == "rejected":
        raise ValidationError(
            _(
                "This match was marked ‘Not this person’. Choose ‘Reopened for review’ "
                "in its review history before applying selected changes."
            )
        )


def review_history(database: Any, session: Any) -> HintHistory:
    """Reuse verified-account history; keep unidentified sign-ins isolated."""
    identity = getattr(session, "account_identity", None)
    if isinstance(identity, AccountIdentity) and session.logged:
        return HintHistory(
            fingerprint(
                [
                    "FamilySearch-account-v1",
                    database.get_save_path(),
                    identity.issuer,
                    identity.identifier,
                ]
            )
        )
    if not getattr(session, "_hint_screening_scope", None):
        session._hint_screening_scope = uuid4().hex
    return HintHistory(
        "%s|%s|%s"
        % (
            database.get_save_path(),
            session._hint_screening_scope,
            getattr(session, "authorization_epoch", 0),
        )
    )


def source_record(identifier: str) -> HintRecord:
    """Keep source metadata separate from the profile's identifying assertions."""
    source = deserializer.SourceDescription._index.get(identifier)
    return HintRecord(
        "FamilySearch",
        "source:" + identifier,
        fingerprint(deserializer.serialize_json(source)) if source else "",
        sources=(
            HintSource(
                identifier,
                getattr(source, "about", "") or "FamilySearch:source:" + identifier,
                inspection="PROFILE_REFERENCE_ONLY",
                form=getattr(source, "resourceType", "") or "",
                limitations=_(
                    "This source reference has no structured person-identifying facts. "
                    "Its attachment to a profile does not establish who the record describes. "
                    "Inspect the original record before accepting its claims."
                ),
            ),
        ),
    )


def year_interval(date: Date | None) -> tuple[int, int] | None:
    """Respect qualified years; leave non-Gregorian and free text unresolved."""
    if (
        date is None
        or date.get_calendar() != Date.CAL_GREGORIAN
        or not date.get_year_valid()
        or date.get_quality() != Date.QUAL_NONE
    ):
        return None
    year = date.get_year()
    modifier = date.get_modifier()
    if modifier == Date.MOD_BEFORE:
        boundary = (
            year
            if date.get_month() and (date.get_month(), date.get_day()) != (1, 1)
            else year - 1
        )
        return (-9999, boundary)
    if modifier == Date.MOD_AFTER:
        boundary = (
            year
            if date.get_month() and (date.get_month(), date.get_day()) != (12, 31)
            else year + 1
        )
        return (boundary, 9999)
    if modifier in (Date.MOD_RANGE, Date.MOD_SPAN):
        end = date.get_stop_year()
        return (min(year, end), max(year, end)) if end else None
    if modifier != Date.MOD_NONE:
        # About/estimated dates have no justified fixed-width interval.
        return None
    return year, year


def local_record(database: Any, person: Person) -> HintRecord:
    """Read only the person, directly linked relatives and event assertions."""
    names = tuple(
        sorted(
            {
                name.get_regular_name()
                for name in [person.get_primary_name(), *person.get_alternate_names()]
                if name.get_regular_name()
            }
        )
    )
    facts: list[HintFact] = []
    for reference in person.get_event_ref_list():
        if not reference.get_role().is_primary():
            continue
        event = database.get_event_from_handle(reference.ref)
        if event is None:
            continue
        kind = {
            EventType.BIRTH: "birth",
            EventType.DEATH: "death",
            EventType.OCCUPATION: "occupation",
        }.get(int(event.type))
        if not kind:
            continue
        evidence = tuple(
            sorted(set(event.get_citation_list() + reference.get_citation_list()))
        )
        if kind == "occupation":
            facts.append(
                HintFact(
                    "occupation",
                    event.get_description(),
                    evidence_ids=evidence,
                    identifier=event.handle,
                )
            )
            continue
        date = event.get_date_object()
        facts.append(
            HintFact(
                kind + ":date",
                date_display.display(date),
                year_interval(date),
                evidence,
                event.handle,
            )
        )
        place = (
            database.get_place_from_handle(event.get_place_handle())
            if event.get_place_handle()
            else None
        )
        facts.append(
            HintFact(
                kind + ":place",
                place.get_name().get_value() if place else "",
                evidence_ids=evidence,
                identifier=event.handle,
            )
        )
    relatives: list[tuple[str, str]] = []
    for handle in person.get_parent_family_handle_list():
        family = database.get_family_from_handle(handle)
        for role, relative_handle in (
            ("father", family.get_father_handle()),
            ("mother", family.get_mother_handle()),
        ):
            if relative_handle:
                relative = database.get_person_from_handle(relative_handle)
                relatives.append((role, relative.get_primary_name().get_regular_name()))
    for handle in person.get_family_handle_list():
        family = database.get_family_from_handle(handle)
        for relative_handle in (family.get_father_handle(), family.get_mother_handle()):
            if relative_handle and relative_handle != person.handle:
                relative = database.get_person_from_handle(relative_handle)
                relatives.append(
                    ("spouse", relative.get_primary_name().get_regular_name())
                )
        for child_ref in family.get_child_ref_list():
            child = database.get_person_from_handle(child_ref.ref)
            relatives.append(("child", child.get_primary_name().get_regular_name()))
    return HintRecord(
        "Gramps",
        person.handle,
        fingerprint(person.serialize()),
        names,
        tuple(sorted(facts, key=repr)),
        tuple(sorted(relatives)),
    )


def incoming_record(person: Any) -> HintRecord:
    """Use retrieved assertions only; never fetch a profile or infer source lineage."""
    if person is None:
        return HintRecord("FamilySearch", "")
    names = tuple(
        sorted(
            {
                " ".join(filter(None, (name.akGiven(), name.akSurname())))
                for name in person.names
            }
        )
    )
    facts: list[HintFact] = []
    for fact in person.facts:
        kind = {
            "http://gedcomx.org/Birth": "birth",
            "http://gedcomx.org/Death": "death",
            "http://gedcomx.org/Occupation": "occupation",
        }.get(fact.type)
        if not kind:
            continue
        evidence = tuple(
            sorted(
                source.descriptionId for source in fact.sources if source.descriptionId
            )
        )
        if kind == "occupation":
            facts.append(
                HintFact(
                    "occupation",
                    fact.value or "",
                    evidence_ids=evidence,
                    identifier=fact.id or "",
                )
            )
            continue
        date = fs_date_to_gramps_date(fact.date)
        facts.append(
            HintFact(
                kind + ":date",
                (
                    (fact.date.original or (date_display.display(date) if date else ""))
                    if fact.date
                    else ""
                ),
                year_interval(date),
                evidence,
                fact.id or "",
            )
        )
        facts.append(
            HintFact(
                kind + ":place",
                getattr(fact.place, "original", "") or "",
                evidence_ids=evidence,
                identifier=fact.id or "",
            )
        )
    relatives: list[tuple[str, str]] = []
    for relationship in person._parentsCP | person._childrenCP:
        child = getattr(relationship.child, "resourceId", "")
        for reference in (relationship.parent1, relationship.parent2):
            identifier = getattr(reference, "resourceId", "")
            if child == person.id:
                relative = deserializer.Person.index.get(identifier)
                gender = getattr(getattr(relative, "gender", None), "type", "")
                role = {
                    "http://gedcomx.org/Male": "father",
                    "http://gedcomx.org/Female": "mother",
                }.get(gender, "parent")
            elif identifier == person.id:
                relative = deserializer.Person.index.get(child)
                role = "child"
            else:
                continue
            if relative:
                name = relative.preferred_name()
                relatives.append(
                    (role, " ".join(filter(None, (name.akGiven(), name.akSurname()))))
                )
    for relationship in person._spouses:
        for reference in (relationship.person1, relationship.person2):
            identifier = getattr(reference, "resourceId", "")
            relative = deserializer.Person.index.get(identifier)
            if identifier != person.id and relative:
                name = relative.preferred_name()
                relatives.append(
                    (
                        "spouse",
                        " ".join(filter(None, (name.akGiven(), name.akSurname()))),
                    )
                )
    source_ids = {
        source.descriptionId for source in person.sources if source.descriptionId
    }
    source_ids.update(identifier for fact in facts for identifier in fact.evidence_ids)
    sources = tuple(
        HintSource(
            identifier,
            "FamilySearch:source:" + identifier,
            inspection="PROFILE_REFERENCE_ONLY",
            form="Tree profile source reference",
        )
        for identifier in sorted(source_ids)
    )
    return HintRecord(
        "FamilySearch",
        person.id,
        str(person._etag or person._last_modified or ""),
        names,
        tuple(sorted(facts, key=repr)),
        tuple(sorted(set(relatives))),
        sources,
    )
