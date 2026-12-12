#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009   Stephane Charette
# Copyright (C) 2016-       Serge Noiraud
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
"Find possible loop in a people descendance"

# ------------------------------------------------------------------------
#
# Standard Python modules
#
# ------------------------------------------------------------------------
import logging
from time import monotonic
from collections.abc import Generator
from typing import Any

# ------------------------------------------------------------------------
#
# GNOME/GTK modules
#
# ------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject, GLib

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gui.plug import tool
from gramps.gui.editors import EditFamily
from gramps.gen.errors import WindowActiveError
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.utils import ProgressMeter
from gramps.gui.display import display_help
from gramps.gui.glade import Glade
from gramps.gui.familyloops import FamilyLoopScan
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext  # else "nearby" comments are ignored
LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Find_database_loop", "manual")


# ------------------------------------------------------------------------
#
# FindLoop class
#
# ------------------------------------------------------------------------
class FindLoop(ManagedWindow):
    """
    Find loops in the family tree.
    """

    def __init__(self, dbstate, user, options_class, name, callback=None):
        uistate = user.uistate

        self.title = _("Find database loop")
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.dbstate = dbstate
        self.uistate = uistate
        self.db = dbstate.db
        self._closed = False
        self._retired = False
        self._in_batch = False
        self._reading = False
        self._pending: list[Generator[tuple[str, Any], None, None]] = []
        self._source = 0
        self._generation = 0
        self._revision = 0
        self._run: dict[str, Any] | None = None
        self._handlers: list[tuple[Any, int]] = []
        self.progress: ProgressMeter | None = None

        top_dialog = Glade()

        top_dialog.connect_signals(
            {
                "destroy_passed_object": self.close,
                "on_help_clicked": self.on_help_clicked,
                "on_delete_event": self.close,
            }
        )

        window = top_dialog.toplevel
        title = top_dialog.get_object("title")
        self.set_window(window, title, self.title)

        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_margin_start(8)
        self.status.set_margin_end(8)
        self.window.get_content_area().pack_start(self.status, False, False, 6)
        self.find_button = Gtk.Button(label=_("Find again"))
        self.find_button.connect("clicked", self.cb_find)
        self.window.get_content_area().pack_start(self.find_button, False, False, 6)

        self.model = Gtk.ListStore(
            GObject.TYPE_STRING,  # 0==father id
            GObject.TYPE_STRING,  # 1==father
            GObject.TYPE_STRING,  # 2==son id
            GObject.TYPE_STRING,  # 3==son
            GObject.TYPE_STRING,  # 4==family gid
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,  # 6==exact family handle
            GObject.TYPE_STRING,  # 7==exact parent handle
            GObject.TYPE_STRING,  # 8==exact child handle
            GObject.TYPE_STRING,  # 9==closing family handle
            GObject.TYPE_STRING,  # 10==closing parent handle
            GObject.TYPE_STRING,  # 11==closing child handle
        )  # 5==loop number
        self.model.set_sort_column_id(Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID, 0)

        self.treeview = top_dialog.get_object("treeview")
        self.treeview.set_model(self.model)
        col0 = Gtk.TreeViewColumn("", Gtk.CellRendererText(), text=5)
        col1 = Gtk.TreeViewColumn(_("Record ID"), Gtk.CellRendererText(), text=0)
        col2 = Gtk.TreeViewColumn(_("Parent"), Gtk.CellRendererText(), text=1)
        col3 = Gtk.TreeViewColumn(_("Record ID"), Gtk.CellRendererText(), text=2)
        col4 = Gtk.TreeViewColumn(_("Child"), Gtk.CellRendererText(), text=3)
        col5 = Gtk.TreeViewColumn(_("Family ID"), Gtk.CellRendererText(), text=4)
        col1.set_resizable(True)
        col2.set_resizable(True)
        col3.set_resizable(True)
        col4.set_resizable(True)
        col5.set_resizable(True)
        col1.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col2.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col3.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col4.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col5.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        self.treeview.append_column(col0)
        self.treeview.append_column(col1)
        self.treeview.append_column(col2)
        self.treeview.append_column(col3)
        self.treeview.append_column(col4)
        self.treeview.append_column(col5)
        self.treeselection = self.treeview.get_selection()
        self.treeview.connect("row-activated", self.rowactivated_cb)

        self.connect_search_signals()
        self.show()
        self.cb_find(self.find_button)

    def same_tree(self) -> bool:
        """Require the original effective database and open-tree lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def cb_find(self, button: Gtk.Button) -> None:
        """Stage a same-tree replacement while retaining the complete loop review."""
        if self._run is not None or not self.same_tree():
            return
        if self.uistate.busy:
            self.status.set_text(_("Wait for the current operation before searching."))
            return
        self._generation += 1
        try:
            model, selected = self.treeselection.get_selected()
            key = tuple(model[selected][6:12]) if selected is not None else None
            scanner = FamilyLoopScan(self.db)
            run = {
                "generation": self._generation,
                "revision": self._revision,
                "scanner": scanner,
                "iterator": scanner.scan(),
                "model": Gtk.ListStore(*([str] * 12)),
                "key": key,
                "reference": None,
                "cancelled": False,
            }
            self._run = run
            self.find_button.set_sensitive(False)
            self.status.set_text(
                _(
                    "Reading native descendant paths. Previous complete results remain available."
                )
            )
            progress = ProgressMeter(
                self.title,
                _("Looking for possible loops"),
                parent=self.window,
                can_cancel=True,
                cancel_callback=self.cb_cancel,
            )
            if self._run is not run or not self.same_tree():
                progress.close()
                return
            self.progress = progress
            progress.set_pass(_("Inspecting native Person roots"), scanner.total)
            if self._run is run:
                self._source = GLib.idle_add(self.cb_scan_batch, run["generation"])
        except Exception:
            LOG.warning("Could not start native family-loop discovery")
            self.finish_search(_("The native loop search could not start."))

    def cb_cancel(self, *args: Any) -> bool:
        """Cancel discovery between native reads without changing any record."""
        if self._run is not None:
            self._run["cancelled"] = True
        if self.progress is not None:
            self.progress.handle_cancel(*args)
        return True

    def search_problem(self, run: dict[str, Any]) -> str:
        """Require one unchanged original family graph and name-display context."""
        if not self.same_tree() or run["generation"] != self._generation:
            return _("The original family tree is no longer available.")
        if run["revision"] != self._revision:
            return _(
                "Saved records or name display changed. Run Find again for current paths."
            )
        return ""

    def cb_scan_batch(self, generation: int) -> bool:
        """Stage a bounded non-recursive slice without exposing incomplete loop paths."""
        run = self._run
        if run is None or generation != run["generation"] or self._closed:
            return False
        if self._in_batch:
            return True
        self._in_batch = True
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                problem = self.search_problem(run)
                if problem or run["cancelled"]:
                    self.finish_search(problem, run["cancelled"])
                    return False
                try:
                    self._reading = True
                    try:
                        kind, value = next(run["iterator"])
                    finally:
                        self._reading = False
                        pending, self._pending = self._pending, []
                        for iterator in pending:
                            iterator.close()
                except StopIteration:
                    self.finish_search()
                    return False
                if self._run is not run or self._closed or self.progress is None:
                    return False
                if kind == "row":
                    node = run["model"].append(value)
                    if tuple(value[6:12]) == run["key"]:
                        run["reference"] = Gtk.TreeRowReference.new(
                            run["model"],
                            run["model"].get_path(node),
                        )
                elif kind == "root":
                    self.progress.step()
                if self._run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            scanner = run["scanner"]
            if self.progress is None:
                return False
            self.progress.set_header(
                _(
                    "%(roots)d/%(total)d roots; %(links)d child links; %(loops)d loop groups"
                )
                % {
                    "roots": scanner.roots,
                    "total": scanner.total,
                    "links": scanner.links,
                    "loops": scanner.loops,
                }
            )
            return self._run is run
        except Exception:
            LOG.warning("Native family-loop discovery could not finish")
            self.finish_search(_("A native descendant-path read failed."))
            return False
        finally:
            self._in_batch = False

    def finish_search(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish a complete same-revision loop review or retain the preceding one."""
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
                try:
                    run["iterator"].close()
                except Exception:
                    LOG.warning("Could not release the native loop reader")
        if self._closed:
            return
        self.find_button.set_sensitive(self.same_tree())
        if self._retired:
            self.status.set_text(
                _(
                    "The original tree closed or changed. Reopen this tool in the intended tree."
                )
            )
            return
        if run is None:
            if problem:
                self.status.set_text(problem)
            return
        problem = problem or self.search_problem(run)
        if problem or cancelled:
            self.status.set_text(
                _(
                    "Search cancelled. Previous complete loop results and selection are retained."
                )
                if cancelled
                else _(
                    "Search stopped. Previous complete loop results are retained. %s"
                )
                % problem
            )
            return
        sort_column, order = self.model.get_sort_column_id()
        self.model = run["model"]
        self.model.set_sort_column_id(
            (
                sort_column
                if sort_column is not None
                else Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID
            ),
            order,
        )
        self.treeview.set_model(self.model)
        if run["reference"] is not None:
            path = run["reference"].get_path()
            if path is not None:
                self.treeselection.select_path(path)
        scanner = run["scanner"]
        self.status.set_text(
            _(
                "Complete search: %(roots)d Person roots, %(loops)d loop groups, %(rows)d path rows."
            )
            % {"roots": scanner.roots, "loops": scanner.loops, "rows": len(self.model)}
        )

    def connect_search_signals(self) -> None:
        """Observe saved graph changes and native name-display changes without side effects."""
        for source, signals, callback in (
            (self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed),
            (self.uistate, ("nameformat-changed",), self.cb_saved_records),
            (
                self.db,
                tuple(
                    "%s-%s" % (category, action)
                    for category in ("person", "family")
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_saved_records,
            ),
        ):
            for signal in signals:
                handler = source.connect(signal, callback)
                if handler is not None:
                    self._handlers.append((source, handler))

    def cb_saved_records(self, *args: Any) -> None:
        """Retain inspection while retiring any mixed-state replacement scan."""
        self._revision += 1
        if not self._closed:
            self.status.set_text(
                _(
                    "Saved records or name display changed. Existing loop rows remain inspectable; run Find again."
                )
            )

    def cb_tree_changed(self, *args: Any) -> None:
        """Erase private loop rows and retire the original database lifetime."""
        self._retired = True
        self.model.clear()
        self.find_button.set_sensitive(False)
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )
        if self._run is not None:
            self._run["cancelled"] = True
            if not self._in_batch:
                self.finish_search()

    def clean_up(self) -> None:
        """Release idle scans, explicit paths and all native lifetime observers."""
        self._closed = True
        self.finish_search(cancelled=True)
        for source, handler in self._handlers:
            source.disconnect(handler)
        self._handlers.clear()
        self.model.clear()
        ManagedWindow.clean_up(self)

    def rowactivated_cb(self, treeview, path, column):
        """
        Called when a row is activated.
        """
        if not self.same_tree() or treeview.get_model() is not self.model:
            return False
        try:
            iter_ = self.model.get_iter(path)
            handle = self.model.get_value(iter_, 6)
            fam = self.db.get_family_from_handle(handle)
        except Exception:
            fam = None
        if fam:
            try:
                EditFamily(self.dbstate, self.uistate, [], fam)
            except WindowActiveError:
                pass
            return True
        self.status.set_text(_("This Family is no longer available. Run Find again."))
        return False

    def on_help_clicked(self, obj):
        """
        Display the relevant portion of Gramps manual.
        """
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def close(self, *obj):
        ManagedWindow.close(self, *obj)


# ------------------------------------------------------------------------
#
# FindLoopOptions
#
# ------------------------------------------------------------------------
class FindLoopOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        """Initialize the options class"""
        tool.ToolOptions.__init__(self, name, person_id)
