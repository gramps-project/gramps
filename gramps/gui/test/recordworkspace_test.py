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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Exercise record search and inspector isolation on a disposable SQLite tree."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from tempfile import TemporaryDirectory
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
import unittest
from unittest.mock import Mock, call, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GdkPixbuf, Gio, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen import lib
from gramps.gen.config import config
from gramps.gen.const import _
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import ValidationError
from gramps.gen.filters import FilterList, GenericFilterFactory
from gramps.gen.types import (
    AnyHandle,
    EventHandle,
    NoteHandle,
    PersonHandle,
    SourceHandle,
)
from gramps.gen.utils.research import CitationTarget, attach_citation_to_people
from gramps.gen.utils.researchplan import Coverage
from gramps.gui.recordworkspace import (
    RECORD_VIEWS,
    RecordInspector,
    RetryableBacklinks,
    RecordSearch,
    OriginalImagePreview,
    ResearchDesk,
    SearchRecord,
    note_preview,
    person_avatar,
    person_evidence,
    family_union_text,
    person_lifespan,
    open_record,
    search_records,
)
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.gramplet.notes import Notes
from gramps.plugins.view.evidenceworkspace import EvidenceWorkspaceView
from gramps.gui.widgets.grampletbar import GrampletBar
from gramps.gui.uimanager import UIManager
from gramps.gui.dnainspector import dna_pages, choice_label
from gramps.gui.placeinspector import place_pages, show_place_map
from gramps.gui.eventinspector import (
    EventParticipation,
    event_participations,
    resolve_participation,
    edit_participation,
    event_pages,
    participation_card,
)
from gramps.gui.dnainspector import capture_dna_segment_view_state, dna_pages
from gramps.gui.evidenceinspector import (
    evidence_pages,
    confidence_text,
    new_source_citation,
    reuse_citation,
    source_repositories,
)
from gramps.gui.evidencereader import EvidenceReader
from gramps.gui.researchassistant import ResearchAssistant
from gramps.gui.familyinspector import (
    FamilyChild,
    edit_child,
    family_children,
    family_pages,
    resolve_child,
)
from gramps.gui.undohistory import UndoHistory


def history_transaction(timestamp: int) -> SimpleNamespace:
    """Create one identifiable fictional queue entry."""
    return SimpleNamespace(
        timestamp=timestamp, get_description=lambda: "Fictional change"
    )


def capture_history_fixture(history: UndoHistory) -> None:
    """Capture both complete fictional queues without weakening native guards."""
    history._displayed_undo = tuple(history.undodb.undoq)
    history._displayed_redo = tuple(history.undodb.redoq)
    history._displayed_marker = bool(history.undodb.undo_history_timestamp)
    history._history_stamp = history.queue_stamp()


def initialise_history_fixture(history: UndoHistory) -> None:
    """Supply current constructor state while retaining production checks."""
    history._database_id = history.db.get_dbid()
    history._retired = False
    history._operating = False
    history._history_uncertain = False
    history._last_operation_status = ""
    history._readers = []
    history.read_button = Gtk.Button()
    history.status_label = Gtk.Label()
    history.refresh_button = Gtk.Button()
    capture_history_fixture(history)


def move_history_fixture(
    history: UndoHistory, update_history: bool, undo: bool = True
) -> bool:
    """Move the exact native-style tail entry for one successful step."""
    if update_history:
        raise AssertionError("Range dispatch must pass False")
    source = history.undodb.undoq if undo else history.undodb.redoq
    destination = history.undodb.redoq if undo else history.undodb.undoq
    if not source:
        return False
    destination.append(source.pop())
    history.undodb.undo_count = len(history.undodb.undoq)
    history.undodb.redo_count = len(history.undodb.redoq)
    return True


def visible_text(widget: Gtk.Widget) -> str:
    """Collect literal widget text for privacy and tree-switch assertions."""
    text = widget.get_text() if isinstance(widget, Gtk.Label) else ""
    if isinstance(widget, Gtk.Container):
        text += "\n".join(visible_text(child) for child in widget.get_children())
    return text


# -------------------------------------------------------------------------
# RecordWorkspaceTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class RecordWorkspaceTest(unittest.TestCase):
    """Use real objects, transactions and signals without an installed profile."""

    def setUp(self) -> None:
        """Seed all primary types plus a tag in a new temporary backend."""
        self.directory = TemporaryDirectory()
        (Path(self.directory.name) / "name.txt").write_text(
            "Fictional test tree", encoding="utf-8"
        )
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.state = DbState()
        self.state.db = self.database
        self.objects: dict[str, Any] = {}
        with DbTxn("Fictional search fixtures", self.database) as txn:
            for kind in RECORD_VIEWS:
                record = getattr(lib, kind)()
                if kind == "Person":
                    record.get_primary_name().set_first_name("Fictional <person>")
                    attribute = lib.Attribute()
                    attribute.set_type("_FSFTID")
                    attribute.set_value("ABCD-123")
                    record.add_attribute(attribute)
                elif kind == "Tag":
                    record.set_name("Fictional tag")
                self.database.method("add_%s", kind)(record, txn)
                self.objects[kind] = record
        self.window = Gtk.Window()
        self.hpane = Gtk.Box()
        self.manager = SimpleNamespace(
            window=self.window,
            dbstate=self.state,
            hpane=self.hpane,
            uistate=Mock(),
            tags=Mock(),
            active_page=SimpleNamespace(
                navigation_type=lambda: "Person", navigation_group=lambda: 0
            ),
        )
        self.manager.uistate.get_active.return_value = self.objects["Person"].handle
        self.manager.uistate.viewmanager = self.manager
        self.widgets: list[Gtk.Widget] = []

    def tearDown(self) -> None:
        """Release callbacks and the test database before deleting its directory."""

        def destroy(widget: Any) -> None:
            """Destroy GTK controls and nested control collections safely."""
            if isinstance(widget, Gtk.Widget):
                widget.destroy()
            elif isinstance(widget, (list, tuple)):
                for child in widget:
                    destroy(child)

        for widget in self.widgets:
            destroy(widget)
        self.window.destroy()
        self.hpane.destroy()
        self.database.close()
        self.directory.cleanup()

    def record_view_page(
        self,
        view_id: str = "personlistview",
        kind: str = "Person",
        group: int | None = 7,
    ) -> SimpleNamespace:
        """Create a fictional registered record view with a stable nav group."""
        return SimpleNamespace(
            pdata=SimpleNamespace(id=view_id),
            navigation_type=Mock(return_value=kind),
            navigation_group=Mock(return_value=group),
        )

    def register_person_view(self) -> None:
        """Expose only the native Person list as the registered destination."""
        self.manager.get_views = lambda: [
            [(SimpleNamespace(id="personlistview"), None)]
        ]

    def test_open_record_rejects_fallback_and_wrong_active_view(self) -> None:
        """A fallback or another active view never receives record history."""
        self.register_person_view()
        fallback = self.record_view_page(view_id="dummyview")
        self.manager.goto_page = Mock(return_value=fallback)
        self.manager.active_page = fallback

        self.assertFalse(
            open_record(self.manager, "Person", self.objects["Person"].handle)
        )
        self.manager.uistate.set_active.assert_not_called()

        target = self.record_view_page()
        wrong = self.record_view_page(view_id="familyview", kind="Family")
        self.manager.goto_page = Mock(return_value=target)
        self.manager.active_page = wrong
        self.assertFalse(
            open_record(self.manager, "Person", self.objects["Person"].handle)
        )
        self.manager.uistate.set_active.assert_not_called()

    def test_open_record_rejects_tree_switch_and_deleted_target(self) -> None:
        """Navigation cannot route a stale tree or deleted handle into history."""
        self.register_person_view()
        target = self.record_view_page()
        replacement_tree = SimpleNamespace(is_open=lambda: True)
        original_database = self.database

        def switch_tree(category: int, index: int) -> Any:
            """Switch the live database while the requested view is opening."""
            self.manager.active_page = target
            self.manager.dbstate.db = replacement_tree
            return target

        self.manager.goto_page = Mock(side_effect=switch_tree)
        self.manager.active_page = target
        self.assertFalse(
            open_record(self.manager, "Person", self.objects["Person"].handle)
        )
        self.manager.uistate.set_active.assert_not_called()
        self.manager.dbstate.db = original_database

        self.manager.goto_page = Mock(return_value=target)
        with patch(
            "gramps.gui.recordworkspace.record_object",
            side_effect=[self.objects["Person"], None],
        ):
            self.assertFalse(
                open_record(self.manager, "Person", self.objects["Person"].handle)
            )
        self.manager.uistate.set_active.assert_not_called()

    def test_open_record_requires_matching_navigation_type_and_group(self) -> None:
        """A registered page must expose the record kind and a usable group."""
        self.register_person_view()
        for target in (
            self.record_view_page(kind="Family"),
            self.record_view_page(group=None),
        ):
            with self.subTest(target=target):
                self.manager.goto_page = Mock(return_value=target)
                self.manager.active_page = target
                self.assertFalse(
                    open_record(self.manager, "Person", self.objects["Person"].handle)
                )
        self.manager.uistate.set_active.assert_not_called()

    def test_open_record_activates_exact_handle_in_registered_group(self) -> None:
        """A valid native or add-on group receives the exact record identity."""
        self.register_person_view()
        target = self.record_view_page(group=42)
        self.manager.goto_page = Mock(return_value=target)
        self.manager.active_page = target

        self.assertTrue(
            open_record(self.manager, "Person", self.objects["Person"].handle)
        )

        self.manager.uistate.set_active.assert_called_once_with(
            self.objects["Person"].handle, "Person", 42
        )

    def test_record_search_failure_keeps_query_results_and_guidance(self) -> None:
        """Failed navigation leaves the current search available for recovery."""
        search = RecordSearch(self.manager)
        self.widgets.append(search)
        search.search.set_text("Fictional <person>")
        row = Gtk.Label(label="Fictional result")
        search.results.add(row)
        entry = SearchRecord(
            "Person", self.objects["Person"].handle, "Fictional result", "fictional"
        )

        with patch("gramps.gui.recordworkspace.open_record", return_value=False):
            search.cb_open(None, entry, False)

        self.assertTrue(search.get_visible())
        self.assertEqual(search.search.get_text(), "Fictional <person>")
        self.assertIn("registered view", search.status.get_text())
        result_rows = search.results.get_children()
        self.assertEqual(len(result_rows), 1)
        self.assertIs(result_rows[0].get_child(), row)

    def event_reference_fixture(self) -> list[EventParticipation]:
        """Attach distinct personal and family participations to one shared event."""
        event = self.objects["Event"]
        person = self.objects["Person"]
        family = self.objects["Family"]
        first = lib.EventRef()
        first.ref = event.handle
        first.set_role(lib.EventRoleType.PRIMARY)
        second = lib.EventRef()
        second.ref = event.handle
        second.set_role("Fictional <custom> witness")
        second.set_privacy(True)
        second.add_note(self.objects["Note"].handle)
        second.add_citation(self.objects["Citation"].handle)
        attribute = lib.Attribute()
        attribute.set_type("Fictional participation attribute")
        attribute.set_value("Reference-only value")
        attribute.set_privacy(True)
        attribute.add_citation(self.objects["Citation"].handle)
        second.add_attribute(attribute)
        person.set_event_ref_list([first, second])
        shared = lib.EventRef()
        shared.ref = event.handle
        shared.set_role(lib.EventRoleType.FAMILY)
        family.add_event_ref(shared)
        with DbTxn("Fictional participations", self.database) as txn:
            self.database.commit_person(person, txn)
            self.database.commit_family(family, txn)
        return [
            EventParticipation.capture(person, 0),
            EventParticipation.capture(person, 1),
            EventParticipation.capture(family, 0),
        ]

    def test_event_participations_preserve_repeated_owners_and_evidence(self) -> None:
        """Backlinks identify owners; distinct references and their evidence survive."""
        targets = self.event_reference_fixture()
        person = self.objects["Person"]
        before = deepcopy(person.serialize())
        actual = event_participations(self.database, self.objects["Event"].handle)
        self.assertIsNotNone(actual)
        assert actual is not None
        self.assertCountEqual(
            [(item.kind, item.owner_handle, item.index) for item in actual],
            [(item.kind, item.owner_handle, item.index) for item in targets],
        )
        witness = next(
            item for item in actual if item.kind == "Person" and item.index == 1
        )
        self.assertEqual(
            witness.reference.serialize(), targets[1].reference.serialize()
        )
        self.assertEqual(person.serialize(), before)
        person.get_event_ref_list()[1].add_citation("different")
        self.assertNotIn("different", witness.reference.get_citation_list())

    def test_participation_actions_name_owner_role_and_reference_position(self) -> None:
        """Repeated actions are distinguishable without changing their targets."""
        targets = self.event_reference_fixture()
        person = self.objects["Person"]
        refs = person.get_event_ref_list()
        for reference in refs:
            reference.set_role("Witness")
        person.set_event_ref_list(refs)

        duplicate_name = lib.Person()
        duplicate_name.get_primary_name().set_first_name("Fictional <person>")
        duplicate_ref = lib.EventRef()
        duplicate_ref.ref = self.objects["Event"].handle
        duplicate_ref.set_role("Witness, Ōtaki [archive]")
        duplicate_name.add_event_ref(duplicate_ref)
        with DbTxn("Add fictional same-name event participant", self.database) as txn:
            self.database.commit_person(person, txn)
            self.database.add_person(duplicate_name, txn)

        actual = event_participations(self.database, self.objects["Event"].handle)
        assert actual is not None
        person_targets = [
            target
            for target in actual
            if target.kind == "Person" and target.owner_handle == person.handle
        ]
        other_target = next(
            target
            for target in actual
            if target.kind == "Person" and target.owner_handle == duplicate_name.handle
        )

        def action(target: EventParticipation, readonly: bool = False) -> Gtk.Button:
            """Build one real card button against the fictional open database."""
            card = participation_card(
                target,
                self.database,
                lambda _refs: Gtk.Label(label="Fictional owner link"),
                edit,
                readonly,
            )
            self.widgets.append(card)
            return next(
                child
                for child in card.get_children()
                if isinstance(child, Gtk.Button)
                and child.get_label() == "Edit participation"
            )

        edit = Mock(return_value="")
        person_buttons = [action(target) for target in person_targets]
        duplicate_button = action(other_target)
        names = [button.get_accessible().get_name() for button in person_buttons]
        duplicate_name_text = duplicate_button.get_accessible().get_name()
        self.assertEqual(len(set(names)), len(person_buttons))
        self.assertIn(f"[{person.gramps_id}]", names[0])
        self.assertIn("Witness, reference 1", names[0])
        self.assertIn("Witness, reference 2", names[1])
        self.assertIn(f"[{duplicate_name.gramps_id}]", duplicate_name_text)
        self.assertIn("Witness, Ōtaki [archive], reference 1", duplicate_name_text)

        person_buttons[1].clicked()
        edit.assert_called_once_with(person_targets[1])
        readonly_button = action(person_targets[0], readonly=True)
        self.assertFalse(readonly_button.get_sensitive())

    def test_event_reference_resolution_rejects_changed_and_ambiguous_targets(
        self,
    ) -> None:
        """No fallback may silently edit a different reference after a record change."""
        target = self.event_reference_fixture()[1]
        owner = resolve_participation(self.database, target)
        if not isinstance(owner, lib.Person):
            self.fail("Expected a person to own the selected participation")
        original = deepcopy(owner.serialize())
        variants = [
            list(reversed(owner.get_event_ref_list())),
            owner.get_event_ref_list()[:1],
            owner.get_event_ref_list() + [deepcopy(owner.get_event_ref_list()[1])],
        ]
        changed = deepcopy(owner.get_event_ref_list())
        changed[1].set_role("Changed role")
        variants.append(changed)
        for refs in variants:
            owner.set_event_ref_list(refs)
            with DbTxn("Change fictional participation", self.database) as txn:
                self.database.commit_person(owner, txn)
            self.assertIsNone(resolve_participation(self.database, target))
        owner.unserialize(original)
        with DbTxn("Restore fictional participation", self.database) as txn:
            self.database.commit_person(owner, txn)
            self.database.remove_event(target.reference.ref, txn)
        self.assertIsNone(resolve_participation(self.database, target))

    def test_event_pages_keep_evidence_ownership_and_never_write(self) -> None:
        """Shared facts and reference evidence remain labelled and separately linked."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        event.set_description("A fictional shared event")
        event.set_type("Custom <event>")
        event.add_note(self.objects["Note"].handle)
        before = deepcopy(event.serialize())

        def links_for_refs(refs: list[tuple[str, AnyHandle]]) -> Gtk.Box:
            """Keep fictional evidence links focusable in the navigation check."""
            links_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for kind, handle in refs:
                links_box.pack_start(
                    Gtk.LinkButton.new_with_label(handle, kind), False, False, 0
                )
            return links_box

        pages = event_pages(
            event,
            self.database,
            links_for_refs,
            Mock(return_value=""),
        )
        self.widgets.extend(widget for _, widget in pages)
        self.assertEqual(
            [title for title, _ in pages],
            ["Event", "Participants", "Evidence", "Attributes"],
        )
        self.assertIn("Custom <event>", visible_text(pages[0][1]))
        self.assertIn("Fictional <custom> witness", visible_text(pages[1][1]))
        self.assertIn("Private participation", visible_text(pages[1][1]))
        self.assertIn("Reference-only value", visible_text(pages[1][1]))
        self.assertIn("Private attribute", visible_text(pages[1][1]))
        self.assertNotIn("Reference-only value", visible_text(pages[2][1]))
        self.assertIn(
            "Evidence attached to the shared event", visible_text(pages[2][1])
        )
        evidence_headings = [
            widget
            for widget in pages[2][1].get_children()[1].get_children()
            if isinstance(widget, Gtk.Label)
            and widget.get_style_context().has_class("gramps-person-section")
        ]
        for heading in evidence_headings:
            self.assertIn(
                heading.get_text(),
                (
                    "Evidence attached directly to this record",
                    "Record citations",
                    "Record notes",
                ),
            )
            self.assertFalse(heading.get_selectable())
            self.assertFalse(heading.get_can_focus())
            self.assertEqual(heading.get_accessible().get_name(), heading.get_text())

        def descendants(widget: Gtk.Widget) -> list[Gtk.Widget]:
            """Collect the evidence page widgets without layout assumptions."""
            found = [widget]
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    found.extend(descendants(child))
            return found

        note_links = [
            widget
            for widget in descendants(pages[2][1])
            if isinstance(widget, Gtk.LinkButton)
        ]
        self.assertTrue(note_links)
        self.assertTrue(all(link.get_can_focus() for link in note_links))
        self.assertEqual(event.serialize(), before)

    def test_event_tab_traversal_skips_captions_and_keeps_evidence_reachable(
        self,
    ) -> None:
        """Tab moves through values/actions, not labels used only as captions."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        event.set_description("Fictional copyable description")
        attribute = lib.Attribute()
        attribute.set_type("Fictional <custom> attribute")
        attribute.set_value("Fictional copyable attribute value")
        event.add_attribute(attribute)
        before = deepcopy(event.serialize())

        def links_for_refs(refs: list[tuple[str, AnyHandle]]) -> Gtk.Box:
            """Make every linked record a real keyboard-focus target."""
            links_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for kind, handle in refs:
                links_box.pack_start(
                    Gtk.LinkButton.new_with_label(handle, kind + " link"),
                    False,
                    False,
                    0,
                )
            return links_box

        pages = event_pages(event, self.database, links_for_refs, Mock(return_value=""))
        self.widgets.extend(widget for _, widget in pages)
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for _title, page in pages:
            host.pack_start(page, False, False, 0)
        self.window.add(host)
        self.window.set_default_size(500, 700)
        self.window.show_all()
        self.window.present()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

        def descendants(widget: Gtk.Widget) -> list[Gtk.Widget]:
            """Inspect focus targets without depending on layout coordinates."""
            result = [widget]
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    result.extend(descendants(child))
            return result

        widgets = descendants(host)
        labels = {
            widget.get_text(): widget
            for widget in widgets
            if isinstance(widget, Gtk.Label)
        }
        static_captions = (
            "Record ID",
            "Type",
            "Description",
            "Date",
            "Place at the event date",
            "Role",
            "Evidence attached directly to this record",
            "Record citations",
            "Record notes",
            "Evidence attached to the shared event",
            "Media",
            "Tags",
        )
        for caption in static_captions:
            with self.subTest(caption=caption):
                label = labels[caption]
                self.assertFalse(label.get_selectable())
                self.assertFalse(label.get_can_focus())
                self.assertEqual(label.get_accessible().get_name(), caption)

        custom_type = labels["Fictional <custom> attribute"]
        custom_value = labels["Fictional copyable attribute value"]
        role_value = labels["Fictional <custom> witness"]
        for value in (custom_type, custom_value, role_value):
            self.assertTrue(value.get_selectable())
            self.assertTrue(value.get_can_focus())

        link = next(
            widget
            for widget in widgets
            if isinstance(widget, Gtk.LinkButton)
            and widget.get_label() == "Person link"
        )
        link.grab_focus()
        self.assertTrue(link.has_focus())

        def traverse(direction: Gtk.DirectionType) -> Gtk.Widget | None:
            """Run GTK's native forward or reverse tab-focus traversal."""
            self.assertTrue(self.window.child_focus(direction))
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            return self.window.get_focus()

        focus_order: list[Gtk.Widget] = [link]
        for _ in range(len(widgets) + 2):
            focused = traverse(Gtk.DirectionType.TAB_FORWARD)
            if focused is None or focused is link or focused in focus_order:
                break
            focus_order.append(focused)
        self.assertIn(custom_type, focus_order)
        self.assertIn(custom_value, focus_order)
        self.assertIn(role_value, focus_order)
        self.assertTrue(
            any(
                isinstance(widget, Gtk.Button)
                and widget.get_label() == "Edit participation"
                for widget in focus_order
            )
        )
        self.assertFalse(any(labels[name] in focus_order for name in static_captions))

        expander = next(
            widget
            for widget in widgets
            if isinstance(widget, Gtk.Expander)
            and widget.get_label() == "Participation evidence"
            and any(
                isinstance(child, Gtk.LinkButton)
                for child in descendants(widget.get_child())
            )
        )
        expander.grab_focus()
        self.assertTrue(expander.has_focus())
        expander.activate()
        self.assertTrue(expander.get_expanded())
        evidence_link = next(
            widget
            for widget in descendants(expander.get_child())
            if isinstance(widget, Gtk.LinkButton)
        )
        evidence_link.grab_focus()
        self.assertTrue(evidence_link.has_focus())
        self.assertIsInstance(evidence_link, Gtk.LinkButton)
        self.assertIs(traverse(Gtk.DirectionType.TAB_BACKWARD), expander)
        self.assertEqual(event.serialize(), before)

    def test_event_tab_traversal_skips_disabled_readonly_actions(self) -> None:
        """Read-only editing is skipped while participant evidence stays navigable."""
        self.event_reference_fixture()
        self.database.readonly = True
        event = self.objects["Event"]

        def links_for_refs(refs: list[tuple[str, AnyHandle]]) -> Gtk.Box:
            """Keep read-only linked records keyboard reachable."""
            links_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for kind, handle in refs:
                links_box.pack_start(
                    Gtk.LinkButton.new_with_label(handle, kind + " link"),
                    False,
                    False,
                    0,
                )
            return links_box

        pages = event_pages(event, self.database, links_for_refs, Mock(return_value=""))
        self.widgets.extend(widget for _, widget in pages)
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for _title, page in pages:
            host.pack_start(page, False, False, 0)
        self.window.add(host)
        self.window.set_default_size(500, 700)
        self.window.show_all()
        self.window.present()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        widgets = [host]
        for widget in widgets:
            if isinstance(widget, Gtk.Container):
                widgets.extend(widget.get_children())

        edit_button = next(
            widget
            for widget in widgets
            if isinstance(widget, Gtk.Button)
            and widget.get_label() == "Edit participation"
        )
        self.assertFalse(edit_button.get_sensitive())
        link = next(
            widget
            for widget in widgets
            if isinstance(widget, Gtk.LinkButton)
            and widget.get_label() == "Person link"
        )
        link.grab_focus()
        self.assertTrue(link.has_focus())
        focus_order: list[Gtk.Widget] = [link]
        for _ in range(40):
            self.assertTrue(self.window.child_focus(Gtk.DirectionType.TAB_FORWARD))
            focused = self.window.get_focus()
            if focused is None or focused is link or focused in focus_order:
                break
            focus_order.append(focused)
        self.assertNotIn(edit_button, focus_order)
        self.assertTrue(any(isinstance(widget, Gtk.Expander) for widget in focus_order))

    def test_event_participants_unavailable_or_filtered(self) -> None:
        """Unsupported backlinks and proxy-hidden owners never become guessed rows."""
        targets = self.event_reference_fixture()
        with patch.object(
            self.database, "find_backlink_handles", side_effect=NotImplementedError
        ):
            self.assertIsNone(
                event_participations(
                    self.database, targets[0].reference.require_reference_handle()
                )
            )
        with patch.object(self.database, "get_person_from_handle", return_value=None):
            rows = event_participations(
                self.database, targets[0].reference.require_reference_handle()
            )
            assert rows is not None
            self.assertEqual([row.kind for row in rows], ["Family"])

    def test_event_participants_hidden_in_view_are_reported_as_not_visible(
        self,
    ) -> None:
        """A filtered-out person and family do not become a claim of no links."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        person = self.objects["Person"]
        family = self.objects["Family"]
        before = {
            "event": deepcopy(event.serialize()),
            "person": deepcopy(person.serialize()),
            "family": deepcopy(family.serialize()),
        }
        with (
            patch.object(self.database, "get_person_from_handle", return_value=None),
            patch.object(self.database, "get_family_from_handle", return_value=None),
        ):
            pages = event_pages(
                event,
                self.database,
                lambda refs: Gtk.Label(label=str(refs)),
                Mock(return_value=""),
            )
        self.widgets.extend(widget for _, widget in pages)
        participants = visible_text(pages[1][1])
        self.assertIn(
            "No participants are visible in this database view.", participants
        )
        self.assertNotIn(person.get_primary_name().get_name(), participants)
        self.assertNotIn(family.get_gramps_id(), participants)
        self.assertEqual(event.serialize(), before["event"])
        self.assertEqual(person.serialize(), before["person"])
        self.assertEqual(family.serialize(), before["family"])

    def test_deferred_event_participants_keep_readable_cards_and_retry(self) -> None:
        """An owner failure keeps other rows and retry leaves sibling tabs intact."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        person = self.objects["Person"]
        family = self.objects["Family"]
        before = {
            "event": deepcopy(event.serialize()),
            "person": deepcopy(person.serialize()),
            "family": deepcopy(family.serialize()),
        }
        with patch.object(
            self.database,
            "get_person_from_handle",
            side_effect=OSError("fictional participant read failure"),
        ):
            pages = event_pages(
                event,
                self.database,
                lambda refs: Gtk.Label(label=str(refs)),
                Mock(return_value=""),
                defer_participants=True,
            )
            self.widgets.extend(widget for _title, widget in pages)
            panel = pages[1][1].get_children()[-1]
            if panel.idle:
                GLib.source_remove(panel.idle)
                panel.idle = 0
            while panel.cb_scan():
                pass

        self.assertIn("Results are incomplete", visible_text(panel))
        self.assertIn("fictional participant read failure", visible_text(panel))
        self.assertTrue(panel.diagnostics.get_selectable())
        self.assertTrue(panel.retry.get_sensitive())
        self.assertEqual(len(panel.cards.get_children()), 1)
        self.assertEqual(
            [title for title, _page in pages],
            ["Event", "Participants", "Evidence", "Attributes"],
        )
        self.assertIn(
            "Evidence attached to the shared event", visible_text(pages[2][1])
        )

        panel.cb_retry(panel.retry)
        if panel.idle:
            GLib.source_remove(panel.idle)
            panel.idle = 0
        while panel.cb_scan():
            pass
        self.assertEqual(len(panel.cards.get_children()), 3)
        self.assertFalse(panel.retry.get_sensitive())
        self.assertEqual(event.serialize(), before["event"])
        self.assertEqual(
            self.database.get_person_from_handle(person.handle).serialize(),
            before["person"],
        )
        self.assertEqual(
            self.database.get_family_from_handle(family.handle).serialize(),
            before["family"],
        )

    def test_deferred_event_participant_iterator_failure_keeps_partial_rows(
        self,
    ) -> None:
        """An iterator failure is incomplete rather than a confirmed empty result."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        original = self.database.find_backlink_handles

        def interrupted_backlinks(handle: AnyHandle, include_classes: list[str]) -> Any:
            links = iter(original(handle, include_classes))
            yield next(links)
            raise OSError("fictional backlink iterator failure")

        with patch.object(
            self.database, "find_backlink_handles", side_effect=interrupted_backlinks
        ):
            pages = event_pages(
                event,
                self.database,
                lambda refs: Gtk.Label(label=str(refs)),
                Mock(return_value=""),
                defer_participants=True,
            )
            self.widgets.extend(widget for _title, widget in pages)
            panel = pages[1][1].get_children()[-1]
            if panel.idle:
                GLib.source_remove(panel.idle)
                panel.idle = 0
            while panel.cb_scan():
                pass

        self.assertGreater(len(panel.cards.get_children()), 0)
        self.assertIn("Results are incomplete", visible_text(panel))
        self.assertIn("fictional backlink iterator failure", visible_text(panel))
        self.assertTrue(panel.retry.get_sensitive())

    def test_deferred_event_participant_card_failure_isolated_and_retryable(
        self,
    ) -> None:
        """One card-construction failure does not discard other references."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        from gramps.gui.eventinspector import participation_card

        calls = 0

        def build_card(*args: Any, **kwargs: Any) -> Gtk.Box:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("fictional participant card failure")
            return participation_card(*args, **kwargs)

        with patch(
            "gramps.gui.eventinspector.participation_card", side_effect=build_card
        ):
            pages = event_pages(
                event,
                self.database,
                lambda refs: Gtk.Label(label=str(refs)),
                Mock(return_value=""),
                defer_participants=True,
            )
            self.widgets.extend(widget for _title, widget in pages)
            panel = pages[1][1].get_children()[-1]
            if panel.idle:
                GLib.source_remove(panel.idle)
                panel.idle = 0
            while panel.cb_scan():
                pass

        self.assertEqual(panel.targets, 2)
        self.assertIn("fictional participant card failure", visible_text(panel))
        self.assertTrue(panel.retry.get_sensitive())

    def test_deferred_event_participant_unsupported_backend_is_not_empty(self) -> None:
        """Unsupported backlinks are distinct from a confirmed no-visible result."""
        event = self.objects["Event"]
        with patch.object(
            self.database, "find_backlink_handles", side_effect=NotImplementedError
        ):
            pages = event_pages(
                event,
                self.database,
                lambda refs: Gtk.Label(label=str(refs)),
                Mock(return_value=""),
                defer_participants=True,
            )
            self.widgets.extend(widget for _title, widget in pages)
            panel = pages[1][1].get_children()[-1]
            if panel.idle:
                GLib.source_remove(panel.idle)
                panel.idle = 0
            while panel.cb_scan():
                pass

        self.assertIn("Participants are unavailable", visible_text(panel))
        self.assertNotIn("No participants are visible", visible_text(panel))
        self.assertFalse(panel.retry.get_sensitive())

    def test_deferred_event_scan_invalidates_changed_context(self) -> None:
        """A stale event context clears cards and does not leave a retry action."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        current = Mock(return_value=True)
        pages = event_pages(
            event,
            self.database,
            lambda refs: Gtk.Label(label=str(refs)),
            Mock(return_value=""),
            defer_participants=True,
            is_current=current,
        )
        self.widgets.extend(widget for _title, widget in pages)
        panel = pages[1][1].get_children()[-1]
        if panel.idle:
            GLib.source_remove(panel.idle)
            panel.idle = 0
        current.return_value = False
        self.assertFalse(panel.cb_scan())
        self.assertFalse(panel.cards.get_children())
        self.assertIn("event changed", visible_text(panel).lower())
        self.assertFalse(panel.retry.get_sensitive())

    def test_event_participants_yield_within_large_owner_and_cancel_on_destroy(
        self,
    ) -> None:
        """Large owner references yield between batches and destruction cancels work."""
        event = self.objects["Event"]
        person = self.objects["Person"]
        refs = []
        for _index in range(130):
            reference = lib.EventRef()
            reference.ref = event.handle
            reference.set_role("Fictional repeated role")
            refs.append(reference)
        person.set_event_ref_list(refs)
        with DbTxn("Large fictional participation list", self.database) as txn:
            self.database.commit_person(person, txn)
        pages = event_pages(
            event,
            self.database,
            lambda records: Gtk.Label(label=str(records)),
            Mock(return_value=""),
            defer_participants=True,
        )
        panel = pages[1][1].get_children()[-1]
        if panel.idle:
            GLib.source_remove(panel.idle)
            panel.idle = 0
        self.assertTrue(panel.cb_scan())
        self.assertGreater(panel.targets, 0)
        self.assertLess(panel.targets, len(refs))
        self.assertTrue(panel.idle == 0)
        panel.start_scan()
        self.assertTrue(panel.idle)
        panel.destroy()
        self.assertEqual(panel.idle, 0)
        self.assertIsNone(panel.scan)

    def test_deferred_event_participants_do_not_disclose_filtered_owners(self) -> None:
        """Proxy-filtered owners remain absent and produce only a confirmed empty state."""
        self.event_reference_fixture()
        event = self.objects["Event"]
        person = self.objects["Person"]
        family = self.objects["Family"]
        with (
            patch.object(self.database, "get_person_from_handle", return_value=None),
            patch.object(self.database, "get_family_from_handle", return_value=None),
        ):
            pages = event_pages(
                event,
                self.database,
                lambda refs: Gtk.Label(label=str(refs)),
                Mock(return_value=""),
                defer_participants=True,
            )
            self.widgets.extend(widget for _title, widget in pages)
            panel = pages[1][1].get_children()[-1]
            if panel.idle:
                GLib.source_remove(panel.idle)
                panel.idle = 0
            while panel.cb_scan():
                pass

        self.assertIn(
            "No participants are visible in this database view.", visible_text(panel)
        )
        self.assertNotIn(person.get_gramps_id(), visible_text(panel))
        self.assertNotIn(family.get_gramps_id(), visible_text(panel))
        self.assertFalse(panel.retry.get_sensitive())

    def test_participation_dispatch_checks_tree_busy_readonly_and_staleness(
        self,
    ) -> None:
        """Hidden or stale actions cannot open native editors against another tree."""
        target = self.event_reference_fixture()[1]
        with patch("gramps.gui.eventinspector.EditPerson") as editor:
            self.state.db = Mock()
            self.assertIn(
                "no longer open",
                edit_participation(self.manager, self.database, target),
            )
            self.state.db = self.database
            self.hpane.set_sensitive(False)
            self.assertIn(
                "Wait", edit_participation(self.manager, self.database, target)
            )
            self.hpane.set_sensitive(True)
            self.database.readonly = True
            self.assertIn(
                "read-only", edit_participation(self.manager, self.database, target)
            )
            self.database.readonly = False
            self.assertIn(
                "changed",
                edit_participation(
                    self.manager,
                    self.database,
                    EventParticipation(
                        target.kind, target.owner_handle, 99, target.reference
                    ),
                ),
            )
            editor.assert_not_called()

    def test_participation_dispatch_uses_native_owner_and_row_payload(self) -> None:
        """Selecting an exact native workgroup row preserves owner editor ownership."""
        target = self.event_reference_fixture()[1]
        types = [str] * 8 + [object]
        model = Gtk.TreeStore(*types)
        group = model.append(None, [""] * 8 + [(0, None)])
        target_path = model.get_path(
            model.append(group, [""] * 8 + [(0, target.reference)])
        )
        model.append(
            group, [""] * 8 + [(0, self.objects["Person"].get_event_ref_list()[0])]
        )
        tree = Gtk.TreeView(model=model)
        self.widgets.append(tree)
        section = Mock(tree=tree)
        section.get_selected.side_effect = lambda: model.get_value(
            tree.get_selection().get_selected()[1], 8
        )
        with patch("gramps.gui.eventinspector.EditPerson") as factory:
            factory.return_value.event_list = section
            factory.return_value.obj.get_event_ref_list.return_value = [
                self.objects["Person"].get_event_ref_list()[0],
                target.reference,
            ]
            self.assertEqual(
                edit_participation(self.manager, self.database, target), ""
            )
            fresh_owner = factory.call_args.args[3]
            self.assertIsNot(fresh_owner, self.objects["Person"])
            self.assertEqual(fresh_owner.handle, target.owner_handle)
            self.assertEqual(tree.get_selection().get_selected_rows()[1], [target_path])
            section.edit_button_clicked.assert_called_once_with(None)

    def family_reference_fixture(self) -> FamilyChild:
        """Store repeated child references with distinct parent types and evidence."""
        family = self.objects["Family"]
        family.set_relationship("Fictional <partnership>")
        with DbTxn("Fictional family context", self.database) as txn:
            for slot in (family.set_father_handle, family.set_mother_handle):
                parent = lib.Person()
                parent.set_gender(lib.Person.FEMALE)
                self.database.add_person(parent, txn)
                slot(parent.handle)
            for paternal in (lib.ChildRefType.BIRTH, lib.ChildRefType.ADOPTED):
                reference = lib.ChildRef()
                reference.ref = self.objects["Person"].handle
                reference.set_father_relation(paternal)
                reference.set_mother_relation("Fictional <maternal>")
                reference.set_privacy(True)
                reference.add_note(self.objects["Note"].handle)
                family.add_child_ref(reference)
            self.database.commit_family(family, txn)
        return FamilyChild.capture(family, 1)

    def test_family_pages_preserve_reference_ownership_and_saved_order(self) -> None:
        """Every family field stays labelled without flattening repeated references."""
        self.family_reference_fixture()
        family = self.objects["Family"]
        for role in (lib.EventRoleType.PRIMARY, lib.EventRoleType.WITNESS):
            reference = lib.EventRef()
            reference.ref = self.objects["Event"].handle
            reference.set_role(role)
            reference.set_privacy(True)
            reference.add_citation(self.objects["Citation"].handle)
            family.add_event_ref(reference)
        media = lib.MediaRef()
        media.ref = self.objects["Media"].handle
        media.set_rectangle((10, 20, 80, 90))
        media.set_privacy(True)
        media.add_note(self.objects["Note"].handle)
        attribute = lib.Attribute()
        attribute.set_type("Reference-only type")
        attribute.set_value("Reference-only value")
        attribute.add_citation(self.objects["Citation"].handle)
        media.add_attribute(attribute)
        family.add_media_reference(media)
        family.add_media_reference(lib.MediaRef(media))
        ordinance = lib.LdsOrd()
        ordinance.set_temple("FICTIONAL-UNKNOWN")
        ordinance.set_privacy(True)
        ordinance.get_date_object().set_yr_mon_day(1900, 1, 2)
        ordinance.add_note(self.objects["Note"].handle)
        family.add_lds_ord(ordinance)
        before = deepcopy(family.serialize())
        saved = config.get("interface.hide-lds")
        config.set("interface.hide-lds", True)
        try:
            pages = family_pages(
                family, self.manager, lambda refs: Gtk.Label(label=str(refs))
            )
        finally:
            config.set("interface.hide-lds", saved)
        self.widgets.extend(widget for _, widget in pages)
        text = {title: visible_text(widget) for title, widget in pages}
        self.assertIn("Fictional <partnership>", text["Family"])
        self.assertIn(family.get_father_handle(), text["Family"])
        self.assertIn(family.get_mother_handle(), text["Family"])
        self.assertLess(
            text["Children"].index("Birth"), text["Children"].index("Adopted")
        )
        self.assertEqual(text["Children"].count("Private child relationship"), 2)
        self.assertIn("Fictional <maternal>", text["Children"])
        self.assertIn(self.objects["Note"].handle, text["Children"])
        self.assertNotIn(self.objects["Note"].handle, text["Evidence"])
        self.assertEqual(text["Events"].count("Private participation"), 2)
        self.assertIn("Witness", text["Events"])
        self.assertEqual(text["Media"].count("Private media reference"), 2)
        self.assertIn("Left 10%", text["Media"])
        self.assertIn("Reference-only value", text["Media"])
        self.assertNotIn("Reference-only value", text["Attributes"])
        self.assertIn("FICTIONAL-UNKNOWN", text["LDS"])
        self.assertIn("1900", text["LDS"])
        self.assertEqual(family.serialize(), before)

    def test_child_target_rejects_changed_parent_context_or_reference(self) -> None:
        """Stable child IDs cannot conceal changed parent slots or reference ownership."""
        target = self.family_reference_fixture()
        original = deepcopy(self.objects["Family"].serialize())
        self.assertIsNotNone(resolve_child(self.database, target))
        for change in ("parent", "order", "duplicate", "evidence", "missing"):
            family = lib.Family().unserialize(deepcopy(original))
            if change == "parent":
                family.set_father_handle(family.get_mother_handle())
            elif change == "order":
                family.set_child_ref_list(list(reversed(family.get_child_ref_list())))
            elif change == "duplicate":
                family.set_child_ref_list(
                    [lib.ChildRef(target.reference), lib.ChildRef(target.reference)]
                )
            elif change == "evidence":
                family.get_child_ref_list()[1].set_privacy(False)
            else:
                family.set_child_ref_list([])
            with DbTxn("Fictional stale target", self.database) as txn:
                self.database.commit_family(family, txn)
            with self.subTest(change=change):
                self.assertIsNone(resolve_child(self.database, target))
        with patch.object(self.database, "get_person_from_handle", return_value=None):
            self.assertIsNone(resolve_child(self.database, target))

    def test_child_relationship_actions_have_distinct_accessible_names(self) -> None:
        """Repeated child links retain card identity and exact captured targets."""
        self.family_reference_fixture()
        family = self.objects["Family"]
        before = deepcopy(family.serialize())
        dispatched: list[FamilyChild] = []

        def record_dispatch(target: FamilyChild) -> str:
            """Record the dispatched target and return the expected label."""
            dispatched.append(target)
            return ""

        body = family_children(
            family,
            lambda refs: Gtk.Label(label=str(refs)),
            record_dispatch,
            readonly=False,
        )
        self.widgets.append(body)
        buttons = [
            next(
                child for child in card.get_children() if isinstance(child, Gtk.Button)
            )
            for card in body.get_children()
        ]

        self.assertEqual(
            [button.get_accessible().get_name() for button in buttons],
            ["Edit relationship: Child 1", "Edit relationship: Child 2"],
        )
        self.assertTrue(all(button.get_sensitive() for button in buttons))
        for button in buttons:
            button.clicked()

        self.assertEqual([target.index for target in dispatched], [0, 1])
        self.assertEqual(
            [target.family for target in dispatched],
            [family.handle, family.handle],
        )
        self.assertEqual(
            [target.reference.serialize() for target in dispatched],
            [reference.serialize() for reference in family.get_child_ref_list()],
        )
        self.assertEqual(family.serialize(), before)
        readonly_body = family_children(
            family,
            lambda refs: Gtk.Label(label=str(refs)),
            lambda target: self.fail("Read-only relationship action was dispatched"),
            readonly=True,
        )
        self.widgets.append(readonly_body)
        readonly_buttons = [
            next(
                child for child in card.get_children() if isinstance(child, Gtk.Button)
            )
            for card in readonly_body.get_children()
        ]
        self.assertTrue(all(not button.get_sensitive() for button in readonly_buttons))
        self.assertEqual(family.serialize(), before)

    def test_child_editor_guards_tree_readonly_and_busy_state(self) -> None:
        """A retained relationship action cannot reach another tree or a busy editor."""
        target = self.family_reference_fixture()
        with patch("gramps.gui.familyinspector.EditFamily") as editor:
            self.state.db = Mock()
            self.assertIn(
                "no longer open", edit_child(self.manager, self.database, target)
            )
            self.state.db = self.database
            self.database.readonly = True
            self.assertIn("read-only", edit_child(self.manager, self.database, target))
            self.database.readonly = False
            self.hpane.set_sensitive(False)
            self.assertIn("Wait", edit_child(self.manager, self.database, target))
            self.hpane.set_sensitive(True)
            editor.assert_not_called()

    def test_child_dispatch_uses_fresh_family_and_native_payload(self) -> None:
        """A sorted child list opens the selected relationship through its owner."""
        target = self.family_reference_fixture()
        model = Gtk.ListStore(*([str] * 15 + [object]))
        selected = model.get_path(model.append([""] * 15 + [target.reference]))
        model.append([""] * 15 + [self.objects["Family"].get_child_ref_list()[0]])
        tree = Gtk.TreeView(model=model)
        self.widgets.append(tree)
        section = Mock(tree=tree, _HANDLE_COL=15)
        section.get_selected.side_effect = lambda: model.get_value(
            tree.get_selection().get_selected()[1], 15
        )
        with patch("gramps.gui.familyinspector.EditFamily") as editor:
            editor.return_value.child_list = section
            editor.return_value.obj.get_child_ref_list.return_value = [
                self.objects["Family"].get_child_ref_list()[0],
                target.reference,
            ]
            self.assertEqual(edit_child(self.manager, self.database, target), "")
            owner = editor.call_args.args[3]
            self.assertEqual(owner.handle, target.family)
            self.assertIsNot(owner, self.objects["Family"])
            self.assertEqual(tree.get_selection().get_selected_rows()[1], [selected])
            section.edit_button_clicked.assert_called_once_with(None)

    def test_source_references_keep_repeated_repositories_and_own_evidence(
        self,
    ) -> None:
        """The same repository may have several call numbers with separate notes."""
        source = self.objects["Source"]
        for number, media_type in (
            ("Shelf A / 12", "Book"),
            ("Shelf B / 34", "Microfilm"),
        ):
            ref = lib.RepoRef()
            ref.ref = self.objects["Repository"].handle
            ref.set_call_number(number)
            ref.set_media_type(media_type)
            ref.set_privacy(True)
            ref.add_note(self.objects["Note"].handle)
            source.add_repo_reference(ref)
        before = deepcopy(source.serialize())
        linked = []

        def links(refs: list[tuple[str, AnyHandle]]) -> Gtk.Widget:
            """Record the evidence scope without reading external content."""
            linked.extend(refs)
            return Gtk.Label(label=str(refs))

        widget = source_repositories(source, links)
        self.widgets.append(widget)
        text = visible_text(widget)
        self.assertIn("Shelf A / 12", text)
        self.assertIn("Shelf B / 34", text)
        self.assertIn("Private repository reference", text)
        self.assertEqual(
            linked.count(("Repository", self.objects["Repository"].handle)), 2
        )
        self.assertEqual(linked.count(("Note", self.objects["Note"].handle)), 2)
        self.assertEqual(source.serialize(), before)

    def test_repository_addresses_and_websites_keep_their_own_details(self) -> None:
        """Address evidence and website privacy do not become repository-level facts."""
        repository = self.objects["Repository"]
        address = lib.Address()
        address.set_street("Fictional archive street")
        address.set_phone("Fictional telephone")
        address.get_date_object().set_yr_mon_day(1900, 1, 2)
        address.set_privacy(True)
        address.add_note(self.objects["Note"].handle)
        address.add_citation(self.objects["Citation"].handle)
        repository.add_address(address)
        url = lib.Url()
        url.set_path("https://example.invalid/archive")
        url.set_description("Fictional catalogue <literal>")
        url.set_privacy(True)
        repository.add_url(url)
        before = deepcopy(repository.serialize())
        pages = evidence_pages(
            repository, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )
        self.widgets.extend(widget for _, widget in pages)
        text = visible_text(pages[1][1])
        self.assertIn("Fictional archive street", text)
        self.assertIn("Fictional telephone", text)
        self.assertIn("1900", text)
        self.assertIn("Private address", text)
        self.assertIn(self.objects["Citation"].handle, text)
        self.assertIn("Fictional catalogue <literal>", visible_text(pages[2][1]))
        self.assertIn("Private website reference", visible_text(pages[2][1]))
        self.assertNotIn("Fictional telephone", visible_text(pages[0][1]))
        self.assertEqual(repository.serialize(), before)

    def test_citation_fields_formatter_failure_and_source_attributes(self) -> None:
        """Unknown confidence and failed add-on formatters leave saved fields intact."""
        citation = self.objects["Citation"]
        citation.set_reference_handle(self.objects["Source"].handle)
        citation.set_page("Page <12> & appendix")
        citation.set_confidence_level(91)
        attribute = lib.SrcAttribute()
        attribute.set_type("Fictional source attribute")
        attribute.set_value("Source-specific value")
        attribute.set_privacy(True)
        citation.add_attribute(attribute)
        before = deepcopy(citation.serialize())
        self.assertIn("91", confidence_text(citation))
        with patch("gramps.gui.evidenceinspector.citation_text", return_value=None):
            pages = evidence_pages(
                citation, self.manager, lambda refs: Gtk.Label(label=str(refs))
            )
        self.widgets.extend(widget for _, widget in pages)
        self.assertIn("Page <12> & appendix", visible_text(pages[0][1]))
        self.assertIn("could not produce a preview", visible_text(pages[0][1]))
        self.assertIn("Source-specific value", visible_text(pages[2][1]))
        self.assertIn("Private attribute", visible_text(pages[2][1]))
        self.assertEqual(citation.serialize(), before)

    def test_source_citations_keep_partial_cards_and_retry_without_duplicates(
        self,
    ) -> None:
        """A single unreadable citation does not hide cards or become an empty list."""
        source = self.objects["Source"]
        first = self.objects["Citation"]
        first.set_reference_handle(source.handle)
        first.set_page("Page one")
        second = lib.Citation()
        second.set_reference_handle(source.handle)
        second.set_page("Page two")
        with DbTxn("Link fictional citations", self.database) as txn:
            self.database.commit_citation(first, txn)
            self.database.add_citation(second, txn)
        before = (source.serialize(), first.serialize(), second.serialize())
        original_get = self.database.get_citation_from_handle

        def read_citation(handle: Any) -> lib.Citation:
            """Fail one fictional citation while leaving the other readable."""
            if handle == second.handle:
                raise RuntimeError("<citation> & José")
            return original_get(handle)

        with patch.object(
            self.database, "get_citation_from_handle", side_effect=read_citation
        ):
            pages = evidence_pages(
                source, self.manager, lambda refs: Gtk.Label(label=str(refs))
            )
        self.widgets.extend(widget for _, widget in pages)
        panel = pages[1][1]
        reader = pages[-1][1]
        self.window.add(panel)
        self.window.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.assertEqual(len(panel.cards.get_children()), 1)
        self.assertIn("Page one", visible_text(panel))
        self.assertIn("Some citations could not be read", panel.status.get_text())
        self.assertIn("<citation> & José", panel.status.get_text())
        self.assertNotIn("No citations from this source", panel.status.get_text())
        self.assertIn("<citation> & José", reader.citation_status.get_text())
        retry_button = panel.retry
        self.assertTrue(retry_button.get_can_focus())

        panel.retry.clicked()
        self.assertIs(panel.retry, retry_button)
        self.assertTrue(panel.retry.get_sensitive())
        reader.citation_retry.clicked()
        self.assertEqual(len(panel.cards.get_children()), 2)
        self.assertEqual(len(reader.owners), 3)
        self.assertEqual(panel.status.get_text(), "")
        self.assertEqual(reader.citation_status.get_text(), "")
        self.assertEqual(
            (source.serialize(), first.serialize(), second.serialize()), before
        )

    def test_source_citation_enumeration_failure_and_empty_list_are_distinct(
        self,
    ) -> None:
        """Only a completed empty enumeration says that the source has no citations."""
        source = self.objects["Source"]
        citation = self.objects["Citation"]
        citation.set_reference_handle(source.handle)
        with DbTxn("Link fictional source citation", self.database) as txn:
            self.database.commit_citation(citation, txn)
        original_find = self.database.find_backlink_handles
        calls = 0

        def fail_initial_reads(handle: Any, *args: Any) -> list[tuple[str, Any]]:
            """Fail both initial source-citation reads, then use the backend."""
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise RuntimeError("citation index <busy> & café")
            return original_find(handle, *args)

        with patch.object(
            self.database, "find_backlink_handles", side_effect=fail_initial_reads
        ):
            pages = evidence_pages(
                source, self.manager, lambda refs: Gtk.Label(label=str(refs))
            )
        self.widgets.extend(widget for _, widget in pages)
        panel = pages[1][1]
        reader = pages[-1][1]
        self.assertIn("Could not load citations", panel.status.get_text())
        self.assertIn("citation index <busy> & café", reader.citation_status.get_text())
        panel.retry.clicked()
        reader.citation_retry.clicked()
        self.assertEqual(len(panel.cards.get_children()), 1)
        self.assertIn("Page", visible_text(panel))

        empty = lib.Source()
        with DbTxn("Add empty fictional source", self.database) as txn:
            self.database.add_source(empty, txn)
        empty_pages = evidence_pages(
            empty, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )
        self.widgets.extend(widget for _, widget in empty_pages)
        empty_panel = empty_pages[1][1]
        self.assertEqual(empty_panel.status.get_text(), "No citations from this source")
        self.assertFalse(empty_panel.retry.get_visible())

    def test_source_retry_controls_reject_switched_deleted_and_destroyed_targets(
        self,
    ) -> None:
        """Retry callbacks remain tied to their source and original tree lifetime."""
        source = self.objects["Source"]
        panel = RetryableBacklinks(
            SimpleNamespace(
                manager=self.manager, links=lambda refs: Gtk.Label(label=str(refs))
            ),
            self.database,
            source.handle,
        )
        self.widgets.append(panel)
        original_find = self.database.find_backlink_handles
        with patch.object(
            self.database,
            "find_backlink_handles",
            side_effect=OSError("<backlinks> & unavailable"),
        ):
            panel.refresh()
        self.assertIn(
            "Could not load records that use this source", panel.status.get_text()
        )
        self.assertIn("<backlinks> & unavailable", panel.status.get_text())
        self.assertTrue(panel.retry.get_sensitive())

        self.state.db = Mock()
        with patch.object(self.database, "find_backlink_handles") as find_backlinks:
            panel.retry.clicked()
            find_backlinks.assert_not_called()
        self.state.db = self.database
        self.assertFalse(panel.live)

        source_panel = evidence_pages(
            source, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )[1][1]
        self.widgets.append(source_panel)
        with patch.object(self.database, "get_source_from_handle", return_value=None):
            source_panel.retry.clicked()
        self.assertFalse(source_panel.retry.get_sensitive())
        self.assertIn("source is no longer available", source_panel.status.get_text())

        panel.destroy()
        self.assertFalse(panel.connections)

    def test_source_citation_retries_stop_after_tree_switch_or_destroy(self) -> None:
        """Neither source reader retries against a replaced or destroyed tree."""
        source = self.objects["Source"]
        citation = self.objects["Citation"]
        citation.set_reference_handle(source.handle)
        with DbTxn("Link citation for retry lifecycle", self.database) as txn:
            self.database.commit_citation(citation, txn)
        with patch.object(
            self.database,
            "find_backlink_handles",
            side_effect=RuntimeError("fictional index failure"),
        ):
            pages = evidence_pages(
                source, self.manager, lambda refs: Gtk.Label(label=str(refs))
            )
        self.widgets.extend(widget for _, widget in pages)
        panel = pages[1][1]
        reader = pages[-1][1]
        self.assertTrue(panel.retry.get_sensitive())
        self.assertTrue(reader.citation_retry.get_visible())

        self.state.db = Mock()
        with (
            patch.object(self.database, "find_backlink_handles") as find_backlinks,
            patch.object(self.database, "get_source_from_handle") as get_source,
        ):
            panel.retry.clicked()
            reader.citation_retry.clicked()
            find_backlinks.assert_not_called()
            get_source.assert_not_called()
        self.state.db = self.database

        panel.destroy()
        reader.destroy()
        with (
            patch.object(self.database, "find_backlink_handles") as find_backlinks,
            patch.object(self.database, "get_source_from_handle") as get_source,
        ):
            panel.cb_retry(panel.retry)
            reader.cb_retry_citations(reader.citation_retry)
            find_backlinks.assert_not_called()
            get_source.assert_not_called()

    def test_new_citation_stages_a_new_record_and_reuses_source(self) -> None:
        """Opening the native new-citation editor must not clone or commit evidence."""
        source = self.objects["Source"]
        before = deepcopy(source.serialize())
        count = self.database.get_number_of_citations()
        with patch("gramps.gui.evidenceinspector.EditCitation") as editor:
            self.assertEqual(
                new_source_citation(self.manager, self.database, source.handle), ""
            )
            citation = editor.call_args.args[3]
            self.assertFalse(citation.handle)
            self.assertEqual(citation.get_reference_handle(), source.handle)
        self.assertEqual(self.database.get_number_of_citations(), count)
        self.assertEqual(
            self.database.get_source_from_handle(source.handle).serialize(), before
        )

    def test_evidence_actions_reject_switched_readonly_and_missing_records(
        self,
    ) -> None:
        """Retained controls cannot create citations in the wrong or unavailable tree."""
        source = self.objects["Source"]
        with patch("gramps.gui.evidenceinspector.EditCitation") as editor:
            self.state.db = Mock()
            self.assertIn(
                "no longer open",
                new_source_citation(self.manager, self.database, source.handle),
            )
            self.state.db = self.database
            self.database.readonly = True
            self.assertIn(
                "read-only",
                new_source_citation(self.manager, self.database, source.handle),
            )
            self.database.readonly = False
            self.hpane.set_sensitive(False)
            self.assertIn(
                "Wait", new_source_citation(self.manager, self.database, source.handle)
            )
            self.hpane.set_sensitive(True)
            self.assertIn(
                "no longer available",
                new_source_citation(
                    self.manager, self.database, SourceHandle("missing")
                ),
            )
            editor.assert_not_called()

    def test_citation_reuse_routes_all_native_attachment_scopes(self) -> None:
        """Reuse dispatches a review flow for the existing shared handle, never a copy."""
        citation = self.objects["Citation"]
        citation.set_reference_handle(self.objects["Source"].handle)
        with DbTxn("Fictional citation source", self.database) as txn:
            self.database.commit_citation(citation, txn)
        page = Mock()
        page.navigation_group.return_value = 0
        self.manager.active_page = page
        self.manager.get_views = Mock(
            return_value=[[(SimpleNamespace(id="evidenceworkspaceview"), None)]]
        )
        self.manager.goto_page = Mock()
        before = deepcopy(citation.serialize())
        scopes: list[tuple[Literal["Person", "Family", "Event"], bool]] = [
            ("Person", False),
            ("Family", False),
            ("Event", False),
            ("Person", True),
            ("Family", True),
        ]
        for kind, participation in scopes:
            self.assertEqual(
                reuse_citation(
                    self.manager, self.database, citation.handle, kind, participation
                ),
                "",
            )
            page.cb_attach_records.assert_called_with(
                None, citation.handle, kind, participation
            )
        self.assertEqual(
            self.database.get_citation_from_handle(citation.handle).serialize(), before
        )
        self.manager.get_views.return_value = []
        self.assertIn(
            "unavailable",
            reuse_citation(
                self.manager, self.database, citation.handle, "Person", False
            ),
        )

    def test_all_types_ids_provider_ids_and_literal_text(self) -> None:
        """Discovery covers DNA/tags and saved provider IDs without changing records."""
        before = self.objects["Person"].serialize()
        entries = list(search_records(self.database))
        self.assertEqual({entry.kind for entry in entries}, set(RECORD_VIEWS))
        person = next(entry for entry in entries if entry.kind == "Person")
        self.assertTrue(person.matches("fictional abcd-123"))
        self.assertTrue(person.matches(self.objects["Person"].gramps_id))
        self.assertIn("<person>", person.label)
        self.assertEqual(
            self.database.get_person_from_handle(
                PersonHandle(person.handle)
            ).serialize(),
            before,
        )

    def test_place_names_enclosures_and_evidence_keep_ownership(self) -> None:
        """Repeated names and parents retain dates/languages and place evidence."""
        place = self.objects["Place"]
        place.set_code("BS <literal>")
        place.set_latitude("51°27′N")
        place.set_longitude("2°35′W")
        place.get_name().set_value("Fictional <port>")
        place.get_name().set_language("en")
        place.get_name().get_date_object().set_yr_mon_day(1886, 6, 12)
        alternate = lib.PlaceName()
        alternate.set_value("Fictional <port>")
        alternate.set_language("cy")
        alternate.get_date_object().set_yr_mon_day(1900, 1, 1)
        place.set_alternative_names([alternate])
        for year in (1800, 1900):
            reference = lib.PlaceRef()
            reference.set_reference_handle(place.handle)
            reference.get_date_object().set_yr_mon_day(year, 1, 1)
            place.add_placeref(reference)
        place.add_citation(self.objects["Citation"].handle)
        place.add_note(self.objects["Note"].handle)
        location = lib.Location()
        location.set_parish("Fictional parish")
        place.set_alternate_locations([location])
        url = lib.Url()
        url.set_path("https://example.invalid/place")
        url.set_description("Recorded private website")
        url.set_privacy(True)
        place.add_url(url)
        before = place.serialize()
        references = []

        def links(items: list) -> Gtk.Widget:
            """Keep the exact reference groups passed by each evidence owner."""
            references.append(items)
            return Gtk.Label(label=str(items))

        map_action = Mock(side_effect=["Map unavailable", ""])
        pages = place_pages(place, links, map_action)
        self.widgets.extend(widget for _title, widget in pages)
        self.assertEqual(
            [title for title, _widget in pages],
            [
                "Details",
                "Names (2)",
                "Hierarchy",
                "Evidence",
                "Websites",
                "Alternative locations",
            ],
        )
        names = visible_text(pages[1][1])
        self.assertEqual(names.count("Fictional <port>"), 2)
        self.assertIn("en", names)
        self.assertIn("cy", names)
        self.assertIn("1886", names)
        self.assertIn("1900", names)
        self.assertIn("51°27′N", visible_text(pages[0][1]))
        self.assertIn("BS <literal>", visible_text(pages[0][1]))
        self.assertIn("1800", visible_text(pages[2][1]))
        self.assertIn("1900", visible_text(pages[2][1]))
        self.assertEqual(references[:2], [[("Place", place.handle)]] * 2)
        self.assertEqual(references[2], [("Citation", self.objects["Citation"].handle)])
        self.assertIn("Private", visible_text(pages[4][1]))
        self.assertIn("Fictional parish", visible_text(pages[5][1]))
        map_action.assert_not_called()
        button = next(
            widget
            for widget in pages[0][1].get_children()
            if isinstance(widget, Gtk.Button)
        )
        button.clicked()
        result = next(
            child
            for child in pages[0][1].get_children()
            if isinstance(child, Gtk.Label) and child.get_text() == "Map unavailable"
        )
        map_action.assert_called_once_with()
        self.assertEqual(result.get_text(), "Map unavailable")
        self.assertFalse(result.get_use_markup())
        button.clicked()
        self.assertEqual(result.get_text(), "")
        self.assertEqual(map_action.call_count, 2)
        self.assertEqual(place.serialize(), before)

    def test_enclosure_date_shows_only_matching_historical_parent_names(self) -> None:
        """A dated place link surfaces its matching parent name without hiding others."""
        place = self.objects["Place"]
        parent = lib.Place()
        parent.get_name().set_value("Current fictional name")
        earlier = lib.PlaceName()
        earlier.set_value("Earlier fictional name")
        earlier.get_date_object().set_yr_mon_day(1850, 1, 1)
        later = lib.PlaceName()
        later.set_value("Later fictional name")
        later.get_date_object().set_yr_mon_day(1900, 1, 1)
        parent.set_alternative_names([earlier, later])
        other_parent = lib.Place()
        other_parent.get_name().set_value("Unmatched fictional parent")
        unmatched = lib.PlaceName()
        unmatched.set_value("Unmatched historical name")
        unmatched.get_date_object().set_yr_mon_day(1920, 1, 1)
        other_parent.set_alternative_names([unmatched])
        reference = lib.PlaceRef()
        reference.get_date_object().set_yr_mon_day(1850, 1, 1)
        other_reference = lib.PlaceRef()
        other_reference.get_date_object().set_yr_mon_day(1800, 1, 1)
        with DbTxn("Dated fictional place hierarchy", self.database) as txn:
            self.database.add_place(parent, txn)
            self.database.add_place(other_parent, txn)
            reference.set_reference_handle(parent.handle)
            other_reference.set_reference_handle(other_parent.handle)
            place.add_placeref(reference)
            place.add_placeref(other_reference)
            self.database.commit_place(place, txn)
        place_before = place.serialize()
        parents_before = (
            self.database.get_place_from_handle(parent.handle).serialize(),
            self.database.get_place_from_handle(other_parent.handle).serialize(),
        )
        event_date = lib.Date()
        event_date.set_yr_mon_day(1900, 1, 1)
        pages = place_pages(
            place,
            lambda items: Gtk.Label(label=str(items)),
            Mock(return_value=""),
            database=self.database,
            event_date=event_date,
        )
        self.widgets.extend(widget for _title, widget in pages)
        self.assertIsInstance(pages[1][1], Gtk.Widget)
        self.assertIn(place.get_name().get_value(), visible_text(pages[1][1]))
        notebook = Gtk.Notebook()
        for title, page in pages:
            notebook.append_page(page, Gtk.Label(label=title))
        self.assertEqual(notebook.get_n_pages(), 5)
        hierarchy = visible_text(pages[2][1])
        self.assertIn("Earlier fictional name", hierarchy)
        self.assertNotIn("Later fictional name", hierarchy)
        self.assertNotIn("Current fictional name", hierarchy)
        self.assertIn("No dated names match this context.", hierarchy)
        self.assertNotIn("Unmatched historical name", hierarchy)
        self.assertNotIn("Event-date context", hierarchy)
        self.assertIn("1850", hierarchy)
        self.assertIn("1800", hierarchy)
        self.assertEqual(place.serialize(), place_before)
        self.assertEqual(
            (
                self.database.get_place_from_handle(parent.handle).serialize(),
                self.database.get_place_from_handle(other_parent.handle).serialize(),
            ),
            parents_before,
        )

    def test_event_date_context_fills_only_an_empty_place_reference_date(self) -> None:
        """Use an event date only when no saved enclosure date is present."""
        place = self.objects["Place"]
        parent = lib.Place()
        parent.get_name().set_value("Current fictional name")
        earlier = lib.PlaceName()
        earlier.set_value("Earlier fictional name")
        earlier.get_date_object().set_yr_mon_day(1850, 1, 1)
        later = lib.PlaceName()
        later.set_value("Later fictional name")
        later.get_date_object().set_yr_mon_day(1900, 1, 1)
        parent.set_alternative_names([earlier, later])
        with DbTxn("Event date context fixture", self.database) as txn:
            self.database.add_place(parent, txn)
            empty_reference = lib.PlaceRef()
            empty_reference.set_reference_handle(parent.handle)
            text_reference = lib.PlaceRef()
            text_reference.set_reference_handle(parent.handle)
            text_reference.get_date_object().set_modifier(lib.Date.MOD_TEXTONLY)
            text_reference.get_date_object().set_text_value("an unparsed date")
            place.add_placeref(empty_reference)
            place.add_placeref(text_reference)
            self.database.commit_place(place, txn)
        event_date = lib.Date()
        event_date.set_yr_mon_day(1850, 1, 1)
        place_before = place.serialize()

        pages = place_pages(
            place,
            lambda items: Gtk.Label(label=str(items)),
            Mock(return_value=""),
            database=self.database,
            event_date=event_date,
        )
        self.widgets.extend(widget for _title, widget in pages)
        self.assertIsInstance(pages[1][1], Gtk.Widget)
        notebook = Gtk.Notebook()
        for title, page in pages:
            notebook.append_page(page, Gtk.Label(label=title))
        self.assertEqual(notebook.get_n_pages(), 5)
        self.assertIn(place.get_name().get_value(), visible_text(pages[1][1]))
        cards = pages[2][1].get_children()[1:]
        event_context = visible_text(cards[0])
        recorded_text_date = visible_text(cards[1])
        self.assertIn("Recorded enclosure date", event_context)
        self.assertIn("Event-date context", event_context)
        self.assertIn("Used to match recorded names", event_context)
        self.assertIn("Earlier fictional name", event_context)
        self.assertNotIn("Later fictional name", event_context)
        self.assertIn("Historical name matching is unavailable", recorded_text_date)
        self.assertNotIn("Event-date context", recorded_text_date)
        self.assertNotIn("Earlier fictional name", recorded_text_date)
        self.assertEqual(place.serialize(), place_before)

    def test_event_place_action_passes_saved_event_date_as_context(self) -> None:
        """The contextual place action passes the event's date without editing it."""
        place = self.objects["Place"]
        event = self.objects["Event"]
        event.set_place_handle(place.handle)
        event.get_date_object().set_yr_mon_day(1886, 6, 12)
        with DbTxn("Event place context fixture", self.database) as txn:
            self.database.commit_event(event, txn)
        before = event.serialize()
        open_place = Mock()
        pages = event_pages(
            event,
            self.database,
            lambda items: Gtk.Label(label=str(items)),
            Mock(return_value=""),
            open_place,
        )
        details = pages[0][1]
        self.widgets.extend(widget for _title, widget in pages)
        button = next(
            child
            for child in details.get_children()
            if isinstance(child, Gtk.Button)
            and child.get_label() == "Open place using event date"
        )
        button.clicked()
        open_place.assert_called_once()
        self.assertEqual(open_place.call_args.args[0], place.handle)
        self.assertEqual(
            open_place.call_args.args[1].serialize(),
            event.get_date_object().serialize(),
        )
        self.assertEqual(event.serialize(), before)

    def test_direct_place_navigation_clears_event_date_context(self) -> None:
        """Ordinary Place links cannot reuse a previously supplied event date."""
        place = self.objects["Place"]
        event_date = lib.Date()
        event_date.set_yr_mon_day(1850, 1, 1)
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        inspector.place_event_context = (self.database, place.handle, event_date)
        button = Gtk.Button()
        with patch("gramps.gui.recordworkspace.open_record") as open_target:
            inspector.cb_open(button, "Place", place.handle, False)
        self.assertIsNone(inspector.place_event_context)
        open_target.assert_called_once_with(self.manager, "Place", place.handle, False)

    def test_place_map_uses_pinned_handle_and_keeps_service_preference(self) -> None:
        """Native map dispatch resolves the captured target, not the list selection."""
        place = self.objects["Place"]
        service = SimpleNamespace(id="Fictional Map", mapservice="Factory")
        provider = Mock()
        plugin_manager = Mock()
        plugin_manager.get_reg_mapservices.return_value = [service]
        plugin_manager.load_plugin.return_value = SimpleNamespace(
            Factory=Mock(return_value=provider)
        )
        with (
            patch(
                "gramps.gui.placeinspector.GuiPluginManager.get_instance",
                return_value=plugin_manager,
            ),
            patch("gramps.gui.placeinspector.config") as preferences,
        ):
            preferences.get.return_value = "Fictional-Map"
            self.assertEqual(
                show_place_map(self.manager, self.database, place.handle), ""
            )
            provider.assert_called_once_with(
                self.database, [(place.handle, None)], self.manager.uistate
            )
            preferences.set.assert_not_called()
            preferences.get.return_value = "Missing"
            self.assertIn(
                "unavailable", show_place_map(self.manager, self.database, place.handle)
            )
            self.assertEqual(provider.call_count, 1)
            plugin_manager.get_reg_mapservices.return_value = [service]
            preferences.get.return_value = "Fictional-Map"
            plugin_manager.load_plugin.return_value = None
            self.assertIn(
                "could not be loaded",
                show_place_map(self.manager, self.database, place.handle),
            )

    def test_place_map_reports_provider_failures_and_retries_in_place(self) -> None:
        """Construction and invocation errors stay visible and can be retried."""
        place = self.objects["Place"]
        service = SimpleNamespace(id="Fictional Map", mapservice="Factory")
        construction_error = "factory & <failure>"
        factory = Mock(side_effect=RuntimeError(construction_error))
        plugin_manager = Mock()
        plugin_manager.get_reg_mapservices.return_value = [service]
        plugin_manager.load_plugin.return_value = SimpleNamespace(Factory=factory)
        before = place.serialize()

        with (
            patch(
                "gramps.gui.placeinspector.GuiPluginManager.get_instance",
                return_value=plugin_manager,
            ),
            patch("gramps.gui.placeinspector.config") as preferences,
        ):
            preferences.get.return_value = "Fictional-Map"
            message = show_place_map(self.manager, self.database, place.handle)
            self.assertIn("Fictional Map", message)
            self.assertIn(construction_error, message)
            self.assertNotIn("<b>", message)
            factory.assert_called_once_with()

            provider = Mock(side_effect=[RuntimeError("provider & <failure>"), None])
            factory.side_effect = None
            factory.return_value = provider
            pages = place_pages(
                place,
                lambda _items: Gtk.Box(),
                lambda: show_place_map(self.manager, self.database, place.handle),
            )
            self.widgets.extend(widget for _title, widget in pages)
            details = pages[0][1]
            button = next(
                child
                for child in details.get_children()
                if isinstance(child, Gtk.Button)
            )
            result = details.get_children()[-1]
            self.assertIsInstance(result, Gtk.Label)

            button.clicked()
            self.assertIn("Fictional Map", result.get_text())
            self.assertIn("provider & <failure>", result.get_text())
            button.clicked()
            self.assertEqual(result.get_text(), "")
            self.assertEqual(provider.call_count, 2)
            preferences.set.assert_not_called()

        self.assertEqual(place.serialize(), before)

    def test_place_map_rejects_stale_and_busy_targets_before_loading(self) -> None:
        """A stale inspector must not send another tree's data to a map provider."""
        place = self.objects["Place"]
        with patch(
            "gramps.gui.placeinspector.GuiPluginManager.get_instance"
        ) as plugins:
            self.hpane.set_sensitive(False)
            self.assertIn(
                "finish", show_place_map(self.manager, self.database, place.handle)
            )
            self.hpane.set_sensitive(True)
            original = self.manager.dbstate
            self.manager.dbstate = SimpleNamespace(db=object())
            self.assertIn(
                "no longer open",
                show_place_map(self.manager, self.database, place.handle),
            )
            self.manager.dbstate = original
            with DbTxn("Remove fictional place", self.database) as transaction:
                self.database.remove_place(place.handle, transaction)
            self.assertIn(
                "no longer available",
                show_place_map(self.manager, self.database, place.handle),
            )
            plugins.assert_not_called()

    def test_original_preview_preserves_file_and_supports_actual_size(self) -> None:
        """Zoom reads the linked original without changing bytes or a saved crop."""
        path = Path(self.directory.name) / "original.png"
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 400, 240)
        pixels.fill(0x006B87FF)
        pixels.savev(str(path), "png", [], [])
        original_bytes = path.read_bytes()
        preview = OriginalImagePreview(str(path), "image/png")
        self.widgets.append(preview)
        self.assertIsNotNone(preview.original)
        with patch.object(preview, "fitted_scale", return_value=0.03):
            preview.scale = None
            preview.render()
            self.assertFalse(preview.zoom_out.get_sensitive())
            self.assertTrue(preview.zoom_in.get_sensitive())
            preview.cb_zoom(preview.zoom_out, 0.8)
            self.assertIsNone(preview.scale)
            self.assertIn("3%", preview.status.get_text())

            preview.scale = 0.05
            preview.render()
            self.assertFalse(preview.zoom_out.get_sensitive())
            self.assertTrue(preview.zoom_in.get_sensitive())
            preview.cb_zoom(preview.zoom_out, 0.8)
            self.assertEqual(preview.scale, 0.05)

            preview.scale = 2.0
            preview.render()
            self.assertTrue(preview.zoom_out.get_sensitive())
            self.assertFalse(preview.zoom_in.get_sensitive())
            preview.cb_zoom(preview.zoom_in, 1.25)
            self.assertEqual(preview.scale, 2.0)

            preview.scale = 0.1
            preview.cb_zoom(preview.zoom_out, 0.8)
            self.assertAlmostEqual(preview.scale, 0.08)
            preview.cb_zoom(preview.zoom_in, 1.25)
            self.assertAlmostEqual(preview.scale, 0.1)

        preview.cb_scale(None, 1.0)
        self.assertEqual(preview.rendered_size, (400, 240))
        preview.cb_zoom(None, 0.8)
        self.assertEqual(preview.rendered_size, (320, 192))
        preview.cb_scale(None, None)
        self.assertLessEqual(preview.rendered_size[0], 400)
        self.assertEqual(path.read_bytes(), original_bytes)

    def test_preview_decode_and_scale_failures_are_recoverable(self) -> None:
        """Never replace good pixels or advertise an unsuccessful zoom as rendered."""
        path = Path(self.directory.name) / "fictional.png"
        path.write_bytes(b"fixture")
        with patch("gramps.gui.recordworkspace.GdkPixbuf") as decoder:
            load = decoder.Pixbuf.new_from_file
            load.return_value = None
            unavailable = OriginalImagePreview(str(path), "image/png")
            self.widgets.append(unavailable)
            self.assertIsNone(unavailable.original)
            self.assertFalse(unavailable.zoom_in.get_sensitive())
            pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 8, 8)
            original = Mock()
            original.get_width.return_value = original.get_height.return_value = 40
            original.scale_simple.return_value = pixels
            loaded = Mock()
            loaded.apply_embedded_orientation.return_value = original
            load.return_value = loaded
            preview = OriginalImagePreview(str(path), "image/png")
            self.widgets.append(preview)
            previous = preview.rendered_size
            original.scale_simple.return_value = None
            preview.cb_scale(preview.zoom_in, 1.5)
            self.assertEqual(preview.rendered_size, previous)
            self.assertIs(preview.image.get_pixbuf(), pixels)
            self.assertIn("unavailable", preview.status.get_text())
            original.scale_simple.return_value = pixels
            preview.render()
            self.assertEqual(preview.rendered_size, (60, 60))

    def test_original_preview_handles_missing_remote_and_non_image_files(self) -> None:
        """Unavailable and unsupported originals keep a safe native-open fallback."""
        path = Path(self.directory.name) / "document.pdf"
        path.write_text("not a real PDF", encoding="utf-8")
        for location, mime in (
            (str(path), "application/pdf"),
            (str(path.parent / "missing.png"), "image/png"),
            ("https://example.invalid/private.png", "image/png"),
            (str(path), "image/png"),
        ):
            preview = OriginalImagePreview(location, mime)
            self.widgets.append(preview)
            self.assertIsNone(preview.original)
            self.assertTrue(
                all(not button.get_sensitive() for button in preview.controls)
            )
            self.assertIn("Open original file", visible_text(preview))

    def test_evidence_counts_distinct_sources_and_personal_family_events(self) -> None:
        """Shared citations count once and missing references do not invent evidence."""
        person, event = self.objects["Person"], self.objects["Event"]
        citation, source = self.objects["Citation"], self.objects["Source"]
        family = self.objects["Family"]
        citation.set_reference_handle(source.handle)
        event.add_citation(citation.handle)
        event.add_citation("missing")
        reference = lib.EventRef()
        reference.ref = event.handle
        person.add_event_ref(reference)
        person.add_citation(citation.handle)
        family.add_event_ref(reference)
        person.add_family_handle(family.handle)
        with DbTxn("Link evidence", self.database) as txn:
            for kind, record in (
                ("citation", citation),
                ("event", event),
                ("family", family),
                ("person", person),
            ):
                getattr(self.database, "commit_" + kind)(record, txn)
        before = person.serialize()
        events, citations, sources = person_evidence(self.database, person)
        self.assertEqual([item.handle for item in events], [event.handle])
        self.assertEqual(citations, {citation.handle})
        self.assertEqual(sources, {source.handle})
        self.assertEqual(person.serialize(), before)
        self.assertEqual(
            person_evidence(self.database, lib.Person()), ([], set(), set())
        )

    def test_union_text_preserves_qualified_dates_and_handles_missing_events(
        self,
    ) -> None:
        """Marriage captions preserve saved date precision without inventing events."""
        family, event = self.objects["Family"], self.objects["Event"]
        family.set_relationship(lib.FamilyRelType.MARRIED)
        event.set_type(lib.EventType.MARRIAGE)
        event.get_date_object().set_yr_mon_day(1908, 0, 0)
        event.get_date_object().set_modifier(lib.Date.MOD_ABOUT)
        reference = lib.EventRef()
        reference.ref = event.handle
        family.add_event_ref(reference)
        missing = lib.EventRef()
        missing.ref = EventHandle("missing")
        family.add_event_ref(missing)
        with DbTxn("Marriage fixture", self.database) as txn:
            self.database.commit_event(event, txn)
        relationship, detail = family_union_text(self.database, family)
        self.assertEqual(relationship, str(family.get_relationship()))
        self.assertIn("1908", detail)
        self.assertNotEqual(detail, "1908")
        self.assertEqual(family_union_text(self.database, lib.Family())[1], "")

    def test_primary_portrait_uses_native_crop_without_changing_media(self) -> None:
        """Resolve the primary gallery crop and retain its original file and path."""
        portrait = Path(self.directory.name) / "portrait.png"
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 40, 60)
        pixels.fill(0x008080FF)
        pixels.savev(str(portrait), "png", [], [])
        original = portrait.read_bytes()
        media = self.objects["Media"]
        media.set_path(str(portrait))
        media.set_mime_type("image/png")
        reference = lib.MediaRef()
        reference.ref = media.handle
        reference.set_rectangle((10, 20, 90, 80))
        person = self.objects["Person"]
        person.add_media_reference(reference)
        with DbTxn("Set portrait fixture", self.database) as txn:
            self.database.commit_media(media, txn)
            self.database.commit_person(person, txn)
        before = person.serialize()
        with patch(
            "gramps.gui.recordworkspace.get_thumbnail_path", return_value=str(portrait)
        ) as thumbnail:
            avatar = person_avatar(person, 82, self.database, portrait=True)
            self.widgets.append(avatar)
            self.assertIsInstance(avatar, Gtk.Image)
            thumbnail.assert_called_once_with(
                str(portrait), "image/png", (10, 20, 90, 80)
            )
        self.assertEqual(person.serialize(), before)
        self.assertEqual(portrait.read_bytes(), original)
        self.assertEqual(
            self.database.get_media_from_handle(media.handle).get_path(), str(portrait)
        )

    def test_missing_and_remote_portraits_fall_back_without_fetch(self) -> None:
        """Neither remote links nor missing files initiate a thumbnail request."""
        person = self.objects["Person"]
        media = self.objects["Media"]
        reference = lib.MediaRef()
        reference.ref = media.handle
        person.add_media_reference(reference)
        for path in (
            "https://example.invalid/portrait.png",
            str(Path(self.directory.name) / "missing.png"),
        ):
            media.set_path(path)
            media.set_mime_type("image/png")
            with DbTxn("Unavailable portrait fixture", self.database) as txn:
                self.database.commit_media(media, txn)
            with patch("gramps.gui.recordworkspace.get_thumbnail_path") as thumbnail:
                avatar = person_avatar(person, 64, self.database)
                self.widgets.append(avatar)
                self.assertIsInstance(avatar, Gtk.Label)
                thumbnail.assert_not_called()

    def test_place_dock_wraps_cropped_thumbnail_in_native_image(self) -> None:
        """Place media render as widgets while the original path and crop stay intact."""
        image_path = Path(self.directory.name) / "place.svg"
        image_path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30"/>',
            encoding="utf-8",
        )
        media = self.objects["Media"]
        media.set_path(str(image_path))
        media.set_mime_type("image/svg+xml")
        reference = lib.MediaRef()
        reference.ref = media.handle
        reference.set_rectangle((10, 10, 90, 90))
        place = self.objects["Place"]
        place.add_media_reference(reference)
        event = self.objects["Event"]
        event.set_place_handle(place.handle)
        event_reference = lib.EventRef()
        event_reference.ref = event.handle
        person = self.objects["Person"]
        person.add_event_ref(event_reference)
        with DbTxn("Place media fixture", self.database) as txn:
            for kind, record in (
                ("media", media),
                ("place", place),
                ("event", event),
                ("person", person),
            ):
                getattr(self.database, "commit_" + kind)(record, txn)
        before = place.serialize()
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 2, 2)
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        with patch(
            "gramps.gui.recordworkspace.get_thumbnail_image", return_value=pixels
        ) as thumbnail:
            dock = inspector.places_dock(person)
            self.widgets.append(dock)
            self.assertIsInstance(dock.get_children()[0].get_children()[0], Gtk.Image)
            thumbnail.assert_called_once_with(
                str(image_path), "image/svg+xml", (10, 10, 90, 90)
            )
        self.assertEqual(
            self.database.get_place_from_handle(place.handle).serialize(), before
        )

    def test_compact_lifespan_preserves_uncertain_date_qualifiers(self) -> None:
        """A compact card cannot turn an approximate birth into an exact year."""
        person = self.objects["Person"]
        event = self.objects["Event"]
        event.get_date_object().set_yr_mon_day(1886, 6, 12)
        event.get_date_object().set_modifier(lib.Date.MOD_ABOUT)
        reference = lib.EventRef()
        reference.ref = event.handle
        person.set_birth_ref(reference)
        with DbTxn("Approximate birth", self.database) as txn:
            self.database.commit_event(event, txn)
        self.assertEqual(
            person_lifespan(self.database, person, compact=True),
            person_lifespan(self.database, person),
        )

    def test_search_clears_index_and_callbacks_on_tree_close(self) -> None:
        """Closing a tree cancels indexing and discards indexed text immediately."""
        dialog = RecordSearch(self.manager)
        self.widgets.append(dialog)
        for _step in range(100):
            if not dialog.idle:
                break
            GLib.MainContext.default().iteration(False)
        self.assertEqual(len(dialog.entries), len(RECORD_VIEWS))
        self.state.emit("no-database", ())
        self.assertEqual(dialog.entries, [])
        self.assertEqual(dialog.idle, 0)
        self.assertEqual(dialog.database_connections, [])

    def test_record_search_no_match_guidance_waits_for_index_and_recovers(self) -> None:
        """Completed empty searches offer recovery without new tree access."""
        before = self.objects["Person"].serialize()
        with (
            patch(
                "gramps.gui.recordworkspace.search_records", return_value=iter(())
            ) as index,
            patch("gramps.gui.recordworkspace.record_object") as resolve,
        ):
            dialog = RecordSearch(self.manager)
            self.widgets.append(dialog)
            dialog.search.set_text("missing fixture")
            dialog.cb_query()
            self.assertIn("Indexing local records", dialog.status.get_text())
            self.assertNotIn("Change the search text", dialog.status.get_text())
            self.assertEqual(dialog.search.get_text(), "missing fixture")

            if dialog.idle:
                GLib.source_remove(dialog.idle)
                dialog.idle = 0
            dialog.indexer = None
            dialog.entries = [
                SearchRecord(
                    "Person",
                    self.objects["Person"].handle,
                    "Fictional person",
                    "fictional person",
                )
            ]
            dialog.kind.set_active_id("Family")
            dialog.cb_query()
            self.assertIn("0 matches in", dialog.status.get_text())
            self.assertIn(
                "Change the search text or choose All record types.",
                dialog.status.get_text(),
            )
            self.assertEqual(dialog.search.get_text(), "missing fixture")
            self.assertEqual(dialog.kind.get_active_id(), "Family")
            resolve.assert_not_called()
            dialog.search.set_text("fictional")
            dialog.kind.set_active_id("Person")
            dialog.cb_query()
            self.assertNotIn("Change the search text", dialog.status.get_text())
            self.assertIn("1 matches in", dialog.status.get_text())
            self.assertEqual(self.objects["Person"].serialize(), before)
            index.assert_called_once_with(self.database)
            resolve.assert_not_called()

    def test_record_search_buttons_name_cached_record_and_keep_exact_actions(
        self,
    ) -> None:
        """Accessible names identify each result without extra lookup or exposure."""
        self.database.readonly = True
        entries = [
            SearchRecord(
                "Person", self.objects["Person"].handle, "<Fictional & person>", ""
            ),
            SearchRecord(
                "Family", self.objects["Family"].handle, "Fictional union", ""
            ),
        ]
        with (
            patch("gramps.gui.recordworkspace.search_records", return_value=iter(())),
            patch("gramps.gui.recordworkspace.record_object") as resolve,
        ):
            dialog = RecordSearch(self.manager)
            self.widgets.append(dialog)
            if dialog.idle:
                GLib.source_remove(dialog.idle)
                dialog.idle = 0
            dialog.indexer = None
            dialog.entries = entries
            dialog.cb_query()
            rows = dialog.results.get_children()
            self.assertEqual(len(rows), 2)
            for row, entry in zip(rows, entries):
                buttons = {
                    child.get_label(): child
                    for child in row.get_child().get_children()
                    if isinstance(child, Gtk.Button)
                }
                record_type = RECORD_VIEWS[entry.kind][1]
                show = buttons[_("Show")]
                edit = buttons[_("Edit")]
                self.assertEqual(
                    show.get_accessible().get_name(),
                    f"{_('Show')}: {entry.label} — {record_type}",
                )
                self.assertEqual(
                    edit.get_accessible().get_name(),
                    f"{_('Edit')}: {entry.label} — {record_type}",
                )
                self.assertTrue(show.get_sensitive())
                self.assertFalse(edit.get_sensitive())

            self.database.readonly = False
            dialog.cb_query()
            rows = dialog.results.get_children()
            captured = []
            with patch(
                "gramps.gui.recordworkspace.open_record", return_value=False
            ) as open_result:
                for row in rows:
                    buttons = {
                        child.get_label(): child
                        for child in row.get_child().get_children()
                        if isinstance(child, Gtk.Button)
                    }
                    buttons[_("Show")].clicked()
                    buttons[_("Edit")].clicked()
                    captured.extend(open_result.call_args_list[-2:])
                self.assertEqual(
                    [call.args[1:] for call in captured],
                    [
                        (entry.kind, entry.handle, edit)
                        for entry in entries
                        for edit in (False, True)
                    ],
                )
            resolve.assert_not_called()

    def test_inspector_note_action_preserves_native_ownership(self) -> None:
        """Ordinary notes use the original editor; To Do remains a separate action."""
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        person = self.objects["Person"]
        with (
            patch("gramps.gui.recordworkspace.EditPerson") as editor,
            patch("gramps.gui.recordworkspace.EditNote") as note_editor,
        ):
            inspector.cb_note(None, person.handle)
            editor.return_value.note_tab.add_button_clicked.assert_called_once_with(
                None
            )
            note_editor.assert_not_called()
            inspector.cb_question(None, person.handle)
            self.assertEqual(
                note_editor.call_args.args[3].get_type(), lib.NoteType.TODO
            )
            editor.return_value.note_tab.capture_append.assert_called_once_with(
                editor.return_value.note_tab.add_callback
            )
            self.assertIs(
                note_editor.call_args.args[4],
                editor.return_value.note_tab.capture_append.return_value,
            )
            editor.reset_mock()
            inspector.cb_note(None, person.handle, Mock())
            inspector.cb_question(None, person.handle, Mock())
            editor.assert_not_called()
            self.database.readonly = True
            inspector.cb_note(None, person.handle)
            editor.assert_not_called()
            self.database.readonly = False
            self.hpane.set_sensitive(False)
            inspector.cb_note(None, person.handle)
            editor.assert_not_called()

    def test_inspector_sources_are_numbered_and_deduplicated(self) -> None:
        """The same source reached by person and event appears once with its count."""
        source = self.objects["Source"]
        source.set_title("Fictional <register>")
        citation = self.objects["Citation"]
        citation.set_reference_handle(source.handle)
        person = self.objects["Person"]
        person.add_citation(citation.handle)
        event = self.objects["Event"]
        event.add_citation(citation.handle)
        reference = lib.EventRef()
        reference.ref = event.handle
        person.add_event_ref(reference)
        with DbTxn("Fictional shared source", self.database) as txn:
            for kind, record in (
                ("source", source),
                ("citation", citation),
                ("event", event),
                ("person", person),
            ):
                getattr(self.database, "commit_" + kind)(record, txn)
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        inspector.cb_database(self.database)
        text = visible_text(inspector)
        self.assertIn("Related source (1)", text)
        self.assertEqual(text.count("1. Fictional <register>"), 1)
        self.assertIn("Add note", text)

    def test_inspector_pinning_updates_and_deletion(self) -> None:
        """Pinned records follow edits and become unavailable after deletion."""
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        inspector.cb_database(self.database)
        inspector.pin.set_active(True)
        self.manager.uistate.get_active.return_value = None
        inspector.cb_follow()
        self.assertIn("Fictional <person>", visible_text(inspector))
        with DbTxn("Delete fictional person", self.database) as txn:
            self.database.remove_person(self.objects["Person"].handle, txn)
        GLib.MainContext.default().iteration(False)
        inspector.render()
        self.assertNotIn("Fictional <person>", visible_text(inspector))
        self.state.emit("no-database", ())
        self.assertIsNone(inspector.target)

    def test_record_inspector_keeps_section_on_refresh_only_for_same_record(
        self,
    ) -> None:
        """Saving evidence must not reset its inspector or carry tabs to another owner."""
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        inspector.target = ("Source", self.objects["Source"].handle)
        inspector.render()
        self.assertIsNotNone(inspector.record_tabs)
        assert inspector.record_tabs is not None
        inspector.record_tabs.set_current_page(2)
        inspector.render()
        self.assertEqual(inspector.record_tabs.get_current_page(), 2)
        inspector.target = ("Repository", self.objects["Repository"].handle)
        inspector.render()
        self.assertEqual(inspector.record_tabs.get_current_page(), 0)
        inspector.cb_closed()
        self.assertIsNone(inspector.record_tabs)
        self.assertIsNone(inspector.record_tab_target)

    def test_dna_test_inspector_preserves_labelled_kit_fields(self) -> None:
        """A kit's assembly/date/owner and repeated values remain distinguishable."""
        kit = self.objects["DNATest"]
        kit.set_person_handle(self.objects["Person"].handle)
        kit.set_account_name("Fictional <DNA account>")
        kit.set_kit_id("Fictional <DNA account>")
        kit.set_genome_build("GRCh38")
        kit.set_y_haplogroup("Fictional-Y")
        kit.set_mt_haplogroup("Fictional-MT")
        kit.get_date_object().set_yr_mon_day(2020, 6, 12)
        with DbTxn("Fictional kit details", self.database) as txn:
            self.database.commit_dnatest(kit, txn)
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        inspector.target = ("DNATest", kit.handle)
        before = kit.serialize()
        inspector.render()
        text = visible_text(inspector)
        for value in (
            "Genome build",
            "GRCh38",
            "Test date",
            "2020",
            "Fictional-Y",
            "Fictional-MT",
            "Test owner",
            "Fictional <person>",
        ):
            self.assertIn(value, text)
        tabs = next(
            child
            for child in inspector.body.get_children()
            if isinstance(child, Gtk.Notebook)
        )
        self.assertEqual(
            visible_text(tabs.get_nth_page(0)).count("Fictional <DNA account>"), 2
        )
        self.assertEqual(
            before, self.database.get_dnatest_from_handle(kit.handle).serialize()
        )

    def test_dna_segments_keep_individual_assemblies_and_zero_measurements(
        self,
    ) -> None:
        """Selection shows complete original segment values without changing totals."""
        match = self.objects["DNAMatch"]
        match.set_shared_cm(44.125)
        match.set_shared_cm_weighted(0.0)
        match.set_segment_count(9)
        for build, chromosome, start in (
            ("GRCh37", "1", 123456),
            ("GRCh38", "X", 987654),
        ):
            segment = lib.DNASegment()
            segment.set_chromosome(chromosome)
            segment.set_genome_build(build)
            segment.set_start_bp(start)
            segment.set_end_bp(start + 100)
            segment.set_start_rsid("rs<fictional>")
            segment.set_origin(lib.DNASegment.ORIGIN_PATERNAL)
            match.add_segment(segment)
        before = match.serialize()
        pages = dict(
            dna_pages(match, self.database, lambda refs: Gtk.Label(label=str(refs)))
        )
        self.widgets.extend(pages.values())
        self.assertIn("44.125", visible_text(pages["Details"]))
        self.assertIn("0.0", visible_text(pages["Details"]))
        self.assertIn("Reported segment count", visible_text(pages["Details"]))
        segments = pages["Segments (2)"]
        self.assertIn("GRCh37", visible_text(segments))
        self.assertIn("123456", visible_text(segments))
        self.assertIn("rs<fictional>", visible_text(segments))
        self.assertIn("Paternal", visible_text(segments))
        tree = segments.get_children()[1].get_child()
        tree.get_selection().select_path(Gtk.TreePath.new_from_indices([1]))
        self.assertIn("GRCh38", visible_text(segments))
        self.assertIn("987654", visible_text(segments))
        self.assertNotIn("123456", visible_text(segments))
        self.assertEqual(before, match.serialize())
        self.assertIn("-1", choice_label(-1, ("Unknown", "Recorded")))

    def test_dna_segment_selection_survives_same_match_refresh(self) -> None:
        """Refreshes retain exact segment identity and fail safely when it changes."""
        match = self.objects["DNAMatch"]
        for index in range(1, 25):
            segment = lib.DNASegment()
            segment.set_chromosome(str(index))
            segment.set_genome_build("GRCh38")
            segment.set_start_bp(index * 1000)
            segment.set_end_bp(index * 1000 + 100)
            segment.set_shared_cm(float(index))
            match.add_segment(segment)
        with DbTxn("Add fictional DNA segments", self.database) as txn:
            self.database.commit_dnamatch(match, txn)

        inspector = RecordInspector(self.manager)
        host = Gtk.Window()
        host.set_default_size(760, 420)
        host.add(inspector)
        inspector.set_no_show_all(False)
        self.widgets.append(host)
        inspector.target = ("DNAMatch", match.handle)
        inspector.render()
        host.show_all()

        context = GLib.MainContext.default()

        def drain_events() -> None:
            """Complete native mapping and one-shot view restoration idles."""
            for _iteration in range(8):
                while context.pending():
                    context.iteration(False)

        def segment_controls() -> tuple[Gtk.Widget, Gtk.ScrolledWindow, Gtk.TreeView]:
            """Locate the stable DNA section and its native list controls."""
            assert inspector.record_tabs is not None
            page = next(
                inspector.record_tabs.get_nth_page(index)
                for index in range(inspector.record_tabs.get_n_pages())
                if inspector.record_tabs.get_nth_page(index).get_name()
                == "gramps-dna-segments"
            )
            scroll = next(
                child
                for child in page.get_children()
                if isinstance(child, Gtk.ScrolledWindow)
            )
            tree = scroll.get_child()
            assert isinstance(tree, Gtk.TreeView)
            return page, scroll, tree

        drain_events()
        assert inspector.record_tabs is not None
        segment_page_index = next(
            index
            for index in range(inspector.record_tabs.get_n_pages())
            if inspector.record_tabs.get_nth_page(index).get_name()
            == "gramps-dna-segments"
        )
        inspector.record_tabs.set_current_page(segment_page_index)
        page, scroll, tree = segment_controls()
        selected_signature = deepcopy(match.get_segment_list()[16].serialize())
        tree.get_selection().select_path(Gtk.TreePath.new_from_indices([16]))
        adjustment = scroll.get_vadjustment()
        maximum = adjustment.get_upper() - adjustment.get_page_size()
        self.assertGreater(maximum, 0)
        adjustment.set_value(min(120.0, maximum))
        tree.grab_focus()
        drain_events()
        self.assertTrue(tree.has_focus())
        saved_scroll = adjustment.get_value()
        segment_state = capture_dna_segment_view_state(inspector.record_tabs, match)
        self.assertIsNotNone(segment_state)
        assert segment_state is not None
        self.assertTrue(segment_state.had_selection)
        self.assertEqual(segment_state.signature, selected_signature)

        match.add_note(self.objects["Note"].handle)
        with DbTxn("Refresh fictional DNA note", self.database) as txn:
            self.database.commit_dnamatch(match, txn)
        expected = deepcopy(match.serialize())
        captured_states = []

        def capture_state(tabs: Gtk.Notebook, record: Any) -> Any:
            """Record the real inspector capture while preserving its behavior."""
            state = capture_dna_segment_view_state(tabs, record)
            captured_states.append(state)
            return state

        with (
            patch(
                "gramps.gui.recordworkspace.capture_dna_segment_view_state",
                side_effect=capture_state,
            ) as capture_mock,
            patch(
                "gramps.gui.recordworkspace.dna_pages", wraps=dna_pages
            ) as build_pages,
        ):
            inspector.render()
            capture_mock.assert_called_once()
            self.assertEqual(
                build_pages.call_args.args[3].signature, selected_signature
            )
            if captured_states[0] is None:
                self.fail("Missing captured DNA selection")
            self.assertTrue(captured_states[0].had_selection)
            self.assertEqual(
                build_pages.call_args.args[0].get_segment_list()[16].serialize(),
                selected_signature,
            )
        drain_events()
        page, scroll, tree = segment_controls()
        self.assertEqual(inspector.record_tabs.get_current_page(), segment_page_index)
        selected = tree.get_selection().get_selected()
        self.assertEqual(
            selected[0][selected[1]][0],
            "17",
            msg=(
                f"state={captured_states[0]!r}; "
                f"matching={[index for index, item in enumerate(match.get_segment_list()) if item.serialize() == selected_signature]}; "
                f"page={visible_text(page)}"
            ),
        )
        self.assertAlmostEqual(scroll.get_vadjustment().get_value(), saved_scroll)
        self.assertTrue(tree.has_focus())
        self.assertEqual(match.serialize(), expected)

        match.add_segment(lib.DNASegment())
        with DbTxn("Add another fictional DNA segment", self.database) as txn:
            self.database.commit_dnamatch(match, txn)
        expected = deepcopy(match.serialize())
        state_before_count_refresh = capture_dna_segment_view_state(
            inspector.record_tabs, match
        )
        if state_before_count_refresh is None:
            self.fail("Missing selection before adding a segment")
        self.assertEqual(state_before_count_refresh.signature, selected_signature)
        with (
            patch(
                "gramps.gui.recordworkspace.capture_dna_segment_view_state",
                wraps=capture_dna_segment_view_state,
            ) as capture_state,
            patch(
                "gramps.gui.recordworkspace.dna_pages", wraps=dna_pages
            ) as build_pages,
        ):
            inspector.render()
            capture_state.assert_called_once()
            self.assertEqual(
                build_pages.call_args.args[3].signature, selected_signature
            )
        drain_events()
        self.assertEqual(inspector.record_tabs.get_current_page(), segment_page_index)
        self.assertEqual(
            inspector.record_tabs.get_tab_label_text(
                inspector.record_tabs.get_nth_page(segment_page_index)
            ),
            "Segments (25)",
        )
        page, _scroll, tree = segment_controls()
        selected_row = tree.get_selection().get_selected()
        self.assertEqual(
            selected_row[0][selected_row[1]][0],
            "17",
            msg=(
                f"state={state_before_count_refresh!r}; "
                f"matches={[index for index, item in enumerate(match.get_segment_list()) if item.serialize() == selected_signature]}; "
                f"page={visible_text(page)}"
            ),
        )
        self.assertIn(
            f"{selected_signature[1]}\nStart (base pairs)", visible_text(page)
        )
        self.assertEqual(match.serialize(), expected)

        segments = match.get_segment_list()
        selected_segment = next(
            segment for segment in segments if segment.serialize() == selected_signature
        )
        match.set_segment_list(
            [selected_segment]
            + [segment for segment in segments if segment is not selected_segment]
        )
        self.assertEqual(match.get_segment_list()[0].serialize(), selected_signature)
        with DbTxn("Reorder fictional DNA segments", self.database) as txn:
            self.database.commit_dnamatch(match, txn)
        expected = deepcopy(match.serialize())
        with patch(
            "gramps.gui.recordworkspace.dna_pages", wraps=dna_pages
        ) as build_pages:
            inspector.render()
            self.assertEqual(
                build_pages.call_args.args[0].get_segment_list()[0].serialize(),
                selected_signature,
            )
            self.assertEqual(
                build_pages.call_args.args[3].signature, selected_signature
            )
        drain_events()
        page, _scroll, tree = segment_controls()
        self.assertEqual(tree.get_selection().get_selected()[0][0][0], "1")
        details = visible_text(page)
        self.assertIn(f"{selected_signature[1]}\nStart (base pairs)", details)
        other_start = next(
            segment.get_start_bp()
            for segment in match.get_segment_list()
            if segment.serialize() != selected_signature
        )
        self.assertNotIn(f"{other_start}\nStart (base pairs)", details)
        self.assertEqual(match.serialize(), expected)

        segments = match.get_segment_list()
        match.set_segment_list(
            [
                segment
                for segment in segments
                if segment.serialize() != selected_signature
            ]
        )
        with DbTxn("Remove selected fictional DNA segment", self.database) as txn:
            self.database.commit_dnamatch(match, txn)
        expected = deepcopy(match.serialize())
        state_before_removal_refresh = capture_dna_segment_view_state(
            inspector.record_tabs, match
        )
        if state_before_removal_refresh is None:
            self.fail("Missing selection before removing a segment")
        self.assertEqual(state_before_removal_refresh.signature, selected_signature)
        with patch(
            "gramps.gui.recordworkspace.dna_pages", wraps=dna_pages
        ) as build_pages:
            inspector.render()
            self.assertEqual(
                build_pages.call_args.args[3].signature, selected_signature
            )
        page, _scroll, tree = segment_controls()
        self.assertIsNone(tree.get_selection().get_selected()[1])
        drain_events()
        page, _scroll, tree = segment_controls()
        self.assertIsNone(tree.get_selection().get_selected()[1])
        self.assertIn("changed or is ambiguous", visible_text(page))
        self.assertEqual(match.serialize(), expected)

        tree.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))
        duplicate = deepcopy(match.get_segment_list()[0])
        match.add_segment(duplicate)
        with DbTxn("Duplicate fictional DNA segment", self.database) as txn:
            self.database.commit_dnamatch(match, txn)
        expected = deepcopy(match.serialize())
        duplicate_signature = capture_dna_segment_view_state(
            inspector.record_tabs, match
        )
        if duplicate_signature is None:
            self.fail("Missing duplicate segment selection")
        self.assertEqual(duplicate_signature.signature, duplicate.serialize())
        with patch(
            "gramps.gui.recordworkspace.dna_pages", wraps=dna_pages
        ) as build_pages:
            inspector.render()
            self.assertEqual(
                build_pages.call_args.args[3].signature,
                duplicate.serialize(),
            )
        drain_events()
        page, _scroll, tree = segment_controls()
        self.assertIsNone(tree.get_selection().get_selected()[1])
        self.assertIn("changed or is ambiguous", visible_text(page))
        self.assertEqual(match.serialize(), expected)

        other_match = lib.DNAMatch()
        other_segment = lib.DNASegment()
        other_segment.set_chromosome("X")
        other_match.add_segment(other_segment)
        with DbTxn("Add another fictional DNA match", self.database) as txn:
            self.database.add_dnamatch(other_match, txn)
        other_expected = deepcopy(other_match.serialize())
        inspector.target = ("DNAMatch", other_match.handle)
        inspector.render()
        drain_events()
        assert inspector.record_tabs is not None
        self.assertEqual(inspector.record_tabs.get_current_page(), 0)
        new_page, _scroll, new_tree = segment_controls()
        self.assertEqual(new_tree.get_selection().get_selected()[0][0][0], "1")
        self.assertNotIn("changed or is ambiguous", visible_text(new_page))
        self.assertEqual(other_match.serialize(), other_expected)

    def test_dna_hypothesis_evidence_retains_ownership(self) -> None:
        """Predictions and ancestor claims keep their own notes and citations."""
        match = self.objects["DNAMatch"]
        prediction = lib.PredictedRelationship()
        prediction.set_description("Fictional <prediction>")
        prediction.set_probability(12.5)
        prediction.add_citation(self.objects["Citation"].handle)
        match.add_predicted_relationship(prediction)
        ancestor = lib.SharedAncestor()
        ancestor.set_description("Fictional <hypothesis>")
        ancestor.set_confidence(lib.SharedAncestor.CONF_REJECTED)
        ancestor.add_note(self.objects["Note"].handle)
        match.add_shared_ancestor(ancestor)
        seen = []

        def links(refs: list) -> Gtk.Widget:
            """Record which evidence list belongs to each rendered section."""
            seen.append(refs)
            return Gtk.Label(label=str(refs))

        pages = dict(dna_pages(match, self.database, links))
        self.widgets.extend(pages.values())
        text = visible_text(pages["Research"])
        self.assertIn("Fictional <prediction>", text)
        self.assertIn("Fictional <hypothesis>", text)
        self.assertIn("12.5", text)
        self.assertIn("Rejected", text)
        self.assertIn([("Citation", self.objects["Citation"].handle)], seen)
        self.assertIn([("Note", self.objects["Note"].handle)], seen)
        self.assertNotIn(
            [
                ("Citation", self.objects["Citation"].handle),
                ("Note", self.objects["Note"].handle),
            ],
            seen,
        )

    def test_dna_attribute_evidence_and_privacy_stay_with_each_marker(self) -> None:
        """Marker evidence is distinct from evidence on the kit or another marker."""
        kit = self.objects["DNATest"]
        seen = []
        for name, private in (("DYS-fictional", True), ("HVR-fictional", False)):
            attribute = lib.DNAAttribute()
            attribute.set_type(name)
            attribute.set_value("12")
            attribute.set_privacy(private)
            if private:
                attribute.add_citation(self.objects["Citation"].handle)
            else:
                attribute.add_note(self.objects["Note"].handle)
            kit.add_attribute(attribute)

        def links(refs: list) -> Gtk.Widget:
            """Capture each marker's own evidence group."""
            seen.append(refs)
            return Gtk.Label(label=str(refs))

        before = kit.serialize()
        pages = dict(dna_pages(kit, self.database, links))
        self.widgets.extend(pages.values())
        text = visible_text(pages["Attributes"])
        self.assertIn("DYS-fictional", text)
        self.assertIn("HVR-fictional", text)
        self.assertEqual(text.count("Private attribute"), 1)
        self.assertIn([("Citation", self.objects["Citation"].handle)], seen)
        self.assertIn([("Note", self.objects["Note"].handle)], seen)
        self.assertEqual(before, kit.serialize())

    def test_dna_tree_context_is_explicit_and_handles_unlinked_kits(self) -> None:
        """Rendering does not calculate a relationship or invent an absent owner."""
        match = self.objects["DNAMatch"]
        with patch("gramps.gui.dnainspector.get_relationship_calculator") as calculator:
            for subject, other in (
                (None, None),
                (self.objects["DNATest"].handle, None),
            ):
                match.set_subject_test_handle(subject)
                match.set_match_test_handle(other)
                before = match.serialize()
                pages = dict(
                    dna_pages(
                        match,
                        self.database,
                        lambda refs: Gtk.Label(label=str(refs)),
                    )
                )
                self.widgets.extend(pages.values())
                research = pages["Research"]
                compare = research.get_children()[1]
                self.assertFalse(compare.get_sensitive())
                self.assertIn("Link both kits to this match", visible_text(research))
                self.assertEqual(before, match.serialize())
                calculator.assert_not_called()

            match.set_subject_test_handle(self.objects["DNATest"].handle)
            match.set_match_test_handle(self.objects["DNATest"].handle)
            before = match.serialize()
            pages = dict(
                dna_pages(match, self.database, lambda refs: Gtk.Label(label=str(refs)))
            )
            self.widgets.extend(pages.values())
            research = pages["Research"]
            compare = research.get_children()[1]
            self.assertTrue(compare.get_sensitive())
            self.assertNotIn("Link both kits to this match", visible_text(research))
            self.assertEqual(before, match.serialize())
            compare.clicked()
            calculator.assert_not_called()
            self.assertIn("Link both kits to people", visible_text(research))
            self.assertEqual(before, match.serialize())
            kit = self.objects["DNATest"]
            kit.set_person_handle(self.objects["Person"].handle)
            with DbTxn("Link fictional kit owner", self.database) as txn:
                self.database.commit_dnatest(kit, txn)
            before_kit = kit.serialize()
            before_match = match.serialize()
            with patch.object(
                self.database, "get_person_from_handle", return_value=None
            ):
                compare.clicked()
            unavailable = visible_text(research)
            self.assertIn(
                "A linked person is unavailable in this database view.", unavailable
            )
            self.assertNotIn("Link both kits to people", unavailable)
            self.assertNotIn(self.objects["Person"].get_gramps_id(), unavailable)
            self.assertNotIn(
                self.objects["Person"].get_primary_name().get_name(), unavailable
            )
            self.assertEqual(kit.serialize(), before_kit)
            self.assertEqual(match.serialize(), before_match)
            calculator.assert_not_called()

            with patch.object(
                self.database,
                "get_person_from_handle",
                side_effect=RuntimeError("<database> & José"),
            ):
                compare.clicked()
            read_error = visible_text(research)
            self.assertIn(
                "Could not compare recorded family-tree relationships", read_error
            )
            self.assertIn("<database> & José", read_error)
            self.assertNotIn(self.objects["Person"].get_gramps_id(), read_error)
            calculator.assert_not_called()

            compare.clicked()
            self.assertIn(
                "Both kits are linked to the same person", visible_text(research)
            )
            with patch.object(self.database, "is_open", return_value=False):
                compare.clicked()
            calculator.assert_not_called()

    def test_dna_tree_comparison_names_people_and_relationship_direction(self) -> None:
        """Comparison labels the match-to-subject direction with public identities."""
        subject = self.objects["Person"]
        match_person = lib.Person()
        match_person.get_primary_name().set_first_name("Fictional <person>")
        for person in (subject, match_person):
            surname = lib.Surname()
            surname.set_surname("Shared")
            person.get_primary_name().set_surname_list([surname])
        subject_kit = self.objects["DNATest"]
        match_kit = lib.DNATest()
        family = lib.Family()
        family.set_father_handle(subject.handle)
        child = lib.ChildRef()
        child.ref = match_person.handle
        family.add_child_ref(child)
        match = self.objects["DNAMatch"]
        with DbTxn("Fictional DNA parent and child", self.database) as txn:
            self.database.commit_person(subject, txn)
            self.database.add_person(match_person, txn)
            self.database.add_dnatest(match_kit, txn)
            self.database.add_family(family, txn)
            subject_kit.set_person_handle(subject.handle)
            match_kit.set_person_handle(match_person.handle)
            self.database.commit_dnatest(subject_kit, txn)
            self.database.commit_dnatest(match_kit, txn)
            match.set_subject_test_handle(subject_kit.handle)
            match.set_match_test_handle(match_kit.handle)
            self.database.commit_dnamatch(match, txn)

        before = (
            subject.serialize(),
            match_person.serialize(),
            subject_kit.serialize(),
            match_kit.serialize(),
            match.serialize(),
            family.serialize(),
        )
        pages = dict(
            dna_pages(match, self.database, lambda refs: Gtk.Label(label=str(refs)))
        )
        self.widgets.extend(pages.values())
        research = pages["Research"]
        self.window.add(research)
        self.window.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        compare = research.get_children()[1]
        error_label = research.get_children()[2]
        context = research.get_children()[3]
        compare.grab_focus()
        self.assertTrue(compare.has_focus())
        self.assertFalse(context.get_children())
        subject_name = name_displayer.display(subject)
        match_name = name_displayer.display(match_person)
        self.assertEqual(subject_name, match_name)
        with patch("gramps.gui.dnainspector.get_relationship_calculator") as factory:
            calculator = factory.return_value
            calculator.get_all_relationships.side_effect = lambda _db, first, second: (
                (["Child"], []) if first.handle == subject.handle else (["Parent"], [])
            )
            self.assertEqual(factory.call_count, 0)
            compare.clicked()
            text = visible_text(research)
            self.assertIn(
                "Subject person: %s (%s)" % (subject_name, subject.get_gramps_id()),
                text,
            )
            self.assertIn(
                "Match person: %s (%s)" % (match_name, match_person.get_gramps_id()),
                text,
            )
            self.assertIn(
                "Match person's recorded relationship to subject person", text
            )
            self.assertIn("Child", text)
            self.assertEqual(
                calculator.get_all_relationships.call_args.args[1:],
                (subject, match_person),
            )
            successful_calls = calculator.get_all_relationships.call_count
            factory.side_effect = RuntimeError("<calculator> & José")
            compare.clicked()
            self.assertIn(
                "Could not compare recorded family-tree relationships",
                error_label.get_text(),
            )
            self.assertIn("<calculator> & José", error_label.get_text())
            self.assertTrue(error_label.get_selectable())
            self.assertTrue(compare.has_focus())
            self.assertEqual(
                calculator.get_all_relationships.call_count, successful_calls
            )

            factory.side_effect = None
            calculator.get_all_relationships.side_effect = RuntimeError(
                "relationship & <links>"
            )
            compare.clicked()
            self.assertIn("relationship & <links>", error_label.get_text())
            self.assertFalse(context.get_children())

            calculator.get_all_relationships.side_effect = None
            calculator.get_all_relationships.return_value = (["Child"], [])
            calls_before_retry = calculator.get_all_relationships.call_count
            compare.clicked()
            self.assertEqual(
                calculator.get_all_relationships.call_count, calls_before_retry + 1
            )
            self.assertEqual(error_label.get_text(), "")
            self.assertIn("Child", visible_text(research))
            calculator.get_all_relationships.side_effect = lambda _db, first, second: (
                (["Child"], []) if first.handle == subject.handle else (["Parent"], [])
            )
            self.assertEqual(
                (
                    subject.serialize(),
                    match_person.serialize(),
                    subject_kit.serialize(),
                    match_kit.serialize(),
                    match.serialize(),
                    family.serialize(),
                ),
                before,
            )

            match.set_subject_test_handle(match_kit.handle)
            match.set_match_test_handle(subject_kit.handle)
            with DbTxn("Swap fictional DNA comparison", self.database) as txn:
                self.database.commit_dnamatch(match, txn)
            reverse_pages = dict(
                dna_pages(
                    self.database.get_dnamatch_from_handle(match.handle),
                    self.database,
                    lambda refs: Gtk.Label(label=str(refs)),
                )
            )
            self.widgets.extend(reverse_pages.values())
            reverse = reverse_pages["Research"]
            reverse.get_children()[1].clicked()
            reverse_text = visible_text(reverse)
            self.assertIn(
                "Subject person: %s (%s)" % (match_name, match_person.get_gramps_id()),
                reverse_text,
            )
            self.assertIn(
                "Match person: %s (%s)" % (subject_name, subject.get_gramps_id()),
                reverse_text,
            )
            self.assertIn("Parent", reverse_text)
            self.assertEqual(
                calculator.get_all_relationships.call_args.args[1:],
                (match_person, subject),
            )

    def test_gramplet_controls_close_on_view_tree_and_anchor_changes(self) -> None:
        """Transient controls cannot keep actions bound to a departed native view."""
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        anchor = Gtk.Button(label="Gramplets")
        self.window.add(anchor)
        self.window.show_all()
        self.manager.active_page.configure = Mock()
        original_page = self.manager.active_page
        inspector.cb_gramplets(anchor)
        self.assertIn(
            "Research Widgets for this view", visible_text(inspector.gramplet_popover)
        )
        inspector.close_gramplet_controls()
        self.assertIsNone(inspector.gramplet_anchor)
        inspector.cb_gramplets(anchor)
        self.manager.active_page = SimpleNamespace(
            navigation_type=lambda: "Person", navigation_group=lambda: 0
        )
        inspector.update_view()
        self.assertIsNone(inspector.gramplet_popover)
        original_page.configure.assert_not_called()
        inspector.cb_gramplets(anchor)
        self.state.emit("no-database", ())
        self.assertIsNone(inspector.gramplet_popover)
        inspector.closing_tree = False
        inspector.cb_gramplets(anchor)
        anchor.destroy()
        self.assertIsNone(inspector.gramplet_popover)
        self.assertIsNone(inspector.gramplet_anchor)

    def test_gramplet_menu_reuses_original_native_actions_and_model(self) -> None:
        """A second entrypoint shares action contracts without owning plugin instances."""

        class EmptyBar(GrampletBar):
            """Construct native GTK ownership without loading any saved plugins."""

            def __init__(self) -> None:
                """Keep the menu contract independent of profile configuration."""
                Gtk.Notebook.__init__(self)

        bar = EmptyBar()
        self.widgets.append(bar)
        native_button = Gtk.MenuButton()
        actions = Gio.SimpleActionGroup()
        action = Gio.SimpleAction.new("add", GLib.VariantType.new("s"))
        activated = Mock()
        action.connect("activate", activated)
        actions.add_action(action)
        native_button.insert_action_group("menu", actions)
        bar.set_action_widget(native_button, Gtk.PackType.END)
        bar.menu = Gio.Menu()
        bar.menu.append("Fictional compatible panel", "menu.add('fixture')")
        with patch.object(bar, "_GrampletBar__refresh_menu") as refresh:
            button = bar.create_menu_button("Add / remove")
            self.widgets.append(button)
            self.assertIs(button.get_menu_model(), bar.menu)
            self.assertIs(button.get_action_group("menu"), actions)
            refresh.assert_called_once()
            button.get_action_group("menu").activate_action(
                "add", GLib.Variant.new_string("fixture")
            )
            activated.assert_called_once()
            self.assertEqual(activated.call_args.args[1].get_string(), "fixture")
        button.destroy()
        self.assertIs(bar.get_action_widget(Gtk.PackType.END), native_button)

    def test_busy_and_deleted_results_cannot_dispatch(self) -> None:
        """A pending search never bypasses the application lock or stale lookup."""
        self.hpane.set_sensitive(False)
        self.assertFalse(
            open_record(self.manager, "Person", self.objects["Person"].handle)
        )
        self.hpane.set_sensitive(True)
        with DbTxn("Delete fictional tag", self.database) as txn:
            self.database.remove_tag(self.objects["Tag"].handle, txn)
        self.assertFalse(open_record(self.manager, "Tag", self.objects["Tag"].handle))
        self.manager.tags.cb_organize_tags.assert_not_called()

    def test_compact_inspector_preserves_preference_and_closes_in_classic(self) -> None:
        """A temporary panel remains visible without changing the saved dock choice."""
        keys = ("interface.modern-workspace", "interface.workspace-inspector")
        saved = {key: config.get(key) for key in keys}
        for key, value in saved.items():
            self.addCleanup(config.set, key, value)
        config.set(keys[0], True)
        config.set(keys[1], False)
        self.manager.workspace_split = Gtk.Paned()
        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        button = Gtk.Button(label="Inspector")
        host.pack_start(button, False, False, 0)
        host.pack_start(self.manager.workspace_split, True, True, 0)
        self.window.add(host)
        self.window.show_all()
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        with patch.object(self.window, "get_allocated_width", return_value=1000):
            inspector.cb_visibility()
            self.assertTrue(inspector.compact)
            self.assertIsNone(inspector.get_parent())
            inspector.open_popover(button)
            inspector.cb_visibility()
            self.assertTrue(inspector.get_visible())
            self.assertFalse(config.get(keys[1]))
            config.set(keys[0], False)
            self.assertIsNone(inspector.popover)
            self.assertFalse(inspector.get_visible())

        with patch.object(self.window, "get_allocated_width", return_value=1600):
            config.set(keys[0], True)
            inspector.cb_visibility()
            self.assertIs(inspector.get_parent(), self.manager.workspace_split)
            self.assertFalse(inspector.get_visible())

        with patch.object(self.window, "get_allocated_width", return_value=1600):
            config.set(keys[1], True)
            self.manager.active_page.reading_evidence = True
            inspector.cb_visibility()
            self.assertTrue(inspector.compact)
            self.assertFalse(inspector.get_visible())
            self.assertTrue(config.get(keys[1]))
            self.manager.active_page.reading_evidence = False
            inspector.cb_visibility()
            self.assertFalse(inspector.compact)
            self.assertTrue(inspector.get_visible())

    def test_dock_note_selection_preserves_every_note_and_readonly_state(self) -> None:
        """Every linked note remains selectable and honours database permissions."""
        application = Gtk.Application(flags=Gio.ApplicationFlags.NON_UNIQUE)
        application.register(None)
        self.manager.uistate.uimanager = UIManager(application, "<interface/>")
        self.manager.uistate.gwm.get_item_from_id.return_value = None
        person = self.objects["Person"]
        first = self.objects["Note"]
        first.set("First research note")
        second = lib.Note()
        second.set("Second research note")
        with DbTxn("Link fictional notes", self.database) as txn:
            self.database.commit_note(first, txn)
            self.database.add_note(second, txn)
            person.set_note_list([first.handle, second.handle])
            self.database.commit_person(person, txn)
        before = [first.serialize(), second.serialize()]
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        dock = inspector.notes_dock(person)
        self.widgets.append(dock)
        choices = dock.get_children()[0].get_children()[0]
        self.assertEqual(len(choices.get_model()), 2)
        choices.set_active_id(second.handle)
        draft = inspector.note_drafts.get(second)
        self.assertEqual(draft.editor.get_text().get_string(), second.get())
        draft.editor.set_text(lib.StyledText("Retained second note draft"))
        self.database.readonly = True
        choices.set_active_id(first.handle)
        self.assertFalse(inspector.note_drafts.get(first).editor.get_editable())
        self.database.readonly = False
        choices.set_active_id(second.handle)
        self.assertEqual(
            inspector.note_drafts.get(second).editor.get_text().get_string(),
            "Retained second note draft",
        )
        self.assertEqual(
            [
                self.database.get_note_from_handle(note.handle).serialize()
                for note in (first, second)
            ],
            before,
        )

    def test_close_does_not_refollow_the_old_tree_when_unpinning(self) -> None:
        """No-database is emitted before the old backend closes; its text must clear."""
        inspector = RecordInspector(self.manager)
        self.widgets.append(inspector)
        inspector.cb_database(self.database)
        inspector.pin.set_active(True)
        self.state.emit("no-database", ())
        self.assertIsNone(inspector.target)
        self.assertNotIn("Fictional <person>", visible_text(inspector))

    def test_shared_citation_attachment_is_idempotent_and_undoable(self) -> None:
        """Batch evidence reuse adds one shared reference and leaves other fields intact."""
        person = self.objects["Person"]
        citation = self.objects["Citation"]
        before = self.database.get_person_from_handle(person.handle).serialize()
        self.assertEqual(
            attach_citation_to_people(
                self.database, citation.handle, [person.handle, person.handle]
            ),
            1,
        )
        self.assertEqual(
            attach_citation_to_people(self.database, citation.handle, [person.handle]),
            0,
        )
        saved = self.database.get_person_from_handle(person.handle)
        self.assertEqual(saved.get_citation_list(), [citation.handle])
        self.assertEqual(self.database.get_number_of_citations(), 1)
        self.database.undo()
        self.assertEqual(
            self.database.get_person_from_handle(person.handle).serialize(), before
        )

    def test_shared_citation_batch_rolls_back_after_commit_failure(self) -> None:
        """No first-person attachment survives a later failure in the same operation."""
        second = lib.Person()
        with DbTxn("Second fictional person", self.database) as txn:
            self.database.add_person(second, txn)
        first = self.objects["Person"]
        commit = self.database.commit_person

        def fail_second(record: lib.Person, txn: Any) -> None:
            """Fail only after the first record has reached the real transaction."""
            if record.handle == second.handle:
                raise ValueError("Fictional storage failure")
            commit(record, txn)

        with (
            patch.object(self.database, "commit_person", side_effect=fail_second),
            self.assertRaises(ValueError),
        ):
            attach_citation_to_people(
                self.database,
                self.objects["Citation"].handle,
                [first.handle, second.handle],
            )
        self.assertEqual(
            self.database.get_person_from_handle(first.handle).get_citation_list(), []
        )
        self.assertEqual(
            self.database.get_person_from_handle(second.handle).get_citation_list(), []
        )

    def test_evidence_originals_include_source_and_citation_attachments(self) -> None:
        """Originals attached to a shared citation remain discoverable under its source."""
        source, citation, media = (
            self.objects[kind] for kind in ("Source", "Citation", "Media")
        )
        reference = lib.MediaRef()
        reference.ref = media.handle
        source.add_media_reference(reference)
        citation.set_reference_handle(source.handle)
        citation.set_page("Citation-only original")
        citation.add_media_reference(reference)
        with DbTxn("Attach fictional original references", self.database) as txn:
            self.database.commit_source(source, txn)
            self.database.commit_citation(citation, txn)
        view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        view.dbstate = self.state
        view.uistate = self.manager.uistate
        body = view.media(source)
        self.widgets.append(body)
        self.assertEqual(len(body.get_children()), 2)
        text = visible_text(body)
        self.assertIn("Source originals", text)
        self.assertIn("Citation-only original", text)
        self.assertIn("Original file unavailable", text)

    def evidence_citation_copy_fixture(
        self,
    ) -> tuple[EvidenceWorkspaceView, Gtk.Button, Gtk.Label, lib.Source, lib.Citation]:
        """Build a fictional source card with its accessible copy feedback."""
        source = self.objects["Source"]
        citation = self.objects["Citation"]
        citation.set_reference_handle(source.handle)
        with DbTxn("Link fictional citation", self.database) as txn:
            self.database.commit_citation(citation, txn)
        view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        view.dbstate = self.state
        view.uistate = SimpleNamespace(window=self.window)
        with patch(
            "gramps.plugins.view.evidenceworkspace.citation_text",
            return_value="Fictional citation preview",
        ):
            body = view.citations(source)
        self.widgets.append(body)

        def find_named(widget: Gtk.Widget, name: str) -> Gtk.Widget | None:
            """Find exact action/status widgets in the real source card."""
            if widget.get_name() == name:
                return widget
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    match = find_named(child, name)
                    if match is not None:
                        return match
            return None

        copy = find_named(body, "gramps-evidence-copy-citation")
        status = find_named(body, "gramps-evidence-copy-citation-status")
        self.assertIsInstance(copy, Gtk.Button)
        self.assertIsInstance(status, Gtk.Label)
        return view, copy, status, source, citation

    def evidence_reader_fixture(self) -> EvidenceReader:
        """Create duplicate references and separately owned fictional notes."""
        source, citation, media, note = (
            self.objects[kind] for kind in ("Source", "Citation", "Media", "Note")
        )
        path = Path(self.directory.name) / "original.png"
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 600, 400)
        pixels.fill(0x006B87FF)
        pixels.savev(str(path), "png", [], [])
        media.set_path(str(path))
        media.set_mime_type("image/png")
        source.set_title("Fictional parish register")
        citation.set_reference_handle(source.handle)
        citation.set_page("Page 12 — fictional entry")
        note.set("Fictional transcription <literal> & independent note")
        citation.add_note(note.handle)
        for rectangle in ((0, 0, 50, 50), (50, 50, 100, 100)):
            reference = lib.MediaRef()
            reference.ref = media.handle
            reference.set_rectangle(rectangle)
            citation.add_media_reference(reference)
        reference = lib.MediaRef()
        reference.ref = media.handle
        source.add_media_reference(reference)
        with DbTxn("Fictional reading fixture", self.database) as txn:
            self.database.commit_source(source, txn)
            self.database.commit_citation(citation, txn)
            self.database.commit_media(media, txn)
            self.database.commit_note(note, txn)
        reader = EvidenceReader(
            citation, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )
        self.widgets.append(reader)
        return reader

    def test_evidence_reader_preserves_duplicate_references_notes_and_files(
        self,
    ) -> None:
        """Reading and reflow cannot merge crops, pair notes or write saved evidence."""
        reader = self.evidence_reader_fixture()
        before = {kind: record.serialize() for kind, record in self.objects.items()}
        path = Path(self.objects["Media"].get_path())
        original = path.read_bytes()
        self.assertEqual(len(reader.attachments), 3)
        self.assertNotEqual(reader.attachments[0], reader.attachments[1])
        self.assertEqual(reader.attachments[2][0], "Source")
        self.assertIn("Page 12", visible_text(reader.details))
        buffer = reader.note_body.get_children()[0].get_child().get_buffer()
        self.assertIn(
            "Fictional transcription <literal>",
            str(buffer.get_text(*buffer.get_bounds(), True)),
        )
        reader.media_choice.set_active(1)
        self.assertEqual(reader.note_choice.get_active(), 0)
        self.assertIn("reference 2", reader.media_body.get_tooltip_text())
        for width, expected in (
            (1200, Gtk.Orientation.HORIZONTAL),
            (440, Gtk.Orientation.VERTICAL),
        ):
            reader.cb_allocate(reader, SimpleNamespace(width=width, height=700))
            while GLib.MainContext.default().pending():
                GLib.MainContext.default().iteration(False)
            self.assertEqual(reader.panes.get_orientation(), expected)
            self.assertEqual(reader.media_choice.get_active(), 1)
        self.assertEqual(path.read_bytes(), original)
        for kind, value in before.items():
            self.assertEqual(
                self.database.method("get_%s_from_handle", kind)(
                    self.objects[kind].handle
                ).serialize(),
                value,
            )

    def test_evidence_reader_rejects_changed_reference_and_closed_tree(self) -> None:
        """Stale actions cannot open removed, reordered or ownerless references."""
        reader = self.evidence_reader_fixture()
        citation = self.objects["Citation"]
        media = self.objects["Media"]
        open_button = next(
            child
            for child in reader.media_body.get_children()
            if isinstance(child, Gtk.Button)
            and child.get_label() == "Open original file"
        )
        citation.get_media_list().pop(0)
        with DbTxn("Remove one fictional attachment reference", self.database) as txn:
            self.database.commit_citation(citation, txn)
        with (
            patch(
                "gramps.gui.evidencereader.open_file_with_default_application"
            ) as opener,
            patch("gramps.gui.evidencereader.display_url") as website,
        ):
            open_button.clicked()
        opener.assert_not_called()
        website.assert_not_called()
        if reader.availability_status is None:
            self.fail("Missing attachment availability message")
        self.assertEqual(
            reader.availability_status.get_text(),
            "This attachment changed or is no longer available. Select it again.",
        )

        extra_reference = lib.MediaRef()
        extra_reference.ref = media.handle
        extra_reference.set_rectangle((10, 10, 60, 60))
        citation.add_media_reference(extra_reference)
        with DbTxn("Add a second fictional crop", self.database) as txn:
            self.database.commit_citation(citation, txn)
        crop_reader = EvidenceReader(
            citation, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )
        self.widgets.append(crop_reader)
        crop_button = next(
            child
            for child in crop_reader.media_body.get_children()
            if isinstance(child, Gtk.Button)
            and child.get_label() == "Open original file"
        )
        citation.get_media_list().reverse()
        with DbTxn("Reorder fictional crops", self.database) as txn:
            self.database.commit_citation(citation, txn)
        with (
            patch(
                "gramps.gui.evidencereader.open_file_with_default_application"
            ) as opener,
            patch("gramps.gui.evidencereader.display_url") as website,
        ):
            crop_button.clicked()
        opener.assert_not_called()
        website.assert_not_called()

        owner_reader = EvidenceReader(
            citation, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )
        self.widgets.append(owner_reader)
        owner_button = next(
            child
            for child in owner_reader.media_body.get_children()
            if isinstance(child, Gtk.Button)
            and child.get_label() == "Open original file"
        )
        with DbTxn("Remove fictional citation owner", self.database) as txn:
            self.database.remove_citation(citation.handle, txn)
        with (
            patch(
                "gramps.gui.evidencereader.open_file_with_default_application"
            ) as opener,
            patch("gramps.gui.evidencereader.display_url") as website,
        ):
            owner_button.clicked()
        opener.assert_not_called()
        website.assert_not_called()

        reader.cb_media(reader.media_choice)
        self.assertIn("no longer available", visible_text(reader.media_body))
        with patch(
            "gramps.gui.evidencereader.open_file_with_default_application"
        ) as opener:
            self.state.emit("no-database", ())
            self.assertEqual(reader.get_children(), [])
            reader.cb_open(None, media.handle)
            opener.assert_not_called()

    def test_evidence_reader_updates_availability_if_open_target_disappears(
        self,
    ) -> None:
        """A failed open recheck updates status but preserves path and copy access."""
        reader = self.evidence_reader_fixture()
        path = Path(self.objects["Media"].get_path())
        self.assertTrue(path.is_file())
        before_media = self.objects["Media"].serialize()
        before_citation = self.objects["Citation"].serialize()
        open_button = next(
            child
            for child in reader.media_body.get_children()
            if isinstance(child, Gtk.Button)
            and child.get_label() == "Open original file"
        )
        metadata = next(
            child
            for child in reader.media_body.get_children()
            if isinstance(child, Gtk.Expander)
            and child.get_label() == "Stored path and attachment details"
        )
        metadata.set_expanded(True)
        copy_button = next(
            child
            for child in metadata.get_child().get_children()
            if isinstance(child, Gtk.Button)
            and child.get_label() == "Copy stored path or link"
        )
        path.unlink()

        with patch(
            "gramps.gui.evidencereader.open_file_with_default_application"
        ) as opener:
            open_button.clicked()

        self.assertIn(
            "Original file unavailable at its linked location",
            visible_text(reader.media_body),
        )
        self.assertFalse(open_button.get_sensitive())
        self.assertTrue(copy_button.get_sensitive())
        opener.assert_not_called()
        self.assertEqual(self.objects["Media"].serialize(), before_media)
        self.assertEqual(self.objects["Citation"].serialize(), before_citation)

    def test_evidence_reader_confirms_copy_without_opening_attachment(self) -> None:
        """Exact local, missing and external strings copy without opening targets."""
        reader = self.evidence_reader_fixture()
        media = self.objects["Media"]
        clip = Mock()

        for value in (
            media.get_path(),
            str(Path(self.directory.name) / "missing-original.png"),
            "https://example.invalid/original.png",
            "ftp://example.invalid/original.png",
            "https://[broken",
        ):
            if value == "https://[broken":
                # Exercise a malformed legacy/raw stored value bypassing setters.
                media.path = value
            else:
                media.set_path(value)
            with DbTxn("Fictional copy target", self.database) as txn:
                self.database.commit_media(media, txn)
            reader.cb_media(reader.media_choice)
            metadata = next(
                child
                for child in reader.media_body.get_children()
                if isinstance(child, Gtk.Expander)
                and child.get_label() == "Stored path and attachment details"
            )
            metadata.set_expanded(True)
            copy_button = next(
                child
                for child in metadata.get_child().get_children()
                if isinstance(child, Gtk.Button)
                and child.get_label() == "Copy stored path or link"
            )
            before_media = media.serialize()
            before_citation = self.objects["Citation"].serialize()
            with (
                patch(
                    "gramps.gui.evidencereader.Gtk.Clipboard.get",
                    return_value=clip,
                ) as get_clipboard,
                patch(
                    "gramps.gui.evidencereader.open_file_with_default_application"
                ) as opener,
                patch("gramps.gui.evidencereader.display_url") as website,
            ):
                reader.cb_copy(copy_button, media.handle)
                clip.set_text.assert_called_with(value, -1)
                get_clipboard.assert_called_once()
                self.assertIn(
                    "Stored path or link copied", visible_text(reader.media_body)
                )
                opener.assert_not_called()
                website.assert_not_called()
            self.assertEqual(media.serialize(), before_media)
            self.assertEqual(self.objects["Citation"].serialize(), before_citation)
            clip.reset_mock()

        reader.cb_close()
        with patch(
            "gramps.gui.evidencereader.Gtk.Clipboard.get", return_value=clip
        ) as get_clipboard:
            reader.cb_copy(copy_button, media.handle)
        get_clipboard.assert_not_called()

    def test_copy_citation_reports_formatter_failure_and_exact_success(self) -> None:
        """Copy feedback is selectable, retries clear it and text stays literal."""
        view, button, status, source, citation = self.evidence_citation_copy_fixture()
        self.assertTrue(status.get_selectable())
        source_before = source.serialize()
        citation_before = citation.serialize()
        clipboard = Mock()
        copied = "Fictional <citation> — café & field note\nSecond line"

        with (
            patch(
                "gramps.plugins.view.evidenceworkspace.citation_text",
                return_value=copied,
            ),
            patch(
                "gramps.plugins.view.evidenceworkspace.Gtk.Clipboard.get",
                return_value=clipboard,
            ) as get_clipboard,
        ):
            button.clicked()
        get_clipboard.assert_called_once()
        clipboard.set_text.assert_called_once_with(copied, -1)
        self.assertEqual(status.get_text(), "Citation copied.")

        for empty_result in (None, ""):
            with self.subTest(formatter_result=empty_result):
                status.set_text("Citation copied.")
                clipboard.reset_mock()
                with (
                    patch(
                        "gramps.plugins.view.evidenceworkspace.citation_text",
                        return_value=empty_result,
                    ),
                    patch(
                        "gramps.plugins.view.evidenceworkspace.Gtk.Clipboard.get"
                    ) as get_clipboard,
                ):
                    button.clicked()
                get_clipboard.assert_not_called()
                clipboard.set_text.assert_not_called()
                self.assertIn("Nothing was copied", status.get_text())

        self.assertEqual(source.serialize(), source_before)
        self.assertEqual(citation.serialize(), citation_before)

    def test_copy_deleted_citation_reports_unavailable_without_clipboard_write(
        self,
    ) -> None:
        """A stale source card gives recovery guidance and preserves the clipboard."""
        _view, button, status, source, citation = self.evidence_citation_copy_fixture()
        source_before = source.serialize()
        citation_before = citation.serialize()
        clipboard = Mock()
        with DbTxn("Delete fictional citation", self.database) as txn:
            self.database.remove_citation(citation.handle, txn)
        with (
            patch(
                "gramps.plugins.view.evidenceworkspace.citation_text",
                return_value="Must not be formatted",
            ) as formatter,
            patch(
                "gramps.plugins.view.evidenceworkspace.Gtk.Clipboard.get",
                return_value=clipboard,
            ) as get_clipboard,
        ):
            button.clicked()
        formatter.assert_not_called()
        get_clipboard.assert_not_called()
        clipboard.set_text.assert_not_called()
        self.assertIn("no longer available", status.get_text())
        self.assertIn("Refresh the Evidence workspace", status.get_text())
        self.assertEqual(source.serialize(), source_before)
        self.assertEqual(citation.serialize(), citation_before)

    def test_evidence_reader_restores_exact_selection_without_replacement(self) -> None:
        """Ordinary refresh retains choices; a deleted attachment stays unselected."""
        reader = self.evidence_reader_fixture()
        reader.media_choice.set_active(1)
        state = reader.capture_state()
        fresh = EvidenceReader(
            self.objects["Citation"],
            self.manager,
            lambda refs: Gtk.Label(label=str(refs)),
        )
        self.widgets.append(fresh)
        fresh.restore_state(state)
        self.assertEqual(fresh.media_choice.get_active(), 1)
        self.assertEqual(fresh.note_choice.get_active(), 0)
        citation = self.objects["Citation"]
        citation.get_media_list().pop()
        with DbTxn("Remove fictional reference", self.database) as txn:
            self.database.commit_citation(citation, txn)
        changed = EvidenceReader(
            citation, self.manager, lambda refs: Gtk.Label(label=str(refs))
        )
        self.widgets.append(changed)
        changed.restore_state(state)
        self.assertEqual(changed.media_choice.get_active(), -1)
        self.assertEqual(changed.note_choice.get_active(), 0)

    def test_evidence_reader_distinguishes_external_missing_and_document_files(
        self,
    ) -> None:
        """Local unsupported files and external links retain accurate availability."""
        reader = self.evidence_reader_fixture()
        media = self.objects["Media"]
        document = Path(self.directory.name) / "original.txt"
        document.write_text("Fictional document", encoding="utf-8")
        for path, mime, expected in (
            (str(document), "text/plain", "Available document"),
            (
                str(document.parent / "missing.png"),
                "image/png",
                "Original file unavailable",
            ),
            (
                "https://example.invalid/original.png",
                "image/png",
                "External link — not loaded",
            ),
            (
                "ftp://example.invalid/original.png",
                "image/png",
                "This stored link cannot be opened here",
            ),
            (
                "https://[broken",
                "image/png",
                "This stored link cannot be opened here",
            ),
        ):
            if path == "https://[broken":
                # Exercise a malformed legacy/raw stored value bypassing setters.
                media.path = path
            else:
                media.set_path(path)
            media.set_mime_type(mime)
            with DbTxn("Fictional media location", self.database) as txn:
                self.database.commit_media(media, txn)
            reader.cb_media(reader.media_choice)
            open_button = next(
                child
                for child in reader.media_body.get_children()
                if isinstance(child, Gtk.Button)
                and child.get_label() in ("Open external website", "Open original file")
            )
            with (
                patch("gramps.gui.evidencereader.display_url") as website,
                patch(
                    "gramps.gui.evidencereader.open_file_with_default_application"
                ) as opener,
            ):
                if path == str(document):
                    reader.cb_open(
                        open_button,
                        media.handle,
                        reader.attachments[reader.media_choice.get_active()],
                    )
                    opener.assert_called_once_with(str(document), self.manager.uistate)
                elif path == "https://example.invalid/original.png":
                    reader.cb_open(
                        open_button,
                        media.handle,
                        reader.attachments[reader.media_choice.get_active()],
                    )
                    website.assert_called_once_with(path)
                elif path.startswith(("ftp:", "https://[")):
                    reader.cb_open(
                        open_button,
                        media.handle,
                        reader.attachments[reader.media_choice.get_active()],
                    )
                    opener.assert_not_called()
                    website.assert_not_called()
                    self.assertIn(
                        "This stored link cannot be opened here",
                        visible_text(reader.media_body),
                    )
            self.assertIn(expected, visible_text(reader.media_body))
            self.assertEqual(
                open_button.get_sensitive(),
                path == str(document) or path == "https://example.invalid/original.png",
            )
            if path.startswith(("ftp:", "https://[")):
                self.assertEqual(open_button.get_label(), "Open external website")
        self.assertIsNone(reader.external_url("javascript:alert(1)"))
        self.assertIsNone(reader.external_url("https://[broken"))
        self.assertIsNone(reader.external_url("https://example.invalid/white space"))

    def test_evidence_catalogue_follows_history_and_cancels_on_close(self) -> None:
        """External source selection survives filtering and pending reads stop on close."""
        view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        view.dbstate = self.state
        view.uistate = self.manager.uistate
        view.body = None
        view.tabs = None
        view.catalogue = None
        view.refreshing = False
        view.closing = False
        view.catalogue_idle = 0
        view.catalogue_iterator = None
        view.catalogue_rows = {}
        source = self.objects["Source"]
        view.get_active = Mock(return_value=source.handle)
        view.change_active = Mock()
        host = view.build_widget()
        self.widgets.append(host)
        view.build_tree()
        while view.catalogue_idle:
            GLib.MainContext.default().iteration(False)
        model, itr = view.source_tree.get_selection().get_selected()
        self.assertEqual(model[itr][0], source.handle)
        self.assertEqual(view.tabs.get_n_pages(), 5)
        view.change_active.assert_not_called()
        view.search.set_text("Fictional")
        view.tabs.set_current_page(2)
        saved = view.capture_task_state()
        view.search.set_text("unmatched query")
        view.filtered.refilter()
        view.tabs.set_current_page(0)
        view.build_tree()
        view.restore_task_state(saved)
        while view.catalogue_idle:
            GLib.MainContext.default().iteration(False)
        view.restore_task_position(saved)
        self.assertEqual(view.search.get_text(), "Fictional")
        self.assertEqual(view.tabs.get_current_page(), 2)
        view.change_active.assert_not_called()
        self.database.readonly = True
        view.build_tree()
        self.assertFalse(view.add_source.get_sensitive())
        view.cb_database_closed()
        self.assertEqual(view.catalogue_idle, 0)
        self.assertEqual(len(view.catalogue), 0)
        self.assertEqual(view.body.get_children(), [])
        self.database.readonly = False

    def test_evidence_participation_chooser_keeps_scope_and_cancels_on_tree_close(
        self,
    ) -> None:
        """A role must be explicitly selected and cannot outlive its owning tree."""
        person = self.objects["Person"]
        event = self.objects["Event"]
        reference = lib.EventRef()
        reference.ref = event.handle
        reference.set_role(lib.EventRoleType.WITNESS)
        person.add_event_ref(reference)
        with DbTxn("Fictional participation", self.database) as txn:
            self.database.commit_person(person, txn)
        view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        view.dbstate = self.state
        view.uistate = SimpleNamespace(window=self.window)
        before = self.database.get_person_from_handle(person.handle).serialize()
        for close_tree in (False, True):
            errors = []

            def cb_choose() -> bool:
                """Exercise the real chooser's default state and lifecycle."""
                dialog = next(
                    widget
                    for widget in Gtk.Window.list_toplevels()
                    if widget.get_title() == "Choose event participations"
                )
                try:
                    table = dialog.get_content_area().get_children()[1].get_child()
                    model = table.get_model()
                    self.assertFalse(model[0][0])
                    model[0][0] = True
                    if close_tree:
                        self.state.emit("no-database", ())
                    else:
                        dialog.response(Gtk.ResponseType.OK)
                except Exception as error:
                    errors.append(error)
                    dialog.response(Gtk.ResponseType.CANCEL)
                return False

            GLib.idle_add(cb_choose)
            chosen = view.choose_participations("Person", [person])
            self.assertFalse(errors, errors)
            self.assertEqual(
                chosen,
                (
                    []
                    if close_tree
                    else [CitationTarget("Person", person.handle, 0, event.handle)]
                ),
            )
        self.assertEqual(
            self.database.get_person_from_handle(person.handle).serialize(), before
        )

    def make_evidence_attachment_view(self) -> EvidenceWorkspaceView:
        """Build a status-capable controller around the isolated GTK tree."""
        view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        view.dbstate = self.state
        view.uistate = SimpleNamespace(window=self.window)
        view.attachment_status = Gtk.Label()
        self.widgets.append(view.attachment_status)
        return view

    def run_evidence_attachment(
        self,
        view: EvidenceWorkspaceView,
        citation: lib.Citation,
        records: list[Any],
        added: int = 0,
        participation: bool = False,
        targets: list[CitationTarget] | None = None,
        confirm: bool = True,
        failure: Exception | None = None,
    ) -> tuple[Mock, Mock, Mock]:
        """Run the native callback with chooser and write results controlled."""
        selector = Mock()
        selector.return_value.run.return_value = records
        question = Mock()
        question.return_value.run.return_value = confirm
        attach = Mock(return_value=added)
        if failure:
            attach.side_effect = failure
        warnings = Mock()
        if participation:
            chooser = patch.object(
                view, "choose_participations", return_value=targets or []
            )
            chooser.start()
            self.addCleanup(chooser.stop)
        with (
            patch(
                "gramps.plugins.view.evidenceworkspace.SelectorFactory",
                return_value=selector,
            ),
            patch("gramps.plugins.view.evidenceworkspace.QuestionDialog2", question),
            patch(
                "gramps.plugins.view.evidenceworkspace.attach_citation_to_targets",
                attach,
            ),
            patch("gramps.plugins.view.evidenceworkspace.WarningDialog", warnings),
        ):
            view.cb_attach_records(None, citation.handle, "Person", participation)
        return attach, question, warnings

    def test_attachment_feedback_counts_changes_and_existing_targets(self) -> None:
        """Completion feedback distinguishes new and already-present records."""
        first = self.objects["Person"]
        others = [lib.Person(), lib.Person()]
        with DbTxn("Three fictional attachment targets", self.database) as txn:
            for record in others:
                self.database.add_person(record, txn)
        selected = [first, *others]
        citation = self.objects["Citation"]
        view = self.make_evidence_attachment_view()
        if view.attachment_status is None:
            self.fail("Missing attachment status")
        attach, _question, warnings = self.run_evidence_attachment(
            view, citation, selected, added=2
        )

        self.assertEqual(
            attach.call_args.args[2],
            [CitationTarget("Person", record.handle) for record in selected],
        )
        self.assertIn(citation.get_gramps_id(), view.attachment_status.get_text())
        self.assertIn("2 person records", view.attachment_status.get_text())
        self.assertIn("1 already had", view.attachment_status.get_text())
        self.assertTrue(view.attachment_status.get_visible())
        warnings.assert_not_called()

        self.run_evidence_attachment(view, citation, selected, added=0)
        self.assertIn("No changes were needed", view.attachment_status.get_text())
        self.assertIn("all 3 person records", view.attachment_status.get_text())

    def test_attachment_feedback_counts_participations_separately(self) -> None:
        """Two selected roles on one person remain two attachment targets."""
        person = self.objects["Person"]
        event = self.objects["Event"]
        references = []
        for _index in range(2):
            reference = lib.EventRef()
            reference.ref = event.handle
            reference.set_role(lib.EventRoleType.WITNESS)
            references.append(reference)
        person.set_event_ref_list(references)
        with DbTxn("Two fictional citation participations", self.database) as txn:
            self.database.commit_person(person, txn)
        targets = [
            CitationTarget("Person", person.handle, index, event.handle)
            for index in range(2)
        ]
        view = self.make_evidence_attachment_view()
        if view.attachment_status is None:
            self.fail("Missing participation status")
        attach, _question, _warnings = self.run_evidence_attachment(
            view,
            self.objects["Citation"],
            [person],
            added=1,
            participation=True,
            targets=targets,
        )

        self.assertEqual(attach.call_args.args[2], targets)
        self.assertIn("1 event participation", view.attachment_status.get_text())
        self.assertIn("1 already had", view.attachment_status.get_text())

    def test_cancelled_or_failed_attachment_has_no_success_feedback(self) -> None:
        """Cancellation and a rejected atomic write leave success feedback hidden."""
        view = self.make_evidence_attachment_view()
        if view.attachment_status is None:
            self.fail("Missing attachment status")
        person = self.objects["Person"]
        citation = self.objects["Citation"]
        attach, _question, warnings = self.run_evidence_attachment(
            view, citation, [person], confirm=False
        )
        attach.assert_not_called()
        self.assertFalse(view.attachment_status.get_visible())

        _attach, _question, failure_warnings = self.run_evidence_attachment(
            view,
            citation,
            [person],
            failure=ValidationError("Fictional attachment failure"),
        )
        self.assertFalse(view.attachment_status.get_visible())
        failure_warnings.assert_called_once()

    def test_evidence_chooser_disambiguates_repeated_event_references(self) -> None:
        """The displayed position is original while targeting remains exact."""
        person = self.objects["Person"]
        event = self.objects["Event"]
        missing = lib.EventRef()
        missing.ref = EventHandle("missing-fictional-event")
        missing.set_role(lib.EventRoleType.WITNESS)
        first = lib.EventRef()
        first.ref = event.handle
        first.set_role(lib.EventRoleType.WITNESS)
        first.add_note(self.objects["Note"].handle)
        second_note = lib.Note()
        second_note.set("Second fictional reference note")
        with DbTxn("Repeated participation fixture", self.database) as txn:
            self.database.add_note(second_note, txn)
        second = lib.EventRef()
        second.ref = event.handle
        second.set_role(lib.EventRoleType.WITNESS)
        second.add_note(second_note.handle)
        person.set_event_ref_list([missing, first, second])
        with DbTxn("Repeated participation references", self.database) as txn:
            self.database.commit_person(person, txn)
        before = self.database.get_person_from_handle(person.handle).serialize()
        view: Any = EvidenceWorkspaceView.__new__(EvidenceWorkspaceView)
        view.dbstate = self.state
        view.uistate = SimpleNamespace(window=self.window)
        errors = []

        def cb_choose_second() -> bool:
            """Inspect distinct row labels and select the second valid reference."""
            dialog = next(
                widget
                for widget in Gtk.Window.list_toplevels()
                if widget.get_title() == "Choose event participations"
            )
            try:
                tree = dialog.get_content_area().get_children()[1].get_child()
                model = tree.get_model()
                self.assertEqual(len(model), 2)
                self.assertEqual([row[7] for row in model], ["2", "3"])
                self.assertIn("Reference: 2", model[0][6])
                self.assertIn("Reference: 3", model[1][6])
                self.assertEqual(model[0][2], model[1][2])
                self.assertEqual(model[0][3], model[1][3])
                self.assertEqual(
                    [column.get_title() for column in tree.get_columns()],
                    ["Attach", "Record", "Event", "Role", "Reference"],
                )
                model[1][0] = True
                dialog.response(Gtk.ResponseType.OK)
            except Exception as error:
                errors.append(error)
                dialog.response(Gtk.ResponseType.CANCEL)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(cb_choose_second)
        chosen = view.choose_participations("Person", [person])
        self.assertFalse(errors, errors)
        self.assertEqual(
            chosen,
            [CitationTarget("Person", person.handle, 2, event.handle)],
        )
        self.assertEqual(
            self.database.get_person_from_handle(person.handle).serialize(), before
        )

    def test_coverage_can_reach_late_gaps_without_hiding_partial_results(self) -> None:
        """Default scope, exact ranking and unreadable rows remain visible in the summary."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        assert desk.coverage_all is not None and desk.coverage_button is not None
        assert desk.coverage_export is not None and desk.coverage_status is not None
        handle = self.objects["Person"].handle
        rows = [(handle, Coverage(1, 1))] * 2000 + [
            (handle, Coverage(201, 200)),
            (handle, None),
        ]
        with patch(
            "gramps.gui.recordworkspace.iter_person_coverage",
            side_effect=lambda database: (item for item in rows),
        ):
            desk.coverage_button.clicked()
            while desk.coverage_idle:
                GLib.MainContext.default().iteration(True)
            self.assertTrue(desk.coverage_limited)
            self.assertIn("limit", desk.coverage_status.get_text())
            self.assertFalse(desk.coverage_export.get_sensitive())
            desk.coverage_all.set_active(True)
            desk.coverage_button.clicked()
            while desk.coverage_idle:
                GLib.MainContext.default().iteration(True)
            self.assertFalse(desk.coverage_limited)
            self.assertEqual(desk.coverage_scanned, 2002)
            self.assertEqual(desk.coverage_unavailable, 1)
            self.assertEqual(desk.coverage_gaps, 1)
            self.assertIn("Incomplete", desk.coverage_status.get_text())
            self.assertIn("200 of 201", "\n".join(desk.coverage_summary_lines))
            self.assertTrue(desk.coverage_export.get_sensitive())
        desk.cb_records_changed()
        self.assertFalse(desk.coverage_export.get_sensitive())
        self.assertFalse(desk.coverage_summary_lines)

    def test_coverage_ranks_exact_fractions_and_closes_cancelled_cursor(self) -> None:
        """No bulk preload; a cancelled scan releases the underlying reader."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        assert desk.coverage_button is not None and desk.coverage_cancel is not None
        self.assertIsNotNone(desk.coverage_all)
        handle = self.objects["Person"].handle
        rows = [(handle, Coverage(1000, 999))] * 9 + [(handle, Coverage(201, 200))]
        with patch(
            "gramps.gui.recordworkspace.iter_person_coverage",
            return_value=(item for item in rows),
        ):
            desk.coverage_button.clicked()
            while desk.coverage_idle:
                GLib.MainContext.default().iteration(True)
        self.assertEqual(len(desk.coverage_results), 8)
        self.assertEqual(desk.coverage_results[0][-1], Coverage(201, 200))
        self.assertEqual(desk.coverage_gaps, 10)
        with (
            patch.object(self.database, "_iter_raw_person_data") as people,
            patch.object(self.database, "_iter_raw_event_data") as events,
            patch.object(self.database, "_iter_raw_family_data") as families,
        ):
            people.return_value.__iter__.return_value = iter([(handle, {})])
            desk.coverage_button.clicked()
            people.assert_not_called()
            assert desk.coverage_handles is not None
            next(desk.coverage_handles)
            desk.coverage_cancel.clicked()
            people.return_value.close.assert_called_once()
            events.assert_not_called()
            families.assert_not_called()
        self.assertIsNone(desk.coverage_handles)
        self.assertFalse(desk.coverage_results)

    def test_coverage_save_requires_the_original_scan(self) -> None:
        """A pending chooser cannot write a refreshed or closed tree's details."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        assert desk.coverage_button is not None and desk.coverage_export is not None
        desk.coverage_button.clicked()
        while desk.coverage_idle:
            GLib.MainContext.default().iteration(True)
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gui.researchassistant.Gtk.FileChooserDialog") as factory,
        ):
            destination = Path(folder) / "coverage.txt"
            chooser = factory.return_value
            chooser.get_filename.return_value = str(destination)
            desk.coverage_export.clicked()
            response = next(
                call.args[1]
                for call in chooser.connect.call_args_list
                if call.args[0] == "response"
            )
            desk.coverage_button.clicked()
            while desk.coverage_idle:
                GLib.MainContext.default().iteration(True)
            response(chooser, Gtk.ResponseType.ACCEPT)
            self.assertFalse(destination.exists())
            chooser.connect.reset_mock()
            desk.coverage_export.clicked()
            response = next(
                call.args[1]
                for call in chooser.connect.call_args_list
                if call.args[0] == "response"
            )
            response(chooser, Gtk.ResponseType.ACCEPT)
            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "\n".join(desk.coverage_summary_lines) + "\n",
            )

    def test_stale_brief_cannot_copy_search_or_create_note(self) -> None:
        """A changed tree retires the displayed brief and its earlier search terms."""
        person = self.objects["Person"]
        assistant = ResearchAssistant(
            self.manager, self.database, person.handle, "Fictional", Mock()
        )
        self.widgets.append(assistant)
        assistant.cb_build(assistant.build_button)
        assert assistant.plan is not None
        task = next(task for task in assistant.plan.tasks if task.searches)
        assistant.cb_brief(assistant.brief_button)
        assert assistant._brief_dialog is not None
        with DbTxn("Fictional privacy change", self.database) as txn:
            person.set_privacy(True)
            self.database.commit_person(person, txn)
        with (
            patch("gramps.gui.researchassistant.Gtk.Clipboard") as clipboard,
            patch("gramps.gui.researchassistant.EditNote") as editor,
        ):
            assistant.cb_copy_search(assistant.build_button, task)
            assistant.cb_create_question(assistant.build_button, task)
            assistant._brief_dialog.response(Gtk.ResponseType.APPLY)
            clipboard.get.assert_not_called()
            editor.assert_not_called()
        self.assertIsNone(assistant._brief_dialog)
        self.assertIn("again", assistant.status.get_text())

    def test_research_question_cancel_and_tree_close(self) -> None:
        """Native research questions use To Do notes and tree titles clear on close."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        desk.refresh()
        self.assertIn("Fictional test tree", visible_text(desk))
        with patch("gramps.gui.recordworkspace.EditNote") as editor:
            desk.cb_question(None)
            self.assertEqual(editor.call_args.args[3].get_type(), lib.NoteType.TODO)
        self.assertEqual(self.database.get_number_of_notes(), 1)
        self.state.emit("no-database", ())
        self.assertNotIn("Fictional test tree", visible_text(desk))

    def test_research_question_preview_discloses_its_eight_item_limit(self) -> None:
        """A stable preview limit is clear for empty, short and full lists."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        notes = {
            index: Mock(
                get_type=Mock(return_value=lib.NoteType.TODO),
                get=Mock(return_value=f"Fictional question {index}"),
                get_gramps_id=Mock(return_value=f"N{index}"),
            )
            for index in range(9)
        }

        for count in (0, 3, 8, 9):
            desk.refresh()
            if desk.question_idle:
                GLib.source_remove(desk.question_idle)
                desk.question_idle = 0
            desk.question_handles = (NoteHandle(str(index)) for index in range(count))
            if desk.questions is None:
                self.fail("Missing question panel")
            with patch(
                "gramps.gui.recordworkspace.record_object",
                side_effect=lambda _database, _kind, handle: notes[int(handle)],
            ):
                while desk.cb_questions():
                    pass

            self.assertIn(
                "Shows To Do notes in batches. Load more to continue reading questions in this tree.",
                visible_text(desk),
            )
            self.assertEqual(
                sum(
                    isinstance(child, Gtk.Box)
                    for child in desk.questions.get_children()
                ),
                count if count < 8 else 8,
            )
            self.assertNotIn("9 questions", visible_text(desk))
            if count == 0:
                self.assertIn(
                    "No research questions yet. Create a To Do note to keep one with this tree.",
                    visible_text(desk.questions),
                )

    def test_research_questions_retain_rows_and_retry_only_the_panel(self) -> None:
        """A note read failure leaves valid rows and retry preserves search drafts."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        desk.refresh()
        notes_before = self.database.get_number_of_notes()
        if desk.question_idle:
            GLib.source_remove(desk.question_idle)
            desk.question_idle = 0
        query = desk.search_query
        if (
            query is None
            or desk.questions is None
            or desk.question_retry is None
            or desk.question_diagnostics is None
        ):
            self.fail("Missing question search or retry controls")
        query.set_text("fictional draft search")
        notes = {
            index: Mock(
                get_type=Mock(return_value=lib.NoteType.TODO),
                get=Mock(return_value=f"Fictional question {index}"),
                get_gramps_id=Mock(return_value=f"N{index}"),
            )
            for index in (1, 2)
        }

        def read_note(_database: Any, _kind: str, handle: NoteHandle) -> Any:
            """Fail the first fictional handle while retaining subsequent rows."""
            if handle == "0":
                raise OSError("fictional note read failure")
            return notes[int(handle)]

        desk.question_handles = (NoteHandle(str(index)) for index in range(3))
        with patch("gramps.gui.recordworkspace.record_object", side_effect=read_note):
            while desk.cb_questions():
                pass

            self.assertEqual(desk.question_count, 2)
            self.assertTrue(desk.question_retry.get_sensitive())
            self.assertTrue(desk.question_diagnostics.get_selectable())
            self.assertIn("fictional note read failure", visible_text(desk))
            self.assertIn("Results are incomplete", visible_text(desk))
            self.assertEqual(query.get_text(), "fictional draft search")

            with patch.object(
                self.database,
                "iter_note_handles",
                return_value=(NoteHandle(str(index)) for index in range(3)),
            ) as scan:
                desk.cb_retry_questions(desk.question_retry)
                self.assertIs(desk.search_query, query)
                self.assertEqual(query.get_text(), "fictional draft search")
                self.assertEqual(desk.question_count, 0)
                if desk.question_idle:
                    GLib.source_remove(desk.question_idle)
                    desk.question_idle = 0
                while desk.cb_questions():
                    pass
                scan.assert_called_once_with()

        self.assertEqual(desk.question_count, 2)
        self.assertEqual(
            sum(isinstance(child, Gtk.Box) for child in desk.questions.get_children()),
            2,
        )
        self.assertEqual(self.database.get_number_of_notes(), notes_before)

    def test_research_question_iterator_creation_failure_can_retry(self) -> None:
        """A failed iterator setup is explicit and offers a panel-only retry."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        with patch.object(
            self.database,
            "iter_note_handles",
            side_effect=OSError("fictional iterator setup failure"),
        ):
            desk.refresh()

        self.assertEqual(desk.question_idle, 0)
        self.assertIsNone(desk.question_handles)
        if desk.question_retry is None:
            self.fail("Missing retry button after iterator setup failure")
        self.assertTrue(desk.question_retry.get_sensitive())
        self.assertIn("Results are incomplete", visible_text(desk))
        self.assertIn("fictional iterator setup failure", visible_text(desk))

    def test_research_question_iteration_failure_keeps_readable_rows(self) -> None:
        """An iterator failure marks the partial preview and exposes retry detail."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        desk.refresh()
        if desk.question_idle:
            GLib.source_remove(desk.question_idle)
            desk.question_idle = 0
        note = Mock(
            get_type=Mock(return_value=lib.NoteType.TODO),
            get=Mock(return_value="Fictional readable question"),
            get_gramps_id=Mock(return_value="N1"),
        )

        def broken_handles() -> Any:
            yield NoteHandle("1")
            raise OSError("fictional iterator failure")

        desk.question_handles = iter(broken_handles())
        with patch("gramps.gui.recordworkspace.record_object", return_value=note):
            for _batch in range(3):
                if not desk.cb_questions():
                    break
            else:
                self.fail("The failed note iterator did not stop the scan")

        self.assertEqual(desk.question_count, 1)
        self.assertIn("Fictional readable question", visible_text(desk))
        self.assertIn("fictional iterator failure", visible_text(desk))
        if desk.question_retry is None:
            self.fail("Missing retry button after iterator failure")
        self.assertTrue(desk.question_retry.get_sensitive())

    def test_research_question_cap_counts_rows_separately_from_failures(self) -> None:
        """Eight valid notes remain visible even when a read failure is reported."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        desk.refresh()
        if desk.question_idle:
            GLib.source_remove(desk.question_idle)
            desk.question_idle = 0
        notes = {
            index: Mock(
                get_type=Mock(return_value=lib.NoteType.TODO),
                get=Mock(return_value=f"Fictional question {index}"),
                get_gramps_id=Mock(return_value=f"N{index}"),
            )
            for index in range(1, 10)
        }

        def read_note(_database: Any, _kind: str, handle: NoteHandle) -> Any:
            """Skip the first note without consuming the visible row budget."""
            if handle == "0":
                raise OSError("fictional skipped note")
            return notes[int(handle)]

        desk.question_handles = (NoteHandle(str(index)) for index in range(10))
        if desk.questions is None:
            self.fail("Missing question panel")
        with patch("gramps.gui.recordworkspace.record_object", side_effect=read_note):
            while desk.cb_questions():
                pass

        self.assertEqual(desk.question_count, 8)
        self.assertEqual(
            sum(isinstance(child, Gtk.Box) for child in desk.questions.get_children()),
            8,
        )
        self.assertIn("fictional skipped note", visible_text(desk))

    def test_research_question_scan_stops_on_tree_close_and_destroy(self) -> None:
        """Closing the tree or desk cancels the pending iterator before reuse."""
        desk = ResearchDesk(self.manager)
        self.widgets.append(desk)
        desk.refresh()
        self.assertTrue(desk.question_idle)
        self.state.emit("no-database", ())
        self.assertEqual(desk.question_idle, 0)
        self.assertIsNone(desk.question_handles)
        self.assertIsNone(desk.question_database)
        self.assertNotIn("Fictional test tree", visible_text(desk))
        self.assertFalse(desk.cb_questions())
        with patch("gramps.gui.recordworkspace.open_record") as open_question:
            desk.cb_open_question(None, self.database, NoteHandle("fictional-handle"))
            open_question.assert_not_called()

    def test_research_question_widget_destroy_cancels_pending_scan(self) -> None:
        """Destroying the desk removes its pending idle callback and iterator."""
        desk = ResearchDesk(self.manager)
        desk.refresh()
        self.assertTrue(desk.question_idle)
        desk.destroy()
        self.assertEqual(desk.question_idle, 0)
        self.assertIsNone(desk.question_handles)

    def test_clear_undo_history_warns_and_preserves_tree_records(self) -> None:
        """Confirmation names both queues; cancelling or clearing leaves records intact."""
        history = UndoHistory.__new__(UndoHistory)
        history.db = self.database
        history.dbstate = self.state
        history.undodb = self.database.undodb
        history.window = self.window
        history.model = []
        history.selection = Mock()
        history.selection.get_selected.return_value = (None, None)
        history.undo_button = Gtk.Button(label="_Undo")
        history.redo_button = Gtk.Button(label="_Redo")
        history.clear_button = Gtk.Button(label="Clear history")

        def cb_update_history() -> None:
            """Recapture the queue before redisplaying the history."""
            capture_history_fixture(history)
            history._update_ui()

        update = patch.object(history, "update", side_effect=cb_update_history)
        update.start()
        self.addCleanup(update.stop)
        history.undodb.undoq.clear()
        history.undodb.undoq.append(history_transaction(1))
        history.undodb.redoq.clear()
        history.undodb.redoq.append(history_transaction(2))
        self.database.abort_possible = True
        before = self.database.get_person_from_handle(
            self.objects["Person"].handle
        ).serialize()
        initialise_history_fixture(history)
        history._update_ui()
        self.assertTrue(history.clear_button.get_sensitive())

        with patch("gramps.gui.undohistory.QuestionDialog") as confirmation:
            history._clear_clicked()
            message = confirmation.call_args.args[1]
            self.assertIn("Undo and Redo", message)
            self.assertIn("will not change family tree records", message)
            self.assertEqual(confirmation.call_args.args[2], "Clear history")
            self.assertEqual(len(history.undodb.undoq), 1)
            self.assertEqual(len(history.undodb.redoq), 1)
            self.assertEqual(self.objects["Person"].serialize(), before)

            confirmation.call_args.args[3]()

        self.assertFalse(history.undodb.undoq)
        self.assertFalse(history.undodb.redoq)
        self.assertFalse(self.database.abort_possible)
        self.assertFalse(history.undo_button.get_sensitive())
        self.assertFalse(history.redo_button.get_sensitive())
        self.assertFalse(history.clear_button.get_sensitive())
        self.assertEqual(history.undo_button.get_label(), "_Undo")
        self.assertEqual(history.redo_button.get_label(), "_Redo")
        self.assertEqual(
            self.database.get_person_from_handle(
                self.objects["Person"].handle
            ).serialize(),
            before,
        )

    def test_undo_history_scopes_selected_transaction_counts(self) -> None:
        """The visible action count follows dispatch rules without counting markers."""

        class FakePath:
            """Expose a selected row index like Gtk.TreePath."""

            def __init__(self, index: int) -> None:
                self.index = index

            def get_indices(self) -> tuple[int]:
                return (self.index,)

        class FakeModel:
            """Map the captured selection token back to its row."""

            def __init__(self, count: int = 8) -> None:
                self.count = count

            def __len__(self) -> int:
                return self.count

            @staticmethod
            def get_path(node: SimpleNamespace) -> FakePath:
                return FakePath(node.index)

            @staticmethod
            def get_value(node: SimpleNamespace, column: int) -> None:
                """Count-only fixture rows carry no saved transaction payload."""
                return None

        history = UndoHistory.__new__(UndoHistory)
        history.undodb = SimpleNamespace(
            undo_count=4,
            redo_count=3,
            undo_history_timestamp=1,
            undoq=[history_transaction(index) for index in range(4)],
            redoq=[history_transaction(index) for index in range(4, 7)],
        )
        history.db = SimpleNamespace(
            readonly=False,
            transaction=None,
            get_dbid=lambda: "fixture",
            undodb=history.undodb,
        )
        history.dbstate = SimpleNamespace(db=history.db, is_open=lambda: True)
        history.model = FakeModel()
        history.selection = Mock()
        history.undo_button = Gtk.Button(label="_Undo")
        history.redo_button = Gtk.Button(label="_Redo")
        history.clear_button = Gtk.Button(label="Clear history")
        paint = patch.object(history, "_paint_rows")
        paint.start()
        self.addCleanup(paint.stop)
        move = patch.object(history, "_move")
        move_mock = move.start()
        self.addCleanup(move.stop)
        initialise_history_fixture(history)
        record_before = self.objects["Person"].serialize()

        # The rebuilt model selects undo_count; with a marker this is the last
        # undo row, not the entire Undo queue.
        history.selection.get_selected.return_value = (
            FakeModel(),
            SimpleNamespace(index=4),
        )
        history._update_ui()
        self.assertEqual(history.undo_button.get_label(), "_Undo 1 change")
        self.assertTrue(history.undo_button.get_sensitive())
        history._response(None, Gtk.ResponseType.REJECT)
        move_mock.assert_called_once_with(-1)
        move_mock.reset_mock()

        for index, action, count, response, steps in (
            (0, "Undo", 4, Gtk.ResponseType.REJECT, -4),
            (2, "Undo", 3, Gtk.ResponseType.REJECT, -3),
            (4, "Undo", 1, Gtk.ResponseType.REJECT, -1),
            (5, "Redo", 1, Gtk.ResponseType.ACCEPT, 1),
            (6, "Redo", 2, Gtk.ResponseType.ACCEPT, 2),
            (7, "Redo", 3, Gtk.ResponseType.ACCEPT, 3),
        ):
            history.selection.get_selected.return_value = (
                FakeModel(),
                SimpleNamespace(index=index),
            )
            history._update_ui()
            button = history.undo_button if action == "Undo" else history.redo_button
            other = history.redo_button if action == "Undo" else history.undo_button
            self.assertIn(f"{action} {count} change", button.get_label())
            self.assertTrue(button.get_sensitive())
            self.assertFalse(other.get_sensitive())
            history._response(None, response)
            move_mock.assert_called_once_with(steps)
            move_mock.reset_mock()
            self.assertEqual(self.objects["Person"].serialize(), record_before)

        history.undodb.undo_history_timestamp = 0
        capture_history_fixture(history)
        history.model = FakeModel(7)
        for index, action, count in (
            (0, "Undo", 4),
            (3, "Undo", 1),
            (4, "Redo", 1),
            (6, "Redo", 3),
        ):
            history.selection.get_selected.return_value = (
                FakeModel(7),
                SimpleNamespace(index=index),
            )
            history._update_ui()
            button = history.undo_button if action == "Undo" else history.redo_button
            self.assertIn(f"{action} {count} change", button.get_label())
            self.assertTrue(button.get_sensitive())

        history.undodb.undoq.clear()
        history.undodb.redoq.clear()
        history.undodb.undo_count = history.undodb.redo_count = 0
        capture_history_fixture(history)
        history.model = FakeModel(1)
        history.selection.get_selected.return_value = (
            FakeModel(1),
            SimpleNamespace(index=0),
        )
        history._update_ui()
        self.assertEqual(history.undo_button.get_label(), "_Undo")
        self.assertEqual(history.redo_button.get_label(), "_Redo")
        self.assertFalse(history.undo_button.get_sensitive())
        self.assertFalse(history.redo_button.get_sensitive())

    def test_undo_history_translates_complete_action_labels(self) -> None:
        """Undo and Redo translations include their complete counted phrases."""
        translations = {
            "Undo": ("_Undo", "_Undo %(count)d change", "_Undo %(count)d changes"),
            "Redo": ("_Redo", "_Redo %(count)d change", "_Redo %(count)d changes"),
        }
        for action, (zero, singular, plural) in translations.items():
            with self.subTest(action=action):
                with patch(
                    "gramps.gui.undohistory._", side_effect=lambda text: f"T:{text}"
                ) as gettext:
                    self.assertEqual(UndoHistory._action_label(action, 0), f"T:{zero}")
                    gettext.assert_called_once_with(zero)

                for count, expected in ((1, singular), (3, plural)):
                    with self.subTest(count=count):
                        with patch(
                            "gramps.gui.undohistory.ngettext",
                            side_effect=lambda one, many, number: f"T:{one if number == 1 else many}",
                        ) as ngettext:
                            label = UndoHistory._action_label(action, count)
                        ngettext.assert_called_once_with(singular, plural, count)
                        self.assertEqual(
                            label, f"T:{expected}".replace("%(count)d", str(count))
                        )

    def test_saved_searches_use_namespace_and_latest_definition(self) -> None:
        """Saved searches use native definitions, including edits and deletion."""
        definitions = FilterList("")
        person_filter = GenericFilterFactory("Person")()
        family_filter = GenericFilterFactory("Family")()
        for kind, definition in (("Person", person_filter), ("Family", family_filter)):
            definition.set_name("Shared name")
            definitions.filter_namespaces[kind] = [definition]
        self.manager.get_views = lambda: [
            [
                (SimpleNamespace(id="personlistview"), None),
                (SimpleNamespace(id="familyview"), None),
            ]
        ]
        person_page = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(return_value=True),
        )
        family_page = SimpleNamespace(
            pdata=SimpleNamespace(id="familyview"),
            apply_saved_search=Mock(return_value=True),
        )

        def goto_page(category: int, index: int) -> Any:
            """Switch to the fictional page selected by its registered metadata."""
            self.manager.active_page = (person_page, family_page)[index]
            return self.manager.active_page

        self.manager.goto_page = Mock(side_effect=goto_page)
        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            desk.cb_saved_search(None, "Family", "Shared name", self.database)
            self.manager.goto_page.assert_called_with(0, 1)
            family_page.apply_saved_search.assert_called_with(family_filter)
            replacement = GenericFilterFactory("Person")()
            replacement.set_name("Shared name")
            definitions.filter_namespaces["Person"] = [replacement]
            desk.cb_saved_search(None, "Person", "Shared name", self.database)
            person_page.apply_saved_search.assert_called_with(replacement)
            definitions.filter_namespaces["Person"] = []
            definitions._cached.clear()
            self.manager.goto_page.reset_mock()
            desk.cb_saved_search(None, "Person", "Shared name", self.database)
            self.manager.goto_page.assert_not_called()
            self.assertNotIn("Shared name", visible_text(desk))

    def test_research_refresh_preserves_query_caret_focus_and_tree_boundary(
        self,
    ) -> None:
        """Record updates retain a live search; switching trees clears it."""
        definitions = FilterList("")
        first = GenericFilterFactory("Person")()
        first.set_name("Fictional saved search")
        definitions.filter_namespaces["Person"] = [first]
        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            other = Gtk.Entry()
            root.pack_start(desk, True, True, 0)
            root.pack_start(other, False, False, 0)
            self.window.add(root)
            self.window.set_accept_focus(False)
            self.window.show_all()

            def settle() -> None:
                """Process pending layout without depending on OS foreground focus."""
                for _ in range(100):
                    if not GLib.MainContext.default().pending():
                        break
                    GLib.MainContext.default().iteration(False)

            if desk.search_query is None:
                self.fail("Missing search field")
            if desk.sections is None:
                self.fail("Missing Research Desk sections")
            self.assertEqual(desk.sections.get_n_pages(), 4)
            desk.sections.set_current_page(1)
            desk.search_query.set_text("Fictional")
            settle()
            desk.search_query.grab_focus()
            settle()
            desk.search_query.set_position(4)
            self.assertIs(self.window.get_focus(), desk.search_query)
            self.assertEqual(desk.search_query.get_position(), 4)
            desk.refresh()
            self.assertIs(self.window.get_focus(), desk.search_query)
            desk.refresh()
            settle()
            self.assertEqual(desk.sections.get_current_page(), 1)
            self.assertEqual(desk.search_query.get_text(), "Fictional")
            self.assertEqual(desk.search_query.get_position(), 4)
            self.assertIs(self.window.get_focus(), desk.search_query)

            replacement = GenericFilterFactory("Person")()
            replacement.set_name("Fictional updated search")
            definitions.filter_namespaces["Person"] = [replacement]
            definitions._cached.clear()
            desk.refresh()
            settle()
            self.assertEqual(desk.search_query.get_text(), "Fictional")
            self.assertIn("Fictional updated search", visible_text(desk.search_rows))
            self.assertNotIn("Fictional saved search", visible_text(desk.search_rows))
            self.assertIs(self.window.get_focus(), desk.search_query)

            other.grab_focus()
            settle()
            self.assertIs(self.window.get_focus(), other)
            desk.refresh()
            settle()
            self.assertIs(self.window.get_focus(), other)

            switched_directory = TemporaryDirectory()
            (Path(switched_directory.name) / "name.txt").write_text(
                "Fictional switched tree", encoding="utf-8"
            )
            switched_database = SQLite()
            switched_database.load(switched_directory.name)
            self.manager.dbstate.db = switched_database
            desk.refresh()
            self.assertEqual(desk.search_query.get_text(), "")
            self.assertEqual(desk.sections.get_current_page(), 0)
            desk.cb_changed()
            self.assertEqual(desk.search_query.get_text(), "")
            self.assertEqual(desk.saved_search_kind, "Person")
            self.assertIs(desk.search_database, switched_database)
            desk.cb_closed()
            switched_database.close()
            switched_directory.cleanup()
            self.manager.dbstate.db = self.database

    def test_saved_searches_allow_readonly_and_reject_stale_tree(self) -> None:
        """Searching does not write; a retained action cannot target another tree."""
        definitions = FilterList("")
        definition = GenericFilterFactory("Person")()
        definition.set_name("Fictional saved search")
        definitions.filter_namespaces["Person"] = [definition]
        self.manager.get_views = lambda: [
            [(SimpleNamespace(id="personlistview"), None)]
        ]
        page = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(return_value=True),
        )
        self.manager.goto_page = Mock(return_value=page)
        self.manager.active_page = page
        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            with patch.object(self.database, "readonly", True):
                desk.cb_saved_search(
                    None, "Person", definition.get_name(), self.database
                )
                page.apply_saved_search.assert_called_once_with(definition)
            self.manager.goto_page.reset_mock()
            desk.cb_saved_search(None, "Person", definition.get_name(), Mock())
            self.manager.goto_page.assert_not_called()
            with patch("gramps.gui.recordworkspace.FilterEditor") as editor:
                desk.cb_manage_searches(None, self.database)
                self.assertEqual(editor.call_args.args[0], "Person")
            desk.cb_closed()
            desk.cb_filters_changed("Person")
            self.assertEqual(visible_text(desk), "")

    def test_saved_search_missing_view_explains_and_recovers(self) -> None:
        """A missing destination explains itself without consuming the filter."""
        definitions = FilterList("")
        definition = GenericFilterFactory("Person")()
        definition.set_name("Fictional saved search")
        definitions.filter_namespaces["Person"] = [definition]
        self.manager.get_views = lambda: [[]]
        self.manager.goto_page = Mock()
        unavailable_page = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(return_value=False),
        )
        self.manager.active_page = unavailable_page
        page = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(return_value=True),
        )
        before = self.objects["Person"].serialize()

        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            assert desk.search_status is not None
            assert desk.search_query is not None
            desk.search_query.set_text("Fictional")
            desk.cb_saved_search(None, "Person", definition.get_name(), self.database)

            self.assertIn("People view is unavailable", desk.search_status.get_text())
            self.assertIn("Plugin Manager", desk.search_status.get_text())
            self.manager.goto_page.assert_not_called()
            unavailable_page.apply_saved_search.assert_not_called()
            self.assertIs(definitions.filter_namespaces["Person"][0], definition)
            self.assertEqual(desk.search_query.get_text(), "Fictional")

            self.manager.get_views = lambda: [
                [(SimpleNamespace(id="personlistview"), None)]
            ]
            self.manager.goto_page = Mock(return_value=page)
            self.manager.active_page = page
            desk.cb_saved_search(None, "Person", definition.get_name(), self.database)

            self.manager.goto_page.assert_called_once_with(0, 0)
            page.apply_saved_search.assert_called_once_with(definition)
            self.assertEqual(desk.search_status.get_text(), "")
            self.assertEqual(self.objects["Person"].serialize(), before)

    def test_saved_search_failure_preserves_query_and_retries_latest_definition(
        self,
    ) -> None:
        """False application keeps feedback and a retry uses the current rule."""
        definitions = FilterList("")
        original = GenericFilterFactory("Person")()
        original.set_name("Fictional saved search")
        definitions.filter_namespaces["Person"] = [original]
        self.manager.get_views = lambda: [
            [(SimpleNamespace(id="personlistview"), None)]
        ]
        page = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(side_effect=[False, True]),
        )
        self.manager.goto_page = Mock(return_value=page)
        self.manager.active_page = page

        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            assert desk.search_status is not None
            assert desk.search_query is not None
            desk.search_kind.set_active_id("Person")
            desk.search_query.set_text("Fictional")
            desk.cb_saved_search(None, "Person", original.get_name(), self.database)

            self.assertIn(
                "could not be applied in the People view", desk.search_status.get_text()
            )
            self.assertIn("Open that view successfully", desk.search_status.get_text())
            self.assertEqual(desk.search_query.get_text(), "Fictional")
            self.assertEqual(desk.search_kind.get_active_id(), "Person")
            self.assertIs(definitions.filter_namespaces["Person"][0], original)

            replacement = GenericFilterFactory("Person")()
            replacement.set_name(original.get_name())
            replacement.set_comment("Latest fictional definition")
            definitions.filter_namespaces["Person"] = [replacement]
            definitions._cached.clear()
            desk.cb_saved_search(None, "Person", original.get_name(), self.database)

            self.assertEqual(
                page.apply_saved_search.call_args_list,
                [unittest.mock.call(original), unittest.mock.call(replacement)],
            )
            self.assertEqual(desk.search_status.get_text(), "")
            self.assertEqual(desk.search_query.get_text(), "Fictional")
            self.assertEqual(desk.search_kind.get_active_id(), "Person")

    def test_saved_search_fallback_and_wrong_active_view_are_not_applied(self) -> None:
        """Only the registered destination page can receive the saved filter."""
        definitions = FilterList("")
        definition = GenericFilterFactory("Person")()
        definition.set_name("Fictional saved search")
        definitions.filter_namespaces["Person"] = [definition]
        self.manager.get_views = lambda: [
            [(SimpleNamespace(id="personlistview"), None)]
        ]
        fallback = SimpleNamespace(pdata=SimpleNamespace(id="personlistview"))
        wrong = SimpleNamespace(
            pdata=SimpleNamespace(id="familyview"),
            apply_saved_search=Mock(return_value=True),
        )
        target = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(return_value=True),
        )
        self.manager.goto_page = Mock(return_value=fallback)
        self.manager.active_page = fallback

        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            assert desk.search_status is not None
            desk.cb_saved_search(None, "Person", definition.get_name(), self.database)
            self.assertIn("could not be applied", desk.search_status.get_text())
            target.apply_saved_search.assert_not_called()

            self.manager.goto_page.return_value = target
            self.manager.active_page = wrong
            desk.cb_saved_search(None, "Person", definition.get_name(), self.database)
            self.assertIn("could not be applied", desk.search_status.get_text())
            target.apply_saved_search.assert_not_called()
            wrong.apply_saved_search.assert_not_called()

    def test_saved_search_tree_switch_during_navigation_does_not_apply(self) -> None:
        """A destination loaded after a tree switch cannot receive the old rule."""
        definitions = FilterList("")
        definition = GenericFilterFactory("Person")()
        definition.set_name("Fictional saved search")
        definitions.filter_namespaces["Person"] = [definition]
        self.manager.get_views = lambda: [
            [(SimpleNamespace(id="personlistview"), None)]
        ]
        page = SimpleNamespace(
            pdata=SimpleNamespace(id="personlistview"),
            apply_saved_search=Mock(return_value=True),
        )
        replacement_tree = SimpleNamespace(is_open=lambda: True)

        def switch_tree(category: int, index: int) -> Any:
            """Simulate a tree switch during the synchronous view transition."""
            self.manager.dbstate.db = replacement_tree
            self.manager.active_page = page
            return page

        self.manager.goto_page = Mock(side_effect=switch_tree)
        self.manager.active_page = page
        with patch("gramps.gui.recordworkspace.filters.CustomFilters", definitions):
            desk = ResearchDesk(self.manager)
            self.widgets.append(desk)
            assert desk.search_status is not None
            assert desk.search_query is not None
            desk.search_query.set_text("Fictional")
            desk.cb_saved_search(None, "Person", definition.get_name(), self.database)

            page.apply_saved_search.assert_not_called()
            self.assertIn("could not be applied", desk.search_status.get_text())
            self.assertEqual(desk.search_query.get_text(), "Fictional")
            self.assertIs(definitions.filter_namespaces["Person"][0], definition)
            self.manager.dbstate.db = self.database

    def test_notes_gramplet_retains_detached_styled_note(self) -> None:
        """Copied gramplet previews keep formatting, privacy and type independently."""
        note = self.objects["Note"]
        note.set_styledtext(
            lib.StyledText(
                "Fictional",
                [lib.StyledTextTag(lib.StyledTextTagType.BOLD, True, [(0, 9)])],
            )
        )
        note.set_privacy(True)
        note.set_format(lib.Note.FORMATTED)
        note.set_type(lib.NoteType.TODO)
        snapshot = deepcopy(note.serialize())
        owner = {
            "kind": "Person",
            "handle": self.objects["Person"].handle,
            "label": "Fictional",
        }
        gramplet = Mock(root_kind="Person", db=self.database)
        run: dict[str, Any] = {"ordered": []}
        Notes.append_note(gramplet, run, note, note.handle, owner, 0, (note.handle,))
        copied = run["ordered"][0]["note"]
        note.set("Changed independently")
        self.assertEqual(copied.serialize(), snapshot)
        self.assertTrue(copied.get_styledtext().get_tags())

    def test_note_preview_preserves_styles_and_cannot_edit(self) -> None:
        """Rendering formatted notes leaves the original native note unchanged."""
        note = self.objects["Note"]
        note.set_styledtext(
            lib.StyledText(
                "Fictional note",
                [lib.StyledTextTag(lib.StyledTextTagType.BOLD, True, [(0, 9)])],
            )
        )
        before = note.serialize()
        preview = note_preview(note)
        self.widgets.append(preview)
        self.assertFalse(preview.get_editable())
        self.assertTrue(preview.get_buffer().get_iter_at_offset(0).get_tags())
        self.assertEqual(note.serialize(), before)

    def test_note_inspector_preserves_rich_text_and_metadata(self) -> None:
        """The actual Note inspector retains styles, links and literal metadata."""
        note = self.objects["Note"]
        note.set_gramps_id("N-FICTION-7")
        note.set_type(lib.NoteType("Custom <Évidence>"))
        note.set_format(lib.Note.FORMATTED)
        note.set_styledtext(
            lib.StyledText(
                "Résumé source",
                [
                    lib.StyledTextTag(lib.StyledTextTagType.BOLD, True, [(0, 6)]),
                    lib.StyledTextTag(
                        lib.StyledTextTagType.LINK,
                        "https://fictional.invalid/source",
                        [(7, 13)],
                    ),
                ],
            )
        )
        with DbTxn("Update fictional formatted note", self.database) as txn:
            self.database.commit_note(note, txn)
        before = deepcopy(note.serialize())
        inspector = RecordInspector(self.manager)
        host = Gtk.Window()
        host.add(inspector)
        inspector.target = ("Note", note.handle)
        inspector.render()
        host.show_all()
        self.widgets.append(host)

        assert inspector.record_tabs is not None
        details = inspector.record_tabs.get_nth_page(0)
        self.assertIn("N-FICTION-7", visible_text(details))
        self.assertIn("Custom <Évidence>", visible_text(details))
        self.assertIn("Preformatted", visible_text(details))
        scroll = next(
            child
            for child in details.get_children()
            if isinstance(child, Gtk.ScrolledWindow)
        )
        preview = scroll.get_child()
        self.assertIsInstance(preview, Gtk.TextView)
        assert isinstance(preview, Gtk.TextView)
        self.assertFalse(preview.get_editable())
        self.assertFalse(preview.get_cursor_visible())
        self.assertEqual(preview.get_wrap_mode(), Gtk.WrapMode.NONE)
        buffer = preview.get_buffer()
        self.assertEqual(
            str(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)),
            "Résumé source",
        )
        self.assertTrue(buffer.get_iter_at_offset(0).get_tags())
        link_tags = [
            tag
            for tag in buffer.get_iter_at_offset(8).get_tags()
            if getattr(tag, "data", None)
        ]
        self.assertEqual(
            [tag.data for tag in link_tags],
            ["https://fictional.invalid/source"],
        )
        buffer.select_range(buffer.get_start_iter(), buffer.get_end_iter())
        self.assertTrue(buffer.get_selection_bounds())

        self.database.readonly = True
        inspector.render()
        assert inspector.record_tabs is not None
        self.assertEqual(inspector.record_tabs.get_n_pages(), 4)
        edit_button = next(
            child
            for child in inspector.body.get_children()
            if isinstance(child, Gtk.Button)
        )
        self.assertFalse(edit_button.get_sensitive())
        self.assertEqual(note.serialize(), before)

    def test_note_inspector_wraps_flowed_text_and_retains_spacing(self) -> None:
        """Flowed notes wrap while preformatted whitespace remains exact."""
        note = self.objects["Note"]
        note.set_format(lib.Note.FLOWED)
        note.set_styledtext(lib.StyledText("First line\nSecond line"))
        with DbTxn("Update fictional flowed note", self.database) as txn:
            self.database.commit_note(note, txn)
        before = deepcopy(note.serialize())
        inspector = RecordInspector(self.manager)
        inspector.target = ("Note", note.handle)
        inspector.render()
        assert inspector.record_tabs is not None
        details = inspector.record_tabs.get_nth_page(0)
        scroll = next(
            child
            for child in details.get_children()
            if isinstance(child, Gtk.ScrolledWindow)
        )
        preview = scroll.get_child()
        assert isinstance(preview, Gtk.TextView)
        self.assertEqual(preview.get_wrap_mode(), Gtk.WrapMode.WORD_CHAR)
        note.set_format(lib.Note.FORMATTED)
        note.set_styledtext(lib.StyledText("  First line\n\nSecond line  "))
        with DbTxn("Update fictional preformatted note", self.database) as txn:
            self.database.commit_note(note, txn)
        before = deepcopy(note.serialize())
        inspector.render()
        assert inspector.record_tabs is not None
        details = inspector.record_tabs.get_nth_page(0)
        scroll = next(
            child
            for child in details.get_children()
            if isinstance(child, Gtk.ScrolledWindow)
        )
        preview = scroll.get_child()
        assert isinstance(preview, Gtk.TextView)
        buffer = preview.get_buffer()
        self.assertEqual(preview.get_wrap_mode(), Gtk.WrapMode.NONE)
        self.assertEqual(
            str(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)),
            "  First line\n\nSecond line  ",
        )
        self.assertEqual(note.serialize(), before)


# -------------------------------------------------------------------------
# UndoHistoryRangeRecoveryTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class UndoHistoryRangeRecoveryTest(unittest.TestCase):
    """Verify safe stop, uncertainty and display-only recovery for ranges."""

    def make_history(self, readonly: bool = False) -> UndoHistory:
        """Build the history response surface with a fictional database."""
        history = UndoHistory.__new__(UndoHistory)
        history.undodb = SimpleNamespace(
            undo_count=3,
            redo_count=0,
            undo_history_timestamp=0,
            undoq=[history_transaction(index) for index in range(3)],
            redoq=[],
        )
        history.db = SimpleNamespace(
            readonly=readonly,
            transaction=None,
            undodb=history.undodb,
            get_dbid=lambda: "fictional-range",
        )
        history.dbstate = SimpleNamespace(db=history.db, is_open=lambda: True)
        counts = patch.object(history, "_selected_action_counts", return_value=(3, 0))
        counts.start()
        self.addCleanup(counts.stop)
        history.undo_button = Gtk.Button()
        history.redo_button = Gtk.Button()
        history.clear_button = Gtk.Button()
        history.selection = Mock()
        history.selection.get_selected.return_value = (None, None)
        initialise_history_fixture(history)
        history.db.undo = Mock(
            side_effect=lambda update: move_history_fixture(history, update)
        )
        history.db.redo = Mock(
            side_effect=lambda update: move_history_fixture(history, update, False)
        )

        def cb_refresh_fixture() -> None:
            """Refresh the captured reading and real action-button guards."""
            capture_history_fixture(history)
            history._update_action_buttons()

        cb_refresh_fixture()
        update = patch.object(history, "update", side_effect=cb_refresh_fixture)
        self.update_history = update.start()
        self.addCleanup(update.stop)
        return history

    def test_success_then_refusal_stops_remaining_range(self) -> None:
        """A refused call stops the range and reports successes and requested count."""
        history = self.make_history()

        def cb_refuse_second(update_history: bool) -> bool:
            """Complete the first captured step and refuse the next."""
            return (
                move_history_fixture(history, update_history)
                if history.db.undo.call_count == 1
                else False
            )

        history.db.undo.side_effect = cb_refuse_second

        history._move(-3)

        self.assertEqual(history.db.undo.call_args_list, [call(False), call(False)])
        self.assertIn(
            "1 change completed of 3 changes requested", history.status_label.get_text()
        )
        self.assertIn("later changes were not run", history.status_label.get_text())
        self.update_history.assert_called_once_with()

    def test_success_then_exception_marks_range_uncertain(self) -> None:
        """An exception stops dispatch and disables further history mutation."""
        history = self.make_history()

        def cb_fail_second(update_history: bool) -> bool:
            """Complete one real queue movement before an uncertain failure."""
            if history.db.undo.call_count == 1:
                return move_history_fixture(history, update_history)
            raise RuntimeError("Callback <failed> &")

        history.db.undo.side_effect = cb_fail_second

        history._move(-3)

        self.assertEqual(history.db.undo.call_count, 2)
        self.assertTrue(history._history_uncertain)
        self.assertFalse(history.undo_button.get_sensitive())
        self.assertFalse(history.redo_button.get_sensitive())
        self.assertFalse(history.clear_button.get_sensitive())
        status = history.status_label.get_text()
        self.assertIn("1 change", status)
        self.assertIn("Completion of the next change is uncertain", status)
        self.assertIn("RuntimeError: Callback <failed> &", status)

    def test_post_commit_callback_failure_is_not_reported_as_rollback(self) -> None:
        """Queue movement before a callback exception remains explicitly uncertain."""
        history = self.make_history()
        history.undodb.undoq = [history_transaction(1), history_transaction(2)]
        history.undodb.undo_count = 2
        capture_history_fixture(history)
        queue = history.undodb.undoq
        first_transaction = queue[0]

        def commit_then_raise(update_history: bool) -> bool:
            """Model committed queue movement followed by a failing callback."""
            self.assertFalse(update_history)
            move_history_fixture(history, update_history)
            raise RuntimeError("Fictional callback failed after commit")

        history.db.undo = Mock(side_effect=commit_then_raise)
        history._move(-2)

        self.assertEqual(queue, [first_transaction])
        self.assertTrue(history._history_uncertain)
        self.assertIn(
            "Completion of the next change is uncertain",
            history.status_label.get_text(),
        )
        self.assertNotIn("rolled back", history.status_label.get_text().lower())
        history.db.undo.assert_called_once_with(False)

    def test_refresh_retry_only_rebuilds_display(self) -> None:
        """A failed display refresh can retry without repeating a completed step."""
        history = self.make_history()
        refresh = self.update_history.side_effect

        def cb_retry_refresh() -> None:
            """Fail only the display once, then recapture without redispatch."""
            if self.update_history.call_count == 1:
                raise RuntimeError("Refresh <failed> &")
            refresh()

        self.update_history.side_effect = cb_retry_refresh

        history._move(-1)

        history.db.undo.assert_called_once_with(False)
        self.assertTrue(history.refresh_button.get_visible())
        self.assertIn(
            "Undo: 1 change completed of 1 change requested.",
            history.status_label.get_text(),
        )
        self.assertIn(
            "RuntimeError: Refresh <failed> &", history.status_label.get_text()
        )

        history._refresh_history()

        history.db.undo.assert_called_once_with(False)
        self.assertEqual(self.update_history.call_count, 2)
        self.assertFalse(history.refresh_button.get_visible())
        self.assertIn("No additional Undo or Redo", history.status_label.get_text())

    def test_readonly_refusal_keeps_selection_and_does_not_dispatch(self) -> None:
        """Read-only refusal retains the selected history and explains why."""
        history = self.make_history(readonly=True)
        selection_marker = object()
        history.selection = Mock(selection=selection_marker)

        history._move(-2)

        history.db.undo.assert_not_called()
        self.assertIs(history.selection.selection, selection_marker)
        self.assertIn("read-only", history.status_label.get_text())
        self.assertFalse(history.undo_button.get_sensitive())


class ResearchAssistantAndCoverageTest(unittest.TestCase):
    """Verify ResearchAssistant accessibility and ResearchDesk coverage actions."""

    def test_assistant_dialogs_and_coverage_worklist_actions(self) -> None:
        """Dialogs bind mnemonic labels/cursor; worklist supports cancel and plan."""
        with TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "name.txt").write_text(
                "Fictional desk tree", encoding="utf-8"
            )
            database = SQLite()
            database.load(tmpdir)
            try:
                with DbTxn("fictional-fixtures", database) as txn:
                    person = lib.Person()
                    name = lib.Name()
                    name.set_first_name("Ada")
                    surname = lib.Surname()
                    surname.set_surname("Fictional")
                    name.add_surname(surname)
                    person.set_primary_name(name)
                    birth = lib.Event()
                    birth.set_type(lib.EventType(lib.EventType.BIRTH))
                    bdate = lib.Date()
                    bdate.set_yr_mon_day(1880, 1, 1)
                    birth.set_date_object(bdate)
                    bh = database.add_event(birth, txn)
                    bref = lib.EventRef()
                    bref.set_reference_handle(bh)
                    person.set_birth_ref(bref)
                    person.add_event_ref(bref)
                    death = lib.Event()
                    death.set_type(lib.EventType(lib.EventType.DEATH))
                    ddate = lib.Date()
                    ddate.set_yr_mon_day(2005, 1, 1)
                    death.set_date_object(ddate)
                    dh = database.add_event(death, txn)
                    dref = lib.EventRef()
                    dref.set_reference_handle(dh)
                    person.set_death_ref(dref)
                    person.add_event_ref(dref)
                    ph = database.add_person(person, txn)

                window = Gtk.Window()
                dbstate = SimpleNamespace(
                    db=database,
                    is_open=lambda: database.is_open(),
                    connect=lambda *a: 1,
                    disconnect=lambda *a: None,
                )
                active: dict[str, Any] = {"Person": ph}
                uistate = SimpleNamespace(
                    get_active=lambda kind, g=0: active.get(kind),
                    set_active=lambda h, kind: active.__setitem__(kind, h),
                    connect=lambda *a: 1,
                    disconnect=lambda *a: None,
                )
                manager = SimpleNamespace(
                    dbstate=dbstate,
                    uistate=uistate,
                    window=window,
                    hpane=SimpleNamespace(get_sensitive=lambda: True),
                    _tree_starter_state=None,
                )
                prior_enabled = config.get("research-assistant.enabled")
                config.set("research-assistant.enabled", True)
                try:
                    assistant = ResearchAssistant(
                        manager, database, ph, "Fictional, Ada", lambda k, h: True
                    )
                    assistant.cb_build(assistant.build_button)
                    self.assertIsNotNone(assistant.plan)
                    assert assistant.plan is not None
                    self.assertGreaterEqual(len(assistant.plan.conflicts), 1)
                    self.assertTrue(assistant.brief_button.get_sensitive())

                    def walk(widget: Gtk.Widget) -> list[Gtk.Widget]:
                        found = [widget]
                        if isinstance(widget, Gtk.Container):
                            for child in widget.get_children():
                                found.extend(walk(child))
                        return found

                    assistant.cb_search_log(assistant.build_button)
                    self.assertIsNotNone(assistant._log_dialog)
                    assert assistant._log_dialog is not None
                    log_widgets = walk(assistant._log_dialog)
                    targets = {
                        w.get_mnemonic_widget()
                        for w in log_widgets
                        if isinstance(w, Gtk.Label)
                        and w.get_mnemonic_widget() is not None
                    }
                    inputs = [
                        w
                        for w in log_widgets
                        if isinstance(w, (Gtk.Entry, Gtk.ComboBoxText, Gtk.TextView))
                    ]
                    self.assertEqual(len(inputs), 6)
                    self.assertTrue(all(inp in targets for inp in inputs))
                    assistant._log_dialog.destroy()

                    assistant.cb_brief(assistant.brief_button)
                    self.assertIsNotNone(assistant._brief_dialog)
                    assert assistant._brief_dialog is not None
                    brief_widgets = walk(assistant._brief_dialog)
                    brief_tvs = [
                        w for w in brief_widgets if isinstance(w, Gtk.TextView)
                    ]
                    brief_combos = [
                        w for w in brief_widgets if isinstance(w, Gtk.ComboBoxText)
                    ]
                    brief_targets = {
                        w.get_mnemonic_widget()
                        for w in brief_widgets
                        if isinstance(w, Gtk.Label)
                        and w.get_mnemonic_widget() is not None
                    }
                    self.assertEqual(len(brief_tvs), 1)
                    self.assertTrue(brief_tvs[0].get_cursor_visible())
                    self.assertFalse(brief_tvs[0].get_editable())
                    self.assertIn(brief_combos[0], brief_targets)
                    assistant._brief_dialog.destroy()
                    assistant.destroy()

                    desk = ResearchDesk(manager)
                    assert desk.coverage_button is not None
                    assert desk.coverage_cancel is not None
                    assert desk.coverage_export is not None
                    assert desk.coverage_status is not None
                    assert desk.coverage_rows is not None
                    assert desk.assistant_slot is not None
                    desk.cb_coverage_scan(desk.coverage_button, database)
                    self.assertTrue(desk.coverage_cancel.get_sensitive())
                    desk.cb_coverage_cancel(desk.coverage_cancel)
                    self.assertFalse(desk.coverage_cancel.get_sensitive())
                    self.assertIn("cancelled", desk.coverage_status.get_text().lower())

                    desk.cb_coverage_scan(desk.coverage_button, database)
                    while desk.coverage_idle:
                        while Gtk.events_pending():
                            Gtk.main_iteration_do(False)
                    self.assertTrue(desk.coverage_export.get_sensitive())
                    rows = desk.coverage_rows.get_children()
                    self.assertEqual(len(rows), 1)
                    buttons = [
                        c for c in rows[0].get_children() if isinstance(c, Gtk.Button)
                    ]
                    self.assertEqual(len(buttons), 2)
                    self.assertIn("Fictional", buttons[0].get_accessible().get_name())
                    self.assertIn("Fictional", buttons[1].get_accessible().get_name())
                    buttons[0].clicked()
                    self.assertEqual(len(desk.coverage_rows.get_children()), 1)
                    mounted = [
                        c
                        for c in desk.assistant_slot.get_children()
                        if isinstance(c, ResearchAssistant)
                    ]
                    self.assertEqual(len(mounted), 1)
                    self.assertIsNotNone(mounted[0].plan)
                    desk.destroy()
                finally:
                    config.set("research-assistant.enabled", prior_enabled)
                    window.destroy()
            finally:
                database.close()


if __name__ == "__main__":
    unittest.main()
