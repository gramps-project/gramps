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

"""Tests for NotesFixDialog."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import sys
from typing import Any
import unittest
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
from gramps.gen.lib import Citation, Event, EventRef, Note, Person, Source
from gramps.gen.errors import HandleError
from gramps.gen.types import CitationHandle, EventHandle, NoteHandle, SourceHandle
from gramps.plugins.tool.gw_notesfixdialog import (
    NotesFixDialog,
    auto_fix_notes,
    build_note_fix_rows,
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
# NotesFixDialogTest
#
# ------------------------------------------------------------
class NotesFixDialogTest(unittest.TestCase):
    """Test NotesFixDialog row detection, column layout, hints, and apply logic."""

    def setUp(self) -> None:
        """Open in-memory databases for each test."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)

    def tearDown(self) -> None:
        """Close the databases."""
        self.db.close()

    def test_build_note_fix_rows_detection(self) -> None:
        """Debris notes, empty notes, and whitespace notes should be detected."""
        with DbTxn("Create notes", self.db) as trans:
            # 1. Debris note
            n1 = Note()
            n1.set("Records not imported into repo: TAG_XYZ")
            h1 = self.db.add_note(n1, trans)

            # 2. Empty note
            n2 = Note()
            n2.set("   ")
            h2 = self.db.add_note(n2, trans)

            # 3. Whitespace note
            n3 = Note()
            n3.set("  Valid note with padding  ")
            h3 = self.db.add_note(n3, trans)

            # 4. Clean note (should NOT be in fix rows)
            n4 = Note()
            n4.set("Clean valid note.")
            self.db.add_note(n4, trans)

        rows = build_note_fix_rows(self.db)
        self.assertEqual(len(rows), 3)

        r1 = next(r for r in rows if r["note_handle"] == h1)
        self.assertEqual(r1["suggested_action"], "Purge")
        self.assertIn("Import debris", r1["hint_text"])

        r2 = next(r for r in rows if r["note_handle"] == h2)
        self.assertEqual(r2["suggested_action"], "Purge")
        self.assertIn("Empty note", r2["hint_text"])

        r3 = next(r for r in rows if r["note_handle"] == h3)
        self.assertEqual(r3["suggested_action"], "Trim")
        self.assertEqual(r3["suggested_text"], "Valid note with padding")

    def test_build_rows_and_accept_hints(self) -> None:
        """build_rows creates empty target textboxes and accept_hints populates them."""
        dlg = NotesFixDialog.__new__(NotesFixDialog)
        dlg.dbstate = self.dbstate
        dlg.row_targets = []

        entries = [
            {
                "note_handle": "n1",
                "display_text": "N0001 (General Note)\nDebris text",
                "suggested_action": "Purge",
                "suggested_text": "[Purge note]",
                "hint_text": "Import debris",
            }
        ]

        grid_mock = MagicMock()
        with (
            patch(
                "gramps.plugins.tool.gw_notesfixdialog.Gtk.Grid",
                return_value=grid_mock,
            ),
            patch(
                "gramps.plugins.tool.gw_notesfixdialog.Gtk.Entry",
                side_effect=lambda: MagicMock(),
            ),
        ):
            dlg.build_rows(entries)

        self.assertEqual(len(dlg.row_targets), 1)
        target = dlg.row_targets[0]
        target["action_entry"].set_text.assert_called_with("")
        target["text_entry"].set_text.assert_called_with("")
        self.assertIsNotNone(target["hint_label"])

        # Simulate empty entries
        target["action_entry"].get_text.return_value = ""
        target["text_entry"].get_text.return_value = ""

        with patch("gramps.plugins.tool.gw_notesfixdialog.OkDialog"):
            dlg.cb_accept_hints(MagicMock())

        target["action_entry"].set_text.assert_called_with("Purge")
        target["text_entry"].set_text.assert_called_with("[Purge note]")

    def test_cb_apply_purge_and_update(self) -> None:
        """Applying target entries executes purge on debris and updates trimmed text."""
        with DbTxn("Create notes for apply", self.db) as trans:
            p = Person()
            p_h = self.db.add_person(p, trans)

            n_debris = Note()
            n_debris.set("tag recognized but not supported: ABC")
            h_debris = self.db.add_note(n_debris, trans)
            p.add_note(h_debris)
            self.db.commit_person(p, trans)

            n_trim = Note()
            n_trim.set("  Padded text  ")
            h_trim = self.db.add_note(n_trim, trans)

        dlg = NotesFixDialog.__new__(NotesFixDialog)
        dlg.dbstate = self.dbstate
        dlg.destroy = MagicMock()

        mock_act_purge = MagicMock()
        mock_act_purge.get_text.return_value = "Purge"
        mock_txt_purge = MagicMock()
        mock_txt_purge.get_text.return_value = "[Purge note]"

        mock_act_trim = MagicMock()
        mock_act_trim.get_text.return_value = "Trim"
        mock_txt_trim = MagicMock()
        mock_txt_trim.get_text.return_value = "Padded text"

        dlg.row_targets = [
            {
                "entry": {
                    "note_handle": h_debris,
                    "raw_text": "tag recognized but not supported: ABC",
                },
                "action_entry": mock_act_purge,
                "text_entry": mock_txt_purge,
            },
            {
                "entry": {"note_handle": h_trim, "raw_text": "  Padded text  "},
                "action_entry": mock_act_trim,
                "text_entry": mock_txt_trim,
            },
        ]

        with patch("gramps.plugins.tool.gw_notesfixdialog.OkDialog"):
            dlg.cb_apply(MagicMock())

        # Debris note should be purged from database and detached from person
        with self.assertRaises(HandleError):
            self.db.get_note_from_handle(h_debris)
        updated_p = self.db.get_person_from_handle(p_h)
        self.assertNotIn(h_debris, updated_p.get_note_list())

        # Trimmed note should have cleaned text
        updated_trim = self.db.get_note_from_handle(h_trim)
        self.assertEqual(updated_trim.get(), "Padded text")

    def test_dialog_buttons_and_footer(self) -> None:
        """Verify buttons in action area next to close, and footer text at bottom."""
        with DbTxn("Create note for dialog test", self.db) as trans:
            n = Note()
            n.set("Records not imported into repo: TAG_XYZ")
            self.db.add_note(n, trans)

        with (
            patch.object(NotesFixDialog, "add_action_widget") as mock_action,
            patch.object(NotesFixDialog, "add_button") as mock_add_button,
            patch(
                "gramps.plugins.tool.gw_notesfixdialog.SelectableLabel"
            ) as mock_label_cls,
        ):
            dlg = NotesFixDialog(dbstate=self.dbstate)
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
                "Remove import debris and empty notes, list each note only "
                "once per record, trim whitespace, and merge citations "
                "this makes identical." in text
                for text in labels_created
            )
            self.assertTrue(footer_found)


# ------------------------------------------------------------
#
# RepeatedNoteReferencesTest
#
# ------------------------------------------------------------
class RepeatedNoteReferencesTest(unittest.TestCase):
    """
    A note listed more than once on the same record.

    A file merge that shared one note for two incoming notes with the same
    text (Family Tree Maker writes a web address as both _LINK and NOTE)
    left citations listing that note twice.
    """

    URL = "https://example.org/memorial/1234/john-smith"

    def setUp(self) -> None:
        """Open an in-memory database."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)

    def tearDown(self) -> None:
        """Close the database."""
        self.db.close()

    def _note(self, text: str, trans: Any) -> NoteHandle:
        """Add a note with this text and return its handle."""
        note = Note()
        note.set(text)
        return self.db.add_note(note, trans)

    def _citation(
        self,
        note_handles: list[NoteHandle],
        source_handle: SourceHandle | None = None,
        page: str = "",
    ) -> CitationHandle:
        """Add a citation listing these notes, in this order."""
        with DbTxn("Add citation", self.db) as trans:
            if source_handle is None:
                source = Source()
                source.set_title("Example Grave Index")
                source_handle = self.db.add_source(source, trans)
            citation = Citation()
            citation.set_reference_handle(source_handle)
            citation.set_page(page)
            citation.set_note_list(list(note_handles))
            return self.db.add_citation(citation, trans)

    def _source(self) -> SourceHandle:
        """Add the example source and return its handle."""
        with DbTxn("Add source", self.db) as trans:
            source = Source()
            source.set_title("Example Grave Index")
            return self.db.add_source(source, trans)

    def _cited_by_events(self, citations: list[CitationHandle]) -> list[EventHandle]:
        """Add one event citing each citation; return the event handles."""
        handles = []
        with DbTxn("Add events", self.db) as trans:
            for citation in citations:
                event = Event()
                event.add_citation(citation)
                handles.append(self.db.add_event(event, trans))
        return handles

    def _event_citations(
        self, handles: list[EventHandle]
    ) -> list[list[CitationHandle]]:
        """Return each event's citation list."""
        return [
            self.db.get_event_from_handle(handle).get_citation_list()
            for handle in handles
        ]

    def test_dedupe_merges_citations_that_become_identical(self) -> None:
        """A citation listing its note twice is merged into its twin."""
        source = self._source()
        with DbTxn("Add note", self.db) as trans:
            link = self._note(self.URL, trans)
        twice = self._citation([link, link], source, "Memorial 1234")
        once = self._citation([link], source, "Memorial 1234")
        events = self._cited_by_events([twice, once])
        self.assertEqual(auto_fix_notes(self.db), (1, 1))
        (keeper,) = list(self.db.iter_citation_handles())
        self.assertEqual(self._event_citations(events), [[keeper], [keeper]])
        self.assertEqual(
            self.db.get_citation_from_handle(keeper).get_note_list(), [link]
        )

    def test_purge_merges_citations_that_become_identical(self) -> None:
        """A citation that only differed by import debris is merged into its twin."""
        source = self._source()
        with DbTxn("Add notes", self.db) as trans:
            link = self._note(self.URL, trans)
            debris = self._note("Records not imported into repo: TAG_XYZ", trans)
        dirty = self._citation([link, debris], source, "Memorial 1234")
        clean = self._citation([link], source, "Memorial 1234")
        events = self._cited_by_events([dirty, clean])
        self.assertEqual(auto_fix_notes(self.db), (1, 1))
        (keeper,) = list(self.db.iter_citation_handles())
        self.assertEqual(self._event_citations(events), [[keeper], [keeper]])

    def test_citations_that_still_differ_are_not_merged(self) -> None:
        """Citations of different pages stay apart after the notes are fixed."""
        source = self._source()
        with DbTxn("Add note", self.db) as trans:
            link = self._note(self.URL, trans)
        self._citation([link, link], source, "Memorial 1234")
        self._citation([link], source, "Memorial 5678")
        self.assertEqual(auto_fix_notes(self.db), (1, 0))
        self.assertEqual(len(list(self.db.iter_citation_handles())), 2)

    def test_nothing_fixed_merges_nothing(self) -> None:
        """With no note to fix, existing identical citations are left alone."""
        source = self._source()
        with DbTxn("Add note", self.db) as trans:
            link = self._note(self.URL, trans)
        self._citation([link], source, "Memorial 1234")
        self._citation([link], source, "Memorial 1234")
        self.assertEqual(auto_fix_notes(self.db), (0, 0))
        self.assertEqual(len(list(self.db.iter_citation_handles())), 2)

    def test_media_import_note_is_left_to_media_fix(self) -> None:
        """A media import log is not offered, although it ends in blank lines."""
        text = (
            "Records not imported into OBJE (multi-media object) Gramps ID M0001:"
            "\n\nLine 11: Tag recognized but not supported"
            "\nLine 12: Could not import school_photo.jpg\n\n"
        )
        with DbTxn("Add note", self.db) as trans:
            handle = self._note(text, trans)
        self.assertEqual(build_note_fix_rows(self.db), [])
        self.assertEqual(auto_fix_notes(self.db), (0, 0))
        self.assertEqual(self.db.get_note_from_handle(handle).get(), text)

    def test_repeated_note_is_found_with_its_record(self) -> None:
        """The row suggests Dedupe and names the citation."""
        with DbTxn("Add note", self.db) as trans:
            link = self._note(self.URL, trans)
        citation = self.db.get_citation_from_handle(self._citation([link, link]))
        (row,) = build_note_fix_rows(self.db)
        self.assertEqual(row["note_handle"], link)
        self.assertEqual(row["problem"], "repeated")
        self.assertEqual(row["suggested_action"], "Dedupe")
        self.assertEqual(row["suggested_text"], "")
        self.assertIn(citation.get_gramps_id(), row["hint_text"])

    def test_note_listed_once_is_not_a_problem(self) -> None:
        """Two records sharing a note, once each, is fine."""
        with DbTxn("Add note", self.db) as trans:
            link = self._note(self.URL, trans)
        self._citation([link])
        self._citation([link])
        self.assertEqual(build_note_fix_rows(self.db), [])

    def test_accept_all_keeps_one_copy_in_place(self) -> None:
        """The first copy stays where it was; other notes are untouched."""
        with DbTxn("Add notes", self.db) as trans:
            link = self._note(self.URL, trans)
            other = self._note("Transcribed by the family.", trans)
        handle = self._citation([link, other, link, link])
        self.assertEqual(auto_fix_notes(self.db), (1, 0))
        citation = self.db.get_citation_from_handle(handle)
        self.assertEqual(citation.get_note_list(), [link, other])
        self.assertEqual(self.db.get_note_from_handle(link).get(), self.URL)
        self.assertEqual(build_note_fix_rows(self.db), [])

    def test_dedupe_also_trims_whitespace(self) -> None:
        """A repeated note with stray spaces is deduped and trimmed together."""
        with DbTxn("Add note", self.db) as trans:
            link = self._note("  %s  " % self.URL, trans)
        handle = self._citation([link, link])
        self.assertEqual(auto_fix_notes(self.db), (1, 0))
        self.assertEqual(
            self.db.get_citation_from_handle(handle).get_note_list(), [link]
        )
        self.assertEqual(self.db.get_note_from_handle(link).get(), self.URL)

    def test_repeat_inside_an_event_reference_is_fixed(self) -> None:
        """A note listed twice on a person's event reference is found and fixed."""
        with DbTxn("Add person", self.db) as trans:
            note = self._note("Witness to the baptism.", trans)
            event = Event()
            event_ref = EventRef()
            event_ref.set_reference_handle(self.db.add_event(event, trans))
            event_ref.set_note_list([note, note])
            person = Person()
            person.add_event_ref(event_ref)
            person_handle = self.db.add_person(person, trans)
        (row,) = build_note_fix_rows(self.db)
        self.assertEqual(row["problem"], "repeated")
        self.assertEqual(auto_fix_notes(self.db), (1, 0))
        person = self.db.get_person_from_handle(person_handle)
        self.assertEqual(person.get_event_ref_list()[0].get_note_list(), [note])

    def test_dialog_apply_with_dedupe_action(self) -> None:
        """The dialog's Apply accepts the Dedupe action text."""
        with DbTxn("Add note", self.db) as trans:
            link = self._note(self.URL, trans)
        handle = self._citation([link, link])
        dlg = NotesFixDialog.__new__(NotesFixDialog)
        dlg.dbstate = self.dbstate
        action = MagicMock()
        action.get_text.return_value = "Dedupe"
        text = MagicMock()
        text.get_text.return_value = ""
        dlg.row_targets = [
            {
                "entry": {"note_handle": link, "raw_text": self.URL},
                "action_entry": action,
                "text_entry": text,
            }
        ]
        twin = self._citation(
            [link], self.db.get_citation_from_handle(handle).get_reference_handle()
        )
        with patch("gramps.plugins.tool.gw_notesfixdialog.OkDialog") as ok:
            dlg.cb_apply(MagicMock())
        # The twin and the fixed citation are now one, listing the note once.
        (keeper,) = list(self.db.iter_citation_handles())
        self.assertIn(keeper, (handle, twin))
        self.assertEqual(
            self.db.get_citation_from_handle(keeper).get_note_list(), [link]
        )
        self.assertIn("1 note", ok.call_args.args[1])
        self.assertIn("Merged 1 citation", ok.call_args.args[1])


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.
gwizard_gtk_fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
