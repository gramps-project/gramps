#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2008  Douglas S. Blank
# Copyright (C) 2019  Nick Hall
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
Age Stats Gramplet

This Gramplet shows distributions of age breakdowns of various types.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from collections import defaultdict
from collections.abc import Generator, Iterator
import logging
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
#
# Gtk modules
#
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.plug import Gramplet
from gramps.gen.lib import Date, ChildRefType
from gramps.gen.datehandler import get_date as display_date
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.types import EventHandle, FamilyHandle, PersonHandle
from gramps.gui.editors import EditEvent, EditFamily, EditPerson
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.widgets import Histogram
from gramps.gui.plug.quick import run_quick_report_by_name
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# AgeStatsGramplet
#
# -------------------------------------------------------------------------
class AgeStatsGramplet(Gramplet):
    def init(self) -> None:
        """Keep native per-instance settings and retained complete distributions."""
        self._closed = False
        self._owner_db: Any = None
        self._revision = 0
        self._generation = 0
        self._run: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None
        self._readers: list[Any] = []
        self._bucket_trees: dict[str, Gtk.TreeView] = {}
        self._bucket_actions: list[tuple[Any, ...]] = []
        self.gui.WIDGET = self.build_gui()
        self.gui.get_container_widget().remove(self.gui.textview)
        self.gui.get_container_widget().add(self.gui.WIDGET)
        self.gui.WIDGET.show()

        self.max_age = 110
        self.max_mother_diff = 55
        self.max_father_diff = 70
        self.gui.WIDGET.connect("destroy", self.cb_dispose)

    def _db_changed(self, db: Any) -> None:
        """Retire old private results before reconnecting the native Gramplet."""
        if self._closed:
            return
        if self._owner_db is not db or not db.is_open():
            self.retire_results()
        self.disconnect_all()
        self._owner_db = db
        super()._db_changed(db)

    def _no_db(self) -> None:
        """Erase private results immediately on a native no-database signal."""
        if not self._closed:
            self.retire_results()
            super()._no_db()

    def db_changed(self) -> None:
        """Observe every saved dependency of the three native calculations."""
        for kind in ("person", "family", "event"):
            for action in ("add", "update", "delete", "rebuild"):
                self.connect(
                    self.dbstate.db, "%s-%s" % (kind, action), self.cb_saved_records
                )
        self.connect(self.uistate, "nameformat-changed", self.cb_saved_records)

    def build_gui(self) -> Gtk.Box:
        """Keep the native chart container and add retained reading controls."""
        self.vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.vbox.set_margin_start(6)
        self.vbox.set_margin_end(6)
        self.vbox.set_margin_top(6)
        self.vbox.set_margin_bottom(6)
        self.vbox.set_spacing(12)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "Age Stats reads the entire open tree. Maximum settings group overflow observations; they do not exclude observations from statistics."
            )
        )
        self.vbox.pack_start(self.status, False, False, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(2)
        actions.set_row_spacing(6)
        actions.set_column_spacing(6)
        self.refresh_button = Gtk.Button(label=_("Refresh Age Stats"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        actions.add(self.refresh_button)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.cancel_button.set_sensitive(False)
        actions.add(self.cancel_button)
        self.vbox.pack_start(actions, False, False, 0)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.vbox.pack_start(self.results, True, True, 0)
        return self.vbox

    def build_options(self) -> None:
        """Expose every original per-instance maximum setting."""
        from gramps.gen.plug.menu import NumberOption

        self.add_option(NumberOption(_("Max age"), self.max_age, 5, 150, 5))
        self.add_option(
            NumberOption(
                _("Max age of Mother at birth"), self.max_mother_diff, 5, 150, 5
            )
        )
        self.add_option(
            NumberOption(
                _("Max age of Father at birth"), self.max_father_diff, 5, 150, 5
            )
        )

    def save_options(self) -> None:
        """Read the original three integer options without changing their meaning."""
        self.max_age = int(self.get_option(_("Max age")).get_value())
        self.max_mother_diff = int(
            self.get_option(_("Max age of Mother at birth")).get_value()
        )
        self.max_father_diff = int(
            self.get_option(_("Max age of Father at birth")).get_value()
        )

    def on_load(self) -> None:
        """Restore the existing three-value instance format."""
        if len(self.gui.data) == 3:
            self.max_age = int(self.gui.data[0])
            self.max_mother_diff = int(self.gui.data[1])
            self.max_father_diff = int(self.gui.data[2])

    def save_update_options(self, widget: Any = None) -> None:
        """Persist original settings and schedule the native replacement read."""
        self.max_age = int(self.get_option(_("Max age")).get_value())
        self.max_mother_diff = int(
            self.get_option(_("Max age of Mother at birth")).get_value()
        )
        self.max_father_diff = int(
            self.get_option(_("Max age of Father at birth")).get_value()
        )
        self.gui.data = [self.max_age, self.max_mother_diff, self.max_father_diff]
        self.update()

    def settings(self) -> tuple[int, int, int]:
        """Capture the original three saved integer settings."""
        return (self.max_age, self.max_mother_diff, self.max_father_diff)

    def current(self, snapshot: dict[str, Any] | None) -> bool:
        """Keep record actions within the captured original tree and calculation."""
        return bool(
            not self._closed
            and snapshot is not None
            and self.dbstate.is_open()
            and snapshot["db"] is self.dbstate.db
            and snapshot["db"].is_open()
            and snapshot["revision"] == self._revision
            and snapshot["settings"] == self.settings()
        )

    def main(self) -> Iterator[bool]:
        """Stage all distributions, statistics and provenance before publication."""
        if self._closed or not self.dbstate.is_open():
            return
        self._generation += 1
        run = {
            "db": self.dbstate.db,
            "generation": self._generation,
            "revision": self._revision,
            "settings": self.settings(),
            "data": {kind: defaultdict(list) for kind in ("life", "father", "mother")},
            "buckets": {},
            "people": 0,
            "missing_childrefs": 0,
            "missing_families": 0,
            "cancelled": False,
        }
        self._run = run
        self.status.set_text(
            _(
                "Reading complete Age Stats. Previous complete distributions remain inspectable."
            )
        )
        self.update_actions()
        reader = self.read_occurrences(run)
        try:
            while True:
                deadline = monotonic() + 0.015
                for _operation in range(64):
                    if (
                        self._run is not run
                        or run["cancelled"]
                        or not self.current(run)
                    ):
                        return
                    try:
                        next(reader)
                    except StopIteration:
                        self.publish(run)
                        return
                    if monotonic() >= deadline:
                        break
                self.status.set_text(
                    _(
                        "Reading Age Stats: %(count)d Persons scanned. Previous complete distributions remain inspectable."
                    )
                    % {"count": run["people"]}
                )
                yield True
        except Exception:
            LOG.warning("Native Age Stats read could not finish")
            if not self._closed and self._run is run:
                self.status.set_text(
                    _(
                        "The Age Stats read failed. Previous complete distributions remain inspectable; refresh to try again."
                    )
                )
        finally:
            reader.close()
            if self._run is run:
                self._run = None
            if not self._closed:
                self.update_actions()

    @staticmethod
    def person_details(person: Any) -> dict[str, Any]:
        """Detach the exact counted Person's literal identity."""
        return {
            "handle": person.handle,
            "id": person.gramps_id,
            "name": name_displayer.display(person),
        }

    @staticmethod
    def preferred_event(db: Any, person: Any, event_type: str) -> Any:
        """Use the original preferred reference and valid-date rule."""
        reference = (
            person.get_birth_ref() if event_type == "BIRTH" else person.get_death_ref()
        )
        if reference is None:
            return None
        event = db.get_event_from_handle(reference.ref)
        if event is None:
            raise HandleError(
                _("A preferred Birth or Death Event is no longer available.")
            )
        return event if event.get_date_object().is_valid() else None

    @staticmethod
    def event_details(
        event: Any, person: Any, event_type: str
    ) -> dict[str, Any] | None:
        """Keep the exact supporting Event and preferred reference position."""
        if event is None:
            return None
        index = (
            person.birth_ref_index if event_type == "BIRTH" else person.death_ref_index
        )
        return {
            "handle": event.handle,
            "id": event.gramps_id,
            "date": display_date(event),
            "description": event.get_description(),
            "reference_position": index + 1,
        }

    def read_parent_slots(
        self, db: Any, person: Any, run: dict[str, Any]
    ) -> Generator[None, None, dict[str, Any]]:
        """Select each biological slot through original parent-family/ChildRef order."""
        slots: dict[str, dict[str, Any] | None] = {"mother": None, "father": None}
        for family_handle in person.get_parent_family_handle_list():
            family = db.get_family_from_handle(family_handle)
            yield None
            if family is None:
                run["missing_families"] += 1
                continue
            matching = None
            for index, reference in enumerate(family.get_child_ref_list()):
                yield None
                if reference.ref == person.handle:
                    matching = (index, reference)
                    break
            if matching is None:
                run["missing_childrefs"] += 1
                continue
            index, reference = matching
            for kind, relation, parent_handle in (
                ("mother", reference.get_mother_relation(), family.get_mother_handle()),
                ("father", reference.get_father_relation(), family.get_father_handle()),
            ):
                if relation == ChildRefType.BIRTH:
                    slots[kind] = {
                        "handle": parent_handle,
                        "family": family_handle,
                        "family_id": family.gramps_id,
                        "child_position": index + 1,
                    }
            yield None
        return slots

    def read_occurrences(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Retain every counted lifespan or parent-child occurrence and its sources."""
        db = run["db"]
        for person in db.iter_people():
            child = self.person_details(person)
            birth = self.preferred_event(db, person, "BIRTH")
            yield None
            death = self.preferred_event(db, person, "DEATH")
            yield None
            run["people"] += 1
            if birth is None:
                continue
            birth_details = self.event_details(birth, person, "BIRTH")
            if death is not None:
                age = (death.get_date_object() - birth.get_date_object()).tuple()[0]
                if age >= 0:
                    run["data"]["life"][age].append(
                        {
                            "years": age,
                            "person": child,
                            "parent": None,
                            "slot": None,
                            "birth": birth_details,
                            "death": self.event_details(death, person, "DEATH"),
                            "parent_birth": None,
                        }
                    )
            slots = yield from self.read_parent_slots(db, person, run)
            for kind in ("mother", "father"):
                slot = slots[kind]
                if slot is None or not slot["handle"]:
                    continue
                parent = db.get_person_from_handle(slot["handle"])
                yield None
                if parent is None:
                    continue
                parent_birth = self.preferred_event(db, parent, "BIRTH")
                yield None
                if parent_birth is None:
                    continue
                diff = (
                    birth.get_date_object() - parent_birth.get_date_object()
                ).tuple()[0]
                if diff >= 0:
                    run["data"][kind][diff].append(
                        {
                            "years": diff,
                            "person": child,
                            "parent": self.person_details(parent),
                            "slot": slot,
                            "birth": birth_details,
                            "death": None,
                            "parent_birth": self.event_details(
                                parent_birth, parent, "BIRTH"
                            ),
                        }
                    )
            yield None

    def publish(self, run: dict[str, Any]) -> None:
        """Replace all three distributions together after a complete current read."""
        if self._run is not run or not self.current(run):
            return
        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        old_trees = self._bucket_trees
        new_trees: dict[str, Gtk.TreeView] = {}
        new_actions = []
        for kind, title, column, maximum in (
            ("life", _("Lifespan Age Distribution"), _("Age"), run["settings"][0]),
            (
                "father",
                _("Father - Child Age Diff Distribution"),
                _("Diff"),
                run["settings"][2],
            ),
            (
                "mother",
                _("Mother - Child Age Diff Distribution"),
                _("Diff"),
                run["settings"][1],
            ),
        ):
            data = run["data"][kind]
            if not data:
                empty = Gtk.Label(
                    label=_("%(title)s: no valid non-negative observations.")
                    % {"title": title},
                    xalign=0,
                )
                empty.set_line_wrap(True)
                stage.pack_start(empty, False, False, 0)
                continue
            counts = {value: len(items) for value, items in data.items()}
            handles = {
                value: [
                    (
                        item["parent"]["handle"]
                        if item["parent"]
                        else item["person"]["handle"]
                    )
                    for item in items
                ]
                for value, items in data.items()
            }
            self.create_histogram(
                counts,
                handles,
                title,
                column,
                5,
                maximum,
                container=stage,
                snapshot=run,
            )
            limit = int(maximum / 5)
            buckets = defaultdict(list)
            for value, items in data.items():
                buckets[limit if value > maximum else int(value / 5)].extend(items)
            labels = ["%d-%d" % (index * 5, (index + 1) * 5) for index in range(limit)]
            labels.append("%d+" % (limit * 5))
            run["buckets"][kind] = {"title": title, "labels": labels, "items": buckets}
            model = Gtk.ListStore(int, str, int, str)
            tree = Gtk.TreeView(model=model)
            for label, number in (
                (_("Bucket"), 1),
                (_("Counted occurrences"), 2),
                (_("Percent"), 3),
            ):
                cell = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=number)
                cell.set_sort_column_id(number)
                cell.set_resizable(True)
                tree.append_column(cell)
            total = sum(counts.values())
            for index, label in enumerate(labels):
                count = len(buckets[index])
                model.append(
                    [
                        index,
                        label,
                        count,
                        glocale.format_string("%.1f", 100 * count / total),
                    ]
                )
            scroll = Gtk.ScrolledWindow()
            scroll.set_min_content_height(115)
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroll.add(tree)
            stage.pack_start(scroll, False, False, 0)
            actions = Gtk.FlowBox()
            actions.set_selection_mode(Gtk.SelectionMode.NONE)
            actions.set_max_children_per_line(2)
            actions.set_row_spacing(6)
            actions.set_column_spacing(6)
            read_button = Gtk.Button(label=_("Read counted occurrences"))
            read_button.connect("clicked", self.cb_read_bucket, tree, run, kind)
            report_button = Gtk.Button(label=_("Original Person quick report"))
            report_button.connect("clicked", self.cb_bucket_report, tree, run, kind)
            actions.add(read_button)
            actions.add(report_button)
            stage.pack_start(actions, False, False, 0)
            tree.get_selection().connect("changed", self.cb_bucket_selected)
            tree.connect("row-activated", self.cb_bucket_activated, run, kind)
            new_actions.append((tree, run, read_button, report_button))
            new_trees[kind] = tree
            if kind in old_trees:
                old_model, selected = old_trees[kind].get_selection().get_selected()
                selected_bucket = (
                    old_model[selected][0] if selected is not None else None
                )
                sort_id, order = old_model.get_sort_column_id()
                model.set_sort_column_id(
                    (
                        sort_id
                        if sort_id is not None
                        else Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID
                    ),
                    order,
                )
                for row in model:
                    if row[0] == selected_bucket:
                        tree.get_selection().select_iter(row.iter)
                        break
        if not self.current(run):
            stage.destroy()
            return
        for child in self.results.get_children():
            self.results.remove(child)
            child.destroy()
        self._snapshot = run
        self._bucket_trees = new_trees
        self._bucket_actions = new_actions
        self.results.pack_start(stage, True, True, 0)
        stage.show_all()
        self.status.set_text(
            _(
                "Complete whole-tree Age Stats: %(people)d Persons scanned; saved-record revision %(revision)d. Preferred valid Birth/Death dates and native biological-parent slots determine the counts. Maximum settings group overflow only; statistics include every observation."
            )
            % run
        )
        if run["missing_childrefs"] or run["missing_families"]:
            self.status.set_text(
                self.status.get_text()
                + "\n"
                + _(
                    "%(childrefs)d parent-family links have no matching ChildRef; %(families)d linked Families are unavailable. No biological relationship was inferred for an unavailable link."
                )
                % {
                    "childrefs": run["missing_childrefs"],
                    "families": run["missing_families"],
                }
            )
        self.update_actions()

    def update_actions(self) -> None:
        """Retain readers while retiring stale exact-record actions."""
        if self._closed:
            return
        self.refresh_button.set_sensitive(self._run is None and self.dbstate.is_open())
        self.cancel_button.set_sensitive(self._run is not None)
        for tree, snapshot, read_button, report_button in self._bucket_actions:
            model, selected = tree.get_selection().get_selected()
            populated = selected is not None and model[selected][2] > 0
            read_button.set_sensitive(populated)
            report_button.set_sensitive(populated and self.current(snapshot))
        for reader in self._readers:
            reader.update_actions()

    def cb_bucket_selected(self, selection: Gtk.TreeSelection) -> None:
        """Enable explicit keyboard bucket-reading actions."""
        self.update_actions()

    def cb_read_bucket(
        self,
        button: Gtk.Button,
        tree: Gtk.TreeView,
        snapshot: dict[str, Any],
        kind: str,
    ) -> None:
        """Open the retained exact occurrence reader for the selected bucket."""
        model, node = tree.get_selection().get_selected()
        if node is not None and model[node][2] > 0:
            self.open_bucket(snapshot, kind, model[node][0])

    def cb_bucket_activated(
        self,
        tree: Gtk.TreeView,
        path: Gtk.TreePath,
        column: Gtk.TreeViewColumn,
        snapshot: dict[str, Any],
        kind: str,
    ) -> None:
        """Activate an exact bucket through keyboard or mouse."""
        row = tree.get_model()[path]
        if row[2] > 0:
            self.open_bucket(snapshot, kind, row[0])

    def open_bucket(self, snapshot: dict[str, Any], kind: str, bucket: int) -> None:
        """Read captured values without reinterpreting an old count against new data."""
        if (
            self._closed
            or not self.dbstate.is_open()
            or snapshot["db"] is not self.dbstate.db
        ):
            return
        try:
            reader = AgeStatsOccurrences(self, snapshot, kind, bucket)
            self._readers.append(reader)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open the retained Age Stats occurrence reader")
            if not self._closed:
                self.status.set_text(
                    _(
                        "The counted-occurrence reader could not open. The complete distributions remain available."
                    )
                )

    def cb_bucket_report(
        self,
        button: Gtk.Button,
        tree: Gtk.TreeView,
        snapshot: dict[str, Any],
        kind: str,
    ) -> None:
        """Retain the original quick-report handle list, including parent multiplicity."""
        model, node = tree.get_selection().get_selected()
        if node is None or not self.current(snapshot):
            return
        items = snapshot["buckets"][kind]["items"][model[node][0]]
        handles = [
            item["parent"]["handle"] if item["parent"] else item["person"]["handle"]
            for item in items
        ]
        self.on_bar_clicked(None, model[node][0], {model[node][0]: handles}, snapshot)

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Use the original automatic Gramplet scheduler for an explicit replacement."""
        if not self._closed:
            self.update()

    def update(self, *args: Any) -> None:
        """Keep automatic refresh and inactive-instance scheduling native."""
        if not self._closed:
            self.update_actions()
            super().update(*args)

    def cb_cancel(self, button: Gtk.Button) -> None:
        """Interrupt a read while retaining complete prior distributions."""
        self.interrupt()

    def interrupt(self, *args: Any) -> None:
        """Retire an interrupted generator without clearing completed results."""
        if self._run is not None:
            self._run["cancelled"] = True
            self._run = None
            if not self._closed:
                self.status.set_text(
                    _(
                        "Age Stats reading stopped. Previous complete distributions remain inspectable; refresh for a new read."
                    )
                )
        super().interrupt(*args)
        generator = self._generator
        if getattr(generator, "gi_running", True) is False:
            generator.close()
        if not self._closed:
            self.update_actions()

    def cb_saved_records(self, *args: Any) -> None:
        """Retire captured actions and preserve the original automatic refresh."""
        self._revision += 1
        if not self._closed:
            self.status.set_text(
                _(
                    "Saved Persons, Families, Events or name display changed. Previous distributions remain inspectable while Age Stats refreshes."
                )
            )
            self.update_actions()
            self.update()

    def retire_results(self) -> None:
        """Erase private snapshots and occurrence readers on tree retirement."""
        self._revision += 1
        self.interrupt()
        self._snapshot = None
        for reader in tuple(self._readers):
            reader.retire()
        for child in self.results.get_children():
            self.results.remove(child)
            child.destroy()
        self._bucket_trees.clear()
        self._bucket_actions.clear()
        if not self._closed:
            self.status.set_text(_("Open a tree to read its Age Stats."))
            self.update_actions()

    def cb_dispose(self, widget: Gtk.Widget) -> None:
        """Release this exact Gramplet instance without altering saved settings."""
        self._closed = True
        self.retire_results()
        self.disconnect_all()

    def on_save(self) -> None:
        """Persist only the original three integer options, never private results."""
        self.gui.data = [self.max_age, self.max_mother_diff, self.max_father_diff]

    def get_date(self, event_type: str, person: Any) -> Date | None:
        """
        Find the birth or death date of a given person.
        """
        event = self.preferred_event(self.dbstate.db, person, event_type)
        return event.get_date_object() if event is not None else None

    def get_birth_parents(self, person: Any) -> tuple[Any, Any]:
        """
        Find the biological parents of a given person.
        """
        m_handle = None
        f_handle = None
        family_list = person.get_parent_family_handle_list()
        for family_handle in family_list:
            family = self.dbstate.db.get_family_from_handle(family_handle)
            if family:
                childrel = [
                    (ref.get_mother_relation(), ref.get_father_relation())
                    for ref in family.get_child_ref_list()
                    if ref.ref == person.handle
                ]
                if not childrel:
                    continue
                if childrel[0][0] == ChildRefType.BIRTH:
                    m_handle = family.get_mother_handle()
                if childrel[0][1] == ChildRefType.BIRTH:
                    f_handle = family.get_father_handle()
        mother = None
        father = None
        if m_handle:
            mother = self.dbstate.db.get_person_from_handle(m_handle)
        if f_handle:
            father = self.dbstate.db.get_person_from_handle(f_handle)
        return mother, father

    def compute_stats(self, data: dict[int, int]) -> Gtk.Box:
        """
        Create a table of statistics based on a dictionary of data.
        """
        keys = sorted(data)
        count = sum(data.values())
        sumval = sum(k * data[k] for k in data)
        minval = min(keys)
        maxval = max(keys)
        median = 0
        average = 0.0
        if count > 0:
            current = 0
            for k in keys:
                if current + data[k] > count / 2:
                    median = k
                    break
                current += data[k]
            average = sumval / float(count)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        label = Gtk.Label(label=_("Statistics") + ":")
        label.set_halign(Gtk.Align.START)
        vbox.pack_start(label, False, False, 0)
        grid = Gtk.Grid()
        grid.set_margin_start(12)
        grid.set_column_spacing(12)
        rows = [
            [_("Total"), "%d" % count],
            [_("Minimum"), "%d" % minval],
            [_("Average"), glocale.format_string("%.1f", average)],
            [_("Median"), "%d" % median],
            [_("Maximum"), "%d" % maxval],
        ]
        for row, value in enumerate(rows):
            label1 = Gtk.Label(label=value[0] + ":")
            label1.set_halign(Gtk.Align.START)
            grid.attach(label1, 0, row, 1, 1)
            label2 = Gtk.Label(label=value[1])
            label2.set_halign(Gtk.Align.END)
            grid.attach(label2, 1, row, 1, 1)
        vbox.pack_start(grid, False, False, 0)
        vbox.show_all()

        return vbox

    def create_histogram(
        self,
        data: dict[int, int],
        handles: dict[int, list[PersonHandle]],
        title: str,
        column: str,
        interval: int,
        max_val: int,
        container: Gtk.Box | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        """
        Create a histogram based on a dictionary of data, like:
        data = {12: 4, 20: 6, 35: 13, 50: 5}
        where the key is the age, and the value stored is the count.
        """
        if len(data) == 0:
            return

        buckets = [0] * (int(max_val / interval) + 1)
        handle_data = defaultdict(list)
        for value, count in data.items():
            if value > max_val:
                buckets[int(max_val / interval)] += count
                handle_data[int(max_val / interval)].extend(handles[value])
            else:
                buckets[int(value / interval)] += count
                handle_data[int(value / interval)].extend(handles[value])

        labels = []
        for i in range(int(max_val / interval)):
            labels.append(
                "%d-%d"
                % (
                    i * interval,
                    (i + 1) * interval,
                )
            )
        labels.append("%d+" % ((i + 1) * interval,))

        hist = Histogram()
        hist.set_title(title)
        hist.set_bucket_axis(column)
        hist.set_value_axis("%")
        hist.set_values(buckets)
        hist.set_labels(labels)
        hist.set_tooltip(_("Double-click to see %d people"))
        hist.set_highlight([len(labels) - 1])
        hist.connect("clicked", self.on_bar_clicked, handle_data, snapshot)
        hist.show()
        target = self.results if container is None else container
        target.pack_start(hist, True, True, 0)

        stats = self.compute_stats(data)
        target.pack_start(stats, False, False, 0)

    def on_bar_clicked(
        self,
        _dummy: Any,
        value: int,
        handle_data: dict[int, list[PersonHandle]],
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        """
        Called when a histogram bar is double-clicked.
        """
        if snapshot is not None and not self.current(snapshot):
            self.status.set_text(
                _(
                    "This retained distribution is outdated. Refresh Age Stats before opening the native Person report."
                )
            )
            return
        try:
            run_quick_report_by_name(
                self.gui.dbstate,
                self.gui.uistate,
                "filterbyname",
                "list of people",
                handles=handle_data[value],
            )
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open the native Age Stats Person quick report")
            if not self._closed:
                self.status.set_text(
                    _(
                        "The native Person quick report could not open. The complete distributions and counted-occurrence readers remain available."
                    )
                )


# -------------------------------------------------------------------------
#
# AgeStatsOccurrences
#
# -------------------------------------------------------------------------
class AgeStatsOccurrences(ManagedWindow):
    """Read exact captured counted occurrences without deduplicating parents."""

    def __init__(
        self, owner: AgeStatsGramplet, snapshot: dict[str, Any], kind: str, bucket: int
    ) -> None:
        """Prepare one independent bucket reader in bounded native GTK slices."""
        self.owner = owner
        self.snapshot = snapshot
        self.kind = kind
        self.bucket = bucket
        distribution = snapshot["buckets"][kind]
        self.title = _("%(distribution)s — %(bucket)s") % {
            "distribution": distribution["title"],
            "bucket": distribution["labels"][bucket],
        }
        self.entries = tuple(distribution["items"][bucket])
        self._closed = False
        self._source = 0
        self._position = 0
        self._complete = False
        self._record_failure = False
        ManagedWindow.__init__(
            self, owner.uistate, [], (id(owner), id(snapshot), kind, bucket)
        )
        window = Gtk.Dialog(title=self.title)
        self.set_window(window, None, self.title)
        self.setup_configs("interface.agestats-occurrences", 860, 560)
        close_button = window.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        close_button.connect("clicked", self.close)
        content = window.get_content_area()
        content.set_spacing(8)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        content.pack_start(self.status, False, False, 6)
        self.model = Gtk.ListStore(int, int, str, str, str, str, str)
        self.staged = Gtk.ListStore(int, int, str, str, str, str, str)
        self.tree = Gtk.TreeView(model=self.model)
        for label, column in (
            (_("Years"), 1),
            (_("Person") if kind == "life" else _("Child"), 2),
            (_("Person ID"), 3),
            (_("Parent"), 4),
            (_("Parent ID"), 5),
            (_("Family ID"), 6),
        ):
            cell = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=column)
            cell.set_sort_column_id(column)
            cell.set_resizable(True)
            self.tree.append_column(cell)
        self.tree.get_selection().connect("changed", self.cb_selected)
        self.tree.connect("row-activated", self.cb_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        content.pack_start(scroll, True, True, 0)
        self.detail = Gtk.TextView()
        self.detail.set_editable(False)
        self.detail.set_cursor_visible(False)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(145)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.detail)
        content.pack_start(scroll, True, True, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_row_spacing(6)
        actions.set_column_spacing(6)
        self.buttons: dict[str, Gtk.Button] = {}
        for key, label in (
            ("person", _("Open Person") if kind == "life" else _("Open child")),
            ("parent", _("Open parent")),
            ("family", _("Open Family")),
            ("birth", _("Open preferred Birth Event")),
            ("death", _("Open preferred Death Event")),
            ("parent_birth", _("Open parent Birth Event")),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", self.cb_open_record, key)
            actions.add(button)
            self.buttons[key] = button
        content.pack_start(actions, False, False, 0)
        self.status.set_text(
            _(
                "Preparing %(count)d captured occurrences. No record is changed by this reader."
            )
            % {"count": len(self.entries)}
        )
        self.update_actions()
        self.show()
        self._source = GLib.idle_add(self.cb_fill)

    def build_menu_names(self, obj: Any) -> tuple[str, None]:
        """Identify this independent native bucket reader."""
        return (self.title, None)

    def cb_fill(self) -> bool:
        """Publish a complete captured bucket without blocking on a large row list."""
        if self._closed:
            return False
        if (
            self.owner._closed
            or not self.owner.dbstate.is_open()
            or self.snapshot["db"] is not self.owner.dbstate.db
        ):
            self.retire()
            return False
        deadline = monotonic() + 0.015
        try:
            for _operation in range(64):
                if self._position >= len(self.entries):
                    self.model = self.staged
                    self.tree.set_model(self.model)
                    self._complete = True
                    self._source = 0
                    self.update_actions()
                    return False
                entry = self.entries[self._position]
                parent = entry["parent"]
                slot = entry["slot"]
                self.staged.append(
                    [
                        self._position,
                        entry["years"],
                        entry["person"]["name"],
                        entry["person"]["id"],
                        parent["name"] if parent else "",
                        parent["id"] if parent else "",
                        slot["family_id"] if slot else "",
                    ]
                )
                self._position += 1
                if monotonic() >= deadline:
                    break
            self.status.set_text(
                _("Preparing captured occurrences: %(read)d of %(count)d.")
                % {"read": self._position, "count": len(self.entries)}
            )
            return True
        except Exception:
            LOG.warning("Could not prepare the captured Age Stats occurrence rows")
            self._source = 0
            self.status.set_text(
                _(
                    "The captured bucket could not be prepared. Close this reader and reopen the bucket; no record was changed."
                )
            )
            return False

    def selected(self) -> dict[str, Any] | None:
        """Resolve one exact counted occurrence independently of table sorting."""
        model, node = self.tree.get_selection().get_selected()
        return self.entries[model[node][0]] if node is not None else None

    def update_actions(self) -> None:
        """Retain captured explanations while disabling outdated live-record actions."""
        if self._closed:
            return
        entry = self.selected()
        current = (
            self._complete
            and not self._record_failure
            and self.owner.current(self.snapshot)
        )
        for key, button in self.buttons.items():
            available = entry is not None and (
                entry["slot"] is not None if key == "family" else entry[key] is not None
            )
            button.set_sensitive(current and available)
        if self._complete:
            message = _(
                "%(count)d captured occurrences; saved-record revision %(revision)d. Parent rows count each parent-child occurrence separately. Supporting references and Family slots explain the native calculation."
            ) % {"count": len(self.entries), "revision": self.snapshot["revision"]}
            if not self.owner.current(self.snapshot) or self._record_failure:
                message += "\n" + _(
                    "This retained calculation is outdated. Its captured values remain readable; refresh Age Stats before opening records from a new result."
                )
            self.status.set_text(message)

    @staticmethod
    def supporting_text(label: str, event: dict[str, Any] | None) -> str:
        """Expose literal supporting Event values and the preferred reference position."""
        if event is None:
            return ""
        return _(
            "%(label)s: [%(id)s] %(date)s; preferred reference position %(position)d\n%(description)s"
        ) % {
            "label": label,
            "id": event["id"],
            "date": event["date"],
            "position": event["reference_position"],
            "description": event["description"],
        }

    def cb_selected(self, selection: Gtk.TreeSelection) -> None:
        """Show the exact child, parent, biological slot and supporting Events."""
        entry = self.selected()
        text = ""
        if entry is not None:
            text = _("%(name)s [%(id)s]\nNative counted year difference: %(years)d") % {
                "name": entry["person"]["name"],
                "id": entry["person"]["id"],
                "years": entry["years"],
            }
            if entry["parent"] is not None:
                slot = entry["slot"]
                text += "\n" + _(
                    "%(slot)s: %(name)s [%(id)s]\nFamily [%(family)s], first matching ChildRef position %(position)d. Later qualifying parent-family slots replace earlier slots independently."
                ) % {
                    "slot": (
                        _("Biological father slot")
                        if self.kind == "father"
                        else _("Biological mother slot")
                    ),
                    "name": entry["parent"]["name"],
                    "id": entry["parent"]["id"],
                    "family": slot["family_id"],
                    "position": slot["child_position"],
                }
            for label, event in (
                (
                    (
                        _("Preferred Birth Event")
                        if self.kind == "life"
                        else _("Child preferred Birth Event")
                    ),
                    entry["birth"],
                ),
                (_("Preferred Death Event"), entry["death"]),
                (_("Parent preferred Birth Event"), entry["parent_birth"]),
            ):
                if event is not None:
                    text += "\n\n" + self.supporting_text(label, event)
        self.detail.get_buffer().set_text(text)
        self.update_actions()

    def cb_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Open the exact activated counted Person/child."""
        self.open_record(self.entries[self.model[path][0]], "person")

    def cb_open_record(self, button: Gtk.Button, key: str) -> None:
        """Open the exact explicitly selected supporting record."""
        entry = self.selected()
        if entry is not None:
            self.open_record(entry, key)

    def open_record(self, entry: dict[str, Any], key: str) -> None:
        """Reread an exact saved handle; preserve all native editor save semantics."""
        if (
            not self._complete
            or self._record_failure
            or not self.owner.current(self.snapshot)
        ):
            return
        db = self.snapshot["db"]
        handle: PersonHandle | FamilyHandle | EventHandle
        editor: type[EditFamily] | type[EditPerson] | type[EditEvent]
        if key == "family":
            if entry["slot"] is None:
                return
            handle = entry["slot"]["family"]
            reader, editor = db.get_family_from_handle, EditFamily
        elif key in ("person", "parent"):
            if entry[key] is None:
                return
            handle = entry[key]["handle"]
            reader, editor = db.get_person_from_handle, EditPerson
        else:
            if entry[key] is None:
                return
            handle = entry[key]["handle"]
            reader, editor = db.get_event_from_handle, EditEvent
        try:
            record = reader(handle)
            if record is None:
                raise HandleError(
                    _("The captured supporting record is no longer available.")
                )
            editor(self.owner.dbstate, self.owner.uistate, [], record)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open the exact Age Stats supporting record")
            self._record_failure = True
            self.update_actions()

    def retire(self) -> None:
        """Erase private data and close this reader on owner/tree retirement."""
        if not self._closed:
            self.close()

    def clean_up(self) -> None:
        """Release pending row preparation and exact private calculation context."""
        self._closed = True
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        self.entries = ()
        self.snapshot = {}
        self.model.clear()
        self.staged.clear()
        self.detail.get_buffer().set_text("")
        if self in self.owner._readers:
            self.owner._readers.remove(self)
        ManagedWindow.clean_up(self)
