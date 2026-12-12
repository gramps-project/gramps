#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2008       B. Malengier
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2012       Nick Hall
# Copyright (C) 2024       Doug Blank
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

# Written by Alex Roitman

"""Tools/Utilities/Media Manager"""

# ------------------------------------------------------------------------
#
# standard python modules
#
# ------------------------------------------------------------------------
import os
import logging
from collections.abc import Generator, Iterator
from time import monotonic
from typing import Any

# ------------------------------------------------------------------------
#
# GNOME/GTK modules
#
# ------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject
from gi.repository import GdkPixbuf
from gi.repository import GLib

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import URL_MANUAL_PAGE, ICON, SPLASH
from gramps.gui.display import display_help
from gramps.gen.lib import Media
from gramps.gen.types import MediaHandle

from gramps.gen.lib.json_utils import data_to_object
from gramps.gen.db import DbTxn
from gramps.gen.updatecallback import UpdateCallback
from gramps.gui.plug import tool
from gramps.gen.utils.file import media_path_full, relative_path, media_path
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext
from gramps.gen.mime import get_type, is_image_type
from gramps.gui.managedwindow import ManagedWindow

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Media_Manager", "manual")
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# This is an Assistant implementation to guide the user
#
# -------------------------------------------------------------------------
class MediaMan(ManagedWindow, tool.Tool):
    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Bind the assistant and its review operations to the opening tree."""
        self.dbstate = dbstate
        uistate = user.uistate

        tool.Tool.__init__(self, dbstate, options_class, name)
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.callback = uistate.pulse_progressbar
        self._closed = False
        self._retired = False
        self._applying = False
        self._revision = 0
        self._review_source = 0
        self._review_run: dict[str, Any] | None = None
        self._reviewed_operation: BatchOp | None = None
        self._read_active = False
        self._pending_readers: list[Generator[None, None, None]] = []
        self._handlers = []

        self.batch_ops: list[BatchOp] = []
        self.build_batch_ops()

        self.assistant = Gtk.Assistant()
        self.set_window(self.assistant, None, _("Media Manager"))
        self.setup_configs("interface.mediaman", 780, 600)

        help_btn = Gtk.Button.new_with_label(_("Help"))
        help_btn.connect("clicked", self.on_help_clicked)
        self.assistant.add_action_widget(help_btn)

        self.assistant.connect("close", self.do_close)
        self.assistant.connect("cancel", self.do_close)
        self.assistant.connect("apply", self.run)
        self.assistant.connect("prepare", self.prepare)

        intro = IntroductionPage()
        self.add_page(intro, Gtk.AssistantPageType.INTRO, _("Introduction"))
        self.selection = SelectionPage(self.batch_ops)
        self.add_page(self.selection, Gtk.AssistantPageType.CONTENT, _("Selection"))
        self.settings = SettingsPage(self.batch_ops, self.assistant)
        self.add_page(self.settings, Gtk.AssistantPageType.CONTENT)
        self.confirmation = ConfirmationPage(self.batch_ops)
        self.confirmation.refresh_button.connect("clicked", self.cb_review_again)
        self.confirmation.cancel_button.connect("clicked", self.cb_cancel_read)
        self.add_page(
            self.confirmation, Gtk.AssistantPageType.CONFIRM, _("Final confirmation")
        )
        self.conclusion = ConclusionPage(self.assistant)
        self.add_page(self.conclusion, Gtk.AssistantPageType.SUMMARY)

        self.show()
        self.assistant.set_forward_page_func(self.forward_page, None)
        for source, signals, callback in (
            (self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed),
            (
                self.db,
                tuple(
                    "media-%s" % action
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_media_changed,
            ),
        ):
            for signal in signals:
                handler = source.connect(signal, callback)
                if handler is not None:
                    self._handlers.append((source, handler))

    def build_menu_names(self, obj):
        """Override :class:`.ManagedWindow` method."""
        return (_("Media Manager"), None)

    def do_close(self, assistant):
        """
        Close the assistant.
        """
        position = self.window.get_position()  # crock
        self.assistant.hide()
        self.window.move(position[0], position[1])
        self.close()

    def forward_page(self, page, data):
        """
        Specify the next page to be displayed.
        """
        if page == 1:  # selection page
            index = self.selection.get_index()
            if self.settings.prepare(index):
                return page + 1
            else:
                return page + 2
        else:
            return page + 1

    def prepare(self, assistant: Any, page: int) -> None:
        """
        Run page preparation code.
        """
        if self.assistant.get_current_page() == 3:
            if self._review_run is None and not self._applying:
                self.cb_review_again()
        else:
            if self._review_run is not None and self._review_run["mode"] == "review":
                self.finish_review(
                    _(
                        "Reading stopped after leaving the review page. Previous complete rows remain available."
                    )
                )
            self.assistant.set_page_complete(page, True)

    def same_tree(self) -> bool:
        """Require the original effective tree and managed-window lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def cb_review_again(self, *args: Any) -> None:
        """Read a detached complete replacement without discarding visible rows."""
        self.start_review("review")

    def start_review(self, mode: str) -> None:
        """Own one bounded read pass for preparation or explicit Apply comparison."""
        if self._review_run is not None or self._applying or not self.same_tree():
            return
        if self.uistate.busy:
            self.confirmation.review_status.set_text(
                _("Wait for the current operation before reading media.")
            )
            return
        index = self.selection.get_index()
        operation = self.batch_ops[index]
        if mode == "apply" and (
            self._reviewed_operation is None
            or operation is not self._reviewed_operation
            or not operation.prepared
        ):
            self.confirmation.review_status.set_text(
                _("Refresh the complete media review before applying.")
            )
            return
        self.assistant.set_page_complete(self.confirmation, False)
        self.confirmation.cancel_button.set_sensitive(True)
        self.confirmation.refresh_button.set_sensitive(False)
        self.confirmation.review_status.set_text(
            _("Reading a fresh image comparison before Apply. No records have changed.")
            if mode == "apply"
            else _("Reading media review. Previous complete rows remain available.")
        )
        try:
            staging = operation.new_review()
            model = Gtk.ListStore(str, str, str)
            selected_model, selected_paths = (
                self.confirmation.path_tree.get_selection().get_selected_rows()
            )
            selected = {tuple(selected_model[path]) for path in selected_paths}
            run = {
                "index": index,
                "operation": operation,
                "staging": staging,
                "context": staging._capture_review_context(),
                "revision": self._revision,
                "iterator": staging.prepare_steps(),
                "mode": mode,
                "model": model,
                "rows": None,
                "selected": selected,
            }
            self._review_run = run
            self._review_source = GLib.idle_add(self.cb_read_review, run)
        except Exception:
            LOG.warning("Could not start native media review")
            self.finish_review(
                _("Media review could not start. Refresh review to try again.")
            )

    def review_problem(self, run: dict[str, Any]) -> str:
        """Keep every staged row bound to one unchanged tree, inventory and options."""
        if not self.same_tree():
            return _("The original family tree is no longer available.")
        if (
            self.selection.get_index() != run["index"]
            or run["revision"] != self._revision
        ):
            return _(
                "The media inventory or selected operation changed. Refresh review."
            )
        if run["operation"]._capture_review_context() != run["context"]:
            return _(
                "The media base path or operation settings changed. Refresh review."
            )
        return ""

    def cb_read_review(self, run: dict[str, Any]) -> bool:
        """Read at most 64 native/file/row steps or 15ms before yielding to GTK."""
        if self._review_run is not run or self._closed:
            return False
        if self._read_active:
            return True
        self._read_active = True
        try:
            if run["mode"] == "apply" and self.assistant.get_current_page() != 3:
                self.assistant.set_current_page(3)
            deadline = monotonic() + 0.015
            for _step in range(64):
                problem = self.review_problem(run)
                if problem:
                    self.finish_review(problem)
                    return False
                try:
                    if run["rows"] is None:
                        next(run["iterator"])
                    else:
                        run["model"].append(next(run["rows"]))
                except StopIteration:
                    if run["rows"] is None:
                        run["rows"] = iter(run["staging"].build_review_rows())
                    else:
                        self.finish_review()
                        return False
                if self._review_run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            staging = run["staging"]
            self.confirmation.review_status.set_text(
                _("%(phase)s: %(count)d items read; %(rows)d review rows staged.")
                % {
                    "phase": staging.read_phase,
                    "count": staging.read_count,
                    "rows": len(run["model"]),
                }
            )
            self.confirmation.read_progress.pulse()
            return True
        except Exception:
            LOG.warning("Native media review could not finish")
            self.finish_review(
                _(
                    "A media or file read failed. Previous complete rows remain available; refresh review to try again."
                )
            )
            return False
        finally:
            self._read_active = False
            pending, self._pending_readers = self._pending_readers, []
            for reader in pending:
                reader.close()

    def finish_review(self, problem: str = "") -> None:
        """Publish one complete review or retire incomplete detached data."""
        run, self._review_run = self._review_run, None
        source, self._review_source = self._review_source, 0
        if source:
            GLib.source_remove(source)
        if run is not None:
            if self._read_active:
                self._pending_readers.append(run["iterator"])
            else:
                try:
                    run["iterator"].close()
                except Exception:
                    LOG.warning("Could not release the native media reader")
        if self._closed:
            return
        self.confirmation.cancel_button.set_sensitive(False)
        self.confirmation.refresh_button.set_sensitive(self.same_tree())
        if run is not None:
            problem = problem or self.review_problem(run)
        if problem or run is None:
            if run is not None:
                run["operation"].prepared = False
            self.assistant.set_page_complete(self.confirmation, False)
            self.confirmation.review_status.set_text(problem)
            return
        operation, staging = run["operation"], run["staging"]
        if run["mode"] == "apply":
            operation.preapply_review = staging
            self.execute_apply(operation)
            return
        operation.accept_review(staging)
        self._reviewed_operation = operation
        self.confirmation.publish_review(run["index"], run["model"], run["selected"])
        self.assistant.set_page_complete(
            self.confirmation,
            operation.prepared and operation.has_changes() and not self.db.readonly,
        )
        self.confirmation.review_status.set_text(
            _(
                "Complete review. Apply uses the displayed plan; file contents and locations are unchanged."
            )
        )

    def cb_cancel_read(self, *args: Any) -> None:
        """Cancel only a read pass, preserving the prior review without writes."""
        if self._review_run is not None:
            self.finish_review(
                _(
                    "Reading cancelled. No records changed; previous complete rows remain available. Refresh review before Apply."
                )
            )

    def cb_media_changed(self, *args: Any) -> None:
        """Retire current review permission when saved native media changes."""
        if self._applying:
            return
        self._revision += 1
        if self._reviewed_operation is not None:
            self._reviewed_operation.prepared = False
        if not self._closed:
            self.assistant.set_page_complete(self.confirmation, False)
            self.confirmation.review_status.set_text(
                _("Saved media changed. Refresh review before Apply.")
            )

    def cb_tree_changed(self, *args: Any) -> None:
        """Erase private media review values and retire this original-tree tool."""
        self._retired = True
        self.finish_review(
            _(
                "The original tree closed or changed. Reopen Media Manager in the intended tree."
            )
        )
        self.confirmation.path_model.clear()
        self.confirmation.confirm.set_text("")
        self._reviewed_operation = None
        for operation in self.batch_ops:
            operation.clear_review()

    def clean_up(self) -> None:
        """Release staged readers and exact native observers with the assistant."""
        self._closed = True
        self.finish_review()
        for source, handler in self._handlers:
            source.disconnect(handler)
        self._handlers.clear()
        for operation in self.batch_ops:
            operation.clear_review()
        ManagedWindow.clean_up(self)

    def add_page(self, page, page_type, title=""):
        """
        Add a page to the assistant.
        """
        page.show_all()
        self.assistant.append_page(page)
        self.assistant.set_page_title(page, title)
        self.assistant.set_page_type(page, page_type)

    def on_help_clicked(self, obj):
        """
        Display the relevant portion of Gramps manual.
        """
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def build_batch_ops(self):
        """
        Define the batch operations available.
        """
        batches_to_use = [
            PathChange,
            Convert2Abs,
            Convert2Rel,
            ImagesNotIncluded,
        ]

        for batch_class in batches_to_use:
            self.batch_ops.append(
                batch_class(self.db, self.callback, dbstate=self.dbstate)
            )

    def run(self, assistant):
        """
        Run selected batch op with selected settings.
        """
        index = self.selection.get_index()
        operation = self.batch_ops[index]
        if self._review_run is not None or self._applying or not self.same_tree():
            return
        if operation is not self._reviewed_operation or not operation.prepared:
            self.assistant.set_page_complete(self.confirmation, False)
            return
        if isinstance(operation, ImagesNotIncluded):
            self.start_review("apply")
            return
        self.execute_apply(operation)

    def execute_apply(self, operation: Any) -> None:
        """Keep the original batch write separate from cancellable read work."""
        if not self.same_tree() or self._applying:
            return
        self._applying = True
        message = None
        try:
            self.pre_run()
            success = operation.run_tool()
        except ReviewedPlanError as error:
            success = False
            message = str(error)
        except BatchAbortedError as error:
            success = False
            message = str(error)
        except PostCommitRefreshError as error:
            success = False
            message = str(error)
        except Exception as error:
            LOG.exception("Media Manager batch operation failed")
            success = False
            message = _(
                "The operation did not finish normally. Check the family tree "
                "before trying again because the database may have changed."
            )
        finally:
            operation.preapply_review = None
            try:
                self.post_run()
            finally:
                self._applying = False
        if not self._closed and not self._retired:
            self.conclusion.set_result(success, message)
            self.assistant.set_current_page(4)

    def pre_run(self):
        """
        Code to run prior to the batch op.
        """
        self.uistate.set_busy_cursor(True)
        self.uistate.progress.show()

    def post_run(self):
        """
        Code to run after to the batch op.
        """
        self.uistate.set_busy_cursor(False)
        self.uistate.progress.hide()


# ------------------------------------------------------------------------
#
# Assistant pages
#
# ------------------------------------------------------------------------
class IntroductionPage(Gtk.Box):
    """
    A page containing introductory text.
    """

    def __init__(self):
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)

        # Using set_page_side_image causes window sizing problems, so put the
        # image in the main page instead.
        image = Gtk.Image()
        image.set_from_file(SPLASH)

        label = Gtk.Label(label=self.__get_intro_text())
        label.set_line_wrap(True)
        label.set_use_markup(True)
        label.set_max_width_chars(60)

        self.pack_start(image, False, False, 0)
        self.pack_start(label, False, False, 5)

    def __get_intro_text(self):
        """
        Return the introductory text.
        """
        return _(
            "This tool allows batch operations on media objects "
            "stored in Gramps. "
            "An important distinction must be made between a Gramps "
            "media object and its file.\n\n"
            "The Gramps media object is a collection of data about "
            "the media object file: its filename and/or path, its "
            "description, its ID, notes, source references, etc. "
            "These data "
            "%(bold_start)sdo not include the file itself%(bold_end)s.\n\n"
            "The files containing image, sound, video, etc, exist "
            "separately on your hard drive. These files are "
            "not managed by Gramps and are not included in the Gramps "
            "database. "
            "The Gramps database only stores the path and file names.\n\n"
            "This tool allows you to only modify the records within "
            "your Gramps database. If you want to move or rename "
            "the files then you need to do it on your own, outside of "
            "Gramps. Then you can adjust the paths using this tool so "
            "that the media objects store the correct file locations."
        ) % {"bold_start": "<b>", "bold_end": "</b>"}


class SelectionPage(Gtk.Box):
    """
    A page with the radio buttons for every available batch op.
    """

    def __init__(self, batch_ops):
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)

        self.batch_op_buttons = []

        self.set_spacing(12)

        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(6)

        button = None
        for index in range(len(batch_ops)):
            title = batch_ops[index].title
            description = batch_ops[index].description

            button = Gtk.RadioButton.new_with_mnemonic_from_widget(button, title)
            button.set_tooltip_text(description)
            self.batch_op_buttons.append(button)
            grid.attach(button, 0, 2 * index, 2, 1)

        self.add(grid)

    def get_index(self):
        """
        Query the selection radiobuttons and return the index number
        of the selected batch op.
        """
        for index in range(len(self.batch_op_buttons)):
            button = self.batch_op_buttons[index]
            if button.get_active():
                return index

        return 0


class SettingsPage(Gtk.Box):
    """
    An extra page with the settings specific for the chosen batch-op.
    """

    def __init__(self, batch_ops, assistant):
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)
        self.assistant = assistant
        self.batch_ops = batch_ops

    def prepare(self, index):
        """
        Build the settings for the batch op.
        """
        config = self.batch_ops[index].build_config()
        if config:
            title, contents = config
            self.assistant.set_page_title(self, title)
            list(map(self.remove, self.get_children()))
            self.pack_start(contents, True, True, 0)
            self.show_all()
            return True
        else:
            self.assistant.set_page_title(self, "")
            return False


class ConfirmationPage(Gtk.Box):
    """
    A page to display the summary of the proposed action, as well as the
    list of affected paths.
    """

    def __init__(self, batch_ops):
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)

        self.batch_ops = batch_ops

        self.set_spacing(12)
        self.set_border_width(12)

        self.confirm = Gtk.Label()
        self.confirm.set_halign(Gtk.Align.START)
        self.confirm.set_line_wrap(True)
        self.confirm.set_selectable(True)
        self.confirm.set_use_markup(True)
        self.pack_start(self.confirm, False, True, 0)

        scrolled_window = Gtk.ScrolledWindow()
        scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled_window.set_shadow_type(Gtk.ShadowType.IN)
        tree = Gtk.TreeView()
        self.path_model = Gtk.ListStore(
            GObject.TYPE_STRING, GObject.TYPE_STRING, GObject.TYPE_STRING
        )
        tree.set_model(self.path_model)
        self.path_tree = tree
        self.path_columns = []
        for column, title in enumerate(self.batch_ops[0].build_review_columns()):
            tree_view_column = Gtk.TreeViewColumn(
                title, Gtk.CellRendererText(), text=column
            )
            tree_view_column.set_sort_column_id(column)
            tree_view_column.set_resizable(True)
            tree.append_column(tree_view_column)
            self.path_columns.append(tree_view_column)
        scrolled_window.add(tree)
        self.pack_start(scrolled_window, True, True, 0)

        self.path_details = Gtk.Label(xalign=0)
        self.path_details.set_line_wrap(True)
        self.path_details.set_selectable(True)
        self.pack_start(self.path_details, False, False, 0)
        tree.get_selection().connect("changed", self.cb_review_selection)
        self.review_status = Gtk.Label(xalign=0)
        self.review_status.set_line_wrap(True)
        self.review_status.set_selectable(True)
        self.pack_start(self.review_status, False, False, 0)
        self.read_progress = Gtk.ProgressBar()
        self.pack_start(self.read_progress, False, False, 0)
        actions = Gtk.Box(spacing=6)
        self.refresh_button = Gtk.Button(label=_("Refresh review"))
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.set_sensitive(False)
        actions.pack_start(self.refresh_button, False, False, 0)
        actions.pack_start(self.cancel_button, False, False, 0)
        self.pack_start(actions, False, False, 0)

        label3 = Gtk.Label(
            label=_(
                "Press Apply to proceed, Cancel to abort, "
                "or Back to revisit your options."
            )
        )
        self.pack_start(label3, False, True, 0)

    def prepare(self, index):
        """
        Display a list of changes to be made.
        """
        operation = self.batch_ops[index]
        review_rows = operation.build_review_rows()
        model = Gtk.ListStore(str, str, str)
        for row in review_rows:
            model.append(row)
        selected_model, paths = self.path_tree.get_selection().get_selected_rows()
        selected = {tuple(selected_model[path]) for path in paths}
        self.publish_review(index, model, selected)

    def publish_review(
        self, index: int, model: Gtk.ListStore, selected: set[tuple[str, ...]]
    ) -> None:
        """Replace complete review rows, retaining native sort and exact selection."""
        operation = self.batch_ops[index]
        confirm_text = operation.build_confirm_text()
        for column, title in zip(self.path_columns, operation.build_review_columns()):
            column.set_title(title)

        if not operation.has_changes():
            if operation.unchanged_count:
                confirm_text += "\n\n" + _(
                    "No paths would change. %(count)s eligible paths already "
                    "have the requested value."
                ) % {"count": operation.unchanged_count}
            else:
                confirm_text += "\n\n" + _(
                    "No media paths match this operation. Nothing can be applied."
                )
        elif operation.unchanged_count:
            confirm_text += "\n\n" + _(
                "%(count)s eligible paths would remain unchanged."
            ) % {"count": operation.unchanged_count}

        self.confirm.set_text(confirm_text)

        had_focus = self.path_tree.has_focus()
        column, order = self.path_model.get_sort_column_id()
        if column is not None:
            model.set_sort_column_id(column, order)
        self.path_model = model
        self.path_tree.set_model(model)
        for row in model:
            if tuple(row) in selected:
                self.path_tree.get_selection().select_path(model.get_path(row.iter))
        if had_focus:
            self.path_tree.grab_focus()
        self.cb_review_selection(self.path_tree.get_selection())

    def cb_review_selection(self, selection: Gtk.TreeSelection) -> None:
        """Expose complete literal values for the selected media review row."""
        model, tree_iter = selection.get_selected()
        self.path_details.set_text(
            "\n".join(
                "%s: %s" % (column.get_title(), value)
                for column, value in zip(self.path_columns, model[tree_iter])
            )
            if tree_iter is not None
            else ""
        )


class ConclusionPage(Gtk.Box):
    """
    A page to display the summary of the proposed action, as well as the
    list of affected paths.
    """

    def __init__(self, assistant):
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)

        self.assistant = assistant

        image = Gtk.Image()
        image.set_from_file(SPLASH)

        self.label = Gtk.Label()
        self.label.set_line_wrap(True)

        self.pack_start(image, False, False, 0)
        self.pack_start(self.label, False, False, 5)

    def set_result(self, success: bool, message: str | None = None) -> None:
        if success:
            conclusion_title = _("Operation successfully finished")
            conclusion_text = _(
                "The operation you requested has finished successfully. "
                "You may press Close now to continue."
            )
        else:
            conclusion_title = _("Operation failed")
            conclusion_text = _(
                "There was an error while performing the requested "
                "operation. You may try starting the tool again."
            )
        if message:
            conclusion_text = "%s\n\n%s" % (conclusion_text, message)
        self.label.set_text(conclusion_text)
        self.assistant.set_page_title(self, conclusion_title)


# ------------------------------------------------------------------------
#
# These are the actuall sub-tools (batch-ops) for use from Assistant
#
# ------------------------------------------------------------------------
class BatchOp(UpdateCallback):
    """
    Base class for the sub-tools.
    """

    title = "Untitled operation"
    description = "This operation needs to be described"

    def __init__(self, db: Any, callback: Any, dbstate: Any = None) -> None:
        UpdateCallback.__init__(self, callback)
        self.db = db
        self.dbstate = dbstate
        self.prepared = False
        self.review_rows: list[tuple[str, str, str]] = []
        self.planned_changes: list[tuple[str, str, str, str]] = []
        self.unchanged_count = 0
        self.review_context: tuple[Any, Any, tuple[Any, ...]] | None = None
        self.handle_list: list[MediaHandle] = []
        self.path_list: list[str] = []
        self.read_phase = _("Reading media records")
        self.read_count = 0
        self.preapply_review = None

    def clear_review(self) -> None:
        """Erase the operation's private plan without changing its controls."""
        self.prepared = False
        self.handle_list = []
        self.path_list = []
        self.review_rows = []
        self.planned_changes = []
        self.unchanged_count = 0
        self.review_context = None
        self.preapply_review = None

    def new_review(self) -> "BatchOp":
        """Create detached read data while retaining the exact live setting controls."""
        review = type(self)(self.db, None, dbstate=self.dbstate)
        self.copy_review_settings(review)
        return review

    def copy_review_settings(self, review: "BatchOp") -> None:
        """Built-in operations without extra controls already share database scope."""

    def accept_review(self, review: "BatchOp") -> None:
        """Publish the complete detached native path plan together."""
        for name in (
            "handle_list",
            "path_list",
            "review_rows",
            "planned_changes",
            "unchanged_count",
            "review_context",
            "prepared",
        ):
            setattr(self, name, getattr(review, name))

    def prepare_steps(self) -> Iterator[None]:
        """Build one unpublished plan with a scheduling boundary at each read."""
        self.clear_review()
        self.read_count = 0
        self.read_phase = _("Reading media records")
        self.review_context = self._capture_review_context()
        complete = False
        try:
            yield from self._prepare_steps()
            if self._capture_review_context() != self.review_context:
                raise ReviewedPlanError(
                    _(
                        "The tree or operation settings changed during review. Prepare it again."
                    )
                )
            self.prepared = True
            complete = True
        finally:
            if not complete:
                self.prepared = False

    def _prepare_steps(self) -> Iterator[None]:
        """Retain compatibility for an operation implementing synchronous preparation."""
        self._prepare()
        yield None

    def build_config(self):
        """
        This method should return either None (if the batch op requires
        no settings to run) or a tuple (title,box) for the settings page.
        """
        return None

    def build_confirm_text(self):
        """
        This method should return either None (if the batch op requires
        no confirmation) or a string with the confirmation text.
        """
        text = _(
            "The following action is to be performed:\n\n" "Operation:\t%s"
        ) % self.title.replace("_", "")
        return text

    def build_path_list(self):
        """
        This method returns a list of the path names that would be
        affected by the batch op. Typically it would rely on prepare()
        to do the actual job, but it does not have to be that way.
        """
        self.prepare()
        return self.path_list

    def build_review_rows(self) -> list[tuple[str, str, str]]:
        """Return literal rows shown before applying this operation."""
        if not self.prepared:
            self.prepare()
        if self.review_rows:
            return self.review_rows
        return [("", path, "") for path in self.path_list]

    def build_review_columns(self) -> tuple[str, str, str]:
        """Return the labels for the operation's three review columns."""
        return (_("Media ID"), _("Current path"), _("Proposed path"))

    def has_changes(self) -> bool:
        """Return whether the reviewed plan contains a database change."""
        return bool(self.planned_changes or self.path_list)

    def _requires_review_validation(self) -> bool:
        """Return whether this operation requires its review checked before apply."""
        return False

    def _validate_reviewed_plan(self) -> None:
        """Recheck operation-specific inputs after the shared review checks."""

    def run_tool(self):
        """
        This method runs the batch op, taking care of database signals
        and transactions before and after the running.
        Should not be overridden without good reasons.
        """
        if self.planned_changes or self._requires_review_validation():
            self._require_current_review()
        updater = self.update
        self.update = self.update_empty
        signals_disabled = False
        try:
            self.db.disable_signals()
            signals_disabled = True
            with DbTxn(self.title, self.db, batch=True) as self.trans:
                try:
                    success = self._run()
                except ReviewedPlanError:
                    raise
                except Exception as error:
                    raise BatchAbortedError(
                        _("The operation was rolled back. No changes were saved.")
                    ) from error
        finally:
            try:
                if signals_disabled:
                    self.db.enable_signals()
            finally:
                self.update = updater
        try:
            self.db.request_rebuild()
        except Exception as error:
            raise PostCommitRefreshError(
                _(
                    "The database changes were saved, but the family tree could not "
                    "refresh its views. Reopen or refresh the tree before continuing."
                )
            ) from error
        return success

    def _run(self):
        """
        This method is the beef of the tool.
        Needs to be overridden in the subclass.
        """
        print("This method needs to be written.")
        print("Running BatchOp tool... done.")
        return True

    def prepare(self):
        """
        This method should prepare the tool for the actual run.
        Typically this involves going over media objects and
        selecting the ones that will be affected by the batch op.

        This method should set self.prepared to True, to indicate
        that it has already ran.
        """
        try:
            for _step in self.prepare_steps():
                self.update()
        finally:
            self.reset()

    def _prepare(self):
        """Build operation-specific review data before it can be applied."""
        raise NotImplementedError

    def _capture_review_context(self) -> tuple[Any, Any, tuple[Any, ...]]:
        """Capture the tree identity and settings that define this preview."""
        tree_path = (
            self.db.get_save_path() if hasattr(self.db, "get_save_path") else None
        )
        return (self.db, tree_path, self._option_signature())

    def _option_signature(self) -> tuple[Any, ...]:
        """Return operation-specific settings that affect proposed paths."""
        return ()

    def _require_current_review(self) -> None:
        """Reject stale tree, options, media base or source paths before writes."""
        if self.review_context is None:
            raise ReviewedPlanError(_("Return to the review page and prepare again."))
        if self.dbstate is not None and (
            not self.dbstate.is_open() or self.dbstate.db is not self.db
        ):
            raise ReviewedPlanError(
                _(
                    "The active family tree changed. Return to review this operation again."
                )
            )
        if getattr(self.db, "readonly", False):
            raise ReviewedPlanError(
                _("This family tree is read-only. No media paths were changed.")
            )
        if self._capture_review_context() != self.review_context:
            raise ReviewedPlanError(
                _(
                    "The tree or operation settings changed. Review the proposed paths again."
                )
            )
        for handle, old_path, _new_path, gramps_id in self.planned_changes:
            try:
                obj = self.db.get_media_from_handle(handle)
            except Exception as error:
                raise ReviewedPlanError(
                    _(
                        "A reviewed media record no longer exists. No paths were "
                        "changed; return to review the operation again."
                    )
                ) from error
            if obj.get_path() != old_path or obj.get_gramps_id() != gramps_id:
                raise ReviewedPlanError(
                    _(
                        "A reviewed media path changed after preview. No paths were "
                        "changed; return to review the operation again."
                    )
                )
        self._validate_reviewed_plan()
        if (
            self._capture_review_context() != self.review_context
            or self.dbstate is not None
            and (not self.dbstate.is_open() or self.dbstate.db is not self.db)
            or getattr(self.db, "readonly", False)
        ):
            raise ReviewedPlanError(
                _(
                    "The tree or settings changed during the final media read. No changes were saved; refresh review."
                )
            )


class ReviewedPlanError(RuntimeError):
    """A reviewed media path plan no longer matches the active database."""


class PostCommitRefreshError(RuntimeError):
    """The database commit succeeded but refreshing views failed."""


class BatchAbortedError(RuntimeError):
    """The operation failed and its database transaction was rolled back."""


# ------------------------------------------------------------------------
# Simple op to replace substrings in the paths
# ------------------------------------------------------------------------
class PathChange(BatchOp):
    title = _("Replace _substrings in the path")
    description = _(
        "This tool allows replacing specified substring in the "
        "path of media objects with another substring. "
        "This can be useful when you move your media files "
        "from one directory to another"
    )

    def build_config(self):
        title = _("Replace substring settings")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_spacing(12)

        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(6)

        self.from_entry = Gtk.Entry()
        self.from_entry.set_hexpand(True)
        grid.attach(self.from_entry, 1, 0, 1, 1)

        from_label = Gtk.Label(label=_("_Replace:"))
        from_label.set_halign(Gtk.Align.START)
        from_label.set_use_underline(True)
        from_label.set_mnemonic_widget(self.from_entry)
        grid.attach(from_label, 0, 0, 1, 1)

        self.to_entry = Gtk.Entry()
        self.to_entry.set_hexpand(True)
        grid.attach(self.to_entry, 1, 1, 1, 1)

        to_label = Gtk.Label(label=_("_With:"))
        to_label.set_halign(Gtk.Align.START)
        to_label.set_use_underline(True)
        to_label.set_mnemonic_widget(self.to_entry)
        grid.attach(to_label, 0, 1, 1, 1)

        box.add(grid)

        return (title, box)

    def build_confirm_text(self):
        from_text = str(self.from_entry.get_text())
        to_text = str(self.to_entry.get_text())
        text = _(
            "The following action is to be performed:\n\n"
            "Operation:\t%(title)s\n"
            "Replace:\t\t%(src_fname)s\n"
            "With:\t\t%(dest_fname)s"
        ) % {
            "title": self.title.replace("_", ""),
            "src_fname": from_text,
            "dest_fname": to_text,
        }
        return text

    def copy_review_settings(self, review: BatchOp) -> None:
        """Read the exact existing substring controls without copying GTK objects."""
        if not isinstance(review, PathChange):
            raise TypeError(_("A matching path change review is required."))
        review.from_entry = self.from_entry
        review.to_entry = self.to_entry

    def _prepare_steps(self) -> Iterator[None]:
        """Read each exact substring transformation without dispatching GTK events."""
        from_text = str(self.from_entry.get_text())
        to_text = str(self.to_entry.get_text())
        self.set_total(self.db.get_number_of_media())
        with self.db.get_media_cursor() as cursor:
            for handle, data in cursor:
                obj = data_to_object(data)
                old_path = obj.get_path()
                if old_path.find(from_text) != -1:
                    new_path = old_path.replace(from_text, to_text)
                    self._add_path_change(handle, obj, old_path, new_path)
                self.read_count += 1
                yield None

    def _option_signature(self) -> tuple[str, str]:
        return (str(self.from_entry.get_text()), str(self.to_entry.get_text()))

    def _add_path_change(
        self, handle: MediaHandle, obj: Any, old_path: str, new_path: str
    ) -> None:
        """Keep only actual changes while retaining exact reviewed values."""
        if old_path == new_path:
            self.unchanged_count += 1
            return
        gramps_id = obj.get_gramps_id()
        self.handle_list.append(handle)
        self.path_list.append(old_path)
        self.planned_changes.append((handle, old_path, new_path, gramps_id))
        self.review_rows.append((gramps_id, old_path, new_path))

    def _run(self):
        if not self.prepared:
            raise ReviewedPlanError(_("Return to review the proposed paths first."))
        self._require_current_review()
        if not self.planned_changes:
            raise ReviewedPlanError(_("No media paths would change."))
        self.set_total(len(self.handle_list))
        for handle, _old_path, new_path, _gramps_id in self.planned_changes:
            obj = self.db.get_media_from_handle(handle)
            obj.set_path(new_path)
            self.db.commit_media(obj, self.trans)
            self.update()
        return True


# ------------------------------------------------------------------------
# An op to convert relative paths to absolute
# ------------------------------------------------------------------------
class Convert2Abs(BatchOp):
    title = _("Convert paths from relative to _absolute")
    description = _(
        "This tool allows converting relative media paths "
        "to the absolute ones. It does this by prepending "
        "the base path as given in the Preferences, or if "
        "that is not set, it prepends user's directory."
    )

    def _prepare_steps(self) -> Iterator[None]:
        """Read each relative path using the captured native base-path setting."""
        self.set_total(self.db.get_number_of_media())
        base_dir = media_path(self.db)
        with self.db.get_media_cursor() as cursor:
            for handle, data in cursor:
                obj = data_to_object(data)
                old_path = obj.get_path()
                if not os.path.isabs(old_path):
                    new_path = (
                        old_path
                        if old_path.startswith(("http://", "https://"))
                        else os.path.join(base_dir, old_path)
                    )
                    self._add_path_change(handle, obj, old_path, new_path)
                self.read_count += 1
                yield None

    def _option_signature(self) -> tuple[str, ...]:
        return (media_path(self.db),)

    def _add_path_change(
        self, handle: MediaHandle, obj: Any, old_path: str, new_path: str
    ) -> None:
        if old_path == new_path:
            self.unchanged_count += 1
            return
        gramps_id = obj.get_gramps_id()
        self.handle_list.append(handle)
        self.path_list.append(old_path)
        self.planned_changes.append((handle, old_path, new_path, gramps_id))
        self.review_rows.append((gramps_id, old_path, new_path))

    def _run(self):
        if not self.prepared:
            raise ReviewedPlanError(_("Return to review the proposed paths first."))
        self._require_current_review()
        if not self.planned_changes:
            raise ReviewedPlanError(_("No media paths would change."))
        self.set_total(len(self.handle_list))
        for handle, _old_path, new_path, _gramps_id in self.planned_changes:
            obj = self.db.get_media_from_handle(handle)
            obj.set_path(new_path)
            self.db.commit_media(obj, self.trans)
            self.update()
        return True


# ------------------------------------------------------------------------
# An op to convert absolute paths to relative
# ------------------------------------------------------------------------
class Convert2Rel(BatchOp):
    title = _("Convert paths from absolute to r_elative")
    description = _(
        "This tool allows converting absolute media paths "
        "to a relative path. The relative path is relative "
        "viz-a-viz the base path as given in the Preferences, "
        "or if that is not set, user's directory. "
        "A relative path allows to tie the file location to "
        "a base path that can change to your needs."
    )

    def _prepare_steps(self) -> Iterator[None]:
        """Read each absolute path using the original native conversion rules."""
        self.set_total(self.db.get_number_of_media())
        base_dir = media_path(self.db)
        with self.db.get_media_cursor() as cursor:
            for handle, data in cursor:
                obj = data_to_object(data)
                old_path = obj.get_path()
                if os.path.isabs(old_path):
                    self._add_path_change(
                        handle, obj, old_path, relative_path(old_path, base_dir)
                    )
                self.read_count += 1
                yield None

    def _option_signature(self) -> tuple[str, ...]:
        return (media_path(self.db),)

    def _add_path_change(
        self, handle: MediaHandle, obj: Any, old_path: str, new_path: str
    ) -> None:
        if old_path == new_path:
            self.unchanged_count += 1
            return
        gramps_id = obj.get_gramps_id()
        self.handle_list.append(handle)
        self.path_list.append(old_path)
        self.planned_changes.append((handle, old_path, new_path, gramps_id))
        self.review_rows.append((gramps_id, old_path, new_path))

    def _run(self):
        if not self.prepared:
            raise ReviewedPlanError(_("Return to review the proposed paths first."))
        self._require_current_review()
        if not self.planned_changes:
            raise ReviewedPlanError(_("No media paths would change."))
        self.set_total(len(self.handle_list))
        for handle, _old_path, new_path, _gramps_id in self.planned_changes:
            obj = self.db.get_media_from_handle(handle)
            obj.set_path(new_path)
            self.db.commit_media(obj, self.trans)
            self.update()
        return True


# ------------------------------------------------------------------------
# An op to look for images that may have been forgotten.
# ------------------------------------------------------------------------
class ImagesNotIncluded(BatchOp):
    title = _("Add images not included in database")
    description = _("Check directories for images not included in database")
    description = _(
        "This tool adds images in directories that are "
        "referenced by existing images in the database."
    )

    def __init__(self, db: Any, callback: Any, dbstate: Any = None) -> None:
        """Track the exact image candidates shown to the user for review."""
        super().__init__(db, callback, dbstate=dbstate)
        self.image_candidates: tuple[tuple[str, str, str, tuple[Any, ...]], ...] = ()
        self.existing_media_paths: tuple[str, ...] = ()
        self.scan_errors: list[tuple[str, str]] = []
        self.scan_complete = False

    def clear_review(self) -> None:
        """Erase image candidates, file signatures and paths at tree retirement."""
        super().clear_review()
        self.dir_list: set[str] = set()
        self.image_candidates = ()
        self.existing_media_paths = ()
        self.scan_errors = []
        self.scan_complete = False

    def accept_review(self, review: BatchOp) -> None:
        """Publish image inventory, signatures, errors and path rows together."""
        super().accept_review(review)
        for name in (
            "dir_list",
            "image_candidates",
            "existing_media_paths",
            "scan_errors",
            "scan_complete",
        ):
            setattr(self, name, getattr(review, name))

    def _option_signature(self) -> tuple[str, ...]:
        """Bind discovery to the media base path used to resolve existing records."""
        return (media_path(self.db),)

    def build_review_columns(self) -> tuple[str, str, str]:
        """Describe the candidate image values shown in the confirmation list."""
        return (_("MIME type"), _("Image path"), _("Proposed description"))

    def build_review_rows(self) -> list[tuple[str, str, str]]:
        """Return only the candidate rows that would be added."""
        if not self.prepared:
            self.prepare()
        return self.review_rows

    def build_confirm_text(self) -> str:
        """Summarize exact image additions or incomplete discovery errors."""
        text = super().build_confirm_text()
        if self.scan_errors:
            details = "\n".join(
                _("%(path)s: %(error)s")
                % {
                    "path": path,
                    "error": error,
                }
                for path, error in self.scan_errors
            )
            return (
                text
                + "\n\n"
                + _(
                    "Image discovery is incomplete. Apply is disabled. Review the scan errors and return to prepare again:\n%(details)s"
                )
                % {"details": details}
            )
        count = len(self.image_candidates)
        if not count:
            return (
                text
                + "\n\n"
                + _("No unregistered image files were found. Nothing can be applied.")
            )
        return (
            text
            + "\n\n"
            + ngettext(
                "%(count)s image will be added using its absolute path and filename-derived description.",
                "%(count)s images will be added using their absolute paths and filename-derived descriptions.",
                count,
            )
            % {"count": count}
        )

    def has_changes(self) -> bool:
        """Allow Apply only when a complete scan found reviewed image files."""
        return self.scan_complete and bool(self.image_candidates)

    def _requires_review_validation(self) -> bool:
        """Validate this discovery plan before opening its batch transaction."""
        return True

    def _current_media_paths(self) -> tuple[str, ...]:
        """Return current resolved media paths without changing database state."""
        paths = []
        with self.db.get_media_cursor() as cursor:
            for _handle, data in cursor:
                media = data_to_object(data)
                paths.append(media_path_full(self.db, media.get_path()))
        return tuple(sorted(os.path.normcase(path) for path in paths))

    @staticmethod
    def _file_signature(path: str) -> tuple[Any, ...] | None:
        """Capture a candidate's local identity and modification metadata."""
        try:
            details = os.stat(path)
            if not os.path.isfile(path):
                return None
        except OSError:
            return None
        return (
            os.path.normcase(os.path.realpath(path)),
            details.st_dev,
            details.st_ino,
            details.st_size,
            details.st_mtime_ns,
        )

    def _scan_candidates(
        self, existing_paths: set[str]
    ) -> tuple[
        tuple[tuple[str, str, str, tuple[Any, ...]], ...], list[tuple[str, str]]
    ]:
        """Collect image candidates and surface every directory/file scan error."""
        reader = self._scan_candidate_steps(existing_paths)
        try:
            while True:
                try:
                    next(reader)
                except StopIteration as complete:
                    return complete.value
                self.update()
        finally:
            reader.close()
            self.reset()

    def _scan_candidate_steps(self, existing_paths: set[str]) -> Generator[
        None,
        None,
        tuple[tuple[tuple[str, str, str, tuple[Any, ...]], ...], list[tuple[str, str]]],
    ]:
        """Yield between directories and files while retaining exact native ordering."""
        candidates: dict[str, tuple[str, str, str, tuple[Any, ...]]] = {}
        errors: list[tuple[str, str]] = []
        self.set_text(_("Scanning referenced image folders"))
        self.set_total(len(self.dir_list))
        self.read_phase = _("Scanning referenced image folders")
        self.read_count = 0

        def on_error(error: OSError) -> None:
            errors.append((error.filename or "", str(error)))

        for directory in sorted(self.dir_list):
            try:
                for dirpath, dirnames, filenames in os.walk(
                    directory, onerror=on_error
                ):
                    dirnames[:] = sorted(name for name in dirnames if name != ".git")
                    yield None
                    for filename in sorted(filenames):
                        self.read_count += 1
                        yield None
                        path = os.path.abspath(os.path.join(dirpath, filename))
                        path_key = os.path.normcase(path)
                        if path_key in existing_paths or path_key in candidates:
                            continue
                        try:
                            mime_type = get_type(path)
                        except (OSError, ValueError) as error:
                            errors.append((path, str(error)))
                            continue
                        if not is_image_type(mime_type):
                            continue
                        signature = self._file_signature(path)
                        if signature is None:
                            errors.append((path, _("The image file is unavailable.")))
                            continue
                        description = os.path.splitext(filename)[0]
                        candidates[path_key] = (
                            path,
                            mime_type,
                            description,
                            signature,
                        )
            except OSError as error:
                errors.append((error.filename or directory, str(error)))
            yield None
        return tuple(candidates[key] for key in sorted(candidates)), errors

    def _prepare_steps(self) -> Iterator[None]:
        """
        Get all of the fullpaths, and the directories of media
        objects in the database.
        """
        self.dir_list = set()
        self.image_candidates = ()
        self.scan_errors = []
        self.scan_complete = False
        self.existing_media_paths = ()
        self.set_total(self.db.get_number_of_media())
        inventory_paths = []
        with self.db.get_media_cursor() as cursor:
            for handle, data in cursor:
                obj = data_to_object(data)
                self.handle_list.append(handle)
                full_path = media_path_full(self.db, obj.path)
                self.path_list.append(full_path)
                inventory_paths.append(os.path.normcase(full_path))
                directory, filename = os.path.split(full_path)
                if directory not in self.dir_list:
                    self.dir_list.add(directory)
                self.read_count += 1
                yield None
        self.existing_media_paths = tuple(sorted(inventory_paths))
        candidates, errors = yield from self._scan_candidate_steps(
            set(self.existing_media_paths)
        )
        self.image_candidates = candidates
        self.scan_errors = errors
        self.scan_complete = not errors
        self.read_phase = _("Preparing exact image review rows")
        for path, mime_type, description, _signature in candidates:
            self.review_rows.append((mime_type, path, description))
            yield None

    def build_path_list(self):
        """
        This method returns a list of the path names that would be
        affected by the batch op. Typically it would rely on prepare()
        to do the actual job, but it does not have to be that way.
        """
        self.prepare()
        return self.dir_list

    def _run(self):
        """Apply only the complete candidate list shown on the review page."""
        if not self.prepared or not self.scan_complete or not self.image_candidates:
            raise ReviewedPlanError(
                _("Return to review a complete, non-empty image discovery scan first.")
            )
        self.set_total(len(self.image_candidates))
        for path, mime_type, description, _signature in self.image_candidates:
            obj = Media()
            obj.set_path(path)
            obj.set_mime_type(mime_type)
            obj.set_description(description)
            self.db.add_media(obj, self.trans)
            self.update()
        return True

    def _validate_reviewed_plan(self) -> None:
        """Reject changed media inventory, scan failures or altered candidates."""
        if not self.scan_complete or self.scan_errors:
            raise ReviewedPlanError(
                _("Image discovery was incomplete. Return to review and scan again.")
            )
        fresh, self.preapply_review = self.preapply_review, None
        current_paths = (
            fresh.existing_media_paths
            if fresh is not None
            else self._current_media_paths()
        )
        if current_paths != self.existing_media_paths:
            raise ReviewedPlanError(
                _(
                    "Media records changed after image review. Return to review the operation again."
                )
            )
        if fresh is not None:
            if not fresh.prepared or fresh.review_context != self.review_context:
                raise ReviewedPlanError(
                    _(
                        "The fresh image comparison is no longer current. Refresh review."
                    )
                )
            candidates, errors = fresh.image_candidates, fresh.scan_errors
        else:
            candidates, errors = self._scan_candidates(set(self.existing_media_paths))
            if self._current_media_paths() != self.existing_media_paths:
                raise ReviewedPlanError(
                    _(
                        "Media records changed during the final image scan. No records were added; refresh review."
                    )
                )
        if errors:
            details = "\n".join(
                _("%(path)s: %(error)s") % {"path": path, "error": error}
                for path, error in errors
            )
            raise ReviewedPlanError(
                _(
                    "Image discovery is incomplete. No records were added. Return to review:\n%(details)s"
                )
                % {"details": details}
            )
        if candidates != self.image_candidates:
            raise ReviewedPlanError(
                _(
                    "Image files changed after review. No records were added. Return to review the updated candidates."
                )
            )


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class MediaManOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)
