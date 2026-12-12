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
"""Stage relative profiles and relationship assertions in one native review."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.fs import lifecycle, tree, utils
from gramps.gen.fs.constants import GEDCOMX_TO_GRAMPS_PLACES
from gramps.gen.fs.fs_import import deserializer
from gramps.gen.fs.fs_import.media import MediaBatch, ReviewedFile
from gramps.gen.fs.fs_import.names import add_name
from gramps.gen.fs.fs_import.notes import add_note
from gramps.gen.fs.fs_import.places import get_place_by_id
from gramps.gen.fs.fs_import.sources import add_source
from gramps.gen.fs.fs_import.review import (
    ImportCacheSnapshot,
    ReviewedRelationshipImporter,
    apply_event_fields,
    fact_type,
    parent_relationship_type,
    parent_assertion_attribute,
    provider_review_state,
    relationship_identity,
    reviewed_place_names,
    review_value,
)
from gramps.gen.fs.hints import (
    incoming_record,
    local_record,
    review_history,
    save_local_receipt,
    transaction_receipt,
    require_review_open,
)
from gramps.gen.fs.policy import mark_transaction_origin
from gramps.gen.lib import (
    Attribute,
    EventRef,
    EventRoleType,
    EventType,
    Family,
    Name,
    Person,
    Place,
    PlaceRef,
    PlaceType,
    Url,
    UrlType,
)
from gramps.gen.types import PersonHandle
from gramps.gui.dialog import WarningDialog
from gramps.gui.hintscreening import HintReview, label
from gramps.gui.fs.sourceinspector import SourceInspector
from gramps.gui.fs.sourceselection import LocalFiles

_ = glocale.translation.gettext


def reference_id(value: Any) -> str:
    """Read an identifier without treating a missing participant as a person."""
    return getattr(value, "resourceId", "") or ""


def place_identifier(value: Any) -> str:
    """Retain an explicit place identifier or the provider's unnormalised text."""
    return (
        value.id
        or (value.description or "").removeprefix("#")
        or "text:" + (value.original or "")
    )


# -------------------------------------------------------------------------
# ProfileChoice
# -------------------------------------------------------------------------
@dataclass
class ProfileChoice:
    """One explicit incoming value; a group selection only changes these flags."""

    kind: str
    value: Any
    caption: str
    selected: bool = False
    fields: set[str] = field(default_factory=set)
    owner_kind: str = ""
    owner: Any = None
    parent_id: str = ""
    files: list[ReviewedFile] = field(default_factory=list)


# -------------------------------------------------------------------------
# RelationshipChoice
# -------------------------------------------------------------------------
@dataclass
class RelationshipChoice:
    """Retain distinct provider relationships, including alternate parent sets."""

    kind: str
    value: Any
    selected: bool = False
    parents: set[str] = field(default_factory=set)
    fields: list[ProfileChoice] = field(default_factory=list)
    local: Any = None

    def participants(self) -> set[str]:
        """Return exactly the identities admitted by this checked relationship."""
        if self.kind == "couple":
            return {reference_id(self.value.person1), reference_id(self.value.person2)}
        return {reference_id(self.value.child), *self.parents}


# -------------------------------------------------------------------------
# RelativeImport
# -------------------------------------------------------------------------
class RelativeImport:
    """Own an immutable retrieval context and a single local import transaction."""

    def __init__(
        self, dbstate: Any, person: Person | None, session: Any, *, fsid: str = ""
    ) -> None:
        """Capture the saved focal record before any provider retrieval."""
        lifecycle.watch_database(dbstate)
        lifecycle.bind_context(session, dbstate.db)
        self.dbstate, self.database, self.session = dbstate, dbstate.db, session
        self.root = deepcopy(person)
        self.fsid = utils.get_fsftid(person) if person else fsid
        self.review_root = person is None
        self.selected_people: set[str] = set()
        self.revision = self.database.has_changed
        self.generation = lifecycle.generation
        self.epoch = getattr(session, "authorization_epoch", 0)
        self.profiles: dict[str, Any] = {}
        self.choices: dict[str, list[ProfileChoice]] = {}
        self.relationships: list[RelationshipChoice] = []
        self.relationship_states: dict[tuple[str, str], Any] = {}
        self.locals: dict[str, Person | None] = {}
        self.matched_people: dict[str, PersonHandle] = {}
        self.unmatched_choices: dict[str, list[ProfileChoice]] = {}
        self.protect_existing = False
        self.provider: dict[str, Any] = {}
        self.sources: dict[str, Any] = {}
        self.places: dict[str, dict[str, Any]] = {}
        self.local_places: dict[str, Any] = {}
        self.records: dict[tuple[str, Any], Any] = {}
        self.media_batch: MediaBatch | None = None
        if person:
            self.capture("Person", person)
        self.validate()

    def capture(self, kind: str, record: Any) -> None:
        """Capture local values that review or application will rely upon."""
        self.records[kind, record.handle] = deepcopy(record.serialize())

    def select_match(self, identifier: str, handle: PersonHandle | None) -> None:
        """Stage an explicit existing-person link without changing any record."""
        self.validate()
        if identifier not in self.profiles or (
            self.locals[identifier] is not None
            and identifier not in self.matched_people
        ):
            raise ValidationError(
                _("This incoming person already has a local provider link.")
            )
        try:
            local = self.database.get_person_from_handle(handle) if handle else None
        except HandleError as error:
            raise ValidationError(
                _("The selected person is no longer available.")
            ) from error
        if handle and (
            local is None
            or utils.get_fsftid(local)
            or any(
                person and person.handle == handle
                for key, person in self.locals.items()
                if key != identifier
            )
        ):
            raise ValidationError(
                _("Choose a person without another provider link or incoming match.")
            )
        previous_local = self.locals[identifier]
        previous_match = self.matched_people.get(identifier)
        previous_choices = self.choices[identifier]
        previous_records = self.records.copy()
        previous_families = [choice.local for choice in self.relationships]
        self.unmatched_choices.setdefault(identifier, self.choices[identifier])
        previous_selections = [
            choice.selected for choice in self.unmatched_choices[identifier]
        ]
        if local:
            self.capture("Person", local)
            for kind, handles in (
                ("Event", [ref.ref for ref in local.get_event_ref_list()]),
                (
                    "Family",
                    local.get_family_handle_list()
                    + local.get_parent_family_handle_list(),
                ),
            ):
                for record_handle in handles:
                    self.capture(
                        kind,
                        self.database.method("get_%s_from_handle", kind)(record_handle),
                    )
            self.matched_people[identifier] = local.handle
        else:
            self.matched_people.pop(identifier, None)
        self.locals[identifier] = local
        self.selected_people.discard(identifier)
        self.choices[identifier] = (
            []
            if local and self.protect_existing
            else self.unmatched_choices[identifier]
        )
        # Changing the destination must never carry decisions from the old person.
        for choice in self.unmatched_choices[identifier]:
            choice.selected = False
        try:
            self.refresh_families()
        except ValidationError:
            self.locals[identifier] = previous_local
            self.choices[identifier] = previous_choices
            self.records = previous_records
            if previous_match:
                self.matched_people[identifier] = previous_match
            else:
                self.matched_people.pop(identifier, None)
            for choice, selected in zip(
                self.unmatched_choices[identifier], previous_selections
            ):
                choice.selected = selected
            for relationship, family in zip(self.relationships, previous_families):
                relationship.local = family
            raise

    def match_candidates(self, identifier: str, query: str) -> list[Person]:
        """Find up to twenty unlinked records by name or ID, without asserting identity."""
        self.validate()
        words = query.casefold().split()
        if not words:
            return []
        unavailable = {
            person.handle
            for key, person in self.locals.items()
            if key != identifier and person
        }
        candidates: list[Person] = []
        for handle in self.database.get_person_handles():
            if handle in unavailable:
                continue
            person = self.database.get_person_from_handle(handle)
            if utils.get_fsftid(person):
                continue
            text = " ".join(
                [
                    person.gramps_id,
                    *(
                        name.get_regular_name()
                        for name in [
                            person.get_primary_name(),
                            *person.get_alternate_names(),
                        ]
                    ),
                ]
            ).casefold()
            if all(word in text for word in words):
                candidates.append(person)
                if len(candidates) == 20:
                    break
        return candidates

    def refresh_families(self) -> None:
        """Refresh displayed couple targets after changing a staged person match."""
        for choice in self.relationships:
            if choice.kind != "couple":
                continue
            pair = {
                reference_id(choice.value.person1),
                reference_id(choice.value.person2),
            }
            local = {
                person.handle
                for identifier in pair
                if (person := self.locals.get(identifier))
            }
            matches = []
            for handle in self.database.get_family_handles():
                family = self.database.get_family_from_handle(handle)
                if utils.get_fsftid(family) == choice.value.id or (
                    len(local) == 2
                    and local
                    == {family.get_father_handle(), family.get_mother_handle()}
                ):
                    matches.append(family)
            if len(matches) > 1:
                raise ValidationError(
                    _("More than one local family matches this relationship.")
                )
            choice.local = matches[0] if matches else None
            if choice.local:
                self.capture("Family", choice.local)
                for reference in choice.local.get_event_ref_list():
                    self.capture(
                        "Event", self.database.get_event_from_handle(reference.ref)
                    )

    def validate(self, *, applying: bool = False) -> None:
        """Reject stale tree/account/profile decisions, including nested UI changes."""
        lifecycle.check_connection(self.session)
        if (
            self.dbstate.db is not self.database
            or not self.database.is_open()
            or self.database.readonly
            or tree._fs_session is not self.session
            or self.session is None
            or not self.session.logged
            or getattr(self.session, "authorization_epoch", 0) != self.epoch
            or lifecycle.generation != self.generation
            or not config.get("familysearch.enable")
            or (not applying and self.database.has_changed != self.revision)
        ):
            raise ValidationError(
                _("The tree or account changed. Reopen relative review.")
            )
        if not applying:
            for (kind, handle), snapshot in self.records.items():
                current = self.database.method("get_%s_from_handle", kind)(handle)
                if current is None or current.serialize() != snapshot:
                    raise ValidationError(
                        _("A local record changed. Reopen relative review.")
                    )
        for identifier, snapshot in self.provider.items():
            if (
                provider_review_state(deserializer.Person.index.get(identifier))
                != snapshot
            ):
                raise ValidationError(
                    _("An incoming profile changed. Reopen relative review.")
                )
        for identifier, snapshot in self.sources.items():
            if (
                review_value(deserializer.SourceDescription._index.get(identifier))
                != snapshot
            ):
                raise ValidationError(
                    _("An incoming source changed. Reopen relative review.")
                )
        for (kind, identifier), snapshot in self.relationship_states.items():
            cls = (
                deserializer.Relationship
                if kind == "couple"
                else deserializer.ChildAndParentsRelationship
            )
            if review_value(cls._index.get(identifier)) != snapshot:
                raise ValidationError(
                    _("An incoming relationship changed. Reopen relative review.")
                )

    def retrieved_relationships(self, payload: dict[str, Any]) -> list[tuple[str, Any]]:
        """Parse complete relationship values without merging obsolete cached facts."""
        result: list[tuple[str, Any]] = []
        for key, kind, cls in (
            ("relationships", "couple", deserializer.Relationship),
            (
                "childAndParentsRelationships",
                "child",
                deserializer.ChildAndParentsRelationship,
            ),
        ):
            for raw in payload.get(key, []):
                value = cls()
                deserializer.parse(value, raw)
                if value.id:
                    previous = self.relationship_states.get((kind, value.id))
                    if previous is not None and previous != review_value(value):
                        raise ValidationError(
                            _(
                                "A relationship changed during retrieval. Reopen relative review."
                            )
                        )
                    if isinstance(value, deserializer.Relationship):
                        deserializer.Relationship._index[value.id] = value
                    else:
                        deserializer.ChildAndParentsRelationship._index[value.id] = (
                            value
                        )
                result.append((kind, value))
        return result

    def prepare(self, kind: str, fetch: Callable[[str], dict[str, Any]]) -> None:
        """Retrieve before review and keep each returned relationship identifiable."""
        payload = fetch(f"/platform/tree/persons/{self.fsid}/{kind}")
        self.validate()
        retrieved = self.retrieved_relationships(payload)
        identifiers: set[str] = set()
        for relationship in sorted(
            (value for kind, value in retrieved if kind == "child"),
            key=lambda item: item.id or "",
        ):
            parents = {
                reference_id(relationship.parent1),
                reference_id(relationship.parent2),
            } - {""}
            child = reference_id(relationship.child)
            if not child or child in parents:
                continue
            if (kind == "parents" and child == self.fsid) or (
                kind in {"children", "spouses"} and self.fsid in parents
            ):
                self.relationships.append(
                    RelationshipChoice(
                        "child", deepcopy(relationship), parents={self.fsid} & parents
                    )
                )
                identifiers.update(parents | {child})
        if kind == "spouses":
            for couple in sorted(
                (value for kind, value in retrieved if kind == "couple"),
                key=lambda item: item.id or "",
            ):
                pair = {
                    reference_id(couple.person1),
                    reference_id(couple.person2),
                } - {""}
                if (
                    couple.type == "http://gedcomx.org/Couple"
                    and len(pair) == 2
                    and self.fsid in pair
                ):
                    self.relationships.append(
                        RelationshipChoice("couple", deepcopy(couple))
                    )
                    identifiers.update(pair)
        self.relationship_states = {
            (choice.kind, choice.value.id): review_value(choice.value)
            for choice in self.relationships
            if choice.value.id
        }
        for identifier in sorted(identifiers - {self.fsid}):
            payload = fetch("/platform/tree/persons/" + quote(identifier, safe=""))
            self.validate()
            profiles = [
                item
                for item in payload.get("persons", [])
                if item.get("id") == identifier
            ]
            if len(profiles) != 1:
                raise ValidationError(
                    _("A relative's complete profile could not be retrieved.")
                )
            self.retrieved_relationships(payload)
            incoming = deserializer.Person()
            deserializer.parse(incoming, profiles[0])
            deserializer.Person.index[identifier] = incoming
        for choice in self.relationships:
            # The fetched profile is fresh, so rebuild its reviewed relationship
            # context from the exact separately captured relationship assertions.
            choice.value.postjson({})
        retrieved_sources: set[str] = set()
        for incoming in [
            *(
                deserializer.Person.index[identifier]
                for identifier in identifiers - {self.fsid}
            ),
            *(choice.value for choice in self.relationships),
        ]:
            sources = {
                reference.descriptionId
                for owner in [
                    incoming,
                    *getattr(incoming, "names", set()),
                    *getattr(incoming, "facts", set()),
                    *getattr(incoming, "parent1Facts", set()),
                    *getattr(incoming, "parent2Facts", set()),
                ]
                for reference in owner.sources
                if reference.descriptionId
            }
            for source_id in sorted(sources):
                if source_id not in retrieved_sources:
                    payload = fetch(
                        "/platform/sources/descriptions/" + quote(source_id, safe="")
                    )
                    self.validate()
                    self.retrieved_relationships(payload)
                    descriptions = [
                        item
                        for item in payload.get("sourceDescriptions", [])
                        if item.get("id") == source_id
                    ]
                    deserializer.SourceDescription._index.pop(source_id, None)
                    if len(descriptions) == 1:
                        description = deserializer.SourceDescription()
                        deserializer.parse(description, descriptions[0])
                        deserializer.SourceDescription._index[source_id] = description
                    retrieved_sources.add(source_id)
            for fact in [
                *getattr(incoming, "facts", set()),
                *getattr(incoming, "parent1Facts", set()),
                *getattr(incoming, "parent2Facts", set()),
            ]:
                if fact.place:
                    self.prepare_place(fact.place, fetch, set())
        self.freeze(identifiers)

    def prepare_place(
        self, reference: Any, fetch: Callable[[str], dict[str, Any]], visiting: set[str]
    ) -> None:
        """Retrieve a selected place's possible dependencies before the review opens."""
        identifier = place_identifier(reference)
        if identifier in self.places or identifier in self.local_places:
            return
        if identifier in visiting or len(visiting) >= 100:
            raise ValidationError(
                _("The incoming place hierarchy contains a cycle or is too deep.")
            )
        existing = get_place_by_id(self.database, deepcopy(reference))
        if existing:
            self.local_places[identifier] = existing.handle
            self.capture("Place", existing)
            return
        if identifier.startswith("text:"):
            self.places[identifier] = {
                "display": {"name": reference.original},
                "id": "",
            }
            return
        visiting = visiting | {identifier}
        payload = fetch("/platform/places/description/" + quote(identifier, safe=""))
        self.validate()
        descriptions = payload.get("places", [])
        description = next(
            (item for item in descriptions if item.get("id") == identifier), None
        )
        if description is None:
            # A redirect or ambiguous reply cannot substitute an unreviewed place.
            raise ValidationError(
                _("A relative's place details could not be retrieved.")
            )
        parent_id = (description.get("jurisdiction") or {}).get("resourceId")
        if parent_id:
            parent = deserializer.PlaceReference()
            parent.id = parent_id
            self.prepare_place(parent, fetch, visiting)
        self.places[identifier] = deepcopy(description)

    def apply_place(self, reference: Any, txn: Any, created: dict[str, Any]) -> Any:
        """Create only reviewed place content, without a network request during Apply."""
        identifier = place_identifier(reference)
        if identifier in self.local_places:
            return self.local_places[identifier]
        if identifier in created:
            return created[identifier]
        data = self.places.get(identifier)
        if data is None:
            raise ValidationError(
                _("The selected place was not retrieved for this review.")
            )
        name = (data.get("display") or {}).get("name") or reference.original
        if not name:
            raise ValidationError(_("The selected place has no reviewed name."))
        place = Place()
        names = reviewed_place_names(data, name)
        place.set_name(names[0])
        place.set_alternative_names(names[1:])
        place.set_title(name)
        place.set_type(
            GEDCOMX_TO_GRAMPS_PLACES.get(data.get("type") or "", PlaceType.UNKNOWN)
        )
        if data.get("latitude") is not None:
            place.set_latitude(str(data["latitude"]))
        if data.get("longitude") is not None:
            place.set_longitude(str(data["longitude"]))
        if data.get("id"):
            url = Url()
            url.set_path(
                "https://api.familysearch.org/platform/places/description/"
                + quote(data["id"], safe="")
            )
            url.set_type(UrlType("FamilySearch"))
            place.add_url(url)
        parent_id = (data.get("jurisdiction") or {}).get("resourceId")
        if parent_id:
            parent = deserializer.PlaceReference()
            parent.id = parent_id
            link = PlaceRef()
            link.ref = self.apply_place(parent, txn, created)
            link.set_date_object(deepcopy(names[0].get_date_object()))
            place.add_placeref(link)
        self.database.add_place(place, txn)
        created[identifier] = place.handle
        return place.handle

    def place_caption(self, reference: Any) -> str:
        """Show exactly the new place metadata accepted with a place field."""
        if reference is None:
            return ""
        identifier = place_identifier(reference)
        if identifier in self.local_places:
            place = self.database.get_place_from_handle(self.local_places[identifier])
            return _("%(place)s · use existing place unchanged") % {
                "place": place.get_name().get_value()
            }
        data = self.places.get(identifier)
        if data is None:
            return reference.original or identifier
        names = reviewed_place_names(data, reference.original or "")
        lines = [
            name.get_value()
            + (" [" + name.get_language() + "]" if name.get_language() else "")
            for name in names
        ]
        if names and not names[0].get_date_object().is_empty():
            lines.append(
                _("Period: %s") % date_displayer.display(names[0].get_date_object())
            )
        parent_id = (data.get("jurisdiction") or {}).get("resourceId")
        if parent_id:
            parent = deserializer.PlaceReference()
            parent.id = parent_id
            lines.append(_("Within: %s") % self.place_caption(parent))
        if data.get("latitude") is not None or data.get("longitude") is not None:
            lines.append(
                _("Coordinates: %(latitude)s, %(longitude)s")
                % {
                    "latitude": data.get("latitude", ""),
                    "longitude": data.get("longitude", ""),
                }
            )
        return "\n".join(lines)

    def freeze(self, identifiers: set[str]) -> None:
        """Freeze retrieved content and resolve duplicates without trusting handle caches."""
        self.validate()
        local_index: dict[str, list[Person]] = {}
        for handle in self.database.get_person_handles():
            person = self.database.get_person_from_handle(handle)
            identifier = utils.get_fsftid(person)
            if identifier in identifiers:
                local_index.setdefault(identifier, []).append(person)
        for identifier in sorted(identifiers):
            matches = local_index.get(identifier, [])
            if len(matches) > 1:
                raise ValidationError(
                    _("More than one local person has this provider ID: %s")
                    % identifier
                )
            local = matches[0] if matches else None
            self.locals[identifier] = local
            if local:
                self.capture("Person", local)
                for record_kind, handles in (
                    (
                        "Family",
                        local.get_family_handle_list()
                        + local.get_parent_family_handle_list(),
                    ),
                    ("Event", [ref.ref for ref in local.get_event_ref_list()]),
                ):
                    for handle in handles:
                        record = self.database.method(
                            "get_%s_from_handle", record_kind
                        )(handle)
                        if record:
                            self.capture(record_kind, record)
            if identifier == self.fsid and not self.review_root:
                continue
            incoming = deserializer.Person.index.get(identifier)
            if incoming is None:
                raise ValidationError(_("An incoming relative is unavailable."))
            self.profiles[identifier] = deepcopy(incoming)
            self.provider[identifier] = provider_review_state(incoming)
            self.choices[identifier] = self.profile_choices(incoming)
        for relationship in self.relationships:
            relationship.fields = self.profile_choices(relationship.value)
            if relationship.kind == "child":
                for key in ("parent1", "parent2"):
                    parent_id = reference_id(getattr(relationship.value, key))
                    if not parent_id:
                        continue
                    # Reuse the field/evidence controls, but keep assertion ownership
                    # separate from person events and the other parent's evidence.
                    owner = deserializer.Person()
                    owner.facts = getattr(relationship.value, key + "Facts")
                    for choice in self.profile_choices(owner, parent_assertions=True):
                        choice.parent_id = parent_id
                        choice.caption = _("Parent %(parent)s · %(detail)s") % {
                            "parent": parent_id,
                            "detail": choice.caption,
                        }
                        if choice.kind == "fact":
                            choice.kind = "parent_fact"
                            if choice.fields == {"type"}:
                                choice.caption = _(
                                    "Parent %(parent)s · Relationship type: %(type)s"
                                ) % {
                                    "parent": parent_id,
                                    "type": str(
                                        parent_relationship_type([choice.value])
                                    ),
                                }
                        if choice.owner_kind == "fact":
                            choice.owner_kind = "parent_fact"
                        relationship.fields.append(choice)
        self.refresh_families()

    def profile_choices(
        self, incoming: Any, *, parent_assertions: bool = False
    ) -> list[ProfileChoice]:
        """Build independent fields and nested evidence for a person or couple."""
        choices: list[ProfileChoice] = []
        for name in sorted(
            getattr(incoming, "names", set()),
            key=lambda item: (
                not item.preferred,
                item.id or "",
                item.akSurname(),
                item.akGiven(),
            ),
        ):
            choices.append(
                ProfileChoice(
                    "name",
                    deepcopy(name),
                    _("Name: %s")
                    % " ".join(filter(None, (name.akGiven(), name.akSurname()))),
                )
            )
        if getattr(incoming, "gender", None):
            choices.append(
                ProfileChoice(
                    "gender",
                    deepcopy(incoming.gender),
                    _("Gender: %s")
                    % {
                        "http://gedcomx.org/Male": _("Male"),
                        "http://gedcomx.org/Female": _("Female"),
                    }.get(incoming.gender.type, _("Unknown")),
                )
            )
        for fact in sorted(
            getattr(incoming, "facts", set()),
            key=lambda item: (item.type, item.id or "", repr(review_value(item))),
        ):
            fact_label = (
                str(parent_relationship_type([fact]))
                if parent_assertions
                else str(EventType(fact_type(fact)))
            )
            for key, text in (
                ("type", fact_label),
                (
                    "date",
                    getattr(fact.date, "original", "")
                    or str(getattr(fact.date, "formal", "") or ""),
                ),
                ("place", self.place_caption(fact.place)),
                ("description", fact.value),
            ):
                if text:
                    caption = {
                        "type": (
                            _("Parent assertion") if parent_assertions else _("Event")
                        ),
                        "date": _("Date"),
                        "place": _("Place"),
                        "description": _("Description"),
                    }[key]
                    choices.append(
                        ProfileChoice(
                            "fact",
                            deepcopy(fact),
                            fact_label + " · " + caption + ": " + text,
                            fields={key},
                        )
                    )
        for note in sorted(
            incoming.notes,
            key=lambda item: (item.id or "", item.subject or "", item.text or ""),
        ):
            choices.append(
                ProfileChoice(
                    "note",
                    deepcopy(note),
                    _("Note: %(subject)s\n%(text)s")
                    % {"subject": note.subject or "", "text": note.text or ""},
                )
            )
        for source in sorted(
            incoming.sources, key=lambda item: item.descriptionId or ""
        ):
            identifier_source = source.descriptionId
            description = deserializer.SourceDescription._index.get(identifier_source)
            self.sources[identifier_source] = review_value(description)
            title = (
                "; ".join(sorted(item.value for item in description.titles))
                if description
                else _("Source details unavailable")
            )
            choices.append(
                ProfileChoice(
                    "source",
                    identifier_source,
                    _("Source: %(title)s [%(id)s]")
                    % {"title": title, "id": identifier_source},
                )
            )
        owners: Any
        for owner_kind, owners in (
            ("name", getattr(incoming, "names", set())),
            ("fact", getattr(incoming, "facts", set())),
        ):
            for owner in sorted(owners, key=lambda item: repr(review_value(item))):
                owner_label = (
                    " ".join(filter(None, (owner.akGiven(), owner.akSurname())))
                    if isinstance(owner, deserializer.Name)
                    else (
                        str(parent_relationship_type([owner]))
                        if parent_assertions
                        else str(EventType(fact_type(owner)))
                    )
                )
                for note in sorted(
                    owner.notes, key=lambda item: repr(review_value(item))
                ):
                    choices.append(
                        ProfileChoice(
                            "note",
                            deepcopy(note),
                            _("%(owner)s · Note: %(text)s")
                            % {"owner": owner_label, "text": note.text or ""},
                            owner_kind=owner_kind,
                            owner=deepcopy(owner),
                        )
                    )
                for source in sorted(
                    owner.sources, key=lambda item: item.descriptionId or ""
                ):
                    source_id = source.descriptionId
                    self.sources[source_id] = review_value(
                        deserializer.SourceDescription._index.get(source_id)
                    )
                    choices.append(
                        ProfileChoice(
                            "source",
                            source_id,
                            _("%(owner)s · Source: %(id)s")
                            % {"owner": owner_label, "id": source_id},
                            owner_kind=owner_kind,
                            owner=deepcopy(owner),
                        )
                    )
        return choices

    def admitted(self) -> set[str]:
        """Combine checked relationships and explicit profile choices only."""
        identifiers = set() if self.review_root else {self.fsid}
        identifiers.update(self.selected_people)
        identifiers.update(self.matched_people)
        for relationship in self.relationships:
            if relationship.selected:
                if relationship.kind == "child" and not relationship.parents:
                    raise ValidationError(
                        _("Choose at least one parent for the selected relationship.")
                    )
                identifiers.update(relationship.participants())
        identifiers.update(
            identifier
            for identifier, choices in self.choices.items()
            if any(choice.selected for choice in choices)
        )
        for relationship in self.relationships:
            if not relationship.selected and any(
                choice.selected for choice in relationship.fields
            ):
                raise ValidationError(
                    _("Select the relationship that this evidence belongs to.")
                )
            if any(
                choice.selected
                and choice.parent_id
                and choice.parent_id not in relationship.parents
                for choice in relationship.fields
            ):
                raise ValidationError(
                    _("Select the parent that this assertion belongs to.")
                )
        for choices in [
            *self.choices.values(),
            *(r.fields for r in self.relationships),
        ]:
            for choice in choices:
                if (
                    choice.selected
                    and choice.owner_kind
                    and not any(
                        candidate.selected
                        and candidate.kind == choice.owner_kind
                        and candidate.parent_id == choice.parent_id
                        and review_value(candidate.value) == review_value(choice.owner)
                        for candidate in choices
                    )
                ):
                    raise ValidationError(
                        _(
                            "Select the name, event or parent assertion fields that this evidence belongs to."
                        )
                    )
        baseline = set() if self.review_root else {self.fsid}
        if (
            self.review_root
            and self.fsid in identifiers
            and self.locals.get(self.fsid) is None
            and self.fsid not in self.selected_people
        ):
            raise ValidationError(
                _(
                    "Review local matches, then explicitly choose to create the new starting person."
                )
            )
        if "" in identifiers or identifiers - baseline - self.profiles.keys():
            raise ValidationError(_("A selected participant is unavailable."))
        return identifiers

    def apply(self) -> int:
        """Commit every checked value and relationship together, or roll back all."""
        self.validate()
        identifiers = self.admitted()
        for identifier in identifiers:
            local = self.locals.get(identifier)
            require_review_open(
                self.database, self.session, identifier, local.handle if local else ""
            )
        baseline = set() if self.review_root else {self.fsid}
        if not identifiers - baseline:
            return 0
        database = self.database
        receipt_history = review_history(database, self.session)
        caches = ImportCacheSnapshot(database)
        receipt_items: list[dict[str, str]] = []
        root_handle = self.root.handle if self.root else ""
        applied_handles: dict[str, PersonHandle] = {}
        try:
            if database.transaction is not None:
                raise ValidationError(_("Finish the open edit before importing."))
            fields = [
                field
                for identifier in identifiers - baseline
                for field in self.choices[identifier]
            ]
            fields.extend(
                field
                for relationship in self.relationships
                if relationship.selected
                for field in relationship.fields
            )
            files = [item for field in fields if field.selected for item in field.files]
            with (
                MediaBatch(database, files) as media,
                DbTxn(_("Import reviewed FamilySearch records"), database) as txn,
            ):
                self.media_batch = media
                for identifier, matched_handle in self.matched_people.items():
                    person = database.get_person_from_handle(matched_handle)
                    if person is None or utils.get_fsftid(person):
                        raise ValidationError(
                            _("The selected local match changed. Reopen review.")
                        )
                    attribute = Attribute()
                    attribute.set_type("_FSFTID")
                    attribute.set_value(identifier)
                    person.add_attribute(attribute)
                    database.commit_person(person, txn)
                    utils.FS_INDEX_PEOPLE[identifier] = matched_handle
                participants = {
                    identifier: relationship_identity(self.profiles[identifier])
                    for identifier in identifiers - baseline
                }
                if baseline:
                    root = deserializer.Person()
                    root.id = self.fsid
                    participants[self.fsid] = root
                importer = ReviewedRelationshipImporter(self.dbstate, txn, participants)
                created_places: dict[str, Any] = {}
                for identifier in sorted(identifiers):
                    handle = importer._ensure_imported_person_handle(identifier)
                    if not handle:
                        raise ValidationError(
                            _("A selected participant could not be imported.")
                        )
                    applied_handles[identifier] = handle
                    if identifier == self.fsid:
                        root_handle = handle
                    if identifier in baseline:
                        continue
                    person = database.get_person_from_handle(handle)
                    self.apply_profile(
                        person, self.choices[identifier], txn, created_places
                    )
                    database.commit_person(person, txn)
                for choice in self.relationships:
                    if not choice.selected:
                        continue
                    if choice.kind == "couple":
                        family = importer.add_family(choice.value)
                        if (
                            choice.local is not None
                            and family.handle != choice.local.handle
                        ):
                            raise ValidationError(
                                _(
                                    "The couple does not resolve to the family shown in this review. Check its participants and parent slots in the Family editor."
                                )
                            )
                        self.apply_profile(family, choice.fields, txn, created_places)
                        database.commit_family(family, txn)
                    else:
                        selected = deepcopy(choice.value)
                        for key in ("parent1", "parent2"):
                            if (
                                reference_id(getattr(selected, key))
                                not in choice.parents
                            ):
                                setattr(selected, key, None)
                        family, _child_reference = importer.add_child(selected)
                        self.apply_parent_fields(family, choice, txn, created_places)
                        database.commit_family(family, txn)
                self.validate(applying=True)
                mark_transaction_origin(database, txn)
                receipt_items = transaction_receipt(txn)
        except Exception:
            caches.restore()
            save_local_receipt(
                database,
                self.session,
                self.fsid,
                self.root.handle if self.root else "",
                "failed",
                [],
                history=receipt_history,
            )
            raise
        finally:
            self.media_batch = None
        receipt_error = save_local_receipt(
            database,
            self.session,
            self.fsid,
            root_handle,
            "applied",
            receipt_items,
            history=receipt_history,
        )
        for identifier in identifiers - {self.fsid}:
            item_error = save_local_receipt(
                database,
                self.session,
                identifier,
                applied_handles[identifier],
                "applied",
                receipt_items,
                history=receipt_history,
            )
            receipt_error = receipt_error or item_error
        for identifier in identifiers:
            if self.locals.get(identifier) is None or identifier in self.matched_people:
                item_error = save_local_receipt(
                    database,
                    self.session,
                    identifier,
                    "",
                    "applied",
                    receipt_items,
                    history=receipt_history,
                )
                receipt_error = receipt_error or item_error
        if receipt_error:
            WarningDialog(receipt_error)
        return len(identifiers - baseline)

    def apply_parent_fields(
        self,
        family: Family,
        choice: RelationshipChoice,
        txn: Any,
        created_places: dict[str, Any],
    ) -> None:
        """Keep provider IDs and evidence in exact relationship/assertion attributes."""
        for parent_id in sorted(choice.parents):
            parent_assertion_attribute(family, choice.value, {parent_id})
        direct = [item for item in choice.fields if not item.parent_id]
        if any(item.selected for item in direct):
            relationship = parent_assertion_attribute(
                family, choice.value, choice.parents
            )
            self.apply_profile(relationship, direct, txn, created_places)
        groups: dict[Any, list[ProfileChoice]] = {}
        for item in choice.fields:
            if item.selected and item.parent_id:
                fact = item.value if item.kind == "parent_fact" else item.owner
                groups.setdefault((item.parent_id, review_value(fact)), []).append(item)
        for (parent_id, _snapshot), fields in groups.items():
            fact = next(item.value for item in fields if item.kind == "parent_fact")
            attribute = parent_assertion_attribute(
                family, choice.value, {parent_id}, fact
            )
            selected = set().union(
                *(item.fields for item in fields if item.kind == "parent_fact")
            )
            detail = [
                _(
                    "Child: %(child)s · Parent: %(parent)s · Relationship: %(relationship)s"
                )
                % {
                    "child": reference_id(choice.value.child),
                    "parent": parent_id,
                    "relationship": choice.value.id,
                }
            ]
            for key, text in (
                ("type", str(parent_relationship_type([fact]))),
                (
                    "date",
                    getattr(fact.date, "original", "")
                    or str(getattr(fact.date, "formal", "") or ""),
                ),
                ("place", self.place_caption(fact.place)),
                ("description", fact.value),
            ):
                if key in selected and text:
                    detail.append(
                        {
                            "type": _("Relationship type"),
                            "date": _("Date"),
                            "place": _("Place"),
                            "description": _("Description"),
                        }[key]
                        + ": "
                        + text
                    )
            note = deserializer.Note()
            note.subject = _("FamilySearch parent assertion")
            note.text = "\n".join(detail)
            evidence = [ProfileChoice("note", note, note.text, selected=True)]
            for item in fields:
                if item.kind in {"note", "source"}:
                    detached = deepcopy(item)
                    detached.owner_kind, detached.owner = "", None
                    evidence.append(detached)
            self.apply_profile(attribute, evidence, txn, created_places)

    def apply_profile(
        self,
        person: Any,
        choices: list[ProfileChoice],
        txn: Any,
        created_places: dict[str, Any],
    ) -> None:
        """Apply selected existing/new fields without implicit nested evidence."""
        database = self.database
        facts: dict[Any, tuple[Any, set[str]]] = {}
        owners: dict[Any, Any] = {}
        for choice in choices:
            if not choice.selected:
                continue
            value = deepcopy(choice.value)
            if choice.kind == "name":
                owner_key = ("name", review_value(value))
                value.notes, value.sources = set(), set()
                primary = person.get_primary_name()
                same = [
                    name
                    for name in [primary, *person.get_alternate_names()]
                    if (name.first_name, name.get_surname())
                    == (value.akGiven(), value.akSurname())
                ]
                if same and (not value.preferred or same[0] is primary):
                    owners[owner_key] = same[0]
                    continue
                if (
                    value.preferred
                    and not primary.is_empty()
                    and (primary.first_name, primary.get_surname())
                    != (value.akGiven(), value.akSurname())
                ):
                    person.add_alternate_name(Name(source=primary))
                if value.preferred or not any(
                    (name.first_name, name.get_surname())
                    == (value.akGiven(), value.akSurname())
                    for name in [primary, *person.get_alternate_names()]
                ):
                    add_name(database, txn, value, person)
                owners[owner_key] = (
                    person.get_primary_name()
                    if value.preferred
                    else person.get_alternate_names()[-1]
                )
            elif choice.kind == "gender":
                person.set_gender(
                    {
                        "http://gedcomx.org/Male": Person.MALE,
                        "http://gedcomx.org/Female": Person.FEMALE,
                    }.get(value.type, Person.UNKNOWN)
                )
            elif choice.kind == "fact":
                key = review_value(value)
                facts.setdefault(key, (value, set()))[1].update(choice.fields)
        for fact, fields in facts.values():
            matches = [
                database.get_event_from_handle(ref.ref)
                for ref in person.get_event_ref_list()
                if fact.id
                and utils.get_fsftid(database.get_event_from_handle(ref.ref)) == fact.id
            ]
            if len(matches) > 1:
                raise ValidationError(
                    _("More than one local event has this provider ID.")
                )
            event = matches[0] if matches else None
            if fields - {"place"} or event is None:
                event = apply_event_fields(
                    database, txn, fact, event, fields - {"place"} or {"type"}
                )
            if "place" in fields:
                event.set_place_handle(
                    self.apply_place(fact.place, txn, created_places)
                )
                database.commit_event(event, txn)
            reference = next(
                (ref for ref in person.get_event_ref_list() if ref.ref == event.handle),
                None,
            )
            if reference is None:
                reference = EventRef()
                reference.ref = event.handle
                reference.set_role(
                    EventRoleType.FAMILY
                    if isinstance(person, Family)
                    else EventRoleType.PRIMARY
                )
                person.add_event_ref(reference)
            if isinstance(person, Person) and event.type == EventType.BIRTH:
                person.set_birth_ref(reference)
            elif isinstance(person, Person) and event.type == EventType.DEATH:
                person.set_death_ref(reference)
            owners["fact", review_value(fact)] = event
        for choice in choices:
            if not choice.selected or choice.kind not in {"note", "source"}:
                continue
            owner = (
                owners.get((choice.owner_kind, review_value(choice.owner)))
                if choice.owner_kind
                else person
            )
            if owner is None:
                raise ValidationError(
                    _("The selected evidence has no reviewed destination.")
                )
            if choice.kind == "note":
                note = add_note(
                    database, txn, deepcopy(choice.value), owner.get_note_list()
                )
                if note.handle not in owner.get_note_list():
                    owner.add_note(note.handle)
            else:
                self.attach_source(owner, choice.value, txn, choice.files)
            if choice.owner_kind == "fact":
                database.commit_event(owner, txn)

    def attach_source(
        self,
        owner: Any,
        identifier: str,
        txn: Any,
        files: list[ReviewedFile] | None = None,
    ) -> None:
        """Attach shared citations unchanged, or import available reviewed content."""
        if not self.sources.get(identifier):
            raise ValidationError(_("A selected source is unavailable."))
        database = self.database
        existing = [
            database.get_citation_from_handle(handle)
            for handle in database.get_citation_handles()
            if utils.get_fsftid(database.get_citation_from_handle(handle)) == identifier
        ]
        if existing:
            for citation in existing:
                if citation.handle not in owner.get_citation_list():
                    owner.add_citation(citation.handle)
        else:
            citation = add_source(
                database, txn, identifier, owner, owner.get_citation_list()
            )
            if citation is None:
                raise ValidationError(_("A selected source could not be imported."))
            existing = [citation]
        if files:
            if self.media_batch is None:
                raise ValidationError(_("Review the source files before importing."))
            for citation in existing:
                self.media_batch.attach(citation, files, txn)
                database.commit_citation(citation, txn)


# -------------------------------------------------------------------------
# RelativeReviewDialog
# -------------------------------------------------------------------------
class RelativeReviewDialog(Gtk.Dialog):
    """Show screening, relationship choices and profile fields before one Apply."""

    def __init__(self, plan: RelativeImport, parent: Gtk.Window) -> None:
        """Render staged data without writes or a second acceptance screen."""
        super().__init__(
            title=_("Review incoming records"), transient_for=parent, modal=True
        )
        self.plan = plan
        self.set_default_size(1050, 760)
        self.set_destroy_with_parent(True)
        self.get_style_context().add_class("gramps-managed-window")
        self.get_style_context().add_class("gramps-workspace")
        self.get_style_context().add_class("gramps-review-workspace")
        self.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        apply_button = self.add_button(_("Apply selected"), Gtk.ResponseType.OK)
        apply_button.get_style_context().add_class("suggested-action")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=16)
        heading = label(_("Review incoming records"))
        heading.get_style_context().add_class("gramps-person-name")
        body.pack_start(heading, False, False, 0)
        body.pack_start(
            label(
                _(
                    "Tick the people, relationships and fields to accept. New people use the displayed name and gender. Existing people keep their fields unless you tick replacements. Other facts and evidence require their own ticks. One Undo restores the entire operation."
                )
            ),
            False,
            False,
            0,
        )
        self.status = label("")
        body.pack_start(self.status, False, False, 0)
        self.history = review_history(plan.database, plan.session)
        self.page = 0
        self.page_size = 8
        self.items: list[tuple[str, Any]] = [
            ("person", identifier) for identifier in plan.profiles
        ] + [("relationship", index) for index in range(len(plan.relationships))]
        self.filtered_items = list(self.items)
        navigation = Gtk.Box(spacing=8)
        search = Gtk.SearchEntry()
        search.set_placeholder_text(_("Find a person or relationship"))
        search.connect("search-changed", self.cb_search)
        navigation.pack_start(search, True, True, 0)
        self.previous = Gtk.Button(label=_("Previous"))
        self.previous.connect("clicked", self.cb_page, -1)
        navigation.pack_start(self.previous, False, False, 0)
        self.page_label = label("")
        navigation.pack_start(self.page_label, False, False, 0)
        self.next_page = Gtk.Button(label=_("Next"))
        self.next_page.connect("clicked", self.cb_page, 1)
        navigation.pack_start(self.next_page, False, False, 0)
        body.pack_start(navigation, False, False, 0)
        self.cards = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.pack_start(self.cards, True, True, 0)
        self.render_page()
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(body)
        self.get_content_area().pack_start(scroll, True, True, 0)
        self.subscriptions = [
            plan.dbstate.connect(signal, self.cb_tree_changed)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("destroy", self.cb_destroy)
        self.cb_refresh()

    def relationship_panel(self, choice: RelationshipChoice) -> Gtk.Widget:
        """Render one explicit link and its independently selectable evidence."""
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        panel.get_style_context().add_class("gramps-review-board")
        if choice.kind == "couple":
            text = _("Couple: %(first)s · %(second)s [%(id)s]") % {
                "first": self.person_label(reference_id(choice.value.person1)),
                "second": self.person_label(reference_id(choice.value.person2)),
                "id": choice.value.id,
            }
        else:
            text = _("Parent relationship for %(child)s [%(id)s]") % {
                "child": self.person_label(reference_id(choice.value.child)),
                "id": choice.value.id,
            }
        toggle = Gtk.CheckButton(label=text)
        toggle.get_child().set_line_wrap(True)
        toggle.get_child().set_max_width_chars(60)
        toggle.set_active(choice.selected)
        toggle.connect("toggled", self.cb_relationship, choice)
        panel.pack_start(toggle, False, False, 0)
        if choice.kind == "child":
            panel.pack_start(
                label(
                    _(
                        "Relationship evidence keeps its provider relationship ID. Parent assertion evidence stays with the named parent in the Family record's attributes."
                    )
                ),
                False,
                False,
                0,
            )
            for key in ("parent1", "parent2"):
                identifier = reference_id(getattr(choice.value, key))
                if not identifier or identifier not in self.plan.locals:
                    continue
                relation = str(
                    parent_relationship_type(getattr(choice.value, key + "Facts"))
                )
                check = Gtk.CheckButton(
                    label=_("Parent: %(person)s · %(relation)s")
                    % {
                        "person": self.person_label(identifier),
                        "relation": relation,
                    }
                )
                check.set_margin_start(24)
                check.get_child().set_line_wrap(True)
                check.get_child().set_max_width_chars(60)
                check.set_active(identifier in choice.parents)
                check.set_sensitive(
                    self.plan.review_root or identifier != self.plan.fsid
                )
                check.connect("toggled", self.cb_parent, choice, identifier)
                panel.pack_start(check, False, False, 0)
        if choice.fields:
            self.add_fields(panel, choice, choice.fields)
        if any(field.kind == "source" for field in choice.fields):
            source_details = Gtk.Expander(label=_("Source details and related people"))
            context = deserializer.Person()
            if choice.kind == "couple":
                context._spouses = {choice.value}
            else:
                context._parentsCP = {choice.value}
            inspector = SourceInspector(context)
            inspector.set_size_request(-1, 300)
            source_details.add(inspector)
            panel.pack_start(source_details, False, False, 0)
        return panel

    def profile_panel(self, identifier: str) -> Gtk.Widget:
        """Screen only this person's identity and show the exact import choices."""
        incoming = self.plan.profiles[identifier]
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.get_style_context().add_class("gramps-review-board")
        panel.pack_start(label(self.person_label(identifier)), False, False, 0)
        local = self.plan.locals[identifier]
        if local is None or identifier in self.plan.matched_people:
            panel.pack_start(self.match_panel(identifier), False, False, 0)
        if local is None:
            gender = {
                "http://gedcomx.org/Male": _("Male"),
                "http://gedcomx.org/Female": _("Female"),
            }.get(getattr(incoming.gender, "type", ""), _("Unknown"))
            panel.pack_start(
                label(
                    _("New identity: %(name)s · Gender: %(gender)s")
                    % {"name": self.person_label(identifier), "gender": gender}
                ),
                False,
                False,
                0,
            )
            if self.plan.review_root:
                include = Gtk.CheckButton(
                    label=(
                        _(
                            "I reviewed local matches; create this new person with this name and gender"
                        )
                        if identifier == self.plan.fsid
                        else _("Include this person’s name and gender")
                    )
                )
                include.set_active(identifier in self.plan.selected_people)
                include.connect("toggled", self.cb_identity, identifier)
                panel.pack_start(include, False, False, 0)
        elif not self.plan.choices[identifier]:
            panel.pack_start(
                label(
                    _(
                        "Existing profile kept unchanged by ‘Do not re-import existing people’. Relationships remain separate choices."
                    )
                ),
                False,
                False,
                0,
            )
        panel.pack_start(
            HintReview(
                local_record(self.plan.database, local) if local else None,
                incoming_record(incoming),
                self.history,
            ),
            False,
            False,
            0,
        )
        if local:
            panel.pack_start(
                label(
                    _("In my tree: %s") % local.get_primary_name().get_regular_name()
                ),
                False,
                False,
                0,
            )
        else:
            panel.pack_start(
                label(
                    _(
                        "No local person is linked to this provider ID. Use ‘Match an existing person’ above to check for a duplicate before adding a new relative."
                    )
                ),
                False,
                False,
                0,
            )
        self.add_fields(panel, identifier, self.plan.choices[identifier])
        if any(choice.kind == "source" for choice in self.plan.choices[identifier]):
            source_details = Gtk.Expander(label=_("Source details and related people"))
            inspector = SourceInspector(incoming)
            inspector.set_size_request(-1, 300)
            source_details.add(inspector)
            panel.pack_start(source_details, False, False, 0)
        return panel

    def match_panel(self, identifier: str) -> Gtk.Widget:
        """Offer existing-person matching inside the same incoming review."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        local = self.plan.locals[identifier]
        if local:
            box.pack_start(
                label(
                    _("Link on Apply: %(name)s [%(id)s]")
                    % {
                        "name": local.get_primary_name().get_regular_name(),
                        "id": local.gramps_id,
                    }
                ),
                False,
                False,
                0,
            )
            clear = Gtk.Button(label=_("Clear match"))
            clear.connect("clicked", self.cb_match, identifier, None)
            box.pack_start(clear, False, False, 0)
        expander = Gtk.Expander(label=_("Match an existing person"))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        content.pack_start(
            label(
                _(
                    "Search my tree, then choose the same person. The provider link is saved only with Apply selected; no records are merged."
                )
            ),
            False,
            False,
            0,
        )
        search = Gtk.SearchEntry()
        search.set_placeholder_text(_("Name or Record ID"))
        search.get_accessible().set_name(
            _("Find an existing person for %s") % identifier
        )
        results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        search.connect("search-changed", self.cb_match_search, identifier, results)
        content.pack_start(search, False, False, 0)
        content.pack_start(results, False, False, 0)
        expander.add(content)
        box.pack_start(expander, False, False, 0)
        return box

    def cb_match_search(
        self, entry: Gtk.SearchEntry, identifier: str, results: Gtk.Box
    ) -> None:
        """Show a bounded list without selecting an identity from name similarity."""
        for widget in results.get_children():
            widget.destroy()
        try:
            candidates = self.plan.match_candidates(identifier, entry.get_text())
        except ValidationError as error:
            results.pack_start(label(str(error)), False, False, 0)
        else:
            for person in candidates:
                caption = _("Use %(name)s [%(id)s]") % {
                    "name": person.get_primary_name().get_regular_name(),
                    "id": person.gramps_id,
                }
                birth = person.get_birth_ref()
                if birth:
                    event = self.plan.database.get_event_from_handle(birth.ref)
                    if event:
                        caption += " · " + _("Birth: %s") % date_displayer.display(
                            event.get_date_object()
                        )
                button = Gtk.Button(label=caption)
                button.get_child().set_line_wrap(True)
                button.get_child().set_max_width_chars(60)
                button.connect("clicked", self.cb_match, identifier, person.handle)
                results.pack_start(button, False, False, 0)
            if not candidates and entry.get_text().strip():
                results.pack_start(
                    label(_("No available unlinked person found.")), False, False, 0
                )
            elif len(candidates) == 20:
                results.pack_start(
                    label(
                        _(
                            "Showing the first 20 matches. Refine the name or use a Record ID."
                        )
                    ),
                    False,
                    False,
                    0,
                )
        results.show_all()

    def cb_match(
        self, button: Gtk.Button, identifier: str, handle: PersonHandle | None
    ) -> None:
        """Stage or clear a link, then compare against that local person's fields."""
        try:
            self.plan.select_match(identifier, handle)
        except ValidationError as error:
            self.status.set_text(str(error))
            return
        self.render_page()
        self.cb_refresh()

    def add_fields(
        self, panel: Gtk.Box, identifier: Any, choices: list[ProfileChoice]
    ) -> None:
        """Build consistent field columns for a person or couple."""
        details = Gtk.Expander(label=_("Choose profile fields and evidence"))
        details.connect("notify::expanded", self.cb_expand_fields, identifier, choices)
        panel.pack_start(details, False, False, 0)

    def cb_expand_fields(
        self,
        details: Gtk.Expander,
        parameter: Any,
        identifier: Any,
        choices: list[ProfileChoice],
    ) -> None:
        """Create potentially long field tables only when the user opens them."""
        if not details.get_expanded() or details.get_child() is not None:
            return
        fields_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        comparison = Gtk.Grid(column_spacing=0, row_spacing=0)
        comparison.set_column_homogeneous(False)
        for column, caption in enumerate(
            (_("My Gramps record"), _("Incoming record"), _("Accept"))
        ):
            cell = label(caption)
            cell.get_style_context().add_class("gramps-review-heading")
            comparison.attach(cell, column, 0, 1, 1)
        controls: list[Gtk.CheckButton] = []
        for row, profile_choice in enumerate(choices, 1):
            check = Gtk.CheckButton()
            check.get_accessible().set_name(_("Accept: %s") % profile_choice.caption)
            check.set_tooltip_text(profile_choice.caption)
            check.set_sensitive(
                profile_choice.kind != "source"
                or bool(self.plan.sources.get(profile_choice.value))
            )
            check.set_active(profile_choice.selected)
            check.connect("toggled", self.cb_field, profile_choice)
            for column, text in enumerate(
                (
                    self.local_value(identifier, profile_choice),
                    profile_choice.caption,
                )
            ):
                cell = label(text)
                cell.set_max_width_chars(38)
                cell.set_hexpand(True)
                cell.get_style_context().add_class("gramps-review-cell")
                if column == 1 and profile_choice.kind == "source":
                    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                    content.pack_start(cell, False, False, 0)
                    content.pack_start(
                        LocalFiles(profile_choice.files, self.cb_refresh),
                        False,
                        False,
                        0,
                    )
                    comparison.attach(content, column, row, 1, 1)
                else:
                    comparison.attach(cell, column, row, 1, 1)
            check.get_style_context().add_class("gramps-review-cell")
            comparison.attach(check, 2, row, 1, 1)
            controls.append(check)
        fields_box.pack_start(comparison, False, False, 0)
        selection = Gtk.Box(spacing=6)
        for caption, state in (
            (_("Select all available fields"), True),
            (_("Select none"), False),
        ):
            button = Gtk.Button(label=caption)
            button.connect("clicked", self.cb_group, controls, state)
            selection.pack_start(button, False, False, 0)
        fields_box.pack_start(selection, False, False, 0)
        fields_box.pack_start(
            label(
                _(
                    "An existing shared citation is attached unchanged. Name, event and parent assertion evidence require their owning fields to be selected."
                )
            ),
            False,
            False,
            0,
        )
        details.add(fields_box)
        fields_box.show_all()

    def render_page(self) -> None:
        """Bound native widget creation while preserving model selections."""
        for widget in self.cards.get_children():
            widget.destroy()
        pages = max(
            1, (len(self.filtered_items) + self.page_size - 1) // self.page_size
        )
        self.page = min(self.page, pages - 1)
        self.page_label.set_text(
            _("%(page)s / %(pages)s") % {"page": self.page + 1, "pages": pages}
        )
        self.previous.set_sensitive(self.page > 0)
        self.next_page.set_sensitive(self.page + 1 < pages)
        for kind, value in self.filtered_items[
            self.page * self.page_size : (self.page + 1) * self.page_size
        ]:
            widget = (
                self.profile_panel(value)
                if kind == "person"
                else self.relationship_panel(self.plan.relationships[value])
            )
            self.cards.pack_start(widget, False, False, 0)
        if not self.filtered_items:
            self.cards.pack_start(
                label(
                    _(
                        "No records match this search. Selections on other pages are retained."
                    )
                ),
                False,
                False,
                0,
            )
        self.cards.show_all()

    def cb_page(self, button: Gtk.Button, delta: int) -> None:
        """Move through the same review without applying or clearing selections."""
        self.page += delta
        self.render_page()

    def cb_search(self, entry: Gtk.SearchEntry) -> None:
        """Find a retrieved identity or relationship without discarding choices."""
        query = entry.get_text().strip().casefold()

        def caption(item: tuple[str, Any]) -> str:
            """Include participant names and the provider's relationship identifier."""
            kind, value = item
            if kind == "person":
                return self.person_label(value)
            choice = self.plan.relationships[value]
            ids = (
                choice.participants()
                if choice.kind == "couple"
                else {
                    reference_id(choice.value.child),
                    reference_id(choice.value.parent1),
                    reference_id(choice.value.parent2),
                }
            )
            return (
                str(choice.value.id)
                + " "
                + " ".join(
                    self.person_label(identifier) for identifier in ids if identifier
                )
            )

        self.filtered_items = [
            item for item in self.items if query in caption(item).casefold()
        ]
        self.page = 0
        self.render_page()

    def cb_identity(self, button: Gtk.CheckButton, identifier: str) -> None:
        """Admit a new identity independently from its other fields."""
        if button.get_active():
            self.plan.selected_people.add(identifier)
        else:
            self.plan.selected_people.discard(identifier)
        self.cb_refresh()

    def local_value(self, identifier: Any, choice: ProfileChoice) -> str:
        """Show the actual target value rather than a proposed identity match."""
        if isinstance(identifier, RelationshipChoice) and identifier.kind == "child":
            return _("Retain existing evidence; add the selected assertion")
        person = (
            identifier.local
            if isinstance(identifier, RelationshipChoice)
            else self.plan.locals[identifier]
        )
        if person is None:
            return (
                _("New family")
                if isinstance(identifier, RelationshipChoice)
                else _("New person")
            )
        if choice.kind == "name":
            return (
                person.get_primary_name().get_regular_name()
                if choice.value.preferred
                else "\n".join(
                    name.get_regular_name() for name in person.get_alternate_names()
                )
                or _("No alternate names")
            )
        if choice.kind == "gender":
            return {Person.MALE: _("Male"), Person.FEMALE: _("Female")}.get(
                person.get_gender(), _("Unknown")
            )
        if choice.kind == "fact":
            matches = [
                self.plan.database.get_event_from_handle(ref.ref)
                for ref in person.get_event_ref_list()
                if choice.value.id
                and utils.get_fsftid(self.plan.database.get_event_from_handle(ref.ref))
                == choice.value.id
            ]
            if len(matches) != 1:
                return (
                    _("New event")
                    if not matches
                    else _("Ambiguous event; review required")
                )
            event = matches[0]
            if "date" in choice.fields:
                return date_displayer.display(event.get_date_object()) or _("No date")
            if "place" in choice.fields:
                place = (
                    self.plan.database.get_place_from_handle(event.get_place_handle())
                    if event.get_place_handle()
                    else None
                )
                return place.get_title() if place else _("No place")
            if "description" in choice.fields:
                return event.get_description() or _("No description")
            return str(event.get_type())
        return _("Attach selected evidence; retain existing evidence")

    def person_label(self, identifier: str) -> str:
        """Keep the provider ID visible beside every participant name."""
        if identifier == self.plan.fsid and self.plan.root is not None:
            name = self.plan.root.get_primary_name().get_regular_name()
        elif identifier in self.plan.profiles:
            incoming = self.plan.profiles[identifier].preferred_name()
            name = " ".join(filter(None, (incoming.akGiven(), incoming.akSurname())))
        else:
            name = _("Outside requested generations")
        return f"{name} [{identifier}]"

    def cb_relationship(
        self, button: Gtk.CheckButton, choice: RelationshipChoice
    ) -> None:
        """Stage a relationship without silently selecting profile fields."""
        choice.selected = button.get_active()
        self.cb_refresh()

    def cb_parent(
        self, button: Gtk.CheckButton, choice: RelationshipChoice, identifier: str
    ) -> None:
        """Keep each co-parent an independent, explicit inclusion choice."""
        if button.get_active():
            choice.parents.add(identifier)
        else:
            choice.parents.discard(identifier)
        self.cb_refresh()

    def cb_field(self, button: Gtk.CheckButton, choice: ProfileChoice) -> None:
        """Stage a profile value without touching its persisted record."""
        choice.selected = button.get_active()
        self.cb_refresh()

    def cb_group(
        self, button: Gtk.Button, controls: list[Gtk.CheckButton], state: bool
    ) -> None:
        """Select only available values in this relative's profile."""
        for control in controls:
            if control.get_sensitive():
                control.set_active(state)

    def cb_refresh(self) -> None:
        """Expose invalid selections before application without another dialog."""
        try:
            selected = len(self.plan.admitted()) - (0 if self.plan.review_root else 1)
            self.status.set_text(_("Selected people: %s") % selected)
            self.set_response_sensitive(Gtk.ResponseType.OK, selected > 0)
        except ValidationError as error:
            self.status.set_text(str(error))
            self.set_response_sensitive(Gtk.ResponseType.OK, False)

    def cb_tree_changed(self, *args: Any) -> None:
        """Close a review whose database lifetime ended."""
        self.response(Gtk.ResponseType.CANCEL)

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect lifecycle callbacks when the owning dialog closes."""
        for subscription in self.subscriptions:
            self.plan.dbstate.disconnect(subscription)


def review_relatives(
    dbstate: Any,
    person: Person,
    session: Any,
    parent: Gtk.Window,
    kind: str,
    fetch: Callable[[str], dict[str, Any]],
) -> bool:
    """Open the shared native review and apply its checked changes once."""
    dialog = None
    try:
        plan = RelativeImport(dbstate, person, session)
        plan.prepare(kind, fetch)
        if not plan.relationships:
            raise ValidationError(
                _("No relative relationships were returned for this person.")
            )
        dialog = RelativeReviewDialog(plan, parent)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK:
            return bool(plan.apply())
        return False
    except Exception as error:
        WarningDialog(_("Relative import was not applied."), str(error), parent=parent)
        return False
    finally:
        if dialog:
            dialog.destroy()
