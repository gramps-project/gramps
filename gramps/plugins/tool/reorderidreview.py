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
"""Complete native ID-renumbering review with detached allocator state."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections import Counter
from collections.abc import Generator
from copy import deepcopy
import hashlib
import logging
import pickle
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.db.generic import DbGeneric
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.utils import edit_object

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)
PREFIX_KEYS = tuple(
    "preferences.%sprefix" % code
    for code in ("i", "o", "f", "s", "c", "p", "e", "r", "n", "t", "m")
)


def peek_next_id(db: Any, kind: str, index_name: str) -> str:
    """Read the native next-ID display without advancing live allocator state."""
    index = getattr(db, index_name, 0)
    prefix = getattr(db, kind + "_prefix")
    occupied = getattr(db, "get_%s_from_gramps_id" % kind)
    candidate = prefix % index
    while occupied(candidate) is not None:
        index += 1
        candidate = prefix % index
    return candidate


# -------------------------------------------------------------------------
# IdReorderReview
# -------------------------------------------------------------------------
class IdReorderReview(ManagedWindow):
    """Review original ordered ID operations before separate namespace batches."""

    def __init__(self, owner: Any) -> None:
        """Retain the original option form and own this exact tree's review."""
        ManagedWindow.__init__(self, owner.uistate, owner.track, self)
        self.owner = owner
        self.db = owner.db
        self.dbstate = owner.dbstate
        self._closed = False
        self._retired = False
        self._writing = False
        self._revision = 0
        self._source = 0
        self._run: dict[str, Any] | None = None
        self._reader: Generator[None, None, None] | None = None
        self._plan: dict[str, Any] | None = None
        self._valid = False
        self._handlers: list[tuple[Any, int]] = []
        self._config_handlers = []
        self._settings_retry = False
        self._saved_formats: tuple[tuple[str, str], ...] | None = None
        self._settings_context: tuple[str, ...] | None = None
        self._persisting = False
        self._question = None
        self._recovery_required = False
        self._outcomes: dict[str, str] = {}
        window = Gtk.Dialog(transient_for=owner.window)
        content = window.get_content_area()
        content.set_spacing(6)
        content.set_border_width(8)
        title = Gtk.Label(label=_("Review complete Record ID changes"), xalign=0)
        content.pack_start(title, False, False, 0)
        self.set_window(window, title, _("Reorder Record IDs review"))
        self.setup_configs("interface.reorderids-review", 900, 600)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        content.pack_start(self.status, False, False, 0)
        self.model = Gtk.ListStore(int, str, str, str, str, str)
        self.tree = Gtk.TreeView(model=self.model)
        self.tree.set_search_column(2)
        self.tree.get_accessible().set_name(
            _("Complete before and after native Record IDs")
        )
        for column, label in enumerate(
            (
                _("Visit"),
                _("Record type"),
                _("Record"),
                _("Before ID"),
                _("After ID"),
                _("Outcome"),
            )
        ):
            cell = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=column)
            cell.set_sort_column_id(column)
            cell.set_resizable(True)
            self.tree.append_column(cell)
        self.tree.get_selection().connect("changed", self.cb_selection)
        self.tree.connect("row-activated", self.cb_row_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        content.pack_start(scroll, True, True, 0)
        self.detail = Gtk.TextView(editable=False, cursor_visible=True)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail.get_accessible().set_name(
            _("Exact native ID operation and exceptional-ID decisions")
        )
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_min_content_height(130)
        detail_scroll.add(self.detail)
        content.pack_start(detail_scroll, True, True, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(3)
        self.preview_button = Gtk.Button(label=_("Preview current options"))
        self.preview_button.connect("clicked", self.cb_preview)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.apply_button = Gtk.Button(label=_("Apply reviewed ID batches"))
        self.apply_button.connect("clicked", self.cb_apply)
        self.open_button = Gtk.Button(label=_("Open exact record"))
        self.open_button.connect("clicked", self.cb_open)
        self.retry_button = Gtk.Button(label=_("Retry prefix preferences only"))
        self.retry_button.connect("clicked", self.cb_retry_settings)
        self.native_button = Gtk.Button(
            label=_("Use original custom-backend operation")
        )
        self.native_button.connect("clicked", self.cb_native_backend)
        for button in (
            self.preview_button,
            self.cancel_button,
            self.apply_button,
            self.open_button,
            self.retry_button,
            self.native_button,
        ):
            actions.add(button)
        content.pack_start(actions, False, False, 0)
        close = Gtk.Button(label=_("Close"))
        close.connect("clicked", self.close)
        window.get_action_area().pack_end(close, False, False, 0)
        self.observe(
            self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed
        )
        self.observe(
            self.db,
            tuple(
                "%s-%s" % (kind, action)
                for kind, _plural in owner.xobjects
                for action in ("add", "update", "delete", "rebuild")
            ),
            self.cb_saved_records,
        )
        self.observe(self.uistate, ("nameformat-changed",), self.cb_saved_records)
        for kind, _plural in owner.xobjects:
            for field in ("active", "format", "change", "start", "step", "keep"):
                widget = owner.top.get_object("%s_%s" % (kind, field))
                self.observe(
                    widget,
                    ("changed",) if isinstance(widget, Gtk.Entry) else ("toggled",),
                    self.cb_options_changed,
                )
        self._config_handlers = [
            config.connect(key, self.cb_options_changed) for key in PREFIX_KEYS
        ]
        self.show()
        self.start_read(False)

    def observe(self, source: Any, signals: tuple[str, ...], callback: Any) -> None:
        """Disconnect each observer from its actual lifetime owner."""
        for signal in signals:
            token = source.connect(signal, callback)
            if token is not None:
                self._handlers.append((source, token))

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Keep this exact review and its children in the native Window menu."""
        return (_("ID reordering review"), _("ID reordering review"))

    def same_tree(self) -> bool:
        """Keep private result ownership tied to the original open database."""
        return bool(
            not self._closed
            and not self._retired
            and not self.owner._closed
            and not self.owner._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def options(self) -> tuple[Any, ...]:
        """Capture every original option, including inactive-category formats."""
        return tuple(
            (
                kind,
                value.active_obj,
                value.object_fmt,
                value.object_prefix,
                value.object_suffix,
                value.width_fmt,
                value.change_obj,
                value.actual_id,
                value.step_id,
                value.keep_obj,
                value.stored_prefix,
                value.stored_suffix,
            )
            for kind, value in self.owner.obj_values.items()
        )

    def prefixes(self) -> tuple[str, ...]:
        """Capture all eleven active database prefixes and preference values."""
        kinds = (
            "person",
            "media",
            "family",
            "source",
            "citation",
            "place",
            "event",
            "repository",
            "note",
            "dnatest",
            "dnamatch",
        )
        return tuple(getattr(self.db, kind + "_prefix") for kind in kinds) + tuple(
            config.get(key) for key in PREFIX_KEYS
        )

    def current(self, plan: dict[str, Any] | None) -> bool:
        """Require exact saved, option and prefix context for publication/actions."""
        return bool(
            plan is not None
            and self.same_tree()
            and plan["revision"] == self._revision
            and plan["options"] == self.options()
            and plan["prefixes"] == self.prefixes()
        )

    def supported_allocator(self, kind: str) -> bool:
        """Require the inspected native allocator and DBAPI occupancy contract."""
        checks = (
            (
                "find_next_%s_gramps_id" % kind,
                getattr(DbGeneric, "find_next_%s_gramps_id" % kind),
            ),
            (
                "get_%s_from_gramps_id" % kind,
                getattr(DbGeneric, "get_%s_from_gramps_id" % kind),
            ),
            (
                "get_%s_from_handle" % kind,
                getattr(DbGeneric, "get_%s_from_handle" % kind),
            ),
            (
                "get_%s_gramps_ids" % kind,
                getattr(DbGeneric, "get_%s_gramps_ids" % kind),
            ),
            (
                "_get_raw_%s_from_id_data" % kind,
                getattr(DbGeneric, "_get_raw_%s_from_id_data" % kind),
            ),
            ("commit_%s" % kind, getattr(DbGeneric, "commit_%s" % kind)),
            ("_get_from_handle", DbGeneric._get_from_handle),
            ("_find_next_gramps_id", DbGeneric._find_next_gramps_id),
        )
        if any(
            getattr(getattr(self.db, name), "__func__", None) is not function
            for name, function in checks
        ):
            return False
        return all(
            getattr(getattr(self.db, name), "__module__", "")
            == "gramps.plugins.db.dbapi.dbapi"
            for name in (
                "get_%s_handles" % kind,
                "_has_gramps_id",
                "_get_gramps_ids",
                "_get_raw_from_id_data",
                "_get_raw_data",
                "_commit_base",
                "_update_secondary_values",
            )
        )

    @staticmethod
    def signature(record: Any) -> bytes:
        """Retain every stored field when comparing the complete owner inventory."""
        return hashlib.sha256(pickle.dumps(record.serialize(), protocol=4)).digest()

    @staticmethod
    def label(record: Any, kind: str) -> str:
        """Use literal native identities without deriving new genealogical facts."""
        if kind == "person":
            return name_displayer.display(record)
        methods = {
            "event": "get_description",
            "place": "get_title",
            "source": "get_title",
            "citation": "get_page",
            "repository": "get_name",
            "media": "get_description",
        }
        method = methods.get(kind)
        return str(getattr(record, method)()) if method else record.get_gramps_id()

    def start_read(self, compare: bool) -> None:
        """Read a complete detached plan or compare against an accepted review."""
        if (
            not self.same_tree()
            or self._writing
            or self.uistate.busy
            or self._recovery_required
            or self._settings_retry
        ):
            return
        plan = self._plan
        if compare and (plan is None or not self.current_plan()):
            return
        self.cancel_read()
        self._outcomes.clear()
        run = {
            "revision": self._revision,
            "options": self.options(),
            "prefixes": self.prefixes(),
            "choices": (
                deepcopy(plan["choices"]) if compare and plan is not None else {}
            ),
            "compare": compare,
            "categories": {},
            "rows": [],
            "model": Gtk.ListStore(int, str, str, str, str, str),
            "conflicts": [],
            "unsupported": [],
            "cancelled": False,
        }
        self._run = run
        self._reader = self.read_plan(run)
        self.status.set_text(
            _(
                "Comparing the entire current inventory with the reviewed plan before writing."
            )
            if compare
            else _(
                "Preparing every before/after ID. Exceptional-ID choices are collected before any batch write; previous complete rows remain available."
            )
        )
        self._source = GLib.idle_add(self.cb_read_batch)
        self.update_actions()

    def cb_read_batch(self) -> bool:
        """Prepare bounded slices and publish only complete exact inventories."""
        run = self._run
        if run is None:
            self._source = 0
            return False
        try:
            if not self.current(run):
                self.cancel_read()
                return False
            deadline = monotonic() + 0.015
            for _operation in range(64):
                try:
                    reader = self._reader
                    if reader is None or self._run is not run:
                        return False
                    next(reader)
                except StopIteration:
                    if self._closed or self._run is not run:
                        return False
                    self._source = 0
                    self._run = None
                    self._reader = None
                    if not self.current(run):
                        self.update_actions()
                        return False
                    if run["compare"]:
                        if self._plan is None or self.fingerprint(
                            run
                        ) != self.fingerprint(self._plan):
                            self._valid = False
                            self.status.set_text(
                                _(
                                    "The complete ID plan changed. No batch was started; preview again."
                                )
                            )
                        else:
                            self.apply_plan(run)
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
            LOG.warning("Could not finish native ID review preparation")
            self.cancel_read()
            if self._closed:
                return False
            self._valid = False
            self.status.set_text(
                _(
                    "ID preparation could not finish. Previous complete rows remain readable; no ID batch was started."
                )
            )
            self.update_actions()
            return False

    def ask_exception(self, identifier: str) -> tuple[bool, bool]:
        """Retain explicit exceptional-ID and namespace-local apply-to-rest choices."""
        dialog = Gtk.MessageDialog(
            transient_for=self.window,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=_("Do you want to replace %s?") % identifier,
        )
        check = Gtk.CheckButton(label=_("Use this answer for the rest of the items"))
        dialog.get_content_area().pack_start(check, False, False, 6)
        dialog.show_all()
        self._question = dialog
        try:
            response = dialog.run()
            return response == Gtk.ResponseType.YES, check.get_active()
        finally:
            self._question = None
            dialog.destroy()

    def allocate(self, category: dict[str, Any]) -> Generator[None, None, str]:
        """Model native old-prefix allocation against changing multiset occupancy."""
        index = category["index"]
        identifier = category["native_prefix"] % index
        while category["occupancy"][identifier]:
            index += 1
            identifier = category["native_prefix"] % index
            yield None
        category["index"] = index + 1
        return identifier

    def operation(
        self, category: dict[str, Any], row: dict[str, Any], after: str, reason: str
    ) -> None:
        """Simulate every native commit visit, including unchanged-ID commits."""
        before = category["ids"][row["handle"]]
        category["occupancy"][before] -= 1
        category["occupancy"][after] += 1
        category["ids"][row["handle"]] = after
        category["operations"].append((row["handle"], before, after, category["index"]))
        row["after"] = after
        row["visits"].append((before, after, reason))
        row["outcome"] = (
            _("ID changed")
            if after != row["before"]
            else _("Unchanged ID; native commit retained")
        )

    def read_plan(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Reproduce handle order, exceptional rules, number formatting and duplicates."""
        for values in run["options"]:
            (
                kind,
                active,
                fmt,
                prefix,
                suffix,
                width,
                change,
                start,
                step,
                keep,
                old_prefix,
                old_suffix,
            ) = values
            handles = sorted(self.owner.obj_methods[kind][0]())
            category = {
                "native_prefix": getattr(self.db, kind + "_prefix"),
                "index": 0,
                "occupancy": Counter(),
                "ids": {},
                "operations": [],
                "records": {},
                "signatures": {},
            }
            run["categories"][kind] = category
            rows = []
            for handle in handles:
                record = self.owner.obj_methods[kind][3](handle)
                if record is None:
                    raise HandleError(_("An ID-review record became unavailable."))
                before = record.get_gramps_id()
                signature = self.signature(record)
                row = {
                    "kind": kind,
                    "handle": handle,
                    "before": before,
                    "after": before,
                    "label": self.label(record, kind),
                    "signature": signature,
                    "outcome": _("Unchanged") if active else _("Inactive; no ID write"),
                    "decision": _("No exceptional-ID decision required."),
                    "visits": [],
                }
                category["records"][handle] = deepcopy(record)
                category["signatures"][handle] = signature
                category["ids"][handle] = before
                category["occupancy"][before] += 1
                rows.append(row)
                yield None
            native_ids = Counter(getattr(self.db, "get_%s_gramps_ids" % kind)())
            if native_ids != category["occupancy"]:
                raise HandleError(
                    _(
                        "Serialized IDs and native ID indexes disagree. Repair the native index before renumbering."
                    )
                )
            if active and not self.supported_allocator(kind):
                run["unsupported"].append(kind)
                for row in rows:
                    row["outcome"] = _(
                        "Custom backend needs its own faithful ID planner"
                    )
                    yield None
            elif active:
                duplicates = []
                chosen_ids = set()
                next_number = start
                do_same = False
                response = False
                for row in rows:
                    before = row["before"]
                    match = self.owner._prob_id.match(before)
                    familiar = bool(
                        match
                        and (
                            (
                                prefix == match.groups()[0]
                                and suffix == match.groups()[2]
                            )
                            or (
                                old_prefix == match.groups()[0]
                                and old_suffix == match.groups()[2]
                            )
                            or (len(match.groups()[0]) == 1 and not match.groups()[2])
                        )
                    )
                    skip = False
                    if not familiar and not do_same:
                        choice_key = (kind, row["handle"], before)
                        if run["compare"]:
                            if choice_key not in run["choices"]:
                                raise HandleError(
                                    _("The exceptional-ID inventory changed.")
                                )
                            response, do_same = run["choices"][choice_key]
                        else:
                            response, do_same = self.ask_exception(before)
                            if not self.current(run) or self._run is not run:
                                raise HandleError(
                                    _(
                                        "The ID review changed during the exceptional-ID choice."
                                    )
                                )
                            run["choices"][choice_key] = (response, do_same)
                        skip = not response
                        row["decision"] = _(
                            "Replace exceptional ID: %(answer)s; use this answer for rest of this namespace: %(rest)s."
                        ) % {
                            "answer": _("Yes") if response else _("No"),
                            "rest": _("Yes") if do_same else _("No"),
                        }
                    elif not match and do_same and not response:
                        skip = True
                        row["decision"] = _(
                            "Skipped by the original namespace-local apply-to-rest rule for IDs without a numeric pattern."
                        )
                    elif do_same and not familiar:
                        row["decision"] = _(
                            "Processed by the original apply-to-rest rule. Numeric-pattern IDs retain the native predicate even after a previous No answer."
                        )
                    if skip:
                        row["outcome"] = _("Skipped by exceptional-ID choice")
                        yield None
                        continue
                    if change:
                        if (
                            before.startswith(prefix) and before.endswith(suffix)
                        ) or not keep:
                            after = "%s%s%s" % (
                                prefix,
                                str(next_number).zfill(width),
                                suffix,
                            )
                            self.operation(
                                category, row, after, _("Sequential Change pass")
                            )
                            next_number += step
                        else:
                            row["outcome"] = _(
                                "Kept because prefix/suffix do not match"
                            )
                    else:
                        try:
                            integer = self.owner._findint.match(before)
                            if integer is None:
                                duplicates.append(row)
                            else:
                                number = int(integer.groups()[0])
                                after = (
                                    (yield from self.allocate(category))
                                    if number > int("9" * width)
                                    else fmt % number
                                )
                                if after == before:
                                    if after in chosen_ids:
                                        duplicates.append(row)
                                    else:
                                        chosen_ids.add(after)
                                elif category["occupancy"][after]:
                                    duplicates.append(row)
                                else:
                                    self.operation(
                                        category,
                                        row,
                                        after,
                                        _("Integer-preserving first pass"),
                                    )
                                    chosen_ids.add(after)
                        except Exception:
                            duplicates.append(row)
                            row["decision"] += "\n" + _(
                                "Integer extraction or formatting failed; the original unused-ID second pass is retained."
                            )
                    yield None
                for row in duplicates:
                    after = yield from self.allocate(category)
                    self.operation(
                        category,
                        row,
                        after,
                        _("Native unused-ID second pass; captured database prefix"),
                    )
                    yield None
                touched = {operation[2] for operation in category["operations"]}
                run["conflicts"].extend(
                    (kind, identifier, category["occupancy"][identifier])
                    for identifier in touched
                    if category["occupancy"][identifier] > 1
                )
            for row in rows:
                run["rows"].append(row)
                run["model"].append(
                    [
                        len(run["rows"]),
                        _(kind.title()),
                        row["label"],
                        row["before"],
                        row["after"],
                        row["outcome"],
                    ]
                )
                yield None

    @staticmethod
    def fingerprint(plan: dict[str, Any]) -> tuple[Any, ...]:
        """Compare every owner/signature, result and ordered allocator operation."""
        return (
            plan["options"],
            plan["prefixes"],
            plan["choices"],
            tuple(
                (
                    row["kind"],
                    row["handle"],
                    row["signature"],
                    row["before"],
                    row["after"],
                    row["outcome"],
                    tuple(row["visits"]),
                )
                for row in plan["rows"]
            ),
            tuple(
                (kind, tuple(category["operations"]), category["index"])
                for kind, category in plan["categories"].items()
            ),
            tuple(plan["conflicts"]),
            tuple(plan["unsupported"]),
        )

    def publish(self, run: dict[str, Any]) -> None:
        """Retain complete before/after rows and surviving exact record selection."""
        selected = self.selected()
        selected_key = (
            (selected["kind"], selected["handle"]) if selected is not None else None
        )
        sort, order = self.model.get_sort_column_id()
        if sort is not None and sort >= 0:
            run["model"].set_sort_column_id(sort, order)
        self._plan = run
        self._outcomes.clear()
        self._valid = not run["conflicts"] and not run["unsupported"]
        self.model = run["model"]
        self.tree.set_model(self.model)
        if selected_key is not None:
            for node in self.model:
                row = run["rows"][node[0] - 1]
                if (row["kind"], row["handle"]) == selected_key:
                    self.tree.get_selection().select_iter(node.iter)
                    break
        message = _(
            "Complete review: %(rows)d records; %(visits)d original commit visits. Apply freshly compares all rows, then writes separate native namespace batches. Ordinary Undo is unavailable."
        ) % {
            "rows": len(run["rows"]),
            "visits": sum(
                len(category["operations"]) for category in run["categories"].values()
            ),
        }
        if run["conflicts"]:
            message += "\n" + _(
                "Proposed final IDs identify multiple records. Change Start/Step/Keep or formatting and preview again; Apply is disabled to protect exact record lookup."
            )
        if run["unsupported"]:
            message += "\n" + _(
                "A custom backend overrides the inspected native ID contract. A backend-specific read-only planner is required before Apply: %s"
            ) % ", ".join(run["unsupported"])
        self.status.set_text(message)
        self.cb_selection()

    def current_plan(self) -> bool:
        """Allow writing only an intact complete supported and unambiguous plan."""
        return bool(
            self._valid
            and self.current(self._plan)
            and self._run is None
            and not self._writing
        )

    def selected(self) -> dict[str, Any] | None:
        """Retain exact row identity through visual sorting."""
        model, node = self.tree.get_selection().get_selected()
        return (
            self._plan["rows"][model[node][0] - 1]
            if node is not None and self._plan is not None
            else None
        )

    def cb_selection(self, *args: Any) -> None:
        """Explain the literal ID history, decision and every original commit visit."""
        row = self.selected()
        if row is None:
            self.detail.get_buffer().set_text("")
        else:
            text = (
                _(
                    "Record type: %(kind)s\nRecord: %(label)s\nExact handle: %(handle)s\nBefore ID: %(before)s\nAfter ID: %(after)s\nOutcome: %(outcome)s\n%(decision)s"
                )
                % row
            )
            for index, (before, after, reason) in enumerate(row["visits"]):
                text += "\n" + _(
                    "Commit visit %(visit)d: %(before)s → %(after)s; %(reason)s"
                ) % {
                    "visit": index + 1,
                    "before": before,
                    "after": after,
                    "reason": reason,
                }
            if row["kind"] in self._outcomes:
                text += "\n" + self._outcomes[row["kind"]]
            self.detail.get_buffer().set_text(text)
        self.update_actions()

    def update_actions(self) -> None:
        """Keep reading, exact editing, explicit writing and settings retry separate."""
        if self._closed:
            return
        idle = self.same_tree() and not self._writing and not self.uistate.busy
        self.preview_button.set_sensitive(
            idle
            and self._run is None
            and not self._settings_retry
            and not self._recovery_required
        )
        self.cancel_button.set_sensitive(self._run is not None)
        self.apply_button.set_sensitive(
            idle and self.current_plan() and not self.db.readonly
        )
        self.open_button.set_sensitive(
            idle
            and self._run is None
            and self.current(self._plan)
            and self.selected() is not None
        )
        self.retry_button.set_sensitive(
            idle and self._settings_retry and self.settings_owned()
        )
        self.native_button.set_sensitive(
            idle
            and self._run is None
            and not self.db.readonly
            and not self._recovery_required
            and not self._settings_retry
            and self.current(self._plan)
            and self._plan is not None
            and bool(self._plan["unsupported"])
            and not self._plan["conflicts"]
        )

    def cb_preview(self, *args: Any) -> None:
        """Rebuild a complete plan from every current original option."""
        self.start_read(False)

    def cb_apply(self, button: Gtk.Button) -> None:
        """Freshly compare the entire reviewed plan before starting any batch."""
        if self.current_plan() and not self.db.readonly:
            self.start_read(True)

    def cb_native_backend(self, button: Gtk.Button) -> None:
        """Retain custom backends through their explicitly chosen original route."""
        plan = self._plan
        if (
            plan is None
            or not self.current(plan)
            or self._run is not None
            or self._writing
            or self._recovery_required
            or self._settings_retry
            or self.db.readonly
            or self.uistate.busy
            or not plan["unsupported"]
            or plan["conflicts"]
        ):
            return
        dialog = Gtk.MessageDialog(
            transient_for=self.window,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text=_("Run the original custom-backend ID operation?"),
        )
        dialog.format_secondary_text(
            _(
                "This backend's allocation/lookup methods cannot be reproduced by the "
                "detached planner. The captured rows are an inventory, not its before/after "
                "prediction. The original tool will use the current options and backend "
                "methods, with its exceptional-ID questions and separate namespace batches. "
                "Ordinary Undo is unavailable."
            )
        )
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        self._question = dialog
        try:
            response = dialog.run()
        finally:
            self._question = None
            dialog.destroy()
        if (
            response != Gtk.ResponseType.OK
            or not self.current(plan)
            or self.db.readonly
            or self.uistate.busy
        ):
            return
        self._writing = True
        self._valid = False
        self.update_actions()
        problems = []
        try:
            self.owner._execute()
        except Exception:
            LOG.warning("Original custom-backend ID operation did not finish")
            self._recovery_required = True
            problems.append(
                _(
                    "The original backend operation did not finish. Earlier namespace "
                    "writes may remain; failed-namespace rollback is not assumed. "
                    "Close the tool and inspect/reopen the tree before further work."
                )
            )
        else:
            self._saved_formats = tuple(
                (kind, values[2]) for values in plan["options"] for kind in (values[0],)
            )
            self._settings_context = plan["prefixes"]
            try:
                self.persist_prefixes()
            except Exception:
                self._settings_retry = True
                problems.append(
                    _(
                        "The original ID operation returned, but prefix preferences did not finish. Only an owned prefix retry is available."
                    )
                )
        finally:
            self._writing = False
            self._revision += 1
        if self.same_tree():
            self.status.set_text(
                "\n".join(problems)
                if problems
                else _(
                    "The original custom-backend operation returned normally. Captured "
                    "rows remain a pre-write inventory; preview again to read saved IDs."
                )
            )
            self.update_actions()

    def apply_plan(self, plan: dict[str, Any]) -> None:
        """Retain original per-namespace batch semantics without GTK dispatch."""
        if (
            not self.current(plan)
            or not self._valid
            or self.db.readonly
            or self.uistate.busy
        ):
            return
        self._writing = True
        self._valid = False
        self.update_actions()
        saved = []
        failed = None
        problems = []
        disabled = False
        attempted = 0
        returned = 0
        index_name = None
        try:
            self.db.disable_signals()
            disabled = True
            for kind, _plural in self.owner.xobjects:
                category = plan["categories"][kind]
                active = self.owner.obj_values[kind].active_obj
                failed = kind
                attempted = 0
                returned = 0
                index_name = None
                with DbTxn(
                    _("Reorder %s IDs ...") % kind, self.db, batch=True
                ) as transaction:
                    if active:
                        index_name = self.owner.id_index_name(kind)
                        setattr(self.db, index_name, 0)
                        commit = self.owner.obj_methods[kind][1]
                        for handle, before, after, index in category["operations"]:
                            record = category["records"][handle]
                            if record.get_gramps_id() != before:
                                raise HandleError(
                                    _(
                                        "A native ID operation no longer matches its reviewed predecessor."
                                    )
                                )
                            setattr(self.db, index_name, index)
                            record.set_gramps_id(after)
                            attempted += 1
                            commit(record, transaction)
                            returned += 1
                        setattr(self.db, index_name, category["index"])
                saved.append((kind, len(category["operations"])))
                self._outcomes[kind] = _(
                    "Namespace batch returned normally; %(visits)d original commit visits. Final allocator counter: %(counter)s."
                ) % {
                    "visits": len(category["operations"]),
                    "counter": (
                        str(getattr(self.db, index_name))
                        if index_name
                        else _("Unchanged; inactive namespace")
                    ),
                }
                failed = None
        except Exception:
            LOG.warning("Native ID namespace batches did not all finish")
            problems.append(
                _(
                    "Namespace %s did not finish cleanly. Earlier completed namespaces remain saved; inspect the failed namespace before previewing another batch. Backend batch rollback is not assumed."
                )
                % (failed or _("unknown"))
            )
            self._recovery_required = True
            if failed is not None:
                self._outcomes[failed] = _(
                    "Namespace failed: %(attempted)d commit calls attempted, %(returned)d returned. Saved state is uncertain; rollback is not assumed. Live allocator counter: %(counter)s. Close this tool and inspect/reopen the tree before another batch."
                ) % {
                    "attempted": attempted,
                    "returned": returned,
                    "counter": (
                        str(getattr(self.db, index_name))
                        if index_name
                        else _("No counter reset attempted")
                    ),
                }
        finally:
            if disabled:
                try:
                    self.db.enable_signals()
                except Exception:
                    LOG.warning("Could not restore native signals after ID batches")
                    problems.append(
                        _(
                            "Native database signals could not be restored. Do not repeat Apply; reopen the tree before further editing."
                        )
                    )
                    self._recovery_required = True
            self._writing = False
            self._revision += 1
        try:
            self.db.request_rebuild()
        except Exception:
            LOG.warning("Native ID batches finished with a display rebuild failure")
            problems.append(
                _(
                    "The display could not rebuild. Completed namespace writes are retained; do not repeat Apply to refresh a view."
                )
            )
        if failed is None and len(saved) == len(self.owner.xobjects):
            self._saved_formats = tuple(
                (kind, values[2]) for values in plan["options"] for kind in (values[0],)
            )
            self._settings_context = plan["prefixes"]
            try:
                self.persist_prefixes()
            except Exception:
                LOG.warning("Native IDs saved but prefix settings did not finish")
                self._settings_retry = True
                problems.append(
                    _(
                        "ID batches were saved, but prefix preferences did not finish. Retry prefix preferences only; do not repeat Apply."
                    )
                )
                if not self.settings_owned():
                    problems.append(
                        _(
                            "Prefix context changed outside this attempt. Retry is disabled to preserve newer preferences; reconcile them in Preferences."
                        )
                    )
        if self.same_tree():
            summary = _(
                "Completed native namespace batches (commit visits): %s. The retained rows show the reviewed plan; ordinary Undo remains unavailable."
            ) % "; ".join("%s: %d" % item for item in saved)
            self.status.set_text(
                summary + ("\n" + "\n".join(problems) if problems else "")
            )
            self.cb_selection()
            self.update_actions()

    def settings_owned(self) -> bool:
        """Prevent a saved batch's retry from replacing intervening prefix edits."""
        return bool(
            self.same_tree()
            and self._settings_context is not None
            and self.prefixes() == self._settings_context
        )

    def persist_prefixes(self) -> None:
        """Persist changed formats, including inactive categories, separately from IDs."""
        if not self.settings_owned():
            raise HandleError(_("Prefix preferences changed after this ID batch."))
        self._persisting = True
        try:
            changed = False
            for kind, fmt in self._saved_formats or ():
                key = "preferences.%sprefix" % self.owner.prefix_code(kind)
                if fmt != self.owner.obj_values[kind].stored_fmt:
                    if not self.settings_owned() or self._settings_context is None:
                        raise HandleError(
                            _("Prefix preferences changed during this save.")
                        )
                    context = list(self._settings_context)
                    context[len(PREFIX_KEYS) + PREFIX_KEYS.index(key)] = fmt
                    self._settings_context = tuple(context)
                    config.set(key, fmt)
                    changed = True
            if not self.settings_owned():
                raise HandleError(_("Prefix preferences changed during this save."))
            if changed:
                saved = config.save_with_result()
                if self._settings_context is None or not self.settings_owned():
                    raise HandleError(_("Prefix preferences changed during this save."))
                preferences = self._settings_context[len(PREFIX_KEYS) :]
                database_prefixes = tuple(
                    DbGeneric._validated_id_prefix(fmt, code)
                    for fmt, code in zip(
                        preferences,
                        ("I", "O", "F", "S", "C", "P", "E", "R", "N", "T", "M"),
                    )
                )
                self._settings_context = database_prefixes + preferences
                self.db.set_prefixes(*preferences)
                if not saved:
                    raise OSError(_("Prefix preferences could not be saved."))
                if not self.settings_owned():
                    raise HandleError(_("Database prefixes changed during this save."))
            self._settings_retry = False
        finally:
            self._persisting = False

    def cb_retry_settings(self, button: Gtk.Button) -> None:
        """Retry only the exact saved batch's prefix formats, without ID writes."""
        if (
            not self.settings_owned()
            or not self._settings_retry
            or self._writing
            or self.uistate.busy
        ):
            return
        try:
            self.persist_prefixes()
            self.status.set_text(
                _(
                    "Prefix preferences saved. No ID batch was repeated. Preview again before another renumbering."
                )
            )
        except Exception:
            LOG.warning("Prefix-only ID settings retry did not finish")
            self.status.set_text(
                _(
                    "Prefix preferences still could not be saved. The ID batch was not repeated; repair the settings destination before retrying."
                )
            )
        self.update_actions()

    def cb_open(self, button: Gtk.Button) -> None:
        """Use the selected exact native editor while the complete review is current."""
        row = self.selected()
        if (
            row is None
            or not self.current(self._plan)
            or self._writing
            or self._run is not None
            or self.uistate.busy
        ):
            return
        try:
            record = self.owner.obj_methods[row["kind"]][3](row["handle"])
            if record is None or self.signature(record) != row["signature"]:
                raise HandleError(_("The selected ID-review record changed."))
            edit_object(self.dbstate, self.uistate, row["kind"].title(), row["handle"])
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the exact native ID-review record")
            self._valid = False
            self.status.set_text(
                _(
                    "The exact reviewed record could not open. Previous rows remain readable; preview again."
                )
            )
            self.update_actions()

    def cb_row_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Bind keyboard activation to the actual activated row."""
        tree.get_selection().select_path(path)
        self.cb_open(self.open_button)

    def cb_saved_records(self, *args: Any) -> None:
        """Retire mixed-state plans and retain their complete literal explanations."""
        if not self._closed and not self._writing and not self._persisting:
            self._revision += 1
            self._valid = False
            self.cancel_read()
            self.status.set_text(
                _(
                    "Saved records or display changed. Captured ID rows remain readable; preview again before opening or writing."
                )
            )
            self.update_actions()

    def cb_options_changed(self, *args: Any) -> None:
        """Retire changed options/prefix context without erasing complete rows."""
        if not self._closed and not self._writing and not self._persisting:
            self._valid = False
            self.cancel_read()
            self.status.set_text(
                _(
                    "Options or prefix preferences changed. Captured rows remain readable; preview again before Apply."
                )
            )
            if self._settings_retry and not self.settings_owned():
                self.status.set_text(
                    _(
                        "Newer prefix preferences are retained. Prefix-only retry is disabled; reconcile the saved ID batch's prefixes in Preferences."
                    )
                )
            self.update_actions()

    def cb_tree_changed(self, *args: Any) -> None:
        """Retire the tool's original tree and erase all private review data."""
        if not self._closed:
            self._retired = True
            self.owner._retired = True
            self.owner.top.get_object("reorder_ok").set_sensitive(False)
            self.close()

    def cb_cancel(self, button: Gtk.Button) -> None:
        """Stop current preparation while retaining the previous complete plan."""
        self.cancel_read()
        self.status.set_text(
            _(
                "ID reading stopped. Previous complete rows remain available; no batch was started."
            )
        )
        self.update_actions()

    def cancel_read(self) -> None:
        """Release pending staged records/models and stop their GTK callback."""
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        reader = self._reader
        self._reader = None
        if self._run is not None:
            self._run["cancelled"] = True
            self._run = None
        if reader is not None and not getattr(reader, "gi_running", False):
            reader.close()

    def close(self, *args: Any) -> bool:
        """Erase private plans, choices and callbacks without changing any IDs."""
        if self._closed or self._writing:
            return True
        self._closed = True
        if self._question is not None:
            self._question.response(Gtk.ResponseType.CANCEL)
        self.cancel_read()
        for source, token in self._handlers:
            source.disconnect(token)
        self._handlers.clear()
        for token in self._config_handlers:
            config.disconnect(token)
        self._config_handlers.clear()
        self.model.clear()
        self.detail.get_buffer().set_text("")
        self._plan = None
        self._saved_formats = None
        self._settings_context = None
        self._outcomes.clear()
        if self.owner._review is self:
            self.owner._review = None
        ManagedWindow.close(self, *args)
        return True
