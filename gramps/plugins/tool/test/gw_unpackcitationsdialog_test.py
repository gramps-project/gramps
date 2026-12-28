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

"""Tests for UnpackCitationsDialog."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import sys
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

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
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.utils import make_database
from gramps.gen.db.generic import DbWriteBase
from gramps.gen.db import DbTxn
from gramps.gen.lib import Citation, Event, EventRef, Family, Note, Person, Source
from gramps.plugins.tool.gw_unpackcitationsdialog import (
    UnpackCitationsDialog,
    _clean_page_field,
    auto_unpack_citations,
    plan_unpack_conflated_citations,
)

_ = glocale.translation.sgettext


# ------------------------------------------------------------
#
# FakeDbState
#
# ------------------------------------------------------------
class FakeDbState:
    """Stand-in for DbState holding only a database."""

    def __init__(self, db: DbWriteBase) -> None:
        """Keep the database."""
        self.db = db


# ------------------------------------------------------------
#
# UnpackCitationsDialogTest
#
# ------------------------------------------------------------
class UnpackCitationsDialogTest(unittest.TestCase):
    """Test UnpackCitationsDialog planner, column layout, accept hints, and apply logic."""

    def setUp(self) -> None:
        """Open in-memory databases for each test."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)

    def tearDown(self) -> None:
        """Close the databases."""
        self.db.close()

    def test_plan_unpack_conflated_citations(self) -> None:
        """Citations with dates or URLs embedded in page/notes should be identified in the plan."""
        with DbTxn("Create conflated citation", self.db) as trans:
            src = Source()
            src.set_title("1900 US Federal Census")
            s_handle = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page(
                "Roll 123; Page 4B; accessed 15 June 1905 at https://example.com/record"
            )
            c_handle = self.db.add_citation(cit, trans)

        plan = plan_unpack_conflated_citations(self.db)
        self.assertEqual(len(plan), 1)
        entry = plan[0]
        self.assertEqual(entry["citation_handle"], c_handle)
        self.assertIn("Roll 123; Page 4B", entry["suggested_page"])
        self.assertEqual(entry["suggested_date"], "15 June 1905")
        self.assertEqual(entry["suggested_notes"], "https://example.com/record")
        self.assertIn("Clean Volume/Page", entry["hint_text"])
        self.assertIn("Extract date", entry["hint_text"])

    def test_plan_bare_url_in_page_moves_to_note(self) -> None:
        """A bare URL in Volume/Page should be moved to Citation Note and cleared from page."""
        with DbTxn("Create citation with bare URL", self.db) as trans:
            src = Source()
            src.set_title("1900 US Federal Census")
            s_handle = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page("https://example.com/record")
            c_handle = self.db.add_citation(cit, trans)

        plan = plan_unpack_conflated_citations(self.db)
        self.assertEqual(len(plan), 1)
        entry = plan[0]
        self.assertEqual(entry["citation_handle"], c_handle)
        self.assertEqual(entry["suggested_page"], "")
        self.assertTrue(entry["clear_page"])
        self.assertEqual(entry["suggested_notes"], "https://example.com/record")

        with DbTxn("Apply unpack bare URL", self.db) as trans:
            from gramps.plugins.tool.gw_unpackcitationsdialog import (
                apply_unpack_citation,
            )

            applied = apply_unpack_citation(
                self.db,
                trans,
                c_handle,
                page=entry["suggested_page"],
                notes=entry["suggested_notes"],
                clear_page=entry["clear_page"],
            )
            self.assertTrue(applied)

        updated_cit = self.db.get_citation_from_handle(c_handle)
        self.assertEqual(updated_cit.get_page(), "")
        self.assertEqual(len(updated_cit.get_note_list()), 1)
        note = self.db.get_note_from_handle(updated_cit.get_note_list()[0])
        self.assertEqual(note.get(), "https://example.com/record")

    def test_url_in_note_not_moved_to_page_and_not_dropped(self) -> None:
        """A URL in Citation Note must stay in the note and not be moved to Volume/Page."""
        with DbTxn("Create citation with note URL", self.db) as trans:
            src = Source()
            src.set_title("1900 US Federal Census")
            s_handle = self.db.add_source(src, trans)

            note = Note()
            note.set("https://example.com/record")
            n_handle = self.db.add_note(note, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page("")
            cit.add_note(n_handle)
            self.db.add_citation(cit, trans)

        plan = plan_unpack_conflated_citations(self.db)
        # Should not flag this citation as conflated just because note has a URL
        self.assertEqual(len(plan), 0)

    def test_note_entry_detail_moves_to_page_but_url_stays_in_note(self) -> None:
        """An explicit record entry in a note becomes page detail, not its URL."""
        with DbTxn("Create citation with full note", self.db) as trans:
            src = Source()
            src.set_title("United States, Census, 1910")
            source_handle = self.db.add_source(src, trans)
            note = Note()
            note.set(
                '"United States, Census, 1910", FamilySearch '
                "(https://www.familysearch.org/ark:/61903/1:1:M25S-XWS), "
                "Entry for Arthur C Hartwell and Nellie Hartwell, 1910."
            )
            note_handle = self.db.add_note(note, trans)
            citation = Citation()
            citation.set_reference_handle(source_handle)
            citation.add_note(note_handle)
            citation_handle = self.db.add_citation(citation, trans)

        plan = plan_unpack_conflated_citations(self.db)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["citation_handle"], citation_handle)
        self.assertEqual(
            plan[0]["suggested_page"],
            "Entry for Arthur C Hartwell and Nellie Hartwell, 1910",
        )
        self.assertEqual(plan[0]["suggested_notes"], "")
        self.assertIn("Recoverable from Citation Note", plan[0]["hint_text"])

    def test_note_identifiers_fill_blank_page_without_moving_urls(self) -> None:
        """Recognize FamilySearch, memorial, and census identifiers in notes."""
        with DbTxn("Create citation identifiers", self.db) as trans:
            source = Source()
            source.set_title("Census collection")
            source_handle = self.db.add_source(source, trans)
            examples = (
                (
                    "https://www.familysearch.org/ark:/61903/1:1:M25S-XWS?lang=en",
                    "FamilySearch record M25S-XWS",
                ),
                (
                    "https://www.findagrave.com/memorial/123456789/jane-doe",
                    "Memorial ID 123456789",
                ),
                (
                    "Roll T624-1234; ED 472; Sheet 4B; Image 18; Film 12345",
                    "Roll T624-1234; ED 472; Sheet 4B; Image 18; Film 12345",
                ),
            )
            handles = []
            for text, _expected in examples:
                note = Note()
                note.set(text)
                note_handle = self.db.add_note(note, trans)
                citation = Citation()
                citation.set_reference_handle(source_handle)
                citation.add_note(note_handle)
                handles.append(self.db.add_citation(citation, trans))

        plan = plan_unpack_conflated_citations(self.db)
        by_handle = {item["citation_handle"]: item for item in plan}
        self.assertEqual(len(by_handle), 3)
        for citation_handle, (_text, expected) in zip(handles, examples):
            self.assertEqual(by_handle[citation_handle]["suggested_page"], expected)
            self.assertEqual(by_handle[citation_handle]["suggested_notes"], "")
            self.assertIn(
                "Recoverable from Citation Note",
                by_handle[citation_handle]["hint_text"],
            )

    def test_build_rows_and_accept_hints(self) -> None:
        """build_rows creates empty target entries and accept_hints populates them."""
        dlg = UnpackCitationsDialog.__new__(UnpackCitationsDialog)
        dlg.dbstate = self.dbstate
        dlg.row_targets = []
        dlg.column_sizegroups = [MagicMock() for _ in range(6)]

        entries = [
            {
                "citation_handle": "c1",
                "source_display": "1900 Census (S0001)",
                "citation_display": "Roll 123 (C0001)",
                "suggested_page": "Roll 123",
                "suggested_date": "1900",
                "suggested_notes": "https://example.com",
                "hint_text": "Clean Volume/Page\nExtract date",
            }
        ]

        grid_mock = MagicMock()
        with (
            patch(
                "gramps.plugins.tool.gw_unpackcitationsdialog.Gtk.Grid",
                return_value=grid_mock,
            ),
            patch(
                "gramps.plugins.tool.gw_unpackcitationsdialog.Gtk.Entry",
                side_effect=lambda: MagicMock(),
            ),
        ):
            dlg.build_rows(entries)

        self.assertEqual(len(dlg.row_targets), 1)
        target = dlg.row_targets[0]
        target["page_entry"].set_text.assert_called_with("")
        target["date_entry"].set_text.assert_called_with("")
        target["notes_entry"].set_text.assert_called_with("")

        # Simulate empty entries
        target["page_entry"].get_text.return_value = ""
        target["date_entry"].get_text.return_value = ""
        target["notes_entry"].get_text.return_value = ""

        with patch("gramps.plugins.tool.gw_unpackcitationsdialog.OkDialog"):
            dlg.cb_accept_hints(MagicMock())

        target["page_entry"].set_text.assert_called_with("Roll 123")
        target["date_entry"].set_text.assert_called_with("1900")
        target["notes_entry"].set_text.assert_called_with("https://example.com")

    def test_cb_apply_commits_to_database(self) -> None:
        """Applying target values updates the citation record in the database."""
        with DbTxn("Create citation for apply", self.db) as trans:
            src = Source()
            src.set_title("Test Source")
            s_handle = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page("Conflated raw text")
            c_handle = self.db.add_citation(cit, trans)

        dlg = UnpackCitationsDialog.__new__(UnpackCitationsDialog)
        dlg.dbstate = self.dbstate
        dlg.destroy = MagicMock()

        mock_page = MagicMock()
        mock_page.get_text.return_value = "Page 42"
        mock_date = MagicMock()
        mock_date.get_text.return_value = "1920"
        mock_notes = MagicMock()
        mock_notes.get_text.return_value = "https://example.org/record"

        dlg.row_targets = [
            {
                "entry": {"citation_handle": c_handle},
                "page_entry": mock_page,
                "date_entry": mock_date,
                "notes_entry": mock_notes,
            }
        ]

        with patch("gramps.plugins.tool.gw_unpackcitationsdialog.OkDialog"):
            dlg.cb_apply(MagicMock())

        updated_cit = self.db.get_citation_from_handle(c_handle)
        self.assertEqual(updated_cit.get_page(), "Page 42")
        self.assertIsNotNone(updated_cit.get_date_object())
        self.assertGreater(len(updated_cit.get_note_list()), 0)

    def test_access_date_is_never_lost(self) -> None:
        """An access date goes to the date, or to a note if there is one already."""
        url = "https://example.com/r/1"
        cases: tuple[tuple[str, int, int, list[str]], ...] = (
            # Volume/Page, date already there, new page, date, notes
            (f"Sheet 4B, {url}, accessed 3 May 2020", 0, 2020, [url]),
            (f"Sheet 4B, {url}, accessed May 3, 2020", 0, 2020, [url]),
            (
                f"Sheet 4B, {url}, accessed May 3, 2020",
                1900,
                1900,
                [f"{url}, accessed May 3, 2020"],
            ),
            ("Sheet 4B, accessed 3 May 2020", 1900, 1900, ["accessed 3 May 2020"]),
            ("Sheet 4B, accessed 3 May 2020", 2020, 2020, []),
        )
        for page, year, new_year, notes in cases:
            with self.subTest(page=page, year=year):
                with DbTxn("Create citation", self.db) as trans:
                    src = Source()
                    src.set_title("Census 1900")
                    cit = Citation()
                    cit.set_reference_handle(self.db.add_source(src, trans))
                    cit.set_page(page)
                    if year:
                        cit.get_date_object().set_yr_mon_day(year, 5, 3)
                    handle = self.db.add_citation(cit, trans)
                auto_unpack_citations(self.db)
                cit = self.db.get_citation_from_handle(handle)
                self.assertEqual(cit.get_page(), "Sheet 4B")
                self.assertEqual(cit.get_date_object().get_year(), new_year)
                self.assertEqual(
                    [
                        self.db.get_note_from_handle(h).get()
                        for h in cit.get_note_list()
                    ],
                    notes,
                )
        self.assertEqual(plan_unpack_conflated_citations(self.db), [])

    def test_pasted_website_citation(self) -> None:
        """A whole citation keeps its entry as the page, the rest in a note."""
        start = '"Ohio, Births, 1841-2003," database, FamilySearch '
        link = "https://familysearch.org/ark:/61903/1:1:ABCD-123"
        for viewed, ymd in (
            (" : 3 May 2020", (2020, 5, 3)),
            (" : Wed Aug 13 16:16:42 UTC 2025", (2025, 8, 13)),
            ("", (0, 0, 0)),
        ):
            page = f"{start}({link}{viewed}), Entry for John Smith, 1910."
            with self.subTest(viewed=viewed):
                cit = self._unpacked(page)
                self.assertEqual(cit.get_page(), "Entry for John Smith, 1910")
                self.assertEqual(cit.get_date_object().get_ymd(), ymd)
                (note,) = cit.get_note_list()
                self.assertEqual(self.db.get_note_from_handle(note).get(), page)
        self.assertEqual(plan_unpack_conflated_citations(self.db), [])

    def test_dated_web_address(self) -> None:
        """Record detail on both sides of "(address : date)" stays in the page."""
        for viewed, year in (
            ("3 May 2020", 2020),
            ("Wed Aug 13 16:16:42 UTC 2025", 2025),
        ):
            with self.subTest(viewed=viewed):
                cit = self._unpacked(
                    f"Sheet 4B (https://example.com/r/1 : {viewed}), line 14"
                )
                self.assertEqual(cit.get_page(), "Sheet 4B, line 14")
                self.assertEqual(cit.get_date_object().get_year(), year)
                (note,) = cit.get_note_list()
                self.assertEqual(
                    self.db.get_note_from_handle(note).get(),
                    "https://example.com/r/1",
                )

    def _unpacked(self, page: str) -> Citation:
        """Add a citation with this page, run the step and return the result."""
        with DbTxn("Create citation", self.db) as trans:
            src = Source()
            src.set_title("Parish book")
            cit = Citation()
            cit.set_reference_handle(self.db.add_source(src, trans))
            cit.set_page(page)
            handle = self.db.add_citation(cit, trans)
        auto_unpack_citations(self.db)
        return self.db.get_citation_from_handle(handle)

    def test_page_with_only_an_access_date_is_cleared(self) -> None:
        """Once the date is moved, the page is empty and not found again."""
        with DbTxn("Create citation", self.db) as trans:
            src = Source()
            src.set_title("Census 1900")
            cit = Citation()
            cit.set_reference_handle(self.db.add_source(src, trans))
            cit.set_page("accessed 3 May 2020")
            handle = self.db.add_citation(cit, trans)
        auto_unpack_citations(self.db)
        cit = self.db.get_citation_from_handle(handle)
        self.assertEqual(cit.get_page(), "")
        self.assertEqual(cit.get_date_object().get_ymd(), (2020, 5, 3))
        self.assertEqual(plan_unpack_conflated_citations(self.db), [])

    def test_no_stray_separators(self) -> None:
        """Taking an address out of the middle leaves one separator."""
        url = "https://example.com/r/1"
        self.assertEqual(
            _clean_page_field(f"Sheet 4B, {url}, line 14", url, ""), "Sheet 4B, line 14"
        )

    def test_words_that_are_not_an_access_date_stay(self) -> None:
        """ "viewed at the courthouse" is not cut out along with a web address."""
        page = "Book 2, viewed at the courthouse, https://example.com/r/1"
        self.assertEqual(
            _clean_page_field(page, "https://example.com/r/1", ""),
            "Book 2, viewed at the courthouse",
        )

    def test_dialog_buttons_and_footer(self) -> None:
        """Verify buttons in action area next to close, and footer text at bottom."""
        with DbTxn("Create citation for dialog test", self.db) as trans:
            src = Source()
            src.set_title("Census 1900")
            s_h = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_h)
            cit.set_page("https://example.com/record accessed 12 Jan 1900")
            self.db.add_citation(cit, trans)

        with (
            patch.object(UnpackCitationsDialog, "add_action_widget") as mock_action,
            patch.object(UnpackCitationsDialog, "add_button") as mock_add_button,
            patch(
                "gramps.plugins.tool.gw_unpackcitationsdialog.SelectableLabel"
            ) as mock_label_cls,
        ):
            dlg = UnpackCitationsDialog(dbstate=self.dbstate)
            self.assertTrue(hasattr(dlg, "accept_button"))
            self.assertTrue(hasattr(dlg, "apply_button"))
            self.assertEqual(mock_action.call_count, 2)
            mock_add_button.assert_called_with(
                str(_("_Close")),
                sys.modules["gi.repository"].Gtk.ResponseType.CLOSE,
            )

            labels_created = [
                call.kwargs.get("label", "") for call in mock_label_cls.call_args_list
            ]
            footer_found = any(
                "Extract dates and URLs mixed into volume/page strings or notes" in text
                for text in labels_created
            )
            self.assertTrue(footer_found)


# ------------------------------------------------------------
#
# RepeatedCitationLinksTest
#
# ------------------------------------------------------------
class RepeatedCitationLinksTest(unittest.TestCase):
    """
    A record that lists the same citation more than once.

    A file merge mapped repeated incoming citations (Family Tree Maker can
    cite the same record several times on one event) to one tree citation,
    and the event then listed it once per incoming copy.
    """

    def setUp(self) -> None:
        """Open an in-memory database."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)

    def tearDown(self) -> None:
        """Close the database."""
        self.db.close()

    def _citation(self, trans: Any, page: str = "") -> str:
        """Add a citation of the example index and return its handle."""
        source = Source()
        source.set_title("Example Marriage Index")
        citation = Citation()
        citation.set_reference_handle(self.db.add_source(source, trans))
        citation.set_page(page)
        return self.db.add_citation(citation, trans)

    def _marriage(self, citations: list[str]) -> tuple[str, str]:
        """Add a family whose marriage cites these citations, in this order."""
        with DbTxn("Add family", self.db) as trans:
            marriage = Event()
            marriage.set_citation_list(list(citations))
            event_handle = self.db.add_event(marriage, trans)
            event_ref = EventRef()
            event_ref.set_reference_handle(event_handle)
            family = Family()
            family.add_event_ref(event_ref)
            family_handle = self.db.add_family(family, trans)
        return event_handle, family_handle

    def test_repeated_citation_gets_a_row(self) -> None:
        """A clean citation listed three times on a marriage is planned."""
        with DbTxn("Add citation", self.db) as trans:
            cite = self._citation(trans, "Record 1855-17")
        event_handle, _family = self._marriage([cite, cite, cite])
        (row,) = plan_unpack_conflated_citations(self.db)
        self.assertEqual(row["citation_handle"], cite)
        self.assertTrue(row["dedupe_refs"])
        self.assertFalse(row["conflated"])
        event_id = self.db.get_event_from_handle(event_handle).get_gramps_id()
        self.assertIn(event_id, row["hint_text"])
        self.assertNotIn("manual review", row["hint_text"])

    def test_citation_listed_once_is_not_planned(self) -> None:
        """Two records citing it once each is fine."""
        with DbTxn("Add citation", self.db) as trans:
            cite = self._citation(trans, "Record 1855-17")
        self._marriage([cite])
        self._marriage([cite])
        self.assertEqual(plan_unpack_conflated_citations(self.db), [])

    def test_accept_all_keeps_one_link_in_place(self) -> None:
        """The first link stays where it was; other citations are untouched."""
        with DbTxn("Add citations", self.db) as trans:
            cite = self._citation(trans, "Record 1855-17")
            other = self._citation(trans, "Record 1855-18")
        event_handle, _family = self._marriage([cite, other, cite, cite])
        self.assertGreaterEqual(auto_unpack_citations(self.db), 1)
        marriage = self.db.get_event_from_handle(event_handle)
        self.assertEqual(marriage.get_citation_list(), [cite, other])
        self.assertEqual(plan_unpack_conflated_citations(self.db), [])

    def test_repeat_inside_a_name_is_fixed(self) -> None:
        """A citation listed twice on a person's name is found and fixed."""
        with DbTxn("Add person", self.db) as trans:
            cite = self._citation(trans, "Record 1855-17")
            person = Person()
            person.get_primary_name().set_citation_list([cite, cite])
            person_handle = self.db.add_person(person, trans)
        self.assertEqual(len(plan_unpack_conflated_citations(self.db)), 1)
        auto_unpack_citations(self.db)
        person = self.db.get_person_from_handle(person_handle)
        self.assertEqual(person.get_primary_name().get_citation_list(), [cite])

    def test_conflated_and_repeated_are_fixed_together(self) -> None:
        """One row unpacks the page and removes the extra links."""
        with DbTxn("Add citation", self.db) as trans:
            cite = self._citation(
                trans, "https://example.org/record/1855-17 accessed 12 Jan 2020"
            )
        event_handle, _family = self._marriage([cite, cite])
        (row,) = plan_unpack_conflated_citations(self.db)
        self.assertTrue(row["conflated"])
        self.assertTrue(row["dedupe_refs"])
        auto_unpack_citations(self.db)
        marriage = self.db.get_event_from_handle(event_handle)
        self.assertEqual(marriage.get_citation_list(), [cite])
        self.assertNotIn("https://", self.db.get_citation_from_handle(cite).get_page())

    def test_dialog_apply_removes_links_without_typed_values(self) -> None:
        """Apply removes the extra links even with the target columns empty."""
        with DbTxn("Add citation", self.db) as trans:
            cite = self._citation(trans, "Record 1855-17")
        event_handle, _family = self._marriage([cite, cite])
        dlg = UnpackCitationsDialog.__new__(UnpackCitationsDialog)
        dlg.dbstate = self.dbstate
        empty = MagicMock()
        empty.get_text.return_value = ""
        dlg.row_targets = [
            {
                "entry": plan_unpack_conflated_citations(self.db)[0],
                "page_entry": empty,
                "date_entry": empty,
                "notes_entry": empty,
            }
        ]
        with patch("gramps.plugins.tool.gw_unpackcitationsdialog.OkDialog"):
            dlg.cb_apply(MagicMock())
        marriage = self.db.get_event_from_handle(event_handle)
        self.assertEqual(marriage.get_citation_list(), [cite])

    def test_page_in_shared_source_is_not_copied_to_every_citation(self) -> None:
        """A page kept on a source is offered only if one citation uses it."""
        with DbTxn("Add records", self.db) as trans:
            handles = []
            for title in ("1920 Census", "1930 Census"):
                source = Source()
                source.set_title(title)
                source.set_publication_info("page 7 line 22")
                handles.append(self.db.add_source(source, trans))
            for handle in (handles[0], handles[1], handles[1]):
                citation = Citation()
                citation.set_reference_handle(handle)
                self.db.add_citation(citation, trans)
        rows = plan_unpack_conflated_citations(self.db)
        self.assertEqual(
            [(row["source_title"], row["suggested_page"]) for row in rows],
            [("1920 Census", "page 7 line 22")],
        )


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.
gwizard_gtk_fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
