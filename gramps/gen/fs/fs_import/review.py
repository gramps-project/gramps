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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Selected event fields and rollback of importer-local database references."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
from hashlib import sha256
from typing import Any, cast
from urllib.parse import quote, unquote

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.fs import utils as fs_utils
from gramps.gen.fs.constants import GEDCOMX_TO_GRAMPS_FACTS, GEDCOMX_TO_GRAMPS_PARENTAGE
from gramps.gen.fs.utils import index as fs_index
from gramps.gen.lib import (
    Attribute,
    ChildRefType,
    Date,
    Event,
    Family,
    FamilyRelType,
    Person,
    PlaceName,
)
from gramps.gen.types import PersonHandle
from gramps.gen.fs import lifecycle
from . import deserializer
from .places import add_place, get_place_by_id
from .importer import FSToGrampsImporter

_ = glocale.translation.gettext


def fact_type(fact: Any) -> Any:
    """Retain the provider's custom fact type when no native mapping exists."""
    value = unquote(fact.type or "")
    return GEDCOMX_TO_GRAMPS_FACTS.get(value) or value.removeprefix("data:,")


def reviewed_place_names(data: dict[str, Any], fallback: str) -> list[PlaceName]:
    """Preserve retrieved place names, languages and the description's period."""
    temporal = data.get("temporalDescription") or {}
    incoming_date = deserializer.Date()
    deserializer.parse(incoming_date, temporal)
    period = fs_utils.fs_date_to_gramps_date(incoming_date)
    if period is None:
        period = Date()
        period.set_as_text(temporal.get("original") or temporal.get("formal") or "")
    display = (data.get("display") or {}).get("name") or fallback
    values = [item for item in data.get("names", []) if item.get("value")]
    # Display may be a qualified name absent from the provider's name list.
    matching: dict[str, Any] = next(
        (item for item in values if item["value"] == display), {}
    )
    ordered = [{"value": display, "lang": matching.get("lang", "")}, *values]
    result: list[PlaceName] = []
    seen: set[tuple[str, str]] = set()
    for item in ordered:
        key = (item.get("value") or "", item.get("lang") or "")
        if not key[0] or key in seen:
            continue
        seen.add(key)
        name = PlaceName(value=key[0], lang=key[1])
        name.set_date_object(deepcopy(period))
        result.append(name)
    return result


def provider_review_state(person: Any) -> Any:
    """Fingerprint reviewed profile and relationship values without live references."""
    if person is None:
        return None
    return review_value(
        [
            person,
            [
                set(getattr(person, key, ()) or ())
                for key in ("_spouses", "_parentsCP", "_childrenCP")
            ],
        ]
    )


def review_value(value: Any) -> Any:
    """Snapshot provider values with unordered sets and ordered sequences."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted((review_value(v) for v in value), key=repr)))
    if isinstance(value, (list, tuple)):
        return ("sequence", tuple(review_value(v) for v in value))
    if isinstance(value, dict):
        return (
            "mapping",
            tuple(sorted(((k, review_value(v)) for k, v in value.items()), key=repr)),
        )
    if hasattr(value, "to_string"):
        return value.to_string()
    return review_value(
        {
            key: item
            for key, item in vars(value).items()
            if not key.startswith("_")
            or key in {"_date", "_collection", "_collectionUri"}
        }
    )


def relationship_identity(person: Any) -> Any:
    """Detach only the preferred name and gender shown for a relative."""
    if person is None:
        return None
    identity = deserializer.Person()
    identity.id = person.id
    identity.gender = deepcopy(person.gender)
    name = deepcopy(person.preferred_name())
    if name is not None:
        name.notes = set()
        name.sources = set()
        name.preferred = True
        identity.names = {name}
    return identity


def parent_relationship_type(facts: Any) -> ChildRefType:
    """Keep an explicit parentage assertion without inferring biological descent."""
    types = {fact.type for fact in facts if fact.type}
    if len(types) > 1:
        raise ValidationError(
            _("Conflicting parent relationship types need individual review.")
        )
    if not types:
        return ChildRefType(ChildRefType.UNKNOWN)
    value = types.pop()
    native = GEDCOMX_TO_GRAMPS_PARENTAGE.get(value)
    return ChildRefType(native if native is not None else value)


def parent_assertion_attribute(
    family: Family,
    relationship: Any,
    parents: set[str],
    fact: Any = None,
) -> Attribute:
    """Find an exact provider assertion container without changing the schema."""
    child = getattr(relationship.child, "resourceId", "") or ""
    if not relationship.id or not child or not parents or "" in parents:
        raise ValidationError(_("The parent assertion has no stable owner."))
    assertion = "link"
    if fact is not None:
        assertion = (
            "fact:" + fact.id
            if fact.id
            else "sha256:"
            + sha256(
                repr(
                    review_value(
                        {
                            key: getattr(fact, key, None)
                            for key in ("type", "date", "place", "value")
                        }
                    )
                ).encode("utf-8")
            ).hexdigest()
        )
    locator = "FSCP/1: " + " / ".join(
        (
            quote(relationship.id, safe="-"),
            quote(child, safe="-"),
            ",".join(quote(parent, safe="-") for parent in sorted(parents)),
            quote(assertion, safe="-:"),
        )
    )
    matches = [
        item for item in family.get_attribute_list() if item.get_value() == locator
    ]
    if len(matches) > 1:
        raise ValidationError(
            _("More than one local attribute holds this parent assertion.")
        )
    if matches:
        return matches[0]
    attribute = Attribute()
    attribute.set_type(
        _("FamilySearch parent assertion")
        if fact is not None
        else _("FamilySearch parent relationship")
    )
    attribute.set_value(locator)
    family.add_attribute(attribute)
    return attribute


# -------------------------------------------------------------------------
# ReviewedRelationshipImporter
# -------------------------------------------------------------------------
class ReviewedRelationshipImporter(FSToGrampsImporter):
    """Use native relationship links without importing unselected profile data."""

    dbstate: DbState
    txn: DbTxn

    def __init__(
        self, dbstate: DbState, txn: DbTxn, participants: dict[str, Any]
    ) -> None:
        """Bind the import to detached, explicitly reviewed participant identities."""
        super().__init__()
        self.dbstate = dbstate
        self.txn = txn
        self.noreimport = True
        self.participants = deepcopy(participants)

    def _ensure_imported_person_handle(self, fsid: str) -> PersonHandle | None:
        """Reject implicit participants instead of fetching or expanding profiles."""
        if not fsid:
            return None
        if fsid not in self.participants:
            raise ValidationError(_("An unselected relative cannot be imported."))
        super().add_person(self.database, self.txn, self.participants[fsid])
        handle = fs_utils.FS_INDEX_PEOPLE.get(fsid)
        if not handle:
            raise ValidationError(_("A selected relative could not be imported."))
        return cast(PersonHandle, handle)

    def _fs_gender_for_id(self, fsid: str) -> int:
        """Use the reviewed identity for stable native parent-slot resolution."""
        identity = self.participants.get(fsid)
        gender = getattr(getattr(identity, "gender", None), "type", "")
        if gender == "http://gedcomx.org/Male":
            return Person.MALE
        if gender == "http://gedcomx.org/Female":
            return Person.FEMALE
        handle = fs_utils.FS_INDEX_PEOPLE.get(fsid)
        if handle:
            local = self.dbstate.db.get_person_from_handle(cast(PersonHandle, handle))
            if local is not None and fs_utils.get_fsftid(local) == fsid:
                return local.get_gender()
        return Person.UNKNOWN

    def add_child(self, fs_cpr: Any) -> Any:
        """Link selected parents and preserve explicit or unknown parentage."""
        reviewed = deepcopy(fs_cpr)
        for key in ("parent1", "parent2"):
            if self._fs_ref_id(getattr(reviewed, key, None)) not in self.participants:
                setattr(reviewed, key, None)
        child = self._fs_ref_id(reviewed.child)
        parents = {
            self._fs_ref_id(reviewed.parent1),
            self._fs_ref_id(reviewed.parent2),
        } - {""}
        if not parents or child in parents or child not in self.participants:
            raise ValidationError(_("The selected parent relationship is invalid."))
        relations = {
            self._fs_ref_id(getattr(reviewed, key)): parent_relationship_type(
                getattr(reviewed, key + "Facts")
            )
            for key in ("parent1", "parent2")
            if self._fs_ref_id(getattr(reviewed, key)) in parents
        }
        father, mother, missing = self._parent_handles_from_refs(
            reviewed.parent1, reviewed.parent2
        )
        if missing:
            raise ValidationError(_("The selected parents could not be resolved."))
        child_handle = self._ensure_imported_person_handle(child)
        family = self._find_couple_family(father, mother)
        existing = family is not None and any(
            reference.ref == child_handle for reference in family.get_child_ref_list()
        )
        by_handle = {
            fs_utils.FS_INDEX_PEOPLE[identifier]: relation
            for identifier, relation in relations.items()
        }
        if existing and family is not None:
            references = [
                ref for ref in family.get_child_ref_list() if ref.ref == child_handle
            ]
            if len(references) != 1:
                raise ValidationError(
                    _("The existing child relationship is ambiguous.")
                )
            reference = references[0]
            for handle, current in (
                (father, reference.get_father_relation()),
                (mother, reference.get_mother_relation()),
            ):
                incoming = by_handle.get(handle) if handle else None
                if (
                    incoming is not None
                    and incoming != ChildRefType.UNKNOWN
                    and incoming != current
                ):
                    raise ValidationError(
                        _(
                            "The incoming parentage conflicts with the existing relationship. Review it in the Family editor."
                        )
                    )
        new_family = family is None
        super().add_child(reviewed)
        family = self._find_couple_family(father, mother)
        if family is None:
            raise ValidationError(_("The selected child could not be linked."))
        if new_family:
            family.set_relationship(FamilyRelType.UNKNOWN)
        if not existing:
            created = next(
                (ref for ref in family.get_child_ref_list() if ref.ref == child_handle),
                None,
            )
            if created is None:
                raise ValidationError(_("The selected child could not be linked."))
            reference = created
            reference.set_father_relation(
                by_handle.get(father or "", ChildRefType(ChildRefType.UNKNOWN))
            )
            reference.set_mother_relation(
                by_handle.get(mother or "", ChildRefType(ChildRefType.UNKNOWN))
            )
        self.database.commit_family(family, self.txn)
        return family, reference

    def add_family(self, fs_fam: Any) -> Any:
        """Link the selected couple without their unselected facts or evidence."""
        reviewed = deepcopy(fs_fam)
        first = self._fs_ref_id(reviewed.person1)
        second = self._fs_ref_id(reviewed.person2)
        if (
            not first
            or not second
            or first == second
            or {first, second} - self.participants.keys()
        ):
            raise ValidationError(_("The selected couple relationship is invalid."))
        reviewed.facts = set()
        reviewed.notes = set()
        reviewed.sources = set()
        father, mother, missing = self._parent_handles_from_refs(
            reviewed.person1, reviewed.person2
        )
        if missing or not father or not mother or father == mother:
            raise ValidationError(_("The selected couple could not be resolved."))
        database = self.database
        matched_family = self._find_couple_family(father, mother)
        if (
            matched_family is not None
            and reviewed.id
            and fs_utils.get_fsftid(matched_family) not in ("", reviewed.id)
        ):
            raise ValidationError(
                _(
                    "These participants already have a different provider relationship. Review the separate family before importing."
                )
            )
        for handle in (father, mother):
            person = database.get_person_from_handle(handle)
            if person is None:
                raise ValidationError(_("A selected partner is no longer available."))
            for family_handle in person.get_family_handle_list():
                family = database.get_family_from_handle(family_handle)
                if family is None:
                    raise ValidationError(_("A linked family is no longer available."))
                if not reviewed.id or fs_utils.get_fsftid(family) != reviewed.id:
                    continue
                if family.get_father_handle() not in (
                    None,
                    "",
                    father,
                ) or family.get_mother_handle() not in (None, "", mother):
                    raise ValidationError(
                        _("This couple is linked to different people in Gramps.")
                    )
        original_families = set(database.get_family_handles())
        super().add_family(reviewed)
        family = self._find_couple_family(father, mother)
        if family is None:
            raise ValidationError(_("The selected couple could not be linked."))
        if family.handle not in original_families:
            # A Couple assertion alone does not assert a marriage.
            family.set_relationship(FamilyRelType.UNKNOWN)
            database.commit_family(family, self.txn)
        if reviewed.id and not fs_utils.get_fsftid(family):
            attribute = Attribute()
            attribute.set_type("_FSFTID")
            attribute.set_value(reviewed.id)
            family.add_attribute(attribute)
            database.commit_family(family, self.txn)
        for handle in (father, mother):
            person = database.get_person_from_handle(handle)
            if person is None or family.handle not in person.get_family_handle_list():
                raise ValidationError(_("The selected couple could not be linked."))
        return family


def apply_event_fields(
    database: Any, txn: Any, fact: Any, event: Event | None, fields: set[str]
) -> Event:
    """Apply only reviewed fields without importing unrelated notes or evidence."""
    if not fields or fields - {"date", "place", "description", "type"}:
        raise ValidationError(_("Unsupported event field selection."))
    creating = event is None
    if event is None:
        event = Event()
        event.set_type(fact_type(fact))
        if fact.id:
            attribute = Attribute()
            attribute.set_type("_FSFTID")
            attribute.set_value(fact.id)
            event.add_attribute(attribute)
    if "type" in fields:
        event.set_type(fact_type(fact))
    if "date" in fields:
        date = fs_utils.fs_date_to_gramps_date(fact.date)
        if date is None:
            raise ValidationError(_("The incoming event date is unavailable."))
        event.set_date_object(date)
    if "place" in fields:
        if not fact.place:
            raise ValidationError(_("The incoming event place is unavailable."))
        place = get_place_by_id(database, fact.place) or add_place(
            database, txn, fact.place
        )
        if place is None:
            raise ValidationError(_("The incoming event place could not be resolved."))
        event.set_place_handle(place.handle)
    if "description" in fields:
        event.set_description(fact.value or "")
    if creating:
        database.add_event(event, txn)
    else:
        database.commit_event(event, txn)
    return event


def cached_places() -> Iterator[Any]:
    """Visit cached place objects whose native handles can change during import."""
    yield from deserializer.PlaceDescription._index.values()
    for cls in (
        deserializer.Person,
        deserializer.Relationship,
        deserializer.ChildAndParentsRelationship,
    ):
        for record in cls._index.values():
            for fact in getattr(record, "facts", ()) or ():
                if fact.place:
                    yield fact.place


# -------------------------------------------------------------------------
# ImportCacheSnapshot
# -------------------------------------------------------------------------
class ImportCacheSnapshot:
    """Restore native handles that the database transaction cannot roll back."""

    def __init__(self, database: Any) -> None:
        """Save mapping identities as well as their contents before mutation."""
        self.database = database
        self.generation = lifecycle.generation
        self.mappings = []
        for owner in (fs_utils, fs_index):
            for name in ("FS_INDEX_PEOPLE", "FS_INDEX_PLACES"):
                mapping = getattr(owner, name)
                self.mappings.append((owner, name, mapping, dict(mapping)))
        self.database_caches = {
            name: deepcopy(getattr(database, name, None))
            for name in (
                "_grampsfs_repo_by_name_cache",
                "_grampsfs_source_by_title_cache",
            )
        }
        self.places = {
            id(place): (
                place,
                hasattr(place, "_handle"),
                getattr(place, "_handle", None),
            )
            for place in cached_places()
        }

    def restore(self) -> None:
        """Drop aborted handles, including ones cached on newly fetched places."""
        if self.generation != lifecycle.generation:
            # An account/tree reset supersedes the snapshot. Restoring its old
            # handle maps would undo the privacy boundary instead of the import.
            lifecycle.invalidate()
            return
        for owner, name, mapping, values in self.mappings:
            mapping.clear()
            mapping.update(values)
            setattr(owner, name, mapping)
        for name, cached_value in self.database_caches.items():
            if cached_value is None:
                if hasattr(self.database, name):
                    delattr(self.database, name)
            else:
                setattr(self.database, name, cached_value)
        for place in cached_places():
            if id(place) not in self.places and hasattr(place, "_handle"):
                delattr(place, "_handle")
        for place, existed, handle in self.places.values():
            if existed:
                place._handle = handle
            elif hasattr(place, "_handle"):
                delattr(place, "_handle")
