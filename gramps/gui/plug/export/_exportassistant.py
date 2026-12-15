#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2004-2007 Donald N. Allingham
# Copyright (C) 2008      Brian G. Matherly
# Contribution  2009 by   Brad Crittenden <brad [AT] bradcrittenden.net>
# Copyright (C) 2008      Benny Malengier
# Copyright (C) 2010      Jakim Friant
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

# Written by B.Malengier

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Callable
from dataclasses import dataclass
import os
import stat
from typing import TYPE_CHECKING, Any, cast

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

log = logging.getLogger(".ExportAssistant")

# -------------------------------------------------------------------------
#
# Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------

from gramps.gen.const import SPLASH, GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.config import config

if TYPE_CHECKING:
    from gramps.gen.db.base import DbReadBase
    from gramps.gen.dbstate import DbState
    from gramps.gen.plug._export import ExportPlugin
    from gramps.gui.displaystate import DisplayState
from ...pluginmanager import GuiPluginManager
from gramps.gen.utils.file import get_new_filename
from ...managedwindow import ManagedWindow
from ...dialog import ErrorDialog
from ...user import User
from ...activity import ActivityKind, ActivityOperation, ActivityOutcome, activity_for
from ...backupresult import SavedCopy, saved_copies_for
from ._exportoptions import ReviewState, WriterOptionBox
from ._exportreview import (
    CompanionFileCheck,
    ExportReview,
    result_information,
    format_guidance,
    text_label,
)


@dataclass(frozen=True)
class _Destination:
    """Identify the chosen folder and any file the user agreed to replace."""

    filename: str
    folder: tuple[int, int]
    existing: tuple[int, int, int, int] | None

    @classmethod
    def read(cls, filename: str | None) -> "_Destination | None":
        """Accept a local file in an existing folder, never a device or link."""
        if not filename or not os.path.isabs(filename):
            return None
        folder, name = os.path.split(filename)
        if not name.strip() or name in (".", ".."):
            return None
        try:
            parent = os.stat(folder)
            if not stat.S_ISDIR(parent.st_mode):
                return None
            try:
                target = os.lstat(filename)
            except FileNotFoundError:
                existing = None
            else:
                if not stat.S_ISREG(target.st_mode):
                    return None
                existing = (
                    target.st_dev,
                    target.st_ino,
                    target.st_size,
                    target.st_mtime_ns,
                )
        except (OSError, ValueError):
            return None
        return cls(filename, (parent.st_dev, parent.st_ino), existing)


@dataclass(frozen=True, eq=False)
class _ExportSelection:
    """Keep the reviewed source, format, controls and output together for one write."""

    database: "DbReadBase"
    revision: int
    exporter: "ExportPlugin"
    options: object | None
    scope: ReviewState | None
    exchange: bool
    destination: _Destination | None

    @property
    def filename(self) -> str:
        """Keep the empty filename contract for exporters managing their own output."""
        return self.destination.filename if self.destination else ""

    def matches(self, other: "_ExportSelection | None") -> bool:
        """Reject substituted objects even if an add-on implements value equality."""
        return (
            other is not None
            and self.database is other.database
            and self.revision == other.revision
            and self.exporter is other.exporter
            and self.options is other.options
            and self.scope == other.scope
            and self.exchange == other.exchange
            and self.destination == other.destination
        )


# -------------------------------------------------------------------------
#
# ExportAssistant
#
# -------------------------------------------------------------------------

_ExportAssistant_pages = {
    "intro": 0,
    "exporttypes": 1,
    "options": 2,
    "fileselect": 3,
    "confirm": 4,
    "summary": 5,
}


class ExportAssistant(ManagedWindow, Gtk.Assistant):
    """
    This class creates a GTK assistant to guide the user through the various
    Save as/Export options.

    The overall goal is to keep things simple by presenting few choice options
    on each assistant page.

    The export formats and options are obtained from the plugins.

    """

    # override predefined do_xxx signal handlers
    __gsignals__ = {
        "apply": "override",
        "cancel": "override",
        "close": "override",
        "prepare": "override",
    }

    def __init__(self, dbstate: "DbState", uistate: "DisplayState") -> None:
        """
        Set up the assistant, and build all the possible assistant pages.

        Some page elements are left empty, since their contents depends
        on the user choices and on the success of the attempted save.

        """
        self.dbstate = dbstate
        self._source_database = dbstate.db
        self.uistate = uistate

        self.writestarted = False
        self.writer_invoked = False
        self._confirmation: _ExportSelection | None = None
        self._activity_operation: ActivityOperation | None = None
        self.export_diagnostics: list[str] = []
        self.exchange_exporter: ExportPlugin | None = None
        self.recovery_copy: SavedCopy | None = None
        self.recovery_error = ""
        self.modern = config.get("interface.modern-workspace")
        self.pages = dict(_ExportAssistant_pages)
        if self.modern:
            for name in ("fileselect", "confirm", "summary"):
                self.pages[name] += 1
            self.pages["review"] = 3

        # set export mode and busy mode to avoid all other operations
        self.uistate.set_export_mode(True)

        # set up Assistant
        Gtk.Assistant.__init__(self)

        # set up ManagedWindow
        self.top_title = _("Export Assistant")
        ManagedWindow.__init__(self, uistate, [], self.__class__, modal=True)

        # set_window is present in both parent classes
        self.set_window(self, None, self.top_title, isWindow=True)
        self.setup_configs("interface.exportassistant", 760, 500)

        # set up callback method for the export plugins
        self.callback = self.pulse_progressbar

        person_handle = self.uistate.get_active("Person")
        if person_handle:
            self.person = self.dbstate.db.get_person_from_handle(person_handle)
            if not self.person:
                self.person = self.dbstate.db.find_initial_person()
        else:
            self.person = None

        pmgr = GuiPluginManager.get_instance()
        self.__exporters = pmgr.get_export_plugins()
        self.map_exporters: dict[int, ExportPlugin] = {}

        self.__previous_page = -1

        # create the assistant pages
        self.create_page_intro()
        self.create_page_exporttypes()
        self.create_page_options()
        if self.modern:
            self.review = ExportReview(self)
            self.append_page(self.review)
            self.set_page_title(self.review, _("Review scope and media"))
            self.set_page_type(self.review, Gtk.AssistantPageType.CONTENT)
            self.set_page_complete(self.review, True)
        self.create_page_fileselect()
        self.create_page_confirm()
        # no progress page, looks ugly, and user needs to hit forward at end!
        self.create_page_summary()

        self.option_box_instance: Any = None
        # we need our own forward function as options page must not always be shown
        self.set_forward_page_func(self.forward_func, None)

        # ManagedWindow show method
        self.show()

    def build_menu_names(self, obj: object) -> tuple[str, str]:
        """Override ManagedWindow method."""
        return (self.top_title, self.top_title)

    def scroll_page(self, content: Gtk.Widget) -> Gtk.Widget:
        """Keep every original control reachable in smaller Modern windows."""
        if not self.modern:
            return content
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(content)
        return scroll

    def create_page_intro(self) -> None:
        """Create the introduction page."""
        if self.modern:
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            page.set_border_width(24)
            page.add(text_label(_("Export and backup"), "gramps-workspace-title"))
            page.add(
                text_label(_("Create a copy for recovery, sharing or another program."))
            )
            for title, description in (
                (
                    _("1. Choose your format"),
                    _(
                        "Use native XML (.gramps) Package for native recovery with readable media. Use an exchange format when sharing with another program."
                    ),
                ),
                (
                    _("2. Set scope and privacy"),
                    _(
                        "Keep all existing filters and exporter options. Review the chosen records, format limits and media before choosing a destination."
                    ),
                ),
                (
                    _("3. Export and check recovery"),
                    _(
                        "Export a separate copy, then review the result. Test a backup by restoring it into a separate family tree."
                    ),
                ),
            ):
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                card.get_style_context().add_class("gramps-person-card")
                card.add(text_label(title, "gramps-person-section"))
                card.add(text_label(description))
                page.add(card)
            page.add(
                text_label(
                    _(
                        "Changes to your current tree are already saved in its database. Creating an export does not replace that tree."
                    )
                )
            )
            scroll = self.scroll_page(page)
            scroll.show_all()
            self.append_page(scroll)
            self.set_page_title(scroll, _("Export and backup"))
            self.set_page_complete(scroll, True)
            self.set_page_type(scroll, Gtk.AssistantPageType.INTRO)
            return
        label = Gtk.Label(label=self.get_intro_text())
        label.set_line_wrap(True)
        label.set_use_markup(True)
        label.set_max_width_chars(60)

        image = Gtk.Image()
        image.set_from_file(SPLASH)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(image, False, False, 5)
        box.pack_start(label, False, False, 5)

        page = box
        page.show_all()

        self.append_page(page)
        self.set_page_title(page, _("Saving your data"))
        self.set_page_complete(page, True)
        self.set_page_type(page, Gtk.AssistantPageType.INTRO)

    def create_page_exporttypes(self) -> None:
        """Create the export type page.

        A Title label.
        A grid of format radio buttons and their descriptions.

        """
        self.format_buttons = []

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_border_width(12)
        box.set_spacing(12)

        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(6)

        button = None
        recent_type = config.get("behavior.recent-export-type")

        exporters = [(x.get_name().replace("_", ""), x) for x in self.__exporters]
        exporters.sort(key=lambda item: item[0])
        ix = 0
        for sort_title, exporter in exporters:
            title = exporter.get_name()
            description = exporter.get_description()
            self.map_exporters[ix] = exporter
            button = Gtk.RadioButton.new_with_mnemonic_from_widget(button, title)
            button.set_tooltip_text(description)
            self.format_buttons.append(button)
            grid.attach(button, 0, 2 * ix, 2, 1)
            if self.modern:
                description_label = text_label(description)
                description_label.set_margin_start(28)
                description_label.set_margin_bottom(12)
                grid.attach(description_label, 0, 2 * ix + 1, 2, 1)
            if ix == recent_type:
                button.set_active(True)
            ix += 1

        box.pack_start(grid, False, False, 0)

        page: Gtk.Widget
        if self.modern:
            page = Gtk.ScrolledWindow()
            page.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            page.add(box)
        else:
            page = box

        page.show_all()

        self.append_page(page)
        self.set_page_title(page, _("Choose the output format"))

        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def select_exchange_format(self, extension: str) -> bool:
        """Preselect a native file format without advancing or saving preferences."""
        module = {"ged": "exportgedcom", "gramps": "exportxml"}.get(extension)
        if not module:
            return False
        for index, exporter in self.map_exporters.items():
            if exporter.get_extension() == extension and exporter.get_module_name() in (
                module,
                "gramps.plugins.export." + module,
            ):
                self.exchange_exporter = exporter
                self.exchange_database = self.dbstate.db
                for position, button in enumerate(self.format_buttons):
                    button.set_sensitive(position == index)
                self.format_buttons[index].set_active(True)
                return True
        return False

    def create_page_options(self) -> None:
        """Leave room for the selected exporter's controls."""
        self.options_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page = self.scroll_page(self.options_box)

        page.show_all()

        self.append_page(page)
        self.set_page_title(page, _("Export options"))
        self.set_page_complete(page, False)
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def forward_func(self, pagenumber: int, data: object = None) -> int:
        """This function is called on forward press.

        Normally, go to next page, however, before options,
        we decide if options to show
        """
        if pagenumber == self.pages["exporttypes"]:
            # decide if options need to be shown:
            self.option_box_instance = None
            ix = self.get_selected_format_index()
            if not self.map_exporters[ix].get_config():
                # no options needed
                return pagenumber + 2
        elif pagenumber == self.pages.get("review", self.pages["options"]):
            # need to check to see if we should show file selection
            if self.option_box_instance and hasattr(
                self.option_box_instance, "no_fileselect"
            ):
                # don't show fileselect, but mark it ok
                return pagenumber + 2
        return pagenumber + 1

    def create_options(self) -> None:
        """This method gets the option page, and fills it with the options."""
        option = self.get_selected_format_index()
        vbox = self.options_box
        settings = self.map_exporters[option].get_config()
        config_box_class = settings[1] if settings else None
        # remove present content of the vbox
        list(map(vbox.remove, vbox.get_children()))
        # add new content
        if config_box_class:
            factory = cast(Callable[..., object], config_box_class)
            self.option_box_instance = factory(
                self.person,
                self.dbstate,
                self.uistate,
                track=self.track,
                window=self.window,
            )
            if self.map_exporters[option] is self.exchange_exporter:
                self.option_box_instance.prepare_exchange()
            box = self.option_box_instance.get_option_box()
            vbox.add(box)
        else:
            self.option_box_instance = None
        vbox.show_all()

        # We silently assume all options lead to accepted behavior
        page = self.get_nth_page(self.pages["options"])
        if page is not None:
            self.set_page_complete(page, True)

    def create_page_fileselect(self) -> None:
        """Build the destination page and retain its signal connections."""
        self.chooser = Gtk.FileChooserWidget(action=Gtk.FileChooserAction.SAVE)
        self.connect("destroy", self.cb_release_chooser)
        self.chooser.set_homogeneous(False)  # Fix for bug #8350.
        # add border
        self.chooser.set_border_width(12)
        # global files, ask before overwrite
        self.chooser.set_local_only(False)
        self.chooser.set_do_overwrite_confirmation(True)

        # created, folder and name not set
        self.folder_is_set = False
        self.destination_exporter: ExportPlugin | None = None
        self.destination_folder: str | None = None
        self.destination_name: str | None = None

        self.chooser_handlers = [
            self.chooser.connect(signal, self.check_fileselect)
            for signal in (
                "selection-changed",
                "key-release-event",
                "button-release-event",
            )
        ]
        # Note, we can induce an exotic error, delete filename,
        #  do not release button, click forward. We expect user not to do this
        #  In case he does, recheck on confirmation page!

        self.chooser.show_all()
        page = self.chooser

        self.append_page(page)
        self.set_page_title(page, _("Select save file"))
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def cb_release_chooser(self, _assistant: Gtk.Assistant) -> None:
        """Detach before disposal and let GTK 3's 150 ms filename timeout expire."""
        self._confirmation = None
        if not hasattr(self, "chooser"):
            return
        for handler in self.chooser_handlers:
            self.chooser.disconnect(handler)
        index = self.pages["fileselect"]
        if self.get_nth_page(index) is self.chooser:
            self.remove_page(index)
            GLib.timeout_add(250, self.chooser.destroy, priority=GLib.PRIORITY_LOW)
        del self.chooser

    def check_fileselect(
        self, filechooser: Gtk.FileChooserWidget, event: Gdk.Event | None = None
    ) -> None:
        """Retain the draft but validate the parent of the actual selected file."""
        filename = filechooser.get_filename()
        if (
            self.destination_exporter
            is self.map_exporters[self.get_selected_format_index()]
        ):
            folder = filechooser.get_current_folder()
            if not folder and filename:
                folder = os.path.dirname(filename)
            if folder:
                self.destination_folder = folder
            self.destination_name = filechooser.get_current_name()
            if filename and not self.destination_name:
                self.destination_name = os.path.basename(filename)
        self.set_page_complete(filechooser, _Destination.read(filename) is not None)

    def _read_selection(self) -> _ExportSelection:
        """Capture the actual writer inputs without applying filters or preferences."""
        database = self.dbstate.db
        revision = getattr(database, "has_changed", None)
        if (
            database is not self._source_database
            or not self.dbstate.is_open()
            or not isinstance(revision, int)
        ):
            raise ValueError(_("Reopen the family tree and review the export again."))
        exporter = self.map_exporters[self.get_selected_format_index()]
        options = self.option_box_instance
        exchange = self.exchange_exporter is not None
        if exchange:
            if (
                exporter is not self.exchange_exporter
                or database is not self.exchange_database
                or not isinstance(options, WriterOptionBox)
                or not options.exchange
                or hasattr(options, "no_fileselect")
            ):
                raise ValueError(
                    _("The service export changed. Reopen it from Connections.")
                )
            options.require_exchange_current()
        destination = None
        if not hasattr(options, "no_fileselect"):
            destination = _Destination.read(self.chooser.get_filename())
            if destination is None:
                raise ValueError(
                    _(
                        "Press Back and choose a valid filename in an existing folder. "
                        "Select a regular file, not a folder or link."
                    )
                )
            if exchange and destination.existing is not None:
                raise ValueError(_("Choose a new filename for the service copy."))
        scope = None
        if destination is not None and isinstance(options, WriterOptionBox):
            scope = options.get_review_state()
            if any(index < 0 for index in scope[1]):
                raise ValueError(
                    _("Press Back and select a value for each export filter.")
                )
        return _ExportSelection(
            database, revision, exporter, options, scope, exchange, destination
        )

    def _prepare_confirmation(self, page: Gtk.Widget) -> None:
        """Bind Apply to the selection presented here, including on a retry."""
        self.progressbar.hide()
        self.set_page_complete(page, False)
        try:
            selection = self._read_selection()
        except (OSError, ValueError) as error:
            self.confirm.set_text(str(error))
            return
        title = selection.exporter.get_name().replace("_", "")
        if selection.destination is None:
            message = _("The data will be exported as follows:\n\nFormat:\t%s") % title
        else:
            folder, name = os.path.split(selection.filename)
            message = _(
                "The data will be saved as follows:\n\n"
                "Format:\t%(format)s\nName:\t%(name)s\nFolder:\t%(folder)s"
            ) % {"format": title, "name": name, "folder": folder}
            if selection.destination.existing is not None:
                message += "\n\n" + _("This file already exists. Apply may replace it.")
        message += "\n\n" + _(
            "Press Cancel to abort, Back to revisit your options, or Apply to proceed"
        )
        custom = getattr(selection.options, "confirm_text", None)
        if custom is not None:
            if selection.destination is not None:
                custom += "\n\n" + GLib.markup_escape_text(message)
            self.confirm.set_markup(custom)
        else:
            self.confirm.set_text(message)
        self._confirmation = selection
        self.set_page_complete(page, True)

    def create_page_confirm(self) -> None:
        """Show the exact destination and selected writer before Apply."""
        self.confirm = Gtk.Label()
        self.confirm.set_line_wrap(True)
        self.confirm.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.confirm.set_selectable(True)
        if self.modern:
            self.confirm.set_max_width_chars(65)
            self.confirm.set_xalign(0)
        self.confirm.show()

        image = Gtk.Image()
        image.set_from_file(SPLASH)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_border_width(12)
        box.set_spacing(6)
        if self.modern:
            box.pack_start(
                text_label(_("Ready to export"), "gramps-workspace-title"),
                False,
                False,
                5,
            )
            box.pack_start(
                text_label(
                    _(
                        "Use Back to revisit scope, privacy, media and destination. Apply creates the copy using the selected exporter."
                    )
                ),
                False,
                False,
                5,
            )
        else:
            box.pack_start(image, False, False, 5)
        box.pack_start(self.confirm, False, False, 5)
        self.progressbar = Gtk.ProgressBar()
        box.pack_start(self.progressbar, False, False, 0)

        page = self.scroll_page(box)
        self.append_page(page)
        self.set_page_title(page, _("Final confirmation"))
        self.set_page_type(page, Gtk.AssistantPageType.CONFIRM)
        self.set_page_complete(page, True)

    def create_page_summary(self) -> None:
        """Show the result and any recovery actions from this invocation."""
        # As this is the last page needs to be of page_type
        # Gtk.AssistantPageType.CONFIRM or Gtk.AssistantPageType.SUMMARY
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.set_border_width(12)
        vbox.set_spacing(6)

        image = Gtk.Image()
        image.set_from_file(SPLASH)
        if self.modern:
            vbox.pack_start(
                text_label(_("Export result"), "gramps-workspace-title"),
                False,
                False,
                5,
            )
        else:
            vbox.pack_start(image, False, False, 5)

        self.labelsum = Gtk.Label()
        self.labelsum.set_line_wrap(True)
        self.labelsum.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.labelsum.set_selectable(True)
        vbox.pack_start(self.labelsum, False, False, 0)
        if self.modern:
            self.result_details = text_label("")
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            card.get_style_context().add_class("gramps-person-card")
            card.add(text_label(_("Output and recovery"), "gramps-person-section"))
            card.add(self.result_details)
            self.companion_check = CompanionFileCheck()
            card.add(self.companion_check)
            self.restore_copy_button = Gtk.Button(
                label=_("Restore this copy into a new tree")
            )
            self.restore_copy_button.set_sensitive(False)
            self.restore_copy_button.connect("clicked", self.cb_restore_copy)
            card.add(self.restore_copy_button)
            self.restore_copy_status = text_label("")
            card.add(self.restore_copy_status)
            vbox.pack_start(card, False, False, 12)

        self.review_again = Gtk.Button.new_with_mnemonic(_("_Review export again"))
        self.review_again.set_no_show_all(True)
        self.review_again.set_size_request(-1, 44)
        self.review_again.connect("clicked", self.cb_review_again)
        vbox.pack_start(self.review_again, False, False, 0)

        page = self.scroll_page(vbox)
        page.show_all()

        self.append_page(page)
        self.set_page_title(page, _("Summary"))
        self.set_page_complete(page, False)
        self.set_page_type(page, Gtk.AssistantPageType.SUMMARY)

    def do_apply(self) -> None:
        """GTK advances to the summary page, which consumes the confirmation."""

    def cb_review_again(self, button: Gtk.Button) -> None:
        """Return to confirmation without repeating the writer or skipping review."""
        if (
            not self.writestarted
            and button.get_visible()
            and self.get_current_page() == self.pages["summary"]
        ):
            button.hide()
            self.previous_page()
            self.confirm.grab_focus()

    def do_close(self) -> None:
        """Keep export mode locked until progress callbacks have finished."""
        if self.writestarted:
            return
        self._confirmation = None
        self.uistate.set_export_mode(False)
        self.close()

    def do_cancel(self) -> None:
        """Close the assistant using the normal write and recovery safeguards."""
        self.do_close()

    def cb_restore_copy(self, button: Gtk.Button) -> None:
        """Release export mode before the exact native separate-tree recovery route."""
        receipt = self.recovery_copy
        if receipt is None or self.writestarted:
            return
        reason = receipt.unavailable_reason()
        if reason:
            self.restore_copy_status.set_text(reason)
            return
        manager = getattr(self.uistate, "viewmanager", None)
        if manager is None:
            self.restore_copy_status.set_text(
                _("The native Family Tree manager is unavailable.")
            )
            return
        self.do_close()
        manager.restore_saved_copy(receipt)

    def do_prepare(self, page: Gtk.Widget) -> None:
        """Prepare the current page before GTK displays it."""
        page_number = self.get_current_page()
        if page_number != self.pages["summary"]:
            self._confirmation = None
        if self.writestarted:
            return
        if self.modern and hasattr(self, "review") and page is not self.review:
            self.review.cb_destroy(self.review)
        if page_number <= self.__previous_page:
            previous = self.get_nth_page(self.__previous_page)
            if previous is not None:
                self.set_page_complete(previous, False)
            if page_number == self.pages["confirm"]:
                self._prepare_confirmation(page)
        elif page_number == self.pages["options"]:
            self.create_options()
            self.set_page_complete(page, True)
        elif self.modern and page_number == self.pages["review"]:
            self.review.refresh()
            self.set_page_complete(page, True)
        elif page == self.chooser:
            # Keep the draft when returning to the same export format.
            exporter = self.map_exporters[self.get_selected_format_index()]
            if self.folder_is_set and self.destination_exporter is exporter:
                folder = self.destination_folder
                name = self.destination_name
            else:
                folder, name = self.suggest_filename()
                self.destination_exporter = exporter
                self.destination_folder = folder
                self.destination_name = name
            self.chooser.set_action(Gtk.FileChooserAction.SAVE)
            if folder:
                self.chooser.set_current_folder(folder)
            self.chooser.set_current_name(name or "")
            if not self.folder_is_set:
                self.folder_is_set = True
            # see if page is complete with above
            self.check_fileselect(self.chooser)

        elif page_number == self.pages["confirm"]:
            self._prepare_confirmation(page)
        elif page_number == self.pages["summary"]:
            selection = self._confirmation
            success = self.save()
            self.review_again.set_visible(
                not success
                and self.__previous_page == self.pages["confirm"]
                and self.dbstate.db is self._source_database
                and self.dbstate.is_open()
            )
            filename = selection.filename if selection else ""
            options = selection.options if selection else None
            module = selection.exporter.get_module_name() if selection else ""
            export_message = getattr(options, "export_message", "") if success else ""

            # update the label and title
            if success:
                conclusion_title = _("Your data has been saved")
                conclusion_text = _(
                    "The copy of your data has been "
                    "successfully saved. You may press Close button "
                    "now to continue.\n\n"
                    "Note: the database currently opened in your Gramps "
                    "window is NOT the file you have just saved. "
                    "Future editing of the currently opened database will "
                    "not alter the copy you have just made. "
                )
                if filename:
                    conclusion_text += "\n\n" + _("Filename: %s") % filename
                if export_message:
                    conclusion_text += "\n\n" + export_message
            elif self.writer_invoked:
                conclusion_title = _("Saving failed")
                conclusion_text = _(
                    "There was an error while saving your data. "
                    "You may try starting the export again.\n\n"
                    "Note: your currently opened database is safe. "
                    "It was only "
                    "a copy of your data that failed to save."
                )
            else:
                conclusion_title = _("Export stopped")
                conclusion_text = _("The export stopped before writing any data.")
            diagnostic = "\n".join(self.export_diagnostics)
            if not success and diagnostic and not self.modern:
                conclusion_text += "\n\n" + diagnostic
            self.labelsum.set_text(conclusion_text)
            if self.modern:
                self.labelsum.set_xalign(0)
                self.labelsum.set_max_width_chars(65)
                if self.writer_invoked:
                    self.labelsum.set_text(
                        _(
                            "The exporter finished. Review the output and recovery information below."
                        )
                        if success
                        else _(
                            "The export failed. Review the error before trying again."
                        )
                    )
                    diagnostic = result_information(
                        filename,
                        success,
                        module,
                        diagnostic,
                        exchange=selection is not None and selection.exchange,
                    )
                self.result_details.set_text(
                    diagnostic + ("\n\n" + export_message if export_message else "")
                )
                self.companion_check.configure(
                    getattr(options, "export_outputs", {}) if success else {},
                    success
                    and module.removeprefix("gramps.plugins.export.") == "exportgedcom",
                )
                self.restore_copy_button.set_sensitive(self.recovery_copy is not None)
                self.restore_copy_status.set_text(
                    _(
                        "Review this exact recovery file in the Family Tree manager. "
                        "Restoration creates a separate tree; opening it is explicit."
                    )
                    if self.recovery_copy is not None
                    else self.recovery_error
                )
            self.set_page_title(page, conclusion_title)
            self.set_page_complete(page, True)
        else:
            # whatever other page, if we show it, it is complete to
            self.set_page_complete(page, True)

        # remember previous page for next time
        self.__previous_page = page_number

    def get_intro_text(self) -> str:
        """Describe how exporting differs from saving the current tree."""
        return _(
            "Under normal circumstances, Gramps does not require you "
            "to directly save your changes. All changes you make are "
            "immediately saved to the database.\n\n"
            "This process will help you save a copy of your data "
            "in any of the several formats supported by Gramps. "
            "This can be used to make a copy of your data, backup "
            "your data, or convert it to a format that will allow "
            "you to transfer it to a different program.\n\n"
            "If you change your mind during this process, you "
            "can safely press the Cancel button at any time and your "
            "present database will still be intact."
        )

    def get_selected_format_index(self) -> int:
        """
        Query the format radiobuttons and return the index number of the
        selected one.

        """
        for ix, button in enumerate(self.format_buttons):
            if button.get_active():
                return ix
        return 0

    def suggest_filename(self) -> tuple[str, str]:
        """Prepare suggested filename and set it in the file chooser."""
        ix = self.get_selected_format_index()
        ext = self.map_exporters[ix].get_extension()

        default_dir = config.get("paths.recent-export-dir")

        if ext == "gramps":
            new_filename = os.path.join(default_dir, "data.gramps")
        elif ext == "burn":
            new_filename = os.path.basename(self.dbstate.db.get_save_path())
        else:
            new_filename = get_new_filename(ext, default_dir)
        return (default_dir, os.path.split(new_filename)[1])

    def save(self) -> bool:
        """Consume the confirmation before GTK or add-ons can re-enter the write."""
        if self.writestarted:
            return False
        selection, self._confirmation = self._confirmation, None
        self.writer_invoked = False
        self.export_diagnostics = []
        self.recovery_copy = None
        self.recovery_error = ""
        if selection is None:
            self.export_diagnostics.append(
                _("Review and confirm the export before saving.")
            )
            return False
        success = False
        self.writestarted = True
        page = self.get_current_page()
        try:
            self.pre_save()
            operation = activity_for(self.dbstate).start(ActivityKind.EXPORT)
            self._activity_operation = operation
            user = User(
                error=self.cb_export_error,
                parent=self.window,
                callback=self.callback,
                activity=operation,
            )
            try:
                current = self._read_selection() if hasattr(self, "chooser") else None
            except (OSError, ValueError) as error:
                self.export_diagnostics.append(str(error))
                return False
            if page != self.get_current_page() or not selection.matches(current):
                self.export_diagnostics.append(
                    _(
                        "The export changed. Review the tree, format, options and destination again."
                    )
                )
                return False
            exporter = selection.exporter
            filename = selection.filename
            index = self.get_selected_format_index()
            self.writer_invoked = True
            success = bool(
                exporter.get_export_function()(
                    selection.database, filename, user, selection.options
                )
            )
            if (
                success
                and self.dbstate.db is selection.database
                and self.dbstate.is_open()
            ):
                if not selection.exchange:
                    if filename:
                        config.set("paths.recent-export-dir", os.path.dirname(filename))
                    config.set("behavior.recent-export-type", index)
                try:
                    self.recovery_copy, self.recovery_error = saved_copies_for(
                        self.dbstate
                    ).remember(
                        filename,
                        exporter.get_module_name(),
                        format_guidance(exporter.get_module_name(), selection.exchange)[
                            1
                        ],
                        _("Generated by %s") % exporter.get_name().replace("_", ""),
                        getattr(selection.options, "export_outputs", None),
                    )
                except Exception as error:
                    log.exception("Could not retain native export recovery handoff")
                    self.recovery_error = str(error) or type(error).__name__
        except Exception as error:
            success = False
            self.export_diagnostics.append(str(error) or type(error).__name__)
            log.error(_("Error exporting your Family Tree"), exc_info=True)
        finally:
            try:
                if self._activity_operation is not None:
                    self._activity_operation.finish(
                        ActivityOutcome.EXPORT_SUCCESS
                        if success
                        else ActivityOutcome.EXPORT_FAILED
                    )
            finally:
                self._activity_operation = None
                self.post_save()
        return success

    def cb_export_error(
        self, title: str, error: str = "", parent: Gtk.Window | None = None
    ) -> None:
        """Retain literal exporter diagnostics and preserve the native dialog."""
        operation = getattr(self, "_activity_operation", None)
        if operation is not None:
            operation.mark_problem()
        diagnostic = "\n".join(text for text in (str(title), str(error)) if text)
        if diagnostic:
            self.export_diagnostics.append(diagnostic)
        ErrorDialog(title, error, parent=parent)

    def pre_save(self) -> None:
        """Since we are in 'prepare', the next page is not yet shown, so
        modify the 'confirm' page text and show the progress bar
        """
        self.confirm.set_text(_("Please wait while your data is selected and exported"))
        self.progressbar.show()
        self.show_all()

        self.set_busy_cursor(True)

    def post_save(self) -> None:
        """Release the write guard only after the last redraw."""
        self.set_busy_cursor(False)
        self.progressbar.hide()
        self.writestarted = False

    def set_busy_cursor(self, value: bool) -> None:
        """
        Set or unset the busy cursor while saving data.
        """
        window = Gtk.Assistant.get_window(self)
        if window is not None:
            cursor = (
                Gdk.Cursor.new_for_display(window.get_display(), Gdk.CursorType.WATCH)
                if value
                else None
            )
            window.set_cursor(cursor)

        while Gtk.events_pending():
            Gtk.main_iteration()

    def pulse_progressbar(self, value: float, text: str | None = None) -> None:
        """Report native exporter progress without releasing the write guard."""
        operation = getattr(self, "_activity_operation", None)
        if operation is not None:
            operation.update(value)
        self.progressbar.set_fraction(min(value / 100.0, 1.0))
        if text:
            self.progressbar.set_text("%s: %d%%" % (text, value))
            self.confirm.set_text(
                _("Please wait while your data is selected and exported") + "\n" + text
            )
        else:
            self.progressbar.set_text("%d%%" % value)
        while Gtk.events_pending():
            Gtk.main_iteration()
