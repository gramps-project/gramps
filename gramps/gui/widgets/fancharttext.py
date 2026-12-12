#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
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

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Generator
from dataclasses import dataclass
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import COLLAPSED, EXPANDED, NORMAL
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gui.taskstate import TaskDraftContext, copy_draft
from gramps.gui.views.pageview import restore_scroll_position, scroll_position
from .fanchartdesc import TYPE_BOX_FAMILY, TYPE_BOX_NORMAL
from .fanchart2way import TYPE_ASCENDANCE, TYPE_DESCENDANCE

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# ChartOccurrence
#
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class ChartOccurrence:
    """One displayed sector, retaining its exact native layout address."""

    address: tuple[int, ...]
    parent: tuple[int, ...] | None
    person_handle: PersonHandle | None
    family_handle: FamilyHandle | None
    relationship: str
    name: str
    public_id: str
    context: str
    expanded: bool = False
    can_expand: bool = False
    native_family_context: bool = False

    @property
    def identity(self) -> tuple:
        """Distinguish repeated sectors and record replacement at an address."""
        return self.address, self.person_handle, self.family_handle


# -------------------------------------------------------------------------
# FanChartWorkspace
#
# -------------------------------------------------------------------------
class FanChartWorkspace(Gtk.Box):
    """Keep the native canvas beside an occurrence-based keyboard reader."""

    def __init__(
        self, owner: Any, canvas: Gtk.Widget, kind: str, layout: Any = None
    ) -> None:
        """Wrap an existing built-in chart without rebuilding its layout."""
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.owner = owner
        self.fan = layout if layout is not None else owner.fan
        self.kind = kind
        self._database = self.fan.dbstate.db
        self._root = self.fan.rootpersonh
        self._generation = 0
        self._published_generation = -1
        self._dirty = True
        self._idle = 0
        self._iterator: Generator[ChartOccurrence | None, None, None] | None = None
        self._staging: Gtk.TreeStore | None = None
        self._parents: dict[tuple[int, ...], Gtk.TreeIter] = {}
        self._saved_selection: tuple[Any, ...] | None = None
        self._saved_expansion: set[tuple[Any, ...]] = set()
        self._count = 0
        self._destroyed = False
        self._task_restore: tuple[dict[str, Any], TaskDraftContext] | None = None
        self._position_source = 0
        self._position_restore: tuple[dict[str, Any], TaskDraftContext] | None = None
        self._draft_registration = None

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_hhomogeneous(False)
        self.stack.set_vhomogeneous(False)
        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_halign(Gtk.Align.START)
        self.pack_start(switcher, False, False, 0)
        self.pack_start(self.stack, True, True, 0)
        self.stack.add_titled(canvas, "chart", _("Chart"))

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        page.set_border_width(6)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        page.pack_start(self.status, False, False, 0)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(_("Find a name, ID or chart context"))
        self.search.get_accessible().set_name(_("Find a displayed fan chart sector"))
        page.pack_start(self.search, False, False, 0)

        self.model = self._new_model()
        self.tree = Gtk.TreeView(model=self.model)
        self.tree.get_accessible().set_name(_("Displayed fan chart paths"))
        self.tree.set_headers_visible(True)
        self.tree.set_enable_search(True)
        self.tree.set_search_column(5)
        self.tree.set_search_entry(self.search)
        self.tree.set_search_equal_func(self.cb_search_equal)
        self.tree.set_tooltip_column(4)
        self.tree.get_selection().connect("changed", self.cb_selection_changed)
        self.tree.connect("row-activated", self.cb_row_activated)
        self.tree.connect("key-press-event", self.cb_key_press)
        for index, title in (
            (1, _("Relationship")),
            (2, _("Person")),
            (3, _("ID")),
            (4, _("Chart context")),
        ):
            cell = Gtk.CellRendererText()
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, cell, text=index)
            column.set_resizable(True)
            column.set_expand(index in (2, 4))
            self.tree.append_column(column)
        self.id_column = self.tree.get_column(2)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        self.reader_scroll = scroll
        self.canvas_scroll = canvas
        page.pack_start(scroll, True, True, 0)

        self.details = Gtk.Label(xalign=0)
        self.details.set_line_wrap(True)
        self.details.set_selectable(True)
        page.pack_start(self.details, False, False, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_activate_on_single_click(False)
        actions.set_min_children_per_line(1)
        actions.set_max_children_per_line(4)
        actions.set_row_spacing(6)
        actions.set_column_spacing(6)
        self.actions = actions
        self.focus_button = self._button(
            actions, _("Focus person"), self.cb_focus_person
        )
        self.edit_person_button = self._button(
            actions, _("Edit person"), self.cb_edit_person
        )
        self.edit_family_button = self._button(
            actions, _("Edit family"), self.cb_edit_family
        )
        self.branch_button = self._button(
            actions, _("Expand branch"), self.cb_toggle_branch
        )
        page.pack_start(actions, False, False, 0)
        loading = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.refresh_button = self._button(loading, _("Refresh text"), self.cb_refresh)
        self.cancel_button = self._button(loading, _("Cancel reading"), self.cb_cancel)
        page.pack_start(loading, False, False, 0)
        self.stack.add_titled(page, "text", _("Text"))
        self.stack.set_visible_child_name("chart")
        self._representation_signal = self.stack.connect(
            "notify::visible-child-name", self.cb_representation_changed
        )
        self.fan.text_refresh_callback = self.cb_chart_changed
        self.fan.text_change_callback = self.cb_chart_changing
        self._close_signal = self.fan.dbstate.connect(
            "no-database", self.cb_no_database
        )
        self.connect("destroy", self.cb_destroy)
        self._set_actions(None)
        self.cancel_button.set_sensitive(False)
        self.status.set_text(_("Choose Text to read the displayed chart paths."))
        register = getattr(owner, "register_task_state", None)
        if callable(register):
            self._draft_registration = register(
                self, "org.gramps.native-chart-reader", 1
            )

    def task_draft_is_current(
        self, owner: Any, page: Any, context: TaskDraftContext
    ) -> bool:
        """Keep registration tied to its live view, including temporary rebuilds."""
        return (
            owner is self
            and page is self.owner
            and not self._destroyed
            and getattr(page, "chart_workspace", None) is self
            and page.pdata.id == context.view_id
        )

    def _task_context_current(self, context: TaskDraftContext) -> bool:
        """Reject deferred restoration after even a same-root task switch."""
        tasks = getattr(self.owner.uistate.viewmanager, "workspace_tasks", None)
        task = tasks.current if tasks is not None else None
        return (
            tasks is not None
            and task is not None
            and tasks.draft_is_current(task, self.owner, self._database, context)
            and self.fan.dbstate.is_open()
            and self._database is self.fan.dbstate.db
            and self._root == self.fan.rootpersonh == context.handle
            and not self._destroyed
        )

    @staticmethod
    def _identity_payload(identity: tuple | None) -> list | None:
        """Encode the full occurrence identity as detached exact primitives."""
        return [list(identity[0]), *identity[1:]] if identity is not None else None

    @staticmethod
    def _payload_identity(value: list | None) -> tuple | None:
        """Restore an address and all native occurrence handle dimensions."""
        return (tuple(value[0]), *value[1:]) if value is not None else None

    def capture_task_draft(self, context: TaskDraftContext) -> dict[str, Any]:
        """Capture reading controls without storing records or native settings."""
        if (
            not self.fan.dbstate.is_open()
            or self._database is not self.fan.dbstate.db
            or self._root != self.fan.rootpersonh
            or self._root != context.handle
        ):
            return {}
        if self._task_restore is not None and self._task_restore[1] != context:
            self._task_restore = None
        if self._task_restore is not None:
            state = copy_draft(self._task_restore[0])
        else:
            model, selected = self.tree.get_selection().get_selected()
            identity = model[selected][0].identity if selected is not None else None
            expanded = []

            def cb_capture_row(
                model: Gtk.TreeModel, path: Gtk.TreePath, tree_iter: Gtk.TreeIter
            ) -> bool:
                """Detach text expansion without copying or expanding the chart."""
                if self.tree.row_expanded(path):
                    expanded.append(
                        self._identity_payload(model[tree_iter][0].identity)
                    )
                return False

            self.model.foreach(cb_capture_row)
            state = {
                "root": self._root,
                "kind": self.kind,
                "selection": self._identity_payload(identity),
                "expanded": expanded,
                "reader_scroll": list(scroll_position(self.reader_scroll)),
            }
        state["representation"] = self.stack.get_visible_child_name()
        state["query"] = self.search.get_text()
        state["canvas_scroll"] = list(scroll_position(self.canvas_scroll))
        if self._position_restore is not None and self._position_restore[1] == context:
            positions = self._position_restore[0]
            state["canvas_scroll"] = list(positions["canvas_scroll"])
            state["reader_scroll"] = list(positions["reader_scroll"])
        try:
            return copy_draft(state)
        except ValueError:
            self.status.set_text(
                _(
                    "This chart's reading context exceeds the session draft limits. Its current controls remain available; no task snapshot was saved."
                )
            )
            return {}

    def restore_task_draft(
        self, payload: dict[str, Any], context: TaskDraftContext
    ) -> None:
        """Restore controls, then resolve saved paths against a complete live read."""
        if (
            not payload
            or payload.get("kind") != self.kind
            or payload.get("root") != context.handle
            or not self._task_context_current(context)
        ):
            return
        representation = payload["representation"]
        if representation not in ("chart", "text"):
            return
        self._cancel_position_restore()
        self._cancel_population()
        self._generation += 1
        self._dirty = True
        self._set_actions(None)
        self._task_restore = (copy_draft(payload), context)
        self.search.set_text(payload["query"])
        self.stack.handler_block(self._representation_signal)
        try:
            self.stack.set_visible_child_name(representation)
        finally:
            self.stack.handler_unblock(self._representation_signal)
        if representation == "text":
            self.cb_refresh()
        else:
            self._schedule_position_restore(payload, context)

    def _cancel_position_restore(self) -> None:
        """Retire deferred scrolling before navigation, rebuild or removal."""
        if self._position_source:
            GLib.source_remove(self._position_source)
            self._position_source = 0
        self._position_restore = None

    def _schedule_position_restore(
        self, payload: dict[str, Any], context: TaskDraftContext
    ) -> None:
        """Wait for native allocation before restoring the same task's viewport."""
        self._cancel_position_restore()
        self._position_restore = (copy_draft(payload), context)
        self._position_source = GLib.timeout_add(
            50,
            self.cb_restore_task_position,
            copy_draft(payload),
            context,
            self._generation,
        )

    def cb_restore_task_position(
        self, payload: dict[str, Any], context: TaskDraftContext, generation: int
    ) -> bool:
        """Apply only geometry to the exact still-active task and reader pass."""
        self._position_source = 0
        self._position_restore = None
        if generation == self._generation and self._task_context_current(context):
            restore_scroll_position(self.canvas_scroll, payload["canvas_scroll"])
            if not self._dirty:
                restore_scroll_position(self.reader_scroll, payload["reader_scroll"])
        return False

    @staticmethod
    def _new_model() -> Gtk.TreeStore:
        """Return the staging model used for complete occurrence publication."""
        return Gtk.TreeStore(object, str, str, str, str, str)

    @staticmethod
    def _button(box: Gtk.Box | Gtk.FlowBox, label: str, callback: Any) -> Gtk.Button:
        """Add a labelled keyboard action to an existing native action row."""
        button = Gtk.Button(label=label)
        button.connect("clicked", callback)
        if isinstance(box, Gtk.FlowBox):
            box.add(button)
        else:
            box.pack_start(button, False, False, 0)
        return button

    def _address(self, direction: int, *parts: int) -> tuple[int, ...]:
        """Prefix two-way addresses while retaining the other native tuples."""
        return (direction, *parts) if self.kind == "two-way" else tuple(parts)

    def _occurrence(
        self,
        address: tuple[int, ...],
        parent: tuple[int, ...] | None,
        person: Any,
        family: Any,
        relationship: str,
        context: str,
        state: int = NORMAL,
        can_expand: bool = False,
        duplicate: bool = False,
        more: bool = False,
        native_family_context: bool = False,
    ) -> ChartOccurrence:
        """Describe a sector without deriving a new relationship traversal."""
        flags = [context]
        if family and self.fan.showid:
            flags.append(_("Family %s") % family.get_gramps_id())
        if duplicate:
            flags.append(
                _("Repeated branch; descendants are shown at the first occurrence")
            )
        if state == EXPANDED:
            flags.append(_("Expanded sector"))
        if more:
            flags.append(_("More generations beyond the configured chart depth"))
        if person and not duplicate and self.fan.filter:
            if not self.fan.filter.match(person.handle, self.fan.dbstate.db):
                flags.append(_("Outside the chart filter; retained in the chart"))
        return ChartOccurrence(
            address,
            parent,
            person.handle if person else None,
            family.handle if family else None,
            relationship,
            name_displayer.display(person) if person else _("No partner recorded"),
            person.get_gramps_id() if person and self.fan.showid else "",
            "; ".join(flags),
            state == EXPANDED,
            can_expand,
            native_family_context,
        )

    def _occurrences(self) -> Generator[ChartOccurrence | None, None, None]:
        """Visit layout slots; hidden slots yield a reader scheduling boundary."""
        fan = self.fan
        if not fan.rootpersonh or not fan.dbstate.is_open():
            return
        if self.kind == "ancestor":
            root = fan.data[0][0][0]
            root_address: tuple[int, ...] = (0, 0)
        else:
            root = fan.gen2people[0][0][0]
            root_address = self._address(TYPE_DESCENDANCE, 0, 0, TYPE_BOX_NORMAL)
        if not root:
            return
        yield self._occurrence(
            root_address, None, root, None, _("Focal person"), _("Chart centre")
        )
        if self.kind in ("ancestor", "two-way"):
            limit = fan.generations if self.kind == "ancestor" else fan.generations_asc
            for generation in range(1, limit):
                for position, data in enumerate(fan.data[generation]):
                    person, has_parents = data[:2]
                    start, stop, state = fan.angle[generation][position]
                    if not person or state not in (NORMAL, EXPANDED) or stop <= start:
                        yield None
                        continue
                    parent = (
                        root_address
                        if generation == 1
                        else self._address(
                            TYPE_ASCENDANCE, generation - 1, position // 2
                        )
                    )
                    child = fan.data[generation - 1][position // 2][0]
                    families = child.get_parent_family_handle_list() if child else []
                    family = (
                        fan.dbstate.db.get_family_from_handle(families[0])
                        if families
                        else None
                    )
                    yield self._occurrence(
                        self._address(TYPE_ASCENDANCE, generation, position),
                        parent,
                        person,
                        family,
                        _("Father") if position % 2 == 0 else _("Mother"),
                        _("Ancestor generation %(generation)d; sector %(sector)d")
                        % {"generation": generation, "sector": position + 1},
                        state,
                        True,
                        more=generation == limit - 1 and bool(has_parents),
                    )
            if self.kind == "ancestor" and fan.childring:
                for position, data in enumerate(fan.childrenroot):
                    yield self._occurrence(
                        (-2, position),
                        root_address,
                        data[0],
                        None,
                        _("Child ring"),
                        _("Child ring; sector %d") % (position + 1),
                    )
        if self.kind == "ancestor":
            return
        if self.kind == "descendant":
            for position, data in enumerate(fan.innerring):
                yield self._occurrence(
                    (-2, position, TYPE_BOX_NORMAL),
                    root_address,
                    data[0],
                    None,
                    _("Parent ring"),
                    _("Parent ring; sector %d") % (position + 1),
                )
        limit = fan.generations if self.kind == "descendant" else fan.generations_desc
        for generation in range(limit):
            if generation:
                for position, data in enumerate(fan.gen2people[generation]):
                    (
                        person,
                        duplicate,
                        _start,
                        width,
                        parent_position,
                        _families,
                        _userdata,
                        state,
                    ) = data
                    if not person or state == COLLAPSED or width <= 0:
                        yield None
                        continue
                    yield self._occurrence(
                        self._address(
                            TYPE_DESCENDANCE, generation, position, TYPE_BOX_NORMAL
                        ),
                        self._address(
                            TYPE_DESCENDANCE,
                            generation - 1,
                            parent_position,
                            TYPE_BOX_FAMILY,
                        ),
                        person,
                        fan.gen2fam[generation - 1][parent_position][0],
                        _("Child"),
                        _("Descendant generation %(generation)d; sector %(sector)d")
                        % {"generation": generation, "sector": position + 1},
                        state,
                        True,
                        duplicate,
                    )
            for position, data in enumerate(fan.gen2fam[generation]):
                (
                    family,
                    duplicate,
                    _start,
                    width,
                    owner_position,
                    _children,
                    _userdata,
                    partner,
                    state,
                ) = data
                if state == COLLAPSED or width <= 0:
                    yield None
                    continue
                yield self._occurrence(
                    self._address(
                        TYPE_DESCENDANCE, generation, position, TYPE_BOX_FAMILY
                    ),
                    self._address(
                        TYPE_DESCENDANCE, generation, owner_position, TYPE_BOX_NORMAL
                    ),
                    partner,
                    family,
                    _("Partner / family"),
                    _(
                        "Family sector %(sector)d at descendant generation %(generation)d"
                    )
                    % {"sector": position + 1, "generation": generation},
                    state,
                    generation > 0,
                    duplicate,
                    generation == limit - 1 and bool(family.get_child_ref_list()),
                    native_family_context=True,
                )

    def _cancel_population(self) -> None:
        """Retire an unfinished reader without publishing partial results."""
        if self._idle or self._iterator:
            self._generation += 1
        if self._idle:
            GLib.source_remove(self._idle)
            self._idle = 0
        if self._iterator and not getattr(self._iterator, "gi_running", False):
            self._iterator.close()
        self._iterator = None
        self._staging = None
        self._parents = {}
        self.cancel_button.set_sensitive(False)

    def cb_chart_changed(self) -> None:
        """Invalidate text after a native rebuild or deliberate branch change."""
        if self._destroyed:
            return
        database, root = self.fan.dbstate.db, self.fan.rootpersonh
        changed_tree_or_root = database is not self._database or root != self._root
        self._cancel_population()
        self._generation += 1
        self._dirty = True
        self._set_actions(None)
        self.details.set_text("")
        if changed_tree_or_root:
            self._cancel_position_restore()
            self._task_restore = None
            self.model = self._new_model()
            self.tree.set_model(self.model)
            self.search.set_text("")
            self._saved_selection = None
            self._saved_expansion.clear()
        self._database, self._root = database, root
        if self.stack.get_visible_child_name() == "text":
            self.cb_refresh()
        else:
            self.status.set_text(_("Choose Text to read the current chart paths."))

    def cb_chart_changing(self) -> None:
        """Retire actions before a native layout or branch begins changing."""
        self._cancel_position_restore()
        self._cancel_population()
        self._generation += 1
        self._dirty = True
        self._set_actions(None)
        self.status.set_text(_("The native chart is changing…"))

    def cb_no_database(self, *args: Any) -> None:
        """Clear private chart text and disable record actions on tree close."""
        self._cancel_position_restore()
        self._task_restore = None
        self._cancel_population()
        self._generation += 1
        self._dirty = True
        self.model = self._new_model()
        self.tree.set_model(self.model)
        self.search.set_text("")
        self.details.set_text("")
        self._saved_selection = None
        self._saved_expansion.clear()
        self._set_actions(None)
        self.status.set_text(_("Open a family tree to read its chart paths."))

    def cb_representation_changed(self, *args: Any) -> None:
        """Switch representation without resetting any native chart state."""
        if self.stack.get_visible_child_name() == "text":
            if self._dirty and not self._idle:
                self.cb_refresh()
            self.tree.grab_focus()
        else:
            self._cancel_population()
            self.fan.grab_focus()

    def cb_refresh(self, *args: Any) -> None:
        """Read the current layout in bounded GTK-thread batches."""
        if self._destroyed:
            return
        self._cancel_population()
        if not self.fan.dbstate.is_open():
            self.cb_no_database()
            return
        if self._task_restore is not None:
            payload, context = self._task_restore
            if not self._task_context_current(context):
                self._task_restore = None
        if self._task_restore is not None:
            payload, _context = self._task_restore
            self._saved_selection = self._payload_identity(payload["selection"])
            self._saved_expansion = {
                identity
                for value in payload["expanded"]
                if (identity := self._payload_identity(value)) is not None
            }
        else:
            model, selected = self.tree.get_selection().get_selected()
            if selected is not None:
                self._saved_selection = model[selected][0].identity
            self._saved_expansion = set()
            self.model.foreach(self.cb_remember_expansion)
        self._database, self._root = self.fan.dbstate.db, self.fan.rootpersonh
        self._staging = self._new_model()
        self._iterator = self._occurrences()
        self._count = 0
        self._dirty = True
        self.id_column.set_visible(self.fan.showid)
        self._set_actions(None)
        self.cancel_button.set_sensitive(True)
        self.status.set_text(_("Reading displayed chart paths…"))
        self._idle = GLib.idle_add(self.cb_read_batch, self._generation)

    def cb_remember_expansion(
        self,
        model: Gtk.TreeModel,
        path: Gtk.TreePath,
        tree_iter: Gtk.TreeIter,
        *args: Any,
    ) -> bool:
        """Remember expanded text paths separately from chart branch state."""
        if self.tree.row_expanded(path):
            self._saved_expansion.add(model[tree_iter][0].identity)
        return False

    def cb_read_batch(self, generation: int) -> bool:
        """Visit at most 100 layout slots before returning to the GTK loop."""
        if generation != self._generation or self._destroyed:
            return False
        if self._task_restore is not None and not self._task_context_current(
            self._task_restore[1]
        ):
            self._idle = 0
            self._cancel_population()
            self._task_restore = None
            return False
        if not self._reader_current(generation):
            self._idle = 0
            self.cb_chart_changed()
            return False
        iterator = self._iterator
        staging = self._staging
        parents = self._parents
        if iterator is None or staging is None:
            return False
        try:
            for _index in range(100):
                occurrence = next(iterator)
                if not self._reader_current(generation):
                    return False
                if occurrence is None:
                    continue
                labels = [
                    occurrence.relationship,
                    occurrence.name,
                    occurrence.public_id,
                    occurrence.context,
                ]
                values = [occurrence, *labels, " ".join(labels).casefold()]
                parent = (
                    parents.get(occurrence.parent)
                    if occurrence.parent is not None
                    else None
                )
                tree_iter = staging.append(parent, values)
                parents[occurrence.address] = tree_iter
                self._count += 1
        except StopIteration:
            if not self._reader_current(generation):
                return False
            self._idle = 0
            self.model = staging
            self._staging = None
            self._iterator = None
            self._parents = {}
            self._dirty = False
            self._published_generation = generation
            self.tree.set_model(self.model)
            self.model.foreach(self.cb_restore_path)
            pending, self._task_restore = self._task_restore, None
            first = self.model.get_iter_first()
            if first:
                if pending is None:
                    self.tree.expand_row(self.model.get_path(first), False)
                if not self.tree.get_selection().get_selected()[1] and (
                    pending is None or self._saved_selection is None
                ):
                    self.tree.get_selection().select_iter(first)
            self.status.set_text(
                ngettext(
                    "%d displayed sector. Select a path to read its context; record actions are explicit.",
                    "%d displayed sectors. Select a path to read its context; record actions are explicit.",
                    self._count,
                )
                % self._count
                if self._count
                else _("No focal person is selected for this chart.")
            )
            self.cancel_button.set_sensitive(False)
            self.cb_selection_changed()
            if pending is not None:
                payload, context = pending
                self._schedule_position_restore(payload, context)
                if (
                    self._saved_selection is not None
                    and self.tree.get_selection().get_selected()[1] is None
                ):
                    self.status.set_text(
                        _(
                            "The saved chart path is no longer displayed. Select a current path to continue."
                        )
                    )
            return False
        except Exception:
            if not self._reader_current(generation):
                return False
            LOG.exception("Unable to read native fan chart layout")
            self._idle = 0
            self._cancel_population()
            self.status.set_text(
                _(
                    "Chart text could not be read. Previous text is retained for inspection; refresh before using record actions."
                )
            )
            self._set_actions(None)
            return False
        self.status.set_text(
            ngettext(
                "Reading chart paths: %d sector staged…",
                "Reading chart paths: %d sectors staged…",
                self._count,
            )
            % self._count
        )
        return True

    def _reader_current(self, generation: int) -> bool:
        """Reject late work if a native callback changed the chart or tree."""
        return (
            not self._destroyed
            and generation == self._generation
            and self._iterator is not None
            and self._staging is not None
            and self._database is self.fan.dbstate.db
            and self._root == self.fan.rootpersonh
            and self.fan.dbstate.is_open()
            and (
                self._task_restore is None
                or self._task_context_current(self._task_restore[1])
            )
        )

    def cb_restore_path(
        self,
        model: Gtk.TreeModel,
        path: Gtk.TreePath,
        tree_iter: Gtk.TreeIter,
        *args: Any,
    ) -> bool:
        """Restore only surviving exact occurrences after complete replacement."""
        identity = model[tree_iter][0].identity
        if identity in self._saved_expansion:
            self.tree.expand_to_path(path)
            self.tree.expand_row(path, False)
        if identity == self._saved_selection:
            self.tree.expand_to_path(path)
            self.tree.get_selection().select_iter(tree_iter)
            self.tree.scroll_to_cell(path, None, False, 0, 0)
        return False

    def cb_cancel(self, *args: Any) -> None:
        """Keep the last complete text inventory with its stale actions retired."""
        self._cancel_population()
        self.status.set_text(
            _(
                "Reading cancelled. Previous text is retained for inspection; refresh before using record actions."
            )
        )
        self._set_actions(None)

    def cb_search_equal(
        self,
        model: Gtk.TreeModel,
        column: int,
        key: str,
        tree_iter: Gtk.TreeIter,
        *args: Any,
    ) -> bool:
        """Use literal case-insensitive substring search across displayed fields."""
        return key.casefold() not in model[tree_iter][column]

    def _selected(self) -> ChartOccurrence | None:
        """Resolve an exact current occurrence before a record or branch action."""
        if (
            self._dirty
            or self._published_generation != self._generation
            or self._database is not self.fan.dbstate.db
            or self._root != self.fan.rootpersonh
            or not self.fan.dbstate.is_open()
        ):
            return None
        model, tree_iter = self.tree.get_selection().get_selected()
        if not tree_iter:
            return None
        occurrence = model[tree_iter][0]
        try:
            person = self.fan.person_at(occurrence.address)
            family = self.fan.family_at(occurrence.address)
        except (IndexError, KeyError, TypeError):
            self.cb_chart_changed()
            return None
        if (person.handle if person else None) != occurrence.person_handle:
            self.cb_chart_changed()
            return None
        if (
            occurrence.native_family_context
            and (family.handle if family else None) != occurrence.family_handle
        ):
            self.cb_chart_changed()
            return None
        return occurrence

    def _set_actions(self, occurrence: ChartOccurrence | None) -> None:
        """Expose only applicable actions while retaining native read-only rules."""
        writable = self.fan.dbstate.is_open() and not self.fan.dbstate.db.readonly
        person = bool(occurrence and occurrence.person_handle)
        family = bool(occurrence and occurrence.family_handle)
        self.focus_button.set_sensitive(person)
        self.edit_person_button.set_sensitive(person and writable)
        self.edit_family_button.set_sensitive(family and writable)
        self.branch_button.set_sensitive(bool(occurrence and occurrence.can_expand))
        self.branch_button.set_label(
            _("Restore sibling sectors")
            if occurrence and occurrence.expanded
            else _("Expand branch")
        )

    def cb_selection_changed(self, *args: Any) -> None:
        """Announce full selected path text without changing the focal person."""
        occurrence = self._selected()
        self._set_actions(occurrence)
        model, tree_iter = self.tree.get_selection().get_selected()
        if not tree_iter:
            self.details.set_text("")
            return
        row = model[tree_iter][0]
        path = []
        cursor = tree_iter
        while cursor:
            data = model[cursor][0]
            path.append(
                _("%(relationship)s: %(name)s")
                % {"relationship": data.relationship, "name": data.name}
            )
            cursor = model.iter_parent(cursor)
        self.details.set_text(" → ".join(reversed(path)) + "\n" + row.context)
        if occurrence and occurrence.person_handle:
            try:
                person = self.fan.dbstate.db.get_person_from_handle(
                    occurrence.person_handle
                )
                if person:
                    self.details.set_text(
                        self.details.get_text()
                        + "\n\n"
                        + self.owner.format_helper.format_person(person, 11)
                    )
            except Exception:
                LOG.exception("Unable to read native chart person summary")
                self.status.set_text(
                    _(
                        "The selected person's full summary could not be read. Its displayed path remains available."
                    )
                )

    def cb_focus_person(self, *args: Any) -> None:
        """Refocus through the original native navigation/history callback."""
        occurrence = self._selected()
        if occurrence and occurrence.person_handle:
            if self.fan.dbstate.db.get_person_from_handle(occurrence.person_handle):
                self.owner.on_childmenu_changed(None, occurrence.person_handle)

    def cb_edit_person(self, *args: Any) -> None:
        """Open the full original person editor for the selected occurrence."""
        occurrence = self._selected()
        if occurrence and occurrence.person_handle and not self.fan.dbstate.db.readonly:
            self.owner.edit_person_cb(None, occurrence.person_handle)

    def cb_edit_family(self, *args: Any) -> None:
        """Open the exact displayed family context in its full native editor."""
        occurrence = self._selected()
        if occurrence and occurrence.family_handle and not self.fan.dbstate.db.readonly:
            self.owner.edit_fam_cb(None, occurrence.family_handle)

    def cb_toggle_branch(self, *args: Any) -> None:
        """Apply the native expansion rules to the selected sector address."""
        occurrence = self._selected()
        if not occurrence or not occurrence.can_expand:
            return
        self.cb_chart_changing()
        self.fan.toggle_cell_state(occurrence.address)
        if self.kind == "descendant":
            self.fan._compute_angles(*self.fan.rootangle_rad)
        self.fan.draw()
        self.fan.queue_draw()
        self.cb_chart_changed()

    def cb_row_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Read a path on activation; refocusing remains a separate action."""
        self.cb_selection_changed()
        if tree.row_expanded(path):
            tree.collapse_row(path)
        else:
            tree.expand_row(path, False)

    def cb_key_press(self, widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        """Provide search and native editor shortcuts without pointer lookup."""
        key = Gdk.keyval_name(event.keyval)
        if event.state & Gdk.ModifierType.CONTROL_MASK and key in ("f", "F"):
            self.search.grab_focus()
            return True
        if event.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK):
            return False
        if key == "e":
            self.cb_edit_person()
            return True
        if key == "f":
            self.cb_edit_family()
            return True
        return False

    def cb_destroy(self, *args: Any) -> None:
        """Release reader callbacks and tree-close observers with the view."""
        self._destroyed = True
        if self._draft_registration is not None:
            self.owner.unregister_task_state(self._draft_registration)
            self._draft_registration = None
        self._cancel_position_restore()
        self._task_restore = None
        self._cancel_population()
        if self.fan.text_refresh_callback == self.cb_chart_changed:
            self.fan.text_refresh_callback = None
        if self.fan.text_change_callback == self.cb_chart_changing:
            self.fan.text_change_callback = None
        self.fan.dbstate.disconnect(self._close_signal)
