#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2016 Tom Samstag
# Copyright (C) 2025 Doug Blank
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

"""
Unittest that tests person-specific filter rules
"""

import unittest
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest.mock import Mock, patch

from ...db import DbReadBase, DbTxn
from ...db.utils import make_database
from ...dbstate import DbState
from ...errors import ValidationError
from ...filters._genericfilter import GenericCitationFilter
from ...filters.rules.citation import (
    HasSourceIdOf,
    HasSourceNoteRegexp,
    RegExpSourceIdOf,
)
from ...filters.rules.person import HasSourceOf, HasTextMatchingSubstringOf
from ...lib import (
    Attribute,
    ChildRef,
    Citation,
    Event,
    EventRef,
    Family,
    Note,
    PersonRef,
    Place,
    PlaceRef,
    RepoRef,
    Repository,
    Source,
    SrcAttribute,
    StyledText,
    StyledTextTag,
    StyledTextTagType,
)
from ...types import (
    CitationHandle,
    EventHandle,
    MediaHandle,
    NoteHandle,
    PersonHandle,
    PlaceHandle,
    SourceHandle,
)
from ...utils.unittest import load_example_tree
from ...lib.person import Person
from ...lib.json_utils import remove_object

from ...proxy.filter import FilterProxyDb
from ...proxy.living import LivingProxyDb
from ...proxy.private import PrivateProxyDb


class PrivateProxyTest(unittest.TestCase):
    """
    Person rule tests.
    """

    db: ClassVar[PrivateProxyDb]

    @classmethod
    def setUpClass(cls) -> None:
        """
        Import example database.
        """
        cls.db = PrivateProxyDb(load_example_tree(cls))

    def assertDataEquals(self, data1, data2):
        self.assertIsInstance(data1, dict)
        self.assertIsInstance(data2, dict)
        self.assertEqual(
            remove_object(data1),
            remove_object(data2),
        )

    def test_person_count(self):
        count = self.db.get_number_of_people()
        # One private person:
        self.assertEqual(count, 2127)
        # No proxy:
        count = self.db.basedb.get_number_of_people()
        self.assertEqual(count, 2128)

    def test_private_person_data(self):
        # A private person:
        handle = "0GDKQC54XKSWZKEBWW"
        data = self.db.get_raw_person_data(handle)
        self.assertIs(data, None)
        # But they are visible without proxy:
        data = self.db.basedb.get_raw_person_data(handle)
        self.assertIsNot(data, None)

    def test_not_private_person_data(self):
        # A non-private person:
        handle = "0FWJQCLYEP736P3YZK"
        data = self.db.get_raw_person_data(handle)
        self.assertIsNot(data, None)
        self.assertIsInstance(data, dict)
        self.assertEqual(data.handle, handle)
        # Should be same:
        data_orig = self.db.basedb.get_raw_person_data(handle)
        self.assertDataEquals(data, data_orig)

    def test_private_person(self):
        # A private person:
        handle = "0GDKQC54XKSWZKEBWW"
        person = self.db.get_person_from_handle(handle)
        self.assertIs(person, None)
        # But they are visible without proxy:
        person = self.db.basedb.get_person_from_handle(handle)
        self.assertIsNot(person, None)

    def test_not_private_person(self):
        # A non-private person:
        handle = "0FWJQCLYEP736P3YZK"
        person = self.db.get_person_from_handle(handle)
        self.assertIsNot(person, None)
        self.assertIsInstance(person, Person)
        person_orig = self.db.basedb.get_person_from_handle(handle)
        # Same person:
        self.assertEqual(person.gramps_id, person_orig.gramps_id)

    def test_person_with_private_data(self):
        # A person with private data:
        handle = "GNUJQCL9MD64AM56OH"
        person = self.db.get_person_from_handle(handle)
        self.assertTrue(len(person.attribute_list) == 2)
        # Unfiltered person has three attributes
        person = self.db.basedb.get_person_from_handle(handle)
        self.assertTrue(len(person.attribute_list) == 3)


# -------------------------------------------------------------------------
# EvidenceProjectionTest
# -------------------------------------------------------------------------
class EvidenceProjectionTest(unittest.TestCase):
    """Use a disposable tree with both public and private evidence paths."""

    def test_proxy_stack_cannot_reopen_a_different_tree(self) -> None:
        """Changing the database invalidates even nested outstanding views."""
        other = make_database("sqlite")
        other.load(":memory:")
        self.addCleanup(other.close)
        for route in ("direct", "noclose"):
            with self.subTest(route=route):
                state = DbState()
                state.db = self.db
                state.apply_proxy(PrivateProxyDb)
                state.apply_proxy(PrivateProxyDb)
                if route == "direct":
                    state.db = other
                else:
                    state.change_database_noclose(other)
                with self.assertRaises(IndexError):
                    state.pop_proxy()
                self.assertIs(state.db, other)
                self.assertTrue(state.is_open())
                self.assertEqual(state.db.get_number_of_people(), 0)
                self.assertTrue(self.db.is_open())

    def test_temporary_binding_can_be_removed_and_reassigned(self) -> None:
        """Removing a temporary tree must retire its pending restoration chain."""
        state = DbState()
        state.db = self.db
        state.apply_proxy(PrivateProxyDb)
        del state.db
        self.assertFalse(state.is_open())
        self.assertFalse(state.stack)
        self.assertFalse(hasattr(state, "db"))
        state.db = self.db
        self.assertTrue(state.is_open())

    def test_failed_proxy_and_nested_restoration(self) -> None:
        """Only a successfully created view adds a restoration point."""
        state = DbState()
        state.db = self.db
        state.apply_proxy(PrivateProxyDb)
        original = state.db
        with self.assertRaises(TypeError):
            state.apply_proxy(PrivateProxyDb, unsupported=True)
        self.assertIs(state.db, original)
        state.apply_proxy(PrivateProxyDb)
        state.pop_proxy()
        self.assertIs(state.db, original)
        state.pop_proxy()
        self.assertIs(state.db, self.db)
        self.assertFalse(state.stack)

    def test_proxy_constructor_cannot_replace_a_new_selection(self) -> None:
        """A callback during construction may have changed the current tree."""
        state = DbState()
        other = state.db
        state.db = self.db

        def change_selection(database: DbReadBase) -> PrivateProxyDb:
            """Simulate a nested selection change without external data."""
            state.db = other
            return PrivateProxyDb(database)

        with self.assertRaises(ValidationError):
            state.apply_proxy(change_selection)
        self.assertIs(state.db, other)
        self.assertFalse(state.stack)

    def test_closing_tree_invalidates_previous_views(self) -> None:
        """A delayed pop must not replace the empty database after closure."""
        current = make_database("sqlite")
        current.load(":memory:")
        state = DbState()
        state.db = current
        state.apply_proxy(PrivateProxyDb)
        state.no_database()
        self.assertFalse(current.is_open())
        empty = state.db
        with self.assertRaises(IndexError):
            state.pop_proxy()
        self.assertIs(state.db, empty)

    def setUp(self) -> None:
        """Connect two people to a public index through different visibility levels."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = make_database("sqlite")
        self.db.load(folder.name)
        self.addCleanup(self.db.close)
        self.visible = Source()
        self.visible.set_title("Fictional civil index")
        self.hidden = Source()
        self.hidden.set_privacy(True)
        self.listing = Citation()
        self.restricted = Citation()
        self.person = Person()
        self.secondary = Person()
        self.private_note = Note()
        self.private_note.set_privacy(True)
        self.public_note = Note()
        self.public_note.set("Fictional text")
        with DbTxn("Fictional evidence projection", self.db) as transaction:
            self.db.add_note(self.private_note, transaction)
            self.db.add_note(self.public_note, transaction)
            repository = Repository()
            self.db.add_repository(repository, transaction)
            link = RepoRef()
            link.ref = repository.handle
            link.set_note_list([self.private_note.handle, self.public_note.handle])
            self.visible.add_repo_reference(link)
            private_field = SrcAttribute()
            private_field.set_privacy(True)
            private_field.set_value("restricted index text")
            self.visible.add_attribute(private_field)
            self.db.add_source(self.visible, transaction)
            self.db.add_source(self.hidden, transaction)
            self.listing.set_page("Fictional page 41")
            self.listing.set_reference_handle(self.visible.handle)
            self.restricted.set_reference_handle(self.hidden.handle)
            self.db.add_citation(self.listing, transaction)
            self.db.add_citation(self.restricted, transaction)
            self.person.add_citation(self.listing.handle)
            self.person.add_citation(self.restricted.handle)
            detail = Attribute()
            detail.set_privacy(True)
            detail.set_value("restricted owner text")
            detail.add_citation(self.listing.handle)
            self.secondary.add_attribute(detail)
            self.db.add_person(self.person, transaction)
            self.db.add_person(self.secondary, transaction)
        self.public = PrivateProxyDb(self.db)

    def test_filtered_ids_use_the_same_projection_as_handles(self) -> None:
        """Nested filters must resolve public IDs without bypassing privacy."""
        people = Mock()
        people.apply.return_value = [self.person.handle]
        selected = FilterProxyDb(self.public, person_filter=people)
        for kind in (
            "person",
            "family",
            "event",
            "place",
            "source",
            "citation",
            "media",
            "repository",
            "note",
        ):
            with self.subTest(kind=kind):
                lookup = getattr(selected, f"get_{kind}_from_gramps_id")
                by_handle = getattr(selected, f"get_{kind}_from_handle")
                self.assertIsNone(lookup("Fictional missing ID"))
                for handle in getattr(selected, f"get_{kind}_handles")():
                    record = by_handle(handle)
                    self.assertEqual(lookup(record.gramps_id).handle, record.handle)
        for kind, hidden in (
            ("person", self.secondary),
            ("source", self.hidden),
            ("citation", self.restricted),
            ("note", self.private_note),
        ):
            with self.subTest(kind=kind):
                self.assertIsNone(
                    getattr(selected, f"get_{kind}_from_gramps_id")(hidden.gramps_id)
                )
                self.assertFalse(
                    getattr(selected, f"has_{kind}_gramps_id")(hidden.gramps_id)
                )

    def test_filter_selection_cannot_expand_a_parent_view(self) -> None:
        """Reject hidden or stale handles, including those returned by a filter."""
        notes = Mock()
        notes.apply.return_value = [self.public_note.handle, self.private_note.handle]
        people = Mock()
        people.apply.return_value = [self.person.handle, PersonHandle("stale")]
        view = FilterProxyDb(self.public, person_filter=people, note_filter=notes)
        self.assertEqual(view.get_number_of_people(), 1)
        self.assertEqual(view.get_person_handles(), [self.person.handle])
        self.assertEqual(view.get_number_of_notes(), 1)
        self.assertEqual(view.get_note_handles(), [self.public_note.handle])
        self.assertFalse(view.has_note_handle(self.private_note.handle))
        self.assertFalse(view.has_person_handle(self.secondary.handle))
        self.assertFalse(hasattr(view.iter_person_handles(), "add"))
        notes.apply.return_value = [self.private_note.handle]
        nested = FilterProxyDb(view, note_filter=notes)
        self.assertEqual(nested.get_note_handles(), [])
        self.assertEqual(nested.get_number_of_notes(), 0)

    def test_filter_projects_home_person_and_backlinks(self) -> None:
        """Home and backlink routes must hide excluded owners and references."""
        with DbTxn("Fictional filtered links", self.db) as transaction:
            self.person.add_note(self.public_note.handle)
            self.db.commit_person(self.person, transaction)
        self.db.set_default_person_handle(self.person.handle)
        people = Mock()
        people.apply.return_value = [self.person.handle]
        notes = Mock()
        notes.apply.return_value = []
        view = FilterProxyDb(self.db, person_filter=people, note_filter=notes)
        with self.subTest(route="home"):
            home = view.get_default_person()
            assert home is not None
            self.assertEqual(home.handle, self.person.handle)
            self.assertEqual(home.get_note_list(), [])
            self.assertEqual(
                self.db.get_person_from_handle(self.person.handle).get_note_list(),
                [self.public_note.handle],
            )
        with self.subTest(route="owner"):
            self.assertEqual(
                list(view.find_backlink_handles(self.listing.handle, ["Person"])),
                [("Person", self.person.handle)],
            )
        with self.subTest(route="target"):
            self.assertEqual(
                list(view.find_backlink_handles(self.public_note.handle)), []
            )
        with self.subTest(route="absent home"):
            self.db.set_default_person_handle(self.secondary.handle)
            self.assertIsNone(view.get_default_person())
            self.assertIsNone(view.get_default_handle())

    def test_filtered_event_positions_are_not_reassigned(self) -> None:
        """An excluded vital event must not lend its position to another event."""
        with DbTxn("Fictional vital events", self.db) as transaction:
            refs = [EventRef() for _ in range(3)]
            for link in refs:
                link.ref = self.db.add_event(Event(), transaction)
            self.person.set_event_ref_list(refs)
            self.person.set_birth_ref(refs[0])
            self.person.set_death_ref(refs[1])
            self.db.commit_person(self.person, transaction)
        events = Mock()
        for missing in (0, 1, 2):
            with self.subTest(missing=missing):
                events.apply.return_value = [
                    link.ref for index, link in enumerate(refs) if index != missing
                ]
                view = FilterProxyDb(self.db, event_filter=events)
                person = view.get_person_from_handle(self.person.handle)
                assert person is not None
                birth = person.get_birth_ref()
                death = person.get_death_ref()
                self.assertEqual(
                    birth.ref if birth else None, None if missing == 0 else refs[0].ref
                )
                self.assertEqual(
                    death.ref if death else None, None if missing == 1 else refs[1].ref
                )

    def test_filtered_iteration_preserves_cached_originals(self) -> None:
        """A restricted note must be absent on every path but remain in the parent."""
        notes = Mock()
        notes.apply.return_value = [self.public_note.handle]
        view = FilterProxyDb(self.db, note_filter=notes)
        with patch.object(self.db, "get_source_from_handle", return_value=self.visible):
            source = view.get_source_from_handle(self.visible.handle)
            assert source is not None
            self.assertEqual(
                source.reporef_list[0].get_note_list(), [self.public_note.handle]
            )
        with self.subTest(route="parent"):
            self.assertEqual(
                self.visible.reporef_list[0].get_note_list(),
                [self.private_note.handle, self.public_note.handle],
            )
        with self.subTest(route="iterator"):
            found = next(
                source
                for source in view.iter_sources()
                if source.handle == self.visible.handle
            )
            self.assertEqual(
                found.reporef_list[0].get_note_list(), [self.public_note.handle]
            )

    def test_nested_iteration_and_backlinks_match_direct_lookups(self) -> None:
        """A private attachment must not imply that its owner has public evidence."""
        people = {person.handle: person for person in self.public.iter_people()}
        self.assertFalse(people[self.secondary.handle].get_attribute_list())
        self.assertEqual(
            people[self.person.handle].get_citation_list(), [self.listing.handle]
        )
        self.assertEqual(
            list(self.public.find_backlink_handles(self.listing.handle, ["Person"])),
            [("Person", self.person.handle)],
        )
        self.assertFalse(
            list(self.public.find_backlink_handles(self.restricted.handle))
        )
        self.assertEqual(
            len(list(self.db.find_backlink_handles(self.listing.handle))), 2
        )
        (source,) = self.public.iter_sources()
        self.assertFalse(source.get_attribute_list())
        self.assertEqual(
            source.reporef_list[0].get_note_list(), [self.public_note.handle]
        )
        self.assertEqual(len(self.visible.reporef_list[0].get_note_list()), 2)
        self.assertFalse(
            list(self.public.find_backlink_handles(self.private_note.handle))
        )

    def test_private_sources_are_hidden_on_all_citation_paths(self) -> None:
        """A public citation cannot expose its private source through a second API."""
        self.assertIsNone(self.public.get_citation_from_handle(self.restricted.handle))
        self.assertIsNone(
            self.public.get_citation_from_gramps_id(self.restricted.gramps_id)
        )
        self.assertIsNone(self.public.get_raw_citation_data(self.restricted.handle))
        self.assertFalse(self.public.has_citation_handle(self.restricted.handle))
        self.assertEqual(self.public.get_number_of_citations(), 1)
        self.assertEqual(self.public.get_citation_handles(), [self.listing.handle])
        self.assertEqual(
            [item.handle for item in self.public.iter_citations()],
            [self.listing.handle],
        )
        self.assertEqual(self.db.get_number_of_citations(), 2)

    def test_identifiers_and_cursors_respect_visibility(self) -> None:
        """A hidden source cannot be enumerated through a secondary index."""
        self.assertEqual(self.public.get_source_gramps_ids(), [self.visible.gramps_id])
        self.assertEqual(
            self.public.get_citation_gramps_ids(), [self.listing.gramps_id]
        )
        self.assertFalse(self.public.has_citation_gramps_id(self.restricted.gramps_id))
        self.assertTrue(self.public.has_citation_gramps_id(self.listing.gramps_id))
        self.assertIsNone(self.public.citation_map[self.restricted.handle])
        with self.public.get_citation_cursor() as cursor:
            self.assertEqual([handle for handle, data in cursor], [self.listing.handle])
        with patch.object(self.db, "find_initial_person", return_value=self.secondary):
            self.assertFalse(self.public.find_initial_person().get_attribute_list())

    def test_note_links_are_projected_without_following_cycles(self) -> None:
        """Keep public, external and self links; remove hidden targets and stale links."""
        links = [
            "gramps://Note/handle/" + self.public_note.handle,
            "gramps://Source/handle/" + self.visible.handle,
            "https://example.invalid/fictional",
            "gramps://Note/handle/" + self.private_note.handle,
            "gramps://Citation/handle/" + self.restricted.handle,
            "gramps://Person/handle/missing",
        ]
        tags = [StyledTextTag(StyledTextTagType.LINK, link, [(0, 3)]) for link in links]
        self.public_note.set_styledtext(StyledText("Fictional text", tags))
        with DbTxn("Fictional note links", self.db) as transaction:
            self.db.commit_note(self.public_note, transaction)
        for note in (
            self.public.get_note_from_handle(self.public_note.handle),
            self.public.get_note_from_gramps_id(self.public_note.gramps_id),
            next(self.public.iter_notes()),
        ):
            assert note is not None
            self.assertEqual(
                [tag.value for tag in note.get_styledtext().get_tags()], links[:3]
            )
            self.assertEqual(note.get(), "Fictional text")
        self.assertFalse(
            list(self.public.find_backlink_handles(self.private_note.handle))
        )
        self.assertEqual(
            len(self.db.get_note_from_handle(self.public_note.handle).get_links()), 6
        )

    def test_private_enclosures_and_missing_links_preserve_public_events(self) -> None:
        """Keep the original birth association even after earlier events disappear."""
        hidden_place, visible_place, town = Place(), Place(), Place()
        hidden_place.set_privacy(True)
        event, hidden_event = Event(), Event()
        hidden_event.set_privacy(True)
        with DbTxn("Fictional linked places", self.db) as transaction:
            self.db.add_place(hidden_place, transaction)
            self.db.add_place(visible_place, transaction)
            for handle in (
                hidden_place.handle,
                PlaceHandle("absent"),
                visible_place.handle,
            ):
                parent = PlaceRef()
                parent.ref = handle
                town.add_placeref(parent)
            self.db.add_place(town, transaction)
            event.set_place_handle(hidden_place.handle)
            self.db.add_event(event, transaction)
            self.db.add_event(hidden_event, transaction)
        clean = self.public.get_place_from_handle(town.handle)
        if clean is None:
            self.fail("The public town was removed with its private parents")
        self.assertEqual(
            [link.ref for link in clean.get_placeref_list()], [visible_place.handle]
        )
        self.assertFalse(list(self.public.find_backlink_handles(hidden_place.handle)))
        refs = [EventRef() for _ in range(4)]
        refs[1].ref = EventHandle("missing")
        refs[2].ref = hidden_event.handle
        refs[3].ref = event.handle
        self.person.set_event_ref_list(refs)
        self.person.set_birth_ref(refs[3])
        self.person.set_death_ref(refs[2])
        self.person.set_person_ref_list([PersonRef()])
        with patch.object(self.db, "iter_people", return_value=[self.person]):
            person = next(self.public.iter_people())
        self.assertEqual(
            [link.ref for link in person.get_event_ref_list()], [event.handle]
        )
        self.assertIs(person.get_birth_ref(), person.get_event_ref_list()[0])
        self.assertIsNone(person.get_death_ref())
        self.assertFalse(person.get_person_ref_list())
        family = Family()
        family.set_event_ref_list(refs)
        family.set_father_handle(PersonHandle("missing"))
        child = ChildRef()
        child.ref = self.person.handle
        family.set_child_ref_list([ChildRef(), child])
        with patch.object(self.db, "iter_families", return_value=[family]):
            projected = next(self.public.iter_families())
        self.assertEqual(
            [ref.ref for ref in projected.get_child_ref_list()], [self.person.handle]
        )
        self.assertEqual(
            [ref.ref for ref in projected.get_event_ref_list()], [event.handle]
        )
        self.assertIsNone(projected.get_father_handle())

    def test_source_id_filter_uses_citation_namespace(self) -> None:
        """The optimiser must not intersect citation candidates with source handles."""
        query = GenericCitationFilter()
        query.add_rule(HasSourceIdOf([self.visible.gramps_id]))
        self.assertEqual(list(query.apply(self.db)), [self.listing.handle])
        self.assertEqual(list(query.apply(self.public)), [self.listing.handle])
        hidden = GenericCitationFilter()
        hidden.add_rule(HasSourceIdOf([self.hidden.gramps_id]))
        self.assertEqual(list(hidden.apply(self.db)), [self.restricted.handle])
        self.assertFalse(list(hidden.apply(self.public)))

    def test_incomplete_links_do_not_hide_later_matches(self) -> None:
        """Missing links do not mutate owners or stand in for visible evidence."""
        name = self.secondary.get_primary_name()
        name.set_citation_list([CitationHandle("missing"), self.listing.handle])
        rule = HasSourceOf([self.visible.gramps_id])
        rule.prepare(self.db, None)
        self.assertTrue(rule.apply_to_one(self.db, self.secondary))
        self.assertFalse(self.secondary.get_citation_list())
        citation = Citation()
        source_id = RegExpSourceIdOf(["S"])
        self.assertFalse(source_id.apply_to_one(self.db, citation))
        citation.set_reference_handle(SourceHandle("missing"))
        self.assertFalse(source_id.apply_to_one(self.db, citation))
        self.visible.set_note_list([NoteHandle("missing"), self.public_note.handle])
        notes = HasSourceNoteRegexp(["Fictional"])
        with patch.object(self.db, "get_source_from_handle", return_value=self.visible):
            self.assertTrue(notes.apply_to_one(self.db, self.listing))

    def test_search_cache_is_scoped_and_never_promotes_private_details(self) -> None:
        """A miss must not scan all backlinks or leak hidden terms across views."""
        search = HasTextMatchingSubstringOf(["restricted index text", "0"])
        with patch.object(self.public, "find_backlink_handles") as backlinks:
            search.prepare(self.public, None)
            backlinks.assert_not_called()
        self.assertFalse(search.person_map)
        with patch.object(
            self.public, "get_media_from_handle", return_value=None
        ) as media:
            for _ in range(3):
                self.assertFalse(search.search_media(MediaHandle("missing")))
            media.assert_called_once()
        search.reset()
        search.prepare(self.db, None)
        self.assertEqual(search.person_map, {self.person.handle, self.secondary.handle})
        search.reset()
        public_search = HasTextMatchingSubstringOf(["Fictional page 41", "0"])
        public_search.prepare(self.public, None)
        self.assertEqual(public_search.person_map, {self.person.handle})


class LivingProxyTest(unittest.TestCase):
    """
    Person rule tests.
    """

    db: ClassVar[LivingProxyDb]

    @classmethod
    def setUpClass(cls) -> None:
        """
        Import example database.
        """
        cls.db = LivingProxyDb(
            load_example_tree(cls),
            mode=LivingProxyDb.MODE_EXCLUDE_ALL,
            current_year=2006,
            years_after_death=10,
        )

    def test_person_count(self):
        count = self.db.get_number_of_people()
        self.assertEqual(count, 1255)

    def test_live_person_data(self):
        handle = "004KQCGYT27EEPQHK"
        data = self.db.get_raw_person_data(handle)
        self.assertIsInstance(data, dict)
        self.assertEqual(data.primary_name.first_name, "Martha")

    def test_dead_person_data(self):
        handle = "66TJQC6CC7ZWL9YZ64"
        data = self.db.get_raw_person_data(handle)
        self.assertIs(data, None)

    def test_live_person(self):
        handle = "004KQCGYT27EEPQHK"
        person = self.db.get_person_from_handle(handle)
        self.assertIsInstance(person, Person)

    def test_dead_person(self):
        handle = "66TJQC6CC7ZWL9YZ64"
        person = self.db.get_person_from_handle(handle)
        self.assertIs(person, None)


class LivingPrivateProxyTest(unittest.TestCase):
    """
    Person rule tests.
    """

    db: ClassVar[LivingProxyDb]

    @classmethod
    def setUpClass(cls) -> None:
        """
        Import example database.
        """
        cls.db = LivingProxyDb(
            PrivateProxyDb(load_example_tree(cls)),
            mode=LivingProxyDb.MODE_EXCLUDE_ALL,
            current_year=2006,
            years_after_death=10,
        )

    def test_person_count(self):
        count = self.db.get_number_of_people()
        self.assertEqual(count, 1254)

    def test_private_person(self):
        # A private person:
        handle = "0GDKQC54XKSWZKEBWW"
        person = self.db.get_person_from_handle(handle)
        self.assertIs(person, None)
        # But they are visible without proxy:
        person = self.db.basedb.get_person_from_handle(handle)
        self.assertIsNot(person, None)
