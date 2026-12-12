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
"""Verify selected imports and rollback with a real disposable SQLite database."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from tempfile import TemporaryDirectory
from pathlib import Path
from contextlib import contextmanager
from collections.abc import Iterator
from copy import deepcopy
import os
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, patch
import unittest
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.config import config
from gramps.gen.dbstate import DbState
from gramps.gen.fs import utils as fs_utils, lifecycle
from gramps.gen.fs.fs_import import deserializer
from gramps.gen.fs.fs_import.media import MediaBatch, ReviewedFile
from gramps.gen.fs.fs_import.review import (
    provider_review_state,
    relationship_identity,
    review_value,
    parent_relationship_type,
    reviewed_place_names,
    parent_assertion_attribute,
)
from gramps.gen.errors import ValidationError
from gramps.gen.fs.person.mixins.helpers import HelpersMixin
from gramps.gen.lib import (
    Attribute,
    ChildRefType,
    Citation,
    Event,
    EventRef,
    EventType,
    Family,
    Person,
    Source,
    SrcAttribute,
)
from gramps.gen.types import AnyHandle, PersonHandle
from gramps.gen.utils.research import CitationTarget
from gramps.gen.utils.file import media_path_full, create_checksum
from gramps.gui.fs.person.mixins.source_import import SourceImportMixin
from gramps.gui.fs.person.mixins.sources_dialog import SourcesDialogMixin
from gramps.gui.fs.person.mixins.compare_gtk import CompareGtkMixin, _FSMergeRow
from gramps.gui.fs.sourceselection import (
    IncomingEventTarget,
    LocalFiles,
    SourceSelection,
)
from gramps.gui.hintscreening import HintReview
from gramps.gen.utils.hints import HintHistory, HintSettings
from gramps.gui.fs import actions
from gramps.gui.fs.bulk import BulkImport
from gramps.gui.fs.fs_import.importer import FSToGrampsImporter as GuiImporter
from gramps.gui.fs.relatives import (
    RelativeImport,
    RelativeReviewDialog,
    RelationshipChoice,
)
from gramps.plugins.db.dbapi.sqlite import SQLite

TARGET = "gramps.gui.fs.person.mixins.compare_gtk."


def descendants(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    """Find controls by their type and name, independent of layout position."""
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)


def merge_row(kind: str = "fact", field: str = "date") -> _FSMergeRow:
    """Create an explicitly selected fictional decision."""
    return _FSMergeRow(
        "orange",
        "Facts",
        field,
        "",
        "",
        "",
        "",
        True,
        True,
        kind,
        "",
        "fact-1",
        "",
        "",
        field,
    )


# -------------------------------------------------------------------------
# ReviewedImportTest
# -------------------------------------------------------------------------
class ReviewedImportTest(unittest.TestCase):
    """Exercise actual transaction rollback rather than a mocked context manager."""

    def setUp(self) -> None:
        """Create an isolated person/event and a synthetic incoming fact."""
        self.session = SimpleNamespace(logged=True, authorization_epoch=1)
        session_patch = patch("gramps.gen.fs.tree._fs_session", self.session)
        session_patch.start()
        self.addCleanup(session_patch.stop)
        self.directory = TemporaryDirectory()
        self.db = SQLite()
        self.db.load(self.directory.name)
        self.state = DbState()
        self.state.db = self.db
        self.person = Person()
        profile = Attribute()
        profile.set_type("_FSFTID")
        profile.set_value("TEST-1")
        self.person.add_attribute(profile)
        self.event = Event()
        self.event.set_type(EventType.BIRTH)
        self.event.set_description("Keep my local description")
        self.event.get_date_object().set_yr_mon_day(1900, 2, 3)
        with DbTxn("Fictional review fixture", self.db) as txn:
            self.db.add_event(self.event, txn)
            ref = EventRef()
            ref.ref = self.event.handle
            self.person.add_event_ref(ref)
            self.db.add_person(self.person, txn)
        self.person = self.db.get_person_from_handle(self.person.handle)
        self.fact = deserializer.Fact()
        self.fact.id = "fact-1"
        self.fact.type = "http://gedcomx.org/Birth"
        self.fact.value = "Incoming description"
        self.fact.date = deserializer.Date()
        self.fact.date.formal = deserializer.DateFormal("+1901-04-05")
        self.incoming = deserializer.Person()
        self.incoming.id = "TEST-1"
        self.incoming.facts = {self.fact}
        self.mixin = CompareGtkMixin()
        self.mixin.dbstate = self.state
        self.mixin.uistate = Mock()
        self.saved_index = dict(deserializer.Person.index)
        self.saved_people = dict(fs_utils.FS_INDEX_PEOPLE)
        deserializer.Person.index["TEST-1"] = self.incoming

    def tearDown(self) -> None:
        """Restore process-local caches and delete only this temporary tree."""
        deserializer.Person.index.clear()
        deserializer.Person.index.update(self.saved_index)
        fs_utils.FS_INDEX_PEOPLE.clear()
        fs_utils.FS_INDEX_PEOPLE.update(self.saved_people)
        self.db.close()
        self.directory.cleanup()

    def apply(
        self,
        rows: list[_FSMergeRow],
        confirmation: Any = None,
        revision: int | None = None,
    ) -> int:
        """Confirm the synthetic operation while suppressing real dialogs."""
        with (
            patch(TARGET + "QuestionDialog2") as question,
            patch(TARGET + "WarningDialog"),
            patch(TARGET + "OkDialog"),
        ):
            question.return_value.run.return_value = True
            if confirmation:
                question.return_value.run.side_effect = confirmation
            return self.mixin._apply_selected_merge_rows(
                rows, self.person, "TEST-1", Mock(), expected_revision=revision
            )

    def test_source_import_without_session_preserves_tree(self) -> None:
        """A disconnected review cannot write sources or escape as an AttributeError."""
        mixin = SourceImportMixin()
        mixin.dbstate = self.state
        before = self.db.get_person_from_handle(self.person.handle).serialize()
        with (
            patch("gramps.gen.fs.tree._fs_session", None),
            patch("gramps.gui.fs.person.mixins.source_import.WarningDialog") as warning,
        ):
            self.assertEqual(
                mixin._import_fs_sources(self.person, [("ONE", "", "", "Direct")]),
                0,
            )
            warning.assert_called_once()
            with DbTxn("Disconnected import", self.db) as transaction:
                with self.assertRaises(ValidationError):
                    mixin._import_fs_sources(
                        self.person,
                        [("ONE", "", "", "Direct")],
                        transaction=transaction,
                    )
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_date_selection_keeps_description_notes_and_place(self) -> None:
        """A date decision cannot copy the incoming description or other fields."""
        before = self.db.get_event_from_handle(self.event.handle)
        row = merge_row()
        row.gr_handle = self.event.handle
        self.assertEqual(self.apply([row]), 1)
        after = self.db.get_event_from_handle(self.event.handle)
        self.assertEqual(after.get_date_object().get_year(), 1901)
        self.assertEqual(after.get_description(), before.get_description())
        self.assertEqual(after.get_place_handle(), before.get_place_handle())
        self.assertEqual(after.get_note_list(), before.get_note_list())

    def reviewed_relative(self, identifier: str, kind: str) -> _FSMergeRow:
        """Create a rich fictional relative whose extras must stay unselected."""
        relative = deserializer.Person()
        deserializer.parse(
            relative,
            {
                "id": identifier,
                "gender": {"type": "http://gedcomx.org/Male"},
                "names": [
                    {
                        "id": "name-" + identifier,
                        "preferred": True,
                        "nameForms": [
                            {
                                "parts": [
                                    {
                                        "type": "http://gedcomx.org/Given",
                                        "value": "Fictional",
                                    },
                                    {
                                        "type": "http://gedcomx.org/Surname",
                                        "value": identifier,
                                    },
                                ]
                            }
                        ],
                        "notes": [{"text": "Unticked name note"}],
                    }
                ],
                "notes": [{"text": "Unticked person note"}],
                "sources": [{"descriptionId": "UNTICKED-SOURCE"}],
            },
        )
        relative.facts = {deepcopy(self.fact)}
        alternate = deepcopy(relative.preferred_name())
        alternate.preferred = False
        alternate.id = "alternate-" + identifier
        relative.names.add(alternate)
        deserializer.Person.index[identifier] = relative
        with patch(TARGET + "config.get", return_value=True):
            row = self.mixin._merge_row_from_compare(
                "Relationships",
                SimpleNamespace(
                    status="yellow3",
                    kind=kind,
                    field=kind,
                    gr_date="",
                    gr_value="",
                    fs_date="1900–1980",
                    fs_value="Fictional " + identifier,
                    fs_id=identifier,
                    gr_handle="",
                    gr_extra="",
                    fs_extra="",
                ),
            )
        row.selected = True
        return row

    def modern_apply(self, rows: list[_FSMergeRow]) -> int:
        """Apply fictional checked rows with no confirmation or transport."""
        with (
            patch(TARGET + "WarningDialog"),
            patch(TARGET + "QuestionDialog2") as question,
            patch(TARGET + "OkDialog") as success,
            patch.object(self.mixin, "_ensure_person_cached", create=True) as fetch,
        ):
            result = self.mixin._apply_selected_merge_rows(
                rows, self.person, "TEST-1", Mock(), confirm=False
            )
            question.assert_not_called()
            success.assert_not_called()
            fetch.assert_not_called()
            return result

    def relative_plan(self) -> RelativeImport:
        """Prepare a fictional two-parent candidate without fetching or writes."""
        session = SimpleNamespace(logged=True, authorization_epoch=1)
        session_patch = patch("gramps.gen.fs.tree._fs_session", session)
        session_patch.start()
        self.addCleanup(session_patch.stop)
        enabled = config.get("familysearch.enable")
        config.set("familysearch.enable", True)
        self.addCleanup(config.set, "familysearch.enable", enabled)
        plan = RelativeImport(self.state, self.person, session)
        self.reviewed_relative("PARENT-A", "father")
        self.reviewed_relative("PARENT-B", "mother")
        relationship = deserializer.ChildAndParentsRelationship()
        deserializer.parse(
            relationship,
            {
                "id": "CPR-REVIEW",
                "child": {"resourceId": "TEST-1"},
                "parent1": {"resourceId": "PARENT-A"},
                "parent2": {"resourceId": "PARENT-B"},
                "parent1Facts": [{"type": "http://gedcomx.org/AdoptiveParent"}],
            },
        )
        plan.relationships = [RelationshipChoice("child", relationship)]
        plan.freeze({"TEST-1", "PARENT-A", "PARENT-B"})
        return plan

    def bulk_fixture(
        self, root: str = "NEW-1", **options: Any
    ) -> tuple[BulkImport, Any, dict[str, Any]]:
        """Create a deterministic provider graph with independent evidence options."""
        session = self.relative_plan().session
        plan = BulkImport(self.state, None, session, fsid=root)
        settings = SimpleNamespace(
            asc=0,
            desc=0,
            include_spouses=False,
            include_notes=False,
            include_sources=False,
            noreimport=False,
            import_cpr=True,
        )
        vars(settings).update(options)
        relation = {
            "id": "BULK-CPR",
            "child": {"resourceId": root},
            "parent1": {"resourceId": "BULK-A"},
            "parent2": {"resourceId": "BULK-B"},
            "parent1Facts": [{"type": "http://gedcomx.org/AdoptiveParent"}],
        }
        couple = {
            "id": "BULK-COUPLE",
            "type": "http://gedcomx.org/Couple",
            "person1": {"resourceId": "BULK-A"},
            "person2": {"resourceId": "BULK-B"},
            "facts": [
                {
                    "id": "MARRIAGE-1",
                    "type": "http://gedcomx.org/Marriage",
                    "date": {"formal": "+1899-04-05"},
                    "value": "Unticked couple text",
                }
            ],
        }
        payloads = {}
        for identifier in (root, "BULK-A", "BULK-B", "BULK-SPOUSE"):
            payloads["/platform/tree/persons/" + identifier] = {
                "persons": [
                    {
                        "id": identifier,
                        "gender": {"type": "http://gedcomx.org/Male"},
                        "names": [
                            {
                                "preferred": True,
                                "nameForms": [
                                    {
                                        "parts": [
                                            {
                                                "type": "http://gedcomx.org/Given",
                                                "value": "Fictional",
                                            },
                                            {
                                                "type": "http://gedcomx.org/Surname",
                                                "value": identifier,
                                            },
                                        ]
                                    }
                                ],
                            }
                        ],
                        "facts": [
                            {
                                "id": "birth-" + identifier,
                                "type": "http://gedcomx.org/Birth",
                                "date": {"formal": "+1901-01-01"},
                                "value": "Unticked description",
                            }
                        ],
                        "notes": [{"id": "inline-note", "text": "Inline note"}],
                        "sources": [{"descriptionId": "BULK-SOURCE"}],
                    }
                ],
                "childAndParentsRelationships": [deepcopy(relation)],
                "relationships": [deepcopy(couple)],
            }
            for kind in ("notes", "sources"):
                value = (
                    [{"text": "Retrieved note"}]
                    if kind == "notes"
                    else [{"descriptionId": "BULK-SOURCE"}]
                )
                payloads[f"/platform/tree/persons/{identifier}/{kind}"] = {
                    "persons": [{"id": identifier, kind: value}]
                }
        for kind in ("notes", "sources"):
            value = (
                [{"text": "Couple note"}]
                if kind == "notes"
                else [{"descriptionId": "BULK-SOURCE"}]
            )
            payloads[f"/platform/tree/couple-relationships/BULK-COUPLE/{kind}"] = {
                "relationships": [{"id": "BULK-COUPLE", kind: value}]
            }
        payloads["/platform/sources/descriptions/BULK-SOURCE"] = {
            "sourceDescriptions": [
                {
                    "id": "BULK-SOURCE",
                    "titles": [{"value": "Fictional register"}],
                    "citations": [{"value": "Fictional citation"}],
                }
            ]
        }
        return plan, settings, payloads

    def test_bulk_root_only_import_undo_and_no_implicit_fields(self) -> None:
        """A new starting person can be accepted without generations or extra facts."""
        plan, settings, payloads = self.bulk_fixture()
        revision = self.db.has_changed
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        self.assertEqual(self.db.has_changed, revision)
        self.assertEqual(set(plan.profiles), {"NEW-1"})
        self.assertEqual(plan.apply(), 0)
        plan.selected_people.add("NEW-1")
        self.assertEqual(plan.apply(), 1)
        person = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["NEW-1"])
        )
        self.assertEqual(person.get_primary_name().get_first_name(), "Fictional")
        self.assertFalse(person.get_event_ref_list())
        self.assertFalse(person.get_note_list())
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)

    def unlinked_fixture(self) -> Person:
        """Save an existing, unlinked fictional person before opening a review."""
        person = Person()
        person.get_primary_name().set_first_name("Existing local person")
        person.set_gender(Person.FEMALE)
        with DbTxn("Existing unlinked person fixture", self.db) as txn:
            self.db.add_person(person, txn)
        return self.db.get_person_from_handle(person.handle)

    def test_match_existing_person_stages_link_and_preserves_fields_with_one_undo(
        self,
    ) -> None:
        """Choosing an existing identity cannot duplicate it or copy unticked fields."""
        local = self.unlinked_fixture()
        before = local.serialize()
        plan = self.relative_plan()
        revision = self.db.has_changed
        self.assertEqual(
            [
                person.handle
                for person in plan.match_candidates("PARENT-A", local.gramps_id)
            ],
            [local.handle],
        )
        plan.select_match("PARENT-A", local.handle)
        self.assertEqual(self.db.has_changed, revision)
        self.assertFalse(
            fs_utils.get_fsftid(self.db.get_person_from_handle(local.handle))
        )
        self.assertEqual(plan.apply(), 1)
        self.assertEqual(self.db.get_number_of_people(), 2)
        matched = self.db.get_person_from_handle(local.handle)
        self.assertEqual(fs_utils.get_fsftid(matched), "PARENT-A")
        self.assertEqual(
            matched.get_primary_name().get_first_name(), "Existing local person"
        )
        self.assertEqual(matched.gender, Person.FEMALE)
        self.assertFalse(matched.get_event_ref_list())
        self.db.undo()
        self.assertEqual(
            self.db.get_person_from_handle(local.handle).serialize(), before
        )

    def test_match_rejects_linked_duplicate_destinations_and_stale_records(
        self,
    ) -> None:
        """One local person cannot absorb two provider identities or a stale decision."""
        local = self.unlinked_fixture()
        plan = self.relative_plan()
        with self.assertRaises(ValidationError):
            plan.select_match("PARENT-A", self.person.handle)
        plan.select_match("PARENT-A", local.handle)
        with self.assertRaises(ValidationError):
            plan.select_match("PARENT-B", local.handle)
        with DbTxn("Change candidate", self.db) as txn:
            local.set_gender(Person.UNKNOWN)
            self.db.commit_person(local, txn)
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertFalse(
            fs_utils.get_fsftid(self.db.get_person_from_handle(local.handle))
        )

    def test_match_resets_field_choices_and_honours_skip_existing(self) -> None:
        """Changing the destination clears old decisions and respects re-import settings."""
        local = self.unlinked_fixture()
        plan, settings, payloads = self.bulk_fixture(noreimport=True)
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        plan.choices["NEW-1"][0].selected = True
        plan.select_match("NEW-1", local.handle)
        self.assertFalse(plan.choices["NEW-1"])
        plan.select_match("NEW-1", None)
        self.assertTrue(plan.choices["NEW-1"])
        self.assertFalse(any(item.selected for item in plan.choices["NEW-1"]))
        self.assertFalse(plan.admitted())

    def test_match_late_failure_rolls_back_link_and_cached_handle(self) -> None:
        """An error after linking cannot leave a provider ID or cache behind."""
        local = self.unlinked_fixture()
        plan = self.relative_plan()
        plan.select_match("PARENT-A", local.handle)
        original = dict(fs_utils.FS_INDEX_PEOPLE)
        with patch.object(
            plan, "apply_profile", side_effect=ValidationError("Fixture failure")
        ):
            with self.assertRaises(ValidationError):
                plan.apply()
        self.assertFalse(
            fs_utils.get_fsftid(self.db.get_person_from_handle(local.handle))
        )
        self.assertEqual(fs_utils.FS_INDEX_PEOPLE, original)

    def test_match_native_controls_update_screening_without_tree_writes(self) -> None:
        """Inline identity selection updates the comparison in the same dialog."""
        local = self.unlinked_fixture()
        plan = self.relative_plan()
        revision = self.db.has_changed
        with (
            TemporaryDirectory() as folder,
            patch(
                "gramps.gui.fs.relatives.review_history",
                return_value=HintHistory("matching-fixture", Path(folder)),
            ),
        ):
            dialog = RelativeReviewDialog(plan, None)
            try:
                dialog.cb_match(Gtk.Button(), "PARENT-A", local.handle)
                reviews = [
                    widget
                    for widget in descendants(dialog)
                    if isinstance(widget, HintReview)
                ]
                match_review = next(
                    review
                    for review in reviews
                    if review.incoming.identifier == "PARENT-A"
                )
                self.assertIsNotNone(match_review.local)
                self.assertEqual(self.db.has_changed, revision)
                self.assertTrue(
                    dialog.get_widget_for_response(Gtk.ResponseType.OK).get_sensitive()
                )
            finally:
                dialog.destroy()

    def test_bulk_existing_root_only_can_accept_one_field(self) -> None:
        """The root's reviewed fields are not skipped by the relative-import path."""
        plan, settings, payloads = self.bulk_fixture("TEST-1")
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        before = self.db.get_person_from_handle(self.person.handle).serialize()
        next(
            choice for choice in plan.choices["TEST-1"] if choice.kind == "gender"
        ).selected = True
        self.assertEqual(plan.apply(), 1)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).gender, Person.MALE
        )
        self.db.undo()
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_bulk_empty_tree_root_is_one_undo(self) -> None:
        """Onboarding works without an existing focal person or active record."""
        with DbTxn("Clear fictional fixture", self.db) as txn:
            self.db.remove_person(self.person.handle, txn)
            self.db.remove_event(self.event.handle, txn)
        session = SimpleNamespace(logged=True, authorization_epoch=1)
        with (
            patch("gramps.gen.fs.tree._fs_session", session),
            patch("gramps.gui.fs.relatives.config.get", return_value=True),
        ):
            plan = BulkImport(self.state, None, session, fsid="EMPTY-ROOT")
            incoming = deserializer.Person()
            incoming.id = "EMPTY-ROOT"
            deserializer.Person.index[incoming.id] = incoming
            plan.freeze({incoming.id})
            plan.selected_people.add(incoming.id)
            self.assertEqual(plan.apply(), 1)
            self.db.undo()
            self.assertEqual(self.db.get_number_of_people(), 0)

    def test_bulk_enriched_source_metadata_is_reviewed_and_stale_checked(self) -> None:
        """Collection and record date enrichment is frozen before acceptance."""
        plan, settings, payloads = self.bulk_fixture(include_sources=True)

        def enrich(source_tree: Any) -> None:
            """Supply optional legacy metadata without making a provider request."""
            for description in source_tree.sourceDescriptions:
                description._collection = "Fictional collection"
                description._date = deserializer.Date()
                description._date.original = "1901"

        plan.prepare_batch(
            settings, lambda path: deepcopy(payloads[path]), Mock(), enrich
        )
        source: Any = deserializer.SourceDescription._index["BULK-SOURCE"]
        self.assertEqual(source._collection, "Fictional collection")
        next(
            choice for choice in plan.choices["NEW-1"] if choice.kind == "source"
        ).selected = True
        source._date.original = "1902"
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertEqual(self.db.get_number_of_sources(), 0)

    def test_bulk_preserves_parentchild_only_ancestry(self) -> None:
        """Older provider ParentChild edges remain traversable and explicitly selectable."""
        plan, settings, payloads = self.bulk_fixture(asc=1)
        for payload in payloads.values():
            payload.pop("childAndParentsRelationships", None)
            if "relationships" in payload:
                payload["relationships"] = []
        payloads["/platform/tree/persons/NEW-1"]["relationships"] = [
            {
                "id": "OLD-PARENT",
                "type": "http://gedcomx.org/ParentChild",
                "person1": {"resourceId": "BULK-A"},
                "person2": {"resourceId": "NEW-1"},
            }
        ]
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        plan.selected_people.add("NEW-1")
        self.assertEqual(set(plan.profiles), {"NEW-1", "BULK-A"})
        plan.relationships[0].selected = True
        self.assertEqual(plan.apply(), 2)
        family = self.db.get_family_from_handle(
            next(iter(self.db.get_family_handles()))
        )
        self.assertEqual(
            family.get_child_ref_list()[0].get_father_relation(), ChildRefType.UNKNOWN
        )

    def test_bulk_rejects_family_target_different_from_review(self) -> None:
        """A family with the provider ID on other participants cannot redirect Apply."""
        family = Family()
        family.set_father_handle(self.person.handle)
        attribute = Attribute()
        attribute.set_type("_FSFTID")
        attribute.set_value("BULK-COUPLE")
        family.add_attribute(attribute)
        with DbTxn("Fictional unrelated family", self.db) as txn:
            self.db.add_family(family, txn)
        before = family.serialize()
        plan, settings, payloads = self.bulk_fixture(asc=1)
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        couple = next(
            choice for choice in plan.relationships if choice.kind == "couple"
        )
        self.assertEqual(couple.local.handle, family.handle)
        couple.selected = True
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 1)
        self.assertEqual(
            self.db.get_family_from_handle(family.handle).serialize(), before
        )

    def test_bulk_cancel_during_last_fetch_does_not_open_review(self) -> None:
        """A queued cancellation is handled after the final provider reply."""
        plan, _settings, _payloads = self.bulk_fixture()
        caller = SimpleNamespace(dbstate=self.state, uistate=Mock())
        caller.uistate.get_active.return_value = self.person.handle
        target = "gramps.gui.fs.fs_import.importer."
        with (
            patch(target + "FSG_Sync.ensure_session", return_value=True),
            patch(target + "BulkImport", return_value=plan),
            patch.object(
                plan,
                "prepare_batch",
                side_effect=lambda options, fetch, progress, enrich: fetch("fixture"),
            ),
            patch(target + "ProgressMeter") as progress,
            patch(target + "RelativeReviewDialog") as dialog,
            patch(target + "WarningDialog") as warning,
        ):
            cancelled = False

            def retrieve(path: str) -> dict[str, Any]:
                """Simulate a Cancel click queued while transport was blocked."""
                nonlocal cancelled
                cancelled = True
                return {}

            plan.session.get_jsonurl = retrieve
            progress.return_value.get_cancelled.side_effect = lambda: cancelled
            self.assertFalse(GuiImporter().import_tree(caller, "NEW-1"))
            dialog.assert_not_called()
            warning.assert_not_called()
            caller.uistate.set_busy_cursor.assert_called_with(False)

    def test_bulk_independent_evidence_options_and_skip_existing(self) -> None:
        """Notes and sources cannot enable one another or overwrite protected people."""
        for notes, sources in ((False, False), (True, False), (False, True)):
            with self.subTest(notes=notes, sources=sources):
                plan, settings, payloads = self.bulk_fixture(
                    include_notes=notes, include_sources=sources
                )
                fetch = Mock(side_effect=lambda path: deepcopy(payloads[path]))
                plan.prepare_batch(settings, fetch, Mock())
                kinds = {choice.kind for choice in plan.choices["NEW-1"]}
                self.assertEqual("note" in kinds, notes)
                self.assertEqual("source" in kinds, sources)
                self.assertEqual(
                    any(
                        call.args[0].endswith("/notes") for call in fetch.call_args_list
                    ),
                    notes,
                )
                self.assertEqual(
                    any(
                        call.args[0].endswith("/sources")
                        for call in fetch.call_args_list
                    ),
                    sources,
                )
        plan, settings, payloads = self.bulk_fixture("TEST-1", noreimport=True, asc=1)
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        self.assertEqual(plan.choices["TEST-1"], [])
        self.assertTrue(plan.choices["BULK-A"])
        self.assertTrue(plan.relationships)

    def test_bulk_couple_date_and_evidence_share_one_apply_and_undo(self) -> None:
        """Couple events and their evidence keep family ownership in the batch."""
        plan, settings, payloads = self.bulk_fixture(
            asc=1, include_notes=True, include_sources=True
        )
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        couple = next(item for item in plan.relationships if item.kind == "couple")
        couple.selected = True
        for choice in couple.fields:
            choice.selected = choice.fields == {"date"} or choice.kind in {
                "note",
                "source",
            }
        self.assertEqual(plan.apply(), 2)
        family = self.db.get_family_from_handle(
            next(iter(self.db.get_family_handles()))
        )
        self.assertEqual(len(family.get_event_ref_list()), 1)
        event = self.db.get_event_from_handle(
            family.get_event_ref_list()[0].require_reference_handle()
        )
        self.assertEqual(event.get_date_object().get_year(), 1899)
        self.assertEqual(event.get_description(), "")
        self.assertEqual(len(family.get_note_list()), 1)
        self.assertEqual(len(family.get_citation_list()), 1)
        self.assertEqual(self.db.get_number_of_people(), 3)
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)

    def test_bulk_child_evidence_keeps_exact_provider_relationship(self) -> None:
        """Relationship evidence retains its CPR ID instead of a shared child link."""
        plan, settings, payloads = self.bulk_fixture(
            asc=1, include_notes=True, include_sources=True
        )
        for payload in payloads.values():
            for relationship in payload.get("childAndParentsRelationships", []):
                relationship["notes"] = [{"text": "Direct relationship note"}]
                relationship["sources"] = [{"descriptionId": "BULK-SOURCE"}]
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        plan.selected_people.add("NEW-1")
        child = next(item for item in plan.relationships if item.kind == "child")
        child.selected = True
        child.parents = {"BULK-A"}
        for choice in child.fields:
            choice.selected = not choice.parent_id
        self.assertEqual(plan.apply(), 2)
        family = self.db.get_family_from_handle(
            next(iter(self.db.get_family_handles()))
        )
        reference = family.get_child_ref_list()[0]
        self.assertFalse(reference.get_citation_list())
        self.assertFalse(reference.get_note_list())
        assertion = parent_assertion_attribute(family, child.value, child.parents)
        self.assertEqual(len(assertion.get_citation_list()), 1)
        self.assertEqual(len(assertion.get_note_list()), 1)
        self.assertFalse(family.get_citation_list())
        self.assertFalse(family.get_note_list())
        for handle in self.db.get_person_handles():
            person = self.db.get_person_from_handle(handle)
            self.assertFalse(person.get_citation_list())
            self.assertFalse(person.get_note_list())
        self.assertEqual(
            self.db.get_note_from_handle(assertion.get_note_list()[0]).get(),
            "Direct relationship note",
        )
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_notes(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)

    def test_bulk_parent_assertion_ownership_repeat_and_gedcom_roundtrip(self) -> None:
        """Per-parent facts retain evidence, repeat safely and survive GEDCOM import."""
        from io import StringIO
        from gramps.cli.user import User
        from gramps.plugins.export.exportgedcom import GedcomWriter
        from gramps.plugins.importer.importgedcom import importData

        plan, settings, payloads = self.bulk_fixture(
            asc=1, include_notes=True, include_sources=True
        )
        for payload in payloads.values():
            for relation in payload.get("childAndParentsRelationships", []):
                relation["parent1Facts"][0].update(
                    {
                        "id": "ADOPTION-A",
                        "date": {"formal": "+1900"},
                        "notes": [{"text": "Evidence only for parent A"}],
                        "sources": [{"descriptionId": "BULK-SOURCE"}],
                    }
                )
                relation["parent2Facts"] = [
                    {
                        "id": "BIOLOGICAL-B",
                        "type": "http://gedcomx.org/BiologicalParent",
                        "notes": [{"text": "Unselected parent B evidence"}],
                    }
                ]
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        plan.selected_people.add("NEW-1")
        relation = next(item for item in plan.relationships if item.kind == "child")
        relation.selected, relation.parents = True, {"BULK-A", "BULK-B"}
        for field in relation.fields:
            field.selected = field.parent_id == "BULK-A"
        plan.apply()
        family = self.db.get_family_from_handle(
            next(iter(self.db.get_family_handles()))
        )
        scoped = [
            item for item in family.get_attribute_list() if item.get_citation_list()
        ]
        self.assertEqual(len(scoped), 1)
        self.assertIn("BULK-A / fact:ADOPTION-A", scoped[0].get_value())
        self.assertNotIn("BULK-B", scoped[0].get_value())
        self.assertFalse(family.get_child_ref_list()[0].get_citation_list())
        self.assertFalse(family.get_citation_list())
        notes_before = self.db.get_number_of_notes()
        self.assertFalse(
            any(
                "Unselected" in self.db.get_note_from_handle(handle).get()
                for handle in self.db.get_note_handles()
            )
        )
        repeat = BulkImport(self.state, None, plan.session, fsid="NEW-1")
        repeat.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        again = next(item for item in repeat.relationships if item.kind == "child")
        again.selected, again.parents = True, {"BULK-A", "BULK-B"}
        for field in again.fields:
            field.selected = field.parent_id == "BULK-A"
        repeat.apply()
        self.assertEqual(self.db.get_number_of_notes(), notes_before)
        self.assertEqual(self.db.get_number_of_families(), 1)
        user = User(error=Mock(), callback=Mock())
        user._fileout = StringIO()
        path = str(Path(self.directory.name) / "parent-evidence.ged")
        GedcomWriter(self.db, user).write_gedcom_file(path)
        self.assertIn("1 FACT FSCP/1:", Path(path).read_text(encoding="utf-8"))
        with TemporaryDirectory() as folder:
            restored = SQLite()
            restored.load(folder)
            try:
                importData(restored, path, user)
                imported = restored.get_family_from_handle(
                    next(iter(restored.get_family_handles()))
                )
                attributes = [
                    item
                    for item in imported.get_attribute_list()
                    if item.get_value() == scoped[0].get_value()
                ]
                self.assertEqual(len(attributes), 1)
                self.assertEqual(len(attributes[0].get_citation_list()), 1)
                texts = [
                    restored.get_note_from_handle(handle).get()
                    for handle in attributes[0].get_note_list()
                ]
                self.assertTrue(
                    any("Evidence only for parent A" in text for text in texts)
                )
                self.assertTrue(any("1900" in text for text in texts))
            finally:
                restored.close()

    def test_bulk_parent_evidence_requires_its_parent_and_assertion(self) -> None:
        """Parent-specific evidence never rides on selection of another parent."""
        plan, settings, payloads = self.bulk_fixture(asc=1, include_notes=True)
        for payload in payloads.values():
            for relation in payload.get("childAndParentsRelationships", []):
                relation["parent1Facts"][0]["notes"] = [{"text": "Parent A note"}]
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        relation = next(item for item in plan.relationships if item.kind == "child")
        relation.selected, relation.parents = True, {"BULK-B"}
        next(item for item in relation.fields if item.kind == "note").selected = True
        with self.assertRaises(ValidationError):
            plan.apply()
        relation.parents.add("BULK-A")
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_notes(), 0)

    def test_bulk_parent_source_media_stays_on_exact_assertion_through_undo_redo(
        self,
    ) -> None:
        """A parent source file follows its assertion without changing the original."""
        item = self.local_attachment()
        plan, settings, payloads = self.bulk_fixture(asc=1, include_sources=True)
        for payload in payloads.values():
            for relation in payload.get("childAndParentsRelationships", []):
                relation["parent1Facts"][0]["sources"] = [
                    {"descriptionId": "BULK-SOURCE"}
                ]
                relation["parent2Facts"] = [
                    {
                        "type": "http://gedcomx.org/BiologicalParent",
                        "sources": [{"descriptionId": "BULK-SOURCE"}],
                    }
                ]
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        plan.selected_people.add("NEW-1")
        relationship = next(item for item in plan.relationships if item.kind == "child")
        relationship.selected = True
        relationship.parents = {"BULK-A", "BULK-B"}
        parent_source = next(
            field
            for field in relationship.fields
            if field.kind == "source" and field.parent_id == "BULK-A"
        )
        parent_assertion = next(
            field
            for field in relationship.fields
            if field.kind == "parent_fact"
            and field.parent_id == "BULK-A"
            and review_value(field.value) == review_value(parent_source.owner)
        )
        parent_assertion.selected = True
        parent_source.selected = True
        parent_source.files.append(item)

        self.assertEqual(plan.apply(), 3)
        family = self.db.get_family_from_handle(
            next(iter(self.db.get_family_handles()))
        )
        assertions = [
            attribute
            for attribute in family.get_attribute_list()
            if "BULK-A" in attribute.get_value() and attribute.get_citation_list()
        ]
        self.assertEqual(len(assertions), 1)
        self.assertNotIn("BULK-B", assertions[0].get_value())
        citation = self.db.get_citation_from_handle(
            assertions[0].get_citation_list()[0]
        )
        media = self.db.get_media_from_handle(
            citation.get_media_list()[0].require_reference_handle()
        )
        managed_file = Path(media_path_full(self.db, media.get_path()))
        self.assertEqual(managed_file.read_bytes(), item.path.read_bytes())
        self.assertTrue(item.path.is_file())
        self.assertFalse(family.get_citation_list())
        self.assertFalse(family.get_child_ref_list()[0].get_citation_list())

        self.db.undo()
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(self.db.get_number_of_media(), 0)
        self.assertTrue(item.path.is_file())
        self.assertTrue(managed_file.is_file())
        self.db.redo()
        restored_family = self.db.get_family_from_handle(family.handle)
        restored_assertion = next(
            attribute
            for attribute in restored_family.get_attribute_list()
            if "BULK-A" in attribute.get_value() and attribute.get_citation_list()
        )
        restored_citation = self.db.get_citation_from_handle(
            restored_assertion.get_citation_list()[0]
        )
        restored_media = self.db.get_media_from_handle(
            restored_citation.get_media_list()[0].require_reference_handle()
        )
        self.assertEqual(
            Path(media_path_full(self.db, restored_media.get_path())).read_bytes(),
            item.path.read_bytes(),
        )

    def test_parent_assertion_locator_handles_missing_ids_and_distinct_cprs(
        self,
    ) -> None:
        """Fallback fact keys ignore evidence order; separate CPRs stay separate."""
        plan = self.relative_plan()
        relation = plan.relationships[0].value
        fact = next(iter(relation.parent1Facts))
        fact.id = ""
        family = Family()
        first = parent_assertion_attribute(family, relation, {"PARENT-A"}, fact)
        note = deserializer.Note()
        note.text = "New evidence"
        fact.notes.add(note)
        self.assertIs(
            parent_assertion_attribute(family, relation, {"PARENT-A"}, fact), first
        )
        self.assertIsNot(
            parent_assertion_attribute(family, relation, {"PARENT-B"}, fact), first
        )
        relation.id = "OTHER-CPR"
        self.assertIsNot(
            parent_assertion_attribute(family, relation, {"PARENT-A"}, fact), first
        )

    def test_parent_source_inspector_excludes_unrelated_coparent(self) -> None:
        """A source on parent1's assertion does not imply support for parent2."""
        from gramps.gui.fs.sourceinspector import attached_people

        plan = self.relative_plan()
        relation = plan.relationships[0].value
        source = deserializer.SourceReference()
        source.descriptionId = "PARENT-A-SOURCE"
        next(iter(relation.parent1Facts)).sources = {source}
        context = deserializer.Person()
        context._parentsCP = {relation}
        self.assertEqual(
            attached_people(context, "PARENT-A-SOURCE"), ["PARENT-A", "TEST-1"]
        )

    def test_selected_note_revision_retains_earlier_shared_content(self) -> None:
        """Revised provider text is retained separately; exact repeats reuse it."""
        from gramps.gen.fs.fs_import.notes import add_note

        incoming = deserializer.Note()
        incoming.id, incoming.text = "SAME-NOTE", "Earlier text"
        with DbTxn("Scoped note fixture", self.db) as txn:
            earlier = add_note(self.db, txn, incoming, [])
            incoming.text = "Revised text"
            revised = add_note(self.db, txn, incoming, [earlier.handle])
            repeated = add_note(
                self.db, txn, incoming, [earlier.handle, revised.handle]
            )
        self.assertNotEqual(earlier.handle, revised.handle)
        self.assertEqual(revised.handle, repeated.handle)
        self.assertEqual(
            self.db.get_note_from_handle(earlier.handle).get(), "\ufeffEarlier text"
        )
        self.db.undo()
        self.assertEqual(self.db.get_number_of_notes(), 0)

    def test_relative_child_evidence_requires_selected_link_and_parent(self) -> None:
        """Orphan evidence and a late source failure cannot leave partial relatives."""
        plan = self.relative_plan()
        relationship = plan.relationships[0]
        note = deserializer.Note()
        note.text = "Parent-link evidence"
        relationship.value.notes = {note}
        relationship.fields = plan.profile_choices(relationship.value)
        relationship.fields[0].selected = True
        with self.assertRaises(ValidationError):
            plan.apply()
        relationship.selected = True
        with self.assertRaises(ValidationError):
            plan.apply()
        relationship.parents = {"PARENT-A"}
        with patch.object(
            plan, "apply_profile", side_effect=ValidationError("Fixture failure")
        ):
            with self.assertRaises(ValidationError):
                plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_notes(), 0)

    def test_child_source_inspector_retains_provider_relationship_scope(self) -> None:
        """CPR sources identify their actual child and parent attachment context."""
        from gramps.gui.fs.sourceinspector import attached_people

        plan = self.relative_plan()
        relationship = plan.relationships[0].value
        source = deserializer.SourceReference()
        source.descriptionId = "CHILD-EVIDENCE"
        relationship.sources = {source}
        context = deserializer.Person()
        context._parentsCP = {relationship}
        attachments = list(fs_utils.source_attachments(context))
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].owner_kind, "ChildAndParentsRelationship")
        self.assertEqual(attachments[0].owner_id, "CPR-REVIEW")
        self.assertEqual(
            attached_people(context, "CHILD-EVIDENCE"),
            ["PARENT-A", "PARENT-B", "TEST-1"],
        )

    def test_bulk_late_failure_rolls_back_couple_and_people(self) -> None:
        """A failed later child link cannot leave earlier couple or person writes."""
        plan, settings, payloads = self.bulk_fixture(asc=1)
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        for choice in plan.relationships:
            choice.selected = True
        before = dict(fs_utils.FS_INDEX_PEOPLE)
        with patch(
            "gramps.gui.fs.relatives.ReviewedRelationshipImporter.add_child",
            side_effect=ValidationError("Fixture failure"),
        ):
            with self.assertRaises(ValidationError):
                plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(fs_utils.FS_INDEX_PEOPLE, before)

    def test_bulk_generation_boundaries_spouses_and_relationship_option(self) -> None:
        """Generation traversal does not pull an unticked spouse or implicit parent link."""
        for spouses in (False, True):
            plan, settings, payloads = self.bulk_fixture(
                include_spouses=spouses, import_cpr=False
            )
            payloads["/platform/tree/persons/NEW-1"]["relationships"].append(
                {
                    "id": "ROOT-SPOUSE",
                    "type": "http://gedcomx.org/Couple",
                    "person1": {"resourceId": "NEW-1"},
                    "person2": {"resourceId": "BULK-SPOUSE"},
                }
            )
            plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
            self.assertEqual(
                set(plan.profiles), {"NEW-1", "BULK-SPOUSE"} if spouses else {"NEW-1"}
            )
            self.assertTrue(
                all(choice.kind == "couple" for choice in plan.relationships)
            )

    def test_bulk_retrieval_rejects_account_change_and_missing_profile(self) -> None:
        """Retrieval cannot continue under a different account or partial identity."""
        plan, settings, payloads = self.bulk_fixture()

        def changed_account(path: str) -> dict[str, Any]:
            """Invalidate the captured authorisation before returning synthetic data."""
            plan.session.authorization_epoch += 1
            return payloads[path]

        with self.assertRaises(ValidationError):
            plan.prepare_batch(settings, changed_account, Mock())
        plan, settings, _payloads = self.bulk_fixture()
        with self.assertRaises(ValidationError):
            plan.prepare_batch(settings, lambda path: {}, Mock())
        self.assertEqual(self.db.get_number_of_people(), 1)

    def test_bulk_pages_preserve_selection_and_bound_native_widgets(self) -> None:
        """A large retrieved batch renders one page while retaining exact choices."""
        plan, settings, payloads = self.bulk_fixture()
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        for number in range(24):
            identifier = "PAGE-%02d" % number
            plan.profiles[identifier] = deepcopy(plan.profiles["NEW-1"])
            plan.profiles[identifier].id = identifier
            plan.locals[identifier] = None
            plan.choices[identifier] = deepcopy(plan.choices["NEW-1"])
        plan.choices["NEW-1"][0].selected = True
        with patch(
            "gramps.gui.fs.relatives.review_history",
            return_value=HintHistory("bulk-pages", Path(self.directory.name)),
        ):
            dialog = RelativeReviewDialog(plan, None)
            try:
                self.assertEqual(len(dialog.cards.get_children()), 8)
                dialog.cb_page(None, 1)
                self.assertTrue(plan.choices["NEW-1"][0].selected)
                self.assertEqual(len(dialog.cards.get_children()), 8)
                dialog.cb_page(None, -1)
                next(
                    item
                    for item in descendants(dialog.cards)
                    if isinstance(item, Gtk.Expander)
                    and item.get_label() == "Choose profile fields and evidence"
                ).set_expanded(True)
                selected = [
                    item
                    for item in descendants(dialog.cards)
                    if isinstance(item, Gtk.CheckButton) and item.get_active()
                ]
                self.assertEqual(len(selected), 1)
            finally:
                dialog.destroy()

    def test_bulk_gui_cancel_and_failure_restore_ui_without_success(self) -> None:
        """Downloaded records do not mean success, and every exit restores the cursor."""
        target = "gramps.gui.fs.fs_import.importer."
        for response, fails in (
            (Gtk.ResponseType.CANCEL, False),
            (Gtk.ResponseType.OK, True),
        ):
            plan, _settings, _payloads = self.bulk_fixture()
            caller = SimpleNamespace(dbstate=self.state, uistate=Mock())
            caller.uistate.get_active.return_value = self.person.handle
            with (
                patch(target + "FSG_Sync.ensure_session", return_value=True),
                patch(target + "BulkImport", return_value=plan),
                patch.object(plan, "prepare_batch"),
                patch.object(
                    plan,
                    "apply",
                    side_effect=ValidationError("Fixture failure") if fails else None,
                ) as apply,
                patch(target + "ProgressMeter") as progress,
                patch(target + "WarningDialog"),
                patch(target + "RelativeReviewDialog") as dialog,
            ):
                dialog.return_value.run.return_value = response
                progress.return_value.get_cancelled.return_value = False
                self.assertFalse(GuiImporter().import_tree(caller, "NEW-1"))
                self.assertEqual(apply.call_count, int(fails))
                caller.uistate.set_busy_cursor.assert_called_with(False)
                dialog.return_value.destroy.assert_called_once()
        with patch("gramps.gui.fs.actions.FSToGrampsImporter") as importer:
            importer.return_value.import_tree.return_value = False
            self.assertFalse(
                actions._run_bulk_import_from_options(
                    self.state, Mock(), None, "NEW-1", vars(_settings)
                )
            )

    def test_relative_review_partial_profile_and_one_undo(self) -> None:
        """A checked date and adoptive parent create one reversible operation."""
        plan = self.relative_plan()
        before = self.person.serialize()
        relationship = plan.relationships[0]
        relationship.selected = True
        relationship.parents = {"PARENT-A"}
        for choice in plan.choices["PARENT-A"]:
            choice.selected = choice.kind == "fact" and choice.fields == {"date"}
        self.assertEqual(plan.apply(), 1)
        parent = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["PARENT-A"])
        )
        event = self.db.get_event_from_handle(
            parent.get_event_ref_list()[0].require_reference_handle()
        )
        self.assertEqual(event.get_date_object().get_year(), 1901)
        self.assertEqual(event.get_description(), "")
        self.assertEqual(self.db.get_number_of_notes(), 0)
        self.assertNotIn("PARENT-B", fs_utils.FS_INDEX_PEOPLE)
        family = self.db.get_family_from_handle(parent.get_family_handle_list()[0])
        self.assertEqual(
            int(family.get_child_ref_list()[0].get_father_relation()),
            ChildRefType.ADOPTED,
        )
        self.assertEqual(
            int(family.get_child_ref_list()[0].get_mother_relation()),
            ChildRefType.UNKNOWN,
        )
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_relative_failure_rolls_back_every_profile_and_cache(self) -> None:
        """Failure after two staged imports cannot leave an orphaned person."""
        plan = self.relative_plan()
        relationship = plan.relationships[0]
        relationship.selected = True
        relationship.parents = {"PARENT-A", "PARENT-B"}
        original = dict(fs_utils.FS_INDEX_PEOPLE)
        with patch(
            "gramps.gui.fs.relatives.ReviewedRelationshipImporter.add_child",
            side_effect=ValidationError("Injected failure"),
        ):
            with self.assertRaises(ValidationError):
                plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(fs_utils.FS_INDEX_PEOPLE, original)

    def test_relative_review_rejects_account_change_before_or_during_apply(
        self,
    ) -> None:
        """The same session object with a new authorisation cannot apply old data."""
        plan = self.relative_plan()
        plan.choices["PARENT-A"][0].selected = True
        plan.session.authorization_epoch += 1
        with self.assertRaises(ValidationError):
            plan.apply()
        plan.session.authorization_epoch -= 1
        original_apply = plan.apply_profile

        def changed_account(*args: Any) -> None:
            """Simulate a nested callback changing authorisation mid-transaction."""
            original_apply(*args)
            plan.session.authorization_epoch += 1

        with patch.object(plan, "apply_profile", side_effect=changed_account):
            with self.assertRaises(ValidationError):
                plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)

    def test_relative_review_rejects_stale_profile_and_local_record(self) -> None:
        """Uncommitted local changes and refreshed provider content both invalidate."""
        plan = self.relative_plan()
        plan.choices["PARENT-A"][0].selected = True
        current = deserializer.Person.index["PARENT-A"]
        current.gender.type = "http://gedcomx.org/Female"
        with self.assertRaises(ValidationError):
            plan.apply()
        current.gender.type = "http://gedcomx.org/Male"
        with DbTxn("Change fixture", self.db) as txn:
            changed = self.db.get_person_from_handle(self.person.handle)
            changed.set_gender(Person.FEMALE)
            self.db.commit_person(changed, txn)
        plan.revision = self.db.has_changed
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)

    def test_relative_missing_selected_source_aborts_earlier_values(self) -> None:
        """Unavailable source content is never silently treated as imported."""
        plan = self.relative_plan()
        for choice in plan.choices["PARENT-A"]:
            choice.selected = choice.kind in {"fact", "source"}
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_events(), 1)

    def test_relative_note_without_provider_id_retains_text(self) -> None:
        """A provider note without an ID must not become an empty local note."""
        plan = self.relative_plan()
        for choice in plan.choices["PARENT-A"]:
            choice.selected = choice.kind == "note" and not choice.owner_kind
        self.assertEqual(plan.apply(), 1)
        notes = [
            self.db.get_note_from_handle(handle).get()
            for handle in self.db.get_note_handles()
        ]
        self.assertEqual(notes, ["Unticked person note"])

    def test_relative_native_review_screens_each_identity_without_writes(self) -> None:
        """Each relative is screened against their own record, never the focal one."""
        plan = self.relative_plan()
        before = self.db.has_changed
        with (
            TemporaryDirectory() as folder,
            patch(
                "gramps.gui.fs.relatives.review_history",
                return_value=HintHistory("relative-test", Path(folder)),
            ),
        ):
            dialog = RelativeReviewDialog(plan, None)
            dialog.show_all()
            try:
                reviews = [
                    widget
                    for widget in descendants(dialog)
                    if isinstance(widget, HintReview)
                ]
                self.assertEqual(len(reviews), 2)
                self.assertTrue(all(review.local is None for review in reviews))
                self.assertEqual(
                    {review.incoming.identifier for review in reviews},
                    {"PARENT-A", "PARENT-B"},
                )
                self.assertFalse(
                    dialog.get_widget_for_response(Gtk.ResponseType.OK).get_sensitive()
                )
                self.assertEqual(self.db.has_changed, before)
            finally:
                dialog.destroy()

    def test_parentage_keeps_unknown_custom_and_conflicting_assertions(self) -> None:
        """An absent or custom assertion cannot silently become biological."""
        self.assertEqual(int(parent_relationship_type([])), ChildRefType.UNKNOWN)
        custom = deserializer.Fact()
        custom.type = "data:,Custom care"
        self.assertEqual(str(parent_relationship_type([custom])), "data:,Custom care")
        biological = deserializer.Fact()
        biological.type = "http://gedcomx.org/BiologicalParent"
        with self.assertRaises(ValidationError):
            parent_relationship_type([custom, biological])

    def test_relative_retrieval_discards_deleted_cached_fields(self) -> None:
        """A refreshed profile and source replace obsolete cached collections."""
        prepared = self.relative_plan()
        plan = RelativeImport(self.state, self.person, prepared.session)
        fresh = deserializer.serialize_json(deserializer.Person.index["PARENT-A"])
        fresh["facts"], fresh["notes"], fresh["sources"] = [], [], []
        payloads = {
            "/platform/tree/persons/TEST-1/parents": {
                "childAndParentsRelationships": [
                    {
                        "id": "FRESH-CPR",
                        "child": {"resourceId": "TEST-1"},
                        "parent1": {"resourceId": "PARENT-A"},
                    }
                ]
            },
            "/platform/tree/persons/PARENT-A": {"persons": [fresh]},
        }
        fetch = Mock(side_effect=lambda path: deepcopy(payloads[path]))
        plan.prepare("parents", fetch)
        self.assertFalse(
            any(
                choice.kind in {"fact", "note", "source"} and not choice.owner_kind
                for choice in plan.choices["PARENT-A"]
            )
        )
        self.assertFalse(deserializer.Person.index["PARENT-A"].facts)
        plan.relationships[0].selected = True
        plan.relationships[0].parents = {"PARENT-A"}
        before_calls = fetch.call_count
        self.assertEqual(plan.apply(), 1)
        self.assertEqual(fetch.call_count, before_calls)

    def test_relative_retrieval_keeps_alternate_child_relationships(self) -> None:
        """Two provider assertions for one child must not become a single ID row."""
        prepared = self.relative_plan()
        plan = RelativeImport(self.state, self.person, prepared.session)
        people = {}
        for identifier in ("PARENT-A", "PARENT-B"):
            raw = deserializer.serialize_json(deserializer.Person.index[identifier])
            raw["sources"] = []
            people[identifier] = raw
        relationships = [
            {
                "id": "SET-A",
                "child": {"resourceId": "PARENT-A"},
                "parent1": {"resourceId": "TEST-1"},
                "parent2": {"resourceId": "PARENT-B"},
            },
            {
                "id": "SET-B",
                "child": {"resourceId": "PARENT-A"},
                "parent1": {"resourceId": "TEST-1"},
            },
        ]

        def fetch(path: str) -> dict[str, Any]:
            """Supply only the exact fictional requested endpoint."""
            if path.endswith("/children"):
                return {"childAndParentsRelationships": deepcopy(relationships)}
            return {"persons": [deepcopy(people[path.rsplit("/", 1)[-1]])]}

        plan.prepare("children", fetch)
        self.assertEqual(
            [choice.value.id for choice in plan.relationships], ["SET-A", "SET-B"]
        )
        plan.relationships[1].selected = True
        self.assertEqual(plan.apply(), 1)
        self.assertNotIn("PARENT-B", fs_utils.FS_INDEX_PEOPLE)

    def test_relative_retrieval_rejects_changed_relationship(self) -> None:
        """A later response cannot silently change an already displayed link."""
        prepared = self.relative_plan()
        plan = RelativeImport(self.state, self.person, prepared.session)
        raw = deserializer.serialize_json(deserializer.Person.index["PARENT-A"])
        original: dict[str, Any] = {
            "id": "CHANGED-CPR",
            "child": {"resourceId": "TEST-1"},
            "parent1": {"resourceId": "PARENT-A"},
        }
        changed = deepcopy(original)
        changed["parent1Facts"] = [{"type": "http://gedcomx.org/AdoptiveParent"}]
        fetch = Mock(
            side_effect=[
                {"childAndParentsRelationships": [original]},
                {"persons": [raw], "childAndParentsRelationships": [changed]},
            ]
        )
        with self.assertRaises(ValidationError):
            plan.prepare("parents", fetch)
        self.assertEqual(self.db.get_number_of_people(), 1)

    def test_relative_conflicting_parentage_rolls_back_entire_batch(self) -> None:
        """Competing biological/adoptive claims cannot collapse into the first link."""
        plan = self.relative_plan()
        first = plan.relationships[0]
        first.selected, first.parents = True, {"PARENT-A"}
        second = deepcopy(first)
        second.value.id = "OTHER-PARENTAGE"
        next(iter(second.value.parent1Facts)).type = (
            "http://gedcomx.org/BiologicalParent"
        )
        plan.relationships.append(second)
        with self.assertRaises(ValidationError):
            plan.apply()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)

    def test_relative_prepared_place_applies_without_transport(self) -> None:
        """A checked place keeps its hierarchy; Apply makes no provider request."""
        plan = self.relative_plan()
        place = deserializer.PlaceReference()
        place.id, place.original = "PLACE-1", "Fictional town"
        fetch = Mock(
            return_value={
                "places": [
                    {
                        "id": "PLACE-1",
                        "display": {"name": "Fictional town"},
                        "latitude": 0,
                        "longitude": 0,
                    }
                ]
            }
        )
        plan.prepare_place(place, fetch, set())
        choice = next(
            choice for choice in plan.choices["PARENT-A"] if choice.kind == "fact"
        )
        choice.value.place, choice.fields, choice.selected = place, {"place"}, True
        with patch.object(
            plan.session,
            "get_url",
            create=True,
            side_effect=AssertionError("Network during Apply"),
        ):
            self.assertEqual(plan.apply(), 1)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.db.get_number_of_places(), 1)
        self.db.undo()
        self.assertEqual(self.db.get_number_of_places(), 0)

    def test_reviewed_place_variants_and_period_survive_apply_and_undo(self) -> None:
        """The displayed variants and historical jurisdiction remain native values."""
        plan = self.relative_plan()
        reference = deserializer.PlaceReference()
        reference.id, reference.original = "HISTORIC-PLACE", "Old town"
        payloads: dict[str, dict[str, Any]] = {
            "/platform/places/description/HISTORIC-PLACE": {
                "places": [
                    {
                        "id": "HISTORIC-PLACE",
                        "display": {"name": "Old town"},
                        "names": [
                            {"value": "Old town", "lang": "en"},
                            {"value": "Altstadt", "lang": "de"},
                            {"value": "Altstadt", "lang": "de"},
                        ],
                        "temporalDescription": {
                            "formal": "+1800/+1899",
                            "original": "1800–1899",
                        },
                        "jurisdiction": {"resourceId": "HISTORIC-COUNTY"},
                    }
                ]
            },
            "/platform/places/description/HISTORIC-COUNTY": {
                "places": [
                    {
                        "id": "HISTORIC-COUNTY",
                        "display": {"name": "Old county"},
                    }
                ]
            },
        }
        plan.prepare_place(reference, lambda path: deepcopy(payloads[path]), set())
        caption = plan.place_caption(reference)
        self.assertIn("Altstadt [de]", caption)
        self.assertIn("Old county", caption)
        self.assertIn("1800", caption)
        choice = next(item for item in plan.choices["PARENT-A"] if item.kind == "fact")
        choice.value.place, choice.fields, choice.selected = reference, {"place"}, True
        plan.apply()
        places = [
            self.db.get_place_from_handle(handle)
            for handle in self.db.get_place_handles()
        ]
        place = next(
            item for item in places if item.get_name().get_value() == "Old town"
        )
        self.assertEqual(place.get_name().get_language(), "en")
        self.assertEqual(
            [item.get_value() for item in place.get_alternative_names()], ["Altstadt"]
        )
        period = place.get_name().get_date_object()
        self.assertEqual(period.get_year(), 1800)
        self.assertEqual(place.get_placeref_list()[0].get_date_object(), period)
        self.db.undo()
        self.assertEqual(self.db.get_number_of_places(), 0)

    def test_reviewed_place_retains_text_only_period_and_existing_metadata(
        self,
    ) -> None:
        """Unknown periods stay verbatim; using a linked place never overwrites it."""
        names = reviewed_place_names(
            {"temporalDescription": {"original": "Before the parish split"}}, "Town"
        )
        self.assertEqual(
            names[0].get_date_object().get_text(), "Before the parish split"
        )
        plan = self.relative_plan()
        reference = deserializer.PlaceReference()
        reference.id, reference.original = "LOCAL-PLACE", "Incoming town"
        from gramps.gen.lib import Place, PlaceName, Url

        place = Place()
        place.set_name(PlaceName(value="Keep local town"))
        url = Url()
        url.set_type("FamilySearch")
        url.set_path(
            "https://api.familysearch.org/platform/places/description/LOCAL-PLACE"
        )
        place.add_url(url)
        with DbTxn("Existing place fixture", self.db) as txn:
            self.db.add_place(place, txn)
        plan.revision = self.db.has_changed
        fetch = Mock(side_effect=AssertionError("Existing place must not be fetched"))
        plan.prepare_place(reference, fetch, set())
        self.assertIn("Keep local town", plan.place_caption(reference))
        with DbTxn("Use existing place", self.db) as txn:
            self.assertEqual(plan.apply_place(reference, txn, {}), place.handle)
        self.assertEqual(
            self.db.get_place_from_handle(place.handle).serialize(), place.serialize()
        )

    def test_relative_nested_name_note_keeps_its_owner(self) -> None:
        """A selected name note belongs to that name, not to the whole profile."""
        plan = self.relative_plan()
        for choice in plan.choices["PARENT-A"]:
            choice.selected = (choice.kind == "name" and choice.value.preferred) or (
                choice.kind == "note"
                and choice.owner_kind == "name"
                and choice.owner.preferred
            )
        self.assertEqual(plan.apply(), 1)
        parent = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["PARENT-A"])
        )
        self.assertFalse(parent.get_note_list())
        notes = parent.get_primary_name().get_note_list()
        self.assertEqual(len(notes), 1)
        self.assertEqual(
            self.db.get_note_from_handle(notes[0]).get(), "Unticked name note"
        )

    def test_relative_shared_source_attaches_without_rewriting_evidence(self) -> None:
        """New profile evidence cannot overwrite a shared citation already in use."""
        source = Source()
        source.set_title("Keep local source title")
        citation = Citation()
        citation.set_page("Keep local citation")
        attribute = SrcAttribute()
        attribute.set_type("_FSFTID")
        attribute.set_value("UNTICKED-SOURCE")
        citation.add_attribute(attribute)
        with DbTxn("Shared citation fixture", self.db) as txn:
            self.db.add_source(source, txn)
            citation.set_reference_handle(source.handle)
            self.db.add_citation(citation, txn)
        original = deepcopy(citation.serialize())
        plan = self.relative_plan()
        incoming = deserializer.SourceDescription()
        deserializer.parse(
            incoming,
            {
                "id": "UNTICKED-SOURCE",
                "titles": [{"value": "Different incoming title"}],
            },
        )
        deserializer.SourceDescription._index[incoming.id] = incoming
        self.addCleanup(deserializer.SourceDescription._index.pop, incoming.id, None)
        plan = RelativeImport(self.state, self.person, plan.session)
        plan.freeze({"TEST-1", "PARENT-A", "PARENT-B"})
        for choice in plan.choices["PARENT-A"]:
            choice.selected = choice.kind == "source" and not choice.owner_kind
        self.assertEqual(plan.apply(), 1)
        parent = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["PARENT-A"])
        )
        self.assertEqual(parent.get_citation_list(), [citation.handle])
        self.assertEqual(
            self.db.get_citation_from_handle(citation.handle).serialize(), original
        )
        self.assertEqual(
            self.db.get_source_from_handle(source.handle).get_title(),
            "Keep local source title",
        )

    def test_relative_actions_all_route_through_the_same_review(self) -> None:
        """Every legacy parent/child/spouse entrypoint uses the reviewed boundary."""
        with (
            patch(
                "gramps.gui.fs.actions.review_relatives", return_value=False
            ) as review,
            patch("gramps.gui.fs.actions._bind_global_session"),
        ):
            for kind in ("parents", "children", "spouses"):
                getattr(actions, "import_" + kind)(
                    self.state, Mock(), [], self.person, Mock(), None
                )
                self.assertEqual(review.call_args.args[4], kind)
            self.assertEqual(review.call_count, 3)

    def test_checked_parent_imports_only_identity_and_undoes_once(self) -> None:
        """Unticked other parent, names, dates, notes and sources are never copied."""
        row = self.reviewed_relative("PARENT-A", "father")
        self.reviewed_relative("PARENT-B", "mother")
        relationship = deserializer.ChildAndParentsRelationship()
        deserializer.parse(
            relationship,
            {
                "id": "CPR-SELECTED",
                "parent1": {"resourceId": "PARENT-A"},
                "parent2": {"resourceId": "PARENT-B"},
                "child": {"resourceId": "TEST-1"},
            },
        )
        self.incoming._parentsCP = {relationship}
        before = self.person.serialize()
        self.assertEqual(self.modern_apply([row]), 1)
        self.assertEqual(self.db.get_number_of_people(), 2)
        self.assertNotIn("PARENT-B", fs_utils.FS_INDEX_PEOPLE)
        parent = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["PARENT-A"])
        )
        self.assertEqual(parent.get_primary_name().get_surname(), "PARENT-A")
        self.assertFalse(parent.get_alternate_names())
        self.assertFalse(parent.get_event_ref_list())
        self.assertEqual(self.db.get_number_of_notes(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(self.db.get_number_of_events(), 1)
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_checked_child_does_not_import_unticked_coparent(self) -> None:
        """Accepting a child can create a single-parent family without extra people."""
        row = self.reviewed_relative("CHILD-A", "child")
        self.reviewed_relative("COPARENT", "spouse")
        relationship = deserializer.ChildAndParentsRelationship()
        deserializer.parse(
            relationship,
            {
                "id": "CPR-CHILD",
                "parent1": {"resourceId": "TEST-1"},
                "parent2": {"resourceId": "COPARENT"},
                "child": {"resourceId": "CHILD-A"},
            },
        )
        self.incoming._childrenCP = {relationship}
        self.assertEqual(self.modern_apply([row]), 1)
        self.assertEqual(self.db.get_number_of_people(), 2)
        self.assertNotIn("COPARENT", fs_utils.FS_INDEX_PEOPLE)
        self.assertEqual(self.db.get_number_of_notes(), 0)

    def test_checked_spouse_keeps_couple_evidence_unselected(self) -> None:
        """A couple link does not implicitly import its facts, notes or citations."""
        row = self.reviewed_relative("SPOUSE-A", "spouse")
        couple = deserializer.Relationship()
        deserializer.parse(
            couple,
            {
                "id": "COUPLE-A",
                "person1": {"resourceId": "TEST-1"},
                "person2": {"resourceId": "SPOUSE-A"},
                "notes": [{"text": "Unticked couple note"}],
                "sources": [{"descriptionId": "UNTICKED-SOURCE"}],
            },
        )
        couple.facts = {deepcopy(self.fact)}
        self.incoming._spouses = {couple}
        self.assertEqual(self.modern_apply([row]), 1)
        self.assertEqual(self.db.get_number_of_families(), 1)
        self.assertEqual(self.db.get_number_of_events(), 1)
        self.assertEqual(self.db.get_number_of_notes(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)

    def test_changed_relative_identity_rejects_before_fact_writes(self) -> None:
        """The displayed relative snapshot is checked before any accepted changes."""
        row = self.reviewed_relative("PARENT-A", "father")
        deserializer.Person.index["PARENT-A"].gender.type = "http://gedcomx.org/Female"
        with self.assertLogs(TARGET.rstrip("."), level="WARNING"):
            self.assertEqual(self.modern_apply([merge_row(), row]), 0)
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_events(), 1)

    def test_snapshot_ignores_set_order_but_preserves_sequence_order(self) -> None:
        """Copies of unchanged provider sets do not create false stale reviews."""
        self.reviewed_relative("SNAPSHOT", "father")
        relative = deserializer.Person.index["SNAPSHOT"]
        original = provider_review_state(relative)
        for _iteration in range(20):
            self.assertEqual(provider_review_state(deepcopy(relative)), original)
        self.assertNotEqual(review_value(["a", "b"]), review_value(["b", "a"]))
        # Real stored changes remain visible, including nested conclusions.
        relative.gender.type = "http://gedcomx.org/Female"
        self.assertNotEqual(provider_review_state(relative), original)

    def test_reviewed_parent_role_preserves_conflicting_local_gender(self) -> None:
        """Incoming parent role is honoured without rewriting local gender."""
        for kind, incoming_gender, local_gender in (
            ("father", "Male", Person.FEMALE),
            ("mother", "Female", Person.MALE),
        ):
            with self.subTest(kind=kind):
                self.person = self.db.get_person_from_handle(self.person.handle)
                identifier = "ROLE-" + kind
                self.reviewed_relative(identifier, kind)
                relative = deserializer.Person.index[identifier]
                relative.gender.type = "http://gedcomx.org/" + incoming_gender
                row = merge_row(kind)
                row.fs_id = identifier
                row.relative_state = review_value(relationship_identity(relative))
                local = Person()
                local.set_gender(local_gender)
                attr = Attribute()
                attr.set_type("_FSFTID")
                attr.set_value(identifier)
                local.add_attribute(attr)
                with DbTxn("Fictional existing parent", self.db) as txn:
                    self.db.add_person(local, txn)
                fs_utils.FS_INDEX_PEOPLE[identifier] = local.handle
                relationship = deserializer.ChildAndParentsRelationship()
                deserializer.parse(
                    relationship,
                    {
                        "id": "ROLE-CPR-" + kind,
                        "parent1": {"resourceId": identifier},
                        "child": {"resourceId": "TEST-1"},
                    },
                )
                self.incoming._parentsCP = {relationship}
                self.assertEqual(self.modern_apply([row]), 1)
                fresh = self.db.get_person_from_handle(local.handle)
                self.assertEqual(fresh.gender, local_gender)
                family = self.db.get_family_from_handle(
                    fresh.get_family_handle_list()[0]
                )
                self.assertEqual(
                    (
                        family.get_father_handle()
                        if kind == "father"
                        else family.get_mother_handle()
                    ),
                    local.handle,
                )

    def test_child_resolution_uses_reviewed_couple_and_rejects_ambiguity(self) -> None:
        """The same child in two couples cannot resolve to the first iteration."""
        row = self.reviewed_relative("CHILD-A", "child")
        relationships = []
        couples = []
        for number in (1, 2):
            couple = deserializer.Relationship()
            deserializer.parse(
                couple,
                {
                    "id": "COUPLE-" + str(number),
                    "person1": {"resourceId": "TEST-1"},
                    "person2": {"resourceId": "OTHER-" + str(number)},
                },
            )
            couples.append(couple)
            relationship = deserializer.ChildAndParentsRelationship()
            deserializer.parse(
                relationship,
                {
                    "id": "CPR-" + str(number),
                    "parent1": {"resourceId": "TEST-1"},
                    "parent2": {"resourceId": "OTHER-" + str(number)},
                    "child": {"resourceId": "CHILD-A"},
                },
            )
            relationships.append(relationship)
        self.incoming._spouses = set(couples)
        self.incoming._childrenCP = set(relationships)
        row.fs_extra = "COUPLE-2"
        self.assertIs(
            self.mixin._fs_child_parent_for_row(self.incoming, row, reviewed=True),
            relationships[1],
        )
        row.fs_extra = ""
        with self.assertRaises(ValidationError):
            self.mixin._fs_child_parent_for_row(self.incoming, row, reviewed=True)

    def test_conflicting_couple_rolls_back_new_spouse_and_facts(self) -> None:
        """An occupied same-ID couple cannot silently leave the new spouse unlinked."""
        row = self.reviewed_relative("SPOUSE-C", "spouse")
        other = Person()
        family = Family()
        with DbTxn("Fictional conflicting couple", self.db) as txn:
            self.db.add_person(other, txn)
            family.set_father_handle(self.person.handle)
            family.set_mother_handle(other.handle)
            attr = Attribute()
            attr.set_type("_FSFTID")
            attr.set_value("SAME-COUPLE")
            family.add_attribute(attr)
            self.db.add_family(family, txn)
            self.person.add_family_handle(family.handle)
            self.db.commit_person(self.person, txn)
            other.add_family_handle(family.handle)
            self.db.commit_person(other, txn)
        couple = deserializer.Relationship()
        deserializer.parse(
            couple,
            {
                "id": "SAME-COUPLE",
                "person1": {"resourceId": "TEST-1"},
                "person2": {"resourceId": "SPOUSE-C"},
            },
        )
        self.incoming._spouses = {couple}
        original = family.serialize()
        indexes = dict(fs_utils.FS_INDEX_PEOPLE)
        with self.assertLogs(TARGET.rstrip("."), level="WARNING"):
            self.assertEqual(self.modern_apply([merge_row(), row]), 0)
        self.assertEqual(
            self.db.get_family_from_handle(family.handle).serialize(), original
        )
        self.assertEqual(self.db.get_number_of_people(), 2)
        self.assertEqual(fs_utils.FS_INDEX_PEOPLE, indexes)

    def test_later_relationship_failure_rolls_back_people_and_indexes(self) -> None:
        """The whole batch rolls back if a later selected relationship is invalid."""
        first = self.reviewed_relative("PARENT-A", "father")
        second = self.reviewed_relative("PARENT-B", "mother")
        relationship = deserializer.ChildAndParentsRelationship()
        deserializer.parse(
            relationship,
            {
                "id": "CPR-A",
                "parent1": {"resourceId": "PARENT-A"},
                "child": {"resourceId": "TEST-1"},
            },
        )
        self.incoming._parentsCP = {relationship}
        before = dict(fs_utils.FS_INDEX_PEOPLE)
        with self.assertLogs(TARGET.rstrip("."), level="WARNING"):
            self.assertEqual(self.modern_apply([first, second]), 0)
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_families(), 0)
        self.assertEqual(fs_utils.FS_INDEX_PEOPLE, before)

    def test_checked_name_does_not_copy_unticked_name_notes(self) -> None:
        """Accepting a preferred name cannot silently import nested notes."""
        self.reviewed_relative("NAME-OWNER", "father")
        incoming = deserializer.Person.index["NAME-OWNER"]
        self.incoming.names = incoming.names
        row = merge_row("primary_name", "")
        row.fs_id = incoming.preferred_name().id
        self.assertEqual(self.modern_apply([row]), 1)
        self.assertEqual(self.db.get_number_of_notes(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle)
            .get_primary_name()
            .get_surname(),
            "NAME-OWNER",
        )

    def test_source_placeholder_is_not_selectable_but_metadata_is(self) -> None:
        """ID-only cache entries stay disabled; real metadata and provenance survive."""
        placeholder = deserializer.SourceDescription()
        placeholder.id = "EMPTY-SOURCE"
        source = deserializer.SourceDescription()
        source.id = "METADATA-SOURCE"
        title = deserializer.TextValue()
        title.value = "Fictional catalogue entry"
        source.titles.add(title)
        for identifier in (placeholder.id, source.id):
            reference = deserializer.SourceReference()
            deserializer.parse(
                reference,
                {
                    "descriptionId": identifier,
                    "attribution": {
                        "modified": 1000,
                        "contributor": {"resourceId": "FICTIONAL-CONTRIBUTOR"},
                    },
                    "tags": [{"resource": "http://gedcomx.org/Birth"}],
                },
            )
            self.incoming.sources.add(reference)
        with patch.dict(
            deserializer.SourceDescription._index,
            {placeholder.id: placeholder, source.id: source},
        ):
            choices = SourceSelection(
                self.db, self.person, self.incoming, Mock(), Mock()
            )
            try:
                choices.select_all(True)
                self.assertEqual(
                    [item.identifier for item in choices.selected()], [source.id]
                )
                self.assertEqual(
                    choices.items()[0][:4],
                    (
                        source.id,
                        "1970-01-01T00:00:01Z",
                        "FICTIONAL-CONTRIBUTOR",
                        "Direct",
                    ),
                )
                choices.validate()
            finally:
                choices.destroy()

    def test_two_fields_create_one_missing_event(self) -> None:
        """Selections for one incoming fact share a single new event/reference."""
        before = self.db.get_number_of_events()
        self.assertEqual(self.apply([merge_row(), merge_row(field="description")]), 2)
        self.assertEqual(self.db.get_number_of_events(), before + 1)
        person = self.db.get_person_from_handle(self.person.handle)
        new = [
            self.db.get_event_from_handle(ref.require_reference_handle())
            for ref in person.get_event_ref_list()
            if ref.ref != self.event.handle
        ]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0].get_description(), "Incoming description")
        self.assertEqual(new[0].get_date_object().get_year(), 1901)

    def test_later_failure_rolls_back_records_and_importer_cache(self) -> None:
        """A failure after a real event mutation leaves no partial records or handles."""
        before = self.db.get_event_from_handle(self.event.handle).serialize()
        row = merge_row()
        row.gr_handle = self.event.handle

        def fail(*args: Any) -> bool:
            """Simulate a later importer failure after caching a native handle."""
            fs_utils.FS_INDEX_PEOPLE["not-committed"] = "aborted-handle"
            raise ValueError("Synthetic failure")

        with (
            patch.object(self.mixin, "_merge_name_row", side_effect=fail),
            self.assertLogs(TARGET.rstrip("."), level="WARNING"),
        ):
            self.assertEqual(self.apply([row, merge_row("name", "")]), 0)
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle).serialize(), before
        )
        self.assertNotIn("not-committed", fs_utils.FS_INDEX_PEOPLE)

    def test_stale_and_changed_tree_reject_before_mutation(self) -> None:
        """Changes during confirmation cannot apply a reviewed plan to another tree."""
        before = self.db.get_number_of_events()
        self.assertEqual(self.apply([merge_row()], revision=self.db.has_changed - 1), 0)

        def switch_tree() -> bool:
            """Simulate a nested confirmation loop changing the active tree."""
            self.state.db = Mock()
            return True

        self.assertEqual(self.apply([merge_row()], confirmation=switch_tree), 0)
        self.assertEqual(self.db.get_number_of_events(), before)

    def test_incoming_parent_row_imports_displayed_parent_and_supports_undo(
        self,
    ) -> None:
        """The real comparator, importer and transaction retain the reviewed identity."""
        from gramps.gen.fs.compare.comparators import compare_parents

        parent = deserializer.Person()
        deserializer.parse(
            parent,
            {
                "id": "INCOMING-PARENT",
                "gender": {"type": "http://gedcomx.org/Male"},
                "names": [
                    {
                        "preferred": True,
                        "nameForms": [
                            {
                                "fullText": "Fictional Father",
                                "parts": [
                                    {
                                        "type": "http://gedcomx.org/Given",
                                        "value": "Fictional",
                                    },
                                    {
                                        "type": "http://gedcomx.org/Surname",
                                        "value": "Father",
                                    },
                                ],
                            }
                        ],
                    }
                ],
            },
        )
        relationship = deserializer.ChildAndParentsRelationship()
        deserializer.parse(
            relationship,
            {
                "id": "CPR-1",
                "parent1": {"resourceId": "INCOMING-PARENT"},
                "child": {"resourceId": "TEST-1"},
            },
        )
        self.incoming._parentsCP = {relationship}
        deserializer.Person.index[parent.id] = parent
        before = self.person.serialize()
        before_count = self.db.get_number_of_people()
        with patch("gramps.gen.fs.compare.comparators._ensure_fs_people"):
            compared = next(
                row
                for row in compare_parents(self.db, self.person, self.incoming)
                if row.kind == "father"
            )
        row = self.mixin._merge_row_from_compare("Parents", compared)
        row.selected = True
        with patch.object(self.mixin, "_ensure_person_cached", create=True):
            self.assertEqual(self.apply([row]), 1)
        fresh = self.db.get_person_from_handle(self.person.handle)
        self.assertEqual(len(fresh.get_parent_family_handle_list()), 1)
        family = self.db.get_family_from_handle(
            fresh.get_parent_family_handle_list()[0]
        )
        father_handle = family.get_father_handle()
        if not father_handle:
            self.fail("Expected a recorded parent after import")
        father = self.db.get_person_from_handle(father_handle)
        self.assertEqual(fs_utils.get_fsftid(father), "INCOMING-PARENT")
        self.assertEqual(self.db.get_number_of_people(), before_count + 1)
        self.db.undo()
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )
        self.assertEqual(self.db.get_number_of_people(), before_count)

    def test_relationship_commit_does_not_lose_direct_changes(self) -> None:
        """The final old-person write must not overwrite a freshly imported family link."""

        def link_family(
            importer: Any, person: Person, incoming: Any, row: _FSMergeRow
        ) -> bool:
            """Emulate the native importer's reload-and-commit relationship contract."""
            fresh = self.db.get_person_from_handle(person.handle)
            family = Family()
            family.set_father_handle(fresh.handle)
            self.db.add_family(family, importer.txn)
            fresh.add_family_handle(family.handle)
            self.db.commit_person(fresh, importer.txn)
            return True

        with patch.object(self.mixin, "_merge_relative_row", side_effect=link_family):
            self.assertEqual(self.apply([merge_row(), merge_row("spouse", "")]), 2)
        fresh = self.db.get_person_from_handle(self.person.handle)
        self.assertEqual(len(fresh.get_family_handle_list()), 1)
        self.assertEqual(len(fresh.get_event_ref_list()), 2)

    def test_account_change_during_relative_import_rolls_back(self) -> None:
        """A late account change aborts actual database writes before commit."""
        before = self.db.get_person_from_handle(self.person.handle).serialize()
        event_count = self.db.get_number_of_events()

        def change_account(*args: Any) -> bool:
            """Simulate authentication changing inside a relative download."""
            lifecycle.invalidate()
            return True

        with (
            patch.object(self.mixin, "_merge_relative_row", side_effect=change_account),
            self.assertLogs(TARGET.rstrip("."), level="WARNING"),
        ):
            self.assertEqual(self.apply([merge_row(), merge_row("spouse", "")]), 0)
        self.assertEqual(self.db.get_number_of_events(), event_count)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_account_change_during_confirmation_rejects_merge(self) -> None:
        """A fresh login cannot authorise values reviewed using the previous account."""
        session = Mock(logged=True, authorization_epoch=4)
        before = self.db.get_number_of_events()

        def change_account() -> bool:
            """Emulate sign-out and sign-in during the nested confirmation loop."""
            session.authorization_epoch += 1
            return True

        with (
            patch(TARGET + "tree._fs_session", session),
            patch(TARGET + "QuestionDialog2") as question,
            patch(TARGET + "WarningDialog"),
        ):
            question.return_value.run.side_effect = change_account
            count = self.mixin._apply_selected_merge_rows(
                [merge_row()],
                self.person,
                "TEST-1",
                Mock(),
                expected_session=session,
                expected_epoch=4,
            )
        self.assertEqual(count, 0)
        self.assertEqual(self.db.get_number_of_events(), before)

    def test_source_batch_failure_rolls_back_every_selected_source(self) -> None:
        """A second source failure cannot leave the first source or citation behind."""
        mixin = SourceImportMixin()
        mixin.dbstate = self.state
        mixin.uistate = Mock()
        target = "gramps.gui.fs.person.mixins.source_import."

        def add_source(
            db: Any, txn: Any, sdid: str, person: Person, citations: Any
        ) -> Citation:
            """Create real records for the first row, then fail the second."""
            if sdid == "FAIL":
                raise ValueError("Fictional source failure")
            source = Source()
            source.set_title("Fictional source")
            db.add_source(source, txn)
            citation = Citation()
            citation.set_reference_handle(source.handle)
            db.add_citation(citation, txn)
            person.add_citation(citation.handle)
            return citation

        with (
            patch(target + "fs_import.add_source", side_effect=add_source),
            patch(target + "WarningDialog"),
            patch(target + "LOG"),
        ):
            self.assertEqual(
                mixin._import_fs_sources(
                    self.person, [("OK", "", "", "Direct"), ("FAIL", "", "", "Direct")]
                ),
                0,
            )
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertFalse(
            self.db.get_person_from_handle(self.person.handle).get_citation_list()
        )

    def test_source_import_uses_reviewed_person_after_navigation(self) -> None:
        """Changing the active person cannot redirect a previously reviewed source."""
        other = Person()
        source = Source()
        with DbTxn("Fictional alternative person", self.db) as txn:
            self.db.add_person(other, txn)
            self.db.add_source(source, txn)
        mixin = SourceImportMixin()
        mixin.dbstate = self.state
        mixin.uistate = Mock()
        mixin.uistate.get_active.return_value = other.handle

        def add_source(
            db: Any, txn: Any, sdid: str, person: Person, citations: Any
        ) -> Citation:
            """Attach one actual citation to the exact person chosen by the importer."""
            citation = Citation()
            citation.set_reference_handle(source.handle)
            db.add_citation(citation, txn)
            person.add_citation(citation.handle)
            return citation

        with patch(
            "gramps.gui.fs.person.mixins.source_import.fs_import.add_source",
            side_effect=add_source,
        ):
            self.assertEqual(
                mixin._import_fs_sources(self.person, [("OK", "", "", "Direct")]), 1
            )
        self.assertEqual(
            len(self.db.get_person_from_handle(self.person.handle).get_citation_list()),
            1,
        )
        self.assertFalse(
            self.db.get_person_from_handle(other.handle).get_citation_list()
        )

    def test_cache_rollback_cannot_restore_signed_out_identifiers(self) -> None:
        """An authorisation reset supersedes an import's old cache snapshot."""
        from gramps.gen.fs.fs_import.review import ImportCacheSnapshot

        fs_utils.FS_INDEX_PEOPLE["OLD-ACCOUNT"] = self.person.handle
        snapshot = ImportCacheSnapshot(self.db)
        lifecycle.invalidate()
        snapshot.restore()
        self.assertNotIn("OLD-ACCOUNT", fs_utils.FS_INDEX_PEOPLE)

    def import_scoped_sources(
        self,
        targets: dict[str, list[CitationTarget]],
        snapshots: dict[tuple[str, AnyHandle], Any] | None = None,
    ) -> int:
        """Exercise real storage with a deterministic offline source creator."""
        mixin = SourceImportMixin()
        mixin.dbstate = self.state
        mixin.uistate = Mock()

        def add_source(
            db: Any, txn: Any, sdid: str, attachment: Any, citations: Any
        ) -> Citation:
            """Add real evidence or fail the requested second source."""
            if sdid == "FAIL":
                raise ValueError("Fictional source failure")
            source = Source()
            source.set_title("Fictional source")
            db.add_source(source, txn)
            citation = Citation()
            citation.set_reference_handle(source.handle)
            attribute = SrcAttribute()
            attribute.set_type("_FSFTID")
            attribute.set_value(sdid)
            citation.add_attribute(attribute)
            db.add_citation(citation, txn)
            attachment.add_citation(citation.handle)
            return citation

        target = "gramps.gui.fs.person.mixins.source_import."
        with (
            patch(target + "fs_import.add_source", side_effect=add_source),
            patch(target + "WarningDialog"),
            patch(target + "LOG"),
        ):
            return mixin._import_fs_sources(
                self.person,
                [(identifier, "", "", "Direct") for identifier in targets],
                attachments=targets,
                expected_records=snapshots,
            )

    def test_source_scopes_share_citations_and_undo_as_one_batch(self) -> None:
        """Person, whole Event and participation scopes persist without extra links."""
        before = (self.person.serialize(), self.event.serialize())
        targets = {
            "PERSON": [CitationTarget("Person", self.person.handle)],
            "EVENT": [CitationTarget("Event", self.event.handle)],
            "PARTICIPATION": [
                CitationTarget("Person", self.person.handle, 0, self.event.handle)
            ],
        }
        self.assertEqual(self.import_scoped_sources(targets), 3)
        person = self.db.get_person_from_handle(self.person.handle)
        event = self.db.get_event_from_handle(self.event.handle)
        references = [
            person.get_citation_list(),
            event.get_citation_list(),
            person.get_event_ref_list()[0].get_citation_list(),
        ]
        self.assertEqual([len(items) for items in references], [1, 1, 1])
        self.assertEqual(len({items[0] for items in references}), 3)
        self.db.undo()
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(
            (
                self.db.get_person_from_handle(self.person.handle).serialize(),
                self.db.get_event_from_handle(self.event.handle).serialize(),
            ),
            before,
        )

    def test_source_distinguishes_repeated_participations_and_reuses_citation(
        self,
    ) -> None:
        """Two references to one event stay distinct; reuse preserves prior links."""
        reference = deepcopy(self.person.get_event_ref_list()[0])
        self.person.set_event_ref_list([deepcopy(reference), reference])
        with DbTxn("Two fictional participations", self.db) as txn:
            self.db.commit_person(self.person, txn)
        self.person = self.db.get_person_from_handle(self.person.handle)
        target = CitationTarget("Person", self.person.handle, 1, self.event.handle)
        self.assertEqual(self.import_scoped_sources({"ONE": [target]}), 1)
        self.person = self.db.get_person_from_handle(self.person.handle)
        first, second = self.person.get_event_ref_list()
        self.assertFalse(first.get_citation_list())
        self.assertEqual(len(second.get_citation_list()), 1)
        self.assertFalse(self.person.get_citation_list())
        self.assertEqual(
            self.import_scoped_sources(
                {"ONE": [CitationTarget("Event", self.event.handle)]}
            ),
            1,
        )
        self.assertEqual(self.db.get_number_of_citations(), 1)
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle).get_citation_list(),
            second.get_citation_list(),
        )

    def test_source_multiple_scopes_use_one_shared_citation(self) -> None:
        """Selecting several targets never duplicates the incoming evidence record."""
        targets = [
            CitationTarget("Person", self.person.handle),
            CitationTarget("Event", self.event.handle),
            CitationTarget("Person", self.person.handle, 0, self.event.handle),
        ]
        self.assertEqual(self.import_scoped_sources({"ONE": targets}), 1)
        self.assertEqual(self.db.get_number_of_citations(), 1)
        person = self.db.get_person_from_handle(self.person.handle)
        self.assertEqual(
            person.get_citation_list(),
            person.get_event_ref_list()[0].get_citation_list(),
        )
        self.assertEqual(
            person.get_citation_list(),
            self.db.get_event_from_handle(self.event.handle).get_citation_list(),
        )

    def test_source_family_scopes_preserve_person_and_shared_event(self) -> None:
        """Family references and whole family citations use the same cached owner."""
        family = Family()
        reference = EventRef()
        reference.ref = self.event.handle
        family.add_event_ref(reference)
        with DbTxn("Fictional family attachment fixture", self.db) as txn:
            self.db.add_family(family, txn)
            self.person.add_family_handle(family.handle)
            self.db.commit_person(self.person, txn)
        self.person = self.db.get_person_from_handle(self.person.handle)
        family = self.db.get_family_from_handle(family.handle)
        before = family.serialize()
        targets = [
            CitationTarget("Family", family.handle),
            CitationTarget("Family", family.handle, 0, self.event.handle),
        ]
        snapshots = {
            ("Family", family.handle): deepcopy(before),
            ("Event", self.event.handle): deepcopy(self.event.serialize()),
        }
        self.assertEqual(self.import_scoped_sources({"ONE": targets}, snapshots), 1)
        family = self.db.get_family_from_handle(family.handle)
        self.assertEqual(len(family.get_citation_list()), 1)
        self.assertEqual(
            family.get_citation_list(),
            family.get_event_ref_list()[0].get_citation_list(),
        )
        self.assertFalse(
            self.db.get_person_from_handle(self.person.handle).get_citation_list()
        )
        self.assertFalse(
            self.db.get_event_from_handle(self.event.handle).get_citation_list()
        )
        self.db.undo()
        self.assertEqual(
            self.db.get_family_from_handle(family.handle).serialize(), before
        )

    def test_source_failure_rolls_back_all_attachment_owners(self) -> None:
        """A later failure rolls back shared events and nested references together."""
        before = (self.person.serialize(), self.event.serialize())
        targets = [
            CitationTarget("Event", self.event.handle),
            CitationTarget("Person", self.person.handle, 0, self.event.handle),
        ]
        self.assertEqual(
            self.import_scoped_sources({"ONE": targets, "FAIL": targets}), 0
        )
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(
            (
                self.db.get_person_from_handle(self.person.handle).serialize(),
                self.db.get_event_from_handle(self.event.handle).serialize(),
            ),
            before,
        )

    def test_source_rejects_changed_event_even_without_revision_increment(self) -> None:
        """Event contents have their own baseline, independent of Person and revision."""
        snapshots = {("Event", self.event.handle): deepcopy(self.event.serialize())}
        self.event.set_description("Changed after review")
        with DbTxn("Change fictional event", self.db) as txn:
            self.db.commit_event(self.event, txn)
        self.assertEqual(
            self.import_scoped_sources(
                {"ONE": [CitationTarget("Event", self.event.handle)]}, snapshots
            ),
            0,
        )
        self.assertEqual(self.db.get_number_of_citations(), 0)

    def test_source_rejects_deleted_reordered_unrelated_and_empty_targets(self) -> None:
        """Invalid target plans fail before creating any source or citation."""
        for targets in (
            [],
            [CitationTarget("Person", self.person.handle, 8, self.event.handle)],
            [CitationTarget("Person", self.person.handle, 0, cast(Any, "missing"))],
            [CitationTarget("Person", cast(Any, "unrelated"))],
        ):
            with self.subTest(targets=targets):
                self.assertEqual(self.import_scoped_sources({"ONE": targets}), 0)
                self.assertEqual(self.db.get_number_of_citations(), 0)
        with DbTxn("Remove fictional event", self.db) as txn:
            self.db.remove_event(self.event.handle, txn)
        self.assertEqual(
            self.import_scoped_sources(
                {"ONE": [CitationTarget("Event", self.event.handle)]}
            ),
            0,
        )

    def run_source_review(
        self,
        close_tree: bool,
        select: bool = False,
        change_attachment: bool = False,
        change_provider: bool = False,
        change_epoch: bool = False,
    ) -> None:
        """Exercise the real source selection dialogue with only fictional payloads."""
        mixin: Any = SourcesDialogMixin()
        mixin.dbstate = self.state
        window = Gtk.Window()
        mixin.uistate = SimpleNamespace(window=window)
        mixin.CONFIG = Mock()
        mixin.CONFIG.get.return_value = ""
        mixin._collect_fs_sources = Mock(
            return_value=[("SOURCE-1", "Direct", "Fictional source", "", "", "", "")]
        )
        mixin._gather_sr_meta = Mock(return_value={})
        mixin._import_fs_sources = Mock(return_value=1)
        errors: list[Exception] = []
        visited = []
        test_session = SimpleNamespace(logged=True, authorization_epoch=1)

        def descendants(widget: Gtk.Widget) -> Any:
            """Visit GTK children without relying on screen coordinates."""
            yield widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    yield from descendants(child)

        def cb_review() -> bool:
            """Inspect default selections, then cancel through a real tree signal."""
            dialog = next(
                w
                for w in Gtk.Window.list_toplevels()
                if w.get_title() == "Import FamilySearch sources"
            )
            try:
                table = next(
                    w for w in descendants(dialog) if isinstance(w, Gtk.TreeView)
                )
                model = table.get_model()
                self.assertFalse(model[0][0])
                self.assertFalse(model[0][12])
                screening = next(
                    w for w in descendants(dialog) if isinstance(w, HintReview)
                )
                self.assertEqual(screening.assessment["outcome"], "unknown")
                self.assertFalse(screening.incoming.names)
                self.assertFalse(screening.incoming.facts)
                self.assertTrue(
                    any(
                        "no structured person-identifying facts" in limit
                        for limit in screening.assessment["limitations"]
                    )
                )
                if change_attachment:
                    choices = [
                        w
                        for w in descendants(dialog)
                        if w.get_name() == "source-attachment-target"
                    ]
                    self.assertEqual(len(choices), 3)
                    choices[0].set_active(False)
                    choices[2].set_active(True)
                    self.assertIn("participation", model[0][13])
                if change_provider:
                    self.fact.value = "Changed incoming attachment context"
                if change_epoch:
                    test_session.authorization_epoch += 1
                visited.append(True)
                if close_tree:
                    model[0][0] = True
                    self.state.emit("no-database", ())
                else:
                    model[0][0] = select
                    dialog.response(Gtk.ResponseType.OK)
            except Exception as error:
                errors.append(error)
                dialog.response(Gtk.ResponseType.CANCEL)
            return False

        idle = GLib.idle_add(cb_review)
        target = "gramps.gui.fs.person.mixins.sources_dialog."
        source = deserializer.SourceDescription()
        source.id = "SOURCE-1"
        try:
            with (
                patch.dict(deserializer.SourceDescription._index, {source.id: source}),
                patch(target + "tree._fs_session", test_session),
                patch(target + "config.get", return_value=True),
                patch(
                    "gramps.gui.hintscreening.HintSettings.current",
                    return_value=HintSettings(),
                ),
                patch(target + "WarningDialog"),
                patch(target + "OkDialog"),
            ):
                count = mixin._import_sources_dialog(self.person, "TEST-1")
        finally:
            if not visited:
                GLib.source_remove(idle)
            window.destroy()
        self.assertFalse(errors, errors)
        self.assertTrue(visited)
        if select and not close_tree and not change_provider and not change_epoch:
            mixin._import_fs_sources.assert_called_once()
            if change_attachment:
                self.assertEqual(
                    mixin._import_fs_sources.call_args.kwargs["attachments"][
                        "SOURCE-1"
                    ],
                    [
                        CitationTarget(
                            "Person", self.person.handle, 0, self.event.handle
                        )
                    ],
                )
            self.assertEqual(count, 1)
        else:
            mixin._import_fs_sources.assert_not_called()
            self.assertEqual(count, 0)

    def test_source_review_reports_success_for_comparison_refresh(self) -> None:
        """Only a committed import tells the comparison to rebuild its baseline."""
        self.run_source_review(False, select=True)

    def test_sync_entrypoints_open_review_without_writing(self) -> None:
        """Every incoming sync alias reaches screened review, including Off mode."""
        for entrypoint in (
            actions.sync_this_person,
            actions.sync_person,
            actions.sync_from_familysearch,
        ):
            for mode in ("off", "basic", "standard", "strong_first"):
                with (
                    self.subTest(entrypoint=entrypoint.__name__, mode=mode),
                    patch("gramps.gui.fs.actions.CompareWindow") as review,
                    patch("gramps.gui.fs.actions._bind_global_session"),
                    patch("gramps.gui.fs.actions.DbTxn") as transaction,
                    patch("gramps.gui.fs.actions._resolve_redirected_fsid") as redirect,
                    patch("gramps.gui.fs.actions._platform_json") as fetch,
                    patch(
                        "gramps.gui.hintscreening.HintSettings.current",
                        return_value=HintSettings(mode=mode),
                    ),
                ):
                    before = self.person.serialize()
                    entrypoint(self.state, Mock(), [], self.person, Mock(), Mock())
                    review.assert_called_once()
                    transaction.assert_not_called()
                    redirect.assert_not_called()
                    fetch.assert_not_called()
                    self.assertEqual(
                        self.db.get_person_from_handle(self.person.handle).serialize(),
                        before,
                    )

    def test_source_review_retains_explicit_participation_selection(self) -> None:
        """Native target controls pass only the selected participation to the importer."""
        self.run_source_review(False, select=True, change_attachment=True)

    def test_source_review_rejects_changed_authorisation_epoch(self) -> None:
        """Reauthorising the same session object invalidates an earlier review."""
        self.run_source_review(False, select=True, change_epoch=True)

    def test_source_review_rejects_changed_provider_attachment_context(self) -> None:
        """Displayed incoming attachment context cannot change unnoticed during review."""
        self.run_source_review(False, select=True, change_provider=True)

    def test_source_review_rejects_an_old_profile_before_fetching(self) -> None:
        """A relinked record cannot import sources from its previous profile."""
        mixin: Any = SourcesDialogMixin()
        mixin.dbstate = self.state
        mixin._collect_fs_sources = Mock()
        target = "gramps.gui.fs.person.mixins.sources_dialog."
        with (
            patch(target + "tree._fs_session", SimpleNamespace(logged=True)),
            patch(target + "config.get", return_value=True),
            patch(target + "WarningDialog") as warning,
        ):
            self.assertEqual(
                mixin._import_sources_dialog(self.person, "OLD-PROFILE"), 0
            )
            warning.assert_called_once()
        mixin._collect_fs_sources.assert_not_called()

    def test_source_review_does_not_preselect_imports_or_gallery_changes(self) -> None:
        """Opening a review and pressing Import without choices changes nothing."""
        self.run_source_review(False)

    def test_source_review_cancels_when_its_tree_closes(self) -> None:
        """The displayed evidence cannot outlive its owning tree."""
        self.run_source_review(True)

    def test_preview_fields_never_preselect_incoming_data(self) -> None:
        """Matching dates cannot hide differing descriptions and no row auto-selects."""
        row = merge_row()
        row.gr_handle = self.event.handle
        rows = self.mixin._event_field_rows(self.incoming, row)
        self.assertEqual(
            {item.field_key for item in rows}, {"date", "place", "description", "type"}
        )
        self.assertFalse(any(item.selected for item in rows))
        description = next(item for item in rows if item.field_key == "description")
        self.assertTrue(description.selectable)

    def test_review_grid_decision_changes_only_one_field_without_writes(self) -> None:
        """Review controls change the proposed field, never the live database."""
        date = merge_row()
        date.gr_handle = self.event.handle
        rows = self.mixin._event_field_rows(self.incoming, date)
        before = self.db.get_event_from_handle(self.event.handle).serialize()
        preview, refresh = self.mixin._build_review_preview(self.person, rows)
        board = self.mixin._build_review_board(rows, refresh)
        try:
            choices = [
                widget
                for widget in descendants(board)
                if isinstance(widget, Gtk.CheckButton)
                and widget.get_name() == "incoming-field-choice"
            ]
            # Gtk.Grid returns its children in reverse insertion order.
            choices.reverse()
            self.assertFalse(any(row.selected for row in rows))
            choices[0].set_active(True)
            self.assertTrue(rows[0].selected)
            self.assertFalse(any(row.selected for row in rows[1:]))

            def text(widget: Gtk.Widget) -> str:
                """Collect preview labels without relying on layout coordinates."""
                value = widget.get_text() if isinstance(widget, Gtk.Label) else ""
                if isinstance(widget, Gtk.Container):
                    value += "\n".join(text(child) for child in widget.get_children())
                return value

            self.assertIn("Selected changes: 1", text(preview))
            choices[0].set_active(False)
            self.assertFalse(any(row.selected for row in rows))
            self.assertIn("Selected changes: 0", text(preview))
            self.assertEqual(
                self.db.get_event_from_handle(self.event.handle).serialize(), before
            )
        finally:
            board.destroy()
            preview.destroy()

    def test_single_apply_uses_no_confirmation_or_success_modal(self) -> None:
        """The visible selection is the review; Apply commits without another stage."""
        row = merge_row()
        row.gr_handle = self.event.handle
        with (
            patch(TARGET + "QuestionDialog2") as question,
            patch(TARGET + "OkDialog") as success,
            patch(TARGET + "WarningDialog") as warning,
        ):
            self.assertEqual(
                self.mixin._apply_selected_merge_rows(
                    [row], self.person, "TEST-1", Mock(), confirm=False
                ),
                1,
            )
            question.assert_not_called()
            success.assert_not_called()
            warning.assert_not_called()
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle)
            .get_date_object()
            .get_year(),
            1901,
        )

    def test_section_checkbox_expands_and_clears_only_selectable_fields(self) -> None:
        """Group selection shares individual decisions and preserves unavailable rows."""
        row = merge_row()
        row.gr_handle = self.event.handle
        rows = self.mixin._event_field_rows(self.incoming, row)
        board = self.mixin._build_review_board(rows)
        try:
            group = next(
                widget
                for widget in descendants(board)
                if isinstance(widget, Gtk.CheckButton)
                and widget.get_label() == "All Facts"
            )
            group.set_active(True)
            self.assertTrue(all(row.selected == row.selectable for row in rows))
            group.set_active(False)
            self.assertFalse(any(row.selected for row in rows))
        finally:
            board.destroy()

    def combined_source_apply(self, fail: bool = False, mutate: bool = False) -> int:
        """Use real source/fact storage with one staged cached source."""
        source = deserializer.SourceDescription()
        source.id = "COMBINED-SOURCE"
        source.about = "https://example.invalid/fictional-source"
        reference = deserializer.SourceReference()
        reference.descriptionId = source.id
        self.incoming.sources.add(reference)
        importer = SourceImportMixin()
        importer.dbstate = self.state
        importer.uistate = Mock()
        row = merge_row()
        row.gr_handle = self.event.handle
        with patch.dict(deserializer.SourceDescription._index, {source.id: source}):
            choices = SourceSelection(
                self.db, self.person, self.incoming, Mock(), Mock()
            )
            try:
                self.assertFalse(choices.selected())
                choices.select_all(True)
                if mutate:
                    source.about = "https://example.invalid/changed-after-review"
                with (
                    patch.object(
                        self.mixin,
                        "_import_fs_sources",
                        importer._import_fs_sources,
                        create=True,
                    ),
                    patch(TARGET + "WarningDialog"),
                    patch(TARGET + "QuestionDialog2") as question,
                    patch(TARGET + "OkDialog") as success,
                    patch.object(
                        self.mixin,
                        "_merge_person_fact_row",
                        side_effect=(
                            ValueError("Fictional combined failure") if fail else None
                        ),
                        wraps=None if fail else self.mixin._merge_person_fact_row,
                    ),
                ):
                    result = self.mixin._apply_selected_merge_rows(
                        [row],
                        self.person,
                        "TEST-1",
                        Mock(),
                        confirm=False,
                        sources=choices,
                    )
                    question.assert_not_called()
                    success.assert_not_called()
                    return result
            finally:
                choices.destroy()

    def test_fact_and_source_share_one_apply_and_one_undo(self) -> None:
        """One Undo restores both the selected date and its attached source."""
        before = deepcopy(
            self.db.get_person_from_handle(self.person.handle).serialize()
        )
        self.assertEqual(self.combined_source_apply(), 2)
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle)
            .get_date_object()
            .get_year(),
            1901,
        )
        self.assertEqual(self.db.get_number_of_sources(), 1)
        self.assertEqual(
            len(self.db.get_person_from_handle(self.person.handle).get_citation_list()),
            1,
        )
        self.db.undo()
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle)
            .get_date_object()
            .get_year(),
            1900,
        )
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def local_attachment(self) -> ReviewedFile:
        """Create a harmless original and keep all copies inside this disposable tree."""
        self.db.set_mediapath(str(Path(self.directory.name) / "media"))
        original = Path(self.directory.name) / "fictional register.txt"
        original.write_bytes(b"Fictional source attachment\n")
        return ReviewedFile.capture(str(original))

    def apply_files(self, choices: SourceSelection, rows: list[_FSMergeRow]) -> int:
        """Apply real selected source files in the same fact transaction."""
        return self.mixin._apply_selected_merge_rows(
            rows, self.person, "TEST-1", Mock(), confirm=False, sources=choices
        )

    def test_fact_source_media_apply_undo_redo_preserves_original_and_copy(
        self,
    ) -> None:
        """Undo removes all accepted records; Redo still resolves the retained file."""
        item = self.local_attachment()
        row = merge_row()
        row.gr_handle = self.event.handle
        before = deepcopy(self.person.serialize())
        with self.pending_source_review([row]) as choices:
            revision = self.db.has_changed
            choices.choices[0].files.append(item)
            self.assertEqual(self.db.has_changed, revision)
            self.assertFalse(list(Path(self.directory.name).rglob("gramps-import-*")))
            self.assertEqual(self.apply_files(choices, [row]), 2)
        media = self.db.get_media_from_handle(next(iter(self.db.get_media_handles())))
        copy = Path(media_path_full(self.db, media.get_path()))
        self.assertNotEqual(copy, item.path)
        self.assertFalse(Path(media.get_path()).is_absolute())
        self.assertEqual(copy.read_bytes(), item.path.read_bytes())
        self.assertEqual(media.get_checksum(), create_checksum(str(copy)))
        person = self.db.get_person_from_handle(self.person.handle)
        citation = self.db.get_citation_from_handle(person.get_citation_list()[0])
        self.assertEqual([ref.ref for ref in citation.get_media_list()], [media.handle])
        self.assertFalse(person.get_media_list())
        self.db.undo()
        self.assertEqual(self.db.get_number_of_media(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle)
            .get_date_object()
            .get_year(),
            1900,
        )
        self.assertTrue(copy.is_file())
        item.path.unlink()
        self.db.redo()
        restored = self.db.get_media_from_handle(media.handle)
        self.assertEqual(
            Path(media_path_full(self.db, restored.get_path())).read_bytes(),
            b"Fictional source attachment\n",
        )

    def test_media_reuses_managed_record_across_citations_without_metadata_changes(
        self,
    ) -> None:
        """Identical accepted bytes share one file/Media but retain citation ownership."""
        item = self.local_attachment()
        first, second = Citation(), Citation()
        with (
            MediaBatch(self.db, [item, item]) as media,
            DbTxn("File fixture", self.db) as txn,
        ):
            self.db.add_citation(first, txn)
            self.db.add_citation(second, txn)
            media.attach(first, [item, item], txn)
            media.attach(second, [item], txn)
            self.db.commit_citation(first, txn)
            self.db.commit_citation(second, txn)
        self.assertEqual(self.db.get_number_of_media(), 1)
        self.assertEqual(len(first.get_media_list()), 1)
        self.assertEqual(first.get_media_list()[0].ref, second.get_media_list()[0].ref)
        record = self.db.get_media_from_handle(
            first.get_media_list()[0].require_reference_handle()
        )
        record.set_description("My retained description")
        record.set_privacy(True)
        with DbTxn("Keep local metadata", self.db) as txn:
            self.db.commit_media(record, txn)
        before = record.serialize()
        third = Citation()
        with MediaBatch(self.db, [item]) as media, DbTxn("Reuse file", self.db) as txn:
            self.db.add_citation(third, txn)
            media.attach(third, [item], txn)
            self.db.commit_citation(third, txn)
        self.assertEqual(third.get_media_list()[0].ref, record.handle)
        self.assertEqual(
            self.db.get_media_from_handle(record.handle).serialize(), before
        )
        self.assertEqual(
            len(list(Path(self.directory.name).rglob("gramps-import-*"))), 1
        )

    def test_missing_or_same_size_changed_file_blocks_every_selected_write(
        self,
    ) -> None:
        """Content hashing catches an edit even when file size and mtime are preserved."""
        row = merge_row()
        row.gr_handle = self.event.handle
        for missing in (False, True):
            with self.subTest(missing=missing):
                item = self.local_attachment()
                with self.pending_source_review([row]) as choices:
                    choices.choices[0].files.append(item)
                    if missing:
                        item.path.unlink()
                    else:
                        info = item.path.stat()
                        item.path.write_bytes(b"X" * info.st_size)
                        os.utime(item.path, ns=(info.st_atime_ns, info.st_mtime_ns))
                    self.assertEqual(self.apply_files(choices, [row]), 0)
                self.assertEqual(self.db.get_number_of_sources(), 0)
                self.assertEqual(self.db.get_number_of_media(), 0)
                self.assertEqual(
                    self.db.get_event_from_handle(self.event.handle)
                    .get_date_object()
                    .get_year(),
                    1900,
                )
                self.assertFalse(
                    list(Path(self.directory.name).rglob("gramps-import-*"))
                )

    def test_late_failure_removes_only_new_copies_and_rolls_back_media(self) -> None:
        """A relationship failure after source/media creation leaves no partial import."""
        item = self.local_attachment()
        row = merge_row()
        row.gr_handle = self.event.handle
        relative = self.reviewed_relative("FILE-PARENT", "father")
        with self.pending_source_review([row]) as choices:
            choices.choices[0].files.append(item)
            with patch.object(
                self.mixin,
                "_merge_relative_row",
                side_effect=ValueError("Late fictional failure"),
            ):
                self.assertEqual(self.apply_files(choices, [row, relative]), 0)
        self.assertEqual(self.db.get_number_of_media(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(),
            self.person.serialize(),
        )
        self.assertFalse(list(Path(self.directory.name).rglob("gramps-import-*")))
        self.assertEqual(item.path.read_bytes(), b"Fictional source attachment\n")

    def test_partial_file_copy_failure_leaves_original_and_no_owned_copy(self) -> None:
        """A write error cannot leave a broken native record or partial attachment."""
        item = self.local_attachment()

        def fail_copy(source: Any, destination: Any, length: int) -> None:
            """Simulate running out of storage after the first bytes are copied."""
            destination.write(source.read(4))
            raise OSError("Fictional disk-full error")

        with patch(
            "gramps.gen.fs.fs_import.media.shutil.copyfileobj", side_effect=fail_copy
        ):
            with self.assertRaises(OSError):
                with MediaBatch(self.db, [item]):
                    self.fail("Copy failure must prevent entry")
        self.assertFalse(list(Path(self.directory.name).rglob("gramps-import-*")))
        self.assertEqual(item.path.read_bytes(), b"Fictional source attachment\n")

    def test_deselected_source_ignores_its_files_and_remove_does_not_delete(
        self,
    ) -> None:
        """File choices never implicitly accept a source or modify the original."""
        item = self.local_attachment()
        row = merge_row()
        row.gr_handle = self.event.handle
        with self.pending_source_review([row]) as choices:
            selected = choices.choices[0].files
            selected.append(item)
            widget = LocalFiles(selected, Mock())
            try:
                widget.cb_remove(Mock(), item)
                self.assertTrue(item.path.is_file())
                self.assertFalse(selected)
                selected.append(item)
                choices.select_all(False)
                item.path.unlink()
                self.assertEqual(self.apply_files(choices, [row]), 1)
            finally:
                widget.destroy()
        self.assertEqual(self.db.get_number_of_media(), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)

    def test_bulk_source_file_shares_atomic_apply_and_undo(self) -> None:
        """The bulk/root path accepts source files without another acceptance screen."""
        item = self.local_attachment()
        plan, settings, payloads = self.bulk_fixture(include_sources=True)
        plan.prepare_batch(settings, lambda path: deepcopy(payloads[path]), Mock())
        plan.selected_people.add("NEW-1")
        choice = next(
            choice for choice in plan.choices["NEW-1"] if choice.kind == "source"
        )
        choice.selected = True
        choice.files.append(item)
        self.assertEqual(plan.apply(), 1)
        person = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["NEW-1"])
        )
        citation = self.db.get_citation_from_handle(person.get_citation_list()[0])
        self.assertEqual(len(citation.get_media_list()), 1)
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_media(), 0)
        self.assertTrue(item.path.is_file())

    def test_reviewed_attachment_survives_portable_gedcom_export_and_import(
        self,
    ) -> None:
        """Accepted citation files remain linked after the originals are unavailable."""
        from io import StringIO
        from gramps.cli.user import User
        from gramps.plugins.export.exportgedcom import GedcomWriter
        from gramps.plugins.importer.importgedcom import importData

        item = self.local_attachment()
        with self.pending_source_review([]) as choices:
            choices.choices[0].files.append(item)
            self.assertEqual(self.apply_files(choices, []), 1)
        media = self.db.get_media_from_handle(next(iter(self.db.get_media_handles())))
        copy = Path(media_path_full(self.db, media.get_path()))
        user = User(error=Mock(), callback=Mock())
        user._fileout = StringIO()
        destination = Path(self.directory.name) / "export"
        destination.mkdir()
        filename = destination / "reviewed-source.ged"
        self.assertTrue(GedcomWriter(self.db, user).write_gedcom_file(str(filename)))
        item.path.unlink()
        copy.unlink()
        with TemporaryDirectory() as directory:
            restored = SQLite()
            restored.load(directory)
            try:
                self.assertTrue(importData(restored, str(filename), user))
                person = restored.get_person_from_gramps_id(self.person.gramps_id)
                citation = restored.get_citation_from_handle(
                    person.get_citation_list()[0]
                )
                linked = restored.get_media_from_handle(
                    citation.get_media_list()[0].require_reference_handle()
                )
                self.assertEqual(
                    Path(media_path_full(restored, linked.get_path())).read_bytes(),
                    b"Fictional source attachment\n",
                )
            finally:
                restored.close()

    def test_relative_source_file_stays_with_its_accepted_citation(self) -> None:
        """Relative acceptance attaches only checked source files to their evidence."""
        item = self.local_attachment()
        plan = self.relative_plan()
        source = deserializer.SourceDescription()
        source.id, source.about = (
            "UNTICKED-SOURCE",
            "https://example.invalid/file-source",
        )
        with patch.dict(deserializer.SourceDescription._index, {source.id: source}):
            plan.sources[source.id] = review_value(source)
            plan.selected_people.add("PARENT-A")
            choice = next(
                choice
                for choice in plan.choices["PARENT-A"]
                if choice.kind == "source" and not choice.owner_kind
            )
            choice.selected = True
            choice.files.append(item)
            self.assertEqual(plan.apply(), 1)
        person = self.db.get_person_from_handle(
            cast(PersonHandle, fs_utils.FS_INDEX_PEOPLE["PARENT-A"])
        )
        citation = self.db.get_citation_from_handle(person.get_citation_list()[0])
        self.assertEqual(len(citation.get_media_list()), 1)
        self.assertFalse(
            self.db.get_person_from_handle(self.person.handle).get_citation_list()
        )
        self.db.undo()
        self.assertEqual(self.db.get_number_of_people(), 1)
        self.assertEqual(self.db.get_number_of_media(), 0)

    @contextmanager
    def pending_source_review(
        self, rows: list[_FSMergeRow]
    ) -> Iterator[SourceSelection]:
        """Stage a fictional source with the real incoming-event attachment controls."""
        source = deserializer.SourceDescription()
        source.id = "NEW-EVENT-SOURCE"
        source.about = "https://example.invalid/new-event-source"
        reference = deserializer.SourceReference()
        reference.descriptionId = source.id
        self.incoming.sources.add(reference)
        importer = SourceImportMixin()
        importer.dbstate = self.state
        importer.uistate = Mock()
        with (
            patch.dict(deserializer.SourceDescription._index, {source.id: source}),
            patch.object(
                self.mixin,
                "_import_fs_sources",
                importer._import_fs_sources,
                create=True,
            ),
            patch(TARGET + "WarningDialog"),
        ):
            choices = SourceSelection(
                self.db,
                self.person,
                self.incoming,
                Mock(),
                Mock(),
                self.mixin._incoming_source_events(self.person, rows),
            )
            try:
                choices.select_all(True)
                yield choices
            finally:
                choices.destroy()

    def test_new_event_and_participation_citations_share_one_undo(self) -> None:
        """Date-only creation attaches evidence to both exact scopes without other facts."""
        rows = [merge_row()]
        before = deepcopy(self.person.serialize())
        with self.pending_source_review(rows) as choices:
            target = self.mixin._incoming_event_target(self.person, rows[0])
            self.assertEqual(len(choices.incoming_buttons), 2)
            self.assertTrue(
                all(
                    not button.get_sensitive()
                    for button, _target in choices.incoming_buttons
                )
            )
            choices.sync_events({target.key})
            choices.choices[0].targets.clear()
            for button, _target in choices.incoming_buttons:
                button.set_active(True)
            self.assertEqual(self.db.get_number_of_events(), 1)
            self.assertEqual(
                self.mixin._apply_selected_merge_rows(
                    rows, self.person, "TEST-1", Mock(), confirm=False, sources=choices
                ),
                2,
            )
        person = self.db.get_person_from_handle(self.person.handle)
        reference = next(
            ref for ref in person.get_event_ref_list() if ref.ref != self.event.handle
        )
        event = self.db.get_event_from_handle(reference.require_reference_handle())
        self.assertEqual(event.get_date_object().get_year(), 1901)
        self.assertEqual(event.get_description(), "")
        self.assertFalse(event.get_note_list())
        self.assertFalse(person.get_citation_list())
        self.assertEqual(len(event.get_citation_list()), 1)
        self.assertEqual(event.get_citation_list(), reference.get_citation_list())
        self.db.undo()
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(self.db.get_number_of_events(), 1)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_unselected_pending_event_does_not_create_records(self) -> None:
        """A pending source target never creates an unticked fact implicitly."""
        rows = [merge_row()]
        with self.pending_source_review(rows) as choices:
            target = self.mixin._incoming_event_target(self.person, rows[0])
            choices.choices[0].targets = [target]
            rows[0].selected = False
            self.assertEqual(
                self.mixin._apply_selected_merge_rows(
                    rows, self.person, "TEST-1", Mock(), confirm=False, sources=choices
                ),
                0,
            )
            self.assertEqual(self.db.get_number_of_events(), 1)
            self.assertEqual(self.db.get_number_of_sources(), 0)

    def test_incoming_family_event_keeps_its_own_citation_scope(self) -> None:
        """A shared provider fact ID does not attach family evidence to a person's event."""
        family = Family()
        family.set_father_handle(self.person.handle)
        with DbTxn("Fictional family", self.db) as txn:
            self.db.add_family(family, txn)
            self.person.add_family_handle(family.handle)
            self.db.commit_person(self.person, txn)
        self.person = self.db.get_person_from_handle(self.person.handle)
        couple = deserializer.Relationship()
        couple.id = "COUPLE-1"
        family_fact = deepcopy(self.fact)
        family_fact.type = "http://gedcomx.org/Marriage"
        couple.facts = {family_fact}
        self.incoming._spouses = {couple}
        person_row = merge_row()
        family_row = merge_row(kind="spouse_fact")
        family_row.gr_extra = family.handle
        family_row.fs_extra = couple.id
        rows = [person_row, family_row]
        with self.pending_source_review(rows) as choices:
            self.assertEqual(len(choices.incoming_buttons), 4)
            choices.choices[0].targets = [
                IncomingEventTarget(
                    "Family", family.handle, self.fact.id, couple.id, True
                )
            ]
            self.assertEqual(
                self.mixin._apply_selected_merge_rows(
                    rows, self.person, "TEST-1", Mock(), confirm=False, sources=choices
                ),
                3,
            )
        family = self.db.get_family_from_handle(family.handle)
        reference = family.get_event_ref_list()[0]
        self.assertEqual(len(reference.get_citation_list()), 1)
        self.assertFalse(
            self.db.get_event_from_handle(
                reference.require_reference_handle()
            ).get_citation_list()
        )
        person = self.db.get_person_from_handle(self.person.handle)
        for person_ref in person.get_event_ref_list():
            self.assertFalse(person_ref.get_citation_list())
            self.assertFalse(
                self.db.get_event_from_handle(
                    person_ref.require_reference_handle()
                ).get_citation_list()
            )
        self.db.undo()
        self.assertEqual(self.db.get_number_of_events(), 1)
        self.assertEqual(self.db.get_number_of_citations(), 0)

    def test_clearing_fact_clears_only_its_pending_attachments(self) -> None:
        """Source and existing-target choices survive unticking the incoming fact."""
        rows = [merge_row(), merge_row(field="description")]
        with self.pending_source_review(rows) as choices:
            target = self.mixin._incoming_event_target(self.person, rows[0])
            self.assertEqual(len(choices.incoming_buttons), 2)
            choices.sync_events({target.key})
            button = choices.incoming_buttons[0][0]
            button.set_active(True)
            choices.sync_events(set())
            self.assertFalse(button.get_active())
            self.assertFalse(button.get_sensitive())
            self.assertEqual(
                choices.choices[0].targets,
                [CitationTarget("Person", self.person.handle)],
            )
            self.assertTrue(choices.choices[0].selected)

    def test_source_failure_rolls_back_new_event_and_reference(self) -> None:
        """A failure after creating facts leaves no new events or source records."""
        rows = [merge_row(), merge_row(field="description")]
        with self.pending_source_review(rows) as choices:
            choices.choices[0].targets = [
                self.mixin._incoming_event_target(self.person, rows[0])
            ]
            with patch(
                "gramps.gui.fs.person.mixins.source_import.fs_import.add_source",
                side_effect=ValueError("Fictional failure"),
            ):
                self.assertEqual(
                    self.mixin._apply_selected_merge_rows(
                        rows,
                        self.person,
                        "TEST-1",
                        Mock(),
                        confirm=False,
                        sources=choices,
                    ),
                    0,
                )
        self.assertEqual(self.db.get_number_of_events(), 1)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(),
            self.person.serialize(),
        )

    def test_source_review_rejects_stale_local_snapshot_before_fact_write(self) -> None:
        """An unchanged revision counter cannot legitimise altered attachment content."""
        rows = [merge_row()]
        with self.pending_source_review(rows) as choices:
            choices.records["Event", self.event.handle] = ("stale snapshot",)
            with patch.object(self.mixin, "_merge_person_fact_row") as write:
                self.assertEqual(
                    self.mixin._apply_selected_merge_rows(
                        rows,
                        self.person,
                        "TEST-1",
                        Mock(),
                        confirm=False,
                        sources=choices,
                    ),
                    0,
                )
                write.assert_not_called()

    def test_fact_failure_rolls_back_earlier_source_in_same_apply(self) -> None:
        """A later fact failure cannot leave an earlier source committed."""
        self.assertEqual(self.combined_source_apply(fail=True), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(self.db.get_number_of_citations(), 0)
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle)
            .get_date_object()
            .get_year(),
            1900,
        )

    def test_changed_source_blocks_combined_apply_before_any_fact_write(self) -> None:
        """The cached content accepted with a checkbox must still match its preview."""
        self.assertEqual(self.combined_source_apply(mutate=True), 0)
        self.assertEqual(self.db.get_number_of_sources(), 0)
        self.assertEqual(
            self.db.get_event_from_handle(self.event.handle)
            .get_date_object()
            .get_year(),
            1900,
        )

    def test_note_checkbox_imports_text_without_identifier_and_keeps_local_notes(
        self,
    ) -> None:
        """A note without a provider ID is still complete and individually undoable."""
        incoming_note = deserializer.Note()
        incoming_note.subject = "Fictional selected note"
        incoming_note.text = "The full incoming note <literal> & unchanged."
        self.incoming.notes.add(incoming_note)
        with patch(TARGET + "config.get", return_value=True):
            rows = self.mixin._collect_merge_rows(self.person, "TEST-1")
        note_rows = [row for row in rows if row.kind == "note"]
        self.assertEqual(len(note_rows), 1)
        self.assertFalse(note_rows[0].selected)
        note_rows[0].selected = True
        before = deepcopy(
            self.db.get_person_from_handle(self.person.handle).serialize()
        )
        with (
            patch(TARGET + "WarningDialog"),
            patch(TARGET + "QuestionDialog2") as question,
        ):
            self.assertEqual(
                self.mixin._apply_selected_merge_rows(
                    note_rows, self.person, "TEST-1", Mock(), confirm=False
                ),
                1,
            )
            question.assert_not_called()
        person = self.db.get_person_from_handle(self.person.handle)
        self.assertEqual(
            self.db.get_note_from_handle(person.get_note_list()[0]).get(),
            incoming_note.text,
        )
        self.db.undo()
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_review_rejects_changed_provider_values(self) -> None:
        """The accepted provider values must be the same values shown for review."""
        baseline = provider_review_state(self.incoming)
        self.fact.value = "Changed after preview"
        with (
            patch(TARGET + "QuestionDialog2") as question,
            patch(TARGET + "WarningDialog") as warning,
        ):
            question.return_value.run.return_value = True
            count = self.mixin._apply_selected_merge_rows(
                [merge_row()], self.person, "TEST-1", Mock(), expected_provider=baseline
            )
        self.assertEqual(count, 0)
        warning.assert_called_once()

    def test_collecting_comparison_rows_has_no_database_writes(self) -> None:
        """Drawing the comparison leaves local records, tags and revision unchanged."""
        revision = self.db.has_changed
        before = self.db.get_person_from_handle(self.person.handle).serialize()
        rows = self.mixin._collect_merge_rows(self.person, "TEST-1")
        self.assertTrue(rows)
        self.assertFalse(any(row.selected for row in rows))
        self.assertEqual(self.db.has_changed, revision)
        self.assertEqual(
            self.db.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_nested_source_references_keep_context_across_review_and_import(
        self,
    ) -> None:
        """Fact-only sources remain selectable without losing distinct attachments."""

        def reference(identifier: str, tag: str = "") -> Any:
            """Build an actual incoming reference with independent source tags."""
            result = deserializer.SourceReference()
            result.descriptionId = identifier
            if tag:
                value = deserializer.Tag()
                value.resource = tag
                result.tags.add(value)
            return result

        self.fact.sources.add(reference("FACT-SOURCE", "http://gedcomx.org/Birth"))
        self.incoming.sources.add(reference("PROFILE-SOURCE"))
        name = deserializer.Name()
        name.id = "ALTERNATE-NAME"
        name.sources.add(reference("NAME-SOURCE"))
        self.incoming.names.add(name)
        marriage = deserializer.Fact()
        marriage.id = "MARRIAGE-FACT"
        marriage.type = "http://gedcomx.org/Marriage"
        marriage.sources.add(reference("FACT-SOURCE", marriage.type))
        relationship = deserializer.Relationship()
        relationship.id = "COUPLE-1"
        relationship.facts.add(marriage)
        relationship.sources.add(reference("COUPLE-SOURCE"))
        self.incoming._spouses = {relationship}
        attachments = list(fs_utils.source_attachments(self.incoming))
        self.assertEqual(len(attachments), 5)
        self.assertIn(
            ("Relationship", "COUPLE-1", "MARRIAGE-FACT"),
            [
                (item.owner_kind, item.owner_id, item.conclusion_id)
                for item in attachments
            ],
        )
        expected = {"FACT-SOURCE", "PROFILE-SOURCE", "NAME-SOURCE", "COUPLE-SOURCE"}
        self.assertEqual(
            set(self.mixin._collect_compare_source_ids(self.incoming)), expected
        )
        helper: Any = HelpersMixin()
        helper._ensure_sources_cached = Mock()
        metadata = helper._gather_sr_meta("TEST-1")
        self.assertEqual(set(metadata), expected)
        self.assertEqual(
            set(metadata["FACT-SOURCE"]["tags"]), {self.fact.type, marriage.type}
        )
        descriptions = {}
        for identifier in expected:
            source = deserializer.SourceDescription()
            source.id = identifier
            descriptions[identifier] = source
        dialog: Any = SourcesDialogMixin()
        dialog._ensure_sources_cached = Mock()
        dialog._gather_sr_meta = Mock(return_value=metadata)
        dialog._pretty_tags = helper._pretty_tags
        dialog.fs_Tree = SimpleNamespace(sourceDescriptions=set())
        with (
            patch.dict(deserializer.SourceDescription._index, descriptions),
            patch(
                "gramps.gui.fs.person.mixins.sources_dialog.fs_import.fetch_source_dates"
            ),
        ):
            self.assertEqual(
                {item[0] for item in dialog._collect_fs_sources("TEST-1")}, expected
            )
        self.assertEqual(len(self.fact.sources), 1)
        self.assertEqual(len(marriage.sources), 1)
        self.assertEqual(list(fs_utils.source_attachments(None)), [])


if __name__ == "__main__":
    unittest.main()
