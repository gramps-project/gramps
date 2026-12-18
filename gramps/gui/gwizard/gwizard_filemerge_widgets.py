#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
Small widgets shared by every GWizard tool.

SelectableLabel and show_copyable_error let users select and copy text
(status lines, error details) so they can paste it into a bug report.
save_tree_as_csv saves any results table as a CSV file, and
results_csv_name suggests its file name for an archive search.
install_worker_safe_error_popups keeps an error logged in a worker thread
from opening Gramps' error dialog off the main thread.
They live in gwizard_filemerge, the lowest GWizard branch, so the merge
window and every branch above can use them.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import csv
import logging
import os
import threading
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GLib
from gi.repository import Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale, USER_HOME
from gramps.gui.dialog import ICON

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext


# ------------------------------------------------------------
#
# SelectableLabel
#
# ------------------------------------------------------------
class SelectableLabel(Gtk.Label):
    """Gtk.Label subclass that is selectable, left-aligned, and wrappable by default."""

    def __init__(
        self,
        label: str = "",
        selectable: bool = True,
        wrap: bool = True,
        xalign: float = 0.0,
        markup: bool = False,
        can_focus: bool = False,
        max_width_chars: int | None = None,
        size_request: tuple[int, int] | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize the selectable label with standard formatting defaults."""
        super().__init__(**kwargs)
        if markup:
            self.set_markup(label)
        else:
            self.set_text(label)

        self.set_selectable(selectable)
        self.set_halign(Gtk.Align.START)
        self.set_xalign(xalign)
        self.set_can_focus(can_focus)

        if wrap:
            self.set_line_wrap(True)
            self.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)

        if max_width_chars is not None:
            self.set_max_width_chars(max_width_chars)

        if size_request is not None:
            self.set_size_request(*size_request)


# ------------------------------------------------------------
#
# show_copyable_error
#
# ------------------------------------------------------------
def show_copyable_error(title: str, message: str, parent: Any = None) -> None:
    """
    Show an error dialog whose message can be selected and copied (for a
    bug report), unlike Gramps' ErrorDialog.

    :param title: Bold first line of the dialog.
    :param message: Details; selectable.
    :param parent: Window the dialog belongs to.
    """
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.NONE,
        text=title,
    )
    dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
    dialog.set_markup(
        '<span weight="bold" size="larger">%s</span>' % GLib.markup_escape_text(title)
    )
    dialog.set_icon(ICON)
    dialog.set_title("%s - Gramps" % title)
    details = SelectableLabel(label=message, can_focus=True)
    dialog.get_message_area().pack_start(details, False, False, 0)
    parent_modal = parent.get_modal() if parent else False
    if parent_modal:
        parent.set_modal(False)
    try:
        dialog.show_all()
        dialog.run()
    finally:
        dialog.destroy()
        if parent_modal:
            parent.set_modal(True)


# ------------------------------------------------------------
#
# ask_copyable_question
#
# ------------------------------------------------------------
def ask_copyable_question(title: str, message: str, parent: Any = None) -> bool:
    """
    Ask a Yes/No warning question whose message can be selected and copied,
    unlike a plain Gtk.MessageDialog's secondary text.

    No has the focus when the dialog opens, so pressing Enter does not
    accept, and the message text is not selected from the start.

    :param title: Bold first line of the dialog.
    :param message: Details; selectable.
    :param parent: Window the dialog belongs to.
    :returns: True if the user chose Yes.
    """
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.YES_NO,
        text=title,
    )
    dialog.set_icon(ICON)
    dialog.set_title("%s - Gramps" % title)
    details = SelectableLabel(label=message, can_focus=True, max_width_chars=70)
    dialog.get_message_area().pack_start(details, False, False, 0)
    parent_modal = parent.get_modal() if parent else False
    if parent_modal:
        parent.set_modal(False)
    try:
        dialog.show_all()
        no_button = dialog.get_widget_for_response(Gtk.ResponseType.NO)
        if no_button is not None:
            no_button.grab_focus()
        response = dialog.run()
    finally:
        dialog.destroy()
        if parent_modal:
            parent.set_modal(True)
    return bool(response == Gtk.ResponseType.YES)


# ------------------------------------------------------------
#
# choose_report_save_path
#
# ------------------------------------------------------------
def choose_report_save_path(
    title: str, default_name: str, parent: Any = None
) -> str | None:
    """
    Ask where to save a report-style file (CSV export and the like).

    The chooser starts in the Gramps report directory
    (paths.report-directory, the folder Gramps reports save to) and
    remembers the folder picked, so every GWizard export and the Gramps
    reports keep using the same place. Returns the chosen path, or None
    if the user cancels.
    """
    folder = config.get("paths.report-directory")
    if not folder or not os.path.isdir(folder):
        folder = USER_HOME
    chooser = Gtk.FileChooserDialog(
        title=title,
        transient_for=parent,
        action=Gtk.FileChooserAction.SAVE,
    )
    chooser.add_buttons(
        _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Save"), Gtk.ResponseType.OK
    )
    chooser.set_do_overwrite_confirmation(True)
    chooser.set_current_folder(folder)
    chooser.set_current_name(default_name)
    try:
        if chooser.run() != Gtk.ResponseType.OK:
            return None
        path = chooser.get_filename()
    finally:
        chooser.destroy()
    if path:
        chosen = os.path.dirname(path)
        if os.path.isdir(chosen):
            config.set("paths.report-directory", chosen)
    return path


# ------------------------------------------------------------
#
# write_tree_csv
#
# ------------------------------------------------------------
def _column_title(column: Gtk.TreeViewColumn) -> str:
    """Return a column's header text, read from its header widget if needed."""
    title = column.get_title() or ""
    widget = column.get_widget()
    if not title and isinstance(widget, Gtk.Label):
        title = widget.get_text()
    return title


def _cell_text(column: Gtk.TreeViewColumn, model: Gtk.TreeModel, row: Any) -> str:
    """Return what a column shows for one row, as plain text."""
    column.cell_set_cell_data(model, row, False, False)
    parts: list[str] = []
    for renderer in column.get_cells():
        if not renderer.get_visible():
            continue
        if isinstance(renderer, Gtk.CellRendererText):
            text = renderer.get_property("text")
            if text:
                parts.append(text)
        elif isinstance(renderer, Gtk.CellRendererToggle):
            parts.append(_("Yes") if renderer.get_active() else _("No"))
    return " ".join(parts)


def write_tree_csv(tree: Gtk.TreeView, path: str) -> int:
    """
    Write a table to a CSV file as it is shown: its visible columns in
    their current order, with their header titles, and every row in the
    current sort order (child rows follow their parent).

    :returns: The number of rows written, not counting the header.
    """
    columns = [column for column in tree.get_columns() if column.get_visible()]
    model = tree.get_model()
    rows: list[list[str]] = []
    if model is not None:

        def visit(store: Gtk.TreeModel, _path: Any, row: Any) -> bool:
            """Add one row; returning False keeps the walk going."""
            rows.append([_cell_text(column, store, row) for column in columns])
            return False

        model.foreach(visit)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([_column_title(column) for column in columns])
        writer.writerows(rows)
    return len(rows)


# ------------------------------------------------------------
#
# save_tree_as_csv
#
# ------------------------------------------------------------
def save_tree_as_csv(
    tree: Gtk.TreeView, title: str, default_name: str, parent: Any = None
) -> str | None:
    """
    Ask where to save a table as CSV, then save it there.

    The save dialog starts in the Gramps report directory, like every
    other GWizard export (see choose_report_save_path). A save that fails
    is reported in a dialog whose details can be copied.

    :param tree: The table to save.
    :param title: Title of the save dialog.
    :param default_name: File name the dialog suggests.
    :param parent: Window the dialogs belong to.
    :returns: A status line saying what was saved, or None if the user
        cancelled or the save failed.
    """
    path = choose_report_save_path(title, default_name, parent=parent)
    if not path:
        return None
    try:
        count = write_tree_csv(tree, path)
    except OSError as err:
        show_copyable_error(
            _("Could not save the CSV file"),
            _("Could not save %(path)s: %(error)s") % {"path": path, "error": err},
            parent=parent,
        )
        return None
    return ngettext(
        "Saved %(count)d row to %(path)s.", "Saved %(count)d rows to %(path)s.", count
    ) % {"count": count, "path": path}


# ------------------------------------------------------------
#
# results_csv_name
#
# ------------------------------------------------------------
def _file_name_part(text: str) -> str:
    """
    Keep only the letters, digits and hyphens of a name part, so it is
    safe in a file name on every platform ("Mary Ann" -> "MaryAnn").
    """
    return "".join(char for char in text if char.isalnum() or char == "-")


def results_csv_name(archive: str, db: Any, person_handle: Any) -> str:
    """
    Suggest a file name for an archive search's results table.

    With a target person the name says whose search it was, as
    <archive>_<Gramps ID>_<FirstnameSurname>_results.csv, such as
    familysearch_I00092_JohnWeaver_results.csv (first given name and
    primary surname). Without one, or if the person can't be read, it
    is <archive>_results.csv.

    :param archive: Short archive name used as the prefix, such as
        "familysearch".
    :param db: Active Gramps database, or None.
    :param person_handle: Handle of the target person, or None.
    """
    parts = [archive]
    person = None
    if db is not None and person_handle:
        try:
            person = db.get_person_from_handle(person_handle)
        except Exception:
            person = None
    if person is not None:
        gramps_id = _file_name_part(person.get_gramps_id() or "")
        name = person.get_primary_name()
        given = (name.get_first_name() or "").split()
        label = _file_name_part(
            (given[0] if given else "") + (name.get_surname() or "")
        )
        parts.extend(part for part in (gramps_id, label) if part)
    parts.append("results.csv")
    return "_".join(parts)


# ------------------------------------------------------------
#
# Error popups from worker threads
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# _MainThreadOnly
#
# ------------------------------------------------------------
class _MainThreadOnly(logging.Filter):
    """
    Logging filter for Gramps' error-popup handler (GtkHandler): a record
    logged in a worker thread is passed on to the main thread instead.

    GtkHandler opens a modal Gtk dialog in whatever thread logs at ERROR.
    Gtk may only be used from the main thread, so an error logged by a
    scan's worker thread crashed or froze Gramps. Here the record is
    handled again from the GLib main loop, where the dialog is safe.
    """

    def __init__(self, handler: logging.Handler) -> None:
        """Remember the handler records are passed back to."""
        super().__init__()
        self.handler = handler

    def filter(self, record: logging.LogRecord) -> bool:
        """Pass records from the main thread; send others to it."""
        if threading.current_thread() is threading.main_thread():
            return True
        handler = self.handler

        def show() -> bool:
            """Handle the record in the main thread."""
            handler.handle(record)
            return False  # run once

        GLib.idle_add(show)
        return False


def install_worker_safe_error_popups() -> None:
    """
    Make Gramps' error-popup handler safe for records logged in worker
    threads (see _MainThreadOnly). Call before starting a worker thread;
    calling it again does nothing more. Nothing changes when Gramps runs
    without its GUI log handler (tests, command line).
    """
    try:
        from gramps.gui.logger import GtkHandler
    except Exception:
        return
    for handler in logging.getLogger().handlers:
        if not isinstance(handler, GtkHandler):
            continue
        if any(isinstance(f, _MainThreadOnly) for f in handler.filters):
            continue
        handler.addFilter(_MainThreadOnly(handler))
