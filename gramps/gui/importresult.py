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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Retain native import reports without inferring record-level attribution."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import logging
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GObject, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from .user import User

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)

# Kind, label, count method, registered native list view.
CATEGORIES = (
    ("Person", _("People"), "people", "personlistview"),
    ("Family", _("Families"), "families", "familyview"),
    ("Event", _("Events"), "events", "eventview"),
    ("Place", _("Places"), "places", "placelistview"),
    ("Source", _("Sources"), "sources", "sourceview"),
    ("Citation", _("Citations"), "citations", "citationlistview"),
    ("Repository", _("Repositories"), "repositories", "repoview"),
    ("Media", _("Media"), "media", "mediaview"),
    ("Note", _("Notes"), "notes", "noteview"),
    ("Tag", _("Tags"), "tags", ""),
    ("DNATest", _("DNA tests"), "dnatests", "dnatestview"),
    ("DNAMatch", _("DNA matches"), "dnamatches", "dnamatchview"),
)
NOTICE_LABELS = {
    "warning": _("Warning"),
    "error": _("Error"),
    "database": _("Database error"),
    "repair": _("Recovery advice"),
    "information": _("Information"),
}


# -------------------------------------------------------------------------
# ImportResult
# -------------------------------------------------------------------------
@dataclass(eq=False)
class ImportResult:
    """An operation-local saved-count snapshot and the importer's own messages."""

    database: Any
    source: str
    importer: str
    destination: str
    destination_path: str = ""
    started: datetime = field(default_factory=datetime.now)
    ended: datetime | None = None
    before: dict[str, int | None] = field(default_factory=dict)
    after: dict[str, int | None] = field(default_factory=dict)
    count_problems: list[str] = field(default_factory=list)
    notices: list[tuple[str, str, str]] = field(default_factory=list)
    return_kind: str = "pending"
    report: str = ""
    report_error: str = ""
    implementation: str = ""

    def capture_counts(self, before: bool) -> None:
        """Read only native saved totals; a missing or failed count is unavailable."""
        values = self.before if before else self.after
        phase = _("Before") if before else _("After")
        for kind, label, suffix, _view in CATEGORIES:
            try:
                method = getattr(self.database, "get_number_of_%s" % suffix, None)
                value = method() if callable(method) else None
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    value = None
            except Exception as error:
                value = None
                self.count_problems.append(
                    _("%(phase)s — %(category)s: %(error)s")
                    % {"phase": phase, "category": label, "error": str(error)}
                )
            values[kind] = value

    def add_notice(self, kind: str, title: str, detail: str = "") -> None:
        """Retain plain text without modifying native notification dispatch."""
        self.notices.append((kind, str(title), str(detail)))

    def returned(self, information: Any) -> None:
        """Keep a normal return separate from the importer's completion report."""
        if information is False:
            self.return_kind = "false"
        elif information is None:
            self.return_kind = "none"
        else:
            self.return_kind = "value"
        formatter = getattr(information, "info_text", None)
        if callable(formatter):
            try:
                report = formatter()
                if report is not None:
                    self.report = str(report)
                self.return_kind = "information"
            except Exception as error:
                LOG.exception("Could not format native import result")
                self.report_error = str(error) or type(error).__name__

    def failed(self, error: Exception) -> None:
        """Retain the exception separately from importer-reported warnings."""
        self.return_kind = "exception"
        self.add_notice("error", _("Import stopped"), str(error))

    def outcome_text(self) -> str:
        """Describe only the observed return and reported problems."""
        if self.return_kind == "false":
            return _("The importer reported that it did not complete.")
        if self.return_kind == "exception":
            return _("The import stopped with an exception.")
        if self.return_kind == "pending":
            return _("No importer return was recorded.")
        if any(kind != "information" for kind, _title, _detail in self.notices):
            return _("The importer returned; problems were reported.")
        if self.report_error:
            return _("The importer returned, but its report could not be formatted.")
        if self.return_kind == "information" and self.report:
            return _("The importer returned with a report.")
        return _("The importer returned without a completion report.")

    def count_rows(self) -> list[tuple[str, str, str, str, str]]:
        """Label before/after differences as net saved-count changes only."""
        rows = []
        for kind, label, _suffix, _view in CATEGORIES:
            before, after = self.before.get(kind), self.after.get(kind)
            rows.append(
                (
                    kind,
                    label,
                    _("Unavailable") if before is None else str(before),
                    _("Unavailable") if after is None else str(after),
                    (
                        _("Unavailable")
                        if before is None or after is None
                        else "%+d" % (after - before)
                    ),
                )
            )
        return rows

    def copy_text(self) -> str:
        """Build the full private result only for an explicit copy action."""
        lines = [
            self.outcome_text(),
            _("File: %s") % self.source,
            _("Importer: %s") % self.importer,
            _("Implementation: %s") % self.implementation,
            _("Destination: %s") % self.destination,
            _("Started: %s") % self.started.strftime("%x %X"),
        ]
        if self.destination_path:
            lines.append(_("Destination location: %s") % self.destination_path)
        if self.ended:
            lines.append(_("Ended: %s") % self.ended.strftime("%x %X"))
        lines.extend(("", _("Category\tBefore\tAfter\tNet change")))
        lines.extend("\t".join(row[1:]) for row in self.count_rows())
        lines.extend(("", count_explanation()))
        lines.extend(self.count_problems)
        for kind, title, detail in self.notices:
            lines.extend(
                ("", "%s: %s" % (NOTICE_LABELS.get(kind, kind), title), detail)
            )
        if self.report:
            lines.extend(("", _("Original importer report"), self.report))
        if self.report_error:
            lines.extend(("", _("Importer report unavailable"), self.report_error))
        return "\n".join(lines)


def count_explanation() -> str:
    """Explain why totals cannot identify imported, modified or removed records."""
    return _(
        "These are net saved-count changes in the destination database, not counts "
        "of imported, new or updated records. Zero net change can include edits. "
        "Unavailable counts are not zero. The original report contains only "
        "statistics declared by the importer; neither totals nor a normal return "
        "prove that every source record was imported."
    )


# -------------------------------------------------------------------------
# ImportResultUser
# -------------------------------------------------------------------------
class ImportResultUser(User):
    """Capture importer notices while retaining every native User interaction."""

    def __init__(self, result: ImportResult, **kwargs: Any) -> None:
        """Attach a result to this operation's existing native progress/dialogs."""
        super().__init__(**kwargs)
        self.import_result = result

    def import_notice(self, title: str, detail: str = "") -> None:
        """Record itemised parser advice without opening a dialog for every row."""
        self.import_result.add_notice("warning", title, detail)
        if self.activity is not None:
            self.activity.mark_problem()

    def warn(self, title: str, warning: str = "") -> None:
        """Retain the warning and dispatch its existing native dialog."""
        self.import_result.add_notice("warning", title, warning)
        super().warn(title, warning)

    def notify_error(self, title: str, error: str = "") -> None:
        """Retain the error before dispatching the native error callback/dialog."""
        self.import_result.add_notice("error", title, error)
        super().notify_error(title, error)

    def notify_db_error(self, error: str) -> None:
        """Retain the database problem without changing native recovery advice."""
        self.import_result.add_notice("database", _("Database error"), error)
        super().notify_db_error(error)

    def notify_db_repair(self, error: str) -> None:
        """Retain the native repair notification without initiating another repair."""
        self.import_result.add_notice("repair", _("Database recovery advice"), error)
        super().notify_db_repair(error)

    def info(
        self,
        msg1: str,
        infotext: str,
        parent: Any = None,
        monospaced: bool = False,
    ) -> None:
        """Retain original information such as GEDCOM's parser report."""
        self.import_result.add_notice("information", msg1, infotext)
        super().info(msg1, infotext, parent, monospaced)


# -------------------------------------------------------------------------
# ImportResults
# -------------------------------------------------------------------------
class ImportResults(GObject.GObject):
    """Keep private result history in memory within its tree or manager lifetime."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, dbstate: Any = None) -> None:
        """Bind current-tree results to close/replacement when a state is supplied."""
        GObject.GObject.__init__(self)
        self.dbstate = dbstate
        self.entries: list[ImportResult] = []
        self.generation = 0
        self.dialog: ImportResultDialog | None = None
        if dbstate is not None:
            dbstate.connect("no-database", self.cb_clear)
            dbstate.connect("database-changed", self.cb_clear)

    def cb_clear(self, *args: Any) -> None:
        """Forget private reports and retire navigation at a tree boundary."""
        self.entries.clear()
        self.generation += 1
        self.emit("changed")

    def add(self, result: ImportResult, generation: int | None = None) -> None:
        """Publish only an ended result belonging to this history's destination."""
        if generation is not None and generation != self.generation:
            return
        if self.dbstate is not None and (
            self.dbstate.db is not result.database or not self.dbstate.is_open()
        ):
            return
        self.entries.append(result)
        self.emit("changed")


def import_results_for(dbstate: Any) -> ImportResults:
    """Reuse the current-tree in-memory history without writing reports to disk."""
    history = getattr(dbstate, "_native_import_results", None)
    if history is None:
        history = ImportResults(dbstate)
        dbstate._native_import_results = history
    return history


# -------------------------------------------------------------------------
# ImportResultDialog
# -------------------------------------------------------------------------
class ImportResultDialog(Gtk.Dialog):
    """Inspect retained snapshots with explicit current-destination navigation."""

    def __init__(
        self,
        parent: Gtk.Window,
        history: ImportResults,
        manager: Any = None,
        select_destination: Callable[[ImportResult], str] | None = None,
    ) -> None:
        """Build the same result desk for current-tree and separate-tree imports."""
        Gtk.Dialog.__init__(
            self,
            title=_("Import results"),
            transient_for=parent,
            destroy_with_parent=True,
            modal=True,
        )
        self.modal_parent: Gtk.Window | None = None
        self.connect("map", self.cb_take_modal)
        self.history = history
        self.manager = manager
        self.select_destination = select_destination
        self.result: ImportResult | None = None
        self.set_default_size(880, 650)
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.connect("response", self.cb_response)
        self.connect("destroy", self.cb_destroy)
        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(10)
        self.choices = Gtk.ComboBoxText()
        self.choices.get_accessible().set_name(_("Retained import attempt"))
        self.choices.connect("changed", self.cb_attempt)
        content.pack_start(self.choices, False, False, 0)
        self.summary = self.label("")
        content.pack_start(self.summary, False, False, 0)
        self.context = self.label("")
        content.pack_start(self.context, False, False, 0)
        pages = Gtk.Notebook()
        content.pack_start(pages, True, True, 0)
        overview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.counts = Gtk.ListStore(str, str, str, str, str)
        self.count_view = Gtk.TreeView(model=self.counts)
        self.count_view.get_accessible().set_name(_("Net saved-record count changes"))
        for index, heading in enumerate(
            (
                _("Category"),
                _("Before"),
                _("After"),
                _("Net change"),
            ),
            1,
        ):
            column = Gtk.TreeViewColumn(heading, Gtk.CellRendererText(), text=index)
            column.set_resizable(True)
            self.count_view.append_column(column)
        overview.pack_start(self.scroll(self.count_view), True, True, 0)
        overview.pack_start(self.label(count_explanation()), False, False, 0)
        self.count_details = self.text_view(_("Count availability details"))
        overview.pack_start(self.scroll(self.count_details), True, True, 0)
        pages.append_page(overview, Gtk.Label(label=_("Saved totals")))
        self.notices = self.text_view(_("Original importer notices"))
        self.notices.set_monospace(True)
        pages.append_page(self.scroll(self.notices), Gtk.Label(label=_("Notices")))
        self.report = self.text_view(_("Original importer report"))
        pages.append_page(
            self.scroll(self.report), Gtk.Label(label=_("Importer report"))
        )
        actions = Gtk.Box(spacing=8)
        self.copy_button = Gtk.Button(label=_("Copy result"))
        self.copy_button.connect("clicked", self.cb_copy)
        actions.pack_start(self.copy_button, False, False, 0)
        self.inspect_button = Gtk.Button(
            label=(
                _("Select destination tree")
                if select_destination is not None
                else _("Inspect selected record list")
            )
        )
        self.inspect_button.connect("clicked", self.cb_inspect)
        actions.pack_start(self.inspect_button, False, False, 0)
        content.pack_start(actions, False, False, 0)
        self.feedback = self.label("")
        content.pack_start(self.feedback, False, False, 0)
        self.count_view.get_selection().connect("changed", self.cb_selection)
        self.changed_signal = history.connect("changed", self.cb_history)
        self.cb_history(history)

    @staticmethod
    def label(text: str) -> Gtk.Label:
        """Use selectable wrapping plain text for private source diagnostics."""
        widget = Gtk.Label(label=text, xalign=0)
        widget.set_selectable(True)
        widget.set_line_wrap(True)
        widget.set_max_width_chars(90)
        return widget

    @staticmethod
    def text_view(name: str) -> Gtk.TextView:
        """Keep original reports selectable without interpreting markup."""
        widget = Gtk.TextView()
        widget.set_editable(False)
        widget.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        widget.get_accessible().set_name(name)
        return widget

    @staticmethod
    def scroll(widget: Gtk.Widget) -> Gtk.ScrolledWindow:
        """Allow horizontal and vertical overflow at small window sizes."""
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(widget)
        return scroll

    def cb_history(self, history: ImportResults) -> None:
        """Select the newest complete attempt and clear a retired tree's text."""
        self.choices.remove_all()
        for index, result in enumerate(history.entries):
            self.choices.append(
                str(index),
                "%s — %s"
                % (
                    result.started.strftime("%x %X"),
                    result.importer,
                ),
            )
        self.choices.set_active(len(history.entries) - 1)
        self.cb_attempt(self.choices)

    def cb_attempt(self, choices: Gtk.ComboBoxText) -> None:
        """Render one exact snapshot without rerunning imports or reading records."""
        index = choices.get_active()
        self.result = (
            self.history.entries[index]
            if 0 <= index < len(self.history.entries)
            else None
        )
        self.counts.clear()
        self.feedback.set_text("")
        result = self.result
        self.copy_button.set_sensitive(result is not None)
        if result is None:
            self.summary.set_text(_("No retained import results."))
            self.context.set_text(
                _(
                    "Results stay in memory until this tree closes or is replaced. "
                    "Separate-tree results stay with the Family Tree manager."
                )
            )
            for view in (self.notices, self.report, self.count_details):
                view.get_buffer().set_text("")
        else:
            self.summary.set_text(result.outcome_text())
            details = [
                _("File: %s") % result.source,
                _("Destination: %s") % result.destination,
                _("Importer: %s") % result.importer,
                _("Implementation: %s") % result.implementation,
            ]
            if result.destination_path:
                details.append(_("Location: %s") % result.destination_path)
            details.append(
                _(
                    "Inspect the destination before importing again after a problem. "
                    "Partial changes may have been saved; closing this result does "
                    "not undo the import."
                )
            )
            self.context.set_text("\n".join(details))
            for row in result.count_rows():
                self.counts.append(row)
            text = "\n\n".join(
                "%s: %s\n%s" % (NOTICE_LABELS.get(kind, kind), title, detail)
                for kind, title, detail in result.notices
            )
            self.notices.get_buffer().set_text(text or _("No notices were captured."))
            self.report.get_buffer().set_text(
                result.report
                or (
                    _("The importer report could not be formatted:\n%s")
                    % result.report_error
                    if result.report_error
                    else _("No completion report was supplied by the importer.")
                )
            )
            self.count_details.get_buffer().set_text("\n".join(result.count_problems))
        self.cb_selection(self.count_view.get_selection())

    def cb_selection(self, selection: Gtk.TreeSelection) -> None:
        """Enable inspection only for an explicit list or separate-tree target."""
        model, iterator = selection.get_selected()
        self.inspect_button.set_sensitive(
            self.result is not None
            and (
                self.select_destination is not None
                or (self.manager is not None and iterator is not None)
            )
        )

    def cb_copy(self, button: Gtk.Button) -> None:
        """Copy private paths/reports only after the explicit Copy result action."""
        if self.result is not None:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(
                self.result.copy_text(), -1
            )
            self.feedback.set_text(_("Result copied to the clipboard."))

    def cb_inspect(self, button: Gtk.Button) -> None:
        """Navigate to a native list without attributing its records to this import."""
        result = self.result
        if result is None:
            return
        if self.select_destination is not None:
            self.feedback.set_text(self.select_destination(result))
            return
        manager = self.manager
        if (
            manager is None
            or manager.dbstate.db is not result.database
            or not manager.dbstate.is_open()
            or not result.database.is_open()
            or not manager.hpane.get_sensitive()
        ):
            self.feedback.set_text(_("The import destination is no longer available."))
            return
        model, iterator = self.count_view.get_selection().get_selected()
        if iterator is None:
            return
        kind = model.get_value(iterator, 0)
        target = next(item for item in CATEGORIES if item[0] == kind)
        try:
            if kind == "Tag":
                manager.tags.cb_organize_tags()
                return
            for category, views in enumerate(manager.get_views()):
                for index, (plugin, _view) in enumerate(views):
                    if plugin.id == target[3]:
                        page = manager.goto_page(category, index)
                        if manager.dbstate.db is not result.database:
                            self.feedback.set_text(_("The import destination changed."))
                        elif page is manager.active_page:
                            self.feedback.set_text(
                                _(
                                    "Showing the current destination list. Its records "
                                    "are not an inventory of this import."
                                )
                            )
                        return
        except Exception as error:
            LOG.exception("Could not navigate from native import results")
            self.feedback.set_text(str(error))
            return
        self.feedback.set_text(_("The native record list is unavailable."))

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close retained-result inspection without altering the database."""
        self.destroy()

    def cb_take_modal(self, widget: Gtk.Widget) -> None:
        """Give the result reader the grab held by its modal tree manager."""
        parent = self.get_transient_for()
        if parent is not None and parent.get_modal():
            self.modal_parent = parent
            parent.set_modal(False)

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release history observation when this result desk closes."""
        self.history.disconnect(self.changed_signal)
        if self.history.dialog is self:
            self.history.dialog = None
        parent, self.modal_parent = self.modal_parent, None
        if parent is not None and parent.get_visible() and not parent.in_destruction():
            parent.set_modal(True)


def show_import_results(
    parent: Gtk.Window,
    history: ImportResults,
    manager: Any = None,
    select_destination: Callable[[ImportResult], str] | None = None,
) -> None:
    """Open or present retained results without executing another import."""
    if history.dialog is None:
        history.dialog = ImportResultDialog(
            parent, history, manager, select_destination
        )
    history.dialog.show_all()
    history.dialog.present()
