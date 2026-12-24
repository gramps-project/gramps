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
Unit tests for the Multi-Archive Citation Scan's citation searches, record
fetches, image columns and cache (gwizard_filemerge_citesearch).
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import tempfile
import threading
import time
import unittest
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.gwizard.gwizard_base import RecordCandidate, RecordQuery
from gramps.gen.gwizard.gwizard_filemerge_citationscan import (
    CitationItem,
    CitationMatch,
    CitationSource,
    GenericCitationSource,
    read_citation,
)
from gramps.gen.gwizard.gwizard_filemerge_citeids import (
    ROUTE_NO,
    TYPE_CENSUS,
    TYPE_NEWSPAPER,
)
from gramps.gen.gwizard.gwizard_filemerge_citeids import TYPE_TREE
from gramps.gen.gwizard.gwizard_filemerge_citesearch import (
    DOWNLOAD_FILE,
    DOWNLOAD_LINK,
    IMAGE_NO,
    IMAGE_UNKNOWN,
    IMAGE_YES,
    KIND_FETCH,
    KIND_SEARCH,
    STATUS_OK,
    CitationCache,
    CitationQuery,
    CitationScanner,
    CitationSearch,
    ImagePolicy,
    build_citation_query,
    citation_fit,
    citation_route,
    clue_bonus,
    image_cell,
    image_state,
    is_stale,
    judge_citation,
    plan_citation_jobs,
    routed_people,
    NO_DATES_FACTOR,
    OTHER_SURNAME_FACTOR,
    TYPE_FACTOR,
)
from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
    STATUS_OK as PERSON_OK,
    STOP_SIGNED_OUT,
    PersonScan,
    RecordSource,
    RecordSourceSignedOut,
    RecordSourceThrottled,
    SourceMatch,
)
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
    Source,
    Surname,
)
from gramps.gen.types import CitationGrampsID, CitationHandle, PersonHandle


def _match(key: str, label: str, given: str = "John", data: Any = None) -> SourceMatch:
    """Return a record of a John Smith born 1850."""
    return SourceMatch(
        key=key,
        label=label,
        candidate=RecordCandidate(
            given=given, surnames=["Smith"], birth_years=(1850, 1850)
        ),
        data=dict(data or {}),
    )


def _item(citation: str = "c1", work: int = 50, **kwargs: Any) -> CitationItem:
    """Return an item about John Smith for the citation with this handle."""
    item = CitationItem(
        CitationHandle(citation), CitationGrampsID(citation.upper()), **kwargs
    )
    item.people = [(PersonHandle("p1"), "Smith, John")]
    from gramps.gen.gwizard.gwizard_filemerge_citationscan import Issue

    item.issues = [Issue("x", "x", "citation", work)]
    return item


# ------------------------------------------------------------
#
# _Source
#
# ------------------------------------------------------------
class _Source(RecordSource):
    """A record source stand-in."""

    source_id = "test"
    title = "Test"
    min_interval = 0.0

    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """Nothing (person searches are not tested here)."""
        return []


# ------------------------------------------------------------
#
# _Adapter
#
# ------------------------------------------------------------
class _Adapter(CitationSource):
    """An adapter with a citation search and record fetch."""

    source_id = "test"

    def __init__(self) -> None:
        """Count the calls."""
        self.searches = 0
        self.fetches = 0
        self.throttle_once = False
        self.signed_out = False

    def search_citation(
        self, source: RecordSource, query: Any
    ) -> list[SourceMatch] | None:
        """One record for any query; refuse once when asked to."""
        self.searches += 1
        if self.signed_out:
            raise RecordSourceSignedOut("sign in again")
        if self.throttle_once:
            self.throttle_once = False
            raise RecordSourceThrottled("slow down", retry_after=0.01)
        return [_match("R1", "1880 census, Springfield", data={"image": True})]

    def fetch_record(self, source: RecordSource, key: str) -> SourceMatch | None:
        """The record by its key."""
        self.fetches += 1
        return _match(key, f"Record {key}", data={"image_url": "http://x/1.jpg"})


# ------------------------------------------------------------
#
# QueryTest
#
# ------------------------------------------------------------
class QueryTest(unittest.TestCase):
    """build_citation_query and CitationQuery."""

    def test_query_from_tree(self) -> None:
        """Event places, types, date and all people on the citation."""
        db = make_database("sqlite")
        db.load(":memory:")
        try:
            with DbTxn("test", db) as trans:
                source = Source()
                source.set_title("1880 Census")
                db.add_source(source, trans)
                citation = Citation()
                citation.set_reference_handle(source.get_handle())
                db.add_citation(citation, trans)
                place = Place()
                name = PlaceName()
                name.set_value("Springfield")
                place.set_name(name)
                db.add_place(place, trans)
                event = Event()
                event.set_type(EventType.CENSUS)
                event.set_place_handle(place.get_handle())
                date = Date()
                date.set_yr_mon_day(1880, 6, 2)
                event.set_date_object(date)
                event.add_citation(citation.get_handle())
                db.add_event(event, trans)
                people = []
                for given in ("John", "Mary"):
                    person = Person()
                    pname = Name()
                    pname.set_first_name(given)
                    surname = Surname()
                    surname.set_surname("Smith")
                    pname.add_surname(surname)
                    person.set_primary_name(pname)
                    ref = EventRef()
                    ref.set_reference_handle(event.get_handle())
                    person.add_event_ref(ref)
                    db.add_person(person, trans)
                    people.append(person)
            item = read_citation(db, CitationHandle(citation.get_handle()))
            assert item is not None
            query = build_citation_query(db, item)
            self.assertEqual(query.date, "1880-06-02")
            self.assertEqual(query.places, ["Springfield"])
            self.assertEqual(query.event_types, ["Census"])
            self.assertEqual(sorted(p.given for p in query.people), ["John", "Mary"])
            self.assertEqual(query.record_type, TYPE_CENSUS)
            first = query.fingerprint()
            query.page = "Sheet 5"
            self.assertNotEqual(first, query.fingerprint())
        finally:
            db.close()


# ------------------------------------------------------------
#
# JudgeTest
#
# ------------------------------------------------------------
class JudgeTest(unittest.TestCase):
    """judge_citation and clue_bonus."""

    def test_clues(self) -> None:
        """Place, household member and exact date each add to the fit."""
        query = CitationQuery(
            CitationHandle("c1"),
            date="1880-06-02",
            places=["Springfield, Ohio"],
            people=[RecordQuery(given="John"), RecordQuery(given="Mary")],
        )
        plain = _match("A", "John Smith")
        rich = _match(
            "B", "John Smith, Springfield", data={"text": "wife Mary 1880-06-02"}
        )
        self.assertEqual(clue_bonus(query, plain), 0.0)
        self.assertAlmostEqual(clue_bonus(query, rich), 0.75)

    def test_fetched_and_searched(self) -> None:
        """Fetched records are cited; the better judgement of a record wins."""
        item = _item()
        adapter = GenericCitationSource("test")
        person = RecordQuery(given="John", surnames=["Smith"], birth_year=1850)
        scan = PersonScan(
            "test", PersonHandle("p1"), PERSON_OK, matches=[_match("R1", "x")]
        )
        found = [
            CitationSearch(
                "test", item.handle, KIND_SEARCH, STATUS_OK, matches=[_match("R1", "x")]
            ),
            CitationSearch(
                "test",
                item.handle,
                KIND_FETCH,
                STATUS_OK,
                key="R9",
                matches=[_match("R9", "y")],
            ),
        ]
        judged = judge_citation(item, adapter, scan, person, found=found)
        self.assertEqual([m.match.key for m in judged], ["R9", "R1"])
        self.assertTrue(judged[0].cited)
        self.assertFalse(judged[1].cited)

    def test_elsewhere_dropped(self) -> None:
        """A record the person cites elsewhere is not offered."""
        item = _item()
        scan = PersonScan(
            "test", PersonHandle("p1"), PERSON_OK, matches=[_match("R1", "x")]
        )
        person = RecordQuery(given="John", surnames=["Smith"], birth_year=1850)
        judged = judge_citation(
            item, GenericCitationSource("test"), scan, person, person_cited=["R1"]
        )
        self.assertEqual(judged, [])


# ------------------------------------------------------------
#
# CitationFitTest
#
# ------------------------------------------------------------
class CitationFitTest(unittest.TestCase):
    """citation_fit and its effect on judging."""

    def _census(self) -> CitationItem:
        """A Pennsylvania 1860 census citation of John Smith."""
        item = _item(
            record_type=TYPE_CENSUS,
            year=1860,
            source_title="1860 United States Federal Census",
            page="Year: 1860; Census Place: Ward 20, Philadelphia, Pennsylvania",
        )
        return item

    def test_other_kind_place_and_year(self) -> None:
        """A New York soldier's file is marked down for a Pennsylvania census."""
        item = self._census()
        factor, notes = citation_fit(
            item, None, _match("R", "New York - Smith, John - 108th Infantry")
        )
        self.assertAlmostEqual(factor, 0.5 * 0.6)
        self.assertEqual(len(notes), 2)
        factor, notes = citation_fit(
            item, None, _match("R", "Smith, John, Naturalized: 1943")
        )
        self.assertLess(factor, 0.5)
        self.assertTrue(any("1943" in note for note in notes))
        factor, notes = citation_fit(
            item, None, _match("R", "1860 census, Philadelphia")
        )
        self.assertEqual((factor, notes), (1.0, []))

    def test_names_are_not_states(self) -> None:
        """A given name such as Virginia is not taken for a state."""
        item = self._census()
        self.assertEqual(
            citation_fit(item, None, _match("R", "Census entry, Smith, Virginia Ann"))[
                0
            ],
            1.0,
        )

    def test_tree_citation_date_not_held_against(self) -> None:
        """A tree citation's date is when the tree was looked at."""
        item = _item(record_type=TYPE_TREE, year=2026)
        factor, notes = citation_fit(
            item, None, _match("P", "John Smith (1850-1910) [ABCD-123]"), "familysearch"
        )
        self.assertEqual((factor, notes), (1.0, []))

    def test_profile_for_a_record_citation(self) -> None:
        """A tree profile is not the census record a citation names."""
        item = self._census()
        profile = _match("P", "John Smith (1850-1910) [ABCD-123]")
        factor, notes = citation_fit(item, None, profile, "familysearch")
        self.assertAlmostEqual(factor, TYPE_FACTOR)
        self.assertIn("census", notes[0])
        self.assertEqual(citation_fit(item, None, profile, "nara")[0], 1.0)

    def test_dateless_profile(self) -> None:
        """A tree profile with no dates is marked down, more so under another name."""
        item = _item(record_type=TYPE_TREE)
        person = RecordQuery(given="John", surnames=["Smith"], birth_year=1850)
        query = CitationQuery(CitationHandle("c1"), people=[person])
        same = _match("Smith-1875", "John Smith (unknown–unknown) [Smith-1875]")
        factor, notes = citation_fit(item, query, same, "wikitree")
        self.assertAlmostEqual(factor, NO_DATES_FACTOR)
        self.assertEqual(len(notes), 1)
        other = _match("Smyth-12", "John Smyth (unknown–unknown) [Smyth-12]")
        other.candidate.surnames = ["Smyth"]
        factor, notes = citation_fit(item, query, other, "wikitree")
        self.assertAlmostEqual(factor, NO_DATES_FACTOR * OTHER_SURNAME_FACTOR)
        self.assertIn("Smith", notes[0])
        # Dated, but only sounding like Smith.
        dated = _match("Smyth-13", "John Smyth (1850–1910) [Smyth-13]")
        dated.candidate.surnames = ["Smyth"]
        factor, notes = citation_fit(item, query, dated, "wikitree")
        self.assertAlmostEqual(factor, OTHER_SURNAME_FACTOR)
        self.assertEqual(notes, ["not named Smith"])
        # A married woman's profile shows her married name; her birth
        # surname is among the profile's surnames.
        wife = _match("Jones-4", "Mary Jones (1850–1910) [Jones-4]")
        wife.candidate.surnames = ["Smith", "Jones"]
        self.assertEqual(citation_fit(item, query, wife, "wikitree"), (1.0, []))
        # Records of an archive (not tree profiles) often carry no dates.
        self.assertEqual(citation_fit(item, query, other, "nara")[0], 1.0)
        # Particles: Di Lauro is Dilauro.
        person.surnames = ["Di Lauro"]
        joined = _match("Dilauro-3", "John Dilauro [Dilauro-3]")
        joined.candidate.surnames = ["Dilauro"]
        self.assertAlmostEqual(
            citation_fit(item, query, joined, "wikitree")[0], NO_DATES_FACTOR
        )

    def test_judged_below_threshold(self) -> None:
        """The person matches perfectly, the record does not fit the citation."""
        item = self._census()
        person = RecordQuery(given="John", surnames=["Smith"], birth_year=1850)
        scan = PersonScan(
            "test",
            PersonHandle("p1"),
            PERSON_OK,
            matches=[_match("R1", "New York - Smith, John - 108th Infantry")],
        )
        adapter = GenericCitationSource("test")
        # Below the minimum it is not offered at all...
        self.assertEqual(judge_citation(item, adapter, scan, person), [])
        # ...and with no minimum it shows why.
        judged = judge_citation(item, adapter, scan, person, min_confidence=0)
        self.assertEqual(len(judged), 1)
        self.assertGreater(judged[0].person_score, 90)
        self.assertLess(judged[0].confidence, 50)
        self.assertTrue(judged[0].notes)
        self.assertIn("person", judged[0].label())


# ------------------------------------------------------------
#
# ImageTest
#
# ------------------------------------------------------------
class ImageTest(unittest.TestCase):
    """image_state, ImagePolicy and image_cell."""

    def test_state(self) -> None:
        """Flags and URLs."""
        self.assertEqual(image_state(_match("a", "")), IMAGE_UNKNOWN)
        self.assertEqual(image_state(_match("a", "", data={"image": False})), IMAGE_NO)
        self.assertEqual(image_state(_match("a", "", data={"image": "yes"})), IMAGE_YES)
        self.assertEqual(
            image_state(_match("a", "", data={"image_urls": ["http://x"]})), IMAGE_YES
        )

    def test_policy(self) -> None:
        """Defaults, saved settings and a record's own say."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.json")
            policy = ImagePolicy(path)
            self.assertEqual(policy.mode("familysearch"), DOWNLOAD_LINK)
            self.assertEqual(policy.mode("nara"), DOWNLOAD_FILE)
            policy.set_mode("nara", DOWNLOAD_LINK)
            self.assertEqual(ImagePolicy(path).mode("nara"), DOWNLOAD_LINK)
            own = _match("a", "", data={"download": "file"})
            # A link-only site stays link-only whatever the record says.
            self.assertEqual(ImagePolicy(path).for_match("nara", own), DOWNLOAD_LINK)
            self.assertEqual(ImagePolicy(path).for_match("loc", own), DOWNLOAD_FILE)

    def test_cell(self) -> None:
        """The best record with an image at or above the threshold."""
        weak = CitationMatch(_match("a", "", data={"image": True}), 50, 0, 50)
        strong = CitationMatch(_match("b", "", data={"image": False}), 90, 0, 90)
        self.assertEqual(image_cell([strong, weak], DOWNLOAD_FILE, 70), "–")
        self.assertEqual(image_cell([strong, weak], DOWNLOAD_FILE, 40), "file")
        self.assertEqual(image_cell([weak], DOWNLOAD_LINK, 40), "link")
        self.assertEqual(image_cell([weak], DOWNLOAD_FILE, 70), "")


# ------------------------------------------------------------
#
# RoutingTest
#
# ------------------------------------------------------------
class RoutingTest(unittest.TestCase):
    """citation_route and routed_people."""

    def test_routed_people(self) -> None:
        """A newspaper citation is not searched on WikiTree."""

        # ------------------------------------------------------------
        #
        # _Wiki
        #
        # ------------------------------------------------------------
        class _Wiki(GenericCitationSource):
            """A generic WikiTree adapter."""

        news = _item("c1", record_type=TYPE_NEWSPAPER)
        news.people = [(PersonHandle("p1"), "A")]
        other = _item("c2")
        other.people = [(PersonHandle("p2"), "B")]
        adapter = _Wiki("wikitree")
        self.assertEqual(citation_route(news, "wikitree", adapter), ROUTE_NO)
        people, _skipped = routed_people(
            [news, other], "wikitree", adapter, 0, 0, lambda h: False
        )
        self.assertEqual(people, ["p2"])
        people, _skipped = routed_people(
            [news, other], "wikitree", adapter, 0, 0, lambda h: False, routed_only=False
        )
        self.assertEqual(people, ["p1", "p2"])


# ------------------------------------------------------------
#
# CacheAndScannerTest
#
# ------------------------------------------------------------
class CacheAndScannerTest(unittest.TestCase):
    """CitationCache, plan_citation_jobs and CitationScanner."""

    def test_cache_round_trip(self) -> None:
        """Saved, reloaded, matched on fingerprint and age."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.json")
            cache = CitationCache(path)
            result = CitationSearch(
                "test",
                CitationHandle("c1"),
                KIND_SEARCH,
                STATUS_OK,
                fingerprint="f1",
                matches=[],
                searched_at=time.time() - 10 * 86400,
            )
            cache.put(result)
            cache.save()
            again = CitationCache(path)
            self.assertIsNotNone(
                again.get("test", CitationHandle("c1"), KIND_SEARCH, "", "f1", 90)
            )
            self.assertIsNone(
                again.get("test", CitationHandle("c1"), KIND_SEARCH, "", "f2", 90)
            )
            self.assertIsNone(
                again.get("test", CitationHandle("c1"), KIND_SEARCH, "", "f1", 5)
            )
            self.assertEqual(len(again.results_for("test", CitationHandle("c1"))), 1)
        self.assertFalse(is_stale(0, 30))
        self.assertTrue(is_stale(1.0, 30, now=31 * 86400.0))

    def test_plan_and_run(self) -> None:
        """Fetches first, limits, cached jobs are free, throttling is waited out."""
        source = _Source()
        adapter = _Adapter()
        cache = CitationCache(None)
        items = [_item("c1", 80), _item("c2", 60), _item("c3", 10)]
        items[0].record_keys = {"test": ["K1"]}

        def queries(item: CitationItem) -> CitationQuery:
            """A query per citation."""
            return CitationQuery(item.handle, page=item.handle)

        jobs, skipped = plan_citation_jobs(
            items, [source], {"test": adapter}, queries, cache, min_work=20, max_new=2
        )
        self.assertEqual(
            [(j.kind, j.handle) for j in jobs],
            [(KIND_FETCH, "c1"), (KIND_SEARCH, "c1")],
        )
        self.assertEqual(skipped, 1)
        adapter.throttle_once = True
        scanner = CitationScanner(cache)
        results: list[tuple[str, bool]] = []
        waits: list[float] = []
        done = scanner.run(
            jobs,
            lambda job, result, cached: results.append((job.kind, cached)),
            on_wait=lambda _s, left: waits.append(left),
        )
        self.assertEqual(done, 2)
        self.assertEqual(adapter.searches, 2)
        self.assertTrue(waits)
        # Planned again: both are saved, so they no longer count.
        jobs, skipped = plan_citation_jobs(
            items, [source], {"test": adapter}, queries, cache, min_work=20, max_new=1
        )
        self.assertEqual(len(jobs), 3)
        self.assertEqual(skipped, 0)
        scanner.run(jobs, lambda *a: None)
        self.assertEqual(adapter.fetches, 1)
        self.assertEqual(adapter.searches, 3)

    def test_no_surname_is_not_searched(self) -> None:
        """
        A citation whose person has no surname is not searched for, others
        without one are left out of the search, and a record the citation
        names is still fetched.
        """
        smith = RecordQuery(given="John", surnames=["Smith"])
        bare = RecordQuery(given="Mary")
        wife = RecordQuery(given="Mary", surnames=["Smith"], surname_missing=True)
        people = {
            "c1": [bare, smith],
            "c2": [wife],
            "c3": [smith, wife, bare],
            "c4": [],
        }
        items = [_item(handle) for handle in people]
        items[0].record_keys = {"test": ["K1"]}

        def queries(item: CitationItem) -> CitationQuery:
            """The query with each citation's people."""
            return CitationQuery(item.handle, people=people[item.handle])

        jobs, skipped = plan_citation_jobs(
            items,
            [_Source()],
            {"test": _Adapter()},
            queries,
            CitationCache(None),
            min_work=0,
            max_new=0,
        )
        self.assertEqual(skipped, 0)
        self.assertEqual(
            [(j.kind, j.handle) for j in jobs],
            [(KIND_FETCH, "c1"), (KIND_SEARCH, "c3"), (KIND_SEARCH, "c4")],
        )
        assert jobs[1].query is not None
        self.assertEqual(jobs[1].query.people, [smith])
        self.assertEqual(len(people["c3"]), 3)

    def test_signed_out_stops_source(self) -> None:
        """A refused sign-in stops the source after one request; nothing cached."""
        source = _Source()
        adapter = _Adapter()
        adapter.signed_out = True
        cache = CitationCache(None)
        items = [_item("c1", 80), _item("c2", 60)]

        def queries(item: CitationItem) -> CitationQuery:
            """A query per citation."""
            return CitationQuery(item.handle, page=item.handle)

        jobs, _ = plan_citation_jobs(
            items, [source], {"test": adapter}, queries, cache, min_work=0, max_new=0
        )
        self.assertEqual(len(jobs), 2)
        scanner = CitationScanner(cache)
        waits: list[float] = []
        done = scanner.run(
            jobs, lambda *a: None, on_wait=lambda _s, left: waits.append(left)
        )
        self.assertEqual(done, 0)
        self.assertEqual(adapter.searches, 1)
        self.assertEqual(waits, [])
        self.assertEqual(scanner.stopped, {"test": STOP_SIGNED_OUT})
        self.assertEqual(scanner.deferred, {"test": 2})
        # Signed in again, both are searched: nothing was cached.
        adapter.signed_out = False
        self.assertEqual(scanner.run(jobs, lambda *a: None), 2)
        self.assertEqual(adapter.searches, 3)

    def test_unavailable_stops_source(self) -> None:
        """A site down for maintenance stops the source; reported as down."""
        from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
            STOP_UNAVAILABLE,
            RecordSourceUnavailable,
        )

        # ------------------------------------------------------------
        #
        # _Down
        #
        # ------------------------------------------------------------
        class _Down(_Adapter):
            """An adapter whose site is down."""

            def search_citation(self, source: RecordSource, query: Any) -> Any:
                """A maintenance page."""
                self.searches += 1
                raise RecordSourceUnavailable("down for maintenance")

        source = _Source()
        adapter = _Down()
        jobs, _ = plan_citation_jobs(
            [_item("c1", 80), _item("c2", 60)],
            [source],
            {"test": adapter},
            lambda i: CitationQuery(i.handle, page=i.handle),
            CitationCache(None),
            min_work=0,
            max_new=0,
        )
        scanner = CitationScanner(CitationCache(None))
        self.assertEqual(scanner.run(jobs, lambda *a: None), 0)
        self.assertEqual(adapter.searches, 1)
        self.assertEqual(scanner.stopped, {"test": STOP_UNAVAILABLE})
        self.assertEqual(scanner.deferred, {"test": 2})

    def test_no_answer_stops_source(self) -> None:
        """No answer is asked for again; three in a row stop the source."""
        from gramps.gen.gwizard import gwizard_filemerge_recordscan as recordscan

        # ------------------------------------------------------------
        #
        # _Silent
        #
        # ------------------------------------------------------------
        class _Silent(_Adapter):
            """An adapter whose site never answers."""

            def search_citation(self, source: RecordSource, query: Any) -> Any:
                """Time out."""
                self.searches += 1
                raise recordscan.RecordSourceNoAnswer("too slow")

        source = _Source()
        source.min_interval = 0.0
        adapter = _Silent()
        jobs, _ = plan_citation_jobs(
            [_item(f"c{number}", 80 - number) for number in range(5)],
            [source],
            {"test": adapter},
            lambda i: CitationQuery(i.handle, page=i.handle),
            CitationCache(None),
            min_work=0,
            max_new=0,
        )
        scanner = CitationScanner(CitationCache(None))
        saved = recordscan.NO_ANSWER_PAUSE
        recordscan.NO_ANSWER_PAUSE = 0.0
        try:
            self.assertEqual(scanner.run(jobs, lambda *a: None), 2)
        finally:
            recordscan.NO_ANSWER_PAUSE = saved
        self.assertEqual(adapter.searches, 6)
        self.assertEqual(scanner.stopped, {"test": recordscan.STOP_UNAVAILABLE})
        self.assertEqual(scanner.deferred, {"test": 3})

    def test_cancel(self) -> None:
        """A cancelled run stops before the next job."""
        cancel = threading.Event()
        cancel.set()
        source = _Source()
        adapter = _Adapter()
        jobs, _ = plan_citation_jobs(
            [_item()],
            [source],
            {"test": adapter},
            lambda i: CitationQuery(i.handle),
            CitationCache(None),
            0,
            0,
        )
        self.assertEqual(CitationScanner().run(jobs, lambda *a: None, cancel=cancel), 0)


if __name__ == "__main__":
    unittest.main()
