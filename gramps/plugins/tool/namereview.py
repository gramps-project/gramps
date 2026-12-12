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
"""Retained exact Name proposals for original native batch tools."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Generator, Hashable, Iterator
from copy import deepcopy
import hashlib
import logging
import pickle
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gui.display import display_help
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.plug import tool
from gramps.gui.utils import edit_object

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# NameBatchReview
# -------------------------------------------------------------------------
class NameBatchReview(tool.BatchTool, ManagedWindow):
    """Keep complete name proposals and original explicit batch semantics."""

    help_page: str
    help_section: str

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any,
        label: str,
        geometry: str,
        width: int,
        height: int,
    ) -> None:
        """Capture the original tree and retain the native Undo-history warning."""
        self.label = label
        tool.BatchTool.__init__(self, dbstate, user, options_class, name)
        if self.fail:
            return
        ManagedWindow.__init__(self, user.uistate, [], self.__class__)
        self.dbstate = dbstate
        self.cb = callback
        self._closed = False
        self._retired = False
        self._writing = False
        self._recovery_required = False
        self._revision = 0
        self._source = 0
        self._reader: Generator[None, None, None] | None = None
        self._run: dict[str, Any] | None = None
        self._plan: dict[str, Any] | None = None
        self._valid = False
        self._marks: dict[Hashable, bool] = {}
        self._handlers: list[tuple[Any, int]] = []
        self._outcome = ""
        window = Gtk.Dialog()
        self.content = window.get_content_area()
        self.content.set_border_width(8)
        self.content.set_spacing(6)
        title = Gtk.Label(label=label, xalign=0)
        self.content.pack_start(title, False, False, 0)
        self.set_window(window, title, label)
        self.setup_configs(geometry, width, height)
        self.settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.content.pack_start(self.settings_box, False, False, 0)
        self.description = Gtk.Label(xalign=0)
        self.description.set_line_wrap(True)
        self.content.pack_start(self.description, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.content.pack_start(self.status, False, False, 0)
        self.model = Gtk.ListStore(bool, int, str, str, str, str, str)
        self.list = Gtk.TreeView(model=self.model)
        self.list.set_search_column(3)
        self.list.get_accessible().set_name(_("Complete original Name proposals"))
        self.toggle = Gtk.CellRendererToggle()
        self.toggle.connect("toggled", self.cb_toggled)
        self.list.append_column(Gtk.TreeViewColumn(_("Select"), self.toggle, active=0))
        for column, caption in (
            (2, _("ID / group")),
            (3, _("Current Name")),
            (4, _("Type")),
            (5, _("Original value")),
            (6, _("Proposed value")),
        ):
            cell = Gtk.TreeViewColumn(caption, Gtk.CellRendererText(), text=column)
            cell.set_resizable(True)
            cell.set_sort_column_id(column)
            self.list.append_column(cell)
        self.list.get_selection().connect("changed", self.cb_selection)
        self.list.connect("row-activated", self.cb_row_activated)
        self.list.connect("key-press-event", self.cb_key)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.list)
        self.content.pack_start(scroll, True, True, 0)
        self.detail = Gtk.TextView(editable=False, cursor_visible=True)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail.get_accessible().set_name(
            _("Combined selected Name changes and exact affected occurrences")
        )
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_min_content_height(160)
        detail_scroll.add(self.detail)
        self.content.pack_start(detail_scroll, True, True, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(3)
        self.refresh_button = Gtk.Button(label=_("Read complete proposals"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.open_button = Gtk.Button(label=_("Open exact Person"))
        self.open_button.connect("clicked", self.cb_open)
        for button in (self.refresh_button, self.cancel_button, self.open_button):
            actions.add(button)
        self.content.pack_start(actions, False, False, 0)
        help_button = Gtk.Button(label=_("Help"))
        help_button.connect("clicked", self.cb_help)
        close_button = Gtk.Button(label=_("Cancel / close"))
        close_button.connect("clicked", self.close)
        self.apply_button = Gtk.Button(label=_("Accept reviewed changes and close"))
        self.apply_button.connect("clicked", self.cb_apply)
        for button in (help_button, close_button, self.apply_button):
            window.get_action_area().pack_start(button, False, False, 0)
        self.observe(dbstate, ("database-changed", "no-database"), self.cb_tree_changed)
        self.observe(
            self.db,
            tuple(
                "person-" + action for action in ("add", "update", "delete", "rebuild")
            ),
            self.cb_records_changed,
        )
        self.observe(self.uistate, ("nameformat-changed",), self.cb_records_changed)

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Expose the exact original tool in the native Window menu."""
        return (self.label, self.label)

    def observe(self, owner: Any, signals: tuple[str, ...], callback: Any) -> None:
        """Retain observer tokens on their actual lifetime owners."""
        for signal in signals:
            token = owner.connect(signal, callback)
            if token is not None:
                self._handlers.append((owner, token))

    def same_tree(self) -> bool:
        """Keep every private proposal tied to the captured open database."""
        return bool(
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    @staticmethod
    def signature(person: Any) -> bytes:
        """Compare all saved fields before using a detached Person for writes."""
        return hashlib.sha256(pickle.dumps(person.serialize(), protocol=4)).digest()

    def current(self, plan: dict[str, Any] | None) -> bool:
        """Refuse mixed saved state or changed extraction settings."""
        return bool(
            plan is not None
            and self.same_tree()
            and plan["revision"] == self._revision
            and plan["settings"] == self.settings()
        )

    def settings(self) -> tuple[Any, ...]:
        """Return specialised tool settings, with no settings for capitalisation."""
        return ()

    def prepare(self, run: dict[str, Any]) -> Iterator[None]:
        """Require the specialised original proposal algorithm."""
        raise NotImplementedError

    def proposed(
        self, run: dict[str, Any], handle: Any, marks: dict[Any, bool]
    ) -> Any | None:
        """Require the specialised original action-order transformation."""
        raise NotImplementedError

    def inspect(self, run: dict[str, Any], row: dict[str, Any]) -> str:
        """Explain a specialised exact proposal and its combined marked result."""
        raise NotImplementedError

    def start_read(self, compare: bool = False) -> None:
        """Stage a complete replacement while retaining previous proposals/marks."""
        if (
            not self.same_tree()
            or self._writing
            or self._recovery_required
            or self.uistate.busy
        ):
            return
        if compare and not (self._valid and self.current(self._plan)):
            return
        self.cancel_read()
        run = {
            "revision": self._revision,
            "settings": self.settings(),
            "compare": compare,
            "rows": [],
            "records": {},
            "inventory": [],
            "marks": dict(self._marks),
            "operations": [],
            "catalogue": (),
            "model": Gtk.ListStore(bool, int, str, str, str, str, str),
        }
        self._run = run
        self._reader = self.read_complete(run)
        self.status.set_text(
            _(
                "Comparing all current saved People and the exact selected Name plan before writing."
            )
            if compare
            else _(
                "Reading complete original Name proposals. Previous complete rows and marks remain available."
            )
        )
        self._source = GLib.idle_add(self.cb_read_batch)
        self.update_actions()

    def read_complete(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Stage native proposals, choices and all combined Person operations."""
        yield from self.prepare(run)
        for index, row in enumerate(run["rows"]):
            marked = run["marks"].get(row["key"], True)
            run["marks"][row["key"]] = marked
            run["model"].append(
                [
                    marked,
                    index,
                    row["id"],
                    row["name"],
                    row["type"],
                    row["before"],
                    row["after"],
                ]
            )
            yield None
        for handle in run["records"]:
            proposed = self.proposed(run, handle, run["marks"])
            if proposed is not None:
                run["operations"].append((handle, proposed))
            yield None

    @staticmethod
    def fingerprint(run: dict[str, Any]) -> tuple[Any, ...]:
        """Compare complete source inventory, native candidates and marked writes."""
        return (
            run["settings"],
            run["catalogue"],
            tuple(run["inventory"]),
            tuple(
                (
                    row["key"],
                    row["id"],
                    row["name"],
                    row["type"],
                    row["before"],
                    row["after"],
                )
                for row in run["rows"]
            ),
        )

    def cb_read_batch(self) -> bool:
        """Yield bounded preparation slices and publish only a complete result."""
        run = self._run
        reader = self._reader
        if run is None or reader is None:
            return False
        try:
            if not self.current(run):
                self.cancel_read()
                self.update_actions()
                return False
            deadline = monotonic() + 0.015
            for _operation in range(64):
                try:
                    next(reader)
                except StopIteration:
                    if self._run is not run or not self.current(run):
                        return False
                    self._run = None
                    self._reader = None
                    self._source = 0
                    if run["compare"]:
                        if self._plan is not None and self.fingerprint(
                            run
                        ) == self.fingerprint(self._plan):
                            self.apply_complete(run)
                        else:
                            self._valid = False
                            self.status.set_text(
                                _(
                                    "The complete saved Name plan changed. No batch started; read proposals again."
                                )
                            )
                    else:
                        self.publish(run)
                    self.update_actions()
                    return False
                if self._run is not run or not self.current(run):
                    reader.close()
                    return False
                if monotonic() >= deadline:
                    break
            return True
        except Exception:
            LOG.warning("Native Name proposal preparation did not finish")
            self.cancel_read()
            if not self._closed:
                self._valid = False
                self.status.set_text(
                    _(
                        "Name preparation could not finish. Previous complete proposals and marks remain; no batch started. Correct extraction settings or unavailable records, then read again."
                    )
                )
                self.update_actions()
            return False

    def publish(self, run: dict[str, Any]) -> None:
        """Replace complete rows while restoring surviving exact selection/marks."""
        selected = self.selected()
        key = selected["key"] if selected is not None else None
        sort, order = self.model.get_sort_column_id()
        if sort is not None and sort >= 0:
            run["model"].set_sort_column_id(sort, order)
        self._plan = run
        self._marks = {row["key"]: run["marks"][row["key"]] for row in run["rows"]}
        self.model = run["model"]
        self.list.set_model(self.model)
        if key is not None:
            for node in self.model:
                if run["rows"][node[1]]["key"] == key:
                    self.list.get_selection().select_iter(node.iter)
                    break
        self._valid = True
        self._outcome = ""
        self.status.set_text(
            _(
                "Complete review: %(people)d People read; %(rows)d proposal rows. Select a row for combined before/after Names. Accept freshly compares the complete saved inventory, then uses the original native batch without ordinary Undo."
            )
            % {
                "people": len(run["inventory"]),
                "rows": len(run["rows"]),
            }
        )
        self.cb_selection()

    def selected(self) -> dict[str, Any] | None:
        """Resolve stable row identity independently of display sorting."""
        model, node = self.list.get_selection().get_selected()
        return (
            self._plan["rows"][model[node][1]]
            if node is not None and self._plan
            else None
        )

    @staticmethod
    def name_text(name: Any) -> str:
        """Read complete literal Name fields and every recorded surname component."""
        fields = (
            (_("Given name"), name.get_first_name()),
            (_("Title", "Person"), name.get_title()),
            (_("Nickname"), name.get_nick_name()),
            (_("Family nickname"), name.get_family_nick_name()),
            (_("Call name"), name.get_call_name()),
            (_("Suffix"), name.get_suffix()),
            (_("Name type"), str(name.get_type())),
            (_("Group as"), name.get_group_as()),
            (_("Sort as"), str(name.get_sort_as())),
            (_("Display as"), str(name.get_display_as())),
            (_("Private"), _("Yes") if name.get_privacy() else _("No")),
            (_("Recorded date"), str(name.get_date_object())),
            (_("Citation handles"), ", ".join(name.get_citation_list())),
            (_("Note handles"), ", ".join(name.get_note_list())),
        )
        text = "\n".join("%s: %s" % field for field in fields)
        for position, surname in enumerate(name.get_surname_list()):
            text += "\n" + _(
                "Surname component %(position)d: prefix [%(prefix)s]; surname [%(surname)s]; connector [%(connector)s]; primary %(primary)s; origin %(origin)s"
            ) % {
                "position": position + 1,
                "prefix": surname.get_prefix(),
                "surname": surname.get_surname(),
                "connector": surname.get_connector(),
                "primary": _("Yes") if surname.get_primary() else _("No"),
                "origin": str(surname.get_origintype()),
            }
        return text

    def cb_selection(self, *args: Any) -> None:
        """Show the complete combined result of all currently marked actions."""
        row = self.selected()
        self.detail.get_buffer().set_text(
            self.inspect(self._plan, row)
            + ("\n" + self._outcome if self._outcome else "")
            if row is not None and self._plan is not None
            else ""
        )
        self.update_actions()

    def cb_toggled(self, cell: Gtk.CellRendererToggle, path: str) -> None:
        """Retain every original per-action/group mark without writing data."""
        if self._writing or self._run is not None or self._plan is None:
            return
        node = self.model.get_iter(path)
        row = self._plan["rows"][self.model[node][1]]
        marked = not self.model[node][0]
        self.model[node][0] = marked
        self._marks[row["key"]] = marked
        for occurrence in self.model:
            if self._plan["rows"][occurrence[1]]["key"] == row["key"]:
                occurrence[0] = marked
        self.cb_selection()

    def cb_key(self, tree: Gtk.TreeView, event: Any) -> bool:
        """Toggle the actual keyboard-selected proposal with Space."""
        if event.keyval == Gdk.KEY_space:
            model, node = tree.get_selection().get_selected()
            if node is not None:
                self.cb_toggled(self.toggle, model.get_path(node).to_string())
                return True
        return False

    def update_actions(self) -> None:
        """Keep explicit writing, reading and native editing ownership separate."""
        if self._closed:
            return
        idle = (
            self.same_tree()
            and not self._writing
            and self._run is None
            and not self.uistate.busy
        )
        self.settings_box.set_sensitive(not self._writing and self._run is None)
        self.refresh_button.set_sensitive(idle and not self._recovery_required)
        self.cancel_button.set_sensitive(self._run is not None)
        self.toggle.set_property("activatable", not self._writing and self._run is None)
        self.apply_button.set_sensitive(
            idle
            and self._valid
            and self.current(self._plan)
            and self._plan is not None
            and bool(self._plan["rows"])
            and not self.db.readonly
            and not self._recovery_required
        )
        row = self.selected()
        self.open_button.set_sensitive(
            idle
            and self.current(self._plan)
            and row is not None
            and bool(row.get("handle"))
        )

    def cb_refresh(self, *args: Any) -> None:
        """Rebuild complete proposals from the current native settings."""
        self.start_read()

    def cb_cancel(self, *args: Any) -> None:
        """Stop preparation while retaining previous complete rows and marks."""
        self.cancel_read()
        self.status.set_text(
            _(
                "Name reading stopped. Previous complete proposals and marks remain; no batch started."
            )
        )
        self.update_actions()

    def cb_apply(self, *args: Any) -> None:
        """Compare the entire current saved inventory before an explicit batch."""
        if self._valid and self.current(self._plan) and not self.db.readonly:
            self.start_read(True)

    def apply_complete(self, run: dict[str, Any]) -> None:
        """Write original candidate visits and retain precise post-write outcomes."""
        if (
            not self.current(run)
            or not self._valid
            or self.db.readonly
            or self.uistate.busy
        ):
            return
        self._writing = True
        self._valid = False
        self.update_actions()
        disabled = False
        attempted = returned = 0
        saved = False
        problems = []
        try:
            self.db.disable_signals()
            disabled = True
            with DbTxn(self.label, self.db, batch=True) as transaction:
                for _handle, person in run["operations"]:
                    attempted += 1
                    self.db.commit_person(person, transaction)
                    returned += 1
            saved = True
        except Exception:
            LOG.warning("Original native Name batch did not finish")
            self._recovery_required = True
            problems.append(
                _(
                    "The batch did not finish. %(attempted)d Person commits attempted, %(returned)d returned; saved state is uncertain and rollback is not assumed. Close this tool and inspect/reopen the tree before another batch."
                )
                % {"attempted": attempted, "returned": returned}
            )
        finally:
            if disabled:
                try:
                    self.db.enable_signals()
                except Exception:
                    self._recovery_required = True
                    problems.append(
                        _(
                            "Database signals could not be restored. Reopen the tree before further editing."
                        )
                    )
            self._revision += 1
        try:
            self.db.request_rebuild()
        except Exception:
            problems.append(
                _(
                    "The display could not rebuild; repeating the saved Name batch is not a refresh action."
                )
            )
        if saved and callable(self.cb):
            try:
                self.cb()
            except Exception:
                problems.append(
                    _(
                        "Names were saved, but the original completion callback failed. Do not repeat the batch to refresh a view."
                    )
                )
        self._writing = False
        if self._retired:
            self.close()
        elif self.same_tree():
            self._outcome = (
                _(
                    "Native Name batch returned normally: %d Person commit visits; ordinary Undo unavailable."
                )
                % returned
                if saved
                else _("Native Name batch did not finish.")
            )
            if problems:
                self._outcome += "\n" + "\n".join(problems)
            self.status.set_text(self._outcome)
            self.cb_selection()
            if saved and not problems:
                self.close()

    def cb_open(self, *args: Any) -> None:
        """Open an exact captured Person rather than a matching later name."""
        row = self.selected()
        if (
            row is None
            or not row.get("handle")
            or self._plan is None
            or not self.current(self._plan)
            or self._writing
            or self._run
            or self.uistate.busy
        ):
            return
        try:
            handle = row["handle"]
            record = self.db.get_person_from_handle(handle)
            if record is None or self.signature(record) != self.signature(
                self._plan["records"][handle]
            ):
                raise HandleError(_("The captured Name owner changed."))
            edit_object(self.dbstate, self.uistate, "Person", handle)
        except WindowActiveError:
            return
        except Exception:
            self._valid = False
            self.status.set_text(
                _(
                    "The exact captured Person could not open. Read proposals again before another action."
                )
            )
            self.update_actions()

    def cb_row_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Use the actual activated occurrence for native Person editing."""
        tree.get_selection().select_path(path)
        self.cb_open()

    def cb_help(self, *args: Any) -> None:
        """Retain the specialised original native manual route."""
        display_help(self.help_page, self.help_section)

    def cb_records_changed(self, *args: Any) -> None:
        """Retain stale complete proposals while retiring their record actions."""
        if not self._closed and not self._writing:
            self._revision += 1
            self._valid = False
            self.cancel_read()
            self.status.set_text(
                _(
                    "Saved People or display changed. Captured proposals and marks remain readable; read again before opening or writing."
                )
            )
            self.update_actions()

    def cb_settings_changed(self, *args: Any) -> None:
        """Retain proposals and choices through recoverable regex/settings edits."""
        if not self._closed and not self._writing:
            self._valid = False
            self.cancel_read()
            self.status.set_text(
                _(
                    "Extraction settings changed. Captured rows remain; read complete proposals before Accept."
                )
            )
            self.update_actions()

    def cb_tree_changed(self, *args: Any) -> None:
        """Erase all private Name proposals on original-tree retirement."""
        if not self._closed:
            self._retired = True
            self.close()

    def cancel_read(self) -> None:
        """Release staged Persons and close any suspended native iterator."""
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        reader = self._reader
        self._reader = None
        self._run = None
        if reader is not None and not getattr(reader, "gi_running", False):
            reader.close()

    def close(self, *args: Any) -> bool:
        """Release observers and exact private captures without accepting changes."""
        if self._closed or self._writing:
            return True
        self._closed = True
        self.cancel_read()
        for owner, token in self._handlers:
            owner.disconnect(token)
        self._handlers.clear()
        self.model.clear()
        self.detail.get_buffer().set_text("")
        self._marks.clear()
        self._plan = None
        ManagedWindow.close(self, *args)
        return True
