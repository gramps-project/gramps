#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
#
# This program is free software; you can redistribute it and/or modiy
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

# ------------------------------------------------------------------------
#
# standard python modules
#
# ------------------------------------------------------------------------
import time
from copy import deepcopy
from typing import Any
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
from itertools import chain

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .dialog import QuestionDialog
from .managedwindow import ManagedWindow
from .display import display_help
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.db import KEY_TO_CLASS_MAP, REFERENCE_KEY, TXNADD, TXNUPD, TXNDEL

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Keybindings" % URL_MANUAL_PAGE
WIKI_HELP_SEC = "11"
READ_RESPONSE = 101


# -------------------------------------------------------------------------
#
# UndoHistory class
#
# -------------------------------------------------------------------------
class UndoHistory(ManagedWindow):
    """
    The UndoHistory provides a list view with all the editing
    steps available for undo/redo. Selecting a line in the list
    will revert/advance to the appropriate step in editing history.
    """

    def __init__(self, dbstate, uistate):
        self.title = _("Undo History")
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.db = dbstate.db
        self.undodb = self.db.undodb
        self.dbstate = dbstate
        self._database_id = self.db.get_dbid()
        self._history_stamp = None
        self._displayed_undo = ()
        self._displayed_redo = ()
        self._displayed_marker = False
        self._operating = False
        self._retired = False
        self._readers = []
        self._connections = [
            self.dbstate.connect(signal, self.cb_owner_retired)
            for signal in ("database-changed", "no-database")
        ]
        self._history_uncertain = False
        self._last_operation_status = ""

        window = Gtk.Dialog(
            title="", transient_for=uistate.window, destroy_with_parent=True
        )

        self.help_button = window.add_button(_("_Help"), Gtk.ResponseType.HELP)
        self.undo_button = window.add_button(_("_Undo"), Gtk.ResponseType.REJECT)
        self.redo_button = window.add_button(_("_Redo"), Gtk.ResponseType.ACCEPT)
        self.clear_button = window.add_button(
            _("Clear _history"), Gtk.ResponseType.APPLY
        )
        self.close_button = window.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.read_button = window.add_button(_("Read selected change"), READ_RESPONSE)

        self.set_window(window, None, self.title)
        self.setup_configs("interface.undohistory", 500, 200)
        self.window.connect("response", self._response)

        scrolled_window = Gtk.ScrolledWindow()
        scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.tree = Gtk.TreeView()
        self.model = Gtk.ListStore(
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_PYOBJECT,
        )
        self.selection = self.tree.get_selection()

        self.renderer = Gtk.CellRendererText()
        self.tree.set_model(self.model)
        # self.tree.append_column(
        # Gtk.TreeViewColumn(_('Original time'), self.renderer,
        # text=0, foreground=2, background=3))
        # self.tree.append_column(
        # Gtk.TreeViewColumn(_('Action'), self.renderer,
        # text=1, foreground=2, background=3))
        column = Gtk.TreeViewColumn(_("Original time"), self.renderer, text=0)
        column.set_cell_data_func(self.renderer, bug_fix)
        self.tree.append_column(column)
        column = Gtk.TreeViewColumn(_("Action"), self.renderer, text=1)
        column.set_cell_data_func(self.renderer, bug_fix)
        self.tree.append_column(column)

        scrolled_window.add(self.tree)
        self.window.vbox.pack_start(scrolled_window, True, True, 0)

        self.status_label = Gtk.Label(label="")
        self.status_label.set_halign(Gtk.Align.START)
        self.status_label.set_line_wrap(True)
        self.status_label.set_selectable(True)
        self.status_label.set_no_show_all(True)
        self.refresh_button = Gtk.Button(label=_("Refresh history"))
        self.refresh_button.set_no_show_all(True)
        self.refresh_button.connect("clicked", self._refresh_history)
        status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        status_box.pack_start(self.status_label, True, True, 0)
        status_box.pack_start(self.refresh_button, False, False, 0)
        self.window.vbox.pack_start(status_box, False, False, 6)

        self.sel_chng_hndlr = self.selection.connect("changed", self._selection_changed)
        self._build_model()
        self._update_ui()

        self.show()

    def cb_owner_retired(self, *args: Any) -> None:
        """Close old private history after the database or its manager changes."""
        self._retired = True
        if getattr(self, "opened", False):
            self.close()

    def clean_up(self) -> None:
        """Release tree signals, historical records and transaction readers."""
        self._retired = True
        for key in self._connections:
            self.dbstate.disconnect(key)
        self._connections = []
        for reader in tuple(self._readers):
            reader.destroy()
        self._readers = []
        self.selection.handler_disconnect(self.sel_chng_hndlr)
        self.model.clear()
        self._history_stamp = None
        self._displayed_undo = self._displayed_redo = ()

    def has_current_owner(self) -> bool:
        """Bind historical data to the exact open database and undo manager."""
        return (
            not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.get_dbid() == self._database_id
            and self.db.undodb is self.undodb
        )

    @staticmethod
    def transaction_identity(transaction: Any) -> tuple[Any, ...]:
        """Capture exact native transaction identity and its saved journal range."""
        return (
            id(transaction),
            getattr(transaction, "first", None),
            getattr(transaction, "last", None),
            transaction.timestamp,
            transaction.get_description(),
        )

    def queue_stamp(self) -> tuple[Any, ...]:
        """Read both complete ordered queues without consulting current record labels."""
        return (
            self.undodb.undo_history_timestamp,
            tuple(self.transaction_identity(txn) for txn in self.undodb.undoq),
            tuple(self.transaction_identity(txn) for txn in self.undodb.redoq),
        )

    def displayed_queue_current(self) -> bool:
        """Disable stale row-position actions without throwing away the reading."""
        if not self.has_current_owner() or self._history_stamp is None:
            return False
        try:
            return self.queue_stamp() == self._history_stamp
        except Exception:
            return False

    def _selection_changed(self, obj):
        model, node = self.selection.get_selected()
        if node:
            path = self.model.get_path(node).get_indices()
            marker = int(self._displayed_marker)
            boundary = len(self._displayed_undo) + marker
            start = min(path[0], boundary)
            end = max(path[0], boundary)
            self._paint_rows(0, len(self.model) - 1, False)
            self._paint_rows(start, end, True)
        self._update_action_buttons()

    def _selected_action_counts(self):
        """Return counts that the selected Undo or Redo response will dispatch."""
        model, node = self.selection.get_selected()
        if not node:
            return 0, 0
        if not self.displayed_queue_current():
            return 0, 0
        index = self.model.get_path(node).get_indices()[0]
        marker = int(self._displayed_marker)
        boundary = len(self._displayed_undo) + marker
        if index < boundary:
            return min(self.undodb.undo_count, boundary - index), 0
        return 0, min(self.undodb.redo_count, index - boundary + 1)

    def _update_action_buttons(self):
        """Keep enabled labels and sensitivity aligned with response dispatch."""
        undo_count, redo_count = self._selected_action_counts()
        self.undo_button.set_label(self._action_label("Undo", undo_count))
        self.redo_button.set_label(self._action_label("Redo", redo_count))
        can_dispatch, reason = self._can_dispatch_history()
        self.undo_button.set_sensitive(undo_count > 0 and can_dispatch)
        self.redo_button.set_sensitive(redo_count > 0 and can_dispatch)
        self.clear_button.set_sensitive(
            bool(self._displayed_undo or self._displayed_redo) and can_dispatch
        )
        _model, node = self.selection.get_selected()
        self.read_button.set_sensitive(
            bool(
                node
                and self.model.get_value(node, 4) is not None
                and self.has_current_owner()
            )
        )
        if (
            not can_dispatch
            and reason
            and self.has_current_owner()
            and not self._operating
            and not getattr(self.undodb, "history_busy", False)
            and not self._last_operation_status
        ):
            self._set_operation_status(reason, refresh_available=True)

    def _can_dispatch_history(
        self, require_display: bool = True
    ) -> tuple[bool, str | None]:
        """Check that Undo or Redo still targets the captured writable tree."""
        if (
            getattr(self, "_history_uncertain", False)
            or getattr(self.undodb, "history_uncertain", False)
            or getattr(self.db, "_native_history_uncertain_manager", None)
            is self.undodb
        ):
            return False, _(
                "An earlier history operation has an uncertain result. "
                "Inspect the saved tree before continuing; history changes remain blocked for this tree session."
            )
        if self._operating or getattr(self.undodb, "history_busy", False):
            return False, _("Another history change is in progress.")
        if not self.has_current_owner():
            return False, _(
                "This history no longer belongs to the open tree and undo manager."
            )
        if require_display and not self.displayed_queue_current():
            return False, _(
                "The history changed. Refresh its complete reading before choosing an action."
            )
        database = getattr(self, "db", None)
        dbstate = getattr(self, "dbstate", None)
        if dbstate is not None and getattr(dbstate, "db", None) is not database:
            return False, _(
                "The active Family Tree changed. This history window is no longer "
                "connected to the open tree."
            )
        if database is not None and getattr(database, "readonly", False):
            return False, _(
                "This Family Tree is read-only; Undo and Redo are unavailable."
            )
        return True, None

    @staticmethod
    def _count_label(count: int) -> str:
        """Return a translated singular or plural change count."""
        return ngettext("%(count)d change", "%(count)d changes", count) % {
            "count": count
        }

    @staticmethod
    def _format_operation_error(error: Exception) -> str:
        """Keep operation exceptions literal and selectable in the history dialog."""
        details = str(error).strip() or _("No additional details were provided")
        return _("%(type)s: %(details)s") % {
            "type": type(error).__name__,
            "details": details,
        }

    def _set_operation_status(
        self, message: str, refresh_available: bool = False
    ) -> None:
        """Show selectable operation status and optionally expose refresh-only retry."""
        self.status_label.set_text(message)
        self.status_label.show()
        if refresh_available:
            self.refresh_button.show()
        else:
            self.refresh_button.hide()

    def _refresh_history(self, obj: Gtk.Button | None = None) -> None:
        """Refresh only the displayed history without dispatching Undo or Redo."""
        if not self.has_current_owner():
            self.cb_owner_retired()
            return
        try:
            self.update()
        except Exception as error:
            message = _(
                "History display refresh failed: %(error)s. Select Refresh history "
                "to retry the display only; no Undo or Redo will be repeated."
            ) % {"error": self._format_operation_error(error)}
            if self._last_operation_status:
                message = self._last_operation_status + "\n" + message
            self._set_operation_status(message, refresh_available=True)
            return

        message = _(
            "History display refreshed. No additional Undo or Redo was performed."
        )
        if self._last_operation_status:
            message = self._last_operation_status + "\n" + message
        self._set_operation_status(message)

    @staticmethod
    def _action_label(action, count):
        """Name the available Undo or Redo action and its affected changes."""
        labels = {
            "Undo": (
                "_Undo",
                "_Undo %(count)d change",
                "_Undo %(count)d changes",
            ),
            "Redo": (
                "_Redo",
                "_Redo %(count)d change",
                "_Redo %(count)d changes",
            ),
        }
        zero, singular, plural = labels[action]
        if count <= 0:
            return _(zero)
        return ngettext(singular, plural, count) % {"count": count}

    def _paint_rows(self, start, end, selected=False):
        if selected:
            fg, bg = get_colors(self.tree, Gtk.StateFlags.SELECTED)
        else:
            fg = bg = ""

        for idx in range(start, end + 1):
            the_iter = self.model.get_iter((idx,))
            self.model.set(the_iter, 2, fg)
            self.model.set(the_iter, 3, bg)

    def _response(self, obj, response_id):
        if response_id == Gtk.ResponseType.CLOSE:
            self.close(obj)

        elif response_id == Gtk.ResponseType.REJECT:
            # Undo the selected entries
            undo_count, _redo_count = self._selected_action_counts()
            if undo_count:
                self._move(-undo_count)

        elif response_id == Gtk.ResponseType.ACCEPT:
            # Redo the selected entries
            _undo_count, redo_count = self._selected_action_counts()
            if redo_count:
                self._move(redo_count)

        elif response_id == Gtk.ResponseType.APPLY:
            self._clear_clicked()
        elif response_id == Gtk.ResponseType.DELETE_EVENT:
            self.close(obj)

        elif response_id == Gtk.ResponseType.HELP:
            display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)
        elif response_id == READ_RESPONSE:
            self.cb_read_transaction()

    def cb_read_transaction(self) -> None:
        """Read all ordered native journal entries without consulting live records."""
        if not self.displayed_queue_current():
            self._set_operation_status(
                _("Refresh the complete history before reading a transaction."), True
            )
            return
        model, node = self.selection.get_selected()
        transaction = model.get_value(node, 4) if node else None
        if transaction is None:
            return
        stamp = self._history_stamp
        try:
            records = [
                deepcopy(transaction.get_record(recno))
                for recno in transaction.get_recnos()
            ]
            current = self.has_current_owner() and self.queue_stamp() == stamp
        except Exception as error:
            self._set_operation_status(
                _("The complete transaction could not be read: %s")
                % self._format_operation_error(error)
            )
            return
        if not current:
            return
        dialog = Gtk.Dialog(title=_("Recorded change"), transient_for=self.window)
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        dialog.set_default_size(750, 600)
        box = dialog.get_content_area()
        journal_count = ngettext(
            "%(count)s journal entry; one Undo/Redo step",
            "%(count)s journal entries; one Undo/Redo step",
            len(records),
        ) % {"count": len(records)}
        heading = Gtk.Label(
            label=_("%(description)s\n%(time)s\n%(count)s")
            % {
                "description": transaction.get_description(),
                "time": time.ctime(transaction.timestamp),
                "count": journal_count,
            }
        )
        heading.set_selectable(True)
        heading.set_line_wrap(True)
        box.pack_start(heading, False, False, 8)
        entry_model = Gtk.ListStore(int, str, str, str)
        operations = {TXNADD: _("Add"), TXNUPD: _("Update"), TXNDEL: _("Delete")}
        for index, (kind, operation, handle, _before, _after) in enumerate(records):
            kind_name = (
                _("Reference bookkeeping")
                if kind == REFERENCE_KEY
                else _(KEY_TO_CLASS_MAP.get(kind, _("Unknown record type")))
            )
            entry_model.append(
                [
                    index + 1,
                    kind_name,
                    operations.get(operation, str(operation)),
                    str(handle),
                ]
            )
        entries = Gtk.TreeView(model=entry_model)
        for index, label in enumerate(
            (_("Occurrence"), _("Record type"), _("Operation"), _("Handle"))
        ):
            entries.append_column(
                Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=index)
            )
        entries.get_accessible().set_name(_("Ordered recorded changes"))
        scrolled = Gtk.ScrolledWindow()
        scrolled.add(entries)
        scrolled.set_min_content_height(130)
        box.pack_start(scrolled, False, True, 4)
        notebook = Gtk.Notebook()
        box.pack_start(notebook, True, True, 4)

        def cb_selected(selection: Any) -> None:
            """Render exact detached before/after data for the selected occurrence."""
            for child in notebook.get_children():
                notebook.remove(child)
                child.destroy()
            selected_model, selected_node = selection.get_selected()
            if not selected_node:
                return
            index = selected_model.get_value(selected_node, 0) - 1
            kind, _operation, _handle, before, after = records[index]
            for label, payload in ((_("Before"), before), (_("After"), after)):
                page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                record = None
                lines = (
                    _("No saved record on this side of the change")
                    if payload is None
                    else repr(payload)
                )
                if payload is not None and kind in KEY_TO_CLASS_MAP:
                    try:
                        from gramps.gen import lib
                        from gramps.gui.clipboard import copied_reading_lines

                        record = getattr(lib, KEY_TO_CLASS_MAP[kind])()
                        record.unserialize(deepcopy(payload))
                        lines = (
                            "\n".join(copied_reading_lines(record))
                            + "\n\n"
                            + _("Native saved data")
                            + "\n"
                            + repr(payload)
                        )
                    except Exception as error:
                        lines = (
                            _("The recorded fields could not be decoded: %s")
                            % self._format_operation_error(error)
                            + "\n"
                            + repr(payload)
                        )
                from gramps.gen.lib import Note

                if isinstance(record, Note):
                    from gramps.gui.recordworkspace import note_preview

                    styled = Gtk.ScrolledWindow()
                    styled.add(note_preview(record))
                    page.pack_start(styled, True, True, 0)
                text = Gtk.TextView()
                text.set_editable(False)
                text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                text.get_buffer().set_text(lines)
                text.get_accessible().set_name(label + " " + _("recorded fields"))
                fields = Gtk.ScrolledWindow()
                fields.add(text)
                page.pack_start(fields, True, True, 0)
                notebook.append_page(page, Gtk.Label(label=label))
            notebook.show_all()

        reading_selection = entries.get_selection()
        selection_key = reading_selection.connect("changed", cb_selected)
        self._readers.append(dialog)

        def cb_destroy(widget: Any) -> None:
            """Erase historical buffers and detached journal contents on closure."""
            if dialog in self._readers:
                self._readers.remove(dialog)
            reading_selection.disconnect(selection_key)
            for child in notebook.get_children():
                notebook.remove(child)
                child.destroy()
            entry_model.clear()
            records.clear()

        dialog.connect("response", lambda widget, response: widget.destroy())
        dialog.connect("destroy", cb_destroy)
        dialog.show_all()
        if records:
            entries.get_selection().select_path((0,))

    def build_menu_names(self, obj):
        return (self.title, None)

    def _clear_clicked(self, obj=None):
        can_dispatch, reason = self._can_dispatch_history()
        if not can_dispatch:
            self._set_operation_status(reason)
            return
        captured_stamp = self._history_stamp
        QuestionDialog(
            _("Delete confirmation"),
            _(
                "Clearing history will not change family tree records, but all Undo and Redo steps will become unavailable. Continue?"
            ),
            _("Clear history"),
            lambda: self.clear(captured_stamp),
            parent=self.window,
        )

    def clear(self, captured_stamp: Any = None) -> None:
        """Clear only the exact confirmed queue without changing saved records."""
        can_dispatch, reason = self._can_dispatch_history()
        if not can_dispatch or (
            captured_stamp is not None and captured_stamp != self._history_stamp
        ):
            self._set_operation_status(
                reason or _("History changed after the confirmation was opened."), True
            )
            return
        try:
            self.undodb.clear()
        except Exception as error:
            self._history_uncertain = True
            self.db._native_history_uncertain_manager = self.undodb
            self._set_operation_status(
                _("History clearing could not be confirmed: %s")
                % self._format_operation_error(error)
            )
            self._update_action_buttons()
            return
        self.db.abort_possible = False
        for reader in tuple(self._readers):
            reader.destroy()
        self._last_operation_status = _(
            "Undo and Redo history cleared; saved records were not changed."
        )
        for callback in (self.db.undo_callback, self.db.redo_callback):
            if callback:
                try:
                    callback(None)
                except Exception as error:
                    self._last_operation_status += "\n" + _(
                        "History cleared; a menu refresh failed: %s"
                    ) % self._format_operation_error(error)
        self._refresh_after_operation()

    def _move(self, steps: int = -1) -> None:
        """Apply only the exact captured transaction sequence, one native step at a time."""
        if steps == 0:
            return
        allowed, reason = self._can_dispatch_history()
        if not allowed:
            self._set_operation_status(
                reason or _("History is unavailable."), refresh_available=True
            )
            return
        undo = steps < 0
        func = self.db.undo if undo else self.db.redo
        action = _("Undo") if undo else _("Redo")
        requested, completed = abs(steps), 0
        targets = tuple(
            reversed(self._displayed_undo if undo else self._displayed_redo)
        )[:requested]
        expected = self._history_stamp
        notices = []
        for target in targets:
            allowed, reason = self._can_dispatch_history(require_display=False)
            queue = self.undodb.undoq if undo else self.undodb.redoq
            try:
                matches = (
                    self.queue_stamp() == expected
                    and bool(queue)
                    and queue[-1] is target
                )
            except Exception:
                matches = False
            if not allowed or not matches:
                notices.append(
                    reason
                    or _(
                        "The captured history sequence changed; the next step was not run."
                    )
                )
                break
            self._operating = True
            previous_result = getattr(self.undodb, "history_result", None)
            try:
                result = func(False)
            except Exception as error:
                outcome = getattr(self.undodb, "history_result", {})
                known = (
                    outcome.get("committed")
                    if outcome is not previous_result
                    and outcome.get("transaction") is target
                    else None
                )
                if known is True:
                    completed += 1
                    notices.append(
                        _("The change was saved, but its completion display failed: %s")
                        % self._format_operation_error(error)
                    )
                elif known is False:
                    notices.append(
                        _("The next change failed and was aborted: %s")
                        % self._format_operation_error(error)
                    )
                else:
                    self._history_uncertain = True
                    self.db._native_history_uncertain_manager = self.undodb
                    notices.append(
                        _(
                            "Completion of the next change is uncertain: %s. Further history changes are blocked for this tree session."
                        )
                        % self._format_operation_error(error)
                    )
                break
            finally:
                self._operating = False
            if result is False:
                notices.append(
                    _("The next change was refused; later changes were not run.")
                )
                break
            if result is not True:
                self._history_uncertain = True
                self.db._native_history_uncertain_manager = self.undodb
                notices.append(
                    _(
                        "The next change returned an unknown result. Further history changes are blocked for this tree session."
                    )
                )
                break
            completed += 1
            marker, undo_ids, redo_ids = expected
            expected = (
                (marker, undo_ids[:-1], redo_ids + undo_ids[-1:])
                if undo
                else (marker, undo_ids + redo_ids[-1:], redo_ids[:-1])
            )
            outcome = getattr(self.undodb, "history_result", {})
            if outcome.get("transaction") is target:
                notices.extend(
                    _("Change saved; display notification failed: %s") % message
                    for message in outcome.get("notification_errors", ())
                )
            try:
                matches = self.has_current_owner() and self.queue_stamp() == expected
            except Exception:
                matches = False
            if not matches:
                notices.append(
                    _(
                        "Saved history changed outside this captured sequence. No later step was run."
                    )
                )
                break
        self._last_operation_status = _(
            "%(action)s: %(completed)s completed of %(requested)s requested."
        ) % {
            "action": action,
            "completed": self._count_label(completed),
            "requested": self._count_label(requested),
        }
        if notices:
            self._last_operation_status += "\n" + "\n".join(notices)
        if self.has_current_owner():
            self._refresh_after_operation()

    def _refresh_after_operation(self) -> None:
        """Refresh after a known result and keep refresh failure separate."""
        if not self.has_current_owner():
            return
        try:
            self.update()
        except Exception as error:
            message = _(
                "History display refresh failed after the operation: %(error)s. "
                "The operation result is reported separately. Select Refresh "
                "history to retry the display only."
            ) % {"error": self._format_operation_error(error)}
            self._set_operation_status(
                self._last_operation_status + "\n" + message,
                refresh_available=True,
            )
            return
        self._set_operation_status(self._last_operation_status)

    def _update_ui(self) -> None:
        """Paint the retained reading and honour every ownership/uncertainty guard."""
        self._paint_rows(0, len(self.model) - 1, False)
        self._selection_changed(self.selection)
        self._update_action_buttons()

    def _build_model(self) -> None:
        """Stage a complete queue reading before replacing the visible model."""
        if not self.has_current_owner():
            self.cb_owner_retired()
            return
        stamp = self.queue_stamp()
        undo, redo = tuple(self.undodb.undoq), tuple(self.undodb.redoq)
        marker = bool(self.undodb.undo_history_timestamp)
        selected_model, selected_node = self.selection.get_selected()
        selected = selected_model.get_value(selected_node, 4) if selected_node else None
        staged = Gtk.ListStore(str, str, str, str, object)
        if marker:
            label = (
                _("Database opened") if self.db.abort_possible else _("History cleared")
            )
            staged.append(
                [time.ctime(self.undodb.undo_history_timestamp), label, "", "", None]
            )
        chosen = None
        for txn in chain(undo, reversed(redo)):
            node = staged.append(
                [time.ctime(txn.timestamp), txn.get_description(), "", "", txn]
            )
            if selected is not None and txn is selected:
                chosen = staged.get_path(node)
        if not self.has_current_owner() or self.queue_stamp() != stamp:
            raise RuntimeError(_("History changed while its reading was prepared."))
        previous = (
            self.model,
            self._history_stamp,
            self._displayed_undo,
            self._displayed_redo,
            self._displayed_marker,
        )
        self.selection.handler_block(self.sel_chng_hndlr)
        try:
            self.model = staged
            self._history_stamp = stamp
            self._displayed_undo, self._displayed_redo, self._displayed_marker = (
                undo,
                redo,
                marker,
            )
            self.tree.set_model(staged)
            if len(staged):
                self.selection.select_path(chosen or (min(len(undo), len(staged) - 1),))
        except Exception:
            (
                self.model,
                self._history_stamp,
                self._displayed_undo,
                self._displayed_redo,
                self._displayed_marker,
            ) = previous
            self.tree.set_model(self.model)
            raise
        finally:
            self.selection.handler_unblock(self.sel_chng_hndlr)

    def update(self) -> None:
        """Replace complete history readings without losing prior rows on failure."""
        if self._retired:
            return
        self._build_model()
        if self.has_current_owner():
            self._update_ui()


def gdk_color_to_str(color):
    """
    Convert a Gdk.Color into a #rrggbb string.
    """
    color_str = "#%02x%02x%02x" % (
        int(color.red * 255),
        int(color.green * 255),
        int(color.blue * 255),
    )
    return color_str


def get_colors(obj, state):
    """
    Return the foreground and background colors for a given state.
    """
    context = obj.get_style_context()
    fg_color = gdk_color_to_str(context.get_color(state))
    bg_color = gdk_color_to_str(context.get_background_color(state))
    return (fg_color, bg_color)


def bug_fix(column, renderer, model, iter_, data):
    """
    Cell data function to set the column colors.

    There is a bug in pygobject which prevents us from setting a value to
    None using the TreeModel set_value method.  Instead we set it to an empty
    string and convert it to None here.
    """
    fg_color = model.get_value(iter_, 2)
    if fg_color == "":
        fg_color = None
    renderer.set_property("foreground", fg_color)

    bg_color = model.get_value(iter_, 3)
    if bg_color == "":
        bg_color = None
    renderer.set_property("background", bg_color)
