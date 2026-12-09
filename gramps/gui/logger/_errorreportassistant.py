#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2012       Nick Hall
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

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import GdkPixbuf
from gi.repository import GObject

import cairo
import sys, os
import platform
import logging
from copy import copy
from pathlib import Path
from typing import Any

import gramps

try:
    import berkeleydb as bsddb  # ok, in try/except

    BSDDB_STR = str(bsddb.__version__) + " " + str(bsddb.db.version())
except:
    try:
        import bsddb3 as bsddb

        BSDDB_STR = str(bsddb.__version__) + " " + str(bsddb.db.version())
    except:
        BSDDB_STR = "not found"

try:
    import sqlite3

    sqlite3_version_str = sqlite3.sqlite_version
except:
    sqlite3_version_str = "not found"

try:
    import orjson

    try:
        orjson_str = orjson.__version__
    except:  # any failure to 'get' the version
        orjson_str = "unknown version"

except ImportError:
    orjson_str = "not found"

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.const import ICON, SPLASH, URL_BUGTRACKER
from gramps.gen.constfunc import get_env_var
from gramps.version import VERSION
from ..display import display_help, display_url, launch_url
from ..managedwindow import ManagedWindow


# -------------------------------------------------------------------------
#
# ErrorDetailSnapshot
#
# -------------------------------------------------------------------------
class ErrorDetailSnapshot:
    """Keep an error dialog's triggering record independent of later log messages."""

    def __init__(self, detail: Any) -> None:
        """Freeze local formatted detail and a detached structured logging record."""
        getter = getattr(detail, "get_record", None)
        record = getter() if callable(getter) else None
        self.record = copy(record) if isinstance(record, logging.LogRecord) else None
        formatter = getattr(detail, "format", None)
        formatted = getattr(detail, "get_formatted_log", None)
        if self.record is not None and callable(formatter):
            self.text = formatter(copy(self.record))
        elif callable(formatted):
            self.text = formatted()
        else:
            self.text = str(detail)
        metadata = getattr(detail, "get_exception_metadata", None)
        captured = metadata() if callable(metadata) else None
        self.exception_metadata = None
        if captured is not None:
            name, sites = captured
            self.exception_metadata = (
                str(name),
                tuple((str(path), int(line)) for path, line in sites),
            )

    def get_record(self) -> logging.LogRecord | None:
        """Expose the captured structured record without formatting its arguments."""
        return self.record

    def get_formatted_log(self) -> str:
        """Return the frozen local detail displayed by the original error window."""
        return self.text

    def get_exception_metadata(self) -> tuple[str, tuple[tuple[str, int], ...]] | None:
        """Retain detached add-on exception metadata across report snapshot adapters."""
        return self.exception_metadata


# -------------------------------------------------------------------------
#
# ErrorReportAssistant
#
# -------------------------------------------------------------------------
class ErrorReportAssistant(ManagedWindow, Gtk.Assistant):
    """
    Give the user an opportunity to report an error on the Gramps bug
    reporting system.
    """

    def __init__(self, error_detail, rotate_handler, ownthread=False, parent=None):
        Gtk.Assistant.__init__(self)
        ManagedWindow.__init__(self, None, [], self.__class__, modal=True)
        if parent is not None:  # the next two will not be set in ManagedWindow
            self.parent_window = parent
            self.other_modal_window = parent
        self.set_window(self, None, None, isWindow=True)
        if self.parent_window is not None:
            self.setup_configs("interface.errorreportassistant", 780, 520)

        self._detail_snapshot = ErrorDetailSnapshot(error_detail)
        self._error_detail = self._detail_snapshot.get_formatted_log()
        self._rotate_handler = rotate_handler
        self._recent_records = ()
        if isinstance(rotate_handler, logging.Handler):
            self._recent_records = tuple(
                copy(record) for record in rotate_handler.get_buffer()
            )
            recent_text = [
                rotate_handler.format(copy(record)) for record in self._recent_records
            ]
        elif rotate_handler is not None:
            recent_text = list(rotate_handler.get_formatted_log(self._error_detail))
        else:
            recent_text = []
        self._local_error_details = "\n\n".join(
            [self._error_detail]
            + [text for text in recent_text if text != self._error_detail]
        )
        self._error_detail_mode = "overview"
        self._error_detail_drafts: dict[str, str | None] = {
            "overview": None,
            "raw": None,
        }
        self._system_raw_seeded = False
        self._system_fields: list[tuple[Gtk.CheckButton, str, str]] = []

        self._sys_information_text_buffer = None
        self._user_information_text_buffer = None
        self._error_details_text_buffer = None
        self._final_report_text_buffer = None
        self._copy_status_label = None
        self._copy_button = None
        self._last_copied_report_text = None
        self._completion_label = None
        self._tracker_status_label = None

        self.set_title(_("Error Report Assistant"))
        self.connect("close", self.do_close)
        self.connect("cancel", self.do_close)
        self.connect("prepare", self.prepare)

        # create the assistant pages
        self.create_page_intro()
        self.build_page1()
        self.build_page2()
        self.build_page3()
        self.build_page4()
        self.build_page5()
        self.create_page_summary()
        for buffer in (
            self._error_details_text_buffer,
            self._sys_information_text_buffer,
            self._user_information_text_buffer,
        ):
            buffer.connect("changed", self.cb_report_content_changed)

        self.show()  # ManagedWindow

        self.ownthread = ownthread
        if self.ownthread:
            Gtk.main()

    def do_close(self, *obj):
        """
        Close the assistant.
        """
        if self.parent_window is not None:
            self._save_position(save_config=False)  # the next line saves it
            self._save_size()
        self.destroy()
        if self.ownthread:
            Gtk.main_quit()

    def prepare(self, assistant, page):
        """
        Prepare pages prior to display.
        """
        self.page4_update()
        self.set_page_complete(page, True)

    def _copy_to_clipboard(self, obj=None):
        """
        Copy the bug report to the clipboard.
        """
        report_text = self._get_final_report_text()
        try:
            clipboard = Gtk.Clipboard.get_for_display(
                Gdk.Display.get_default(), Gdk.SELECTION_CLIPBOARD
            )
            clipboard.set_text(report_text, -1)
        except Exception as error:
            self._set_copy_status(
                _("Copy failed: %s. Select Copy to clipboard to retry.")
                % self._format_clipboard_error(error)
            )
            return False

        self._last_copied_report_text = report_text
        status = _("Report copied to the clipboard.")
        try:
            primary_clipboard = Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY)
            primary_clipboard.set_text(report_text, -1)
        except Exception as error:
            status = _(
                "Report copied to the clipboard. PRIMARY selection was unavailable: %s."
            ) % self._format_clipboard_error(error)
        self._set_copy_status(status)
        return True

    def _get_final_report_text(self):
        """Return the exact text currently shown in the report summary."""
        return self._final_report_text_buffer.get_text(
            self._final_report_text_buffer.get_start_iter(),
            self._final_report_text_buffer.get_end_iter(),
            True,
        )

    @staticmethod
    def _format_clipboard_error(error):
        """Format literal clipboard failure details for selectable display."""
        detail = str(error).strip() or _("No additional details were provided")
        return _("%(type)s: %(detail)s") % {
            "type": type(error).__name__,
            "detail": detail,
        }

    def _set_copy_status(self, message):
        """Show selectable copy feedback without moving keyboard focus."""
        self._copy_status_label.set_text(message)

    def _final_report_changed(self, buffer):
        """Mark a previously copied report stale when its content changes."""
        if self._last_copied_report_text is not None:
            if self._get_final_report_text() != self._last_copied_report_text:
                self._set_copy_status(_("Report changed; copy again."))
            else:
                self._set_copy_status(_("Report copied to the clipboard."))

    def _start_email_client(self, obj=None):
        """
        Start an email client to send the report.
        """
        display_url(
            "mailto:gramps-bugs@lists.sourceforge.net?subject="
            '"bug report"&body="%s"'
            % self._final_report_text_buffer.get_text(
                self._final_report_text_buffer.get_start_iter(),
                self._final_report_text_buffer.get_end_iter(),
                True,
            )
        )

    def _start_gramps_bts_in_browser(self, obj=None):
        """
        Start a web browser to report the bug.
        """
        self.cb_open_tracker(obj)

    def cb_open_tracker(self, obj: object = None) -> None:
        """Request only the exact tracker link while retaining the report draft."""
        result = launch_url(URL_BUGTRACKER)
        if result.accepted:
            self._tracker_status_label.set_text(
                _(
                    "The desktop accepted the browser request. This does not "
                    "confirm the page loaded or submit the report. Paste and "
                    "submit the selected report in the tracker when ready."
                )
            )
            self._tracker_button.set_label(_("Open bug tracker again"))
        else:
            self._tracker_status_label.set_text(
                _(
                    "%(failure)s The report "
                    "remains here. Retry opening, or copy the tracker link."
                )
                % {
                    "failure": result.failure,
                }
            )
            self._tracker_button.set_label(_("Retry opening bug tracker"))

    def cb_copy_tracker_link(self, obj: object = None) -> None:
        """Copy only the tracker target and retire any current report-copy claim."""
        try:
            clipboard = Gtk.Clipboard.get_for_display(
                self.get_display(), Gdk.SELECTION_CLIPBOARD
            )
            clipboard.set_text(URL_BUGTRACKER, -1)
        except Exception as error:
            self._tracker_status_label.set_text(
                _("Tracker link copy failed (%s). Select the link to copy it manually.")
                % type(error).__name__
            )
            return
        self._last_copied_report_text = None
        self._tracker_status_label.set_text(_("Tracker link copied to the clipboard."))
        self._set_copy_status(
            _(
                "The clipboard now contains the tracker link. Copy the report again "
                "before pasting it into the tracker."
            )
        )

    def _get_sys_information(self):
        """
        Get relevant system information.
        """
        distribution = ""  # print nothing if there's nothing to print
        if hasattr(os, "uname"):
            distribution = "Distribution: %s\n" % os.uname()[2]

        sqlite = f"sqlite version: {sqlite3_version_str} \n"

        return (
            "Gramps version: %s \n"
            "Python version: %s \n"
            "BSDDB version: %s \n"
            "%s"
            "orjson version: %s\n"
            "LANG: %s\n"
            "OS: %s\n"
            "%s\n"
            "GTK version    : %s\n"
            "gobject version: %s\n"
            "cairo version  : %s"
            % (
                str(VERSION),
                platform.python_version(),
                BSDDB_STR,
                sqlite,
                orjson_str,
                get_env_var("LANG", ""),
                platform.system(),
                distribution,
                "%d.%d.%d"
                % (
                    Gtk.get_major_version(),
                    Gtk.get_minor_version(),
                    Gtk.get_micro_version(),
                ),
                "%d.%d.%d" % GObject.pygobject_version,
                cairo.version_info,
            )
        )

    @staticmethod
    def native_module(filename: str) -> str:
        """Name a native source module without exposing an absolute or add-on path."""
        try:
            relative = (
                Path(filename)
                .resolve()
                .relative_to(Path(gramps.__file__).resolve().parent)
            )
            parts = relative.with_suffix("").parts
            if all(part.isascii() and part.isidentifier() for part in parts):
                return ".".join(("gramps", *parts))
        except (OSError, ValueError):
            pass
        return _("External component")

    def _get_error_overview(self) -> str:
        """Describe error types and native call sites without messages, paths or locals."""
        record = self._detail_snapshot.get_record()
        lines = []
        if record is not None:
            severity = {
                logging.CRITICAL: "CRITICAL",
                logging.ERROR: "ERROR",
                logging.WARNING: "WARNING",
                logging.INFO: "INFO",
                logging.DEBUG: "DEBUG",
            }.get(record.levelno, _("Other"))
            lines.append(_("Severity: %s") % severity)
            lines.append(_("Component: %s") % self.native_module(record.pathname))
            frozen = self._detail_snapshot.get_exception_metadata()
            if frozen is not None:
                name, sites = frozen
                if not name.isascii() or not name.isidentifier():
                    name = "Exception"
                lines.append(_("Exception type: %s") % name)
                for path, line in sites:
                    lines.append(
                        _("Call site: %(module)s, line %(line)d")
                        % {
                            "module": self.native_module(path),
                            "line": line,
                        }
                    )
            elif record.exc_info:
                exception_type, _exception, trace = record.exc_info
                name = getattr(exception_type, "__name__", "Exception")
                if (
                    not isinstance(name, str)
                    or not name.isascii()
                    or not name.isidentifier()
                ):
                    name = "Exception"
                lines.append(_("Exception type: %s") % name)
                while trace is not None:
                    lines.append(
                        _("Call site: %(module)s, line %(line)d")
                        % {
                            "module": self.native_module(
                                trace.tb_frame.f_code.co_filename
                            ),
                            "line": trace.tb_lineno,
                        }
                    )
                    trace = trace.tb_next
        if self._recent_records:
            lines.append(_("Recent local log entries: %d") % len(self._recent_records))
        return "\n".join(lines)

    def _get_system_version_fields(self) -> list[tuple[str, str]]:
        """Offer explicit software versions and OS family without environment values."""
        system = platform.system()
        if system not in ("Windows", "Linux", "Darwin", "FreeBSD", "OpenBSD", "NetBSD"):
            system = _("Other")
        return [
            (_("Gramps version"), str(VERSION)),
            (_("Python version"), platform.python_version()),
            (
                _("GTK version"),
                "%d.%d.%d"
                % (
                    Gtk.get_major_version(),
                    Gtk.get_minor_version(),
                    Gtk.get_micro_version(),
                ),
            ),
            (_("PyGObject version"), "%d.%d.%d" % GObject.pygobject_version),
            (_("Cairo version"), ".".join(str(part) for part in cairo.version_info)),
            (_("SQLite version"), sqlite3_version_str),
            (_("BSDDB version"), BSDDB_STR),
            (_("orjson version"), orjson_str),
            (_("Operating system family"), system),
        ]

    def cb_error_detail_mode(self, button: Gtk.CheckButton) -> None:
        """Keep separately edited overview and raw drafts across explicit mode changes."""
        self._error_detail_drafts[self._error_detail_mode] = (
            self._error_details_text_buffer.get_text(
                self._error_details_text_buffer.get_start_iter(),
                self._error_details_text_buffer.get_end_iter(),
                True,
            )
        )
        self._error_detail_mode = "raw" if button.get_active() else "overview"
        draft = self._error_detail_drafts[self._error_detail_mode]
        if draft is None:
            draft = (
                self._local_error_details
                if button.get_active()
                else self._get_error_overview()
            )
        self._error_details_text_buffer.set_text(draft)
        self.cb_report_content_changed()

    def cb_system_detail_mode(self, button: Gtk.CheckButton) -> None:
        """Include full system details only after an explicit report-local choice."""
        if button.get_active() and not self._system_raw_seeded:
            self._sys_information_text_buffer.set_text(self._get_sys_information())
            self._system_raw_seeded = True
        self._system_detail_view.set_sensitive(button.get_active())
        self.cb_report_content_changed()

    def cb_report_content_changed(self, *args: Any) -> None:
        """Keep the exact final report and stale-copy feedback aligned with choices."""
        if self._final_report_text_buffer is not None:
            self.page4_update()

    def _included_system_information(self) -> str:
        """Compose only selected version fields and explicitly included editable detail."""
        lines = [
            "%s: %s" % (label, value)
            for button, label, value in self._system_fields
            if button.get_active()
        ]
        if self._include_system_details.get_active():
            lines.append(
                self._sys_information_text_buffer.get_text(
                    self._sys_information_text_buffer.get_start_iter(),
                    self._sys_information_text_buffer.get_end_iter(),
                    True,
                )
            )
        return "\n".join(lines)

    def _reset_error_details(self, obj=None):
        """
        Reset the error details buffer to its original contents.
        """
        self._error_details_text_buffer.set_text(
            self._local_error_details
            if self._error_detail_mode == "raw"
            else self._get_error_overview()
        )

    def _clear_error_details(self, obj=None):
        """
        Clear the error details buffer.
        """
        self._error_details_text_buffer.delete(
            self._error_details_text_buffer.get_start_iter(),
            self._error_details_text_buffer.get_end_iter(),
        )

    def _reset_sys_information(self, obj=None):
        """
        Reset the system information buffer to its original contents.
        """
        self._sys_information_text_buffer.set_text(
            self._get_sys_information()
            if self._include_system_details.get_active()
            else ""
        )
        for button, _label, _value in self._system_fields:
            button.set_active(True)

    def _clear_sys_information(self, obj=None):
        """
        Clear the system information buffer.
        """
        self._sys_information_text_buffer.delete(
            self._sys_information_text_buffer.get_start_iter(),
            self._sys_information_text_buffer.get_end_iter(),
        )
        for button, _label, _value in self._system_fields:
            button.set_active(False)

    def _clear_user_information(self, obj=None):
        """
        Clear the user information buffer.
        """
        self._user_information_text_buffer.delete(
            self._user_information_text_buffer.get_start_iter(),
            self._user_information_text_buffer.get_end_iter(),
        )

    def create_page_intro(self):
        """
        Create the introduction page.
        """
        label = Gtk.Label(label=self.get_intro_text())
        label.set_line_wrap(True)

        image = Gtk.Image()
        image.set_from_file(SPLASH)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(image, False, False, 5)
        box.pack_start(label, False, False, 5)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("Report a bug"))
        self.set_page_type(page, Gtk.AssistantPageType.INTRO)

    def get_intro_text(self):
        """
        Return the text of the introduction page.
        """
        return _(
            "This is the Bug Reporting Assistant. It will "
            "help you to make a bug report to the Gramps "
            "developers that will be as detailed as possible.\n\n"
            "The assistant starts with a diagnostic overview and selected software "
            "versions. Raw error messages, recent logs and full system details stay "
            "local unless you explicitly include them in this report. "
            "At the end of the assistant you will be asked to "
            "file a bug report on the Gramps bug tracking system. "
            "The assistant will place the bug report on the clip board so "
            "that you can paste it into the form on the bug tracking "
            "website and review exactly what information you want to "
            "include."
        )

    def build_page1(self):
        """
        Build the error details page.
        """
        label = Gtk.Label(
            label=_(
                "The report starts with error types and native call sites. It excludes "
                "raw messages, exception text, absolute paths, source lines and local "
                "variables. If you include raw detail, review it for personal data, "
                "tree content, account details and credentials before copying."
            )
        )
        label.set_halign(Gtk.Align.START)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.set_line_wrap(True)

        swin = Gtk.ScrolledWindow()
        swin.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        textview = Gtk.TextView()
        textview.get_accessible().set_name(_("Error details included in report"))

        self._error_details_text_buffer = textview.get_buffer()
        self._reset_error_details()

        swin.add(textview)

        sw_frame = Gtk.Frame()
        sw_frame.add(swin)

        self._include_raw_error = Gtk.CheckButton(
            label=_("Include raw error and recent log messages in this report")
        )
        self._include_raw_error.connect("toggled", self.cb_error_detail_mode)

        local_view = Gtk.TextView()
        local_view.set_editable(False)
        local_view.set_cursor_visible(False)
        local_view.get_buffer().set_text(self._local_error_details)
        local_view.get_accessible().set_name(
            _("Local diagnostics excluded from report by default")
        )
        local_scroll = Gtk.ScrolledWindow()
        local_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        local_scroll.set_min_content_height(120)
        local_scroll.add(local_view)
        local_details = Gtk.Expander(label=_("Inspect original local diagnostics"))
        local_details.add(local_scroll)

        reset = Gtk.Button(label=_("Reset"))
        reset.connect("clicked", self._reset_error_details)
        clear = Gtk.Button(label=_("Clear"))
        clear.connect("clicked", self._clear_error_details)

        button_box = Gtk.ButtonBox()
        button_box.set_border_width(6)
        button_box.set_spacing(6)
        button_box.set_layout(Gtk.ButtonBoxStyle.END)

        button_box.pack_end(reset, False, False, 0)
        button_box.pack_end(clear, False, False, 0)

        error_details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        error_details_box.pack_start(label, False, False, 0)
        error_details_box.pack_start(local_details, False, False, 0)
        error_details_box.pack_start(self._include_raw_error, False, False, 0)
        error_details_box.pack_start(sw_frame, True, True, 0)
        error_details_box.pack_start(button_box, False, False, 0)
        error_details_box.set_hexpand(True)
        error_details_box.set_vexpand(True)

        error_details_box.set_property("margin", 12)

        error_details_frame = Gtk.Frame()
        error_details_frame.set_border_width(3)
        error_details_frame.set_label("<b>%s</b>" % _("Error Details"))
        error_details_frame.get_label_widget().set_use_markup(True)

        error_details_frame.add(error_details_box)

        side_label = Gtk.Label(
            label=_(
                "Inspect the original error locally and choose the detail included "
                "in this report. You will have the opportunity "
                "to add further detail about the error "
                "in the following pages of the assistant."
            )
        )

        side_label.set_line_wrap(True)

        image = Gtk.Image()
        image.set_from_file(ICON)

        heading = Gtk.Box()
        heading.pack_start(side_label, True, True, 5)
        heading.pack_start(image, False, False, 5)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(heading, False, False, 5)
        box.pack_start(error_details_frame, True, True, 0)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("Error Details"))
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def build_page2(self):
        """
        Build the system information page.
        """
        label = Gtk.Label(
            label=_(
                "Please check the information below and "
                "correct anything that you know to be wrong or "
                "remove anything that you would rather not have "
                "included in the bug report."
            )
        )
        label.set_halign(Gtk.Align.START)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.set_line_wrap(True)

        swin = Gtk.ScrolledWindow()
        swin.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        textview = Gtk.TextView()

        self._sys_information_text_buffer = textview.get_buffer()
        self._system_detail_view = textview
        textview.get_accessible().set_name(
            _("Additional system information included only when selected")
        )
        textview.set_sensitive(False)
        self._include_system_details = Gtk.CheckButton(
            label=_("Include full system information or my edited details")
        )
        self._include_system_details.connect("toggled", self.cb_system_detail_mode)
        versions = Gtk.FlowBox()
        versions.set_selection_mode(Gtk.SelectionMode.NONE)
        versions.set_column_spacing(6)
        versions.set_row_spacing(4)
        versions.set_max_children_per_line(2)
        for title, value in self._get_system_version_fields():
            button = Gtk.CheckButton(label="%s: %s" % (title, value))
            button.get_child().set_line_wrap(True)
            button.get_child().set_max_width_chars(34)
            button.set_active(True)
            button.connect("toggled", self.cb_report_content_changed)
            self._system_fields.append((button, title, value))
            versions.add(button)

        swin.add(textview)

        sw_frame = Gtk.Frame()
        sw_frame.add(swin)

        reset = Gtk.Button(label=_("Reset"))
        reset.connect("clicked", self._reset_sys_information)
        clear = Gtk.Button(label=_("Clear"))
        clear.connect("clicked", self._clear_sys_information)

        button_box = Gtk.ButtonBox()
        button_box.set_border_width(6)
        button_box.set_spacing(6)
        button_box.set_layout(Gtk.ButtonBoxStyle.END)

        button_box.pack_end(reset, False, False, 0)
        button_box.pack_end(clear, False, False, 0)

        sys_information_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sys_information_box.pack_start(label, False, False, 0)
        sys_information_box.pack_start(versions, False, False, 0)
        sys_information_box.pack_start(self._include_system_details, False, False, 0)
        sys_information_box.pack_start(sw_frame, True, True, 0)
        sys_information_box.pack_start(button_box, False, False, 0)
        sys_information_box.set_hexpand(True)
        sys_information_box.set_vexpand(True)
        sys_information_box.set_property("margin", 12)

        sys_information_frame = Gtk.Frame()
        sys_information_frame.set_border_width(3)
        sys_information_frame.set_label("<b>%s</b>" % _("System Information"))
        sys_information_frame.get_label_widget().set_use_markup(True)

        sys_information_frame.add(sys_information_box)

        side_label = Gtk.Label(
            label=_(
                "This is the information about your "
                "system that will help the developers to fix "
                "the bug."
            )
        )

        side_label.set_line_wrap(True)

        image = Gtk.Image()
        image.set_from_file(ICON)

        heading = Gtk.Box()
        heading.pack_start(side_label, True, True, 5)
        heading.pack_start(image, False, False, 5)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(heading, False, False, 5)
        box.pack_start(sys_information_frame, True, True, 0)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("System Information"))
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def build_page3(self):
        """
        Build the further information page.
        """
        label = Gtk.Label(
            label=_(
                "Please provide as much information as you "
                "can about what you were doing when the error "
                "occurred."
            )
        )
        label.set_halign(Gtk.Align.START)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.set_line_wrap(True)

        swin = Gtk.ScrolledWindow()
        swin.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        textview = Gtk.TextView()

        self._user_information_text_buffer = textview.get_buffer()

        swin.add(textview)

        sw_frame = Gtk.Frame()
        sw_frame.add(swin)

        clear = Gtk.Button(label="Clear")
        clear.connect("clicked", self._clear_user_information)

        button_box = Gtk.ButtonBox()
        button_box.set_border_width(6)
        button_box.set_spacing(6)
        button_box.set_layout(Gtk.ButtonBoxStyle.END)

        button_box.pack_end(clear, False, False, 0)

        user_information_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        user_information_box.pack_start(label, False, False, 0)
        user_information_box.pack_start(sw_frame, True, True, 0)
        user_information_box.pack_start(button_box, False, False, 0)
        user_information_box.set_hexpand(True)
        user_information_box.set_vexpand(True)
        user_information_box.set_property("margin", 12)

        user_information_frame = Gtk.Frame()
        user_information_frame.set_border_width(3)
        user_information_frame.set_label("<b>%s</b>" % _("Further Information"))
        user_information_frame.get_label_widget().set_use_markup(True)

        user_information_frame.add(user_information_box)

        side_label = Gtk.Label(
            label=_(
                "This is your opportunity to describe "
                "what you were doing when the error occurred."
            )
        )

        side_label.set_line_wrap(True)

        image = Gtk.Image()
        image.set_from_file(ICON)

        heading = Gtk.Box()
        heading.pack_start(side_label, True, True, 5)
        heading.pack_start(image, False, False, 5)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(heading, False, False, 5)
        box.pack_start(user_information_frame, True, True, 0)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("Further Information"))
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def build_page4(self):
        """
        Build the bug report summary page.
        """
        label = Gtk.Label(
            label=_(
                "Please check that the information is "
                "correct, do not worry if you don't understand the "
                "detail of the error information. Just make sure "
                "that it does not contain anything that you do not "
                "want to be sent to the developers."
            )
        )
        label.set_halign(Gtk.Align.START)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.set_line_wrap(True)

        swin = Gtk.ScrolledWindow()
        swin.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        textview = Gtk.TextView()
        textview.set_editable(False)
        textview.set_cursor_visible(False)

        self._final_report_text_buffer = textview.get_buffer()

        swin.add(textview)

        sw_frame = Gtk.Frame()
        sw_frame.add(swin)

        summary_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        summary_box.pack_start(label, False, False, 0)
        summary_box.pack_start(sw_frame, True, True, 0)
        summary_box.set_hexpand(True)
        summary_box.set_vexpand(True)
        summary_box.set_property("margin", 12)

        summary_frame = Gtk.Frame()
        summary_frame.set_border_width(3)
        summary_frame.set_label("<b>%s</b>" % _("Bug Report Summary"))
        summary_frame.get_label_widget().set_use_markup(True)

        summary_frame.add(summary_box)

        side_label = Gtk.Label(
            label=_(
                "This is the completed bug report. "
                "The next page of the assistant will help you "
                "to file a bug on the Gramps bug tracking "
                "system website."
            )
        )

        side_label.set_line_wrap(True)

        image = Gtk.Image()
        image.set_from_file(ICON)

        heading = Gtk.Box()
        heading.pack_start(side_label, True, True, 5)
        heading.pack_start(image, False, False, 5)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(heading, False, False, 5)
        box.pack_start(summary_frame, True, True, 0)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("Bug Report Summary"))
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def build_page5(self):
        """
        Build the send bug report page.
        """
        label = Gtk.Label(
            label="%s <i>%s</i>"
            % (
                _(
                    "Copy the bug report, then open the bug tracker to paste and "
                    "submit it at "
                ),
                URL_BUGTRACKER,
            )
        )
        label.set_halign(Gtk.Align.START)
        label.set_margin_top(4)
        label.set_margin_bottom(4)
        label.set_line_wrap(True)
        label.set_use_markup(True)

        url_label = Gtk.Label(
            label=_("Open the upstream Gramps bug tracker in a web browser.")
        )
        url_label.set_halign(Gtk.Align.START)
        url_label.set_margin_top(4)
        url_label.set_margin_bottom(4)
        url_label.set_line_wrap(True)
        url_label.set_size_request(200, -1)

        url_button = Gtk.Button(label=_("Open bug tracker"))
        url_button.connect("clicked", self.cb_open_tracker)
        self._tracker_button = url_button
        url_button_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        url_button_vbox.pack_start(url_button, True, False, 0)
        copy_link = Gtk.Button(label=_("Copy tracker link"))
        copy_link.connect("clicked", self.cb_copy_tracker_link)
        url_button_vbox.pack_start(copy_link, False, False, 0)

        url_box = Gtk.Box()
        url_box.pack_start(url_label, True, True, 0)
        url_box.pack_start(url_button_vbox, False, False, 0)
        url_box.set_hexpand(True)
        url_box.set_property("margin", 12)

        url_frame = Gtk.Frame()
        tracker_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tracker_content.pack_start(url_box, False, False, 0)
        target_label = Gtk.Label(label=URL_BUGTRACKER, xalign=0)
        target_label.set_selectable(True)
        target_label.set_line_wrap(True)
        target_label.set_max_width_chars(70)
        target_label.get_accessible().set_name(_("Exact upstream bug tracker link"))
        tracker_content.pack_start(target_label, False, False, 0)
        self._tracker_status_label = Gtk.Label(label="", xalign=0)
        self._tracker_status_label.set_line_wrap(True)
        self._tracker_status_label.set_selectable(True)
        tracker_content.pack_start(self._tracker_status_label, False, False, 0)
        url_frame.add(tracker_content)

        clip_label = Gtk.Label(
            label=_(
                "Use this button "
                "to copy the completed report onto the clipboard. "
                "After opening the tracker, paste the report and "
                "submit it there."
            )
        )
        clip_label.set_halign(Gtk.Align.START)
        clip_label.set_margin_top(4)
        clip_label.set_margin_bottom(4)
        clip_label.set_line_wrap(True)
        clip_label.set_size_request(200, -1)

        clip_button = Gtk.Button(label=_("Copy to clipboard"))
        clip_button.connect("clicked", self._copy_to_clipboard)
        self._copy_button = clip_button
        clip_button_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        clip_button_vbox.pack_start(clip_button, True, False, 0)

        self._copy_status_label = Gtk.Label(label="")
        self._copy_status_label.set_halign(Gtk.Align.START)
        self._copy_status_label.set_line_wrap(True)
        self._copy_status_label.set_selectable(True)
        self._final_report_text_buffer.connect("changed", self._final_report_changed)

        clip_box = Gtk.Box()
        clip_box.pack_start(clip_label, True, True, 0)
        clip_box.pack_start(clip_button_vbox, False, False, 0)
        clip_box.set_hexpand(True)
        clip_box.set_property("margin", 12)

        clip_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        clip_content.pack_start(clip_box, False, False, 0)
        clip_content.pack_start(self._copy_status_label, False, False, 0)

        clip_frame = Gtk.Frame()
        clip_frame.add(clip_content)

        inner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        inner_box.pack_start(label, False, False, 0)
        inner_box.pack_start(clip_frame, False, False, 0)
        inner_box.pack_start(url_frame, False, False, 0)
        inner_box.set_property("margin", 12)

        outer_frame = Gtk.Frame()
        outer_frame.set_border_width(3)
        outer_frame.set_label("<b>%s</b>" % _("Send Bug Report"))
        outer_frame.get_label_widget().set_use_markup(True)

        outer_frame.add(inner_box)

        side_label = Gtk.Label(
            label=_(
                "Copy the report, open the bug tracker, then paste the report and "
                "submit it there. Gramps does not submit the report for you."
            )
        )

        side_label.set_line_wrap(True)

        image = Gtk.Image()
        image.set_from_file(ICON)

        heading = Gtk.Box()
        heading.pack_start(side_label, True, True, 5)
        heading.pack_start(image, False, False, 5)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(heading, False, False, 5)
        box.pack_start(outer_frame, True, True, 0)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("Send Bug Report"))
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def create_page_summary(self):
        """
        Create the summary page.
        """
        text = _(
            "Gramps is an Open Source project. Its success "
            "depends on its users. User feedback is important. "
            "The report is ready to paste into the bug tracker. Paste it there "
            "and submit it to complete your report."
        )
        label = Gtk.Label(label=text)
        label.set_line_wrap(True)
        self._completion_label = label

        image = Gtk.Image()
        image.set_from_file(SPLASH)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(image, False, False, 5)
        box.pack_start(label, False, False, 5)

        page = box

        page.show_all()
        self.append_page(page)
        self.set_page_title(page, _("Complete"))
        self.set_page_type(page, Gtk.AssistantPageType.SUMMARY)

    def page4_update(self):
        """
        Update the contents of page 4 with any changes made.
        """
        self._final_report_text_buffer.set_text(
            "User Information: \n"
            + "===================\n\n"
            + self._user_information_text_buffer.get_text(
                self._user_information_text_buffer.get_start_iter(),
                self._user_information_text_buffer.get_end_iter(),
                True,
            )
            + "\n\n\nError Details: \n"
            + "===================\n\n"
            + self._error_details_text_buffer.get_text(
                self._error_details_text_buffer.get_start_iter(),
                self._error_details_text_buffer.get_end_iter(),
                True,
            )
            + "\n\nSystem Information: \n"
            + "===================\n\n"
            + self._included_system_information()
        )
