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

"""Tools/Analysis and Exploration/Compare Individual Events"""

# ------------------------------------------------------------------------
#
# python modules
#
# ------------------------------------------------------------------------
import os
import logging
import tempfile
from time import monotonic
from collections.abc import Iterator
from typing import Any
from collections import defaultdict, deque

# ------------------------------------------------------------------------
#
# GNOME/GTK modules
#
# ------------------------------------------------------------------------
from gi.repository import Gtk, GLib

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.filters import GenericFilter, rules
from gramps.gui.filters import build_filter_model
from gramps.gen.sort import Sort
from gramps.gui.utils import ProgressMeter
from gramps.gen.utils.docgen import ODSTab
from gramps.gen.const import CUSTOM_FILTERS, URL_MANUAL_PAGE
from gramps.gen.errors import WindowActiveError, HandleError
from gramps.gen.datehandler import get_date
from gramps.gui.dialog import WarningDialog
from gramps.gui.plug import tool
from gramps.gen.plug.report import utils
from gramps.gui.display import display_help
from gramps.gui.managedwindow import ManagedWindow
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gui.glade import Glade
from gramps.gui.editors import FilterEditor, EditPerson, EditEvent
from gramps.gen.constfunc import get_curr_dir
from gramps.gen.display.place import displayer as _pd
from gramps.gen.types import PersonHandle, EventHandle

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(__name__)

WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Compare_Individual_Events", "manual")


# ------------------------------------------------------------------------
#
# EventCmp
#
# ------------------------------------------------------------------------
class TableReport:
    """
    This class provides an interface for the spreadsheet table
    used to save the data into the file.
    """

    def __init__(self, filename, doc):
        self.filename = filename
        self.doc = doc

    def initialize(self, cols):
        self.doc.open(self.filename)
        self.doc.start_page()

    def finalize(self):
        self.doc.end_page()
        self.doc.close()

    def write_table_data(self, data, skip_columns=[]):
        self.doc.start_row()
        index = -1
        for item in data:
            index += 1
            if index not in skip_columns:
                self.doc.write_cell(item)
        self.doc.end_row()

    def set_row(self, val):
        self.row = val + 2

    def write_table_head(self, data):
        self.doc.start_row()
        list(map(self.doc.write_cell, data))
        self.doc.end_row()


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class EventComparison(tool.Tool, ManagedWindow):
    """Prepare complete native Person-filtered Event comparison snapshots."""

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Retain native filters, multiple comparison windows and original options."""
        tool.Tool.__init__(self, dbstate, options_class, name)
        ManagedWindow.__init__(self, user.uistate, [], self)
        self.dbstate = dbstate
        self._closed = False
        self._retired = False
        self._revision = 0
        self._filter_revision = 0
        self._filters_loaded = False
        self._generation = 0
        self._source = 0
        self._in_batch = False
        self._reading = False
        self._pending: list[Any] = []
        self._handlers: list[tuple[Any, int]] = []
        self._run: dict[str, Any] | None = None
        self.progress: ProgressMeter | None = None
        self.results: list[EventComparisonResults] = []
        self.filter_model: Gtk.ListStore | None = None
        self.all_filter = GenericFilter()
        self.all_filter.set_name(_("Entire Database"))
        self.all_filter.add_rule(rules.person.Everyone([]))
        self.filterDialog = Glade(toplevel="filters", also_load=["liststore1"])
        self.filterDialog.connect_signals(
            {
                "on_apply_clicked": self.on_apply_clicked,
                "on_editor_clicked": self.filter_editor_clicked,
                "on_help_clicked": self.on_help_clicked,
                "destroy_passed_object": self.close,
                "on_write_table": self.cb_unused,
            }
        )
        self.filters = self.filterDialog.get_object("filter_list")
        self.label = _("Event comparison filter selection")
        self.set_window(
            self.filterDialog.toplevel,
            self.filterDialog.get_object("title1"),
            self.label,
        )
        self.setup_configs("interface.eventcomparison", 640, 260)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.window.get_content_area().pack_start(self.status, False, False, 8)
        self.on_filters_changed("Person")
        self._handlers.append(
            (
                self.uistate,
                self.uistate.connect("filters-changed", self.on_filters_changed),
            )
        )
        self._handlers.append(
            (
                self.uistate,
                self.uistate.connect(
                    "filter-name-changed", self.cb_filter_name_changed
                ),
            )
        )
        for source, signals, callback in (
            (self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed),
            (
                self.uistate,
                ("nameformat-changed", "placeformat-changed"),
                self.cb_saved_records,
            ),
            (
                self.db,
                tuple(
                    "%s-%s" % (category, action)
                    for category in (
                        "person",
                        "family",
                        "event",
                        "place",
                        "source",
                        "citation",
                        "repository",
                        "media",
                        "note",
                        "tag",
                        "dnatest",
                        "dnamatch",
                    )
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_saved_records,
            ),
        ):
            for signal in signals:
                key = source.connect(signal, callback)
                if key is not None:
                    self._handlers.append((source, key))
        self.status.set_text(
            _(
                "Apply creates a complete comparison in a new window. Existing comparisons remain available."
            )
        )
        self.show()

    def cb_unused(self, obj: Any) -> None:
        """Accept the unrelated result-dialog signal in the shared native Glade file."""

    def same_tree(self) -> bool:
        """Require the original open database and tool lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def on_filters_changed(self, name_space: str) -> None:
        """Retain exact filter identity, or a unique surviving name, across edits."""
        if self._closed or self._retired:
            return
        self._filter_revision += 1
        if name_space != "Person":
            return
        old = None
        if self.filter_model is not None and self.filters.get_active() >= 0:
            old = self.filter_model[self.filters.get_active()][1]
        self.filter_model = build_filter_model("Person", [self.all_filter])
        self.filters.set_model(self.filter_model)
        if old is None and not self._filters_loaded:
            saved = self.options.handler.options_dict["filter"]
            selected = saved if 0 <= saved < len(self.filter_model) else -1
        elif old is None:
            selected = -1
        else:
            exact = [i for i, row in enumerate(self.filter_model) if row[1] is old]
            named = [
                i
                for i, row in enumerate(self.filter_model)
                if row[1].get_name() == old.get_name()
            ]
            selected = exact[0] if exact else named[0] if len(named) == 1 else -1
        self.filters.set_active(selected)
        self._filters_loaded = True
        if selected < 0:
            self.status.set_text(
                _(
                    "The saved or selected filter is no longer available. Select the intended Person filter."
                )
            )
        for result in self.results:
            result.update_actions()

    def cb_filter_name_changed(
        self, namespace: str, old_name: str, new_name: str
    ) -> None:
        """Retire reads when a native filter or one of its dependencies is renamed."""
        self.on_filters_changed(namespace)

    def resolve_filter(self, snapshot: dict[str, Any]) -> Any:
        """Resolve the captured filter without silently substituting another filter."""
        if self.filter_model is None:
            return None
        exact = [row[1] for row in self.filter_model if row[1] is snapshot["filter"]]
        if exact:
            return exact[0]
        named = [
            row[1]
            for row in self.filter_model
            if row[1].get_name() == snapshot["filter_name"]
        ]
        return named[0] if len(named) == 1 else None

    def on_help_clicked(self, obj: Any) -> None:
        """Open the original native manual section."""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Keep the original tool menu grouping."""
        return (_("Filter selection"), _("Event Comparison tool"))

    def filter_editor_clicked(self, obj: Any) -> None:
        """Retain the original native Person filter editor."""
        if not self.same_tree():
            return
        try:
            FilterEditor("Person", CUSTOM_FILTERS, self.dbstate, self.uistate)
        except WindowActiveError:
            pass

    def on_apply_clicked(self, obj: Any) -> None:
        """Create a new complete comparison for the selected native Person filter."""
        index = self.filters.get_active()
        if self.filter_model is None or not 0 <= index < len(self.filter_model):
            self.status.set_text(_("Select the intended Person filter before Apply."))
            return
        self.options.handler.options_dict["filter"] = index
        self.options.handler.save_options()
        self.start_comparison(self.filter_model[index][1])

    def start_comparison(self, cfilter: Any, target: Any = None) -> None:
        """Capture the native filter and revision before preparing a detached replacement."""
        if self._run is not None or not self.same_tree():
            return
        if self.uistate.busy:
            self.status.set_text(
                _("Wait for the current operation before comparing Events.")
            )
            return
        self._generation += 1
        run = {
            "generation": self._generation,
            "revision": self._revision,
            "filter_revision": self._filter_revision,
            "filter": cfilter,
            "filter_name": cfilter.get_name(),
            "target": target,
            "cancelled": False,
            "people": [],
            "records": [],
            "rows": [],
            "metadata": [],
            "frequency": defaultdict(int),
            "creator": self.db.get_researcher().get_name(),
        }
        run["iterator"] = self.prepare_comparison(run)
        self._run = run
        self.filterDialog.get_object("button26").set_sensitive(False)
        if target is not None:
            target._reading = True
            target.status.set_text(
                _(
                    "Reading a replacement. The previous complete comparison remains inspectable."
                )
            )
            target.update_actions()
        try:
            self.status.set_text(
                _(
                    "Reading a complete native comparison. One blocking native filter must return before cancellation can take effect."
                )
            )
            progress = ProgressMeter(
                _("Comparing Events"),
                _("Selecting people"),
                parent=self.window,
                can_cancel=True,
                cancel_callback=self.cb_cancel,
            )
            if self._run is not run or not self.same_tree():
                progress.close()
                return
            self.progress = progress
            progress.set_pass(
                _("Reading native Event references"), self.db.get_number_of_people()
            )
            if self._run is run:
                self._source = GLib.idle_add(self.cb_read_batch, run["generation"])
        except Exception:
            LOG.warning("Could not start native Event comparison")
            self.finish_comparison(_("The Event comparison could not start."))

    def prepare_comparison(self, run: dict[str, Any]) -> Iterator[str]:
        """Retain native filter, frequency-ranked columns and continuation-row semantics."""
        run["people"] = run["filter"].apply(self.db, self.db.iter_person_handles())
        run["people"].sort(key=Sort(self.db).by_last_name_key)
        yield "filter"
        for handle in run["people"]:
            person = self.db.get_person_from_handle(handle)
            if person is None:
                raise HandleError(_("A selected Person is no longer available."))
            record = {
                "handle": handle,
                "name": person.get_primary_name().get_name(),
                "id": person.gramps_id,
                "events": [],
            }
            count_types = True
            for index, reference in enumerate(person.get_event_ref_list()):
                event = self.db.get_event_from_handle(reference.ref)
                if event is None:
                    raise HandleError(
                        _("A selected Event reference is no longer available.")
                    )
                event_type = str(event.get_type())
                if not event_type:
                    count_types = False
                if count_types:
                    run["frequency"][event_type] += 1
                place_name = ""
                if event.get_place_handle():
                    place_name = _pd.display(
                        self.db, self.db.get_place_from_handle(event.get_place_handle())
                    )
                record["events"].append(
                    {
                        "handle": reference.ref,
                        "reference_index": index,
                        "type": event_type,
                        "date": get_date(event),
                        "sortdate": "%09d" % event.get_date_object().get_sort_value(),
                        "place": place_name,
                        "role": str(reference.get_role()),
                        "id": event.gramps_id,
                    }
                )
                yield "reference"
            run["records"].append(record)
            yield "person"
        run["event_titles"] = [
            name
            for name, frequency in sorted(
                run["frequency"].items(), key=lambda pair: pair[1], reverse=True
            )
        ]
        titles = [_("Person"), _("ID")]
        for event_name in run["event_titles"]:
            titles.extend(
                [
                    _("%(event_name)s Date") % {"event_name": event_name},
                    "sort",
                    _("%(event_name)s Place") % {"event_name": event_name},
                ]
            )
        run["titles"] = titles
        run["model"] = Gtk.ListStore(*([str] * len(titles) + [int]))
        for record in run["records"]:
            buckets: defaultdict[str, deque[dict[str, Any]]] = defaultdict(deque)
            for event in record["events"]:
                buckets[event["type"]].append(event)
            first = True
            occurrence = 0
            while True:
                row = [record["name"], record["id"]] if first else ["", ""]
                events = []
                added = False
                for event_type in run["event_titles"]:
                    if buckets[event_type]:
                        event = buckets[event_type].popleft()
                        row.extend([event["date"], event["sortdate"], event["place"]])
                        events.append(event)
                        added = True
                    else:
                        row.extend([""] * 3)
                if not first and not added:
                    break
                index = len(run["rows"])
                run["rows"].append(row)
                run["metadata"].append(
                    {
                        "person": record["handle"],
                        "name": record["name"],
                        "id": record["id"],
                        "occurrence": occurrence,
                        "events": events,
                    }
                )
                run["model"].append(row + [index])
                first = False
                occurrence += 1
                yield "row"

    def cb_cancel(self, *args: Any) -> bool:
        """Cancel only the detached read, between native operations."""
        if self._run is not None:
            self._run["cancelled"] = True
        if self.progress is not None:
            self.progress.handle_cancel(*args)
        return True

    def run_problem(self, run: dict[str, Any]) -> str:
        """Require an unchanged original tree, saved revision and Person filter catalogue."""
        if not self.same_tree() or run["generation"] != self._generation:
            return _("The original tree closed or changed.")
        if (
            run["revision"] != self._revision
            or run["filter_revision"] != self._filter_revision
        ):
            return _(
                "Saved records, name display or Person filters changed. Read the comparison again."
            )
        target = run["target"]
        if target is not None and target._closed:
            return _("The comparison window closed.")
        return ""

    def cb_read_batch(self, generation: int) -> bool:
        """Prepare bounded native reads without publishing partial comparison rows."""
        run = self._run
        if run is None or generation != run["generation"] or self._closed:
            return False
        if self._in_batch:
            return True
        self._in_batch = True
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                problem = self.run_problem(run)
                if problem or run["cancelled"]:
                    self.finish_comparison(problem, run["cancelled"])
                    return False
                try:
                    self._reading = True
                    try:
                        stage = next(run["iterator"])
                    finally:
                        self._reading = False
                        pending, self._pending = self._pending, []
                        for iterator in pending:
                            iterator.close()
                except StopIteration:
                    self.finish_comparison()
                    return False
                if self._run is not run or self._closed or self.progress is None:
                    return False
                if stage == "person":
                    self.progress.step()
                if self._run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            if self.progress is None:
                return False
            self.progress.set_header(
                _("%(people)d people read; %(rows)d comparison rows prepared")
                % {"people": len(run["records"]), "rows": len(run["rows"])}
            )
            return self._run is run
        except Exception:
            LOG.warning("Native Event comparison could not finish")
            self.finish_comparison(
                _(
                    "The native filter or Event read failed. Previous complete comparisons remain."
                )
            )
            return False
        finally:
            self._in_batch = False

    def finish_comparison(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish one complete same-context comparison or retain the preceding result."""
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
        self.filterDialog.get_object("button26").set_sensitive(self.same_tree())
        if run is None:
            return
        target = run["target"]
        if target is not None and not target._closed:
            target._reading = False
            target.update_actions()
        problem = problem or self.run_problem(run)
        if problem or cancelled:
            message = (
                _("Read cancelled. Previous complete comparisons remain.")
                if cancelled
                else problem
            )
            self.status.set_text(message)
            if target is not None and not target._closed:
                target.status.set_text(message)
            return
        if not run["people"]:
            self.status.set_text(
                _(
                    "No matches were found. Previous complete comparisons remain available."
                )
            )
            if target is not None and not target._closed:
                target.status.set_text(
                    _(
                        "No matches were found. The previous complete comparison is retained."
                    )
                )
            WarningDialog(_("No matches were found"), parent=self.window)
            return
        snapshot = {
            key: run[key]
            for key in (
                "revision",
                "filter",
                "filter_name",
                "people",
                "rows",
                "metadata",
                "creator",
                "titles",
                "event_titles",
                "model",
            )
        }
        if target is None:
            target = EventComparisonResults(
                self.dbstate, self.uistate, snapshot, self.track, self
            )
            self.results.append(target)
        else:
            target.publish_snapshot(snapshot)
        self.status.set_text(
            _("Complete comparison: %(people)d people and %(rows)d rows.")
            % {"people": len(run["people"]), "rows": len(run["rows"])}
        )

    def cb_saved_records(self, *args: Any) -> None:
        """Retire snapshot actions for every native filter dependency without discarding rows."""
        self._revision += 1
        if self._closed or self._retired:
            return
        for result in list(self.results):
            result.saved_records_changed()

    def cb_tree_changed(self, *args: Any) -> None:
        """Clear private comparisons and retire the original database lifetime."""
        self._retired = True
        if self._run is not None:
            self._run["cancelled"] = True
        for result in list(self.results):
            result.retire_tree()
        if not self._in_batch:
            self.finish_comparison()
        self.filterDialog.get_object("button26").set_sensitive(False)
        self.filterDialog.get_object("button28").set_sensitive(False)
        self.filters.set_model(None)
        self.filter_model = None
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )

    def clean_up(self) -> None:
        """Release original-tree observers and detached read state."""
        self._closed = True
        self.finish_comparison(cancelled=True)
        for source, key in self._handlers:
            source.disconnect(key)
        self._handlers.clear()
        self.results.clear()
        ManagedWindow.clean_up(self)


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
##def by_value(first,second):
##    return cmp(second[0],first[0])


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
def fix(line):
    l = line.strip().replace("&", "&amp;").replace(">", "&gt;")
    return l.replace(l, "<", "&lt;").replace(l, '"', "&quot;")


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
class EventComparisonResults(ManagedWindow):
    """Read an exact complete comparison with Person and Event-reference ownership."""

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        snapshot: dict[str, Any],
        track: list[Any],
        owner: EventComparison,
    ) -> None:
        """Keep each comparison independent and offer explicit snapshot refresh."""
        ManagedWindow.__init__(self, uistate, track, self)
        self.dbstate = dbstate
        self.db = dbstate.db
        self.owner = owner
        self._closed = False
        self._retired = False
        self._reading = False
        self._save_chooser: Gtk.FileChooserDialog | None = None
        self._replace_question: Gtk.MessageDialog | None = None
        self.snapshot: dict[str, Any] | None = None
        self.row_data: list[list[str]] = []
        self.table_titles: list[str] = []
        self._columns: dict[Any, str] = {}
        self._row: dict[str, Any] | None = None
        self.topDialog = Glade(toplevel="eventcmp")
        self.topDialog.connect_signals(
            {
                "on_write_table": self.on_write_table,
                "destroy_passed_object": self.close,
                "on_help_clicked": self.on_help_clicked,
                "on_apply_clicked": owner.cb_unused,
                "on_editor_clicked": owner.cb_unused,
            }
        )
        self.set_window(
            self.topDialog.toplevel,
            self.topDialog.get_object("title"),
            _("Event Comparison Results"),
        )
        self.setup_configs("interface.eventcomparisonresults", 880, 650)
        self.eventlist = self.topDialog.get_object("treeview")
        self.eventlist.get_selection().connect("changed", self.cb_row_selected)
        self.eventlist.connect("row-activated", self.cb_row_activated)
        content = self.topDialog.get_object("title").get_parent()
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        content.pack_start(self.status, False, False, 6)
        self.context = Gtk.Label(xalign=0)
        self.context.set_line_wrap(True)
        self.context.set_selectable(True)
        content.pack_start(self.context, False, False, 0)
        self.detail = Gtk.Label(xalign=0)
        self.detail.set_line_wrap(True)
        self.detail.set_selectable(True)
        content.pack_start(self.detail, False, False, 0)
        self.references = Gtk.ListStore(str, str, str, str, str, object)
        self.reference_tree = Gtk.TreeView(model=self.references)
        for title, number in (
            (_("Event"), 0),
            (_("Date"), 1),
            (_("Place"), 2),
            (_("Role"), 3),
            (_("Reference position"), 4),
        ):
            column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=number)
            column.set_resizable(True)
            self.reference_tree.append_column(column)
        self.reference_tree.get_selection().connect(
            "changed", self.cb_reference_selected
        )
        self.reference_tree.connect("row-activated", self.cb_reference_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(100)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.reference_tree)
        content.pack_start(scroll, False, True, 0)
        self.reference_detail = Gtk.Label(xalign=0)
        self.reference_detail.set_line_wrap(True)
        self.reference_detail.set_selectable(True)
        content.pack_start(self.reference_detail, False, False, 0)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.person_button = Gtk.Button(label=_("Open Person"))
        self.person_button.connect("clicked", self.cb_open_person)
        self.event_button = Gtk.Button(label=_("Open selected Event"))
        self.event_button.connect("clicked", self.cb_open_event)
        self.refresh_button = Gtk.Button(label=_("Refresh comparison"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        for button in (self.person_button, self.event_button, self.refresh_button):
            actions.pack_start(button, False, False, 0)
        content.pack_start(actions, False, False, 0)
        self.publish_snapshot(snapshot)
        self.show()

    def current_snapshot(self) -> bool:
        """Require the original unchanged saved-data revision before record actions/export."""
        return bool(
            not self._closed
            and not self._retired
            and self.owner.same_tree()
            and self.snapshot is not None
            and self.snapshot["revision"] == self.owner._revision
        )

    def update_actions(self) -> None:
        """Keep exact record/export actions separate from a replacement read."""
        current = self.current_snapshot()
        self.person_button.set_sensitive(current and self._row is not None)
        _model, node = self.reference_tree.get_selection().get_selected()
        self.event_button.set_sensitive(current and node is not None)
        self.topDialog.get_object("button19").set_sensitive(current)
        self.refresh_button.set_sensitive(
            not self._closed
            and not self._retired
            and not self._reading
            and self.owner.same_tree()
            and self.snapshot is not None
            and self.owner.resolve_filter(self.snapshot) is not None
        )

    def publish_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Replace rows and exact metadata together, retaining a surviving selected row."""
        old_key = self.row_key(self._row) if self._row is not None else None
        old_sort = None
        old_model = self.eventlist.get_model()
        if old_model is not None and self.snapshot is not None:
            column, order = old_model.get_sort_column_id()
            if column is not None and 0 <= column < len(self.table_titles):
                old_sort = (
                    column,
                    order,
                    (
                        self.snapshot["event_titles"][(column - 2) // 3]
                        if column >= 2
                        else None
                    ),
                )
        self.snapshot = snapshot
        self.row_data = snapshot["rows"]
        self.table_titles = snapshot["titles"]
        self._columns.clear()
        for column in self.eventlist.get_columns():
            self.eventlist.remove_column(column)
        for index, title in enumerate(self.table_titles):
            if title == "sort":
                self.eventlist.get_columns()[-1].set_sort_column_id(index)
                continue
            column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index)
            column.set_resizable(True)
            column.set_sort_column_id(index)
            self.eventlist.append_column(column)
            if index >= 2:
                self._columns[column] = snapshot["event_titles"][(index - 2) // 3]
        if old_sort is not None:
            index, order, event_type = old_sort
            if event_type is None:
                snapshot["model"].set_sort_column_id(index, order)
            elif event_type in snapshot["event_titles"]:
                new_index = (
                    2 + snapshot["event_titles"].index(event_type) * 3 + (index - 2) % 3
                )
                snapshot["model"].set_sort_column_id(new_index, order)
        self._row = None
        self.eventlist.set_model(snapshot["model"])
        self.references.clear()
        self.reference_detail.set_text("")
        for row in snapshot["model"]:
            metadata = snapshot["metadata"][row[len(self.table_titles)]]
            if old_key == self.row_key(metadata):
                self.eventlist.get_selection().select_iter(row.iter)
                self.eventlist.scroll_to_cell(
                    snapshot["model"].get_path(row.iter), None, False, 0, 0
                )
                break
        self.context.set_text(
            _(
                "Filter: %(filter)s. Saved-record revision: %(revision)d. %(people)d people, %(rows)d rows. Continuation cells pair successive Events by type; they do not imply one shared occurrence."
            )
            % {
                "filter": snapshot["filter_name"],
                "revision": snapshot["revision"],
                "people": len(snapshot["people"]),
                "rows": len(snapshot["rows"]),
            }
        )
        self.status.set_text(_("Complete captured comparison."))
        self.cb_row_selected(self.eventlist.get_selection())
        self.update_actions()

    @staticmethod
    def row_key(row: dict[str, Any]) -> tuple[Any, ...]:
        """Identify the exact Person row and each ordered Event-reference occurrence."""
        return (
            row["person"],
            row["occurrence"],
            tuple(
                (event["type"], event["handle"], event["reference_index"])
                for event in row["events"]
            ),
        )

    def cb_row_selected(self, selection: Gtk.TreeSelection) -> None:
        """Expose the Person owner even when its continuation-row display is blank."""
        self.references.clear()
        self.reference_detail.set_text("")
        self._row = None
        model, node = selection.get_selected()
        if (
            node is not None
            and self.snapshot is not None
            and model is self.snapshot["model"]
        ):
            self._row = self.snapshot["metadata"][model[node][len(self.table_titles)]]
            self.detail.set_text(
                _(
                    "%(name)s [%(id)s]; comparison row %(row)d. Event-reference roles and positions belong to this Person."
                )
                % {
                    "name": self._row["name"],
                    "id": self._row["id"],
                    "row": self._row["occurrence"] + 1,
                }
            )
            for event in self._row["events"]:
                self.references.append(
                    [
                        event["type"],
                        event["date"],
                        event["place"],
                        event["role"],
                        str(event["reference_index"] + 1),
                        event,
                    ]
                )
        else:
            self.detail.set_text("")
        self.update_actions()

    def cb_reference_selected(self, selection: Gtk.TreeSelection) -> None:
        """Distinguish a shared Event from the Person's exact reference occurrence."""
        model, node = selection.get_selected()
        self.reference_detail.set_text(
            _(
                "%(type)s [%(id)s]\n%(date)s\n%(place)s\nRole: %(role)s; Person reference position: %(position)d. Open Person to edit the reference; Open Event edits the shared Event record."
            )
            % {
                "type": model[node][5]["type"],
                "id": model[node][5]["id"],
                "date": model[node][5]["date"],
                "place": model[node][5]["place"],
                "role": model[node][5]["role"],
                "position": model[node][5]["reference_index"] + 1,
            }
            if node is not None
            else ""
        )
        self.update_actions()

    def open_record(self, category: str, handle: PersonHandle | EventHandle) -> None:
        """Re-read an exact record in the original current snapshot before editing."""
        if not self.current_snapshot():
            self.saved_records_changed()
            return
        try:
            editor: type[EditPerson] | type[EditEvent]
            if category == "Person":
                record, editor = self.db.get_person_from_handle(handle), EditPerson
            else:
                record, editor = self.db.get_event_from_handle(handle), EditEvent
            if record is None:
                self.status.set_text(
                    _(
                        "This exact record is no longer available. Refresh the comparison."
                    )
                )
                return
            editor(self.dbstate, self.uistate, self.track, record)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open a native Event comparison record")
            self.status.set_text(
                _(
                    "The exact record could not be opened. The comparison remains inspectable."
                )
            )

    def cb_open_person(self, button: Gtk.Button) -> None:
        """Open the exact Person that owns the selected row."""
        if self._row is not None:
            self.open_record("Person", self._row["person"])

    def cb_open_event(self, button: Gtk.Button) -> None:
        """Open the exact Event retained by the selected reference occurrence."""
        model, node = self.reference_tree.get_selection().get_selected()
        if node is not None:
            self.open_record("Event", model[node][5]["handle"])

    def cb_reference_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the activated reference's exact shared Event record."""
        self.open_record("Event", self.references[path][5]["handle"])

    def cb_row_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the activated Event cell or its exact Person owner."""
        if self.snapshot is None or tree.get_model() is not self.snapshot["model"]:
            return
        row = self.snapshot["metadata"][tree.get_model()[path][len(self.table_titles)]]
        event_type = self._columns.get(column)
        if event_type is None:
            self.open_record("Person", row["person"])
        else:
            event = next(
                (event for event in row["events"] if event["type"] == event_type), None
            )
            if event is not None:
                self.open_record("Event", event["handle"])

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Read a replacement using the exact surviving captured Person filter."""
        if self.snapshot is not None:
            cfilter = self.owner.resolve_filter(self.snapshot)
            if cfilter is not None:
                self.owner.start_comparison(cfilter, self)
            else:
                self.status.set_text(
                    _(
                        "The captured filter is no longer available. Select the intended filter in the filter dialog."
                    )
                )

    def saved_records_changed(self) -> None:
        """Retain rows but retire actions after any native filter dependency changes."""
        if self._closed:
            return
        self.status.set_text(
            _(
                "Saved records or name display changed. The captured comparison remains inspectable; Refresh comparison before record actions or export."
            )
        )
        self.update_actions()

    def retire_tree(self) -> None:
        """Erase private comparison rows, identities and literal details on tree retirement."""
        self._retired = True
        self.cancel_save_dialogs()
        self.snapshot = None
        self.row_data = []
        self.table_titles = []
        self._row = None
        self.eventlist.set_model(None)
        self.references.clear()
        self.detail.set_text("")
        self.reference_detail.set_text("")
        self.context.set_text("")
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )
        self.update_actions()

    def cancel_save_dialogs(self) -> None:
        """Retire modal export decisions when their original tree or result closes."""
        if self._replace_question is not None:
            self._replace_question.response(Gtk.ResponseType.NO)
        if self._save_chooser is not None:
            self._save_chooser.response(Gtk.ResponseType.CANCEL)

    @staticmethod
    def destination_signature(filename: str) -> tuple[int, int, int, int] | None:
        """Identify the destination that was shown in the explicit overwrite decision."""
        try:
            value = os.stat(filename)
        except FileNotFoundError:
            return None
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)

    def on_write_table(self, obj: Any) -> None:
        """Publish the captured native ODS table through a safe sibling replacement."""
        if not self.current_snapshot():
            return
        snapshot = self.snapshot
        if snapshot is None:
            return
        chooser = Gtk.FileChooserDialog(
            _("Select filename"),
            transient_for=self.window,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Save"), Gtk.ResponseType.OK
        )
        chooser.set_current_folder(get_curr_dir())
        self._save_chooser = chooser
        try:
            while True:
                response = chooser.run()
                if not self.current_snapshot() or self.snapshot is not snapshot:
                    return
                if response != Gtk.ResponseType.OK:
                    return
                filename = chooser.get_filename()
                if not filename:
                    continue
                destination = (
                    filename if filename.endswith(".ods") else filename + ".ods"
                )
                expected = self.destination_signature(destination)
                if expected is not None:
                    question = Gtk.MessageDialog(
                        transient_for=chooser,
                        modal=True,
                        message_type=Gtk.MessageType.QUESTION,
                        buttons=Gtk.ButtonsType.YES_NO,
                        text=_("Replace existing file?"),
                    )
                    question.format_secondary_text(
                        _("The file %(file)s already exists. Replace it?")
                        % {"file": destination}
                    )
                    question.set_default_response(Gtk.ResponseType.NO)
                    self._replace_question = question
                    try:
                        accepted = question.run() == Gtk.ResponseType.YES
                    finally:
                        self._replace_question = None
                        question.destroy()
                    if not accepted:
                        continue
                if not self.current_snapshot() or self.snapshot is not snapshot:
                    return
                try:
                    self.write_snapshot_ods(destination, snapshot, expected)
                except Exception:
                    LOG.warning(
                        "Could not save the native Event comparison spreadsheet"
                    )
                    self.status.set_text(
                        _(
                            "The spreadsheet could not be saved. The previous destination and complete comparison remain; choose a destination to retry."
                        )
                    )
                    continue
                self.status.set_text(
                    _(
                        "The captured comparison was saved to %s. Display sorting does not change its native export row order."
                    )
                    % destination
                )
                return
        finally:
            self._save_chooser = None
            chooser.destroy()

    def write_snapshot_ods(
        self,
        filename: str,
        snapshot: dict[str, Any],
        expected: tuple[int, int, int, int] | None,
    ) -> None:
        """Retain ODS columns, creator and row order without truncating an old file."""
        temporary = None
        doc = ODSTab(len(snapshot["rows"]))
        try:
            with tempfile.NamedTemporaryFile(
                dir=os.path.dirname(filename),
                prefix=".eventcmp-",
                suffix=".ods",
                delete=False,
            ) as stream:
                temporary = stream.name
            doc.creator(snapshot["creator"])
            spreadsheet = TableReport(temporary, doc)
            titles = [title for title in snapshot["titles"] if title != "sort"]
            skipped = [
                index
                for index, title in enumerate(snapshot["titles"])
                if title == "sort"
            ]
            spreadsheet.initialize(len(titles))
            spreadsheet.write_table_head(titles)
            for index, row in enumerate(snapshot["rows"]):
                spreadsheet.set_row(index % 2)
                spreadsheet.write_table_data(row, skipped)
            spreadsheet.finalize()
            if not self.current_snapshot() or self.snapshot is not snapshot:
                raise RuntimeError(
                    _("The comparison context changed before the output was published.")
                )
            if self.destination_signature(filename) != expected:
                raise RuntimeError(
                    _(
                        "The destination changed after the save decision. Choose it again."
                    )
                )
            if expected is not None:
                os.chmod(temporary, os.stat(filename).st_mode & 0o777)
            os.replace(temporary, filename)
        except Exception:
            doc.abort()
            raise
        finally:
            if temporary is not None and os.path.exists(temporary):
                try:
                    os.unlink(temporary)
                except OSError:
                    LOG.warning(
                        "Could not remove incomplete native Event comparison output"
                    )

    def on_help_clicked(self, obj: Any) -> None:
        """Open the original native manual section."""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def build_menu_names(self, obj: Any) -> tuple[str, None]:
        """Retain independently reachable native comparison result windows."""
        return (_("Event Comparison Results"), None)

    def clean_up(self) -> None:
        """Release the private snapshot and a replacement targeting this window."""
        self._closed = True
        self.cancel_save_dialogs()
        if self.owner._run is not None and self.owner._run["target"] is self:
            self.owner._run["cancelled"] = True
        if self in self.owner.results:
            self.owner.results.remove(self)
        self.snapshot = None
        self.row_data = []
        self._row = None
        self.references.clear()
        self.eventlist.set_model(None)
        self.detail.set_text("")
        self.reference_detail.set_text("")
        self.context.set_text("")
        self._columns.clear()
        ManagedWindow.clean_up(self)


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class EventComparisonOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)

        # Options specific for this report
        self.options_dict = {
            "filter": 0,
        }
        filters = utils.get_person_filters(None)
        self.options_help = {
            "filter": (
                "=num",
                "Filter number.",
                [filt.get_name() for filt in filters],
                True,
            ),
        }
