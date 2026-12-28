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
Unit tests for pairing an incoming person's events with the tree person's.

The incoming places are stored as FamilySearch gives them, each level its
own place enclosed by the next; the tree's hold the whole path in one name.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import os
import shutil
import tempfile
import unittest
from typing import Any

# -------------------------------------------------------------------------
#
# Test environment setup
#
# -------------------------------------------------------------------------
ROOT_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
)


def _ensure_test_resources() -> str:
    """Return a GRAMPS_RESOURCES folder, making a minimal one when needed."""
    resource_path = os.environ.get("GRAMPS_RESOURCES")
    if resource_path and os.path.exists(
        os.path.join(resource_path, "gramps", "authors.xml")
    ):
        return resource_path

    build_share = os.path.join(ROOT_DIR, "build", "share")
    if os.path.exists(os.path.join(build_share, "gramps", "authors.xml")):
        return build_share

    resource_path = tempfile.mkdtemp(prefix="gramps-resources-")
    os.makedirs(os.path.join(resource_path, "gramps", "images"), exist_ok=True)
    os.makedirs(os.path.join(resource_path, "doc", "gramps"), exist_ok=True)
    os.makedirs(os.path.join(resource_path, "locale"), exist_ok=True)

    shutil.copyfile(
        os.path.join(ROOT_DIR, "data", "authors.xml"),
        os.path.join(resource_path, "gramps", "authors.xml"),
    )
    return resource_path


os.environ["GRAMPS_RESOURCES"] = _ensure_test_resources()
os.environ["HOME"] = os.environ.get("HOME") or tempfile.mkdtemp(prefix="gramps-home-")

# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.gwizard.gwizard_base import (
    compare_place_specificity,
    place_covers,
    place_parts,
)
from gramps.gen.gwizard.gwizard_filemerge_events import (
    adds_nothing,
    pair_events,
    person_event_handles,
)
from gramps.gen.gwizard.gwizardgedcom import GedGWizard
from gramps.gen.lib import (
    Citation,
    Date,
    Event,
    EventRef,
    EventType,
    Name,
    Person,
    Place,
    PlaceName,
    PlaceRef,
    Source,
    Surname,
)
from gramps.gen.types import EventHandle

PATH = ("Springfield", "Springfield", "Ohio", "United States")


# ------------------------------------------------------------
#
# EventPairingTest
#
# ------------------------------------------------------------
class EventPairingTest(unittest.TestCase):
    """The same event is recognized however its place is stored."""

    def setUp(self) -> None:
        """Make an empty tree and an empty incoming database."""
        self.tree: Any = make_database("sqlite")
        self.tree.load(":memory:")
        self.incoming: Any = make_database("sqlite")
        self.incoming.load(":memory:")
        self.addCleanup(self.tree.close)
        self.addCleanup(self.incoming.close)
        self.tree_person = self._person(self.tree)
        self.s_person = self._person(self.incoming)
        self.gwizard = GedGWizard(self.tree)
        self.gwizard.context["source_db"] = self.incoming

    @staticmethod
    def _person(db: Any) -> Any:
        """Add a John Smith to a database."""
        name = Name()
        name.set_first_name("John")
        surname = Surname()
        surname.set_surname("Smith")
        name.add_surname(surname)
        person = Person()
        person.set_primary_name(name)
        with DbTxn("person", db) as trans:
            db.add_person(person, trans)
        return person

    @staticmethod
    def _place(db: Any, levels: tuple[str, ...]) -> str:
        """Add a place whose levels enclose each other; return its handle."""
        handle = ""
        with DbTxn("place", db) as trans:
            for level in reversed(levels):
                place = Place()
                place.set_name(PlaceName(value=level))
                place.set_title(level)
                place.set_latitude("40.0")
                place.set_longitude("-83.0")
                if handle:
                    ref = PlaceRef()
                    ref.ref = handle
                    place.add_placeref(ref)
                handle = db.add_place(place, trans)
        return handle

    def _event(
        self,
        db: Any,
        event_type: Any,
        date: tuple[int, int, int],
        *levels: str,
        source: str = "",
    ) -> EventHandle:
        """Give the database's John an event; return its handle."""
        person = self.tree_person if db is self.tree else self.s_person
        event = Event()
        event.set_type(event_type)
        day = Date()
        day.set_yr_mon_day(*date)
        event.set_date_object(day)
        if levels:
            event.set_place_handle(self._place(db, levels))
        with DbTxn("event", db) as trans:
            if source:
                record = Source()
                record.set_title(source)
                db.add_source(record, trans)
                citation = Citation()
                citation.set_reference_handle(record.handle)
                event.add_citation(db.add_citation(citation, trans))
            db.add_event(event, trans)
            ref = EventRef()
            ref.ref = event.handle
            if event_type == EventType.BIRTH and person.get_birth_ref() is None:
                person.set_birth_ref(ref)
            elif event_type == EventType.DEATH and person.get_death_ref() is None:
                person.set_death_ref(ref)
            else:
                person.add_event_ref(ref)
            db.commit_person(person, trans)
        return event.handle

    def _pairs(self) -> list[tuple[Any, Any]]:
        """Return the paired events of the two Johns."""
        return pair_events(
            self.incoming,
            person_event_handles(self.incoming, self.s_person),
            self.tree,
            person_event_handles(self.tree, self.tree_person),
        )

    def _known(self, s_handle: EventHandle, t_handle: EventHandle) -> bool:
        """Return whether the tree's event has all of the incoming one."""
        return adds_nothing(
            self.tree,
            self.tree.get_event_from_handle(t_handle),
            self.incoming,
            self.incoming.get_event_from_handle(s_handle),
        )

    def _apply(self, **resolutions: str) -> Any:
        """Merge the incoming John as chosen; return the tree's."""
        self.assertTrue(
            self.gwizard.run_step(
                "apply",
                source_person_handle=self.s_person.handle,
                target_person_handle=self.tree_person.handle,
                resolutions={
                    key.replace("event_", "event:", 1): value
                    for key, value in resolutions.items()
                },
            )
        )
        return self.tree.get_person_from_handle(self.tree_person.handle)

    # ------------------------------------------------------------------
    # places
    # ------------------------------------------------------------------
    def _covers(self, tree: tuple[str, ...], incoming: tuple[str, ...]) -> bool:
        """Return whether the tree's place covers the incoming one."""
        return place_covers(
            self.tree.get_place_from_handle(self._place(self.tree, tree)),
            self.incoming.get_place_from_handle(self._place(self.incoming, incoming)),
            self.tree,
            self.incoming,
        )

    def test_place_parts_same_for_both_ways_of_storing(self) -> None:
        """Enclosed places and one long name give the same levels."""
        nested = self.tree.get_place_from_handle(self._place(self.tree, PATH))
        flat = self.tree.get_place_from_handle(
            self._place(self.tree, ("Springfield, Springfield, Ohio, USA",))
        )
        self.assertEqual(place_parts(self.tree, nested), place_parts(self.tree, flat))

    def test_place_covers(self) -> None:
        """A place covers one whose levels it names in the same order."""
        full = "Springfield (Ward 2), Springfield, Ohio, United States"
        for tree, incoming, expected in (
            ((full,), PATH, True),
            # The city and its county written once.
            (("Springfield, Ohio, United States",), PATH, True),
            (("Ohio, United States",), ("Ohio", "United States"), True),
            ((full,), ("Ohio", "United States"), True),
            ((full,), ("United States",), True),
            ((full,), (), True),
            (("Dayton, Ohio, United States",), PATH, False),
            (("Springfield, Illinois, United States",), PATH, False),
            (("Springfield",), PATH, False),
            # The city is not the state of the same name.
            (("Albany, New York, United States",), ("New York",), False),
            (
                ("Albany, New York, United States",),
                ("New York", "New York", "United States"),
                False,
            ),
        ):
            with self.subTest(tree=tree, incoming=incoming):
                if incoming:
                    self.assertIs(self._covers(tree, incoming), expected)
                else:
                    self.assertTrue(place_covers(None, None, self.tree, self.incoming))

    def test_nested_place_is_not_more_specific(self) -> None:
        """Coordinates do not make a state more detailed than a city in it."""
        tree = self.tree.get_place_from_handle(
            self._place(self.tree, ("Dayton, Ohio, United States",))
        )
        incoming = self.incoming.get_place_from_handle(
            self._place(self.incoming, ("Ohio", "United States"))
        )
        self.assertEqual(
            compare_place_specificity(incoming, tree, self.incoming, self.tree), -1
        )

    # ------------------------------------------------------------------
    # pairing
    # ------------------------------------------------------------------
    def test_fuller_tree_places_pair_and_add_nothing(self) -> None:
        """Yearly residences pair with the tree's fuller ones."""
        expected = []
        for year, levels, flat in (
            (1920, ("Ohio", "United States"), "Ohio, United States"),
            (1930, PATH, "Springfield (Ward 2), Springfield, Ohio, United States"),
            (1940, PATH, "Springfield, Springfield, Ohio, United States"),
        ):
            expected.append(
                (
                    self._event(
                        self.incoming, EventType.RESIDENCE, (year, 0, 0), *levels
                    ),
                    self._event(
                        self.tree,
                        EventType.RESIDENCE,
                        (year, 0, 0),
                        flat,
                        source="Census",
                    ),
                )
            )
        self.assertEqual(self._pairs(), expected)
        for s_handle, t_handle in expected:
            self.assertTrue(self._known(s_handle, t_handle))

    def test_other_year_or_place_stays_apart(self) -> None:
        """A residence in another year, or another town, is not the same."""
        self._event(self.incoming, EventType.RESIDENCE, (1920, 0, 0), *PATH)
        self._event(self.incoming, EventType.RESIDENCE, (0, 0, 0), *PATH)
        self._event(
            self.tree, EventType.RESIDENCE, (1921, 0, 0), "Springfield, Ohio, USA"
        )
        self._event(self.tree, EventType.RESIDENCE, (1920, 0, 0), "Dayton, Ohio, USA")
        self.assertTrue(all(None in pair for pair in self._pairs()))
        self.assertEqual(len(self._pairs()), 4)

    def test_birth_pairs_with_alternate_birth(self) -> None:
        """An incoming birth the tree holds as "Alt. Birth" is recognized."""
        birth = self._event(self.incoming, EventType.BIRTH, (1888, 10, 29), "Italy")
        primary = self._event(self.tree, EventType.BIRTH, (1890, 0, 0), "Italy")
        alternate = self._event(self.tree, "Alt. Birth", (1888, 10, 29), "Italy")
        self.assertCountEqual(self._pairs(), [(birth, alternate), (None, primary)])
        self.assertTrue(self._known(birth, alternate))

    def test_new_source_still_has_something_to_add(self) -> None:
        """An incoming citation the tree's event lacks keeps the arrow."""
        incoming = self._event(
            self.incoming, EventType.RESIDENCE, (1920, 0, 0), *PATH, source="Directory"
        )
        tree = self._event(
            self.tree,
            EventType.RESIDENCE,
            (1920, 0, 0),
            "Springfield, Ohio, USA",
            source="Census",
        )
        self.assertEqual(self._pairs(), [(incoming, tree)])
        self.assertFalse(self._known(incoming, tree))

    # ------------------------------------------------------------------
    # merging
    # ------------------------------------------------------------------
    def test_merge_adds_source_to_paired_event(self) -> None:
        """Merging a paired event keeps the tree's place and adds the source."""
        incoming = self._event(
            self.incoming,
            EventType.RESIDENCE,
            (1920, 0, 0),
            "Ohio",
            "United States",
            source="Directory",
        )
        tree = self._event(
            self.tree,
            EventType.RESIDENCE,
            (1920, 0, 0),
            "Ohio, United States",
            source="Census",
        )
        person = self._apply(**{"event_" + incoming: "source"})
        self.assertEqual([r.ref for r in person.get_event_ref_list()], [tree])
        event = self.tree.get_event_from_handle(tree)
        place = self.tree.get_place_from_handle(event.get_place_handle())
        self.assertEqual(place.get_name().get_value(), "Ohio, United States")
        self.assertEqual(len(event.get_citation_list()), 2)

    def test_merge_takes_fuller_incoming_place(self) -> None:
        """A more detailed incoming event improves the tree's, not doubles it."""
        incoming = self._event(self.incoming, EventType.RESIDENCE, (1920, 0, 0), *PATH)
        tree = self._event(self.tree, EventType.RESIDENCE, (1920, 0, 0), "Ohio, USA")
        self.assertEqual(self._pairs(), [(incoming, tree)])
        self.assertFalse(self._known(incoming, tree))
        person = self._apply(**{"event_" + incoming: "source"})
        self.assertEqual([r.ref for r in person.get_event_ref_list()], [tree])
        event = self.tree.get_event_from_handle(tree)
        place = self.tree.get_place_from_handle(event.get_place_handle())
        self.assertEqual(
            place_parts(self.tree, place),
            ["springfield", "springfield", "ohio", "united states"],
        )

    def test_merge_leaves_shared_event_alone(self) -> None:
        """An event a relative shares keeps its place; a copy is added."""
        incoming = self._event(self.incoming, EventType.RESIDENCE, (1920, 0, 0), *PATH)
        tree = self._event(self.tree, EventType.RESIDENCE, (1920, 0, 0), "Ohio, USA")
        other = self._person(self.tree)
        ref = EventRef()
        ref.ref = tree
        other.add_event_ref(ref)
        with DbTxn("share", self.tree) as trans:
            self.tree.commit_person(other, trans)
        person = self._apply(**{"event_" + incoming: "source"})
        self.assertEqual(len(person.get_event_ref_list()), 2)
        event = self.tree.get_event_from_handle(tree)
        place = self.tree.get_place_from_handle(event.get_place_handle())
        self.assertEqual(place.get_name().get_value(), "Ohio, USA")

    def test_merged_birth_does_not_double_the_alternate(self) -> None:
        """Merging a birth held as "Alt. Birth" adds no third birth."""
        self._event(
            self.incoming, EventType.BIRTH, (1888, 10, 29), "Italy", source="Register"
        )
        self._event(self.tree, EventType.BIRTH, (1890, 0, 0), "Italy")
        alternate = self._event(self.tree, "Alt. Birth", (1888, 10, 29), "Italy")
        person = self._apply(birth_event="source")
        self.assertEqual(len(person.get_event_ref_list()), 2)
        event = self.tree.get_event_from_handle(alternate)
        self.assertEqual(len(event.get_citation_list()), 1)

    def test_compare_reports_a_match(self) -> None:
        """The compare step does not list a pair the tree has in full."""
        self._event(self.incoming, EventType.DEATH, (1975, 2, 0), *PATH)
        self._event(self.tree, EventType.DEATH, (1975, 2, 0), "Springfield, Ohio, USA")
        self._event(self.incoming, EventType.RESIDENCE, (1920, 0, 0), *PATH)
        self._event(
            self.tree, EventType.RESIDENCE, (1920, 0, 0), "Springfield, Ohio, USA"
        )
        rows = self.gwizard.run_step(
            "compare",
            source_person_handle=self.s_person.handle,
            target_person_handle=self.tree_person.handle,
        )
        self.assertEqual({row.status for row in rows}, {"match"})


if __name__ == "__main__":
    unittest.main()
