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
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.dbstate import DbState
from gramps.gen.lib import Date, Event as LifeEvent, EventRef, EventType, Person
from gramps.gen.utils.hints import HintHistory
from gramps.gen.utils.recordsearch import (
    SearchPage,
    SearchQuery,
    parse_page,
    parse_participants,
)
from gramps.gen.utils.services import SERVICES, Transfer
from gramps.gui.recordsearch import EchoPanel, RecordSearch, ServiceDirectory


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
        self.state.db = make_database("sqlite")
        self.state.db.load(folder.name)
        self.addCleanup(self.state.db.close)
        self.ui = Mock()
        self.ui.get_history.return_value = None
        self.person = Person()
        self.person.get_primary_name().set_first_name("Local-only Fictionalzz")
        with DbTxn("Fictional people", self.state.db) as transaction:
            self.state.db.add_person(self.person, transaction)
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
            self.state.db.undo()
            self.assertEqual(self.state.db.get_number_of_citations(), 0)
            request.assert_called_once()

    def test_keyed_search_consent_and_retirement(self) -> None:
        """Keep a single masked key outside the query and reset it on service change."""
        with patch(
            "gramps.gui.recordsearch.search_records",
            return_value=SearchPage((), 0, 0, None),
        ) as search:
            for method in ("trove", "europeana", "nara"):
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
                    entry.set_text("fictional-key")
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
                    self.assertNotIn("fictional-key", repr(search.call_args))
                    self.assertNotIn("fictional-key", self.panel.status.get_text())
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

    def test_family_echo_preview_consent_and_stale_reply(self) -> None:
        """A click approves one reviewed projection, not automatic browser access."""
        with DbTxn("Fictional death", self.state.db) as transaction:
            event = LifeEvent()
            event.set_type(EventType(EventType.DEATH))
            recorded = Date()
            recorded.set_yr_mon_day(1844, 3, 6)
            event.set_date_object(recorded)
            self.state.db.add_event(event, transaction)
            link = EventRef()
            link.set_reference_handle(event.handle)
            self.person.set_death_ref(link)
            self.state.db.commit_person(self.person, transaction)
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

    def test_zoomed_actions_keep_labels_and_keyboard_targets(self) -> None:
        """Fit import and attribution actions without shrinking the text or hit area."""
        screen = Gdk.Screen.get_default()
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
        self.panel.method.set_active_id("trove")
        for view, title in (
            (directory, "Import downloaded file"),
            (directory, "Prepare Gramps XML"),
            (self.panel, "Data sourced from Trove"),
        ):
            with self.subTest(title=title):
                control = action(view, title)
                self.assertTrue(control.get_can_focus())
                self.assertTrue(control.get_child().get_line_wrap())
                self.assertGreaterEqual(
                    control.get_preferred_height_for_width(260)[0], 44
                )
                self.assertLessEqual(view.get_preferred_width()[0], 320)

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
            directory.filter.set_text("Unlisted fictional service")
            self.assertFalse(directory.details.get_children())
            self.assertTrue(directory.status.get_text())
            request.assert_not_called()
