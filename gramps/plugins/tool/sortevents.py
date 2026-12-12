#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009       Gary Burton
# Copyright (C) 2010       Jakim Friant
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"""Tools/Database Processing/Sort Events"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
import hashlib
import logging
import pickle
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.sort import Sort
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.datehandler import get_date
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.filters import CustomFilters
from gramps.gen.types import EventHandle, FamilyHandle, PersonGrampsID, PersonHandle
from gramps.gen.utils.db import family_name
from gramps.gui.editors import EditEvent, EditFamily, EditPerson
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.utils import ProgressMeter
from gramps.gui.plug import MenuToolOptions, PluginWindows
from gramps.gen.plug.report import utils
from gramps.gen.plug.menu import (
    FilterOption,
    PersonOption,
    EnumeratedListOption,
    BooleanOption,
)

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# ------------------------------------------------------------------------
#
# Private Functions
#
# ------------------------------------------------------------------------
def _get_sort_functions(sort: Sort) -> list[tuple[str, Any]]:
    """
    Define the types of sorting that is available
    """
    return [
        (_("Date"), sort.by_date_key),
        (_("Type"), sort.by_event_type_key),
        (_("ID"), sort.by_event_id_key),
        (_("Description"), sort.by_event_description_key),
        (_("Place"), sort.by_event_place_key),
    ]


# -------------------------------------------------------------------------
#
# SortEvents
#
# -------------------------------------------------------------------------
class SortEvents(PluginWindows.ToolManagedWindowBatch):
    """Review complete native reference-order changes before the original batch."""

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Retain the original option window and native Undo-history warning."""
        self._closed = False
        self._retired = False
        self._writing = False
        self._revision = 0
        self._filter_revision = 0
        self._generation = 0
        self._source = 0
        self._in_batch = False
        self._reading = False
        self._pending: list[Any] = []
        self._handlers: list[tuple[Any, int]] = []
        self._run: dict[str, Any] | None = None
        self._plan: dict[str, Any] | None = None
        self._valid = False
        self.progress: ProgressMeter | None = None
        super().__init__(dbstate, user, options_class, name, callback)
        if self.fail:
            return
        self.build_review()
        for name in self.options.menu.get_all_option_names():
            option = self.options.menu.get_option_by_name(name)
            self.observe(option, ("value-changed",), self.cb_options_changed)
        self.observe(
            self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed
        )
        self.observe(
            self.uistate,
            ("filters-changed", "filter-name-changed"),
            self.cb_filters_changed,
        )
        self.observe(
            self.uistate,
            ("nameformat-changed", "placeformat-changed"),
            self.cb_saved_records,
        )
        signals = tuple(
            "%s-%s" % (kind, action)
            for kind in (
                "person",
                "family",
                "event",
                "place",
                "source",
                "citation",
                "repository",
                "media",
                "note",
                "tag",
                "dnatest",
                "dnamatch",
            )
            for action in ("add", "update", "delete", "rebuild")
        )
        self.observe(self.db, signals, self.cb_saved_records)
        self.update_actions()
        self.show()

    def get_title(self) -> str:
        """Return the native tool title."""
        return _("Sort Events")

    def initial_frame(self) -> str:
        """Retain native options as the initial page."""
        self.setup_configs("interface.sortevents", 920, 650)
        return _("Options")

    def observe(self, source: Any, signals: tuple[str, ...], callback: Any) -> None:
        """Retain each observer with its actual lifetime owner."""
        for signal in signals:
            key = source.connect(signal, callback)
            if key is not None:
                self._handlers.append((source, key))

    def build_review(self) -> None:
        """Add a complete owner/occurrence reader beside every original option."""
        self.ok.set_label(_("Preview Event order"))
        self.apply_button = self.window.add_button(
            _("Apply reviewed order"), Gtk.ResponseType.APPLY
        )
        self.apply_button.connect("clicked", self.cb_apply)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "Preview the complete reference order before Apply. This native batch clears Undo history; Event records themselves are not changed."
            )
        )
        self.window.get_content_area().pack_start(self.status, False, False, 6)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.owner_model = Gtk.ListStore(int, str, str, str, str, str, str)
        self.owner_tree = Gtk.TreeView(model=self.owner_model)
        for label, column in (
            (_("Visit"), 0),
            (_("Owner type"), 1),
            (_("Name"), 2),
            (_("ID"), 3),
            (_("References"), 4),
            (_("Order/index change"), 5),
        ):
            cell = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=column)
            cell.set_sort_column_id(column)
            cell.set_resizable(True)
            self.owner_tree.append_column(cell)
        self.owner_tree.get_selection().connect("changed", self.cb_owner_selected)
        self.owner_tree.connect("row-activated", self.cb_owner_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(130)
        scroll.add(self.owner_tree)
        panel.pack_start(scroll, True, True, 0)
        self.owner_detail = Gtk.Label(xalign=0)
        self.owner_detail.set_line_wrap(True)
        self.owner_detail.set_selectable(True)
        self.owner_detail.set_max_width_chars(90)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(120)
        scroll.add(self.owner_detail)
        panel.pack_start(scroll, False, False, 0)
        self.ref_model = Gtk.ListStore(int, int, *([str] * 7))
        self.ref_tree = Gtk.TreeView(model=self.ref_model)
        for label, column in (
            (_("Before"), 0),
            (_("After"), 1),
            (_("Event ID"), 2),
            (_("Type"), 3),
            (_("Role"), 4),
            (_("Date"), 5),
            (_("Place"), 6),
            (_("Description"), 7),
        ):
            cell = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=column)
            cell.set_sort_column_id(column)
            cell.set_resizable(True)
            self.ref_tree.append_column(cell)
        self.ref_tree.get_selection().connect("changed", self.cb_reference_selected)
        self.ref_tree.connect("row-activated", self.cb_event_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(140)
        scroll.add(self.ref_tree)
        panel.pack_start(scroll, True, True, 0)
        self.reference_detail = Gtk.Label(xalign=0)
        self.reference_detail.set_line_wrap(True)
        self.reference_detail.set_selectable(True)
        self.reference_detail.set_max_width_chars(90)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(140)
        scroll.add(self.reference_detail)
        panel.pack_start(scroll, False, False, 0)
        actions = Gtk.Box(spacing=8)
        self.owner_button = Gtk.Button(label=_("Open selected owner"))
        self.owner_button.connect("clicked", self.cb_open_owner)
        actions.pack_start(self.owner_button, False, False, 0)
        self.event_button = Gtk.Button(label=_("Open selected Event"))
        self.event_button.connect("clicked", self.cb_open_event)
        actions.pack_start(self.event_button, False, False, 0)
        panel.pack_start(actions, False, False, 0)
        self.review_page = self.notebook.append_page(
            panel, Gtk.Label(label=_("Reference order review"))
        )

    def on_ok_clicked(self, obj: Any) -> None:
        """Prepare a review without invoking the shared Execute/write callback."""
        self.run()

    def run(self) -> None:
        """Start a detached complete preview using all native option values."""
        self.start_read("preview")

    def same_tree(self) -> bool:
        """Require the original open tree and tool lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def choices(self) -> tuple[Any, ...]:
        """Capture the exact selected filter object and every original option."""
        menu = self.options.menu
        option = menu.get_option_by_name("filter")
        value = option.get_value()
        if value < 0 or value not in [number for number, _name in option.get_items()]:
            raise ValueError(_("Select the intended Person filter before previewing."))
        return (
            value,
            menu.get_option_by_name("pid").get_value(),
            menu.get_option_by_name("sort_by").get_value(),
            menu.get_option_by_name("sort_desc").get_value(),
            menu.get_option_by_name("family_events").get_value(),
            option.get_filter(),
        )

    @staticmethod
    def signature(record: Any) -> bytes:
        """Detach the complete saved record identity used by the reviewed write."""
        return hashlib.sha256(pickle.dumps(record.serialize(), protocol=4)).digest()

    def current_plan(self) -> bool:
        """Retire Apply after saved data, filter definitions or options change."""
        if not self.same_tree() or self._plan is None or not self._valid:
            return False
        try:
            return (
                self._plan["revision"] == self._revision
                and self._plan["filter_revision"] == self._filter_revision
                and self._plan["choices"] == self.choices()
            )
        except (ValueError, IndexError):
            return False

    def update_actions(self) -> None:
        """Keep review inspection separate from a current original-tree write."""
        if self._closed:
            return
        idle = self._run is None and not self._writing
        current = idle and self.current_plan()
        self.ok.set_sensitive(self.same_tree() and idle)
        self.apply_button.set_sensitive(current and not self.db.readonly)
        self.owner_button.set_sensitive(
            current and self.selected_operation() is not None
        )
        _model, node = self.ref_tree.get_selection().get_selected()
        self.event_button.set_sensitive(current and node is not None)

    def start_read(self, mode: str) -> None:
        """Stage a captured native filter and reference plan outside any transaction."""
        if not self.same_tree() or self._run is not None or self._writing:
            return
        if self.uistate.busy:
            self.status.set_text(
                _("Wait for the current operation before reading Event order.")
            )
            return
        try:
            if mode == "preview":
                self.options.refresh_filters()
            choices = self.choices()
        except (ValueError, IndexError):
            self.status.set_text(
                _("Select the intended Person filter before previewing.")
            )
            return
        self._generation += 1
        run = {
            "mode": mode,
            "generation": self._generation,
            "revision": self._revision,
            "filter_revision": self._filter_revision,
            "choices": choices,
            "operations": [],
            "owners": {},
            "events": {},
            "visits": {},
            "cancelled": False,
            "model": Gtk.ListStore(int, str, str, str, str, str, str),
        }
        run["iterator"] = self.prepare_plan(run)
        self._run = run
        self.status.set_text(
            _(
                "Reading the complete proposed reference order. Previous complete rows remain inspectable; no records have been changed."
            )
        )
        self.update_actions()
        try:
            progress = ProgressMeter(
                self.get_title(),
                parent=self.window,
                can_cancel=True,
                cancel_callback=self.cb_cancel,
            )
            if self._run is not run or not self.same_tree():
                progress.close()
                return
            self.progress = progress
            progress.set_pass(
                _("Reading native filters, owners and references"),
                100,
                ProgressMeter.MODE_ACTIVITY,
            )
            if self._run is run:
                self._source = GLib.idle_add(self.cb_read_batch, run["generation"])
        except Exception:
            LOG.warning("Could not start native Event-order review")
            self.finish_read(
                _("The reference-order read could not start. Preview again.")
            )

    def prepare_plan(self, run: dict[str, Any]) -> Iterator[None]:
        """Preserve original Person order and repeated Family processing visits."""
        choice = run["choices"]
        run["filter_name"] = choice[5].get_name()
        sort_name, sort_func = _get_sort_functions(Sort(self.db))[choice[2]]
        run["sort_name"] = sort_name
        people = choice[5].apply(
            self.db, self.db.iter_person_handles(), user=self._user
        )
        yield None
        family_handles = []
        for handle in people:
            yield from self.prepare_owner(run, "Person", handle, sort_func)
            if choice[4]:
                family_handles.extend(
                    run["owners"][("Person", handle)]["record"].get_family_handle_list()
                )
            yield None
        for handle in family_handles:
            yield from self.prepare_owner(run, "Family", handle, sort_func)

    def prepare_owner(
        self,
        run: dict[str, Any],
        kind: str,
        handle: PersonHandle | FamilyHandle,
        sort_func: Any,
    ) -> Iterator[None]:
        """Simulate one native visit while retaining every reference occurrence."""
        key = (kind, handle)
        if key not in run["owners"]:
            reader = (
                self.db.get_person_from_handle
                if kind == "Person"
                else self.db.get_family_from_handle
            )
            record = reader(handle)
            if record is None:
                raise HandleError(_("An Event-order owner is no longer available."))
            run["owners"][key] = {
                "signature": self.signature(record),
                "record": deepcopy(record),
            }
            yield None
        record = run["owners"][key]["record"]
        before = deepcopy(record.get_event_ref_list())
        ordered = []
        details = {}
        for index, reference in enumerate(before):
            event = self.db.get_event_from_handle(reference.ref)
            if event is None:
                raise HandleError(
                    _(
                        "A referenced Event is no longer available. Open the owner to inspect its references."
                    )
                )
            signature = self.signature(event)
            previous = run["events"].get(reference.ref)
            if previous is not None and previous != signature:
                raise HandleError(
                    _("A referenced Event changed during the read. Preview again.")
                )
            run["events"][reference.ref] = signature
            details[index] = {
                "id": event.gramps_id,
                "description": event.get_description(),
                "type": str(event.get_type()),
                "date": get_date(event),
                "place": place_displayer.display_event(self.db, event),
                "birth": event.type.is_birth(),
                "death": event.type.is_death(),
            }
            ordered.append((sort_func(reference.ref), index, reference))
            yield None
        ordered.sort(key=lambda item: item[0])
        if run["choices"][3]:
            ordered.reverse()
        after = [item[2] for item in ordered]
        old_indices = (
            (record.birth_ref_index, record.death_ref_index)
            if kind == "Person"
            else None
        )
        new_indices = None
        if kind == "Person":
            birth = death = -1
            for position, (_key, original, reference) in enumerate(ordered):
                event = details[original]
                if event["birth"] and reference.role.is_primary() and birth == -1:
                    birth = position
                elif event["death"] and reference.role.is_primary() and death == -1:
                    death = position
                yield None
            record.birth_ref_index, record.death_ref_index = birth, death
            new_indices = (birth, death)
        record.set_event_ref_list(after)
        title = (
            name_displayer.display(record)
            if kind == "Person"
            else family_name(record, self.db)
        )
        visit = len(run["operations"])
        occurrence = run["visits"].get(key, 0)
        run["visits"][key] = occurrence + 1
        operation = {
            "kind": kind,
            "handle": handle,
            "name": title,
            "id": record.gramps_id,
            "before": before,
            "after": deepcopy(after),
            "details": details,
            "order": tuple(item[1] for item in ordered),
            "old_indices": old_indices,
            "new_indices": new_indices,
            "visit": occurrence,
        }
        run["operations"].append(operation)
        changed = (
            operation["order"] != tuple(range(len(before)))
            or old_indices != new_indices
        )
        run["model"].append(
            [
                visit + 1,
                _("Person") if kind == "Person" else _("Family"),
                title,
                record.gramps_id,
                str(len(before)),
                _("Yes") if changed else _("No"),
                handle,
            ]
        )
        yield None

    def read_problem(self, run: dict[str, Any]) -> str:
        """Require one original tree, option set and saved/filter revision."""
        if not self.same_tree() or run["generation"] != self._generation:
            return _("The original tree closed or changed.")
        if (
            run["revision"] != self._revision
            or run["filter_revision"] != self._filter_revision
        ):
            return _(
                "Saved records, display or filter definitions changed. Preview again."
            )
        try:
            if run["choices"] != self.choices():
                return _("The Event-order options changed. Preview again.")
        except (ValueError, IndexError):
            return _(
                "The selected Person filter is no longer available. Select it and preview again."
            )
        return ""

    def cb_cancel(self, *args: Any) -> bool:
        """Cancel a read before any original batch transaction starts."""
        if self._run is not None:
            self._run["cancelled"] = True
        if self.progress is not None:
            self.progress.handle_cancel(*args)
        return True

    def cb_read_batch(self, generation: int) -> bool:
        """Read bounded native operations without publishing a partial plan."""
        run = self._run
        if run is None or generation != run["generation"] or self._closed:
            return False
        if self._in_batch:
            return True
        self._in_batch = True
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                problem = self.read_problem(run)
                if problem or run["cancelled"]:
                    self.finish_read(problem, run["cancelled"])
                    return False
                try:
                    self._reading = True
                    try:
                        next(run["iterator"])
                    finally:
                        self._reading = False
                        pending, self._pending = self._pending, []
                        for iterator in pending:
                            iterator.close()
                except StopIteration:
                    self.finish_read()
                    return False
                if self._run is not run or self._closed or self.progress is None:
                    return False
                self.progress.step()
                if self._run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            return self._run is run
        except Exception:
            LOG.warning("Native Event-order read could not finish")
            self.finish_read(
                _(
                    "The read failed. Previous complete rows remain inspectable; Preview again before Apply."
                )
            )
            return False
        finally:
            self._in_batch = False

    @staticmethod
    def plan_identity(plan: dict[str, Any]) -> tuple[Any, ...]:
        """Compare complete owner, Event and visit-order identities before writing."""
        return (
            tuple((key, owner["signature"]) for key, owner in plan["owners"].items()),
            tuple(plan["events"].items()),
            tuple(
                (
                    op["kind"],
                    op["handle"],
                    op["order"],
                    op["old_indices"],
                    op["new_indices"],
                )
                for op in plan["operations"]
            ),
        )

    def finish_read(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish a complete replacement or enter the reviewed original batch."""
        run, self._run = self._run, None
        source, self._source = self._source, 0
        if source:
            GLib.source_remove(source)
        progress, self.progress = self.progress, None
        if progress is not None:
            progress.close()
        if run is not None:
            if self._reading:
                self._pending.append(run["iterator"])
            else:
                run["iterator"].close()
        if self._closed or run is None:
            return
        problem = problem or self.read_problem(run)
        if problem or cancelled:
            self._valid = False
            self.status.set_text(
                _(
                    "Read cancelled. Previous rows remain inspectable; Preview again before Apply."
                )
                if cancelled
                else problem
            )
            self.update_actions()
            return
        if run["mode"] == "compare":
            plan = self._plan
            if (
                plan is None
                or not self.current_plan()
                or self.plan_identity(run) != self.plan_identity(plan)
            ):
                self.status.set_text(
                    _(
                        "The exact owners, Events or proposed reference order changed. Preview again before Apply."
                    )
                )
                self._valid = False
                self.update_actions()
                return
            self.apply_plan(plan)
            return
        selected = self.selected_operation()
        identity = self.operation_identity(selected) if selected is not None else None
        reference_identity = None
        model, node = self.ref_tree.get_selection().get_selected()
        if selected is not None and node is not None:
            before = model[node][0] - 1
            reference_identity = (before, self.signature(selected["before"][before]))
        sort_id, order = self.owner_model.get_sort_column_id()
        self.owner_model = run["model"]
        self.owner_model.set_sort_column_id(
            (
                sort_id
                if sort_id is not None
                else Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID
            ),
            order,
        )
        self._plan = run
        self._valid = True
        self.owner_tree.set_model(self.owner_model)
        for row in self.owner_model:
            if self.operation_identity(run["operations"][row[0] - 1]) == identity:
                self.owner_tree.get_selection().select_iter(row.iter)
                break
        people = sum(op["kind"] == "Person" for op in run["operations"])
        families = len(run["operations"]) - people
        self.status.set_text(
            _(
                "Complete review: %(filter)s; centre Person %(person)s; %(sort)s; %(direction)s; family Events %(include)s. %(people)d Person visits and %(families)d Family visits, saved-record revision %(revision)d. Apply clears Undo history, even if no order changes. Repeated Family visits remain in their original sequence."
            )
            % {
                "filter": run["filter_name"],
                "person": run["choices"][1] or _("Not selected"),
                "sort": run["sort_name"],
                "direction": _("Descending") if run["choices"][3] else _("Ascending"),
                "include": _("Yes") if run["choices"][4] else _("No"),
                "people": people,
                "families": families,
                "revision": run["revision"],
            }
        )
        self.notebook.set_current_page(self.review_page)
        self.cb_owner_selected(self.owner_tree.get_selection())
        selected = self.selected_operation()
        if selected is not None and reference_identity is not None:
            before, signature = reference_identity
            if (
                before < len(selected["before"])
                and self.signature(selected["before"][before]) == signature
            ):
                for row in self.ref_model:
                    if row[0] - 1 == before:
                        self.ref_tree.get_selection().select_iter(row.iter)
                        break
        self.update_actions()

    def selected_operation(self) -> dict[str, Any] | None:
        """Resolve the exact selected visit independently of table sorting."""
        model, node = self.owner_tree.get_selection().get_selected()
        if node is None or self._plan is None:
            return None
        return self._plan["operations"][model[node][0] - 1]

    def operation_identity(self, operation: dict[str, Any]) -> tuple[str, str, int]:
        """Distinguish repeated visits to the same saved owner."""
        return (operation["kind"], operation["handle"], operation["visit"])

    def cb_owner_selected(self, selection: Gtk.TreeSelection) -> None:
        """Display every exact before/after occurrence and native Birth/Death effect."""
        self.ref_model.clear()
        self.reference_detail.set_text("")
        operation = self.selected_operation()
        if operation is None:
            self.owner_detail.set_text("")
            self.update_actions()
            return
        text = (
            _(
                "%(name)s [%(id)s]. Positions refer to this visit's incoming and proposed reference order. Event records are shared; edit participation details in the owner editor."
            )
            % operation
        )
        if operation["kind"] == "Person":
            before = operation["old_indices"]
            after = operation["new_indices"]
            text += "\n" + _(
                "Native primary Birth position: %(birth_before)s → %(birth_after)s. Native primary Death position: %(death_before)s → %(death_after)s."
            ) % {
                "birth_before": str(before[0] + 1) if before[0] >= 0 else _("None"),
                "birth_after": str(after[0] + 1) if after[0] >= 0 else _("None"),
                "death_before": str(before[1] + 1) if before[1] >= 0 else _("None"),
                "death_after": str(after[1] + 1) if after[1] >= 0 else _("None"),
            }
        self.owner_detail.set_text(text)
        for after, before in enumerate(operation["order"]):
            reference = operation["before"][before]
            detail = operation["details"][before]
            self.ref_model.append(
                [
                    before + 1,
                    after + 1,
                    detail["id"],
                    detail["type"],
                    str(reference.role),
                    detail["date"],
                    detail["place"],
                    detail["description"],
                    reference.ref,
                ]
            )
        self.update_actions()

    def cb_reference_selected(self, selection: Gtk.TreeSelection) -> None:
        """Expose full literal values for one exact reference occurrence."""
        model, node = selection.get_selected()
        operation = self.selected_operation()
        if node is None or operation is None:
            self.reference_detail.set_text("")
        else:
            reference = operation["before"][model[node][0] - 1]
            self.reference_detail.set_text(
                _(
                    "%(description)s [%(id)s]\n%(type)s; %(role)s; %(date)s\n%(place)s\nReference position %(before)d → %(after)d; private %(private)s; %(citations)d citations, %(notes)d notes, %(attributes)d attributes. Repeated equal references remain separate occurrences."
                )
                % {
                    "description": model[node][7],
                    "id": model[node][2],
                    "type": model[node][3],
                    "role": model[node][4],
                    "date": model[node][5],
                    "place": model[node][6],
                    "before": model[node][0],
                    "after": model[node][1],
                    "private": _("Yes") if reference.get_privacy() else _("No"),
                    "citations": len(reference.get_citation_list()),
                    "notes": len(reference.get_note_list()),
                    "attributes": len(reference.get_attribute_list()),
                }
            )
        self.update_actions()

    def cb_apply(self, button: Gtk.Button) -> None:
        """Freshly compare the entire plan before entering a native write."""
        if self.current_plan() and not self.db.readonly:
            self.start_read("compare")

    def apply_plan(self, plan: dict[str, Any]) -> None:
        """Apply the original visit sequence without dispatching GTK during writes."""
        if not self.current_plan() or self.db.readonly or self.uistate.busy:
            return
        self._writing = True
        self.update_actions()
        saved = False
        refresh_problem = ""
        try:
            records = {}
            for key, owner in plan["owners"].items():
                reader = (
                    self.db.get_person_from_handle
                    if key[0] == "Person"
                    else self.db.get_family_from_handle
                )
                record = reader(key[1])
                if record is None or self.signature(record) != owner["signature"]:
                    raise HandleError(
                        _("An Event-order owner changed before the write.")
                    )
                records[key] = deepcopy(record)
            for handle, signature in plan["events"].items():
                event = self.db.get_event_from_handle(handle)
                if event is None or self.signature(event) != signature:
                    raise HandleError(_("A referenced Event changed before the write."))
            if not self.current_plan():
                raise HandleError(
                    _("The reference-order review changed before the write.")
                )
            signals_disabled = False
            try:
                with DbTxn(_("Sort event changes"), self.db, batch=True) as trans:
                    self.db.disable_signals()
                    signals_disabled = True
                    for operation in plan["operations"]:
                        record = records[(operation["kind"], operation["handle"])]
                        record.set_event_ref_list(deepcopy(operation["after"]))
                        if operation["kind"] == "Person":
                            self.db.set_birth_death_index(record)
                            self.db.commit_person(record, trans)
                        else:
                            self.db.commit_family(record, trans)
                        self.change = True
            finally:
                if signals_disabled:
                    self.db.enable_signals()
            saved = True
            try:
                self.db.request_rebuild()
            except Exception:
                LOG.warning("Event reference order saved but native rebuild failed")
                refresh_problem = _(
                    "The order was saved, but the display could not refresh. Reopen the view; do not repeat Apply."
                )
        except Exception:
            LOG.warning("Native Event-order batch did not finish cleanly")
            if self.same_tree():
                self.status.set_text(
                    _(
                        "The native batch did not finish cleanly. Inspect saved owners before another attempt; Preview again. Backend batch behaviour does not guarantee every failed write was undone."
                    )
                )
        finally:
            self._writing = False
            self._valid = False
            self.update_actions()
        if saved and self.same_tree():
            people = sum(op["kind"] == "Person" for op in plan["operations"])
            text = _(
                "Batch saved: %(people)d Person visits and %(families)d Family visits. All referenced Event records remain unchanged. The retained rows show the reviewed order; Preview again before another batch. Native batch Undo remains unavailable."
            ) % {"people": people, "families": len(plan["operations"]) - people}
            if refresh_problem:
                text += "\n" + refresh_problem
            try:
                self.options.parse_user_options()
                self.options.handler.save_options()
            except Exception:
                LOG.warning("Event reference order saved but choices could not persist")
                text += "\n" + _(
                    "The tool choices could not be saved. Do not repeat Apply to save settings."
                )
            if self.same_tree():
                self.status.set_text(text)

    def cb_open_owner(self, button: Gtk.Button) -> None:
        """Open the exact current review owner using its native saved handle."""
        operation = self.selected_operation()
        if operation is not None:
            self.open_record(operation["kind"], operation["handle"])

    def cb_owner_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the exact activated visit independently of sorted row positions."""
        if self._plan is not None:
            operation = self._plan["operations"][self.owner_model[path][0] - 1]
            self.open_record(operation["kind"], operation["handle"])

    def cb_open_event(self, button: Gtk.Button) -> None:
        """Open the exact Event shared by the selected occurrence."""
        model, node = self.ref_tree.get_selection().get_selected()
        if node is not None:
            self.open_record("Event", model[node][8])

    def cb_event_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the exact activated Event occurrence."""
        self.open_record("Event", self.ref_model[path][8])

    def open_record(
        self, kind: str, handle: PersonHandle | FamilyHandle | EventHandle
    ) -> None:
        """Keep native editors owned by the current complete review's original tree."""
        if not self.current_plan() or self._run is not None or self._writing:
            return
        readers = {
            "Person": (self.db.get_person_from_handle, EditPerson),
            "Family": (self.db.get_family_from_handle, EditFamily),
            "Event": (self.db.get_event_from_handle, EditEvent),
        }
        try:
            reader, editor = readers[kind]
            record = reader(handle)
            if record is None:
                raise HandleError(_("The selected record is no longer available."))
            editor(self.dbstate, self.uistate, self.track, record)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open the exact Event-order record")
            self.status.set_text(
                _("The exact record could not be opened. Preview again.")
            )

    def cb_options_changed(self) -> None:
        """Retain literal review rows while retiring changed option context."""
        if not self._closed:
            self.status.set_text(
                _(
                    "Options changed. Previous rows remain inspectable; Preview again before Apply."
                )
            )
            self.update_actions()

    def cb_filters_changed(self, *args: Any) -> None:
        """Refresh native Person filters and retire cross-namespace dependencies."""
        if self._closed or self._retired:
            return
        self._filter_revision += 1
        self.options.refresh_filters()
        self.status.set_text(
            _(
                "Filter definitions changed. Confirm the intended filter and preview again."
            )
        )
        self.update_actions()

    def cb_saved_records(self, *args: Any) -> None:
        """Prevent a mixed-state review or write after saved/display changes."""
        self._revision += 1
        if not self._closed and not self._retired and not self._writing:
            self.status.set_text(
                _(
                    "Saved records or display changed. Previous rows remain inspectable; Preview again before Apply."
                )
            )
            self.update_actions()

    def cb_tree_changed(self, *args: Any) -> None:
        """Erase private context and close the old tool on a tree transition."""
        self._retired = True
        self.close()

    def clean_up(self) -> None:
        """Release original-tree observers, pending reads and private result snapshots."""
        self._closed = True
        self.finish_read(cancelled=True)
        for source, key in self._handlers:
            source.disconnect(key)
        self._handlers.clear()
        self._plan = None
        self.owner_model.clear()
        self.ref_model.clear()
        self.owner_detail.set_text("")
        self.reference_detail.set_text("")
        ManagedWindow.clean_up(self)


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class SortEventOptions(MenuToolOptions):
    """
    Define options and provides handling interface.
    """

    def __init__(
        self, name: str, person_id: PersonGrampsID | None = None, dbstate: Any = None
    ) -> None:
        """Retain the original native sort/filter option definitions."""
        self.__db = dbstate.get_database()
        self.__builtin_filters: list[Any] = []
        MenuToolOptions.__init__(self, name, person_id, dbstate)

    def add_menu_options(self, menu: Any) -> None:
        """
        Define the options for the menu.
        """
        category_name = _("Tool Options")

        self.__filter = FilterOption(_("Filter"), 0)
        self.__filter.set_help(_("Select the people to sort"))
        menu.add_option(category_name, "filter", self.__filter)
        self.__filter.connect("value-changed", self.__filter_changed)

        self.__pid = PersonOption(_("Filter Person"))
        self.__pid.set_help(_("The center person for the filter"))
        menu.add_option(category_name, "pid", self.__pid)
        self.__pid.connect("value-changed", self.__update_filters)

        self.__update_filters()

        sort_by = EnumeratedListOption(_("Sort by"), 0)
        idx = 0
        for item in _get_sort_functions(Sort(self.__db)):
            sort_by.add_item(idx, item[0])
            idx += 1
        sort_by.set_help(_("Sorting method to use"))
        menu.add_option(category_name, "sort_by", sort_by)

        sort_desc = BooleanOption(_("Sort descending"), False)
        sort_desc.set_help(_("Set the sort order"))
        menu.add_option(category_name, "sort_desc", sort_desc)

        family_events = BooleanOption(_("Include family events"), True)
        family_events.set_help(_("Sort family events of the person"))
        menu.add_option(category_name, "family_events", family_events)

    def __filter_changed(self) -> None:
        """
        Handle filter change. If the filter is not specific to a person,
        disable the person option
        """
        filter_value = self.__filter.get_value()
        if filter_value == 0:  # "Entire Database" (as "include_single=False")
            self.__pid.set_available(False)
        else:
            # The other filters need a center person (assume custom ones too)
            self.__pid.set_available(True)

    def __update_filters(self) -> None:
        """
        Update the filter list based on the selected person
        """
        try:
            value = self.__filter.get_value()
            previous = self.__filter.get_filter() if value >= 0 else None
        except IndexError:
            previous = None
        gid = self.__pid.get_value()
        person = self.__db.get_person_from_gramps_id(gid)
        filter_list = utils.get_person_filters(person, include_single=False)
        custom = (
            CustomFilters.get_filters("Person") if CustomFilters is not None else []
        )
        builtin_count = len(filter_list) - len(custom)
        builtin_choice = next(
            (
                index
                for index, candidate in enumerate(self.__builtin_filters)
                if candidate is previous
            ),
            None,
        )
        self.__builtin_filters = filter_list[:builtin_count]
        self.__filter.set_filters(filter_list)
        if previous is not None:
            matches = (
                [builtin_choice]
                if builtin_choice is not None and builtin_choice < builtin_count
                else [
                    index
                    for index, candidate in enumerate(filter_list)
                    if candidate is previous
                ]
            )
            if not matches:
                matches = [
                    index
                    for index, candidate in enumerate(filter_list)
                    if candidate.get_name() == previous.get_name()
                ]
            if len(matches) == 1:
                self.__filter.set_value(matches[0])
            else:
                items = self.__filter.get_items()
                self.__filter.set_items([(-1, _("Select the intended filter")), *items])
                self.__filter.set_value(-1)
        elif value < 0:
            self.__filter.set_items(
                [(-1, _("Select the intended filter")), *self.__filter.get_items()]
            )
            self.__filter.set_value(-1)

    def refresh_filters(self) -> None:
        """Refresh saved filters without silently substituting a removed selection."""
        self.__update_filters()
