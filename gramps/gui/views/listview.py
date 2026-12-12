#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2001-2007  Donald N. Allingham
# Copyright (C) 2009-2010  Nick Hall
# Copyright (C) 2009       Benny Malengier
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
Provide the base classes for GRAMPS' DataView classes
"""

# ----------------------------------------------------------------
#
# python modules
#
# ----------------------------------------------------------------
from __future__ import annotations
from abc import abstractmethod
from copy import deepcopy
import os
import pickle
from time import perf_counter
import logging
from collections import deque
from typing import Any

LOG = logging.getLogger(".gui.listview")

# ----------------------------------------------------------------
#
# gtk
#
# ----------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import Pango
from gi.repository import GLib

# ----------------------------------------------------------------
#
# Gramps
#
# ----------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from .pageview import PageView, scroll_position, restore_scroll_position
from .navigationview import NavigationView
from ..uimanager import ActionGroup
from ..columnorder import ColumnOrder
from ..csvdialect import CsvDialect
from gramps.gen.config import config
from gramps.gen.filters import GenericFilter
from gramps.gen.db import DbTxn
from gramps.gen.errors import WindowActiveError, FilterError, HandleError
from ..filters import SearchBar
from ..widgets.menuitem import add_menuitem
from gramps.gen.const import CUSTOM_FILTERS
from gramps.gen.utils.debug import profile
from gramps.gen.utils.string import data_recover_msg
from gramps.gen.plug import CATEGORY_QR_MISC
from ..dialog import QuestionDialog, QuestionDialog3, ErrorDialog, MultiSelectDialog
from ..editors import FilterEditor
from ..ddtargets import DdTargets
from ..plug.quick import create_quickreport_menu, create_web_connect_menu
from ..utils import is_right_click
from ..widgets.interactivesearchbox import InteractiveSearchBox
from ..widgets.persistenttreeview import PersistentTreeView
from ..workspace import RecordListHeader
from ..listlayouts import ListLayouts, layout_error as validate_layout

# ----------------------------------------------------------------
#
# Constants
#
# ----------------------------------------------------------------
TEXT = 1
MARKUP = 2
ICON = 3


# ----------------------------------------------------------------
#
# ListView
#
# ----------------------------------------------------------------
class ListView(NavigationView):
    COLUMNS: list[tuple[str, int, str | None]] = []
    # listview config settings that are always present related to the columns
    CONFIGSETTINGS: tuple[tuple[str, Any], ...] = (
        ("columns.visible", []),
        ("columns.rank", []),
        ("columns.size", []),
    )
    ADD_MSG = ""
    EDIT_MSG = ""
    DEL_MSG = ""
    MERGE_MSG = ""
    FILTER_TYPE = ""  # Set in inheriting class
    QR_CATEGORY = CATEGORY_QR_MISC

    def __init__(
        self,
        title,
        pdata,
        dbstate,
        uistate,
        make_model,
        signal_map,
        bm_type,
        nav_group,
        multiple=False,
        filter_class=None,
    ):
        NavigationView.__init__(
            self, title, pdata, dbstate, uistate, bm_type, nav_group
        )
        self._config.register("layouts.saved", {})
        self._applying_layout = False
        # default is listviews keep themself in sync with database
        self._dirty_on_change_inactive = False

        self.filter_class = filter_class
        self.pb_renderer = Gtk.CellRendererPixbuf()
        self.renderer = Gtk.CellRendererText()
        self.renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        self.sort_col = 0
        self.sort_order = Gtk.SortType.ASCENDING
        self.columns = []
        self.make_model = make_model
        self.model = None
        self.signal_map = signal_map
        self.multiple_selection = multiple
        self.generic_filter = None
        self.applied_task_filter = (True, None, False)
        self.task_filter_override = None
        dbstate.connect("database-changed", self.change_db)
        self.connect_signals()
        self.at_popup_action = None
        self.at_popup_menu = None

    def no_database(self):
        ## TODO GTK3: This is never called!! Dbguielement disconnects
        ## signals on database changed, so it cannot be called
        ## Undo part of Revision 20296 if all works good.
        self.set_list_model(None)
        self.model.destroy()
        self.model = None
        self.build_tree()

    def set_list_model(self, model: Gtk.TreeModel | None) -> None:
        """Attach a model after invalidating cached type-ahead paths."""
        searchbox = getattr(self, "searchbox", None)
        if searchbox is not None:
            searchbox.invalidate_search_cache()
        self.list.set_model(model)

    ####################################################################
    # Build interface
    ####################################################################
    def build_widget(self):
        """
        Builds the interface and returns a Gtk.Container type that
        contains the interface. This containter will be inserted into
        a Gtk.Notebook page.
        """
        self.vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.vbox.get_style_context().add_class("gramps-record-list")
        self.vbox.set_border_width(4)
        self.vbox.set_spacing(4)
        self.record_header = RecordListHeader(
            self.pdata.name, self.ADD_MSG, self.EDIT_MSG
        )
        self.vbox.pack_start(self.record_header, False, False, 0)

        self.search_bar = SearchBar(self.dbstate, self.uistate, self.search_build_tree)
        filter_box = self.search_bar.build()

        self.list = PersistentTreeView(self.uistate, self.get_config_name())
        self.list.set_headers_visible(True)
        self.list.set_headers_clickable(True)
        self.list.set_fixed_height_mode(True)
        self.list.connect("button-press-event", self._button_press)
        self.list.connect("key-press-event", self._key_press)
        self.list.connect("popup-menu", self.cb_popup_menu)
        self.list.connect("start-interactive-search", self.open_all_nodes)
        markup_columns = (
            column_index
            for column_index, (_name, column_type, _icon) in enumerate(self.COLUMNS)
            if column_type == MARKUP
        )
        self.searchbox = InteractiveSearchBox(self.list, markup_columns)

        if self.drag_info():
            self.list.connect("drag_data_get", self.drag_data_get)
            self.list.connect("drag_begin", self.drag_begin)
            self.list.connect("drag-end", self.cb_drag_end)
        if self.drag_dest_info():
            self.list.connect("drag_data_received", self.drag_data_received)
            self.list.drag_dest_set(
                Gtk.DestDefaults.MOTION | Gtk.DestDefaults.DROP,
                [self.drag_dest_info().target()],
                Gdk.DragAction.MOVE | Gdk.DragAction.COPY,
            )

        scrollwindow = Gtk.ScrolledWindow()
        self.task_scroll = scrollwindow
        scrollwindow.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrollwindow.set_shadow_type(Gtk.ShadowType.ETCHED_IN)
        scrollwindow.add(self.list)

        self.vbox.pack_start(filter_box, False, True, 0)
        self.vbox.pack_start(scrollwindow, True, True, 0)

        self.renderer = Gtk.CellRendererText()
        self.renderer.set_property("ellipsize", Pango.EllipsizeMode.END)

        self.columns = []
        self.build_columns()
        self.selection = self.list.get_selection()
        if self.multiple_selection:
            self.selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        self.selection.connect("changed", self.row_changed)
        self.selection.connect("changed", self.cb_record_header)

        self.setup_searches()
        self.list.restore_column_size()
        return self.vbox

    def cb_record_header(self, *args: object) -> None:
        """Refresh contextual controls from the existing native list model."""
        opened = self.dbstate.is_open()
        displayed = self.model.displayed() if self.model and opened else 0
        total = self.model.total() if self.model and opened else 0
        selected = len(self.selected_handles()) if self.model and opened else 0
        self.record_header.update(displayed, total, selected, self.active and opened)

    def define_actions(self):
        """
        Required define_actions function for PageView. Builds the action
        group information required. We extend beyond the normal here,
        since we want to have more than one action group for the PersonView.
        Most PageViews really won't care about this.
        """

        NavigationView.define_actions(self)

        self.edit_action = ActionGroup(name=self.title + "/Edits")
        self.edit_action.add_actions(
            [
                ("Add", self.add, "<Primary>Insert"),
                ("Remove", self.remove, "<Primary>Delete"),
                ("PRIMARY-BackSpace", self.remove, "<PRIMARY>BackSpace"),
                ("Merge", self.merge),
            ]
        )

        self._add_action_group(self.edit_action)
        self.action_list.extend(
            [
                ("ExportTab", self.export),
                ("Edit", self.edit, "<Primary>Return"),
                ("PRIMARY-J", self.jump, "<PRIMARY>J"),
                ("FilterEdit", self.filter_editor),
                ("ListLayouts", self.cb_list_layouts),
            ]
        )

    def build_columns(self, preserve_col=True):
        """
        build the columns
        """
        # Preserve the column widths if rebuilding the view.
        # removed since we have a PersistentTreeView
        # if self.columns and preserve_col:
        #    self.list.save_column_info(self.list)
        list(map(self.list.remove_column, self.columns))

        self.columns = []

        index = 0
        for pair in self.column_order():
            if not pair[0]:
                continue
            col_name, col_type, col_icon = self.COLUMNS[pair[1]]

            if col_type == ICON:
                column = Gtk.TreeViewColumn(col_name, self.pb_renderer)
                column.set_cell_data_func(self.pb_renderer, self.icon, pair[1])
            else:
                column = Gtk.TreeViewColumn(col_name, self.renderer)
                if col_type == MARKUP:
                    column.add_attribute(self.renderer, "markup", pair[1])
                else:
                    column.add_attribute(self.renderer, "text", pair[1])

            if col_icon is not None:
                image = Gtk.Image()
                image.set_from_icon_name(col_icon, Gtk.IconSize.MENU)
                image.set_tooltip_text(col_name)
                image.show()
                column.set_widget(image)

            if self.model and self.model.color_column() is not None:
                column.set_cell_data_func(self.renderer, self.foreground_color)

            column.connect("clicked", self.column_clicked, index)

            column.set_resizable(True)
            column.set_clickable(True)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(pair[2])

            self.columns.append(column)
            self.list.append_column(column)
            index += 1
        return self.vbox

    def icon(self, column, renderer, model, iter_, col_num):
        """
        Set the icon-name property of the cell renderer.  We use a cell data
        function because there is a problem returning None from a model.
        """
        icon_name = model.get_value(iter_, col_num)
        if icon_name == "":
            icon_name = None
        renderer.set_property("icon-name", icon_name)

    def foreground_color(self, column, renderer, model, iter_, data=None):
        """
        Set the foreground color of the cell renderer.  We use a cell data
        function because there is a problem returning None from a model.
        """
        fg_color = model.get_value(iter_, model.color_column())
        if fg_color == "":
            fg_color = None
        renderer.set_property("foreground", fg_color)

    def set_active(self):
        """
        Called when the page is displayed.
        """
        NavigationView.set_active(self)
        self.uistate.viewmanager.tags.tag_enable(update_menu=False)
        self.uistate.show_filter_results(
            self.dbstate, self.model.displayed(), self.model.total()
        )
        self.cb_record_header()

    def set_inactive(self):
        """
        Called when the page is no longer displayed.
        """
        self._native_drag_capture = None
        NavigationView.set_inactive(self)
        self.cb_record_header()
        self.uistate.viewmanager.tags.tag_disable()

    def capture_task_state(self) -> dict[str, Any]:
        """Keep applied results separate from an unfinished search and selection."""
        bar = self.search_bar
        node = bar.search_list.get_active_iter()
        choice = tuple(bar.search_model[node][:4]) if node is not None else None
        visible_columns = [column for column in self.column_order() if column[0]]
        expanded: list[Any] = []
        if hasattr(getattr(self, "model", None), "get_node_from_iter"):
            self.list.map_expanded_rows(self.cb_capture_expanded_group, expanded)
        return {
            "filter": self.applied_task_filter,
            "generic_filter": self.generic_filter,
            "query": bar.search_text.get_text(),
            "choice": choice,
            "apply_text": bar.apply_text,
            "find_sensitive": bar.find_button.get_sensitive(),
            "clear_sensitive": bar.clear_button.get_sensitive(),
            "sort": (visible_columns[self.sort_col][1], self.sort_order),
            "selected": tuple(self.selected_handles()),
            "scroll": scroll_position(self.task_scroll),
            "expanded": expanded,
            "filter_drafts": {
                name: bar.capture_filter_drafts()
                for name in ("sidebar", "bottombar")
                if (bar := getattr(self, name, None)) is not None
            },
        }

    def cb_capture_expanded_group(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, refs: list
    ) -> None:
        """Keep native group references without retaining old model iterators."""
        node = self.model.get_node_from_iter(self.model.get_iter(path))
        refs.append(node.ref)

    def apply_saved_search(self, saved_filter: GenericFilter) -> bool:
        """Apply a native filter with either search-bar or sidebar presentation."""
        if not self.active or not self.dbstate.is_open():
            return False
        bar = self.search_bar
        self.generic_filter = saved_filter
        name = saved_filter.get_name()
        node = next(
            (row.iter for row in bar.search_model if row[3] and row[0] == name),
            None,
        )
        if node is None:
            bar.append_filter(name, saved_filter)
            node = bar.search_model.iter_nth_child(None, len(bar.search_model) - 1)
        else:
            bar.search_model.set_value(node, 4, saved_filter)
        bar.search_list.set_active_iter(node)
        bar.apply_search()
        self.list.grab_focus()
        return True

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Rebuild the saved results without applying the user's unfinished query."""
        bar = self.search_bar
        choice = next(
            (
                index
                for index, row in enumerate(bar.search_model)
                if tuple(row[:4]) == state["choice"]
            ),
            0,
        )
        bar.search_list.set_active(choice)
        bar.search_text.set_text(state["query"])
        bar.apply_text = state["apply_text"]
        bar.find_button.set_sensitive(state["find_sensitive"])
        bar.clear_button.set_sensitive(state["clear_sensitive"])
        self.generic_filter = state["generic_filter"]
        sort_column, self.sort_order = state["sort"]
        visible_columns = [column for column in self.column_order() if column[0]]
        self.sort_col = next(
            (
                index
                for index, column in enumerate(visible_columns)
                if column[1] == sort_column
            ),
            0,
        )
        self.task_filter_override = state["filter"]
        try:
            self.dirty = True
            self.build_tree()
        finally:
            self.task_filter_override = None
        for name, drafts in state.get("filter_drafts", {}).items():
            bar = getattr(self, name, None)
            if bar is not None:
                bar.restore_filter_drafts(drafts)

    def restore_task_position(self, state: dict[str, Any]) -> None:
        """Restore surviving selections by handle without changing native history."""
        if hasattr(self.model, "tree"):
            for ref in state.get("expanded", []):
                node = self.model.tree.get(ref)
                if node is not None:
                    path = self.model.get_path(self.model._get_iter(node))
                    self.list.expand_to_path(path)
                    self.list.expand_row(path, False)
        self.restore_selection(state["selected"])
        restore_scroll_position(self.task_scroll, state["scroll"])

    def restore_selection(self, handles: list[str] | tuple[str, ...]) -> None:
        """Restore surviving selected handles without changing native history."""
        previous = getattr(self.model, "dont_change_active", False)
        if hasattr(self.model, "dont_change_active"):
            self.model.dont_change_active = True
        try:
            self.selection.unselect_all()
            for handle in handles:
                node = self.model.get_iter_from_handle(handle)
                if node is not None:
                    path = self.model.get_path(node)
                    if path is not None:
                        self.list.expand_to_path(path)
                        self.selection.select_path(path)
        finally:
            if hasattr(self.model, "dont_change_active"):
                self.model.dont_change_active = previous

    def build_tree(
        self, force_sidebar: bool = False, preserve_col: bool = True
    ) -> None:
        """Build native results, accepting a staged layout model when supplied."""
        if not self._applying_layout and self.list.get_columns()[0].get_width() > 0:
            self.list.save_column_info(self.list)
        if self.active:
            cput0 = perf_counter()
            if not self.search_bar.is_visible():
                filter_info = (True, self.generic_filter, False)
            else:
                filter_info = self.search_bar.get_value()
                if not filter_info[0]:
                    filter_info = (
                        filter_info[0],
                        filter_info[1],
                        filter_info[1][0] in self.exact_search(),
                    )

            if self.task_filter_override is not None:
                filter_info = self.task_filter_override
            self.applied_task_filter = filter_info
            if self.dirty or not self.model:
                prepared = getattr(self, "_prepared_layout_model", None)
                if self._applying_layout and prepared is not None:
                    # The layout owner retains the preceding complete model.
                    self.model = prepared
                    self._prepared_layout_model = None
                else:
                    if self.model:
                        self.set_list_model(None)
                        self.model.destroy()
                    self.model = self.make_model(
                        self.dbstate.db,
                        self.uistate,
                        self.sort_col,
                        self.sort_order,
                        search=filter_info,
                        sort_map=self.column_order(),
                    )
            else:
                # the entire data to show is already in memory.
                # run only the part that determines what to show
                self.set_list_model(None)
                self.model.set_search(filter_info)
                try:
                    self.model.rebuild_data()
                except FilterError as msg:
                    msg1, msg2 = msg.messages()
                    ErrorDialog(msg1, msg2, parent=self.uistate.window)

            cput1 = perf_counter()
            self.build_columns(preserve_col)
            if not self._applying_layout:
                self.list.restore_column_size()
            cput2 = perf_counter()
            self.set_list_model(self.model)
            cput3 = perf_counter()
            self.__display_column_sort()
            self.goto_active(None)

            self.dirty = False
            cput4 = perf_counter()
            self.uistate.show_filter_results(
                self.dbstate, self.model.displayed(), self.model.total()
            )
            self.cb_record_header()
            LOG.debug(
                self.__class__.__name__
                + " build_tree "
                + str(perf_counter() - cput0)
                + " sec"
            )
            LOG.debug(
                "parts "
                + str(cput1 - cput0)
                + " , "
                + str(cput2 - cput1)
                + " , "
                + str(cput3 - cput2)
                + " , "
                + str(cput4 - cput3)
                + " , "
                + str(perf_counter() - cput4)
            )

        else:
            self.dirty = True

    def search_build_tree(self):
        self.build_tree()

    def exact_search(self):
        """
        Returns a tuple indicating columns requiring an exact search
        """
        return ()

    def get_viewtype_stock(self):
        """Type of view in category, default listview is a flat list"""
        return "gramps-tree-list"

    def filter_editor(self, *obj):
        try:
            FilterEditor(self.FILTER_TYPE, CUSTOM_FILTERS, self.dbstate, self.uistate)
        except WindowActiveError:
            return

    def setup_searches(self):
        """Build the default filters and add them to the filter menu."""
        self.search_bar.setup_searches(
            [
                (self.COLUMNS[pair[1]][0], pair[1], pair[1] in self.exact_search())
                for pair in self.column_order()
                if pair[0]
            ]
        )

    def sidebar_toggled(self, active, data=None):
        """
        Called when the sidebar is toggled.
        """
        if active:
            self.search_bar.hide()
        else:
            self.search_bar.show()

    ####################################################################
    # Navigation
    ####################################################################
    def goto_handle(self, handle):
        """
        Go to a given handle in the list.
        Required by the NavigationView interface.

        We have a bit of a problem due to the nature of how GTK works.
        We have to unselect the previous path and select the new path. However,
        these cause a row change, which calls the row_change callback, which
        can end up calling change_active_person, which can call
        goto_active_person, causing a bit of recusion. Confusing, huh?

        Unfortunately, row_change has to be able to call change_active_person,
        because this can occur from the interface in addition to programatically.

        To handle this, we set the self.inactive variable that we can check
        in row_change to look for this particular condition.
        """
        if not handle or handle in self.selected_handles():
            return

        iter_ = self.model.get_iter_from_handle(handle)
        if iter_:
            if not (self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY):
                # Expand tree
                parent_iter = self.model.iter_parent(iter_)
                if parent_iter:
                    parent_path = self.model.get_path(parent_iter)
                    if parent_path:
                        parent_path_list = parent_path.get_indices()
                        for i, value in enumerate(parent_path_list):
                            expand_path = Gtk.TreePath(
                                tuple([x for x in parent_path_list[: i + 1]])
                            )
                            self.list.expand_row(expand_path, False)

            # Select active object
            path = self.model.get_path(iter_)
            self.selection.unselect_all()
            self.selection.select_path(path)
            self.list.scroll_to_cell(path, None, 1, 0.5, 0)
        else:
            self.selection.unselect_all()
            self.uistate.push_message(self.dbstate, _("Active object not visible"))

    def add_bookmark(self, *obj):
        mlist = []
        self.selection.selected_foreach(self.blist, mlist)

        if mlist:
            self.bookmarks.add(mlist[0])
        else:
            from ..dialog import WarningDialog

            WarningDialog(
                _("Could Not Set a Bookmark"),
                _("A bookmark could not be set because " "nothing was selected."),
                parent=self.uistate.window,
            )

    ####################################################################
    #
    ####################################################################

    def drag_info(self):
        """
        Specify the drag type for a single selected row
        """
        return None

    def drag_list_info(self):
        """
        Specify the drag type for a multiple selected rows
        """
        return DdTargets.LINK_LIST

    def drag_dest_info(self):
        """
        Specify the drag type for objects dropped on the view
        """
        return None

    def drag_begin(self, widget, context):
        """Capture ordered typed identities before selection can change."""
        self._native_drag_capture = None
        entries = []
        single = self.drag_info()
        kind = (
            "Source"
            if single.drag_type == DdTargets.SOURCE_LINK.drag_type
            else self.navigation_type()
        )
        for handle in tuple(self.selected_handles()):
            target = single
            entry_kind = kind
            if self.navigation_type() == "Citation" and hasattr(
                self, "get_source_or_citation"
            ):
                source, citation = self.get_source_or_citation(handle, False)
                if source is not None and citation is not None:
                    return
                if citation is not None:
                    target, entry_kind = DdTargets.CITATION_LINK, "Citation"
                elif source is not None:
                    target, entry_kind = DdTargets.SOURCE_LINK, "Source"
                else:
                    return
            entries.append((target.drag_type, entry_kind, handle))
        self._native_drag_capture = (
            self.dbstate.db,
            self.model,
            tuple(entries),
            single,
            self.drag_list_info(),
        )
        widget.drag_source_set_icon_name(self.get_stock())

    def cb_drag_end(self, widget: Any, context: Any) -> None:
        """Release the native drag's captured tree and selection."""
        self._native_drag_capture = None

    def drag_data_get(self, widget, context, sel_data, info, time):
        """Serve the requested native atom using the drag's starting identities."""
        capture = getattr(self, "_native_drag_capture", None)
        if capture is None or not self.active or not self.dbstate.is_open():
            return
        database, model, entries, single, multiple = capture
        if database is not self.dbstate.db or model is not self.model or not entries:
            return
        requested = sel_data.get_target().name()
        try:
            for _target, kind, handle in entries:
                getter = database.method("get_%s_from_handle", kind)
                if getter is None or getter(handle) is None:
                    return
        except HandleError:
            return
        if len(entries) == 1 and requested == entries[0][0]:
            data = (entries[0][0], id(self), entries[0][2], 0)
        elif multiple is not None and requested == multiple.drag_type:
            data = (
                multiple.drag_type,
                id(self),
                [(target, handle) for target, _kind, handle in entries],
                0,
            )
        else:
            return
        sel_data.set(sel_data.get_target(), 8, pickle.dumps(data))

    def set_column_order(self):
        """
        change the order of the columns to that given in config file
        after config file changed. We reset the sort to the first column
        """
        # now we need to rebuild the model so it contains correct column info
        self.dirty = True
        # make sure we sort on first column. We have no idea where the
        # column that was sorted on before is situated now.
        self.sort_col = 0
        self.sort_order = Gtk.SortType.ASCENDING
        self.setup_searches()
        self.build_tree(preserve_col=False)

    def layout_error(self, layout: Any) -> str:
        """Check the entire saved schema, including add-on columns and tree shape."""
        tree = not bool(self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY)
        return validate_layout(layout, self.ident, self.COLUMNS, tree)

    def capture_layout(self) -> dict[str, Any]:
        """Capture model-column identities and native widths without saving data."""
        order = self.column_order()
        visible = [item[1] for item in order if item[0]]
        widths = {item[1]: max(16, int(item[2])) for item in order}
        # The final column is elastic; retain its configured width.
        for identity, column in zip(visible[:-1], self.list.get_columns()[:-1]):
            if column.get_width() > 0:
                widths[identity] = column.get_width()
        return {
            "version": 1,
            "view": self.ident,
            "columns": [list(column) for column in self.COLUMNS],
            "tree": not bool(self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY),
            "rank": [item[1] for item in order],
            "visible": visible,
            "widths": [widths[item[1]] for item in order],
            "sort": visible[self.sort_col],
            "direction": int(self.sort_order),
        }

    def apply_layout(self, layout: Any, persist: bool = True) -> str:
        """Restore presentation while preserving applied filters and query drafts."""
        if (
            not self.active
            or not self.dbstate.is_open()
            or not self.uistate.viewmanager.hpane.get_sensitive()
        ):
            return _("The list is not available right now.")
        error = self.layout_error(layout)
        if error:
            return error
        if self._applying_layout:
            return _(
                "A column layout is already being prepared. Retry after it finishes."
            )
        database = self.dbstate.db
        original_path = database.get_dbname()
        original_model = self.model
        candidate = None
        changed_settings = []
        spacing_started = False
        revision = [0]
        signals = []

        def cb_revision(*args: Any) -> None:
            """Reject a candidate spanning a saved-record change."""
            revision[0] += 1

        def owner_current() -> bool:
            """Keep the captured presentation within its original open tree."""
            return (
                self.active
                and self.dbstate.db is database
                and database.is_open()
                and database.get_dbname() == original_path
            )

        def retire_model(model: Any) -> None:
            """Avoid retiring a native model already destroyed by a tree change."""
            if model is not None and getattr(model, "db", None) is not None:
                model.destroy()

        def restore_owned_setting(
            manager: Any, key: str, proposed: Any, original: Any
        ) -> None:
            """Restore only an owned value even when a notification fails."""
            try:
                if manager.get(key) == proposed:
                    try:
                        manager.set(key, deepcopy(original))
                    except Exception:
                        # The native setter may publish before notifying observers.
                        pass
            except Exception:
                LOG.warning("Unable to restore owned column setting")

        original_state = self.capture_task_state()
        state = dict(original_state)
        original_columns = {
            key: deepcopy(self._config.get(key))
            for key in ("columns.rank", "columns.visible", "columns.size")
        }
        original_spacing = deepcopy(config.get(self.list.config_name))
        state["sort"] = (layout["sort"], Gtk.SortType(layout["direction"]))
        choice = next(
            (
                tuple(row)
                for row in self.search_bar.search_model
                if tuple(row[:4]) == state["choice"]
            ),
            None,
        )
        self._applying_layout = True
        try:
            for signal in database.__signals__:
                if signal.endswith(("-add", "-delete", "-update", "-rebuild")):
                    signals.append(database.connect(signal, cb_revision))
            visible = [
                identity for identity in layout["rank"] if identity in layout["visible"]
            ]
            candidate = self.make_model(
                database,
                self.uistate,
                visible.index(layout["sort"]),
                Gtk.SortType(layout["direction"]),
                search=original_state["filter"],
                sort_map=[
                    (int(identity in layout["visible"]), identity, width)
                    for identity, width in zip(layout["rank"], layout["widths"])
                ],
            )
            if (
                not owner_current()
                or revision[0]
                or self.model is not original_model
                or any(
                    self._config.get(key) != value
                    for key, value in original_columns.items()
                )
                or config.get(self.list.config_name) != original_spacing
            ):
                retire_model(candidate)
                candidate = None
                return _(
                    "The list or its settings changed during preparation. The current presentation was retained; retry from the original list."
                )
            current_state = self.capture_task_state()
            if current_state["filter"] != original_state["filter"]:
                retire_model(candidate)
                candidate = None
                return _(
                    "The applied Find choice changed during preparation. The current results remain; retry the column draft."
                )
            original_state = current_state
            state = dict(current_state)
            state["sort"] = (layout["sort"], Gtk.SortType(layout["direction"]))
            choice = next(
                (
                    tuple(row)
                    for row in self.search_bar.search_model
                    if tuple(row[:4]) == state["choice"]
                ),
                None,
            )
            for key, value in (
                ("columns.rank", layout["rank"]),
                ("columns.visible", layout["visible"]),
                ("columns.size", layout["widths"]),
            ):
                changed_settings.append(key)
                self._config.set(key, list(value))
            spacing_started = True
            config.set(self.list.config_name, [])
            self.setup_searches()
            if choice is not None and not any(
                tuple(row[:4]) == choice[:4] for row in self.search_bar.search_model
            ):
                self.search_bar.search_model.append(list(choice))
            self._prepared_layout_model = candidate
            candidate.dont_change_active = True
            self.restore_task_state(state)
            self.restore_task_position(state)
            if not owner_current() or revision[0] or self.model is not candidate:
                raise HandleError(
                    _("The list changed while columns were being applied.")
                )
        except Exception:
            LOG.warning("Unable to apply list column presentation", exc_info=True)
            if spacing_started and config.get(self.list.config_name) == []:
                restore_owned_setting(
                    config, self.list.config_name, [], original_spacing
                )
            proposed = dict(
                zip(
                    ("columns.rank", "columns.visible", "columns.size"),
                    (layout["rank"], layout["visible"], layout["widths"]),
                )
            )
            for key, value in original_columns.items():
                if key in changed_settings and self._config.get(key) == proposed[key]:
                    restore_owned_setting(self._config, key, proposed[key], value)
            if not owner_current():
                retire_model(candidate)
                retire_model(original_model)
                return _(
                    "The original list is no longer open. Its unpublished column draft was not applied to the replacement tree."
                )
            if getattr(original_model, "db", None) is None:
                if self.model is not candidate:
                    retire_model(candidate)
                return _(
                    "The original list reading changed during preparation. Reload its current columns before retrying."
                )
            if any(
                self._config.get(key) != value
                for key, value in original_columns.items()
            ):
                retire_model(
                    candidate if self.model is not candidate else original_model
                )
                return _(
                    "Column settings changed independently. Those changes were retained; reload the current columns before retrying."
                )
            try:
                self._prepared_layout_model = original_model
                self.setup_searches()
                if choice is not None and not any(
                    tuple(row[:4]) == choice[:4] for row in self.search_bar.search_model
                ):
                    self.search_bar.search_model.append(list(choice))
                self.restore_task_state(original_state)
                self.list.restore_column_size()
                self.restore_task_position(original_state)
            except Exception:
                LOG.warning("Unable to restore original list column presentation")
                return _(
                    "The list could not be rebuilt. The previous column settings have been retained."
                )
            finally:
                if self.model is not candidate:
                    retire_model(candidate)
            return _(
                "The layout could not be applied. The previous layout has been restored."
            )
        finally:
            for signal in signals:
                database.disconnect(signal)
            self._prepared_layout_model = None
            if candidate is not None:
                candidate.dont_change_active = False
            self._applying_layout = False
        retire_model(original_model)
        # Forget positional widths from the former column order. Save the new
        # font-relative widths only after GTK has allocated the rebuilt list.
        if persist:
            self._config.save()
        model, database = self.model, self.dbstate.db

        def cb_widths() -> bool:
            """Avoid applying a deferred size update to a different model/tree."""
            if (
                self.model is model
                and self.dbstate.db is database
                and self.active
                and self.list.get_realized()
            ):
                self.list.check_resize()
                self.list.save_column_info()
            return False

        GLib.idle_add(cb_widths)
        return ""

    def cb_list_layouts(self, *args: object) -> None:
        """Open the native preset manager for the current writable or read-only tree."""
        if self.active and self.dbstate.is_open():
            ListLayouts(self)

    def column_order(self):
        """
        Column order is obtained from the config file of the listview.
        A column order is a list of 3-tuples. The order in the list is the
        order the columns must appear in.
        For a column, the 3-tuple should be (enable, modelcol, sizecol), where
            enable: show this column or don't show it
            modelcol: column in the datamodel this column is build of
            size: size the column should have
        """
        order = self._config.get("columns.rank")
        size = self._config.get("columns.size")
        vis = self._config.get("columns.visible")

        colord = [(1 if val in vis else 0, val, size) for val, size in zip(order, size)]
        return colord

    def get_column_widths(self):
        return [column.get_width() for column in self.columns]

    ####################################################################
    # Object Delete functions
    ####################################################################
    # def remove(self):  # this is over-ridden in each view
    # """
    # must return the tuple of (object type and handle) for each
    # selected item
    # """
    # handles = self.selected_handles()
    # ht_list = [('Person', hndl) for hndl in handles]
    # self.remove_selected_objects(ht_list)

    def remove_selected_objects(self, ht_list=None):
        """
        Function to remove selected objects
        """
        if len(ht_list) == 1:
            obj = self.dbstate.db.method("get_%s_from_handle", ht_list[0][0])(
                ht_list[0][1]
            )
            msg1 = self._message1_format(obj)
            msg2 = self._message2_format(obj)
            msg2 = "%s %s" % (msg2, data_recover_msg)
            QuestionDialog(
                msg1,
                msg2,
                _("_Delete"),
                lambda: self.delete_object_response(obj, parent=self.uistate.window),
                parent=self.uistate.window,
            )
        else:
            MultiSelectDialog(
                self._message1_format,
                self._message2_format,
                ht_list,
                lambda x: self.dbstate.db.method("get_%s_from_handle", x[0])(x[1]),
                yes_func=self.delete_object_response,
                multi_yes_func=self.delete_multi_object_response,
                parent=self.uistate.window,
            )

    def _message1_format(self, obj):
        """
        Header format for remove dialogs.
        """
        return _("Delete {type} [{gid}]?").format(
            type=_(obj.__class__.__name__), gid=obj.gramps_id
        )

    def _message2_format(self, _obj):
        """
        Detailed message format for the remove dialogs.
        """
        return _("Deleting item will remove it from the database.")

    def _message3_format(self, obj):
        """
        Transaction label format
        """
        return "%s %s [%s]" % (
            _("Delete"),
            _(obj.__class__.__name__),
            obj.get_gramps_id(),
        )

    def delete_object_response(self, obj, parent=None):
        """
        Delete the object from the database.
        """
        with DbTxn(self._message3_format(obj), self.dbstate.db) as trans:
            # self.db.disable_signals()
            self.remove_object_from_handle(
                obj.__class__.__name__,
                obj.handle,
                trans,
                in_use_prompt=True,
                parent=parent,
            )
            # self.dbstate.db.enable_signals()
        self.uistate.set_busy_cursor(False)

    def delete_multi_object_response(self, ht_list=None, parent=None):
        """
        Deletes multiple objects from the database.
        """
        _db = self.dbstate.db
        handles = ht_list or []
        signals_disabled = False
        signals_restored = False
        deletion_committed = False
        body_error = None
        failure = None
        failure_phase = "delete"
        additional_errors = []

        try:
            self.uistate.set_busy_cursor(True)
            self.uistate.progress.show()
            self.uistate.push_message(self.dbstate, _("Processing..."))
            _db.disable_signals()
            signals_disabled = True

            try:
                with DbTxn("", _db) as trans:
                    try:
                        total = len(handles)
                        for indx, (object_type, handle) in enumerate(handles):
                            result = self.remove_object_from_handle(
                                object_type,
                                handle,
                                trans,
                                in_use_prompt=False,
                                parent=parent,
                            )
                            if total:
                                self.uistate.pulse_progressbar((indx + 1) / total)
                            if result == -1:
                                break
                        trans.set_description(_("Multiple Selection Delete"))
                    except Exception as error:
                        body_error = error
                        raise
                deletion_committed = True
            except Exception as error:
                failure = error
                LOG.exception("Batch deletion failed")

        except Exception as error:
            if failure is None:
                failure = error
                failure_phase = "setup"
                LOG.exception("Could not start batch deletion")
            else:
                additional_errors.append(error)
                LOG.exception("Batch deletion cleanup also failed")
        finally:
            if signals_disabled:
                try:
                    _db.enable_signals()
                    signals_disabled = False
                    signals_restored = True
                except Exception as error:
                    if failure is None:
                        failure = error
                        failure_phase = "signals"
                    else:
                        additional_errors.append(error)
                        LOG.exception("Could not restore database signals")
            try:
                self.uistate.progress.hide()
            except Exception as error:
                if failure is None:
                    failure = error
                    failure_phase = "cleanup"
                else:
                    additional_errors.append(error)
                    LOG.exception("Could not hide batch deletion progress")
            try:
                self.uistate.set_busy_cursor(False)
            except Exception as error:
                if failure is None:
                    failure = error
                    failure_phase = "cleanup"
                else:
                    additional_errors.append(error)
                    LOG.exception("Could not restore the batch deletion cursor")

        if deletion_committed and signals_restored and failure is None:
            try:
                _db.request_rebuild()
            except Exception as error:
                failure = error
                failure_phase = "refresh"
                LOG.exception("Batch deletion committed but the list could not refresh")

        if failure is not None:
            reported_error = body_error or failure
            cleanup_detail = ""
            details = []
            if failure is not reported_error:
                details.append(str(failure))
            details.extend(str(error) for error in additional_errors)
            if details:
                cleanup_detail = "\n\n" + _(
                    "Additional transaction or cleanup failures: %(errors)s"
                ) % {"errors": "\n".join(details)}
            self._show_batch_delete_error(
                reported_error,
                parent or self.uistate.window,
                failure_phase,
                deletion_committed,
                cleanup_detail,
                body_error is not None and failure is body_error,
            )

    @staticmethod
    def _show_batch_delete_error(
        error: Exception,
        parent: Any,
        phase: str,
        deletion_committed: bool,
        cleanup_detail: str = "",
        transaction_aborted: bool = False,
    ) -> None:
        """Report batch deletion failure without implying rollback or retry."""
        dialog = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=_("Batch deletion failed"),
        )
        if deletion_committed and phase == "refresh":
            status = _("The records were deleted, but the list could not be refreshed.")
        elif deletion_committed:
            status = _(
                "The records were deleted, but interface cleanup did not finish. The list may be out of date."
            )
        elif transaction_aborted:
            status = _(
                "The database transaction was aborted; no deletion was committed."
            )
        elif phase == "cleanup":
            status = _(
                "Deletion status could not be fully confirmed after an interface cleanup failure."
            )
        else:
            status = _(
                "Deletion did not complete. The database did not confirm whether changes were committed."
            )
        details = Gtk.Label(
            label=(status + "\n\n" + _("Details:") + "\n" + str(error) + cleanup_detail)
        )
        details.set_selectable(True)
        details.set_line_wrap(True)
        details.set_xalign(0.0)
        details.set_max_width_chars(90)
        dialog.get_message_area().pack_start(details, True, True, 0)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        dialog.show_all()
        try:
            dialog.run()
        finally:
            dialog.destroy()

    def remove_object_from_handle(
        self, obj_type, handle, trans, in_use_prompt=False, parent=None
    ):
        """
        deletes a single object from database
        """
        obj = self.dbstate.db.method("get_%s_from_handle", obj_type)(handle)
        bl_list = list(self.dbstate.db.find_backlink_handles(handle))
        if in_use_prompt:
            res = self._in_use_prompt(obj, bl_list, parent=parent)
            if res != 1:  # Cancel or No
                return res
        # perfom the cleanup
        for ref_type, ref_hndl in bl_list:
            ref_obj = self.dbstate.db.method("get_%s_from_handle", ref_type)(ref_hndl)
            ref_obj.remove_handle_references(obj_type, [handle])
            self.dbstate.db.method("commit_%s", ref_type)(ref_obj, trans)
        self.dbstate.db.method("remove_%s", obj_type)(obj.get_handle(), trans)

    def _in_use_prompt(self, obj, bl_list, parent=None):
        """
        Prompt user if he wants to continue because in use
        """
        if bl_list:
            msg = _(
                "This item is currently being used. "
                "Deleting it will remove it from the database and "
                "from all other items that reference it."
            )
        else:
            msg = _("Deleting item will remove it from the database.")

        msg += " " + data_recover_msg
        descr = obj.get_gramps_id()
        ques = QuestionDialog3(
            _("Delete %s?") % descr, msg, _("_Yes"), _("_No"), parent=parent
        )
        return ques.run()

    def blist(self, store, path, iter_, sel_list):
        """GtkTreeSelectionForeachFunc
        construct a list sel_list with all selected handles
        """
        handle = store.get_handle_from_iter(iter_)
        if handle is not None:
            sel_list.append(handle)

    def selected_handles(self):
        mlist = []
        if self.selection:
            self.selection.selected_foreach(self.blist, mlist)
        return mlist

    def first_selected(self):
        mlist = []
        self.selection.selected_foreach(self.blist, mlist)
        if mlist:
            return mlist[0]
        else:
            return None

    ####################################################################
    # Signal handlers
    ####################################################################
    def column_clicked(self, obj, data):
        """
        Called when a column is clicked.

        obj     A TreeViewColumn object of the column clicked
        data    The column index
        """
        previous_sort_col = self.sort_col
        previous_sort_order = self.sort_order
        previous_filter = getattr(self, "applied_task_filter", None)
        previous_model = self.model
        previous_search_column = self.list.get_search_column()
        selected_handles = self.selected_handles()
        reversed_model = False
        self.uistate.set_busy_cursor(True)
        cput = perf_counter()
        try:
            self.uistate.push_message(self.dbstate, _("Column clicked, sorting..."))
            same_col = previous_sort_col == data
            if same_col:
                if (
                    self.columns[data].get_sort_order() == Gtk.SortType.DESCENDING
                    or not self.columns[data].get_sort_indicator()
                ):
                    order = Gtk.SortType.ASCENDING
                else:
                    order = Gtk.SortType.DESCENDING
            else:
                order = Gtk.SortType.ASCENDING

            if same_col:
                # activate when https://bugzilla.gnome.org/show_bug.cgi?id=684558
                # is resolved
                if False:
                    self.model.reverse_order()
                else:
                    ## GTK 3.6 rows_reordered not exposed by gi, we need to reconnect
                    ## model to obtain desired effect, but this collapses nodes ...
                    self.set_list_model(None)
                    self.model.reverse_order()
                    reversed_model = True
                    self.set_list_model(self.model)
                self.sort_order = order
            else:
                if not self.search_bar.is_visible():
                    filter_info = (True, self.generic_filter, False)
                else:
                    filter_info = getattr(self, "applied_task_filter", None)
                    if filter_info is None:
                        filter_info = self.search_bar.get_value()
                        if not filter_info[0]:
                            filter_info = (
                                filter_info[0],
                                filter_info[1],
                                filter_info[1][0] in self.exact_search(),
                            )

                new_model = self.make_model(
                    self.dbstate.db,
                    self.uistate,
                    data,
                    order,
                    search=filter_info,
                    sort_map=self.column_order(),
                )
                self.model = new_model
                self.sort_col = data
                self.sort_order = order
                self.applied_task_filter = filter_info
                self.set_list_model(new_model)

            self.__display_column_sort()
            self.restore_selection(selected_handles)
        except Exception as error:
            LOG.exception("Could not sort the record list")
            if reversed_model:
                try:
                    previous_model.reverse_order()
                except Exception:
                    LOG.exception("Could not restore the previous list order")
            self.model = previous_model
            self.sort_col = previous_sort_col
            self.sort_order = previous_sort_order
            self.applied_task_filter = previous_filter
            try:
                self.set_list_model(previous_model)
                self.__display_column_sort()
                self.list.set_search_column(previous_search_column)
                self.restore_selection(selected_handles)
            except Exception:
                LOG.exception("Could not restore the previous record list")
            self._show_sort_error(error, self.uistate.window)
        finally:
            self.uistate.set_busy_cursor(False)

        LOG.debug(
            "   "
            + self.__class__.__name__
            + " column_clicked "
            + str(perf_counter() - cput)
            + " sec"
        )

    @staticmethod
    def _show_sort_error(error: Exception, parent: Any) -> None:
        """Show selectable details after a record-list sort cannot be applied."""
        dialog = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=_("Could not sort this list"),
        )
        details = Gtk.Label(label=str(error))
        details.set_selectable(True)
        details.set_line_wrap(True)
        details.set_xalign(0.0)
        details.set_max_width_chars(90)
        dialog.get_message_area().pack_start(details, True, True, 0)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        dialog.show_all()
        try:
            dialog.run()
        finally:
            dialog.destroy()

    def __display_column_sort(self):
        for i, c in enumerate(self.columns):
            c.set_sort_indicator(i == self.sort_col)
        self.columns[self.sort_col].set_sort_order(self.sort_order)
        visible_columns = [pair for pair in self.column_order() if pair[0]]
        if 0 <= self.sort_col < len(visible_columns):
            self.list.set_search_column(visible_columns[self.sort_col][1])

    def connect_signals(self):
        """
        Connect database signals defined in the signal map.
        """
        for sig in self.signal_map:
            self.callman.add_db_signal(sig, self.signal_map[sig])
        self.callman.add_db_signal("tag-update", self.tag_updated)

    def change_db(self, db):
        """
        Called when the database is changed.
        """
        self.set_list_model(None)
        self._change_db(db)
        self.connect_signals()

        if self.active:
            # force rebuild of the model on build of tree
            self.dirty = True
            self.build_tree()
            self.bookmarks.redraw()
        else:
            self.dirty = True

    def row_changed(self, selection):
        """
        Called with a list selection is changed.

        Check the selected objects in the list and return those that have
        handles attached.  Set the active object to the first item in the
        list. If no row is selected, set the active object to None.
        """
        selected_ids = self.selected_handles()
        if len(selected_ids) > 0:
            # In certain cases the tree models do row updates which result in a
            # selection changed signal to a handle in progress of being
            # deleted.  In these cases we don't want to change the active to
            # non-existant handles.
            if not getattr(self, "_restoring_object_selection", False):
                if hasattr(self.model, "dont_change_active"):
                    if not self.model.dont_change_active:
                        self.change_active(selected_ids[0])
                else:
                    self.change_active(selected_ids[0])

        if len(selected_ids) == 1:
            if self.drag_info():
                self.list.drag_source_set(
                    Gdk.ModifierType.BUTTON1_MASK,
                    [self.drag_info().target()],
                    Gdk.DragAction.COPY,
                )
        elif len(selected_ids) > 1:
            if self.drag_list_info():
                self.list.drag_source_set(
                    Gdk.ModifierType.BUTTON1_MASK,
                    [self.drag_list_info().target()],
                    Gdk.DragAction.COPY,
                )

        if self.uistate.viewmanager.active_page == self:
            self.uistate.modify_statusbar(self.dbstate)

    def row_add(self, handle_list):
        """
        Called when an object is added.
        """
        if self.active or (not self.dirty and not self._dirty_on_change_inactive):
            cput = perf_counter()
            list(map(self.model.add_row_by_handle, handle_list))
            LOG.debug(
                "   "
                + self.__class__.__name__
                + " row_add "
                + str(perf_counter() - cput)
                + " sec"
            )
            if self.active:
                self.uistate.show_filter_results(
                    self.dbstate, self.model.displayed(), self.model.total()
                )
                self.cb_record_header()
        else:
            self.dirty = True

    def row_update(self, handle_list):
        """
        Called when an object is updated.
        """
        if self.model:
            self.model.prev_handle = None
        if self.active or (not self.dirty and not self._dirty_on_change_inactive):
            cput = perf_counter()
            # store selected handles
            self._sel_handles_before_update = self.selected_handles()
            list(map(self.model.update_row_by_handle, handle_list))
            LOG.debug(
                "   "
                + self.__class__.__name__
                + " row_update "
                + str(perf_counter() - cput)
                + " sec"
            )
            # Ensure row is still selected after a change of postion in tree.
            if self._sel_handles_before_update:
                # we can only set one selected again, we take last
                self.goto_handle(self._sel_handles_before_update[-1])
            elif handle_list and not self.selected_handles():
                self.goto_handle(handle_list[-1])
        else:
            self.dirty = True

    def row_delete(self, handle_list):
        """
        Called when an object is deleted.
        """
        if self.active or (not self.dirty and not self._dirty_on_change_inactive):
            cput = perf_counter()
            for hndl in handle_list:
                if hndl != handle_list[-1]:
                    # For multiple deletes, row updates can result in a
                    # selection changed signal to a handle already
                    # deleted.  In these cases we don't want to change the
                    # active to non-existant handles.
                    self.model.dont_change_active = True
                else:
                    # Allow active changed on last item deleted
                    self.model.dont_change_active = False
                self.model.delete_row_by_handle(hndl)
            LOG.debug(
                "   "
                + self.__class__.__name__
                + " row_delete "
                + str(perf_counter() - cput)
                + " sec"
            )
            if self.active:
                self.uistate.show_filter_results(
                    self.dbstate, self.model.displayed(), self.model.total()
                )
                self.cb_record_header()
        else:
            self.dirty = True

    def object_build(self, *args):
        """
        Called when the tree must be rebuilt and bookmarks redrawn.
        """
        self.dirty = True
        if self.active:
            selection_state = self.capture_task_state()
            database = self.dbstate.db
            previous = getattr(self, "_restoring_object_selection", False)
            previous_filter_override = self.task_filter_override
            self._restoring_object_selection = True
            self.task_filter_override = selection_state["filter"]
            try:
                self.bookmarks.redraw()
                self.build_tree()
                if (
                    selection_state["selected"]
                    and self.dbstate.db is database
                    and self.model is not None
                ):
                    self.restore_task_position(selection_state)
            finally:
                self.task_filter_override = previous_filter_override
                self._restoring_object_selection = previous

    def related_update(self, hndl_list):
        """Find handles pointing to the view from a related object update;
        for example if an event update occurs, find person handles referenced
        by that event. Use the created list to perfom row_updates.
        Places need a bit more work, as they could be enclosing other places.
        In addition, for People view the birth/death place name could change.
        So we recursively check places and events until we find our class
        object handle to use for updating rows.
        """
        nav_type = self.navigation_type()
        upd_list = []
        done = set()
        queue = deque(hndl_list)
        while queue:
            hndl = queue.pop()
            if hndl in done:  # make sure we aren't in infinite loop
                continue  # in case places can enclose each other
            done.add(hndl)
            for cl_name, handle in self.dbstate.db.find_backlink_handles(hndl):
                if cl_name == nav_type:
                    upd_list.append(handle)
                    if len(upd_list) > 20:
                        self.dirty = True
                        return
                if cl_name == "Place" or cl_name == "Event" and nav_type == "Person":
                    queue.append(handle)
        if upd_list:
            self.row_update(upd_list)

    def _button_press(self, obj, event):
        """
        Called when a mouse is clicked.
        """
        if not self.dbstate.is_open():
            return False
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            if self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY:
                self.edit(obj)
                return True
            else:
                # Tree
                store, paths = self.selection.get_selected_rows()
                if paths:
                    firstsel = self.model.get_iter(paths[0])
                    handle = self.model.get_handle_from_iter(firstsel)
                    if len(paths) == 1 and handle is None:
                        return self.expand_collapse_tree_branch()
                    else:
                        self.edit(obj)
                        return True
        elif is_right_click(event):
            return self._show_context_menu(obj, event)

        return False

    def cb_popup_menu(self, obj):
        """Open the record context menu for the focused row, when it is a record."""
        if not self.dbstate.is_open() or not self.get_active() or self.model is None:
            return False
        path, _column = obj.get_cursor()
        if path is None:
            return False
        _store, selected_paths = self.selection.get_selected_rows()
        if not selected_paths or not any(
            selected.to_string() == path.to_string() for selected in selected_paths
        ):
            return False
        try:
            iter_ = self.model.get_iter(path)
            if iter_ is None:
                return False
            handle = self.model.get_handle_from_iter(iter_)
        except (ValueError, TypeError):
            return False
        # Group headings are structural rows, not action targets. Do not let a
        # keyboard popup fall back to an older selection on a heading.
        if handle is None:
            return False
        return self._show_context_menu(obj, None, path)

    def _show_context_menu(self, obj, event=None, row_path=None):
        """Build and show the shared native, report and integration menu."""
        if not self.dbstate.is_open():
            return False
        menu_model = self.uimanager.get_widget("Popup")
        if menu_model is None:
            return False

        prefix = "win"
        fragments = []
        actions = []
        selected = self.first_selected()
        if self.QR_CATEGORY != CATEGORY_QR_MISC:
            qr_ui, qr_actions = create_quickreport_menu(
                self.QR_CATEGORY,
                self.dbstate,
                self.uistate,
                selected,
                prefix,
            )
            if self.get_active() and qr_actions:
                actions.extend(qr_actions)
                fragments.append(
                    "<placeholder id='QuickReport'>%s</placeholder>" % qr_ui
                )

            web_ui, web_actions = create_web_connect_menu(
                self.dbstate,
                self.uistate,
                self.navigation_type(),
                selected,
                prefix,
            )
            if self.get_active() and web_actions:
                actions.extend(web_actions)
                fragments.append(web_ui)

        # Keep the old fragments until after they have been removed. This also
        # prevents stale provider/report entries accumulating after repeated
        # keyboard or mouse invocation.
        if self.at_popup_menu:
            self.uimanager.remove_ui(self.at_popup_menu)
        if self.at_popup_action:
            self.uimanager.remove_action_group(self.at_popup_action)
        self.at_popup_action = ActionGroup("AtPopupActions", actions)
        self.uimanager.insert_action_group(self.at_popup_action)
        self.uimanager.add_ui_from_string(fragments)
        self.at_popup_menu = fragments
        self.uimanager.update_menu()

        menu_model = self.uimanager.get_widget("Popup")
        popup_menu = Gtk.Menu.new_from_model(menu_model)
        popup_menu.attach_to_widget(obj, None)
        popup_menu.connect("selection-done", self.cb_context_menu_closed)
        popup_menu.show_all()
        if row_path is not None:
            _path, column = obj.get_cursor()
            if column is None:
                column = next(
                    (item for item in obj.get_columns() if item.get_visible()), None
                )
            if column is None:
                popup_menu.popup_at_widget(
                    obj,
                    Gdk.Gravity.SOUTH_WEST,
                    Gdk.Gravity.NORTH_WEST,
                    None,
                )
            else:
                popup_menu.popup_at_rect(
                    obj.get_bin_window(),
                    obj.get_cell_area(row_path, column),
                    Gdk.Gravity.SOUTH_WEST,
                    Gdk.Gravity.NORTH_WEST,
                    None,
                )
        else:
            popup_menu.popup_at_pointer(event)
        return True

    def cb_context_menu_closed(self, _menu):
        """Return keyboard and pointer menu focus to its owning active list."""
        window = self.list.get_toplevel()
        if (
            self.active
            and self.dbstate.is_open()
            and self.list.get_mapped()
            and window.get_mapped()
            and window.is_active()
        ):
            self.list.grab_focus()

    def _key_press(self, obj, event):
        """
        Called when a key is pressed on a listview
        """
        if not self.dbstate.is_open():
            return False
        if self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY:
            # Flat list
            return self._key_press_flat(obj, event)
        else:
            # Tree
            return self._key_press_tree(obj, event)

    def _key_press_flat(self, obj, event):
        """
        Called when a key is pressed on a flat listview
        ENTER --> edit selection
        """
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.edit(obj)
            return True
        # Custom interactive search
        if Gdk.keyval_to_unicode(event.keyval):
            return self.searchbox.treeview_keypress(obj, event)
        return False

    def _key_press_tree(self, obj, event):
        """
        Called when a key is pressed on a tree listview
        ENTER --> edit selection or open group node
        SHIFT+ENTER --> open group node and all children nodes
        """
        if event.get_state() & Gdk.ModifierType.SHIFT_MASK and event.keyval in (
            Gdk.KEY_Return,
            Gdk.KEY_KP_Enter,
        ):
            store, paths = self.selection.get_selected_rows()
            if paths:
                iter_ = self.model.get_iter(paths[0])
                handle = self.model.get_handle_from_iter(iter_)
                if len(paths) == 1 and handle is None:
                    return self.expand_collapse_tree_branch()
        elif event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            store, paths = self.selection.get_selected_rows()
            if paths:
                iter_ = self.model.get_iter(paths[0])
                handle = self.model.get_handle_from_iter(iter_)
                if len(paths) == 1 and handle is None:
                    return self.expand_collapse_tree()
                else:
                    self.edit(obj)
                    return True
        elif Gdk.keyval_to_unicode(event.keyval):
            # Custom interactive search
            return self.searchbox.treeview_keypress(obj, event)
        return False

    def expand_collapse_tree(self):
        """
        Expand or collapse the selected group node.
        Return True if change done, False otherwise
        """
        store, paths = self.selection.get_selected_rows()
        if paths:
            firstsel = paths[0]
            iter_ = self.model.get_iter(firstsel)
            handle = self.model.get_handle_from_iter(iter_)
            if handle:
                return False
            if self.list.row_expanded(firstsel):
                self.list.collapse_row(firstsel)
            else:
                self.list.expand_row(firstsel, False)
            return True
        return False

    def expand_collapse_tree_branch(self):
        """
        Expand or collapse the selected group node with all children.
        Return True if change done, False otherwise
        """
        store, paths = self.selection.get_selected_rows()
        if paths:
            firstsel = paths[0]
            iter_ = self.model.get_iter(firstsel)
            handle = self.model.get_handle_from_iter(iter_)
            if handle:
                return False
            if self.list.row_expanded(firstsel):
                self.list.collapse_row(firstsel)
            else:
                self.open_branch(None)
            return True
        return False

    def change_page(self):
        """
        Called when a page is changed.
        """
        NavigationView.change_page(self)
        if self.model:
            self.uistate.show_filter_results(
                self.dbstate, self.model.displayed(), self.model.total()
            )
            self.cb_record_header()
        self.uimanager.set_actions_visible(self.edit_action, True)
        self.uimanager.set_actions_sensitive(
            self.edit_action, not self.dbstate.db.readonly
        )

    def on_delete(self):
        """
        Save the column widths when the view is shutdown.
        """
        self.list.save_column_info()
        # The following is used when we change the columns order.
        self.save_column_info()
        self._native_drag_capture = None
        NavigationView.on_delete(self)

    def get_config_name(self):
        """
        Set the associated config name string for the treeview
        """
        assert False, "Must be defined in the subclass"

    def save_column_info(self):
        """
        Save the column widths, order, and view settings
        This is used only when we change the columns order
        """
        widths = self.get_column_widths()
        order = self._config.get("columns.rank")
        size = self._config.get("columns.size")
        vis = self._config.get("columns.visible")
        newsize = []
        index = 0
        for val, size in zip(order, size):
            if val in vis[:-1]:  # don't use last column size, it's wrong
                if widths[index]:
                    size = widths[index]
                index += 1
            newsize.append(size)
        self._config.set("columns.size", newsize)

    ####################################################################
    # Export data
    ####################################################################
    def export(self, *obj):
        chooser = Gtk.FileChooserDialog(
            title=_("Export View as Spreadsheet"),
            transient_for=self.uistate.window,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Save"), Gtk.ResponseType.OK
        )
        # The writer may append a format extension, so confirmation must be
        # performed after resolving the exact destination path below.
        chooser.set_do_overwrite_confirmation(False)

        combobox = Gtk.ComboBoxText()
        label = Gtk.Label(label=_("Format:"))
        label.set_halign(Gtk.Align.END)
        box = Gtk.Box()
        box.pack_start(label, True, True, padding=12)
        box.pack_start(combobox, False, False, 0)
        combobox.append_text(_("CSV"))
        combobox.append_text(_("OpenDocument Spreadsheet"))
        combobox.set_active(0)
        box.show_all()
        chooser.set_extra_widget(box)
        default_dir = config.get("paths.recent-export-dir")
        chooser.set_current_folder(default_dir)

        while True:
            value = chooser.run()
            fn = chooser.get_filename()
            fl = combobox.get_active()
            if value == Gtk.ResponseType.OK:
                if fn:
                    output_path = ListView._resolve_tabbed_export_filename(fn, fl)
                    if os.path.exists(output_path) and not (
                        ListView._confirm_spreadsheet_overwrite(
                            output_path, self.uistate.window
                        )
                    ):
                        continue
                    try:
                        self.write_tabbed_file(output_path, fl)
                    except Exception as error:
                        LOG.exception("Spreadsheet export failed for %s", output_path)
                        ListView._show_spreadsheet_export_error(
                            output_path, error, self.uistate.window
                        )
                        continue
                    chooser.destroy()
                    config.set("paths.recent-export-dir", os.path.split(output_path)[0])
                    return
            else:
                chooser.destroy()
                return

    @staticmethod
    def _resolve_tabbed_export_filename(filename, file_type):
        """Return the exact CSV or ODS filename that its writer will create."""
        extension = ".csv" if file_type == 0 else ".ods"
        if file_type == 0:
            return filename if filename[-4:] == extension else filename + extension
        return filename if filename.endswith(extension) else filename + extension

    @staticmethod
    def _confirm_spreadsheet_overwrite(filename, parent):
        """Ask before replacing the exact resolved spreadsheet destination."""
        dialog = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=_("Replace existing file?"),
        )
        dialog.format_secondary_text(
            _("The file %(file)s already exists. Replace it?") % {"file": filename}
        )
        dialog.set_default_response(Gtk.ResponseType.NO)
        try:
            return dialog.run() == Gtk.ResponseType.YES
        finally:
            dialog.destroy()

    @staticmethod
    def _show_spreadsheet_export_error(
        filename: str, error: Exception, parent: Any
    ) -> None:
        """Show selectable failure details while keeping the save chooser open."""
        dialog = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=_("Spreadsheet export failed"),
        )
        details = Gtk.Label(
            label=(
                _("Destination: %(file)s\nThe destination file may be incomplete.")
                % {"file": filename}
                + "\n\n"
                + _("Details:")
                + "\n"
                + str(error)
            )
        )
        details.set_selectable(True)
        details.set_line_wrap(True)
        details.set_xalign(0.0)
        details.set_max_width_chars(90)
        dialog.get_message_area().pack_start(details, True, True, 0)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        dialog.show_all()
        try:
            dialog.run()
        finally:
            dialog.destroy()

    @staticmethod
    def _spreadsheet_cell_text(columns, column_index, value):
        """Return visible text for a declared markup column."""
        if columns[column_index][1] != MARKUP:
            return value
        try:
            return Pango.parse_markup(value, -1, "\x00")[2]
        except (GLib.Error, TypeError) as error:
            raise ValueError(
                _(
                    "The %(column)s column contains malformed markup and "
                    "cannot be exported."
                )
                % {"column": columns[column_index][0]}
            ) from error

    def write_tabbed_file(self, name, type):
        """
        Write a tabbed file to the specified name.

        The output file type is determined by the type variable.
        """
        from gramps.gen.utils.docgen import CSVTab, ODSTab

        ofile = None
        data_cols = [pair[1] for pair in self.column_order() if pair[0]]

        column_names = [self.COLUMNS[i][0] for i in data_cols]
        if type == 0:
            ofile = CSVTab(len(column_names))
        else:
            ofile = ODSTab(len(column_names))

        try:
            ofile.open(name)
            ofile.start_page()
            ofile.start_row()

            # Headings
            if self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY:
                headings = column_names
            else:
                levels = self.model.get_tree_levels()
                headings = levels + column_names[1:]
                data_cols = data_cols[1:]

            list(map(ofile.write_cell, headings))
            ofile.end_row()

            if self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY:
                # Flat model
                for row in self.model:
                    ofile.start_row()
                    for index in data_cols:
                        ofile.write_cell(
                            ListView._spreadsheet_cell_text(
                                self.COLUMNS, index, row[index]
                            )
                        )
                    ofile.end_row()
            else:
                # Tree model
                iter_ = self.model.get_iter_first()
                if iter_:
                    self.write_node(iter_, len(levels), [], ofile, data_cols)

            ofile.end_page()
            ofile.close()
        except Exception:
            try:
                ofile.abort()
            except Exception:
                LOG.exception("Could not clean up failed spreadsheet export")
            raise

    def write_node(self, iter_, depth, level, ofile, data_cols):
        while iter_:
            label = self.model.get_value(iter_, 0)
            label = ListView._spreadsheet_cell_text(self.COLUMNS, 0, label)
            new_level = level + [label]
            if self.model.get_handle_from_iter(iter_):
                ofile.start_row()
                padded_level = new_level + [""] * (depth - len(new_level))
                list(map(ofile.write_cell, padded_level))
                for index in data_cols:
                    value = self.model.get_value(iter_, index)
                    value = ListView._spreadsheet_cell_text(self.COLUMNS, index, value)
                    ofile.write_cell(value)
                ofile.end_row()

            first_child = self.model.iter_children(iter_)
            self.write_node(first_child, depth, new_level, ofile, data_cols)

            iter_ = self.model.iter_next(iter_)

    ####################################################################
    # Template functions
    ####################################################################
    @abstractmethod
    def edit(self, *obj):
        """
        Template function to allow the editing of the selected object
        """

    @abstractmethod
    def remove(self, *obj):
        """
        Template function to allow the removal of an object by its handle
        """

    @abstractmethod
    def add(self, *obj):
        """
        Template function to allow the adding of a new object
        """

    @abstractmethod
    def merge(self, *obj):
        """
        Template function to allow the merger of two objects.
        """

    def open_all_nodes(self, *obj):
        """
        Method for Treeviews to open all groups
        obj: for use of method in event callback
        """
        self.uistate.status_text(_("Updating display..."))
        self.uistate.set_busy_cursor(True)

        self.list.expand_all()

        self.uistate.set_busy_cursor(False)
        self.uistate.modify_statusbar(self.dbstate)

    def close_all_nodes(self, *obj):
        """
        Method for Treeviews to close all groups
        obj: for use of method in event callback
        """
        self.list.collapse_all()

    def open_branch(self, *obj):
        """
        Expand the selected branches and all children.
        obj: for use of method in event callback
        """
        self.uistate.status_text(_("Updating display..."))
        self.uistate.set_busy_cursor(True)

        store, selected = self.selection.get_selected_rows()
        for path in selected:
            self.list.expand_row(path, False)

        self.uistate.set_busy_cursor(False)
        self.uistate.modify_statusbar(self.dbstate)

    def close_branch(self, *obj):
        """
        Collapse the selected branches.
        :param obj: not used, present only to allow the use of the method in
            event callback
        """
        store, selected = self.selection.get_selected_rows()
        for path in selected:
            self.list.collapse_row(path)

    def can_configure(self):
        """
        See :class:`~gui.views.pageview.PageView
        :return: bool
        """
        return True

    def config_connect(self):
        """
        Overwriten from  :class:`~gui.views.pageview.PageView method
        This method will be called after the ini file is initialized,
        use it to monitor changes in the ini file
        """
        # func = self.config_callback(self.build_tree)
        # self._config.connect('columns.visible', func)
        # self._config.connect('columns.rank', func)
        pass

    def _get_configure_page_funcs(self):
        """
        Return a list of functions that create gtk elements to use in the
        notebook pages of the Configure dialog

        :return: list of functions
        """

        def columnpage(configdialog: Any) -> tuple[str, ColumnOrder]:
            """Bind draft/recovery actions to this exact view and open tree."""
            flat = self.model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY
            column_names = [col[0] for col in self.COLUMNS]
            database = self.dbstate.db
            path = database.get_dbname()
            schema = tuple(self.COLUMNS)

            def available() -> bool:
                """Reject a retired owner without following a replacement view."""
                return (
                    configdialog.window.get_visible()
                    and self.active
                    and self.dbstate.db is database
                    and database.is_open()
                    and database.get_dbname() == path
                    and tuple(self.COLUMNS) == schema
                )

            def cb_apply_columns(proposal: dict) -> str:
                """Apply pixel widths and order through the retained native state."""
                if not available():
                    return _(
                        "Return to the original list and tree before applying these columns."
                    )
                layout = self.capture_layout()
                layout.update(
                    {
                        "rank": list(proposal["columns.rank"]),
                        "visible": list(proposal["columns.visible"]),
                        "widths": list(proposal["columns.size"]),
                        "sort": proposal["columns.visible"][0],
                        "direction": int(Gtk.SortType.ASCENDING),
                    }
                )
                return self.apply_layout(layout, persist=False)

            def cb_read_columns() -> dict:
                """Read current pixel widths only from the original owner."""
                if not available():
                    return {
                        "error": _(
                            "Return to the original list and tree before reloading its columns."
                        )
                    }
                return {"widths": self.get_column_widths()}

            return _("Columns"), ColumnOrder(
                self._config,
                column_names,
                self.get_column_widths(),
                self.set_column_order,
                tree=not flat,
                resizable=self.list,
                apply_columns=cb_apply_columns,
                read_columns=cb_read_columns,
            )

        def csvdialect(configdialog):
            return _("CSV Dialect"), CsvDialect()

        return [columnpage, csvdialect]
