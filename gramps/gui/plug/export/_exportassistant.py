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
import os
import sys
from typing import TYPE_CHECKING, Any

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
from gi.repository import GLib, Gtk
from gi.repository import Gdk
from gi.repository import GdkPixbuf

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------

from gramps.gen.const import ICON, SPLASH, GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.config import config

if TYPE_CHECKING:
    from gramps.gen.dbstate import DbState
    from gramps.gen.plug._export import ExportPlugin
    from gramps.gui.displaystate import DisplayState
from ...pluginmanager import GuiPluginManager
from gramps.gen.utils.file import find_folder, get_new_filename
from ...managedwindow import ManagedWindow
from ...dialog import ErrorDialog
from ...user import User
from ...activity import ActivityKind, ActivityOutcome, activity_for
from ...backupresult import SavedCopy, saved_copies_for
from ._exportreview import (
    CompanionFileCheck,
    ExportReview,
    result_information,
    format_guidance,
    text_label,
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
        self.uistate = uistate

        self.writestarted = False
        self.confirm: Gtk.Label | None = None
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

    def build_menu_names(self, obj):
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

    def create_page_intro(self):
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
            page = self.scroll_page(page)
            page.show_all()
            self.append_page(page)
            self.set_page_title(page, _("Export and backup"))
            self.set_page_complete(page, True)
            self.set_page_type(page, Gtk.AssistantPageType.INTRO)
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

    def create_page_exporttypes(self):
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
        exporters.sort()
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

    def create_page_options(self):
        # as we do not know yet what to show, we create an empty page
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.set_border_width(0)
        page.set_spacing(12)

        self.options_box = page
        page = self.scroll_page(page)

        page.show_all()

        self.append_page(page)
        self.set_page_title(page, _("Export options"))
        self.set_page_complete(page, False)
        self.set_page_type(page, Gtk.AssistantPageType.CONTENT)

    def forward_func(self, pagenumber, data):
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

    def create_options(self):
        """This method gets the option page, and fills it with the options."""
        option = self.get_selected_format_index()
        vbox = self.options_box
        config_title, config_box_class = self.map_exporters[option].get_config()
        # self.set_page_title(vbox, config_title)
        # remove present content of the vbox
        list(map(vbox.remove, vbox.get_children()))
        # add new content
        if config_box_class:
            self.option_box_instance = config_box_class(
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
        self.set_page_complete(self.get_nth_page(self.pages["options"]), True)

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
        self.destination_exporter = None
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
        if not hasattr(self, "chooser"):
            return
        for handler in self.chooser_handlers:
            self.chooser.disconnect(handler)
        index = self.pages["fileselect"]
        if self.get_nth_page(index) is self.chooser:
            self.remove_page(index)
            GLib.timeout_add(250, self.chooser.destroy, priority=GLib.PRIORITY_LOW)
        del self.chooser

    def check_fileselect(self, filechooser, event=None, show=True):
        """Given a filechooser, determine if it can be marked complete in
        the Assistant.

        Used as normal callback and event callback. For callback, we will have
        show=True
        """
        filename = filechooser.get_filename()
        if (
            self.destination_exporter
            is self.map_exporters[self.get_selected_format_index()]
        ):
            folder = filechooser.get_current_folder()
            if not folder and filename:
                folder = find_folder(filename)
            if folder:
                self.destination_folder = folder
            self.destination_name = filechooser.get_current_name()
            if filename and not self.destination_name:
                self.destination_name = os.path.basename(filename)
        if not filename:
            self.set_page_complete(filechooser, False)
        else:
            folder = filechooser.get_current_folder()
            if not folder:
                folder = find_folder(filename)
            else:
                folder = find_folder(folder)
            # the file must be valid, not a folder, and folder must be valid
            if filename and os.path.basename(filename.strip()) and folder:
                # this page of the assistant is complete
                self.set_page_complete(filechooser, True)
            else:
                self.set_page_complete(filechooser, False)

    def create_page_confirm(self):
        # Construct confirm page
        self.confirm = Gtk.Label()
        self.confirm.set_line_wrap(True)
        self.confirm.set_use_markup(True)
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

    def create_page_summary(self):
        # Construct summary page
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
        self.labelsum.set_use_markup(True)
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

        page = self.scroll_page(vbox)
        page.show_all()

        self.append_page(page)
        self.set_page_title(page, _("Summary"))
        self.set_page_complete(page, False)
        self.set_page_type(page, Gtk.AssistantPageType.SUMMARY)

    def do_apply(self):
        pass

    def do_close(self):
        self.uistate.set_export_mode(False)
        if self.writestarted:
            pass
        else:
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

    def do_prepare(self, page):
        """
        The "prepare" signal is emitted when a new page is set as the
        assistant's current page, but before making the new page visible.

        :param page:   the new page to prepare for display.

        """
        # determine if we go backward or forward
        page_number = self.get_current_page()
        assert page == self.get_nth_page(page_number)
        if self.modern and hasattr(self, "review") and page is not self.review:
            self.review.cb_destroy(self.review)
        if page_number <= self.__previous_page:
            back = True
        else:
            back = False

        if back:
            # when moving backward, show page as it was,
            # page we come from is set incomplete so as to disallow user jumping
            # to last page after backward move
            self.set_page_complete(self.get_nth_page(self.__previous_page), False)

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
            page.set_action(Gtk.FileChooserAction.SAVE)
            if folder:
                page.set_current_folder(folder)
            page.set_current_name(name or "")
            if not self.folder_is_set:
                self.folder_is_set = True
            # see if page is complete with above
            self.check_fileselect(page, show=True)

        elif self.get_page_type(page) == Gtk.AssistantPageType.CONFIRM:
            # The confirm page with apply button
            # Present user with what will happen
            ix = self.get_selected_format_index()
            format = self.map_exporters[ix].get_name()
            page_complete = False
            # If no file select:
            if self.option_box_instance and hasattr(
                self.option_box_instance, "no_fileselect"
            ):
                # No file selection
                filename = ""
                confirm_text = (
                    _("The data will be exported as follows:\n\n" "Format:\t%s")
                    % (format.replace("_", ""),)
                    + "\n\n"
                    + _(
                        "Press Cancel to abort, Back to revisit "
                        "your options, or Apply to proceed"
                    )
                )
                page_complete = True
            else:
                # Allow for exotic error: file is still not correct
                self.check_fileselect(self.chooser, show=False)
                if self.get_page_complete(self.chooser):
                    filename = self.chooser.get_filename()
                    name = os.path.split(filename)[1]
                    folder = os.path.split(filename)[0]
                    confirm_text = _(
                        _(
                            "The data will be saved as follows:\n\n"
                            "Format:\t%(format)s\nName:\t%(name)s\nFolder:\t%(folder)s"
                        )
                        % {
                            "format": format.replace("_", ""),
                            "name": name,
                            "folder": folder,
                        }
                        + "\n\n"
                        + _(
                            "Press Cancel to abort, Back to revisit "
                            "your options, or Apply to proceed"
                        )
                    )
                    page_complete = True
                else:
                    confirm_text = _(
                        "The selected file and folder to save "
                        "cannot be created or found.\n\n"
                        "Press Back to return and select a valid filename."
                    )
                    page_complete = False
            # Set the page_complete status
            self.set_page_complete(page, page_complete)
            # If it is ok, then look for alternate confirm_text
            custom_confirmation = (
                page_complete
                and self.option_box_instance
                and hasattr(self.option_box_instance, "confirm_text")
            )
            if custom_confirmation:
                # Override message
                confirm_text = self.option_box_instance.confirm_text
            self.confirm.set_use_markup(bool(custom_confirmation))
            self.confirm.set_label(confirm_text)
            self.progressbar.hide()

        elif self.get_page_type(page) == Gtk.AssistantPageType.SUMMARY:
            # The summary page
            # Lock page, show progress bar
            self.pre_save(page)
            # save
            success = self.save()
            # Unlock page
            self.post_save()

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
                # add test, what is dir
                if not (
                    self.option_box_instance
                    and hasattr(self.option_box_instance, "no_fileselect")
                ):
                    conclusion_text += (
                        "\n\n" + _("Filename: %s") % self.chooser.get_filename()
                    )
                export_message = getattr(self.option_box_instance, "export_message", "")
                if export_message:
                    conclusion_text += "\n\n" + export_message
            else:
                conclusion_title = _("Saving failed")
                conclusion_text = _(
                    "There was an error while saving your data. "
                    "You may try starting the export again.\n\n"
                    "Note: your currently opened database is safe. "
                    "It was only "
                    "a copy of your data that failed to save."
                )
            self.labelsum.set_text(conclusion_text)
            if self.modern:
                self.labelsum.set_xalign(0)
                self.labelsum.set_max_width_chars(65)
                self.labelsum.set_text(
                    _(
                        "The exporter finished. Review the output and recovery information below."
                    )
                    if success
                    else _("The export failed. Review the error before trying again.")
                )
                exporter = self.map_exporters[self.get_selected_format_index()]
                filename = (
                    ""
                    if (
                        self.option_box_instance
                        and hasattr(self.option_box_instance, "no_fileselect")
                    )
                    else self.chooser.get_filename()
                )
                self.result_details.set_text(
                    result_information(
                        filename or "",
                        bool(success),
                        exporter.get_module_name(),
                        "\n".join(self.export_diagnostics),
                        exchange=self.exchange_exporter is not None,
                    )
                    + (
                        "\n\n" + getattr(self.option_box_instance, "export_message", "")
                        if success
                        and getattr(self.option_box_instance, "export_message", "")
                        else ""
                    )
                )
                self.companion_check.configure(
                    getattr(self.option_box_instance, "export_outputs", {}),
                    bool(success)
                    and exporter.get_module_name().removeprefix(
                        "gramps.plugins.export."
                    )
                    == "exportgedcom",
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

    def get_intro_text(self):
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

    def get_selected_format_index(self):
        """
        Query the format radiobuttons and return the index number of the
        selected one.

        """
        for ix, button in enumerate(self.format_buttons):
            if button.get_active():
                return ix
        return 0

    def suggest_filename(self):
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

    def save(self):
        """
        Perform the actual Save As/Export operation.

        Depending on the success status, set the text for the final page.

        """
        success = False
        self.export_diagnostics = []
        self.recovery_copy = None
        self.recovery_error = ""
        operation = activity_for(self.dbstate).start(ActivityKind.EXPORT)
        self._activity_operation = operation
        try:
            if self.option_box_instance and hasattr(
                self.option_box_instance, "no_fileselect"
            ):
                filename = ""
            else:
                filename = self.chooser.get_filename()
                if self.exchange_exporter is None:
                    config.set("paths.recent-export-dir", os.path.split(filename)[0])
            ix = self.get_selected_format_index()
            exporter = self.map_exporters[ix]
            if self.exchange_exporter is not None:
                if (
                    exporter is not self.exchange_exporter
                    or self.dbstate.db is not self.exchange_database
                    or not getattr(self.option_box_instance, "exchange", False)
                ):
                    raise OSError(
                        _("The service export changed. Reopen it from Connections.")
                    )
            else:
                config.set("behavior.recent-export-type", ix)
            export_function = exporter.get_export_function()
            success = export_function(
                self.dbstate.db,
                filename,
                User(
                    error=self.cb_export_error,
                    parent=self.window,
                    callback=self.callback,
                    activity=operation,
                ),
                self.option_box_instance,
            )
            if success:
                # Capture the declared recovery output from this invocation,
                # rather than resolving a format or filename on a later click.
                try:
                    self.recovery_copy, self.recovery_error = saved_copies_for(
                        self.dbstate
                    ).remember(
                        filename,
                        exporter.get_module_name(),
                        format_guidance(
                            exporter.get_module_name(),
                            self.exchange_exporter is not None,
                        )[1],
                        _("Generated by %s") % exporter.get_name().replace("_", ""),
                        getattr(self.option_box_instance, "export_outputs", None),
                    )
                except Exception as error:
                    log.exception("Could not retain native export recovery handoff")
                    self.recovery_error = str(error) or type(error).__name__
        except Exception as error:
            # an error not catched in the export_function itself
            success = False
            self.export_diagnostics.append(str(error) or type(error).__name__)
            log.error(_("Error exporting your Family Tree"), exc_info=True)
        finally:
            operation.finish(
                ActivityOutcome.EXPORT_SUCCESS
                if success
                else ActivityOutcome.EXPORT_FAILED
            )
            self._activity_operation = None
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

    def pre_save(self, page):
        """Since we are in 'prepare', the next page is not yet shown, so
        modify the 'confirm' page text and show the progress bar
        """
        self.confirm.set_text(_("Please wait while your data is selected and exported"))
        self.writestarted = True
        self.progressbar.show()
        self.show_all()

        self.set_busy_cursor(1)

    def post_save(self):
        self.set_busy_cursor(0)
        self.progressbar.hide()
        self.writestarted = False

    def set_busy_cursor(self, value):
        """
        Set or unset the busy cursor while saving data.
        """
        BUSY_CURSOR = Gdk.Cursor.new_for_display(
            Gdk.Display.get_default(), Gdk.CursorType.WATCH
        )

        if value:
            Gtk.Assistant.get_window(self).set_cursor(BUSY_CURSOR)
            # self.set_sensitive(0)
        else:
            Gtk.Assistant.get_window(self).set_cursor(None)
            # self.set_sensitive(1)

        while Gtk.events_pending():
            Gtk.main_iteration()

    def pulse_progressbar(self, value, text=None):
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
