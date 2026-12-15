#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2005-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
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

"""
Handling of loading new/existing databases.
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import os
import logging
import stat
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from collections.abc import Callable, Sequence
from threading import Event
from typing import TYPE_CHECKING, Any, cast

# -------------------------------------------------------------------------
#
# Set up logging
#
# -------------------------------------------------------------------------
_LOG = logging.getLogger(".")

# -------------------------------------------------------------------------
#
# GTK+ modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import GLib
from gi.repository import Gtk
from gi.repository import GObject

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.dbconst import DBMODE_R, DBMODE_W
from gramps.gen.db.utils import get_dbid_from_path, make_database
from gramps.gen.db.upgrade import make_zip_backup
from gramps.gen.plug._importanalysis import (
    ImportAnalysis,
    ImportAnalysisCategory,
    ImportAnalysisLimits,
    ImportAnalysisStatus,
    ImportAnalyzer,
)
from gramps.gen.plug._import import ImportPlugin

if TYPE_CHECKING:
    from gramps.gen.db.base import DbReadBase
    from gramps.gen.dbstate import DbState
    from gramps.gui.displaystate import DisplayState

_ = glocale.translation.gettext


@dataclass(frozen=True)
class ImportFileIdentity:
    """Capture local file identity so review cannot be detached from import."""

    path: str
    device: int
    inode: int
    size: int
    modified_ns: int


def import_file_identity(filename: str) -> ImportFileIdentity | None:
    """Return a stable local file identity, or None when the file is unavailable."""
    try:
        path = os.path.realpath(filename)
        details = os.stat(path)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(details.st_mode):
        return None
    return ImportFileIdentity(
        os.path.normcase(path),
        details.st_dev,
        details.st_ino,
        details.st_size,
        details.st_mtime_ns,
    )


def review_import_file(
    filename: str,
    importer_name: str,
    destination: str,
    parent: Any,
    analyser: ImportAnalyzer | None = None,
    analysis_unavailable_reason: str | None = None,
) -> ImportFileIdentity | None:
    """Show explicit analysis limits and return the reviewed file identity."""
    identity = import_file_identity(filename)
    if identity is None:
        ErrorDialog(
            _("Cannot review import"),
            _("The selected local file is unavailable or has changed."),
            parent=parent,
        )
        return None
    try:
        details = os.stat(identity.path)
        size = details.st_size
    except OSError:
        return None
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text=_("Review import"),
    )
    assessment, csv_sections = _run_import_analyser(
        identity.path, analyser, parent, analysis_unavailable_reason
    )
    dialog.format_secondary_text(
        _(
            "File: %(file)s\nFormat: %(format)s\nDestination: %(destination)s\nSize: %(size)s bytes\n\n"
            "The importer will run once, only after you choose Import."
        )
        % {
            "file": identity.path,
            "format": importer_name,
            "destination": destination,
            "size": size,
        }
    )
    _append_import_assessment(dialog, assessment, csv_sections)
    dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
    dialog.add_button(_("_Import"), Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    cancel = dialog.get_widget_for_response(Gtk.ResponseType.CANCEL)
    if cancel is not None:
        cancel.grab_focus()
    try:
        accepted = dialog.run() == Gtk.ResponseType.OK
    finally:
        dialog.destroy()
    if not accepted:
        return None
    if import_file_identity(filename) != identity:
        ErrorDialog(
            _("Import file changed"),
            _(
                "The selected file changed during review. Review it again before importing."
            ),
            parent=parent,
        )
        return None
    return identity


def review_importer_file(
    filename: str, importer: ImportPlugin, destination: str, parent: Any
) -> ImportFileIdentity | None:
    """Review the exact selected importer's declared read-only analysis."""
    return review_import_file(
        filename,
        importer.get_name(),
        destination,
        parent,
        importer.get_import_analyser(),
        importer.get_analysis_unavailable_reason(),
    )


def _run_import_analyser(
    filename: str,
    analyser: ImportAnalyzer | None,
    parent: Any,
    analysis_unavailable_reason: str | None = None,
) -> tuple[str, dict[int, list[str]]]:
    """Render only analyzer results explicitly returned for the selected importer."""
    if analyser is None:
        reason = (
            analysis_unavailable_reason.strip()[:512]
            if isinstance(analysis_unavailable_reason, str)
            else ""
        )
        if reason:
            return (
                _("Content assessment: Not assessed.\n%s") % reason,
                {},
            )
        return (
            _(
                "Content assessment: Not assessed. Records, unsupported content, duplicate candidates, media availability and privacy cannot be confirmed."
            ),
            {},
        )
    try:
        result = _run_import_analyser_with_progress(filename, analyser, parent)
    except Exception:
        _LOG.exception("Importer analysis failed; retaining Not assessed state")
        return (
            _(
                "Content assessment: Not assessed. The optional importer analyzer did not complete."
            ),
            {},
        )
    if not isinstance(result, ImportAnalysis) or not isinstance(
        result.categories, dict
    ):
        return (
            _(
                "Content assessment: Not assessed. The optional importer analyzer returned an unsupported result."
            ),
            {},
        )
    category_labels = {
        "records": _("Records declared in file"),
        "column_mappings": _("CSV columns"),
        "unsupported_content": _("Unsupported content"),
        "duplicate_candidates": _("Possible duplicates"),
        "media_availability": _("Media availability"),
        "privacy": _("Privacy"),
    }
    csv_category = result.categories.get("column_mappings")
    csv_sections = _group_import_findings(csv_category)
    version = str(result.format_version or _("unknown"))[:50]
    lines = [_("Content assessment for format version %s") % version]
    findings_left = ImportAnalysisLimits().max_findings
    findings_omitted = False
    for category_id, category in list(result.categories.items())[:20]:
        if not isinstance(category, ImportAnalysisCategory):
            if category_id == "column_mappings":
                lines.append(
                    _(
                        "CSV columns: Not assessed. The optional importer analyzer "
                        "returned an unsupported result."
                    )
                )
            continue
        label = str(category_labels.get(category_id, category_id))[:100]
        summary = str(category.summary)[:256]
        reason = str(category.reason)[:256]
        if category.status is ImportAnalysisStatus.COMPLETE:
            line = _("%(label)s: %(summary)s") % {
                "label": label,
                "summary": summary,
            }
        elif category.status is ImportAnalysisStatus.INCOMPLETE:
            line = _("%(label)s: Incomplete. %(reason)s") % {
                "label": label,
                "reason": reason or summary,
            }
        else:
            line = _("%(label)s: Not assessed. %(summary)s") % {
                "label": label,
                "summary": summary,
            }
        lines.append(line)
        if category.scope:
            lines.append(_("Scope: %s") % str(category.scope)[:256])
        if isinstance(category.findings, (tuple, list)) and not (
            category_id == "column_mappings" and csv_sections is not None
        ):
            displayed_findings = category.findings[:findings_left]
            for finding in displayed_findings:
                lines.append(_("Finding: %s") % str(finding)[:256])
                findings_left -= 1
            if len(category.findings) > len(displayed_findings):
                findings_omitted = True
    if findings_omitted:
        lines.append(
            _(
                "Detailed findings are limited to the first %(limit)d; "
                "additional finding details were omitted."
            )
            % {"limit": ImportAnalysisLimits().max_findings}
        )
    if len(lines) == 1:
        lines.append(_("No analysis categories were returned."))
    return "\n".join(lines), csv_sections or {}


def _group_import_findings(
    category: ImportAnalysisCategory | None,
) -> dict[int, list[str]] | None:
    """Group bounded findings only when optional section metadata is valid."""
    if not isinstance(category, ImportAnalysisCategory):
        return None
    findings = category.findings
    section_numbers = category.section_numbers
    if (
        not isinstance(findings, (tuple, list))
        or not isinstance(section_numbers, (tuple, list))
        or len(findings) != len(section_numbers)
        or any(not isinstance(item, str) for item in findings)
        or any(
            not isinstance(number, int) or isinstance(number, bool) or number < 1
            for number in section_numbers
        )
    ):
        return None
    grouped: dict[int, list[str]] = {}
    for number, finding in zip(section_numbers, findings):
        grouped.setdefault(number, []).append(finding)
    return grouped


def _append_csv_column_details(
    dialog: Gtk.MessageDialog,
    sections: dict[int, list[str]],
    container: Gtk.Box | None = None,
) -> None:
    """Show grouped CSV findings in bounded, collapsed native expanders."""
    if not sections:
        return
    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    for section_number, findings in sorted(sections.items()):
        expander = Gtk.Expander(
            label=_("Section %(section)s — %(count)s headings shown")
            % {"section": section_number, "count": len(findings)}
        )
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for finding in findings:
            label = Gtk.Label(label=finding)
            label.set_xalign(0)
            label.set_line_wrap(True)
            label.set_selectable(True)
            rows.pack_start(label, False, True, 0)
        expander.add(rows)
        expander.set_expanded(False)
        details.pack_start(expander, False, True, 0)
    if container is not None:
        container.pack_start(details, False, True, 4)
        details.show_all()
    else:
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_size_request(-1, 180)
        scroller.add(details)
        area = cast(Gtk.Box, dialog.get_message_area())
        area.pack_start(scroller, False, True, 6)
        scroller.show_all()


def _append_import_assessment(
    dialog: Gtk.MessageDialog, assessment: str, csv_sections: dict[int, list[str]]
) -> Gtk.ScrolledWindow:
    """Place selectable assessment text in a bounded native scroll region."""
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    text_view = Gtk.TextView()
    text_view.set_editable(False)
    text_view.get_accessible().set_name(_("Import assessment"))
    text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    text_view.set_left_margin(6)
    text_view.set_right_margin(6)
    text_view.get_buffer().set_text(assessment)
    content.pack_start(text_view, True, True, 0)
    _append_csv_column_details(dialog, csv_sections, content)

    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroller.set_size_request(-1, 220)
    scroller.add(content)
    area = cast(Gtk.Box, dialog.get_message_area())
    area.pack_start(scroller, True, True, 6)
    scroller.show_all()
    return scroller


def _run_import_analyser_with_progress(
    filename: str, analyser: ImportAnalyzer, parent: Any
) -> ImportAnalysis:
    """Run a bounded analyzer in a cancellable worker while GTK stays responsive."""
    cancelled = Event()
    progress = Gtk.Dialog(
        title=_("Analyzing import file"), transient_for=parent, modal=True
    )
    progress.add_button(_("Cancel analysis"), Gtk.ResponseType.CANCEL)
    content = progress.get_content_area()
    status = Gtk.Label(
        label=_("Checking supported record elements in the selected file…")
    )
    status.set_line_wrap(True)
    status.set_margin_start(12)
    status.set_margin_end(12)
    status.set_margin_top(12)
    status.set_margin_bottom(12)
    spinner = Gtk.Spinner()
    spinner.start()
    row = Gtk.Box(spacing=10)
    row.pack_start(spinner, False, False, 0)
    row.pack_start(status, True, True, 0)
    content.pack_start(row, True, True, 0)
    loop = GLib.MainLoop()

    def analyze() -> ImportAnalysis:
        """Run trusted add-on code on a stream with no database or GUI access."""
        with open(filename, "rb") as source:
            return analyser(
                source, limits=ImportAnalysisLimits(), cancelled=cancelled.is_set
            )

    _connect_import_analysis_cancellation(progress, cancelled, status)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(analyze)
        progress.set_default_response(Gtk.ResponseType.CANCEL)
        progress.show_all()

        def poll() -> bool:
            """Keep the GTK loop responsive until the bounded worker finishes."""
            if future.done():
                loop.quit()
                return False
            return True

        GLib.timeout_add(30, poll)
        loop.run()
        try:
            return future.result()
        finally:
            spinner.stop()
            progress.destroy()


def _connect_import_analysis_cancellation(
    dialog: Gtk.Dialog, cancelled: Event, status: Gtk.Label
) -> None:
    """Keep cancellation cooperative across button, window-close and Escape input."""

    def request() -> None:
        """Notify the worker once and keep progress visible until it finishes."""
        if not cancelled.is_set():
            cancelled.set()
            status.set_text(_("Cancellation requested; waiting for the analyzer…"))
            dialog.set_response_sensitive(Gtk.ResponseType.CANCEL, False)

    def cb_response(_widget: Gtk.Dialog, response_id: int) -> None:
        """Handle both the Cancel button and GTK's window-close response."""
        if response_id in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT):
            request()

    def cb_delete_event(_widget: Gtk.Dialog, _event: Any) -> bool:
        """Prevent the progress window closing before cooperative work ends."""
        request()
        return True

    def cb_key_press(_widget: Gtk.Dialog, event: Any) -> bool:
        """Route Escape to the same cancellation path as Cancel."""
        if event.keyval == Gdk.KEY_Escape:
            request()
            return True
        return False

    dialog.connect("response", cb_response)
    dialog.connect("delete-event", cb_delete_event)
    dialog.connect("key-press-event", cb_key_press)


from gramps.cli.grampscli import CLIDbLoader
from gramps.gen.config import config
from gramps.gen.db.exceptions import (
    DbUpgradeRequiredError,
    DbVersionError,
    DbPythonError,
    DbSupportedError,
    DbConnectionError,
)
from .pluginmanager import GuiPluginManager
from .dialog import (
    DBErrorDialog,
    ErrorDialog,
    InfoDialog,
    QuestionDialog2,
    WarningDialog,
)
from .user import User
from .importresult import ImportResult, ImportResultUser, import_results_for
from .activity import ActivityKind, ActivityOperation, ActivityOutcome, activity_for
from gramps.gen.errors import DbError
from .managedwindow import ManagedWindow


@dataclass(frozen=True, eq=False)
class _ImportTarget:
    """Bind the undo warning and file review to one writable tree session."""

    database: "DbReadBase"
    revision: int | None
    generation: int

    @classmethod
    def capture(cls, state: "DbState") -> "_ImportTarget":
        """Remember the active view, including its privacy boundaries."""
        database = state.db
        revision = getattr(database, "has_changed", None)
        return cls(
            database,
            revision if type(revision) is int else None,
            import_results_for(state).generation,
        )

    def same_session(self, state: "DbState") -> bool:
        """An importer may edit its own tree, but cannot transfer its report."""
        return (
            state.is_open()
            and state.db is self.database
            and import_results_for(state).generation == self.generation
        )

    def check(self, state: "DbState", parent: Gtk.Window) -> bool:
        """Stop before a batch write if consent no longer matches the destination."""
        if (
            self.same_session(state)
            and not self.database.readonly
            and self.revision is not None
            and getattr(self.database, "has_changed", None) == self.revision
        ):
            return True
        ErrorDialog(
            _("Import stopped before writing"),
            _(
                "The destination tree changed, closed or is not writable. "
                "Open the intended tree for editing and review the import again."
            ),
            parent=parent,
        )
        return False


# -------------------------------------------------------------------------
#
# DbLoader class
#
# -------------------------------------------------------------------------
class DbLoader(CLIDbLoader):
    _import_pending = False

    def __init__(self, dbstate: "DbState", uistate: "DisplayState") -> None:
        """Bind tree operations and their reports to this desktop window."""
        CLIDbLoader.__init__(self, dbstate)
        self.uistate = uistate
        self.import_info: object | None = None
        self.import_report_error: str | None = None

    def _warn(self, title: str, warnmessage: str) -> None:
        """Show a database warning in the owning window."""
        WarningDialog(title, warnmessage, parent=self.uistate.window)

    def _errordialog(self, title: str, errormessage: str) -> int:
        """
        Show the error.
        In the GUI, the error is shown, and a return happens
        """
        ErrorDialog(title, errormessage, parent=self.uistate.window)
        return 1

    def _dberrordialog(self, msg: Exception | str) -> None:
        """Display the backend message without logging connection details."""
        DBErrorDialog(str(getattr(msg, "value", msg)), parent=self.uistate.window)
        _LOG.error("Database open failed (%s)", type(msg).__name__)

    def import_file(self) -> bool | None:
        """Do not re-enter an open warning, review or batch importer."""
        if self._import_pending:
            return False
        self._import_pending = True
        try:
            return self._choose_import_file()
        finally:
            self._import_pending = False

    def _choose_import_file(self) -> bool | None:
        """Explain batch-import recovery for every open tree, including empty trees."""
        self.import_info = None
        self.import_report_error = None
        if not self.dbstate.is_open():
            return False
        target = _ImportTarget.capture(self.dbstate)
        if not target.check(self.dbstate, self.uistate.window):
            return False
        # First thing first: import is a batch transaction
        # so we will lose the undo history. Warn the user.

        warn_dialog = QuestionDialog2(
            _("Undo history warning"),
            _(
                "Proceeding with import will erase the undo history "
                "for this session. In particular, you will not be able "
                "to revert the import or any changes made prior to it.\n\n"
                "If you think you may want to revert the import, "
                "please stop here and backup your database."
            ),
            _("_Proceed with import"),
            _("_Stop"),
            parent=self.uistate.window,
        )
        if not warn_dialog.run() or not target.check(self.dbstate, self.uistate.window):
            return False

        GrampsImportFileDialog(
            self.dbstate, self.uistate, callback=self.set_info, target=target
        )
        return None

    def set_info(self, info: object | None) -> None:
        """Keep the native importer's optional report for this attempt."""
        self.import_info = info
        self.import_report_error = None

    def import_info_text(self) -> str:
        """
        On import the importer can construct an info object about the import.
        If so, this method will return this text, otherwise the empty string
        is returned
        """
        formatter = getattr(self.import_info, "info_text", None)
        if callable(formatter):
            try:
                report = formatter()
                return "" if report is None else str(report)
            except Exception as error:
                self.import_report_error = str(error)
                _LOG.exception("Could not format import report")
        return ""

    def read_file(
        self,
        filename: str,
        username: str | None = None,
        password: str | None = None,
        *,
        read_only: bool = False,
    ) -> bool:
        """Switch trees, leaving signals disabled for post-load work on success."""
        if read_only:
            try:
                available = get_dbid_from_path(filename) == "sqlite" and os.path.isfile(
                    os.path.join(filename, "sqlite.db")
                )
            except (OSError, ValueError):
                available = False
            if not available:
                self._warn(
                    _("Cannot open read-only"),
                    _("Select an existing SQLite family tree. No tree was changed."),
                )
                return False
        manager = getattr(self.uistate, "viewmanager", None)
        if manager is not None and not manager.confirm_tree_change():
            return False

        mode = DBMODE_R if read_only else DBMODE_W
        if (
            not read_only
            and os.path.exists(filename)
            and not os.access(filename, os.W_OK)
        ):
            mode = DBMODE_R
            self._warn(
                _("Read only database"),
                _("You do not have write access to the selected file."),
            )

        self.dbstate.no_database()

        self.uistate.progress.show()
        self.uistate.pulse_progressbar(0)

        force_schema_upgrade = False
        approved_backend = None
        conversion_statistics = None
        try:
            while True:
                dbid = get_dbid_from_path(filename)
                if approved_backend is not None and dbid != approved_backend:
                    self._warn(_("Cannot open database"), _("The tree type changed."))
                    return False
                if read_only and dbid != "sqlite":
                    self._warn(_("Cannot open read-only"), _("The tree type changed."))
                    return False

                db = make_database(dbid)
                db.disable_signals()
                if db.requires_login() and username is None:
                    login = GrampsLoginDialog(self.uistate)
                    credentials = login.run()
                    if credentials is None:
                        return False
                    username, password = credentials

                try:
                    db.load(
                        filename,
                        self.uistate.pulse_progressbar,
                        mode,
                        force_schema_upgrade,
                        username=username,
                        password=password,
                    )
                    if self.dbstate.is_open():
                        self.dbstate.db.close(
                            user=User(
                                callback=self.uistate.pulse_progressbar,
                                uistate=self.uistate,
                                dbstate=self.dbstate,
                            )
                        )
                    self.dbstate.change_database(db)
                    statistics = (
                        getattr(db, "upgrade_statistics", None) or conversion_statistics
                    )
                    if isinstance(statistics, str) and statistics:
                        InfoDialog(
                            _("Upgrade Statistics"),
                            statistics,
                            monospaced=True,
                            parent=self.uistate.window,
                        )
                    return True
                except (DbSupportedError, DbUpgradeRequiredError) as msg:
                    if mode == DBMODE_R:
                        self._warn(_("Cannot upgrade a read-only tree"), str(msg))
                        return False
                    if force_schema_upgrade:
                        if dbid != "bsddb" or get_dbid_from_path(filename) != "sqlite":
                            self._warn(
                                _("Cannot open database"),
                                _("The database upgrade did not finish."),
                            )
                            return False
                        conversion_statistics = getattr(db, "upgrade_statistics", None)
                        approved_backend = "sqlite"
                        force_schema_upgrade = False
                        continue
                    if approved_backend is not None:
                        self._warn(
                            _("Cannot open database"),
                            _("The converted tree still needs an upgrade."),
                        )
                        return False
                    if QuestionDialog2(
                        _("Are you sure you want " "to upgrade this Family Tree?"),
                        str(msg),
                        _("I have made a backup,\n" "please upgrade my Family Tree"),
                        _("Cancel"),
                        parent=self.uistate.window,
                    ).run():
                        approved_backend = dbid
                        force_schema_upgrade = True
                        make_zip_backup(filename)
                    else:
                        self.dbstate.no_database()
                        break
        # Get here is there is an exception the while loop does not handle
        except DbVersionError as msg:
            self.dbstate.no_database()
            self._errordialog(_("Cannot open database"), str(msg))
        except DbPythonError as msg:
            self.dbstate.no_database()
            self._errordialog(_("Cannot open database"), str(msg))
        except DbConnectionError as msg:
            self.dbstate.no_database()
            self._warn(_("Cannot open database"), str(msg))
        except OSError as msg:
            self.dbstate.no_database()
            self._errordialog(_("Could not open file: %s") % filename, str(msg))
        except DbError as msg:
            self.dbstate.no_database()
            self._dberrordialog(msg)
        except Exception as newerror:
            self.dbstate.no_database()
            self._dberrordialog(newerror)

        finally:
            self.uistate.progress.hide()
        return False


# -------------------------------------------------------------------------
#
# FileChooser filters: what to show in the file chooser
#
# -------------------------------------------------------------------------
def add_all_files_filter(chooser: Gtk.FileChooser) -> None:
    """
    Add an all-permitting filter to the file chooser dialog.
    """
    mime_filter = Gtk.FileFilter()
    mime_filter.set_name(_("All files"))
    mime_filter.add_pattern("*")
    chooser.add_filter(mime_filter)


def icase(ext: str) -> str:
    """
    Return a glob representing a case insensitive file extension.
    """
    return "".join(f"[{letter.lower()}{letter.upper()}]" for letter in ext)


# -------------------------------------------------------------------------
#
# Format selectors: explictly set the format of the file
#
# -------------------------------------------------------------------------
class GrampsFormatWidget(Gtk.ComboBox):
    def __init__(self) -> None:
        """Initialise an empty importer selector."""
        Gtk.ComboBox.__init__(self, model=None)

    def set(
        self,
        format_list: Sequence[tuple[str, str] | tuple[str, str, ImportPlugin | None]],
    ) -> None:
        """Keep extension, label and optional importer together in display order."""
        self.store = Gtk.ListStore(GObject.TYPE_STRING)
        self.set_model(self.store)
        cell = Gtk.CellRendererText()
        self.pack_start(cell, True)
        self.add_attribute(cell, "text", 0)
        self.format_list = format_list

        for format_entry in format_list:
            label = format_entry[1]
            self.store.append(row=[label])
        self.set_active(0)

    def get_value(self) -> str | None:
        """Return the active extension or automatic detection mode."""
        active = self.get_active()
        if active < 0:
            return None
        return self.format_list[active][0]

    def get_plugin(self) -> ImportPlugin | None:
        """Return the exact importer selected by name, if one was selected."""
        active = self.get_active()
        if active < 0:
            return None
        selected = self.format_list[active]
        return selected[2] if len(selected) == 3 else None


def format_maker() -> tuple[Gtk.Box, GrampsFormatWidget]:
    """
    A factory function making format selection widgets.

    Accepts a list of formats to include into selector.
    The auto selection is always added as the first one.
    The returned box contains both the label and the selector.
    """
    pmgr = GuiPluginManager.get_instance()
    format_list: list[tuple[str, str, ImportPlugin | None]] = [
        ("auto", _("Automatically detected"), None)
    ]

    for plugin in pmgr.get_import_plugins():
        format_list.append((plugin.get_extension(), plugin.get_name(), plugin))

    type_selector = GrampsFormatWidget()
    type_selector.set(format_list)

    box = Gtk.Box()
    label = Gtk.Label(label=_("Select file _type:"))
    label.set_use_underline(True)
    label.set_mnemonic_widget(type_selector)
    box.pack_start(label, expand=False, fill=False, padding=6)
    box.add(type_selector)
    box.show_all()
    return (box, type_selector)


class GrampsLoginDialog(ManagedWindow):
    window: Gtk.Dialog

    def __init__(self, uistate: "DisplayState") -> None:
        """
        A login dialog to obtain credentials to connect to a database
        """
        self.title = _("Login")
        ManagedWindow.__init__(self, uistate, [], self.__class__, modal=True)

        dialog = Gtk.Dialog(transient_for=uistate.window)
        grid = Gtk.Grid()
        grid.set_border_width(6)
        grid.set_row_spacing(6)
        grid.set_column_spacing(6)
        label = Gtk.Label.new_with_mnemonic(_("_Username:"))
        grid.attach(label, 0, 0, 1, 1)
        self.username = Gtk.Entry()
        label.set_mnemonic_widget(self.username)
        self.username.set_hexpand(True)
        grid.attach(self.username, 1, 0, 1, 1)
        label = Gtk.Label.new_with_mnemonic(_("_Password:"))
        grid.attach(label, 0, 1, 1, 1)
        self.password = Gtk.Entry()
        label.set_mnemonic_widget(self.password)
        self.password.set_hexpand(True)
        self.password.set_visibility(False)
        self.password.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        grid.attach(self.password, 1, 1, 1, 1)
        dialog.get_content_area().pack_start(grid, True, True, 0)
        dialog.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Log in"), Gtk.ResponseType.OK
        )
        self.set_window(dialog, None, self.title)

    def run(self) -> tuple[str, str] | None:
        """Read the entries only after explicit approval, then clear the password."""
        self.show()
        try:
            if self.window.run() == Gtk.ResponseType.OK and self.opened:
                return self.username.get_text(), self.password.get_text()
            return None
        finally:
            self.password.set_text("")
            if self.opened:
                self.close()


class GrampsImportFileDialog(ManagedWindow):
    _activity_operation: ActivityOperation | None = None
    _importing = False
    import_info: Any = None

    def __init__(
        self,
        dbstate: "DbState",
        uistate: "DisplayState",
        callback: Callable[[Any], None] | None = None,
        *,
        target: _ImportTarget | None = None,
    ) -> None:
        """
        A dialog to import a file into Gramps
        """
        self.dbstate = dbstate
        target = target or _ImportTarget.capture(dbstate)

        self.title = _("Import Family Tree")
        ManagedWindow.__init__(self, uistate, [], self.__class__, modal=True)
        # the import_dialog.run() below makes it modal, so any change to
        # the previous line's "modal" would require that line to be changed

        pmgr = GuiPluginManager.get_instance()

        import_dialog = Gtk.FileChooserDialog(
            title="",
            transient_for=self.uistate.window,
            action=Gtk.FileChooserAction.OPEN,
        )
        import_dialog.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("Import"), Gtk.ResponseType.OK
        )
        self.set_window(import_dialog, None, self.title)
        self.setup_configs("interface.grampsimportfiledialog", 780, 630)
        import_dialog.set_local_only(False)

        # Add all supported files depending on available plugins
        gramps_filter = Gtk.FileFilter()
        gramps_filter.set_name(_("All supported files"))
        import_dialog.add_filter(gramps_filter)

        # Always add automatic (match all files) filter
        add_all_files_filter(import_dialog)  # *

        # Add more file type selections for available importers
        for plugin in pmgr.get_import_plugins():
            file_filter = Gtk.FileFilter()
            name = "%s (.%s)" % (plugin.get_name(), plugin.get_extension())
            file_filter.set_name(name)
            file_filter.add_pattern("*.%s" % icase(plugin.get_extension()))
            gramps_filter.add_pattern("*.%s" % icase(plugin.get_extension()))
            import_dialog.add_filter(file_filter)

        box, type_selector = format_maker()
        import_dialog.set_extra_widget(box)

        import_dialog.set_current_folder(config.get("paths.recent-import-dir"))
        self.run_import_file_chooser(
            import_dialog, pmgr, type_selector, callback, target=target
        )

    def run_import_file_chooser(
        self,
        import_dialog: Gtk.FileChooserDialog,
        pmgr: GuiPluginManager,
        type_selector: GrampsFormatWidget,
        callback: Callable[[Any], None] | None,
        *,
        target: _ImportTarget | None = None,
    ) -> None:
        """Keep the managed chooser active until import succeeds or it closes."""
        target = target or _ImportTarget.capture(self.dbstate)
        while target.check(self.dbstate, self.uistate.window):
            # the import_dialog.run() makes it modal, so any change to that
            # line would require the ManagedWindow.__init__ to be changed also
            response = import_dialog.run()
            if response != Gtk.ResponseType.OK:
                break
            if not target.check(self.dbstate, self.uistate.window):
                break
            filename = import_dialog.get_filename()
            if self.check_errors(filename) or not filename:
                # displays errors if any
                continue

            extension = type_selector.get_value()
            get_plugin = getattr(type_selector, "get_plugin", None)
            selected_plugin = get_plugin() if callable(get_plugin) else None
            if extension == "auto":
                # Guess the file format based on the file extension.
                # This will get the lower case extension without a period,
                # or an empty string.
                extension = os.path.splitext(filename)[-1][1:].lower()

            review_cancelled = False
            plugins = (
                [selected_plugin]
                if selected_plugin is not None
                else pmgr.get_import_plugins()
            )
            for plugin in plugins:
                if extension == plugin.get_extension():
                    importer = plugin.get_import_function()
                    importer_name = plugin.get_name()
                    destination = target.database.get_dbname() or _(
                        "Currently open family tree"
                    )
                    identity = review_importer_file(
                        filename,
                        plugin,
                        destination,
                        self.uistate.window,
                    )
                    if identity is None:
                        review_cancelled = True
                        break
                    self.close()
                    invoked = self.do_import(
                        importer,
                        filename,
                        identity,
                        importer_name=importer_name,
                        target=target,
                    )
                    if (
                        invoked
                        and callback is not None
                        and target.same_session(self.dbstate)
                    ):
                        callback(self.import_info)
                    return

            if review_cancelled:
                continue

            # Finally, we give up and declare this an unknown format
            ErrorDialog(
                _("Could not open file: %s") % filename,
                _(
                    'File type "%s" is unknown to Gramps.\n\n'
                    "Valid types are: Gramps database, native XML (.gramps), "
                    "native media package, GEDCOM, and others."
                )
                % extension,
                parent=self.uistate.window,
            )

        if getattr(self, "opened", True):
            self.close()

    def check_errors(self, filename: str | None) -> bool:
        """
        Run common error checks and return True if any found.

        In this process, a warning dialog can pop up.

        """
        if not isinstance(filename, str) or not filename:
            return True

        filename = os.path.normpath(os.path.abspath(filename))

        if len(filename) == 0:
            return True
        elif os.path.isdir(filename):
            ErrorDialog(
                _("Cannot open file"),
                _("The selected file is a directory, not a file.\n"),
                parent=self.uistate.window,
            )
            return True
        elif os.path.exists(filename):
            if not os.access(filename, os.R_OK):
                ErrorDialog(
                    _("Cannot open file"),
                    _("You do not have read access to the selected file."),
                    parent=self.uistate.window,
                )
                return True
        else:
            ErrorDialog(
                _("Cannot open file"),
                _("The selected import file does not exist."),
                parent=self.uistate.window,
            )
            return True

        return False

    def do_import(
        self,
        importer: Callable[..., Any],
        filename: str,
        identity: ImportFileIdentity | None = None,
        importer_name: str = "",
        *,
        target: _ImportTarget | None = None,
    ) -> bool:
        """Return whether the importer was invoked, not whether it succeeded."""
        if self._importing:
            return False
        self._importing = True
        self.import_info = None
        try:
            if not self._file_current(filename, identity):
                return False
            target = target or _ImportTarget.capture(self.dbstate)
            if not target.check(self.dbstate, self.uistate.window):
                return False
            self.uistate.set_sensitive(False)
            try:
                self._begin_progress()
                if not target.check(self.dbstate, self.uistate.window):
                    return False
                return self._run_import(
                    importer, filename, identity, importer_name, target
                )
            finally:
                try:
                    self._end_progress()
                finally:
                    self.uistate.set_sensitive(True)
        finally:
            self._importing = False

    def _file_current(self, filename: str, identity: ImportFileIdentity | None) -> bool:
        """Keep the reviewed file identity across the native progress redraw."""
        if identity is not None and import_file_identity(filename) != identity:
            ErrorDialog(
                _("Import file changed"),
                _(
                    "The selected file changed after review. Review it again before importing."
                ),
                parent=self.uistate.window,
            )
            return False
        return True

    def _run_import(
        self,
        importer: Callable[..., Any],
        filename: str,
        identity: ImportFileIdentity | None,
        importer_name: str,
        target: _ImportTarget,
    ) -> bool:
        """Recheck after activity and count callbacks and record only real attempts."""
        database = target.database
        history = import_results_for(self.dbstate)
        invoked = False
        try:
            destination = database.get_dbname() or _("Currently open family tree")
        except Exception:
            destination = _("Currently open family tree")
        result = ImportResult(
            database, filename, importer_name or _("Native importer"), destination
        )
        result.implementation = "%s.%s" % (
            getattr(importer, "__module__", ""),
            getattr(importer, "__qualname__", type(importer).__name__),
        )
        result.capture_counts(before=True)
        if not target.check(self.dbstate, self.uistate.window):
            return False
        operation = activity_for(self.dbstate).start(ActivityKind.IMPORT)
        self._activity_operation = operation
        outcome = ActivityOutcome.IMPORT_FAILED
        user = None
        try:
            user = ImportResultUser(
                result,
                callback=self._pulse_progress,
                uistate=self.uistate,
                dbstate=self.dbstate,
                activity=operation,
            )
            if not target.check(
                self.dbstate, self.uistate.window
            ) or not self._file_current(filename, identity):
                return False
            invoked = True
            # an importer can return an object with info, object.info_text()
            # returns that info. Otherwise None is set to import_info
            self.import_info = importer(
                database,
                filename,
                user,
            )
            result.returned(self.import_info)
            import_returned = self.import_info is not False
            if self.import_info is False:
                self.import_info = None
                ErrorDialog(
                    _("Import did not complete"),
                    _(
                        "The importer reported a failure. Inspect the current tree for partial changes before importing again."
                    ),
                    parent=self.uistate.window,
                )
            if target.same_session(self.dbstate):
                dirname = os.path.dirname(filename) + os.path.sep
                config.set("paths.recent-import-dir", dirname)
            if import_returned:
                # Legacy importers normally return None. Only the explicit
                # failure above owns a failure result; no item counts are inferred.
                outcome = ActivityOutcome.IMPORT_RETURNED
        except UnicodeError as msg:
            result.failed(msg)
            ErrorDialog(
                _("Could not import file: %s") % filename,
                _(
                    "The import stopped because of an encoding problem. "
                    "The current tree may contain partial changes. Inspect "
                    "it before importing again, and resolve the encoding "
                    "problem before retrying."
                )
                + "\n\n"
                + str(msg),
                parent=self.uistate.window,
            )
        except Exception as error:
            result.failed(error)
            self.import_info = None
            _LOG.error("Failed to import database.", exc_info=True)
            ErrorDialog(
                _("Import failed"),
                _(
                    "The import stopped. The current tree may contain partial changes. Inspect it before importing again."
                )
                + "\n\n"
                + str(error),
                parent=self.uistate.window,
            )
        finally:
            try:
                if invoked and target.same_session(self.dbstate):
                    result.capture_counts(before=False)
                    result.ended = datetime.now()
                    history.add(result, generation=target.generation)
            finally:
                self._activity_operation = None
                try:
                    operation.finish(outcome)
                finally:
                    if user is not None:
                        user.end_progress()
        return invoked

    def build_menu_names(self, obj: object) -> tuple[str, None]:
        """Expose the modal chooser title without a separate menu entry."""
        return (self.title, None)

    def _begin_progress(self) -> None:
        """Show progress before the final destination and file checks."""
        self.uistate.set_busy_cursor(True)
        self.uistate.progress.show()
        self.uistate.pulse_progressbar(0)

    def _pulse_progress(self, value: float) -> None:
        """Update both the activity journal and the native progress display."""
        operation = getattr(self, "_activity_operation", None)
        if operation is not None:
            operation.update(value)
        self.uistate.pulse_progressbar(value)

    def _end_progress(self) -> None:
        """Restore the cursor and progress display after every attempt."""
        try:
            self.uistate.set_busy_cursor(False)
        finally:
            self.uistate.progress.hide()
