#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2003-2006  Donald N. Allingham
#               2009-2011  Gary Burton
#               2025       Steve Youngs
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

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
from typing import AbstractSet, Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import Pango

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from ..managedwindow import ManagedWindow
from ..filters import SearchBar
from ..glade import Glade
from ..widgets.interactivesearchbox import InteractiveSearchBox
from ..display import display_help
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError
from gramps.gen.filters import GenericFilter
from gramps.gen.lib.tableobj import TableObject
from gramps.gen.types import AnyHandle
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.gui.widgets.multitreeview import MultiTreeView

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# BaseSelector
#
# -------------------------------------------------------------------------
class BaseSelector(ManagedWindow):
    """Base class for the selectors, showing a dialog from which to select
    one of the primary objects
    """

    NONE = -1
    TEXT = 0
    MARKUP = 1
    IMAGE = 2

    WIKI_HELP_PAGE: str
    WIKI_HELP_SEC: str

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[Any] | None = None,
        search_or_filter: (
            tuple[int, str] | GenericFilter | None
        ) = None,  # tuple[search_index, search_string]
        skip: AbstractSet[str] | None = None,
        show_search_bar: bool = True,
        default: Any = None,
        allow_multiple_selection: bool = False,
    ) -> None:
        """Set up the dialog with the dbstate and uistate, track of parent
        windows for ManagedWindow, initial filter for the model, skip with
        set of handles to skip in the view, and search_bar to show the
        SearchBar at the top or not.
        """
        # Set window title, some selectors may set self.title in their __init__
        if not hasattr(self, "title"):
            self.title = self.get_window_title()

        if track is None:
            track = []
        ManagedWindow.__init__(self, uistate, track, self)

        self.renderer = Gtk.CellRendererText()
        self.track_ref_for_deletion("renderer")
        self.renderer.set_property("ellipsize", Pango.EllipsizeMode.END)

        self.db = dbstate.db
        self.dbstate = dbstate
        self._original_path = self.db.get_dbname()
        self._retired = False
        self._building = False
        self._request_serial = 0
        self._pending_request: tuple[tuple, int, Gtk.SortType] | None = None
        self._applied_search: tuple | None = None
        self._prepared_search: tuple | None = None
        self._applied_text = ""
        self._publishing_model = False
        self._db_signals = []
        self.tree: PersistentTreeView | None = None
        self.model = None

        self.glade = Glade()

        window = self.glade.toplevel
        title_label = self.glade.get_object("title")
        vbox = self.glade.get_object("select_person_vbox")
        objectlist = self.glade.get_object("plist")
        _config_name = self.get_config_name()
        self.allow_multiple_selection = allow_multiple_selection
        self.tree = (
            MultiTreeView(self.uistate, _config_name)
            if self.allow_multiple_selection
            else PersistentTreeView(self.uistate, _config_name)
        )
        if self.allow_multiple_selection:
            self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        scrolledwindow = self.glade.get_object("scrolledwindow33")
        scrolledwindow.remove(objectlist)
        scrolledwindow.add(self.tree)
        self.tree.get_accessible().set_name(self.title)
        self.tree.set_headers_visible(True)
        self.tree.set_headers_clickable(True)
        self.tree.connect("row-activated", self._on_row_activated)
        self.tree.grab_focus()
        self.define_help_button(
            self.glade.get_object("help"), self.WIKI_HELP_PAGE, self.WIKI_HELP_SEC
        )

        # connect to signal for custom interactive-search
        self.searchbox = InteractiveSearchBox(self.tree)
        self.tree.connect("key-press-event", self.searchbox.treeview_keypress)

        # add the search bar
        self.search_bar: SearchBar | None = SearchBar(
            dbstate,
            uistate,
            self.cb_apply_search,
            apply_prepare=self.cb_prepare_search,
        )
        search_box = self.search_bar.build()
        self.setup_searches()
        if isinstance(search_or_filter, GenericFilter):
            self.search_bar.append_filter(search_or_filter.name, search_or_filter)
            self.search_bar.search_list.set_active(
                self.search_bar.search_model.iter_n_children(None) - 1
            )
        elif isinstance(search_or_filter, tuple):
            self.search_bar.search_list.set_active(search_or_filter[0])
            self.search_bar.search_text.set_text(search_or_filter[1])
        vbox.pack_start(search_box, False, False, 0)
        vbox.reorder_child(search_box, 1)
        self._initial_search: tuple | None = self._capture_search()

        self.status = Gtk.Label()
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_xalign(0)
        self.status.set_no_show_all(True)
        vbox.pack_start(self.status, False, False, 0)
        self.retry_button = Gtk.Button.new_with_mnemonic(_("_Retry Last Request"))
        self.retry_button.set_no_show_all(True)
        self.retry_button.connect("clicked", self.cb_retry_request)
        vbox.pack_start(self.retry_button, False, False, 0)

        self.set_window(window, title_label, self.title)

        # set up sorting
        self.sort_col = 0
        self.setupcols = True
        self.columns: list[Gtk.TreeViewColumn] = []
        self._column_indices: list[int] = []
        self.sortorder = Gtk.SortType.ASCENDING

        self.skip_list = skip if skip is not None else set()
        self.selection = self.tree.get_selection()
        self.track_ref_for_deletion("selection")

        self._local_init()
        self._set_size()
        self._db_signals = [
            dbstate.connect("no-database", self.cb_tree_retired),
            dbstate.connect("database-changed", self.cb_tree_retired),
        ]

        self.show()
        # show or hide search bar?
        self.set_show_search_bar(show_search_bar)
        while Gtk.events_pending():
            Gtk.main_iteration()
            if self._retired:
                return
        self.build_tree()
        if self._retired:
            return
        loading = self.glade.get_object("loading")
        loading.hide()

        if default and not self._retired:
            self.goto_handle(default)

    def goto_handle(self, handle):
        """
        Goto the correct row.
        """
        if self._retired or self.model is None:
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
                            self.tree.expand_row(expand_path, False)

            # Select active object
            path = self.model.get_path(iter_)
            self.selection.unselect_all()
            self.selection.select_path(path)
            self.tree.scroll_to_cell(path, None, 1, 0.5, 0)
        else:
            self.selection.unselect_all()

    def add_columns(self, tree: Gtk.TreeView) -> None:
        """Retain declared native columns and their original sort indices."""
        tree.set_fixed_height_mode(True)
        titles = self.get_column_titles()
        for ix, item in enumerate(titles):
            if item[2] == BaseSelector.NONE:
                continue
            elif item[2] == BaseSelector.TEXT:
                column = Gtk.TreeViewColumn(item[0], self.renderer, text=item[3])
            elif item[2] == BaseSelector.MARKUP:
                column = Gtk.TreeViewColumn(item[0], self.renderer, markup=item[3])
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(item[1])
            column.set_resizable(True)
            # connect click
            column.connect("clicked", self.column_clicked, ix)
            column.set_clickable(True)
            ##column.set_sort_column_id(ix) # model has its own sort implemented
            self.columns.append(column)
            self._column_indices.append(ix)
            tree.append_column(column)

    def build_menu_names(self, obj):
        return (self.title, None)

    def get_selected_ids(self):
        mlist = []
        self.selection.selected_foreach(self.select_function, mlist)
        return mlist

    def first_selected(self):
        """first selected entry in the Selector tree"""
        mlist = []
        self.selection.selected_foreach(self.select_function, mlist)
        return mlist[0] if mlist else None

    def select_function(self, store, path, iter_, id_list):
        handle = store.get_handle_from_iter(iter_)
        id_list.append(handle)

    def run(self) -> TableObject | list[TableObject] | None:
        """Return complete native objects only from the original open tree."""
        while not self._retired:
            val = self.window.run()
            if self._retired:
                return None
            if val != Gtk.ResponseType.OK:
                self.close()
                return None
            if not self._tree_available():
                self.close()
                return None
            if self._building:
                continue
            try:
                identities = self._selected_identities()
                results: list[TableObject] = []
                for identity in identities:
                    record = self.resolve_identity(identity)
                    if record is None:
                        raise HandleError(
                            _("A selected record is no longer available.")
                        )
                    results.append(record)
                if not self._tree_available():
                    self.close()
                    return None
                if identities != self._selected_identities():
                    raise HandleError(
                        _("The selection changed while records were read.")
                    )
            except Exception:
                if self._retired:
                    return None
                self._show_failure(
                    _(
                        "The complete selection could not be read. No records were returned. "
                        "Choose OK to retry reading, or Find/Clear to refresh the results."
                    )
                )
                continue
            result = (
                results
                if self.allow_multiple_selection
                else (results[0] if results else None)
            )
            self.close()
            return result
        return None

    def _on_row_activated(self, treeview, path, view_col):
        if not self._retired and not self._building:
            self.window.response(Gtk.ResponseType.OK)

    def _local_init(self):
        # define selector-specific init routine
        pass

    def get_window_title(self):
        assert False, "Must be defined in the subclass"

    def get_model_class(self):
        assert False, "Must be defined in the subclass"

    def get_column_titles(self):
        """
        Defines the columns to show in the selector. Must be defined in the
        subclasses.
        :returns: a list of tuples with four entries. The four entries should
                be:
                0: column header string,
                1: column width,
                2: TEXT, MARKUP or IMAGE,
                3: column in the model that must be used.
        """
        raise NotImplementedError

    def get_from_handle_func(self):
        assert False, "Must be defined in the subclass"

    def set_show_search_bar(self, value):
        """make the search bar at the top shown"""
        self.show_search_bar = value
        if not self.search_bar:
            return
        if self.show_search_bar:
            self.search_bar.show()
        else:
            self.search_bar.hide()

    def column_order(self):
        """
        returns a tuple indicating the column order of the model
        """
        return [(1, row[3], row[1], row[0]) for row in self.get_column_titles()]

    def exact_search(self):
        """
        Returns a tuple indicating columns requiring an exact search
        """
        return ()

    def setup_searches(self):
        """
        Builds the default searches and add them to the search bar.
        """
        cols = [
            (pair[3], pair[1], pair[1] in self.exact_search())
            for pair in self.column_order()
            if pair[0]
        ]
        self.search_bar.setup_searches(cols)

    def build_tree(self) -> None:
        """Refresh the last applied query without applying the visible draft."""
        search = self._applied_search or self._initial_search
        self._replace_results(search, self.sort_col, self.sortorder)

    def _capture_search(self) -> tuple:
        """Capture the full native Find value, including exact-match policy."""
        if self.search_bar is None:
            raise HandleError(_("The selector is closed."))
        search = self.search_bar.get_value()
        if search[0]:
            return search
        return (search[0], search[1], search[1][0] in self.exact_search())

    def cb_prepare_search(self) -> bool:
        """Capture Find before native status updates can service other events."""
        if self._retired or self.search_bar is None:
            return False
        try:
            self._prepared_search = self._capture_search()
        except Exception:
            if self._retired or self.search_bar is None:
                return False
            self.search_bar.apply_text = self._applied_text
            self.search_bar.find_button.set_sensitive(True)
            self._show_failure(
                _("The Find choice could not be read. Choose Find to retry.")
            )
            return False
        return True

    def cb_apply_search(self) -> None:
        """Apply the explicitly captured query while retaining unsent drafts."""
        if not self._retired and self._prepared_search is not None:
            self._replace_results(self._prepared_search, self.sort_col, self.sortorder)

    def cb_retry_request(self, button: Gtk.Button) -> None:
        """Retry the exact unsuccessful query and sort without changing drafts."""
        if self._pending_request is not None and not self._retired:
            self._replace_results(*self._pending_request)

    def _tree_available(self) -> bool:
        """Check the originating tree and path without following a replacement."""
        if self._retired or self.dbstate.db is not self.db:
            return False
        return self.db.is_open() and self.db.get_dbname() == self._original_path

    def row_identity(
        self, model: Any, iter_: Gtk.TreeIter
    ) -> tuple[str | None, AnyHandle | None]:
        """Return the native type discriminator and handle of a record row."""
        return (None, model.get_handle_from_iter(iter_))

    def resolve_identity(
        self, identity: tuple[str | None, AnyHandle]
    ) -> TableObject | None:
        """Resolve a native record using the subclass's existing getter."""
        return self.get_from_handle_func()(identity[1])

    def _selected_identities(self) -> list[tuple]:
        """Capture every marked native record, excluding non-record groups."""
        model, paths = self.selection.get_selected_rows()
        if model is None:
            return []
        identities = [self.row_identity(model, model.get_iter(path)) for path in paths]
        return [identity for identity in identities if identity[1]]

    def _row_key(self, model: Any, path: Gtk.TreePath) -> tuple:
        """Identify record rows and stable native group references."""
        iter_ = model.get_iter(path)
        identity = self.row_identity(model, iter_)
        if identity[1]:
            return ("record", identity)
        if hasattr(model, "get_node_from_iter"):
            return ("group", model.get_node_from_iter(iter_).ref)
        return ("path", tuple(path.get_indices()))

    def _path_for_key(self, model: Any, key: tuple | None) -> Gtk.TreePath | None:
        """Locate a surviving typed row without selecting or scrolling it."""
        if key is None:
            return None
        if key[0] == "record":
            iter_ = model.get_iter_from_handle(key[1][1])
            if iter_ is not None and self.row_identity(model, iter_) == key[1]:
                return model.get_path(iter_)
        elif key[0] == "group" and hasattr(model, "tree"):
            node = model.tree.get(key[1])
            if node is not None and not node.handle:
                return model.get_path(model._get_iter(node))
        return None

    def _capture_view(self) -> dict:
        """Capture all marks, expanded groups, cursor and viewport anchor."""
        if self.tree is None:
            raise HandleError(_("The selector is closed."))
        state: dict[str, Any] = {
            "selected": [],
            "expanded": [],
            "cursor": None,
            "top": None,
        }
        state["horizontal"] = self.tree.get_hadjustment().get_value()
        state["vertical"] = self.tree.get_vadjustment().get_value()
        if self.model is None:
            return state
        model, paths = self.selection.get_selected_rows()
        state["selected"] = [self._row_key(model, path) for path in paths]
        self.tree.map_expanded_rows(self.cb_capture_expansion, state["expanded"])
        path, column = self.tree.get_cursor()
        if path is not None:
            state["cursor"] = (self._row_key(self.model, path), column)
        visible = self.tree.get_visible_range()
        if visible:
            state["top"] = self._row_key(self.model, visible[0])
        return state

    def cb_capture_expansion(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, keys: list
    ) -> None:
        """Capture expanded native rows without retaining model iterators."""
        keys.append(self._row_key(self.model, path))

    def _restore_view(self, state: dict) -> None:
        """Restore every surviving mark independently of the keyboard cursor."""
        if self.tree is None:
            return
        for key in state["expanded"]:
            path = self._path_for_key(self.model, key)
            if path is not None:
                self.tree.expand_to_path(path)
                self.tree.expand_row(path, False)
        cursor = state["cursor"]
        if cursor is not None:
            path = self._path_for_key(self.model, cursor[0])
            if path is not None:
                self.tree.expand_to_path(path)
                self.tree.set_cursor(path, cursor[1], False)
        self.selection.unselect_all()
        for key in state["selected"]:
            path = self._path_for_key(self.model, key)
            if path is not None:
                self.tree.expand_to_path(path)
                self.selection.select_path(path)
        path = self._path_for_key(self.model, state["top"])
        if path is not None:
            self.tree.scroll_to_cell(path, None, True, 0.0, 0.0)
        else:
            self.tree.get_vadjustment().set_value(state["vertical"])
        self.tree.get_hadjustment().set_value(state["horizontal"])

    def _show_failure(self, message: str) -> None:
        """Retain local readable recovery without exposing record/error text."""
        self.status.set_text(message)
        self.status.show()
        if self._pending_request is not None:
            self.retry_button.show()

    def _set_sort_display(self, show: bool) -> None:
        """Publish sort arrows and typeahead's native model column together."""
        if self.tree is None:
            return
        for column in self.columns:
            column.set_sort_indicator(False)
        if show:
            active = self.columns[self._column_indices.index(self.sort_col)]
            active.set_sort_indicator(True)
            active.set_sort_order(self.sortorder)
        self.tree.set_search_column(self.column_order()[self.sort_col][1])

    def _replace_results(
        self, search: tuple | None, sort_col: int, order: Gtk.SortType
    ) -> bool:
        """Prepare a complete replacement before publishing query/sort/marks."""
        if (
            not self._tree_available()
            or search is None
            or self.tree is None
            or self.search_bar is None
        ):
            return False
        self._request_serial += 1
        request = self._request_serial
        self._pending_request = (search, sort_col, order)
        if self._building:
            self.search_bar.apply_text = self._applied_text
            self.search_bar.find_button.set_sensitive(True)
            self._show_failure(
                _(
                    "The current reading is still being prepared. Retry the last request afterwards."
                )
            )
            return False
        candidate = None
        old = self.model
        previous_sort = (self.sort_col, self.sortorder)
        show_sort = not self.setupcols
        state = None
        self._building = True
        self._publishing_model = False
        try:
            skip = set(self.skip_list)
            candidate = self.get_model_class()(
                self.db,
                self.uistate,
                sort_col,
                order,
                sort_map=self.column_order(),
                skip=skip,
                search=search,
            )
            if not self._tree_available():
                self._destroy_model(candidate)
                candidate = None
                return False
            if request != self._request_serial or skip != set(self.skip_list):
                self._destroy_model(candidate)
                candidate = None
                self._show_failure(
                    _(
                        "The request changed during preparation. Retry Last Request to prepare the current choice."
                    )
                )
                return False
            # Capture current marks after synchronous builders have finished.
            state = self._capture_view()
            if not self.columns:
                self.add_columns(self.tree)
            self._publishing_model = True
            self.model = candidate
            self.tree.set_model(candidate)
            self.sort_col, self.sortorder = sort_col, order
            self.tree.restore_column_size()
            self._set_sort_display(show_sort)
            self._restore_view(state)
            if not self._tree_available() or request != self._request_serial:
                raise HandleError(
                    _("The request changed while results were published.")
                )
            self._applied_search = search
            self._applied_text = "" if search[0] else search[1][1]
            self.search_bar.apply_text = self._applied_text
            self.setupcols = False
            self._pending_request = None
            self.status.hide()
            self.retry_button.hide()
        except Exception:
            if not self._retired:
                self._publishing_model = True
                self.model = old
                self.sort_col, self.sortorder = previous_sort
                self.tree.set_model(old)
                if self.columns:
                    self._set_sort_display(show_sort)
                if state is not None and old is not None:
                    self._restore_view(state)
                self.search_bar.apply_text = self._applied_text
                self.search_bar.find_button.set_sensitive(True)
                self._show_failure(
                    _(
                        "The replacement results could not be prepared. The preceding results, "
                        "applied Find choice, sort and surviving marks remain. Retry Last Request "
                        "retries this query/sort; Find applies the current draft."
                    )
                )
            if candidate is not None:
                self._destroy_model(candidate)
            return False
        finally:
            self._publishing_model = False
            self._building = False
            if state is not None and not self._retired:
                self.selection_published()
        self._destroy_model(old)
        return True

    def selection_published(self) -> None:
        """Allow native subclasses to refresh a complete restored selection."""

    def _destroy_model(self, model: Any) -> None:
        """Retire an unused model without discarding current usable results."""
        if model is None or getattr(model, "_selector_destroyed", False):
            return
        model._selector_destroyed = True
        if hasattr(model, "destroy"):
            try:
                model.destroy()
            except Exception:
                LOG.warning("Selector model retirement did not finish")

    def get_config_name(self):
        assert False, "Must be defined in the subclass"

    def column_clicked(self, obj: Gtk.TreeViewColumn, data: int) -> bool:
        """Sort only applied results, publishing direction after success."""
        if self._retired:
            return True
        if self.sort_col != data:
            order = Gtk.SortType.ASCENDING
        else:
            if (
                obj.get_sort_order() == Gtk.SortType.DESCENDING
                or not obj.get_sort_indicator()
            ):
                order = Gtk.SortType.ASCENDING
            else:
                order = Gtk.SortType.DESCENDING
        search = self._applied_search or self._initial_search
        self._replace_results(search, data, order)

        return True

    def clear_model(self) -> None:
        """Detach and retire the selector's current native model."""
        if self.model is not None:
            self.tree.set_model(None)
            self._destroy_model(self.model)
            self.model = None

    def _cleanup_on_exit(self) -> None:
        """Unset all things that can block garbage collection.
        Finalize rest
        """
        self.clear_model()
        self.db = None
        self.tree = None
        self.columns.clear()
        if self.search_bar is not None:
            self.search_bar.destroy()
            self.search_bar.search_model.clear()
            self.search_bar.search_text.set_text("")
            self.search_bar = None
        self.dbstate = None
        self._original_path = None
        self._applied_text = ""

    def cb_tree_retired(self, *args: Any) -> None:
        """Retire results and private draft context with the original tree."""
        self.close()

    def close(self, *obj: Any) -> None:
        """Disconnect original-tree observers and retire all selector models."""
        if self._retired:
            return
        self._retired = True
        self._request_serial += 1
        self._pending_request = None
        self._applied_search = None
        self._prepared_search = None
        self._initial_search = None
        for signal in self._db_signals:
            self.dbstate.disconnect(signal)
        self._db_signals.clear()
        self.window.response(Gtk.ResponseType.CANCEL)
        try:
            ManagedWindow.close(self)
        finally:
            self._cleanup_on_exit()

    def define_help_button(self, button, webpage="", section=""):
        """Setup to deal with help button"""
        button.connect("clicked", lambda x: display_help(webpage, section))
