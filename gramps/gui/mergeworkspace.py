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
"""Comparison presentation for the eleven native record merge controllers."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import logging
from collections.abc import Callable
from copy import deepcopy
from functools import wraps
from pathlib import Path
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import Note, PrimaryObject
from gramps.gen.utils.db import navigation_label

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)

REFERENCE_BATCH_SIZE = 40
REFERENCE_TIME_BUDGET = 0.008

MERGE_RECORDS = {
    "person": ("pr1", "pr2"),
    "family": ("fy1", "fy2"),
    "event": ("ev1", "ev2"),
    "place": ("pl1", "pl2"),
    "source": ("src1", "src2"),
    "citation": ("citation1", "citation2"),
    "repository": ("rp1", "rp2"),
    "media": ("mo1", "mo2"),
    "note": ("no1", "no2"),
    "dnatest": ("dt1", "dt2"),
    "dnamatch": ("dm1", "dm2"),
}


def present_merge(managed: Any) -> None:
    """Bind native saved-record review in both modes and enhance Modern dialogs."""
    glade = getattr(managed, "_gladeobj", None)
    if glade is None:
        return
    stem = Path(glade.filename).stem
    kind = stem.removeprefix("merge")
    if kind not in MERGE_RECORDS or not any(
        parent.__module__ == "gramps.gui.merge." + stem
        for parent in type(managed).__mro__
    ):
        return
    if not getattr(managed, "merge_review", None):
        name_comparison_fields(glade)
        managed.merge_review = MergeReview(managed, kind)
    if config.get("interface.modern-workspace") and not getattr(
        managed, "merge_workspace", None
    ):
        managed.merge_workspace = MergeWorkspace(managed, kind)


def name_comparison_fields(builder: Gtk.Builder) -> None:
    """Distinguish values and choices by record, without copying private values."""
    for widget in builder.get_objects():
        if not isinstance(widget, (Gtk.Entry, Gtk.TextView)):
            continue
        key = Gtk.Buildable.get_name(widget)
        if not key or key[-1] not in ("1", "2"):
            continue
        field, number = key[:-1], int(key[-1])
        choice = builder.get_object(f"{field}_btn{number}")
        if choice is None:
            if field != "text":
                continue
            title = _("Context information")
        else:
            title = (choice.get_label() or "").replace("_", "").rstrip(":")
            choice.get_accessible().set_name(
                _("%(field)s: use record %(number)d")
                % {"field": title, "number": number}
            )
        widget.get_accessible().set_name(
            _("Record %(number)d: %(field)s") % {"number": number, "field": title}
        )
    for number in (1, 2):
        identity = builder.get_object(f"handle_btn{number}")
        if identity is not None:
            identity.get_accessible().set_name(_("Keep record %d identity") % number)


def allow_reviewed_merge(managed: Any) -> bool:
    """Reject a stale comparison before any native field mutation or merge query."""
    review = getattr(managed, "merge_review", None)
    return review is not None and review.allow_apply()


def reviewed_merge(action: Callable[..., None]) -> Callable[..., None]:
    """Guard the complete native callback and keep failed merges recoverable."""

    @wraps(action)
    def cb_reviewed(managed: Any, *args: Any, **kwargs: Any) -> None:
        """Keep cursor cleanup and fresh review around the original merge query."""
        if not allow_reviewed_merge(managed):
            return
        review = managed.merge_review
        try:
            action(managed, *args, **kwargs)
        except Exception as error:
            LOG.exception("Native merge did not finish for %s", review.kind)
            review.stale = True
            review.show_problem(
                _(
                    "The merge did not finish. Reopen the saved records to review their current state before trying again.\n%s"
                )
                % (str(error) or type(error).__name__)
            )
        finally:
            review.applying = False
            managed.uistate.set_busy_cursor(False)

    return cb_reviewed


def value_text(widget: Gtk.Widget) -> str:
    """Read existing comparison widgets without replacing styled buffers."""
    if isinstance(widget, (Gtk.Entry, Gtk.Label)):
        return widget.get_text()
    if isinstance(widget, Gtk.TextView):
        buffer = widget.get_buffer()
        return str(buffer.get_text(*buffer.get_bounds(), True))
    if isinstance(widget, Gtk.Container):
        return "\n".join(value_text(child) for child in widget.get_children())
    return ""


def label(text: str, style: str = "", selectable: bool = True) -> Gtk.Label:
    """Create selectable, wrapping text that does not dictate window width."""
    widget = Gtk.Label(label=text, xalign=0, yalign=0)
    widget.set_line_wrap(True)
    widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    widget.set_max_width_chars(45)
    widget.set_selectable(selectable)
    if not selectable:
        widget.set_can_focus(False)
    if style:
        widget.get_style_context().add_class(style)
    return widget


# -------------------------------------------------------------------------
# MergeReview
# -------------------------------------------------------------------------
class MergeReview:
    """Bind a comparison to saved records and offer deliberate fresh re-review."""

    def __init__(self, managed: Any, kind: str) -> None:
        """Capture exact reviewed objects before either controller mutates them."""
        self.managed = managed
        self.kind = kind
        self.dbstate = managed.dbstate
        self.database = self.dbstate.db
        records = tuple(getattr(managed, name) for name in MERGE_RECORDS[kind])
        self.handles = tuple(record.handle for record in records)
        self.snapshots = tuple(deepcopy(record.serialize()) for record in records)
        self.stale = False
        self.live = True
        self.applying = False
        self.connections: list[tuple[Any, int]] = []
        self.apply = managed.get_widget(("object" if kind == "media" else kind) + "_ok")
        self.status = label("", selectable=True)
        self.status.set_no_show_all(True)
        self.refresh = Gtk.Button(label=_("Reopen fresh merge review"))
        self.refresh.set_tooltip_text(
            _(
                "Reload both saved records and their references. Previous field choices will be reset."
            )
        )
        self.refresh.set_no_show_all(True)
        self.refresh.connect("clicked", self.cb_reopen)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(self.status, False, False, 0)
        box.pack_start(self.refresh, False, False, 0)
        root = managed.get_widget("vbox1")
        root.pack_start(box, False, False, 0)
        root.reorder_child(box, 1)
        managed.window.connect("destroy", self.cb_destroy)
        for signal in ("database-changed", "no-database"):
            self.connections.append(
                (self.dbstate, self.dbstate.connect(signal, self.cb_changed))
            )
        signals = getattr(self.database, "__signals__", {})
        for record_kind in (*MERGE_RECORDS, "tag"):
            for operation in ("add", "update", "delete", "rebuild"):
                signal = "%s-%s" % (record_kind, operation)
                if signal in signals:
                    self.connections.append(
                        (self.database, self.database.connect(signal, self.cb_changed))
                    )
        if self.database.readonly:
            self.show_problem(_("This family tree is read-only."), reopen=False)

    def show_problem(self, message: str, reopen: bool = True) -> None:
        """Keep the existing comparison visible without silently accepting new data."""
        if not self.live:
            return
        self.status.set_text(message)
        self.status.show()
        self.apply.set_sensitive(False)
        self.refresh.set_visible(reopen)

    def cb_changed(self, *args: Any) -> None:
        """Invalidate displayed fields and relationship context after saved tree changes."""
        if not self.live or self.applying:
            return
        self.stale = True
        same_tree = self.dbstate.db is self.database and self.database.is_open()
        self.show_problem(
            (
                _(
                    "Saved records or references changed. Reopen a fresh review before merging."
                )
                if same_tree
                else _(
                    "The original family tree is no longer open. Start a new merge in the current tree."
                )
            ),
            reopen=same_tree,
        )
        workspace = getattr(self.managed, "merge_workspace", None)
        if workspace is not None:
            workspace.cb_cancel_references()
        if self.kind == "person":
            self.managed.get_widget("expander2").set_sensitive(False)

    def current_records(self) -> tuple[PrimaryObject, PrimaryObject] | None:
        """Resolve both typed targets through the original active database view."""
        if self.dbstate.db is not self.database or not self.database.is_open():
            return None
        getter = self.database.method("get_%s_from_handle", self.kind)
        records = tuple(getter(handle) for handle in self.handles)
        return records if all(record is not None for record in records) else None

    def allow_apply(self) -> bool:
        """Compare complete saved payloads immediately before native merge execution."""
        if not self.live:
            return False
        if self.applying:
            return False
        if self.managed.uistate.busy:
            self.show_problem(
                _("Wait for the current operation to finish, then reopen the review.")
            )
            return False
        if self.dbstate.db is not self.database or not self.database.is_open():
            self.show_problem(
                _("The original family tree is no longer open."), reopen=False
            )
            return False
        if self.database.readonly:
            self.show_problem(_("This family tree is read-only."), reopen=False)
            return False
        if self.stale:
            self.show_problem(
                _(
                    "Saved records or references changed. Reopen a fresh review before merging."
                )
            )
            return False
        try:
            records = self.current_records()
        except HandleError:
            records = None
        except Exception as error:
            LOG.exception("Could not read reviewed merge targets")
            self.show_problem(
                _("The merge targets could not be read: %s")
                % (str(error) or type(error).__name__)
            )
            return False
        if (
            records is None
            or tuple(record.serialize() for record in records) != self.snapshots
        ):
            self.stale = True
            self.show_problem(
                _(
                    "A reviewed record changed or is unavailable. Reopen a fresh review before merging."
                )
            )
            return False
        self.applying = True
        return True

    def cb_reopen(self, button: Gtk.Button) -> None:
        """Rebuild all native choices and relationship review from saved records."""
        if not self.live:
            return
        if self.managed.uistate.busy:
            self.show_problem(
                _("Wait for the current operation to finish, then reopen the review.")
            )
            return
        try:
            records = self.current_records()
        except Exception as error:
            LOG.exception("Could not reload merge comparison")
            self.show_problem(
                _("Could not reload the merge comparison: %s")
                % (str(error) or type(error).__name__)
            )
            return
        if records is None:
            self.show_problem(
                _(
                    "One or both records are unavailable in the original tree. Close this review and select records again."
                ),
                reopen=False,
            )
            return
        managed = self.managed
        kwargs: dict[str, Any] = {}
        if self.kind == "person":
            kwargs["cb_update"] = managed.update
            kwargs["expand_context_info"] = managed.get_widget(
                "expander2"
            ).get_expanded()
        elif self.kind == "place":
            kwargs["callback"] = managed.callback
        parent_track = list(managed.track[:-1])
        managed.close()
        try:
            type(managed)(
                self.dbstate, managed.uistate, parent_track, *self.handles, **kwargs
            )
        except WindowActiveError:
            pass
        except Exception as error:
            LOG.exception("Could not reopen native merge review")
            from gramps.gui.dialog import ErrorDialog

            ErrorDialog(
                _("Cannot reopen merge review"),
                _(
                    "The saved records were not merged. Select them again to reopen their review.\n%s"
                )
                % (str(error) or type(error).__name__),
                parent=managed.uistate.window,
            )

    def cb_destroy(self, *args: Any) -> None:
        """Release record observers and retire a closed comparison's targets."""
        self.live = False
        for owner, ident in self.connections:
            if owner is self.dbstate or owner.is_open():
                owner.disconnect(ident)
        self.connections.clear()


# -------------------------------------------------------------------------
# MergeWorkspace
# -------------------------------------------------------------------------
class MergeWorkspace:
    """Reuse native decisions, callbacks and merge queries in a review layout."""

    def __init__(self, managed: Any, kind: str) -> None:
        """Build review and references around the populated native widgets."""
        self.managed = managed
        self.kind = kind
        self.database: DbReadBase = (
            managed.database if hasattr(managed, "database") else managed.dbstate.db
        )
        names = MERGE_RECORDS[kind]
        self.records: tuple[PrimaryObject, PrimaryObject] = (
            getattr(managed, names[0]),
            getattr(managed, names[1]),
        )
        self.fields: list[tuple[str, Gtk.RadioButton, Gtk.Widget, Gtk.Widget]] = []
        self.references_loaded = False
        self.reference_loading = False
        self.reference_cancelled = False
        self.reference_load_source = 0
        self.reference_sections: list[dict[str, Any]] = []
        self.reference_section_index = 0
        self.root = managed.get_widget("vbox1")
        self.root.set_spacing(12)
        self.root.set_border_width(20)
        self.root.get_style_context().add_class("gramps-merge-workspace")
        parent = self.root.get_parent()
        parent.remove(self.root)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.root)
        parent.pack_start(scroll, True, True, 0)
        managed.titlelabel.set_halign(Gtk.Align.START)
        managed.titlelabel.set_xalign(0)
        managed.titlelabel.get_style_context().add_class("gramps-merge-title")
        self.root.child_set_property(managed.titlelabel, "padding", 0)
        intro = managed.get_widget("label2")
        intro.set_xalign(0)
        intro.set_halign(Gtk.Align.FILL)
        intro.set_line_wrap(True)
        identities = Gtk.Box(spacing=12)
        old_choices = managed.get_widget("handle_btn1").get_parent()
        choice_position = self.root.get_children().index(old_choices)
        for number in (1, 2):
            choice = managed.get_widget("handle_btn%d" % number)
            old_choices.remove(choice)
            identities.pack_start(choice, True, True, 0)
            choice.set_halign(Gtk.Align.FILL)
            choice.get_style_context().add_class("gramps-merge-identity")
        self.root.remove(old_choices)
        self.root.pack_start(identities, False, False, 0)
        self.root.reorder_child(identities, choice_position)
        expander = managed.get_widget("expander1")
        expander.set_label(_("Compare fields"))
        expander.set_expanded(True)
        self.proposed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.proposed.get_style_context().add_class("gramps-merge-proposed")
        self._build_fields()
        self.root.pack_start(self.proposed, False, False, 0)
        if kind == "person":
            # Keep the full native context and its lazy loader below the result.
            context = managed.get_widget("expander2")
            self.root.reorder_child(context, -1)
            for name in ("scrolledwindow1", "scrolledwindow2"):
                managed.get_widget(name).set_min_content_height(180)
        self.references = Gtk.Expander(label=_("Review linked records and references"))
        self.reference_content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8
        )
        self.reference_retry_button = Gtk.Button(label=_("Retry reference review"))
        self.reference_retry_button.set_no_show_all(True)
        self.reference_retry_button.connect("clicked", self.cb_retry_references)
        self.reference_content.pack_start(self.reference_retry_button, False, False, 0)
        self.reference_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self.reference_content.pack_start(self.reference_body, False, False, 0)
        self.references.add(self.reference_content)
        self.references.connect("notify::expanded", self.cb_references)
        managed.window.connect("destroy", self.cb_cancel_references)
        self.root.pack_start(self.references, False, False, 0)
        self.root.pack_start(
            label(
                _(
                    "Changes apply to this family tree. Review the chosen fields before merging. The merge can be reversed using Undo."
                ),
                selectable=False,
            ),
            False,
            False,
            0,
        )
        apply = managed.get_widget(("object" if kind == "media" else kind) + "_ok")
        apply.set_label(_("Merge records"))
        apply.get_style_context().add_class("suggested-action")
        if self.database.readonly:
            apply.set_sensitive(False)
            self.root.pack_start(
                label(_("This family tree is read-only."), selectable=False),
                False,
                False,
                0,
            )
        managed.get_widget("handle_btn1").connect("toggled", self.cb_decision)
        self.cb_decision()
        width, height = managed.window.get_size()
        managed.window.resize(max(width, 1000), max(height, 700))

    def _build_fields(self) -> None:
        """Retain every native field/radio and add explicit status and decisions."""
        grid = self.managed.get_widget("table1")
        note_choice = (
            self.managed.get_widget("text_btn1") if self.kind == "note" else None
        )
        rows: dict[int, dict[int, Gtk.Widget]] = {}
        for child in grid.get_children():
            row = grid.child_get_property(child, "top-attach")
            column = grid.child_get_property(child, "left-attach")
            rows.setdefault(row, {})[column] = child
        # Keep unfamiliar future layouts intact rather than dropping any fields.
        if any(
            set(columns) != {0, 1, 2, 3}
            or not isinstance(columns[0], Gtk.RadioButton)
            or not isinstance(columns[2], Gtk.RadioButton)
            for row, columns in rows.items()
            if row
        ):
            return
        for child in grid.get_children():
            grid.remove(child)
        grid.set_column_spacing(16)
        grid.set_row_spacing(12)
        for column, title in enumerate(
            (_("Field"), _("Record 1"), _("Record 2"), _("Status"), _("Decision"))
        ):
            grid.attach(
                label(title, "gramps-merge-column", selectable=False),
                column,
                0,
                1,
                1,
            )
        for row, columns in sorted(rows.items()):
            if row == 0:
                continue
            first, value1, second, value2 = (columns[index] for index in range(4))
            if all(not widget.get_visible() for widget in columns.values()):
                # Automatic Place titles retain hidden radio state for native code.
                for column, widget in columns.items():
                    grid.attach(widget, column, row, 1, 1)
                continue
            title = (first.get_label() or "").replace("_", "").rstrip(":")
            first.set_label(_("Use record 1"))
            second.set_label(_("Use record 2"))
            decisions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            decisions.pack_start(first, False, False, 0)
            decisions.pack_start(second, False, False, 0)
            same = value_text(value1) == value_text(value2)
            if first is note_choice and all(
                isinstance(record, Note) for record in self.records
            ):
                same = (
                    self.managed.no1.get_styledtext()
                    == self.managed.no2.get_styledtext()
                )
            status = label(
                _("Same") if same else _("Different"),
                "gramps-merge-status",
                selectable=False,
            )
            if not same:
                status.get_style_context().add_class("different")
            for column, widget in enumerate(
                (label(title, selectable=False), value1, value2, status, decisions)
            ):
                widget.set_valign(Gtk.Align.START)
                if isinstance(widget, Gtk.Entry):
                    widget.set_width_chars(16)
                    widget.set_hexpand(True)
                grid.attach(widget, column, row, 1, 1)
            self.fields.append((title, first, value1, value2))
            first.connect("toggled", self.cb_decision)

    def cb_decision(self, *_args: Any) -> None:
        """Reflect native field choices and the identity that will survive."""
        for child in self.proposed.get_children():
            child.destroy()
        preferred = 0 if self.managed.get_widget("handle_btn1").get_active() else 1
        id_choice = 0 if self.managed.get_widget("gramps_btn1").get_active() else 1
        record = self.records[id_choice]
        self.proposed.pack_start(
            label(
                _("Proposed result"),
                "gramps-merge-column",
                selectable=False,
            ),
            False,
            False,
            0,
        )
        self.proposed.pack_start(
            label(
                _("Keep record %(number)d identity · Resulting ID: %(id)s")
                % {"number": preferred + 1, "id": record.gramps_id}
            ),
            False,
            False,
            0,
        )
        for title, first, value1, value2 in self.fields:
            text = " ".join(
                value_text(value1 if first.get_active() else value2).split()
            )
            summary = label(
                _("%(field)s: %(value)s")
                % {
                    "field": title,
                    "value": text[:240] + ("…" if len(text) > 240 else ""),
                }
            )
            summary.set_tooltip_text(text)
            self.proposed.pack_start(summary, False, False, 0)
        if self.kind == "person":
            detail = _(
                "Family relationships are reconciled by the native merge. Compatible family records may also be combined; complex families can require further review."
            )
        elif self.kind == "family":
            detail = _(
                "Merging families can also merge their corresponding parents. Review both parent records and their relationships before applying."
            )
        elif self.kind == "note":
            detail = _(
                "The selected note text and its formatting are retained. The two note bodies are not concatenated."
            )
        else:
            detail = _(
                "Linked records and references are processed by the native merge for this record type."
            )
        self.proposed.pack_start(label(detail, selectable=False), False, False, 0)
        self.proposed.show_all()

    def cb_references(self, *_args: Any) -> None:
        """Load a reference inventory on demand without executing a merge."""
        if (
            self.references_loaded
            or self.reference_loading
            or self.reference_cancelled
            or not self.references.get_expanded()
        ):
            return
        for number, record in enumerate(self.records, 1):
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            group.pack_start(
                label(
                    _("Record %(number)d · %(id)s")
                    % {"number": number, "id": record.gramps_id},
                    "gramps-merge-column",
                ),
                False,
                False,
                0,
            )
            for title, references in (
                (
                    _("Records referring to this record"),
                    lambda record=record: self.database.find_backlink_handles(
                        record.handle
                    ),
                ),
                (
                    _("Records linked from this record"),
                    lambda record=record: record.get_referenced_handles_recursively(),
                ),
            ):
                group.pack_start(label(title, selectable=False), False, False, 0)
                progress = label(_("Loading references…"), selectable=False)
                group.pack_start(progress, False, False, 0)
                results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                group.pack_start(results, False, False, 0)
                self.reference_sections.append(
                    {
                        "factory": references,
                        "iterator": None,
                        "seen": set(),
                        "items": [],
                        "render_index": 0,
                        "prepared": False,
                        "failed": False,
                        "details_failed": False,
                        "body": results,
                        "progress": progress,
                    }
                )
            self.reference_body.pack_start(group, False, False, 0)
        self.reference_loading = True
        self.reference_body.show_all()
        self.reference_load_source = GLib.idle_add(self.cb_reference_batch)

    def cb_reference_batch(self) -> bool:
        """Read, sort and render a bounded slice of the optional inventory."""
        if self.reference_cancelled or not self.reference_loading:
            self.reference_load_source = 0
            return False

        deadline = monotonic() + REFERENCE_TIME_BUDGET
        operations = 0
        while (
            self.reference_section_index < len(self.reference_sections)
            and operations < REFERENCE_BATCH_SIZE
            and monotonic() < deadline
        ):
            section = self.reference_sections[self.reference_section_index]
            if not section["prepared"]:
                try:
                    if section["iterator"] is None:
                        section["iterator"] = iter(section["factory"]())
                    kind, handle = next(section["iterator"])
                except StopIteration:
                    section["items"] = sorted(section["seen"])
                    section["prepared"] = True
                    if not section["items"]:
                        section["progress"].set_text(
                            _("References could not be loaded.")
                            if section["failed"]
                            else _("None recorded")
                        )
                        self.reference_section_index += 1
                    else:
                        section["progress"].set_text(
                            _("Loading reference details: %(done)s of %(total)s")
                            % {"done": 0, "total": len(section["items"])}
                        )
                    continue
                except Exception:
                    LOG.exception("Could not read merge references")
                    section["failed"] = True
                    section["items"] = sorted(section["seen"])
                    section["prepared"] = True
                    if not section["items"]:
                        section["progress"].set_text(
                            _("References could not be loaded.")
                        )
                        self.reference_section_index += 1
                    continue

                section["seen"].add((kind, handle))
                section["progress"].set_text(
                    _("Loading references: %s found") % len(section["seen"])
                )
                operations += 1
                continue

            if section["render_index"] < len(section["items"]):
                kind, handle = section["items"][section["render_index"]]
                try:
                    text, _record = navigation_label(self.database, kind, handle)
                except HandleError:
                    text = None
                except Exception:
                    LOG.exception(
                        "Could not render merge reference %s %s", kind, handle
                    )
                    section["details_failed"] = True
                    text = _(
                        "Reference details unavailable · %(type)s · %(handle)s"
                    ) % {"type": kind, "handle": handle}
                section["body"].pack_start(
                    label(str(text or (_("Unavailable record · %s") % handle))),
                    False,
                    False,
                    0,
                )
                section["render_index"] += 1
                section["progress"].set_text(
                    _("Loading reference details: %(done)s of %(total)s")
                    % {
                        "done": section["render_index"],
                        "total": len(section["items"]),
                    }
                )
                operations += 1
                continue

            if section["failed"] and section["details_failed"]:
                section["progress"].set_text(
                    _(
                        "Partial reference list; some records or details could not be loaded."
                    )
                )
            elif section["failed"]:
                section["progress"].set_text(
                    _("Partial reference list; some references could not be loaded.")
                )
            elif section["details_failed"]:
                section["progress"].set_text(
                    _("Some reference details could not be loaded.")
                )
            else:
                section["progress"].set_text(
                    _("References loaded: %s") % len(section["items"])
                )
            self.reference_section_index += 1

        if self.reference_section_index < len(self.reference_sections):
            return True

        self.reference_body.pack_start(
            label(
                _(
                    "This lists current references. Family and parent reconciliation can affect additional records."
                ),
                selectable=False,
            ),
            False,
            False,
            0,
        )
        self.references_loaded = True
        self.reference_loading = False
        self.reference_load_source = 0
        self.reference_retry_button.set_visible(
            any(
                section["failed"] or section["details_failed"]
                for section in self.reference_sections
            )
        )
        self.reference_body.show_all()
        return False

    def cb_retry_references(self, *_args: Any) -> None:
        """Replace a completed failed inventory without changing merge choices."""
        if (
            self.reference_cancelled
            or self.reference_loading
            or not self.references_loaded
            or not self.references.get_expanded()
        ):
            return
        for child in self.reference_body.get_children():
            self.reference_body.remove(child)
            child.destroy()
        self.reference_sections.clear()
        self.reference_section_index = 0
        self.references_loaded = False
        self.reference_retry_button.hide()
        self.cb_references()

    def cb_cancel_references(self, *_args: Any) -> None:
        """Stop pending inventory work before its merge window is destroyed."""
        self.reference_cancelled = True
        self.reference_loading = False
        source = self.reference_load_source
        self.reference_load_source = 0
        if source:
            GLib.source_remove(source)
        self.reference_sections.clear()
