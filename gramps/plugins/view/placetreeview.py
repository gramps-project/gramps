# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009-2010  Nick Hall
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
Place Tree View
"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gui.views.listview import ListView, TEXT, ICON
from gramps.plugins.lib.libplaceview import PlaceBaseView
from gramps.gui.views.treemodels.placemodel import PlaceTreeModel
from gramps.gen.lib import Date, Place, PlaceRef
from gramps.gen.errors import WindowActiveError
from gramps.gui.editors import EditPlace
from gramps.gui.placehistory import PlaceViewingDate, date_from_state
from gramps.gen.types import PlaceHandle

# -------------------------------------------------------------------------
#
# Internationalization
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# PlaceTreeView
#
# -------------------------------------------------------------------------
class PlaceTreeView(PlaceBaseView):
    """
    A hierarchical view of the top three levels of places.
    """

    def __init__(self, pdata, dbstate, uistate):
        self.place_context_date: Date | None = None
        self.date_controls: PlaceViewingDate | None = None
        PlaceBaseView.__init__(
            self,
            pdata,
            dbstate,
            uistate,
            _("Place Tree View"),
            self.make_place_model,
            nav_group=0,
        )

    def make_place_model(self, *args: Any, **kwargs: Any) -> PlaceTreeModel:
        """Use the normal stored hierarchy with copied historical display context."""
        kwargs.setdefault("context_date", self.place_context_date)
        return PlaceTreeModel(*args, **kwargs)

    def build_widget(self) -> Gtk.Widget:
        """Keep the full native list and add explicit historical naming controls."""
        widget = super().build_widget()
        self.date_controls = PlaceViewingDate(
            self,
            lambda: self.dbstate.is_open() and self.active,
            self.apply_viewing_date,
        )
        self.vbox.pack_start(self.date_controls, False, False, 0)
        self.vbox.reorder_child(self.date_controls, 1)
        return widget

    def apply_viewing_date(self, date: Date | None) -> str:
        """Rebuild display names while retaining native structural handles and position."""
        if not self.dbstate.is_open() or not self.active:
            return _("Open a family tree and this view before applying a viewing date.")
        snapshot = super().capture_task_state()
        expanded = self.expanded_handles()
        previous = self.place_context_date
        self.place_context_date = deepcopy(date)
        self.dirty = True
        try:
            self.build_tree()
        except Exception:
            self.place_context_date = previous
            self.dirty = True
            raise
        self.restore_expanded_handles(expanded)
        super().restore_task_position(snapshot)
        return ""

    def expanded_handles(self) -> list[PlaceHandle]:
        """Identify expanded native rows by handle independently of translated names."""
        handles = []

        def cb_expanded(tree: Gtk.TreeView, path: Gtk.TreePath, data: Any) -> None:
            """Record each expanded surviving Place row."""
            node = self.model.get_iter(path)
            handle = self.model.get_handle_from_iter(node)
            if handle:
                handles.append(handle)

        if self.model is not None:
            self.list.map_expanded_rows(cb_expanded, None)
        return handles

    def restore_expanded_handles(self, handles: list[PlaceHandle]) -> None:
        """Restore surviving branch expansion without assigning saved enclosures."""
        if self.model is None:
            return
        for handle in handles:
            node = self.model.get_iter_from_handle(handle)
            if node is not None:
                self.list.expand_to_path(self.model.get_path(node))
                self.list.expand_row(self.model.get_path(node), False)

    def capture_task_state(self) -> dict[str, Any]:
        """Retain historical naming controls alongside native query and selection state."""
        state = super().capture_task_state()
        state["place_viewing_date"] = (
            self.date_controls.capture_state() if self.date_controls else {}
        )
        state["place_expanded"] = self.expanded_handles()
        return state

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Restore the applied date before rebuilding saved native list results."""
        date_state = state.get("place_viewing_date", {})
        self.place_context_date = date_from_state(date_state.get("date"))
        super().restore_task_state(state)
        if self.date_controls is not None:
            self.date_controls.restore_state(date_state)
        self.restore_expanded_handles(state.get("place_expanded", []))

    def _change_db(self, database: Any) -> None:
        """Clear viewing dates when the native view binds a different tree."""
        self.place_context_date = None
        if self.date_controls is not None:
            self.date_controls.restore_state({})
        super()._change_db(database)

    def get_viewtype_stock(self):
        """
        Override the default icon.  Set for hierarchical view.
        """
        return "gramps-tree-group"

    def define_actions(self):
        """
        Define actions for the popup menu specific to the tree view.
        """
        PlaceBaseView.define_actions(self)

        self._add_action("OpenBranch", self.open_branch)
        self._add_action("CloseBranch", self.close_branch)
        self._add_action("OpenAllNodes", self.open_all_nodes)
        self._add_action("CloseAllNodes", self.close_all_nodes)

    additional_ui = PlaceBaseView.additional_ui[:]
    additional_ui.append(
        """
        <section id="PopUpTree">
          <item>
            <attribute name="action">win.OpenBranch</attribute>
            <attribute name="label" translatable="yes">"""
        """Expand this Entire Group</attribute>
          </item>
          <item>
            <attribute name="action">win.CloseBranch</attribute>
            <attribute name="label" translatable="yes">"""
        """Collapse this Entire Group</attribute>
          </item>
          <item>
            <attribute name="action">win.OpenAllNodes</attribute>
            <attribute name="label" translatable="yes">"""
        """Expand all Nodes</attribute>
          </item>
          <item>
            <attribute name="action">win.CloseAllNodes</attribute>
            <attribute name="label" translatable="yes">"""
        """Collapse all Nodes</attribute>
          </item>
        </section>
        """
    )

    def add(self, *obj):
        """
        Add a new place.  Use the currently selected rows as parent places.
        """
        parent_list = []
        for handle in self.selected_handles():
            placeref = PlaceRef()
            placeref.ref = handle
            parent_list.append(placeref)

        place = Place()
        if len(parent_list) > 0:
            place.placeref_list = parent_list

        try:
            EditPlace(self.dbstate, self.uistate, [], place)
        except WindowActiveError:
            pass

    def row_update(self, handle_list):
        """
        Called when a place is updated.
        """
        ListView.row_update(self, handle_list)

        for handle in handle_list:
            # Rebuild the model if the primary parent has changed.
            if self._significant_change(handle):
                self.build_tree()
                break

    def _significant_change(self, handle):
        """
        Return True if the primary parent is different from the parent
        displayed in the tree, or if there are children.
        The first occurs if a change moves a child to a different parent,
        the second if a change to a parent occurs (a rename might shift
        position in the tree).
        """
        new_handle = None
        place = self.dbstate.db.get_place_from_handle(handle)
        placeref_list = place.get_placeref_list()
        if len(placeref_list) > 0:
            new_handle = placeref_list[0].ref

        old_handle = None
        children = False
        iter_ = self.model.get_iter_from_handle(handle)
        if iter_:
            parent_iter = self.model.iter_parent(iter_)
            if parent_iter:
                old_handle = self.model.get_handle_from_iter(parent_iter)
            children = self.model.get_node_from_iter(iter_).children
        return new_handle != old_handle or children

    def get_config_name(self):
        return __name__
