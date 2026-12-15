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

"""Native family focus chart with record cards and shared Gramps navigation."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass, field
from math import cos, pi, sin
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config
from gramps.gen.db import DbReadBase
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import HandleError
from gramps.gen.lib import Person, ChildRefType
from gramps.gen.fs import lifecycle
from gramps.gen.fs.utils import get_fsftid
from gramps.gen.relationship import get_relationship_calculator
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gen.utils.hints import record_names, vital_dates
from gramps.gui.recordsearch import BranchFile
from gramps.gui.recordworkspace import (
    family_union_text,
    person_avatar,
    person_evidence,
    person_lifespan,
)
from gramps.plugins.view.personworkspace import PersonWorkspaceView, read_record
from gramps.gui.views.pageview import scroll_position, restore_scroll_position
from gramps.gui.workspace import FAMILY_TREE_LAYOUTS, cb_workspace_pair, workspace_icon
from gramps.plugins.view.familyinspector import FamilyInspector

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LIST_PAGE_SIZE = 64


# -------------------------------------------------------------------------
# FamilyGraph
# -------------------------------------------------------------------------
@dataclass
class FamilyGraph:
    """Record references and family-labelled edges; no copies of stored records."""

    rows: dict[int, list[PersonHandle]] = field(default_factory=dict)
    qualifiers: dict[PersonHandle, str] = field(default_factory=dict)
    parent_sides: dict[PersonHandle, str] = field(default_factory=dict)
    towards_anchor: dict[PersonHandle, PersonHandle] = field(default_factory=dict)
    edges: list[tuple[PersonHandle, PersonHandle, str]] = field(default_factory=list)
    unions: dict[FamilyHandle, tuple[PersonHandle, PersonHandle]] = field(
        default_factory=dict
    )
    lineages: dict[tuple[FamilyHandle, PersonHandle, str], list[PersonHandle]] = field(
        default_factory=dict
    )

    def trail(self, handle: PersonHandle | None) -> list[PersonHandle]:
        """Return one shortest recorded route, without expanding shared ancestors twice."""
        if handle is None:
            return []
        route = [handle]
        while handle in self.towards_anchor:
            handle = self.towards_anchor[handle]
            route.append(handle)
        route.reverse()
        return route

    def ancestry_path(self, handle: PersonHandle) -> str:
        """Build a relationship calculator path only for the person being read."""
        return "".join(self.parent_sides[step] for step in self.trail(handle)[1:])


def family_graph(
    database: DbReadBase, handle: PersonHandle, levels: int = 1
) -> FamilyGraph:
    """Read all close families plus bounded ancestry, tolerating cycles and gaps."""
    graph = FamilyGraph()
    focus = read_record(database, "Person", handle)
    if focus is None:
        return graph
    visited = {handle}
    graph.rows[0] = [handle]
    frontier = [focus]
    depth = 0
    while frontier and (levels == 0 or depth < max(1, levels)):
        depth += 1
        parents = []
        for child in frontier:
            for family_handle in child.get_parent_family_handle_list():
                family = read_record(database, "Family", family_handle)
                if family is None:
                    continue
                if family.get_father_handle() and family.get_mother_handle():
                    graph.unions[family.handle] = (
                        family.get_father_handle(),
                        family.get_mother_handle(),
                    )
                reference = next(
                    (
                        ref
                        for ref in family.get_child_ref_list()
                        if ref.ref == child.handle
                    ),
                    None,
                )
                for parent_handle in (
                    family.get_father_handle(),
                    family.get_mother_handle(),
                ):
                    parent = read_record(database, "Person", parent_handle)
                    if parent is None:
                        continue
                    relation = (
                        (
                            reference.get_father_relation()
                            if parent_handle == family.get_father_handle()
                            else reference.get_mother_relation()
                        )
                        if reference
                        else _("Parent relationship not recorded")
                    )
                    graph.edges.append((parent_handle, child.handle, str(relation)))
                    graph.lineages.setdefault(
                        (family.handle, child.handle, str(relation)), []
                    ).append(parent_handle)
                    if parent_handle not in visited:
                        visited.add(parent_handle)
                        graph.towards_anchor[parent_handle] = child.handle
                        side = (
                            "f" if parent_handle == family.get_father_handle() else "m"
                        )
                        graph.parent_sides[parent_handle] = side
                        if relation != ChildRefType.BIRTH:
                            graph.qualifiers[parent_handle] = str(relation)
                        elif child.handle in graph.qualifiers:
                            graph.qualifiers[parent_handle] = graph.qualifiers[
                                child.handle
                            ]
                        graph.rows.setdefault(-depth, []).append(parent_handle)
                        parents.append(parent)
        frontier = parents
        if not frontier:
            break
    for family_handle in focus.get_family_handle_list():
        family = read_record(database, "Family", family_handle)
        if family is None:
            continue
        if family.get_father_handle() and family.get_mother_handle():
            graph.unions[family.handle] = (
                family.get_father_handle(),
                family.get_mother_handle(),
            )
        partners = [
            value
            for value in (family.get_father_handle(), family.get_mother_handle())
            if value
        ]
        for partner_handle in partners:
            if partner_handle not in visited and read_record(
                database, "Person", partner_handle
            ):
                visited.add(partner_handle)
                graph.towards_anchor[partner_handle] = handle
                graph.rows[0].append(partner_handle)
            if partner_handle != handle:
                graph.edges.append(
                    (handle, partner_handle, str(family.get_relationship()))
                )
        for ref in family.get_child_ref_list():
            if read_record(database, "Person", ref.ref) is None:
                continue
            if ref.ref not in visited:
                visited.add(ref.ref)
                graph.towards_anchor[ref.ref] = handle
                relation = (
                    ref.get_father_relation()
                    if handle == family.get_father_handle()
                    else ref.get_mother_relation()
                )
                if relation != ChildRefType.BIRTH:
                    graph.qualifiers[ref.ref] = str(relation)
                graph.rows.setdefault(1, []).append(ref.ref)
            for parent_handle in partners:
                relation = (
                    ref.get_father_relation()
                    if parent_handle == family.get_father_handle()
                    else ref.get_mother_relation()
                )
                graph.edges.append((parent_handle, ref.ref, str(relation)))
                graph.lineages.setdefault(
                    (family.handle, ref.ref, str(relation)), []
                ).append(parent_handle)
    return graph


# -------------------------------------------------------------------------
# FamilyWorkspaceView
# -------------------------------------------------------------------------
def generation_title(level: int) -> str:
    """Use the same recorded generation labels in the chart and the list."""
    if level < 0:
        return _("Ancestors · level %d") % -level
    return _("Focus and partners") if level == 0 else _("Children")


def chart_positions(
    rows: dict[int, list[PersonHandle]], layout: str, step_x: int, step_y: int
) -> dict[PersonHandle, tuple[int, int]]:
    """Place actual relatives in generation lanes or concentric ancestor arcs."""
    points = {}
    radius = 0.0
    for generation in sorted(rows, key=lambda number: (abs(number), number)):
        row = rows[generation]
        count = len(row)
        if layout == "fan" and generation < 0:
            # Distances in card-sized units: neighbouring cards must differ
            # by at least one unit on one axis, including across adjacent arcs.
            arc = pi * 0.76
            radius = max(radius + 1.5, 1.5 / (2 * sin(arc / (2 * max(1, count - 1)))))
        for index, handle in enumerate(row):
            offset = index - (count - 1) / 2
            x: float
            y: float
            if layout in {"vertical", "down"}:
                x, y = offset, float(
                    generation if layout == "vertical" else -generation
                )
            elif layout == "left":
                x, y = float(generation), offset
            elif layout == "fan" and generation < 0:
                angle = offset * pi * 0.76 / max(1, count - 1)
                x, y = -radius * cos(angle), radius * sin(angle)
            elif layout == "fan":
                x, y = (
                    (0.0, 0.0)
                    if generation == 0 and not index
                    else (float(generation + 1), offset)
                )
            else:
                x, y = float(-generation), offset
            points[handle] = (round(x * step_x), round(y * step_y))
    return points


@dataclass
class BranchSurface:
    """Map the complete tree to a bounded native surface and nearby card slots."""

    width: int = 1
    height: int = 1
    column: int = 1
    row: int = 1
    cells: dict[tuple[int, int], list[PersonHandle]] = field(default_factory=dict)

    @property
    def size(self) -> tuple[int, int]:
        """Keep native window coordinates within a signed 16-bit device range at 2×."""
        return min(self.width, 16000), min(self.height, 16000)

    def add(self, handle: PersonHandle, left: int, top: int) -> None:
        """Index the slot rather than retaining a widget for every ancestor."""
        self.cells.setdefault((left // self.column, top // self.row), []).append(handle)

    def nearby(self, left: int, top: int, width: int, height: int) -> set[PersonHandle]:
        """Include a border for partially visible cards and keyboard traversal."""
        return {
            handle
            for column in range(
                left // self.column - 2, (left + width) // self.column + 2
            )
            for row in range(top // self.row - 2, (top + height) // self.row + 2)
            for handle in self.cells.get((column, row), ())
        }

    @staticmethod
    def offset(value: float, page: float, native: int, logical: int) -> int:
        """Map both scrollbar endpoints exactly even when the viewport is resized."""
        if page >= native or page >= logical:
            return 0
        return round(max(0.0, min(1.0, value / (native - page))) * (logical - page))


class FamilyWorkspaceView(FamilyInspector):
    """Explore close family around the active person without replacing other charts."""

    def get_stock(self) -> str:
        """Use the existing family tree icon."""
        return "gramps-pedigree"

    def get_viewtype_stock(self) -> str:
        """Identify the family focus layout in the native chart selector."""
        return self.get_stock()

    def build_widget(self) -> Gtk.Widget:
        """Build native controls and an accessible, scrollable graph."""
        self.zoom = 1.0
        self.fit_to_window = True
        self.fit_idle = 0
        self.focus_restore_idle = 0
        self.focus_restore_handle: PersonHandle | None = None
        self.focus_restore_database: Any = None
        self.fit_extent = (1, 1)
        self.viewport_size = (0, 0)
        self.levels = 0
        self.available_depth = 0
        self.relationships = get_relationship_calculator()
        self.home_person: Person | None = None
        self.roles: dict[PersonHandle, str] = {}
        self.layout_mode = "horizontal"
        self.selected_handle: PersonHandle | None = None
        self.anchor: PersonHandle | None = None
        self.chart_database = None
        self.name_drafts = {}
        self.lead_handles = set()
        self.lead_labels = {}
        self.deferred_handles = set()
        self.review_idle = 0
        self.centre_idle = 0
        self.centre_target: PersonHandle | None = None
        self.match_idle = 0
        self.controls_idle = 0
        self.compact_controls = False
        self.review_observer = lifecycle.observe(self.cb_queue_changed)
        self.inspector_tab = "details"
        self.graph = FamilyGraph()
        self.indexed_graph: FamilyGraph | None = None
        self.generations_by_handle: dict[PersonHandle, int] = {}
        self.reading_order: list[PersonHandle] = []
        self.list_start = 0
        self.surface = BranchSurface()
        self.origin = (0, 0)
        self.populated_viewport: tuple[int, int, int, int] | None = None
        self.viewport_idle = 0
        self.card_style = Gtk.CssProvider()
        self.union_style = Gtk.CssProvider()
        self.union_labels: dict[FamilyHandle, list[Gtk.Label]] = {}
        self.union_index: dict[PersonHandle, list[FamilyHandle]] = {}
        self.positions: dict[PersonHandle, tuple[int, int, int, int]] = {}
        self.list_cards: dict[PersonHandle, Gtk.Button] = {}
        self.branch_index: dict[PersonHandle, str] = {}
        self.chart_names: dict[PersonHandle, str] = {}
        self.file_matches: set[PersonHandle] = set()
        self.year_matches: set[PersonHandle] = set()
        self.linked_people: set[PersonHandle] = set()
        self.matches: list[PersonHandle] = []
        self.person_cards: dict[PersonHandle, Gtk.Button] = {}
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content.get_style_context().add_class("gramps-family-workspace")
        toolbar = Gtk.FlowBox()
        toolbar.set_selection_mode(Gtk.SelectionMode.NONE)
        toolbar.set_homogeneous(False)
        toolbar.set_min_children_per_line(1)
        toolbar.set_max_children_per_line(5)
        toolbar.set_column_spacing(8)
        toolbar.set_row_spacing(6)
        self.chart_toolbar = toolbar
        toolbar.connect("size-allocate", self.cb_toolbar_size)
        toolbar.set_border_width(8)
        toolbar.get_style_context().add_class("gramps-chart-toolbar")
        charts = Gtk.MenuButton()
        chart_label = Gtk.Box(spacing=8)
        chart_label.pack_start(
            workspace_icon("view-family-symbolic", 18), False, False, 0
        )
        caption = Gtk.Label(label=_("Charts and Reports"))
        caption.set_ellipsize(Pango.EllipsizeMode.END)
        caption.set_max_width_chars(22)
        chart_label.pack_start(caption, False, False, 0)
        chart_label.pack_end(
            Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.MENU),
            False,
            False,
            0,
        )
        charts.add(chart_label)
        charts.set_tooltip_text(_("Choose any native or add-on chart"))
        menu = Gtk.Menu()
        manager = self.uistate.viewmanager
        mapper = Gtk.MenuItem(label=_("Tree Mapper · all known places"))
        mapper.set_sensitive(False)
        for category, views in enumerate(manager.get_views()):
            for index, (pdata, _factory) in enumerate(views):
                if pdata.id == "geo6":
                    mapper.connect("activate", self.cb_chart, category, index)
                    mapper.set_sensitive(True)
                if pdata.category[0] == "Ancestry":
                    item = Gtk.MenuItem(label=pdata.name)
                    item.connect("activate", self.cb_chart, category, index)
                    menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        menu.append(mapper)
        for title, action in (
            (_("Reports…"), manager.reports_clicked),
            (_("Start from Home Person"), self.cb_home),
            (_("Open full person record"), self.cb_person_workspace),
            (_("Configure chart…"), self.cb_configure),
        ):
            item = Gtk.MenuItem(label=title)
            item.connect("activate", action)
            menu.append(item)
        menu.show_all()
        charts.set_popup(menu)
        toolbar.add(charts)
        generations = Gtk.ComboBoxText()
        self.generations = generations
        generations.get_accessible().set_name(_("Ancestor levels to display"))
        generations.append("0", _("All ancestor levels"))
        generations.set_active_id(str(self.levels))
        self.generations_signal = generations.connect("changed", self.cb_levels)
        toolbar.add(generations)
        zoom_controls = Gtk.Box(spacing=6)
        toolbar.add(zoom_controls)
        fit = Gtk.Button(label=_("Fit"))
        fit.set_image(workspace_icon("zoom-fit-best-symbolic", 18))
        fit.set_always_show_image(True)
        fit.connect("clicked", self.cb_fit)
        zoom_controls.pack_start(fit, False, False, 0)
        self.zoom_choice = Gtk.ComboBoxText.new_with_entry()
        for percentage in (50, 75, 90, 100, 125, 150, 175):
            self.zoom_choice.append(str(percentage), "%d%%" % percentage)
        self.zoom_choice.set_active_id("100")
        zoom_entry = self.zoom_choice.get_child()
        if isinstance(zoom_entry, Gtk.Entry):
            zoom_entry.set_editable(False)
            zoom_entry.set_width_chars(5)
        self.zoom_choice.get_accessible().set_name(_("Chart zoom"))
        self.zoom_choice_signal = self.zoom_choice.connect(
            "changed", self.cb_zoom_choice
        )
        self.zoom_buttons: dict[float, Gtk.Button] = {}
        for icon, amount in (("zoom-out-symbolic", -0.1), ("zoom-in-symbolic", 0.1)):
            button = Gtk.Button()
            button.set_size_request(44, 44)
            button.set_image(workspace_icon(icon, 18))
            title = _("Zoom out") if amount < 0 else _("Zoom in")
            button.set_tooltip_text(title)
            button.get_accessible().set_name(title)
            button.connect("clicked", self.cb_zoom, amount)
            self.zoom_buttons[amount] = button
            zoom_controls.pack_start(button, False, False, 0)
            if amount < 0:
                zoom_controls.pack_start(self.zoom_choice, False, False, 0)
        self.zoom_label = zoom_entry if isinstance(zoom_entry, Gtk.Entry) else None
        self.layout_choice = Gtk.ComboBoxText()
        for key, title in FAMILY_TREE_LAYOUTS.items():
            self.layout_choice.append(key, title)
        self.layout_choice.set_active_id(self.layout_mode)
        self.layout_choice.get_accessible().set_name(_("Family tree layout"))
        self.layout_signal = self.layout_choice.connect("changed", self.cb_layout)
        toolbar.insert(self.layout_choice, 0)
        self.branch_file = BranchFile()
        self.branch_file.set_sensitive(False)
        self.branch_file_signal = self.branch_file.connect(
            "index-changed", self.cb_branch_file
        )
        toolbar.insert(self.branch_file, 2)
        # Keep less frequent commands in Charts. Person actions belong to
        # the inspected person, never ambiguously to the branch behind them.
        for child in toolbar.get_children():
            child.set_can_focus(False)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        heading.connect("size-allocate", cb_workspace_pair, 1000)
        heading.connect("size-allocate", self.cb_heading_size)
        heading.set_border_width(10)
        heading.get_style_context().add_class("gramps-branch-heading")
        identity = Gtk.Box(spacing=12)
        identity.pack_start(workspace_icon("view-family-symbolic", 28), False, False, 0)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.branch_title = Gtk.Label(label=_("Family tree"), xalign=0)
        self.anchor_name = ""
        self.branch_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.branch_title.get_style_context().add_class("gramps-branch-title")
        self.branch_caption = Gtk.Label(xalign=0)
        self.branch_caption.set_ellipsize(Pango.EllipsizeMode.END)
        self.branch_caption.get_style_context().add_class("gramps-caption")
        titles.pack_start(self.branch_title, False, False, 0)
        titles.pack_start(self.branch_caption, False, False, 0)
        identity.pack_start(titles, True, True, 0)
        self.controls_toggle = Gtk.ToggleButton()
        self.controls_toggle.set_image(
            Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON)
        )
        self.controls_toggle.set_always_show_image(True)
        self.controls_toggle.set_size_request(44, 44)
        self.controls_toggle.set_valign(Gtk.Align.CENTER)
        controls_title = _("Chart controls and tree comparison")
        self.controls_toggle.set_tooltip_text(controls_title)
        self.controls_toggle.get_accessible().set_name(controls_title)
        self.controls_toggle.set_no_show_all(True)
        self.controls_toggle.connect("toggled", self.cb_controls)
        identity.pack_end(self.controls_toggle, False, False, 0)
        choose = Gtk.Button(label=_("Choose person…"))
        choose.set_size_request(-1, 44)
        self.choose_anchor = choose
        choose_label = choose.get_child()
        if isinstance(choose_label, Gtk.Label):
            choose_label.set_ellipsize(Pango.EllipsizeMode.END)
        choose.set_tooltip_text(_("Choose the starting person"))
        choose.set_valign(Gtk.Align.CENTER)
        choose.connect("clicked", self.cb_choose_person)
        identity.pack_end(choose, False, False, 0)
        heading.pack_start(identity, True, True, 0)
        search = Gtk.Box(spacing=6)
        self.find_scope = Gtk.ComboBoxText()
        for key, title in (
            ("all", _("Everyone")),
            ("leads", _("Hints and reviews")),
            ("file", _("GEDCOM matches")),
            ("year", _("Name + year")),
            ("links", _("Recorded links")),
        ):
            self.find_scope.append(key, title)
        self.find_scope.set_active_id("all")
        self.find_scope.get_accessible().set_name(_("Find on this chart"))
        self.find_scope.set_tooltip_text(
            _("Narrow the search without hiding people or changing the tree.")
        )
        self.find_scope.connect("changed", self.cb_find_scope)
        self.find_scope.set_valign(Gtk.Align.CENTER)
        search_group = Gtk.Box(spacing=6)
        self.search_group = search_group
        search_group.pack_start(self.find_scope, False, False, 0)
        search_group.pack_start(search, True, True, 0)
        self.find_branch = Gtk.SearchEntry()
        self.find_branch.set_width_chars(10)
        self.find_branch.set_max_width_chars(16)
        self.find_branch.set_placeholder_text(_("Name or ID"))
        self.find_branch.get_accessible().set_name(_("Find a person on this chart"))
        self.find_branch.set_tooltip_text(
            _("Type a name or ID. Enter finds the next match. Ctrl+Shift+G goes back.")
        )
        self.find_branch.connect("changed", self.cb_find_branch)
        self.find_branch.connect("activate", self.cb_next_match)
        self.find_branch.connect("next-match", self.cb_next_match)
        self.find_branch.connect("previous-match", self.cb_next_match, -1)
        self.find_branch.set_valign(Gtk.Align.CENTER)
        search.pack_start(self.find_branch, True, True, 0)
        self.previous_match = Gtk.Button.new_from_icon_name(
            "go-previous-symbolic", Gtk.IconSize.MENU
        )
        self.next_match = Gtk.Button.new_from_icon_name(
            "go-next-symbolic", Gtk.IconSize.MENU
        )
        for button, title, step in (
            (self.previous_match, _("Previous matching person"), -1),
            (self.next_match, _("Next matching person"), 1),
        ):
            button.set_tooltip_text(title)
            button.get_accessible().set_name(title)
            button.set_valign(Gtk.Align.CENTER)
            button.set_size_request(44, 44)
            button.set_sensitive(False)
            button.connect("clicked", self.cb_next_match, step)
            search.pack_start(button, False, False, 0)
        heading.pack_start(search_group, False, False, 0)
        self.content.pack_start(heading, False, False, 0)
        self.controls = Gtk.Revealer()
        self.controls.set_transition_type(Gtk.RevealerTransitionType.NONE)
        self.controls.add(toolbar)
        self.controls.set_reveal_child(True)
        self.content.pack_start(self.controls, False, False, 0)
        notice = Gtk.Box(spacing=4)
        notice.pack_start(self.branch_file.status, True, True, 0)
        notice.pack_end(self.branch_file.clear, False, False, 0)
        self.content.pack_start(notice, False, False, 0)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroll.connect("size-allocate", self.cb_viewport_size)
        self.content.connect("destroy", self.cb_chart_destroyed)
        self.content.connect("unmap", self.cb_leave_chart)
        self.canvas = Gtk.Layout()
        self.canvas.get_style_context().add_class("gramps-family-canvas")
        self.scroll.add(self.canvas)
        for adjustment in (
            self.scroll.get_hadjustment(),
            self.scroll.get_vadjustment(),
        ):
            adjustment.connect("value-changed", self.cb_scroll_chart)
            adjustment.connect("changed", self.cb_scroll_chart)
        self.chart_stack = Gtk.Stack()
        self.chart_stack.set_homogeneous(False)
        self.chart_stack.add_named(self.scroll, "chart")
        self.text_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.text_body.set_border_width(16)
        text_scroll = Gtk.ScrolledWindow()
        self.text_scroll = text_scroll
        text_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        text_scroll.add(self.text_body)
        reading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        reading.pack_start(text_scroll, True, True, 0)
        self.list_nav = Gtk.Box(spacing=6)
        self.list_nav.set_no_show_all(True)
        self.list_nav.set_border_width(6)
        self.list_range = Gtk.Label()
        self.list_range.set_ellipsize(Pango.EllipsizeMode.END)
        self.list_nav.pack_start(self.list_range, True, True, 0)
        self.page_buttons = {}
        for step, icon, label in (
            (-1, "go-previous-symbolic", _("Previous page of relatives")),
            (1, "go-next-symbolic", _("Next page of relatives")),
        ):
            button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            button.get_accessible().set_name(label)
            button.set_tooltip_text(label)
            button.set_size_request(44, 44)
            button.connect("clicked", self.cb_list_page, step)
            self.list_nav.pack_start(button, False, False, 0)
            self.page_buttons[step] = button
            button.show()
        self.list_range.show()
        reading.pack_start(self.list_nav, False, False, 0)
        self.chart_stack.add_named(reading, "text")
        self.panes = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        self.panes.set_wide_handle(True)
        self.panes.pack1(self.chart_stack, True, True)
        self.inspector = Gtk.ScrolledWindow()
        self.inspector.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.inspector.get_style_context().add_class("gramps-branch-inspector")
        self.inspector.set_no_show_all(True)
        self.panes.pack2(self.inspector, False, True)
        self.panes.connect("size-allocate", self.cb_pane_size)
        self.content.pack_start(self.panes, True, True, 0)
        self.route_bar = Gtk.Box(spacing=8)
        self.route_bar.get_style_context().add_class("gramps-chart-route")
        self.route_bar.get_accessible().set_name(_("Navigate the displayed family"))
        self.start_button = Gtk.Button.new_from_icon_name(
            "go-home-symbolic", Gtk.IconSize.BUTTON
        )
        self.start_button.set_size_request(44, 44)
        self.start_button.set_tooltip_text(_("Find the starting person on this chart"))
        self.start_button.get_accessible().set_name(_("Find the starting person"))
        self.start_button.connect("clicked", self.cb_jump_start)
        self.route_bar.pack_start(self.start_button, False, False, 0)
        self.jump_button = Gtk.MenuButton()
        self.jump_button.set_size_request(-1, 44)
        self.jump_button.set_label(_("Jump to"))
        self.jump_button.set_image(
            Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.MENU)
        )
        self.jump_button.set_image_position(Gtk.PositionType.RIGHT)
        self.jump_button.set_always_show_image(True)
        self.jump_button.get_accessible().set_name(
            _("Jump to a generation or relative")
        )
        self.jump_button.set_tooltip_text(
            _("Move focus without changing the starting person or opening a record.")
        )
        self.jump_menu = Gtk.Menu()
        self.jump_menu.connect("show", self.cb_jump_menu)
        self.jump_button.set_popup(self.jump_menu)
        self.route_bar.pack_start(self.jump_button, False, False, 0)
        self.jump_button.set_sensitive(False)
        self.start_button.set_sensitive(False)
        self.summary = Gtk.Label(xalign=0)
        self.summary.set_ellipsize(Pango.EllipsizeMode.END)
        self.summary.set_width_chars(1)
        self.summary.get_style_context().add_class("gramps-caption")
        self.route_bar.pack_start(self.summary, True, True, 0)
        self.overview = Gtk.DrawingArea()
        self.overview.set_size_request(-1, 112)
        self.overview.set_no_show_all(True)
        self.overview.set_can_focus(True)
        self.overview.get_style_context().add_class("gramps-branch-overview")
        self.overview.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.overview.connect("button-press-event", self.cb_overview_click)
        self.overview.connect("key-press-event", self.cb_overview_key)
        self.overview.connect("draw", self.cb_overview_draw)
        self.overview.get_accessible().set_name(_("Family tree overview"))
        self.overview.get_accessible().set_description(
            _("Use arrows to pan, Home or End to focus a relative, Escape to close.")
        )
        self.overview_button = Gtk.ToggleButton()
        self.overview_button.set_image(
            Gtk.Image.new_from_icon_name("view-grid-symbolic", Gtk.IconSize.BUTTON)
        )
        self.overview_button.set_always_show_image(True)
        self.overview_button.set_size_request(44, 44)
        self.overview_button.set_sensitive(False)
        self.overview_button.connect("toggled", self.cb_overview_toggle)
        self.overview_button.get_accessible().set_name(_("Show family tree overview"))
        self.overview_button.set_tooltip_text(
            _("Click near a person to focus their card. Use the arrow keys to pan.")
        )
        self.route_bar.pack_end(self.overview_button, False, False, 0)
        overview_row = Gtk.Box()
        overview_row.pack_start(self.overview, True, True, 0)
        self.content.pack_start(overview_row, False, False, 0)
        self.content.pack_start(self.route_bar, False, False, 0)
        self.chart_sections = (
            heading,
            self.controls,
            notice,
            self.chart_stack,
            overview_row,
            self.route_bar,
        )
        return self.content

    def cb_jump_start(self, button: Gtk.Button) -> None:
        """Return to this branch's start, which may not be the Home Person."""
        self.focus_relative(self.anchor)

    def cb_jump_menu(self, menu: Gtk.Menu) -> None:
        """Offer displayed generations and the inspected person's recorded path."""
        for item in menu.get_children():
            item.destroy()
        if self.chart_database is not self.dbstate.db or not self.anchor:
            return
        for level, row in self.graph.rows.items():
            shown = [handle for handle in row if handle in self.positions]
            if not shown:
                continue
            count = len(shown)
            label = _("%(level)s · %(people)s") % {
                "level": generation_title(level),
                "people": ngettext("%d person", "%d people", count) % count,
            }
            self.add_jump(menu, label, shown[0])
        if self.selected_handle and self.selected_handle != self.anchor:
            menu.append(Gtk.SeparatorMenuItem())
            for handle in self.graph.trail(self.selected_handle):
                if handle in self.chart_names:
                    self.add_jump(menu, self.chart_names[handle], handle)
        for item in menu.get_children():
            item.show_all()

    def add_jump(self, menu: Gtk.Menu, title: str, handle: PersonHandle) -> None:
        """Bind a menu item to the displayed graph, not a mutable row number."""
        item = Gtk.MenuItem(label=title)
        caption = item.get_child()
        if isinstance(caption, Gtk.Label):
            caption.set_max_width_chars(36)
            caption.set_ellipsize(Pango.EllipsizeMode.END)
        item.get_accessible().set_name(title)
        item.set_tooltip_text(title)
        item.connect("activate", self.cb_jump_relative, self.graph, handle)
        menu.append(item)

    def cb_jump_relative(
        self, item: Gtk.MenuItem, graph: FamilyGraph, handle: PersonHandle
    ) -> None:
        """Reject an item from an earlier branch or generation limit."""
        if graph is self.graph:
            self.focus_relative(handle)

    def focus_relative(self, handle: PersonHandle | None) -> bool:
        """Move reading focus in either representation without selecting or editing."""
        if (
            handle is None
            or self.chart_database is None
            or self.chart_database is not self.dbstate.db
            or not self.chart_database.is_open()
        ):
            return False
        if handle not in self.positions:
            return False
        if self.centre_idle:
            GLib.source_remove(self.centre_idle)
            self.centre_idle = 0
        if self.match_idle:
            GLib.source_remove(self.match_idle)
            self.match_idle = 0
        self.reveal_card(handle)
        cards = self.list_cards if self.layout_mode == "list" else self.person_cards
        card = cards.get(handle)
        if card is None:
            return False
        card.grab_focus()
        return True

    def cb_card_key(self, card: Gtk.Widget, event: Gdk.EventKey) -> bool:
        """Move by connected generations without activating the focused person."""
        if event.state & Gtk.accelerator_get_default_mod_mask():
            return False
        if event.keyval in (Gdk.KEY_Home, Gdk.KEY_KP_Home):
            return self.focus_relative(self.anchor)
        if event.keyval in (Gdk.KEY_End, Gdk.KEY_KP_End) and self.graph.rows:
            farthest = self.graph.rows[min(self.graph.rows)]
            return self.focus_relative(farthest[0]) if farthest else False
        if event.keyval in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down):
            cards = self.list_cards if self.layout_mode == "list" else self.person_cards
            current = next(
                (key for key, button in cards.items() if button is card), None
            )
            if current is None:
                return False
            if event.keyval == Gdk.KEY_Page_Down:
                return self.focus_relative(self.graph.towards_anchor.get(current))
            generation = self.generations_by_handle[current]
            if generation > 0:
                return self.focus_relative(self.graph.towards_anchor.get(current))
            for parent in self.graph.rows.get(generation - 1, ()):
                if self.graph.towards_anchor.get(parent) == current:
                    return self.focus_relative(parent)
        return False

    def cb_heading_size(self, heading: Gtk.Box, allocation: Any) -> None:
        """Reflow once per allocation without waiting for redraws to go idle."""
        if allocation.width > 1 and not self.controls_idle:
            self.controls_idle = GLib.idle_add(
                self.cb_reflow_controls, heading, priority=GLib.PRIORITY_HIGH_IDLE
            )

    def cb_reflow_controls(self, heading: Gtk.Box) -> bool:
        """Keep space for the chart and its inspector even with enlarged text."""
        self.controls_idle = 0
        width = heading.get_allocated_width()
        scale = config.get("interface.workspace-text-scale")
        compact = width * 125 < 940 * scale
        stacked = width * 125 < 500 * scale
        overview_label = "" if stacked else _("Overview")
        if self.overview_button.get_label() != overview_label:
            self.overview_button.set_label(overview_label)
        self.show_branch_title(stacked)
        orientation = (
            Gtk.Orientation.VERTICAL if stacked else Gtk.Orientation.HORIZONTAL
        )
        if self.search_group.get_orientation() != orientation:
            self.search_group.set_orientation(orientation)
        self.controls_toggle.set_visible(compact)
        if self.compact_controls != compact:
            self.compact_controls = compact
            self.controls.set_reveal_child(
                not compact or self.controls_toggle.get_active()
            )
        title = _("Choose person…")
        caption = _("Choose…") if stacked else title
        if self.choose_anchor.get_label() != caption:
            self.choose_anchor.set_label(caption)
        self.choose_anchor.get_accessible().set_name(title)
        return GLib.SOURCE_REMOVE

    def show_branch_title(self, stacked: bool) -> None:
        """Give the person's name priority over the view title on narrow screens."""
        title = (
            _("Family tree · %s") % self.anchor_name
            if self.anchor_name
            else _("Family tree")
        )
        caption = self.anchor_name if stacked and self.anchor_name else title
        if self.branch_title.get_text() != caption:
            self.branch_title.set_text(caption)
        self.branch_title.set_tooltip_text(title)
        self.branch_title.get_accessible().set_name(title)

    def cb_controls(self, button: Gtk.ToggleButton) -> None:
        """Expose the complete chart toolbar on narrow windows, without animation."""
        self.controls.set_reveal_child(not self.compact_controls or button.get_active())

    def cb_leave_chart(self, widget: Gtk.Widget) -> None:
        """Discard file references and outstanding reads when leaving the view."""
        self.clear_jumps()
        self.branch_file.reset()

    def clear_jumps(self) -> None:
        """Discard displayed names and targets before changing or closing a tree."""
        self.jump_menu.popdown()
        for item in self.jump_menu.get_children():
            item.destroy()

    def cb_branch_file(self, branch: BranchFile) -> None:
        """Show the results in place, preserving the anchor and record selection."""
        self.indexed_graph = None
        if not branch.index:
            self.file_matches.clear()
            self.year_matches.clear()
        if self.chart_database is not self.dbstate.db or not self.anchor:
            return
        self.render_graph()
        if self.layout_mode == "list":
            self.render_text()
        if branch.index:
            self.find_scope.set_active_id("file")
            if self.compact_controls:
                self.controls_toggle.set_active(False)
        elif self.find_scope.get_active_id() in {"file", "year"}:
            self.find_scope.set_active_id("all")

    def cb_find_scope(self, choice: Gtk.ComboBoxText) -> None:
        """Refresh search navigation without changing the record being inspected."""
        self.cb_find_branch(self.find_branch)

    def cb_find_branch(self, entry: Gtk.SearchEntry) -> None:
        """Search only the visible generation set, without changing the branch."""
        words = entry.get_text().casefold().split()
        scope = self.find_scope.get_active_id() or ""
        eligible = {
            "leads": self.lead_handles | self.deferred_handles,
            "file": self.file_matches,
            "year": self.year_matches,
            "links": self.linked_people,
        }.get(scope)
        self.matches = []
        if words or eligible is not None:
            self.matches = [
                handle
                for handle, text in self.branch_index.items()
                if (eligible is None or handle in eligible)
                and all(word in text for word in words)
            ]
        self.previous_match.set_sensitive(bool(self.matches))
        self.next_match.set_sensitive(bool(self.matches))
        self.overview.queue_draw()
        self.update_branch_caption()

    def mark_selection(self, previous: PersonHandle | None) -> None:
        """Keep the search position in sync with card and list selection."""
        super().mark_selection(previous)
        self.highlight_trail(previous)
        self.update_branch_caption()

    def highlight_trail(self, previous: PersonHandle | None = None) -> None:
        """Distinguish the route to the inspected person from other recorded links."""
        for handle in self.graph.trail(previous):
            if handle in self.person_cards:
                self.person_cards[handle].get_style_context().remove_class(
                    "gramps-tree-trail"
                )
        route = self.graph.trail(self.selected_handle)
        for handle in route[1:-1]:
            if handle in self.person_cards:
                self.person_cards[handle].get_style_context().add_class(
                    "gramps-tree-trail"
                )
        names = [
            self.chart_names[handle] for handle in route if handle in self.chart_names
        ]
        if len(names) > 1:
            text = _("Family path: %s") % " → ".join(names)
        else:
            count = len(self.positions)
            text = (
                ngettext("%d person", "%d people", count) % count
                + " · "
                + _("Dashed lines: other or unspecified parent relationships")
            )
        self.summary.set_text(text)
        self.summary.set_tooltip_text(text)
        self.summary.get_accessible().set_name(text)
        self.canvas.queue_draw()
        self.overview.queue_draw()

    def update_branch_caption(self) -> None:
        """Report the selection relative to this chart, not a provider search."""
        if self.selected_handle is not None and self.selected_handle in self.matches:
            caption = _("Match %(number)d of %(total)d on this chart") % {
                "number": self.matches.index(self.selected_handle) + 1,
                "total": len(self.matches),
            }
        elif (
            self.find_scope.get_active_id() in {"file", "year"}
            and not self.branch_file.index
        ):
            caption = _("Choose Compare tree to find names in a GEDCOM file.")
        elif (
            self.find_branch.get_text().strip()
            or self.find_scope.get_active_id() != "all"
        ):
            count = len(self.matches)
            caption = (
                ngettext("%d match on this chart", "%d matches on this chart", count)
                % count
            )
        elif self.anchor:
            caption = (
                ngettext(
                    "%d ancestor level available",
                    "%d ancestor levels available",
                    self.available_depth,
                )
                % self.available_depth
            )
        else:
            caption = _("Choose a starting person to explore a branch.")
        self.branch_caption.set_text(caption)
        self.branch_caption.set_tooltip_text(caption)
        self.find_branch.get_accessible().set_description(caption)

    def cb_next_match(self, control: Gtk.Widget, step: int = 1) -> None:
        """Move in either direction without replacing the starting person."""
        if not self.matches or self.chart_database is not self.dbstate.db:
            return
        index = 0 if step > 0 else -1
        if self.selected_handle is not None and self.selected_handle in self.matches:
            index = self.matches.index(self.selected_handle) + step
        handle = self.matches[index % len(self.matches)]
        if handle not in self.positions:
            return
        scope = self.find_scope.get_active_id()
        if scope in {"file", "year"}:
            self.inspector_tab = "records"
        elif scope == "leads":
            self.inspector_tab = "leads"
        self.cb_person_link(None, handle)
        if self.layout_mode == "list":
            self.focus_relative(handle)
        else:
            self.reveal_card(handle)
            self.queue_match_reveal()

    def queue_match_reveal(self) -> None:
        """Wait for inspector and zoom allocation before scrolling to a search hit."""
        if (
            self.matches
            and self.selected_handle in self.matches
            and not self.match_idle
        ):
            self.match_idle = GLib.idle_add(
                self.cb_reveal_match, priority=GLib.PRIORITY_LOW
            )

    def cb_reveal_match(self) -> bool:
        """Keep the selected hit visible without navigating away from the root."""
        self.match_idle = 0
        if (
            self.chart_database is self.dbstate.db
            and self.selected_handle in self.matches
        ):
            self.reveal_card(self.selected_handle)
        return False

    def cb_home(self, item: Gtk.MenuItem) -> None:
        """Return to the saved reference person without editing the tree."""
        database = self.dbstate.db
        home = (
            database.get_default_person() if database and database.is_open() else None
        )
        if isinstance(home, Person):
            self.change_active(home.handle)
        else:
            self.branch_caption.set_text(_("Set a Home Person to use this shortcut."))

    def goto_handle(self, handle: PersonHandle | None = None) -> None:
        """Refresh from native records after navigation, edits or tree changes."""
        if self.content is None:
            return
        database = self.dbstate.db
        home = (
            database.get_default_person() if database and database.is_open() else None
        )
        self.home_person = home if isinstance(home, Person) else None
        if not handle and self.home_person:
            handle = self.home_person.handle
        self.roles.clear()
        person = read_record(database, "Person", handle)
        new_branch = self.chart_database is not self.dbstate.db or self.anchor != handle
        if new_branch or person is None:
            with self.branch_file.handler_block(self.branch_file_signal):
                self.branch_file.reset()
            self.find_scope.set_active_id("all")
        self.branch_file.set_sensitive(person is not None)
        if self.chart_database is not self.dbstate.db or person is None:
            self.name_drafts.clear()
            self.branch_index.clear()
            self.find_branch.set_text("")
        if new_branch or person is None:
            self.selected_handle = None
            self.list_start = 0
            self.overview_button.set_active(False)
        self.chart_database = self.dbstate.db
        self.clear_jumps()
        self.anchor = person.handle if person else None
        self.jump_button.set_sensitive(self.anchor is not None)
        self.start_button.set_sensitive(self.anchor is not None)
        self.anchor_name = name_displayer.display(person) if person else ""
        self.show_branch_title(
            self.search_group.get_orientation() == Gtk.Orientation.VERTICAL
        )
        self.graph = family_graph(database, handle, 0) if handle else FamilyGraph()
        self.available_depth = -min(self.graph.rows, default=0)
        if self.levels and self.levels < self.available_depth:
            self.graph.rows = {
                level: row
                for level, row in self.graph.rows.items()
                if level >= -self.levels
            }
        with self.generations.handler_block(self.generations_signal):
            self.generations.remove_all()
            self.generations.append("0", _("All ancestor levels"))
            for level in range(1, self.available_depth + 1):
                self.generations.append(str(level), _("Ancestor levels: %d") % level)
            if self.levels > self.available_depth:
                self.generations.append(
                    str(self.levels), _("Ancestor levels: %d") % self.levels
                )
            self.generations.set_active_id(str(self.levels))
        if not any(self.selected_handle in row for row in self.graph.rows.values()):
            self.selected_handle = None
        self.read_chart_leads()
        self.render_graph()
        self.queue_fit()
        if self.layout_mode == "list":
            self.render_text()
        else:
            self.list_cards.clear()
            for child in self.text_body.get_children():
                child.destroy()
        self.render_inspector()
        if new_branch:
            self.queue_anchor()
        self.dirty = False

    def relationship_label(self, person: Person, generation: int) -> str:
        """Describe the reference relationship once per branch, not per zoom."""
        handle = person.handle
        if handle in self.roles:
            return self.roles[handle]
        reference = self.home_person or read_record(
            self.dbstate.db, "Person", self.anchor
        )
        if reference and reference.handle == handle:
            role = _("You · Home Person") if self.home_person else _("Starting person")
        elif reference and reference.handle != self.anchor:
            role = self.relationships.get_one_relationship(
                self.dbstate.db, reference, person
            ) or _("Relationship to Home Person unknown")
        else:
            role = {
                1: _("Child"),
                0: _("Partner"),
                -1: _("Parent"),
                -2: _("Grandparent"),
                -3: _("Great-grandparent"),
            }.get(generation, _("Ancestor · %d generations") % -generation)
            qualifier = self.graph.qualifiers.get(handle)
            if qualifier:
                role = _("%(role)s · via %(link)s") % {"role": role, "link": qualifier}
            elif (
                reference
                and handle in self.graph.parent_sides
                and person.get_gender() in (Person.MALE, Person.FEMALE)
            ):
                role = (
                    self.relationships.get_single_relationship_string(
                        -generation,
                        0,
                        reference.get_gender(),
                        person.get_gender(),
                        self.graph.ancestry_path(handle),
                        "",
                    )
                    or role
                )
        self.roles[handle] = role
        return role

    def pending_labels(self, person: Person) -> list[str]:
        """Distinguish file name matches from account hints and local reminders."""
        labels = sorted(self.lead_labels.get(person.handle, set()))
        if person.handle in self.deferred_handles:
            labels.append(_("Deferred record review"))
        if person.handle in getattr(self, "file_matches", ()):
            labels.append(
                _("GEDCOM name match · shared year")
                if person.handle in self.year_matches
                else _("GEDCOM name match")
            )
        return labels

    @staticmethod
    def link_labels(person: Person) -> list[str]:
        """Report recorded links without implying that they are suggestions."""
        labels = []
        if get_fsftid(person):
            labels.append(_("FamilySearch linked"))
        if person.get_url_list():
            count = len(person.get_url_list())
            labels.append(ngettext("%d web link", "%d web links", count) % count)
        return labels

    def research_labels(self, person: Person) -> list[str]:
        """Keep the list and the chart in the same reading order."""
        return self.pending_labels(person) + self.link_labels(person)

    def render_text(self) -> None:
        """Keep all generations reachable without constructing an unbounded GTK list."""
        for child in self.text_body.get_children():
            child.destroy()
        self.list_cards = {}
        total = len(self.reading_order)
        if self.list_start >= total:
            self.list_start = 0
        stop = min(total, self.list_start + LIST_PAGE_SIZE)
        self.list_nav.set_visible(total > LIST_PAGE_SIZE)
        self.page_buttons[-1].set_sensitive(self.list_start > 0)
        self.page_buttons[1].set_sensitive(stop < total)
        interval = _("People %(first)d–%(last)d of %(total)d") % {
            "first": min(total, self.list_start + 1),
            "last": stop,
            "total": total,
        }
        self.list_range.set_text(interval)
        self.list_range.set_tooltip_text(interval)
        rows: dict[int, list[PersonHandle]] = {}
        for handle in self.reading_order[self.list_start : stop]:
            rows.setdefault(self.generations_by_handle[handle], []).append(handle)
        incoming: dict[PersonHandle, list[tuple[PersonHandle, str]]] = {}
        for source, target, relation in self.graph.edges:
            if source != target and source in self.positions:
                incoming.setdefault(target, []).append((source, relation))
        for generation, handles in rows.items():
            title = generation_title(generation)
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            group.get_style_context().add_class("gramps-person-card")
            group.pack_start(self.text(title, "gramps-person-section"), False, False, 0)
            for handle in handles:
                person = read_record(self.dbstate.db, "Person", handle)
                if person is None:
                    continue
                link = Gtk.Button(
                    label=" · ".join(
                        [
                            name_displayer.display(person),
                            self.relationship_label(person, generation),
                            *self.research_labels(person),
                        ]
                    )
                )
                self.list_cards[handle] = link
                if self.selected_handle == handle:
                    link.get_style_context().add_class("gramps-tree-selected")
                caption = link.get_child()
                if isinstance(caption, Gtk.Label):
                    caption.set_line_wrap(True)
                    caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                    caption.set_xalign(0)
                link.set_size_request(-1, 44)
                link.connect("clicked", self.cb_person_link, handle)
                link.connect("key-press-event", self.cb_card_key)
                group.pack_start(link, False, False, 0)
                group.pack_start(
                    self.text(person_lifespan(self.dbstate.db, person)), False, False, 0
                )
                for source, relation in incoming.get(handle, []):
                    relative = read_record(self.dbstate.db, "Person", source)
                    if relative:
                        group.pack_start(
                            self.text(
                                _("%(relative)s → %(person)s · %(relationship)s")
                                % {
                                    "relative": name_displayer.display(relative),
                                    "person": name_displayer.display(person),
                                    "relationship": relation,
                                }
                            ),
                            False,
                            False,
                            0,
                        )
                for family_handle in self.union_index.get(handle, []):
                    family = read_record(self.dbstate.db, "Family", family_handle)
                    if family:
                        group.pack_start(
                            self.text(
                                " · ".join(
                                    filter(
                                        None, family_union_text(self.dbstate.db, family)
                                    )
                                )
                            ),
                            False,
                            False,
                            0,
                        )
            self.text_body.pack_start(group, False, False, 0)
        if not self.graph.rows:
            self.text_body.pack_start(
                self.text(_("Choose a person to explore their family.")),
                False,
                False,
                0,
            )
        self.text_body.show_all()

    def cb_list_page(self, button: Gtk.Button, step: int) -> None:
        """Start the adjacent list page without changing the inspector."""
        start = self.list_start + step * LIST_PAGE_SIZE
        if self.layout_mode == "list" and 0 <= start < len(self.reading_order):
            self.focus_relative(self.reading_order[start])

    def show_list_page(self, handle: PersonHandle | None) -> None:
        """Restore the appropriate page after a search, jump or orientation change."""
        if handle is not None and handle in self.positions:
            index = self.reading_order.index(handle)
            self.list_start = index - index % LIST_PAGE_SIZE
        self.render_text()
        self.text_scroll.get_vadjustment().set_value(0)

    def cb_layout(self, choice: Gtk.ComboBoxText) -> None:
        """Switch layouts without changing the branch or inspected record."""
        self.layout_mode = choice.get_active_id() or "horizontal"
        self.update_overview()
        if self.layout_mode == "list":
            self.show_list_page(self.selected_handle)
            self.chart_stack.set_visible_child_name("text")
        else:
            self.chart_stack.set_visible_child_name("chart")
            self.render_graph()
            self.queue_fit()
            self.queue_anchor()

    def queue_anchor(self, target: PersonHandle | None = None) -> None:
        """Reveal the reading position after navigation, zoom or reorientation."""
        self.centre_target = target
        if not self.centre_idle:
            self.centre_idle = GLib.idle_add(self.cb_reveal_anchor)

    def cb_reveal_anchor(self) -> bool:
        """Scroll to the anchor once GTK has measured the new canvas."""
        self.centre_idle = 0
        target, self.centre_target = self.centre_target, None
        if self.chart_database is self.dbstate.db:
            self.reveal_card(target or self.selected_handle or self.anchor)
        return False

    def reveal_card(self, handle: PersonHandle | None) -> None:
        """Bring the whole card into view, preserving the chosen zoom."""
        rect = self.positions.get(handle) if handle is not None else None
        if not rect:
            return
        if self.layout_mode == "list":
            if handle not in self.list_cards:
                self.show_list_page(handle)
            return
        left, top, width, height = rect
        self.pan_to(left + width / 2, top + height / 2)
        if self.surface.cells:
            self.populate_viewport(handle)

    def viewport(self) -> tuple[int, int, int, int]:
        """Read the visible rectangle in logical tree coordinates."""
        horizontal = self.scroll.get_hadjustment()
        vertical = self.scroll.get_vadjustment()
        width, height = self.surface.size
        page_width = round(horizontal.get_page_size())
        page_height = round(vertical.get_page_size())
        left = BranchSurface.offset(
            horizontal.get_value(), page_width, width, self.surface.width
        )
        top = BranchSurface.offset(
            vertical.get_value(), page_height, height, self.surface.height
        )
        return left, top, page_width, page_height

    def pan_to(self, centre_x: float, centre_y: float) -> None:
        """Move the reading window without changing the selected or active person."""
        width, height = self.surface.size
        for adjustment, centre, native, logical in (
            (self.scroll.get_hadjustment(), centre_x, width, self.surface.width),
            (self.scroll.get_vadjustment(), centre_y, height, self.surface.height),
        ):
            page = adjustment.get_page_size()
            if page > 0:
                adjustment.set_value(
                    BranchSurface.offset(centre - page / 2, page, logical, native)
                )

    def cb_scroll_chart(self, adjustment: Gtk.Adjustment) -> None:
        """Coalesce scrollbar and allocation changes outside GTK size negotiation."""
        if self.surface.cells and not self.viewport_idle:
            self.viewport_idle = GLib.idle_add(
                self.cb_refresh_viewport, priority=GLib.PRIORITY_HIGH_IDLE
            )
        if self.overview.get_visible():
            self.overview.queue_draw()

    def cb_refresh_viewport(self) -> bool:
        """Only read records for the current open tree and current chart."""
        self.viewport_idle = 0
        if (
            self.layout_mode != "list"
            and self.surface.cells
            and self.viewport() != self.populated_viewport
        ):
            self.populate_viewport()
        return GLib.SOURCE_REMOVE

    def update_overview(self) -> None:
        """Keep the overview out of the tab order when there is no chart."""
        available = bool(self.positions) and self.layout_mode != "list"
        self.overview_button.set_sensitive(available)
        self.overview.set_visible(available and self.overview_button.get_active())
        self.overview.queue_draw()

    def cb_overview_toggle(self, button: Gtk.ToggleButton) -> None:
        """Provide the same overview for a keyboard or pointer user."""
        self.update_overview()
        if self.overview.get_visible():
            self.overview.grab_focus()

    def overview_bounds(self) -> tuple[float, float, float, float]:
        """Use independent scales so deep and wide branches remain navigable."""
        width = max(1, self.overview.get_allocated_width() - 28)
        height = max(1, self.overview.get_allocated_height() - 28)
        return 14, 14, width / self.surface.width, height / self.surface.height

    def nearest_person(
        self, centre_x: float, centre_y: float, scale_x: float = 1, scale_y: float = 1
    ) -> PersonHandle | None:
        """Find a real card in chart or overview space, even across empty lanes."""

        def distance(handle: PersonHandle) -> float:
            """Compare squared distances to avoid rounding near a card boundary."""
            left, top, width, height = self.positions[handle]
            across = (left + width / 2) * scale_x - centre_x
            down = (top + height / 2) * scale_y - centre_y
            return across * across + down * down

        return min(self.positions, key=distance, default=None)

    def cb_overview_click(self, area: Gtk.DrawingArea, event: Gdk.EventButton) -> bool:
        """Focus the nearest person without opening a record or changing the root."""
        if event.button != 1 or not self.positions:
            return False
        left, top, scale_x, scale_y = self.overview_bounds()
        return self.focus_relative(
            self.nearest_person(event.x - left, event.y - top, scale_x, scale_y)
        )

    def cb_overview_key(self, area: Gtk.DrawingArea, event: Gdk.EventKey) -> bool:
        """Pan half a viewport at a time, or return to the toggle with Escape."""
        if event.state & Gtk.accelerator_get_default_mod_mask():
            return False
        if event.keyval == Gdk.KEY_Escape:
            self.overview_button.set_active(False)
            self.overview_button.grab_focus()
            return True
        directions = {
            Gdk.KEY_Left: (-1, 0),
            Gdk.KEY_Right: (1, 0),
            Gdk.KEY_Up: (0, -1),
            Gdk.KEY_Down: (0, 1),
        }
        if event.keyval not in directions:
            return self.cb_card_key(area, event)
        across, down = directions[event.keyval]
        left, top, width, height = self.viewport()
        self.pan_to(left + (1 + across) * width / 2, top + (1 + down) * height / 2)
        return True

    def cb_overview_draw(self, area: Gtk.DrawingArea, context: Any) -> bool:
        """Show actual people, search hits, selected route and reading window."""
        if not self.positions:
            return False
        style = area.get_style_context()
        colour = style.get_color(Gtk.StateFlags.NORMAL)
        accent = self.overview_button.get_style_context().get_color(
            Gtk.StateFlags.NORMAL
        )
        left, top, scale_x, scale_y = self.overview_bounds()
        context.save()
        context.translate(left, top)
        centres = {
            handle: ((start + width / 2) * scale_x, (upper + height / 2) * scale_y)
            for handle, (start, upper, width, height) in self.positions.items()
        }
        context.set_source_rgba(colour.red, colour.green, colour.blue, 0.45)
        context.set_line_width(1)
        for relative, child in self.graph.towards_anchor.items():
            if relative in centres and child in centres:
                context.move_to(*centres[relative])
                context.line_to(*centres[child])
        context.stroke()
        context.set_source_rgb(colour.red, colour.green, colour.blue)
        for centre_x, centre_y in centres.values():
            context.rectangle(centre_x - 2, centre_y - 1.5, 4, 3)
        context.fill()
        context.set_source_rgb(accent.red, accent.green, accent.blue)
        context.set_line_width(2)
        for handle in self.matches:
            if handle in centres:
                context.new_sub_path()
                context.arc(*centres[handle], 5, 0, 2 * pi)
        context.stroke()
        for handle in self.graph.trail(self.selected_handle or self.anchor):
            if handle in centres:
                context.line_to(*centres[handle])
        context.stroke()
        marker = self.selected_handle or self.anchor
        if marker is not None and marker in centres:
            context.arc(*centres[marker], 5, 0, 2 * pi)
            context.fill()
        start, upper, width, height = self.viewport()
        context.rectangle(
            start * scale_x,
            upper * scale_y,
            max(4, min(width, self.surface.width) * scale_x),
            max(4, min(height, self.surface.height) * scale_y),
        )
        context.set_source_rgba(colour.red, colour.green, colour.blue, 0.14)
        context.fill_preserve()
        context.set_source_rgb(colour.red, colour.green, colour.blue)
        context.stroke()
        context.restore()
        if area.has_visible_focus():
            Gtk.render_focus(
                style,
                context,
                2,
                2,
                area.get_allocated_width() - 4,
                area.get_allocated_height() - 4,
            )
        return False

    def index_branch(self) -> None:
        """Read searchable names and links once per branch or file snapshot."""
        if self.indexed_graph is not self.graph:
            self.branch_index.clear()
            self.chart_names.clear()
            self.file_matches.clear()
            self.year_matches.clear()
            self.linked_people.clear()
            self.generations_by_handle.clear()
            self.union_index.clear()
            for family, partners in self.graph.unions.items():
                for partner in partners:
                    self.union_index.setdefault(partner, []).append(family)
            for generation, row in self.graph.rows.items():
                for handle in row:
                    person = read_record(self.dbstate.db, "Person", handle)
                    if person is None:
                        continue
                    self.generations_by_handle[handle] = generation
                    if get_fsftid(person) or person.get_url_list():
                        self.linked_people.add(handle)
                    if self.branch_file.index:
                        names = record_names(person)
                        if self.branch_file.index.matches(names):
                            self.file_matches.add(handle)
                            try:
                                dates = vital_dates(self.dbstate.db, person)
                            except HandleError:
                                dates = ()
                            if self.branch_file.index.shares_year(names, dates):
                                self.year_matches.add(handle)
                    identifier = person.get_gramps_id() or ""
                    self.chart_names[handle] = name_displayer.display(person)
                    self.branch_index[handle] = (
                        f"{self.chart_names[handle]} {identifier}".casefold()
                    )
            self.reading_order = list(self.generations_by_handle)
            self.indexed_graph = self.graph
        if self.branch_file.index:
            count = len(self.file_matches)
            self.branch_file.status.set_text(
                ngettext(
                    "%d GEDCOM name match · Review in Records",
                    "%d GEDCOM name matches · Review in Records",
                    count,
                )
                % count
                if count
                else _("No exact names found in eligible GEDCOM records.")
            )
        self.cb_find_branch(self.find_branch)

    def measure_slot(self, width: int) -> int:
        """Measure one full card at the active theme, text size and detail level."""
        button = Gtk.Button()
        button.get_style_context().add_class("gramps-tree-card")
        button.get_style_context().add_class("gramps-tree-selected")
        button.get_style_context().add_provider(
            self.card_style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        button.add(body)
        badges = max(
            len(self.lead_labels.get(handle, ()))
            + int(handle in self.deferred_handles)
            + int(handle in self.file_matches)
            + 2 * int(handle in self.linked_people)
            for handle in self.reading_order
        )
        styles = ["gramps-tree-role", "gramps-person-section"]
        if self.zoom >= 0.7:
            styles.append("")
        if self.zoom >= 1.0:
            styles.extend(["gramps-caption"] * 2)
        styles.extend(["gramps-tree-evidence"] * (badges + int(self.zoom >= 0.8)))
        for style in styles:
            label = self.text(_("Name"), style)
            label.set_single_line_mode(True)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            if style == "gramps-tree-evidence":
                label.get_style_context().add_class("gramps-tree-lead")
            body.pack_start(label, False, False, 0)
        self.canvas.put(button, 0, 0)
        button.show_all()
        height = button.get_preferred_height_for_width(width)[1]
        button.destroy()
        return max(height, 44)

    def mount_card(self, handle: PersonHandle, width: int) -> Gtk.Button | None:
        """Materialise one card from the current database, never from cached records."""
        person = read_record(self.dbstate.db, "Person", handle)
        if person is None:
            return None
        card = self.person_card(
            person, width, self.generations_by_handle[handle], self.card_style
        )
        self.canvas.put(card, 0, 0)
        card.show_all()
        self.person_cards[handle] = card
        return card

    def render_graph(self) -> None:
        """Lay out every recorded generation, measuring only nearby cards on large trees."""
        self.preserve_card_focus()
        self.update_zoom_controls()
        self.surface = BranchSurface()
        self.origin = (0, 0)
        self.populated_viewport = None
        for child in self.canvas.get_children():
            child.destroy()
        self.positions.clear()
        self.person_cards.clear()
        self.union_labels.clear()
        self.index_branch()
        if not self.reading_order:
            message = _("Choose a person to explore their family.")
            self.summary.set_text(message)
            self.summary.set_tooltip_text(message)
            self.summary.get_accessible().set_name(message)
            self.canvas.set_size(1, 1)
            self.update_overview()
            self.queue_card_focus_restore()
            return
        text_scale = config.get("interface.workspace-text-scale") / 125
        card_width = int(270 * self.zoom * text_scale)
        gap = max(40, int(84 * self.zoom * text_scale))
        row_gap = max(20, int(42 * self.zoom * text_scale))
        margin = 20
        zoom_percent = round(self.zoom * 100)
        self.card_style = Gtk.CssProvider()
        self.card_style.load_from_data(
            ("button { font-size: %d%%; }" % zoom_percent).encode("utf-8")
        )
        self.union_style = Gtk.CssProvider()
        self.union_style.load_from_data(
            ("label { font-size: %d%%; }" % zoom_percent).encode("utf-8")
        )
        lines = Gtk.DrawingArea()
        lines.set_has_window(False)
        lines.connect("draw", self.cb_draw_links)
        self.canvas.put(lines, 0, 0)
        virtual = len(self.reading_order) > LIST_PAGE_SIZE
        heights: dict[PersonHandle, int] = {}
        if virtual:
            row_height = self.measure_slot(card_width)
        else:
            for handle in self.reading_order:
                card = self.mount_card(handle, card_width)
                if card is not None:
                    card_width = max(card_width, card.get_preferred_width()[0])
            heights = {
                handle: max(44, card.get_preferred_height_for_width(card_width)[1])
                for handle, card in self.person_cards.items()
            }
            row_height = max(heights.values(), default=44)
        step_x, step_y = card_width + gap, row_height + row_gap
        points = chart_positions(self.graph.rows, self.layout_mode, step_x, step_y)
        xs, ys = zip(*(points[handle] for handle in self.reading_order))
        left, top = min(xs), min(ys)
        natural_width = max(xs) - left + card_width + 2 * margin
        natural_height = max(ys) - top + row_height + 2 * margin
        self.fit_extent = (natural_width, natural_height)
        width = max(natural_width, self.scroll.get_allocated_width())
        height = max(natural_height, self.scroll.get_allocated_height())
        self.surface = BranchSurface(width, height, step_x, step_y)
        virtual = virtual or self.surface.size != (width, height)
        self.canvas.set_size(*self.surface.size)
        lines.set_size_request(*self.surface.size)
        for handle in self.reading_order:
            column, row = points[handle]
            card_height = heights.get(handle, row_height)
            column += (width - natural_width) // 2 + margin - left
            row += (
                (height - natural_height + row_height - card_height) // 2 + margin - top
            )
            self.positions[handle] = (column, row, card_width, card_height)
            if virtual:
                self.surface.add(handle, column, row)
        self.populate_viewport(
            self.focus_restore_handle or self.selected_handle or self.anchor
        )
        self.canvas.show_all()
        self.update_overview()
        self.highlight_trail()
        self.queue_card_focus_restore()
        with self.zoom_choice.handler_block(self.zoom_choice_signal):
            self.zoom_choice.set_active(-1)
            if self.zoom_label is not None:
                self.zoom_label.set_text("%d%%" % round(self.zoom * 100))

    def populate_viewport(self, target: PersonHandle | None = None) -> None:
        """Recycle native buttons, retaining keyboard focus and the complete search index."""
        if (
            self.chart_database is None
            or self.chart_database is not self.dbstate.db
            or not self.chart_database.is_open()
            or not self.positions
        ):
            return
        left, top, width, height = self.viewport()
        self.populated_viewport = (left, top, width, height)
        origin_x = left - round(self.scroll.get_hadjustment().get_value())
        origin_y = top - round(self.scroll.get_vadjustment().get_value())
        self.origin = origin_x, origin_y
        if self.surface.cells:
            shown = self.surface.nearby(left, top, width, height)
            if target is not None and target in self.positions:
                shown.add(target)
            for handle in self.person_cards.keys() - shown:
                if self.person_cards[handle].is_focus():
                    shown.add(handle)
                else:
                    self.person_cards.pop(handle).destroy()
        else:
            shown = set(self.person_cards)
        trail = set(self.graph.trail(self.selected_handle)[1:-1])
        for handle in sorted(shown, key=self.positions.__getitem__):
            column, row, card_width, slot = self.positions[handle]
            card = self.person_cards.get(handle)
            if card is None:
                card = self.mount_card(handle, card_width)
                if card is None:
                    continue
                if handle in trail:
                    card.get_style_context().add_class("gramps-tree-trail")
            card_height = max(44, card.get_preferred_height_for_width(card_width)[1])
            card.set_size_request(card_width, card_height)
            self.canvas.move(
                card, column - origin_x, row - origin_y + (slot - card_height) // 2
            )
        self.place_union_labels(shown)
        self.canvas.queue_draw()

    def place_union_labels(self, shown: set[PersonHandle]) -> None:
        """Retain real family labels between adjacent cards in vertical layouts."""
        if self.layout_mode not in {"vertical", "down"}:
            return
        families = {
            family for handle in shown for family in self.union_index.get(handle, ())
        }
        for family_handle in self.union_labels.keys() - families:
            for label in self.union_labels.pop(family_handle):
                label.destroy()
        origin_x, origin_y = self.origin
        for family_handle in families:
            first, second = self.graph.unions[family_handle]
            if first not in self.positions or second not in self.positions:
                continue
            left, right = sorted((self.positions[first], self.positions[second]))
            if right[0] - left[0] != self.surface.column:
                continue
            start = left[0] + left[2] - origin_x
            centre_y = left[1] + left[3] // 2 - origin_y
            if family_handle not in self.union_labels:
                family = read_record(self.dbstate.db, "Family", family_handle)
                if family is None:
                    continue
                relationship, details = family_union_text(self.dbstate.db, family)
                labels = []
                for text in (relationship, details):
                    label = Gtk.Label(label=text)
                    label.get_style_context().add_class("gramps-union-label")
                    label.get_style_context().add_provider(
                        self.union_style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
                    )
                    label.set_width_chars(1)
                    label.set_ellipsize(Pango.EllipsizeMode.END)
                    label.set_size_request(self.surface.column - left[2], -1)
                    label.set_tooltip_text("\n".join((relationship, details)))
                    self.canvas.put(label, start, centre_y)
                    label.show()
                    labels.append(label)
                self.union_labels[family_handle] = labels
            for label, offset in zip(self.union_labels[family_handle], (-23, 4)):
                self.canvas.move(label, start, centre_y + offset)

    def preserve_card_focus(self) -> None:
        """Remember a focused person card without taking focus from other controls."""
        if self.focus_restore_handle is not None or self.content is None:
            return
        window = self.content.get_toplevel()
        if not isinstance(window, Gtk.Window):
            return
        focused = window.get_focus()
        if focused is None:
            return
        for handle, card in self.person_cards.items():
            if focused is card or card.is_ancestor(focused):
                self.focus_restore_handle = handle
                self.focus_restore_database = self.dbstate.db
                return

    def queue_card_focus_restore(self) -> None:
        """Restore the remembered card after its replacement has been allocated."""
        if self.focus_restore_handle is None:
            return
        if self.focus_restore_idle:
            GLib.source_remove(self.focus_restore_idle)
        self.focus_restore_idle = GLib.idle_add(self.cb_restore_card_focus)

    def cb_restore_card_focus(self) -> bool:
        """Focus the same card or a stable chart control without activation."""
        self.focus_restore_idle = 0
        handle, database = self.focus_restore_handle, self.focus_restore_database
        self.focus_restore_handle = None
        self.focus_restore_database = None
        if (
            handle is None
            or database is not self.dbstate.db
            or not database.is_open()
            or self.content is None
        ):
            return False
        if not self.focus_relative(handle):
            self.zoom_choice.grab_focus()
        return False

    def person_card(
        self,
        person: Person,
        width: int,
        generation: int = 0,
        scale_provider: Gtk.CssProvider | None = None,
    ) -> Gtk.Button:
        """Create a keyboard-reachable record card using native name/date preferences."""
        card = Gtk.Button()
        card.get_style_context().add_class("gramps-tree-card")
        if person.handle == self.anchor:
            card.get_style_context().add_class("gramps-tree-root")
        if scale_provider is None:
            scale_provider = Gtk.CssProvider()
            scale_provider.load_from_data(
                ("button { font-size: %d%%; }" % round(self.zoom * 100)).encode("utf-8")
            )
        card.get_style_context().add_provider(
            scale_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        if person.handle == self.selected_handle:
            card.get_style_context().add_class("gramps-tree-selected")
        body = Gtk.Box(spacing=10)
        body.pack_start(
            person_avatar(
                person,
                int(
                    (44 if generation >= -1 else 28)
                    * self.zoom
                    * config.get("interface.workspace-text-scale")
                    / 125
                ),
                self.dbstate.db,
                portrait=True,
            ),
            False,
            False,
            0,
        )
        detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        role = self.relationship_label(person, generation)
        detail.pack_start(self.text(role, "gramps-tree-role"), False, False, 0)
        name = Gtk.Label(label=name_displayer.display(person), xalign=0)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_max_width_chars(20)
        name.get_style_context().add_class("gramps-person-section")
        detail.pack_start(name, False, False, 0)
        life = self.text(person_lifespan(self.dbstate.db, person, compact=True))
        life.set_max_width_chars(25)
        if self.zoom >= 0.7:
            detail.pack_start(life, False, False, 0)
        for label, ref in (
            (_("Birth"), person.get_birth_ref()),
            (_("Death"), person.get_death_ref()),
        ):
            if self.zoom < 1.2 and (self.zoom < 1 or generation < -1):
                break
            event = read_record(self.dbstate.db, "Event", ref.ref) if ref else None
            if event:
                place = place_displayer.display_event(self.dbstate.db, event)
                if place:
                    place_label = self.text("%s · %s" % (label, place))
                    place_label.get_style_context().add_class("gramps-caption")
                    place_label.set_max_width_chars(24)
                    detail.pack_start(place_label, False, False, 0)
        pending = self.pending_labels(person)
        labels = pending + self.link_labels(person)
        for index, label in enumerate(labels):
            evidence = self.text(label, "gramps-tree-evidence")
            if index < len(pending):
                evidence.get_style_context().add_class("gramps-tree-lead")
            detail.pack_start(evidence, False, False, 0)
        if self.zoom >= 1.2 or (self.zoom >= 0.8 and generation >= -1):
            _events, _citations, sources = person_evidence(self.dbstate.db, person)
            evidence = self.text(
                ngettext("%d source", "%d sources", len(sources)) % len(sources),
                "gramps-tree-evidence",
            )
            evidence.set_halign(Gtk.Align.START)
            detail.pack_start(evidence, False, False, 0)
        descriptions = []
        for child in detail.get_children():
            if not isinstance(child, Gtk.Label):
                continue
            descriptions.append(child.get_text())
            child.set_selectable(False)
            child.set_single_line_mode(True)
            child.set_ellipsize(Pango.EllipsizeMode.END)
        body.pack_start(detail, True, True, 0)
        card.add(body)
        card.set_tooltip_text(
            name_displayer.display(person)
            + "\n"
            + person_lifespan(self.dbstate.db, person)
            + "\n"
            + " · ".join([role, *labels])
        )
        card.get_accessible().set_name(" · ".join(descriptions))
        card.connect("clicked", self.cb_person_link, person.handle)
        card.connect("key-press-event", self.cb_card_key)
        return card

    def cb_draw_links(self, area: Gtk.DrawingArea, context: Any) -> bool:
        """Draw theme-aware connectors without inventing missing relatives."""
        colour = self.canvas.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        origin_x, origin_y = self.origin
        context.save()
        context.translate(-origin_x, -origin_y)
        left, top, right, bottom = context.clip_extents()
        context.set_source_rgba(colour.red, colour.green, colour.blue, 0.12)
        for column in range(int(left) // 22 * 22, int(right) + 1, 22):
            for row in range(int(top) // 22 * 22, int(bottom) + 1, 22):
                context.rectangle(column, row, 1.4, 1.4)
        context.fill()
        context.set_source_rgba(colour.red, colour.green, colour.blue, 0.68)
        route = self.graph.trail(self.selected_handle)
        highlighted = set(zip(route, route[1:]))

        def set_link(first: PersonHandle, second: PersonHandle) -> None:
            """Preserve dash semantics and distinguish the route by width too."""
            active = (first, second) in highlighted or (second, first) in highlighted
            context.set_line_width(4 if active else 1.6)
            context.set_source_rgba(
                colour.red, colour.green, colour.blue, 1 if active else 0.68
            )

        for source, target in self.graph.unions.values():
            if (
                source not in self.positions
                or target not in self.positions
                or source == target
            ):
                continue
            sx, sy, sw, sh = self.positions[source]
            tx, ty, tw, th = self.positions[target]
            if (
                max(sx + sw, tx + tw) < left
                or min(sx, tx) > right
                or max(sy + sh, ty + th) < top
                or min(sy, ty) > bottom
            ):
                continue
            set_link(source, target)
            context.set_dash([])
            context.move_to(sx + sw / 2, sy + sh / 2)
            context.line_to(tx + tw / 2, ty + th / 2)
            context.stroke()
        for (_family, child, relation), handles in self.graph.lineages.items():
            if child not in self.positions:
                continue
            cx, cy, cw, ch = self.positions[child]
            context.set_dash(
                [] if relation == str(ChildRefType(ChildRefType.BIRTH)) else [4, 3]
            )
            for parent in dict.fromkeys(handles):
                if parent == child or parent not in self.positions:
                    continue
                set_link(parent, child)
                px, py, pw, ph = self.positions[parent]
                if (
                    max(px + pw, cx + cw) < left
                    or min(px, cx) > right
                    or max(py + ph, cy + ch) < top
                    or min(py, cy) > bottom
                ):
                    continue
                if self.layout_mode in {"vertical", "down"}:
                    x1, x2 = px + pw / 2, cx + cw / 2
                    y1, y2 = (py + ph, cy) if cy > py else (py, cy + ch)
                    mid = (y1 + y2) / 2
                    context.move_to(x1, py + ph / 2)
                    context.line_to(x1, y1)
                    context.curve_to(x1, mid, x2, mid, x2, y2)
                    context.line_to(x2, cy + ch / 2)
                elif self.layout_mode == "fan":
                    context.move_to(px + pw / 2, py + ph / 2)
                    context.line_to(cx + cw / 2, cy + ch / 2)
                else:
                    start_y, end_y = py + ph / 2, cy + ch / 2
                    start_x, end_x = (px + pw, cx) if cx > px else (px, cx + cw)
                    mid = (start_x + end_x) / 2
                    context.move_to(start_x, start_y)
                    context.curve_to(mid, start_y, mid, end_y, end_x, end_y)
                context.stroke()
        context.restore()
        return False

    def cb_chart(self, item: Gtk.MenuItem, category: int, index: int) -> None:
        """Open an existing native or add-on chart through its normal lifecycle."""
        self.uistate.viewmanager.goto_page(category, index)

    def capture_task_state(self) -> dict[str, Any]:
        """Keep chart depth, zoom, representation and position for this task."""
        return {
            "zoom": self.zoom,
            "fit": self.fit_to_window,
            "levels": self.levels,
            "text": self.layout_mode == "list",
            "layout": self.layout_mode,
            "list_start": self.list_start,
            "overview": self.overview_button.get_active(),
            "selection": self.selected_handle,
            "inspector_tab": self.inspector_tab,
            "scroll": scroll_position(self.scroll),
            "text_scroll": scroll_position(self.text_scroll),
        }

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Rebuild the saved chart once without changing its native person handle."""
        self.zoom = state["zoom"]
        self.fit_to_window = state.get("fit", False)
        self.levels = state["levels"]
        with self.generations.handler_block(self.generations_signal):
            self.generations.set_active_id(str(self.levels))
        mode = state.get("layout", "list" if state.get("text") else "vertical")
        self.layout_mode = mode if mode in FAMILY_TREE_LAYOUTS else "horizontal"
        with self.layout_choice.handler_block(self.layout_signal):
            self.layout_choice.set_active_id(self.layout_mode)
        self.chart_stack.set_visible_child_name(
            "text" if self.layout_mode == "list" else "chart"
        )
        self.goto_handle(self.get_active())
        self.overview_button.set_active(bool(state.get("overview", False)))
        if self.layout_mode == "list":
            self.list_start = max(0, int(state.get("list_start", 0)))
            self.render_text()
        self.inspector_tab = state.get("inspector_tab", "details")
        selected = state.get("selection")
        if selected is not None and any(
            selected in row for row in self.graph.rows.values()
        ):
            self.cb_person_link(None, selected)
        else:
            self.close_inspector()

    def restore_task_position(self, state: dict[str, Any]) -> None:
        """Restore both chart and text reading positions after their allocation."""
        if self.centre_idle:
            GLib.source_remove(self.centre_idle)
            self.centre_idle = 0
        restore_scroll_position(self.scroll, state["scroll"])
        restore_scroll_position(self.text_scroll, state["text_scroll"])

    def cb_levels(self, combo: Gtk.ComboBoxText) -> None:
        """Change ancestry depth without changing relationship records."""
        self.levels = int(combo.get_active_id() or "1")
        self.goto_handle(self.anchor or self.get_active())

    def cb_zoom(self, button: Gtk.Button, amount: float) -> None:
        """Resize native card allocations and connectors as one graph."""
        zoom = min(1.75, max(0.5, self.zoom + amount))
        if zoom == self.zoom:
            self.update_zoom_controls()
            return
        self.apply_zoom(zoom)

    def apply_zoom(self, zoom: float) -> None:
        """Keep the nearest real card in view even if the scale changes lanes."""
        left, top, width, height = self.viewport()
        target = self.nearest_person(left + width / 2, top + height / 2)
        self.fit_to_window = False
        self.zoom = zoom
        self.render_graph()
        if target is not None and self.layout_mode != "list":
            self.queue_anchor(target)

    def update_zoom_controls(self) -> None:
        """Reflect chart bounds without changing Fit or the selected zoom."""
        for amount, button in self.zoom_buttons.items():
            zoom = min(1.75, max(0.5, self.zoom + amount))
            button.set_sensitive(zoom != self.zoom)

    def cb_zoom_choice(self, combo: Gtk.ComboBoxText) -> None:
        """Apply a selected chart scale while keeping automatic Fit explicit."""
        selected = combo.get_active_id()
        if selected is None:
            return
        self.apply_zoom(min(1.75, max(0.5, int(selected) / 100)))

    def cb_fit(self, button: Gtk.Button) -> None:
        """Keep the graph within both dimensions while preserving readable cards."""
        self.fit_to_window = True
        self.queue_fit()

    def queue_fit(self) -> None:
        """Coalesce fitting after the dock and chart have finished allocation."""
        if self.fit_to_window and not self.fit_idle:
            self.fit_idle = GLib.idle_add(self.cb_fit_allocated)

    def cb_viewport_size(self, widget: Gtk.Widget, allocation: Any) -> None:
        """Refit after panel or window resizing unless zoom was chosen manually."""
        size = (allocation.width, allocation.height)
        if size != self.viewport_size:
            self.viewport_size = size
            self.queue_fit()
            self.queue_match_reveal()

    def cb_toolbar_size(self, toolbar: Gtk.FlowBox, allocation: Any) -> None:
        """Wrap whole control groups using their current translated font widths."""
        children = toolbar.get_children()
        if not children:
            return
        widths = [child.get_preferred_width()[1] for child in children]
        available = allocation.width - 2 * toolbar.get_border_width()
        columns = 1
        for count in range(1, len(widths) + 1):
            required = sum(max(widths[index::count]) for index in range(count))
            required += (count - 1) * toolbar.get_column_spacing()
            if required <= available:
                columns = count
        if toolbar.get_max_children_per_line() != columns:
            toolbar.set_max_children_per_line(columns)

    def cb_fit_allocated(self) -> bool:
        """Measure native card heights while bounding the amount of resize work."""
        self.fit_idle = 0
        if not self.fit_to_window or not self.graph.rows:
            return False
        width, height = (
            self.scroll.get_allocated_width(),
            self.scroll.get_allocated_height(),
        )
        if min(width, height) <= 24:
            return False
        rendered = False
        if self.fit_extent[0] <= 0 or self.fit_extent[1] <= 0 or not self.positions:
            self.render_graph()
            rendered = True
        for _attempt in range(3):
            if self.fit_extent[0] <= 0 or self.fit_extent[1] <= 0:
                break
            factor = min(
                (width - 12) / self.fit_extent[0], (height - 12) / self.fit_extent[1]
            )
            zoom = min(1.0, max(0.70, self.zoom * factor))
            if abs(zoom - self.zoom) < 0.005:
                break
            self.zoom = zoom
            self.render_graph()
            rendered = True
        if not rendered:
            # A newly shown inspector can change the viewport without changing zoom.
            # Re-centre the existing graph even when it already fits at this scale.
            self.render_graph()
        return False

    def cb_chart_destroyed(self, widget: Gtk.Widget) -> None:
        """Cancel a deferred fit before chart widgets are released."""
        self.surface = BranchSurface()
        self.cancel_chart_leads()
        with self.branch_file.handler_block(self.branch_file_signal):
            self.branch_file.reset()
        lifecycle.unobserve(self.review_observer)
        for source in (
            self.review_idle,
            self.centre_idle,
            self.match_idle,
            self.controls_idle,
            self.viewport_idle,
        ):
            if source:
                GLib.source_remove(source)
        self.name_drafts.clear()
        if self.fit_idle:
            GLib.source_remove(self.fit_idle)
            self.fit_idle = 0
        if self.focus_restore_idle:
            GLib.source_remove(self.focus_restore_idle)
            self.focus_restore_idle = 0
        self.focus_restore_handle = None
        self.focus_restore_database = None

    def cb_person_workspace(self, button: Gtk.Widget) -> None:
        """Open the selected person with every native detail section."""
        for category, views in enumerate(self.uistate.viewmanager.get_views()):
            for index, (pdata, _factory) in enumerate(views):
                if pdata.id == "personworkspaceview":
                    selected = self.selected_handle
                    self.uistate.viewmanager.goto_page(category, index)
                    if selected:
                        self.uistate.viewmanager.active_page.change_active(selected)
                    return

    def cb_family_section(self, button: Gtk.Widget) -> None:
        """Open the full Person Family page from the chart's relationship menu."""
        self.cb_person_workspace(button)
        page = self.uistate.viewmanager.active_page
        if isinstance(page, PersonWorkspaceView) and page is not self:
            page.cb_family_section(button)

    def cb_configure(self, button: Gtk.Button) -> None:
        """Keep native Gramplet layout and view configuration available."""
        self.configure()
