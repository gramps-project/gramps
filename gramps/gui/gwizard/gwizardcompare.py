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
Shared base class of the GWizard compare window. Not a window users open.

The window users see is GWizardFileMergeCompareWindow, in
gwizard_filemerge_compare.py: describe the feature from that module. Its
left panel lists every person in the incoming file. Its right panel is a
list of only the tree people similar to the person selected on the left,
closest first, with a match percentage. It is not a view of the whole
Family Tree, and it has no surname groups to expand.

This module holds what that window is built from: the two panels, the
detail sections beneath them, the toolbar, the difference list, and the
Merge and Add as New actions. The older right panel, which listed the whole
tree and scrolled along with the left one, is replaced by the subclass; the
methods that only served it say "Replaced" in their docstrings.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import difflib
import os
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import Pango
from gi.repository import GLib
from gi.repository import Gdk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.lib import Person
from gramps.gen.constfunc import has_display
from gramps.gen.errors import HandleError
from gramps.gen.gwizard.gwizardgedcom import EXTRA_KINDS, GedGWizard
from gramps.gen.gwizard.gwizard_base import (
    CandidateMatcher,
    is_empty_event,
    safe_get_event,
    safe_get_family,
    safe_get_person,
    safe_get_place,
    safe_get_source,
    vital_event_ref,
)
from gramps.gen.soundex import soundex
from gramps.gen.types import AnyHandle, PersonHandle
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.const import GRAMPS_LOCALE as glocale

try:
    from gramps.gen.fs.utils.attributes import get_fsftid
except ImportError:  # Gramps < 6.1 has no gramps.gen.fs package

    def get_fsftid(gr_obj: Any) -> str:
        """Return the ``_FSFTID`` attribute value, else ``""``."""
        if not gr_obj:
            return ""
        try:
            attrs = (
                gr_obj.get_attribute_list()
                if hasattr(gr_obj, "get_attribute_list")
                else getattr(gr_obj, "attribute_list", []) or []
            )
        except Exception:
            return ""
        for attr in attrs or []:
            try:
                type_names = []
                attr_type = attr.get_type()
                for getter in ("xml_str", "__str__"):
                    try:
                        value = (
                            attr_type.xml_str()
                            if getter == "xml_str"
                            else str(attr_type)
                        )
                        if value:
                            type_names.append(str(value))
                    except Exception:
                        continue
                if "_FSFTID" in type_names:
                    return attr.get_value() or ""
            except Exception:
                continue
        return ""


from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.dialog import ErrorDialog
from gramps.gui.gwizard.gwizard_filemerge_launcher import truncate_display_name

# -------------------------------------------------------------------------
#
# Log
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(__name__)

_ = glocale.translation.gettext

# Category definitions: (key, title, iter method)
CATEGORIES = [
    ("person", _("People"), "iter_person_handles"),
    ("family", _("Families"), "iter_family_handles"),
    ("event", _("Events"), "iter_event_handles"),
    ("place", _("Places"), "iter_place_handles"),
    ("source", _("Sources"), "iter_source_handles"),
    ("repository", _("Repositories"), "iter_repository_handles"),
    ("media", _("Media"), "iter_media_handles"),
    ("note", _("Notes"), "iter_note_handles"),
]


# ------------------------------------------------------------
#
# Progress meter (no-op when GTK is unavailable)
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# _Progress
#
# ------------------------------------------------------------
class _Progress:
    """Show a Gramps progress meter for one pass over ``total`` items."""

    def __init__(self, title: str, total: int, parent: Any = None) -> None:
        """Open the progress meter when a display is available."""
        self.meter: Any = None
        if not has_display():
            return
        try:
            from gramps.gui.utils import ProgressMeter

            self.meter = ProgressMeter(title, can_cancel=False, parent=parent)
            self.meter.set_pass(title, max(int(total), 1), ProgressMeter.MODE_FRACTION)
        except Exception:
            self.meter = None

    def step(self) -> None:
        """Advance the meter by one."""
        if self.meter is not None:
            try:
                self.meter.step()
            except Exception:
                pass

    def close(self) -> None:
        """Close the meter."""
        if self.meter is not None:
            try:
                self.meter.close()
            except Exception:
                pass
            self.meter = None


# ------------------------------------------------------------
#
# GWizardCompareWindow
#
# ------------------------------------------------------------
class GWizardCompareWindow(ManagedWindow, Gtk.Window):
    """
    Base class of GWizardFileMergeCompareWindow, the compare window users
    see (gwizard_filemerge_compare.py); never opened itself.

    Provides the incoming people (left), the details of the two people being
    compared, Previous/Next between the incoming people that differ or have
    no match, Not a Match, Add as New, and Merge, which opens the
    field-by-field merge dialog. The subclass adds the match settings bar
    and fills the right panel with the tree people similar to the selected
    incoming person.
    """

    # Default match threshold – can be overridden by a configuration file or
    # command‑line option in the future. Raising it from the historic 0.5 to
    # 0.7 reduces false‑positive matches that rely solely on Soundex surname
    # similarity.
    match_threshold: float = 0.7

    def __init__(
        self,
        uistate: Any,
        dbstate: Any,
        gwizard: GedGWizard,
        parent: Gtk.Window | None = None,
    ) -> None:
        """
        Initialize the comparison window.

        :param uistate: Active Gramps UI state manager.
        :param dbstate: Active Gramps DB state manager.
        :param gwizard: A GedGWizard instance whose connect and load steps
            have already been run (source_db present in its context).
        :param parent: Parent window.
        """
        source_db = gwizard.context.get("source_db")
        if source_db is None:
            raise HandleError(_("No source database available for comparison"))

        Gtk.Window.__init__(self)
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.set_window(self, None, _("GWizard Compare"), isWindow=True)

        self.dbstate = dbstate
        self.gwizard = gwizard
        self._progress_parent = parent
        self.source_db: Any = source_db
        self.current_category = "person"
        self.diff_list: list[dict[str, Any]] = []
        self.diff_index = -1
        self.source_index: dict[PersonHandle, str] = {}
        self.target_index: dict[PersonHandle, str] = {}
        self._syncing = False
        self._rejected: dict[PersonHandle, set[PersonHandle]] = {}
        # True once the user has resized/maximized the window themselves, so the
        # state handler stops undoing their deliberate maximize. Must be
        # initialised before cb_window_state_changed can read it.
        self._user_resized = False

        self.set_title(_("GWizard Compare"))
        # Generous default size. The real size is fitted to the screen once
        # the window is mapped (see cb_fit_window_to_screen), which also undoes
        # any maximized state inherited from a maximized parent window.
        self.set_default_size(1600, 810)
        if parent:
            self.set_transient_for(parent)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add(outer)

        outer.pack_start(self._build_toolbar(), False, False, 0)

        main_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        main_box.set_border_width(6)
        outer.pack_start(main_box, True, True, 0)

        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        main_box.pack_start(self.paned, True, True, 0)

        source_path = gwizard.context.get("gedcom_path")
        incoming_title = _("Incoming GEDCOM")
        if source_path:
            filename = truncate_display_name(
                os.path.basename(source_path), max_length=60, preserve_extension=True
            )
            incoming_title = _("Incoming GEDCOM: %s") % filename
        tree_name = truncate_display_name(dbstate.db.get_dbname(), max_length=60)
        current_title = _("Current Family Tree: %s") % tree_name
        self.left_panel = self._build_panel(incoming_title)
        self.right_panel = self._build_panel(current_title)
        self.paned.pack1(self.left_panel["frame"], True, False)
        self.paned.pack2(self.right_panel["frame"], True, False)
        # Split the two panels exactly in half once the window has been
        # allocated its real size.
        self._paned_positioned = False
        self.paned.connect("size-allocate", self.cb_paned_size_allocate)

        # Selection-based sync: when a row is selected in one panel, sync the
        # other panel to show the matched counterpart (if any).
        self._syncing_selection = False
        self.left_panel["tree"].get_selection().connect(
            "changed", self.cb_left_selection_changed
        )
        self.right_panel["tree"].get_selection().connect(
            "changed", self.cb_right_selection_changed
        )

        # Scroll-based sync (debounced): sync after scrolling stops briefly
        # to avoid freezing on large databases.
        self._syncing_scroll = False
        self._scroll_debounce_id: int | None = None
        # Set while Prev/Next (or any other programmatic jump) is placing
        # both panels, until the rows are revealed once GTK has laid the
        # lists out. Scroll events in that window are the jump's own and
        # must not trigger a scroll sync that moves a panel again.
        self._suppress_scroll_sync = False
        self._reveal_idle_id: int | None = None
        self.connect("delete-event", self.cb_delete_event)
        # Fit the window to the screen once it is first mapped, and undo any
        # maximized/fullscreen state the window manager inherits from a
        # maximized transient parent. We hook window-state-event (rather than a
        # timer retry) because GTK emits it right after the maximize actually
        # happens, so is_maximized() is accurate and we never fight the WM
        # blindly (see cb_window_state_changed).
        self.connect("map-event", self.cb_map_event)
        self.connect("window-state-event", self.cb_window_state_changed)
        left_vadj = self.left_panel["scrolled"].get_vadjustment()
        right_vadj = self.right_panel["scrolled"].get_vadjustment()
        left_hadj = self.left_panel["scrolled"].get_hadjustment()
        right_hadj = self.right_panel["scrolled"].get_hadjustment()

        left_vadj.connect("value-changed", self.cb_left_vscroll_changed)
        right_vadj.connect("value-changed", self.cb_right_vscroll_changed)
        left_hadj.connect("value-changed", self.cb_left_hscroll_changed)
        right_hadj.connect("value-changed", self.cb_right_hscroll_changed)

        # The window compares with the tree it was opened for, so it closes
        # when that tree is closed or another one is opened.
        self._dbstate_keys = [
            dbstate.connect("database-changed", self.cb_database_changed)
        ]

        self.select_category("person")

    def cb_database_changed(self, *_args: Any) -> None:
        """Close the window once its tree is no longer the open one."""
        if not self._dbstate_keys:
            return
        if self.dbstate.db is self.gwizard.db and self.dbstate.is_open():
            return  # the same tree announced again (after an import, say)
        self._cancel_pending_scroll_sync()
        self._cancel_pending_reveal()
        self.close()

    def clean_up(self) -> None:
        """Stop listening for database changes when the window closes."""
        keys, self._dbstate_keys = self._dbstate_keys, []
        for key in keys:
            self.dbstate.disconnect(key)
        ManagedWindow.clean_up(self)

    def cb_map_event(self, *_args: Any) -> bool:
        """
        Handle the window's first ``map-event``.

        Fitting must wait until the window manager has finished mapping the
        window and applying any state inherited from a transient parent, so
        the real work is deferred to an idle callback.

        :returns: ``False`` so the signal handler does not stop propagation.
        :rtype: bool
        """
        GLib.idle_add(self.cb_fit_window_to_screen)
        return False

    def cb_window_state_changed(self, _widget: Gtk.Widget, event: Any) -> bool:
        """
        Undo a maximized/fullscreened state inherited from a transient parent.

        On Windows a transient window inherits its parent's maximized state, so
        the compare window opens filling the screen and ``set_default_size`` is
        ignored. GTK emits ``window-state-event`` right *after* the maximize is
        applied, so this handler can react to it deterministically (unlike a
        timer retry, which cannot know when the WM is done) and restore our
        intended size. We only act when the maximize/fullscreen bit is actually
        set, and ignore state changes the user triggers themselves.

        :param _widget: The window (unused).
        :param event: The ``Gdk.EventWindowState`` describing the state change.
        :returns: ``False`` so the signal handler does not stop propagation.
        :rtype: bool
        """
        try:
            new_state = event.new_window_state
        except Exception:
            return False

        maximized = (
            bool(new_state & Gdk.WindowState.MAXIMIZED)
            if hasattr(Gdk, "WindowState")
            else False
        )
        fullscreen = (
            bool(new_state & Gdk.WindowState.FULLSCREEN)
            if hasattr(Gdk, "WindowState")
            else False
        )
        if not (maximized or fullscreen):
            return False

        if self._user_resized:
            # The user deliberately maximized it after it opened; respect that.
            return False

        # Undo the inherited maximize/fullscreen and re-apply our fitted size.
        self.unmaximize()
        self.unfullscreen()
        self.cb_fit_window_to_screen()
        return False

    def cb_fit_window_to_screen(self, *_args: Any) -> bool:
        """
        Fit the window to the monitor's usable area once it has been mapped.

        The window is given a generous default size, but two things can make
        it fill the screen regardless of that default:

        * This window is transient for the main Gramps window. On Windows a
          transient window inherits the parent's *maximized* state, so it opens
          filling the screen and ``set_default_size`` is ignored. That inherited
          maximize is undone by :meth:`cb_window_state_changed`.
        * On small or HiDPI displays the default size can be taller than the
          usable screen area, pushing the bottom off-screen.

        This method resizes the window to the default size clamped to the work
        area of the monitor it appears on, leaving a small margin. It is a
        no-op while the window is still maximized/fullscreened so it never
        fights the window manager.

        :returns: ``False`` (this runs as a one-shot idle callback).
        :rtype: bool
        """
        # If the window is (still) maximized or fullscreen, resizing now would
        # be ignored by the WM; leave the sizing to the state handler which
        # calls back in once the maximize has been undone.
        #
        # Note: Gtk.Window.is_fullscreen() is not available on every GTK3 build
        # (it is absent in 3.24.x on Windows), so fullscreen is read from the
        # underlying Gdk.Window state bitmask, consistent with
        # cb_window_state_changed, rather than via a missing convenience method.
        maximized = self.is_maximized()
        fullscreen = False
        gdk_window = Gtk.Widget.get_window(self)
        if gdk_window is not None and hasattr(Gdk, "WindowState"):
            state = gdk_window.get_state()
            maximized = maximized or bool(state & Gdk.WindowState.MAXIMIZED)
            fullscreen = bool(state & Gdk.WindowState.FULLSCREEN)
        if maximized or fullscreen:
            return False

        try:
            # ``gdk_window`` was resolved above for the state check; reuse it
            # for the monitor lookup. ManagedWindow overrides get_window to
            # return the window itself, so Gtk.Widget.get_window is required
            # here to get the real Gdk.Window for the monitor APIs.
            monitor = None
            if gdk_window is not None:
                display = self.get_display()
                monitor = display.get_monitor_at_window(gdk_window)
            if monitor is None:
                display = self.get_display()
                monitor = display.get_primary_monitor()
            if monitor is None:
                LOG.info(
                    "Compare window fit: no monitor found; size=%s", self.get_size()
                )
                return False
            geometry = (
                monitor.get_workarea()
                if hasattr(monitor, "get_workarea")
                else monitor.get_geometry()
            )

            usable_w = max(320, geometry.width - 40)
            usable_h = max(240, geometry.height - 80)
            width, height = self.get_default_size()
            new_w = min(width, usable_w)
            new_h = min(height, usable_h)
            LOG.info(
                "Compare window fit: monitor=%dx%d usable=%dx%d target=%dx%d "
                "current=%s maximized=%s",
                geometry.width,
                geometry.height,
                usable_w,
                usable_h,
                new_w,
                new_h,
                self.get_size(),
                self.is_maximized(),
            )
            self.resize(new_w, new_h)
        except Exception:  # pragma: no cover - depends on the GTK/display setup
            LOG.warning("Unable to clamp compare window size", exc_info=True)

        # The initial fit has completed (or at least been attempted); from now
        # on a maximized window-state change is the user's own action and must
        # not be undone by cb_window_state_changed.
        self._user_resized = True
        return False

    # ------------------------------------------------------------------
    # Data population
    # ------------------------------------------------------------------
    def select_category(self, category: str, select_first: bool = True) -> None:
        """
        Switch both panels to the given category and repopulate them.

        :param category: One of the category keys in CATEGORIES.
        :param select_first: Select the first difference afterwards. A
            caller that selects a row of its own right after the rebuild
            passes False, so the lists do not jump to the first difference
            on the way.
        """
        self.current_category = category
        self.diff_list = []
        self.diff_index = -1

        left_store = self.left_panel["store"]
        right_store = self.right_panel["store"]
        left_store.clear()
        right_store.clear()

        try:
            if category == "person":
                self._populate_people(left_store, right_store)
            else:
                self._populate_generic(category, left_store, right_store)
        except Exception as e:
            LOG.error("Failed to populate category %s: %s", category, e)
            ErrorDialog(_("Populate Failed"), str(e), parent=self)

        self._update_diff_status()
        # Select and scroll to the first difference. The mirror logic in
        # _highlight_diff also positions the other panel (matched person,
        # or its alphabetical insertion point when missing).
        if select_first:
            self._select_first_diff()

    def _scroll_trees_top(self) -> bool:
        """
        Scroll both panel tree views back to the top row.

        If the tree views are not realized yet (window still being
        mapped), reschedule until they are.

        :returns: False when done, True to reschedule the idle callback.
        """
        all_realized = True
        for panel in (self.left_panel, self.right_panel):
            tree = panel["tree"]
            if not tree.get_realized():
                all_realized = False
                continue
            try:
                tree.scroll_to_point(0, 0)
            except Exception:
                LOG.debug("scroll_to_point failed", exc_info=True)
        return not all_realized

    def _person_group_name(self, db: Any, person: Person) -> str:
        """
        Return the "Group As" surname for a person, the same way the main
        Gramps People view groups people.
        """
        try:
            group = name_displayer.name_grouping_data(db, person.primary_name)
        except Exception:
            group = ""
        if not group:
            surname_list = person.get_primary_name().surname_list
            group = surname_list[0].surname if surname_list else "???"
        return group

    @staticmethod
    def _row_sort_key(store: Gtk.TreeStore, iter_: Gtk.TreeIter) -> tuple[str, str]:
        """
        Return the (group, name) sort key of a row in a people TreeStore.
        Group rows get an empty second element so they sort before their
        own children.
        """
        name = store.get_value(iter_, 1) or ""
        parent = store.iter_parent(iter_)
        if parent is None:
            return (name, "")
        group = store.get_value(parent, 1) or ""
        return (group, name)

    def _find_insertion_path(self, store: Any, target: tuple[str, str]) -> Any:
        """Find the insertion path by walking every row (including children)."""
        best_path: Gtk.TreePath | None = None
        last_path: Gtk.TreePath | None = None

        def cb_visit(_model: Any, path: Gtk.TreePath, iter_: Gtk.TreeIter) -> bool:
            """Note the first row that sorts after the new one; keep walking."""
            nonlocal best_path, last_path
            last_path = path.copy()
            key = self._row_sort_key(store, iter_)
            probe = (key[0].lower(), key[1].lower())
            if best_path is None and probe >= target:
                best_path = path.copy()
            return False

        store.foreach(cb_visit)
        if best_path is None:
            best_path = last_path
        return best_path

    def _scroll_to_position(
        self,
        panel: dict[str, Any],
        group: str = "",
        name_str: str = "",
    ) -> None:
        """
        Scroll to the alphabetical insertion point without selecting it.

        Leaves the panel's selection cleared so an unmatched person can
        be added as new instead of looking like a matched pair.
        """
        store = panel["store"]
        target = (group.lower(), name_str.lower())
        best_path = self._find_insertion_path(store, target)
        if best_path is None:
            best_path = None
        selection = panel["tree"].get_selection()
        selection.unselect_all()
        panel["reveal_path"] = best_path
        if best_path is not None:
            panel["tree"].scroll_to_cell(best_path, None, False, 0, 0)

    def _select_person_or_position(
        self,
        panel: dict[str, Any],
        handle: PersonHandle | None,
        group: str = "",
        name_str: str = "",
    ) -> None:
        """
        Select the row for the given handle. When the handle is missing
        (or None), select the row at the alphabetical insertion point of
        (group, name_str) — the first row that sorts at or after it — so
        the viewer is positioned where the person would be added.
        """
        store = panel["store"]
        if handle and self._select_handle(panel, handle):
            return

        # The TreeStore is sorted, so iteration order matches the view.
        target = (group.lower(), name_str.lower())
        best_path = self._find_insertion_path(store, target)
        panel["reveal_path"] = best_path
        if best_path is not None:
            panel["tree"].set_cursor(best_path)
            panel["tree"].scroll_to_cell(best_path, None, False, 0, 0)

    def cb_paned_size_allocate(self, widget: Gtk.Widget, allocation: Any) -> None:
        """
        Centre the paned divider so both panels get the same width.
        """
        if not self._paned_positioned and allocation is not None:
            self._paned_positioned = True
            self.paned.set_position(allocation.width // 2)

    def _populate_people(
        self, left_store: Gtk.TreeStore, right_store: Gtk.TreeStore
    ) -> None:
        """
        Populate both people lists as surname-grouped trees (like the
        main Gramps People view) and compute the difference list.

        Replaced in GWizardFileMergeCompareWindow: only the left panel lists
        everyone there; the right one lists the similar people.
        """
        target_db = self.dbstate.db
        source_db = self.source_db
        matcher = CandidateMatcher(target_db)
        self._source_profiles: dict[str, Any] = {}

        # Remember each store's surname group rows and person rows while
        # filling it, so adding a person and marking differences do not have
        # to search every row. A TreeStore's iters stay valid while it is
        # sorted and expanded.
        n_source = source_db.get_number_of_people()
        n_target = target_db.get_number_of_people()
        progress = _Progress(
            str(_("Loading people")), n_source + n_target, self._progress_parent
        )
        try:
            for store, db, index, overwrite in (
                (left_store, source_db, self.source_index, True),
                (right_store, target_db, self.target_index, False),
            ):
                group_cache: dict[str, Gtk.TreeIter] = {}
                row_iters: dict[str, Gtk.TreeIter] = {}
                for handle in db.iter_person_handles():
                    progress.step()
                    person = safe_get_person(db, handle)
                    if not person:
                        continue
                    name_str = name_displayer.display(person)
                    row_iters[handle] = self._add_person_row(
                        store, db, person, name_str, group_cache
                    )
                    if overwrite:
                        index[handle] = name_str
                    else:
                        index.setdefault(handle, name_str)
                store._gwizard_row_iters = row_iters
        finally:
            progress.close()

        for store, tree in (
            (left_store, self.left_panel["tree"]),
            (right_store, self.right_panel["tree"]),
        ):
            store.set_sort_column_id(1, Gtk.SortType.ASCENDING)
            tree.expand_all()

        # Build a surname index over target people so that matching is
        # near-linear instead of a full scan per source person.
        progress = _Progress(
            str(_("Matching people")), n_target + n_source, self._progress_parent
        )
        try:
            self._build_target_index(matcher, progress)
            self._match_people(matcher, progress)
        finally:
            progress.close()
        self._compare_people(left_store, right_store)

    def _match_people(self, matcher: CandidateMatcher, progress: _Progress) -> None:
        """
        Pair each incoming person with the best person in the tree.

        Replaced in GWizardFileMergeCompareWindow, which ranks every similar
        person and keeps the matches the user decided.
        """
        source_db = self.source_db

        # Compute records with differences: matched pairs where compare
        # produces non-matching rows, plus source-only (new) people.
        # The full pairing (including pairs with no differences) is kept
        # so panel mirroring can always find the counterpart person.
        self._pair_map: dict[PersonHandle, PersonHandle | None] = {}
        self._pair_map_rev: dict[PersonHandle, PersonHandle] = {}
        # Greedy one-to-one matching: collect best candidate per source with
        # its score, then assign highest scores first, skipping targets that
        # have already been claimed.
        candidates: list[tuple[float, PersonHandle, PersonHandle]] = []
        for handle in source_db.iter_person_handles():
            progress.step()
            person = safe_get_person(source_db, handle)
            if not person:
                continue
            target_handle, score = self._best_match_with_score(matcher, person)
            if target_handle:
                candidates.append((score, handle, target_handle))
        candidates.sort(key=lambda item: item[0], reverse=True)
        taken: set[PersonHandle] = set()
        for score, handle, target_handle in candidates:
            if handle in self._pair_map:
                continue
            if target_handle in taken:
                continue
            self._pair_map[handle] = target_handle
            self._pair_map_rev[target_handle] = handle
            taken.add(target_handle)
        for handle in source_db.iter_person_handles():
            if handle not in self._pair_map:
                self._pair_map[handle] = None
        # Share the pairing with the apply step so relatives (father,
        # mother, spouse, child) link to the people shown as paired here.
        # It is the same dict object, so later "Not a Match" updates
        # (see _reject_pair) are seen too.
        self.gwizard.context["pair_map"] = self._pair_map

    def _compare_people(
        self, left_store: Gtk.TreeStore, right_store: Gtk.TreeStore
    ) -> None:
        """Compute the difference list and mark the differing people."""
        source_db = self.source_db
        progress = _Progress(
            str(_("Comparing people")),
            source_db.get_number_of_people(),
            self._progress_parent,
        )
        try:
            for handle in source_db.iter_person_handles():
                progress.step()
                person = safe_get_person(source_db, handle)
                if not person:
                    continue
                target_handle = self._pair_map.get(handle)
                try:
                    if target_handle is None:
                        self.diff_list.append(
                            {"source_handle": handle, "target_handle": None}
                        )
                    else:
                        rows = self.gwizard.run_step(
                            "compare",
                            source_person_handle=handle,
                            target_person_handle=target_handle,
                        )
                        # An alternate name, attribute, address or note that only
                        # the tree has leaves nothing to merge, so it does not make
                        # the person a difference to step to.
                        if any(
                            r.status != "match"
                            and not (
                                r.status == "target_only"
                                and r.field_type in EXTRA_KINDS
                            )
                            for r in rows
                        ):
                            self.diff_list.append(
                                {
                                    "source_handle": handle,
                                    "target_handle": target_handle,
                                }
                            )
                except Exception as e:
                    LOG.warning("Comparison failed for %s: %s", handle, e)

            # Mark people that have differences with '*' in the Diff column;
            # rows left at 'o' have not been identified as different.
            for entry in self.diff_list:
                if entry["target_handle"]:
                    self._mark_row(right_store, entry["target_handle"])
                self._mark_row(left_store, entry["source_handle"])

        finally:
            progress.close()

    @staticmethod
    def _mark_row(store: Gtk.TreeStore, handle: PersonHandle, value: str = "*") -> None:
        """
        Set the Diff column (index 7) of the row with the given handle.

        Uses the iters remembered while the store was filled; searches the
        whole tree only for a row that was not remembered.
        """

        iters = getattr(store, "_gwizard_row_iters", None)
        if iters:
            row_iter = iters.get(handle)
            if row_iter is not None and store.iter_is_valid(row_iter):
                store.set_value(row_iter, 7, value)
                return

        def visit(parent: Gtk.TreeIter | None = None) -> bool:
            """Mark the row for the handle under ``parent``; return True when found."""
            iter_ = store.iter_children(parent) if parent else store.get_iter_first()
            while iter_:
                if store.get_value(iter_, 0) == handle:
                    store.set_value(iter_, 7, value)
                    return True
                if visit(iter_):
                    return True
                iter_ = store.iter_next(iter_)
            return False

        visit()

    def _build_target_index(
        self, matcher: CandidateMatcher, progress: _Progress | None = None
    ) -> None:
        """
        Index target people by soundex of surname plus first initial so
        that candidate lookup avoids scanning the whole database.
        """
        self._target_index: dict[tuple[str, str], list[PersonHandle]] = {}
        # What scoring needs to know about each target person, read once so
        # that candidates are compared without reading the database again.
        self._target_profiles: dict[PersonHandle, Any] = {}
        for handle in self.dbstate.db.iter_person_handles():
            if progress is not None:
                progress.step()
            person = safe_get_person(self.dbstate.db, handle)
            if not person:
                continue
            key = self._match_key(person)
            self._target_index.setdefault(key, []).append(PersonHandle(handle))
            self._target_profiles[PersonHandle(handle)] = matcher.profile(
                person, self.dbstate.db
            )
        self._matcher = matcher

    @staticmethod
    def _match_key(person: Person) -> tuple[str, str]:
        """
        Return the (soundex surname, first initial) lookup key of a person.
        """
        name = person.get_primary_name()
        surname = ""
        if name.surname_list:
            surname = name.surname_list[0].surname or ""
        try:
            sdx = soundex(surname)
        except Exception:
            sdx = ""
        initial = (name.first_name or " ").strip()[:1].lower()
        return (sdx, initial)

    def _best_match_with_score(
        self, matcher: CandidateMatcher, source: Person
    ) -> tuple[PersonHandle | None, float]:
        """
        Return the best matching target handle and score, or (None, 0.0).
        """
        key = self._match_key(source)
        rejected = self._rejected.get(source.handle, set())
        candidate_handles = [
            handle
            for handle in self._target_index.get(key, [])
            if handle not in rejected
        ]
        # Also consider a soundex-less fallback bucket keyed on initial only
        if not candidate_handles:
            candidate_handles = [
                handle
                for handle in self._target_index.get(("", key[1]), [])
                if handle not in rejected
            ]
        best_handle: PersonHandle | None = None
        best_score = self.match_threshold
        source_profile = self._source_profile(matcher, source)
        for handle in candidate_handles:
            target_profile = self._target_profiles.get(handle)
            if target_profile is None:
                continue
            # Basic guard: require at least one strong similarity signal before
            # considering the numeric score. This prevents a pair that only
            # shares a Soundex surname and first-initial from being accepted.
            # Signals:
            #   * Exact surname match (case-insensitive)
            #   * Exact first name match (case-insensitive)
            #   * Birth year match when both have a birth date
            surname_match = (
                source_profile.first_surname
                and source_profile.first_surname == target_profile.first_surname
            )
            first_match = (
                source_profile.first_name
                and source_profile.first_name == target_profile.first_name
            )
            source_year = source_profile.birth[0] if source_profile.birth else 0
            target_year = target_profile.birth[0] if target_profile.birth else 0
            birth_match = bool(source_year and source_year == target_year)
            if not (surname_match or first_match or birth_match):
                # Skip this candidate - not enough evidence despite a high
                # numeric score.
                continue
            score = matcher.score_profiles(source_profile, target_profile)
            if score > best_score:
                best_score = score
                best_handle = handle
        return best_handle, best_score

    def _source_profile(self, matcher: Any, source: Person) -> Any:
        """
        Return the matching profile of an incoming person, read only once.
        """
        profile = self._source_profiles.get(source.handle)
        if profile is None:
            profile = matcher.profile(source, self.source_db)
            self._source_profiles[source.handle] = profile
        return profile

    def _best_match(self, matcher: Any, source: Any) -> PersonHandle | None:
        """Return the handle of the best target match for a source person."""
        handle, _ = self._best_match_with_score(matcher, source)
        return handle

    @staticmethod
    def _add_person_row(
        store: Gtk.TreeStore,
        db: Any,
        person: Person,
        name_str: str,
        group_cache: dict[str, Gtk.TreeIter] | None = None,
    ) -> Gtk.TreeIter:
        """
        Add a person row under its "Group As" surname group row, the same
        way the main Gramps People view groups people.

        :param store: The panel's TreeStore.
        :param db: Database the person belongs to.
        :param person: The person object.
        :param name_str: Display name of the person.
        :param group_cache: Surname group rows already added, by group name.
            Pass the same dict for every person of one store to avoid
            searching all the group rows for each person.
        :return: The iter of the new person row.
        """
        try:
            group = name_displayer.name_grouping_data(db, person.primary_name)
        except Exception:
            group = ""
        if not group:
            surname_list = person.get_primary_name().surname_list
            group = surname_list[0].surname if surname_list else "???"
        born = GWizardCompareWindow._get_born_text(person, db)
        died = GWizardCompareWindow._get_died_text(person, db)
        parents = GWizardCompareWindow._get_parent_names(person, db)
        spouse = GWizardCompareWindow._get_spouse_names(person, db)

        # Find or create the group row (group rows carry handle '')
        group_iter = None
        if group_cache is not None:
            group_iter = group_cache.get(group)
        else:
            for row in store:
                if row[0] == "" and row[1] == group:
                    group_iter = store.get_iter(row.path)
                    break
        if group_iter is None:
            group_iter = store.append(None, ["", group, "", "", "", "", "", ""])
            if group_cache is not None:
                group_cache[group] = group_iter
        return store.append(
            group_iter,
            [
                person.handle,
                name_str,
                born,
                died,
                ", ".join(parents),
                ", ".join(spouse),
                person.gramps_id or "",
                "o",
            ],
        )

    def _populate_generic(
        self, category: str, left_store: Gtk.TreeStore, right_store: Gtk.TreeStore
    ) -> None:
        """
        Populate both panels with generic records for the given category.
        """
        iter_methods = dict((key, method) for key, _t, method in CATEGORIES)
        method = iter_methods[category]
        for db, store in (
            (self.source_db, left_store),
            (self.dbstate.db, right_store),
        ):
            for handle in getattr(db, method)():
                obj = self._get_object(db, category, handle)
                if obj is None:
                    continue
                store.append(
                    None,
                    [
                        handle,
                        self._describe_object(obj),
                        "",
                        "",
                        "",
                        "",
                        "",
                        obj.gramps_id or "",
                    ],
                )

    def show(self, *args: Any) -> None:
        """
        Show the window and all of its child widgets.
        """
        self.opened = True
        self.show_all()
        # show_all() reveals even previously hidden widgets, so re-apply
        # the visibility of empty detail sections afterwards.
        self._apply_section_visibility(self.left_panel)
        self._apply_section_visibility(self.right_panel)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_toolbar(self) -> Gtk.Widget:
        """
        Build the control bar: Previous, Next, Add as New (Not a Match while
        a matched pair is selected), Merge and Close. The window users see
        has the match settings bar above it (see the subclass).
        """
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.set_border_width(6)

        self.diff_label = Gtk.Label(label="")
        bar.pack_start(self.diff_label, True, True, 0)

        # pack_end adds from the right edge, so declare in reverse visual
        # order: Close (rightmost), then Merge, Next and Previous.
        btn_close = Gtk.Button(label=_("Close"))
        btn_close.connect("clicked", self.cb_close)
        bar.pack_end(btn_close, False, False, 0)

        self.btn_merge_dialog = Gtk.Button(label=_("Merge..."))
        self.btn_merge_dialog.set_tooltip_text(
            _("Open the field-by-field merge dialog for the selected pair")
        )
        self.btn_merge_dialog.connect("clicked", self.cb_merge_dialog)
        bar.pack_end(self.btn_merge_dialog, False, False, 0)

        self.btn_add_new = Gtk.Button(label=_("Add as New..."))
        self.btn_add_new.set_tooltip_text(
            _("Add the selected incoming person as a new person")
        )
        self.btn_add_new.connect("clicked", self.cb_add_new)
        bar.pack_end(self.btn_add_new, False, False, 0)

        self.btn_next = Gtk.Button(label=_("Next"))
        self.btn_next.connect("clicked", self.cb_next)
        bar.pack_end(self.btn_next, False, False, 0)

        self.btn_prev = Gtk.Button(label=_("Previous"))
        self.btn_prev.connect("clicked", self.cb_previous)
        bar.pack_end(self.btn_prev, False, False, 0)

        return bar

    def _build_panel(self, title: str) -> dict[str, Any]:
        """
        Build one side-by-side comparison panel.

        :param title: Panel heading.
        :returns: Dict with keys 'frame', 'store', 'tree', 'detail' (the
            sectioned detail box) and one label per section:
            'detail_individual', 'detail_family', 'detail_children',
            'detail_events'.
        """
        frame = Gtk.Frame(label=title)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_border_width(4)
        frame.add(box)

        # Record rows: handle, name, born, died, parents, spouse, id.
        # Group rows use handle '' and blanks for the other columns.
        # A TreeStore is used for all categories: flat for generic
        # categories, two-level (surname group -> person) for people.
        store = Gtk.TreeStore(str, str, str, str, str, str, str, str)
        tree = Gtk.TreeView(model=store)
        col_diff = Gtk.TreeViewColumn(_("Diff"), Gtk.CellRendererText(), text=7)
        col_diff.set_resizable(False)
        col_diff.set_min_width(30)
        col_diff.set_max_width(40)
        tree.append_column(col_diff)
        col_main = Gtk.TreeViewColumn(_("Record"), Gtk.CellRendererText(), text=1)
        col_main.set_resizable(True)
        col_main.set_min_width(150)
        col_main.set_max_width(205)
        tree.append_column(col_main)
        for title, col_index in (
            (_("Born"), 2),
            (_("Died"), 3),
            (_("Parents"), 4),
            (_("Spouse"), 5),
            (_("ID"), 6),
        ):
            col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=col_index)
            col.set_resizable(True)
            if col_index == 2:
                # Born: keep narrow; places may still expand via resize
                col.set_min_width(60)
                col.set_max_width(120)
            elif col_index == 4:
                # Parents: roughly 20% narrower than the natural width
                col.set_min_width(60)
                col.set_max_width(200)
            elif col_index == 5:
                # Spouse: about half the natural width
                col.set_min_width(50)
                col.set_max_width(120)
            elif col_index == 6:
                # ID: short values, keep compact
                col.set_min_width(30)
                col.set_max_width(55)
            tree.append_column(col)
        tree.get_selection().connect("changed", self.cb_record_selected)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        # Small minimum height only. The window fills the screen tall when this
        # pane demands hundreds of pixels, because GTK never sizes a window
        # below its content's minimum request. This pane is packed with
        # expand=True, so it still grows to fill whatever space is available.
        scrolled.set_size_request(-1, 120)
        scrolled.add(tree)
        box.pack_start(scrolled, True, True, 0)

        detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        detail_box.set_border_width(4)
        section_labels = {}
        section_boxes = {}
        for key, title in (
            ("individual", _("Individual Details")),
            ("family", _("Family Relations")),
            ("children", _("Children")),
            ("events", _("Events & Other Records")),
        ):
            section_label = Gtk.Label(label="")
            section_label.set_xalign(0.0)
            section_label.set_line_wrap(True)
            section_label.set_selectable(True)
            section_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            header = Gtk.Label()
            header.set_xalign(0.5)
            header.set_markup("<b>%s</b>" % GLib.markup_escape_text(title))
            section_box.pack_start(header, False, False, 0)
            section_box.pack_start(section_label, False, False, 0)
            separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            detail_box.pack_start(separator, False, False, 0)
            detail_box.pack_start(section_box, False, False, 0)
            section_labels[key] = section_label
            section_boxes[key] = section_box
            # Hidden until content exists; avoids a blank line under
            # headers of empty sections.
            section_box.hide()
        detail_scrolled = Gtk.ScrolledWindow()
        detail_scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        # Keep the minimum small (see the record-list pane above): a large fixed
        # minimum here forces the whole window to be tall and un-shrinkable.
        detail_scrolled.set_size_request(-1, 120)
        detail_scrolled.add(detail_box)
        # Expand/fill so the detail pane grows to use leftover height instead of
        # being locked to a fixed block; combined with the small minimum above,
        # this lets the whole window shrink when the user resizes it smaller.
        box.pack_start(detail_scrolled, True, True, 0)

        return {
            "frame": frame,
            "store": store,
            "tree": tree,
            "scrolled": scrolled,
            "detail": detail_box,
            "detail_individual": section_labels["individual"],
            "detail_family": section_labels["family"],
            "detail_children": section_labels["children"],
            "detail_events": section_labels["events"],
            "detail_boxes": section_boxes,
            "detail_texts": {},
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _get_object(db: Any, category: str, handle: AnyHandle) -> Any:
        """
        Fetch an object of the given category from the database by handle.
        """
        getters = {
            "family": "get_family_from_handle",
            "event": "get_event_from_handle",
            "place": "get_place_from_handle",
            "source": "get_source_from_handle",
            "repository": "get_repository_from_handle",
            "media": "get_media_from_handle",
            "note": "get_note_from_handle",
        }
        getter = getters.get(category)
        if getter is None:
            return None
        try:
            return getattr(db, getter)(handle)
        except Exception:
            return None

    @staticmethod
    def _describe_object(obj: Any) -> str:
        """
        Produce a short display string for any non-person primary object.
        """
        if hasattr(obj, "get_description"):
            return obj.get_description() or ""
        if hasattr(obj, "get_title"):
            return obj.get_title() or ""
        if hasattr(obj, "get_name"):
            name = obj.get_name()
            if name is None:
                return ""
            if isinstance(name, str):
                return name
            if hasattr(name, "get_value"):
                return name.get_value() or ""
            return name.get_name() if hasattr(name, "get_name") else str(name)
        return obj.__class__.__name__

    @staticmethod
    def _get_born_text(person: Person, db: Any) -> str:
        """
        Return the birth summary (``b.<year> <place>``) for the person.
        """
        parts = []
        try:
            birth_year = GWizardCompareWindow._get_event_year(
                vital_event_ref(db, person, "birth"), db
            )
        except Exception:
            birth_year = ""
        if birth_year:
            parts.append("b. " + birth_year)
        birth_place = GWizardCompareWindow._get_event_place(
            vital_event_ref(db, person, "birth"), db
        )
        if birth_place:
            parts.append(birth_place)
        return " ".join(parts)

    @staticmethod
    def _get_died_text(person: Person, db: Any) -> str:
        """
        Return the death summary (``d.<year>``) for the person.
        """
        try:
            death_year = GWizardCompareWindow._get_event_year(
                vital_event_ref(db, person, "death"), db
            )
        except Exception:
            death_year = ""
        return "d. " + death_year if death_year else ""

    @staticmethod
    def _get_parent_names(
        person: Person, db: Any, family_role: str | None = None
    ) -> list[str]:
        """
        Return the display names of the person's parents, or [].

        :param family_role: Restrict to 'father', 'mother' or None for
            all parents across the person's parent families. Duplicate
            names (from multiple parent families) are removed.
        """
        names = []
        try:
            for family_handle in person.get_parent_family_handle_list():
                family = safe_get_family(db, family_handle)
                if not family:
                    continue
                if family_role == "father":
                    handles = [family.get_father_handle()]
                elif family_role == "mother":
                    handles = [family.get_mother_handle()]
                else:
                    handles = [
                        family.get_father_handle(),
                        family.get_mother_handle(),
                    ]
                for handle in handles:
                    if not handle:
                        continue
                    parent = safe_get_person(db, handle)
                    if parent:
                        name = name_displayer.display(parent)
                        if name not in names:
                            names.append(name)
        except Exception:
            pass
        return names

    @staticmethod
    def _get_spouse_names(person: Person, db: Any) -> list[str]:
        """
        Return the display names of the person's spouses, or [].
        """
        names = []
        try:
            for family_handle in person.get_family_handle_list():
                family = safe_get_family(db, family_handle)
                if not family:
                    continue
                father_handle = family.get_father_handle()
                mother_handle = family.get_mother_handle()
                person_handle = person.handle
                spouse_handle = None
                if father_handle and father_handle != person_handle:
                    spouse_handle = father_handle
                elif mother_handle and mother_handle != person_handle:
                    spouse_handle = mother_handle
                if spouse_handle:
                    spouse = safe_get_person(db, spouse_handle)
                    if spouse:
                        names.append(name_displayer.display(spouse))
        except Exception:
            pass
        return names

    @staticmethod
    def _get_event_year(event_ref: Any, db: Any) -> str:
        """
        Return the year of the event referenced by event_ref, or ''.
        """
        if not event_ref:
            return ""
        try:
            # Normal case: EventRef points to an Event object.
            event = safe_get_event(db, getattr(event_ref, "ref", None))
            if event:
                return str(event.get_date_object().get_year() or "")
        except Exception:
            # Any unexpected attribute access (e.g., missing ``ref`` or legacy
            # ``get_date``) falls back to an empty string.
            pass
        return ""

    @staticmethod
    def _get_event_place(event_ref: Any, db: Any) -> str:
        """
        Return the place name of the event referenced by event_ref, or ''.
        """
        if not event_ref:
            return ""
        try:
            event = safe_get_event(db, event_ref.ref)
            if event:
                place_handle = event.get_place_handle()
                if place_handle:
                    place = safe_get_place(db, place_handle)
                    if place:
                        return place.get_name().get_value() or ""
        except Exception:
            pass
        return ""

    def _update_diff_status(self) -> None:
        """
        Update the diff position label and button sensitivity.
        """
        is_people = self.current_category == "person"
        has_diffs = is_people and bool(self.diff_list)
        pair = self._get_selected_pair() if is_people else None
        self.btn_prev.set_sensitive(has_diffs)
        self.btn_next.set_sensitive(has_diffs)
        matched = pair is not None and pair[1] is not None
        self.btn_merge_dialog.set_sensitive(matched)
        if matched:
            self.btn_add_new.set_label(_("Not a Match"))
            self.btn_add_new.set_tooltip_text(
                _(
                    "These are different people: unpair them so the incoming "
                    "person can be added as new"
                )
            )
        else:
            self.btn_add_new.set_label(_("Add as New..."))
            self.btn_add_new.set_tooltip_text(
                _("Add the selected incoming person as a new person")
            )
        self.btn_add_new.set_sensitive(pair is not None)
        if is_people:
            total = len(self.diff_list)
            pos = (self.diff_index + 1) if has_diffs else 0
            self.diff_label.set_text(
                _("Differences: %(current)d of %(total)d")
                % {"current": pos, "total": total}
            )
        else:
            self.diff_label.set_text("")

    def select_pair(
        self, source_handle: PersonHandle, target_handle: PersonHandle | None
    ) -> bool:
        """
        Pre-select a (source, optional target) person pair.

        :param source_handle: Handle in the incoming GEDCOM (source) tree.
        :param target_handle: Handle in the current tree, or None for the
            Add-as-New case (source row selected, insertion point mirrored).
        :returns: True when the source row was found and selected.
        """
        if self.current_category != "person":
            self.select_category("person")
        found = self._select_handle(self.left_panel, source_handle)
        try:
            if target_handle:
                self._select_handle(self.right_panel, target_handle)
            else:
                person = safe_get_person(self.source_db, source_handle)
                if person is not None:
                    self._scroll_to_position(
                        self.right_panel,
                        group=self._person_group_name(self.source_db, person),
                        name_str=name_displayer.display(person),
                    )
        except Exception:
            LOG.debug("select_pair mirror failed", exc_info=True)
        self._update_diff_status()
        return found

    def _select_first_diff(self) -> None:
        """
        Select the first difference record when available.
        """
        if self.current_category == "person" and self.diff_list:
            self._order_diff_list()
            self.diff_index = 0
            self._highlight_diff()

    def _order_diff_list(self) -> None:
        """
        Put the difference list in the order the left panel shows the
        incoming people, so Next and Previous step down and up the list as
        it appears (alphabetically, by surname group, unless the user sorted
        it another way). The entry that is current stays current.

        The list is built while the database is read, in no useful order,
        and entries can be added later (Not a Match), so it is ordered again
        before each step.
        """
        if self.current_category != "person" or not self.diff_list:
            return
        store = self.left_panel["store"]
        position: dict[str, int] = {}

        def visit(parent: Gtk.TreeIter | None) -> None:
            """Number the person rows under ``parent`` in display order."""
            iter_ = store.iter_children(parent)
            while iter_:
                handle = store.get_value(iter_, 0)
                if handle:
                    position.setdefault(handle, len(position))
                visit(iter_)
                iter_ = store.iter_next(iter_)

        visit(None)
        current = (
            self.diff_list[self.diff_index]
            if 0 <= self.diff_index < len(self.diff_list)
            else None
        )
        unknown = len(position)
        self.diff_list.sort(
            key=lambda entry: position.get(entry["source_handle"], unknown)
        )
        if current is not None:
            for index, entry in enumerate(self.diff_list):
                if entry is current:
                    self.diff_index = index
                    break

    def _highlight_diff(self) -> None:
        """
        Select the rows in both panels corresponding to the current diff.
        The right panel shows the matched person, or scrolls to the
        alphabetical insertion point (left unselected) when the person is
        missing from the tree.

        Replaced in GWizardFileMergeCompareWindow, whose right panel lists
        the similar people instead.
        """
        if not (0 <= self.diff_index < len(self.diff_list)):
            return
        entry = self.diff_list[self.diff_index]
        self._place_pair(entry["source_handle"], entry["target_handle"])

    def _return_to_person(self, source_handle: PersonHandle) -> bool:
        """
        Select an incoming person again after the panels were rebuilt (after
        a merge or an Add as New), with its counterpart in the right panel.

        When the person is still a difference, it becomes the current one,
        so Next and Previous carry on from it. When it no longer differs
        from the tree (just added, say), it is selected all the same and
        the Differences counter starts again from the top.

        :returns: True when the person's row was found and selected.
        """
        if safe_get_person(self.source_db, source_handle) is None:
            return False
        self._order_diff_list()
        for index, entry in enumerate(self.diff_list):
            if entry["source_handle"] == source_handle:
                self.diff_index = index
                self._highlight_diff()
                return True
        self.diff_index = -1
        return self._place_pair(source_handle, self._pair_map.get(source_handle))

    def _place_pair(
        self, source_handle: PersonHandle, target_handle: PersonHandle | None
    ) -> bool:
        """
        Select an incoming person in the left panel and its counterpart
        (or the place it would go) in the right panel, then bring both
        rows into view once the lists are laid out.

        :returns: True when the incoming person's row was found.
        """
        # Both panels are placed here, explicitly. The selection mirroring
        # (cb_record_selected, cb_*_selection_changed) and the debounced
        # scroll sync would otherwise react to each programmatic change and
        # move the other panel again: to a different counterpart, or to an
        # insertion point with its selection cleared.
        self._cancel_pending_scroll_sync()
        self._suppress_scroll_sync = True
        self.left_panel["reveal_path"] = None
        self.right_panel["reveal_path"] = None
        self._syncing = True
        self._syncing_selection = True
        try:
            found = self._select_handle(self.left_panel, source_handle)
            if target_handle:
                self._select_handle(self.right_panel, target_handle)
            else:
                person = safe_get_person(self.source_db, source_handle)
                if person:
                    self._scroll_to_position(
                        self.right_panel,
                        group=self._person_group_name(self.source_db, person),
                        name_str=name_displayer.display(person),
                    )
        finally:
            self._syncing = False
            self._syncing_selection = False
        self._schedule_reveal()
        # Ensure button states reflect the current selection, especially when
        # the counterpart panel is deselected (e.g., unmatched person). This
        # refreshes the "Merge..." and "Add as New..." sensitivities.
        self._update_diff_status()
        return found

    def _schedule_reveal(self) -> None:
        """
        Bring both panels' current rows into view once GTK has laid the
        lists out, then allow scroll syncing again.

        ``scroll_to_cell`` right after a selection change can be lost when
        the list has not been laid out yet (just after a rebuild, say), and
        the minimal scroll it does can leave the row at the very edge. The
        rows are therefore scrolled again, centred, at low priority (after
        layout and redraw), while scroll syncing is still suppressed.
        """
        if self._reveal_idle_id is not None:
            GLib.source_remove(self._reveal_idle_id)

        def cb_reveal() -> bool:
            """Expand and scroll both panels to their pending rows."""
            self._reveal_idle_id = None
            try:
                for panel in (self.left_panel, self.right_panel):
                    path = panel.get("reveal_path")
                    if path is None:
                        continue
                    tree = panel["tree"]
                    tree.expand_to_path(path)
                    tree.scroll_to_cell(path, None, True, 0.5, 0.0)
            finally:
                # Drop any scroll sync the reveal itself scheduled.
                self._cancel_pending_scroll_sync()
                self._suppress_scroll_sync = False
            return False

        self._reveal_idle_id = GLib.idle_add(cb_reveal, priority=GLib.PRIORITY_LOW)

    def _select_handle(self, panel: dict[str, Any], handle: PersonHandle) -> bool:
        """
        Select the row with the given handle in a panel's tree view,
        searching depth-first through any group rows.

        :returns: True if the row was found and selected.
        """

        def visit(store: Gtk.TreeStore, parent: Gtk.TreeIter | None) -> bool:
            """Select the row for the handle under ``parent``; return True when found."""
            iter_ = store.iter_children(parent) if parent else store.get_iter_first()
            while iter_:
                if store.get_value(iter_, 0) == handle:
                    path = store.get_path(iter_)
                    # A row inside a collapsed group can be neither shown
                    # nor selected, so open its group first.
                    panel["tree"].expand_to_path(path)
                    panel["tree"].set_cursor(path)
                    panel["tree"].scroll_to_cell(path, None, False, 0, 0)
                    panel["reveal_path"] = path
                    return True
                if visit(store, iter_):
                    return True
                iter_ = store.iter_next(iter_)
            return False

        return visit(panel["store"], None)

    def _get_selected_pair(self) -> tuple[PersonHandle, PersonHandle | None] | None:
        """
        Return (source_handle, target_handle) for the current selection,
        or None if nothing valid is selected. Group header rows carry an
        empty handle and are treated as no selection.
        """
        model, tree_iter = self.left_panel["tree"].get_selection().get_selected()
        if not tree_iter:
            return None
        source_handle = model.get_value(tree_iter, 0)
        if not source_handle:
            return None
        target_handle = None
        rmodel, rtree_iter = self.right_panel["tree"].get_selection().get_selected()
        if rtree_iter:
            target_handle = rmodel.get_value(rtree_iter, 0) or None
        return source_handle, target_handle

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------
    def cb_record_selected(self, tree_selection: Gtk.TreeSelection) -> None:
        """
        Handle a record selection change; update the detail pane, mirror
        the selection to the other panel, and update the buttons.

        Replaced for people in GWizardFileMergeCompareWindow: selecting on
        the left lists the similar people on the right, and selecting on the
        right chooses who to compare with.
        """
        model, tree_iter = tree_selection.get_selected()
        if not tree_iter:
            return
        handle = model.get_value(tree_iter, 0)
        if not handle:
            # Group header row (surname group); nothing to show
            return
        tree = tree_selection.get_tree_view()
        is_left = tree is self.left_panel["tree"]
        panel = self.left_panel if is_left else self.right_panel
        other = self.right_panel if is_left else self.left_panel

        self._set_detail_sections(panel, handle)

        # Mirror the selection into the other panel: same handle when it
        # exists there, otherwise the matched counterpart person, and as a
        # last resort the alphabetical insertion point of the selected
        # person. Handles are per-database, so a plain handle lookup only
        # works when a person is present in both trees.
        if self._syncing or self.current_category != "person":
            return
        self._syncing = True
        try:
            db = self.source_db if is_left else self.dbstate.db
            person = safe_get_person(db, handle)
            if not person:
                return
            other_db = self.dbstate.db if is_left else self.source_db
            counterpart = self._get_counterpart(handle, from_source=is_left)
            mirrored = False
            if counterpart:
                other_person = safe_get_person(other_db, counterpart)
                if other_person:
                    self._select_person_or_position(
                        other,
                        counterpart,
                        group=self._person_group_name(other_db, other_person),
                        name_str=name_displayer.display(other_person),
                    )
                    mirrored = True
            if not mirrored:
                self._scroll_to_position(
                    other,
                    group=self._person_group_name(db, person),
                    name_str=name_displayer.display(person),
                )
        finally:
            self._syncing = False
        self._update_diff_status()

    def _get_counterpart(
        self, handle: PersonHandle, from_source: bool | None = None
    ) -> PersonHandle | None:
        """
        Return the handle of the counterpart person in the other panel,
        or None when the person has no matched pair.

        Uses the full pairing map (matched pairs regardless of whether
        they differ), falling back to the difference list for robustness.

        :param from_source: True when ``handle`` is from the incoming file
            (left panel), False when it is from the tree (right panel).
            Handles are per database and the same handle can exist in both
            (a Gramps XML export of the tree, say), so callers that know
            the side should say which; None guesses from the source index.
        """
        if from_source is None:
            from_source = handle in self.source_index
        if from_source:
            pair_map = getattr(self, "_pair_map", {})
            if handle in pair_map:
                return pair_map[handle]
            for entry in self.diff_list:
                if entry["source_handle"] == handle:
                    return entry["target_handle"]
        else:
            pair_map = getattr(self, "_pair_map_rev", {})
            if handle in pair_map:
                return pair_map[handle]
            for entry in self.diff_list:
                if entry["target_handle"] == handle:
                    return entry["source_handle"]
        return None

    def _set_detail_sections(self, panel: dict[str, Any], handle: PersonHandle) -> None:
        """
        Build and display the detail sections beneath the record lists.
        Lines that differ from the counterpart person in the other panel
        are rendered bold and italic so they stand out.
        """
        individual_text = family_text = children_text = events_text = ""
        if self.current_category == "person":
            is_left = panel is self.left_panel
            db = self.source_db if is_left else self.dbstate.db
            person = safe_get_person(db, handle)
            if person:
                other_handle = self._get_counterpart(handle, from_source=is_left)
                other_person = None
                other_db = None
                if other_handle:
                    other_db = self.dbstate.db if is_left else self.source_db
                    other_person = safe_get_person(other_db, other_handle)
                # The ID line always differs between the source and the
                # target database, so it is excluded from highlighting.
                skip = (_("ID:"),)
                individual_text = self._build_section_markup(
                    self._individual_lines(person, db),
                    (
                        self._individual_lines(other_person, other_db)
                        if other_person
                        else None
                    ),
                    skip,
                )
                family_text = self._build_section_markup(
                    self._family_lines(person, db),
                    (
                        self._family_lines(other_person, other_db)
                        if other_person
                        else None
                    ),
                    skip,
                )
                children_text = self._build_section_markup(
                    self._children_lines(person, db),
                    (
                        self._children_lines(other_person, other_db)
                        if other_person
                        else None
                    ),
                    skip,
                )
                events_text = self._build_section_markup(
                    self._event_lines(person, db),
                    self._event_lines(other_person, other_db) if other_person else None,
                    skip,
                )
                if not events_text:
                    # Show the section with a placeholder when the person
                    # has no events or other records to list.
                    events_text = _("(none)")
        panel["detail_individual"].set_markup(individual_text)
        panel["detail_family"].set_markup(family_text)
        panel["detail_children"].set_markup(children_text)
        panel["detail_events"].set_markup(events_text)
        panel["detail_texts"] = {
            "individual": individual_text,
            "family": family_text,
            "children": children_text,
            "events": events_text,
        }
        self._apply_section_visibility(panel)

    def _apply_section_visibility(self, panel: dict[str, Any]) -> None:
        """
        Show a detail section only when it has content; hide it otherwise
        so empty sections do not leave a blank line under their header.
        """
        for key, box in panel["detail_boxes"].items():
            if panel["detail_texts"].get(key):
                box.show()
            else:
                box.hide()

    @staticmethod
    def _build_section_markup(
        lines: list[str],
        other_lines: list[str] | None,
        skip_prefixes: tuple[str, ...] = (),
    ) -> str:
        """
        Render section lines as Pango markup, marking lines that are not
        present in the counterpart's lines with italic styling, and bolding
        only the specific words that differ.

        :param lines: This side's plain-text section lines.
        :param other_lines: Counterpart's lines, or None for no comparison.
        :param skip_prefixes: Lines starting with any of these are never
            highlighted (e.g., IDs that always differ across databases).
        """
        if not lines:
            return ""
        # Drop blank/whitespace-only lines and collapse any embedded
        # newlines so stray line feeds can never appear in a section.
        cleaned = []
        for line in lines:
            line = " ".join(line.split())
            if line:
                cleaned.append(line)
        if not cleaned:
            return ""
        escaped = [GLib.markup_escape_text(line) for line in cleaned]
        if other_lines is None:
            return "\n".join(escaped)
        other_cleaned = [" ".join(line.split()) for line in other_lines if line.strip()]
        other_set = set(other_cleaned)
        # Lines the other side has no equal for: the candidates a differing
        # line is compared with, word by word.
        candidates = [line for line in other_cleaned if line not in set(cleaned)]
        out = []
        for line, esc in zip(cleaned, escaped):
            if line in other_set or any(
                line.startswith(prefix) for prefix in skip_prefixes
            ):
                out.append(esc)
            else:
                # The most similar line the other side has, whatever its
                # position, so a reordered list is not compared out of step.
                other_line = None
                if candidates:
                    best = max(
                        candidates,
                        key=lambda cand: difflib.SequenceMatcher(
                            None, line, cand
                        ).ratio(),
                    )
                    if difflib.SequenceMatcher(None, line, best).ratio() >= 0.5:
                        other_line = best
                        candidates.remove(best)
                # Entire line is italic, but only the differing words are bold
                out.append(
                    GWizardCompareWindow._italicize_with_bold_diffs(
                        line, esc, other_line
                    )
                )
        return "\n".join(out)

    @staticmethod
    def _italicize_with_bold_diffs(
        line: str,
        escaped_line: str,
        other_line: str | None,
    ) -> str:
        """
        Render a line with italic styling for the entire line, and bold
        styling for individual words that differ from another line.

        :param line: The original unescaped line text.
        :param escaped_line: The Pango-escaped line text.
        :param other_line: The counterpart line to compare against, or None.
        :returns: Pango markup string with italic and bold spans.
        """
        if not other_line:
            # No counterpart to compare against; just italicize the whole line
            return "<i>%s</i>" % escaped_line

        # If the entire lines are identical, return plain text (no styling)
        if line == other_line:
            return escaped_line

        # Split both lines into words for word-level comparison
        words = line.split()
        other_words = other_line.split()

        # Build the markup with bold spans for differing words
        # IMPORTANT: We compare words using UNESCAPED content and strip
        # punctuation from the unescaped word BEFORE escaping, so that
        # entity characters like &quot; are not corrupted.
        def _strip_trailing_punct(word: str) -> tuple[str, str]:
            """Split an unescaped word into (word_part, trailing_punct).

            :param word: Unescaped word text.
            :returns: Tuple of (cleaned_word, trailing_punctuation).
            """
            idx = len(word)
            while idx > 0 and word[idx - 1] in ",.;:!?)}":
                idx -= 1
            return word[:idx], word[idx:]

        parts: list[str] = []
        for i, (word, other_word) in enumerate(zip(words, other_words)):
            # Strip punctuation from the UNESCAPED word
            left_content, left_punct = _strip_trailing_punct(word)
            right_content, _unused = _strip_trailing_punct(other_word)

            # Compare unescaped content
            if left_content == right_content:
                # Word matches (ignoring trailing punctuation) - just italic
                parts.append("<i>%s</i>" % GLib.markup_escape_text(word))
            else:
                # Word differs or counterpart is missing - italic + bold,
                # but only bold the word content; escape content and keep
                # the original unescaped punctuation (escaped separately)
                parts.append(
                    "<i><b>%s</b></i>%s"
                    % (
                        GLib.markup_escape_text(left_content),
                        GLib.markup_escape_text(left_punct),
                    )
                )

        # Handle extra words in the current line (if current line is longer)
        if len(words) > len(other_words):
            for word in words[len(other_words) :]:
                left_content, left_punct = _strip_trailing_punct(word)
                parts.append(
                    "<i><b>%s</b></i>%s"
                    % (
                        GLib.markup_escape_text(left_content),
                        GLib.markup_escape_text(left_punct),
                    )
                )

        # Join with spaces and wrap entire result in italic
        return " ".join(parts)

    def _individual_lines(self, person: Person, db: Any) -> list[str]:
        """
        Build the Individual Details section lines: identity, gender, ID,
        a one-line vital summary (``b.<year> (<birth place>) d.<year>``)
        and the FamilySearch ID last. Events and other records are shown
        in the Events & Other Records section instead.
        """
        lines = [name_displayer.display(person)]
        gender = {
            Person.MALE: _("Male"),
            Person.FEMALE: _("Female"),
        }.get(person.get_gender(), _("Unknown"))
        lines.append(_("Gender: %s") % gender)
        if person.gramps_id:
            lines.append(_("ID: %s") % person.gramps_id)
        birth_year = GWizardCompareWindow._get_event_year(
            vital_event_ref(db, person, "birth"), db
        )
        death_year = GWizardCompareWindow._get_event_year(
            vital_event_ref(db, person, "death"), db
        )
        birth_place = GWizardCompareWindow._get_event_place(
            vital_event_ref(db, person, "birth"), db
        )
        birth_part = ""
        if birth_year:
            birth_part = "b. " + birth_year
            if birth_place:
                birth_part += " (%s)" % birth_place
        vitals = " ".join(
            part
            for part in (
                birth_part,
                "d." + death_year if death_year else "",
            )
            if part
        )
        if vitals:
            lines.append(vitals)
        fs_id = self._get_familysearch_id(person, db)
        if fs_id:
            lines.append(_("FamilySearch: %s") % fs_id)
        return lines

    def _event_lines(self, person: Person, db: Any) -> list[str]:
        """
        Build the Events & Other Records section lines: every event and
        fact of the person, such as birth, death, occupation, residence,
        etc. Empty ``_PPEXCLUDE`` marker events and ``_FSLINK`` events
        are not shown; the FamilySearch ID appears in the Individual
        Details section instead. Events with no date, place or
        description are not shown either: they have nothing to compare.
        """
        lines = []
        for ref in person.get_event_ref_list():
            try:
                event = safe_get_event(db, ref.ref)
                if not event:
                    continue
                type_name = str(event.get_type())
                if type_name in ("_PPEXCLUDE", "_FSLINK"):
                    continue
                if is_empty_event(event, db):
                    continue
                lines.append(self._format_event_line(event, db))
            except Exception as e:
                LOG.warning("Detail lookup failed: %s", e)
        lines.sort()
        return lines

    def _get_familysearch_id(self, person: Person, db: Any) -> str:
        """
        Return the FamilySearch person ID for the person, or ''.

        The ID is taken from the canonical ``_FSFTID`` attribute, falling
        back to the person ID parsed from the tail of a ``_FSLINK`` event
        URL (``.../details/<id>``).
        """
        fs_id = get_fsftid(person)
        if fs_id:
            return fs_id
        try:
            for ref in person.get_event_ref_list():
                event = safe_get_event(db, ref.ref)
                if not event:
                    continue
                if str(event.get_type()) != "_FSLINK":
                    continue
                description = event.get_description() or ""
                tail = description.rstrip("/").split("/")[-1]
                if tail and tail != "details":
                    return tail
        except Exception as e:
            LOG.warning("FamilySearch ID lookup failed: %s", e)
        return ""

    def _format_event_line(self, event: Any, db: Any) -> str:
        """
        Format one event or fact as a ``Type: date, place (description)``
        line. Missing parts are omitted cleanly.
        """

        def clean(text: str) -> str:
            """Return text with line breaks and repeated spaces collapsed."""
            # Collapse embedded newlines/extra whitespace into spaces.
            return " ".join(text.split())

        type_name = clean(str(event.get_type()))
        date_str = clean(glocale.date_displayer.display(event.get_date_object()))
        place = ""
        place_handle = event.get_place_handle()
        if place_handle:
            try:
                place_obj = safe_get_place(db, place_handle)
                if place_obj:
                    place = clean(place_obj.get_name().get_value() or "")
            except Exception:
                pass
        description = clean(event.get_description() or "")
        parts = [part for part in (date_str, place) if part]
        line = _("%(type)s: %(details)s") % {
            "type": type_name,
            "details": ", ".join(parts),
        }
        if description:
            line += " (%s)" % description
        return line

    def _family_lines(self, person: Person, db: Any) -> list[str]:
        """
        Build the Family Relations section lines: father and mother on
        separate lines with their vital years, then spouse(s) with theirs.
        """
        lines = []
        for label, relateds in (
            (
                _("Father"),
                self._sorted_relatives(
                    self._get_parent_persons(person, db, family_role="father"), db
                ),
            ),
            (
                _("Mother"),
                self._sorted_relatives(
                    self._get_parent_persons(person, db, family_role="mother"), db
                ),
            ),
        ):
            for related in relateds:
                lines.append(
                    _("%(label)s: %(details)s")
                    % {
                        "label": label,
                        "details": self._related_name_with_vitals(related, db),
                    }
                )
        spouses = self._sorted_relatives(self._get_spouse_persons(person, db), db)
        if spouses:
            lines.append(
                _("Spouse: %s")
                % ", ".join(
                    self._related_name_with_vitals(spouse, db) for spouse in spouses
                )
            )
        return lines

    def _sorted_relatives(self, persons: list[Person], db: Any) -> list[Person]:
        """
        Return relatives in one order that does not depend on how either
        tree happens to store them (by name, then birth year), so the same
        people line up in the two detail panels.
        """

        def sort_key(related: Person) -> tuple[str, str]:
            """Return the (name, birth year) sort key of a relative."""
            try:
                birth_year = GWizardCompareWindow._get_event_year(
                    vital_event_ref(db, related, "birth"), db
                )
            except Exception:
                birth_year = ""
            return (name_displayer.display(related).casefold(), birth_year)

        return sorted(persons, key=sort_key)

    def _get_parent_persons(
        self, person: Person, db: Any, family_role: str | None = None
    ) -> list[Person]:
        """
        Return the Person objects of the person's parents, or [].

        :param family_role: Restrict to 'father', 'mother' or None for
            all parents across the person's parent families. Duplicate
            persons (from multiple parent families) are removed.
        """
        persons = []
        try:
            for family_handle in person.get_parent_family_handle_list():
                family = safe_get_family(db, family_handle)
                if not family:
                    continue
                if family_role == "father":
                    handles = [family.get_father_handle()]
                elif family_role == "mother":
                    handles = [family.get_mother_handle()]
                else:
                    handles = [
                        family.get_father_handle(),
                        family.get_mother_handle(),
                    ]
                for handle in handles:
                    if not handle:
                        continue
                    parent = safe_get_person(db, handle)
                    if parent and parent not in persons:
                        persons.append(parent)
        except Exception:
            pass
        return persons

    def _get_spouse_persons(self, person: Person, db: Any) -> list[Person]:
        """
        Return the Person objects of the person's spouses, or [].
        """
        persons = []
        try:
            for family_handle in person.get_family_handle_list():
                family = safe_get_family(db, family_handle)
                if not family:
                    continue
                father_handle = family.get_father_handle()
                mother_handle = family.get_mother_handle()
                person_handle = person.handle
                spouse_handle = None
                if father_handle and father_handle != person_handle:
                    spouse_handle = father_handle
                elif mother_handle and mother_handle != person_handle:
                    spouse_handle = mother_handle
                if spouse_handle:
                    spouse = safe_get_person(db, spouse_handle)
                    if spouse and spouse not in persons:
                        persons.append(spouse)
        except Exception:
            pass
        return persons

    def _vitals_text(self, related: Person, db: Any) -> str:
        """
        Return the compact vital summary (``b.<year> d.<year>``) of a
        related person, or ''.
        """
        try:
            birth_year = GWizardCompareWindow._get_event_year(
                vital_event_ref(db, related, "birth"), db
            )
        except Exception:
            birth_year = ""
        try:
            death_year = GWizardCompareWindow._get_event_year(
                vital_event_ref(db, related, "death"), db
            )
        except Exception:
            death_year = ""
        return " ".join(
            part
            for part in (
                "b. " + birth_year if birth_year else "",
                "d. " + death_year if death_year else "",
            )
            if part
        )

    def _children_lines(self, person: Person, db: Any) -> list[str]:
        """
        Build the Children section lines: children of each of the person's
        families, one per line with their vital years.
        """
        children: list[Person] = []
        seen: set[str] = set()
        try:
            for family_handle in person.get_family_handle_list():
                family = safe_get_family(db, family_handle)
                if not family:
                    continue
                for child_ref in family.get_child_ref_list():
                    if child_ref.ref in seen:
                        continue
                    seen.add(child_ref.ref)
                    child = safe_get_person(db, child_ref.ref)
                    if child:
                        children.append(child)
        except Exception as e:
            LOG.warning("Children lookup failed: %s", e)
        return [
            self._related_name_with_vitals(child, db)
            for child in self._sorted_relatives(children, db)
        ]

    def _related_name_with_vitals(self, related: Person, db: Any) -> str:
        """
        Return ``<display name> (b.<year> d.<year>)`` for a related
        person, omitting the parenthetical when no vitals are known.
        """
        name = name_displayer.display(related)
        vitals = self._vitals_text(related, db)
        if vitals:
            return "%s (%s)" % (name, vitals)
        return name

    def cb_previous(self, _button: Gtk.Button) -> None:
        """
        Move to the previous record that has differences.
        """
        if not self.diff_list:
            return
        self._order_diff_list()
        if self.diff_index <= 0:
            self.diff_index = len(self.diff_list) - 1
        else:
            self.diff_index -= 1
        self._highlight_diff()

    def cb_next(self, _button: Gtk.Button) -> None:
        """
        Move to the next record that has differences.
        """
        if not self.diff_list:
            return
        self._order_diff_list()
        self.diff_index = (self.diff_index + 1) % len(self.diff_list)
        self._highlight_diff()

    def cb_merge_dialog(self, _button: Gtk.Button) -> None:
        """
        Open the modal field-by-field merge dialog for the currently
        selected record pair.
        """
        pair = self._get_selected_pair()
        if pair is None:
            return
        source_handle, target_handle = pair
        if target_handle is None:
            LOG.info("No existing target for this person; add as new.")
            return
        from .gwizardmergedialog import GWizardMergeDialog

        dialog = GWizardMergeDialog(
            self.dbstate,
            self.gwizard,
            source_handle,
            target_handle,
            parent=self,
        )
        try:
            response = dialog.run()
        finally:
            dialog.destroy()
        # Re-activate the compare window: it is the transient parent of
        # the merge dialog, so presenting it restores focus without
        # requiring a click.
        self.present()
        # The dialog answers OK only once a merge has been applied; Cancel,
        # the title-bar X and Escape change nothing, so the panels are
        # left as they are instead of being rebuilt.
        if response != Gtk.ResponseType.OK:
            return
        # The incoming/source file is immutable, but rebuilding the compare
        # models is necessary because the tree-side match and diff state may
        # have changed. Preserve the incoming person that initiated the merge
        # so the refresh does not jump back to the first row.
        # Rebuild both panels so the merged data and the diff list
        # reflect the new state.
        self.select_category("person", select_first=False)
        if not self._return_to_person(source_handle):
            self._select_first_diff()

    def _reject_pair(
        self, source_handle: PersonHandle, target_handle: PersonHandle
    ) -> None:
        """Unpair two people and remember the rejection for this session."""
        target_person_handle = PersonHandle(target_handle)
        self._rejected.setdefault(source_handle, set()).add(target_handle)
        if self._pair_map.get(source_handle) == target_handle:
            self._pair_map[source_handle] = None
        if self._pair_map_rev.get(target_person_handle) == source_handle:
            del self._pair_map_rev[target_person_handle]

        for index, entry in enumerate(self.diff_list):
            if entry["source_handle"] == source_handle:
                entry["target_handle"] = None
                self.diff_index = index
                break
        else:
            self.diff_list.append(
                {"source_handle": source_handle, "target_handle": None}
            )
            self.diff_index = len(self.diff_list) - 1

        self._mark_row(self.left_panel["store"], source_handle)
        if target_handle not in self._pair_map_rev:
            self._mark_row(self.right_panel["store"], target_handle, "o")

        person = safe_get_person(self.source_db, source_handle)
        self._syncing = True
        try:
            self.right_panel["tree"].get_selection().unselect_all()
            if person is not None:
                self._scroll_to_position(
                    self.right_panel,
                    group=self._person_group_name(self.source_db, person),
                    name_str=name_displayer.display(person),
                )
        finally:
            self._syncing = False
        self._update_diff_status()

    def cb_add_new(self, _button: Gtk.Button) -> None:
        """
        Add the selected incoming person as a new person in the tree.
        """
        pair = self._get_selected_pair()
        if pair is None:
            return
        if pair[1] is not None:
            self._reject_pair(pair[0], pair[1])
            return
        source_handle = pair[0]
        from gramps.gen.gwizard.gwizardgedcom import format_link_summary
        from gramps.gui.dialog import WarningDialog
        from .gwizardmergedialog import GWizardAddNewDialog

        try:
            dialog = GWizardAddNewDialog(self.gwizard, source_handle, parent=self)
        except Exception as exc:  # pragma: no cover
            LOG.exception("Add as new failed: %s", exc)
            ErrorDialog(_("Add as New failed"), str(exc), parent=self)
            return
        try:
            response = dialog.run()
            link_families = dialog.link_families
            add_missing_relatives = dialog.add_missing_relatives
        finally:
            dialog.destroy()
        if response != Gtk.ResponseType.OK:
            self.present()
            return
        try:
            self.gwizard.run_step(
                "apply",
                source_person_handle=source_handle,
                target_person_handle=None,
                resolutions={},
                link_families=link_families,
                add_missing_relatives=add_missing_relatives,
            )
        except Exception as exc:  # pragma: no cover
            LOG.exception("Add as new failed: %s", exc)
            ErrorDialog(_("Add as New failed"), str(exc), parent=self)
            return
        self.present()
        # Rebuild, then come back to the person just added (now matched
        # to the new person in the tree) instead of the first difference.
        self.select_category("person", select_first=False)
        if not self._return_to_person(source_handle):
            self._select_first_diff()
        problems = format_link_summary(self.gwizard.context.get("link_summary", []))
        if problems:
            WarningDialog(
                _("Some relationships were not linked"),
                # The dialog reads this text as Pango markup.
                GLib.markup_escape_text(problems),
                parent=self,
            )

    def cb_close(self, _button: Gtk.Button) -> None:
        """
        Handle window close button.
        """
        self._cancel_pending_scroll_sync()
        self._cancel_pending_reveal()
        self.close()

    def cb_delete_event(self, *args: Any) -> bool:
        """
        Handle title-bar close so it cleans up like the Close button.

        Without this, the window is destroyed while staying registered
        with the window manager, so the next run raises WindowActiveError.
        Returning True stops GTK's default destroy so close() runs first
        (close() itself destroys the window via close_track).
        """
        self._cancel_pending_scroll_sync()
        self._cancel_pending_reveal()
        self.close()
        return True

    def _cancel_pending_reveal(self) -> None:
        """Cancel a pending row reveal (see _schedule_reveal)."""
        pending = getattr(self, "_reveal_idle_id", None)
        if pending is not None:
            try:
                GLib.source_remove(pending)
            except Exception:  # pragma: no cover - already fired/removed
                pass
            self._reveal_idle_id = None

    def _cancel_pending_scroll_sync(self) -> None:
        """
        Cancel any pending debounced scroll-sync timer.
        """
        pending = getattr(self, "_scroll_debounce_id", None)
        if pending is not None:
            try:
                GLib.source_remove(pending)
            except Exception:  # pragma: no cover - already fired/removed
                pass
            self._scroll_debounce_id = None

    def cb_left_selection_changed(self, selection: Gtk.TreeSelection) -> None:
        """
        Synchronize selection from left to right panel.

        When a person is selected in the left panel, scroll the right panel
        to show the matched counterpart (if any), or the alphabetical
        insertion point when no match exists.

        Replaced: GWizardFileMergeCompareWindow does no panel mirroring.
        """
        if self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            self._sync_selection(self.left_panel, self.right_panel)
        finally:
            self._syncing_selection = False

    def cb_right_selection_changed(self, selection: Gtk.TreeSelection) -> None:
        """
        Synchronize selection from right to left panel.

        When a person is selected in the right panel, scroll the left panel
        to show the matched counterpart (if any), or the alphabetical
        insertion point when no match exists.

        Replaced: GWizardFileMergeCompareWindow does no panel mirroring.
        """
        if self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            self._sync_selection(self.right_panel, self.left_panel)
        finally:
            self._syncing_selection = False

    def _sync_selection(
        self, source_panel: dict[str, Any], target_panel: dict[str, Any]
    ) -> None:
        """
        Sync the target panel to show the counterpart of the source selection.

        Uses the current selection in the source panel to look up the matched
        counterpart in the other database via the pairing map, then scrolls
        the target panel to show that counterpart's row.
        """
        source_tree = source_panel["tree"]
        target_tree = target_panel["tree"]

        # Get the current selection from the source tree
        selection = source_tree.get_selection()
        model, tree_iter = selection.get_selected()

        if not tree_iter:
            return

        # Get the handle of the selected row
        handle = model.get_value(tree_iter, 0)
        if not handle:
            # Empty handle means it's a group header; skip
            return

        # Determine which database the source handle belongs to
        is_source_left = source_panel is self.left_panel
        source_db = self.source_db if is_source_left else self.dbstate.db
        target_db = self.dbstate.db if is_source_left else self.source_db

        person = safe_get_person(source_db, handle)
        if not person:
            return

        group = self._person_group_name(source_db, person)
        name_str = name_displayer.display(person)

        # Look up counterpart in the pairing map
        counterpart = self._get_counterpart(handle, from_source=is_source_left)

        if counterpart:
            # Counterpart exists; select and scroll to it. The pairing map
            # can hold a handle that a merge has since deleted, in which
            # case there is no counterpart to select.
            counterpart_person = safe_get_person(target_db, counterpart)
            if counterpart_person is None:
                self._scroll_to_position(
                    target_panel,
                    group=group,
                    name_str=name_str,
                )
                return
            self._select_person_or_position(
                target_panel,
                counterpart,
                group=self._person_group_name(target_db, counterpart_person),
                name_str=name_str,
            )
        else:
            # No counterpart; scroll to alphabetical insertion point but
            # leave it unselected so the row can be added as new.
            self._scroll_to_position(
                target_panel,
                group=group,
                name_str=name_str,
            )

    def cb_left_vscroll_changed(self, adj: Gtk.Adjustment) -> None:
        """
        Debounced vertical scroll sync from left to right.

        Schedules a sync after scrolling stops (200ms debounce) to avoid
        excessive processing during continuous scroll operations.

        Replaced: GWizardFileMergeCompareWindow does no panel mirroring.
        """
        if self._syncing_scroll or self._suppress_scroll_sync:
            return
        self._schedule_scroll_sync(self.left_panel, self.right_panel)

    def cb_right_vscroll_changed(self, adj: Gtk.Adjustment) -> None:
        """
        Debounced vertical scroll sync from right to left.

        Schedules a sync after scrolling stops (200ms debounce) to avoid
        excessive processing during continuous scroll operations.

        Replaced: GWizardFileMergeCompareWindow does no panel mirroring.
        """
        if self._syncing_scroll or self._suppress_scroll_sync:
            return
        self._schedule_scroll_sync(self.right_panel, self.left_panel)

    def _schedule_scroll_sync(
        self, source_panel: dict[str, Any], target_panel: dict[str, Any]
    ) -> None:
        """
        Schedule a debounced scroll sync after scrolling stops.
        """
        # Cancel any pending sync
        if self._scroll_debounce_id is not None:
            GLib.source_remove(self._scroll_debounce_id)
            self._scroll_debounce_id = None

        # Schedule a new sync after 200ms of no scroll activity
        def cb_sync() -> bool:
            """Scroll the other panel to match, once."""
            self._sync_scroll_panel(source_panel, target_panel)
            self._scroll_debounce_id = None
            return False  # Remove the source

        self._scroll_debounce_id = GLib.timeout_add(200, cb_sync)

    def _sync_scroll_panel(
        self, source_panel: dict[str, Any], target_panel: dict[str, Any]
    ) -> None:
        """
        Sync target panel to show the counterpart of the source panel's
        current selection.

        Uses the currently selected row in the source panel to find the
        matched counterpart, avoiding expensive iteration through all rows.
        """
        if self._syncing_scroll:
            return
        self._syncing_scroll = True
        try:
            source_tree = source_panel["tree"]
            target_tree = target_panel["tree"]

            # Use the current selection (fast O(1) lookup)
            selection = source_tree.get_selection()
            model, tree_iter = selection.get_selected()

            if not tree_iter:
                return

            handle = model.get_value(tree_iter, 0)
            if not handle:
                return

            # Determine which database the source handle belongs to
            is_source_left = source_panel is self.left_panel
            source_db = self.source_db if is_source_left else self.dbstate.db
            target_db = self.dbstate.db if is_source_left else self.source_db

            person = safe_get_person(source_db, handle)
            if not person:
                return

            group = self._person_group_name(source_db, person)
            name_str = name_displayer.display(person)

            # Look up counterpart in the pairing map
            counterpart = self._get_counterpart(handle, from_source=is_source_left)

            if counterpart:
                # Counterpart exists; select and scroll to it
                counterpart_person = safe_get_person(target_db, counterpart)
                self._select_person_or_position(
                    target_panel,
                    counterpart,
                    group=(
                        self._person_group_name(target_db, counterpart_person)
                        if counterpart_person
                        else group
                    ),
                    name_str=name_str,
                )
            else:
                # No counterpart; scroll to alphabetical insertion point but
                # leave it unselected so the row can be added as new.
                self._scroll_to_position(
                    target_panel,
                    group=group,
                    name_str=name_str,
                )
        finally:
            self._syncing_scroll = False

    def cb_left_hscroll_changed(self, adj: Gtk.Adjustment) -> None:
        """
        Debounced horizontal scroll sync from left to right.

        Replaced: GWizardFileMergeCompareWindow does no panel mirroring.
        """
        if self._syncing_scroll or self._suppress_scroll_sync:
            return
        self._schedule_scroll_sync(self.left_panel, self.right_panel)

    def cb_right_hscroll_changed(self, adj: Gtk.Adjustment) -> None:
        """
        Debounced horizontal scroll sync from right to left.

        Replaced: GWizardFileMergeCompareWindow does no panel mirroring.
        """
        if self._syncing_scroll or self._suppress_scroll_sync:
            return
        self._schedule_scroll_sync(self.right_panel, self.left_panel)
