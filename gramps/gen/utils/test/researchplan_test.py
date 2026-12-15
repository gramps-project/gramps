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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Fictional checks for local research-plan gaps and brief privacy.

These checks exist for the concrete privacy risk in shareable briefs:
a living or private person's recorded details must never be rendered
into text intended to leave the tree unless explicitly enabled.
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
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.proxy.private import PrivateProxyDb
from gramps.gen.types import CitationHandle, PersonHandle
from gramps.gen.lib import (
    ChildRef,
    Date,
    Event,
    EventRef,
    EventType,
    Family,
    Name,
    Person,
    Surname,
)
from gramps.gen.utils import researchplan
from gramps.gen.utils.researchplan import (
    Coverage,
    CoverageCache,
    ResearchPlan,
    ResearchTask,
    build_research_plan,
    iter_person_coverage,
    person_coverage,
    render_research_brief,
    save_research_text,
)


# -------------------------------------------------------------------------
#
# FakeDatabase
#
# -------------------------------------------------------------------------
class FakeDatabase:
    """Smallest read surface used by the fictional plan checks."""

    def __init__(self, person: Person, event: Event) -> None:
        """Keep only the fictional person and birth event."""
        self._people = {person.handle: person}
        self._events = {event.handle: event}
        self._families: dict[str, Family] = {}

    def is_open(self) -> bool:
        """Report the fictional tree as open."""
        return True

    def get_person_from_handle(self, handle: str) -> Person | None:
        """Return a fictional person by handle."""
        return self._people.get(handle)

    def get_event_from_handle(self, handle: str) -> Event | None:
        """Return a fictional event by handle."""
        return self._events.get(handle)

    def get_place_from_handle(self, handle: str) -> None:
        """Return no fictional place."""
        return None

    def get_family_from_handle(self, handle: str) -> Family | None:
        """Return a fictional family by handle."""
        return self._families.get(handle)

    def method(self, name: str, *args: object):  # type: ignore[no-untyped-def]
        """Resolve a Gramps-style dynamic getter name."""
        resolved = (
            name
            % tuple(
                value.lower() if isinstance(value, str) else value for value in args
            )
            if args
            else name
        )
        return getattr(self, resolved, None)

    def iter_person_handles(self):  # type: ignore[no-untyped-def]
        """Yield the fictional person handles."""
        return iter(self._people)


def fictional_person() -> tuple[Person, Event]:
    """Build one fictional person with an uncited recorded birth."""
    surname = Surname()
    surname.set_surname("Fictional")
    name = Name()
    name.set_first_name("Ada")
    name.add_surname(surname)
    person = Person()
    person.handle = "fictional-person"
    person.set_gramps_id("I0001")
    person.set_primary_name(name)
    date = Date()
    date.set_yr_mon_day(1880, 1, 2)
    event = Event()
    event.handle = "fictional-birth"
    event.set_type(EventType(EventType.BIRTH))
    event.set_date_object(date)
    reference = EventRef()
    reference.set_reference_handle(event.handle)
    person.set_birth_ref(reference)
    person.add_event_ref(reference)
    return person, event


# -------------------------------------------------------------------------
#
# ResearchPlanTest
#
# -------------------------------------------------------------------------
class ResearchPlanTest(unittest.TestCase):
    """Verify fictional gap detection and shareable-brief withholding."""

    def test_missing_claim_never_rounds_to_complete(self) -> None:
        """A single uncited claim remains actionable on a large timeline."""
        self.assertEqual(Coverage(201, 200).percent, 99)
        self.assertEqual(Coverage(201, 201).percent, 100)
        self.assertEqual(Coverage().percent, 0)

    def test_research_text_preserves_prior_document_and_tree(self) -> None:
        """A failed save or aliased destination must not truncate user data."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tree = root / "tree"
            tree.mkdir()
            database = make_database("sqlite")
            database.load(str(tree))
            try:
                name = tree / "name.txt"
                name.write_text("Fictional tree", encoding="utf-8")
                target = root / "Ł-brief.txt"
                save_research_text(database, str(target), "Fictional Ł\n")
                self.assertEqual(target.read_bytes(), "Fictional Ł\n".encode())
                with patch.object(researchplan.os, "fsync", side_effect=OSError()):
                    with self.assertRaises(OSError):
                        save_research_text(database, str(target), "Not saved")
                self.assertEqual(target.read_bytes(), "Fictional Ł\n".encode())
                self.assertFalse(list(root.glob(".gramps-research-*")))
                save_research_text(database, str(target), "Complete replacement")
                alias = root / "alias.txt"
                os.link(target, alias)
                with self.assertRaises(OSError):
                    save_research_text(database, str(alias), "Unwanted")
                with self.assertRaises(OSError):
                    save_research_text(database, str(name), "Unwanted")
                self.assertEqual(name.read_text(encoding="utf-8"), "Fictional tree")
                self.assertEqual(target.read_bytes(), b"Complete replacement")
            finally:
                database.close()

    def test_research_text_rejects_concurrent_changes(self) -> None:
        """A file created or edited while staging is not the agreed destination."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tree = root / "tree"
            tree.mkdir()
            database = make_database("sqlite")
            database.load(str(tree))
            try:
                target = root / "brief.txt"
                for content in ("Created independently", "Changed independently"):
                    with patch.object(
                        researchplan.os,
                        "fsync",
                        side_effect=lambda descriptor: target.write_text(
                            content, encoding="utf-8"
                        ),
                    ):
                        with self.assertRaises(OSError):
                            save_research_text(database, str(target), "Unwanted")
                    self.assertEqual(target.read_text(encoding="utf-8"), content)
                    self.assertFalse(list(root.glob(".gramps-research-*")))
            finally:
                database.close()

    def test_projection_never_forwards_unfiltered_bulk_readers(self) -> None:
        """Private people, events and families cannot leak into scans or duplicates."""
        with tempfile.TemporaryDirectory() as folder:
            database = make_database("sqlite")
            database.load(folder)
            try:
                with DbTxn("Fictional visibility", database) as txn:
                    public = Person()
                    public.get_primary_name().set_first_name("Visible")
                    event = Event()
                    event.set_type(EventType.BIRTH)
                    event.set_date_object(Date(1880, 1, 1))
                    reference = EventRef()
                    reference.set_reference_handle(database.add_event(event, txn))
                    public.add_event_ref(reference)
                    public.set_birth_ref(reference)
                    visible = database.add_person(public, txn)
                    hidden = Person()
                    hidden.set_privacy(True)
                    hidden.get_primary_name().set_first_name("Visible")
                    hidden.add_event_ref(reference)
                    hidden.set_birth_ref(reference)
                    database.add_person(hidden, txn)
                projection = PrivateProxyDb(database)
                with (
                    patch.object(database, "_iter_raw_person_data") as people,
                    patch.object(database, "_iter_raw_event_data") as events,
                    patch.object(database, "_iter_raw_family_data") as families,
                    patch.object(researchplan, "probably_alive", return_value=False),
                ):
                    CoverageCache(projection, preload=True)
                    self.assertEqual(
                        list(iter_person_coverage(projection)),
                        [(visible, Coverage(2, 0))],
                    )
                    plan = build_research_plan(projection, visible)
                    assert plan is not None
                    self.assertNotIn(
                        "review-duplicates", {task.key for task in plan.tasks}
                    )
                    people.assert_not_called()
                    events.assert_not_called()
                    families.assert_not_called()
            finally:
                database.close()

    def test_plan_reports_recorded_gaps_without_deciding_identity(self) -> None:
        """An uncited birth with no parents or death yields lead tasks."""
        person, event = fictional_person()
        database = FakeDatabase(person, event)
        with patch.object(researchplan, "probably_alive", return_value=False):
            plan = build_research_plan(database, person.handle)  # type: ignore[arg-type]
        self.assertIsNotNone(plan)
        assert plan is not None
        keys = {task.key for task in plan.tasks}
        self.assertIn("cite-birth", keys)
        self.assertIn("identify-parents", keys)
        self.assertIn("find-death", keys)
        self.assertEqual(plan.coverage.cited_claims, 0)
        # Primary name plus the birth event, counted once however referenced.
        self.assertEqual(plan.coverage.total_claims, 2)
        self.assertEqual(
            person_coverage(database, person),  # type: ignore[arg-type]
            plan.coverage,
        )

    def test_associates_stay_out_of_shareable_briefs(self) -> None:
        """Recorded cluster members appear locally, never in shared text."""
        person, event = fictional_person()
        database = FakeDatabase(person, event)
        mother_name = Name()
        mother_name.set_first_name("Mary")
        surname = Surname()
        surname.set_surname("Fictional")
        mother_name.add_surname(surname)
        mother = Person()
        mother.handle = "fictional-mother"
        mother.set_gramps_id("I0002")
        mother.set_primary_name(mother_name)
        database._people[mother.handle] = mother
        family = Family()
        family.handle = "fictional-family"
        family.set_mother_handle(mother.handle)
        child_ref = ChildRef()
        child_ref.set_reference_handle(person.handle)
        family.add_child_ref(child_ref)
        database._families[family.handle] = family
        person.add_parent_family_handle(family.handle)
        with patch.object(researchplan, "probably_alive", return_value=False):
            plan = build_research_plan(database, person.handle)  # type: ignore[arg-type]
        assert plan is not None
        self.assertTrue(any("Mary" in item for item in plan.associates))
        self.assertIn("Mary", render_research_brief(plan))
        self.assertNotIn("Mary", render_research_brief(plan, shareable=True))

    def test_shareable_brief_withholds_living_details(self) -> None:
        """Names, dates, reasons and searches stay out of a shareable brief."""
        plan = ResearchPlan(
            person_handle="fictional-person",  # type: ignore[arg-type]
            gramps_id="I0001",
            display_name="Fictional, Ada",
            known=("Birth: 1880, Secretville",),
            tasks=(
                ResearchTask(
                    key="find-birth",
                    title="Find birth or baptism evidence",
                    reason="Recorded at Secretville in 1880",
                    searches=('"Fictional, Ada" birth Secretville',),
                ),
            ),
            living_or_private=True,
        )
        brief = render_research_brief(plan, shareable=True)
        self.assertNotIn("Ada", brief)
        self.assertNotIn("1880", brief)
        self.assertNotIn("Secretville", brief)
        self.assertIn("withheld", brief)
        local = render_research_brief(plan)
        self.assertIn("Ada", local)

    def test_chronology_conflicts_flag_lifespan_and_out_of_range_events(self) -> None:
        """Improbable lifespan and out-of-range events surface; burial does not."""
        person, birth = fictional_person()
        database = FakeDatabase(person, birth)

        death_date = Date()
        death_date.set_yr_mon_day(2005, 3, 4)
        death = Event()
        death.handle = "fictional-death"
        death.set_type(EventType(EventType.DEATH))
        death.set_date_object(death_date)
        death_ref = EventRef()
        death_ref.set_reference_handle(death.handle)
        person.set_death_ref(death_ref)
        person.add_event_ref(death_ref)
        database._events[death.handle] = death

        early_date = Date()
        early_date.set_yr_mon_day(1875, 5, 6)
        early = Event()
        early.handle = "fictional-early"
        early.set_type(EventType(EventType.RESIDENCE))
        early.set_date_object(early_date)
        early_ref = EventRef()
        early_ref.set_reference_handle(early.handle)
        person.add_event_ref(early_ref)
        database._events[early.handle] = early

        late_date = Date()
        late_date.set_yr_mon_day(2010, 1, 1)
        late = Event()
        late.handle = "fictional-late"
        late.set_type(EventType(EventType.CENSUS))
        late.set_date_object(late_date)
        late_ref = EventRef()
        late_ref.set_reference_handle(late.handle)
        person.add_event_ref(late_ref)
        database._events[late.handle] = late

        burial_date = Date()
        burial_date.set_yr_mon_day(2006, 1, 1)
        burial = Event()
        burial.handle = "fictional-burial"
        burial.set_type(EventType(EventType.BURIAL))
        burial.set_date_object(burial_date)
        burial_ref = EventRef()
        burial_ref.set_reference_handle(burial.handle)
        person.add_event_ref(burial_ref)
        database._events[burial.handle] = burial

        with patch.object(researchplan, "probably_alive", return_value=False):
            plan = build_research_plan(database, person.handle)  # type: ignore[arg-type]
        assert plan is not None
        self.assertTrue(any("125" in item for item in plan.conflicts))
        self.assertTrue(any("1875" in item for item in plan.conflicts))
        self.assertTrue(any("2010" in item for item in plan.conflicts))
        self.assertFalse(any("2006" in item for item in plan.conflicts))
        self.assertIn("resolve-date-conflict", {task.key for task in plan.tasks})

    def test_coverage_cache_and_raw_duplicate_scan_match_sqlite(self) -> None:
        """CoverageCache and raw duplicate scan match uncached SQLite behaviour."""
        tmpdir = Path(tempfile.mkdtemp())
        db = make_database("sqlite")
        try:
            db.load(str(tmpdir))
            with DbTxn("fictional-fixtures", db) as txn:

                def make_person(
                    first: str, last: str, year: int, cited: bool
                ) -> PersonHandle:
                    """Return the handle assigned to the fictional person."""
                    surname = Surname()
                    surname.set_surname(last)
                    name = Name()
                    name.set_first_name(first)
                    name.add_surname(surname)
                    if cited:
                        name.add_citation(CitationHandle("cit-name"))
                    person = Person()
                    person.set_primary_name(name)
                    ev = Event()
                    ev.set_type(EventType(EventType.BIRTH))
                    d = Date()
                    d.set_yr_mon_day(year, 6, 1)
                    ev.set_date_object(d)
                    if cited:
                        ev.add_citation(CitationHandle("cit-birth"))
                    eh = db.add_event(ev, txn)
                    er = EventRef()
                    er.set_reference_handle(eh)
                    person.set_birth_ref(er)
                    person.add_event_ref(er)
                    return PersonHandle(db.add_person(person, txn))

                h1 = make_person("Ada", "Fictional", 1880, True)
                h2 = make_person("Ada", "Fictional", 1881, False)
                h3 = make_person("Other", "Fictional", 1880, False)
                mar = Event()
                mar.set_type(EventType(EventType.MARRIAGE))
                mar.add_citation(CitationHandle("cit-mar"))
                mh = db.add_event(mar, txn)
                fam = Family()
                fam.set_mother_handle(h1)
                cr = ChildRef()
                cr.set_reference_handle(h3)
                cr.add_citation(CitationHandle("cit-child"))
                fam.add_child_ref(cr)
                mer = EventRef()
                mer.set_reference_handle(mh)
                fam.add_event_ref(mer)
                fh = db.add_family(fam, txn)
                p1 = db.get_person_from_handle(h1)
                p1.add_family_handle(fh)
                db.commit_person(p1, txn)
                p3 = db.get_person_from_handle(h3)
                p3.add_parent_family_handle(fh)
                db.commit_person(p3, txn)

            cache = CoverageCache(db, preload=True)
            with closing(db._iter_raw_person_data()) as raw_people:
                for handle, raw in raw_people:
                    person = db.get_person_from_handle(handle)
                    expected = person_coverage(db, person)
                    self.assertEqual(person_coverage(db, person, cache=cache), expected)
                    self.assertEqual(
                        cache.coverage_for_raw_person(handle, raw), expected
                    )

            with patch.object(researchplan, "probably_alive", return_value=False):
                plan = build_research_plan(db, h1)  # type: ignore[arg-type]
            assert plan is not None
            self.assertIn("review-duplicates", {task.key for task in plan.tasks})
            self.assertEqual(
                plan.coverage, person_coverage(db, db.get_person_from_handle(h1))
            )
            self.assertTrue(any(task.target_handle == h2 for task in plan.tasks))
        finally:
            db.close()
            shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
