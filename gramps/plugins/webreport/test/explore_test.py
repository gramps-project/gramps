#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Bob Hutzel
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
Unittest for the Explore tab dataset generation (explore.py).
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import gettext
import io
import json
import unittest
from collections import defaultdict

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.lib import (
    ChildRef,
    Date,
    Event,
    EventRef,
    Family,
    Name,
    Person,
    Surname,
)
from gramps.gen.lib.eventtype import EventType
from gramps.gen.lib.nametype import NameType
from gramps.gen.types import PersonHandle
from gramps.plugins.webreport.explore import (
    ExplorePage,
    _compute_all_generation_depths,
    _compute_generation_depth,
    _generation_info_label,
)


# -------------------------------------------------------------------------
#
# Test helpers
#
# -------------------------------------------------------------------------
def make_name(first: str, surname: str, name_type: int | None = None) -> Name:
    """
    Build a Name with the given first name, surname, and optional type.
    """
    name = Name()
    name.set_first_name(first)
    surname_obj = Surname()
    surname_obj.set_surname(surname)
    name.add_surname(surname_obj)
    if name_type is not None:
        name.set_type(name_type)
    return name


def make_person(
    handle: str,
    primary_name: Name,
    alternate_names: tuple[Name, ...] = (),
) -> Person:
    """
    Build a Person with the given primary/alternate names. Use
    FakeDb.add_person's birth_year/death_year arguments to also register
    birth/death events for the person.
    """
    person = Person()
    person.set_handle(handle)
    person.set_primary_name(primary_name)
    for name in alternate_names:
        person.add_alternate_name(name)
    return person


def make_event(handle: str, event_type: int, year: int) -> Event:
    """
    Build an Event of the given type with a date containing only a year.
    """
    event = Event()
    event.set_handle(handle)
    event.set_type(event_type)
    date = Date()
    date.set_yr_mon_day(year, 0, 0)
    event.set_date_object(date)
    return event


def make_family(handle: str, father_handle: str | None, mother_handle: str | None):
    """
    Build a Family with the given father/mother handles.
    """
    family = Family()
    family.set_handle(handle)
    if father_handle is not None:
        family.set_father_handle(father_handle)
    if mother_handle is not None:
        family.set_mother_handle(mother_handle)
    return family


def add_child(family: Family, child_handle: str) -> None:
    """
    Add a child reference to a family.
    """
    child_ref = ChildRef()
    child_ref.set_reference_handle(child_handle)
    family.add_child_ref(child_ref)


class FakeDb:
    """
    Minimal stand-in for a Gramps DbReadBase, backed by plain dicts.
    """

    def __init__(self):
        self.people: dict[str, Person] = {}
        self.families: dict[str, Family] = {}
        self.events: dict[str, Event] = {}

    def add_person(self, person: Person, birth_year=None, death_year=None) -> Person:
        """
        Register a person, and its birth/death events if given.
        """
        self.people[person.get_handle()] = person
        if birth_year is not None:
            handle = f"{person.get_handle()}-birth"
            self.events[handle] = make_event(handle, EventType.BIRTH, birth_year)
            event_ref = EventRef()
            event_ref.set_reference_handle(handle)
            person.set_birth_ref(event_ref)
        if death_year is not None:
            handle = f"{person.get_handle()}-death"
            self.events[handle] = make_event(handle, EventType.DEATH, death_year)
            event_ref = EventRef()
            event_ref.set_reference_handle(handle)
            person.set_death_ref(event_ref)
        return person

    def add_family(self, family: Family) -> Family:
        """
        Register a family, and wire up parent/child handle back-references.
        """
        self.families[family.get_handle()] = family
        father_handle = family.get_father_handle()
        mother_handle = family.get_mother_handle()
        if father_handle and father_handle in self.people:
            self.people[father_handle].add_family_handle(family.get_handle())
        if mother_handle and mother_handle in self.people:
            self.people[mother_handle].add_family_handle(family.get_handle())
        for child_ref in family.get_child_ref_list():
            if child_ref.ref in self.people:
                self.people[child_ref.ref].add_parent_family_handle(family.get_handle())
        return family

    def get_person_from_handle(self, handle):
        return self.people.get(handle)

    def get_family_from_handle(self, handle):
        return self.families.get(handle)

    def get_event_from_handle(self, handle):
        return self.events.get(handle)


class FakeReport:
    """
    Minimal stand-in for the NarrativeWeb report object.
    """

    def __init__(self):
        self.obj_dict = defaultdict(set)
        self.created_files: list[tuple[str, str | None]] = []
        self.closed_files: list[tuple[io.StringIO, None]] = []

    def create_file(self, fname, subdir=None, ext=None):
        """
        Record the file requested from create_file and return an
        in-memory stand-in for the real per-language output file.
        """
        self.created_files.append((fname, ext))
        return io.StringIO(), None

    def close_file(self, output_file, string_io, date):
        """
        Record the file being closed, mirroring report.close_file.
        """
        self.closed_files.append((output_file, string_io))


class FakeLocale:
    """
    Minimal stand-in for a GrampsLocale, exposing only .translation.
    """

    def __init__(self, translation: gettext.NullTranslations) -> None:
        self.translation = translation


def make_explore_page(db: FakeDb, report: FakeReport) -> ExplorePage:
    """
    Build an ExplorePage without running the full BasePage.__init__
    machinery, which requires a complete report/options object.
    """
    page = ExplorePage.__new__(ExplorePage)
    page.r_db = db
    page.report = report
    return page


# -------------------------------------------------------------------------
#
# FullNameTest
#
# -------------------------------------------------------------------------
class FullNameTest(unittest.TestCase):
    """
    Test married/birth name preference logic.
    """

    def test_married_primary_name_shows_birth_surname(self):
        """
        Primary name is a Married Name; birth surname differs -> parens.
        """
        page = make_explore_page(FakeDb(), FakeReport())
        primary = make_name("Helen", "Halblaub", NameType.MARRIED)
        birth = make_name("Helen", "Tucker", NameType.BIRTH)
        person = make_person("P1", primary, (birth,))
        self.assertEqual(page._get_person_full_name(person), "Helen (Tucker) Halblaub")

    def test_no_married_name_falls_back_to_birth(self):
        """
        Only a Birth Name present -> use it directly, no parens.
        """
        page = make_explore_page(FakeDb(), FakeReport())
        birth = make_name("Charles", "Halblaub", NameType.BIRTH)
        person = make_person("P2", birth)
        self.assertEqual(page._get_person_full_name(person), "Charles Halblaub")

    def test_married_name_only_among_alternates(self):
        """
        Primary name is a Birth Name; an alternate is the Married Name.
        """
        page = make_explore_page(FakeDb(), FakeReport())
        primary = make_name("Helen", "Tucker", NameType.BIRTH)
        married = make_name("Helen", "Halblaub", NameType.MARRIED)
        person = make_person("P3", primary, (married,))
        self.assertEqual(page._get_person_full_name(person), "Helen (Tucker) Halblaub")

    def test_same_surname_no_parens(self):
        """
        Married surname equals birth surname -> no parenthetical.
        """
        page = make_explore_page(FakeDb(), FakeReport())
        primary = make_name("Rodney", "Halblaub", NameType.MARRIED)
        birth = make_name("Rodney", "Halblaub", NameType.BIRTH)
        person = make_person("P4", primary, (birth,))
        self.assertEqual(page._get_person_full_name(person), "Rodney Halblaub")


# -------------------------------------------------------------------------
#
# PersonYearsTest
#
# -------------------------------------------------------------------------
class PersonYearsTest(unittest.TestCase):
    """
    Test birth/death year extraction.
    """

    def test_known_birth_and_death(self):
        db = FakeDb()
        person = make_person("P1", make_name("Helen", "Halblaub"))
        db.add_person(person, birth_year=1937, death_year=2026)
        page = make_explore_page(db, FakeReport())
        self.assertEqual(page._get_person_years(person), ("1937", "2026"))

    def test_unknown_years_are_none(self):
        db = FakeDb()
        person = make_person("P2", make_name("Charles", "Halblaub"))
        db.add_person(person)
        page = make_explore_page(db, FakeReport())
        self.assertEqual(page._get_person_years(person), (None, None))


# -------------------------------------------------------------------------
#
# PersonParentsChildrenTest
#
# -------------------------------------------------------------------------
class PersonParentsChildrenTest(unittest.TestCase):
    """
    Test parent/child handle collection.
    """

    def test_parents_no_dedup_across_families(self):
        """
        The same father appearing via two child-of families is not
        de-duplicated (matches reference extractor semantics).
        """
        db = FakeDb()
        father = db.add_person(make_person("F1", make_name("Dad", "Smith")))
        mother = db.add_person(make_person("M1", make_name("Mom", "Smith")))
        child = db.add_person(make_person("C1", make_name("Kid", "Smith")))
        fam1 = make_family("FAM1", "F1", "M1")
        add_child(fam1, "C1")
        db.add_family(fam1)
        fam2 = make_family("FAM2", "F1", None)
        add_child(fam2, "C1")
        db.add_family(fam2)

        page = make_explore_page(db, FakeReport())
        self.assertEqual(page._get_person_parents(child), ["F1", "M1", "F1"])

    def test_parents_skips_missing_parent_handle(self):
        db = FakeDb()
        mother = db.add_person(make_person("M1", make_name("Mom", "Smith")))
        child = db.add_person(make_person("C1", make_name("Kid", "Smith")))
        fam = make_family("FAM1", None, "M1")
        add_child(fam, "C1")
        db.add_family(fam)

        page = make_explore_page(db, FakeReport())
        self.assertEqual(page._get_person_parents(child), ["M1"])

    def test_children_deduplicated_first_seen_order(self):
        """
        The same child reachable via two families appears once.
        """
        db = FakeDb()
        father = db.add_person(make_person("F1", make_name("Dad", "Smith")))
        child1 = db.add_person(make_person("C1", make_name("Kid1", "Smith")))
        child2 = db.add_person(make_person("C2", make_name("Kid2", "Smith")))
        fam1 = make_family("FAM1", "F1", None)
        add_child(fam1, "C1")
        add_child(fam1, "C2")
        db.add_family(fam1)
        fam2 = make_family("FAM2", "F1", None)
        add_child(fam2, "C1")
        db.add_family(fam2)

        page = make_explore_page(db, FakeReport())
        self.assertEqual(page._get_person_children(father), ["C1", "C2"])


# -------------------------------------------------------------------------
#
# GenerationDepthTest
#
# -------------------------------------------------------------------------
class GenerationDepthTest(unittest.TestCase):
    """
    Test the memoized ancestor/descendant generation depth calculation.
    """

    def _entry(self, parents=(), children=()) -> dict:
        return {
            "fullName": "",
            "birthYear": None,
            "deathYear": None,
            "parents": list(parents),
            "children": list(children),
            "maxAncestorGenerations": 0,
            "maxDescendantGenerations": 0,
        }

    def test_no_relatives_is_zero(self):
        people = {PersonHandle("A"): self._entry()}
        depth = _compute_generation_depth(
            PersonHandle("A"), people, "parents", {}, set()
        )
        self.assertEqual(depth, 0)

    def test_simple_three_generation_chain(self):
        people = {
            PersonHandle("GRANDPARENT"): self._entry(children=[PersonHandle("PARENT")]),
            PersonHandle("PARENT"): self._entry(
                parents=[PersonHandle("GRANDPARENT")],
                children=[PersonHandle("CHILD")],
            ),
            PersonHandle("CHILD"): self._entry(parents=[PersonHandle("PARENT")]),
        }
        _compute_all_generation_depths(people)
        self.assertEqual(people[PersonHandle("CHILD")]["maxAncestorGenerations"], 2)
        self.assertEqual(
            people[PersonHandle("GRANDPARENT")]["maxDescendantGenerations"], 2
        )

    def test_cycle_terminates_and_is_finite(self):
        """
        A data-entry cycle (A's parent is B, B's parent is A) must not
        cause infinite recursion.
        """
        people = {
            PersonHandle("A"): self._entry(parents=[PersonHandle("B")]),
            PersonHandle("B"): self._entry(parents=[PersonHandle("A")]),
        }
        with self.assertLogs(level="WARNING"):
            depth = _compute_generation_depth(
                PersonHandle("A"), people, "parents", {}, set()
            )
        self.assertIsInstance(depth, int)


# -------------------------------------------------------------------------
#
# GenerationInfoLabelTest
#
# -------------------------------------------------------------------------
class GenerationInfoLabelTest(unittest.TestCase):
    """
    Test the translated "+N generation(s)" info labels attached to
    dataset entries by _add_info_labels.
    """

    def _entry(self, ancestors: int = 0, descendants: int = 0) -> dict:
        """
        Build a dataset entry with the given computed generation depths.
        """
        return {
            "fullName": "",
            "birthYear": None,
            "deathYear": None,
            "parents": [],
            "children": [],
            "maxAncestorGenerations": ancestors,
            "maxDescendantGenerations": descendants,
        }

    def _page(self) -> ExplorePage:
        """
        Build an ExplorePage whose locale carries an empty translation,
        so the English msgids are returned unchanged.
        """
        page = make_explore_page(FakeDb(), FakeReport())
        page.rlocale = FakeLocale(gettext.NullTranslations())
        return page

    def test_label_helper_singular(self):
        """
        The pure helper renders the singular msgid for depth 1.
        """
        translation = gettext.NullTranslations()
        self.assertEqual(_generation_info_label(translation, 1), "+1 generation")

    def test_label_helper_plural(self):
        """
        The pure helper renders the plural msgid for depths >= 2.
        """
        translation = gettext.NullTranslations()
        self.assertEqual(_generation_info_label(translation, 3), "+3 generations")

    def test_depth_zero_omits_fields(self):
        """
        A depth-0 entry gains no label keys at all, signaling the UI not
        to show an info node.
        """
        people = {PersonHandle("A"): self._entry()}
        page = self._page()
        page._add_info_labels(people)
        entry = people[PersonHandle("A")]
        self.assertNotIn("ancestorInfoLabel", entry)
        self.assertNotIn("descendantInfoLabel", entry)

    def test_depth_one_singular_label(self):
        """
        Depth 1 on both sides yields the singular label for each.
        """
        people = {PersonHandle("A"): self._entry(ancestors=1, descendants=1)}
        page = self._page()
        page._add_info_labels(people)
        entry = people[PersonHandle("A")]
        self.assertEqual(entry["ancestorInfoLabel"], "+1 generation")
        self.assertEqual(entry["descendantInfoLabel"], "+1 generation")

    def test_depth_plural_label(self):
        """
        Depths >= 2 yield the plural label for each side.
        """
        people = {PersonHandle("A"): self._entry(ancestors=3, descendants=2)}
        page = self._page()
        page._add_info_labels(people)
        entry = people[PersonHandle("A")]
        self.assertEqual(entry["ancestorInfoLabel"], "+3 generations")
        self.assertEqual(entry["descendantInfoLabel"], "+2 generations")

    def test_only_nonzero_side_is_labeled(self):
        """
        When one side is at depth 0, only the other side gets a label key.
        """
        people = {PersonHandle("A"): self._entry(ancestors=2, descendants=0)}
        page = self._page()
        page._add_info_labels(people)
        entry = people[PersonHandle("A")]
        self.assertEqual(entry["ancestorInfoLabel"], "+2 generations")
        self.assertNotIn("descendantInfoLabel", entry)


# -------------------------------------------------------------------------
#
# BuildExploreDatasetTest
#
# -------------------------------------------------------------------------
class BuildExploreDatasetTest(unittest.TestCase):
    """
    Test the top-level dataset-building orchestration.
    """

    def test_scoped_to_obj_dict_person(self):
        """
        Only handles present in report.obj_dict[Person] become dataset
        entries, and out-of-scope relatives are filtered out of
        parents/children arrays.
        """
        db = FakeDb()
        father = db.add_person(make_person("F1", make_name("Dad", "Smith")))
        child = db.add_person(make_person("C1", make_name("Kid", "Smith")))
        fam = make_family("FAM1", "F1", None)
        add_child(fam, "C1")
        db.add_family(fam)

        report = FakeReport()
        report.obj_dict[Person] = {"C1"}  # father intentionally excluded

        page = make_explore_page(db, report)
        dataset = page._build_explore_dataset()

        self.assertEqual(set(dataset["people"].keys()), {"C1"})
        self.assertEqual(dataset["people"]["C1"]["parents"], [])

    def test_missing_person_handle_is_skipped(self):
        db = FakeDb()
        report = FakeReport()
        report.obj_dict[Person] = {"GHOST"}

        page = make_explore_page(db, report)
        dataset = page._build_explore_dataset()

        self.assertEqual(dataset["people"], {})

    def test_dataset_includes_info_labels(self):
        """
        _build_explore_dataset attaches generation-count labels for sides
        with ancestors/descendants and omits them at depth 0.
        """
        db = FakeDb()
        db.add_person(make_person("F1", make_name("Dad", "Smith")))
        db.add_person(make_person("C1", make_name("Kid", "Smith")))
        fam = make_family("FAM1", "F1", None)
        add_child(fam, "C1")
        db.add_family(fam)

        report = FakeReport()
        report.obj_dict[Person] = {"F1", "C1"}

        page = make_explore_page(db, report)
        page.rlocale = FakeLocale(gettext.NullTranslations())
        dataset = page._build_explore_dataset()

        self.assertEqual(
            dataset["people"]["F1"]["descendantInfoLabel"], "+1 generation"
        )
        self.assertNotIn("ancestorInfoLabel", dataset["people"]["F1"])
        self.assertEqual(dataset["people"]["C1"]["ancestorInfoLabel"], "+1 generation")
        self.assertNotIn("descendantInfoLabel", dataset["people"]["C1"])


# -------------------------------------------------------------------------
#
# WriteExploreDatasetTest
#
# -------------------------------------------------------------------------
class WriteExploreDatasetTest(unittest.TestCase):
    """
    Test that the dataset is written through report.create_file, so it
    lands next to the explore page (per-language directory / archive
    aware) instead of in a single shared webroot location.
    """

    def test_dataset_written_beside_page(self):
        """
        The dataset is serialized into the file handle returned by
        report.create_file("explore_dataset", ext=".json") -- the file
        the report creates in the same per-language directory as the
        explore page -- and that file is then finished via close_file.
        """
        db = FakeDb()
        db.add_person(make_person("P1", make_name("Helen", "Halblaub")))
        report = FakeReport()
        report.obj_dict[Person] = {"P1"}
        page = make_explore_page(db, report)
        page.rlocale = FakeLocale(gettext.NullTranslations())
        dataset = page._build_explore_dataset()

        page._write_explore_dataset(dataset)

        self.assertEqual(report.created_files, [("explore_dataset", ".json")])
        self.assertEqual(len(report.closed_files), 1)
        json_file, json_io = report.closed_files[0]
        self.assertEqual(json_file.getvalue(), json.dumps(dataset, indent=4))
        self.assertIsNone(json_io)

    def test_no_direct_webroot_write(self):
        """
        The dataset is written only through report.create_file; the fake
        report deliberately exposes no html_dir attribute, so any direct
        write to the shared webroot would fail this test.
        """
        db = FakeDb()
        db.add_person(make_person("P1", make_name("Helen", "Halblaub")))
        report = FakeReport()
        report.obj_dict[Person] = {"P1"}
        page = make_explore_page(db, report)
        dataset = page._build_explore_dataset()

        page._write_explore_dataset(dataset)

        self.assertEqual(report.created_files, [("explore_dataset", ".json")])


if __name__ == "__main__":
    unittest.main()
