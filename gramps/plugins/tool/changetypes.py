#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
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

"""Database Processing/Rename Event Types"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import logging
import hashlib
import pickle
from time import monotonic
from collections.abc import Iterator
from typing import Any

# -------------------------------------------------------------------------
#
# GNOME modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject, GLib

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext  # else "nearby" comments are ignored
from gramps.gui.utils import ProgressMeter
from gramps.gui.managedwindow import ManagedWindow
from gramps.gen.lib import EventType
from gramps.gen.db import DbTxn
from gramps.gui.plug import tool
from gramps.gui.glade import Glade
from gramps.gui.editors import EditEvent
from gramps.gen.errors import WindowActiveError, HandleError
from gramps.gen.datehandler import get_date
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.types import EventHandle

LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# ChangeTypes class
#
# -------------------------------------------------------------------------
class ChangeTypes(tool.BatchTool, ManagedWindow):
    """Review exact shared Event changes before the original native batch write."""

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Retain the native batch-warning contract, stored type options and CLI route."""
        self.user = user
        self.dbstate = dbstate
        tool.BatchTool.__init__(self, dbstate, user, options_class, name)
        if self.fail:
            return
        self._closed = False
        self._retired = False
        self._writing = False
        self._revision = 0
        self._generation = 0
        self._source = 0
        self._in_batch = False
        self._reading = False
        self._pending: list[Any] = []
        self._handlers: list[tuple[Any, int]] = []
        self._run: dict[str, Any] | None = None
        self._review: dict[str, Any] | None = None
        self.progress: ProgressMeter | None = None
        if user.uistate:
            self.title = _("Change Event Types")
            ManagedWindow.__init__(self, user.uistate, [], self.__class__)
            self.init_gui()
        else:
            self.run_tool()

    def init_gui(self) -> None:
        """Keep original type controls and add an exact read/review/apply workflow."""
        self.glade = Glade()
        self.auto1 = self.glade.get_object("original")
        self.auto2 = self.glade.get_object("new")
        etype = EventType()
        event_names = sorted(
            etype.get_standard_names() + self.db.get_event_types(), key=glocale.sort_key
        )
        self.fill_combo(self.auto1, event_names)
        self.fill_combo(self.auto2, event_names)
        etype.set_from_xml_str(self.options.handler.options_dict["fromtype"])
        self.auto1.get_child().set_text(str(etype))
        etype.set_from_xml_str(self.options.handler.options_dict["totype"])
        self.auto2.get_child().set_text(str(etype))
        self.set_window(self.glade.toplevel, self.glade.get_object("title"), self.title)
        self.setup_configs("interface.changetypes", 780, 580)
        self.glade.connect_signals(
            {
                "on_close_clicked": self.close,
                "on_apply_clicked": self.on_apply_clicked,
                "on_delete_event": self.close,
            }
        )
        self.apply_button = self.glade.get_object("button3")
        self.apply_button.set_label(_("Apply reviewed change"))
        self.apply_button.set_sensitive(False)
        content = self.window.get_content_area()
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "Preview the exact shared Events before Apply. This original batch tool clears Undo history; it does not create an undoable change."
            )
        )
        content.pack_start(self.status, False, False, 8)
        self.preview_button = Gtk.Button(label=_("Preview affected Events"))
        self.preview_button.connect("clicked", self.cb_preview)
        content.pack_start(self.preview_button, False, False, 0)
        self.model = Gtk.ListStore(*([str] * 7))
        self.tree = Gtk.TreeView(model=self.model)
        for label, number in (
            (_("ID"), 0),
            (_("Description"), 1),
            (_("Date"), 2),
            (_("Place"), 3),
            (_("Original type"), 4),
            (_("New type"), 5),
        ):
            column = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=number)
            column.set_sort_column_id(number)
            column.set_resizable(True)
            self.tree.append_column(column)
        self.tree.get_selection().connect("changed", self.cb_selected_event)
        self.tree.connect("row-activated", self.cb_event_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(170)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        content.pack_start(scroll, True, True, 0)
        self.detail = Gtk.Label(xalign=0)
        self.detail.set_line_wrap(True)
        self.detail.set_selectable(True)
        content.pack_start(self.detail, False, False, 0)
        self.open_button = Gtk.Button(label=_("Open selected Event"))
        self.open_button.connect("clicked", self.cb_open_event)
        content.pack_start(self.open_button, False, False, 0)
        for entry in (self.auto1.get_child(), self.auto2.get_child()):
            entry.connect("changed", self.cb_options_changed)
        for source, signals, callback in (
            (self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed),
            (self.uistate, ("placeformat-changed",), self.cb_saved_records),
            (
                self.db,
                tuple(
                    "%s-%s" % (category, action)
                    for category in ("event", "place")
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_saved_records,
            ),
        ):
            for signal in signals:
                key = source.connect(signal, callback)
                if key is not None:
                    self._handlers.append((source, key))
        self.update_actions()
        self.show()

    def build_menu_names(self, obj: Any) -> tuple[str, None]:
        """Retain the native tool menu entry."""
        return (self.title, None)

    def same_tree(self) -> bool:
        """Require the original open database and tool lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def type_choices(self) -> tuple[str, str]:
        """Use the original localised-to-XML type conversion, including custom/blank types."""
        original, replacement = EventType(), EventType()
        original.set(self.auto1.get_child().get_text())
        replacement.set(self.auto2.get_child().get_text())
        return (original.xml_str(), replacement.xml_str())

    @staticmethod
    def event_signature(event: Any) -> bytes:
        """Capture the complete saved Event without retaining another mutable record."""
        return hashlib.sha256(pickle.dumps(event.serialize(), protocol=4)).digest()

    def current_review(self) -> bool:
        """Require unchanged records and exactly the reviewed native stored type choices."""
        return bool(
            self.same_tree()
            and self._review is not None
            and self._review["revision"] == self._revision
            and self._review["choices"] == self.type_choices()
        )

    def update_actions(self) -> None:
        """Separate retained inspection, replacement reads and the original batch action."""
        if self._closed:
            return
        ready = self.current_review() and self._run is None and not self._writing
        self.apply_button.set_sensitive(ready and not self.db.readonly)
        self.preview_button.set_sensitive(
            self.same_tree() and self._run is None and not self._writing
        )
        _model, node = self.tree.get_selection().get_selected()
        self.open_button.set_sensitive(
            self.same_tree() and node is not None and not self._writing
        )

    def cb_preview(self, button: Gtk.Button) -> None:
        """Prepare a detached exact affected-Event review."""
        self.start_read("review")

    def on_apply_clicked(self, obj: Any) -> None:
        """Freshly compare every affected Event before entering the original batch write."""
        if self.current_review() and not self.db.readonly:
            self.start_read("compare")

    def start_read(self, mode: str) -> None:
        """Capture type choices and one saved revision before a bounded native read."""
        if not self.same_tree() or self._run is not None or self._writing:
            return
        if self.uistate.busy:
            self.status.set_text(
                _("Wait for the current operation before reading Events.")
            )
            return
        self._generation += 1
        run = {
            "mode": mode,
            "generation": self._generation,
            "revision": self._revision,
            "choices": self.type_choices(),
            "matches": [],
            "model": Gtk.ListStore(*([str] * 7)),
            "cancelled": False,
        }
        run["iterator"] = self.read_events(run)
        self._run = run
        self.update_actions()
        self.status.set_text(
            _(
                "Reading affected Events. Previous complete rows remain inspectable; no record has been changed."
            )
        )
        try:
            progress = ProgressMeter(
                self.title,
                _("Reading shared Events"),
                parent=self.window,
                can_cancel=True,
                cancel_callback=self.cb_cancel,
            )
            if self._run is not run or not self.same_tree():
                progress.close()
                return
            self.progress = progress
            progress.set_pass(
                _("Reading native Event records"), self.db.get_number_of_events()
            )
            if self._run is run:
                self._source = GLib.idle_add(self.cb_read_batch, run["generation"])
        except Exception:
            LOG.warning("Could not start native Event-type review")
            self.finish_read(_("The Event read could not start."))

    def read_events(self, run: dict[str, Any]) -> Iterator[None]:
        """Read all matches with their complete signatures and literal review values."""
        replacement = EventType()
        replacement.set_from_xml_str(run["choices"][1])
        for handle in self.db.iter_event_handles():
            event = self.db.get_event_from_handle(handle)
            if event is None:
                raise HandleError(_("An Event is no longer available."))
            if event.get_type().xml_str() == run["choices"][0]:
                run["matches"].append((handle, self.event_signature(event)))
                place = (
                    self.db.get_place_from_handle(event.get_place_handle())
                    if event.get_place_handle()
                    else None
                )
                run["model"].append(
                    [
                        event.gramps_id,
                        event.get_description(),
                        get_date(event),
                        (
                            place_displayer.display(self.db, place)
                            if place is not None
                            else ""
                        ),
                        str(event.get_type()),
                        str(replacement),
                        handle,
                    ]
                )
            yield None

    def cb_cancel(self, *args: Any) -> bool:
        """Cancel only native reads, before any batch write begins."""
        if self._run is not None:
            self._run["cancelled"] = True
        if self.progress is not None:
            self.progress.handle_cancel(*args)
        return True

    def read_problem(self, run: dict[str, Any]) -> str:
        """Require one original tree, saved revision and exact stored type pair."""
        if not self.same_tree() or run["generation"] != self._generation:
            return _("The original tree closed or changed.")
        if run["revision"] != self._revision or run["choices"] != self.type_choices():
            return _(
                "Saved Events, Place display or type choices changed. Preview again."
            )
        return ""

    def cb_read_batch(self, generation: int) -> bool:
        """Prepare a bounded read slice without exposing incomplete affected rows."""
        run = self._run
        if run is None or generation != run["generation"] or self._closed:
            return False
        if self._in_batch:
            return True
        self._in_batch = True
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                problem = self.read_problem(run)
                if problem or run["cancelled"]:
                    self.finish_read(problem, run["cancelled"])
                    return False
                try:
                    self._reading = True
                    try:
                        next(run["iterator"])
                    finally:
                        self._reading = False
                        pending, self._pending = self._pending, []
                        for iterator in pending:
                            iterator.close()
                except StopIteration:
                    self.finish_read()
                    return False
                if self._run is not run or self._closed or self.progress is None:
                    return False
                self.progress.step()
                if self._run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            return self._run is run
        except Exception:
            LOG.warning("Native Event-type review could not finish")
            self.finish_read(
                _("An Event read failed. Previous complete rows remain inspectable.")
            )
            return False
        finally:
            self._in_batch = False

    def finish_read(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish one complete review or enter the original write after a fresh comparison."""
        run, self._run = self._run, None
        source, self._source = self._source, 0
        if source:
            GLib.source_remove(source)
        progress, self.progress = self.progress, None
        if progress is not None:
            progress.close()
        if run is not None:
            if self._reading:
                self._pending.append(run["iterator"])
            else:
                run["iterator"].close()
        if self._closed:
            return
        self.update_actions()
        if run is None:
            return
        problem = problem or self.read_problem(run)
        if problem or cancelled:
            self._review = None
            self.status.set_text(
                _(
                    "Read cancelled. Previous rows remain inspectable; Preview again before Apply."
                )
                if cancelled
                else problem
            )
            self.update_actions()
            return
        if run["mode"] == "compare":
            review = self._review
            if (
                review is None
                or not self.current_review()
                or run["matches"] != review["matches"]
            ):
                self._review = None
                self.status.set_text(
                    _(
                        "The exact affected Event inventory changed. Preview again before Apply."
                    )
                )
                self.update_actions()
                return
            self.apply_review(review)
            return
        _model, node = self.tree.get_selection().get_selected()
        selected = self.model[node][6] if node is not None else None
        sort_id, order = self.model.get_sort_column_id()
        self.model = run["model"]
        self.model.set_sort_column_id(
            (
                sort_id
                if sort_id is not None
                else Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID
            ),
            order,
        )
        self._review = {
            "revision": run["revision"],
            "choices": run["choices"],
            "matches": run["matches"],
        }
        self.tree.set_model(self.model)
        for row in self.model:
            if row[6] == selected:
                self.tree.get_selection().select_iter(row.iter)
                break
        message = _(
            "Complete review: %(count)d shared Events; saved-record revision %(revision)d. Applying changes their shared type wherever they are referenced; reference roles, privacy and evidence remain owned by their original references."
        ) % {"count": len(run["matches"]), "revision": run["revision"]}
        if not run["matches"]:
            message += "\n" + _(
                "No Events match this exact stored type. Apply still runs the original non-undoable batch and clears Undo history, even without modifying a record."
            )
        elif run["choices"][0] == run["choices"][1]:
            message += "\n" + _(
                "The original and new stored types are identical. Apply still saves every matching Event through the original non-undoable batch and clears Undo history."
            )
        else:
            message += "\n" + _(
                "Apply clears Undo history. Preview again after any saved change or type-choice change."
            )
        self.status.set_text(message)
        self.cb_selected_event(self.tree.get_selection())
        self.update_actions()

    def apply_review(self, review: dict[str, Any]) -> None:
        """Run one original non-undoable batch without dispatching GTK during writes."""
        if (
            not self.current_review()
            or not self.same_tree()
            or self.db.readonly
            or self.uistate.busy
        ):
            return
        (
            self.options.handler.options_dict["fromtype"],
            self.options.handler.options_dict["totype"],
        ) = review["choices"]
        self._writing = True
        self.update_actions()
        saved = False
        self._refresh_problem = ""
        message = ""
        try:
            _modified, message = self.run_tool(self.window, review)
            saved = True
        except Exception:
            LOG.warning("Native Event-type batch did not finish cleanly")
            self.status.set_text(
                _(
                    "The native batch did not finish cleanly. Inspect the saved Events before another attempt; Preview again."
                )
            )
        finally:
            self._writing = False
            self._review = None
            self.update_actions()
        if saved:
            if not self.same_tree():
                return
            outcome = (
                message
                + "\n"
                + _(
                    "Preview again before another batch; native batch Undo remains unavailable."
                )
            )
            if self._refresh_problem:
                outcome += "\n" + self._refresh_problem
            try:
                self.options.handler.save_options()
            except Exception:
                LOG.warning("Event types saved but tool options could not persist")
                outcome += "\n" + _(
                    "The tool choices could not be saved. The batch has already finished; do not repeat Apply to save settings."
                )
            if self.same_tree():
                self.status.set_text(outcome)

    def run_tool(
        self, parent_window: Any = None, review: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        """Retain native XML matching, batch commits and CLI progress/information."""
        fromtype = self.options.handler.options_dict["fromtype"]
        totype = self.options.handler.options_dict["totype"]
        modified = 0
        signals_disabled = False
        try:
            with DbTxn(_("Change types"), self.db, batch=True) as self.trans:
                self.db.disable_signals()
                signals_disabled = True
                if review is None:
                    with self.user.progress(
                        _("Analyzing Events"), "", self.db.get_number_of_events()
                    ) as step:
                        for handle in self.db.get_event_handles():
                            event = self.db.get_event_from_handle(handle)
                            if event.get_type().xml_str() == fromtype:
                                event.type.set_from_xml_str(totype)
                                self.db.commit_event(event, self.trans)
                                modified += 1
                                step()
                else:
                    for handle, signature in review["matches"]:
                        event = self.db.get_event_from_handle(handle)
                        if (
                            event is None
                            or self.event_signature(event) != signature
                            or event.get_type().xml_str() != fromtype
                        ):
                            raise HandleError(
                                _("An affected Event changed before the batch write.")
                            )
                        event.type.set_from_xml_str(totype)
                        self.db.commit_event(event, self.trans)
                        modified += 1
        finally:
            if signals_disabled:
                self.db.enable_signals()
        try:
            self.db.request_rebuild()
        except Exception:
            if review is None:
                raise
            LOG.warning("Event types saved but the native display could not rebuild")
            self._refresh_problem = _(
                "The batch was saved, but the display could not refresh. Reopen the view; do not repeat Apply."
            )
        msg = (
            _("No event record was modified.")
            if modified == 0
            else ngettext(
                "{number_of} event record was modified.",
                "{number_of} event records were modified.",
                modified,
            ).format(number_of=modified)
        )
        if review is None:
            self.user.info(_("Change types"), msg, parent=parent_window)
        return (bool(modified), msg)

    def cb_selected_event(self, selection: Gtk.TreeSelection) -> None:
        """Expose all literal selected Event values without hiding continuation text."""
        model, node = selection.get_selected()
        self.detail.set_text(
            _(
                "%(description)s [%(id)s]\n%(date)s\n%(place)s\n%(original)s → %(replacement)s"
            )
            % {
                "description": model[node][1],
                "id": model[node][0],
                "date": model[node][2],
                "place": model[node][3],
                "original": model[node][4],
                "replacement": model[node][5],
            }
            if node is not None
            else ""
        )
        self.update_actions()

    def open_event(self, handle: EventHandle) -> None:
        """Read and open the exact Event without inferring identity from its public ID."""
        if not self.same_tree() or self._writing:
            return
        try:
            event = self.db.get_event_from_handle(handle)
            if event is None:
                self.status.set_text(
                    _("This Event is no longer available. Preview again.")
                )
                return
            EditEvent(self.dbstate, self.uistate, self.track, event)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open the affected Event")
            self.status.set_text(
                _(
                    "The exact Event could not be opened. Previous rows remain inspectable."
                )
            )

    def cb_open_event(self, button: Gtk.Button) -> None:
        """Open the exact currently selected review Event."""
        model, node = self.tree.get_selection().get_selected()
        if node is not None:
            self.open_event(model[node][6])

    def cb_event_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the exact activated row."""
        if tree.get_model() is self.model:
            self.open_event(self.model[path][6])

    def cb_options_changed(self, entry: Gtk.Entry) -> None:
        """Retire Apply while retaining the previous literal review."""
        self.status.set_text(
            _(
                "Type choices changed. Previous rows remain inspectable; Preview again before Apply."
            )
        )
        self.update_actions()

    def cb_saved_records(self, *args: Any) -> None:
        """Retire read/apply context after saved Event or Place/display changes."""
        self._revision += 1
        if not self._closed and not self._retired and not self._writing:
            self.status.set_text(
                _("Saved Events or Place display changed. Preview again before Apply.")
            )
            self.update_actions()

    def cb_tree_changed(self, *args: Any) -> None:
        """Erase private plans and prevent reads/writes in a replacement tree."""
        self._retired = True
        self._review = None
        self.model.clear()
        self.detail.set_text("")
        if self._run is not None:
            self._run["cancelled"] = True
        if not self._in_batch:
            self.finish_read()
        self.auto1.set_sensitive(False)
        self.auto2.set_sensitive(False)
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )
        self.update_actions()

    def clean_up(self) -> None:
        """Release pending readers, original-tree observers and private review plans."""
        self._closed = True
        self.finish_read(cancelled=True)
        for source, key in self._handlers:
            source.disconnect(key)
        self._handlers.clear()
        self._review = None
        self.model.clear()
        self.detail.set_text("")
        ManagedWindow.clean_up(self)

    def fill_combo(self, combo: Gtk.ComboBox, data_list: list[str]) -> None:
        """Retain the original localised completion and custom type entry behaviour."""
        store = Gtk.ListStore(GObject.TYPE_STRING)
        for data in data_list:
            if data:
                store.append([data])
        combo.set_popup_fixed_width(False)
        combo.set_wrap_width(4)
        combo.set_model(store)
        combo.set_entry_text_column(0)
        completion = Gtk.EntryCompletion()
        completion.set_model(store)
        completion.set_minimum_key_length(1)
        completion.set_text_column(0)
        combo.get_child().set_completion(completion)


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class ChangeTypesOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)

        # Options specific for this report
        self.options_dict = {
            "fromtype": "",
            "totype": "",
        }
        self.options_help = {
            "fromtype": ("=str", "Type of events to replace", "Event type string"),
            "totype": ("=str", "New type replacing the old one", "Event type string"),
        }
