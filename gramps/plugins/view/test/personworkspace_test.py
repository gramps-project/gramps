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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#

"""Protect record fidelity and native person-workspace interactions."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import copy
import unittest
from functools import partial
from time import monotonic
from typing import cast
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbReadBase
from gramps.gen.dbstate import DbState
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import (
    ChildRef,
    ChildRefType,
    Date,
    Event,
    EventRef,
    EventRoleType,
    Family,
    Media,
    MediaRef,
    Note,
    Person,
)
from gramps.gen.types import CitationHandle, EventHandle, FamilyHandle, PersonHandle
from gramps.gen.lib.primaryobj import BasicPrimaryObject
from gramps.gui.displaystate import DisplayState
from gramps.gui.editors.displaytabs.gallerytab import GalleryTab
from gramps.gui.editors.displaytabs.namemodel import NameModel
from gramps.plugins.view.personworkspace import (
    PersonWorkspaceView,
    read_record,
    workspace_citations,
    workspace_events,
    workspace_event_entries,
    TimelineEntry,
    PersonMediaAttachment,
    PersonDetailTarget,
    media_attachment_snapshot,
    person_detail_snapshot,
)
from gramps.plugins.view.familyworkspace import (
    BranchSurface,
    FamilyGraph,
    FamilyWorkspaceView,
    chart_positions,
    family_graph,
)


def labels(widget: Gtk.Widget) -> list[str]:
    """Read visible record text without matching its layout implementation."""
    result = [widget.get_text()] if isinstance(widget, Gtk.Label) else []
    if isinstance(widget, Gtk.TextView):
        buffer = widget.get_buffer()
        start, end = buffer.get_bounds()
        result.append(str(buffer.get_text(start, end, False)))
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            result.extend(labels(child))
    return result


# -------------------------------------------------------------------------
#
# PersonWorkspaceFixture
#
# -------------------------------------------------------------------------
class PersonWorkspaceFixture(unittest.TestCase):
    """Exercise real Gramps records using a bounded lookup-only database."""

    def setUp(self) -> None:
        """Build records without opening any user database."""
        self.records: dict[tuple[str, str], BasicPrimaryObject] = {}
        self.database = Mock(spec=DbReadBase)
        self.database.is_open.return_value = True
        self.database.readonly = False
        self.database.commit_person = Mock()
        self.database.commit_family = Mock()
        self.database.add_child_to_family = Mock()
        self.database.method.side_effect = lambda pattern, kind: getattr(
            self.database, pattern % kind.lower()
        )
        for kind in (
            "Person",
            "Family",
            "Event",
            "Citation",
            "Source",
            "Media",
            "Note",
        ):
            getattr(self.database, "get_%s_from_handle" % kind.lower()).side_effect = (
                partial(self.lookup, kind)
            )
        self.person = Person()
        self.person.handle = PersonHandle("person")
        self.person.gramps_id = "I00001"
        self.person.get_primary_name().set_first_name("A <literal> & name")
        self.records[("Person", "person")] = self.person

    def lookup(self, kind: str, handle: str) -> BasicPrimaryObject:
        """Match the database contract for a missing handle."""
        try:
            return self.records[kind, handle]
        except KeyError as error:
            raise HandleError(handle) from error

    def event(
        self, handle: str, year: int, role: int = EventRoleType.PRIMARY
    ) -> EventRef:
        """Create a dated event and a separate reference carrying its role."""
        event = Event()
        event.handle = handle
        if year:
            event.get_date_object().set_yr_mon_day(year, 1, 1)
        self.records["Event", handle] = event
        ref = EventRef()
        ref.set_reference_handle(EventHandle(handle))
        ref.set_role(role)
        return ref


# -------------------------------------------------------------------------
#
# PersonWorkspaceDataTest
#
# -------------------------------------------------------------------------
class PersonWorkspaceDataTest(PersonWorkspaceFixture):
    """Check record collection without constructing a desktop view."""

    def test_deep_chart_direction_and_cycle(self) -> None:
        """Reach every saved ancestor once even with a cyclic final link."""
        child = self.person
        for index in range(13):
            parent = Person() if index < 12 else self.person
            if index < 12:
                parent.handle = PersonHandle(f"ancestor{index}")
                self.records["Person", parent.handle] = parent
            family = Family()
            family.handle = f"parents{index}"
            family.set_father_handle(parent.handle)
            reference = ChildRef()
            reference.ref = child.handle
            family.add_child_ref(reference)
            self.records["Family", family.handle] = family
            child.add_parent_family_handle(family.handle)
            child = parent
        graph = family_graph(self.database, self.person.handle, 0)
        self.assertEqual(min(graph.rows), -12)
        self.assertEqual(sum(map(len, graph.rows.values())), 13)
        self.assertEqual(
            graph.trail(PersonHandle("ancestor11")),
            [self.person.handle, *(f"ancestor{index}" for index in range(12))],
        )
        self.assertEqual(graph.trail(None), [])
        self.assertEqual(graph.ancestry_path(PersonHandle("ancestor11")), "f" * 12)
        self.assertEqual(
            min(family_graph(self.database, self.person.handle, 7).rows), -7
        )
        for mode, point in (
            ("horizontal", (10, 0)),
            ("left", (-10, 0)),
            ("vertical", (0, -20)),
            ("down", (0, 20)),
        ):
            positions = chart_positions(graph.rows, mode, 10, 20)
            self.assertEqual(positions[PersonHandle("ancestor0")], point)
        self.assertEqual(
            len(set(chart_positions(graph.rows, "fan", 10, 20).values())), 13
        )

    def test_chart_scroll_preserves_extremes_and_partial_cards(self) -> None:
        """Large chart coordinates must not wrap or lose the last ancestor."""
        surface = BranchSurface(2_000_000, 480, 300, 200)
        native, height = surface.size
        self.assertEqual(height, 480)
        self.assertEqual(surface.offset(0, 600, native, surface.width), 0)
        self.assertEqual(
            surface.offset(native - 600, 600, native, surface.width), 1_999_400
        )
        self.assertEqual(surface.offset(100, 480, height, height), 0)
        surface.add(self.person.handle, 1_999_200, 100)
        self.assertIn(self.person.handle, surface.nearby(1_999_400, 0, 600, 480))
        self.assertNotIn(self.person.handle, surface.nearby(0, 0, 600, 480))

    def test_family_graph_keeps_multiple_families_and_breaks_cycles(self) -> None:
        """Every linked family remains visible without recursive loops or writes."""
        for label in ("parent", "partner", "child"):
            person = Person()
            person.handle = PersonHandle(label)
            self.records["Person", label] = person
        parents = Family()
        parents.handle = "parents"
        parents.set_father_handle(PersonHandle("parent"))
        parents.set_mother_handle(PersonHandle("missing"))
        self.records["Family", "parents"] = parents
        self.person.add_parent_family_handle(parents.handle)
        cast(Person, self.records["Person", "parent"]).add_parent_family_handle(
            parents.handle
        )
        family = Family()
        family.handle = "own"
        family.set_father_handle(self.person.handle)
        family.set_mother_handle(PersonHandle("partner"))
        child = ChildRef()
        child.ref = PersonHandle("child")
        family.add_child_ref(child)
        self.records["Family", "own"] = family
        self.person.add_family_handle(family.handle)
        before = self.person.serialize()
        graph = family_graph(self.database, self.person.handle, 4)
        for relative in ("partner", "parent", "child"):
            self.assertEqual(graph.trail(PersonHandle(relative)), ["person", relative])
        self.assertEqual(
            graph.rows, {-1: ["parent"], 0: ["person", "partner"], 1: ["child"]}
        )
        self.assertIn(
            ("person", "child"),
            [(source, target) for source, target, _label in graph.edges],
        )
        self.assertEqual(self.person.serialize(), before)
        self.database.is_open.return_value = False
        self.assertFalse(family_graph(self.database, self.person.handle).rows)

    def test_timeline_roles_family_order_and_missing_records(self) -> None:
        """Sort events without rewriting lists or treating witness roles as primary."""
        later = self.event("later", 1910, EventRoleType.WITNESS)
        unknown = self.event("undated", 0)
        self.person.set_event_ref_list([later, unknown])
        family = Family()
        family.handle = "family"
        family.gramps_id = "F00001"
        earlier = self.event("earlier", 1880, EventRoleType.FAMILY)
        family.set_event_ref_list([earlier])
        self.records["Family", "family"] = family
        self.person.add_family_handle(family.handle)
        before = copy.deepcopy(self.person.serialize())
        events = workspace_events(self.database, self.person)
        self.assertEqual(
            [item.handle for item, _ in events if item], ["earlier", "later", "undated"]
        )
        self.assertIn(str(later.get_role()), events[1][1])
        self.assertIn("F00001", events[0][1])
        self.assertEqual(self.person.serialize(), before)
        del self.records["Event", "later"]
        self.assertTrue(
            any(
                event is None
                for event, _ in workspace_events(self.database, self.person)
            )
        )

    def test_multiple_parent_families_keep_separate_chart_connections(self) -> None:
        """Four recorded parents are drawn as two families, without dropping a pair."""
        for index in range(2):
            family = Family()
            family.handle = "family-%d" % index
            handles = []
            for role in ("father", "mother"):
                parent = Person()
                parent.handle = PersonHandle("%s-%d" % (role, index))
                self.records["Person", parent.handle] = parent
                handles.append(parent.handle)
            family.set_father_handle(handles[0])
            family.set_mother_handle(handles[1])
            child = ChildRef()
            child.ref = self.person.handle
            family.add_child_ref(child)
            self.records["Family", family.handle] = family
            self.person.add_parent_family_handle(family.handle)
        graph = family_graph(self.database, self.person.handle)
        self.assertEqual(len(graph.rows[-1]), 4)
        self.assertEqual(len(graph.lineages), 2)
        for (family_handle, child_handle, _relation), parents in graph.lineages.items():
            self.assertEqual(child_handle, self.person.handle)
            suffix = family_handle.rsplit("-", 1)[-1]
            self.assertEqual(parents, ["father-" + suffix, "mother-" + suffix])

    def test_nested_citations_keep_attachment_context_and_do_not_mutate(self) -> None:
        """Repeated reads must not append name citations to the person's own list."""
        self.person.add_citation(CitationHandle("direct"))
        self.person.get_primary_name().add_citation(CitationHandle("name"))
        ref = self.event("birth", 1880)
        ref.add_citation(CitationHandle("reference"))
        self.person.add_event_ref(ref)
        event = cast(Event, self.records["Event", "birth"])
        event.add_citation(CitationHandle("direct"))
        before = copy.deepcopy(self.person.serialize())
        events = workspace_events(self.database, self.person)
        first = workspace_citations(self.database, self.person, events)
        self.assertEqual(set(first), {"direct", "name", "reference"})
        self.assertEqual(len(first[CitationHandle("direct")]), 2)
        self.assertEqual(workspace_citations(self.database, self.person, events), first)
        self.assertEqual(self.person.serialize(), before)

    def test_closed_and_deleted_records(self) -> None:
        """Closed databases and dangling links cannot reveal stale records."""
        self.assertIsNone(read_record(self.database, "Person", PersonHandle("missing")))
        self.database.is_open.return_value = False
        self.assertIsNone(read_record(self.database, "Person", self.person.handle))

    def test_timeline_entries_keep_exact_repeated_participations(self) -> None:
        """A shared event is read once while its distinct references stay separate."""
        first = self.event("shared", 1880)
        second = EventRef().unserialize(copy.deepcopy(first.serialize()))
        second.set_role("Fictional witness")
        second.add_citation("reference-evidence")
        self.person.set_event_ref_list([first, second])
        entries = workspace_event_entries(self.database, self.person)
        self.assertEqual(len(entries), 2)
        self.assertIs(entries[0].event, entries[1].event)
        self.database.get_event_from_handle.assert_called_once_with(first.ref)
        self.assertIsNotNone(entries[1].participation)
        assert entries[1].participation is not None
        self.assertEqual(entries[1].participation.index, 1)
        second.add_citation("new-reference-evidence")
        self.assertEqual(
            entries[1].participation.reference.get_citation_list(),
            ["reference-evidence"],
        )


# -------------------------------------------------------------------------
#
# PersonWorkspaceWidgetsTest
#
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class PersonWorkspaceWidgetsTest(PersonWorkspaceFixture):
    """Exercise widgets and editor dispatch with real Gramps records."""

    def setUp(self) -> None:
        """Use real widgets while leaving global menus and history to integration tests."""
        super().setUp()
        self.view = object.__new__(PersonWorkspaceView)
        state = DbState()
        state.db = self.database
        self.view.dbstate = state
        self.view.uistate = cast(DisplayState, Mock())
        self.view.notebook = None
        warning_patcher = patch("gramps.plugins.view.personworkspace.WarningDialog")
        self.warning_dialog = warning_patcher.start()
        self.addCleanup(warning_patcher.stop)
        self.widget = self.view.build_widget()

    def tearDown(self) -> None:
        """Release every widget created by this test."""
        self.widget.destroy()

    def test_exact_secondary_targets_reject_stale_owners_and_keep_duplicates(
        self,
    ) -> None:
        """Never route a captured duplicate attachment or name into another object."""
        media = Media()
        media.handle = "fictional-media"
        self.records["Media", media.handle] = media
        first = MediaRef()
        first.ref = media.handle
        second = MediaRef(first)
        self.person.set_media_list([first, second])
        target = PersonMediaAttachment(
            self.person.handle, 1, media_attachment_snapshot(self.person)
        )
        gallery = Mock()
        gallery.iconlist = Gtk.IconView()
        model = Gtk.ListStore(str, str, object)
        model.append(["", "same media", first])
        model.append(["", "same media", second])
        gallery.iconlist.set_model(model)
        gallery.get_data.return_value = [first, second]
        gallery.get_selected.side_effect = lambda: GalleryTab.get_selected(gallery)
        editor = Mock()
        editor.gallery_tab = gallery
        try:
            with (
                patch(
                    "gramps.plugins.view.personworkspace.EditPerson",
                    return_value=editor,
                ) as factory,
                patch("gramps.plugins.view.personworkspace.WarningDialog") as warning,
            ):
                self.view.cb_edit_media_attachment(None, self.database, target)
                self.assertIs(gallery.get_selected(), second)
                gallery.edit_button_clicked.assert_called_once_with(None)
                warning.assert_not_called()
                factory.reset_mock()
                self.person.get_media_list().pop(0)
                self.view.cb_edit_media_attachment(None, self.database, target)
                factory.assert_not_called()
                warning.assert_called_once()
                warning.reset_mock()
                self.view.cb_edit_media_attachment(None, Mock(spec=DbReadBase), target)
                factory.assert_not_called()
                warning.assert_called_once()
        finally:
            gallery.iconlist.destroy()

        alternate = copy.deepcopy(self.person.get_primary_name())
        self.person.add_alternate_name(alternate)
        name_target = PersonDetailTarget(
            self.person.handle,
            "name_list",
            1,
            person_detail_snapshot(self.person, "name_list"),
        )
        names = Mock()
        names._HANDLE_COL = NameModel.COL_DATA[0]
        name_model = Gtk.TreeStore(str, str, object)
        primary_group = name_model.append(
            None, ["primary", "", (NameModel.DEFINDEX, None)]
        )
        alternate_group = name_model.append(
            None, ["alternate", "", (NameModel.ALTINDEX, None)]
        )
        name_model.append(
            primary_group,
            ["same name", "", (NameModel.DEFINDEX, self.person.get_primary_name())],
        )
        name_model.append(
            alternate_group, ["same name", "", (NameModel.ALTINDEX, alternate)]
        )
        names.tree = Gtk.TreeView(model=name_model)
        names.get_selected.side_effect = lambda: name_model.get_value(
            names.tree.get_selection().get_selected()[1], NameModel.COL_DATA[0]
        )
        editor.obj = self.person
        editor.name_list = names
        try:
            with (
                patch(
                    "gramps.plugins.view.personworkspace.EditPerson",
                    return_value=editor,
                ) as factory,
                patch("gramps.plugins.view.personworkspace.WarningDialog") as warning,
            ):
                self.view.cb_edit_person_detail(None, self.database, name_target)
                self.assertIs(names.get_selected()[1], alternate)
                names.edit_button_clicked.assert_called_once_with(None)
                warning.assert_not_called()
                factory.reset_mock()
                alternate.set_nick_name("changed fictional nickname")
                self.view.cb_edit_person_detail(None, self.database, name_target)
                factory.assert_not_called()
                warning.assert_called_once()
                warning.reset_mock()
                self.database.readonly = True
                self.view.cb_edit_person_detail(None, self.database, name_target)
                factory.assert_not_called()
                warning.assert_called_once()
                self.database.commit_person.assert_not_called()
        finally:
            names.tree.destroy()

    def test_chart_rejects_stale_review_badges(self) -> None:
        """Only a current page can add leads to the visible graph."""
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.view.dbstate
        chart.chart_database = chart.dbstate.db
        chart.layout_mode = "list"
        chart.lead_handles = set()
        chart.graph = FamilyGraph()
        chart.graph.rows[0] = [self.person.handle]
        session = Mock(logged=True, authorization_epoch=8)
        page = Mock(
            scope="fictional",
            entries=[
                {
                    "person": self.person.handle,
                    "actions": [],
                    "versions": [],
                    "dismissed": False,
                }
            ],
        )
        owner = "gramps.plugins.view.familyinspector."
        with (
            patch(owner + "get_active_session", return_value=session),
            patch(owner + "config") as settings,
            patch(owner + "review_history", return_value=Mock(scope="fictional")),
            patch(owner + "ReviewPage", side_effect=[Mock(), page, Mock()]),
            patch.object(chart, "render_graph") as graph,
            patch.object(chart, "render_text") as text,
        ):
            settings.get.return_value = True
            chart.read_chart_leads()
            previous = chart.lead_page
            assert previous is not None
            chart.read_chart_leads()
            chart.cb_chart_leads(previous)
            self.assertFalse(chart.lead_handles)
            chart.cb_chart_leads(page)
            self.assertEqual(chart.lead_handles, {self.person.handle})
            self.assertEqual(chart.research_labels(self.person), ["Hint to review"])
            graph.assert_called_once()
            text.assert_called_once()
            chart.read_chart_leads()
            session.authorization_epoch += 1
            pending = chart.lead_page
            assert pending is not None
            chart.cb_chart_leads(pending)
            self.assertFalse(chart.lead_handles)
            self.assertFalse(chart.research_labels(self.person))
            graph.assert_called_once()

    def test_chart_layouts_and_home_reference(self) -> None:
        """Keep the same starting person through layout and depth changes."""
        self.database.get_default_person.return_value = self.person
        child = self.person
        for index in range(5):
            parent = Person()
            parent.handle = PersonHandle(f"father{index}")
            parent.get_primary_name().set_first_name(f"Fictional parent {index}")
            parent.set_gender(Person.MALE)
            self.records["Person", parent.handle] = parent
            family = Family()
            family.handle = f"family{index}"
            family.set_father_handle(parent.handle)
            reference = ChildRef()
            reference.ref = child.handle
            family.add_child_ref(reference)
            self.records["Family", family.handle] = family
            child.add_parent_family_handle(family.handle)
            child = parent
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.view.dbstate
        chart.uistate = cast(DisplayState, Mock())
        chart.uistate.viewmanager.get_views.return_value = []
        chart.nav_group = 0
        widget = chart.build_widget()
        try:
            chart.goto_handle(None)
            self.assertEqual(len(chart.positions), 6)
            self.assertEqual(chart.roles[PersonHandle("father0")], "father")
            chart.find_branch.set_text("fictional PARENT")
            self.assertEqual(len(chart.matches), 5)
            chart.find_branch.emit("previous-match")
            self.assertEqual(chart.selected_handle, PersonHandle("father4"))
            self.assertIn("Fictional parent 3", chart.summary.get_text())
            chart.cb_jump_menu(chart.jump_menu)
            jumps = [
                item
                for item in chart.jump_menu.get_children()
                if isinstance(item, Gtk.MenuItem)
            ]
            self.assertEqual(len(jumps), 13)
            self.assertIn("level 5", jumps[5].get_label() or "")
            self.assertIn("Fictional parent 3", jumps[-2].get_label() or "")
            previous_graph = chart.graph
            relative = PersonHandle("father3")
            with patch.object(chart.person_cards[relative], "grab_focus") as focus:
                jumps[-2].activate()
                focus.assert_called_once()
            self.assertEqual(chart.selected_handle, PersonHandle("father4"))
            self.assertEqual(chart.anchor, self.person.handle)
            intermediate = chart.person_cards[
                PersonHandle("father3")
            ].get_style_context()
            self.assertTrue(intermediate.has_class("gramps-tree-trail"))
            self.assertIn(
                "5 of 5", chart.find_branch.get_accessible().get_description()
            )
            chart.find_branch.emit("activate")
            self.assertEqual(chart.selected_handle, PersonHandle("father0"))
            self.assertFalse(intermediate.has_class("gramps-tree-trail"))
            chart.previous_match.clicked()
            self.assertEqual(chart.selected_handle, PersonHandle("father4"))
            self.assertEqual(chart.anchor, self.person.handle)
            with patch.object(chart, "change_active") as navigate:
                chart.home()
                navigate.assert_called_once_with(self.person.handle)
                navigate.reset_mock()
                self.database.get_default_person.return_value = parent
                chart.cb_home(Gtk.MenuItem())
                navigate.assert_called_once_with(parent.handle)
                self.database.get_default_person.return_value = self.person
            chart.generations.set_active_id("1")
            self.assertEqual(len(chart.positions), 2)
            self.assertFalse(chart.jump_menu.get_children())
            with patch.object(chart, "focus_relative") as focus:
                chart.cb_jump_relative(jumps[-2], previous_graph, relative)
                focus.assert_not_called()
            self.assertEqual(chart.matches, [PersonHandle("father0")])
            self.assertIsNone(chart.selected_handle)
            chart.find_branch.set_text("")
            self.assertFalse(chart.previous_match.get_sensitive())
            self.assertFalse(chart.next_match.get_sensitive())
            self.assertTrue(chart.generations.set_active_id("5"))
            self.assertEqual(len(chart.positions), 6)
            for mode in ("left", "down", "vertical", "fan", "list", "horizontal"):
                self.assertTrue(chart.layout_choice.set_active_id(mode))
                self.assertEqual(chart.capture_task_state()["layout"], mode)
                self.assertEqual(chart.anchor, self.person.handle)
                if mode == "list":
                    self.assertEqual(len(chart.list_cards), 6)
                cards = chart.list_cards if mode == "list" else chart.person_cards
                first, last = cards[self.person.handle], cards[PersonHandle("father4")]
                with (
                    patch.object(first, "grab_focus") as go_home,
                    patch.object(last, "grab_focus") as go_end,
                ):
                    event = Mock(keyval=Gdk.KEY_End, state=Gdk.ModifierType(0))
                    self.assertTrue(chart.cb_card_key(first, event))
                    go_end.assert_called_once()
                    event.keyval = Gdk.KEY_Home
                    event.state = Gdk.ModifierType.CONTROL_MASK
                    self.assertFalse(chart.cb_card_key(last, event))
                    go_home.assert_not_called()
                    chart.start_button.clicked()
                    go_home.assert_called_once()
            self.database.is_open.return_value = False
            self.assertFalse(chart.focus_relative(self.person.handle))
        finally:
            widget.destroy()

    def settle_chart(
        self, chart: FamilyWorkspaceView, window: Gtk.Window | None = None
    ) -> None:
        """Wait for this chart, not unrelated work on the GTK main context."""
        deadline = monotonic() + 5
        context = GLib.MainContext.default()
        if window is not None:
            window.check_resize()
        while monotonic() < deadline:
            context.iteration(False)
            if not any(
                (
                    chart.centre_idle,
                    chart.controls_idle,
                    chart.viewport_idle,
                    chart.fit_idle,
                    chart.match_idle,
                    chart.focus_restore_idle,
                )
            ):
                return
        pending = [
            name
            for name in (
                "centre_idle",
                "controls_idle",
                "viewport_idle",
                "fit_idle",
                "match_idle",
                "focus_restore_idle",
            )
            if getattr(chart, name)
        ]
        self.fail(f"Chart allocations did not settle: {pending}")

    def test_offscreen_relatives_remain_searchable_and_reachable(self) -> None:
        """Navigate past the native coordinate limit and back without retargeting edits."""
        self.database.get_default_person.return_value = self.person
        child = self.person
        for index in range(145):
            parent = Person()
            parent.handle = PersonHandle(f"relative{index}")
            parent.get_primary_name().set_first_name(f"Ancestor {index}")
            self.records["Person", parent.handle] = parent
            family = Family()
            family.handle = FamilyHandle(f"generation{index}")
            family.set_father_handle(parent.handle)
            reference = ChildRef()
            reference.ref = child.handle
            family.add_child_ref(reference)
            self.records["Family", family.handle] = family
            child.add_parent_family_handle(family.handle)
            child = parent
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.view.dbstate
        chart.uistate = self.view.uistate
        chart.uistate.viewmanager.get_views.return_value = []
        chart.nav_group = 0
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        window.set_default_size(960, 640)
        window.add(chart.build_widget())
        chart.goto_handle(self.person.handle)
        window.show_all()

        settle = partial(self.settle_chart, chart, window)
        settle()
        self.assertEqual(len(chart.positions), 146)
        self.assertLess(len(chart.person_cards), 30)
        self.assertGreater(chart.surface.width, 32000)
        with patch.object(
            chart, "populate_viewport", wraps=chart.populate_viewport
        ) as populate:
            chart.scroll.get_hadjustment().emit("changed")
            chart.scroll.get_vadjustment().emit("changed")
            settle()
            populate.assert_not_called()
        redraw = GLib.idle_add(lambda: True, priority=GLib.PRIORITY_HIGH_IDLE)
        try:
            chart.overview_button.set_active(True)
            settle()
            self.assertTrue(chart.overview.get_visible())
            self.assertGreater(chart.overview.get_allocated_width(), 800)
            pointer = Mock(button=1, x=chart.overview.get_allocated_width() - 1, y=55)
            self.assertTrue(chart.cb_overview_click(chart.overview, pointer))
            settle()
        finally:
            GLib.source_remove(redraw)
        self.assertIn(child.handle, chart.person_cards)
        self.assertIsNone(chart.selected_handle)
        self.assertGreater(chart.viewport()[0], 30000)
        previous = Mock(keyval=Gdk.KEY_Page_Down, state=Gdk.ModifierType(0))
        self.assertTrue(chart.cb_card_key(chart.person_cards[child.handle], previous))
        self.assertTrue(chart.person_cards[PersonHandle("relative143")].is_focus())
        previous.keyval = Gdk.KEY_Page_Up
        self.assertTrue(
            chart.cb_card_key(chart.person_cards[PersonHandle("relative143")], previous)
        )
        self.assertTrue(chart.person_cards[child.handle].is_focus())
        chart.zoom_choice.grab_focus()
        chart.zoom_choice.set_active_id("100")
        settle()
        self.assertIn(child.handle, chart.person_cards)
        self.assertGreater(chart.viewport()[0], 45000)
        self.assertIsNone(chart.selected_handle)
        chart.find_branch.set_text("ancestor 144")
        self.assertEqual(chart.matches, [child.handle])
        chart.layout_choice.set_active_id("list")
        self.assertFalse(chart.overview.get_visible())
        self.assertTrue(chart.list_nav.get_visible())
        self.assertEqual(len(chart.list_cards), 64)
        chart.next_match.clicked()
        self.assertEqual(chart.selected_handle, child.handle)
        self.assertIn(child.handle, chart.list_cards)
        self.assertFalse(chart.page_buttons[1].get_sensitive())
        chart.page_buttons[-1].clicked()
        self.assertNotIn(child.handle, chart.list_cards)
        self.assertEqual(chart.selected_handle, child.handle)
        self.assertEqual(chart.anchor, self.person.handle)
        chart.layout_choice.set_active_id("left")
        settle()
        self.assertTrue(chart.overview.get_visible())
        chart.start_button.clicked()
        settle()
        self.assertIn(self.person.handle, chart.person_cards)
        self.assertGreater(chart.viewport()[0], 30000)
        self.assertEqual(chart.selected_handle, child.handle)
        chart.generations.set_active_id("1")
        self.assertNotIn(child.handle, chart.positions)
        self.assertFalse(chart.matches)
        self.assertFalse(chart.focus_relative(child.handle))
        self.database.is_open.return_value = False
        chart.goto_handle(None)
        settle()
        self.assertFalse(chart.surface.cells)
        self.assertFalse(chart.chart_names)
        self.assertFalse(chart.overview.get_visible())
        self.assertFalse(chart.overview_button.get_sensitive())

    def test_family_chart_zoom_and_empty_state_use_native_handles(self) -> None:
        """Chart zoom retains record targets and closing the tree clears its cards."""
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.view.dbstate
        chart.uistate = cast(DisplayState, Mock())
        chart.uistate.viewmanager.get_views.return_value = []
        chart.uistate.get_history.return_value.present.return_value = self.person.handle
        chart.nav_group = 0
        widget = chart.build_widget()
        try:
            widget.show_all()
            self.database.get_default_person.return_value = self.person
            chart.goto_handle(None)
            self.assertEqual(chart.anchor, self.person.handle)
            self.assertEqual(chart.levels, 0)
            self.assertEqual(chart.layout_mode, "horizontal")
            self.assertIn(
                "Home Person",
                chart.person_cards[self.person.handle].get_accessible().get_name(),
            )
            chart.goto_handle(self.person.handle)
            self.assertEqual(set(chart.positions), {self.person.handle})
            before_width = chart.positions[self.person.handle][2]
            chart.cb_zoom(chart.zoom_buttons[-0.1], -0.5)
            compact = chart.person_cards[self.person.handle].get_accessible().get_name()
            self.assertLess(chart.positions[self.person.handle][2], before_width)
            chart.cb_zoom(chart.zoom_buttons[0.1], 1.0)
            expanded = (
                chart.person_cards[self.person.handle].get_accessible().get_name()
            )
            self.assertGreater(len(expanded), len(compact))
            self.assertGreater(chart.positions[self.person.handle][2], before_width)
            self.assertFalse(chart.fit_to_window)
            chart.zoom_choice.set_active_id("90")
            self.assertAlmostEqual(chart.zoom, 0.9)
            if chart.zoom_label is None:
                self.fail("The native chart zoom readout is missing")
            self.assertEqual(chart.zoom_label.get_text(), "90%")
            self.assertFalse(chart.fit_to_window)
            with (
                patch.object(chart.scroll, "get_allocated_width", return_value=600),
                patch.object(chart.scroll, "get_allocated_height", return_value=190),
            ):
                controls = chart.zoom_choice.get_parent()
                if not isinstance(controls, Gtk.Box):
                    self.fail("Missing chart zoom controls")
                fit = next(
                    button
                    for button in controls.get_children()
                    if isinstance(button, Gtk.Button) and button.get_label() == "Fit"
                )
                fit.clicked()
                self.settle_chart(chart)
                self.assertTrue(chart.fit_to_window)
                self.assertLessEqual(chart.fit_extent[1], 190)
                self.assertEqual(
                    chart.zoom_label.get_text(), "%d%%" % round(chart.zoom * 100)
                )
                self.assertEqual(
                    chart.zoom_buttons[-0.1].get_sensitive(), chart.zoom > 0.5
                )
                self.assertEqual(
                    chart.zoom_buttons[0.1].get_sensitive(), chart.zoom < 1.75
                )
            self.assertTrue(chart.capture_task_state()["fit"])
            # Fitting must re-centre after an inspector resize even at unchanged zoom.
            chart.zoom = 1.0
            with (
                patch.object(chart.scroll, "get_allocated_width", return_value=1200),
                patch.object(chart.scroll, "get_allocated_height", return_value=800),
            ):
                chart.render_graph()
            before_left = chart.positions[self.person.handle][0]
            with (
                patch.object(chart.scroll, "get_allocated_width", return_value=900),
                patch.object(chart.scroll, "get_allocated_height", return_value=800),
            ):
                chart.cb_fit_allocated()
            self.assertEqual(chart.zoom, 1.0)
            self.assertLess(chart.positions[self.person.handle][0], before_left)
            chart.zoom = 0.5
            chart.fit_to_window = True
            chart.render_graph()
            zoom_out = chart.zoom_buttons[-0.1]
            zoom_in = chart.zoom_buttons[0.1]
            self.assertFalse(zoom_out.get_sensitive())
            self.assertTrue(zoom_in.get_sensitive())
            chart.cb_zoom(zoom_out, -0.1)
            self.assertEqual(chart.zoom, 0.5)
            self.assertTrue(chart.fit_to_window)

            chart.zoom = 1.75
            chart.render_graph()
            self.assertTrue(zoom_out.get_sensitive())
            self.assertFalse(zoom_in.get_sensitive())
            chart.cb_zoom(zoom_in, 0.1)
            self.assertEqual(chart.zoom, 1.75)
            self.assertTrue(chart.fit_to_window)

            chart.zoom = 0.5
            chart.fit_to_window = True
            saved = chart.capture_task_state()
            chart.zoom = 1.75
            chart.fit_to_window = False
            chart.restore_task_state(saved)
            self.assertEqual(chart.zoom, 0.5)
            self.assertTrue(chart.fit_to_window)
            self.assertFalse(zoom_out.get_sensitive())
            self.assertTrue(zoom_in.get_sensitive())

            chart.layout_choice.set_active_id("list")
            self.assertEqual(chart.chart_stack.get_visible_child_name(), "text")
            self.assertIn("A <literal> & name", "\n".join(labels(chart.text_body)))
            zoom = chart.zoom
            chart.layout_choice.set_active_id("horizontal")
            self.assertEqual(chart.chart_stack.get_visible_child_name(), "chart")
            self.assertEqual(chart.zoom, zoom)
            self.database.is_open.return_value = False
            chart.goto_handle(self.person.handle)
            self.assertFalse(chart.positions)
            self.assertNotIn("A <literal> & name", "\n".join(labels(widget)))
        finally:
            widget.destroy()

    def test_family_chart_rebuild_restores_only_owned_card_focus(self) -> None:
        """Repeated reflow retains card focus and uses a chart-only fallback."""
        chart = object.__new__(FamilyWorkspaceView)
        chart.dbstate = self.view.dbstate
        chart.uistate = cast(DisplayState, Mock())
        chart.uistate.viewmanager.get_views.return_value = []
        chart.uistate.get_history.return_value.present.return_value = self.person.handle
        chart.nav_group = 0
        widget = chart.build_widget()
        window = Gtk.Window()
        window.add(widget)
        window.show_all()

        settle = partial(self.settle_chart, chart, window)

        try:
            settle()
            chart.goto_handle(self.person.handle)
            settle()
            original = chart.person_cards[self.person.handle]
            original.grab_focus()
            settle()
            self.assertIs(window.get_focus(), original)

            with (
                patch.object(chart.scroll, "get_allocated_width", return_value=4000),
                patch.object(chart.scroll, "get_allocated_height", return_value=3000),
            ):
                chart.cb_fit_allocated()
                chart.cb_fit_allocated()
                settle()
            replacement = chart.person_cards[self.person.handle]
            self.assertIsNot(replacement, original)
            if window.is_active():
                self.assertIs(window.get_focus(), replacement)
            self.assertEqual(chart.zoom, 1.0)
            self.assertTrue(chart.fit_to_window)

            chart.zoom_choice.grab_focus()
            settle()
            chart.render_graph()
            settle()
            if window.is_active():
                self.assertIs(window.get_focus(), chart.zoom_choice.get_child())

            chart.person_cards[self.person.handle].grab_focus()
            settle()
            chart.graph = FamilyGraph()
            chart.render_graph()
            settle()
            self.assertFalse(chart.person_cards)
            if window.is_active():
                self.assertIs(window.get_focus(), chart.zoom_choice.get_child())

            chart.goto_handle(self.person.handle)
            settle()
            chart.person_cards[self.person.handle].grab_focus()
            settle()
            self.database.is_open.return_value = False
            chart.graph = FamilyGraph()
            with patch.object(
                chart.zoom_choice, "grab_focus", wraps=chart.zoom_choice.grab_focus
            ) as fallback:
                chart.render_graph()
                settle()
                fallback.assert_not_called()
            self.assertIsNone(chart.focus_restore_handle)
            chart.uistate.viewmanager.goto_page.assert_not_called()
        finally:
            window.destroy()

    def test_person_task_section_and_scroll_are_independent(self) -> None:
        """A saved section and position survive another task rebuilding the view."""
        self.view.goto_handle(self.person.handle)
        assert self.view.notebook is not None
        self.view.notebook.set_current_page(3)
        adjustment = self.view.section_scrolls[3].get_vadjustment()
        adjustment.configure(140, 0, 1000, 1, 10, 100)
        self.view.section_scrolls[5].get_vadjustment().configure(
            80, 0, 1000, 1, 10, 100
        )
        saved = self.view.capture_task_state()
        self.view.notebook.set_current_page(5)
        adjustment.set_value(280)
        self.view.goto_handle(self.person.handle)
        self.view.restore_task_state(saved)
        self.view.restore_task_position(saved)
        for index in (3, 5):
            scroll = self.view.section_scrolls[index]
            scroll.get_vadjustment().configure(0, 0, 1000, 1, 10, 100)
            with patch.object(scroll, "get_mapped", return_value=True):
                self.view.cb_restore_section_position(self.view.notebook, scroll, index)
        assert self.view.notebook is not None
        self.assertEqual(self.view.notebook.get_current_page(), 3)
        self.assertEqual(
            self.view.section_scrolls[3].get_vadjustment().get_value(), 140
        )
        self.assertEqual(self.view.section_scrolls[5].get_vadjustment().get_value(), 80)

    def test_person_refresh_keeps_positions_but_another_record_clears_them(
        self,
    ) -> None:
        """Record updates retain reading positions without leaking them across people."""
        self.view.goto_handle(self.person.handle)
        self.view.section_scrolls[1].get_vadjustment().configure(
            65, 0, 1000, 1, 10, 100
        )
        self.view.goto_handle(self.person.handle)
        self.assertEqual(self.view.capture_task_state()["sections"][1], (0, 65))
        other = Person(copy.deepcopy(self.person.serialize()))
        other.handle = PersonHandle("another-person")
        self.records["Person", other.handle] = other
        self.view.goto_handle(other.handle)
        self.assertFalse(self.view.section_positions)
        self.assertEqual(self.view.capture_task_state()["sections"][1], (0, 0))

    def test_section_headings_do_not_select_themselves(self) -> None:
        """Tab navigation skips decorative headings while record text stays copyable."""
        heading = self.view.text("Sources and citations", "gramps-person-section")
        record = self.view.text("Recorded source title")
        self.assertFalse(heading.get_selectable())
        self.assertFalse(heading.get_can_focus())
        self.assertTrue(record.get_selectable())
        heading.destroy()
        record.destroy()

    def test_person_tabs_and_deleted_person(self) -> None:
        """Literal names, tab selection and empty state survive redraws."""
        self.view.goto_handle(self.person.handle)
        self.assertIn("A <literal> & name", "\n".join(labels(self.widget)))
        self.assertIsNotNone(self.view.notebook)
        assert self.view.notebook is not None
        self.assertEqual(
            [
                self.view.notebook.get_tab_label_text(
                    self.view.notebook.get_nth_page(index)
                )
                for index in range(self.view.notebook.get_n_pages())
            ],
            ["Overview", "Facts", "Family", "Sources", "Media", "Notes", "Connections"],
        )
        self.view.notebook.set_current_page(3)
        self.view.goto_handle(self.person.handle)
        self.assertEqual(self.view.notebook.get_current_page(), 3)
        del self.records["Person", "person"]
        self.view.goto_handle(self.person.handle)
        self.assertIsNone(self.view.notebook)
        self.assertNotIn("A <literal> & name", "\n".join(labels(self.widget)))

    def test_exact_badge_does_not_claim_qualified_dates_are_exact(self) -> None:
        """Date precision follows the native date model and never rewrites a date."""
        reference = self.event("dated", 1910)
        event = cast(Event, self.records["Event", reference.require_reference_handle()])
        before = event.serialize()
        timeline = self.view.timeline([TimelineEntry(event, "Recorded event")])
        self.assertIn("Exact", labels(timeline))
        full_date = date_displayer.display(event.get_date_object())
        self.assertEqual(labels(timeline).count(full_date), 1)
        self.assertFalse(any(text.endswith(" 0") for text in labels(timeline)))
        self.assertEqual(event.serialize(), before)
        timeline.destroy()
        event.get_date_object().set_modifier(Date.MOD_ABOUT)
        before = event.serialize()
        timeline = self.view.timeline([TimelineEntry(event, "Recorded event")])
        self.assertNotIn("Exact", labels(timeline))
        self.assertIn(date_displayer.display(event.get_date_object()), labels(timeline))
        self.assertEqual(event.serialize(), before)
        timeline.destroy()

    def test_record_button_rejects_another_database(self) -> None:
        """A retained event action must not reuse its handle in a different tree."""
        reference = self.event("dated", 1910)
        event = cast(Event, self.records["Event", reference.require_reference_handle()])
        button = self.view.editor_button(event, "Edit shared event")
        with patch.dict(
            "gramps.plugins.view.personworkspace.EDITORS", {"Event": Mock()}
        ) as editors:
            self.view.dbstate.db = Mock(is_open=Mock(return_value=True), readonly=False)
            button.clicked()
            editors["Event"].assert_not_called()
            self.view.dbstate.db = self.database
            button.clicked()
            editors["Event"].assert_called_once()
        button.destroy()

    def test_add_fact_uses_native_person_event_editor(self) -> None:
        """Adding a fact retains native reference options and rejects stale targets."""
        with patch("gramps.plugins.view.personworkspace.EditPerson") as editor:
            self.view.cb_add_fact(None, self.person.handle)
            editor.assert_called_once_with(
                self.view.dbstate, self.view.uistate, [], self.person
            )
            editor.return_value.event_list.add_button_clicked.assert_called_once_with(
                None
            )
            editor.reset_mock()
            self.database.readonly = True
            self.view.cb_add_fact(None, self.person.handle)
            editor.assert_not_called()
            self.database.readonly = False
            del self.records["Person", "person"]
            self.view.cb_add_fact(None, self.person.handle)
            editor.assert_not_called()

    def test_fact_menu_opens_native_section_and_rejects_an_old_tree(self) -> None:
        """Menu choices target captured records and preserve original detail editors."""
        controls = self.view.fact_actions(self.person.handle, "Add fact")
        self.addCleanup(controls.destroy)
        menu = controls.get_children()[1].get_popup()
        with patch("gramps.plugins.view.personworkspace.EditPerson") as editor:
            for index, section, method in (
                (1, "event_list", "share_button_clicked"),
                (2, "name_list", "add_button_clicked"),
                (3, "attr_list", "add_button_clicked"),
                (4, "addr_list", "add_button_clicked"),
                (5, "web_list", "add_button_clicked"),
                (6, "person_ref_list", "add_button_clicked"),
            ):
                with self.subTest(section=section):
                    editor.reset_mock()
                    menu.get_children()[index].activate()
                    editor.assert_called_once()
                    native_section = getattr(editor.return_value, section)
                    getattr(native_section, method).assert_called_once_with(None)
                    native_section.parent_notebook.set_current_page.assert_called_once()
            editor.reset_mock()
            self.view.dbstate.db = Mock()
            menu.get_children()[0].activate()
            editor.assert_not_called()

    def test_new_parent_and_partner_delegate_exact_operations(self) -> None:
        """Opening relationship choices delegates staging and commits nothing."""
        before = self.person.serialize()
        with patch(
            "gramps.plugins.view.personworkspace.add_person_relationship",
            return_value="",
        ) as helper:
            self.view.cb_add_relationship(
                Gtk.MenuItem(), self.person.handle, "parents", None, self.database
            )
            self.assertEqual(
                helper.call_args.args,
                (
                    self.view.uistate.viewmanager,
                    self.database,
                    self.person.handle,
                    "parents",
                    None,
                ),
            )
            helper.reset_mock()
            self.view.cb_add_relationship(
                Gtk.MenuItem(), self.person.handle, "partner", None, self.database
            )
            self.assertEqual(helper.call_args.args[3], "partner")
        self.assertEqual(self.person.serialize(), before)
        self.database.commit_person.assert_not_called()
        self.database.commit_family.assert_not_called()
        self.warning_dialog.assert_not_called()

    def test_child_menu_delegates_exact_family_and_shows_helper_errors(self) -> None:
        """A child target remains the selected family passed to the helper."""
        family = Family()
        family.handle = FamilyHandle("union")
        family.set_mother_handle(self.person.handle)
        self.records["Family", "union"] = family
        with patch(
            "gramps.plugins.view.personworkspace.add_person_relationship",
            return_value="",
        ) as helper:
            for operation in ("child", "existing-child"):
                helper.reset_mock()
                self.view.cb_add_relationship(
                    Gtk.MenuItem(),
                    self.person.handle,
                    operation,
                    family.handle,
                    self.database,
                )
                self.assertEqual(
                    helper.call_args.args[2:],
                    (self.person.handle, operation, family.handle),
                )
            helper.return_value = "This family tree is read-only."
            self.view.cb_add_relationship(
                Gtk.MenuItem(),
                self.person.handle,
                "child",
                family.handle,
                self.database,
            )
        self.warning_dialog.assert_called_once()
        self.assertIn("read-only", self.warning_dialog.call_args.args[1])
        self.database.commit_family.assert_not_called()

    def test_existing_parents_delegates_and_shows_helper_errors(self) -> None:
        """Existing-parent selection and duplicate rechecks stay in the helper."""
        with patch(
            "gramps.plugins.view.personworkspace.add_person_relationship",
            return_value="",
        ) as helper:
            self.view.cb_add_relationship(
                Gtk.MenuItem(),
                self.person.handle,
                "existing-parents",
                None,
                self.database,
            )
            self.assertEqual(helper.call_args.args[3], "existing-parents")
            self.database.add_child_to_family.assert_not_called()
            helper.return_value = (
                "This person is already linked to the selected family."
            )
            self.view.cb_add_relationship(
                Gtk.MenuItem(),
                self.person.handle,
                "existing-parents",
                None,
                self.database,
            )
        self.warning_dialog.assert_called_once()
        self.assertIn("already linked", self.warning_dialog.call_args.args[1])
        self.database.add_child_to_family.assert_not_called()

    def test_relationship_cancel_and_existing_editor_do_not_write(self) -> None:
        """Cancel and native window ownership leave relationship state untouched."""
        before = self.person.serialize()
        with patch(
            "gramps.plugins.view.personworkspace.add_person_relationship",
            return_value="",
        ) as helper:
            self.view.cb_add_relationship(
                Gtk.MenuItem(),
                self.person.handle,
                "existing-parents",
                None,
                self.database,
            )
            self.warning_dialog.assert_not_called()
            helper.side_effect = WindowActiveError("existing family editor")
            self.view.cb_add_relationship(
                Gtk.MenuItem(), self.person.handle, "parents", None, self.database
            )
        self.warning_dialog.assert_called_once()
        self.assertIn("existing family editor", self.warning_dialog.call_args.args[1])
        self.assertEqual(self.person.serialize(), before)
        self.database.commit_family.assert_not_called()

    def test_new_empty_bars_collapse_but_saved_layouts_remain(self) -> None:
        """Keep saved and populated add-on panels available on this new view."""
        self.view.sidebar = Mock(empty=True, configfile="new-sidebar.ini")
        self.view.bottombar = Mock(empty=True, configfile="saved-bottombar.ini")
        with (
            patch(
                "gramps.plugins.view.personworkspace.NavigationView.build_interface",
                return_value=self.widget,
            ),
            patch(
                "gramps.plugins.view.personworkspace.os.path.exists",
                side_effect=[False, True],
            ),
        ):
            self.view.build_interface()
        self.view.sidebar.hide.assert_called_once()
        self.view.bottombar.hide.assert_not_called()
        self.view.sidebar.reset_mock()
        self.view.sidebar.empty = False
        with (
            patch(
                "gramps.plugins.view.personworkspace.NavigationView.build_interface",
                return_value=self.widget,
            ),
            patch(
                "gramps.plugins.view.personworkspace.os.path.exists", return_value=True
            ),
        ):
            self.view.build_interface()
        self.view.sidebar.hide.assert_not_called()

    def test_editor_rechecks_readonly_deleted_and_already_open(self) -> None:
        """Stale buttons cannot bypass read-only mode or edit removed records."""
        button = self.view.editor_button(self.person, "Edit")
        with patch.dict(
            "gramps.plugins.view.personworkspace.EDITORS", {"Person": Mock()}
        ) as editors:
            self.database.readonly = True
            button.clicked()
            editors["Person"].assert_not_called()
            self.database.readonly = False
            button.clicked()
            editors["Person"].assert_called_once_with(
                self.view.dbstate, self.view.uistate, [], self.person
            )
            editors["Person"].side_effect = WindowActiveError("Already open")
            button.clicked()
            del self.records["Person", "person"]
            button.clicked()
            self.assertEqual(editors["Person"].call_count, 2)
        button.destroy()

    def test_family_groups_and_child_relations(self) -> None:
        """Multiple parent families remain separate with recorded child relations."""
        for handle, relation in (
            ("birth-family", ChildRefType.BIRTH),
            ("adoptive-family", ChildRefType.ADOPTED),
        ):
            family = Family()
            family.handle = handle
            family.gramps_id = handle
            ref = ChildRef()
            ref.ref = self.person.handle
            ref.set_father_relation(relation)
            ref.set_mother_relation(relation)
            family.add_child_ref(ref)
            self.records["Family", handle] = family
            self.person.add_parent_family_handle(FamilyHandle(handle))
        panel = self.view.connections(self.person)
        text = "\n".join(labels(panel))
        self.assertIn("birth-family", text)
        self.assertIn("adoptive-family", text)
        self.assertIn(str(ChildRefType(ChildRefType.ADOPTED)), text)
        panel.destroy()

    def test_notes_and_missing_media_do_not_interpret_markup_or_fetch_urls(
        self,
    ) -> None:
        """Display saved text and a missing-file state without network thumbnails."""
        note = Note()
        note.handle = "note"
        note.set("<b>Literal note</b> & preserved text")
        self.records["Note", "note"] = note
        self.person.get_primary_name().add_note(note.handle)
        panel = self.view.notes(self.person)
        self.assertIn(note.get(), labels(panel))
        panel.destroy()
        media = Media()
        media.handle = "media"
        media.set_path("https://example.invalid/private-photo.jpg")
        media.set_mime_type("image/jpeg")
        self.records["Media", "media"] = media
        ref = MediaRef()
        ref.ref = media.handle
        self.person.add_media_reference(ref)
        self.database.get_mediapath.return_value = ""
        with patch(
            "gramps.plugins.view.personworkspace.get_thumbnail_image"
        ) as thumbnail:
            panel = self.view.media(self.person)
            thumbnail.assert_not_called()
            self.assertIn(media.get_path(), labels(panel))
        panel.destroy()


if __name__ == "__main__":
    unittest.main()
