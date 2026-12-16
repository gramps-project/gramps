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
"""Fictional native GTK record-search and service-directory workflows."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.dbstate import DbState
from gramps.gen.lib import (
    ChildRef,
    Date,
    Event as LifeEvent,
    EventRef,
    EventType,
    Family,
    Person,
    Url,
)
from gramps.gen.utils.hints import HintFact, HintHistory, HintRecord
from gramps.gen.utils.gedbas import GedbasFile, account_id
from gramps.gen.utils.recordsearch import (
    ArchiveDirectory,
    FreeBMDIndex,
    GedcomSearch,
    SearchPage,
    SearchQuery,
    TranscriptionLevel,
    parse_page,
    parse_participants,
    search_records,
)
from gramps.gen.utils.services import SERVICES, ServiceTask, Transfer, matching_services
from gramps.gen.utils.test.recordsearch_test import (
    archive_document,
    gallica_page,
    gedbas_key,
    gedbas_record,
    gedcom_clue_file,
    portal_page,
    transcription_document,
)
from gramps.gui.gedbas import GedbasPanel
from gramps.gui.recordsearch import (
    BranchFile,
    EchoPanel,
    RecordSearch,
    ServiceDirectory,
    comparison_board,
    transcription_reader,
)


def descendants(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    """Visit controls in either a stacked or a side-by-side layout."""
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)


def action(widget: Gtk.Widget, name: str) -> Gtk.Button:
    """Find a user-visible action by its caption."""
    return next(
        child
        for child in descendants(widget)
        if isinstance(child, Gtk.Button) and child.get_label() == name
    )


# -------------------------------------------------------------------------
# CatalogueTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class CatalogueTest(unittest.TestCase):
    """Test worker delivery, lifetime and single-transaction citation review."""

    def setUp(self) -> None:
        """Build an isolated selection with a name that must never be sent."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = DbState()
        self.database = make_database("sqlite")
        self.database.load(folder.name)
        self.addCleanup(self.database.close)
        self.state.db = self.database
        self.ui = Mock()
        self.ui.get_history.return_value = None
        self.person = Person()
        self.person.get_primary_name().set_first_name("Local-only Fictionalzz")
        with DbTxn("Fictional people", self.database) as transaction:
            self.database.add_person(self.person, transaction)
        self.ui.get_active.return_value = self.person.handle
        self.history = HintHistory("isolated", Path(folder.name) / "history")
        history = patch(
            "gramps.gen.utils.research.HintHistory", return_value=self.history
        )
        history.start()
        self.addCleanup(history.stop)
        self.addCleanup(
            config.set, "hints.show_uncertain", config.get("hints.show_uncertain")
        )
        config.set("hints.show_uncertain", True)
        self.panel = RecordSearch(self.state, self.ui)
        self.panel.show_all()
        self.addCleanup(self.panel.destroy)
        self.page = parse_page(
            "match",
            {
                "response": {
                    "number_found": 1,
                    "docs": [
                        {
                            "uri": "https://www.openarchieven.nl/zz:example-1",
                            "eventtype": "Fictional birth",
                            "archive": "Fictional register",
                        }
                    ],
                }
            },
        )

    def wait(self) -> None:
        """Dispatch actual GTK callbacks with a deadline, never a real connection."""
        deadline = monotonic() + 5
        while self.panel.token is not None and monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            sleep(0.002)
        self.assertIsNone(self.panel.token)

    def submit(self) -> None:
        """Send exclusively fictional typed terms through the real submit control."""
        self.panel.method.set_active_id("match")
        self.panel.entries["terms"].set_text("Searchonly Fictionalzz")
        self.panel.entries["birth"].set_text("1801")
        self.panel.consent.set_active(True)
        self.panel.search.clicked()

    def test_publication_picker_requires_an_explicit_choice_and_consent(self) -> None:
        """Loading titles never triggers a person search or a GEDCOM download."""
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.add(self.panel)
        window.show_all()
        payload = [
            {
                "page": 1,
                "count": 2,
                "total_count": 3,
                "total_pages": 2,
                "publications": [
                    {"id": 113, "title": "Examplezz"},
                    {"id": 114, "title": "Examplezz"},
                ],
            }
        ]
        for method in ("publication_people", "genealogy_online"):
            self.panel.method.set_active_id(method)
            assert self.panel.key_field is not None
            token = self.panel.key_field[1]
            publication = self.panel.entries["publication"]
            name = self.panel.entries["terms"]
            name.set_text("Privatezz")
            publication.set_text("911")
            load = action(self.panel, "List my publications")
            with (
                self.subTest(method=method),
                patch(
                    "gramps.gen.utils.recordsearch._request_json", return_value=payload
                ) as request,
                patch("gramps.gui.recordsearch.search_records") as search,
            ):
                load.clicked()
                request.assert_not_called()
                token.set_text("fictional-access-token")
                self.panel.consent.set_active(True)
                load.clicked()
                self.wait()
                request.assert_called_once()
                self.assertNotIn("Privatezz", repr(request.call_args))
                self.assertNotIn("911", repr(request.call_args))
                self.assertFalse(self.panel.consent.get_active())
                self.assertIn("2 of 3", self.panel.status.get_text())
                picker = next(
                    widget
                    for widget in descendants(self.panel.results)
                    if isinstance(widget, Gtk.ComboBoxText)
                )
                self.assertEqual(picker.get_accessible().get_name(), "My publications")
                self.assertIsNone(picker.get_active_id())
                use = action(self.panel.results, "Use publication ID")
                self.assertFalse(use.get_sensitive())
                self.assertTrue(picker.set_active_id("114"))
                self.assertTrue(use.get_sensitive())
                self.assertNotIn("114", publication.get_text())
                self.assertFalse(self.panel.consent.get_sensitive())
                self.panel.consent.set_active(True)
                self.panel.search.clicked()
                search.assert_not_called()
                use.clicked()
                self.assertEqual(publication.get_text(), "114")
                self.assertIs(window.get_focus(), publication)
                self.assertEqual(name.get_text(), "Privatezz")
                self.assertTrue(self.panel.consent.get_sensitive())
                self.assertFalse(self.panel.consent.get_active())
                self.assertFalse(self.panel.search.get_sensitive())
                self.assertFalse(self.panel.results.get_children())
                self.panel.search.clicked()
                search.assert_not_called()
                token.set_text("fictional-second-token")
                self.assertEqual(publication.get_text(), "")
                use.clicked()
                self.assertEqual(publication.get_text(), "")
                self.assertEqual(self.database.get_number_of_citations(), 0)

    def test_publication_picker_retires_late_and_empty_results(self) -> None:
        """Changing keys, leaving the form and switching services revoke the list."""
        self.panel.method.set_active_id("publication_people")
        assert self.panel.key_field is not None
        token = self.panel.key_field[1]
        token.set_text("fictional-access-token")
        load = action(self.panel, "List my publications")
        reply = [dict(page=1, total_pages=0, count=0, total_count=0, publications=[])]
        with patch(
            "gramps.gen.utils.recordsearch._request_json", return_value=reply
        ) as request:
            load.clicked()
            self.wait()
            self.assertIn("No publications", self.panel.status.get_text())
            self.assertTrue(self.panel.consent.get_sensitive())
            self.assertFalse(self.panel.results.get_children())
            request.assert_called_once()
        with (
            patch("gramps.gui.recordsearch.Thread") as worker,
            patch("gramps.gui.recordsearch._WORKERS"),
        ):
            load.clicked()
            pending = self.panel.token
            assert pending is not None
            self.assertFalse(self.panel.consent.get_sensitive())
            token.set_text("fictional-second-token")
            self.assertTrue(pending.is_set())
            self.assertIsNone(self.panel.token)
            self.assertTrue(self.panel.consent.get_sensitive())
            self.panel.finish(pending, None, "Stale reply")
            self.assertNotIn("Stale reply", self.panel.status.get_text())
            load.clicked()
            pending = self.panel.token
            assert pending is not None
            self.panel.cb_unmap(self.panel)
            self.assertTrue(pending.is_set())
            self.assertFalse(token.get_text())
            self.panel.method.set_active_id("geni")
            assert self.panel.key_field is not None
            self.panel.key_field[1].set_text("fictional-geni-token")
            load.clicked()
            self.assertIsNone(self.panel.token)
            self.assertEqual(worker.call_count, 2)

    def test_publication_review_needs_consent_and_is_reversible(self) -> None:
        """Download for local comparison only. Saving a reference requires review."""
        directory = ServiceDirectory(
            self.state, self.ui, self.panel.method.set_active_id
        )
        self.addCleanup(directory.destroy)
        directory.filter.set_text("Genealogie Online")
        action(directory, "Compare a publication").clicked()
        self.assertEqual(self.panel.method.get_active_id(), "genealogy_online")
        assert self.panel.key_field is not None
        token = self.panel.key_field[1]
        self.assertFalse(token.get_visibility())
        token.set_text("fictional-access-token")
        self.panel.entries["publication"].set_text("112")
        self.panel.entries["terms"].set_text("Fictionalzz")
        data = b"0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @I7@ INDI\n1 NAME Other /Fictionalzz/\n1 DEAT\n2 DATE 1870\n0 TRLR\n"
        with patch(
            "gramps.gen.utils.recordsearch._request_body", return_value=data
        ) as request:
            self.panel.search.clicked()
            request.assert_not_called()
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            request.assert_called_once()
            self.assertNotIn("Fictionalzz", repr(request.call_args))
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.panel.all_results.set_active(True)
            self.assertFalse(
                any(
                    isinstance(child, Gtk.LinkButton)
                    for child in descendants(self.panel.detail)
                )
            )
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            (source,) = self.database.iter_sources()
            (citation,) = self.database.iter_citations()
            self.assertTrue(citation.get_privacy() and source.get_privacy())
            self.assertIn("Genealogy Online 112", citation.get_page())
            self.assertIn("@I7@", citation.get_page())
            for word in ("Fictionalzz", "fictional-access-token", "1870"):
                self.assertNotIn(word, source.get_title() + citation.get_page())
            self.assertEqual(self.database.get_number_of_people(), 1)
            self.assertEqual(self.database.get_number_of_events(), 0)
            self.database.undo()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.assertEqual(self.database.get_number_of_sources(), 0)
            self.panel.cb_unmap(self.panel)
            self.assertTrue(
                all(not entry.get_text() for entry in self.panel.entries.values())
            )
            self.assertFalse(token.get_text())
            self.panel.method.set_active_id("archives")
            self.assertFalse(token.get_text())
            self.assertFalse(self.panel.consent.get_active())
            self.assertIsNone(self.panel.page)

    def test_publication_pages_stay_local_and_retire_with_consent(self) -> None:
        """A new page needs a new citation review, never another API call."""
        self.panel.method.set_active_id("genealogy_online")
        assert self.panel.key_field is not None
        token = self.panel.key_field[1]
        token.set_text("fictional-access-token")
        self.panel.entries["publication"].set_text("112")
        self.panel.entries["terms"].set_text("Fictionalzz")
        data = (
            "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            + "".join(
                f"0 @I{number}@ INDI\n1 NAME Other /Fictionalzz/\n1 DEAT\n2 DATE 1870\n"
                for number in range(51)
            )
            + "0 TRLR\n"
        ).encode()
        with patch(
            "gramps.gen.utils.recordsearch._request_body", return_value=data
        ) as request:
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.panel.all_results.set_active(True)
            action(self.panel, "I reviewed this source").clicked()
            next_button = action(self.panel, "Next page")
            next_button.clicked()
            self.wait()
            self.assertEqual(self.panel.offset, 50)
            self.assertIn("51–51", self.panel.status.get_text())
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            action(self.panel, "Previous page").clicked()
            self.wait()
            self.assertEqual(self.panel.offset, 0)
            self.panel.cb_gedcom_page(next_button, 50)
            self.assertIsNone(self.panel.token)
            action(self.panel, "Next page").clicked()
            self.wait()
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            (citation,) = self.database.iter_citations()
            self.assertTrue(citation.get_page().endswith("@I50@"))
            self.assertTrue(citation.get_privacy())
            self.database.undo()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.panel.consent.set_active(False)
            self.assertIsNone(self.panel.page)
            self.assertFalse(self.panel.rows)
            request.assert_called_once()

    def test_gedcom_jump_checks_bounds_and_uses_the_original_scope(self) -> None:
        """Enter jumps to a chosen page; a changed file or token retires it."""
        data = (
            "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            + "".join(
                f"0 @I{number}@ INDI\n1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1801\n"
                for number in range(101)
            )
            + "0 TRLR\n"
        ).encode()

        def page_field() -> Gtk.Entry:
            """Locate the field by its exposed name, not its layout position."""
            return next(
                child
                for child in descendants(self.panel.results)
                if isinstance(child, Gtk.Entry)
                and child.get_accessible().get_name() == "GEDCOM page number"
            )

        with (
            TemporaryDirectory() as folder,
            patch(
                "gramps.gen.utils.recordsearch._request_body", return_value=data
            ) as request,
        ):
            path = Path(folder, "Example.ged")
            path.write_bytes(data)
            for method in ("gedcom", "genealogy_online"):
                self.panel.method.set_active_id(method)
                if method == "gedcom":
                    self.choose_index(path, "Choose GEDCOM file")
                else:
                    assert self.panel.key_field is not None
                    self.panel.key_field[1].set_text("fictional-access-token")
                    self.panel.entries["publication"].set_text("112")
                    self.panel.entries["terms"].set_text("Fictionalzz")
                    self.panel.consent.set_active(True)
                    self.panel.search.clicked()
                self.wait()
                field = page_field()
                self.assertEqual(
                    field.get_accessible().get_description(), "Page 1 of 3"
                )
                for invalid in ("", "0", "-1", "4", "1.5", "9" * 5000):
                    field.set_text(invalid)
                    field.emit("activate")
                    self.assertIsNone(self.panel.token)
                    self.assertEqual(self.panel.offset, 0)
                    self.assertIn("1 to 3", field.get_accessible().get_description())
                field.set_text("3")
                field.emit("activate")
                self.wait()
                self.assertEqual(self.panel.offset, 100)
                self.assertEqual([row[0].title for row in self.panel.rows], ["@I100@"])
                field = page_field()
                self.assertEqual(
                    field.get_accessible().get_description(), "Page 3 of 3"
                )
                field.set_text("1")
                if method == "gedcom":
                    path.write_bytes(data.replace(b"1801", b"1802"))
                    action(self.panel, "Go to page").clicked()
                    self.wait()
                    self.assertIn("changed", self.panel.status.get_text())
                    request.assert_not_called()
                else:
                    assert self.panel.key_field is not None
                    self.panel.key_field[1].set_text("fictional-second-token")
                    field.emit("activate")
                    self.assertIsNone(self.panel.token)
                    request.assert_called_once()
                self.assertIsNone(self.panel.page)
                self.assertFalse(self.panel.rows)

    def test_geni_search_keeps_names_consent_and_token_in_one_scope(self) -> None:
        """Never send the active record or carry search authorisation into ID lookup."""
        self.assertTrue(self.panel.method.set_active_id("geni_search"))
        entry = self.panel.entries["terms"]
        self.assertEqual(entry.get_text(), "")
        field = self.panel.key_field
        assert field is not None
        token = field[1]
        self.assertFalse(token.get_visibility())
        token.set_text("fictional-token")
        entry.set_text("Fictionalzz")
        with patch(
            "gramps.gen.utils.recordsearch._request_json",
            return_value={
                "results": [
                    {
                        "id": "profile-123",
                        "name": "Fictionalzz Example",
                        "is_alive": False,
                        "public": True,
                        "profile_url": "https://www.geni.com/people/Fictionalzz/123",
                    }
                ]
            },
        ) as transport:
            entry.emit("activate")
            transport.assert_not_called()
            self.panel.consent.set_active(True)
            entry.emit("activate")
            self.wait()
            transport.assert_called_once()
            self.assertEqual(dict(transport.call_args.args[1])["names"], "Fictionalzz")
            self.assertNotIn("Local-only", repr(transport.call_args))
            self.assertIn("First page only", self.panel.status.get_text())
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.panel.method.set_active_id("geni")
            self.assertFalse(token.get_text())
            self.assertFalse(self.panel.consent.get_active())
            self.assertFalse(self.panel.entries["terms"].get_text())
            self.assertIsNone(self.panel.page)

    def test_geni_review_requires_consent_and_explicit_citation(self) -> None:
        """Reach Geni from Services without authorising a request or a write."""
        directory = ServiceDirectory(
            self.state, self.ui, self.panel.method.set_active_id
        )
        self.addCleanup(directory.destroy)
        directory.filter.set_text("Geni")
        directory.choice.set_active_id("Geni")
        action(directory, "Find profile by ID").clicked()
        self.assertEqual(self.panel.method.get_active_id(), "geni")
        self.panel.entries["terms"].set_text("123456789")
        assert self.panel.key_field is not None
        token = self.panel.key_field[1]
        self.assertFalse(token.get_visibility())
        token.set_text("fictional-token")
        with patch(
            "gramps.gen.utils.recordsearch._request_json",
            return_value={
                "id": "profile-123456789",
                "public": True,
                "is_alive": False,
                "name": "Fictionalzz Example",
                "profile_url": "https://www.geni.com/people/Fictionalzz/123456789",
            },
        ) as request:
            self.panel.search.clicked()
            request.assert_not_called()
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            request.assert_called_once()
            assert self.panel.page is not None
            self.assertEqual(self.panel.page.hits[0].record.provider, "Geni")
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            self.panel.all_results.set_active(True)
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            self.assertEqual(self.state.db.get_number_of_citations(), 1)
            self.panel.method.set_active_id("archives")
            self.assertFalse(token.get_text())
            self.assertIsNone(self.panel.page)

    def test_archive_place_filters_reset_permission_and_scope(self) -> None:
        """Filter changes require fresh consent and cannot follow a service switch."""
        self.panel.method.set_active_id("archives")
        self.panel.entries["terms"].set_text("Fictionalzz")
        for field in ("event_place", "birth_place", "record_role"):
            self.panel.consent.set_active(True)
            self.panel.entries[field].set_text("Fictionalzz")
            self.assertFalse(self.panel.consent.get_active())
        self.panel.method.set_active_id("transcriptions")
        self.assertEqual(set(self.panel.entries), {"terms", "year_start", "year_end"})
        self.assertFalse(any(entry.get_text() for entry in self.panel.entries.values()))

    def test_archive_event_forms_do_not_inherit_a_partner(self) -> None:
        """Require both marriage names, then retire them before any other search."""
        directory = ServiceDirectory(
            self.state, self.ui, self.panel.method.set_active_id
        )
        self.addCleanup(directory.destroy)
        directory.choice.set_active_id("Open Archives / Open Archieven")
        with patch(
            "gramps.gui.recordsearch.search_records", return_value=self.page
        ) as request:
            action(directory, "Find marriage records").clicked()
            self.panel.entries["terms"].set_text("Fictional first")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            request.assert_not_called()
            self.panel.entries["second_name"].set_text("Fictional second")
            self.assertFalse(self.panel.consent.get_active())
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.assertEqual(
                request.call_args.args[0],
                SearchQuery(
                    "archive_marriages",
                    "Fictional first",
                    second_name="Fictional second",
                ),
            )
            self.assertIsNotNone(action(self.panel, "Load participants"))
            for label, method in (
                ("Find birth records", "archive_births"),
                ("Find death records", "archive_deaths"),
            ):
                action(directory, label).clicked()
                self.assertEqual(self.panel.method.get_active_id(), method)
                self.assertFalse(self.panel.consent.get_active())
                self.assertNotIn("second_name", self.panel.entries)
                self.assertEqual(
                    "event_province" in self.panel.entries, method == "archive_births"
                )
                self.assertFalse(
                    any(entry.get_text() for entry in self.panel.entries.values())
                )
            request.assert_called_once()

    def test_archive_sort_and_exclusion_require_current_selection(self) -> None:
        """Reset exclusion after a selection change and use signed sort codes."""
        self.panel.method.set_active_id("archives")
        order, exclude = self.panel.archive_order, self.panel.exclude_archive
        if order is None or exclude is None:
            self.fail("Missing archive controls")
        self.assertFalse(exclude.get_sensitive())
        self.assertTrue(order.set_active_id("-4"))
        self.assertEqual(order.get_active_text(), "Date · latest first")
        with (
            patch(
                "gramps.gen.utils.recordsearch._request_json",
                return_value=[{"archive_code": "zz", "name": "Test"}],
            ),
            patch(
                "gramps.gui.recordsearch.search_records", return_value=self.page
            ) as request,
        ):
            action(self.panel, "Load archives").clicked()
            self.wait()
            choice = self.panel.archive_filters[ArchiveDirectory.ARCHIVES].choice
            choice.set_active_id("zz")
            self.assertTrue(exclude.get_sensitive())
            self.panel.entries["terms"].set_text("Fictionalzz")
            self.panel.entries["country_code"].set_text("NL")
            self.panel.consent.set_active(True)
            exclude.set_active(True)
            self.assertFalse(self.panel.consent.get_active())
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.assertEqual(
                request.call_args.args[0],
                SearchQuery(
                    "archives",
                    "Fictionalzz",
                    country_code="NL",
                    archive_code="zz",
                    archive_sort="-4",
                    exclude_archive=True,
                ),
            )
            choice.set_active_id("")
            self.assertFalse(exclude.get_active() or exclude.get_sensitive())
            self.assertFalse(self.panel.consent.get_active())
            self.assertIsNone(self.panel.page)

    def test_public_directories_do_not_send_or_inherit_person_fields(self) -> None:
        """Load both lists separately, filter locally and consent to one search."""
        self.panel.method.set_active_id("archives")
        self.panel.entries["terms"].set_text("Searchonly Fictionalzz")
        with (
            patch("gramps.gen.utils.recordsearch._request_json") as metadata,
            patch(
                "gramps.gui.recordsearch.search_records", return_value=self.page
            ) as search,
        ):
            for directory, caption, row, code in (
                (
                    ArchiveDirectory.ARCHIVES,
                    "Load archives",
                    {"archive_code": "zz", "name": "Imaginary"},
                    "zz",
                ),
                (
                    ArchiveDirectory.SOURCES,
                    "Load source types",
                    {"sourcetype": "Register", "sourcetypeenglish": "Examples"},
                    "Register",
                ),
            ):
                self.panel.consent.set_active(True)
                metadata.return_value = [row]
                load_button = action(self.panel, caption)
                load_button.clicked()
                self.wait()
                self.assertFalse(self.panel.consent.get_active())
                self.assertEqual(metadata.call_args.args[:2], (directory.value, []))
                control = self.panel.archive_filters[directory]
                self.panel.consent.set_active(True)
                self.assertTrue(control.choice.set_active_id(code))
                self.assertFalse(self.panel.consent.get_active())
                local = next(
                    child
                    for child in descendants(control)
                    if isinstance(child, Gtk.SearchEntry)
                )
                local.set_text("not in this directory")
                self.assertEqual(control.choice.get_active_id(), code)
                load_button.clicked()
            self.assertEqual(metadata.call_count, 2)
            self.panel.consent.set_active(True)
            if self.panel.archive_order is None:
                self.fail("Open Archives did not offer result ordering")
            self.panel.archive_order.set_active_id("5")
            self.assertFalse(self.panel.consent.get_active())
            search.assert_not_called()
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            search.assert_called_once()
            self.assertEqual(
                search.call_args.args[0],
                SearchQuery(
                    "archives",
                    "Searchonly Fictionalzz",
                    archive_code="zz",
                    source_type="Register",
                    archive_sort="5",
                ),
            )
            self.panel.method.set_active_id("match")
            self.assertFalse(self.panel.archive_filters)
            self.assertIsNone(self.panel.archive_order)

    def test_missing_archive_filter_does_not_broaden_a_search(self) -> None:
        """A missing selection is not permission to search every archive."""
        self.panel.method.set_active_id("archives")
        self.panel.entries["terms"].set_text("Examplezz Fictionalzz")
        with (
            patch(
                "gramps.gen.utils.recordsearch._request_json",
                return_value=[{"archive_code": "zz", "name": "Fictional"}],
            ),
            patch(
                "gramps.gui.recordsearch.search_records", return_value=self.page
            ) as search,
        ):
            action(self.panel, "Load archives").clicked()
            self.wait()
            control = self.panel.archive_filters[ArchiveDirectory.ARCHIVES]
            self.assertTrue(control.choice.set_active_id("zz"))
            self.panel.consent.set_active(True)
            control.choice.set_active(-1)
            self.assertFalse(self.panel.consent.get_active())
            entry = next(
                child
                for child in descendants(control)
                if isinstance(child, Gtk.SearchEntry)
            )
            entry.set_text("Fictional")
            self.assertIsNone(control.choice.get_active_id())
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            search.assert_not_called()
            self.assertIn("filter", self.panel.status.get_text())
            self.assertTrue(control.choice.set_active_id(""))
            self.assertFalse(self.panel.consent.get_active())
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            search.assert_called_once()
            self.assertNotIn("archive_code", search.call_args.args[0].parameters())

    def test_directory_cancel_and_late_reply_after_service_switch(self) -> None:
        """A late directory must not populate the next service or enable search."""
        self.panel.method.set_active_id("archives")
        with patch("gramps.gen.utils.recordsearch._request_json", return_value=[]):
            action(self.panel, "Load archives").clicked()
            token = self.panel.token
            if token is None:
                self.fail("Directory request did not start")
            self.panel.cancel.clicked()
            self.assertTrue(token.is_set())
            self.panel.method.set_active_id("wiki")
            self.panel.finish(token, ArchiveDirectory.ARCHIVES.load(Event()), "")
            self.assertFalse(
                self.panel.archive_filters or self.panel.search.get_sensitive()
            )

    def test_record_lookup_has_one_consent_and_no_repeat_request(self) -> None:
        """Open an exact document from Services and compare individual roles."""
        directory = ServiceDirectory(
            self.state, self.ui, self.panel.method.set_active_id
        )
        self.addCleanup(directory.destroy)
        directory.choice.set_active_id("Open Archives / Open Archieven")
        action(directory, "Look up a record").clicked()
        self.assertEqual(self.panel.method.get_active_id(), "archive_record")
        self.panel.entries["terms"].set_text(
            "https://www.openarchieven.nl/zz:example-1/en"
        )
        with patch(
            "gramps.gen.utils.recordsearch._request_json",
            return_value=archive_document(),
        ) as send:
            self.panel.search.clicked()
            send.assert_not_called()
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.panel.all_results.set_active(True)
            self.assertEqual(len(self.panel.rows), 2)
            buttons = {
                item.get_label()
                for item in descendants(self.panel)
                if isinstance(item, Gtk.Button)
            }
            self.assertNotIn("Load participants", buttons)
            self.assertNotIn("Back to listings", buttons)
            self.assertEqual(self.database.get_number_of_citations(), 0)
            send.assert_called_once()

    def test_busy_chart_delivers_completed_search_and_file(self) -> None:
        """A persistent high-idle redraw must not starve either one-shot reply."""
        branch = BranchFile()
        self.addCleanup(branch.destroy)
        context = GLib.MainContext.default()
        with (
            TemporaryDirectory() as folder,
            patch(
                "gramps.gui.recordsearch.search_records", return_value=self.page
            ) as send,
        ):
            path = Path(folder, "fictional.ged")
            path.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @I@ INDI\n"
                "1 NAME River /Fictionalzz/\n1 DEAT\n2 DATE 1890\n0 TRLR\n",
                encoding="utf-8",
            )
            source = GLib.idle_add(lambda: True, priority=GLib.PRIORITY_HIGH_IDLE)
            try:
                self.submit()
                branch.start(path)
                deadline = monotonic() + 5
                while (self.panel.token or branch.token) and monotonic() < deadline:
                    context.iteration(False)
                    sleep(0.002)
                send.assert_called_once()
                self.assertIs(self.panel.page, self.page)
                self.assertIsNotNone(branch.index)
            finally:
                GLib.source_remove(source)

    def test_chart_gedcom_scan_and_review_without_network(self) -> None:
        """Review a parent without changing the starting person or trusting a stale file."""
        from gramps.plugins.view.familyworkspace import FamilyWorkspaceView

        for setting, value in (("hints.mode", "standard"), ("hints.relatives", True)):
            self.addCleanup(config.set, setting, config.get(setting))
            config.set(setting, value)
        parent = Person()
        parent.get_primary_name().set_first_name("River Fictionalzz")
        link = Url()
        link.set_path("https://example.invalid/fictional")
        parent.add_url(link)
        family = Family()
        child = ChildRef()
        child.ref = self.person.handle
        family.add_child_ref(child)
        with DbTxn("Fictional branch", self.database) as transaction:
            death = LifeEvent()
            death.set_type(EventType(EventType.DEATH))
            recorded = Date()
            recorded.set_yr_mon_day(1888, 1, 2)
            death.set_date_object(recorded)
            self.database.add_event(death, transaction)
            reference = EventRef()
            reference.set_reference_handle(death.handle)
            parent.set_death_ref(reference)
            self.database.add_person(parent, transaction)
            family.set_father_handle(parent.handle)
            self.database.add_family(family, transaction)
            parent.add_family_handle(family.handle)
            self.person.add_parent_family_handle(family.handle)
            self.database.commit_person(parent, transaction)
            self.database.commit_person(self.person, transaction)
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.state
        chart.uistate = self.ui
        chart.nav_group = 0
        self.ui.viewmanager.get_views.return_value = []
        widget = chart.build_widget()
        self.addCleanup(widget.destroy)
        chart.goto_handle(self.person.handle)
        widget.show_all()
        chart.find_scope.set_active_id("links")
        self.assertEqual(chart.matches, [parent.handle])
        chart.find_scope.set_active_id("leads")
        self.assertFalse(chart.matches)
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gui.recordsearch.search_records") as send,
        ):
            path = Path(folder, "fictional.ged")
            path.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @I9@ INDI\n1 NAME River /Fictionalzz/\n"
                "1 DEAT\n2 DATE 1888\n0 @I10@ INDI\n1 NAME River /Fictionalzz/\n"
                "1 DEAT\n2 DATE 1870\n1 FAMS @F@\n"
                "0 @C@ INDI\n1 NAME Local-only /Fictionalzz/\n1 FAMC @F@\n1 DEAT\n2 DATE 1930\n"
                "0 @F@ FAM\n1 WIFE @I10@\n1 CHIL @C@\n0 TRLR\n",
                encoding="utf-8",
            )
            chart.branch_file.start(path)
            deadline = monotonic() + 5
            while chart.branch_file.token and monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                sleep(0.002)
            self.assertIsNotNone(chart.branch_file.index)
            self.assertEqual(chart.find_scope.get_active_id(), "file")
            self.assertCountEqual(chart.matches, [self.person.handle, parent.handle])
            chart.find_scope.set_active_id("year")
            self.assertEqual(chart.matches, [parent.handle])
            self.assertIn(
                "shared year",
                chart.person_cards[parent.handle].get_accessible().get_name(),
            )
            self.assertIn(
                "GEDCOM name match",
                chart.person_cards[parent.handle].get_accessible().get_name(),
            )
            chart.find_branch.set_text("No such name")
            self.assertFalse(chart.next_match.get_sensitive())
            chart.find_branch.set_text("")
            chart.layout_choice.set_active_id("list")
            self.assertIn(
                "GEDCOM name match", chart.list_cards[parent.handle].get_label()
            )
            chart.next_match.clicked()
            self.assertEqual(chart.anchor, self.person.handle)
            self.assertEqual(chart.selected_handle, parent.handle)
            self.panel = next(
                item
                for item in descendants(chart.inspector)
                if isinstance(item, RecordSearch)
            )
            self.assertTrue(self.panel.file_action.get_visible())
            self.assertTrue(self.panel.year_action.get_visible())
            self.panel.year_action.clicked()
            self.wait()
            assert self.panel.review is not None and self.panel.page is not None
            self.assertEqual(self.panel.review.handle, parent.handle)
            self.assertEqual(self.panel.page.total, 1)
            self.assertIn("Other facts may conflict", self.panel.status.get_text())
            filtered = self.panel.page.hits[0].record
            self.assertTrue(self.panel.family_action.get_visible())
            self.panel.family_action.clicked()
            self.wait()
            assert self.panel.page is not None
            self.assertEqual(self.panel.page.total, 1)
            self.assertIn("Shared relative name and role", self.panel.status.get_text())
            self.assertEqual(self.panel.page.hits[0].title, "@I10@")
            config.set("hints.relatives", False)
            self.panel.family_action.clicked()
            self.assertIsNone(self.panel.page)
            self.assertIn("screening is off", self.panel.status.get_text())
            self.panel.file_action.clicked()
            self.wait()
            assert self.panel.page is not None
            self.assertEqual(self.panel.page.total, 2)
            self.assertEqual(filtered, self.panel.page.hits[0].record)
            self.assertFalse(self.panel.consent.get_active())
            path.write_text("0 HEAD\n0 TRLR\n", encoding="utf-8")
            self.panel.file_action.clicked()
            self.wait()
            self.assertIsNone(self.panel.page)
            self.assertIsNone(chart.branch_file.index)
            self.assertFalse(chart.file_matches)
            self.assertFalse(chart.year_matches)
            self.assertFalse(self.panel.year_action.get_visible())
            self.assertFalse(self.panel.family_action.get_visible())
            self.assertIn("changed", chart.branch_file.status.get_text())
            chart.branch_file.start(path)
            pending = chart.branch_file.token
            assert pending is not None
            chart.goto_handle(parent.handle)
            self.assertTrue(pending.is_set())
            chart.branch_file.finish(pending, None, "late result")
            self.assertFalse(chart.branch_file.status.get_visible())
            self.assertIsNone(chart.branch_file.index)
            send.assert_not_called()
            self.assertEqual(self.database.get_number_of_citations(), 0)

    def test_chart_review_follows_the_inspected_person_not_the_active_person(
        self,
    ) -> None:
        """Defer locally, display a chart badge and cite only the inspected person."""
        from gramps.plugins.view.familyworkspace import FamilyWorkspaceView

        relative = Person()
        relative.get_primary_name().set_first_name("Chartonly Fictionalzz")
        with DbTxn("Fictional relative", self.database) as transaction:
            self.database.add_person(relative, transaction)
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.state
        chart.uistate = self.ui
        chart.nav_group = 0
        self.ui.viewmanager.get_views.return_value = []
        widget = chart.build_widget()
        self.addCleanup(widget.destroy)
        chart.goto_handle(relative.handle)
        chart.inspector_tab = "records"
        chart.cb_person_link(None, relative.handle)
        self.panel = next(
            child
            for child in descendants(chart.inspector)
            if isinstance(child, RecordSearch)
        )
        self.assertEqual(self.panel.scope(), (self.database, relative.handle))
        self.assertEqual(self.panel.method.get_active_id(), "match")
        self.assertFalse(self.panel.entries["terms"].get_text())
        self.assertFalse(self.panel.consent.get_active())

        def receive_badges() -> None:
            """Let the local journal read finish on the GTK thread."""
            deadline = monotonic() + 5
            while chart.catalogue_page is not None and monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                sleep(0.002)
            self.assertIsNone(chart.catalogue_page)

        with patch(
            "gramps.gui.recordsearch.search_records", return_value=self.page
        ) as send:
            self.submit()
            self.wait()
            self.assertNotIn("Chartonly", repr(send.call_args))
            expand = next(
                child
                for child in descendants(chart.inspector)
                if isinstance(child, Gtk.ToggleButton)
                and child.get_tooltip_text() == "Expand person details"
            )
            expand.clicked()
            self.assertFalse(chart.chart_stack.get_visible())
            self.assertIs(self.panel.page, self.page)
            expand.clicked()
            self.assertTrue(chart.chart_stack.get_visible())
            action(self.panel, "Defer").clicked()
            receive_badges()
            self.assertIn("Deferred record review", chart.research_labels(relative))
            self.assertFalse(chart.research_labels(self.person))
            action(self.panel, "Reopen").clicked()
            receive_badges()
            self.assertFalse(chart.research_labels(relative))
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            saved = self.database.get_person_from_handle(relative.handle)
            untouched = self.database.get_person_from_handle(self.person.handle)
            self.assertEqual(len(saved.get_citation_list()), 1)
            self.assertFalse(untouched.get_citation_list())
            self.database.undo()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            send.assert_called_once()
        self.panel.method.set_active_id("geni")
        field = self.panel.key_field
        assert field is not None
        field[1].set_text("fictional-token")
        self.panel.consent.set_active(True)
        with (
            patch("gramps.gui.recordsearch.Thread"),
            patch("gramps.gui.recordsearch._WORKERS"),
        ):
            self.panel.entries["terms"].set_text("123")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            pending = self.panel.token
            assert pending is not None
            expand.clicked()
            chart.close_inspector()
            self.assertTrue(chart.chart_stack.get_visible())
            self.assertTrue(self.panel.closed)
            self.assertTrue(pending.is_set())
            self.panel.finish(pending, self.page, "")
            self.assertFalse(self.panel.rows)
            self.assertFalse(field[1].get_text())

    def test_worker_review_decisions_and_undo(self) -> None:
        """Review and reopen locally without retransmission or implicit identity."""
        received = []

        def receive(query: SearchQuery, offset: int, cancelled: Event) -> SearchPage:
            """Capture the worker's bounded input without accessing the tree."""
            received.append((get_ident(), query, offset))
            return self.page

        with patch(
            "gramps.gui.recordsearch.search_records", side_effect=receive
        ) as request:
            self.panel.cb_search(self.panel.search, 0)
            request.assert_not_called()
            self.submit()
            self.wait()
            self.assertNotEqual(received[0][0], get_ident())
            self.assertEqual(
                received[0][1:],
                (SearchQuery("match", "Searchonly Fictionalzz", birth="1801"), 0),
            )
            self.assertNotIn("Local-only", repr(received))
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            self.assertLessEqual(self.panel.get_preferred_width()[0], 360)
            action(self.panel, "Reject").clicked()
            self.assertFalse(self.panel.rows)
            self.panel.all_results.set_active(True)
            self.assertEqual(self.panel.rows[0][2], "rejected")
            action(self.panel, "Reopen").clicked()
            action(self.panel, "I reviewed this source").clicked()
            accept = action(self.panel, "Add private citation")
            self.assertTrue(accept.get_sensitive())
            accept.clicked()
            self.assertEqual(self.state.db.get_number_of_citations(), 1)
            self.assertFalse(self.panel.consent.get_active())
            self.database.undo()
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            request.assert_called_once()

    def comparison_page(self) -> Gtk.ComboBoxText:
        """Display four synthetic catalogue entries without calling a service."""
        records = [
            {
                "uri": f"https://www.openarchieven.nl/zz:item-{number}",
                "archive": f"Archive {number}",
            }
            for number in range(1, 5)
        ]
        page = parse_page(
            "match", {"response": {"number_found": len(records), "docs": records}}
        )
        with patch(
            "gramps.gui.recordsearch.search_records", return_value=page
        ) as request:
            self.submit()
            self.wait()
            request.assert_called_once()
        return next(
            child
            for child in descendants(self.panel.results)
            if isinstance(child, Gtk.ComboBoxText)
        )

    def test_result_navigation_and_filter_keep_the_original_identity(self) -> None:
        """No network, hidden citation actions or renumbering when filtering a page."""
        choice = self.comparison_page()
        with patch("gramps.gui.recordsearch.search_records") as request:
            previous = action(self.panel.results, "Previous result")
            following = action(self.panel.results, "Next result")
            self.assertFalse(previous.get_sensitive())
            following.clicked()
            self.assertEqual(
                self.panel.selection, self.panel.rows[1][0].record.identifier
            )
            previous.clicked()
            action(self.panel, "Select for comparison").clicked()
            entry = next(
                child
                for child in descendants(self.panel.results)
                if isinstance(child, Gtk.SearchEntry)
            )
            entry.set_text("item-4")
            self.assertFalse(self.panel.selected)
            self.assertEqual(choice.get_active(), 0)
            self.assertEqual(
                self.panel.selection, self.panel.rows[3][0].record.identifier
            )
            self.assertFalse(previous.get_sensitive() or following.get_sensitive())
            action(self.panel, "Select for comparison").clicked()
            self.assertEqual(
                self.panel.selected, {self.panel.rows[3][0].record.identifier}
            )
            entry.set_text("not a result")
            self.assertFalse(self.panel.selection or self.panel.selected)
            self.assertFalse(choice.get_sensitive() or self.panel.detail.get_children())
            entry.set_text("")
            self.assertTrue(choice.get_sensitive() and following.get_sensitive())
            self.assertEqual(choice.get_active(), 0)
            request.assert_not_called()

    def test_already_cited_results_are_comparable_but_not_added_twice(self) -> None:
        """Revisiting a listing distinguishes saved evidence from a decision."""
        self.comparison_page()
        action(self.panel, "I reviewed this source").clicked()
        action(self.panel, "Add private citation").clicked()
        choice = self.comparison_page()
        with patch("gramps.gui.recordsearch.search_records") as network:
            self.assertIn("Already cited", choice.get_active_text() or "")
            with self.assertRaises(StopIteration):
                action(self.panel, "Add private citation")
            action(self.panel, "Select for comparison").clicked()
            choice.set_active(1)
            action(self.panel, "Select for comparison").clicked()
            self.assertEqual(len(self.panel.selected), 2)
            with self.assertRaises(StopIteration):
                action(self.panel, "Add selected private citations")
            action(self.panel, "I reviewed this source").clicked()
            old = action(self.panel, "Add private citation")
            hide = action(self.panel, "Hide records already cited for this person")
            hide.clicked()
            old.clicked()
            self.assertEqual(len(choice.get_model()), 3)
            self.assertEqual(choice.get_active_id(), "1")
            self.assertFalse(self.panel.selected)
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            self.assertEqual(self.database.get_number_of_citations(), 1)
            action(self.panel, "Defer").clicked()
            choice = self.result_controls()[1]
            self.assertEqual(len(choice.get_model()), 3)
            action(self.panel, "Hide records already cited for this person").clicked()
            self.assertEqual(len(choice.get_model()), 4)
            network.assert_not_called()
        self.database.undo()
        choice = self.comparison_page()
        self.assertEqual(choice.get_active_text(), "1. Archive 1")
        self.assertFalse(action(self.panel, "Add private citation").get_sensitive())

    def result_controls(self) -> tuple[Gtk.SearchEntry, Gtk.ComboBoxText]:
        """Read the current local filter and result list after a page redraw."""
        children = list(descendants(self.panel.results))
        return (
            next(child for child in children if isinstance(child, Gtk.SearchEntry)),
            next(child for child in children if isinstance(child, Gtk.ComboBoxText)),
        )

    def test_decision_keeps_local_filter_and_keyboard_position(self) -> None:
        """A new decision must neither broaden the list nor transfer approval."""
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.add(self.panel)
        window.show_all()
        self.comparison_page()
        with patch("gramps.gui.recordsearch.search_records") as network:
            search, choice = self.result_controls()
            search.set_text("item-3")
            selected = self.panel.selection
            action(self.panel, "Select for comparison").clicked()
            action(self.panel, "I reviewed this source").clicked()
            old = action(self.panel, "Add private citation")
            defer = action(self.panel, "Defer")
            defer.grab_focus()
            defer.clicked()
            old.clicked()
            search, choice = self.result_controls()
            self.assertEqual(search.get_text(), "item-3")
            self.assertEqual(len(choice.get_model()), 1)
            self.assertEqual(self.panel.selection, selected)
            self.assertFalse(self.panel.selected)
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            self.assertEqual(self.database.get_number_of_citations(), 0)
            focus = window.get_focus()
            self.assertIsNotNone(focus)
            assert focus is not None
            self.assertTrue(focus is choice or focus.is_ancestor(choice))
            self.assertIn("Local decision saved", self.panel.status.get_text())
            self.assertIn("Found:", self.panel.status.get_text())
            action(self.panel, "Clear page filters").clicked()
            search, choice = self.result_controls()
            self.assertEqual(search.get_text(), "")
            self.assertEqual(len(choice.get_model()), 4)
            self.assertEqual(self.panel.selection, selected)
            network.assert_not_called()

    def scrolled_results(self) -> tuple[Gtk.OffscreenWindow, Gtk.ScrolledWindow]:
        """Place the result controls below the visible search fields."""
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.set_default_size(320, 340)
        scroll = Gtk.ScrolledWindow()
        self.panel.set_margin_top(36)
        self.panel.set_margin_bottom(36)
        scroll.add(self.panel)
        window.add(scroll)
        window.show_all()
        self.comparison_page()
        action(self.panel, "New or reopened results only").clicked()
        self.result_controls()[0].set_text("item-3")
        window.check_resize()
        return window, scroll

    def test_keyboard_review_reveals_rebuilt_controls(self) -> None:
        """The focused result or reset action must be within the viewport."""
        window, scroll = self.scrolled_results()
        viewport = scroll.get_child()
        assert isinstance(viewport, Gtk.Viewport)
        for decision in ("Defer", "Clear page filters"):
            button = action(self.panel, decision)
            button.grab_focus()
            button.clicked()
            target: Gtk.Widget = (
                action(self.panel, "Clear page filters")
                if decision == "Defer"
                else self.result_controls()[1]
            )
            deadline = monotonic() + 3
            while monotonic() < deadline:
                if not GLib.MainContext.default().iteration(False):
                    sleep(0.001)
                height = target.get_allocated_height()
                coordinates = target.translate_coordinates(viewport, 0, 0)
                if (
                    height >= 44
                    and coordinates is not None
                    and coordinates[1] >= 0
                    and coordinates[1] + height <= viewport.get_allocated_height()
                ):
                    break
            else:
                self.fail(
                    f"Focus outside viewport after {decision}: {coordinates}, "
                    f"height {height}, viewport {viewport.get_allocated_height()}"
                )
            focused = window.get_focus()
            assert focused is not None
            self.assertTrue(focused is target or focused.is_ancestor(target))

    def test_review_reveal_respects_a_later_focus_change(self) -> None:
        """A late layout pass cannot pull the user away from the search form."""
        window, scroll = self.scrolled_results()
        button = action(self.panel, "Defer")
        button.grab_focus()
        button.clicked()
        self.panel.method.grab_focus()
        scroll.get_vadjustment().set_value(0)
        deadline = monotonic() + 0.25
        while monotonic() < deadline:
            if not GLib.MainContext.default().iteration(False):
                sleep(0.001)
        focused = window.get_focus()
        assert focused is not None
        self.assertTrue(
            focused is self.panel.method or focused.is_ancestor(self.panel.method)
        )
        self.assertEqual(scroll.get_vadjustment().get_value(), 0)

    def test_new_results_queue_advances_and_can_be_reopened(self) -> None:
        """Keep the next visible result and expose a keyboard exit at the end."""
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.add(self.panel)
        window.show_all()
        choice = self.comparison_page()
        with patch("gramps.gui.recordsearch.search_records") as network:
            action(self.panel, "New or reopened results only").clicked()
            choice.set_active(1)
            for decision, expected in (
                ("Defer", "3. Archive 3"),
                ("Reject", "Archive 4"),
                ("Ignore", "Archive 1"),
            ):
                action(self.panel, decision).clicked()
                self.assertIn(
                    expected, self.result_controls()[1].get_active_text() or ""
                )
            last = action(self.panel, "Defer")
            last.grab_focus()
            last.clicked()
            self.assertFalse(self.panel.selection or self.panel.detail.get_children())
            clear = action(self.panel, "Clear page filters")
            self.assertIs(window.get_focus(), clear)
            clear.clicked()
            self.assertEqual(len(self.result_controls()[1].get_model()), 2)
            action(self.panel, "Reopen").clicked()
            action(self.panel, "New or reopened results only").clicked()
            self.panel.all_results.set_active(True)
            self.assertEqual(len(self.result_controls()[1].get_model()), 1)
            self.panel.consent.set_active(False)
            self.assertFalse(self.panel.results.get_children())
            network.assert_not_called()
        self.assertEqual(len(self.comparison_page().get_model()), 2)

    def test_follow_up_restores_only_the_parent_page_filters(self) -> None:
        """Do not send a local term to an archive or apply it to participants."""
        self.comparison_page()
        people = parse_participants(
            "zz:item-3",
            {
                "Source": {"RecordIdentifier": "item-3"},
                "Person": {
                    "@pid": "P1",
                    "PersonName": {"PersonNameFirstName": "Another Fictionalzz"},
                },
            },
        )
        with (
            patch("gramps.gui.recordsearch.search_records") as search,
            patch(
                "gramps.gui.recordsearch.load_participants", return_value=people
            ) as load,
        ):
            self.result_controls()[0].set_text("item-3")
            selected = self.panel.selection
            action(self.panel, "Load participants").clicked()
            self.wait()
            self.assertEqual(self.result_controls()[0].get_text(), "")
            self.assertEqual(load.call_args.args[0], "zz:item-3")
            action(self.panel, "Back to listings").clicked()
            entry, choice = self.result_controls()
            self.assertEqual(entry.get_text(), "item-3")
            self.assertEqual(len(choice.get_model()), 1)
            self.assertEqual(self.panel.selection, selected)
            load.assert_called_once()
            search.assert_not_called()

    def test_saved_decision_survives_a_failed_refresh(self) -> None:
        """A successful write remains a success if refreshing the page fails."""
        self.comparison_page()
        review = self.panel.review
        assert review is not None
        hit = self.panel.rows[0][0]
        notify = Mock()
        self.panel.on_decision = notify
        with patch.object(self.panel, "render", side_effect=RuntimeError("Fictional")):
            action(self.panel, "Defer").clicked()
        notify.assert_called_once_with()
        self.assertEqual(review.decision(hit), "deferred")
        self.assertIn("Local decision saved", self.panel.status.get_text())
        self.assertIn("refresh", self.panel.status.get_text())
        self.assertNotIn("Fictional", self.panel.status.get_text())
        self.assertFalse(self.panel.page or self.panel.detail.get_children())

    def test_failed_decision_retires_existing_approval(self) -> None:
        """An unreadable journal cannot leave a previously approved write active."""
        self.comparison_page()
        notify = Mock()
        self.panel.on_decision = notify
        action(self.panel, "I reviewed this source").clicked()
        old = action(self.panel, "Add private citation")
        with patch.object(
            self.history, "record_action", side_effect=OSError("Fictional")
        ):
            action(self.panel, "Reject").clicked()
        old.clicked()
        notify.assert_not_called()
        self.assertIn("Could not save", self.panel.status.get_text())
        self.assertNotIn("Fictional", self.panel.status.get_text())
        self.assertFalse(self.panel.page or self.panel.consent.get_active())
        self.assertEqual(self.database.get_number_of_citations(), 0)

    def test_chart_notification_cannot_reuse_a_previous_approval(self) -> None:
        """Retire the old page before notifying other windows about a saved action."""
        self.comparison_page()
        action(self.panel, "I reviewed this source").clicked()
        self.panel.on_decision = action(self.panel, "Add private citation").clicked
        action(self.panel, "Defer").clicked()
        self.assertEqual(self.database.get_number_of_citations(), 0)
        self.assertEqual(self.panel.rows[0][2], "deferred")
        self.assertFalse(action(self.panel, "Add private citation").get_sensitive())

    def test_citation_lookup_failure_keeps_comparison_without_save(self) -> None:
        """An incomplete read must not enable single or grouped attachments."""
        self.comparison_page()
        action(self.panel, "I reviewed this source").clicked()
        action(self.panel, "Add private citation").clicked()
        with patch.object(
            self.database,
            "get_citation_from_handle",
            side_effect=OSError("Fictional error"),
        ):
            choice = self.comparison_page()
        self.assertIn(
            "Could not check existing citations", self.panel.status.get_text()
        )
        self.assertNotIn("Fictional error", self.panel.status.get_text())
        action(self.panel, "Select for comparison").clicked()
        choice.set_active(1)
        action(self.panel, "Select for comparison").clicked()
        for label in (
            "Add selected private citations",
            "Add private citation",
            "I reviewed this source",
        ):
            with self.assertRaises(StopIteration):
                action(self.panel, label)
        self.assertEqual(self.database.get_number_of_citations(), 1)

    def test_compare_only_reviewed_results_in_one_transaction(self) -> None:
        """Changing the selection withdraws approval; no extra request is needed."""
        choice = self.comparison_page()
        with patch("gramps.gui.recordsearch.search_records") as network:
            action(self.panel, "Select for comparison").clicked()
            choice.set_active(1)
            action(self.panel, "Select for comparison").clicked()
            action(self.panel, "I reviewed result 1").clicked()
            self.assertFalse(
                action(self.panel, "Add selected private citations").get_sensitive()
            )
            action(self.panel, "I reviewed result 2").clicked()
            old = action(self.panel, "Add selected private citations")
            self.assertTrue(old.get_sensitive())
            choice.set_active(2)
            action(self.panel, "Select for comparison").clicked()
            self.assertFalse(
                action(self.panel, "Add selected private citations").get_sensitive()
            )
            old.clicked()
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            choice.set_active(3)
            self.assertFalse(
                action(self.panel, "Select for comparison").get_sensitive()
            )
            choice.set_active(1)
            action(self.panel, "Select for comparison").clicked()
            self.assertLessEqual(self.panel.get_preferred_width()[0], 360)
            for number in (1, 3):
                action(self.panel, f"I reviewed result {number}").clicked()
            action(self.panel, "Add selected private citations").clicked()
            network.assert_not_called()
        person = self.database.get_person_from_handle(self.person.handle)
        self.assertEqual(
            [
                self.database.get_citation_from_handle(handle).get_page()
                for handle in person.get_citation_list()
            ],
            [f"https://www.openarchieven.nl/zz:item-{number}" for number in (1, 3)],
        )
        self.database.undo()
        self.assertEqual(self.state.db.get_number_of_citations(), 0)
        self.assertFalse(self.panel.rows or self.panel.comparison.get_children())

    def test_comparison_clears_on_scope_decision_and_withdrawal(self) -> None:
        """A hidden or retired selection cannot remain poised for attachment."""
        for reason in ("scope", "unmap", "consent", "clear", "reject"):
            with self.subTest(reason=reason):
                choice = self.comparison_page()
                action(self.panel, "Select for comparison").clicked()
                choice.set_active(1)
                action(self.panel, "Select for comparison").clicked()
                if reason == "scope":
                    self.panel.cb_scope()
                elif reason == "reject":
                    action(self.panel, "Reject").clicked()
                elif reason == "unmap":
                    self.panel.cb_unmap(self.panel)
                elif reason == "clear":
                    action(self.panel, "Clear comparison").clicked()
                else:
                    self.panel.consent.set_active(False)
                self.assertFalse(self.panel.comparison.get_children())
                self.assertEqual(self.state.db.get_number_of_sources(), 0)

    def test_comparison_ignores_only_outer_name_spacing(self) -> None:
        """Ignore formatter padding without changing evidence or hiding real conflicts."""
        local = HintRecord(
            "Gramps",
            "local",
            names=(" Robin  ", "\t"),
            facts=(HintFact("birth:place", "Port Example "),),
            relatives=(
                ("father", "Maë Examplezz "),
                ("partner", "Kai  Doe"),
                ("child", "  "),
            ),
        )
        incoming = HintRecord(
            "GEDCOM",
            "remote",
            names=("Robin",),
            facts=(HintFact("birth:place", "Port Example"),),
            relatives=(
                ("parent", " Maë Examplezz"),
                ("spouse", "Kai Doe"),
                ("child", "Lee"),
            ),
        )
        board = comparison_board(local, incoming)
        self.addCleanup(board.destroy)
        action(board, "Show only differences and missing values").clicked()
        board.show_all()
        labels = {
            widget.get_text(): widget
            for widget in descendants(board)
            if isinstance(widget, Gtk.Label)
        }
        self.assertIn("Gramps:  Robin  ", labels)
        self.assertIn("GEDCOM:  Maë Examplezz", labels)
        for caption, visible in (
            ("Names · Same wording", False),
            ("Parents · Same wording", False),
            ("Partners · Different wording", True),
            ("Birth place · Different wording", True),
            ("Children · Only in GEDCOM", True),
        ):
            self.assertIn(caption, labels)
            row = labels[caption].get_parent()
            assert row is not None
            self.assertEqual(row.get_visible(), visible)
        for names in (("robin",), ("Robyn",), ("Robin", "Robin")):
            with self.subTest(names=names):
                board = comparison_board(local, HintRecord("File", "one", names=names))
                self.addCleanup(board.destroy)
                self.assertIn(
                    "Names · Different wording",
                    [
                        widget.get_text()
                        for widget in descendants(board)
                        if isinstance(widget, Gtk.Label)
                    ],
                )

    def test_field_differences_do_not_change_the_source_or_the_decision(self) -> None:
        """Filter only equal text; keep partial, conflicting and empty claims distinct."""
        local = HintRecord(
            "Gramps",
            "local",
            names=("Robin", "R."),
            facts=(HintFact("birth:date", "1801"), HintFact("death:date", "1871")),
        )
        incoming = HintRecord(
            "Example",
            "remote",
            names=("R.", "Robin"),
            facts=(
                HintFact("birth:date", "1 July 1801"),
                HintFact("birth:date", "1802"),
                HintFact("birth:place", "<b>Fictional</b>"),
            ),
        )
        board = comparison_board(local, incoming)
        self.addCleanup(board.destroy)
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.set_size_request(1200, 600)
        window.add(board)
        window.show_all()
        control = action(board, "Show only differences and missing values")
        self.assertTrue(control.get_can_focus())
        labels = {
            widget.get_text(): widget
            for widget in descendants(board)
            if isinstance(widget, Gtk.Label)
        }
        names = labels["Names · Same wording"].get_parent()
        assert names is not None
        self.assertIn("Birth date · Different wording", labels)
        self.assertIn("Birth place · Only in Example", labels)
        self.assertIn("Death date · Only in Gramps", labels)
        self.assertIn("Example: 1 July 1801\n1802", labels)
        place = labels["Example: <b>Fictional</b>"]
        self.assertTrue(place.get_selectable())
        self.assertFalse(place.get_use_markup())
        self.assertIn("Birth place", place.get_accessible().get_name())
        pair = place.get_parent()
        assert isinstance(pair, Gtk.Container)
        first, second = pair.get_children()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            if first.get_allocation().x != second.get_allocation().x:
                break
            sleep(0.005)
        self.assertNotEqual(first.get_allocation().x, second.get_allocation().x)
        self.assertEqual(first.get_allocation().y, second.get_allocation().y)
        control.clicked()
        board.show_all()
        self.assertFalse(names.get_visible())
        card = pair.get_parent()
        assert card is not None
        self.assertTrue(card.get_visible())
        control.clicked()
        self.assertTrue(names.get_visible())
        self.assertEqual(incoming.facts[1].value, "1802")
        self.assertEqual(local.names, ("Robin", "R."))

    def test_comparison_reflows_and_keeps_the_remaining_selection(self) -> None:
        """Retain full controls at large text sizes in either reading direction."""
        screen = Gdk.Screen.get_default()
        assert screen is not None
        style = Gtk.CssProvider()
        style.load_from_data(b"* { font-size: 26px; }")
        Gtk.StyleContext.add_provider_for_screen(
            screen, style, Gtk.STYLE_PROVIDER_PRIORITY_USER
        )
        self.addCleanup(Gtk.StyleContext.remove_provider_for_screen, screen, style)
        choice = self.comparison_page()
        action(self.panel, "Select for comparison").clicked()
        choice.set_active(1)
        action(self.panel, "Select for comparison").clicked()
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            self.panel.comparison.set_direction(direction)
            self.assertLessEqual(self.panel.comparison.get_preferred_width()[0], 320)
            for name in (
                "Clear comparison",
                "I reviewed result 1",
                "Open result 2",
                "Add selected private citations",
            ):
                control = action(self.panel.comparison, name)
                self.assertTrue(control.get_can_focus())
                caption = control.get_child()
                assert isinstance(caption, Gtk.Label)
                self.assertTrue(caption.get_line_wrap())
                self.assertGreaterEqual(
                    control.get_preferred_height_for_width(260)[0], 44
                )
        action(self.panel, "Select for comparison").clicked()
        labels = [
            child.get_text()
            for child in descendants(self.panel.comparison)
            if isinstance(child, Gtk.Label)
        ]
        self.assertIn("Archive 1", labels)
        self.assertNotIn("Archive 2", labels)

    def test_gallica_unavailable_shows_only_local_guidance(self) -> None:
        """Do not offer a search or submit terms when the parser is unsuitable."""
        with (
            patch("gramps.gen.utils.recordsearch.etree", None),
            patch("gramps.gui.recordsearch.search_records") as send,
        ):
            self.panel.method.set_active_id("gallica")
            self.panel.show_all()
            self.assertFalse(self.panel.entries or self.panel.network.get_visible())
            self.assertIn("lxml", self.panel.instructions.get_text())
            link = action(self.panel, "Open Gallica")
            assert isinstance(link, Gtk.LinkButton)
            self.assertEqual(link.get_uri(), "https://gallica.bnf.fr/")
            self.panel.method.set_active_id("archives")
            self.assertTrue(self.panel.network.get_visible())
            self.assertFalse(self.panel.consent.get_active())
            send.assert_not_called()

    def test_gallica_indexes_revoke_consent_and_cite_privately(self) -> None:
        """Do not carry permission, selected evidence or terms across scopes."""
        page = parse_page("gallica", gallica_page())
        with patch("gramps.gui.recordsearch.search_records", return_value=page) as send:
            self.assertTrue(self.panel.method.set_active_id("gallica"))
            self.assertIsNone(self.panel.key_field)
            assert self.panel.search_index is not None
            self.assertEqual(self.panel.search_index.get_active_id(), "gallica")
            self.assertEqual(
                self.panel.search_index.get_accessible().get_name(),
                "Search within Gallica",
            )
            self.assertGreaterEqual(
                self.panel.search_index.get_preferred_height()[0], 44
            )
            self.panel.entries["terms"].set_text("Fictionalzz")
            self.panel.consent.set_active(True)
            self.panel.search_index.set_active_id("dc.title")
            self.assertFalse(self.panel.consent.get_active())
            self.assertFalse(self.panel.search.get_sensitive())
            send.assert_not_called()
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.assertEqual(
                send.call_args.args[0],
                SearchQuery("gallica", "Fictionalzz", index="dc.title"),
            )
            action(self.panel, "I reviewed this source").clicked()
            self.panel.search_index.set_active_id("dc.creator")
            self.assertFalse(self.panel.rows or self.panel.consent.get_active())
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            (citation,) = self.database.iter_citations()
            (source,) = self.database.iter_sources()
            self.assertTrue(citation.get_privacy() and source.get_privacy())
            self.assertEqual(citation.get_page(), page.hits[0].locator)
            self.assertIn("Gallica · BnF", source.get_title())
            self.assertNotIn("Fictionalzz", source.get_title())
            self.assertTrue(self.database.undo())
            self.assertEqual(self.database.get_number_of_sources(), 0)
            self.panel.method.set_active_id("wiki")
            self.assertIsNone(self.panel.search_index)
            self.assertFalse(self.panel.entries["terms"].get_text())
            self.assertEqual(send.call_count, 2)

    def keyboard_window(self) -> Gtk.Window:
        """Give the panel genuine native focus before dispatching GTK key events."""
        window = Gtk.Window(title="Fictional catalogue keyboard test")
        self.addCleanup(window.destroy)
        window.set_skip_taskbar_hint(True)
        window.set_default_size(480, 500)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.panel)
        window.add(scroll)
        style = Gtk.CssProvider()
        style.load_from_data(b"* { font-size: 26px; }")
        screen = window.get_screen()
        Gtk.StyleContext.add_provider_for_screen(
            screen, style, Gtk.STYLE_PROVIDER_PRIORITY_USER
        )
        self.addCleanup(Gtk.StyleContext.remove_provider_for_screen, screen, style)
        self.addCleanup(
            Gtk.Widget.set_default_direction, Gtk.Widget.get_default_direction()
        )
        window.show_all()
        window.present()
        native = window.get_window()
        assert native is not None
        native.focus(Gdk.CURRENT_TIME)
        deadline = monotonic() + 3
        while not window.has_toplevel_focus() and monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            sleep(0.005)
        self.assertTrue(window.has_toplevel_focus())
        return window

    def send_tab(self, window: Gtk.Window, backward: bool) -> None:
        """Route a Tab or Shift+Tab press to the fixture window only."""
        native = window.get_window()
        assert native is not None
        display = window.get_display()
        keyboard = display.get_default_seat().get_keyboard()
        assert keyboard is not None
        keymap = Gdk.Keymap.get_for_display(display)
        found, keys = keymap.get_entries_for_keyval(Gdk.KEY_Tab)
        self.assertTrue(found)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.key.window = native
        event.set_device(keyboard)
        event.key.send_event = True
        event.key.hardware_keycode = keys[0].keycode
        event.key.keyval = Gdk.KEY_ISO_Left_Tab if backward else Gdk.KEY_Tab
        event.key.state = (
            Gdk.ModifierType.SHIFT_MASK if backward else Gdk.ModifierType(0)
        )
        self.assertTrue(window.event(event))

    def test_native_tab_order(self) -> None:
        """Traverse live GTK fields in either direction without empty layout stops."""
        window = self.keyboard_window()
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            Gtk.Widget.set_default_direction(direction)
            for method in (
                "gallica",
                "archives",
                "archive_births",
                "archive_marriages",
                "archive_deaths",
                "transcriptions",
                "transcription_page",
                "ape_records",
                "ape_names",
                "geni",
                "geni_search",
                "genealogy_online",
                "publication_people",
                "gedcom",
                "freebmd",
            ):
                self.panel.method.set_active_id(method)
                controls: list[Gtk.Widget] = [self.panel.method]
                controls.extend(self.panel.entries.values())
                controls.extend(
                    button
                    for button in self.panel.directory_buttons.values()
                    if button.get_sensitive()
                )
                if self.panel.search_index:
                    controls.append(self.panel.search_index)
                if self.panel.archive_order:
                    controls.append(self.panel.archive_order)
                if self.panel.key_field:
                    controls.append(self.panel.key_field[1])
                controls.extend(
                    child
                    for child in descendants(self.panel.access_box)
                    if isinstance(child, Gtk.LinkButton)
                )
                if method in ("genealogy_online", "publication_people"):
                    controls.append(action(self.panel, "List my publications"))
                if method in ("gedcom", "freebmd"):
                    title = (
                        "Choose GEDCOM file"
                        if method == "gedcom"
                        else "Choose results file"
                    )
                    controls.extend(
                        [action(self.panel, title), action(self.panel, "Clear file")]
                    )
                else:
                    self.panel.consent.set_active(True)
                    controls.extend(
                        [
                            self.panel.consent,
                            self.panel.search,
                            action(self.panel, "Clear search"),
                        ]
                    )
                for backward in (False, True):
                    with self.subTest(
                        direction=direction, method=method, backward=backward
                    ):
                        self.panel.method.grab_focus()
                        visited: list[Gtk.Widget] = []
                        for step in range(len(controls) + 1):
                            focus = window.get_focus()
                            assert focus is not None
                            self.assertTrue(focus.has_focus())
                            matches = [
                                control
                                for control in controls
                                if focus is control or focus.is_ancestor(control)
                            ]
                            self.assertEqual(len(matches), 1, type(focus).__name__)
                            control = matches[0]
                            self.assertTrue(control.get_accessible().get_name())
                            if step == len(controls):
                                self.assertIs(control, self.panel.method)
                                break
                            self.assertNotIn(control, visited)
                            visited.append(control)
                            self.send_tab(window, backward)
                        self.assertCountEqual(visited, controls)
                if method in ("genealogy_online", "publication_people"):
                    with self.subTest(direction=direction, picker=method):
                        self.traverse_publication_choice(window)

    def traverse_publication_choice(self, window: Gtk.Window) -> None:
        """Tab between the loaded title and confirmation without permitting a search."""
        assert self.panel.key_field is not None
        self.panel.key_field[1].set_text("fictional-access-token")
        reply = [
            {
                "page": 1,
                "total_pages": 1,
                "count": 1,
                "total_count": 1,
                "publications": [{"id": 115, "title": "Archive Examplezz"}],
            }
        ]
        with patch("gramps.gen.utils.recordsearch._request_json", return_value=reply):
            action(self.panel, "List my publications").clicked()
            self.wait()
        picker = next(
            widget
            for widget in descendants(self.panel.results)
            if isinstance(widget, Gtk.ComboBoxText)
        )
        focus = window.get_focus()
        assert focus is not None
        self.assertTrue(focus is picker or focus.is_ancestor(picker))
        self.assertTrue(picker.set_active_id("115"))
        self.send_tab(window, False)
        self.assertIs(window.get_focus(), action(self.panel, "Use publication ID"))
        self.send_tab(window, True)
        self.assertIs(window.get_focus(), focus)
        self.assertFalse(self.panel.consent.get_active())

    def test_portal_compare_and_cite_references(self) -> None:
        """Never turn a repository reference into a link or update personal facts."""
        body = portal_page("ape_names")
        body["eacSearchResults"].append({**body["eacSearchResults"][0], "id": "zz-102"})
        body["totalResults"] = 2
        page = parse_page("ape_names", body)
        with patch("gramps.gui.recordsearch.search_records", return_value=page) as send:
            self.panel.method.set_active_id("ape_names")
            assert self.panel.key_field is not None
            key = self.panel.key_field[1]
            key.set_text("fictional-key")
            self.panel.entries["terms"].set_text("Synthetic keywords")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            link = action(self.panel, "Open Archives Portal Europe")
            assert isinstance(link, Gtk.LinkButton)
            self.assertEqual(link.get_uri(), "https://www.archivesportaleurope.net/")
            choice = next(
                child
                for child in descendants(self.panel.results)
                if isinstance(child, Gtk.ComboBoxText)
            )
            for index in (0, 1):
                choice.set_active(index)
                action(self.panel, "Select for comparison").clicked()
            links = [
                widget.get_uri()
                for widget in descendants(self.panel)
                if isinstance(widget, Gtk.LinkButton)
            ]
            self.assertTrue(all(link.startswith("https://") for link in links))
            for number in (1, 2):
                action(self.panel, f"I reviewed result {number}").clicked()
            action(self.panel, "Add selected private citations").clicked()
            citations = list(self.database.iter_citations())
            self.assertEqual(
                {item.get_page() for item in citations},
                {"APE EAC-CPF:zz-101", "APE EAC-CPF:zz-102"},
            )
            self.assertTrue(all(item.get_privacy() for item in citations))
            for source in self.database.iter_sources():
                self.assertTrue(source.get_privacy())
                self.assertNotIn("fictional-key", source.get_title())
                self.assertNotIn("Synthetic keywords", source.get_title())
            person = self.database.get_person_from_handle(self.person.handle)
            self.assertEqual(
                person.get_primary_name().get_first_name(), "Local-only Fictionalzz"
            )
            self.assertTrue(self.database.undo())
            self.assertEqual(self.database.get_number_of_sources(), 0)
            self.panel.method.set_active_id("ape_records")
            self.assertFalse(key.get_text() or self.panel.consent.get_active())
            self.assertFalse(self.panel.selected)
            send.assert_called_once()

    def test_keyed_search_consent_and_retirement(self) -> None:
        """Keep a single masked key outside the query and reset it on service change."""
        with patch(
            "gramps.gui.recordsearch.search_records",
            return_value=SearchPage((), 0, 0, None),
        ) as search:
            for method in (
                "trove",
                "europeana",
                "nara",
                "dpla",
                "ape_names",
                "ape_records",
            ):
                with self.subTest(method=method):
                    self.panel.method.set_active_id(method)
                    self.assertLessEqual(self.panel.get_preferred_width()[0], 360)
                    if self.panel.key_field is None:
                        self.fail("Missing provider key field")
                    service, entry = self.panel.key_field
                    self.assertEqual(service, method)
                    self.assertFalse(entry.get_visibility())
                    self.assertEqual(
                        entry.get_input_purpose(), Gtk.InputPurpose.PASSWORD
                    )
                    self.assertTrue(entry.get_accessible().get_name())
                    self.assertEqual(entry.get_text(), "")
                    self.assertEqual(list(self.panel.entries), ["terms"])
                    self.panel.entries["terms"].set_text("Fictional keywords")
                    self.panel.consent.set_active(True)
                    self.panel.search.clicked()
                    search.assert_not_called()
                    secret = (
                        "fictional-key-00" * 2 if method == "dpla" else "fictional-key"
                    )
                    entry.set_text(secret)
                    self.assertFalse(self.panel.consent.get_active())
                    self.panel.consent.set_active(True)
                    self.panel.search.clicked()
                    self.wait()
                    search.assert_called_once()
                    self.assertEqual(
                        search.call_args.args[0],
                        SearchQuery(method, "Fictional keywords"),
                    )
                    self.assertEqual(search.call_args.kwargs["access"].method, method)
                    self.assertNotIn(secret, repr(search.call_args))
                    self.assertNotIn(secret, self.panel.status.get_text())
                    self.panel.method.set_active_id("archive")
                    self.assertFalse(entry.get_text())
                    self.assertIsNone(self.panel.key_field)
                    self.assertFalse(self.panel.consent.get_active())
                    search.reset_mock()

    def test_repeated_page_and_key_scope(self) -> None:
        """Do not follow looping cursors or keep access across display and tree changes."""
        with patch(
            "gramps.gui.recordsearch.search_records",
            side_effect=[
                SearchPage((), 30, 10, 10, "next-token"),
                SearchPage((), 30, 10, 20, "next-token"),
            ],
        ) as search:
            self.panel.method.set_active_id("trove")
            self.panel.entries["terms"].set_text("Fictional keyword")
            if self.panel.key_field is None:
                self.fail("Missing Trove key field")
            _method, entry = self.panel.key_field
            entry.set_text("fictional-key")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            action(self.panel, "Next page").clicked()
            self.wait()
            self.assertEqual(search.call_count, 2)
            self.assertEqual(search.call_args.args[0].cursor, "next-token")
            self.assertFalse(self.panel.cursors or self.panel.page)
            self.assertIn("repeated", self.panel.status.get_text())
            self.panel.cb_unmap(self.panel)
            self.assertFalse(entry.get_text())
            entry.set_text("fictional-key")
            self.panel.cb_scope()
            self.assertFalse(entry.get_text())
            self.assertFalse(self.panel.consent.get_active())

    def test_compare_participants_without_citing_one_document_twice(self) -> None:
        """Participant decisions are independent, but their citation is shared."""
        people = parse_participants("zz:example-1", archive_document())
        with (
            patch(
                "gramps.gui.recordsearch.search_records", return_value=self.page
            ) as search,
            patch(
                "gramps.gui.recordsearch.load_participants", return_value=people
            ) as load,
        ):
            self.submit()
            self.wait()
            action(self.panel, "Load participants").clicked()
            self.wait()
            choice = next(
                child
                for child in descendants(self.panel.results)
                if isinstance(child, Gtk.ComboBoxText)
            )
            action(self.panel, "Select for comparison").clicked()
            choice.set_active(1)
            action(self.panel, "Select for comparison").clicked()
            self.assertEqual(len(self.panel.selected), 2)
            self.assertTrue(
                any(
                    isinstance(child, Gtk.Label) and "same record" in child.get_text()
                    for child in descendants(self.panel.comparison)
                )
            )
            with self.assertRaises(StopIteration):
                action(self.panel, "Add selected private citations")
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            self.assertEqual(self.database.get_number_of_citations(), 1)
            search.assert_called_once()
            load.assert_called_once()

    def test_participants_require_a_separate_request_and_return_locally(self) -> None:
        """Load a record by key only; preserve the listing and forget late replies."""
        people = parse_participants(
            "zz:example-1",
            {
                "Source": {"RecordIdentifier": "example-1"},
                "Person": {
                    "@pid": "P1",
                    "PersonName": {"PersonNameFirstName": "Another Fictionalzz"},
                },
            },
        )
        with (
            patch(
                "gramps.gui.recordsearch.search_records", return_value=self.page
            ) as search,
            patch(
                "gramps.gui.recordsearch.load_participants", return_value=people
            ) as load,
        ):
            self.submit()
            self.wait()
            load.assert_not_called()
            action(self.panel, "Load participants").clicked()
            self.wait()
            self.assertIs(self.panel.page, people)
            self.assertEqual(
                self.panel.rows[0][0].record.names, ("Another Fictionalzz",)
            )
            self.assertEqual(load.call_args.args[0], "zz:example-1")
            self.assertLessEqual(self.panel.get_preferred_width()[0], 360)
            action(self.panel, "Back to listings").clicked()
            self.assertIs(self.panel.page, self.page)
            self.assertEqual(self.panel.selection, self.page.hits[0].record.identifier)
            with (
                patch("gramps.gui.recordsearch.Thread"),
                patch("gramps.gui.recordsearch._WORKERS"),
            ):
                action(self.panel, "Load participants").clicked()
                pending = self.panel.token
                if pending is None:
                    self.fail("Expected a pending participant request")
                self.panel.cancel.clicked()
                self.panel.finish(pending, people, "")
                self.assertIs(self.panel.page, self.page)
                self.assertTrue(pending.is_set())
                action(self.panel, "Load participants").clicked()
                stale = self.panel.token
                if stale is None:
                    self.fail("Expected a pending participant request")
                self.ui.get_active.return_value = None
                self.panel.finish(stale, people, "")
                self.assertIsNone(self.panel.listing)
                self.assertFalse(self.panel.rows)
            search.assert_called_once()
            load.assert_called_once()

    def test_wiki_id_and_family_review(self) -> None:
        """Choose one group, return locally and cite only the selected public lead."""
        anchor = {
            "Id": 72,
            "Name": "Fictionalzz-91",
            "Privacy": 60,
            "IsLiving": 0,
            "FirstName": "Imaginary",
            "LastNameAtBirth": "Fictionalzz",
        }
        parent = dict(anchor, Id=73, Name="Fictionalzz-92", FirstName="Parent")
        profile = [{"page_name": anchor["Name"], "profile": anchor, "status": 0}]
        item = {
            "key": anchor["Name"],
            "user_name": anchor["Name"],
            "user_id": anchor["Id"],
            "person": dict(anchor, Parents={"73": parent}),
        }
        family = [{"items": [item], "status": 0}]
        directory = ServiceDirectory(
            self.state, self.ui, self.panel.method.set_active_id
        )
        self.addCleanup(directory.destroy)
        with patch(
            "gramps.gen.utils.recordsearch._request_json",
            side_effect=[profile, family, family],
        ) as request:
            directory.filter.set_text("WikiTree")
            action(directory, "Find profile by ID").clicked()
            self.assertEqual(set(self.panel.entries), {"terms"})
            entry = self.panel.entries["terms"]
            self.assertEqual(entry.get_accessible().get_name(), "WikiTree ID")
            entry.set_text("Fictionalzz-91")
            self.panel.search.clicked()
            request.assert_not_called()
            self.panel.consent.set_active(True)
            entry.emit("activate")
            self.wait()
            request.assert_called_once()
            self.assertEqual(self.panel.selection, "72")
            for label in (
                "Parents",
                "Spouses",
                "Siblings",
                "Children",
                "Ancestors · up to 4 generations",
                "Descendants · up to 2 generations",
            ):
                button = action(self.panel, label)
                self.assertTrue(button.get_can_focus())
                self.assertGreaterEqual(button.get_preferred_height()[0], 44)
            self.assertLessEqual(self.panel.get_preferred_width()[0], 360)
            action(self.panel, "Parents").clicked()
            self.wait()
            self.assertEqual(self.panel.selection, "73")
            self.assertEqual(request.call_count, 2)
            self.assertNotIn("Local-only", str(request.call_args_list))
            self.assertNotIn("Imaginary", str(request.call_args_list))
            self.assertIn(("getParents", "1"), request.call_args.args[1])
            self.assertFalse(
                any(
                    isinstance(child, Gtk.Button) and child.get_label() == "Parents"
                    for child in descendants(self.panel)
                )
            )
            action(self.panel, "Defer").clicked()
            action(self.panel, "Back to listings").clicked()
            self.assertEqual(self.panel.selection, "72")
            self.assertEqual(request.call_count, 2)
            self.assertEqual(self.panel.rows[0][2], "")
            action(self.panel, "Parents").clicked()
            self.wait()
            self.assertEqual(self.panel.rows[0][2], "deferred")
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            self.assertFalse(self.panel.consent.get_active())
            person = self.database.get_person_from_handle(self.person.handle)
            citation = self.database.get_citation_from_handle(
                person.get_citation_list()[0]
            )
            self.assertTrue(citation.get_privacy())
            self.assertEqual(
                citation.get_page(), "https://www.wikitree.com/wiki/Fictionalzz-92"
            )
            self.assertEqual(self.state.db.get_number_of_families(), 0)
            self.assertEqual(self.state.db.get_number_of_people(), 1)
            self.database.undo()
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            self.assertEqual(request.call_count, 3)

    def test_wiki_branch_round_trip_keeps_profile_and_review_separate(self) -> None:
        """One button click, one bounded request and no implicit family links."""
        key = "Examplezz-222"
        anchor = {"Name": key, "Id": 222, "IsLiving": 0, "Privacy": 60}
        self.panel.method.set_active_id("wiki_id")
        self.panel.entries["terms"].set_text(key)
        self.panel.consent.set_active(True)
        with patch("gramps.gen.utils.recordsearch._request_json") as request:
            request.return_value = [
                {"status": 0, "profile": anchor, "page_name": anchor["Name"]}
            ]
            self.panel.search.clicked()
            self.wait()
            self.panel.all_results.set_active(True)
            self.assertEqual(self.panel.selection, "222")
            for label, relation, branch in (
                (
                    "Ancestors · up to 4 generations",
                    "ancestors",
                    {
                        "222": dict(anchor, Mother=223),
                        "223": dict(anchor, Id=223, Name="Examplezz-223"),
                    },
                ),
                (
                    "Descendants · up to 2 generations",
                    "descendants",
                    {
                        "222": anchor,
                        "223": dict(anchor, Id=223, Name="Examplezz-223", Father=222),
                    },
                ),
            ):
                request.return_value = [
                    {
                        "status": "",
                        "resultByKey": {anchor["Name"]: {"Id": 222}},
                        "people": branch,
                    }
                ]
                action(self.panel, label).clicked()
                self.wait()
                self.assertIn(relation, dict(request.call_args.args[1]))
                self.assertEqual(self.panel.selection, "223")
                action(self.panel, "Back to listings").clicked()
                self.assertEqual(self.panel.selection, "222")
            self.assertEqual(request.call_count, 3)
            self.assertEqual(self.database.get_number_of_families(), 0)
            self.assertEqual(self.database.get_number_of_citations(), 0)

    def test_wiki_relatives_cancel_and_withdrawal(self) -> None:
        """Reject late replies after cancellation or consent withdrawal."""
        anchor = {"Id": 73, "Name": "Fictionalzz-3", "IsLiving": 0, "Privacy": 50}
        page = parse_page(
            "wiki", [{"status": 0, "start": 0, "total": 1, "matches": [anchor]}]
        )
        with patch("gramps.gui.recordsearch.search_records", return_value=page):
            self.panel.method.set_active_id("wiki")
            self.panel.entries["terms"].set_text("Fictional")
            self.panel.entries["surname"].set_text("Examplezz")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
        with (
            patch("gramps.gui.recordsearch.Thread"),
            patch("gramps.gui.recordsearch._WORKERS"),
        ):
            action(self.panel, "Spouses").clicked()
            pending = self.panel.token
            if pending is None:
                self.fail("Expected a pending spouse request")
            self.panel.cancel.clicked()
            self.panel.finish(pending, self.page, "")
            self.assertIs(self.panel.page, page)
            self.assertTrue(pending.is_set())
            action(self.panel, "Siblings").clicked()
            stale = self.panel.token
            if stale is None:
                self.fail("Expected a pending sibling request")
            self.panel.consent.set_active(False)
            self.panel.finish(stale, self.page, "")
            self.assertTrue(stale.is_set())
            self.assertIsNone(self.panel.listing)
            self.assertFalse(self.panel.rows)
            self.assertIsNone(self.panel.page)

    def test_transcription_filters_retire_child_directories_and_consent(self) -> None:
        """Browse three levels without disclosing typed terms or stale parents."""
        self.panel.method.set_active_id("transcriptions")
        self.panel.entries["terms"].set_text("Fictional words")
        self.panel.entries["year_start"].set_text("1710")
        self.panel.entries["year_end"].set_text("1810")
        with patch("gramps.gen.utils.recordsearch._request_json") as request:
            self.assertFalse(action(self.panel, "Load inventories").get_sensitive())
            for level, label, code, row, archive, number in (
                (
                    TranscriptionLevel.ARCHIVES,
                    "Load transcription archives",
                    "zz",
                    {"archive_code": "zz", "name": "Test"},
                    None,
                    None,
                ),
                (
                    TranscriptionLevel.COLLECTIONS,
                    "Load collections",
                    "1.23",
                    {"nr": "1.23", "title": "Collection"},
                    "zz",
                    None,
                ),
                (
                    TranscriptionLevel.INVENTORIES,
                    "Load inventories",
                    "005",
                    {"nr": "005", "title": "Inventory"},
                    "zz",
                    "1.23",
                ),
            ):
                filters = {"archive_code": archive, "archive_number": number}
                request.return_value = {
                    "filters": filters,
                    "response": {"level": level.value, "docs": [dict(row, count=2)]},
                }
                self.panel.consent.set_active(True)
                action(self.panel, label).clicked()
                self.wait()
                self.assertFalse(self.panel.consent.get_active())
                self.assertEqual(
                    dict(request.call_args.args[1]),
                    {
                        "lang": "en",
                        **{key: value for key, value in filters.items() if value},
                    },
                )
                self.panel.consent.set_active(True)
                self.assertTrue(
                    self.panel.archive_filters[level].choice.set_active_id(code)
                )
                self.assertFalse(self.panel.consent.get_active())
            request.return_value = {
                "query": {
                    "archive_code": "zz",
                    "archive_number": "1.23",
                    "inventory_number": "005",
                    "year_start": 1710,
                    "year_end": 1810,
                },
                "response": {"docs": [], "number_found": 0},
            }
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.assertIsNotNone(self.panel.page)
            self.assertEqual(
                dict(request.call_args.args[1]),
                {
                    "q": "Fictional words",
                    "lang": "en",
                    "start": "0",
                    "number_show": "10",
                    "archive_code": "zz",
                    "archive_number": "1.23",
                    "inventory_number": "005",
                    "year_start": "1710",
                    "year_end": "1810",
                },
            )
            self.panel.archive_filters[
                TranscriptionLevel.ARCHIVES
            ].choice.set_active_id("")
            self.assertIsNone(self.panel.page)
            self.assertFalse(self.panel.consent.get_active())
            self.assertEqual(
                list(self.panel.archive_filters), [TranscriptionLevel.ARCHIVES]
            )
            self.assertEqual(len(self.panel.directory_choices.get_children()), 1)
            self.assertFalse(action(self.panel, "Load collections").get_sensitive())
            self.assertFalse(action(self.panel, "Load inventories").get_sensitive())
            self.assertEqual(request.call_count, 4)

    def test_transcription_reader_is_local_searchable_and_reversible(self) -> None:
        """Read only by request, find rendered prose and go back without a fetch."""
        data = transcription_document()
        listing = {
            "query": {"start": 10},
            "response": {
                "number_found": 11,
                "docs": [dict(data, snippets=["<em>words</em>"])],
            },
        }
        self.panel.method.set_active_id("transcriptions")
        self.panel.entries["terms"].set_text("Fictional words")
        self.panel.consent.set_active(True)
        with patch(
            "gramps.gen.utils.recordsearch._request_json", side_effect=[listing, data]
        ) as request:
            self.panel.cb_search(self.panel.search, 10)
            self.wait()
            self.assertEqual(request.call_count, 1)
            previous = self.panel.page
            self.assertFalse(self.panel.rows[0][0].transcript)
            action(self.panel, "Read full transcription").clicked()
            self.wait()
            self.assertEqual(
                dict(request.call_args.args[1]), {"id": data["id"], "lang": "en"}
            )
            self.assertEqual(self.panel.offset, 10)
            widgets = list(descendants(self.panel.detail))
            view = next(child for child in widgets if isinstance(child, Gtk.TextView))
            entry = next(
                child for child in widgets if isinstance(child, Gtk.SearchEntry)
            )
            self.assertFalse(view.get_editable() or view.get_accepts_tab())
            self.assertTrue(
                entry.get_accessible().get_name() and view.get_accessible().get_name()
            )
            buffer = view.get_buffer()
            self.assertEqual(
                buffer.get_text(*buffer.get_bounds(), True),
                data["transcript"].replace("\r\n", "\n"),
            )
            entry.set_text("WORDS")
            entry.emit("activate")
            for label, line in (
                ("", 0),
                ("Next occurrence", 1),
                ("Previous occurrence", 0),
            ):
                if label:
                    action(self.panel, label).clicked()
                selection = buffer.get_selection_bounds()
                assert selection
                self.assertEqual(selection[0].get_line(), line)
            entry.set_text("missing")
            entry.emit("activate")
            self.assertFalse(buffer.get_selection_bounds())
            self.assertLessEqual(self.panel.get_preferred_width()[0], 360)
            action(self.panel, "Back to listings").clicked()
            self.assertIs(self.panel.page, previous)
            self.assertEqual(self.panel.selection, "transcription/" + data["id"])
            self.assertEqual(request.call_count, 2)
            self.assertFalse(self.database.get_number_of_citations())

    def test_transcription_find_reveals_distant_match_after_layout(self) -> None:
        """A selected occurrence must scroll into view even before the first draw."""
        data = transcription_document()
        data["transcript"] = "Fictional line about a port\n" * 2800 + "LastKeyword"
        with patch("gramps.gen.utils.recordsearch._request_json", return_value=data):
            page = SearchQuery("transcription_page", data["id"])
            hit = search_records(page, 0, Event()).hits[0]
        reader = transcription_reader(hit)
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.set_default_size(380, 620)
        window.add(reader)
        entry = next(
            child for child in descendants(reader) if isinstance(child, Gtk.SearchEntry)
        )
        view = next(
            child for child in descendants(reader) if isinstance(child, Gtk.TextView)
        )
        buffer = view.get_buffer()
        window.show_all()
        for term in ("lastkeyword", "Fictional"):
            entry.set_text(term)
            entry.emit("activate")
            selection = buffer.get_selection_bounds()
            assert selection
            start, end = selection
            self.assertEqual(
                buffer.get_text(start, end, True).casefold(), term.casefold()
            )
            deadline = monotonic() + 5
            while monotonic() < deadline:
                if not GLib.MainContext.default().iteration(False):
                    sleep(0.001)
                match = view.get_iter_location(start)
                area = view.get_visible_rect()
                if (
                    match.height
                    and area.y <= match.y
                    and match.y + match.height <= area.y + area.height
                ):
                    break
            else:
                self.fail(
                    f"Selected line {start.get_line()} outside the visible reader"
                )

    def test_transcription_direct_lookup_and_private_citation(self) -> None:
        """Use the service card without a hidden fetch or saving the page body."""
        directory = ServiceDirectory(
            self.state, self.ui, self.panel.method.set_active_id
        )
        self.addCleanup(directory.destroy)
        directory.choice.set_active_id("Open Archives / Open Archieven")
        action(directory, "Read a transcription by ID").clicked()
        data = transcription_document()
        self.panel.entries["terms"].set_text(data["uri"])
        with patch(
            "gramps.gen.utils.recordsearch._request_json", return_value=data
        ) as request:
            self.panel.search.clicked()
            request.assert_not_called()
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            self.assertIsNone(self.panel.listing)
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            request.assert_called_once()
        (source,) = self.database.iter_sources()
        (citation,) = self.database.iter_citations()
        self.assertTrue(source.get_privacy() and citation.get_privacy())
        self.assertEqual(citation.get_page(), data["uri"])
        self.assertNotIn(
            "Second line", str(source.serialize()) + str(citation.serialize())
        )
        self.database.undo()
        self.assertEqual(self.database.get_number_of_citations(), 0)
        self.assertEqual(self.database.get_number_of_sources(), 0)

    def test_transcription_read_cancel_and_late_delivery(self) -> None:
        """Do not display a late reply after a parent, query or panel change."""
        self.panel.method.set_active_id("transcriptions")
        with (
            patch("gramps.gui.recordsearch.Thread"),
            patch("gramps.gui.recordsearch._WORKERS"),
        ):
            action(self.panel, "Load transcription archives").clicked()
            token = self.panel.token
            if token is None:
                self.fail("Missing transcription directory request")
            self.panel.entries["year_start"].set_text("1800")
            self.assertTrue(token.is_set())
            self.panel.method.set_active_id("transcription_page")
            self.panel.entries["terms"].set_text("NL-Test_1.23_04")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            pending = self.panel.token
            if pending is None:
                self.fail("Missing transcription page request")
            self.panel.cb_unmap(self.panel)
            self.panel.finish(pending, self.page, "")
            self.assertTrue(pending.is_set())
            self.assertFalse(self.panel.consent.get_active())
            self.assertIsNone(self.panel.page)

    def test_transcription_excerpts_are_selectable_plain_text(self) -> None:
        """A provider fragment must not become clickable or executable markup."""
        listing = parse_page(
            "transcriptions",
            {
                "response": {
                    "number_found": 1,
                    "docs": [
                        {
                            "id": "TEST_01",
                            "uri": "https://www.openarchieven.nl/transcripties/toon/TEST_01",
                            "source_archive": {"name": "Fictional archive"},
                            "snippets": ["<b>Letters</b> & notes"],
                        }
                    ],
                }
            },
        )
        with patch("gramps.gui.recordsearch.search_records", return_value=listing):
            self.panel.method.set_active_id("transcriptions")
            self.panel.entries["terms"].set_text("Test words")
            self.panel.consent.set_active(True)
            self.panel.search.clicked()
            self.wait()
            excerpt = next(
                label
                for label in descendants(self.panel.detail)
                if isinstance(label, Gtk.Label)
                and label.get_text() == "<b>Letters</b> & notes"
            )
            self.assertFalse(excerpt.get_use_markup())
            self.assertTrue(excerpt.get_selectable())
            self.assertLessEqual(self.panel.get_preferred_width()[0], 360)

    def test_change_or_close_discards_pending_reply(self) -> None:
        """Exercise late completion after editing, changing person or tree closure."""
        with patch("gramps.gui.recordsearch.Thread"):
            with patch("gramps.gui.recordsearch._WORKERS"):
                self.submit()
                token = self.panel.token
                if token is None:
                    self.fail("Missing request token")
                self.panel.entries["birth"].set_text("1802")
                self.assertTrue(token.is_set())
                self.panel.finish(token, self.page, "")
                self.assertFalse(self.panel.rows)
                self.assertFalse(self.panel.consent.get_active())
                self.submit()
                self.ui.get_active.return_value = None
                token = self.panel.token
                if token is None:
                    self.fail("Missing request token")
                self.panel.finish(token, self.page, "")
                self.assertFalse(self.panel.rows)
                self.submit()
                token = self.panel.token
                if token is None:
                    self.fail("Missing request token")
                self.state.emit("no-database", ())
                self.assertTrue(token.is_set())
                self.panel.finish(token, self.page, "")
                self.assertFalse(self.panel.rows)
                self.assertEqual(self.panel.entries["terms"].get_text(), "")

    def test_cancel_and_stale_confirmation_never_commit(self) -> None:
        """The final click cannot silently switch to an unrelated person."""
        with patch("gramps.gui.recordsearch.search_records", return_value=self.page):
            self.submit()
            self.panel.cancel.clicked()
            self.assertFalse(self.panel.consent.get_active())
            self.submit()
            self.wait()
            action(self.panel, "I reviewed this source").clicked()
            button = action(self.panel, "Add private citation")
            self.ui.get_active.return_value = None
            button.clicked()
            self.assertFalse(self.panel.rows)
            self.assertEqual(self.state.db.get_number_of_citations(), 0)

    def test_no_selection_and_error_views(self) -> None:
        """Allow inspection but not local changes without a target person."""
        self.ui.get_active.return_value = None
        with patch(
            "gramps.gui.recordsearch.search_records",
            side_effect=[self.page, RuntimeError("private text")],
        ):
            self.submit()
            self.wait()
            self.assertTrue(self.panel.rows)
            self.assertIsNone(self.panel.review)
            self.assertFalse(
                any(
                    isinstance(item, Gtk.CheckButton)
                    for item in descendants(self.panel.detail)
                )
            )
            self.submit()
            self.wait()
            self.assertNotIn("private text", self.panel.status.get_text())
            self.assertFalse(self.panel.rows)

    def choose_index(self, path: Path, label: str = "Choose results file") -> None:
        """Complete a fictional chooser response through the production handler."""
        with patch("gramps.gui.recordsearch.Gtk.FileChooserDialog") as dialog:
            action(self.panel, label).clicked()
            chooser = dialog.return_value
            chooser.set_local_only.assert_called_once_with(True)
            chooser.get_filename.return_value = str(path)
            chooser.connect.call_args.args[1](chooser, Gtk.ResponseType.OK)
            chooser.destroy.assert_called_once()

    def prepare_gedcom_clues(self) -> None:
        """Give the selected person a primary death date and a public parent."""
        for setting, value in (
            ("hints.mode", "standard"),
            ("hints.dates", True),
            ("hints.relatives", True),
        ):
            self.addCleanup(config.set, setting, config.get(setting))
            config.set(setting, value)
        parent = Person()
        parent.get_primary_name().set_first_name("Maë Examplezz")
        family = Family()
        child = ChildRef()
        child.ref = self.person.handle
        family.add_child_ref(child)
        with DbTxn("Fictional past event and parent", self.database) as transaction:
            self.database.add_person(parent, transaction)
            family.set_father_handle(parent.handle)
            self.database.add_family(family, transaction)
            self.person.add_parent_family_handle(family.handle)
            death = LifeEvent()
            death.set_type(EventType(EventType.DEATH))
            recorded = Date()
            recorded.set_yr_mon_day(1810, 1, 2)
            death.set_date_object(recorded)
            self.database.add_event(death, transaction)
            reference = EventRef()
            reference.set_reference_handle(death.handle)
            self.person.set_death_ref(reference)
            self.database.commit_person(self.person, transaction)
        self.panel.method.set_active_id("gedcom")

    def test_chart_rechecks_clues_without_a_name_match(self) -> None:
        """Offer separate leads on a card; never silently select them or reuse approval."""
        self.prepare_gedcom_clues()
        branch = BranchFile()
        self.addCleanup(branch.destroy)
        self.panel = RecordSearch(
            self.state, self.ui, person=self.person.handle, branch=branch
        )
        self.addCleanup(self.panel.destroy)
        self.panel.show_all()
        with TemporaryDirectory() as folder, patch("socket.socket.connect") as network:
            path = Path(folder, "fictional.ged")
            for exact in (True, False):
                text = gedcom_clue_file()
                if not exact:
                    text = text.replace("Local-only", "Unrelated")
                path.write_text(text, encoding="utf-8")
                branch.start(path)
                deadline = monotonic() + 5
                while branch.token and monotonic() < deadline:
                    GLib.MainContext.default().iteration(False)
                    sleep(0.002)
                self.assertIsNotNone(branch.index)
                self.assertEqual(self.panel.file_action.get_visible(), exact)
                self.assertEqual(self.panel.other_action.get_visible(), not exact)
                if exact:
                    self.panel.file_action.clicked()
                    self.wait()
                    self.assertEqual(len(self.panel.rows), 50)
                    action(self.panel, "Name + year + relative: 1").clicked()
                    self.wait()
                    self.assertEqual(self.panel.rows[0][0].title, "@B@")
                    action(self.panel, "I reviewed this source").clicked()
                else:
                    self.assertFalse(self.panel.rows)
                    self.assertTrue(self.panel.other_action.get_can_focus())
                    self.panel.other_action.clicked()
                    self.wait()
                    self.assertIn("No exact name matches", self.panel.status.get_text())
                    self.assertFalse(self.panel.rows)
                count = 1 if exact else 2
                action(
                    self.panel, f"Different name · year + relative: {count}"
                ).clicked()
                self.wait()
                self.assertEqual(len(self.panel.rows), count)
                self.assertFalse(
                    action(self.panel, "Add private citation").get_sensitive()
                )
            action(self.panel, "I reviewed this source").clicked()
            config.set("hints.dates", False)
            action(self.panel, "Add private citation").clicked()
            self.assertFalse(self.database.get_number_of_citations())
            self.assertIsNone(self.panel.page)
            self.panel.other_action.clicked()
            self.assertIsNone(self.panel.token)
            config.set("hints.dates", True)
            path.write_text("0 HEAD\n0 TRLR\n", encoding="utf-8")
            self.panel.other_action.clicked()
            self.wait()
            self.assertIsNone(branch.index)
            self.assertFalse(self.panel.other_action.get_visible())
            network.assert_not_called()

    def test_gedcom_group_keyboard_traversal(self) -> None:
        """Reach every whole-file action once, without stopping on a layout wrapper."""
        self.prepare_gedcom_clues()
        window = self.keyboard_window()
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            path.write_text(gedcom_clue_file(), encoding="utf-8")
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            controls = [
                action(self.panel.results, label)
                for label in (
                    "Name + year: 2",
                    "Name + relative: 2",
                    "Name + year + relative: 1",
                    "Different name · year + relative: 1",
                )
            ]
            row = controls[0].get_parent()
            assert isinstance(row, Gtk.FlowBoxChild)
            group = row.get_parent()
            assert isinstance(group, Gtk.FlowBox)
            for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
                Gtk.Widget.set_default_direction(direction)
                for step in (
                    Gtk.DirectionType.TAB_FORWARD,
                    Gtk.DirectionType.TAB_BACKWARD,
                ):
                    window.set_focus(None)
                    visited = []
                    self.assertTrue(group.child_focus(step))
                    for _control in controls:
                        focus = window.get_focus()
                        assert isinstance(focus, Gtk.Button)
                        self.assertTrue(focus.has_focus())
                        self.assertEqual(
                            focus.get_accessible().get_name(), focus.get_label()
                        )
                        visited.append(focus)
                        self.send_tab(window, step == Gtk.DirectionType.TAB_BACKWARD)
                    self.assertCountEqual(visited, controls)
                    self.assertNotIn(window.get_focus(), controls)
            self.assertIsNone(self.panel.token)
            self.assertEqual(len(self.panel.rows), 50)

    def test_gedcom_groups_find_late_leads_and_retire_approval(self) -> None:
        """Review distinct whole-file groups without merging or carrying consent."""
        self.prepare_gedcom_clues()
        with TemporaryDirectory() as folder, patch("socket.socket.connect") as network:
            path = Path(folder, "fictional.ged")
            path.write_text(gedcom_clue_file(), encoding="utf-8")
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            self.assertEqual(len(self.panel.rows), 50)
            action(self.panel, "I reviewed this source").clicked()
            previous = action(self.panel, "Add private citation")
            stale = action(self.panel, "Name + year: 2")
            action(self.panel, "Name + year + relative: 1").clicked()
            self.wait()
            self.assertEqual([hit.title for hit, *_rest in self.panel.rows], ["@B@"])
            previous.clicked()
            stale.clicked()
            self.assertIsNone(self.panel.token)
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            self.assertFalse(self.database.get_number_of_citations())
            action(self.panel, "Name + relative: 2").clicked()
            self.wait()
            self.assertEqual(
                [hit.title for hit, *_rest in self.panel.rows], ["@R@", "@B@"]
            )
            action(self.panel, "Select for comparison").clicked()
            action(self.panel, "Different name · year + relative: 1").clicked()
            self.wait()
            self.assertFalse(self.panel.selected)
            self.assertEqual(self.panel.rows[0][0].title, "@O@")
            self.assertEqual(self.panel.rows[0][1]["outcome"], "possible")
            self.assertIn(
                "Parents · Same wording",
                [
                    widget.get_text()
                    for widget in descendants(self.panel.detail)
                    if isinstance(widget, Gtk.Label)
                ],
            )
            action(self.panel, "Reject").clicked()
            self.assertFalse(self.panel.rows)
            action(self.panel, "All name matches: 54").clicked()
            self.wait()
            action(self.panel, "Next page").clicked()
            self.wait()
            self.assertEqual(len(self.panel.rows), 4)
            action(self.panel, "Different name · year + relative: 1").clicked()
            self.wait()
            self.assertFalse(self.panel.rows)
            self.panel.all_results.set_active(True)
            action(self.panel, "Reopen").clicked()
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            (citation,) = self.database.iter_citations()
            self.assertTrue(
                citation.get_privacy() and citation.get_page().endswith("@O@")
            )
            self.assertNotIn("Spellingzz", citation.get_page())
            self.assertNotIn(path.name, citation.get_page())
            self.assertEqual(self.database.get_number_of_people(), 2)
            self.database.undo()
            self.assertFalse(self.database.get_number_of_citations())
            network.assert_not_called()

    def test_gedcom_groups_keep_other_names_separate_and_recheck_settings(self) -> None:
        """Do not display a different name by default or keep outdated evidence controls."""
        self.prepare_gedcom_clues()
        with TemporaryDirectory() as folder, patch("socket.socket.connect") as network:
            path = Path(folder, "fictional.ged")
            text = gedcom_clue_file().replace("Local-only", "Unrelated")
            path.write_text(text, encoding="utf-8")
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            self.assertIn("No exact name matches", self.panel.status.get_text())
            self.assertFalse(self.panel.rows)
            button = action(self.panel, "Different name · year + relative: 2")
            self.assertTrue(button.get_visible() and button.get_can_focus())
            button.clicked()
            self.wait()
            self.assertEqual(
                [hit.title for hit, *_rest in self.panel.rows], ["@B@", "@O@"]
            )
            action(self.panel, "I reviewed this source").clicked()
            config.set("hints.relatives", False)
            action(self.panel, "Add private citation").clicked()
            self.assertFalse(self.database.get_number_of_citations())
            self.assertIsNone(self.panel.page)
            self.assertIn("Screening settings changed", self.panel.status.get_text())
            config.set("hints.relatives", True)
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            path.write_text(text.replace("@Y@", "@New@"), encoding="utf-8")
            action(self.panel, "Different name · year + relative: 2").clicked()
            self.wait()
            self.assertIsNone(self.panel.page)
            self.assertIsNone(self.panel.file_clues)
            self.assertIn("changed", self.panel.status.get_text())
            self.assertNotIn(path.name, self.panel.status.get_text())
            network.assert_not_called()

    def test_gedcom_review_compares_family_names_locally(self) -> None:
        """Narrow namesakes by a shared relative without changing citation identity."""
        for setting, value in (("hints.mode", "standard"), ("hints.relatives", True)):
            self.addCleanup(config.set, setting, config.get(setting))
            config.set(setting, value)
        parent = Person()
        parent.get_primary_name().set_first_name("Aster Fictionalzz")
        extra = Person()
        extra.get_primary_name().set_first_name("Private Fictionalzz")
        extra.get_primary_name().set_privacy(True)
        family = Family()
        child = ChildRef()
        child.ref = self.person.handle
        family.add_child_ref(child)
        with DbTxn("Fictional household", self.database) as transaction:
            self.database.add_person(parent, transaction)
            self.database.add_person(extra, transaction)
            family.set_father_handle(parent.handle)
            family.set_mother_handle(extra.handle)
            self.database.add_family(family, transaction)
            self.person.add_parent_family_handle(family.handle)
            self.database.commit_person(self.person, transaction)
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gui.recordsearch.search_records") as network,
        ):
            path = Path(folder, "fictional.ged")
            path.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
                "0 @N@ INDI\n1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1810\n"
                "0 @I@ INDI\n1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1810\n1 FAMC @F@\n"
                "0 @P@ INDI\n1 NAME Aster /Fictionalzz/\n1 FAMS @F@\n1 DEAT\n2 DATE 1790\n"
                "0 @F@ FAM\n1 WIFE @P@\n1 CHIL @I@\n0 TRLR\n",
                encoding="utf-8",
            )
            self.panel.method.set_active_id("gedcom")
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            self.assertEqual(len(self.panel.rows), 2, self.panel.status.get_text())
            shared = action(self.panel, "Only results with a matching relative")
            self.assertTrue(shared.get_visible() and shared.get_can_focus())
            action(self.panel, "I reviewed this source").clicked()
            stale = action(self.panel, "Add private citation")
            shared.clicked()
            stale.clicked()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            text = "\n".join(
                entry.get_text()
                for entry in descendants(self.panel.detail)
                if isinstance(entry, Gtk.Label)
            )
            self.assertIn("Gramps: Aster Fictionalzz", text)
            self.assertIn("GEDCOM: Aster Fictionalzz", text)
            self.assertNotIn("Private Fictionalzz", text)
            self.assertIn("@I@", text)
            self.assertNotIn("@N@", text)
            shared.clicked()
            search = next(
                widget
                for widget in descendants(self.panel.results)
                if isinstance(widget, Gtk.SearchEntry)
            )
            search.set_text("aster")
            self.assertFalse(action(self.panel, "Next result").get_sensitive())
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            (citation,) = self.database.iter_citations()
            self.assertTrue(citation.get_page().endswith("@I@"))
            self.assertNotIn("Aster", citation.get_page())
            self.assertEqual(self.database.get_number_of_families(), 1)
            self.assertEqual(self.database.get_number_of_people(), 3)
            self.database.undo()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            network.assert_not_called()

    def test_gedcom_review_is_local_and_reversible(self) -> None:
        """Screen a download, review the locator, and undo without importing a tree."""
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gui.recordsearch.search_records") as remote,
            patch("gramps.gui.recordsearch.load_participants") as participants,
        ):
            path = Path(folder, "Personal file.ged")
            path.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 7.0\n0 @R5@ INDI\n"
                "1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1810\n0 TRLR\n",
                encoding="utf-8",
            )
            self.panel.method.set_active_id("gedcom")
            self.panel.show_all()
            self.assertFalse(self.panel.network.get_visible())
            self.assertFalse(self.panel.entries["terms"].get_text())
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            self.assertEqual(len(self.panel.rows), 1, self.panel.status.get_text())
            hit = self.panel.rows[0][0]
            self.assertFalse(
                any(
                    isinstance(child, Gtk.LinkButton)
                    for child in descendants(self.panel.detail)
                )
            )
            action(self.panel, "Reject").clicked()
            self.assertFalse(self.panel.rows)
            self.panel.all_results.set_active(True)
            action(self.panel, "Reopen").clicked()
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            (citation,) = self.database.iter_citations()
            (source,) = self.database.iter_sources()
            self.assertTrue(citation.get_privacy() and source.get_privacy())
            self.assertEqual(citation.get_page(), hit.locator)
            self.assertNotIn(path.name, source.get_title())
            self.assertNotIn("Fictionalzz", citation.get_page())
            self.assertEqual(self.database.get_number_of_people(), 1)
            self.assertEqual(self.database.get_number_of_events(), 0)
            self.database.undo()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.assertEqual(self.database.get_number_of_sources(), 0)
            self.panel.entries["terms"].set_text("Fictional")
            loaded = Event()
            cancelled = Event()
            load = GedcomSearch.load

            def delayed_result(query: GedcomSearch, token: Event) -> SearchPage:
                """Hold a real result after the file closes until the panel hides."""
                page = load(query, token)
                loaded.set()
                if token.wait(5):
                    cancelled.set()
                return page

            with patch.object(GedcomSearch, "load", delayed_result):
                self.choose_index(path, "Choose GEDCOM file")
                self.assertTrue(loaded.wait(3))
                self.panel.cb_unmap(self.panel)
                self.assertTrue(cancelled.wait(3))
            self.assertIsNone(self.panel.token)
            self.assertFalse(self.panel.rows)
            self.assertFalse(self.panel.entries["terms"].get_text())
            self.panel.method.set_active_id("archives")
            self.assertFalse(self.panel.entries["terms"].get_text())
            self.assertFalse(self.panel.consent.get_active())
            remote.assert_not_called()
            participants.assert_not_called()

    def test_gedcom_pages_retire_approvals_and_changed_files(self) -> None:
        """Review a later match without a network, stale consent or file reuse."""
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gui.recordsearch.search_records") as remote,
        ):
            path = Path(folder, "Private file.ged")
            text = "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            for number in range(51):
                text += (
                    f"0 @I{number}@ INDI\n1 NAME Local-only /Fictionalzz/\n"
                    "1 DEAT\n2 DATE 1801\n"
                )
            path.write_text(text + "0 TRLR\n", encoding="utf-8")
            self.panel.method.set_active_id("gedcom")
            self.choose_index(path, "Choose GEDCOM file")
            self.wait()
            self.assertEqual(len(self.panel.rows), 50)
            action(self.panel, "I reviewed this source").clicked()
            stale = action(self.panel, "Add private citation")
            action(self.panel, "Next page").clicked()
            self.wait()
            self.assertEqual([row[0].title for row in self.panel.rows], ["@I50@"])
            self.assertIn("51", self.panel.status.get_text())
            stale.clicked()
            self.assertEqual(self.database.get_number_of_citations(), 0)
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            action(self.panel, "Reject").clicked()
            self.assertFalse(self.panel.rows)
            action(self.panel, "Previous page").clicked()
            self.wait()
            self.assertEqual(len(self.panel.rows), 50)
            action(self.panel, "Next page").clicked()
            self.wait()
            self.assertFalse(self.panel.rows)
            self.panel.all_results.set_active(True)
            action(self.panel, "Reopen").clicked()
            path.write_text(text.replace("1801", "1802") + "0 TRLR\n", encoding="utf-8")
            action(self.panel, "Previous page").clicked()
            self.wait()
            self.assertIsNone(self.panel.page)
            self.assertFalse(self.panel.rows)
            self.assertNotIn(path.name, self.panel.status.get_text())
            self.assertIn("changed", self.panel.status.get_text())
            self.assertFalse(self.panel.consent.get_active())
            remote.assert_not_called()

    def test_local_index_review_cannot_become_a_remote_search(self) -> None:
        """Exercise file selection, changing columns and local evidence decisions."""
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gui.recordsearch.search_records") as request,
            patch("gramps.gui.recordsearch.load_participants") as participants,
        ):
            path = Path(folder, "Private Δ.csv")
            path.write_text(
                "Surname,First,District,Page\nFictionalzz,Local-only,<b>Vale</b>,007",
                encoding="utf-8-sig",
            )
            self.panel.method.set_active_id("trove")
            key = self.panel.key_field
            assert key is not None
            key[1].set_text("fictional-access")
            self.panel.method.set_active_id("freebmd")
            self.panel.show_all()
            self.assertFalse(self.panel.network.get_visible())
            self.assertIsNone(self.panel.key_field)
            self.assertFalse(self.panel.entries)
            self.choose_index(path)
            self.wait()
            fields = [
                item
                for item in descendants(self.panel.access_box)
                if isinstance(item, Gtk.ComboBoxText)
            ]
            self.assertEqual(len(fields), 2, self.panel.status.get_text())
            name, given = fields
            compare = action(self.panel, "Compare results")
            compare.clicked()
            self.assertFalse(self.panel.rows)
            name.set_active_id("0")
            given.set_active_id("0")
            compare.clicked()
            self.assertFalse(self.panel.rows)
            given.set_active_id("1")
            compare.clicked()
            hit = self.panel.rows[0][0]
            self.assertEqual(hit.record.names, ("Local-only Fictionalzz",))
            self.assertFalse(hit.record.facts)
            self.assertFalse(
                any(
                    isinstance(item, Gtk.LinkButton)
                    for item in descendants(self.panel.detail)
                )
            )
            preview = next(
                item
                for item in descendants(self.panel.detail)
                if isinstance(item, Gtk.Label) and item.get_text() == hit.locator
            )
            self.assertTrue(preview.get_selectable())
            self.assertIn("<b>Vale</b>", preview.get_text())
            self.assertFalse(preview.get_use_markup())
            self.assertLessEqual(self.panel.get_preferred_width()[0], 320)
            action(self.panel, "Ignore").clicked()
            self.assertFalse(self.panel.rows)
            self.panel.all_results.set_active(True)
            action(self.panel, "Reopen").clicked()
            action(self.panel, "I reviewed this source").clicked()
            stale = action(self.panel, "Add private citation")
            given.set_active(0)
            stale.clicked()
            self.assertFalse(self.panel.rows)
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            given.set_active_id("1")
            compare.clicked()
            self.assertFalse(action(self.panel, "Add private citation").get_sensitive())
            action(self.panel, "I reviewed this source").clicked()
            action(self.panel, "Add private citation").clicked()
            self.assertEqual(self.state.db.get_number_of_citations(), 1)
            self.database.undo()
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            self.panel.cb_unmap(self.panel)
            self.assertFalse(self.panel.access_box.get_children())
            self.panel.method.set_active_id("wiki")
            self.assertTrue(self.panel.network.get_visible())
            self.assertFalse(self.panel.consent.get_active())
            request.assert_not_called()
            participants.assert_not_called()

    def test_index_scope_change_and_late_reads(self) -> None:
        """Never retain a file or accept a chooser response across a scope change."""
        self.panel.method.set_active_id("freebmd")
        with patch("gramps.gui.recordsearch.Gtk.FileChooserDialog") as dialog:
            action(self.panel, "Choose results file").clicked()
            chooser = dialog.return_value
            self.panel.cb_scope()
            self.panel.cb_file_chosen(chooser, Gtk.ResponseType.OK)
            chooser.get_filename.assert_not_called()
            chooser.destroy.assert_called_once()
        complete = Event()
        started = Event()

        def read(path: Path) -> FreeBMDIndex:
            """Model a pending local read that completes after clearing the form."""
            started.set()
            complete.wait(5)
            return FreeBMDIndex.parse(b"Name,Page\nFictionalzz,0231")

        with patch.object(FreeBMDIndex, "load", side_effect=read):
            try:
                self.choose_index(Path("fictional.csv"))
                self.assertTrue(started.wait(3))
                token = self.panel.token
                assert token is not None
                action(self.panel, "Clear file").clicked()
                self.assertTrue(token.is_set())
                self.assertFalse(self.panel.rows)
                self.assertFalse(self.panel.access_box.get_children())
            finally:
                complete.set()

    def test_family_echo_preview_consent_and_stale_reply(self) -> None:
        """A click approves one reviewed projection, not automatic browser access."""
        with DbTxn("Fictional death", self.database) as transaction:
            event = LifeEvent()
            event.set_type(EventType(EventType.DEATH))
            recorded = Date()
            recorded.set_yr_mon_day(1844, 3, 6)
            event.set_date_object(recorded)
            self.database.add_event(event, transaction)
            link = EventRef()
            link.set_reference_handle(event.handle)
            self.person.set_death_ref(link)
            self.database.commit_person(self.person, transaction)
        with (
            patch(
                "gramps.gui.recordsearch.request_view",
                return_value="https://www.familyecho.com/?f=fictional",
            ) as request,
            patch.object(Gtk, "show_uri_on_window") as launch,
        ):
            panel = EchoPanel(self.state, self.ui)
            self.addCleanup(panel.destroy)
            panel.show_all()
            panel.prepare.clicked()
            request.assert_not_called()
            send = action(panel, "Send once")
            self.assertFalse(send.get_sensitive())
            consent = next(
                item for item in descendants(panel) if isinstance(item, Gtk.CheckButton)
            )
            consent.set_active(True)
            self.assertTrue(send.get_sensitive())
            send.clicked()
            deadline = monotonic() + 5
            while panel.pending and monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                sleep(0.002)
            self.assertIsNone(panel.pending)
            request.assert_called_once()
            self.assertIsNotNone(panel.preview)
            assert panel.preview is not None
            self.assertEqual(request.call_args.args[0], panel.preview.text)
            launch.assert_not_called()
            self.ui.get_active.return_value = None
            action(panel, "Open viewer").clicked()
            self.assertFalse(panel.viewer)
            launch.assert_not_called()
            request.assert_called_once()

    def gedbas_panel(self) -> GedbasPanel:
        """Open the directory route against saved, fictional public and private facts."""
        with DbTxn("Fictional life", self.database) as transaction:
            for kind, year in ((EventType.BIRTH, 1810), (EventType.DEATH, 1844)):
                event = LifeEvent()
                event.set_type(EventType(kind))
                recorded = Date()
                recorded.set_yr_mon_day(year, 3, 6)
                event.set_date_object(recorded)
                self.database.add_event(event, transaction)
                link = EventRef()
                link.set_reference_handle(event.handle)
                if kind == EventType.DEATH:
                    self.person.set_death_ref(link)
                else:
                    self.person.set_birth_ref(link)
            self.database.commit_person(self.person, transaction)
        directory = ServiceDirectory(self.state, self.ui, Mock())
        self.addCleanup(directory.destroy)
        directory.show_all()
        self.assertTrue(directory.task.set_active_id("publish"))
        self.assertEqual(directory.choice.get_active_id(), "GEDBAS")
        return next(
            child for child in descendants(directory) if isinstance(child, GedbasPanel)
        )

    def wait_publication(self, panel: GedbasPanel) -> None:
        """Pump the GTK context through the listing and any authorised continuation."""
        deadline = monotonic() + 5
        while panel.pending and monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            sleep(0.002)
        self.assertIsNone(panel.pending)

    def test_gedbas_publish_new_requires_fresh_review(self) -> None:
        """Only the explicitly confirmed branch leaves the UI; no API key is retained."""
        with (
            patch("gramps.gui.gedbas.gedbas_files") as listing,
            patch("gramps.gui.gedbas.publish_gedbas", return_value=73) as publish,
        ):
            panel = self.gedbas_panel()
            self.assertFalse(panel.key.get_visibility())
            self.assertFalse(panel.download.get_active())
            self.assertEqual(panel.destination.get_active_id(), "new")
            panel.prepare.clicked()
            self.assertIsNone(panel.preview)
            panel.title.set_text("Fictional title")
            panel.description.set_text("Fictional description")
            panel.prepare.clicked()
            assert panel.preview is not None
            self.assertIn("2 DATE 1810", panel.preview.upload.text)
            self.assertIn("2 DATE 1844", panel.preview.upload.text)
            panel.consent.set_active(True)
            self.assertFalse(panel.send.get_sensitive())
            panel.key.set_text(gedbas_key())
            self.assertFalse(panel.consent.get_active())
            panel.consent.set_active(True)
            self.assertTrue(panel.send.get_sensitive())
            previous = panel.preview
            previous_button = panel.send
            panel.download.set_active(True)
            self.assertIsNone(panel.preview)
            panel.cb_send(previous_button, previous)
            publish.assert_not_called()
            with DbTxn("Privacy change", self.database) as transaction:
                birth = self.person.get_birth_ref()
                assert birth is not None
                birth.set_privacy(True)
                self.database.commit_person(self.person, transaction)
            panel.prepare.clicked()
            assert panel.preview is not None
            self.assertNotIn("1810", panel.preview.upload.text)
            approved = panel.preview
            button = panel.send
            self.assertFalse(panel.consent.get_active())
            panel.consent.set_active(True)
            button.clicked()
            panel.cb_send(button, approved)
            self.wait_publication(panel)
            listing.assert_not_called()
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[1], approved.upload)
            self.assertEqual(panel.key.get_text(), "")
            self.assertIsNone(panel.preview)
            self.assertFalse(panel.download.get_active())
            self.assertIn("73", panel.status.get_text())

    def test_gedbas_replaces_only_the_same_online_revision(self) -> None:
        """Verify typed ID, account, website revision and local edits during preflight."""
        panel = self.gedbas_panel()
        key = gedbas_key()
        file = GedbasFile.parse(gedbas_record(), account_id(key))
        changed = GedbasFile.parse(
            dict(gedbas_record(), number_of_families=9), account_id(key)
        )
        with (
            patch("gramps.gui.gedbas.gedbas_files", return_value=(file,)) as listing,
            patch("gramps.gui.gedbas.publish_gedbas", return_value=42) as publish,
        ):
            for mode in ("remote", "selection", "unchanged"):
                listing.return_value = (file,)
                panel.key.set_text(key)
                action(panel, "Load my files").clicked()
                self.wait_publication(panel)
                self.assertEqual(panel.key.get_text(), "")
                self.assertEqual(panel.destination.get_active_id(), "new")
                self.assertTrue(panel.destination.set_active_id("42"))
                panel.key.set_text(gedbas_key("1"))
                panel.prepare.clicked()
                assert panel.confirmation is not None
                panel.confirmation.set_text("42")
                panel.consent.set_active(True)
                self.assertFalse(panel.send.get_sensitive())
                panel.key.set_text(key)
                panel.confirmation.set_text("042")
                panel.consent.set_active(True)
                self.assertFalse(panel.send.get_sensitive())
                panel.confirmation.set_text("42")
                self.assertTrue(panel.send.get_sensitive())
                if mode == "remote":
                    listing.return_value = (changed,)
                panel.send.clicked()
                if mode == "selection":
                    self.ui.get_active.return_value = None
                self.wait_publication(panel)
                self.ui.get_active.return_value = self.person.handle
                if mode != "unchanged":
                    publish.assert_not_called()
                    self.assertIn("Nothing was published", panel.status.get_text())
            self.assertEqual(listing.call_count, 6)
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[1].target, file)
            self.assertFalse(panel.files)

    def test_gedbas_retired_card_discards_pending_listing(self) -> None:
        """Closing a card while the worker runs must never revive the selection."""
        panel = self.gedbas_panel()
        started = Event()
        finished = Event()

        def listing(key: str, cancelled: Event) -> tuple[GedbasFile, ...]:
            """Keep the listing in flight until the user closes the card."""
            started.set()
            cancelled.wait(5)
            finished.set()
            return ()

        with patch("gramps.gui.gedbas.gedbas_files", side_effect=listing):
            panel.key.set_text(gedbas_key())
            action(panel, "Load my files").clicked()
            self.assertTrue(started.wait(5))
            token = panel.pending
            assert token is not None
            panel.destroy()
            self.assertTrue(token.is_set())
            self.assertIsNone(panel.pending)
            self.assertFalse(panel.files)
            self.assertTrue(panel.closed)
            self.assertTrue(finished.wait(5))

    def test_gedbas_keyboard_review_and_hidden_credentials(self) -> None:
        """Reach the review by keyboard and clear masked credentials on leaving it."""
        panel = self.gedbas_panel()
        directory = panel.get_ancestor(ServiceDirectory)
        assert isinstance(directory, ServiceDirectory)
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(directory)
        window.add(scroll)
        window.set_default_size(320, 480)
        window.show_all()
        panel.key.set_text(gedbas_key())
        panel.title.set_text("Fictional title")
        panel.description.set_text("Fictional description")
        panel.prepare.clicked()
        panel.consent.set_active(True)
        view = next(
            widget for widget in descendants(panel) if isinstance(widget, Gtk.TextView)
        )
        self.assertFalse(view.get_accepts_tab())
        self.assertIs(window.get_focus(), view)
        event = Gdk.Event.new(Gdk.EventType.FOCUS_CHANGE)
        surface = window.get_window()
        assert surface is not None
        event.focus_change.window = surface
        for direction, expected in (
            (Gtk.DirectionType.TAB_FORWARD, panel.consent),
            (Gtk.DirectionType.TAB_FORWARD, panel.send),
            (Gtk.DirectionType.TAB_BACKWARD, panel.consent),
        ):
            previous = window.get_focus()
            assert previous is not None
            event.focus_change.in_ = True
            previous.send_focus_change(event)
            self.assertTrue(window.child_focus(direction))
            event.focus_change.in_ = False
            previous.send_focus_change(event)
            self.assertIs(window.get_focus(), expected)
        self.assertLessEqual(panel.get_preferred_width()[0], 320)
        directory.hide()
        self.assertFalse(panel.key.get_text())
        self.assertIsNone(panel.preview)

    def test_zoomed_actions_keep_labels_and_keyboard_targets(self) -> None:
        """Fit import and attribution actions without shrinking the text or hit area."""
        screen = Gdk.Screen.get_default()
        assert screen is not None
        style = Gtk.CssProvider()
        style.load_from_data(b"* { font-size: 26px; }")
        Gtk.StyleContext.add_provider_for_screen(
            screen, style, Gtk.STYLE_PROVIDER_PRIORITY_USER
        )
        self.addCleanup(Gtk.StyleContext.remove_provider_for_screen, screen, style)
        directory = ServiceDirectory(self.state, self.ui, Mock())
        self.addCleanup(directory.destroy)
        directory.show_all()
        directory.choice.set_active_id("Gramps Web")
        directory.task.set_active_id("xml")
        self.panel.method.set_active_id("trove")
        for view, title in (
            (directory, "Clear filters"),
            (directory, "Import downloaded file"),
            (directory, "Prepare Gramps XML"),
            (self.panel, "Data sourced from Trove"),
        ):
            with self.subTest(title=title):
                control = action(view, title)
                self.assertTrue(control.get_can_focus())
                caption = control.get_child()
                assert isinstance(caption, Gtk.Label)
                self.assertTrue(caption.get_line_wrap())
                self.assertGreaterEqual(
                    control.get_preferred_height_for_width(260)[0], 44
                )
                self.assertLessEqual(view.get_preferred_width()[0], 320)

    def test_service_browser_does_not_dispatch_or_leak_consent(self) -> None:
        """Filter and select the same route with both native selectors offline."""
        switch = Mock()
        directory = ServiceDirectory(self.state, self.ui, switch)
        self.addCleanup(directory.destroy)
        directory.show_all()
        with patch("gramps.gui.recordsearch.search_records") as request:
            directory.browser.get_selection().select_path(
                Gtk.TreePath.new_from_indices([1])
            )
            self.assertEqual(directory.choice.get_active(), 1)
            directory.filter.set_text("WikiTree")
            self.assertEqual(directory.choice.get_active_id(), "WikiTree")
            directory.filter.set_text("no fictional provider")
            self.assertFalse(directory.details.get_children())
            directory.reset.clicked()
            self.assertTrue(directory.choice.set_active_id("Geni"))
            model, node = directory.browser.get_selection().get_selected()
            assert node is not None
            self.assertEqual(model[node][0], "Geni")
            request.assert_not_called()
            switch.assert_not_called()

    def test_directory_tasks_match_offered_routes(self) -> None:
        """Find the same provider actions by task without opening an account."""
        switch = Mock()
        directory = ServiceDirectory(self.state, self.ui, switch)
        self.addCleanup(directory.destroy)
        directory.show_all()
        self.assertFalse(directory.reset.get_visible())
        self.assertEqual(len(directory.task.get_model()), len(ServiceTask))
        keyed = {
            "ape_records",
            "trove",
            "europeana",
            "dpla",
            "nara",
            "geni",
            "publication_people",
        }
        with patch("gramps.gui.recordsearch.search_records") as request:
            for task, expected in (
                (ServiceTask.SEARCH, {item.name for item in SERVICES if item.search}),
                (ServiceTask.ACCOUNT, {"FamilySearch"}),
                (ServiceTask.HINTS, {"FamilySearch", "Open Archives / Open Archieven"}),
                (ServiceTask.PROFILE, {"WikiTree", "Geni"}),
                (
                    ServiceTask.KEY,
                    {item.name for item in SERVICES if item.search in keyed},
                ),
                (
                    ServiceTask.NO_KEY,
                    {
                        item.name
                        for item in SERVICES
                        if item.search and item.search not in keyed
                    },
                ),
                (
                    ServiceTask.COMPARE,
                    {item.name for item in SERVICES if Transfer.IMPORT in item.files},
                ),
                (ServiceTask.INDEX, {"FreeBMD"}),
                (
                    ServiceTask.EXCHANGE,
                    {item.name for item in SERVICES if item.files == Transfer.BOTH},
                ),
                (
                    ServiceTask.GEDCOM,
                    {item.name for item in SERVICES if Transfer.EXPORT in item.files},
                ),
                (ServiceTask.XML, {"Betty", "Gramps Web"}),
                (ServiceTask.PUBLISH, {"GEDBAS"}),
                (
                    ServiceTask.CONDITIONAL,
                    {"TribalPages", "OneGreatFamily", "Treelines"},
                ),
            ):
                with self.subTest(task=task):
                    self.assertTrue(directory.task.set_active_id(task.value))
                    self.assertEqual(
                        {row[0] for row in directory.choice.get_model()}, expected
                    )
                    self.assertTrue(directory.reset.get_visible())
                    self.assertIn(str(len(expected)), directory.status.get_text())
                    self.assertIn(directory.choice.get_active_id(), expected)
            directory.task.set_active_id("key")
            directory.filter.set_text("trove")
            self.assertEqual(directory.choice.get_active_id(), "Trove")
            self.assertTrue(
                any(
                    isinstance(child, Gtk.Label) and "API key" in child.get_text()
                    for child in directory.details.get_children()
                )
            )
            request.assert_not_called()
            switch.assert_not_called()
            action(directory, "Search records").clicked()
            switch.assert_called_once_with("trove")
            request.assert_not_called()

    def test_provider_cards_route_without_sending_or_carrying_consent(self) -> None:
        """Exercise the actual notebook, including retired pages and a repeated route."""
        from gramps.plugins.view.connections import ConnectionsView

        self.addCleanup(
            config.set, "familysearch.enable", config.get("familysearch.enable")
        )
        config.set("familysearch.enable", False)
        view = object.__new__(ConnectionsView)
        view.dbstate, view.uistate = self.state, self.ui
        view.selected_provider = "Geni"
        view.tabs = None
        view.activity = []
        view.signing_out = False
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)

        def current_tabs() -> Gtk.Notebook:
            """Require the live notebook after initial display or a tree change."""
            assert view.tabs is not None
            return view.tabs

        with (
            patch("gramps.gui.recordsearch.search_records") as request,
            patch.object(self.database, "get_dbname", return_value="Fictional tree"),
        ):
            window.add(view.build_widget())
            window.show_all()
            tabs = current_tabs()
            accounts, hints, _, _, search, directory = tabs.get_children()
            assert isinstance(directory, ServiceDirectory)
            assert isinstance(search, RecordSearch)
            directory.task.set_active_id("hints")
            tabs.set_current_page(tabs.page_num(directory))
            directory.choice.set_active_id("FamilySearch")
            action(directory, "Open FamilySearch account").clicked()
            self.assertEqual(tabs.get_current_page(), tabs.page_num(accounts))
            self.assertEqual(
                view.provider_cards.get_visible_child_name(), "FamilySearch"
            )
            self.assertFalse(action(view.provider_cards, "Sign in").get_sensitive())
            self.assertEqual(directory.task.get_active_id(), "hints")
            tabs.set_current_page(tabs.page_num(directory))
            action(directory, "Review FamilySearch hints").clicked()
            self.assertEqual(tabs.get_current_page(), tabs.page_num(hints))
            action(hints, "Find Open Archives matches").clicked()
            self.assertEqual(tabs.get_current_page(), tabs.page_num(search))
            self.assertEqual(search.method.get_active_id(), "match")
            self.assertEqual(search.entries["birth"].get_text(), "")
            self.assertFalse(search.consent.get_active())
            for name, label, method in (
                ("Open Archives / Open Archieven", "Find matches", "match"),
                ("WikiTree", "Find profile by ID", "wiki_id"),
                ("WikiTree", "Search by name", "wiki"),
                (
                    "Genealogy Online / Genealogie Online",
                    "Compare a publication",
                    "genealogy_online",
                ),
                ("Geni", "Find profile by ID", "geni"),
                (
                    "Genealogy Online / Genealogie Online",
                    "Search a publication by name",
                    "publication_people",
                ),
                ("Geni", "Search by name", "geni_search"),
            ):
                with self.subTest(provider=name, method=method):
                    tabs.set_current_page(tabs.page_num(accounts))
                    select = view.provider_rows[name].get_children()[0]
                    assert isinstance(select, Gtk.Button)
                    self.assertIn(
                        name.partition(" / ")[0], select.get_accessible().get_name()
                    )
                    select.clicked()
                    self.assertIs(view.tabs, tabs)
                    card = view.provider_cards.get_visible_child()
                    assert card is not None
                    self.assertEqual(view.provider_cards.get_visible_child_name(), name)
                    action(card, label).clicked()
                    self.assertEqual(tabs.get_current_page(), tabs.page_num(search))
                    self.assertEqual(search.method.get_active_id(), method)
                    self.assertIs(window.get_focus(), search.entries["terms"])
                    self.assertEqual(search.entries["terms"].get_text(), "")
                    self.assertFalse(search.consent.get_active())
                    search.entries["terms"].set_text("Fictionalzz")
                    search.consent.set_active(True)
            assert search.key_field is not None
            token = search.key_field[1]
            token.set_text("fictional-secret")
            search.consent.set_active(True)
            tabs.set_current_page(tabs.page_num(accounts))
            self.assertEqual(token.get_text(), "")
            assert card is not None
            action(card, "View service options").clicked()
            self.assertEqual(tabs.get_current_page(), tabs.page_num(directory))
            self.assertEqual(directory.choice.get_active_id(), "Geni")
            action(directory, "Search by name").clicked()
            self.assertEqual(search.entries["terms"].get_text(), "")
            self.assertFalse(search.consent.get_active())
            self.assertEqual(search.key_field[1].get_text(), "")
            tabs.set_current_page(tabs.page_num(directory))
            directory.open_search("not-a-method")
            self.assertEqual(tabs.get_current_page(), tabs.page_num(directory))
            view.build_tree()
            directory.open_search("wiki")
            assert directory.open_section is not None
            directory.open_section(ServiceTask.ACCOUNT)
            replacement = current_tabs()
            self.assertIsNot(replacement, tabs)
            self.assertIsInstance(
                replacement.get_nth_page(replacement.get_current_page()),
                ServiceDirectory,
            )
            self.assertEqual(view.selected_provider, "Geni")
            request.assert_not_called()
            self.ui.viewmanager.login.assert_not_called()

    def test_directory_combined_filters_and_keyboard_reset(self) -> None:
        """Preserve a visible selection and retire hidden local previews."""
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        directory = ServiceDirectory(self.state, self.ui, Mock())
        window.add(directory)
        window.show_all()
        self.assertTrue(directory.choice.set_active_id("Family Echo"))
        panel = next(
            child
            for child in directory.details.get_children()
            if isinstance(child, EchoPanel)
        )
        directory.task.set_active_id("compare")
        directory.filter.set_text("ECHO   familyecho.com")
        self.assertEqual(directory.choice.get_active_id(), "Family Echo")
        self.assertIn(panel, directory.details.get_children())
        self.assertFalse(panel.closed)
        self.assertEqual(directory.status.get_text(), "1 matching service")
        directory.task.set_active_id("xml")
        self.assertTrue(panel.closed)
        self.assertFalse(directory.choice.get_sensitive())
        self.assertFalse(directory.details.get_children())
        self.assertIn("No matching services", directory.status.get_text())
        directory.reset.grab_focus()
        directory.reset.clicked()
        self.assertIs(window.get_focus(), directory.filter)
        self.assertEqual(directory.filter.get_text(), "")
        self.assertEqual(directory.task.get_active_id(), "all")
        self.assertTrue(directory.choice.get_sensitive())
        self.assertEqual(len(directory.choice.get_model()), 60)
        self.assertFalse(directory.reset.get_visible())
        self.assertEqual(
            [match.name for match in matching_services("tróve", ServiceTask.KEY)],
            ["Trove"],
        )

    def test_directory_matches_only_the_address_host(self) -> None:
        """Ignore record details and never infer a provider from a path."""
        link = "https://MYHERITAGE.com/tree/fictional?name=Other#record"
        self.assertEqual(
            [item.name for item in matching_services(link, ServiceTask.EXCHANGE)],
            ["MyHeritage"],
        )
        self.assertFalse(matching_services(link, ServiceTask.KEY))
        for invalid in (
            "https://[",
            "https://example.invalid/myheritage.com",
            "https://myheritage.com.example.invalid",
            "https://example.invalid@myheritage.com",
        ):
            self.assertFalse(matching_services(invalid, ServiceTask.ALL))

    def test_directory_does_not_imply_remote_access(self) -> None:
        """Every service is reachable without probing, including conditional names."""
        switch = Mock()
        with patch("gramps.gui.recordsearch.search_records") as request:
            directory = ServiceDirectory(self.state, self.ui, switch)
            self.addCleanup(directory.destroy)
            directory.show_all()
            self.assertEqual(len({item.name for item in SERVICES}), 60)
            self.assertEqual(sum(item.conditional for item in SERVICES), 3)
            for service in SERVICES:
                self.assertTrue(directory.choice.set_active_id(service.name))
                if service.conditional:
                    self.assertEqual(service.files, Transfer.NONE)
                    self.assertFalse(service.search)
                self.assertLessEqual(directory.get_preferred_width()[0], 360)
            directory.filter.set_text("archieven")
            action(directory, "Find matches").clicked()
            switch.assert_called_once_with("match")
            directory.filter.set_text("DPLA")
            action(directory, "Search records").clicked()
            switch.assert_called_with("dpla")
            directory.filter.set_text("Gallica")
            action(directory, "Search records").clicked()
            switch.assert_called_with("gallica")
            directory.filter.set_text("Archives Portal Europe")
            action(directory, "Search records").clicked()
            switch.assert_called_with("ape_records")
            action(directory, "Search names").clicked()
            switch.assert_called_with("ape_names")
            directory.filter.set_text("FreeBMD")
            action(directory, "Review CSV or TSV").clicked()
            switch.assert_called_with("freebmd")
            self.assertEqual(
                action(directory, "Import GEDCOM").get_action_name(), "win.Import"
            )
            directory.filter.set_text("Ancestry")
            action(directory, "Compare local GEDCOM").clicked()
            switch.assert_called_with("gedcom")
            directory.filter.set_text("Unlisted fictional service")
            self.assertFalse(directory.details.get_children())
            self.assertTrue(directory.status.get_text())
            request.assert_not_called()
