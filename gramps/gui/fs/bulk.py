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
"""Retrieve bounded generations for the shared, atomic incoming review."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from typing import Any
from urllib.parse import quote

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError
from gramps.gen.fs.fs_import import deserializer
from gramps.gen.fs.fs_import.review import review_value
from gramps.gui.fs.relatives import RelativeImport, RelationshipChoice, reference_id

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# BulkImport
# -------------------------------------------------------------------------
class BulkImport(RelativeImport):
    """Include the starting person without implicitly accepting any incoming data."""

    def prepare_batch(
        self,
        options: Any,
        fetch: Callable[[str], dict[str, Any]],
        progress: Callable[[str], None],
        enrich_sources: Callable[[Any], None] | None = None,
    ) -> None:
        """Download the configured graph and evidence before opening review."""
        self.protect_existing = options.noreimport
        raw_profiles: dict[str, dict[str, Any]] = {}
        relationships: dict[tuple[str, str], Any] = {}

        def retrieve(identifiers: set[str]) -> None:
            """Fetch each requested identity once and reject incomplete responses."""
            for identifier in sorted(identifiers - raw_profiles.keys()):
                progress(_("Retrieving person: %s") % identifier)
                payload = fetch("/platform/tree/persons/" + quote(identifier, safe=""))
                self.validate()
                profiles = [
                    item
                    for item in payload.get("persons", [])
                    if item.get("id") == identifier
                ]
                if len(profiles) != 1:
                    raise ValidationError(
                        _("A requested person's profile could not be retrieved: %s")
                        % identifier
                    )
                raw_profiles[identifier] = deepcopy(profiles[0])
                for kind, value in self.retrieved_relationships(payload):
                    if kind == "couple" and value.type not in {
                        "http://gedcomx.org/Couple",
                        "http://gedcomx.org/ParentChild",
                    }:
                        continue
                    if not value.id:
                        raise ValidationError(
                            _("An incoming relationship has no stable identifier.")
                        )
                    key = (kind, value.id)
                    relationships[key] = deepcopy(value)
                    self.relationship_states[key] = review_value(value)

        def adjacent(identifiers: set[str], direction: str) -> set[str]:
            """Follow explicit relationships while retaining generation boundaries."""
            result: set[str] = set()
            for (kind, _identifier), value in relationships.items():
                if kind == "couple" and value.type == "http://gedcomx.org/ParentChild":
                    parent, child = reference_id(value.person1), reference_id(
                        value.person2
                    )
                    if direction == "parents" and child in identifiers:
                        result.add(parent)
                    elif direction == "children" and parent in identifiers:
                        result.add(child)
                elif kind == "couple":
                    pair = {
                        reference_id(value.person1),
                        reference_id(value.person2),
                    } - {""}
                    if direction == "spouses" and pair & identifiers:
                        result.update(pair)
                else:
                    parents = {
                        reference_id(value.parent1),
                        reference_id(value.parent2),
                    } - {""}
                    child = reference_id(value.child)
                    if direction == "parents" and child in identifiers:
                        result.update(parents)
                    elif direction == "children" and parents & identifiers:
                        result.add(child)
            return result - {""}

        retrieve({self.fsid})
        for direction, generations in (
            ("parents", options.asc),
            ("children", options.desc),
        ):
            # Preserve the original collateral-descendant traversal: descendants
            # start from the root and every ancestor already retrieved.
            frontier = set(raw_profiles)
            visited: set[str] = set()
            for _generation in range(generations):
                if not frontier:
                    break
                visited.update(frontier)
                frontier = adjacent(frontier, direction) - visited
                retrieve(frontier)
        if options.include_spouses:
            retrieve(adjacent(set(raw_profiles), "spouses"))

        for identifier, raw in raw_profiles.items():
            incoming = deserializer.Person()
            deserializer.parse(incoming, raw)
            for enabled, kind in (
                (options.include_notes, "notes"),
                (options.include_sources, "sources"),
            ):
                if enabled:
                    progress(
                        _("Retrieving %(kind)s: %(id)s")
                        % {"kind": kind, "id": identifier}
                    )
                    payload = fetch(
                        "/platform/tree/persons/"
                        + quote(identifier, safe="")
                        + "/"
                        + kind
                    )
                    self.validate()
                    for extra in payload.get("persons", []):
                        if extra.get("id") == identifier:
                            parsed = deserializer.Person()
                            deserializer.parse(parsed, extra)
                            setattr(incoming, kind, getattr(parsed, kind))
            deserializer.Person.index[identifier] = incoming

        identifiers = set(raw_profiles)
        for (kind, _identifier), value in sorted(relationships.items()):
            if kind == "couple" and value.type == "http://gedcomx.org/ParentChild":
                parent, child = reference_id(value.person1), reference_id(value.person2)
                covered = any(
                    other_kind == "child"
                    and reference_id(other.child) == child
                    and parent
                    in {reference_id(other.parent1), reference_id(other.parent2)}
                    for (other_kind, _key), other in relationships.items()
                )
                if (
                    options.import_cpr
                    and not covered
                    and parent != child
                    and {parent, child} <= identifiers
                ):
                    relation = deserializer.ChildAndParentsRelationship()
                    relation.id = value.id
                    relation.child, relation.parent1 = deepcopy(
                        value.person2
                    ), deepcopy(value.person1)
                    relation.parent1Facts = deepcopy(value.facts)
                    relation.notes = deepcopy(value.notes)
                    relation.sources = deepcopy(value.sources)
                    self.relationships.append(
                        RelationshipChoice("child", relation, parents={parent})
                    )
                continue
            if kind == "couple":
                pair = {reference_id(value.person1), reference_id(value.person2)} - {""}
                if len(pair) != 2 or not pair <= identifiers:
                    continue
                for enabled, evidence in (
                    (options.include_notes, "notes"),
                    (options.include_sources, "sources"),
                ):
                    if enabled:
                        payload = fetch(
                            "/platform/tree/couple-relationships/"
                            + quote(value.id, safe="")
                            + "/"
                            + evidence
                        )
                        self.validate()
                        for raw in payload.get("relationships", []):
                            if raw.get("id") == value.id:
                                extra = deserializer.Relationship()
                                deserializer.parse(extra, raw)
                                setattr(value, evidence, getattr(extra, evidence))
                deserializer.Relationship._index[value.id] = deepcopy(value)
                self.relationship_states[kind, value.id] = review_value(value)
                self.relationships.append(RelationshipChoice(kind, value))
            elif options.import_cpr:
                child = reference_id(value.child)
                parents = {reference_id(value.parent1), reference_id(value.parent2)} - {
                    ""
                }
                if (
                    child in identifiers
                    and child not in parents
                    and parents & identifiers
                ):
                    self.relationships.append(
                        RelationshipChoice(kind, value, parents=parents & identifiers)
                    )
        for choice in self.relationships:
            choice.value.postjson({})

        source_ids: set[str] = set()
        for incoming in [
            *(deserializer.Person.index[item] for item in identifiers),
            *(item.value for item in self.relationships),
        ]:
            for owner in [
                incoming,
                *getattr(incoming, "names", set()),
                *getattr(incoming, "facts", set()),
                *getattr(incoming, "parent1Facts", set()),
                *getattr(incoming, "parent2Facts", set()),
            ]:
                if options.include_sources:
                    source_ids.update(
                        item.descriptionId
                        for item in owner.sources
                        if item.descriptionId
                    )
            for fact in [
                *getattr(incoming, "facts", set()),
                *getattr(incoming, "parent1Facts", set()),
                *getattr(incoming, "parent2Facts", set()),
            ]:
                if fact.place:
                    self.prepare_place(fact.place, fetch, set())
        for identifier in sorted(source_ids):
            progress(_("Retrieving source: %s") % identifier)
            payload = fetch(
                "/platform/sources/descriptions/" + quote(identifier, safe="")
            )
            self.validate()
            descriptions = [
                item
                for item in payload.get("sourceDescriptions", [])
                if item.get("id") == identifier
            ]
            deserializer.SourceDescription._index.pop(identifier, None)
            if len(descriptions) == 1:
                description = deserializer.SourceDescription()
                deserializer.parse(description, descriptions[0])
                deserializer.SourceDescription._index[identifier] = description

        if source_ids and enrich_sources is not None:
            source_tree = deserializer.Gedcomx()
            source_tree.sourceDescriptions = {
                available_description
                for identifier in source_ids
                if (
                    available_description := deserializer.SourceDescription._index.get(
                        identifier
                    )
                )
                is not None
            }
            enrich_sources(source_tree)
            self.validate()
        self.freeze(identifiers)
        for identifier, choices in self.choices.items():
            self.choices[identifier] = (
                []
                if options.noreimport and self.locals[identifier]
                else self.available_choices(choices, options)
            )
        for choice in self.relationships:
            choice.fields = self.available_choices(choice.fields, options)
        self.validate()

    @staticmethod
    def available_choices(choices: list[Any], options: Any) -> list[Any]:
        """Honour evidence options independently, including nested evidence."""
        return [
            choice
            for choice in choices
            if (choice.kind != "note" or options.include_notes)
            and (choice.kind != "source" or options.include_sources)
        ]
