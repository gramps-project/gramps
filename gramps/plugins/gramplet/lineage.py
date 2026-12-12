#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps project contributors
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
"""Retained native lineage reading shared by Ancestors and Descendants."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import logging
from collections.abc import Callable, Generator, Iterator
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.datehandler import get_date
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.plug import Gramplet
from gramps.gen.types import PersonHandle, PrimaryObjectHandle
from gramps.gui.listmodel import ListModel, NOSORT
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.utils import edit_object, text_to_clipboard

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# LineageGramplet
# -------------------------------------------------------------------------
class LineageGramplet(Gramplet):
    """Stage complete exact lineage occurrences without recursive traversal."""

    ancestors = False

    def init(self) -> None:
        """Reuse native tree columns and expose complete reading actions."""
        self._closed = False
        self._owner_db: DbReadBase | None = None
        self._revision = 0
        self._run: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None
        self._readers: list[LineageOccurrence] = []
        self._copy: dict[str, Any] | None = None
        self._copy_source = 0
        self.menu = None
        self._config_signals: list[int] = []
        self.gui.WIDGET = self.build_gui()
        container = self.gui.get_container_widget()
        container.remove(self.gui.textview)
        container.add(self.gui.WIDGET)
        self.gui.WIDGET.connect("destroy", self.cb_dispose)
        self.gui.WIDGET.show_all()
        keys = ["preferences.date-format", "preferences.invalid-date-format"]
        if self.ancestors:
            keys.append("behavior.generation-depth")
        self._config_signals = [
            config.connect(key, self.cb_saved_records) for key in keys
        ]
        self.update_actions()

    def build_gui(self) -> Gtk.Box:
        """Keep Name/Birth sorting and exact selected occurrence inspection."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(_("Choose a Person in an open tree to read this lineage."))
        box.pack_start(self.status, False, False, 0)
        self.context_label = Gtk.Label(xalign=0)
        self.context_label.set_line_wrap(True)
        self.context_label.set_selectable(True)
        box.pack_start(self.context_label, False, False, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(3)
        self.refresh_button = Gtk.Button(label=_("Refresh lineage"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        self.cancel_button = Gtk.Button(label=_("Cancel reading/copy"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.inspect_button = Gtk.Button(label=_("Inspect exact relationship"))
        self.inspect_button.connect("clicked", self.cb_inspect)
        self.edit_button = Gtk.Button(label=_("Edit Person"))
        self.edit_button.connect("clicked", self.cb_edit)
        self.active_button = Gtk.Button(label=_("Make Person active"))
        self.active_button.connect("clicked", self.cb_make_active)
        self.copy_button = Gtk.Button(label=_("Copy all"))
        self.copy_button.connect("clicked", self.cb_copy_all)
        for button in (
            self.refresh_button,
            self.cancel_button,
            self.inspect_button,
            self.edit_button,
            self.active_button,
            self.copy_button,
        ):
            actions.add(button)
        box.pack_start(actions, False, False, 0)
        self.view = Gtk.TreeView()
        self.view.set_tooltip_column(3)
        self.view.set_search_column(0)
        self.view.get_accessible().set_name(
            _("Exact Ancestor lineage occurrences")
            if self.ancestors
            else _("Exact Descendant lineage occurrences")
        )
        titles = [
            (_("Name"), 0, 230),
            (_("Birth"), 2, 100),
            ("", NOSORT, 1),
            ("", NOSORT, 1),
            ("", NOSORT, 100),
        ]
        self.model = ListModel(
            self.view, titles, list_mode="tree", right_click=self.cb_right_click
        )
        self.view.get_selection().connect("changed", self.cb_selection)
        self.view.connect("row-activated", self.cb_activated)
        self.view.connect("popup-menu", self.cb_popup_menu)
        box.pack_start(self.view, True, True, 0)
        return box

    def options(self) -> int | None:
        """Retain the global Ancestor depth and unlimited Descendant traversal."""
        return config.get("behavior.generation-depth") if self.ancestors else None

    def current(self, snapshot: dict[str, Any] | None) -> bool:
        """Bind record actions to the captured tree, root, revision and depth."""
        return bool(
            snapshot is not None
            and not self._closed
            and self.dbstate.is_open()
            and snapshot["db"] is self.dbstate.db
            and snapshot["db"].is_open()
            and snapshot["revision"] == self._revision
            and snapshot["root"] == self.get_active("Person")
            and snapshot["limit"] == self.options()
        )

    @staticmethod
    def record(db: Any, kind: str, handle: PrimaryObjectHandle | None) -> Any:
        """Read an exact saved handle while distinguishing missing records."""
        if not handle:
            return None
        try:
            return getattr(db, "get_%s_from_handle" % kind.lower())(handle)
        except HandleError:
            return None

    def read_edges(self, db: Any, person: Any) -> Iterator[dict[str, Any] | None]:
        """Yield the concrete native Family/slot occurrences in recorded order."""
        raise NotImplementedError

    def main(self) -> Iterator[bool]:
        """Replace results only after complete bounded native traversal."""
        if self._closed or not self.dbstate.is_open():
            return
        root = self.get_active("Person")
        run = {
            "db": self.dbstate.db,
            "root": root,
            "revision": self._revision,
            "limit": self.options(),
            "model": Gtk.TreeStore(*self.model.mylist),
            "nodes": {},
            "count": 0,
            "cycles": 0,
            "missing": 0,
            "cancelled": False,
            "root_label": root or "",
        }
        self._run = run
        self.status.set_text(
            _("Reading complete lineage. Previous complete results remain readable.")
        )
        self.update_actions()
        reader = self.read_tree(run)
        try:
            while self._run is run and not run["cancelled"] and self.current(run):
                deadline = monotonic() + 0.015
                for _operation in range(64):
                    try:
                        next(reader)
                    except StopIteration:
                        self.publish(run)
                        return
                    if monotonic() >= deadline:
                        break
                self.status.set_text(
                    _(
                        "Reading lineage: %d occurrences prepared. Previous complete results remain readable."
                    )
                    % run["count"]
                )
                yield True
        except Exception:
            LOG.warning("Could not finish native lineage preparation")
            self.status.set_text(
                _(
                    "Lineage reading failed. Previous complete results remain available; no record was changed."
                )
            )
        finally:
            reader.close()
            if self._run is run:
                self._run = None
            self.update_actions()

    def read_tree(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Traverse branch-local paths iteratively, preserving repeated people."""
        if not run["root"] or (run["limit"] is not None and run["limit"] < 1):
            return
        root_edge = {
            "handle": run["root"],
            "key": ("root", run["root"]),
            "detail": _("Active root Person. Generation 1."),
            "targets": {},
        }
        stack: list[tuple[Any, ...]] = [("person", None, root_edge, (), frozenset(), 1)]
        edge_readers: list[Any] = []
        try:
            while stack:
                frame = stack.pop()
                if frame[0] == "edges":
                    _kind, edges, parent, lineage, seen, depth = frame
                    try:
                        edge = next(edges)
                    except StopIteration:
                        edges.close()
                        edge_readers.remove(edges)
                        yield None
                        continue
                    stack.append(frame)
                    if edge is not None:
                        stack.append(("person", parent, edge, lineage, seen, depth))
                    yield None
                    continue
                _kind, parent, edge, lineage, seen, depth = frame
                key = lineage + (edge["key"],)
                handle = edge.get("handle")
                person = self.record(run["db"], "Person", handle)
                cycle = bool(handle and handle in seen)
                entry = dict(edge)
                entry["key"] = key
                entry["targets"] = dict(edge["targets"])
                entry["detail"] = _("Generation: %d") % depth + "\n" + edge["detail"]
                if person is None:
                    label = edge.get("label") or _("Missing Person: %s") % (
                        handle or _("empty reference")
                    )
                    entry["detail"] += "\n" + _(
                        "The saved reference is retained; no replacement record or relationship is inferred."
                    )
                    values = [label, "", "", entry["detail"], handle or "", entry]
                    run["missing"] += 1
                else:
                    name = name_displayer.display(person)
                    if depth == 1:
                        run["root_label"] = "%s [%s]" % (name, person.get_gramps_id())
                    entry["targets"]["Person"] = handle
                    entry["detail"] += "\n" + _(
                        "Person: %(name)s [%(id)s]\nHandle: %(handle)s"
                    ) % {"name": name, "id": person.get_gramps_id(), "handle": handle}
                    birth, birth_detail = yield from self.read_event(
                        run["db"], person, True
                    )
                    death, death_detail = yield from self.read_event(
                        run["db"], person, False
                    )
                    entry["detail"] += "\n" + birth_detail + "\n" + death_detail
                    for kind, event in (("Birth", birth), ("Death", death)):
                        if event is not None:
                            entry["targets"][kind] = event.handle
                    birth_date = get_date(birth) if birth is not None else ""
                    birth_sort = (
                        "%012d" % birth.get_date_object().get_sort_value()
                        if birth is not None
                        else ""
                    )
                    tooltip = (
                        name
                        + "\n"
                        + self.event_text(birth)
                        + "\n"
                        + self.event_text(death)
                    )
                    label = (
                        _("%(depth)s. %(name)s") % {"depth": depth, "name": name}
                        if self.ancestors
                        else name
                    )
                    if cycle:
                        label += " — " + _("Cycle closes here")
                        entry["detail"] += "\n" + _(
                            "This Person already occurs on this exact branch. The closing edge is shown; traversal stops only on this branch."
                        )
                        tooltip += "\n" + _("Cycle closes here")
                        run["cycles"] += 1
                    values = [label, birth_date, birth_sort, tooltip, handle, entry]
                node = run["model"].append(parent, values)
                run["nodes"][key] = node
                run["count"] += 1
                yield None
                if (
                    person is not None
                    and not cycle
                    and (run["limit"] is None or depth < run["limit"])
                ):
                    edges = self.read_edges(run["db"], person)
                    edge_readers.append(edges)
                    stack.append(
                        ("edges", edges, node, key, seen | {handle}, depth + 1)
                    )
        finally:
            for edges in edge_readers:
                edges.close()

    def read_event(
        self, db: Any, person: Any, birth: bool
    ) -> Generator[None, None, tuple[Any, str]]:
        """Yield native preferred/fallback Event reads with exact provenance."""
        caption = _("Birth or fallback") if birth else _("Death or fallback")
        reference = person.get_birth_ref() if birth else person.get_death_ref()
        missing = []
        if reference:
            event = self.record(db, "Event", reference.ref)
            yield None
            if event is not None:
                return event, _("%(kind)s uses preferred Event [%(id)s]: %(date)s") % {
                    "kind": caption,
                    "id": event.get_gramps_id(),
                    "date": self.event_text(event),
                }
            missing.append(reference.ref)
        for position, reference in enumerate(person.get_primary_event_ref_list()):
            event = self.record(db, "Event", reference.ref)
            yield None
            if event is None:
                missing.append(reference.ref)
                continue
            fallback = (
                event.type.is_birth_fallback()
                if birth
                else event.type.is_death_fallback()
            )
            if fallback and reference.role.is_primary():
                detail = _(
                    "%(kind)s uses first native primary fallback Event [%(id)s] at primary-reference position %(position)d: %(date)s"
                ) % {
                    "kind": caption,
                    "id": event.get_gramps_id(),
                    "position": position + 1,
                    "date": self.event_text(event),
                }
                if missing:
                    detail += "\n" + _(
                        "Unavailable earlier Event handles: %s"
                    ) % ", ".join(missing)
                return event, detail
        detail = _("%s: no available preferred or native fallback Event.") % caption
        if missing:
            detail += "\n" + _("Unavailable Event handles: %s") % ", ".join(missing)
        return None, detail

    @staticmethod
    def event_text(event: Any) -> str:
        """Preserve native translated abbreviations and full displayed dates."""
        return (
            (
                _("%(abbr)s %(date)s")
                % {"abbr": event.type.get_abbreviation(), "date": get_date(event)}
            )
            if event is not None
            else ""
        )

    @staticmethod
    def walk_rows(model: Gtk.TreeStore) -> Iterator[tuple[Gtk.TreeIter, int]]:
        """Read every sorted row including collapsed branches without recursion."""
        node = model.get_iter_first()
        stack = []
        depth = 1
        while node is not None:
            yield node, depth
            sibling = model.iter_next(node)
            child = model.iter_children(node)
            if child is not None:
                stack.append((sibling, depth))
                node, depth = child, depth + 1
            elif sibling is not None:
                node = sibling
            else:
                node = None
                while stack and node is None:
                    node, depth = stack.pop()

    def publish(self, run: dict[str, Any]) -> None:
        """Swap complete trees and restore surviving exact branches and selection."""
        if self._run is not run or not self.current(run):
            return
        old = self._snapshot
        same_root = (
            old is not None and old["db"] is run["db"] and old["root"] == run["root"]
        )
        selected = self.selected()
        selected_key = selected["key"] if same_root and selected is not None else None
        collapsed = set()
        if same_root:
            for node, _depth in self.walk_rows(self.model.model):
                if self.model.model.iter_has_child(node) and not self.view.row_expanded(
                    self.model.model.get_path(node)
                ):
                    collapsed.add(self.model.model[node][5]["key"])
        sort_column, sort_order = self.model.model.get_sort_column_id()
        if sort_column is not None and sort_column >= 0:
            run["model"].set_sort_column_id(sort_column, sort_order)
        self._snapshot = run
        self._run = None
        self.model.model = run["model"]
        self.model.count = run["count"]
        self.model.sel_iter = None
        self.model.connect_model()
        self.context_label.set_text(
            _("Captured root: %s") % run["root_label"] if run["root"] else ""
        )
        if run["limit"] is not None and run["root"]:
            self.context_label.set_text(
                self.context_label.get_text()
                + "\n"
                + _("Captured global generation depth: %d") % run["limit"]
            )
        self.view.expand_all()
        for key in collapsed:
            node = run["nodes"].get(key)
            if node is not None:
                self.view.collapse_row(run["model"].get_path(node))
        if selected_key in run["nodes"]:
            node = run["nodes"][selected_key]
            self.view.get_selection().select_iter(node)
            self.view.scroll_to_cell(run["model"].get_path(node), None, False, 0, 0)
        self.set_has_data(run["count"] > 1)
        if not run["root"]:
            message = _("Choose a Person to read this lineage.")
        else:
            message = _(
                "Complete lineage: %(rows)d occurrences; %(cycles)d closing cycle edges; %(missing)d unavailable records. Repeated appearances on different branches remain separate."
            ) % {
                "rows": run["count"],
                "cycles": run["cycles"],
                "missing": run["missing"],
            }
        self.status.set_text(message)
        self.update_actions()

    def selected(self) -> dict[str, Any] | None:
        """Identify the selected relationship occurrence independently of sorting."""
        model, node = self.view.get_selection().get_selected()
        return model[node][5] if node is not None else None

    def update_actions(self) -> None:
        """Separate captured reading/copying from current saved-record actions."""
        if self._closed:
            return
        selected = self.selected()
        same_tree = (
            self._snapshot is not None
            and self.dbstate.is_open()
            and self._snapshot["db"] is self.dbstate.db
        )
        actionable = self.current(self._snapshot) and not self.uistate.busy
        person = bool(
            actionable and selected is not None and "Person" in selected["targets"]
        )
        self.refresh_button.set_sensitive(self.dbstate.is_open() and self._run is None)
        self.cancel_button.set_sensitive(
            self._run is not None or self._copy is not None
        )
        self.inspect_button.set_sensitive(bool(same_tree and selected is not None))
        self.edit_button.set_sensitive(person)
        self.active_button.set_sensitive(person)
        self.copy_button.set_sensitive(
            bool(
                same_tree
                and self._snapshot
                and self._snapshot["count"]
                and self._copy is None
            )
        )
        for reader in tuple(self._readers):
            reader.update_actions()

    def cb_selection(self, *args: Any) -> None:
        """Keep actions aligned with keyboard and pointer selection."""
        self.update_actions()

    def cb_activated(
        self, treeview: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Retain double-click Edit and add keyboard row activation."""
        treeview.get_selection().select_path(path)
        self.cb_double_click(self.view)

    def cb_double_click(self, treeview: Gtk.TreeView) -> None:
        """Open only the exact selected current Person in its native editor."""
        entry = self.selected()
        if (
            entry is None
            or "Person" not in entry["targets"]
            or self._snapshot is None
            or not self.current(self._snapshot)
            or self.uistate.busy
        ):
            return
        try:
            if (
                self.record(self._snapshot["db"], "Person", entry["targets"]["Person"])
                is None
            ):
                self.cb_saved_records()
                return
            edit_object(
                self.dbstate, self.uistate, "Person", entry["targets"]["Person"]
            )
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the exact lineage Person")
            self.status.set_text(
                _(
                    "The selected Person could not open. Complete lineage remains readable; refresh before trying again."
                )
            )
            self._revision += 1
            self.update_actions()

    def cb_edit(self, button: Gtk.Button) -> None:
        """Open the original native Person editing workflow."""
        self.cb_double_click(self.view)

    def cb_make_active(self, button: Gtk.Button) -> None:
        """Navigate using the selected exact Person and this native group."""
        entry = self.selected()
        if (
            entry is not None
            and "Person" in entry["targets"]
            and self._snapshot is not None
            and self.current(self._snapshot)
            and not self.uistate.busy
        ):
            if (
                self.record(self._snapshot["db"], "Person", entry["targets"]["Person"])
                is not None
            ):
                self.set_active("Person", entry["targets"]["Person"])

    def cb_inspect(self, *args: Any) -> None:
        """Open independent retained details for the exact lineage edge."""
        entry = self.selected()
        if (
            entry is None
            or self._snapshot is None
            or not self.dbstate.is_open()
            or self._snapshot["db"] is not self.dbstate.db
        ):
            return
        try:
            reader = LineageOccurrence(self, self._snapshot, entry)
            self._readers.append(reader)
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the captured lineage occurrence")
            self.status.set_text(
                _(
                    "Relationship details could not open. The complete lineage remains available."
                )
            )

    def cb_right_click(self, treeview: Gtk.TreeView, event: Any) -> None:
        """Keep original Edit/Copy all and exact inspection in the native menu."""
        found = treeview.get_path_at_pos(int(event.x), int(event.y))
        if found is not None:
            treeview.get_selection().select_path(found[0])
        else:
            treeview.get_selection().unselect_all()
        self.show_menu(event)

    def cb_popup_menu(self, treeview: Gtk.TreeView) -> bool:
        """Expose the same selected-row menu to keyboard users."""
        self.show_menu(None)
        return True

    def show_menu(self, event: Any) -> None:
        """Use current action sensitivity without interpreting display captions."""
        self.update_actions()
        if self.menu is not None:
            self.menu.destroy()
        menu = Gtk.Menu()
        menu.set_reserve_toggle_size(False)
        entry = self.selected()
        key = entry["key"] if entry is not None else None
        for caption, callback, sensitive in (
            (_("Edit"), self.cb_edit, self.edit_button.get_sensitive()),
            (
                _("Inspect exact relationship"),
                self.cb_inspect,
                self.inspect_button.get_sensitive(),
            ),
            (
                _("Make Person active"),
                self.cb_make_active,
                self.active_button.get_sensitive(),
            ),
            (_("Copy all"), self.cb_copy_all, self.copy_button.get_sensitive()),
        ):
            item = Gtk.MenuItem(label=caption)
            item.connect("activate", self.cb_menu_action, callback, self._snapshot, key)
            item.set_sensitive(sensitive)
            menu.append(item)
        menu.show_all()
        self.menu = menu
        if event is not None:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(
                self.view, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None
            )

    def cb_menu_action(
        self,
        item: Gtk.MenuItem,
        callback: Any,
        snapshot: dict[str, Any] | None,
        key: tuple[Any, ...] | None,
    ) -> None:
        """Bind delayed menu activation to its exact captured table and selection."""
        entry = self.selected()
        if (
            self._closed
            or snapshot is not self._snapshot
            or (key is not None and (entry is None or entry["key"] != key))
        ):
            return
        callback(item)

    def on_copy_all(self, treeview: Gtk.TreeView) -> None:
        """Preserve the original entry point and complete indented copy format."""
        self.cb_copy_all()

    def cb_copy_all(self, *args: Any) -> None:
        """Stage every captured row, including collapsed branches, before copying."""
        snapshot = self._snapshot
        if (
            self._copy is not None
            or snapshot is None
            or not self.dbstate.is_open()
            or snapshot["db"] is not self.dbstate.db
        ):
            return
        self._copy = {
            "snapshot": snapshot,
            "rows": self.walk_rows(snapshot["model"]),
            "lines": [],
            "sort_signal": snapshot["model"].connect(
                "sort-column-changed", self.cb_copy_sort_changed
            ),
        }
        self._copy_source = GLib.idle_add(self.cb_copy_batch)
        self.status.set_text(
            _(
                "Preparing Copy all. The clipboard changes only after every captured row is prepared."
            )
        )
        self.update_actions()

    def cb_copy_batch(self) -> bool:
        """Prepare a bounded slice while keeping the previous clipboard intact."""
        copy = self._copy
        if copy is None or self._closed:
            self._copy_source = 0
            return False
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                try:
                    node, depth = next(copy["rows"])
                except StopIteration:
                    text_to_clipboard("".join(copy["lines"]))
                    self._copy_source = 0
                    self.cancel_copy()
                    self.status.set_text(
                        _(
                            "Copied every captured lineage row, including collapsed branches."
                        )
                    )
                    self.update_actions()
                    return False
                row = copy["snapshot"]["model"][node]
                copy["lines"].append(
                    " " * (4 * (depth - 1))
                    + str(depth)
                    + ". "
                    + row[0]
                    + ", "
                    + row[1]
                    + "\n"
                )
                if monotonic() >= deadline:
                    break
            return True
        except Exception:
            LOG.warning("Could not finish complete lineage copy")
            self._copy_source = 0
            self.cancel_copy()
            self.status.set_text(
                _("Copy all failed. The complete lineage remains available.")
            )
            self.update_actions()
            return False

    def cb_copy_sort_changed(self, model: Gtk.TreeStore) -> None:
        """Cancel a pending copy whose captured display order changed."""
        if self._copy is not None and self._copy["snapshot"]["model"] is model:
            self.cancel_copy()
            self.status.set_text(
                _(
                    "Copy stopped because row sorting changed. Choose Copy all again for the new complete order; the clipboard is unchanged."
                )
            )
            self.update_actions()

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Request a complete fresh native reading without erasing prior rows."""
        self.cb_saved_records()

    def cb_cancel(self, button: Gtk.Button) -> None:
        """Stop replacement/copy preparation and retain previous complete rows."""
        self.interrupt()
        self.cancel_copy()
        self.status.set_text(
            _("Reading/copy stopped. Previous complete lineage remains available.")
        )
        self.update_actions()

    def cancel_copy(self) -> None:
        """Release pending copy data without replacing clipboard contents."""
        if self._copy_source:
            GLib.source_remove(self._copy_source)
            self._copy_source = 0
        if self._copy is not None:
            self._copy["snapshot"]["model"].disconnect(self._copy["sort_signal"])
            self._copy["rows"].close()
            self._copy = None

    def interrupt(self, *args: Any) -> None:
        """Close suspended native edge/Event readers at interruption."""
        if self._run is not None:
            self._run["cancelled"] = True
            self._run = None
        super().interrupt(*args)
        generator = getattr(self, "_generator", None)
        if generator is not None and getattr(generator, "gi_running", True) is False:
            generator.close()
        if not self._closed:
            self.update_actions()

    def db_changed(self) -> None:
        """Observe all saved Person, Family, supporting Event and name changes."""
        for kind in ("person", "family", "event"):
            for action in ("add", "update", "delete", "rebuild"):
                self.connect(
                    self.dbstate.db, "%s-%s" % (kind, action), self.cb_saved_records
                )
        self.connect(self.uistate, "nameformat-changed", self.cb_saved_records)

    def cb_saved_records(self, *args: Any) -> None:
        """Retire stale editor actions and schedule native replacement."""
        if not self._closed:
            self._revision += 1
            self.status.set_text(
                _(
                    "Saved records or display/depth settings changed. Captured lineage remains readable while its replacement is prepared."
                )
            )
            self.update()

    def active_changed(self, handle: PersonHandle | None) -> None:
        """Keep captured roots labelled and retire previous-root record actions."""
        self.cb_saved_records()

    def update(self, *args: Any) -> None:
        """Keep the native scheduler's inactive-instance and dirty-state contract."""
        if not self._closed:
            self.update_actions()
            super().update(*args)

    get_has_data: Callable[[PersonHandle | None], bool]

    def update_has_data(self) -> None:
        """Retain the registered native has-data behaviour for inactive instances."""
        self.set_has_data(self.get_has_data(self.get_active("Person")))

    def _db_changed(self, db: Any) -> None:
        """Erase private old-tree content before reconnecting a new database."""
        if self._closed:
            return
        if db is None or not db.is_open() or self._owner_db is not db:
            self.retire_results()
        self.disconnect_all()
        self._owner_db = db
        super()._db_changed(db)

    def _no_db(self) -> None:
        """Clear retained private readings immediately when the tree closes."""
        if not self._closed:
            self.retire_results()
            super()._no_db()

    def retire_results(self) -> None:
        """Erase pending/complete trees, relationship readers and private copies."""
        self._revision += 1
        self.interrupt()
        self.cancel_copy()
        snapshot = self._snapshot
        self._snapshot = None
        if self.menu is not None:
            self.menu.destroy()
            self.menu = None
        for reader in tuple(self._readers):
            reader.close()
        if snapshot is not None:
            snapshot["nodes"].clear()
            snapshot["model"].clear()
        self.model.clear()
        self.context_label.set_text("")
        self.set_has_data(False)
        if not self._closed:
            self.status.set_text(
                _("Choose a Person in an open tree to read this lineage.")
            )
            self.update_actions()

    def cb_dispose(self, widget: Gtk.Widget) -> None:
        """Release only this instance's readers and configuration observers."""
        self._closed = True
        self.retire_results()
        self.disconnect_all()
        for signal in self._config_signals:
            config.disconnect(signal)
        self._config_signals = []


# -------------------------------------------------------------------------
# LineageOccurrence
# -------------------------------------------------------------------------
class LineageOccurrence(ManagedWindow):
    """Retain one exact recorded relationship with native supporting editors."""

    def __init__(
        self, owner: LineageGramplet, snapshot: dict[str, Any], entry: dict[str, Any]
    ) -> None:
        """Show the captured edge and complete selectable provenance."""
        ManagedWindow.__init__(self, owner.uistate, [], self)
        self.owner = owner
        self.snapshot = snapshot
        self.entry = entry
        self._closed = False
        self._failed = False
        window = Gtk.Dialog(transient_for=self.uistate.window)
        content = window.get_content_area()
        content.set_border_width(8)
        content.set_spacing(6)
        title = Gtk.Label(label=_("Exact recorded family relationship"), xalign=0)
        content.pack_start(title, False, False, 0)
        self.set_window(window, title, _("Recorded family relationship"))
        self.setup_configs("interface.lineage-occurrence", 720, 480)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        content.pack_start(self.status, False, False, 0)
        self.detail = Gtk.TextView(editable=False, cursor_visible=True)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail.get_accessible().set_name(
            _("Captured exact Family/ChildRef relationship provenance")
        )
        self.detail.get_buffer().set_text(
            _("Captured root: %s") % snapshot["root_label"] + "\n\n" + entry["detail"]
        )
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.detail)
        content.pack_start(scroll, True, True, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(3)
        self.buttons = {}
        for kind, label in (
            ("Person", _("Open Person")),
            ("Parent", _("Open traversed Person")),
            ("Family", _("Open exact Family")),
            ("Birth", _("Open Birth/fallback Event")),
            ("Death", _("Open Death/fallback Event")),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", self.cb_open_record, kind)
            actions.add(button)
            self.buttons[kind] = button
        content.pack_start(actions, False, False, 0)
        close = Gtk.Button(label=_("Close"))
        close.connect("clicked", self.close)
        window.get_action_area().pack_end(close, False, False, 0)
        self.show()
        self.update_actions()

    def update_actions(self) -> None:
        """Retain readable provenance while disabling outdated record actions."""
        if self._closed:
            return
        current = (
            self.owner.current(self.snapshot)
            and not self._failed
            and not self.uistate.busy
        )
        for kind, button in self.buttons.items():
            button.set_sensitive(bool(current and kind in self.entry["targets"]))
        self.status.set_text(
            _(
                "This is one exact captured lineage occurrence. Record buttons use original native editors."
            )
            if current
            else _(
                "This captured occurrence is outdated or unavailable. Details remain readable; refresh the lineage before opening records from a new result."
            )
        )

    def cb_open_record(self, button: Gtk.Button, kind: str) -> None:
        """Resolve only the captured supporting handle through its native editor."""
        if (
            self._closed
            or self._failed
            or kind not in self.entry["targets"]
            or not self.owner.current(self.snapshot)
            or self.uistate.busy
        ):
            return
        record_kind = (
            "Person"
            if kind == "Parent"
            else "Event" if kind in ("Birth", "Death") else kind
        )
        handle = self.entry["targets"][kind]
        try:
            if self.owner.record(self.snapshot["db"], record_kind, handle) is None:
                self._failed = True
                self.update_actions()
                return
            edit_object(self.owner.dbstate, self.uistate, record_kind, handle)
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open exact native lineage supporting record")
            self._failed = True
            self.update_actions()

    def close(self, *args: Any) -> None:
        """Erase this independent private occurrence before closing its window."""
        if self._closed:
            return
        self._closed = True
        self.detail.get_buffer().set_text("")
        self.entry = {}
        self.snapshot = {}
        if self in self.owner._readers:
            self.owner._readers.remove(self)
        ManagedWindow.close(self, *args)
