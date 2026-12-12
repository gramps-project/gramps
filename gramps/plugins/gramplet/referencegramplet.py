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
"""Retain complete native reference tables and their exact authoring context."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable, Iterator
from copy import deepcopy
import logging
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.plug import Gramplet
from gramps.gen.proxy.cache import CacheProxyDb
from gramps.gen.types import PrimaryObjectHandle
from gramps.gen.utils.db import navigation_label
from gramps.gui.listmodel import ListModel
from gramps.gui.mediaattachments import attachment_edit_error
from gramps.gui.utils import edit_object

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# ReferenceGramplet
# -------------------------------------------------------------------------
class ReferenceGramplet(Gramplet):
    """Share native table lifetimes while keeping each reference type independent."""

    root_kind = "Person"
    record_kind = "Person"
    edit_label = ""
    reference_label = ""
    observed_kinds: tuple[str, ...] = ("person", "family", "event", "place")
    model: ListModel
    build_gui: Callable[[], Gtk.TreeView]
    get_has_data: Callable[[Any], bool]

    def init(self) -> None:
        """Keep original persistent columns beside explicit reference actions."""
        self._closed = False
        self._owner_db: DbReadBase | None = None
        self._revision = 0
        self._run: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None
        self._menu: Gtk.Menu | None = None
        self._publishing = False
        self._config_signals: list[int] = []
        self.db: CacheProxyDb | None = None
        self.tree = self.build_gui()
        self.tree.set_search_column(1)
        self.tree.get_selection().connect("changed", self.cb_selection)
        self.tree.connect("row-activated", self.cb_activated)
        self.tree.connect("popup-menu", self.cb_popup_menu)
        self.tree.get_accessible().set_name(self.table_name())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.context = Gtk.Label(xalign=0)
        self.context.set_line_wrap(True)
        self.context.set_selectable(True)
        self.context.set_max_width_chars(64)
        box.pack_start(self.status, False, False, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(3)
        self.refresh_button = Gtk.Button(label=_("Refresh complete reading"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.edit_button = Gtk.Button(label=self.edit_label)
        self.edit_button.connect("clicked", self.cb_edit)
        self.actions_button = Gtk.Button(label=_("Reference actions"))
        self.actions_button.connect("clicked", self.cb_actions)
        for button in (
            self.refresh_button,
            self.cancel_button,
            self.edit_button,
            self.actions_button,
        ):
            actions.add(button)
        box.pack_start(actions, False, False, 0)
        box.pack_start(self.tree, True, True, 0)
        box.pack_start(self.context, False, False, 0)
        self.gui.WIDGET = box
        container = self.gui.get_container_widget()
        container.remove(self.gui.textview)
        container.add(box)
        box.connect("destroy", self.cb_dispose)
        box.show_all()
        self.tree.restore_column_size()
        self._config_signals = [
            config.connect(key, self.cb_saved_records)
            for key in (
                "preferences.date-format",
                "preferences.invalid-date-format",
                "preferences.age-display-precision",
                "preferences.place-format",
            )
        ]
        self.status.set_text(_("Choose a record in an open tree."))
        self.update_actions()

    def table_name(self) -> str:
        """Name the keyboard table without changing native registration titles."""
        return self.gui.title

    def on_save(self) -> None:
        """Keep the original persistent-column preference owner."""
        self.tree.save_column_info()

    @staticmethod
    def record(db: Any, kind: str, handle: PrimaryObjectHandle | None) -> Any:
        """Retain missing references without hiding native backend failures."""
        if not handle:
            return None
        try:
            return getattr(db, "get_%s_from_handle" % kind.lower())(handle)
        except HandleError:
            return None

    @staticmethod
    def identity(db: Any, kind: str, record: Any) -> str:
        """Use native names and literal saved IDs as captured context."""
        label, _object = navigation_label(db, kind, record)
        return _("%(name)s [%(id)s]") % {
            "name": label or "",
            "id": record.get_gramps_id(),
        }

    def current(self, snapshot: dict[str, Any] | None) -> bool:
        """Bind actions and publication to the original tree, root and revision."""
        return bool(
            snapshot is not None
            and not self._closed
            and self.dbstate.is_open()
            and snapshot["db"] is self.dbstate.db
            and snapshot["db"].is_open()
            and snapshot["revision"] == self._revision
            and snapshot["root"] == self.get_active(self.root_kind)
        )

    def read_rows(self, run: dict[str, Any], root: Any) -> Iterator[None]:
        """Stage type-specific complete rows on the native GTK scheduler."""
        raise NotImplementedError

    def staging_model(self) -> Gtk.ListStore | Gtk.TreeStore:
        """Let native grouped readers retain their original tree model shape."""
        return Gtk.ListStore(*self.model.mylist)

    def main(self) -> Iterator[bool]:
        """Keep the previous complete reading while a replacement is prepared."""
        if self._closed or not self.dbstate.is_open():
            return
        run = {
            "db": self.dbstate.db,
            "root": self.get_active(self.root_kind),
            "revision": self._revision,
            "model": self.staging_model(),
            "rows": {},
            "owners": [],
            "missing_owners": [],
            "count": 0,
            "missing": 0,
            "root_signature": None,
            "root_label": "",
            "cancelled": False,
        }
        self._run = run
        self.db = CacheProxyDb(run["db"])
        self.status.set_text(
            _("Preparing a complete reading. Previous complete rows remain available.")
        )
        self.update_actions()
        reader = None
        try:
            root = self.record(self.db, self.root_kind, run["root"])
            if root is not None:
                run["root_signature"] = deepcopy(root.serialize())
                run["root_label"] = self.identity(self.db, self.root_kind, root)
            reader = self.read_rows(run, root)
            while self._run is run and not run["cancelled"] and self.current(run):
                deadline = monotonic() + 0.015
                for _operation in range(40):
                    try:
                        next(reader)
                    except StopIteration:
                        self.publish(run)
                        return
                    if monotonic() >= deadline:
                        break
                self.status.set_text(
                    _("Preparing complete reading: %d reference rows.") % run["count"]
                )
                yield True
        except Exception:
            LOG.warning("Could not finish native reference reading")
            self.status.set_text(
                _(
                    "Reading failed. Previous complete rows remain available; no record was changed."
                )
            )
        finally:
            try:
                close = getattr(reader, "close", None)
                if close is not None:
                    close()
            finally:
                if self._run is run:
                    self._run = None
                    self.db = None
                self.update_actions()

    def append_row(
        self, run: dict[str, Any], values: list[str], entry: dict[str, Any]
    ) -> None:
        """Keep the hidden exact payload independent of table sorting."""
        entry["snapshot"] = run
        node = run["model"].append(values + [entry])
        run["rows"][entry["key"]] = node
        run["count"] += 1
        if entry.get("record_signature") is None:
            run["missing"] += 1

    def capture_owner(
        self, run: dict[str, Any], kind: str, owner: Any, occurrence: int | None
    ) -> dict[str, Any]:
        """Keep repeated owner-list occurrences, including owners with no rows."""
        target = {
            "kind": kind,
            "handle": owner.handle,
            "occurrence": occurrence,
            "signature": deepcopy(owner.serialize()),
            "label": self.identity(self.db, kind, owner),
        }
        run["owners"].append(target)
        return target

    def publish(self, run: dict[str, Any]) -> None:
        """Attach only complete rows and restore an unchanged exact occurrence."""
        if not self.current(run) or run["cancelled"]:
            return
        selected = self.selected()
        key = selected["key"] if selected is not None else None
        old = self._snapshot
        sort_column, direction = self.model.model.get_sort_column_id()
        if sort_column is not None and sort_column >= 0:
            run["model"].set_sort_column_id(sort_column, direction)
        self._publishing = True
        try:
            self._snapshot = run
            self.model.model = run["model"]
            self.model.count = run["count"]
            self.model.idmap = {}
            self.model.sel_iter = None
            self.model.connect_model()
            if (
                selected is not None
                and old is not None
                and old["root"] == run["root"]
                and key in run["rows"]
            ):
                node = run["rows"][key]
                replacement = run["model"].get_value(node, self.model.data_index)
                if self.selection_signature(selected) == self.selection_signature(
                    replacement
                ):
                    self.tree.get_selection().select_iter(node)
                    self.tree.scroll_to_cell(run["model"].get_path(node))
            self.set_has_data(run["count"] > 0)
            summary = _(
                "Complete reading: %(count)d reference rows; %(missing)d linked records unavailable.\nRoot: %(root)s"
            ) % {
                "count": run["count"],
                "missing": run["missing"],
                "root": run["root_label"] or _("No active record"),
            }
            if run["missing_owners"]:
                summary += "\n" + "\n".join(run["missing_owners"])
            self.status.set_text(summary)
            self.publish_content(run)
        finally:
            self._publishing = False
            self.cb_selection()

    def selection_signature(self, entry: dict[str, Any]) -> Any:
        """Restore selection only when the exact copied reference still matches."""
        return entry["target"].reference.serialize()

    def publish_content(self, run: dict[str, Any]) -> None:
        """Attach any type-specific complete reading beside the native table."""

    def retire_content(self) -> None:
        """Erase any type-specific private display when the originating tree retires."""

    def selected(self) -> dict[str, Any] | None:
        """Read selection payload from the attached model, never a sorted index."""
        model, node = self.tree.get_selection().get_selected()
        if node is not None:
            entry = model.get_value(node, self.model.data_index)
            return entry if isinstance(entry, dict) else None
        return None

    def cb_selection(self, *args: Any) -> None:
        """Expose the recorded owner, occurrence and reference-specific details."""
        if self._publishing:
            return
        entry = self.selected()
        self.context.set_text(entry["detail"] if entry is not None else "")
        self.update_actions()

    def update_actions(self) -> None:
        """Leave captured rows readable while retiring unavailable authoring."""
        if not hasattr(self, "edit_button"):
            return
        entry = self.selected()
        manager = self.uistate.viewmanager
        readable = bool(
            self.current(self._snapshot)
            and manager is not None
            and manager.hpane.get_sensitive()
        )
        self.edit_button.set_sensitive(
            readable and entry is not None and entry.get("record_signature") is not None
        )
        self.actions_button.set_sensitive(
            self._snapshot is not None and not self._closed
        )
        self.refresh_button.set_sensitive(not self._closed and self.dbstate.is_open())
        self.cancel_button.set_sensitive(self._run is not None)

    def fresh_owner(self, snapshot: dict[str, Any], target: dict[str, Any]) -> Any:
        """Resolve captured root and owner signatures before native dispatch."""
        if not self.current(snapshot):
            self.status.set_text(
                _(
                    "This reading is out of date. Refresh before opening a record or reference."
                )
            )
            return None
        root = self.record(snapshot["db"], self.root_kind, snapshot["root"])
        owner = self.record(snapshot["db"], target["kind"], target["handle"])
        if (
            root is None
            or root.serialize() != snapshot["root_signature"]
            or owner is None
            or owner.serialize() != target["signature"]
        ):
            self.status.set_text(
                _(
                    "The captured root or owner changed or is unavailable. Refresh the complete reading."
                )
            )
            return None
        return owner

    def run_action(
        self,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        owner_target: dict[str, Any] | None = None,
    ) -> None:
        """Recheck original identities at activation, including nested native dialogs."""
        target = owner_target or (entry["owner"] if entry is not None else None)
        try:
            if target is None or self.fresh_owner(snapshot, target) is None:
                return
            manager = self.uistate.viewmanager
            if manager is None:
                self.status.set_text(_("The native record manager is unavailable."))
                return
            if operation in ("owner", "record"):
                error = (
                    ""
                    if manager.hpane.get_sensitive()
                    else _("Wait for the current operation to finish.")
                )
            else:
                error = attachment_edit_error(manager, snapshot["db"])
            if not error:
                error = self.dispatch(manager, snapshot, entry, operation, target)
            if error:
                self.status.set_text(error)
        except WindowActiveError:
            self.status.set_text(
                _("Finish the open native record editor before continuing.")
            )
        except Exception:
            LOG.warning("Could not dispatch native reference action")
            self.status.set_text(
                _(
                    "The native action could not finish. Inspect any open editor before retrying; separately saved records may remain saved."
                )
            )
        self.update_actions()

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Keep shared-record editing separate from each owned reference."""
        if operation == "owner":
            edit_object(self.dbstate, self.uistate, target["kind"], target["handle"])
            return ""
        if operation == "record" and entry is not None:
            record = self.record(snapshot["db"], self.record_kind, entry["handle"])
            if record is None or record.serialize() != entry["record_signature"]:
                return _(
                    "The linked record changed or is unavailable. Refresh the reading."
                )
            edit_object(self.dbstate, self.uistate, self.record_kind, entry["handle"])
            return ""
        return _("This reference action is unavailable.")

    def cb_edit(self, *args: Any) -> None:
        """Edit the captured shared record through its original native editor."""
        entry = self.selected()
        if entry is not None:
            self.run_action(entry["snapshot"], entry, "record")

    def cb_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Keep double-click and Return activation on the shared record."""
        self.cb_edit()

    def menu_actions(self, entry: dict[str, Any]) -> list[tuple[str, str, bool]]:
        """Describe exact reference operations without accepting native drafts."""
        return []

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Supply contextual native creation/reuse actions, including empty owners."""

    def menu_item(
        self,
        menu: Gtk.Menu,
        label: str,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        enabled: bool,
        target: dict[str, Any] | None = None,
    ) -> None:
        """Bind a menu command to its original payload rather than later selection."""
        item = Gtk.MenuItem(label=label)
        item.set_sensitive(enabled)

        def cb_activate(widget: Gtk.MenuItem) -> None:
            """Dispatch the exact command captured when the menu was built."""
            self.run_action(snapshot, entry, operation, target)

        item.connect("activate", cb_activate)
        menu.append(item)

    def build_menu(self) -> Gtk.Menu:
        """Build a keyboard-accessible action menu for the complete reading."""
        if self._menu is not None:
            self._menu.destroy()
        menu = Gtk.Menu()
        self._menu = menu
        snapshot = self._snapshot
        entry = self.selected()
        manager = self.uistate.viewmanager
        readable = bool(
            self.current(snapshot)
            and manager is not None
            and manager.hpane.get_sensitive()
        )
        writable = readable and not self.dbstate.db.readonly
        if snapshot is not None:
            if entry is not None:
                self.menu_item(
                    menu,
                    self.edit_label,
                    snapshot,
                    entry,
                    "record",
                    readable and entry["record_signature"] is not None,
                )
                self.menu_item(
                    menu, _("Edit reference owner"), snapshot, entry, "owner", readable
                )
                for label, operation, available in self.menu_actions(entry):
                    self.menu_item(
                        menu, label, snapshot, entry, operation, writable and available
                    )
                menu.append(Gtk.SeparatorMenuItem())
            self.add_menu_actions(menu, snapshot, entry)
        menu.show_all()
        return menu

    def cb_actions(self, button: Gtk.Button) -> None:
        """Refresh action targets when the visible menu button is opened."""
        self.build_menu().popup_at_widget(
            button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None
        )

    def cb_popup_menu(self, tree: Gtk.TreeView) -> bool:
        """Open the same captured commands with Shift-F10 or the Menu key."""
        self.build_menu().popup_at_widget(
            tree, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None
        )
        return True

    def cb_right_click(self, tree: Gtk.TreeView, event: Any) -> None:
        """Select the pointed row before capturing its menu commands."""
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if hit is None:
            tree.get_selection().unselect_all()
        else:
            tree.get_selection().select_path(hit[0])
        self.build_menu().popup_at_pointer(event)

    def cb_refresh(self, *args: Any) -> None:
        """Explicitly retry complete reading after cancellation or a failed read."""
        self.update()

    def cb_cancel(self, *args: Any) -> None:
        """Cancel preparation without accepting incomplete rows or changing records."""
        if self._run is not None:
            self._run["cancelled"] = True
            self._run = None
            self.interrupt()
            if self._generator is not None and not self._generator.gi_running:
                self._generator.close()
            self.db = None
            self.status.set_text(
                _("Reading cancelled. Previous complete rows remain available.")
            )
            self.update_actions()

    def db_changed(self) -> None:
        """Observe every saved field used by native reference table display."""
        for kind in self.observed_kinds:
            for action in ("add", "update", "delete", "rebuild"):
                self.connect(
                    self.dbstate.db, "%s-%s" % (kind, action), self.cb_saved_records
                )
        self.connect(self.uistate, "nameformat-changed", self.cb_saved_records)
        if self.root_kind != "Person":
            self.connect_signal(self.root_kind, self.cb_saved_records)

    def cb_saved_records(self, *args: Any) -> None:
        """Retire stale actions and schedule a complete native replacement."""
        if not self._closed:
            self._revision += 1
            self.status.set_text(
                _(
                    "Saved records or display settings changed. Captured rows remain readable while replacement is prepared."
                )
            )
            self.update()

    def active_changed(self, handle: PrimaryObjectHandle | None) -> None:
        """Keep the captured root visible until its new complete reading is ready."""
        self.cb_saved_records()

    def update(self, *args: Any) -> None:
        """Preserve native inactive-instance scheduling and close interrupted drafts."""
        if self._closed:
            return
        if self._run is not None:
            self.cb_cancel()
        self.update_actions()
        super().update(*args)

    def update_has_data(self) -> None:
        """Keep native tab visibility based on saved references, including missing links."""
        if not self.dbstate.is_open():
            self.set_has_data(False)
            return
        root = self.record(
            self.dbstate.db, self.root_kind, self.get_active(self.root_kind)
        )
        self.set_has_data(self.get_has_data(root))

    def _db_changed(self, db: Any) -> None:
        """Erase old-tree private readings before reconnecting native observers."""
        if self._closed:
            return
        if db is None or not db.is_open() or self._owner_db is not db:
            self.retire_results()
        self.disconnect_all()
        self._owner_db = db
        super()._db_changed(db)

    def _no_db(self) -> None:
        """Clear captured private identities immediately when the original tree closes."""
        if not self._closed:
            self.retire_results()
            super()._no_db()

    def retire_results(self) -> None:
        """Retire menus, partial models and complete readings without record writes."""
        self._revision += 1
        self.cb_cancel()
        snapshot = self._snapshot
        self._snapshot = None
        if snapshot is not None:
            snapshot["rows"].clear()
            snapshot["owners"].clear()
            snapshot["missing_owners"].clear()
            snapshot["model"].clear()
            snapshot["root_signature"] = None
            snapshot["root_label"] = ""
        if self._menu is not None:
            self._menu.destroy()
            self._menu = None
        self.model.clear()
        self.retire_content()
        self.context.set_text("")
        self.set_has_data(False)
        if not self._closed:
            self.status.set_text(_("Choose a record in an open tree."))
            self.update_actions()

    def cb_dispose(self, widget: Gtk.Widget) -> None:
        """Release this instance's retained readings and configuration observers."""
        self._closed = True
        self.retire_results()
        self.disconnect_all()
        for signal in self._config_signals:
            config.disconnect(signal)
        self._config_signals = []
