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

"""Unit tests for GWizardCitationReport (gwizardcitationreport.py)."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import unittest

# -------------------------------------------------------------------------
#
# Gramps test modules: GTK test doubles (shared with the Media Fix tests)
#
# -------------------------------------------------------------------------
from gramps.plugins.tool.test import gwizard_gtk_fakes

# Install before importing a GWizard module, so its dialogs subclass the fakes.
Gtk = gwizard_gtk_fakes.install()


def setUpModule() -> None:
    """Put the fake widgets back on Gtk for this module's tests."""
    gwizard_gtk_fakes.install()


def tearDownModule() -> None:
    """Restore Gtk so other Gramps tests see the real widgets."""
    gwizard_gtk_fakes.uninstall()


# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.base import DbWriteBase
from gramps.gen.db.utils import make_database
from gramps.gen.datehandler import parser
from gramps.gen.lib import (
    Citation,
    Date,
    Family,
    Media,
    MediaRef,
    Name,
    Person,
    Place,
    Repository,
    RepoRef,
    Source,
    Surname,
    Event,
    EventRef,
    EventType,
    SrcAttribute,
)
from gramps.plugins.tool.gwizardcitationmediaengine import (
    apply_link_media_to_citation,
)
from gramps.plugins.tool.gwizardcitationreport import (
    _citation_has_expected_detail,
    _page_is_fragment,
    _page_looks_like_source_text,
    GWizardCitationReport,
)


# ------------------------------------------------------------
#
# GWizardCitationReportTest
#
# ------------------------------------------------------------
class GWizardCitationReportTest(unittest.TestCase):
    """Test suite for citation and media reporting."""

    def setUp(self) -> None:
        """Open in-memory databases for each test."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")

    def tearDown(self) -> None:
        """Close the databases."""
        self.db.close()

    def test_collect_stats_empty_db(self) -> None:
        """collect_db_stats returns zero counts and clean health on empty database."""
        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)

        self.assertEqual(stats["people"], 0)
        self.assertEqual(stats["sources"], 0)
        self.assertEqual(stats["citations"], 0)
        self.assertEqual(stats["media"], 0)
        self.assertEqual(stats["media_in_galleries_promotable"], 0)
        self.assertEqual(stats["media_on_sources_unpackable"], 0)
        self.assertEqual(len(stats["suspect_citation_media"]), 0)

        text = report.format_analysis(stats)
        self.assertIn("Database totals: 0 people", text)
        self.assertIn("Suggested order of fixes:", text)
        self.assertIn("Link Citation Media", text)

    def test_collect_and_format_media_hygiene_stats(self) -> None:
        """collect_db_stats and format_analysis report promotable gallery media and suspect attachments."""
        with DbTxn("Setup test data", self.db) as trans:
            src = Source()
            src.set_title("1940 Federal Population Schedule")
            s_h = self.db.add_source(src, trans)

            cit1 = Citation()
            cit1.set_reference_handle(s_h)
            cit1.set_page("Sheet 04A")
            c1_h = self.db.add_citation(cit1, trans)

            # Promotable document in Person gallery
            person = Person()
            name = Name()
            sname = Surname()
            sname.set_surname("Franklin")
            name.add_surname(sname)
            name.set_first_name("Benjamin")
            person.set_primary_name(name)
            person.add_citation(c1_h)

            m_doc = Media()
            m_doc.set_path("Franklin_1940_Census_Sheet_04A.jpg")
            m_doc_h = self.db.add_media(m_doc, trans)

            ref = MediaRef()
            ref.set_reference_handle(m_doc_h)
            person.add_media_reference(ref)
            self.db.add_person(person, trans)

            # Suspect attachment: Citation 2 with conflicting Death Certificate
            cit2 = Citation()
            cit2.set_reference_handle(s_h)
            cit2.set_page("Sheet 10B")
            c2_h = self.db.add_citation(cit2, trans)

            m_bad = Media()
            m_bad.set_path("Death_Certificate_1860.jpg")
            m_bad_h = self.db.add_media(m_bad, trans)
            apply_link_media_to_citation(self.db, trans, c2_h, m_bad_h)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)

        self.assertEqual(stats["media_in_galleries_promotable"], 1)
        self.assertEqual(len(stats["suspect_citation_media"]), 1)
        suspect_item = stats["suspect_citation_media"][0]
        self.assertEqual(suspect_item["citation_handle"], c2_h)
        self.assertEqual(suspect_item["media_handle"], m_bad_h)

        text = report.format_analysis(stats)
        self.assertIn(
            "Document scans in Person/Event galleries matching citations: 1 item.", text
        )
        self.assertIn("Suspect media attachments on citations: 1 conflict.", text)
        self.assertIn("Death_Certificate_1860", text)
        self.assertIn("Link Citation Media", text)

        # Overall health summary checks
        self.assertIn("OVERALL CITATION & MEDIA HEALTH SUMMARY", text)
        self.assertIn("Citation Health Highlights", text)
        self.assertIn("Media Health Highlights (from Media Fix)", text)
        self.assertIn("Overall Health Score", text)
        self.assertIn("Citation Image Coverage: 1 of 2 citations (50.0%)", text)
        self.assertIn("Citations without images: 1 of 2 (50.0%)", text)

    def test_overall_health_summary_empty_db(self) -> None:
        """Overall health summary handles empty database gracefully."""
        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertIn("OVERALL CITATION & MEDIA HEALTH SUMMARY", text)
        self.assertIn("No citations in database", text)
        self.assertIn("No individuals in database", text)
        self.assertIn("No media objects in database", text)
        self.assertIn("Overall Health Score: 100/100 (Excellent)", text)

    def test_citation_evidence_audit(self) -> None:
        """Report missing details, tree sources, note URLs and multiple repos."""
        with DbTxn("Setup citation evidence audit", self.db) as trans:
            ancestry = Repository()
            ancestry.set_name("Ancestry.com")
            ancestry_h = self.db.add_repository(ancestry, trans)
            familysearch = Repository()
            familysearch.set_name("FamilySearch")
            familysearch_h = self.db.add_repository(familysearch, trans)

            shared = Source()
            shared.set_title("Pennsylvania Death Certificates, 1906-1967")
            ancestry_ref = RepoRef()
            ancestry_ref.set_reference_handle(ancestry_h)
            shared.add_repo_reference(ancestry_ref)
            familysearch_ref = RepoRef()
            familysearch_ref.set_reference_handle(familysearch_h)
            shared.add_repo_reference(familysearch_ref)
            shared_h = self.db.add_source(shared, trans)

            tree = Source()
            tree.set_title("FamilySearch Family Tree")
            tree_h = self.db.add_source(tree, trans)

            missing_detail = Citation()
            missing_detail.set_reference_handle(shared_h)
            self.db.add_citation(missing_detail, trans)

            tree_citation = Citation()
            tree_citation.set_reference_handle(tree_h)
            self.db.add_citation(tree_citation, trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(stats["citations_no_page_by_source"][shared_h], 1)
        self.assertEqual(stats["tree_source_rows"][0]["handle"], tree_h)
        self.assertEqual(len(stats["sources_multiple_repositories"]), 1)
        self.assertEqual(
            stats["sources_multiple_repositories"][0]["repositories"],
            ["Ancestry.com", "FamilySearch"],
        )
        self.assertIn("CITATION EVIDENCE AUDIT", text)
        self.assertIn("ranked by source", text)
        self.assertIn("FamilySearch Family Tree", text)
        self.assertIn("Sources linked to multiple repositories", text)
        self.assertIn("Ancestry.com; FamilySearch", text)

    def test_event_citation_coverage(self) -> None:
        """Report unsourced event types separately from person-level coverage."""
        with DbTxn("Setup event coverage", self.db) as trans:
            source = Source()
            source.set_title("Birth Certificate")
            source_handle = self.db.add_source(source, trans)
            citation = Citation()
            citation.set_reference_handle(source_handle)
            citation_handle = self.db.add_citation(citation, trans)

            cited_birth = Event()
            cited_birth.set_type(EventType.BIRTH)
            cited_birth.add_citation(citation_handle)
            self.db.add_event(cited_birth, trans)

            uncited_birth = Event()
            uncited_birth.set_type(EventType.BIRTH)
            uncited_birth.set_description("Needs a certificate citation")
            birth_date = Date()
            birth_date.set_yr_mon_day(1881, 3, 12)
            uncited_birth.set_date_object(birth_date)
            place = Place()
            place.set_title("Philadelphia, Pennsylvania")
            place_handle = self.db.add_place(place, trans)
            uncited_birth.set_place_handle(place_handle)
            uncited_handle = self.db.add_event(uncited_birth, trans)

            person = Person()
            name = Name()
            surname = Surname()
            surname.set_surname("Example")
            name.add_surname(surname)
            name.set_first_name("Jane")
            person.set_primary_name(name)
            event_ref = EventRef()
            event_ref.set_reference_handle(uncited_handle)
            person.add_event_ref(event_ref)
            self.db.add_person(person, trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(stats["event_citation_coverage"]["Birth"]["total"], 2)
        self.assertEqual(stats["event_citation_coverage"]["Birth"]["cited"], 1)
        self.assertEqual(stats["event_citation_coverage"]["Birth"]["uncited"], 1)
        self.assertIn("EVENT CITATION COVERAGE", text)
        self.assertIn("Birth: 1 of 2 events have citations; 1 need evidence.", text)
        self.assertIn("Needs a certificate citation", text)
        self.assertIn("VITAL-EVENT SOURCING REVIEW QUEUE", text)
        self.assertIn("Birth: 1 uncited person-linked events.", text)
        self.assertIn("Example, Jane", text)
        birth_example = stats["person_events_uncited_examples"]["Birth"][0]
        self.assertEqual(birth_example["priority_score"], 445)
        self.assertIn("1881-03-12", text)
        self.assertIn("Philadelphia, Pennsylvania", text)
        self.assertIn("no citations elsewhere in their records", text)

    def test_priority_queue_uses_person_sources_and_family_marriages(self) -> None:
        """Census clues and family-linked marriage events appear in the queue."""
        with DbTxn("Setup priority queue clues", self.db) as trans:
            source = Source()
            source.set_title("1910 United States Federal Census")
            source_handle = self.db.add_source(source, trans)
            citation = Citation()
            citation.set_reference_handle(source_handle)
            citation_handle = self.db.add_citation(citation, trans)
            supporting_citation = Citation()
            supporting_citation.set_reference_handle(source_handle)
            supporting_citation_handle = self.db.add_citation(
                supporting_citation, trans
            )

            person = Person()
            person.add_citation(citation_handle)
            supported_census = Event()
            supported_census.set_type(EventType.CENSUS)
            supported_census.add_citation(supporting_citation_handle)
            supported_census_handle = self.db.add_event(supported_census, trans)
            supported_census_ref = EventRef()
            supported_census_ref.set_reference_handle(supported_census_handle)
            person.add_event_ref(supported_census_ref)
            census = Event()
            census.set_type(EventType.CENSUS)
            census_date = Date()
            census_date.set_year(1910)
            census.set_date_object(census_date)
            chicago = Place()
            chicago.set_title("Chicago, Illinois")
            census.set_place_handle(self.db.add_place(chicago, trans))
            census_handle = self.db.add_event(census, trans)
            census_ref = EventRef()
            census_ref.set_reference_handle(census_handle)
            person.add_event_ref(census_ref)
            incomplete_census = Event()
            incomplete_census.set_type(EventType.CENSUS)
            incomplete_census_handle = self.db.add_event(incomplete_census, trans)
            incomplete_census_ref = EventRef()
            incomplete_census_ref.set_reference_handle(incomplete_census_handle)
            person.add_event_ref(incomplete_census_ref)
            person_handle = self.db.add_person(person, trans)

            spouse = Person()
            spouse_handle = self.db.add_person(spouse, trans)
            marriage = Event()
            marriage.set_type(EventType.MARRIAGE)
            marriage_handle = self.db.add_event(marriage, trans)
            marriage_ref = EventRef()
            marriage_ref.set_reference_handle(marriage_handle)
            family = Family()
            family.set_father_handle(person_handle)
            family.set_mother_handle(spouse_handle)
            family.add_event_ref(marriage_ref)
            self.db.add_family(family, trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)
        queue = text[text.index("VITAL-EVENT SOURCING REVIEW QUEUE") :]
        census_examples = stats["person_events_uncited_examples"]["Census"]
        census_example = census_examples[0]

        self.assertEqual(census_example["priority_score"], 260)
        self.assertEqual([row["priority_score"] for row in census_examples], [260, 240])
        self.assertEqual(
            census_example["matching_person_source"],
            "1910 United States Federal Census",
        )
        self.assertEqual(
            census_example["matching_record_source"],
            "1910 United States Federal Census",
        )
        self.assertIn("MEDIUM PRIORITY — Census (score 260)", queue)
        self.assertIn(
            "Potentially supporting citation already attached to person",
            queue,
        )
        self.assertIn(
            "Matching source pattern on another personal or family event", queue
        )
        self.assertIn("HIGH PRIORITY — Marriage", queue)
        self.assertLess(queue.index("Marriage:"), queue.index("Census:"))
        self.assertLess(queue.index("(score 260)"), queue.index("(score 240)"))

    def test_reports_citations_with_missing_sources(self) -> None:
        """Report citations that point to a missing source record."""
        with DbTxn("Setup missing citation source", self.db) as trans:
            citation = Citation()
            citation.set_reference_handle("missing-source-handle")
            citation.set_page("Certificate 42")
            self.db.add_citation(citation, trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(len(stats["citations_missing_source"]), 1)
        self.assertIn("Citations with a missing or blank source reference: 1.", text)
        self.assertIn("missing-source-handle", text)
        self.assertIn("Certificate 42", text)

    def test_citation_evidence_profile(self) -> None:
        """Report stored GPS classifications and citations needing attributes."""
        with DbTxn("Setup citation evidence profile", self.db) as trans:
            source = Source()
            source.set_title("Test source")
            source_handle = self.db.add_source(source, trans)

            classified = Citation()
            classified.set_reference_handle(source_handle)
            for attr_type, value in (
                ("Source Type", "Derivative"),
                ("Information Type", "Secondary"),
                ("Evidence Type", "Direct"),
            ):
                attribute = SrcAttribute()
                attribute.set_type(attr_type)
                attribute.set_value(value)
                classified.add_attribute(attribute)
            self.db.add_citation(classified, trans)

            self.db.add_citation(Citation(), trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(
            stats["citation_evidence_profile"][("Derivative", "Secondary", "Direct")],
            1,
        )
        self.assertEqual(stats["citations_unclassified"], 1)
        self.assertIn("CITATION EVIDENCE PROFILE", text)
        self.assertIn("1 — Derivative / Secondary / Direct", text)
        self.assertIn("Citations missing one or more GPS attributes: 1 of 2.", text)

    def test_citation_detail_completeness_audit(self) -> None:
        """Report source-specific record-detail gaps with examples."""
        with DbTxn("Setup citation detail audit", self.db) as trans:
            census = Source()
            census.set_title("1910 United States Federal Census")
            census_handle = self.db.add_source(census, trans)

            missing = Citation()
            missing.set_reference_handle(census_handle)
            missing_handle = self.db.add_citation(missing, trans)

            complete = Citation()
            complete.set_reference_handle(census_handle)
            complete.set_page("Roll T624-1234; ED 472; Sheet 4B")
            self.db.add_citation(complete, trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(stats["citation_detail_audit"]["census"]["total"], 2)
        self.assertEqual(stats["citation_detail_audit"]["census"]["missing"], 1)
        self.assertIn("CITATION DETAIL COMPLETENESS", text)
        self.assertIn("1 of 2 citations from census sources lack", text)
        self.assertIn("C00000: (blank Page/detail)", text)

    def test_page_abbreviations_are_record_detail(self) -> None:
        """Pages such as "p. 5", "pp. 5-6" and "no. 12" are complete, not fragments."""
        for page in ("p. 5", "p.5", "pp. 5-6", "no. 12"):
            with self.subTest(page=page):
                self.assertFalse(_page_is_fragment(page))
                self.assertFalse(_page_looks_like_source_text("Index, " + page))
        self.assertTrue(_citation_has_expected_detail("index", "no. 12"))
        self.assertTrue(_page_is_fragment("of the parish, 1850"))

    def test_internal_events_are_excluded_from_evidence_coverage(self) -> None:
        """Do not count FamilySearch and import metadata as uncited events."""
        with DbTxn("Setup internal events", self.db) as trans:
            for event_type in ("_PPEXCLUDE", "_PREF", "_FSLINK", "_STAT"):
                event = Event()
                event.set_type(event_type)
                self.db.add_event(event, trans)
            custom = Event()
            custom.set_type("_FSLINK")
            self.db.add_event(custom, trans)

        stats = GWizardCitationReport().collect_db_stats(self.db)
        text = GWizardCitationReport().format_analysis(stats)

        self.assertEqual(stats["event_citation_coverage"], {})
        self.assertEqual(stats["custom_events_total"], 0)
        self.assertNotIn("_PPEXCLUDE", text)
        self.assertNotIn("_FSLINK", text)

    def test_duplicate_marriage_events_are_reported_not_changed(self) -> None:
        """Flag same-date/place marriages without merging them."""
        with DbTxn("Setup duplicate marriages", self.db) as trans:
            place = Place()
            place.set_title("Venice, Florida")
            place_handle = self.db.add_place(place, trans)
            handles = []
            for _number in range(2):
                event = Event()
                event.set_type(EventType.MARRIAGE)
                event.set_place_handle(place_handle)
                event.set_date_object(parser.parse("8 DEC 2020"))
                handles.append(self.db.add_event(event, trans))

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(len(stats["duplicate_marriage_events"]), 1)
        self.assertEqual(len(stats["duplicate_marriage_events"][0]["event_ids"]), 2)
        self.assertIn("POSSIBLE DUPLICATE MARRIAGE EVENTS", text)
        self.assertTrue(
            all(self.db.get_event_from_handle(handle) for handle in handles)
        )

    def test_citation_linkage_integrity_is_reported(self) -> None:
        """Report citation fan-out and citation records without backlinks."""
        with DbTxn("Setup citation linkage", self.db) as trans:
            source = Source()
            source.set_title("Test source")
            source_handle = self.db.add_source(source, trans)

            linked = Citation()
            linked.set_reference_handle(source_handle)
            linked_handle = self.db.add_citation(linked, trans)

            orphan = Citation()
            orphan.set_reference_handle(source_handle)
            orphan_handle = self.db.add_citation(orphan, trans)

            person = Person()
            person.add_citation(linked_handle)
            self.db.add_person(person, trans)

        report = GWizardCitationReport()
        stats = report.collect_db_stats(self.db)
        text = report.format_analysis(stats)

        self.assertEqual(stats["citation_reference_count"], 1)
        self.assertEqual(stats["citation_referenced_objects"], 1)
        self.assertIn(orphan.get_gramps_id(), stats["citation_orphans"])
        self.assertIn("CITATION LINKAGE INTEGRITY", text)
        self.assertIn("no direct Person, Family, Event, Place", text)


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.
gwizard_gtk_fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
