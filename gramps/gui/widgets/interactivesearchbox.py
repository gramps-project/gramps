#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright(C) 2014  Bastien Jacquet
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
from gramps.gen.const import GRAMPS_LOCALE as glocale

"""
GtkWidget showing a box for interactive-search in Gtk.TreeView
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import logging
import unicodedata

_LOG = logging.getLogger(".widgets.interactivesearch")

# -------------------------------------------------------------------------
#
# GTK modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk, Gdk, GLib, Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..utils import match_primary_mask, get_display_size

# -------------------------------------------------------------------------
#
# InteractiveSearchBox class
#
# -------------------------------------------------------------------------


class InteractiveSearchBox:
    """
    Mainly adapted from gtktreeview.c
    """

    _SEARCH_DIALOG_TIMEOUT = 5000
    _SEARCH_DIALOG_LAUNCH_TIMEOUT = 150

    def __init__(self, treeview, markup_columns=()):
        self._treeview = treeview
        self._markup_columns = frozenset(markup_columns)
        self._search_window = None
        self._search_entry = None
        self._search_entry_changed_id = 0
        self.__disable_popdown = False
        self._entry_flush_timeout = None
        self._entry_launchsearch_timeout = None
        self.__selected_search_result = 0
        self._search_cache_model = None
        self._search_cache_query = None
        self._search_cache_column = None
        self._search_cache_matches = []
        self._search_cache_next_path = None
        self._search_cache_exhausted = False
        self._search_cache_handlers = []
        self._treeview_handlers = []
        connect = getattr(treeview, "connect", None)
        if callable(connect):
            self._treeview_handlers = [
                connect("notify::model", self.cb_treeview_search_state_changed),
                connect("notify::search-column", self.cb_treeview_search_state_changed),
                connect("destroy", self.cb_treeview_destroy),
            ]
        # Disable builtin interactive search by intercepting CTRL-F instead.
        # self._treeview.connect('start-interactive-search',
        #                       self.start_interactive_search)

    def treeview_keypress(self, obj, event):
        """
        function handling keypresses from the treeview
        for the typeahead find capabilities
        """
        if not Gdk.keyval_to_unicode(event.keyval):
            return False
        if self._key_cancels_search(event.keyval):
            return False
        self.ensure_interactive_directory()

        # Make a copy of the current text
        old_text = self._search_entry.get_text()

        popup_menu_id = self._search_entry.connect("popup-menu", lambda x: True)

        # Move the entry off screen
        width, height = get_display_size(self._treeview)
        self._search_window.move(width + 1, height + 1)
        self._search_window.show()

        # Send the event to the window.  If the preedit_changed signal is
        # emitted during this event, we will set self.__imcontext_changed
        new_event = Gdk.Event.copy(event)
        new_event.window = self._search_window.get_window()
        self._search_window.realize()
        self.__imcontext_changed = False
        retval = self._search_window.event(new_event)
        self._search_window.hide()

        self._search_entry.disconnect(popup_menu_id)

        # Intercept CTRL+F keybinding because Gtk do not allow to _replace_ it.
        if match_primary_mask(event.state) and event.keyval in [Gdk.KEY_f, Gdk.KEY_F]:
            self.__imcontext_changed = True
            # self.real_start_interactive_search(event.get_device(), True)

        # We check to make sure that the entry tried to handle the text,
        # and that the text has changed.
        new_text = self._search_entry.get_text()
        text_modified = old_text != new_text
        if self.__imcontext_changed or (  # we're in a preedit
            retval and text_modified
        ):  # ...or the text was modified
            self.real_start_interactive_search(event.get_device(), False)
            self._treeview.grab_focus()
            return True
        else:
            self._search_entry.set_text("")
            return False

    def _preedit_changed(self, im_context, tree_view):
        self.__imcontext_changed = 1
        if self._entry_flush_timeout:
            GLib.source_remove(self._entry_flush_timeout)
            self._entry_flush_timeout = GLib.timeout_add(
                self._SEARCH_DIALOG_TIMEOUT, self.cb_entry_flush_timeout
            )

    def ensure_interactive_directory(self):
        toplevel = self._treeview.get_toplevel()
        if self._search_window:
            if toplevel.has_group():
                toplevel.get_group().add_window(self._search_window)
            elif self._search_window.has_group():
                self._search_window.get_group().remove_window(self._search_window)
            return

        self._search_window = Gtk.Window(type=Gtk.WindowType.POPUP)
        if toplevel.has_group():
            toplevel.get_group().add_window(self._search_window)
        self._search_window.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self._search_window.set_modal(True)
        self._search_window.connect("delete-event", self._delete_event)
        self._search_window.connect("key-press-event", self._key_press_event)
        self._search_window.connect("button-press-event", self._button_press_event)
        self._search_window.connect("scroll-event", self._scroll_event)
        frame = Gtk.Frame()
        frame.set_shadow_type(Gtk.ShadowType.ETCHED_IN)
        frame.show()
        self._search_window.add(frame)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.show()
        frame.add(vbox)
        vbox.set_border_width(3)

        """ add entry """
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.show()
        self._search_entry.connect("populate-popup", self._disable_popdown)
        self._search_entry.connect("activate", self._activate)
        self._search_entry.connect("preedit-changed", self._preedit_changed)

        vbox.add(self._search_entry)
        self._search_entry.realize()

    def real_start_interactive_search(self, device, keybinding):
        """
        Pops up the interactive search entry.  If keybinding is TRUE then
        the user started this by typing the start_interactive_search
        keybinding. Otherwise, it came from just typing
        """
        if self._search_window.get_visible():
            return True
        self.ensure_interactive_directory()
        if keybinding:
            self._search_entry.set_text("")
        self._position_func()
        self._search_window.show()
        if self._search_entry_changed_id == 0:
            self._search_entry_changed_id = self._search_entry.connect(
                "changed", self.delayed_changed
            )

        # Grab focus without selecting all the text
        self._search_entry.grab_focus()
        self._search_entry.set_position(-1)
        # send focus-in event
        event = Gdk.Event()
        event.type = Gdk.EventType.FOCUS_CHANGE
        event.focus_change.in_ = True
        event.focus_change.window = self._search_window.get_window()
        self._search_entry.emit("focus-in-event", event)
        # search first matching iter
        self.delayed_changed(self._search_entry)
        # uncomment when deleting delayed_changed
        # self.search_init(self._search_entry)
        return True

    def cb_entry_flush_timeout(self):
        event = Gdk.Event()
        event.type = Gdk.EventType.FOCUS_CHANGE
        event.focus_change.in_ = True
        event.focus_change.window = self._treeview.get_window()
        self._dialog_hide(event)
        self._entry_flush_timeout = 0
        return False

    def delayed_changed(self, obj):
        """
        This permits to start the search only a short delay after last keypress
        This becomes useless with Gtk 3.10 Gtk.SearchEntry, which has a
        'search-changed' signal.
        """
        # renew flush timeout
        self._renew_flush_timeout()
        # renew search timeout
        if self._entry_launchsearch_timeout:
            GLib.source_remove(self._entry_launchsearch_timeout)
        self._entry_launchsearch_timeout = GLib.timeout_add(
            self._SEARCH_DIALOG_LAUNCH_TIMEOUT, self.search_init
        )

    def search_init(self):
        """
        This is the function performing the search
        """
        self._entry_launchsearch_timeout = 0
        self._clear_search_cache()
        self.__selected_search_result = 0
        text = self._search_entry.get_text()
        if not text:
            return False

        model = self._treeview.get_model()
        if not model:
            return False
        selection = self._treeview.get_selection()
        # disable flush timeout while searching
        if self._entry_flush_timeout:
            GLib.source_remove(self._entry_flush_timeout)
            self._entry_flush_timeout = 0
        # search
        # cursor_path = self._treeview.get_cursor()[0]
        # model.get_iter(cursor_path)
        found = self._search_cached_match(model, selection, text, 0)
        if found is None:
            start_iter = model.get_iter_first()
            found = self.search_iter(selection, start_iter, text, 0, 1)
        if found:
            self.__selected_search_result = 1
        # renew flush timeout
        self._renew_flush_timeout()
        return found

    def _renew_flush_timeout(self):
        if self._entry_flush_timeout:
            GLib.source_remove(self._entry_flush_timeout)
        self._entry_flush_timeout = GLib.timeout_add(
            self._SEARCH_DIALOG_TIMEOUT, self.cb_entry_flush_timeout
        )

    def _move(self, up=False):
        if self._entry_launchsearch_timeout:
            GLib.source_remove(self._entry_launchsearch_timeout)
            self._entry_launchsearch_timeout = 0
            return self.search_init()

        text = self._search_entry.get_text()
        if not text:
            return False

        if up and self.__selected_search_result == 1:
            return False

        model = self._treeview.get_model()
        selection = self._treeview.get_selection()
        # disable flush timeout while searching
        if self._entry_flush_timeout:
            GLib.source_remove(self._entry_flush_timeout)
            self._entry_flush_timeout = 0
        # search
        start_count = self.__selected_search_result + (-1 if up else 1)
        requested_index = start_count - 1
        cached_match = self._search_cached_match(
            model, selection, text, requested_index
        )
        if cached_match is None:
            start_iter = model.get_iter_first()
            if not self.search_iter(selection, start_iter, text, 0, start_count):
                if self.__selected_search_result:
                    self.search_iter(
                        selection,
                        start_iter,
                        text,
                        0,
                        self.__selected_search_result,
                    )
                return False
        elif not cached_match:
            return False
        self.__selected_search_result += -1 if up else 1
        return True

    def _clear_search_cache(self):
        """Disconnect mutation signals and discard cached paths."""
        model = self._search_cache_model
        if model is not None:
            for handler_id in self._search_cache_handlers:
                try:
                    model.disconnect(handler_id)
                except (AttributeError, RuntimeError, TypeError):
                    pass
        self._search_cache_model = None
        self._search_cache_query = None
        self._search_cache_column = None
        self._search_cache_matches = []
        self._search_cache_next_path = None
        self._search_cache_exhausted = False
        self._search_cache_handlers = []

    def cb_invalidate_search_cache(self, *_args):
        """Drop paths after any row or ordering mutation."""
        self.invalidate_search_cache()

    def invalidate_search_cache(self) -> None:
        """Discard cached matches after the model or its ordering changes."""
        self._clear_search_cache()
        self.__selected_search_result = 0

    def cb_treeview_search_state_changed(self, *_args):
        """Reset cached paths when GTK changes the model or search column."""
        self.invalidate_search_cache()

    def cb_treeview_destroy(self, treeview):
        """Release cache and view signal handlers before tree teardown."""
        self.invalidate_search_cache()
        for handler_id in self._treeview_handlers:
            try:
                treeview.disconnect(handler_id)
            except (AttributeError, RuntimeError, TypeError):
                pass
        self._treeview_handlers = []

    @staticmethod
    def _next_model_iter(model, iter_):
        """Return the next depth-first row in a list or tree model."""
        if model.iter_has_child(iter_):
            return model.iter_children(iter_)
        while iter_:
            next_iter = model.iter_next(iter_)
            if next_iter:
                return next_iter
            iter_ = model.iter_parent(iter_)
        return None

    def _start_search_cache(self, model, text, search_column):
        """Enable lazy path caching only for models with GTK mutation signals."""
        self._clear_search_cache()
        signal_names = (
            "row-changed",
            "row-inserted",
            "row-deleted",
            "rows-reordered",
            "row-has-child-toggled",
        )
        handlers = []
        try:
            for signal_name in signal_names:
                handlers.append(
                    model.connect(signal_name, self.cb_invalidate_search_cache)
                )
            first_iter = model.get_iter_first()
            self._search_cache_model = model
            self._search_cache_query = self.normalize_search_text(text)
            self._search_cache_column = search_column
            self._search_cache_handlers = handlers
            if first_iter:
                self._search_cache_next_path = model.get_path(first_iter).copy()
            else:
                self._search_cache_exhausted = True
            return True
        except (AttributeError, RuntimeError, TypeError):
            for handler_id in handlers:
                try:
                    model.disconnect(handler_id)
                except (AttributeError, RuntimeError, TypeError):
                    pass
            self._clear_search_cache()
            return False

    def _search_cached_match(self, model, selection, text, match_index):
        """Find a requested match while retaining only rows already visited."""
        search_column = self._treeview.get_search_column()
        query = self.normalize_search_text(text)
        if (
            self._search_cache_model is not model
            or self._search_cache_query != query
            or self._search_cache_column != search_column
        ):
            if not self._start_search_cache(model, text, search_column):
                return None

        while (
            len(self._search_cache_matches) <= match_index
            and not self._search_cache_exhausted
        ):
            path = self._search_cache_next_path
            if path is None:
                self._search_cache_exhausted = True
                break
            iter_ = model.get_iter(path)
            if iter_ is None:
                self.cb_invalidate_search_cache()
                return None
            next_iter = self._next_model_iter(model, iter_)
            self._search_cache_next_path = (
                model.get_path(next_iter).copy() if next_iter else None
            )
            if self.search_equal_func(
                model,
                search_column,
                text,
                iter_,
                search_column in self._markup_columns,
            ):
                self._search_cache_matches.append(path.copy())

        if not 0 <= match_index < len(self._search_cache_matches):
            return False
        found_path = self._search_cache_matches[match_index]
        self._treeview.expand_to_path(found_path)
        self._treeview.scroll_to_cell(found_path, None, 1, 0.5, 0)
        selection.select_path(found_path)
        self._treeview.set_cursor(found_path)
        return True
        # renew flush timeout
        self._renew_flush_timeout()
        return

    def _activate(self, obj):
        self.cb_entry_flush_timeout()
        # If we have a row selected and it's the cursor row, we activate
        # the row XXX

    #         if self._cursor_node and \
    #             self._cursor_node.set_flag(Gtk.GTK_RBNODE_IS_SELECTED):
    #             path = _gtk_tree_path_new_from_rbtree(
    #                            tree_view->priv->cursor_tree,
    #                            tree_view->priv->cursor_node)
    #             gtk_tree_view_row_activated(tree_view, path,
    #                                         tree_view->priv->focus_column)

    def _button_press_event(self, obj, event):
        if not obj:
            return
        # keyb_device = event.device
        event = Gdk.Event()
        event.type = Gdk.EventType.FOCUS_CHANGE
        event.focus_change.in_ = True
        event.focus_change.window = self._treeview.get_window()
        self._dialog_hide(event)

    def _disable_popdown(self, obj, menu):
        self.__disable_popdown = 1
        menu.connect("hide", self._enable_popdown)

    def _enable_popdown(self, obj):
        self._timeout_enable_popdown = GLib.timeout_add(
            self._SEARCH_DIALOG_TIMEOUT, self._real_search_enable_popdown
        )

    def _real_search_enable_popdown(self):
        self.__disable_popdown = 0

    def _delete_event(self, obj, event):
        if not obj:
            return
        self._dialog_hide(None)

    def _scroll_event(self, obj, event):
        retval = False
        if event.direction == Gdk.ScrollDirection.UP:
            self._move(True)
            retval = True
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self._move(False)
            retval = True
        if retval:
            self._renew_flush_timeout()

    def _key_cancels_search(self, keyval):
        return keyval in [
            Gdk.KEY_Escape,
            Gdk.KEY_Tab,
            Gdk.KEY_KP_Tab,
            Gdk.KEY_ISO_Left_Tab,
        ]

    def _key_press_event(self, widget, event):
        retval = False
        # close window and cancel the search
        if self._key_cancels_search(event.keyval):
            self.cb_entry_flush_timeout()
            return True
        # Launch search
        if event.keyval in [Gdk.KEY_Return, Gdk.KEY_KP_Enter]:
            if self._entry_launchsearch_timeout:
                GLib.source_remove(self._entry_launchsearch_timeout)
                self._entry_launchsearch_timeout = 0
            self.search_init()
            retval = True

        default_accel = widget.get_modifier_mask(Gdk.ModifierIntent.PRIMARY_ACCELERATOR)
        # select previous matching iter
        if (event.keyval in [Gdk.KEY_Up, Gdk.KEY_KP_Up]) or (
            (
                (event.state & (default_accel | Gdk.ModifierType.SHIFT_MASK))
                == (default_accel | Gdk.ModifierType.SHIFT_MASK)
            )
            and (event.keyval in [Gdk.KEY_g, Gdk.KEY_G])
        ):
            if not self._move(True):
                widget.error_bell()
            retval = True

        # select next matching iter
        if (event.keyval in [Gdk.KEY_Down, Gdk.KEY_KP_Down]) or (
            (
                (event.state & (default_accel | Gdk.ModifierType.SHIFT_MASK))
                == (default_accel)
            )
            and (event.keyval in [Gdk.KEY_g, Gdk.KEY_G])
        ):
            if not self._move(False):
                widget.error_bell()
            retval = True

        # renew the flush timeout
        if retval:
            self._renew_flush_timeout()
        return retval

    def _dialog_hide(self, event):
        if self.__disable_popdown:
            return
        if self._search_entry_changed_id:
            self._search_entry.disconnect(self._search_entry_changed_id)
            self._search_entry_changed_id = 0
        if self._entry_flush_timeout:
            GLib.source_remove(self._entry_flush_timeout)
            self._entry_flush_timeout = 0
        if self._entry_launchsearch_timeout:
            GLib.source_remove(self._entry_launchsearch_timeout)
            self._entry_launchsearch_timeout = 0
        if self._search_window.get_visible():
            # send focus-in event
            self._search_entry.emit("focus-out-event", event)
            self._search_window.hide()
            self._search_entry.set_text("")
            self._treeview.emit("focus-in-event", event)
        self.__selected_search_result = 0
        self._clear_search_cache()

    def _position_func(self, userdata=None):
        tree_window = self._treeview.get_window()
        s_width, s_height = get_display_size(tree_window)

        self._search_window.realize()
        ret, tree_x, tree_y = tree_window.get_origin()
        tree_width = tree_window.get_width()
        tree_height = tree_window.get_height()
        _, requisition = self._search_window.get_preferred_size()

        if tree_x + tree_width > s_width:
            x = s_width - requisition.width
        elif tree_x + tree_width - requisition.width < 0:
            x = 0
        else:
            x = tree_x + tree_width - requisition.width

        if tree_y + tree_height + requisition.height > s_height:
            y = s_height - requisition.height
        elif tree_y + tree_height < 0:  # isn't really possible ...
            y = 0
        else:
            y = tree_y + tree_height

        self._search_window.move(x, y)

    def search_iter_slow(self, selection, cur_iter, text, count, n):
        """
        Standard row-by-row search through all rows
        Should work for both List/Tree models
        Both expanded and collapsed rows are searched.
        """
        model = self._treeview.get_model()
        search_column = self._treeview.get_search_column()
        is_tree = not (model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY)
        while True:
            if not cur_iter:  # can happen on empty list
                return False
            if self.search_equal_func(
                model,
                search_column,
                text,
                cur_iter,
                search_column in self._markup_columns,
            ):
                count += 1
                if count == n:
                    found_path = model.get_path(cur_iter)
                    self._treeview.expand_to_path(found_path)
                    self._treeview.scroll_to_cell(found_path, None, 1, 0.5, 0)
                    selection.select_path(found_path)
                    self._treeview.set_cursor(found_path)
                    return True

            if is_tree and model.iter_has_child(cur_iter):
                cur_iter = model.iter_children(cur_iter)
            else:
                done = False
                while True:  # search iter of next row
                    next_iter = model.iter_next(cur_iter)
                    if next_iter:
                        cur_iter = next_iter
                        done = True
                    else:
                        cur_iter = model.iter_parent(cur_iter)
                        if not cur_iter:
                            # we've run out of tree, done with this func
                            return False
                    if done:
                        break
        return False

    @staticmethod
    def search_equal_func(model, search_column, text, cur_iter, is_markup=False):
        value = model.get_value(cur_iter, search_column)
        if is_markup:
            try:
                value = Pango.parse_markup(value, -1, "\x00")[2]
            except (GLib.Error, TypeError):
                return False
        key1 = InteractiveSearchBox.normalize_search_text(value)
        key2 = InteractiveSearchBox.normalize_search_text(text)
        return key1.startswith(key2)

    @staticmethod
    def normalize_search_text(text):
        """Normalize canonically equivalent text for case-insensitive search."""
        return unicodedata.normalize("NFC", text).casefold()

    def search_iter(self, selection, cur_iter, text, count, n):
        model = self._treeview.get_model()
        is_listonly = model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY
        compatible = getattr(model, "search_sort_compatible", None)
        normalized_compatible = getattr(
            model, "search_normalized_sort_compatible", None
        )
        if (
            is_listonly
            and hasattr(model, "node_map")
            and self._treeview.get_search_column() not in self._markup_columns
            and callable(compatible)
            and compatible(self._treeview.get_search_column())
            and callable(normalized_compatible)
            and normalized_compatible(self._treeview.get_search_column())
        ):
            return self.search_iter_sorted_column_flat(
                selection, cur_iter, text, count, n
            )
        else:
            return self.search_iter_slow(selection, cur_iter, text, count, n)

    def search_iter_sorted_column_flat(self, selection, cur_iter, text, count, n):
        """
        Search among the currently set search-column for a cell starting with
        text
        It assumes that this column is currently sorted, and as
        a LIST_ONLY view it therefore contains index2hndl = model.node_map._index2hndl
        which is a _sorted_ list of (sortkey, handle) tuples
        """
        model = self._treeview.get_model()
        search_column = self._treeview.get_search_column()
        is_tree = not (model.get_flags() & Gtk.TreeModelFlags.LIST_ONLY)

        # If there is a sort_key index, let's use it
        if not is_tree and hasattr(model, "node_map"):
            import bisect

            node_map = model.node_map
            index2hndl = node_map._index2hndl

            # create lookup key from the appropriate sort_func
            # TODO: explicitely announce the data->sortkey func in models
            # sort_key = model.sort_func(text)
            sort_key = glocale.sort_key(self.normalize_search_text(text))
            srtkey_hndl = (sort_key, "")
            first_index = bisect.bisect_left(index2hndl, srtkey_hndl)
            # If the insertion point is at the tail, no match is possible.
            if first_index == len(index2hndl):
                return False

            # Matching sort keys are contiguous. Convert each internal index
            # to its displayed path so reverse sorting follows visible order.
            matches = []
            for index in range(first_index, len(index2hndl)):
                display_path = node_map.real_path(index)
                if not self.normalize_search_text(
                    model[display_path][search_column]
                ).startswith(self.normalize_search_text(text)):
                    break
                matches.append(display_path)

            match_index = n - count - 1
            if not 0 <= match_index < len(matches):
                return False

            matches.sort()
            display_path = matches[match_index]
            found_path = Gtk.TreePath((display_path,))
            self._treeview.scroll_to_cell(found_path, None, 1, 0.5, 0)
            selection.select_path(found_path)
            self._treeview.set_cursor(found_path)
            return True
        return False
