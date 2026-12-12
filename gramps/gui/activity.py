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
"""Tree-local operation receipts using controlled descriptions and no record data."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from math import isfinite

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GObject, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.dbstate import DbState

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext


# -------------------------------------------------------------------------
# ActivityKind and ActivityOutcome
# -------------------------------------------------------------------------
class ActivityKind(Enum):
    """Operations whose native controllers explicitly own their outcomes."""

    IMPORT = "import"
    EXPORT = "export"
    REPORT = "report"


class ActivityOutcome(Enum):
    """Finite, data-free result descriptions supplied by owning controllers."""

    RUNNING = "running"
    IMPORT_RETURNED = "import-returned"
    IMPORT_FAILED = "import-failed"
    EXPORT_SUCCESS = "export-success"
    EXPORT_FAILED = "export-failed"
    REPORT_SUCCESS = "report-success"
    REPORT_FAILED = "report-failed"
    VIEWER_FAILED = "viewer-failed"
    REPORTED_PROBLEM = "reported-problem"


KIND_LABELS = {
    ActivityKind.IMPORT: _("Import"),
    ActivityKind.EXPORT: _("Export"),
    ActivityKind.REPORT: _("Report generation"),
}

OUTCOME_TEXT = {
    ActivityOutcome.RUNNING: (
        _("Running"),
        _("The native operation is running. Progress is not proof of completion."),
    ),
    ActivityOutcome.IMPORT_RETURNED: (
        _("Importer returned"),
        _(
            "The importer returned normally. This is not an itemised import "
            "assessment or proof that all input was supported. Review the "
            "importer's original messages and the destination tree."
        ),
    ),
    ActivityOutcome.IMPORT_FAILED: (
        _("Import stopped"),
        _(
            "The importer reported failure or stopped with an error. The tree "
            "may contain partial changes; inspect it before importing again."
        ),
    ),
    ActivityOutcome.EXPORT_SUCCESS: (
        _("Exporter reported success"),
        _(
            "The exporter reported success. Its original result window owns "
            "destination, completeness and recovery details. Output has not "
            "been independently checked by this activity list."
        ),
    ),
    ActivityOutcome.EXPORT_FAILED: (
        _("Export did not complete"),
        _(
            "The exporter did not report success. Review its original error "
            "and destination before retrying; formats have their own rules "
            "for retaining or cleaning up partial output."
        ),
    ),
    ActivityOutcome.REPORT_SUCCESS: (
        _("Report generation returned"),
        _(
            "Native report generation returned normally. This list does not "
            "independently check the generated document or its content."
        ),
    ),
    ActivityOutcome.REPORT_FAILED: (
        _("Report generation stopped"),
        _(
            "Report generation stopped with an error. Its original dialog "
            "provides the diagnostics; the destination may contain incomplete "
            "output. Review it before retrying."
        ),
    ),
    ActivityOutcome.VIEWER_FAILED: (
        _("Report returned; viewer failed"),
        _(
            "Report generation returned normally, but opening the external "
            "viewer failed. Review the generated document separately; this "
            "does not mean report generation failed."
        ),
    ),
    ActivityOutcome.REPORTED_PROBLEM: (
        _("Returned with reported problems"),
        _(
            "The native operation returned after reporting a warning or error. "
            "Review its original messages and any partial tree or output "
            "changes. This list does not infer a successful result."
        ),
    ),
}


# -------------------------------------------------------------------------
# ActivityEntry and ActivityOperation
# -------------------------------------------------------------------------
@dataclass
class ActivityEntry:
    """In-memory timing, numeric progress and controlled operation metadata."""

    identity: int
    kind: ActivityKind
    started: datetime
    outcome: ActivityOutcome = ActivityOutcome.RUNNING
    progress: int | None = None
    finished: datetime | None = None
    reported_problem: bool = False


class ActivityOperation:
    """Captured-tree token that cannot update another tree's activity."""

    def __init__(self, journal: "ActivityLog", identity: int, generation: int) -> None:
        """Capture the exact journal generation at the native operation boundary."""
        self.journal = journal
        self.identity = identity
        self.generation = generation

    def update(self, percent: float) -> None:
        """Forward numeric progress while retaining the original progress UI."""
        self.journal.update(self, percent)

    def mark_problem(self) -> None:
        """Remember that a native warning/error was reported, without its text."""
        entry = self.journal.current_entry(self)
        if entry is not None and not entry.reported_problem:
            entry.reported_problem = True
            self.journal.emit("changed")

    def finish(self, outcome: ActivityOutcome) -> None:
        """Record a controller-owned terminal result, never progress inference."""
        entry = self.journal.current_entry(self)
        if entry is None or outcome is ActivityOutcome.RUNNING:
            return
        if entry.reported_problem and outcome in (
            ActivityOutcome.IMPORT_RETURNED,
            ActivityOutcome.EXPORT_SUCCESS,
            ActivityOutcome.REPORT_SUCCESS,
        ):
            outcome = ActivityOutcome.REPORTED_PROBLEM
        entry.outcome = outcome
        entry.finished = datetime.now()
        self.journal.prune()
        self.journal.emit("changed")


# -------------------------------------------------------------------------
# ActivityLog
# -------------------------------------------------------------------------
class ActivityLog(GObject.GObject):
    """Retain the latest 100 ended operations and every running operation locally."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, dbstate: DbState) -> None:
        """Bind the activity lifetime to one native database-state owner."""
        GObject.GObject.__init__(self)
        self.dbstate = dbstate
        self.database = dbstate.db
        self.generation = 0
        self.sequence = 0
        self.entries: list[ActivityEntry] = []
        self.dialog: ActivityDialog | None = None
        if callable(getattr(dbstate, "connect", None)):
            dbstate.connect("no-database", self.cb_tree_closing)
            dbstate.connect("database-changed", self.cb_tree_changed)

    def cb_tree_closing(self) -> None:
        """Retire tokens before the native tree starts closing."""
        self.reset()

    def cb_tree_changed(self, database: DbReadBase) -> None:
        """Remove activity and late-callback ownership on tree/proxy replacement."""
        self.database = database
        self.reset()

    def reset(self) -> None:
        """Clear in-memory tree context without changing any operation or record."""
        self.generation += 1
        self.entries.clear()
        self.emit("changed")

    def start(self, kind: ActivityKind) -> ActivityOperation:
        """Begin an explicit operation in the currently captured tree context."""
        if self.database is not self.dbstate.db:
            self.cb_tree_changed(self.dbstate.db)
        self.sequence += 1
        entry = ActivityEntry(self.sequence, kind, datetime.now())
        self.entries.append(entry)
        self.emit("changed")
        return ActivityOperation(self, entry.identity, self.generation)

    def current_entry(self, operation: ActivityOperation) -> ActivityEntry | None:
        """Reject retired, completed or foreign-tree operation callbacks."""
        if (
            operation.generation != self.generation
            or self.database is not self.dbstate.db
        ):
            return None
        return next(
            (
                entry
                for entry in self.entries
                if entry.identity == operation.identity and entry.finished is None
            ),
            None,
        )

    def update(self, operation: ActivityOperation, percent: float) -> None:
        """Keep only bounded numeric percentage, discarding arbitrary messages."""
        entry = self.current_entry(operation)
        if entry is None:
            return
        try:
            value = float(percent)
        except (TypeError, ValueError, OverflowError):
            return
        if not isfinite(value):
            return
        value = max(0, min(100, int(value)))
        if entry.progress != value:
            entry.progress = value
            self.emit("changed")

    def prune(self) -> None:
        """Bound retained terminal rows without hiding a running operation."""
        completed = [entry.identity for entry in self.entries if entry.finished]
        expired = set(completed[:-100])
        self.entries[:] = [
            entry for entry in self.entries if entry.identity not in expired
        ]

    def clear_finished(self) -> None:
        """Forget ended receipts only; do not cancel, undo or restart operations."""
        self.entries[:] = [entry for entry in self.entries if entry.finished is None]
        self.emit("changed")


# -------------------------------------------------------------------------
# ActivityDialog
# -------------------------------------------------------------------------
class ActivityDialog(Gtk.Dialog):
    """Inspect safe local activity without rerunning work or sharing diagnostics."""

    def __init__(self, owner: Gtk.Window, journal: ActivityLog) -> None:
        """Build a non-modal, keyboard-accessible retained activity surface."""
        Gtk.Dialog.__init__(
            self,
            title=_("Local activity"),
            transient_for=owner,
            destroy_with_parent=True,
        )
        self.journal = journal
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.set_default_size(760, 480)
        self.connect("response", self.cb_response)
        self.connect("destroy", self.cb_destroy)
        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(10)
        notice = Gtk.Label(
            label=_(
                "Current tree only; kept in memory until tree close or replacement. "
                "This list retains no record names, file paths or raw diagnostics. "
                "Existing native progress, cancellation and result dialogs remain "
                "the operation's controls."
            ),
            xalign=0,
        )
        notice.set_line_wrap(True)
        notice.set_max_width_chars(85)
        content.pack_start(notice, False, False, 0)
        self.summary = Gtk.Label(xalign=0)
        self.summary.set_line_wrap(True)
        content.pack_start(self.summary, False, False, 0)
        self.store = Gtk.ListStore(int, str, str, str, str)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.get_accessible().set_name(_("Local operation activity"))
        for index, heading in enumerate(
            (
                _("Started"),
                _("Operation"),
                _("Reported outcome"),
                _("Reported progress"),
            ),
            1,
        ):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(heading, renderer, text=index)
            column.set_resizable(True)
            self.tree.append_column(column)
        self.tree.get_selection().connect("changed", self.cb_selection)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        content.pack_start(scroll, True, True, 0)
        self.details = Gtk.Label(xalign=0)
        self.details.set_line_wrap(True)
        self.details.set_selectable(True)
        self.details.set_max_width_chars(85)
        content.pack_start(self.details, False, False, 0)
        self.clear_button = Gtk.Button(label=_("Clear finished activity"))
        self.clear_button.connect("clicked", self.cb_clear)
        self.clear_button.set_tooltip_text(
            _(
                "Forget ended activity rows. Running operations, files, records "
                "and undo history are unchanged."
            )
        )
        content.pack_start(self.clear_button, False, False, 0)
        self.changed_signal = journal.connect("changed", self.cb_changed)
        self.cb_changed(journal)

    def cb_changed(self, journal: ActivityLog) -> None:
        """Refresh rows in place so progress retains selection and scroll context."""
        current = {entry.identity: entry for entry in journal.entries}
        iterator = self.store.get_iter_first()
        while iterator is not None:
            identity = self.store.get_value(iterator, 0)
            entry = current.pop(identity, None)
            if entry is None:
                if not self.store.remove(iterator):
                    break
                continue
            self.store.set(iterator, *self.row_values(entry))
            iterator = self.store.iter_next(iterator)
        for entry in current.values():
            self.store.append(self.row_text(entry))
        running = sum(entry.finished is None for entry in journal.entries)
        ended = len(journal.entries) - running
        self.summary.set_text(
            ngettext("%d running operation", "%d running operations", running) % running
            + " · "
            + ngettext("%d retained result", "%d retained results", ended) % ended
        )
        self.clear_button.set_sensitive(ended > 0)
        self.cb_selection(self.tree.get_selection())

    def row_text(self, entry: ActivityEntry) -> tuple[int, str, str, str, str]:
        """Render only local timing and controlled category/result metadata."""
        status = OUTCOME_TEXT[entry.outcome][0]
        if entry.finished is None and entry.reported_problem:
            status = _("Running; problem reported")
        return (
            entry.identity,
            entry.started.strftime("%X"),
            KIND_LABELS[entry.kind],
            status,
            _("Not supplied") if entry.progress is None else "%d%%" % entry.progress,
        )

    def row_values(self, entry: ActivityEntry) -> tuple[object, ...]:
        """Return column/value pairs for an existing GTK row."""
        values = self.row_text(entry)
        return tuple(value for pair in enumerate(values) for value in pair)

    def cb_selection(self, selection: Gtk.TreeSelection) -> None:
        """Show a selectable controlled explanation for the chosen receipt."""
        model, iterator = selection.get_selected()
        identity = model.get_value(iterator, 0) if iterator is not None else None
        entry = next(
            (item for item in self.journal.entries if item.identity == identity), None
        )
        if entry is None:
            description = _(
                "Select an operation to read its reported outcome. No activity "
                "is written to disk, sent to a provider or included in an error report."
            )
        else:
            description = OUTCOME_TEXT[entry.outcome][1]
            if entry.finished is not None:
                seconds = max(0, int((entry.finished - entry.started).total_seconds()))
                description += "\n\n" + _("Ended: %s") % entry.finished.strftime("%X")
                description += (
                    " · "
                    + ngettext("%d second elapsed", "%d seconds elapsed", seconds)
                    % seconds
                )
        self.details.set_text(description)

    def cb_clear(self, button: Gtk.Button) -> None:
        """Clear local ended rows using the explicit action."""
        self.journal.clear_finished()

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close inspection without changing the native operation."""
        self.destroy()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release the live observer when the activity window closes."""
        self.journal.disconnect(self.changed_signal)
        if self.journal.dialog is self:
            self.journal.dialog = None


def activity_for(dbstate: DbState) -> ActivityLog:
    """Reuse the single in-memory journal attached to this database-state owner."""
    journal = getattr(dbstate, "_native_activity", None)
    if journal is None:
        journal = ActivityLog(dbstate)
        setattr(dbstate, "_native_activity", journal)
    return journal


def show_activity(owner: Gtk.Window, dbstate: DbState) -> None:
    """Open or raise the retained activity window without executing operations."""
    journal = activity_for(dbstate)
    if journal.dialog is None:
        journal.dialog = ActivityDialog(owner, journal)
    journal.dialog.show_all()
    journal.dialog.present()
