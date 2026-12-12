#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2003  Donald N. Allingham
# Copyright (C) 2010       Benny Malengier
# Copyright (C) 2010       Nick Hall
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
# gui/columnorder.py

"""
Handle the column ordering
"""

# -------------------------------------------------------------------------
#
# python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
from copy import deepcopy
from typing import Any, Callable
import logging

# -------------------------------------------------------------------------
#
# GTK modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .managedwindow import ManagedWindow
from .glade import Glade
from .dialog import QuestionDialog2
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
__LOG = logging.getLogger(".ColumnOrder")


# -------------------------------------------------------------------------
#
# ColumnOrder
#
# -------------------------------------------------------------------------
class ColumnOrder(Gtk.Box):
    """
    Column ordering selection widget
    """

    def __init__(
        self,
        config: Any,
        column_names: list[str],
        widths: list[int],
        on_apply: Callable[[], Any],
        tree: bool = False,
        resizable: Any = None,
        apply_columns: Callable[[dict], str] | None = None,
        read_columns: Callable[[], dict] | None = None,
    ) -> None:
        """
        Create the Column Ordering widget based on config

        config: a configuration file with column data
        column_names: translated names for the possible columns
        widths: the widths of the visible columns
        on_apply: function to run when apply is clicked
        tree: are the columns for a treeview, if so, the first columns is not
            changable
        """
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)

        self.treeview = tree
        self.colnames = list(column_names)
        self.config = config
        self.on_apply: Callable[[], Any] | None = on_apply
        self.resizable = resizable
        self.apply_columns = apply_columns
        self.read_columns = read_columns
        self._busy = False
        self._retired = False
        self._pending_columns: dict[str, Any] | None = None
        self._last_applied = None
        self._baseline = self._read_settings()
        self.connect("destroy", self.cb_retire)

        self.pack_start(Gtk.Label(label=" "), False, False, 0)

        self.startrow = 0
        if self.treeview:
            label = Gtk.Label(
                label=_('Tree View: first column "%s" cannot be changed')
                % column_names[0]
            )
            self.startrow = 1
            self.pack_start(label, False, False, 0)
            self.pack_start(Gtk.Label(label=" "), False, False, 0)

        self.pack_start(
            Gtk.Label(label=_("Drag and drop the columns to change" " the order")),
            False,
            False,
            0,
        )
        self.pack_start(Gtk.Label(label=" "), False, False, 0)
        hbox = Gtk.Box()
        hbox.set_spacing(10)
        hbox.pack_start(Gtk.Label(label=" "), True, True, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_size_request(300, 300)
        hbox.pack_start(scroll, True, True, 0)
        self.tree = Gtk.TreeView()
        self.tree.set_reorderable(True)
        scroll.add(self.tree)
        self.apply_button = Gtk.Button.new_with_mnemonic(_("_Apply"))
        btns = Gtk.ButtonBox()
        btns.set_layout(Gtk.ButtonBoxStyle.END)
        btns.pack_start(self.apply_button, True, True, 0)
        hbox.pack_start(btns, False, True, 0)
        self.pack_start(hbox, True, True, 0)

        # Model holds:
        # bool: column visible or not
        # str : name of the column
        # int : order of the column
        # int : size (width) of the column
        self.model = Gtk.ListStore(
            GObject.TYPE_BOOLEAN,
            GObject.TYPE_STRING,
            GObject.TYPE_INT,
            GObject.TYPE_INT,
        )

        self.tree.set_model(self.model)

        checkbox = Gtk.CellRendererToggle()
        checkbox.connect("toggled", self.cb_toggle)
        renderer = Gtk.CellRendererText()

        column_n = Gtk.TreeViewColumn(_("Display"), checkbox, active=0)
        column_n.set_min_width(50)
        self.tree.append_column(column_n)

        column_n = Gtk.TreeViewColumn(_("Column Name"), renderer, text=1)
        column_n.set_min_width(225)
        self.tree.append_column(column_n)

        self.apply_button.connect("clicked", self.cb_apply)

        moves = Gtk.ButtonBox()
        self.move_up = Gtk.Button.new_with_mnemonic(_("Move _Up"))
        self.move_down = Gtk.Button.new_with_mnemonic(_("Move _Down"))
        self.move_up.connect("clicked", self.cb_move_column, -1)
        self.move_down.connect("clicked", self.cb_move_column, 1)
        moves.add(self.move_up)
        moves.add(self.move_down)
        self.pack_start(moves, False, False, 0)
        self.tree.get_selection().connect("changed", self.cb_selection_changed)
        self._draft_model_signal = self.model.connect(
            "rows-reordered", self.cb_selection_changed
        )
        self.status = Gtk.Label()
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_xalign(0)
        self.pack_start(self.status, False, False, 0)
        recovery = Gtk.ButtonBox()
        self.retry_save = Gtk.Button.new_with_mnemonic(_("Retry _Saving Columns"))
        self.retry_save.set_no_show_all(True)
        self.retry_save.connect("clicked", self.cb_retry_save)
        recovery.add(self.retry_save)
        self.reload_columns = Gtk.Button.new_with_mnemonic(_("_Reload Current Columns"))
        self.reload_columns.connect("clicked", self.cb_reload)
        recovery.add(self.reload_columns)
        self.pack_start(recovery, False, False, 0)

        # obtain the columns from config file
        self._load_draft(self._baseline, widths)
        self._last_applied = self._proposal()
        self.cb_selection_changed()

    def _read_settings(self) -> dict:
        """Detach the original three pixel/identity settings."""
        return {
            key: deepcopy(self.config.get(key))
            for key in ("columns.rank", "columns.size", "columns.visible")
        }

    def _load_draft(self, settings: dict, widths: list[int]) -> None:
        """Map allocated pixel widths by identity, keeping hidden/elastic sizes."""
        order = list(settings["columns.rank"])
        visibility = list(settings["columns.visible"])
        sizes = list(settings["columns.size"])
        if (
            sorted(order) != list(range(len(self.colnames)))
            or len(sizes) != len(order)
            or not set(visibility).issubset(order)
        ):
            raise ValueError(_("The current column settings are incomplete."))
        visible = [identity for identity in order if identity in visibility]
        pixels = {
            identity: int(width)
            for identity, width in zip(visible[:-1], widths[:-1])
            if width > 0
        }
        mapped_sizes = [
            pixels.get(identity, size) for identity, size in zip(order, sizes)
        ]
        replacement = Gtk.ListStore(bool, str, int, int)
        for identity, size in list(zip(order, mapped_sizes))[self.startrow :]:
            replacement.append(
                (identity in visibility, self.colnames[identity], identity, size)
            )
        self.model.disconnect(self._draft_model_signal)
        self.model = replacement
        self._draft_model_signal = replacement.connect(
            "rows-reordered", self.cb_selection_changed
        )
        self.oldorder, self.oldvis, self.oldsize = order, visibility, mapped_sizes
        self.tree.set_model(replacement)

    def _proposal(self) -> dict:
        """Capture the complete ordered draft and its fixed hierarchy column."""
        neworder = []
        newsize = []
        newvis = []
        if self.treeview:
            # first row is fixed
            neworder.append(self.oldorder[0])
            newvis.append(self.oldorder[0])
            newsize.append(self.oldsize[0])
        for i in range(0, len(self.colnames[self.startrow :])):
            node = self.model.get_iter((int(i),))
            enable = self.model.get_value(node, 0)
            index = self.model.get_value(node, 2)
            size = self.model.get_value(node, 3)
            if enable:
                newvis.append(index)
            neworder.append(index)
            newsize.append(size)
        return {
            "columns.rank": neworder,
            "columns.size": newsize,
            "columns.visible": newvis,
        }

    def cb_apply(self, button: Gtk.Button) -> None:
        """Apply an exact draft, separating session publication from persistence."""
        if self._retired or self._busy:
            return
        proposal = self._proposal()
        if not proposal["columns.visible"]:
            self.status.set_text(
                _("Choose at least one visible column before applying.")
            )
            return
        if self._read_settings() != self._baseline:
            self.status.set_text(
                _(
                    "Column settings changed independently. Reload Current Columns or reopen this configuration before applying the draft."
                )
            )
            return
        if self._pending_columns is not None and proposal == self._last_applied:
            self.cb_retry_save(self.retry_save)
            return
        self._busy = True
        self.tree.set_sensitive(False)
        self.apply_button.set_sensitive(False)
        self.reload_columns.set_sensitive(False)
        self.cb_selection_changed()
        try:
            if self.apply_columns is not None:
                error = self.apply_columns(proposal)
                if error:
                    self.status.set_text(error)
                    return
            elif self.on_apply is not None:
                for key, value in proposal.items():
                    self.config.set(key, list(value))
                self.on_apply()
            else:
                self.status.set_text(
                    _("The column configuration owner is no longer available.")
                )
                return
            if self._retired:
                return
            self._baseline = self._read_settings()
            self._last_applied = deepcopy(proposal)
            self._pending_columns = deepcopy(self._baseline)
            self.cb_retry_save(self.retry_save, during_apply=True)
        except Exception:
            if not self._retired:
                # Legacy callbacks may fail after changing configuration.
                if self.apply_columns is None:
                    for key, proposed in proposal.items():
                        if self.config.get(key) == proposed:
                            self.config.set(key, deepcopy(self._baseline[key]))
                self.status.set_text(
                    _(
                        "The columns could not be applied. The draft remains available; return to the original list or reload its current columns before retrying."
                    )
                )
        finally:
            self._busy = False
            if not self._retired:
                self.tree.set_sensitive(True)
                self.apply_button.set_sensitive(True)
                self.reload_columns.set_sensitive(True)
                self.cb_selection_changed()

    def cb_retry_save(self, button: Gtk.Button, during_apply: bool = False) -> None:
        """Save only exact applied settings without repeating the list rebuild."""
        if (
            self._retired
            or (self._busy and not during_apply)
            or self._pending_columns is None
        ):
            return
        if self.read_columns is not None:
            try:
                owner = self.read_columns()
            except Exception:
                owner = {
                    "error": _(
                        "The original column owner could not be read. Return to that list before retrying its save."
                    )
                }
            if owner.get("error"):
                self.status.set_text(owner["error"])
                return
        if self._read_settings() != self._pending_columns:
            self.status.set_text(
                _(
                    "The applied columns changed independently. Reload Current Columns before saving; the earlier values will not be reapplied."
                )
            )
            return
        try:
            saved = self.config.save_with_result()
        except Exception:
            saved = False
        if self._retired:
            return
        if saved:
            self._pending_columns = None
            self.retry_save.hide()
            self.status.set_text(
                _(
                    "Columns applied and saved. Unapplied changes remain local to this draft."
                )
            )
        else:
            self.status.set_text(
                _(
                    "Columns are applied for this session, but saving failed. Retry Saving Columns retries persistence only; it does not rebuild or reapply Find."
                )
            )
            self.retry_save.show()

    def cb_reload(self, button: Gtk.Button) -> None:
        """Replace the local draft with current owner settings after confirmation."""
        if self._retired or self._busy:
            return
        if self._proposal() != self._last_applied:
            answer = QuestionDialog2(
                _("Reload current columns?"),
                _(
                    "This discards unapplied column choices. Already applied session columns remain."
                ),
                _("_Reload"),
                _("_Cancel"),
                parent=self.get_toplevel(),
            )
            if not answer.run() or self._retired:
                return
        try:
            current = self.read_columns() if self.read_columns is not None else {}
            if current.get("error"):
                self.status.set_text(current["error"])
                return
            settings = self._read_settings()
            widths = current.get("widths", [])
            self._load_draft(settings, widths)
            self._baseline = settings
            self._last_applied = self._proposal()
            if self._pending_columns != settings:
                self._pending_columns = None
                self.retry_save.hide()
            self.status.set_text(
                _(
                    "Current session columns loaded. Apply publishes later draft changes."
                )
            )
        except Exception:
            self.status.set_text(
                _(
                    "Current columns could not be read. The existing draft remains available."
                )
            )

    def cb_move_column(self, button: Gtk.Button, direction: int) -> None:
        """Move the marked draft row without writing configuration."""
        if self._retired or self._busy:
            return
        model, selected = self.tree.get_selection().get_selected()
        if selected is not None:
            index = model.get_path(selected).get_indices()[0] + direction
            if 0 <= index < len(model):
                model.swap(selected, model.iter_nth_child(None, index))
                self.tree.get_selection().select_iter(selected)
                self.tree.scroll_to_cell(model.get_path(selected), None, False, 0, 0)
        self.cb_selection_changed()

    def cb_toggle(self, cell: Gtk.CellRendererToggle, path: str) -> None:
        """Toggle the current draft model without touching retired models."""
        if not self._retired and not self._busy:
            toggled(cell, path, self.model)

    def cb_selection_changed(self, *args: Any) -> None:
        """Keep keyboard ordering controls valid for the current draft row."""
        if self._retired:
            return
        model, selected = self.tree.get_selection().get_selected()
        index = (
            model.get_path(selected).get_indices()[0] if selected is not None else -1
        )
        self.move_up.set_sensitive(not self._busy and index > 0)
        self.move_down.set_sensitive(not self._busy and 0 <= index < len(model) - 1)

    def cb_retire(self, *args: Any) -> None:
        """Release owner callbacks and unpublished drafts with this page."""
        self._retired = True
        self.on_apply = None
        self.apply_columns = None
        self.read_columns = None
        self._pending_columns = None
        self._last_applied = None
        self._baseline = {}
        self.model.disconnect(self._draft_model_signal)
        self.model.clear()
        self.resizable = None
        self.config = None


def toggled(cell, path, model):
    """
    Called when the cell information is changed, updating the
    data model so the that change occurs.
    """
    node = model.get_iter((int(path),))
    value = not model.get_value(node, 0)
    model.set(node, 0, value)
