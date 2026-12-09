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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Read-only DNA evidence beside the original test and match lists."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError
from gramps.gen.lib import DNAMatch, DNASegment, DNATest, PredictedRelationship
from gramps.gen.relationship import get_relationship_calculator
from gramps.gen.types import AnyHandle
from gramps.gui.evidenceinspector import action_button, direct_evidence_panel
from gramps.gui.mediaattachments import media_attachment_panel
from gramps.gui.recordattributes import record_attribute_panel
from gramps.gui.recorddetails import (
    RecordDetailTarget,
    detail_controls,
    detail_snapshot,
    maintain_record_detail,
)

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
DNA_SEGMENTS_PAGE = "gramps-dna-segments"


@dataclass(frozen=True)
class DNASegmentViewState:
    """Hold a selected segment's display identity and local viewport state."""

    signature: tuple[Any, ...] | None
    had_selection: bool
    scroll_value: float
    had_focus: bool


def capture_dna_segment_view_state(
    tabs: Gtk.Notebook, record: DNAMatch
) -> DNASegmentViewState | None:
    """Capture the segment row, scroll and focus from this match's current view."""
    page = next(
        (
            tabs.get_nth_page(index)
            for index in range(tabs.get_n_pages())
            if tabs.get_nth_page(index).get_name() == DNA_SEGMENTS_PAGE
        ),
        None,
    )
    if page is None:
        return None
    scroll = next(
        (
            child
            for child in page.get_children()
            if isinstance(child, Gtk.ScrolledWindow)
        ),
        None,
    )
    if scroll is None:
        return None
    tree = scroll.get_child()
    if not isinstance(tree, Gtk.TreeView):
        return None
    model, tree_iter = tree.get_selection().get_selected()
    signature = None
    had_selection = tree_iter is not None
    if tree_iter is not None:
        signature = deepcopy(model[tree_iter][4])
    adjustment = scroll.get_vadjustment()
    return DNASegmentViewState(
        signature,
        had_selection,
        adjustment.get_value(),
        tree.has_focus(),
    )


def dna_label(value: str, heading: bool = False) -> Gtk.Label:
    """Render saved content as selectable plain text with native wrapping."""
    label = Gtk.Label(label=value, xalign=0)
    label.set_line_wrap(True)
    label.set_max_width_chars(30)
    label.set_selectable(True)
    if heading:
        label.get_style_context().add_class("gramps-person-section")
    return label


def fields_grid(fields: list[tuple[str, Any]]) -> Gtk.Grid:
    """Label each saved value without hiding zero or combining repeated values."""
    grid = Gtk.Grid(column_spacing=14, row_spacing=8)
    for row, (title, value) in enumerate(fields):
        title_label = dna_label(title)
        title_label.get_style_context().add_class("dim-label")
        title_label.set_valign(Gtk.Align.START)
        label = dna_label(
            str(value) if value is not None and value != "" else _("Not recorded")
        )
        label.set_hexpand(True)
        label.set_valign(Gtk.Align.START)
        grid.attach(title_label, 0, row, 1, 1)
        grid.attach(label, 1, row, 1, 1)
    return grid


def choice_label(value: int, labels: tuple[str, ...]) -> str:
    """Keep unfamiliar saved enum values visible instead of mislabelling them."""
    return (
        labels[value]
        if 0 <= value < len(labels)
        else _("Unrecognised value: %s") % value
    )


def test_fields(record: DNATest) -> list[tuple[str, Any]]:
    """Include kit identity, assembly, date and both independently saved haplogroups."""
    return [
        (_("Record ID"), record.get_gramps_id()),
        (_("Provider"), str(record.get_provider())),
        (_("Account name"), record.get_account_name()),
        (_("Kit ID"), record.get_kit_id()),
        (_("Test type"), str(record.get_test_type())),
        (_("Genome build"), str(record.get_genome_build())),
        (_("Test date"), date_displayer.display(record.get_date_object())),
        (_("Y haplogroup"), record.get_y_haplogroup()),
        (_("mtDNA haplogroup"), record.get_mt_haplogroup()),
    ]


def match_fields(record: DNAMatch) -> list[tuple[str, Any]]:
    """Keep provider-reported metrics separate from the stored segment inventory."""
    return [
        (_("Record ID"), record.get_gramps_id()),
        (_("Provider"), str(record.get_provider())),
        (_("Shared cM"), record.get_shared_cm()),
        (_("Weighted shared cM"), record.get_shared_cm_weighted()),
        (_("Percent shared"), record.get_percent_shared()),
        (_("Reported segment count"), record.get_segment_count()),
        (_("Stored segments"), len(record.get_segment_list())),
        (_("Largest segment (cM)"), record.get_largest_segment_cm()),
        (_("Weighted largest segment (cM)"), record.get_largest_segment_cm_weighted()),
    ]


def segment_fields(segment: DNASegment) -> list[tuple[str, Any]]:
    """Preserve each segment's own assembly, coordinates, sides and measurements."""
    return [
        (_("Chromosome"), segment.get_chromosome()),
        (_("Genome build"), str(segment.get_genome_build())),
        (_("Start (base pairs)"), segment.get_start_bp()),
        (_("End (base pairs)"), segment.get_end_bp()),
        (_("Start rsID"), segment.get_start_rsid()),
        (_("End rsID"), segment.get_end_rsid()),
        (_("Shared cM"), segment.get_shared_cm()),
        (_("Weighted shared cM"), segment.get_shared_cm_weighted()),
        (_("SNP count"), segment.get_snp_count()),
        (
            _("Origin"),
            choice_label(
                segment.get_origin(),
                (_("Unassigned"), _("Unknown"), _("Maternal"), _("Paternal")),
            ),
        ),
        (
            _("IBD state"),
            choice_label(segment.get_ibd_state(), (_("Unknown"), _("HIR"), _("FIR"))),
        ),
    ]


def prediction_fields(prediction: PredictedRelationship) -> list[tuple[str, Any]]:
    """Show recorded predictions and probabilities without promoting them to facts."""
    sides = (_("Unknown"), _("Maternal"), _("Paternal"), _("Both"))
    return [
        (_("Description"), prediction.get_description()),
        (_("Probability (%)"), prediction.get_probability()),
        (
            _("Subject generations to common ancestor"),
            prediction.get_subject_mrca_gens(),
        ),
        (_("Subject side"), choice_label(prediction.get_subject_side(), sides)),
        (_("Match generations to common ancestor"), prediction.get_match_mrca_gens()),
        (_("Match side"), choice_label(prediction.get_match_side(), sides)),
        (
            _("Full or half"),
            choice_label(
                prediction.get_full_or_half(), (_("Unknown"), _("Half"), _("Full"))
            ),
        ),
    ]


def evidence_links(record: Any, links: Links) -> Gtk.Widget:
    """Retain citations and notes on the specific hypothesis that owns them."""
    references = [("Citation", handle) for handle in record.get_citation_list()]
    references.extend(("Note", handle) for handle in record.get_note_list())
    return links(references)


def dna_evidence_page(
    record: DNATest | DNAMatch, links: Links, manager: Any | None
) -> Gtk.Box:
    """Keep direct record citations and notes separate from hypothesis evidence."""
    page = direct_evidence_panel(record, links, manager)
    page.pack_start(
        dna_label(
            _(
                "Attribute, prediction and ancestor-hypothesis evidence stays with "
                "the detail that owns it."
            )
        ),
        False,
        False,
        0,
    )
    return page


def segments_page(
    record: DNAMatch,
    state: DNASegmentViewState | None = None,
    manager: Any | None = None,
    database: DbReadBase | None = None,
) -> Gtk.Box:
    """Use keyboard-selectable segments with a complete selected-segment inspector."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    box.set_name(DNA_SEGMENTS_PAGE)
    segments = record.get_segment_list()
    snapshot = detail_snapshot(record, "segments") if manager is not None else ()
    if manager is not None and database is not None:
        box.pack_start(
            action_button(
                _("Add segment"),
                lambda: maintain_record_detail(
                    manager, database, "DNAMatch", record.handle, "segments", "add"
                ),
                database.readonly,
            ),
            False,
            False,
            0,
        )
    box.pack_start(
        dna_label(
            _(
                "Coordinates use the genome build recorded on each segment. Values from different builds are not combined."
            )
        ),
        False,
        False,
        0,
    )
    if not segments:
        if state is not None and state.had_selection:
            box.pack_start(
                dna_label(
                    _(
                        "The selected segment changed or was removed. "
                        "No segment details are available."
                    )
                ),
                False,
                False,
                0,
            )
        box.pack_start(dna_label(_("No segment details recorded.")), False, False, 0)
        return box
    model = Gtk.ListStore(str, str, str, str, object)
    for index, segment in enumerate(segments, 1):
        model.append(
            [
                str(index),
                segment.get_chromosome(),
                str(segment.get_shared_cm()),
                str(segment.get_genome_build()),
                deepcopy(segment.serialize()),
            ]
        )
    tree = Gtk.TreeView(model=model)
    tree.set_name("dna-segments")
    tree.get_accessible().set_name(_("Recorded DNA segments"))
    for index, title in enumerate((_("Segment"), _("Chromosome"), _("cM"), _("Build"))):
        column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index)
        column.set_resizable(True)
        tree.append_column(column)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(130)
    scroll.add(tree)
    box.pack_start(scroll, False, False, 0)
    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.pack_start(details, False, False, 0)
    recovery = dna_label("")
    recovery.set_no_show_all(True)
    box.pack_start(recovery, False, False, 0)
    recovery_message = None
    restored_index = None
    if state is not None and state.had_selection:
        matches = [
            index
            for index, segment in enumerate(segments)
            if segment.serialize() == state.signature
        ]
        if len(matches) == 1:
            restored_index = matches[0]
        else:
            recovery_message = _(
                "The selected segment changed or is ambiguous. "
                "Select a segment to review the current data."
            )
            recovery.set_text(recovery_message)
            recovery.show()

    def cb_segment(selection: Gtk.TreeSelection) -> None:
        """Display the selected original segment without mutating its parent."""
        for child in details.get_children():
            child.destroy()
        selected_model, iterator = selection.get_selected()
        if iterator is not None:
            index = int(selected_model[iterator][0]) - 1
            details.pack_start(
                fields_grid(segment_fields(segments[index])), False, False, 0
            )
            if manager is not None and database is not None:
                details.pack_start(
                    detail_controls(
                        manager,
                        database,
                        RecordDetailTarget(
                            "DNAMatch", record.handle, "segments", index, snapshot
                        ),
                        _("Segment %(position)d · match %(id)s")
                        % {"position": index + 1, "id": record.get_gramps_id()},
                    ),
                    False,
                    False,
                    0,
                )
            details.show_all()
            recovery.hide()
        elif recovery_message:
            recovery.set_text(recovery_message)
            recovery.show()

    tree.get_selection().connect("changed", cb_segment)
    if state is None:
        tree.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))
    elif restored_index is not None:
        tree.get_selection().select_path(
            Gtk.TreePath.new_from_indices([restored_index])
        )
    if state is not None:

        def cb_restore_view() -> bool:
            """Restore only this surviving view's bounded scroll and list focus."""
            if scroll.get_parent() is None or tree.get_parent() is None:
                return False
            adjustment = scroll.get_vadjustment()
            maximum = max(
                adjustment.get_lower(),
                adjustment.get_upper() - adjustment.get_page_size(),
            )
            adjustment.set_value(
                min(max(state.scroll_value, adjustment.get_lower()), maximum)
            )
            selection = tree.get_selection()
            selection_was_empty = selection.get_selected()[1] is None
            if state.had_focus:
                tree.grab_focus()
            if state.had_selection and restored_index is None and selection_was_empty:
                selection.unselect_all()
            return False

        GLib.idle_add(cb_restore_view)
    return box


def dna_pages(
    record: DNATest | DNAMatch,
    database: DbReadBase,
    links: Links,
    segment_state: DNASegmentViewState | None = None,
    manager: Any | None = None,
    research_state: dict[str, Any] | None = None,
) -> list[tuple[str, Gtk.Widget]]:
    """Add structured DNA views without replacing native record/edit/merge controls."""
    from gramps.gui.recordtags import record_tag_panel

    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    fields = (
        test_fields(record) if isinstance(record, DNATest) else match_fields(record)
    )
    details.pack_start(fields_grid(fields), False, False, 0)
    details.pack_start(record_tag_panel(record, links, manager), False, False, 0)
    details.set_name("gramps-dna-details")
    if isinstance(record, DNATest):
        details.pack_start(dna_label(_("Test owner"), True), False, False, 0)
        handle = record.get_person_handle()
        details.pack_start(
            (
                links([("Person", handle)])
                if handle
                else dna_label(_("Not linked to a person"))
            ),
            False,
            False,
            0,
        )
        matches = Gtk.Expander(label=_("Matches involving this test"))

        def cb_matches(expander: Gtk.Expander, _property: Any) -> None:
            """Resolve native backlinks only when requested in the current open tree."""
            if (
                expander.get_expanded()
                and expander.get_child() is None
                and database.is_open()
            ):
                try:
                    content = links(
                        list(
                            database.find_backlink_handles(
                                record.handle, include_classes=["DNAMatch"]
                            )
                        )
                    )
                except NotImplementedError:
                    content = dna_label(
                        _("Backlinks are unavailable for this database view.")
                    )
                expander.add(content)
                content.show_all()

        matches.connect("notify::expanded", cb_matches)
        details.pack_start(matches, False, False, 0)
    else:
        for title, handle in (
            (_("Subject kit"), record.get_subject_test_handle()),
            (_("Match kit"), record.get_match_test_handle()),
        ):
            details.pack_start(dna_label(title, True), False, False, 0)
            details.pack_start(
                (
                    links([("DNATest", handle)])
                    if handle
                    else dna_label(_("No kit linked"))
                ),
                False,
                False,
                0,
            )
            if handle:
                try:
                    kit = database.get_dnatest_from_handle(handle)
                except HandleError:
                    kit = None
                owner = kit.get_person_handle() if kit else None
                details.pack_start(
                    (
                        links([("Person", owner)])
                        if owner
                        else dna_label(_("Kit owner is not linked to a person"))
                    ),
                    False,
                    False,
                    0,
                )
    attributes = record_attribute_panel(record, links, manager)
    attributes.set_name("gramps-dna-attributes")
    pages: list[tuple[str, Gtk.Widget]] = [
        (_("Details"), details),
        (_("Attributes"), attributes),
        (_("Evidence"), dna_evidence_page(record, links, manager)),
        (_("Media"), media_attachment_panel(record, links, manager)),
    ]
    if isinstance(record, DNAMatch):
        research = research_page(record, database, links, manager)
        research.set_name("gramps-dna-research")
        pages.append((_("Research"), research))
        count = len(record.get_segment_list())
        pages.append(
            (
                ngettext("Segment (%d)", "Segments (%d)", count) % count,
                segments_page(record, segment_state, manager, database),
            )
        )
    if manager is not None:
        from gramps.gui.dnasegmentresearch import DNASegmentResearch

        pages.append(
            (
                _("Segment research"),
                DNASegmentResearch(
                    manager,
                    database,
                    record,
                    state=research_state,
                ),
            )
        )
    return pages


def research_page(
    record: DNAMatch, database: DbReadBase, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Keep provider predictions, ancestor hypotheses and tree context separate."""
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    page.pack_start(
        dna_label(
            _(
                "Predictions and common-ancestor hypotheses are shown as recorded. They do not establish a genealogical relationship."
            )
        ),
        False,
        False,
        0,
    )
    compare = Gtk.Button(label=_("Compare with family tree"))
    subject_handle = record.get_subject_test_handle()
    match_handle = record.get_match_test_handle()
    compare.set_sensitive(bool(subject_handle and match_handle))
    page.pack_start(compare, False, False, 0)
    comparison_error = dna_label("")
    comparison_error.set_no_show_all(True)
    page.pack_start(comparison_error, False, False, 0)
    if not subject_handle or not match_handle:
        page.pack_start(
            dna_label(
                _(
                    "Link both kits to this match and each kit to a person to "
                    "compare recorded family-tree relationships."
                )
            ),
            False,
            False,
            0,
        )
    context = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    page.pack_start(context, False, False, 0)

    def cb_compare(_button: Gtk.Button) -> None:
        """Calculate existing tree relationships on explicit request, without saving."""
        if not database.is_open():
            return
        comparison_error.hide()
        comparison_error.set_text("")
        for child in context.get_children():
            child.destroy()
        owners = []
        people = []
        unavailable = False
        failure: Exception | None = None
        try:
            for handle in (
                record.get_subject_test_handle(),
                record.get_match_test_handle(),
            ):
                kit = database.get_dnatest_from_handle(handle)
                if kit is None:
                    unavailable = True
                    break
                owner = kit.get_person_handle()
                owners.append(owner)
                people.append(database.get_person_from_handle(owner) if owner else None)
        except HandleError:
            unavailable = True
        except Exception as error:
            failure = error
        if failure is not None:
            result = ""
        if unavailable or len(people) != 2:
            result = _("A linked person is unavailable in this database view.")
        elif not all(owners):
            result = _(
                "Link both kits to people to compare their recorded tree relationships."
            )
        elif people[0] is None or people[1] is None:
            result = _("A linked person is unavailable in this database view.")
        elif failure is None:
            if people[0].handle == people[1].handle:
                result = _("Both kits are linked to the same person.")
            else:
                try:
                    if not database.is_open():
                        return
                    calculator = get_relationship_calculator()
                    if not database.is_open():
                        return
                    relationships, _ancestors = calculator.get_all_relationships(
                        database, people[0], people[1]
                    )
                    result = "\n".join(relationships) or _(
                        "No relationship found in the recorded family tree."
                    )
                except Exception as error:
                    failure = error
        if failure is not None:
            comparison_error.set_text(
                _("Could not compare recorded family-tree relationships")
                + "\n"
                + (str(failure) or type(failure).__name__)
            )
            comparison_error.show()
            compare.grab_focus()
            return
        context.pack_start(
            dna_label(_("Recorded family-tree context"), True), False, False, 0
        )
        if (
            not unavailable
            and len(people) == 2
            and people[0] is not None
            and people[1] is not None
        ):
            for label, person in (
                (_("Subject person"), people[0]),
                (_("Match person"), people[1]),
            ):
                context.pack_start(
                    dna_label(
                        _("%(role)s: %(name)s (%(id)s)")
                        % {
                            "role": label,
                            "name": name_displayer.display(person),
                            "id": person.get_gramps_id(),
                        }
                    ),
                    False,
                    False,
                    0,
                )
            context.pack_start(
                dna_label(
                    _("Match person's recorded relationship to subject person"), True
                ),
                False,
                False,
                0,
            )
        context.pack_start(dna_label(result), False, False, 0)
        context.show_all()

    compare.connect("clicked", cb_compare)
    predictions = record.get_predicted_relationship_list()
    prediction_snapshot = (
        detail_snapshot(record, "predictions") if manager is not None else ()
    )
    page.pack_start(dna_label(_("Predicted relationships"), True), False, False, 0)
    if manager is not None:
        page.pack_start(
            action_button(
                _("Add prediction"),
                lambda: maintain_record_detail(
                    manager, database, "DNAMatch", record.handle, "predictions", "add"
                ),
                database.readonly,
            ),
            False,
            False,
            0,
        )
    for index, prediction in enumerate(predictions, 1):
        group = Gtk.Expander(label=_("Prediction %d") % index)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.pack_start(fields_grid(prediction_fields(prediction)), False, False, 0)
        content.pack_start(evidence_links(prediction, links), False, False, 0)
        if manager is not None:
            content.pack_start(
                detail_controls(
                    manager,
                    database,
                    RecordDetailTarget(
                        "DNAMatch",
                        record.handle,
                        "predictions",
                        index - 1,
                        prediction_snapshot,
                    ),
                    _("Prediction %(position)d · match %(id)s")
                    % {"position": index, "id": record.get_gramps_id()},
                ),
                False,
                False,
                0,
            )
        group.add(content)
        page.pack_start(group, False, False, 0)
    if not predictions:
        page.pack_start(dna_label(_("No predictions recorded.")), False, False, 0)
    page.pack_start(dna_label(_("Shared ancestors"), True), False, False, 0)
    ancestors = record.get_shared_ancestor_list()
    ancestor_snapshot = (
        detail_snapshot(record, "ancestors") if manager is not None else ()
    )
    if manager is not None:
        page.pack_start(
            action_button(
                _("Add ancestor hypothesis"),
                lambda: maintain_record_detail(
                    manager, database, "DNAMatch", record.handle, "ancestors", "add"
                ),
                database.readonly,
            ),
            False,
            False,
            0,
        )
    for index, ancestor in enumerate(ancestors, 1):
        group = Gtk.Expander(label=_("Ancestor hypothesis %d") % index)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.pack_start(
            fields_grid(
                [
                    (_("Description"), ancestor.get_description()),
                    (
                        _("Recorded confidence"),
                        choice_label(
                            ancestor.get_confidence(),
                            (
                                _("Possible"),
                                _("Probable"),
                                _("Confirmed"),
                                _("Rejected"),
                            ),
                        ),
                    ),
                ]
            ),
            False,
            False,
            0,
        )
        if ancestor.get_person_handle():
            content.pack_start(
                links([("Person", ancestor.get_person_handle())]), False, False, 0
            )
        content.pack_start(evidence_links(ancestor, links), False, False, 0)
        if manager is not None:
            content.pack_start(
                detail_controls(
                    manager,
                    database,
                    RecordDetailTarget(
                        "DNAMatch",
                        record.handle,
                        "ancestors",
                        index - 1,
                        ancestor_snapshot,
                    ),
                    _("Ancestor hypothesis %(position)d · match %(id)s")
                    % {"position": index, "id": record.get_gramps_id()},
                ),
                False,
                False,
                0,
            )
        group.add(content)
        page.pack_start(group, False, False, 0)
    if not ancestors:
        page.pack_start(
            dna_label(_("No ancestor hypotheses recorded.")), False, False, 0
        )
    if manager is not None:
        page.pack_start(
            dna_label(
                _(
                    "These details stay staged until the DNA Match is saved. Predictions and ancestor hypotheses "
                    "remain recorded research; linking a Person does not create a family relationship. "
                    "Separately saved shared evidence remains saved if the Match edit is cancelled."
                )
            ),
            False,
            False,
            0,
        )
    return page
