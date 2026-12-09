#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2008       Stephane Charette
# Copyright (C) 2010       Jakim Friant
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

"Find unused objects and remove with the user's permission."

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import logging
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
#
# gtk modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import GObject
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gui.managedwindow import ManagedWindow
from gramps.gen.datehandler import displayer as _dd
from gramps.gen.display.place import displayer as _pd
from gramps.gen.updatecallback import UpdateCallback
from gramps.gui.plug import tool
from gramps.gui.glade import Glade
from gramps.gen.filters import rules
from gramps.gui.utils import ProgressMeter
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(".RemoveUnused")


# -------------------------------------------------------------------------
#
# runTool
#
# -------------------------------------------------------------------------
class RemoveUnused(tool.Tool, ManagedWindow, UpdateCallback):
    MARK_COL = 0
    OBJ_ID_COL = 1
    OBJ_NAME_COL = 2
    OBJ_TYPE_COL = 3
    OBJ_HANDLE_COL = 4

    BUSY_CURSOR = Gdk.Cursor.new_for_display(
        Gdk.Display.get_default(), Gdk.CursorType.WATCH
    )

    def __init__(self, dbstate, user, options_class, name, callback=None):
        uistate = user.uistate
        self.title = _("Unused Objects")

        tool.Tool.__init__(self, dbstate, options_class, name)

        if self.db.readonly:
            return

        ManagedWindow.__init__(self, uistate, [], self.__class__)
        UpdateCallback.__init__(self, self.uistate.pulse_progressbar)

        self.dbstate = dbstate
        self.uistate = uistate
        self._scan_generation = 0
        self._scan_source = 0
        self._scan_run: dict[str, Any] | None = None
        self._scan_in_callback = False
        self._scan_closed = False
        self._scan_progress: ProgressMeter | None = None
        self._scan_busy = False
        self._record_revision = 0
        self._results_revision: int | None = None
        self._scan_db_handlers: list[int] = []
        self._scan_state_handlers: list[int] = []
        self._protected_note_rules = (
            rules.note.HasType(["To Do"]),
            rules.note.HasType(["Link"]),
        )
        for rule in self._protected_note_rules:
            rule.prepare(self.db, None)

        self.tables = {
            "events": {
                "get_func": self.db.get_event_from_handle,
                "remove": self.db.remove_event,
                "get_text": self.get_event_text,
                "editor": "EditEvent",
                "icon": "gramps-event",
                "name_ix": "description",
            },
            "sources": {
                "get_func": self.db.get_source_from_handle,
                "remove": self.db.remove_source,
                "get_text": None,
                "editor": "EditSource",
                "icon": "gramps-source",
                "name_ix": "title",
            },
            "citations": {
                "get_func": self.db.get_citation_from_handle,
                "remove": self.db.remove_citation,
                "get_text": None,
                "editor": "EditCitation",
                "icon": "gramps-citation",
                "name_ix": "page",
            },
            "places": {
                "get_func": self.db.get_place_from_handle,
                "remove": self.db.remove_place,
                "get_text": self.get_place_text,
                "editor": "EditPlace",
                "icon": "gramps-place",
                "name_ix": "title",
            },
            "media": {
                "get_func": self.db.get_media_from_handle,
                "remove": self.db.remove_media,
                "get_text": None,
                "editor": "EditMedia",
                "icon": "gramps-media",
                "name_ix": "desc",
            },
            "repos": {
                "get_func": self.db.get_repository_from_handle,
                "remove": self.db.remove_repository,
                "get_text": None,
                "editor": "EditRepository",
                "icon": "gramps-repository",
                "name_ix": "name",
            },
            "notes": {
                "get_func": self.db.get_note_from_handle,
                "remove": self.db.remove_note,
                "get_text": self.get_note_text,
                "editor": "EditNote",
                "icon": "gramps-notes",
                "name_ix": "text",
            },
        }

        self.init_gui()
        self.connect_discovery_signals()

    def init_gui(self):
        self.top = Glade()
        window = self.top.toplevel
        self.set_window(window, self.top.get_object("title"), self.title)
        self.setup_configs("interface.removeunused", 400, 520)

        self.events_box = self.top.get_object("events_box")
        self.sources_box = self.top.get_object("sources_box")
        self.citations_box = self.top.get_object("citations_box")
        self.places_box = self.top.get_object("places_box")
        self.media_box = self.top.get_object("media_box")
        self.repos_box = self.top.get_object("repos_box")
        self.notes_box = self.top.get_object("notes_box")
        self.find_button = self.top.get_object("find_button")
        self.remove_button = self.top.get_object("remove_button")
        self.status_label = self.top.get_object("status_label")

        self.events_box.set_active(self.options.handler.options_dict["events"])
        self.sources_box.set_active(self.options.handler.options_dict["sources"])
        self.citations_box.set_active(self.options.handler.options_dict["citations"])
        self.places_box.set_active(self.options.handler.options_dict["places"])
        self.media_box.set_active(self.options.handler.options_dict["media"])
        self.repos_box.set_active(self.options.handler.options_dict["repos"])
        self.notes_box.set_active(self.options.handler.options_dict["notes"])

        self.warn_tree = self.top.get_object("warn_tree")
        self.warn_tree.connect("button_press_event", self.double_click)

        self.selection = self.warn_tree.get_selection()

        self.mark_button = self.top.get_object("mark_button")
        self.mark_button.connect("clicked", self.mark_clicked)

        self.unmark_button = self.top.get_object("unmark_button")
        self.unmark_button.connect("clicked", self.unmark_clicked)

        self.invert_button = self.top.get_object("invert_button")
        self.invert_button.connect("clicked", self.invert_clicked)

        self.real_model = Gtk.ListStore(
            GObject.TYPE_BOOLEAN,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
        )
        # a short term Gtk introspection means we need to try both ways:
        if hasattr(self.real_model, "sort_new_with_model"):
            self.sort_model = self.real_model.sort_new_with_model()
        else:
            self.sort_model = Gtk.TreeModelSort.new_with_model(self.real_model)
        self.warn_tree.set_model(self.sort_model)

        self.renderer = Gtk.CellRendererText()
        self.img_renderer = Gtk.CellRendererPixbuf()
        self.bool_renderer = Gtk.CellRendererToggle()
        self.bool_renderer.connect("toggled", self.selection_toggled)

        # Add mark column
        mark_column = Gtk.TreeViewColumn(
            _("Mark"), self.bool_renderer, active=RemoveUnused.MARK_COL
        )
        mark_column.set_sort_column_id(RemoveUnused.MARK_COL)
        self.warn_tree.append_column(mark_column)

        # Add image column
        img_column = Gtk.TreeViewColumn(None, self.img_renderer)
        img_column.set_cell_data_func(self.img_renderer, self.get_image)
        self.warn_tree.append_column(img_column)

        # Add column with object gramps_id
        id_column = Gtk.TreeViewColumn(
            _("ID"), self.renderer, text=RemoveUnused.OBJ_ID_COL
        )
        id_column.set_sort_column_id(RemoveUnused.OBJ_ID_COL)
        self.warn_tree.append_column(id_column)

        # Add column with object name
        name_column = Gtk.TreeViewColumn(
            _("Name"), self.renderer, text=RemoveUnused.OBJ_NAME_COL
        )
        name_column.set_sort_column_id(RemoveUnused.OBJ_NAME_COL)
        self.warn_tree.append_column(name_column)

        self.top.connect_signals(
            {
                "destroy_passed_object": self.close,
                "on_remove_button_clicked": self.do_remove,
                "on_find_button_clicked": self.find,
                "on_delete_event": self.close,
            }
        )

        self.dc_label = self.top.get_object("dc_label")

        self.sensitive_list = [
            self.warn_tree,
            self.mark_button,
            self.unmark_button,
            self.invert_button,
            self.dc_label,
            self.remove_button,
        ]

        for item in self.sensitive_list:
            item.set_sensitive(False)

        self.show()

    def build_menu_names(self, obj):
        return (self.title, None)

    def find(self, obj: Any = None) -> None:
        """Start a cancellable discovery while retaining the last complete review."""
        if self._scan_closed or self._scan_run is not None:
            return
        if not self.dbstate.is_open() or self.dbstate.db is not self.db:
            self.status_label.set_text(
                _("Reopen this tool in the intended family tree before searching.")
            )
            return
        if self.uistate.busy:
            self.status_label.set_text(
                _("Wait for the current operation to finish before searching.")
            )
            return
        self.options.handler.options_dict.update(
            events=self.events_box.get_active(),
            sources=self.sources_box.get_active(),
            citations=self.citations_box.get_active(),
            places=self.places_box.get_active(),
            media=self.media_box.get_active(),
            repos=self.repos_box.get_active(),
            notes=self.notes_box.get_active(),
        )

        selected = tuple(
            key for key in self.tables if self.options.handler.options_dict[key]
        )
        self._scan_generation += 1
        generation = self._scan_generation
        self._scan_run = {
            "generation": generation,
            "database": self.db,
            "tree": self.dbstate.db,
            "revision": self._record_revision,
            "categories": selected,
            "index": 0,
            "handles": None,
            "invalidated": "",
            "examined": 0,
            "model": Gtk.ListStore(bool, str, str, str, str),
        }
        self.set_discovery_controls(False)
        self.status_label.set_text(
            _(
                "Finding unused objects… Previous complete results and marks are retained."
            )
        )
        try:
            total = sum(
                getattr(self.db, "get_number_of_%s" % self.category_suffix(key))()
                for key in selected
            )
            self._scan_progress = ProgressMeter(
                _("Find unused objects"),
                can_cancel=True,
                cancel_callback=self.cb_cancel_discovery,
                parent=self.window,
            )
            self.uistate.set_busy_cursor(True)
            self._scan_busy = True
            self._scan_progress.set_pass(_("Reading selected native categories"), total)
            if self.discovery_problem(self._scan_run):
                self.finish_discovery(problem=self.discovery_problem(self._scan_run))
                return
            self._scan_source = GLib.idle_add(self.cb_discovery_batch, generation)
        except Exception as error:
            LOG.exception("Unused-object discovery could not start")
            self.finish_discovery(problem=str(error) or type(error).__name__)

    @staticmethod
    def category_suffix(category: str) -> str:
        """Map the retained repository option key to its native backend methods."""
        return "repositories" if category == "repos" else category

    def protected_note(self, record: Any) -> bool:
        """Preserve To Do/Link protection with native type semantics in any locale."""
        return any(
            rule.apply_to_one(self.db, record) for rule in self._protected_note_rules
        )

    def discovery_problem(self, run: dict[str, Any] | None) -> str:
        """Reject retired, replaced or modified source context before publication."""
        if (
            run is None
            or self._scan_closed
            or self._scan_run is not run
            or not self.dbstate.is_open()
            or self.dbstate.db is not run["tree"]
            or self.db is not run["database"]
            or not self.db.is_open()
        ):
            return _("The original family tree is no longer available.")
        if run["revision"] != self._record_revision:
            return _(
                "Saved records changed during discovery. Run Find again to review current data."
            )
        return run["invalidated"]

    def cb_cancel_discovery(self, *args: Any) -> bool:
        """Cancel discovery between backend reads without changing saved objects."""
        if self._scan_progress is not None:
            self._scan_progress.handle_cancel(*args)
        return True

    def cb_discovery_batch(self, generation: int) -> bool:
        """Stage a bounded slice on GTK's thread; never publish partial discoveries."""
        if self._scan_in_callback:
            return self._scan_run is not None
        run = self._scan_run
        if run is None or generation != self._scan_generation or self._scan_closed:
            return False
        self._scan_in_callback = True
        try:
            deadline = monotonic() + 0.015
            operations = 0
            while operations < 40 and monotonic() < deadline:
                problem = self.discovery_problem(run)
                if problem:
                    self.finish_discovery(problem=problem)
                    return False
                progress = self._scan_progress
                if progress is None or progress.get_cancelled():
                    self.finish_discovery(cancelled=True)
                    return False
                if run["handles"] is None:
                    if run["index"] >= len(run["categories"]):
                        self.finish_discovery()
                        return False
                    category = run["categories"][run["index"]]
                    run["category"] = category
                    singular = {
                        "events": "event",
                        "sources": "source",
                        "citations": "citation",
                        "places": "place",
                        "media": "media",
                        "repos": "repository",
                        "notes": "note",
                    }[category]
                    run["handles"] = iter(
                        getattr(self.db, "iter_%s_handles" % singular)()
                    )
                try:
                    handle = next(run["handles"])
                except StopIteration:
                    self.release_discovery_iterator(run)
                    run["index"] += 1
                    operations += 1
                    continue
                category = run["category"]
                record = self.tables[category]["get_func"](handle)
                if record is None:
                    raise HandleError(
                        _("A record disappeared during unused-object discovery.")
                    )
                if category != "notes" or not self.protected_note(record):
                    backlinks = iter(self.db.find_backlink_handles(handle))
                    try:
                        unused = next(backlinks, None) is None
                    finally:
                        close = getattr(backlinks, "close", None)
                        if callable(close):
                            close()
                    if unused:
                        run["model"].append(
                            self.unused_record_row(category, handle, record)
                        )
                run["examined"] += 1
                operations += 1
                progress.step()
                # step() dispatches events: cancellation, close and saved changes
                # must be reconsidered before the next backend read or publish.
                if self._scan_run is not run or generation != self._scan_generation:
                    return False
            return True
        except Exception as error:
            LOG.exception("Unused-object discovery stopped")
            self.finish_discovery(problem=str(error) or type(error).__name__)
            return False
        finally:
            self._scan_in_callback = False

    @staticmethod
    def release_discovery_iterator(run: dict[str, Any]) -> None:
        """Release a backend iterator on pass completion, cancellation and close."""
        iterator = run.get("handles")
        run["handles"] = None
        close = getattr(iterator, "close", None)
        if callable(close):
            close()

    def unused_record_row(self, category: str, handle: str, record: Any) -> list[Any]:
        """Keep the existing native summaries and initially unmarked review rows."""
        if category == "events":
            text = record.get_description()
            if not text:
                text = str(record.get_type())
                date = _dd.display(record.get_date_object())
                if date:
                    text += "; %s" % date
                if record.get_place_handle():
                    text += "; %s" % _pd.display_event(self.db, record)
        elif category == "notes":
            text = record.get_preview()
        elif category == "places":
            text = record.get_name().get_value()
        else:
            method = {
                "sources": "get_title",
                "citations": "get_page",
                "media": "get_description",
                "repos": "get_name",
            }[category]
            text = getattr(record, method)()
        return [False, record.get_gramps_id(), str(text), category, handle]

    def finish_discovery(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish one complete model or retain the previous model and its marks."""
        run = self._scan_run
        if run is None:
            return
        if not problem and not cancelled:
            problem = self.discovery_problem(run)
        self._scan_run = None
        self._scan_generation += 1
        source, self._scan_source = self._scan_source, 0
        if source and not self._scan_in_callback:
            GLib.source_remove(source)
        try:
            self.release_discovery_iterator(run)
        except Exception as error:
            problem = problem or str(error) or type(error).__name__
            LOG.exception("Could not release unused-object discovery iterator")
        progress, self._scan_progress = self._scan_progress, None
        if progress is not None:
            progress.close()
        if self._scan_busy:
            self._scan_busy = False
            self.uistate.set_busy_cursor(False)
        if self._scan_closed:
            return
        if (
            not problem
            and not cancelled
            and (
                not self.dbstate.is_open()
                or self.dbstate.db is not run["tree"]
                or self.db is not run["database"]
                or run["revision"] != self._record_revision
                or run["invalidated"]
            )
        ):
            problem = _(
                "The original tree or saved records changed before the completed review could open."
            )
        if problem or cancelled:
            self.set_discovery_controls(True)
            self.status_label.set_text(
                _("Find cancelled. Previous complete results and marks are retained.")
                if cancelled
                else _(
                    "Find stopped. Previous complete results and marks are retained. %s"
                )
                % problem
            )
            return
        sort_column, sort_order = self.sort_model.get_sort_column_id()
        previous_model, previous_node = self.selection.get_selected()
        previous_key = (
            (
                previous_model.get_value(previous_node, self.OBJ_TYPE_COL),
                previous_model.get_value(previous_node, self.OBJ_HANDLE_COL),
            )
            if previous_node is not None
            else None
        )
        staged = run["model"]
        try:
            replacement = Gtk.TreeModelSort.new_with_model(staged)
            if sort_column is not None:
                replacement.set_sort_column_id(sort_column, sort_order)
        except Exception as error:
            LOG.exception("Completed unused-object discovery could not be presented")
            self.set_discovery_controls(True)
            self.status_label.set_text(
                _(
                    "The complete result could not be displayed. Previous results and marks are retained. %s"
                )
                % (str(error) or type(error).__name__)
            )
            return
        self.warn_tree.set_model(replacement)
        self.real_model, self.sort_model = staged, replacement
        self._results_revision = run["revision"]
        if previous_key is not None:
            for row in replacement:
                if (row[self.OBJ_TYPE_COL], row[self.OBJ_HANDLE_COL]) == previous_key:
                    self.selection.select_iter(row.iter)
                    break
        self.set_discovery_controls(True)
        message = ngettext(
            "%d unused object found.",
            "%d unused objects found.",
            len(staged),
        ) % len(staged)
        try:
            self.options.handler.save_options()
        except Exception:
            LOG.exception(
                "Completed unused-object discovery options could not be saved"
            )
            message += " " + _("The selected defaults could not be saved.")
        self.status_label.set_text(message)

    def set_discovery_controls(self, ready: bool) -> None:
        """Prevent overlapping scans, review edits and deletion while reading."""
        current = (
            not self._scan_closed
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
        )
        for widget in (
            self.events_box,
            self.sources_box,
            self.citations_box,
            self.places_box,
            self.media_box,
            self.repos_box,
            self.notes_box,
            self.find_button,
        ):
            widget.set_sensitive(ready and current)
        for widget in self.sensitive_list:
            widget.set_sensitive(
                ready and current and self._results_revision is not None
            )
        self.remove_button.set_sensitive(
            ready
            and current
            and not self.db.readonly
            and self._results_revision == self._record_revision
        )

    def cb_discovery_record_changed(self, *args: Any) -> None:
        """Retire backlink-dependent snapshots whenever native saved data changes."""
        self._record_revision += 1
        if self._scan_run is None and not self._scan_closed:
            self.set_discovery_controls(True)
            if self._results_revision is not None:
                self.status_label.set_text(
                    _("Saved records changed. Run Find again before deletion.")
                )

    def cb_discovery_tree_changed(self, *args: Any) -> None:
        """Clear private identities and prevent late publication into another tree."""
        self._results_revision = None
        self.real_model.clear()
        run = self._scan_run
        if run is not None:
            run["invalidated"] = _("The family tree closed or was replaced.")
            if not self._scan_in_callback:
                self.finish_discovery(problem=run["invalidated"])
        self.set_discovery_controls(self._scan_run is None)

    def connect_discovery_signals(self) -> None:
        """Observe every native backlink owner without loading or mutating records."""
        for signal in ("no-database", "database-changed"):
            self._scan_state_handlers.append(
                self.dbstate.connect(signal, self.cb_discovery_tree_changed)
            )
        signals = getattr(self.db, "__signals__", {})
        for kind in (
            "person",
            "family",
            "event",
            "place",
            "source",
            "citation",
            "repository",
            "media",
            "note",
            "tag",
            "dnatest",
            "dnamatch",
        ):
            for operation in ("add", "update", "delete", "rebuild"):
                signal = "%s-%s" % (kind, operation)
                if signal in signals:
                    self._scan_db_handlers.append(
                        self.db.connect(signal, self.cb_discovery_record_changed)
                    )

    def clean_up(self) -> None:
        """Retire idle work, release native iterators and disconnect tree observers."""
        self._scan_closed = True
        self.finish_discovery(cancelled=True)
        for handler in self._scan_db_handlers:
            self.db.disconnect(handler)
        self._scan_db_handlers.clear()
        for handler in self._scan_state_handlers:
            self.dbstate.disconnect(handler)
        self._scan_state_handlers.clear()
        ManagedWindow.clean_up(self)

    def do_remove(self, obj):
        """Recheck the marked snapshot and publish UI changes after commit."""
        if self._scan_run is not None:
            self.status_label.set_text(
                _("Finish or cancel Find before deleting objects.")
            )
            return
        if self._results_revision != self._record_revision:
            self.status_label.set_text(
                _("Saved records changed. Run Find again before deletion.")
            )
            return
        if self.dbstate.db is not self.db:
            self.status_label.set_text(
                _(
                    "The active family tree changed. Nothing was deleted; run Find again."
                )
            )
            return
        if self.db.readonly:
            self.status_label.set_text(
                _("This family tree is now read-only. Nothing was deleted.")
            )
            return

        candidates = []
        stale = []
        for row_num in range(len(self.real_model)):
            row = self.real_model[(row_num,)]
            if not row[RemoveUnused.MARK_COL]:
                continue

            the_type = row[RemoveUnused.OBJ_TYPE_COL]
            handle = row[RemoveUnused.OBJ_HANDLE_COL]
            try:
                record = self.tables[the_type]["get_func"](handle)
            except HandleError:
                record = None
            if record is None:
                stale.append((the_type, row[RemoveUnused.OBJ_ID_COL]))
                continue
            protected_note = the_type == "notes" and self.protected_note(record)
            if protected_note or any(self.db.find_backlink_handles(handle)):
                stale.append((the_type, row[RemoveUnused.OBJ_ID_COL]))
                continue
            candidates.append((row_num, the_type, handle))

        if stale:
            descriptions = ", ".join(
                "%s (%s)" % (gramps_id, the_type) for the_type, gramps_id in stale
            )
            self.status_label.set_text(
                _(
                    "These marked results changed or are no longer unused: %s. "
                    "Nothing was deleted. Run Find again to review the current tree."
                )
                % descriptions
            )
            return
        if not candidates:
            self.status_label.set_text(_("Mark one or more results before deleting."))
            return

        transaction = DbTxn(_("Remove unused objects"), self.db, batch=False)
        outcome = "begin_failed"
        error = None
        try:
            self.db.disable_signals()
        except Exception as signal_error:
            details = str(signal_error).strip() or type(signal_error).__name__
            self.status_label.set_text(
                _(
                    "The deletion could not start because database notifications "
                    "could not be paused. Nothing was removed. Error: %s: %s"
                )
                % (type(signal_error).__name__, details)
            )
            return

        signals_disabled = True
        signal_restore_error = None
        try:
            try:
                self.db.transaction_begin(transaction)
            except Exception as begin_error:
                error = begin_error
                outcome = "begin_failed"
            else:
                try:
                    for _row_num, the_type, handle in candidates:
                        self.tables[the_type]["remove"](handle, transaction)
                except Exception as remove_error:
                    error = remove_error
                    try:
                        self.db.transaction_abort(transaction)
                    except Exception as abort_error:
                        error = abort_error
                        outcome = "abort_uncertain"
                    else:
                        outcome = "aborted"
                else:
                    try:
                        self.db.transaction_commit(transaction)
                    except Exception as commit_error:
                        error = commit_error
                        outcome = "commit_uncertain"
                    else:
                        outcome = "committed"
        finally:
            if signals_disabled:
                try:
                    self.db.enable_signals()
                except Exception as signal_error:
                    signal_restore_error = signal_error
                    if outcome == "committed":
                        error = signal_error
                        outcome = "committed_signal_error"

        if outcome not in ("committed", "committed_signal_error"):
            details = str(error).strip() or type(error).__name__
            if signal_restore_error is not None:
                signal_details = (
                    str(signal_restore_error).strip()
                    or type(signal_restore_error).__name__
                )
                details += _("; notification restoration failed: %s") % signal_details
            if outcome == "aborted":
                message = _(
                    "Deletion was rolled back. The review results and marks are "
                    "unchanged. Error: %s: %s"
                ) % (type(error).__name__, details)
            elif outcome in ("commit_uncertain", "abort_uncertain", "signal_error"):
                message = _(
                    "The deletion result could not be confirmed. Do not retry "
                    "until you refresh the tree and run Find again. Error: %s: %s"
                ) % (type(error).__name__, details)
            else:
                message = _(
                    "The deletion could not start. Nothing was removed. Error: %s: %s"
                ) % (type(error).__name__, details)
            LOG.error("Remove unused objects failed: %s", message)
            self.status_label.set_text(message)
            return

        try:
            for row_num, _the_type, _handle in sorted(candidates, reverse=True):
                row = self.real_model[(row_num,)]
                self.real_model.remove(row.iter)
            self.db.request_rebuild()
            self._results_revision = self._record_revision
            self.set_discovery_controls(True)
        except Exception as refresh_error:
            details = str(refresh_error).strip() or type(refresh_error).__name__
            LOG.exception(
                "Unused objects were deleted but the review could not refresh"
            )
            self.status_label.set_text(
                _(
                    "The marked objects were deleted, but the review could not "
                    "refresh. Run Find again. Error: %s: %s"
                )
                % (type(refresh_error).__name__, details)
            )
            return

        if outcome == "committed_signal_error":
            details = str(error).strip() or type(error).__name__
            self.status_label.set_text(
                _(
                    "The marked objects were deleted, but database notifications "
                    "could not be restored. Refresh the tree before continuing. "
                    "Error: %s: %s"
                )
                % (type(error).__name__, details)
            )
        else:
            self.status_label.set_text(
                ngettext(
                    "%d marked object deleted.",
                    "%d marked objects deleted.",
                    len(candidates),
                )
                % len(candidates)
            )

    def selection_toggled(self, cell, path_string):
        sort_path = tuple(map(int, path_string.split(":")))
        real_path = self.sort_model.convert_path_to_child_path(Gtk.TreePath(sort_path))
        row = self.real_model[real_path]
        row[RemoveUnused.MARK_COL] = not row[RemoveUnused.MARK_COL]
        self.real_model.row_changed(real_path, row.iter)

    def mark_clicked(self, mark_button):
        for row_num in range(len(self.real_model)):
            path = (row_num,)
            row = self.real_model[path]
            row[RemoveUnused.MARK_COL] = True

    def unmark_clicked(self, unmark_button):
        for row_num in range(len(self.real_model)):
            path = (row_num,)
            row = self.real_model[path]
            row[RemoveUnused.MARK_COL] = False

    def invert_clicked(self, invert_button):
        for row_num in range(len(self.real_model)):
            path = (row_num,)
            row = self.real_model[path]
            row[RemoveUnused.MARK_COL] = not row[RemoveUnused.MARK_COL]

    def double_click(self, obj, event):
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            model, node = self.selection.get_selected()
            if not node:
                return
            sort_path = self.sort_model.get_path(node)
            real_path = self.sort_model.convert_path_to_child_path(sort_path)
            row = self.real_model[real_path]
            the_type = row[RemoveUnused.OBJ_TYPE_COL]
            handle = row[RemoveUnused.OBJ_HANDLE_COL]
            self.call_editor(the_type, handle)

    def call_editor(self, the_type, handle):
        import gramps.gui.editors

        obj = self.tables[the_type]["get_func"](handle)
        editor = getattr(gramps.gui.editors, self.tables[the_type]["editor"])
        try:
            editor(self.dbstate, self.uistate, [], obj)
        except WindowActiveError:
            pass

    def get_image(self, column, cell, model, iter, user_data=None):
        the_type = model.get_value(iter, RemoveUnused.OBJ_TYPE_COL)
        the_icon = self.tables[the_type]["icon"]
        cell.set_property("icon-name", the_icon)

    def add_results(self, results):
        the_type, handle, data = results
        gramps_id = data.gramps_id

        # if we have a function that will return to us some type
        # of text summary, then we should use it; otherwise we'll
        # use the generic field index provided in the tables above
        if self.tables[the_type]["get_text"]:
            text = self.tables[the_type]["get_text"](the_type, handle, data)
        else:
            # grab the text field index we know about, and hope
            # it represents something useful to the user
            name_ix = self.tables[the_type]["name_ix"]
            text = data[name_ix]

        # insert a new row into the table
        self.real_model.append(row=[False, gramps_id, text, the_type, handle])

    def get_event_text(self, the_type, handle, data):
        """
        Come up with a short line of text that we can use as
        a summary to represent this event.
        """

        # get the event:
        event = self.tables[the_type]["get_func"](handle)

        # first check to see if the event has a descriptive name
        text = event.get_description()  # (this is rarely set for events)

        # if we don't have a description...
        if text == "":
            # ... then we merge together several fields

            # get the event type (marriage, birth, death, etc.)
            text = str(event.get_type())

            # see if there is a date
            date = _dd.display(event.get_date_object())
            if date != "":
                text += "; %s" % date

            # see if there is a place
            if event.get_place_handle():
                text += "; %s" % _pd.display_event(self.db, event)

        return text

    def get_note_text(self, the_type, handle, data):
        """
        We need just the first few words of a note as a summary.
        """
        # get the note object
        note = self.tables[the_type]["get_func"](handle)

        # get the note text; this ignores (discards) formatting
        return note.get_preview()

    def get_place_text(self, the_type, handle, data):
        """
        We need just the place name.
        """
        # get the place object
        place = self.tables[the_type]["get_func"](handle)

        # get the name
        text = place.get_name().get_value()

        return text


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class CheckOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)

        # Options specific for this report
        self.options_dict = {
            "events": 1,
            "sources": 1,
            "citations": 1,
            "places": 1,
            "media": 1,
            "repos": 1,
            "notes": 1,
        }
        self.options_help = {
            "events": (
                "=0/1",
                "Whether to use check for unused events",
                ["Do not check events", "Check events"],
                True,
            ),
            "sources": (
                "=0/1",
                "Whether to use check for unused sources",
                ["Do not check sources", "Check sources"],
                True,
            ),
            "citations": (
                "=0/1",
                "Whether to use check for unused citations",
                ["Do not check citations", "Check citations"],
                True,
            ),
            "places": (
                "=0/1",
                "Whether to use check for unused places",
                ["Do not check places", "Check places"],
                True,
            ),
            "media": (
                "=0/1",
                "Whether to use check for unused media",
                ["Do not check media", "Check media"],
                True,
            ),
            "repos": (
                "=0/1",
                "Whether to use check for unused repositories",
                ["Do not check repositories", "Check repositories"],
                True,
            ),
            "notes": (
                "=0/1",
                "Whether to use check for unused notes",
                ["Do not check notes", "Check notes"],
                True,
            ),
        }
