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
"""Fictional checks for screening semantics, filtering and reversible history."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import replace
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbReadBase
from gramps.gen.utils.hints import (
    HintFact,
    HintHistory,
    HintRecord,
    HintSettings,
    HintSource,
    assess_hint,
    screen_hints,
    vital_dates,
)
from gramps.gen.errors import ValidationError
from gramps.gen.fs.hints import (
    incoming_record,
    local_record,
    require_review_open,
    year_interval,
)
from gramps.gen.fs.policy import require_tree_connection
from gramps.gen.lib import Date, Event, EventRef, EventRoleType, EventType, Person
from gramps.gen.types import CitationHandle, EventHandle


# -------------------------------------------------------------------------
# HintScreeningTest
# -------------------------------------------------------------------------
class HintScreeningTest(unittest.TestCase):
    """Software behaviour is tested here, not real genealogical accuracy."""

    def setUp(self) -> None:
        """Create fictional assertions without opening a family database."""
        self.local = HintRecord(
            "Gramps",
            "LOCAL",
            names=("Mary Brown", "Mary Smith"),
            facts=(
                HintFact("birth:date", "1900", (1900, 1900)),
                HintFact("birth:place", "Test Parish"),
            ),
            relatives=(("father", "John Brown"),),
        )
        self.incoming = replace(
            self.local, provider="Example", identifier="INCOMING", names=("Mary Smith",)
        )
        self.settings = HintSettings(mode="standard")

    def test_supported_alias_does_not_require_overwriting_names(self) -> None:
        """An attested married name can agree while originals remain unchanged."""
        before = self.local
        result = assess_hint(self.local, self.incoming, self.settings)
        self.assertEqual(result["outcome"], "recommended")
        self.assertEqual(self.local, before)
        self.assertNotIn("confidence", result)

    def test_partial_family_names_distinguish_roles_without_rejecting_omissions(
        self,
    ) -> None:
        """A partial file adds at most one domain and only at the requested level."""
        local = replace(
            self.local,
            relatives=(
                ("mother", "Maë Example"),
                ("father", "Sky Example"),
                ("spouse", "River Example"),
            ),
        )
        incoming = replace(
            self.incoming,
            provider="GEDCOM",
            facts=self.incoming.facts[:1],
            relatives=(
                ("parent", "MAE\u0308 Example"),
                ("parent", "Other Example"),
                ("partner", "River Example"),
                ("child", "Sky Example"),
            ),
        )
        result = assess_hint(local, incoming, self.settings)
        self.assertEqual(result["claims"]["relative:parent"], "agrees")
        self.assertEqual(result["claims"]["relative:partner"], "agrees")
        self.assertNotIn("relative:child", result["claims"])
        self.assertFalse(result["conflicts"])
        self.assertEqual(result["outcome"], "recommended")
        self.assertEqual(
            assess_hint(local, replace(incoming, facts=()), self.settings)["outcome"],
            "possible",
        )
        for settings in (replace(self.settings, relatives=False), HintSettings()):
            result = assess_hint(local, incoming, settings)
            self.assertNotIn("relative:parent", result["claims"])
            self.assertEqual(result["outcome"], "possible")

    def test_single_date_conflict_never_rejects_identity(self) -> None:
        """A disputed birth can belong to the right person."""
        incoming = replace(
            self.incoming,
            facts=(
                HintFact("birth:date", "1940", (1940, 1940)),
                HintFact("birth:place", "Test Parish"),
            ),
        )
        result = assess_hint(self.local, incoming, self.settings)
        self.assertEqual(result["outcome"], "possible")
        self.assertEqual(result["claims"]["birth:date"], "conflicts")

    def test_namesake_requires_discriminating_conflicts(self) -> None:
        """A name alone cannot outweigh conflicting dates, places and relatives."""
        incoming = replace(
            self.incoming,
            facts=(
                HintFact("birth:date", "1840", (1840, 1840)),
                HintFact("birth:place", "Another parish"),
            ),
            relatives=(("father", "James Brown"),),
        )
        result = assess_hint(self.local, incoming, self.settings)
        self.assertEqual(result["outcome"], "unrelated")
        self.assertGreaterEqual(len(result["conflicts"]), 3)
        self.assertEqual(
            assess_hint(self.local, incoming, replace(self.settings, relatives=False))[
                "outcome"
            ],
            "possible",
        )

    def test_missing_facts_remain_unknown(self) -> None:
        """A missing comparison person or date is never a negative identity finding."""
        result = assess_hint(None, self.incoming, self.settings)
        self.assertEqual(result["outcome"], "unknown")
        self.assertFalse(result["conflicts"])
        uncertain = replace(
            self.incoming, facts=(HintFact("birth:date", "about 1900"),), relatives=()
        )
        self.assertEqual(
            assess_hint(self.local, uncertain, self.settings)["claims"]["birth:date"],
            "unknown",
        )

    def test_repeated_source_lineage_does_not_inflate_support(self) -> None:
        """Copied sources retain separate provenance without gaining extra weight."""
        sources = (
            HintSource("A", "collection:entry:1", "original-1"),
            HintSource("B", "index:entry:4", "original-1"),
        )
        incoming = replace(self.incoming, facts=(), relatives=(), sources=sources)
        result = assess_hint(self.local, incoming, self.settings)
        self.assertEqual(result["outcome"], "possible")
        self.assertEqual(len(result["sources"]), 2)
        self.assertTrue(
            any("information stream" in message for message in result["limitations"])
        )

    def test_display_controls_do_not_change_assessment_version(self) -> None:
        """Visibility and strong-first ordering are independent of evidence assessment."""
        result = assess_hint(self.local, self.incoming, self.settings)
        display = replace(
            self.settings,
            show_uncertain=False,
            hide_unrelated=True,
            mode="strong_first",
        )
        self.assertEqual(
            result["version"],
            assess_hint(self.local, self.incoming, display)["version"],
        )

    def test_hidden_hints_can_be_recovered_without_changing_evidence(self) -> None:
        """All-provider ingress retains uncertain hints when requested explicitly."""
        settings = replace(self.settings, show_uncertain=False)
        self.assertFalse(screen_hints(None, [self.incoming], settings))
        hidden = screen_hints(None, [self.incoming], settings, include_hidden=True)
        self.assertEqual(hidden[0]["outcome"], "unknown")
        self.assertTrue(hidden[0]["hidden"])
        unscreened = screen_hints(None, [self.incoming], replace(settings, mode="off"))
        self.assertEqual(unscreened[0]["outcome"], "unscreened")

    def test_history_preserves_earlier_basis_and_reversible_feedback(self) -> None:
        """Restart, changed dependencies and dismissal do not erase prior outcomes."""
        with TemporaryDirectory() as directory:
            history = HintHistory("fictional-tree/account", Path(directory))
            first = screen_hints(self.local, [self.incoming], self.settings, history)[0]
            history.dismiss(first["history_key"], True)
            restarted = HintHistory("fictional-tree/account", Path(directory))
            self.assertFalse(
                screen_hints(self.local, [self.incoming], self.settings, restarted)
            )
            changed = replace(self.incoming, version="changed transcription")
            result = screen_hints(
                self.local, [changed], self.settings, restarted, include_hidden=True
            )[0]
            self.assertTrue(result["reassessed"])
            self.assertEqual(len(restarted.get(first["history_key"])["versions"]), 2)
            restarted.dismiss(first["history_key"], False)
            self.assertEqual(
                len(screen_hints(self.local, [changed], self.settings, restarted)), 1
            )
            other = HintHistory("other-tree/account", Path(directory))
            self.assertFalse(other.get(first["history_key"])["versions"])

    def test_history_failure_never_overwrites_previous_result(self) -> None:
        """An atomic-write failure is reported and the old basis survives."""
        with TemporaryDirectory() as directory:
            history = HintHistory("test", Path(directory))
            result = screen_hints(self.local, [self.incoming], self.settings, history)[
                0
            ]
            key = result["history_key"]
            before = history.get(key)
            with patch(
                "gramps.gen.utils.hints.os.replace", side_effect=OSError("fixture")
            ):
                with self.assertRaises(OSError):
                    history.dismiss(key, True)
            self.assertEqual(history.get(key), before)

    def test_qualified_dates_do_not_become_exact_years(self) -> None:
        """Before, after, text and calendar qualifiers remain explicit."""
        date = Date()
        date.set_yr_mon_day(1900, 0, 0)
        self.assertEqual(year_interval(date), (1900, 1900))
        date.set_modifier(Date.MOD_BEFORE)
        self.assertEqual(year_interval(date), (-9999, 1899))
        date.set_modifier(Date.MOD_ABOUT)
        self.assertIsNone(year_interval(date))

    def test_competing_identity_prevents_unqualified_recommendation(self) -> None:
        """Unresolved alternatives stay attached to the proposed match."""
        incoming = replace(self.incoming, alternatives=("OTHER-PERSON",))
        result = assess_hint(self.local, incoming, self.settings)
        self.assertEqual(result["outcome"], "possible")
        self.assertEqual(result["alternatives"], ["OTHER-PERSON"])

    def test_repeated_claims_keep_each_assertion_and_evidence(self) -> None:
        """Contradictory provider births retain provenance in either order."""
        facts = (
            HintFact("birth:date", "1900", (1900, 1900), ("SOURCE-A",), "FACT-A"),
            HintFact("birth:date", "1940", (1940, 1940), ("SOURCE-B",), "FACT-B"),
        )
        for ordered in (facts, tuple(reversed(facts))):
            with self.subTest(order=ordered):
                result = assess_hint(
                    self.local, replace(self.incoming, facts=ordered), self.settings
                )
                self.assertEqual(result["outcome"], "possible")
                self.assertEqual(result["claims"]["birth:date"], "mixed")
                self.assertEqual(
                    set(result["claim_evidence"]["birth:date"]),
                    {"SOURCE-A", "SOURCE-B"},
                )
                self.assertEqual(
                    {
                        item["identifier"]: item["state"]
                        for item in result["claim_assessments"]
                    },
                    {"FACT-A": "agrees", "FACT-B": "conflicts"},
                )
                self.assertEqual(
                    result["basis"]["incoming"]["facts"][0]["identifier"],
                    ordered[0].identifier,
                )

    def test_competing_local_assertions_prevent_recommendation(self) -> None:
        """An incoming date matching one disputed tree value is still unresolved."""
        local = replace(
            self.local,
            facts=self.local.facts + (HintFact("birth:date", "1940", (1940, 1940)),),
        )
        result = assess_hint(local, self.incoming, self.settings)
        self.assertEqual(result["outcome"], "possible")
        self.assertTrue(
            any("Multiple local assertions" in value for value in result["conflicts"])
        )

    def test_nonprimary_events_are_not_identity_facts(self) -> None:
        """Witnessing another birth cannot supply the witness's own birth date."""
        person = Person()
        person.set_handle("PERSON")
        own, witnessed = Event(), Event()
        for event, handle, year in ((own, "OWN", 1900), (witnessed, "WITNESS", 1940)):
            event.set_handle(handle)
            event.set_type(EventType.BIRTH)
            event.get_date_object().set_yr_mon_day(year, 1, 1)
            reference = EventRef()
            reference.ref = EventHandle(handle)
            reference.set_role(
                EventRoleType.PRIMARY if event is own else EventRoleType.WITNESS
            )
            reference.add_citation(CitationHandle("PARTICIPATION-SOURCE"))
            person.add_event_ref(reference)
        own.add_citation(CitationHandle("EVENT-SOURCE"))
        database = Mock(spec=DbReadBase)
        database.get_event_from_handle.side_effect = {
            "OWN": own,
            "WITNESS": witnessed,
        }.get
        self.assertEqual(
            vital_dates(database, person), (HintFact("birth:date", "", (1900, 1900)),)
        )
        record = local_record(database, person)
        self.assertEqual({fact.identifier for fact in record.facts}, {"OWN"})
        self.assertEqual(
            record.facts[0].evidence_ids, ("EVENT-SOURCE", "PARTICIPATION-SOURCE")
        )
        self.assertFalse(any("1940" in fact.value for fact in record.facts))

    def test_qualified_date_intervals_preserve_uncertainty(self) -> None:
        """Estimated/calculated dates and partial-year boundaries stay conservative."""
        date = Date()
        date.set_yr_mon_day(1900, 6, 1)
        date.set_modifier(Date.MOD_BEFORE)
        self.assertEqual(year_interval(date), (-9999, 1900))
        date.set_modifier(Date.MOD_AFTER)
        self.assertEqual(year_interval(date), (1900, 9999))
        date.set_yr_mon_day(1900, 1, 1)
        date.set_modifier(Date.MOD_BEFORE)
        self.assertEqual(year_interval(date), (-9999, 1899))
        date.set_yr_mon_day(1900, 12, 31)
        date.set_modifier(Date.MOD_AFTER)
        self.assertEqual(year_interval(date), (1901, 9999))
        date.set_modifier(Date.MOD_NONE)
        for quality in (Date.QUAL_ESTIMATED, Date.QUAL_CALCULATED):
            date.set_quality(quality)
            self.assertIsNone(year_interval(date))

    def test_open_date_interval_does_not_create_strong_support(self) -> None:
        """A compatible open boundary and one place do not establish two domains."""
        incoming = replace(
            self.incoming,
            relatives=(),
            facts=(
                HintFact("birth:date", "before 1950", (-9999, 1949)),
                self.incoming.facts[1],
            ),
        )
        result = assess_hint(self.local, incoming, self.settings)
        self.assertEqual(result["outcome"], "possible")

    def test_fact_only_source_is_present_in_source_explanation(self) -> None:
        """Source references are retained even without a profile-level attachment."""
        person = SimpleNamespace(
            id="INCOMING",
            names=[],
            facts=[
                SimpleNamespace(
                    id="FACT",
                    type="http://gedcomx.org/Birth",
                    sources=[SimpleNamespace(descriptionId="SOURCE")],
                    date=None,
                    place=None,
                )
            ],
            sources=[],
            _parentsCP=set(),
            _childrenCP=set(),
            _spouses=set(),
            _etag="",
            _last_modified="",
        )
        record = incoming_record(person)
        self.assertEqual(record.facts[0].identifier, "FACT")
        self.assertEqual(record.sources[0].identifier, "SOURCE")
        self.assertEqual(record.sources[0].inspection, "PROFILE_REFERENCE_ONLY")

    def test_failed_assessment_does_not_hide_or_abort_other_candidates(self) -> None:
        """One malformed date remains visibly unresolved alongside later hints."""
        broken = replace(
            self.incoming,
            identifier="BROKEN",
            facts=(HintFact("birth:date", "1900", (1940, 1900)),),
        )
        results = screen_hints(
            self.local,
            [broken, self.incoming],
            replace(self.settings, show_uncertain=False),
        )
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["outcome"], "unknown")
        self.assertTrue(results[0]["screening_error"])
        self.assertFalse(results[0]["hidden"])
        self.assertEqual(results[1]["outcome"], "recommended")

    def test_corrupt_or_unwritable_history_keeps_hints_available(self) -> None:
        """Broken saved metadata cannot remove the lead or abort a batch."""
        with TemporaryDirectory() as directory:
            history = HintHistory("fictional-tree/account", Path(directory))
            first = replace(self.incoming, identifier="FIRST")
            first_result = screen_hints(self.local, [first], self.settings, history)[0]
            history.dismiss(first_result["history_key"], True)
            feedback = next(history.directory.glob("*/feedback.json"))
            feedback.write_text("[]", encoding="utf-8")
            results = screen_hints(
                self.local, [first, self.incoming], self.settings, history
            )
            self.assertEqual(len(results), 2)
            self.assertTrue(results[0]["history_error"])
            self.assertFalse(results[0]["hidden"])
            self.assertEqual(feedback.read_text(encoding="utf-8"), "[]")
            self.assertNotIn("history_error", results[1])
            with patch.object(history, "remember", side_effect=OSError("fixture")):
                results = screen_hints(
                    None,
                    [first, self.incoming],
                    replace(self.settings, show_uncertain=False),
                    history,
                )
            self.assertEqual(len(results), 2)
            self.assertTrue(all(item["history_error"] for item in results))

    def test_unreadable_policy_is_not_a_new_connection(self) -> None:
        """Missing settings retain legacy defaults; unreadable settings block access."""
        with TemporaryDirectory() as directory:
            history = HintHistory("fictional-scope", Path(directory))
            self.assertTrue(history.connected())
            self.assertFalse(history.enabled())
            history.set_connected(False)
            history.set_enabled(True)
            with (
                patch("gramps.gen.fs.hints.review_history", return_value=history),
                patch.object(Path, "stat", side_effect=PermissionError("unavailable")),
                self.assertRaises(ValidationError),
            ):
                require_tree_connection(None, None)
            self.assertTrue(history.enabled())
            self.assertFalse(history.connected())
            for path in history.directory.glob("*/settings.json"):
                if "connected" in path.read_text(encoding="utf-8"):
                    path.write_text(
                        '{"connected":false,"connected":true}', encoding="utf-8"
                    )
                    break
            with self.assertRaises(ValueError):
                history.connected()

    def test_failed_receipt_enumeration_cannot_reopen_rejection(self) -> None:
        """An unreadable identity decision is not permission to apply a match."""
        with TemporaryDirectory() as directory:
            history = HintHistory("fictional-scope", Path(directory))
            history.record_action("FamilySearch", "lead", "person", "rejected")
            with patch("gramps.gen.fs.hints.review_history", return_value=history):
                with self.assertRaises(ValidationError):
                    require_review_open(None, None, "lead", "person")
                with patch("os.scandir", side_effect=PermissionError("unavailable")):
                    with self.assertRaises(ValidationError):
                        require_review_open(None, None, "lead", "person")
                    with self.assertRaises(OSError):
                        history.entries()
                history.record_action("FamilySearch", "lead", "person", "reopened")
                require_review_open(None, None, "lead", "person")

    def test_queue_limit_is_applied_after_person_scope(self) -> None:
        """Return only the newest matching entries, with an accurate overflow flag."""
        with TemporaryDirectory() as directory:
            history = HintHistory("fictional-scope", Path(directory))
            for index in range(16):
                history.offer("Fictional", str(index), str(index % 2))
            result, more = history.entries(3, people={"0"})
            self.assertTrue(more)
            self.assertEqual(
                [item["identifier"] for item in result], ["14", "12", "10"]
            )
            self.assertEqual(history.entries(0, people={"1"}), ([], True))
            self.assertEqual(history.entries(3, people={"missing"}), ([], False))
            self.assertFalse(history.entries(8, people={"1"})[1])

    def test_history_supports_long_profile_paths(self) -> None:
        """Native Windows hosts can persist journals beyond the Win32 path limit."""
        with TemporaryDirectory() as directory:
            history = HintHistory("long-profile", Path(directory) / ("profile-" * 15))
            try:
                result = screen_hints(
                    self.local, [self.incoming], self.settings, history
                )[0]
                self.assertNotIn("history_error", result)
                key = result["history_key"]
                history.dismiss(key, True)
                self.assertTrue(history.get(key)["dismissed"])
                self.assertEqual(len(history.get(key)["versions"]), 1)
            finally:
                if history.directory.exists():
                    shutil.rmtree(history.directory)
