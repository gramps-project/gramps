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
Unit tests for the shared record scoring in gwizard_base (tiers) and the
GWizard Multi-Archive Record Scan engine (gwizard_filemerge_recordscan).
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import datetime
import os
import tempfile
import threading
import unittest
from typing import Any
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.types import PersonGrampsID, PersonHandle
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.lib import (
    ChildRef,
    Date,
    Event,
    EventRef,
    EventRoleType,
    EventType,
    Family,
    Name,
    NameType,
    Person,
    Surname,
)
from gramps.gen.gwizard.gwizard_base import (
    RECORD_TIERS,
    TIER_GMSB,
    TIER_GMSB_BOTH_PARENTS,
    TIER_GMSB_ONE_PARENT,
    TIER_GS,
    TIER_GSB,
    TIER_SCORE,
    RecordCandidate,
    RecordQuery,
    record_match_text,
    score_record,
    score_record_tier,
)
from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
    RECORD_SOURCE_CATEGORY,
    STATUS_CITED,
    STATUS_ERROR,
    STATUS_LINKED,
    STATUS_OK,
    STATUS_SKIPPED,
    STOP_ALLOWANCE,
    STOP_SCAN_LIMIT,
    STOP_SIGNED_OUT,
    STOP_THROTTLED,
    STOP_UNAVAILABLE,
    PersonScan,
    RateLimiter,
    RecordScanner,
    RecordSource,
    RecordSourceNoAccess,
    RecordSourceNoAnswer,
    RecordSourceSignedOut,
    RecordSourceThrottled,
    ScanCache,
    ScanItem,
    SourceMatch,
    build_scan_items,
    client_failure,
    discover_sources,
    missing_references,
    missing_summary,
    estimated_birth_year,
    matches_for_tier,
    has_surname,
    is_no_answer,
    is_surname,
    needs_request,
    other_given_names,
    query_for_person,
    saved_results_version,
    search_failure,
    split_given_names,
    spouse_names,
    scan_item,
    score_matches,
    source_tiers,
    split_cited,
    tier_cell,
)


def _candidate(**kwargs: Any) -> RecordCandidate:
    """Return a candidate with a surname list from ``surname``."""
    surname = kwargs.pop("surname", "")
    kwargs.setdefault("surnames", [surname] if surname else [])
    return RecordCandidate(**kwargs)


# ------------------------------------------------------------
#
# FakeSource
#
# ------------------------------------------------------------
class FakeSource(RecordSource):
    """A record source that answers from a dict, without network."""

    source_id = "fake"
    title = "Fake"
    min_interval = 0.0
    has_links = True

    def __init__(self, records: dict[str, list[SourceMatch]] | None = None) -> None:
        """Answer searches by surname from ``records``."""
        self.records = records or {}
        self.searches: list[RecordQuery] = []
        self.lookups: list[str] = []
        self.fail_for: set[str] = set()

    def linked_key(self, db: Any, person: Person) -> str:
        """Treat a person attribute-free URL description as the link."""
        for url in person.get_url_list():
            if url.get_description() == "fake":
                return url.get_path()
        return ""

    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """Return the stored records for the first surname."""
        self.searches.append(query)
        surname = query.surnames[0] if query.surnames else ""
        if surname in self.fail_for:
            raise RuntimeError("site down")
        return list(self.records.get(surname, []))

    def lookup(self, key: str) -> SourceMatch | None:
        """Return a record for a linked key."""
        self.lookups.append(key)
        return SourceMatch(key, key, _candidate(given="Linked", surname="Person"))


# ------------------------------------------------------------
#
# _RefuseFor
#
# ------------------------------------------------------------
class _RefuseFor(FakeSource):
    """
    A source that answers its first search, then refuses the next
    ``refusals`` requests as too many, then answers again.
    """

    def __init__(self, refusals: int, retry_after: float | None) -> None:
        """Set how many refusals come, and the wait each one asks for."""
        super().__init__()
        self.refusals = refusals
        self.retry_after = retry_after
        self.answered = 0

    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """Answer once, refuse ``refusals`` times, then answer again."""
        if self.answered >= 1 and self.refusals > 0:
            self.refusals -= 1
            self.searches.append(query)
            raise RecordSourceThrottled("too many requests", self.retry_after)
        self.answered += 1
        return super().search(query)


# ------------------------------------------------------------
#
# RecordTierTest
#
# ------------------------------------------------------------
class RecordTierTest(unittest.TestCase):
    """Scoring at the three match levels."""

    QUERY = RecordQuery(
        given="Thomas",
        middle="Lee",
        surnames=["Parsons"],
        birth_year=1842,
        death_year=1910,
        gender="male",
    )

    def test_full_score_uses_every_part(self) -> None:
        """A perfect candidate scores 100 and compares years."""
        cand = _candidate(
            given="Thomas",
            middle="Lee",
            surname="Parsons",
            birth_years=(1842, 1842),
            death_years=(1910, 1910),
            gender="male",
        )
        result = score_record(self.QUERY, cand)
        self.assertEqual(result.score, 100.0)
        self.assertTrue(result.compared_years)
        self.assertEqual(record_match_text(result), "100%")

    def test_gs_ignores_years_and_middle(self) -> None:
        """g/s is judged on given and surname only."""
        cand = _candidate(
            given="Thomas",
            middle="Xavier",
            surname="Parsons",
            birth_years=(1700, 1700),
        )
        result = score_record_tier(self.QUERY, cand, TIER_GS)
        assert result is not None
        self.assertEqual(result.score, 100.0)
        self.assertFalse(result.compared_years)

    def test_gsb_needs_birth_on_both_sides(self) -> None:
        """g/s/b cannot be judged without a candidate birth year."""
        cand = _candidate(given="Thomas", surname="Parsons")
        self.assertIsNone(score_record_tier(self.QUERY, cand, TIER_GSB))
        cand.birth_years = (1844, 1844)
        result = score_record_tier(self.QUERY, cand, TIER_GSB)
        assert result is not None
        self.assertLess(result.score, 100.0)
        self.assertGreater(result.score, 80.0)

    def test_gmsb_needs_middle_and_penalizes_other_middle(self) -> None:
        """g/m/s/b needs middle names and a differing one lowers the score."""
        cand = _candidate(given="Thomas", surname="Parsons", birth_years=(1842, 1842))
        self.assertIsNone(score_record_tier(self.QUERY, cand, TIER_GMSB))
        cand.middle = "Lee"
        same = score_record_tier(self.QUERY, cand, TIER_GMSB)
        cand.middle = "Xavier"
        other = score_record_tier(self.QUERY, cand, TIER_GMSB)
        assert same is not None and other is not None
        self.assertEqual(same.score, 100.0)
        self.assertLess(other.score, same.score)

    def test_tier_needs_names(self) -> None:
        """No tier can be judged without both a given name and a surname."""
        cand = _candidate(surname="Parsons", birth_years=(1842, 1842))
        for tier in (TIER_GS, TIER_GSB, TIER_GMSB):
            self.assertIsNone(score_record_tier(self.QUERY, cand, tier))

    def test_gender_halves_every_tier(self) -> None:
        """A differing known gender halves tier scores too."""
        cand = _candidate(given="Thomas", surname="Parsons", gender="female")
        result = score_record_tier(self.QUERY, cand, TIER_GS)
        assert result is not None
        self.assertEqual(result.score, 50.0)

    def test_maiden_from_middle(self) -> None:
        """The last middle name counts as a surname only when asked."""
        query = RecordQuery(given="Mary", surnames=["Kreizer"])
        plain = _candidate(given="Mary", middle="Kreizer", surname="Smith")
        maiden = _candidate(
            given="Mary", middle="Kreizer", surname="Smith", maiden_from_middle=True
        )
        self.assertGreater(
            score_record(query, maiden).score, score_record(query, plain).score
        )

    def _with_parents(
        self, father: str = "", mother: str = "", **kw: Any
    ) -> RecordCandidate:
        """A g/m/s/b-perfect candidate with the given parents."""
        values = dict(
            given="Thomas",
            middle="Lee",
            surname="Parsons",
            birth_years=(1842, 1842),
            gender="male",
        )
        values.update(kw)
        cand = _candidate(**values)
        cand.father_given = father
        cand.mother_given = mother
        return cand

    def _query(self, father: str = "John", mother: str = "Mary") -> RecordQuery:
        """Return a query for Thomas Lee Parsons with these parents."""
        return RecordQuery(
            given="Thomas",
            middle="Lee",
            surnames=["Parsons"],
            birth_year=1842,
            gender="male",
            father_first_name=father,
            mother_first_name=mother,
        )

    def test_both_parents_tier(self) -> None:
        """f+m needs both parents on both sides; both count."""
        both = self._query()
        perfect = self._with_parents("John", "Mary")
        result = score_record_tier(both, perfect, TIER_GMSB_BOTH_PARENTS)
        assert result is not None
        self.assertEqual(result.score, 100.0)
        wrong_mother = self._with_parents("John", "Agnes")
        lower = score_record_tier(both, wrong_mother, TIER_GMSB_BOTH_PARENTS)
        assert lower is not None
        self.assertLess(lower.score, 100.0)
        # One parent missing on either side: cannot be judged.
        self.assertIsNone(
            score_record_tier(both, self._with_parents("John"), TIER_GMSB_BOTH_PARENTS)
        )
        self.assertIsNone(
            score_record_tier(self._query(mother=""), perfect, TIER_GMSB_BOTH_PARENTS)
        )

    def test_one_parent_tier_takes_the_better_parent(self) -> None:
        """f|m is judged with one parent, and a wrong other parent does not hurt."""
        query = self._query()
        father_only = score_record_tier(
            query, self._with_parents("John"), TIER_GMSB_ONE_PARENT
        )
        wrong_mother = score_record_tier(
            query, self._with_parents("John", "Agnes"), TIER_GMSB_ONE_PARENT
        )
        assert father_only is not None and wrong_mother is not None
        self.assertEqual(father_only.score, 100.0)
        self.assertEqual(wrong_mother.score, 100.0)
        self.assertIsNone(
            score_record_tier(query, self._with_parents(), TIER_GMSB_ONE_PARENT)
        )

    def test_parent_tiers_need_gmsb_parts(self) -> None:
        """Parent levels also need what g/m/s/b needs (a middle name here)."""
        cand = self._with_parents("John", "Mary", middle="")
        for tier in (TIER_GMSB_BOTH_PARENTS, TIER_GMSB_ONE_PARENT):
            self.assertIsNone(score_record_tier(self._query(), cand, tier))

    def test_parent_initials_and_gender(self) -> None:
        """A parent's initial counts 0.85; a differing gender halves the score."""
        query = self._query()
        initial = score_record_tier(
            query, self._with_parents("J.", "Mary"), TIER_GMSB_BOTH_PARENTS
        )
        assert initial is not None
        self.assertLess(initial.score, 100.0)
        self.assertGreater(initial.score, 90.0)
        other = score_record_tier(
            query,
            self._with_parents("John", "Mary", gender="female"),
            TIER_GMSB_BOTH_PARENTS,
        )
        assert other is not None
        self.assertEqual(other.score, 50.0)

    def test_full_score_ignores_parents(self) -> None:
        """The overall score is unchanged by parents' names."""
        query = self._query()
        self.assertEqual(
            score_record(query, self._with_parents("John", "Mary")).score,
            score_record(query, self._with_parents("Peter", "Agnes")).score,
        )

    def test_unknown_tier(self) -> None:
        """An unknown tier name is an error."""
        with self.assertRaises(ValueError):
            score_record_tier(self.QUERY, _candidate(given="T"), "x")

    def test_other_first_name_scores_as_the_same_name(self) -> None:
        """A record under a nickname the tree has scores in full."""
        cand = _candidate(given="Peggy", surname="Parsons", birth_years=(1842, 1842))
        query = RecordQuery(given="Margaret", surnames=["Parsons"], birth_year=1842)
        self.assertLess(score_record(query, cand).score, 60.0)
        query.other_givens = ["Peggy"]
        self.assertEqual(score_record(query, cand).score, 100.0)

    def test_other_first_name_must_really_match(self) -> None:
        """A loose likeness or an initial of another name earns nothing."""
        query = RecordQuery(given="Margaret", surnames=["Parsons"], birth_year=1842)
        for given in ("Patty", "P."):
            cand = _candidate(given=given, surname="Parsons", birth_years=(1842, 1842))
            query.other_givens = []
            before = score_record(query, cand).score
            query.other_givens = ["Peggy"]
            self.assertEqual(score_record(query, cand).score, before)


# ------------------------------------------------------------
#
# ScoringHelpersTest
#
# ------------------------------------------------------------
class ScoringHelpersTest(unittest.TestCase):
    """score_matches, tier_cell and matches_for_tier."""

    def setUp(self) -> None:
        """Three matches: exact, close, and one without a birth year."""
        self.query = RecordQuery(given="Thomas", surnames=["Walker"], birth_year=1950)
        self.matches = [
            SourceMatch("A", "a", _candidate(given="Thomas", surname="Walker")),
            SourceMatch(
                "B",
                "b",
                _candidate(given="Thomas", surname="Walker", birth_years=(1950, 1950)),
            ),
            SourceMatch(
                "C",
                "c",
                _candidate(given="Peter", surname="Brown", birth_years=(1930, 1930)),
            ),
        ]

    def test_sorted_best_first(self) -> None:
        """Matches come back best full score first."""
        scored = score_matches(self.query, self.matches)
        self.assertEqual(scored[0].match.key, "B")
        self.assertEqual(scored[-1].match.key, "C")

    def test_tier_cells(self) -> None:
        """g/s counts both exact names; g/s/b only the dated one."""
        scored = score_matches(self.query, self.matches)
        gs = tier_cell(scored, TIER_GS, 80)
        gsb = tier_cell(scored, TIER_GSB, 80)
        gmsb = tier_cell(scored, TIER_GMSB, 80)
        self.assertEqual(gs.count, 2)
        self.assertEqual(gsb.count, 1)
        self.assertEqual(gsb.best, 100.0)
        self.assertFalse(gmsb.judged)
        self.assertEqual(gmsb.count, 0)

    def test_matches_for_tier(self) -> None:
        """Passing matches are offered; with none passing, all are."""
        scored = score_matches(self.query, self.matches)
        self.assertEqual(
            [s.match.key for s in matches_for_tier(scored, TIER_GSB, 80)], ["B"]
        )
        self.assertEqual(len(matches_for_tier(scored, TIER_GSB, 101)), 3)
        self.assertEqual(matches_for_tier(scored, None, 80)[0].match.key, "B")

    def test_single_score_tier(self) -> None:
        """TIER_SCORE is the full score, judged even without a surname."""
        scored = score_matches(self.query, self.matches, (TIER_SCORE,))
        self.assertEqual(list(scored[0].tiers), [TIER_SCORE])
        for item in scored:
            tier = item.tiers[TIER_SCORE]
            assert tier is not None
            self.assertEqual(tier.score, item.full.score)
        cell = tier_cell(scored, TIER_SCORE, 80)
        self.assertTrue(cell.judged)
        self.assertEqual(cell.count, 2)
        given_only = _candidate(given="Thomas")
        self.assertIsNone(score_record_tier(self.query, given_only, TIER_GS))
        self.assertIsNotNone(score_record_tier(self.query, given_only, TIER_SCORE))

    def test_source_tiers(self) -> None:
        """A source shows its own columns; unknown or none gives the default."""

        # ------------------------------------------------------------
        #
        # OneColumn
        #
        # ------------------------------------------------------------
        class OneColumn(FakeSource):
            """A source with only the overall score column."""

            tiers = (TIER_SCORE,)

        # ------------------------------------------------------------
        #
        # Unknown
        #
        # ------------------------------------------------------------
        class Unknown(FakeSource):
            """A source naming a tier that does not exist."""

            tiers = ("nonsense",)

        self.assertEqual(source_tiers(FakeSource()), RECORD_TIERS)
        self.assertEqual(source_tiers(OneColumn()), (TIER_SCORE,))
        self.assertEqual(source_tiers(Unknown()), RECORD_TIERS)

    def test_usage_text_default(self) -> None:
        """A source without a request allowance reports nothing."""
        self.assertEqual(FakeSource().usage_text(), "")


# ------------------------------------------------------------
#
# SourceMatchTest
#
# ------------------------------------------------------------
class SourceMatchTest(unittest.TestCase):
    """Serialization used by the cache."""

    def test_round_trip(self) -> None:
        """A match survives to_dict/from_dict, year ranges as tuples."""
        match = SourceMatch(
            "Parsons-12",
            "Thomas Parsons (1842-1910)",
            _candidate(
                given="Thomas",
                surname="Parsons",
                birth_years=(1840, 1849),
                gender="male",
                maiden_from_middle=True,
            ),
            url="https://example.org/Parsons-12",
            data={"profile": {"Name": "Parsons-12"}},
        )
        back = SourceMatch.from_dict(match.to_dict())
        self.assertEqual(back, match)
        self.assertEqual(back.candidate.birth_years, (1840, 1849))


# ------------------------------------------------------------
#
# DatabaseTestBase
#
# ------------------------------------------------------------
class DatabaseTestBase(unittest.TestCase):
    """An in-memory Family Tree with a few people."""

    def setUp(self) -> None:
        """Create the database."""
        self.db = make_database("sqlite")
        self.db.load(":memory:")

    def tearDown(self) -> None:
        """Close the database."""
        self.db.close()

    def add_person(
        self,
        given: str,
        surname: str,
        gender: int = Person.MALE,
        birth: int | None = None,
        baptism: int | None = None,
        link: str = "",
    ) -> Person:
        """Add a person with an optional birth or baptism year."""
        person = Person()
        name = Name()
        name.set_first_name(given)
        surn = Surname()
        surn.set_surname(surname)
        name.add_surname(surn)
        person.set_primary_name(name)
        person.set_gender(gender)
        if link:
            from gramps.gen.lib import Url

            url = Url()
            url.set_path(link)
            url.set_description("fake")
            person.add_url(url)
        with DbTxn("add person", self.db) as trans:
            for year, etype in ((birth, EventType.BIRTH), (baptism, EventType.BAPTISM)):
                if not year:
                    continue
                event = Event()
                event.set_type(EventType(etype))
                date = Date()
                date.set_yr_mon_day(year, 0, 0)
                event.set_date_object(date)
                self.db.add_event(event, trans)
                ref = EventRef()
                ref.set_reference_handle(event.get_handle())
                ref.set_role(EventRoleType.PRIMARY)
                person.add_event_ref(ref)
                if etype == EventType.BIRTH:
                    person.set_birth_ref(ref)
            self.db.add_person(person, trans)
        return person


# ------------------------------------------------------------
#
# QueryForPersonTest
#
# ------------------------------------------------------------
class QueryForPersonTest(DatabaseTestBase):
    """Reading a person into a RecordQuery."""

    def test_names_years_gender(self) -> None:
        """Given names split into first and middle; birth year read."""
        person = self.add_person("Thomas Lee", "Parsons", birth=1842)
        query = query_for_person(self.db, person)
        self.assertEqual(query.given, "Thomas")
        self.assertEqual(query.middle, "Lee")
        self.assertEqual(query.surnames, ["Parsons"])
        self.assertEqual(query.birth_year, 1842)
        self.assertEqual(query.gender, "male")

    def test_parents_given_names(self) -> None:
        """The main family's father and mother give the parents' names."""
        child = self.add_person("Peter", "Smith")
        father = self.add_person("John Paul", "Smith")
        mother = self.add_person("Mary", "Jones", Person.FEMALE)
        family = Family()
        family.set_father_handle(father.get_handle())
        family.set_mother_handle(mother.get_handle())
        with DbTxn("family", self.db) as trans:
            self.db.add_family(family, trans)
            child.add_parent_family_handle(family.get_handle())
            self.db.commit_person(child, trans)
        query = query_for_person(self.db, child)
        self.assertEqual(query.father_first_name, "John Paul")
        self.assertEqual(query.mother_first_name, "Mary")
        orphan = query_for_person(self.db, father)
        self.assertEqual((orphan.father_first_name, orphan.mother_first_name), ("", ""))

    def test_baptism_fallback(self) -> None:
        """A baptism year stands in for a missing birth."""
        person = self.add_person("Mary", "Smith", Person.FEMALE, baptism=1801)
        self.assertEqual(query_for_person(self.db, person).birth_year, 1801)

    def test_married_surnames(self) -> None:
        """A married alternate name and a husband's surname are added."""
        wife = self.add_person("Mary", "Kreizer", Person.FEMALE)
        husband = self.add_person("John", "Smith")
        alt = Name()
        alt.set_type(NameType(NameType.MARRIED))
        surn = Surname()
        surn.set_surname("Jones")
        alt.add_surname(surn)
        wife.add_alternate_name(alt)
        family = Family()
        family.set_father_handle(husband.get_handle())
        family.set_mother_handle(wife.get_handle())
        with DbTxn("family", self.db) as trans:
            self.db.add_family(family, trans)
            wife.add_family_handle(family.get_handle())
            self.db.commit_person(wife, trans)
        query = query_for_person(self.db, wife)
        self.assertEqual(query.surnames, ["Kreizer", "Jones", "Smith"])
        self.assertEqual(query.spouses, [("John", "Smith")])

    def test_married_surname_is_not_the_persons_own(self) -> None:
        """
        A woman with no surname of her own is skipped by the scans, though
        her husband's surname is kept for matching.
        """
        wife = self.add_person("Mary", "", Person.FEMALE)
        husband = self.add_person("John", "Smith")
        family = Family()
        family.set_father_handle(husband.get_handle())
        family.set_mother_handle(wife.get_handle())
        with DbTxn("family", self.db) as trans:
            self.db.add_family(family, trans)
            wife.add_family_handle(family.get_handle())
            self.db.commit_person(wife, trans)
        query = query_for_person(self.db, wife)
        self.assertEqual(query.surnames, ["Smith"])
        self.assertFalse(has_surname(query))
        self.assertTrue(has_surname(query_for_person(self.db, husband)))

        source = FakeSource()
        items = build_scan_items(self.db, [wife.get_handle()], sources=[source])
        statuses: list[str] = []
        RecordScanner(ScanCache(None)).run(
            [source], items, lambda _i, scan, _c: statuses.append(scan.status)
        )
        self.assertEqual(statuses, [STATUS_SKIPPED])
        self.assertEqual(source.searches, [])

    def test_placeholder_surname(self) -> None:
        """
        "Unknown" and the like count as no surname, and are not added as a
        married surname; real names that look similar are kept.
        """
        for text in (
            *("", "  ", "?", "???", "___", "--", "[--?--]", "Unknown", "UNKNOWN"),
            *("(unknown)", "<Unknown>", "Unk.", "N.N.", "NN", "N/A", "LNU", "None"),
            *("[Missing Surname]", "Surname Unknown", "Unknown?"),
        ):
            self.assertFalse(is_surname(text), text)
        for text in ("Smith", "Smith?", "Na", "Ng", "O", "Unkel", "Nunn", "\u674e"):
            self.assertTrue(is_surname(text), text)

        wife = self.add_person("Mary", "Jones", Person.FEMALE)
        husband = self.add_person("John", "Unknown")
        family = Family()
        family.set_father_handle(husband.get_handle())
        family.set_mother_handle(wife.get_handle())
        with DbTxn("family", self.db) as trans:
            self.db.add_family(family, trans)
            wife.add_family_handle(family.get_handle())
            self.db.commit_person(wife, trans)
        query = query_for_person(self.db, wife)
        self.assertEqual(query.surnames, ["Jones"])
        self.assertTrue(has_surname(query))
        self.assertFalse(has_surname(query_for_person(self.db, husband)))

        source = FakeSource()
        items = build_scan_items(self.db, [husband.get_handle()], sources=[source])
        self.assertEqual(scan_item(source, items[0]).status, STATUS_SKIPPED)
        self.assertEqual(source.searches, [])

    def test_spouse_names_both_ways(self) -> None:
        """Each partner's query names the other; a lone person has none."""
        wife = self.add_person("Mary Ann", "Jones", Person.FEMALE)
        husband = self.add_person("John Robert", "Brown")
        family = Family()
        family.set_father_handle(husband.get_handle())
        family.set_mother_handle(wife.get_handle())
        with DbTxn("family", self.db) as trans:
            self.db.add_family(family, trans)
            for partner in (wife, husband):
                partner.add_family_handle(family.get_handle())
                self.db.commit_person(partner, trans)
        self.assertEqual(spouse_names(self.db, wife), [("John", "Brown")])
        self.assertEqual(
            query_for_person(self.db, husband).spouses, [("Mary", "Jones")]
        )
        alone = self.add_person("William", "Gray")
        self.assertEqual(query_for_person(self.db, alone).spouses, [])

    def test_birth_estimated_from_child(self) -> None:
        """An undated parent gets a birth year estimated from a dated child."""
        father = self.add_person("John", "Smith")
        child = self.add_person("Peter", "Smith", birth=1880)
        family = Family()
        family.set_father_handle(father.get_handle())
        child_ref = ChildRef()
        child_ref.set_reference_handle(child.get_handle())
        family.add_child_ref(child_ref)
        with DbTxn("family", self.db) as trans:
            self.db.add_family(family, trans)
            father.add_family_handle(family.get_handle())
            self.db.commit_person(father, trans)
            child.add_parent_family_handle(family.get_handle())
            self.db.commit_person(child, trans)
        query = query_for_person(self.db, father)
        self.assertIsNone(query.birth_year)
        self.assertIsNotNone(query.estimated_birth_year)
        assert query.estimated_birth_year is not None
        self.assertLess(query.estimated_birth_year, 1880)
        self.assertGreater(query.estimated_birth_year, 1780)
        self.assertEqual(
            estimated_birth_year(self.db, father), query.estimated_birth_year
        )

    def test_no_estimate_when_dated_or_alone(self) -> None:
        """A dated person, or one with no dated relatives, gets no estimate."""
        dated = self.add_person("Mary", "Jones", Person.FEMALE, birth=1850)
        self.assertIsNone(query_for_person(self.db, dated).estimated_birth_year)
        alone = self.add_person("William", "Brown")
        self.assertIsNone(query_for_person(self.db, alone).estimated_birth_year)

    def test_other_first_names(self) -> None:
        """Alternate names, nicknames and the call name are all collected."""
        person = Person()
        name = Name()
        name.set_first_name('Margaret "Meg" Ann')
        name.set_nick_name("Peggy, Maggie")
        name.set_call_name("Ann")
        person.set_primary_name(name)
        for first in ("Greta Ann", "Margaret", "Unknown", "M."):
            alternate = Name()
            alternate.set_first_name(first)
            person.add_alternate_name(alternate)
        self.assertEqual(
            other_given_names(person), ["Greta", "Peggy", "Maggie", "Meg", "Ann"]
        )
        query = query_for_person(self.db, person)
        self.assertEqual((query.given, query.middle), ("Margaret", "Ann"))
        self.assertEqual(query.other_givens[:2], ["Greta", "Peggy"])

    def test_no_other_first_names(self) -> None:
        """A person with one plain name has none; no name is no error."""
        person = Person()
        self.assertEqual(other_given_names(person), [])
        name = Name()
        name.set_first_name("John Q.")
        person.set_primary_name(name)
        self.assertEqual(other_given_names(person), [])

    def test_split_given_names(self) -> None:
        """Quoted and bracketed nicknames come out; apostrophes stay."""
        self.assertEqual(
            split_given_names('John Q. "Jack"'), (["John", "Q."], ["Jack"])
        )
        self.assertEqual(split_given_names("Mary (Polly)"), (["Mary"], ["Polly"]))
        self.assertEqual(
            split_given_names("John 'Jack' Lee"), (["John", "Lee"], ["Jack"])
        )
        self.assertEqual(split_given_names("Gio' D'Arcy"), (["Gio'", "D'Arcy"], []))
        self.assertEqual(split_given_names('"Buddy"'), (["Buddy"], []))
        self.assertEqual(split_given_names(""), ([], []))


# ------------------------------------------------------------
#
# ScanTest
#
# ------------------------------------------------------------
class ScanTest(DatabaseTestBase):
    """build_scan_items, scan_item, the cache and RecordScanner."""

    def setUp(self) -> None:
        """Three people and a source that knows one of them."""
        super().setUp()
        self.parsons = self.add_person("Thomas", "Parsons", birth=1842)
        self.walker = self.add_person("Thomas", "Walker", birth=1950, link="Walker-7")
        self.abbot = self.add_person("Ann", "Abbot", Person.FEMALE)
        self.source = FakeSource(
            {
                "Parsons": [
                    SourceMatch(
                        "Parsons-1",
                        "Thomas Parsons",
                        _candidate(
                            given="Thomas",
                            surname="Parsons",
                            birth_years=(1842, 1842),
                        ),
                    )
                ]
            }
        )

    def test_cited_keys_read_and_skipped(self) -> None:
        """Cited records are read up front; skip_cited saves the search."""

        # ------------------------------------------------------------
        #
        # CitingSource
        #
        # ------------------------------------------------------------
        class CitingSource(FakeSource):
            """A source whose records the Parsonss already cite."""

            source_id = "citing"
            has_links = False

            def cited_keys(self, db: Any, person: Person) -> list[str]:
                """Return the record a Parsons already cites."""
                surname = person.get_primary_name().get_surname()
                return ["Parsons-1"] if surname == "Parsons" else []

        source = CitingSource(self.source.records)
        items = {i.surname: i for i in build_scan_items(self.db, sources=[source])}
        self.assertEqual(items["Parsons"].cited, {"citing": ["Parsons-1"]})
        self.assertEqual(items["Abbot"].cited, {})
        # By default the person is still searched ...
        self.assertEqual(scan_item(source, items["Parsons"]).status, STATUS_OK)
        # ... and with skip_cited no request is made.
        source.skip_cited = True
        source.searches.clear()
        scan = scan_item(source, items["Parsons"])
        self.assertEqual(scan.status, STATUS_CITED)
        self.assertEqual(source.searches, [])
        self.assertEqual(scan_item(source, items["Abbot"]).status, STATUS_OK)

    def test_failing_cited_keys_is_ignored(self) -> None:
        """A source that cannot read citations does not stop the scan."""

        # ------------------------------------------------------------
        #
        # BrokenSource
        #
        # ------------------------------------------------------------
        class BrokenSource(FakeSource):
            """A source that fails to read citations."""

            def cited_keys(self, db: Any, person: Person) -> list[str]:
                """Fail as a broken source would."""
                raise RuntimeError("broken")

        items = build_scan_items(self.db, sources=[BrokenSource()])
        self.assertEqual(len(items), 3)
        self.assertTrue(all(item.cited == {} for item in items))

    def test_missing_references(self) -> None:
        """Dangling citation, event and family handles are reported once."""
        with DbTxn("dangle", self.db) as trans:
            person = self.db.get_person_from_handle(self.parsons.get_handle())
            person.add_citation("missing-citation")
            person.add_citation("missing-citation")
            ref = EventRef()
            ref.set_reference_handle("missing-event")
            person.add_event_ref(ref)
            person.add_family_handle("missing-family")
            self.db.commit_person(person, trans)
        person = self.db.get_person_from_handle(self.parsons.get_handle())
        self.assertEqual(
            sorted(missing_references(self.db, person)),
            ["missing-citation", "missing-event", "missing-family"],
        )
        items = {i.surname: i for i in build_scan_items(self.db, sources=[self.source])}
        self.assertEqual(len(items["Parsons"].missing), 3)
        self.assertEqual(items["Walker"].missing, [])
        self.assertEqual(missing_summary(items.values()), (1, 3))

    def test_no_missing_references(self) -> None:
        """A clean tree reports nothing."""
        items = build_scan_items(self.db, sources=[self.source])
        self.assertEqual(missing_summary(items), (0, 0))

    def test_split_cited(self) -> None:
        """Matches split into new and already cited, order kept."""
        matches = [
            SourceMatch(key, key, _candidate(given="A", surname="B"))
            for key in ("1", "2", "3")
        ]
        new, old = split_cited(matches, ["2"])
        self.assertEqual([m.key for m in new], ["1", "3"])
        self.assertEqual([m.key for m in old], ["2"])
        self.assertEqual(split_cited(matches, [])[1], [])

    def test_items_sorted_by_surname(self) -> None:
        """People come out by surname, with links read from the person."""
        items = build_scan_items(self.db, sources=[self.source])
        self.assertEqual([i.surname for i in items], ["Abbot", "Parsons", "Walker"])
        self.assertEqual(items[2].links, {"fake": "Walker-7"})
        self.assertEqual(items[0].display_name(), "Abbot, Ann")

    def test_no_surname_is_skipped(self) -> None:
        """A person without a surname is skipped on every source, at no cost."""
        source = FakeSource()
        query = RecordQuery(given="Oswin", birth_year=1880)
        item = ScanItem(
            PersonHandle("h9"),
            PersonGrampsID("I9"),
            "",
            "Oswin",
            1880,
            None,
            5,
            query,
            links={"fake": "X-1"},
        )
        self.assertFalse(has_surname(query))
        self.assertFalse(has_surname(RecordQuery(given="Oswin", surnames=[" "])))
        self.assertTrue(has_surname(RecordQuery(surnames=["Thackeray"])))
        self.assertFalse(needs_request(source, item))
        self.assertEqual(scan_item(source, item).status, STATUS_SKIPPED)
        self.assertEqual(source.searches, [])
        self.assertEqual(source.lookups, [])

        # A result saved before the rule is not used.
        cache = ScanCache(None)
        cache.put(PersonScan("fake", PersonHandle("h9"), STATUS_OK, 5, []))
        scanner = RecordScanner(cache)
        cached = scanner.cached(source, item)
        assert cached is not None
        self.assertEqual(cached.status, STATUS_SKIPPED)
        statuses: list[str] = []
        scanner.run([source], [item], lambda _i, scan, _c: statuses.append(scan.status))
        self.assertEqual(statuses, [STATUS_SKIPPED])
        self.assertEqual(scanner.searched, {"fake": 0})

    def test_linked_no_access_is_cached(self) -> None:
        """
        A linked record the site will not show is a linked outcome with the
        reason, not an error: it is cached, so it is not asked for again.
        """

        # ------------------------------------------------------------
        #
        # PrivateSource
        #
        # ------------------------------------------------------------
        class PrivateSource(FakeSource):
            """A source that will not show any linked record."""

            def lookup(self, key: str) -> SourceMatch | None:
                """Refuse to show the record."""
                self.lookups.append(key)
                raise RecordSourceNoAccess("private profile")

        source = PrivateSource()
        item = ScanItem(
            PersonHandle("h8"),
            PersonGrampsID("I8"),
            "Thackeray",
            "Oswin",
            1880,
            None,
            5,
            RecordQuery(given="Oswin", surnames=["Thackeray"], birth_year=1880),
            links={"fake": "X-1"},
        )
        scan = scan_item(source, item)
        self.assertEqual(scan.status, STATUS_LINKED)
        self.assertEqual(scan.linked_key, "X-1")
        self.assertEqual(scan.error, "private profile")
        self.assertEqual(scan.matches, [])
        self.assertFalse(scan.signed_out)

        source.lookups.clear()
        scanner = RecordScanner(ScanCache(None))
        scanner.run([source], [item], lambda _i, _s, _c: None)
        scanner.run([source], [item], lambda _i, _s, _c: None)
        self.assertEqual(source.lookups, ["X-1"])
        self.assertEqual(source.searches, [])

    def test_scan_item_outcomes(self) -> None:
        """Search, linked lookup, skipped and error outcomes."""
        items = {i.surname: i for i in build_scan_items(self.db, sources=[self.source])}
        found = scan_item(self.source, items["Parsons"])
        self.assertEqual(found.status, STATUS_OK)
        self.assertEqual(found.matches[0].key, "Parsons-1")
        linked = scan_item(self.source, items["Walker"])
        self.assertEqual(linked.status, STATUS_LINKED)
        self.assertEqual(self.source.lookups, ["Walker-7"])
        empty = ScanItem(
            PersonHandle("h"),
            PersonGrampsID("I1"),
            "",
            "",
            None,
            None,
            0,
            RecordQuery(),
        )
        self.assertEqual(scan_item(self.source, empty).status, STATUS_SKIPPED)
        self.source.fail_for.add("Abbot")
        failed = scan_item(self.source, items["Abbot"])
        self.assertEqual(failed.status, STATUS_ERROR)
        self.assertIn("site down", failed.error)

    def test_scanner_uses_cache_until_person_changes(self) -> None:
        """A second run is served from the cache; an edit rescans."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scan.json")
            items = build_scan_items(self.db, sources=[self.source])
            scanner = RecordScanner(ScanCache(path))
            seen: list[tuple[str, bool]] = []

            def cb_result(item: ScanItem, scan: PersonScan, cached: bool) -> None:
                """Record who was scanned and whether the cache answered."""
                seen.append((item.surname, cached))

            self.assertEqual(scanner.run([self.source], items, cb_result), 3)
            scanner.cache.save()
            self.assertEqual(len(self.source.searches), 2)  # Walker is linked

            again = RecordScanner(ScanCache(path))
            seen.clear()
            again.run([self.source], items, cb_result)
            self.assertTrue(all(cached for _name, cached in seen))
            self.assertEqual(len(self.source.searches), 2)

            items[1].change += 1  # Parsons edited
            seen.clear()
            again.run([self.source], items, cb_result)
            self.assertEqual(dict(seen)["Parsons"], False)
            self.assertEqual(len(self.source.searches), 3)

            seen.clear()
            again.run([self.source], items, cb_result, use_cache=False)
            self.assertFalse(any(cached for _name, cached in seen))

    def test_errors_are_not_cached(self) -> None:
        """A failed search is tried again next time."""
        self.source.fail_for.add("Parsons")
        items = build_scan_items(self.db, sources=[self.source])
        scanner = RecordScanner()
        scanner.run([self.source], items, lambda *args: None)
        self.assertIsNone(scanner.cached(self.source, items[1]))
        self.assertIsNotNone(scanner.cached(self.source, items[0]))

    def test_cancel_stops_between_people(self) -> None:
        """Setting cancel stops the run."""
        cancel = threading.Event()
        items = build_scan_items(self.db, sources=[self.source])

        def cb_result(_item: ScanItem, _scan: PersonScan, _cached: bool) -> None:
            """Cancel the scan after the first person."""
            cancel.set()

        done = RecordScanner().run([self.source], items, cb_result, cancel=cancel)
        self.assertEqual(done, 1)

    def test_unreadable_cache_is_ignored(self) -> None:
        """A corrupt cache file starts empty."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scan.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            cache = ScanCache(path)
            item = build_scan_items(self.db, sources=[self.source])[0]
            self.assertIsNone(cache.get("fake", item))

    def test_saved_version_follows_other_names(self) -> None:
        """
        Saved results are dropped when a person's other names change, only on
        sources that search them.
        """
        source = FakeSource()
        plain = RecordQuery(given="Margaret", surnames=["Parsons"])
        named = RecordQuery(
            given="Margaret", surnames=["Parsons"], other_givens=["Peggy"]
        )
        self.assertEqual(saved_results_version(source, named), 0)
        source.searches_other_names = True
        self.assertEqual(saved_results_version(source, plain), 0)
        self.assertNotEqual(saved_results_version(source, named), 0)


# ------------------------------------------------------------
#
# AllowanceTest
#
# ------------------------------------------------------------
class AllowanceTest(DatabaseTestBase):
    """Per-scan search caps, request allowances and wants_search."""

    def setUp(self) -> None:
        """Four people, one with no birth year, and a source knowing none."""
        super().setUp()
        for given, surname, birth in (
            ("John", "Adams", 1850),
            ("Mary", "Brown", 1860),
            ("Robert", "Clark", None),
            ("Ann", "Davis", 1870),
        ):
            self.add_person(given, surname, birth=birth)
        self.items = build_scan_items(self.db, sources=[FakeSource()])

    @staticmethod
    def _run(scanner: RecordScanner, source: RecordSource, items: Any) -> list[str]:
        """Run a scan and return the surnames reported, in order."""
        seen: list[str] = []
        scanner.run(
            [source], items, lambda item, _scan, _cached: seen.append(item.surname)
        )
        return seen

    def test_scan_limit_defers_the_rest(self) -> None:
        """At most max_searches_per_scan searches; the next run goes on."""
        source = FakeSource()
        source.max_searches_per_scan = 2
        scanner = RecordScanner()
        self.assertEqual(self._run(scanner, source, self.items), ["Adams", "Brown"])
        self.assertEqual(len(source.searches), 2)
        self.assertEqual(scanner.deferred, {"fake": 2})
        self.assertEqual(scanner.stopped, {"fake": STOP_SCAN_LIMIT})
        self.assertEqual(scanner.searched, {"fake": 2})
        # Deferred people are not cached, so the next run searches them and
        # serves the first two from the cache.
        seen = self._run(scanner, source, self.items)
        self.assertEqual(seen, ["Adams", "Brown", "Clark", "Davis"])
        self.assertEqual(len(source.searches), 4)
        self.assertEqual(scanner.deferred, {})

    def test_allowance_runs_out(self) -> None:
        """requests_left() at 0 stops the source, as checked each time."""

        # ------------------------------------------------------------
        #
        # MeteredSource
        #
        # ------------------------------------------------------------
        class MeteredSource(FakeSource):
            """A source with one search left."""

            left = 1

            def requests_left(self) -> int | None:
                """Return the searches left."""
                return self.left

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Use up one search."""
                self.left -= 1
                return super().search(query)

        source = MeteredSource()
        scanner = RecordScanner()
        self.assertEqual(self._run(scanner, source, self.items), ["Adams"])
        self.assertEqual(scanner.deferred, {"fake": 3})
        self.assertEqual(scanner.stopped, {"fake": STOP_ALLOWANCE})

    def test_unlimited_by_default(self) -> None:
        """A source with no cap and no allowance searches everyone."""
        source = FakeSource()
        scanner = RecordScanner()
        self.assertEqual(len(self._run(scanner, source, self.items)), 4)
        self.assertEqual(scanner.deferred, {})
        self.assertEqual(scanner.stopped, {})

    def test_wants_search_skips_without_a_request(self) -> None:
        """A person the source turns down is skipped and costs nothing."""

        # ------------------------------------------------------------
        #
        # DatedSource
        #
        # ------------------------------------------------------------
        class DatedSource(FakeSource):
            """A source that only searches for people with a birth year."""

            max_searches_per_scan = 3

            def wants_search(self, query: RecordQuery) -> bool:
                """Return True when the query has a birth year."""
                return query.birth_year is not None

        source = DatedSource()
        items = {item.surname: item for item in self.items}
        self.assertFalse(needs_request(source, items["Clark"]))
        self.assertTrue(needs_request(source, items["Adams"]))
        self.assertEqual(scan_item(source, items["Clark"]).status, STATUS_SKIPPED)
        source.searches.clear()
        scanner = RecordScanner()
        # Clark is skipped without using one of the 3 searches.
        self.assertEqual(len(self._run(scanner, source, self.items)), 4)
        self.assertEqual(len(source.searches), 3)
        self.assertEqual(scanner.deferred, {})

    def test_throttled_source_stops(self) -> None:
        """
        Without waiting, a source refusing requests (HTTP 429) is not asked
        again in that scan: the person it refused and everyone after are
        deferred, not reported or cached, so the next scan searches them.
        """

        # ------------------------------------------------------------
        #
        # BusySource
        #
        # ------------------------------------------------------------
        class BusySource(FakeSource):
            """A source that refuses once ``allowed`` searches are used."""

            allowed = 1

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Answer while allowed, then refuse."""
                if self.allowed <= 0:
                    self.searches.append(query)
                    raise RecordSourceThrottled("too many requests", 120.0)
                self.allowed -= 1
                return super().search(query)

        source = BusySource()
        scanner = RecordScanner(wait_when_throttled=False)
        self.assertEqual(self._run(scanner, source, self.items), ["Adams"])
        # One refused request, then no more.
        self.assertEqual(len(source.searches), 2)
        self.assertEqual(scanner.stopped, {"fake": STOP_THROTTLED})
        self.assertEqual(scanner.deferred, {"fake": 3})
        self.assertEqual(scanner.retry_after, {"fake": 120.0})
        self.assertEqual(scanner.searched, {"fake": 1})
        # Once the site answers again, the next scan picks up the rest.
        source.allowed = 10
        seen = self._run(scanner, source, self.items)
        self.assertEqual(seen, ["Adams", "Brown", "Clark", "Davis"])
        self.assertEqual(scanner.stopped, {})
        self.assertEqual(scanner.retry_after, {})

    def test_unavailable_source_stops(self) -> None:
        """
        A site down for maintenance is not asked again in that scan, nothing
        is cached, and the stop says the site is down (not "sign in").
        """
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
            STOP_UNAVAILABLE,
            RecordSourceUnavailable,
        )

        # ------------------------------------------------------------
        #
        # DownSource
        #
        # ------------------------------------------------------------
        class DownSource(FakeSource):
            """A source whose site is down until ``down`` is cleared."""

            down = True

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Answer with a maintenance page while down."""
                self.searches.append(query)
                if self.down:
                    raise RecordSourceUnavailable("down for maintenance")
                return []

        source = DownSource()
        scanner = RecordScanner()
        self.assertEqual(self._run(scanner, source, self.items), [])
        self.assertEqual(len(source.searches), 1)
        self.assertEqual(scanner.stopped, {"fake": STOP_UNAVAILABLE})
        self.assertEqual(scanner.deferred, {"fake": 4})
        source.down = False
        self.assertEqual(len(self._run(scanner, source, self.items)), 4)
        self.assertEqual(scanner.stopped, {})

    def test_throttled_source_is_waited_out(self) -> None:
        """
        By default a refusing source is waited out as it asks, then asked
        again for the same person, and the scan finishes everyone.
        """
        source = _RefuseFor(refusals=2, retry_after=0.01)
        scanner = RecordScanner()
        waits: list[float] = []
        seen: list[str] = []
        scanner.run(
            [source],
            self.items,
            lambda item, _scan, _cached: seen.append(item.surname),
            on_wait=lambda _source, left: waits.append(left),
        )
        self.assertEqual(seen, ["Adams", "Brown", "Clark", "Davis"])
        self.assertEqual(scanner.waits, {"fake": 2})
        self.assertEqual(scanner.stopped, {})
        self.assertEqual(scanner.deferred, {})
        # Counted down, and told when each wait was over.
        self.assertTrue(any(left > 0 for left in waits))
        self.assertEqual(waits[-1], 0.0)
        # Brown was refused twice, then searched: 4 answered + 2 refused.
        self.assertEqual(len(source.searches), 6)

    def test_throttle_backoff_without_retry_after(self) -> None:
        """With no wait given, the waits start small and double."""
        from gramps.gen.gwizard import gwizard_filemerge_recordscan as recordscan

        source = _RefuseFor(refusals=3, retry_after=None)
        scanner = RecordScanner()
        started: list[float] = []

        def cb_wait(_source: RecordSource, left: float) -> None:
            """Note the first countdown value of each wait."""
            if left > 0 and (not started or started[-1] == 0.0):
                started.append(left)
            elif left == 0.0:
                started.append(0.0)

        saved = recordscan.THROTTLE_FIRST_WAIT
        recordscan.THROTTLE_FIRST_WAIT = 0.02
        try:
            scanner.run([source], self.items, lambda *_args: None, on_wait=cb_wait)
        finally:
            recordscan.THROTTLE_FIRST_WAIT = saved
        firsts = [left for left in started if left > 0]
        self.assertEqual(len(firsts), 3)
        self.assertLess(firsts[0], firsts[1])
        self.assertLess(firsts[1], firsts[2])

    def test_cancel_during_wait_keeps_results(self) -> None:
        """Cancelling while waiting stops the scan; earlier results stay."""
        source = _RefuseFor(refusals=99, retry_after=30.0)
        scanner = RecordScanner()
        cancel = threading.Event()
        seen: list[str] = []
        scanner.run(
            [source],
            self.items,
            lambda item, _scan, _cached: seen.append(item.surname),
            cancel=cancel,
            on_wait=lambda _source, left: cancel.set() if left > 0 else None,
        )
        self.assertEqual(seen, ["Adams"])
        self.assertEqual(scanner.stopped, {"fake": STOP_THROTTLED})
        self.assertEqual(scanner.waits, {"fake": 1})
        # Adams was saved, so the next scan does not search them again.
        self.assertIsNotNone(scanner.cached(source, self.items[0]))

    def test_throttled_scan_item(self) -> None:
        """scan_item returns a refusal as a throttled error, not a raise."""

        # ------------------------------------------------------------
        #
        # RefusingSource
        #
        # ------------------------------------------------------------
        class RefusingSource(FakeSource):
            """A source that always refuses."""

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Refuse without a wait."""
                raise RecordSourceThrottled("too many requests")

        scan = scan_item(RefusingSource(), self.items[0])
        self.assertEqual(scan.status, STATUS_ERROR)
        self.assertTrue(scan.throttled)
        self.assertIsNone(scan.retry_after)
        self.assertNotIn("throttled", scan.to_dict())

    def test_signed_out_source_stops_at_once(self) -> None:
        """
        A site that wants the user to sign in again is stopped after one
        request (not waited out); nobody is cached, so the next scan, once
        signed in, searches everyone.
        """

        # ------------------------------------------------------------
        #
        # SignedOutSource
        #
        # ------------------------------------------------------------
        class SignedOutSource(FakeSource):
            """A source whose sign-in has been refused, until signed in."""

            signed_in = False

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Refuse until signed in."""
                if not self.signed_in:
                    self.searches.append(query)
                    raise RecordSourceSignedOut("sign in again")
                return super().search(query)

        source = SignedOutSource()
        scanner = RecordScanner()
        waits: list[float] = []
        seen: list[str] = []
        scanner.run(
            [source],
            self.items,
            lambda item, _scan, _cached: seen.append(item.surname),
            on_wait=lambda _source, left: waits.append(left),
        )
        self.assertEqual(seen, [])
        self.assertEqual(len(source.searches), 1)
        self.assertEqual(waits, [])
        self.assertEqual(scanner.stopped, {"fake": STOP_SIGNED_OUT})
        self.assertEqual(scanner.deferred, {"fake": 4})
        source.signed_in = True
        seen = self._run(scanner, source, self.items)
        self.assertEqual(seen, ["Adams", "Brown", "Clark", "Davis"])
        self.assertEqual(scanner.stopped, {})

    def test_signed_out_scan_item(self) -> None:
        """scan_item returns a refused sign-in as an error, not a raise."""

        # ------------------------------------------------------------
        #
        # SignedOutSource
        #
        # ------------------------------------------------------------
        class SignedOutSource(FakeSource):
            """A source that always wants a new sign-in."""

            def search(self, query: RecordQuery) -> list[SourceMatch]:
                """Refuse."""
                raise RecordSourceSignedOut("sign in again")

        scan = scan_item(SignedOutSource(), self.items[0])
        self.assertEqual(scan.status, STATUS_ERROR)
        self.assertTrue(scan.signed_out)
        self.assertFalse(scan.throttled)
        self.assertEqual(scan.error, "sign in again")
        self.assertNotIn("signed_out", scan.to_dict())

    def test_results_version_drops_old_results(self) -> None:
        """
        Raising a source's results_version searches its people again; an
        unchanged version keeps using the saved results.
        """
        source = FakeSource()
        scanner = RecordScanner()
        self._run(scanner, source, self.items)
        self.assertEqual(len(source.searches), 4)
        self._run(scanner, source, self.items)
        self.assertEqual(len(source.searches), 4)
        source.results_version = 2
        self._run(scanner, source, self.items)
        self.assertEqual(len(source.searches), 8)
        self._run(scanner, source, self.items)
        self.assertEqual(len(source.searches), 8)

    def test_failing_checks_do_not_stop_the_scan(self) -> None:
        """A broken wants_search or requests_left means "go ahead"."""

        # ------------------------------------------------------------
        #
        # BrokenSource
        #
        # ------------------------------------------------------------
        class BrokenSource(FakeSource):
            """A source whose checks fail."""

            def wants_search(self, query: RecordQuery) -> bool:
                """Fail as a broken source would."""
                raise RuntimeError("broken")

            def requests_left(self) -> int | None:
                """Fail as a broken source would."""
                raise RuntimeError("broken")

        source = BrokenSource()
        scanner = RecordScanner()
        self.assertEqual(len(self._run(scanner, source, self.items)), 4)
        self.assertEqual(scanner.deferred, {})


# ------------------------------------------------------------
#
# RateLimiterTest
#
# ------------------------------------------------------------
class RateLimiterTest(unittest.TestCase):
    """Spacing requests to a site."""

    def test_waits_between_calls(self) -> None:
        """The second call sleeps until the interval has passed."""
        now = [0.0]
        slept: list[float] = []

        def sleep(seconds: float) -> None:
            """Record the wait and move the fake clock on."""
            slept.append(seconds)
            now[0] += seconds

        limiter = RateLimiter(0.5, clock=lambda: now[0], sleep=sleep)
        limiter.wait()
        self.assertEqual(slept, [])
        limiter.wait()
        self.assertAlmostEqual(sum(slept), 0.5)


# ------------------------------------------------------------
#
# DiscoverSourcesTest
#
# ------------------------------------------------------------
class DiscoverSourcesTest(unittest.TestCase):
    """Collecting sources from GENERAL plugins."""

    # ------------------------------------------------------------
    #
    # PluginData
    #
    # ------------------------------------------------------------
    class PluginData:
        """Stand-in for a registered GENERAL plugin."""

        def __init__(self, pid: str, data: Any) -> None:
            """Remember the id and loaded data."""
            self.id = pid
            self.data = data

    # ------------------------------------------------------------
    #
    # Module
    #
    # ------------------------------------------------------------
    class Module:
        """Stand-in for a plugin module with load_on_reg."""

        def __init__(self, sources: list[Any]) -> None:
            """Remember what load_on_reg returns."""
            self.sources = sources

        def load_on_reg(self, _dbstate: Any, _uistate: Any, _plugin: Any) -> list[Any]:
            """Return the sources."""
            return self.sources

    # ------------------------------------------------------------
    #
    # Manager
    #
    # ------------------------------------------------------------
    class Manager:
        """Stand-in for the plugin manager."""

        def __init__(self, plugins: list[Any], modules: dict[str, Any]) -> None:
            """Remember plugins and the modules load_plugin returns."""
            self.plugins = plugins
            self.modules = modules
            self.asked: list[str | None] = []

        def get_reg_general(self, category: str | None = None) -> list[Any]:
            """Return the plugins of a category."""
            self.asked.append(category)
            return self.plugins

        def load_plugin(self, pdata: Any) -> Any:
            """Return the module of a plugin."""
            return self.modules.get(pdata.id)

    def test_loaded_and_unloaded_plugins(self) -> None:
        """Data from load_on_reg is used; unloaded plugins are loaded once."""
        first = FakeSource()
        second = FakeSource()
        second.source_id, second.title = "other", "Another"
        duplicate = FakeSource()
        manager = self.Manager(
            [
                self.PluginData("a", [first]),
                self.PluginData("b", []),
                self.PluginData("c", duplicate),
                self.PluginData("d", ["not a source"]),
            ],
            {"b": self.Module([second])},
        )
        sources = discover_sources(manager)
        self.assertEqual(manager.asked, [RECORD_SOURCE_CATEGORY])
        self.assertEqual([s.source_id for s in sources], ["other", "fake"])
        self.assertIs(sources[1], first)


# ------------------------------------------------------------
#
# MergedLinksTest
#
# ------------------------------------------------------------
class MergedLinksTest(unittest.TestCase):
    """merged_links finds linked records merged into others."""

    def test_merged_links(self) -> None:
        """Only a linked scan whose record says it was merged counts."""
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
            MERGED_FROM,
            STATUS_LINKED,
            STATUS_OK,
            PersonScan,
            SourceMatch,
            merged_links,
        )
        from gramps.gen.gwizard.gwizard_base import RecordCandidate

        survivor = SourceMatch(
            "NEW-1", "John Smith", RecordCandidate(), data={MERGED_FROM: "OLD-1"}
        )
        plain = SourceMatch("OLD-2", "John Smith", RecordCandidate())
        merged = PersonScan(
            "src",
            PersonHandle("p1"),
            STATUS_LINKED,
            matches=[survivor],
            linked_key="OLD-1",
        )
        current = PersonScan(
            "src",
            PersonHandle("p2"),
            STATUS_LINKED,
            matches=[plain],
            linked_key="OLD-2",
        )
        searched = PersonScan("src", PersonHandle("p3"), STATUS_OK, matches=[survivor])
        self.assertEqual(
            merged_links([merged, current, searched]), [(merged, survivor)]
        )


# ------------------------------------------------------------
#
# TestNoAnswer
#
# ------------------------------------------------------------
class TestNoAnswer(unittest.TestCase):
    """A site that gives no answer is asked again, and never saved."""

    def setUp(self) -> None:
        """Six people, and no real waiting."""
        self.items = [
            ScanItem(
                handle=PersonHandle(f"h{number}"),
                gramps_id=PersonGrampsID(f"I{number}"),
                surname="Smith",
                given="John",
                birth_year=1850,
                death_year=None,
                change=1,
                query=RecordQuery(given="John", surnames=["Smith"], birth_year=1850),
            )
            for number in range(6)
        ]
        patcher = patch(
            "gramps.gen.gwizard.gwizard_filemerge_recordscan.NO_ANSWER_PAUSE", 0.0
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, answers: list[bool]) -> tuple[RecordScanner, Any, list[str]]:
        """
        Scan everyone on a source that answers, or not, as listed (then
        always answers); return the scanner, source and statuses reported.
        """
        source = FakeSource()
        source.min_interval = 0.0
        asked: list[bool] = []

        def search(_query: RecordQuery) -> list[SourceMatch]:
            """Answer as listed."""
            asked.append(True)
            if len(asked) <= len(answers) and not answers[len(asked) - 1]:
                raise RecordSourceNoAnswer("too slow")
            return []

        source.search = search  # type: ignore[method-assign, assignment]
        source.asked = asked  # type: ignore[attr-defined]
        scanner = RecordScanner()
        statuses: list[str] = []
        scanner.run([source], self.items, lambda _i, s, _c: statuses.append(s.status))
        return scanner, source, statuses

    def test_asked_once_more(self) -> None:
        """One missing answer is asked for again and nobody notices."""
        scanner, source, statuses = self._run([False])
        self.assertEqual(statuses, [STATUS_OK] * 6)
        self.assertEqual(len(source.asked), 7)
        self.assertEqual(scanner.stopped, {})

    def test_still_no_answer_is_not_saved(self) -> None:
        """The person is an error, is not saved, and the scan goes on."""
        scanner, source, statuses = self._run([False, False])
        self.assertEqual(statuses, [STATUS_ERROR] + [STATUS_OK] * 5)
        self.assertIsNone(scanner.cached(source, self.items[0]))
        self.assertIsNotNone(scanner.cached(source, self.items[1]))

    def test_stopped_after_three_in_a_row(self) -> None:
        """A site that answers nobody is not asked for everybody."""
        scanner, source, statuses = self._run([False] * 99)
        self.assertEqual(statuses, [STATUS_ERROR] * 2)
        self.assertEqual(len(source.asked), 6)
        self.assertEqual(scanner.stopped, {"fake": STOP_UNAVAILABLE})
        self.assertEqual(scanner.deferred, {"fake": 4})

    def test_an_answer_starts_the_count_again(self) -> None:
        """Only people in a row count toward stopping."""
        scanner, _source, statuses = self._run([False] * 4 + [True] + [False] * 4)
        self.assertEqual(
            statuses, [STATUS_ERROR] * 2 + [STATUS_OK] + [STATUS_ERROR] * 2 + ["ok"]
        )
        self.assertEqual(scanner.stopped, {})

    def test_search_failure(self) -> None:
        """Each kind of failure gives the error the scan handles."""
        until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            seconds=90
        )
        paused = search_failure("Site", 429, until=until)
        assert isinstance(paused, RecordSourceThrottled)
        assert paused.retry_after is not None
        self.assertAlmostEqual(paused.retry_after, 90, delta=5)
        self.assertIsInstance(search_failure("Site", 429), RecordSourceThrottled)
        self.assertIsInstance(search_failure("Site", 503), RecordSourceNoAnswer)
        self.assertIsInstance(
            search_failure("Site", err=TimeoutError("slow")), RecordSourceNoAnswer
        )
        self.assertIs(type(search_failure("Site", 400)), RuntimeError)
        self.assertEqual(str(search_failure("Site", 400, message="bad")), "bad")
        self.assertIs(search_failure("Site", err=paused), paused)

    def test_is_no_answer_follows_causes(self) -> None:
        """An error raised from a timeout counts as no answer."""
        try:
            try:
                raise TimeoutError("slow")
            except TimeoutError as err:
                raise RuntimeError("search failed") from err
        except RuntimeError as err:
            self.assertTrue(is_no_answer(err))
        self.assertFalse(is_no_answer(RuntimeError("bad key")))

    def test_client_failure(self) -> None:
        """A client's own failure is used, else the message given."""
        failure = RecordSourceNoAnswer("slow")
        self.assertIs(client_failure(Mock(last_failure=failure), "x"), failure)
        self.assertEqual(str(client_failure(Mock(), "x")), "x")


if __name__ == "__main__":
    unittest.main()
