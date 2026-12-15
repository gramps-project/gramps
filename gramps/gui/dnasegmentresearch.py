#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Explicit local segment research for one exact recorded DNA kit."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
import logging
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError
from gramps.gen.lib import DNAMatch, DNASegment, DNATest
from gramps.gen.types import AnyHandle, DNAMatchHandle, DNATestHandle
from gramps.gui.dnainspector import dna_label, fields_grid, segment_fields
from gramps.gui.recorddetails import (
    RecordDetailTarget,
    detail_snapshot,
    maintain_record_detail,
)

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
PAGE_NAME = "gramps-dna-segment-research"
CHROMOSOMES = tuple(str(value) for value in range(1, 23)) + ("X", "Y", "MT")


# -------------------------------------------------------------------------
# SegmentResearchRow
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SegmentResearchRow:
    """Preserve an exact occurrence and its full original ordered inventory."""

    match_handle: DNAMatchHandle
    match_id: str
    index: int
    values: tuple[Any, ...]
    other_handle: DNATestHandle | None
    other_label: str
    role: str
    build: tuple[int, str]
    build_label: str
    chromosome: str
    start: int
    end: int
    cm: float
    weighted_cm: float
    snps: int

    def identity(self) -> tuple[Any, ...]:
        """Keep equal-looking repeated segments distinct by owner and position."""
        return self.match_handle, self.index, self.values

    def comparable(self) -> bool:
        """Require recorded compatible coordinate space without inferring a build."""
        return (
            (
                self.build[0] in (1, 2)
                or self.build[0] == 0
                and bool(self.build[1].strip())
            )
            and self.chromosome in CHROMOSOMES
            and type(self.start) is int
            and type(self.end) is int
            and 0 < self.start <= self.end
        )


# -------------------------------------------------------------------------
# DNASegmentResearch
# -------------------------------------------------------------------------
class DNASegmentResearch(Gtk.Box):
    """Load, filter and compare recorded segments without research conclusions."""

    def __init__(
        self,
        manager: Any,
        database: DbReadBase,
        record: DNATest | DNAMatch,
        *,
        state: dict[str, Any] | None = None,
    ) -> None:
        """Bind native controls, idle work and captured rows to their original tree."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_name(PAGE_NAME)
        self.manager = manager
        self.database = database
        self.tree = manager.dbstate.db
        self.owner = (type(record).__name__, record.handle)
        self.live = True
        self.retired = False
        self.stale = False
        self.loading = False
        self.run: dict[str, Any] | None = None
        self.source = 0
        self.in_callback = False
        self.generation = 0
        self.connections: list[tuple[Any, int]] = []
        self.rows: tuple[SegmentResearchRow, ...] = ()
        self.loaded_kit: DNATestHandle | None = None
        self.loaded_kit_snapshot = None
        self.reference: SegmentResearchRow | None = None
        self.builds: dict[str, tuple[int, str]] = {}
        self.chromosomes: dict[str, str] = {}
        self.active_filter: tuple[
            tuple[int, str] | None, str | None, tuple[int, int] | None
        ] = (None, None, None)
        self.kit_ids: list[DNATestHandle] = []
        handles = (
            [record.handle]
            if isinstance(record, DNATest)
            else [record.get_subject_test_handle(), record.get_match_test_handle()]
        )
        self.pack_start(
            dna_label(
                _(
                    "Choose one recorded kit, then load its saved Match segments. Coordinate "
                    "comparison requires the same recorded assembly and chromosome. It does "
                    "not establish triangulation, an ancestor or a genealogical relationship. "
                    "Segment origin remains relative to the recorded subject kit, even when "
                    "the selected kit is the match kit."
                )
            ),
            False,
            False,
            0,
        )
        controls = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        self.kit = Gtk.ComboBoxText()
        self.kit.get_accessible().set_name(_("Kit for segment research"))
        for handle in handles:
            if handle and handle not in self.kit_ids:
                self.kit_ids.append(handle)
                self.kit.append(str(len(self.kit_ids) - 1), self.kit_label(handle))
        if len(self.kit_ids) == 1:
            self.kit.set_active(0)
        self.kit.connect("changed", self.cb_kit_changed)
        controls.add(self.kit)
        self.load = Gtk.Button(label=_("Load / reload segments"))
        self.load.connect("clicked", self.cb_load)
        controls.add(self.load)
        self.cancel = Gtk.Button(label=_("Cancel loading"))
        self.cancel.connect("clicked", self.cb_cancel)
        controls.add(self.cancel)
        self.pack_start(controls, False, False, 0)
        self.status = dna_label(
            _(
                "Choose a kit and load recorded segments. No tree or provider changes are made."
            )
        )
        self.pack_start(self.status, False, False, 0)
        filters = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE)
        filters.set_column_spacing(8)
        filters.set_row_spacing(6)
        self.build = Gtk.ComboBoxText()
        self.build.append("all", _("All recorded builds"))
        self.build.set_active_id("all")
        self.build.get_accessible().set_name(_("Recorded segment assembly"))
        filters.add(self.build)
        self.chromosome = Gtk.ComboBoxText()
        self.chromosome.append("all", _("All recorded chromosomes"))
        self.chromosome.set_active_id("all")
        self.chromosome.get_accessible().set_name(_("Recorded segment chromosome"))
        filters.add(self.chromosome)
        self.start = Gtk.Entry(placeholder_text=_("Region start (bp)"))
        self.end = Gtk.Entry(placeholder_text=_("Region end (bp)"))
        self.start.set_width_chars(15)
        self.end.set_width_chars(15)
        self.start.get_accessible().set_name(_("Region start in base pairs"))
        self.end.get_accessible().set_name(_("Region end in base pairs"))
        filters.add(self.start)
        filters.add(self.end)
        apply_button = Gtk.Button(label=_("Apply segment filters"))
        apply_button.connect("clicked", self.cb_filter)
        filters.add(apply_button)
        self.pack_start(filters, False, False, 0)
        self.store = self.make_store()
        self.filtered = self.store.filter_new()
        self.filtered.set_visible_func(self.cb_visible)
        self.table = Gtk.TreeView(model=self.filtered)
        self.table.get_accessible().set_name(
            _("Recorded segments involving selected kit")
        )
        for index, title in enumerate(
            (
                _("Match · segment"),
                _("Other kit / person"),
                _("Selected kit role"),
                _("Chromosome"),
                _("Assembly"),
                _("Start (bp)"),
                _("End (bp)"),
                _("cM"),
                _("Weighted cM"),
                _("SNPs"),
            ),
            1,
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_resizable(True)
            self.table.append_column(column)
        self.table.get_selection().connect("changed", self.cb_selected)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_min_content_height(170)
        self.scroll.add(self.table)
        self.pack_start(self.scroll, False, False, 0)
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.details, False, False, 0)
        self.comparison = dna_label("")
        self.pack_start(self.comparison, False, False, 0)
        connect = getattr(database, "connect", None)
        for kind in ("dnatest", "dnamatch", "person"):
            for action in ("add", "update", "delete", "rebuild"):
                signal = "%s-%s" % (kind, action)
                if connect is not None and signal in getattr(
                    database, "__signals__", {}
                ):
                    self.connections.append(
                        (database, connect(signal, self.cb_changed))
                    )
        for signal, handler in (
            ("database-changed", self.cb_tree_changed),
            ("no-database", self.cb_tree_closed),
        ):
            self.connections.append(
                (manager.dbstate, manager.dbstate.connect(signal, handler))
            )
        self.connect("destroy", self.cb_destroy)
        if (
            state
            and state.get("tree") is self.tree
            and state.get("owner") == self.owner
        ):
            self.restore_state(state)
        self.update_controls()

    @staticmethod
    def make_store() -> Gtk.ListStore:
        """Build the native row store with exact occurrence objects."""
        return Gtk.ListStore(object, *([str] * 10))

    def current(self) -> bool:
        """Exclude retired pages and other native or effective database contexts."""
        return (
            self.live
            and not self.retired
            and self.manager.dbstate.is_open()
            and self.manager.dbstate.db is self.tree
            and self.database.is_open()
        )

    def read(self, kind: str, handle: Any) -> Any:
        """Resolve an explicit typed reference through the captured database view."""
        if not handle or not self.current():
            return None
        try:
            return getattr(self.database, "get_%s_from_handle" % kind)(handle)
        except HandleError:
            return None

    def kit_label(self, handle: DNATestHandle) -> str:
        """Keep kit identity and its explicitly linked person together."""
        try:
            kit = self.read("dnatest", handle)
            person = self.read("person", kit.get_person_handle()) if kit else None
        except Exception:
            LOG.exception("Could not read linked DNA kit identity")
            return _("Linked kit identity unavailable")
        if kit is None:
            return _("Linked kit unavailable")
        owner_handle = kit.get_person_handle()
        owner = (
            name_displayer.display(person)
            if person
            else (
                _("Linked person unavailable")
                if owner_handle
                else _("No linked person")
            )
        )
        return _("%(kit)s [%(id)s] · %(person)s") % {
            "kit": kit.get_kit_id() or str(kit.get_provider()),
            "id": kit.get_gramps_id(),
            "person": owner,
        }

    def chosen_kit(self) -> DNATestHandle | None:
        """Resolve the explicit kit selector without defaulting to the active record."""
        index = self.kit.get_active()
        return self.kit_ids[index] if 0 <= index < len(self.kit_ids) else None

    def update_controls(self) -> None:
        """Retain cancellation and explicit reload through data changes."""
        self.kit.set_sensitive(self.current() and not self.loading)
        self.load.set_sensitive(
            bool(self.current() and self.chosen_kit() and not self.loading)
        )
        self.cancel.set_sensitive(self.loading)

    def cb_kit_changed(self, combo: Gtk.ComboBoxText) -> None:
        """Clear prior-kit rows rather than relabel them as the new kit."""
        if self.loaded_kit is not None and self.chosen_kit() != self.loaded_kit:
            self.rows = ()
            self.loaded_kit = None
            self.loaded_kit_snapshot = None
            self.reference = None
            self.store.clear()
            self.comparison.set_text("")
            self.status.set_text(_("Load segments for the newly selected kit."))
        self.update_controls()

    def cb_load(self, button: Gtk.Button) -> None:
        """Start bounded local traversal while retaining the previous complete list."""
        if not self.current() or self.loading or self.manager.uistate.busy:
            self.status.set_text(
                _(
                    "Wait for the current operation before loading segments in the original tree."
                )
            )
            return
        handle = self.chosen_kit()
        try:
            owner = self.read(self.owner[0].lower(), self.owner[1])
            kit_record = self.read("dnatest", handle)
            if owner is None or handle is None or kit_record is None:
                self.status.set_text(
                    _(
                        "The selected kit or originating record is unavailable. Reopen its native record."
                    )
                )
                return
            if isinstance(owner, DNAMatch) and handle not in (
                owner.get_subject_test_handle(),
                owner.get_match_test_handle(),
            ):
                self.stale = True
                self.status.set_text(
                    _(
                        "The Match kit links changed. Reopen the Match before choosing its current kit."
                    )
                )
                return
            iterator: Iterator[tuple[str, AnyHandle] | DNAMatchHandle]
            try:
                iterator = iter(
                    self.database.find_backlink_handles(
                        handle, include_classes=["DNAMatch"]
                    )
                )
                mode = "backlinks"
            except NotImplementedError:
                iterator = iter(self.database.iter_dnamatch_handles())
                mode = "scan"
            self.generation += 1
            self.run = {
                "generation": self.generation,
                "kit": handle,
                "iterator": iterator,
                "mode": mode,
                "seen": set(),
                "rows": [],
                "segments": None,
                "match": None,
                "snapshot": (),
                "checked": 0,
                "matches": 0,
                "store": self.make_store(),
                "publish": None,
                "kit_snapshot": deepcopy(kit_record.serialize()),
            }
            self.loading = True
            self.status.set_text(
                _(
                    "Loading recorded segments. The previous complete list is retained until loading finishes."
                )
            )
            self.update_controls()
            self.source = GLib.idle_add(self.cb_load_batch, self.generation)
        except Exception:
            LOG.exception("Could not start local DNA segment research")
            self.stop_load(
                _(
                    "Segments could not be loaded. Previous complete results are retained; no absence is inferred."
                )
            )

    def cb_load_batch(self, generation: int) -> bool:
        """Bound backlink traversal, segment expansion and GTK row publication."""
        run = self.run
        if not self.current() or not run or generation != self.generation:
            self.source = 0
            return False
        self.in_callback = True
        try:
            deadline = monotonic() + 0.015
            operations = 0
            while operations < 48 and monotonic() < deadline:
                if (
                    not self.current()
                    or self.run is not run
                    or generation != self.generation
                ):
                    return False
                if run["publish"] is not None:
                    try:
                        row = next(run["publish"])
                    except StopIteration:
                        self.finish_load(run)
                        return False
                    self.append_row(run["store"], row)
                    operations += 1
                    continue
                if run["segments"] is not None:
                    try:
                        index, segment = next(run["segments"])
                    except StopIteration:
                        run["segments"] = None
                        continue
                    match = run["match"]
                    subject = match.get_subject_test_handle()
                    other = (
                        match.get_match_test_handle()
                        if subject == run["kit"]
                        else subject
                    )
                    role = (
                        _("Both recorded kits")
                        if subject == match.get_match_test_handle() == run["kit"]
                        else (
                            _("Subject kit")
                            if subject == run["kit"]
                            else _("Match kit")
                        )
                    )
                    run["rows"].append(
                        SegmentResearchRow(
                            match.handle,
                            match.get_gramps_id(),
                            index,
                            run["snapshot"],
                            other,
                            run["other_label"],
                            role,
                            tuple(segment.get_genome_build().serialize()),
                            str(segment.get_genome_build()),
                            segment.get_chromosome(),
                            segment.get_start_bp(),
                            segment.get_end_bp(),
                            segment.get_shared_cm(),
                            segment.get_shared_cm_weighted(),
                            segment.get_snp_count(),
                        )
                    )
                    operations += 1
                    continue
                try:
                    value = next(run["iterator"])
                except StopIteration:
                    run["publish"] = iter(run["rows"])
                    continue
                except NotImplementedError:
                    if run["mode"] != "backlinks":
                        raise
                    run["mode"] = "scan"
                    run["iterator"] = iter(self.database.iter_dnamatch_handles())
                    run["seen"].clear()
                    run["rows"].clear()
                    run["checked"] = run["matches"] = 0
                    continue
                if run["mode"] == "backlinks" and value[0] != "DNAMatch":
                    operations += 1
                    continue
                handle = value[1] if run["mode"] == "backlinks" else value
                if handle in run["seen"]:
                    operations += 1
                    continue
                run["seen"].add(handle)
                run["checked"] += 1
                match = self.read("dnamatch", handle)
                if match is None:
                    raise HandleError(
                        "DNA Match unavailable during local segment traversal"
                    )
                if run["kit"] in (
                    match.get_subject_test_handle(),
                    match.get_match_test_handle(),
                ):
                    run["match"] = match
                    run["snapshot"] = detail_snapshot(match, "segments")
                    run["segments"] = iter(enumerate(match.get_segment_list()))
                    other = (
                        match.get_match_test_handle()
                        if match.get_subject_test_handle() == run["kit"]
                        else match.get_subject_test_handle()
                    )
                    run["other_label"] = (
                        self.kit_label(other) if other else _("Other kit not linked")
                    )
                    run["matches"] += 1
                operations += 1
            self.status.set_text(
                _(
                    "Read %(matches)d linked Matches and %(segments)d recorded segments. Loading remains incomplete."
                )
                % {
                    "matches": run["matches"],
                    "segments": len(run["rows"]),
                }
            )
            return True
        except Exception:
            LOG.exception("Local DNA segment research traversal failed")
            self.stop_load(
                _(
                    "Loading stopped before completion. Previous complete results are retained; reload when the original records are available."
                )
            )
            return False
        finally:
            self.in_callback = False

    @staticmethod
    def append_row(store: Gtk.ListStore, row: SegmentResearchRow) -> None:
        """Render saved numeric values without changing units or collapsing repeats."""
        store.append(
            (
                row,
                _("%(match)s · %(segment)d")
                % {"match": row.match_id, "segment": row.index + 1},
                row.other_label,
                row.role,
                row.chromosome,
                row.build_label,
                str(row.start),
                str(row.end),
                str(row.cm),
                str(row.weighted_cm),
                str(row.snps),
            )
        )

    def finish_load(self, run: dict[str, Any]) -> None:
        """Publish a complete current-kit inventory without accepting any research."""
        kit = self.read("dnatest", run["kit"])
        if kit is None or kit.serialize() != run["kit_snapshot"]:
            self.stale = True
            self.stop_load(
                _(
                    "The selected kit changed before loading finished. Previous complete results are retained; reload the current saved kit."
                )
            )
            return
        previous = self.selected_row()
        selected = previous.identity() if previous else None
        self.rows = tuple(run["rows"])
        self.loaded_kit = run["kit"]
        self.loaded_kit_snapshot = run["kit_snapshot"]
        self.loading = False
        self.stale = False
        self.run = None
        self.source = 0
        self.store = run["store"]
        self.filtered = self.store.filter_new()
        self.filtered.set_visible_func(self.cb_visible)
        self.table.set_model(self.filtered)
        if self.reference is not None:
            self.reference = next(
                (
                    row
                    for row in self.rows
                    if row.identity() == self.reference.identity()
                ),
                None,
            )
        self.rebuild_filters()
        self.select_identity(selected)
        self.comparison.set_text("")
        self.status.set_text(
            _(
                "Complete local inventory: %(matches)d linked Matches, %(segments)d recorded segments. Reload after saved changes."
            )
            % {
                "matches": run["matches"],
                "segments": len(self.rows),
            }
        )
        self.render_selected()
        self.update_controls()

    def rebuild_filters(self) -> None:
        """Keep exact serialized assemblies and chromosome text as filter identities."""
        old_build, old_chromosome, region = self.active_filter
        self.build.remove_all()
        self.build.append("all", _("All recorded builds"))
        self.builds = {}
        labels: dict[tuple[int, str], str] = {}
        for row in self.rows:
            labels.setdefault(row.build, row.build_label)
        for index, (assembly, title) in enumerate(labels.items()):
            ident = str(index)
            self.builds[ident] = assembly
            self.build.append(ident, title)
        self.build.set_active_id(
            next(
                (key for key, value in self.builds.items() if value == old_build), "all"
            )
        )
        self.chromosome.remove_all()
        self.chromosome.append("all", _("All recorded chromosomes"))
        self.chromosomes = {}
        for index, recorded_chromosome in enumerate(
            dict.fromkeys(row.chromosome for row in self.rows)
        ):
            self.chromosomes[str(index)] = recorded_chromosome
            self.chromosome.append(str(index), recorded_chromosome or _("Not recorded"))
        self.chromosome.set_active_id(
            next(
                (
                    key
                    for key, value in self.chromosomes.items()
                    if value == old_chromosome
                ),
                "all",
            )
        )
        build = old_build if old_build in labels else None
        chromosome = (
            old_chromosome if old_chromosome in self.chromosomes.values() else None
        )
        self.active_filter = (
            build,
            chromosome,
            region if build == old_build and chromosome == old_chromosome else None,
        )
        self.filtered.refilter()

    def cb_filter(self, button: Gtk.Button) -> None:
        """Apply an explicit build/chromosome/region without parsing partial drafts."""
        build = self.builds.get(self.build.get_active_id())
        chromosome = self.chromosomes.get(self.chromosome.get_active_id())
        region = None
        start, end = self.start.get_text().strip(), self.end.get_text().strip()
        if start or end:
            try:
                low, high = int(start), int(end)
                if (
                    low <= 0
                    or high < low
                    or build is None
                    or chromosome not in CHROMOSOMES
                ):
                    raise ValueError
                if not (build[0] in (1, 2) or build[0] == 0 and bool(build[1].strip())):
                    raise ValueError
                region = low, high
            except ValueError:
                self.status.set_text(
                    _(
                        "For a region, choose an exact recorded assembly and recognised chromosome, and enter positive start/end base pairs in order. The previous applied filters remain."
                    )
                )
                return
        self.active_filter = build, chromosome, region
        selected = self.selected_row()
        self.filtered.refilter()
        self.select_identity(selected.identity() if selected else None)
        suffix = (
            _(" Results are stale; reload before navigation, editing or comparison.")
            if self.stale
            else ""
        )
        if self.loading:
            suffix += _(
                " Replacement loading is incomplete; the filtered rows are from the previous complete inventory."
            )
        self.status.set_text(
            _("%(shown)d of %(total)d recorded segments match the applied filters.")
            % {
                "shown": len(self.filtered),
                "total": len(self.rows),
            }
            + suffix
        )

    def cb_visible(
        self, model: Gtk.ListStore, node: Gtk.TreeIter, data: Any = None
    ) -> bool:
        """Filter only captured values, never modify or infer segment coordinates."""
        row = model[node][0]
        build, chromosome, region = self.active_filter
        return (
            (build is None or row.build == build)
            and (chromosome is None or row.chromosome == chromosome)
            and (
                region is None
                or row.comparable()
                and row.end >= region[0]
                and row.start <= region[1]
            )
        )

    def selected_row(self) -> SegmentResearchRow | None:
        """Read the exact selected occurrence through its current filtered model."""
        model, node = self.table.get_selection().get_selected()
        return model[node][0] if node is not None else None

    def select_identity(self, identity: tuple[Any, ...] | None) -> None:
        """Restore only the same surviving ordered-list occurrence."""
        self.table.get_selection().unselect_all()
        if identity is not None:
            for row in self.filtered:
                if row[0].identity() == identity:
                    self.table.get_selection().select_iter(row.iter)
                    break

    def cb_selected(self, selection: Gtk.TreeSelection) -> None:
        """Show the selected segment's full original recorded detail."""
        self.render_selected()

    def render_selected(self) -> None:
        """Separate local recorded fields from explicit navigation and comparison."""
        for child in self.details.get_children():
            child.destroy()
        row = self.selected_row()
        if row is None:
            return
        segment = DNASegment()
        segment.unserialize(deepcopy(row.values[row.index]))
        self.details.pack_start(
            dna_label(
                _(
                    "Match %(id)s · original segment %(index)d · selected kit is %(role)s"
                )
                % {
                    "id": row.match_id,
                    "index": row.index + 1,
                    "role": row.role,
                },
                True,
            ),
            False,
            False,
            0,
        )
        self.details.pack_start(fields_grid(segment_fields(segment)), False, False, 0)
        actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE)
        actions.set_column_spacing(8)
        actions.set_row_spacing(6)
        for title, callback, extra in (
            (_("Open Match research"), self.cb_open_match, (row,)),
            (_("Open selected kit"), self.cb_open_kit, (self.loaded_kit, row)),
            (_("Open other kit"), self.cb_open_kit, (row.other_handle, row)),
            (_("Open selected person"), self.cb_open_person, (self.loaded_kit, row)),
            (_("Open other person"), self.cb_open_person, (row.other_handle, row)),
            (_("Edit original segment"), self.cb_edit, (row,)),
            (_("Use selected as reference"), self.cb_reference, (row,)),
            (_("Compare selected with reference"), self.cb_compare, (row,)),
        ):
            button = Gtk.Button(label=title)
            button.set_sensitive(
                self.current()
                and not self.stale
                and not self.loading
                and (callback != self.cb_edit or not self.database.readonly)
                and (
                    callback not in (self.cb_open_kit, self.cb_open_person)
                    or bool(extra[0])
                )
            )
            button.connect("clicked", callback, *extra)
            actions.add(button)
        self.details.pack_start(actions, False, False, 0)
        if not row.comparable():
            self.details.pack_start(
                dna_label(
                    _(
                        "This segment remains inspectable. Its unknown/unrecognised build or chromosome, or missing/invalid coordinates, prevents coordinate comparison."
                    )
                ),
                False,
                False,
                0,
            )
        self.details.show_all()

    def action_current(self, row: SegmentResearchRow) -> bool:
        """Recheck exact native list ownership before any dependent action."""
        if (
            not self.current()
            or self.stale
            or self.loading
            or self.manager.uistate.busy
        ):
            self.status.set_text(
                _(
                    "Reload complete segments in the original tree before this action; wait for any current operation."
                )
            )
            return False
        try:
            kit = self.read("dnatest", self.loaded_kit)
            match = self.read("dnamatch", row.match_handle)
            if (
                kit is None
                or kit.serialize() != self.loaded_kit_snapshot
                or match is None
                or self.loaded_kit
                not in (match.get_subject_test_handle(), match.get_match_test_handle())
                or detail_snapshot(match, "segments") != row.values
            ):
                self.cb_changed()
                return False
            other = (
                match.get_match_test_handle()
                if match.get_subject_test_handle() == self.loaded_kit
                else match.get_subject_test_handle()
            )
            if other != row.other_handle or match.get_gramps_id() != row.match_id:
                self.cb_changed()
                return False
        except Exception:
            LOG.exception("Could not re-read selected DNA segment owner")
            self.cb_changed()
            return False
        return True

    def cb_open_match(self, button: Gtk.Button, row: SegmentResearchRow) -> None:
        """Open the original Match and its existing research page explicitly."""
        if self.action_current(row):
            self.open_record("DNAMatch", row.match_handle, "gramps-dna-research")

    def cb_open_kit(
        self, button: Gtk.Button, handle: DNATestHandle | None, row: SegmentResearchRow
    ) -> None:
        """Navigate to the exact linked kit without substituting another owner."""
        if handle and self.action_current(row):
            self.open_record("DNATest", handle)

    def cb_open_person(
        self, button: Gtk.Button, handle: DNATestHandle | None, row: SegmentResearchRow
    ) -> None:
        """Navigate only to the saved person reference of an exact linked kit."""
        if handle and self.action_current(row):
            kit = self.read("dnatest", handle)
            person_handle = kit.get_person_handle() if kit else None
            if person_handle and self.read("person", person_handle) is not None:
                self.open_record("Person", person_handle)
            else:
                self.status.set_text(
                    _("This kit has no available recorded person link.")
                )

    def open_record(self, kind: str, handle: Any, section: str | None = None) -> None:
        """Use the normal native record route and retain its permission boundaries."""
        from gramps.gui.recordworkspace import open_record

        if not open_record(self.manager, kind, handle):
            if self.live:
                self.status.set_text(
                    _(
                        "This original linked record could not be opened. Reload its saved context."
                    )
                )
            return
        inspector = self.manager.workspace_inspector
        tabs = inspector.record_tabs
        if section and inspector.target == (kind, handle) and tabs is not None:
            for page in tabs.get_children():
                if page.get_name() == section:
                    tabs.set_current_page(tabs.page_num(page))
                    break

    def cb_edit(self, button: Gtk.Button, row: SegmentResearchRow) -> None:
        """Stage only the exact original occurrence in the complete native editor."""
        if self.action_current(row):
            target = RecordDetailTarget(
                "DNAMatch", row.match_handle, "segments", row.index, row.values
            )
            message = maintain_record_detail(
                self.manager,
                self.database,
                "DNAMatch",
                row.match_handle,
                "segments",
                "edit",
                target,
            )
            if message and self.live:
                self.status.set_text(message)

    def cb_reference(self, button: Gtk.Button, row: SegmentResearchRow) -> None:
        """Choose a recorded occurrence as a local comparison anchor."""
        if self.action_current(row):
            self.reference = row
            self.comparison.set_text(
                _(
                    "Reference: Match %(match)s · segment %(segment)d. Select another segment, then compare."
                )
                % {
                    "match": row.match_id,
                    "segment": row.index + 1,
                }
            )

    def cb_compare(self, button: Gtk.Button, row: SegmentResearchRow) -> None:
        """Compare recorded intervals only in identical known coordinate spaces."""
        reference = self.reference
        if reference is None:
            self.comparison.set_text(_("Choose a reference segment first."))
            return
        if not self.action_current(row) or not self.action_current(reference):
            return
        if reference.identity() == row.identity():
            self.comparison.set_text(
                _(
                    "This is the reference occurrence. Select a different recorded segment."
                )
            )
            return
        if (
            not reference.comparable()
            or not row.comparable()
            or reference.build != row.build
            or reference.chromosome != row.chromosome
        ):
            self.comparison.set_text(
                _(
                    "These occurrences do not share a comparable recorded assembly and chromosome. No coordinate comparison was made."
                )
            )
            return
        start, end = max(reference.start, row.start), min(reference.end, row.end)
        result = (
            _(
                "Their recorded coordinate ranges intersect from %(start)d to %(end)d bp."
            )
            % {"start": start, "end": end}
            if start <= end
            else _("Their recorded coordinate ranges do not intersect.")
        )
        self.comparison.set_text(
            _(
                "Reference %(first)s/%(first_index)d and selected %(second)s/%(second_index)d share the selected kit, recorded assembly %(build)s and chromosome %(chromosome)s. %(result)s This is a coordinate comparison only; it is not triangulation or proof of a genealogical relationship."
            )
            % {
                "first": reference.match_id,
                "first_index": reference.index + 1,
                "second": row.match_id,
                "second_index": row.index + 1,
                "build": row.build_label,
                "chromosome": row.chromosome,
                "result": result,
            }
        )

    def stop_load(self, message: str) -> None:
        """Discard staged rows and retire idle work without replacing saved results."""
        self.generation += 1
        if self.source and not self.in_callback:
            GLib.source_remove(self.source)
        self.source = 0
        self.run = None
        self.loading = False
        if self.live:
            self.status.set_text(message)
            self.update_controls()
            self.render_selected()

    def cb_cancel(self, button: Gtk.Button) -> None:
        """Cancel only local loading; preserve every record and completed result."""
        self.stop_load(
            _("Loading cancelled. The previous complete inventory is retained.")
        )

    def cb_changed(self, *args: Any) -> None:
        """Retain visible context while excluding stale dependent actions."""
        if self.live and not self.retired:
            self.stale = True
            self.stop_load(
                _(
                    "Saved DNA or person context changed. Previous rows remain for inspection; reload before navigation, editing or comparison."
                )
            )
            self.comparison.set_text(
                _(
                    "Any previous comparison belongs to the old inventory. Reload to compare current saved segments."
                )
            )

    def cb_tree_changed(self, *args: Any) -> None:
        """Exclude a replacement tree from every captured handle and callback."""
        if (
            self.manager.dbstate.db is not self.tree
            or not self.manager.dbstate.is_open()
        ):
            self.cb_tree_closed()

    def cb_tree_closed(self, *args: Any) -> None:
        """Clear tree-local identity data as soon as the original tree closes."""
        self.retired = True
        self.rows = ()
        self.reference = None
        self.loaded_kit = None
        self.loaded_kit_snapshot = None
        self.kit.remove_all()
        self.kit_ids.clear()
        self.build.remove_all()
        self.chromosome.remove_all()
        self.builds.clear()
        self.chromosomes.clear()
        self.start.set_text("")
        self.end.set_text("")
        self.store.clear()
        self.comparison.set_text("")
        self.stop_load(
            _(
                "The original tree closed or changed. Reopen segment research in the intended tree."
            )
        )

    def capture_state(self) -> dict[str, Any]:
        """Retain complete local rows and drafts during a same-record refresh."""
        row = self.selected_row()
        return {
            "tree": self.tree,
            "owner": self.owner,
            "kit": self.loaded_kit,
            "chosen": self.chosen_kit(),
            "rows": self.rows,
            "filter": self.active_filter,
            "kit_snapshot": self.loaded_kit_snapshot,
            "build_draft": self.builds.get(self.build.get_active_id()),
            "chromosome_draft": self.chromosomes.get(self.chromosome.get_active_id()),
            "start": self.start.get_text(),
            "end": self.end.get_text(),
            "selected": row.identity() if row else None,
            "reference": self.reference,
            "scroll": self.scroll.get_vadjustment().get_value(),
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        """Restore inspection context as stale until an explicit complete reload."""
        chosen = state.get("chosen")
        if chosen not in self.kit_ids:
            return
        self.kit.set_active(self.kit_ids.index(chosen))
        self.rows = state["rows"]
        self.loaded_kit = state.get("kit")
        self.loaded_kit_snapshot = state.get("kit_snapshot")
        self.active_filter = state["filter"]
        self.reference = state.get("reference")
        self.start.set_text(state.get("start", ""))
        self.end.set_text(state.get("end", ""))
        for row in self.rows:
            self.append_row(self.store, row)
        self.stale = True
        self.rebuild_filters()
        self.build.set_active_id(
            next(
                (
                    key
                    for key, value in self.builds.items()
                    if value == state.get("build_draft")
                ),
                "all",
            )
        )
        self.chromosome.set_active_id(
            next(
                (
                    key
                    for key, value in self.chromosomes.items()
                    if value == state.get("chromosome_draft")
                ),
                "all",
            )
        )
        self.select_identity(state.get("selected"))
        self.status.set_text(
            _(
                "Previous complete inventory and filter drafts are retained after this record refreshed. Reload before dependent actions."
            )
        )
        self.render_selected()
        GLib.idle_add(self.cb_restore_scroll, state.get("scroll", 0.0))

    def cb_restore_scroll(self, value: float) -> bool:
        """Restore the retained viewport only while its same-session page survives."""
        if self.current():
            adjustment = self.scroll.get_vadjustment()
            maximum = max(
                adjustment.get_lower(),
                adjustment.get_upper() - adjustment.get_page_size(),
            )
            adjustment.set_value(min(max(value, adjustment.get_lower()), maximum))
        return False

    def cb_destroy(self, *args: Any) -> None:
        """Release original-tree signals, staged work and in-memory identity rows."""
        self.live = False
        self.stop_load("")
        for owner, ident in self.connections:
            if ident:
                owner.disconnect(ident)
        self.connections.clear()
        self.rows = ()
        self.reference = None


def capture_segment_research(tabs: Gtk.Notebook) -> dict[str, Any] | None:
    """Capture only this native page's complete same-session inspection state."""
    page = next(
        (page for page in tabs.get_children() if isinstance(page, DNASegmentResearch)),
        None,
    )
    return page.capture_state() if page is not None and page.current() else None
