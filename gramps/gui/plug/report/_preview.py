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
"""Explicit native page previews, isolated from report destinations and defaults."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from contextlib import contextmanager
from collections.abc import Iterator
import inspect
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Any
import logging

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import cairo
from gi.repository import GLib, Gtk, Pango, PangoCairo

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import LANG_TO_DISPLAY, dlocale
from gramps.gen.config import config
import gramps
from gramps.gen.errors import ValidationError
from gramps.gen.lib import ChildRefType, EventRoleType, Person
from gramps.gen.plug.docgen import PaperSize, PaperStyle
from gramps.gen.plug.report import Bibliography
from gramps.gen.plug.report._options import OptionHandler
from gramps.gen.plug.report import utils as report_utils
from gramps.gen.proxy import CacheProxyDb
from gramps.gen.types import PersonHandle
from gramps.gui.user import User
from gramps.plugins.docgen.cairodoc import CairoDocgen, DPI
from ._presets import capture_report, menu_snapshot, report_callback_errors

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)

# Preview adapters are opt-in: some reports update shared settings or produce
# extra files independently of their document. Keep their normal path intact.
PREVIEW_REPORTS = {
    "table_of_contents": (
        "textreport/tableofcontents.py",
        "TableOfContents",
        "TableOfContentsOptions",
    ),
    "alphabetical_index": (
        "textreport/alphabeticalindex.py",
        "AlphabeticalIndex",
        "AlphabeticalIndexOptions",
    ),
    "summary": ("textreport/summary.py", "SummaryReport", "SummaryOptions"),
    "fan_chart": ("drawreport/fanchart.py", "FanChart", "FanChartOptions"),
    "notelinkreport": (
        "textreport/notelinkreport.py",
        "NoteLinkReport",
        "NoteLinkOptions",
    ),
    "tag_report": ("textreport/tagreport.py", "TagReport", "TagOptions"),
    "number_of_ancestors": (
        "textreport/numberofancestorsreport.py",
        "NumberOfAncestorsReport",
        "NumberOfAncestorsOptions",
    ),
    "ancestor_report": (
        "textreport/ancestorreport.py",
        "AncestorReport",
        "AncestorOptions",
    ),
    "family_group": (
        "textreport/familygroup.py",
        "FamilyGroup",
        "FamilyGroupOptions",
    ),
    "descend_report": (
        "textreport/descendreport.py",
        "DescendantReport",
        "DescendantOptions",
    ),
    "det_descendant_report": (
        "textreport/detdescendantreport.py",
        "DetDescendantReport",
        "DetDescendantOptions",
    ),
    "det_ancestor_report": (
        "textreport/detancestralreport.py",
        "DetAncestorReport",
        "DetAncestorOptions",
    ),
    "endofline_report": (
        "textreport/endoflinereport.py",
        "EndOfLineReport",
        "EndOfLineOptions",
    ),
    "birthday_report": (
        "textreport/birthdayreport.py",
        "BirthdayReport",
        "BirthdayOptions",
    ),
    "place_report": (
        "textreport/placereport.py",
        "PlaceReport",
        "PlaceOptions",
    ),
    "kinship_report": (
        "textreport/kinshipreport.py",
        "KinshipReport",
        "KinshipOptions",
    ),
}

# Refuse excessive work explicitly; never truncate the selected report.
MAX_ANCESTOR_PREVIEW_VISITS = 20000
MAX_ANCESTOR_PREVIEW_DEPTH = 1000
MAX_FAMILY_PREVIEW_VISITS = 20000
MAX_FAMILY_PREVIEW_DEPTH = 200
MAX_DESCENDANT_PREVIEW_WORK = 20000
MAX_DETAILED_DESCENDANT_PREVIEW_WORK = 20000
MAX_DETAILED_DESCENDANT_MAP_SCANS = 2000000
MAX_DETAILED_ANCESTRAL_PREVIEW_WORK = 20000
MAX_DETAILED_ANCESTRAL_MAP_SCANS = 2000000
MAX_KINSHIP_PREVIEW_WORK = 20000
MAX_KINSHIP_PREVIEW_COMPARISONS = 2000000
MAX_PLACE_PREVIEW_WORK = 20000
MAX_SUMMARY_PREVIEW_WORK = 20000
MAX_NOTE_LINK_PREVIEW_WORK = 20000
MAX_TAG_PREVIEW_WORK = 20000


def validate_summary_preview(report: Any) -> None:
    """Bound the summary scan before it checks people and local media files."""
    database = report.database
    work = database.get_number_of_media()
    if work > MAX_SUMMARY_PREVIEW_WORK:
        raise ValidationError(
            _(
                "This summary exceeds the preview limit. Reduce the number of "
                "people or media objects and generate a new preview. No partial "
                "preview was produced."
            )
        )
    for person in database.iter_people():
        work += 1 + len(person.get_alternate_names()) + len(person.get_media_list())
        if work > MAX_SUMMARY_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "This summary exceeds the preview limit. Reduce the number of "
                    "people or media objects and generate a new preview. No partial "
                    "preview was produced."
                )
            )


def validate_note_link_preview(report: Any) -> None:
    """Bound note and link rows before the report opens its preview table."""
    work = 0
    for note in report.database.iter_notes():
        work += 1
        if work > MAX_NOTE_LINK_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "This note-link report exceeds the preview limit. Reduce "
                    "the number of notes or linked references and generate "
                    "a new preview. No partial preview was produced."
                )
            )
        for _tag in note.get_styledtext().get_tags():
            work += 1
            if work > MAX_NOTE_LINK_PREVIEW_WORK:
                raise ValidationError(
                    _(
                        "This note-link report exceeds the preview limit. Reduce "
                        "the number of notes or linked references and generate "
                        "a new preview. No partial preview was produced."
                    )
                )
            # Count every tag the native get_links() scan must inspect. This
            # avoids allocating its full temporary link list during preflight.


def validate_tag_preview(report: Any) -> None:
    """Bound the full tag scan and formatted note text before rendering."""
    database = report.database
    tag = database.get_tag_from_name(report.tag)
    tag_handle = tag.handle if tag is not None else None
    work = 0
    for iterator_name in (
        "iter_people",
        "iter_families",
        "iter_events",
        "iter_places",
        "iter_notes",
        "iter_media",
        "iter_repositories",
        "iter_sources",
        "iter_citations",
    ):
        iterator = getattr(database, iterator_name)
        for record in iterator():
            tags = record.get_tag_list()
            work += 1 + len(tags)
            if iterator_name == "iter_notes" and tag_handle in tags:
                text = record.get_styledtext()
                work += len(text.get_string())
                for text_tag in text.get_tags():
                    work += 1 + len(text_tag.ranges)
            if work > MAX_TAG_PREVIEW_WORK:
                raise ValidationError(
                    _(
                        "This tag report exceeds the preview limit. Reduce the "
                        "number of records or formatted note text and generate "
                        "a new preview. No partial preview was produced."
                    )
                )


@contextmanager
def preserve_date_displayers() -> Iterator[None]:
    """Restore native shared locale caches after synchronous preview recording."""
    locales = {glocale, dlocale}
    locales.update(
        getattr(displayer, "_locale")
        for displayer in LANG_TO_DISPLAY.values()
        if hasattr(displayer, "_locale")
    )
    saved = [
        (locale, locale._dd, locale._dd.format if locale._dd is not None else None)
        for locale in locales
    ]
    try:
        # Options callbacks and Narrator both use locale.get_date. Keep this
        # scope open through recording, without yielding to the GTK main loop.
        yield
    finally:
        for locale, displayer, date_format in saved:
            locale._dd = displayer
            if displayer is not None:
                displayer.set_format(date_format)


@contextmanager
def preserve_relationship_calculator(ident: str) -> Iterator[None]:
    """Restore the shared relationship-calculator selection after preview."""
    if ident not in ("kinship_report", "birthday_report"):
        yield
        return
    from gramps.gen import relationship

    selected_class = relationship.__RELCALC_CLASS
    try:
        yield
    finally:
        relationship.__RELCALC_CLASS = selected_class


def require_supported_relationship_calculator(options: Any) -> None:
    """Reject unreviewed relationship plug-ins before the report loads them."""
    from gramps.gen.datehandler import GrampsLocale, LANG_TO_DISPLAY, main_locale
    from gramps.gen.plug._pluginreg import PluginRegister

    language_option = options.menu.get_option_by_name("trans").get_value()
    if language_option == GrampsLocale.DEFAULT_TRANSLATION_STR:
        locale = glocale
    elif language_option in LANG_TO_DISPLAY:
        locale = getattr(LANG_TO_DISPLAY[main_locale[language_option]], "_locale")
    else:
        locale = GrampsLocale(lang=language_option)
    language = locale.language[0]
    if language.startswith("en") or language == "C":
        return

    plugin_register = PluginRegister.get_instance()
    builtin_directory = (Path(gramps.__file__).parent / "plugins" / "rel").resolve()
    for plugin in plugin_register.relcalc_plugins():
        if language not in (plugin.lang_list or ()):
            continue
        if not plugin.fpath or not plugin.fname:
            raise ValidationError(
                _(
                    "This translated relationship calculator has no detached "
                    "preview adapter. Use the normal report controls."
                )
            )
        plugin_path = (Path(plugin.fpath) / plugin.fname).resolve()
        if plugin_path.parent != builtin_directory:
            raise ValidationError(
                _(
                    "This translated relationship calculator has no detached "
                    "preview adapter. Use the normal report controls."
                )
            )
        return


def preview_parents(
    database: Any, handle: PersonHandle, birth_only: bool
) -> tuple[PersonHandle | None, PersonHandle | None]:
    """Follow the audited report's parent selection on its already filtered DB."""
    person = database.get_person_from_handle(handle)
    if person is None:
        return None, None
    if not birth_only:
        family_handle = person.get_main_parents_family_handle()
        family = (
            database.get_family_from_handle(family_handle) if family_handle else None
        )
        return (
            (family.get_father_handle(), family.get_mother_handle())
            if family
            else (None, None)
        )
    father = mother = None
    for family_handle in person.get_parent_family_handle_list():
        family = database.get_family_from_handle(family_handle)
        if family is None:
            continue
        reference = next(
            (child for child in family.get_child_ref_list() if child.ref == handle),
            None,
        )
        if reference is not None:
            if not father and reference.get_father_relation() == ChildRefType.BIRTH:
                father = family.get_father_handle()
            if not mother and reference.get_mother_relation() == ChildRefType.BIRTH:
                mother = family.get_mother_handle()
    return father, mother


def validate_ancestor_preview(report: Any, ident: str, options: Any) -> None:
    """Reject cycles or excessive native traversal, allowing pedigree collapse."""
    if ident not in ("number_of_ancestors", "ancestor_report"):
        return
    birth_only = ident == "ancestor_report"
    maximum = (
        options.menu.get_option_by_name("maxgen").get_value()
        if birth_only
        else MAX_ANCESTOR_PREVIEW_DEPTH
    )
    if type(maximum) is not int or not 1 <= maximum <= (
        100 if birth_only else MAX_ANCESTOR_PREVIEW_DEPTH
    ):
        raise ValidationError(
            _("The selected generation limit is not supported for preview.")
        )
    database = report.database
    person = database.get_person_from_gramps_id(
        options.menu.get_option_by_name("pid").get_value()
    )
    root = person.get_handle()
    # A path-local visiting set detects ancestry loops without rejecting an
    # ancestor reached independently through both parents or different depths.
    visiting: set[PersonHandle] = set()
    completed: set[tuple[PersonHandle, int]] = set()
    stack = [(root, 1, False)]
    parents: dict[PersonHandle, tuple[PersonHandle | None, PersonHandle | None]] = {}
    visits = 0
    while stack:
        handle, depth, exiting = stack.pop()
        key = handle, depth
        if exiting:
            visiting.remove(handle)
            completed.add(key)
            continue
        if handle in visiting:
            raise ValidationError(_("An ancestry cycle prevents this report preview."))
        if key in completed:
            continue
        visits += 1
        if visits > MAX_ANCESTOR_PREVIEW_VISITS or depth > MAX_ANCESTOR_PREVIEW_DEPTH:
            raise ValidationError(
                _(
                    "This ancestry exceeds the preview limit. "
                    "Use the normal report controls."
                )
            )
        if handle not in parents:
            parents[handle] = preview_parents(database, handle, birth_only)
        visiting.add(handle)
        stack.append((handle, depth, True))
        if not birth_only or depth < maximum:
            for parent in parents[handle]:
                if parent:
                    stack.append((parent, depth + 1, False))
    if birth_only:
        # Native Ahnentafel expands each occurrence, including collapsed lines.
        # Count their multiplicity before its recursive map construction.
        generation = {root: 1}
        occurrences = 0
        for dummy_generation in range(maximum):
            occurrences += sum(generation.values())
            if occurrences > MAX_ANCESTOR_PREVIEW_VISITS:
                raise ValidationError(
                    _(
                        "This ancestry exceeds the preview limit. Choose fewer "
                        "generations or use the normal report controls."
                    )
                )
            following: dict[PersonHandle, int] = {}
            for handle, count in generation.items():
                for parent in parents.get(handle, (None, None)):
                    if parent:
                        following[parent] = following.get(parent, 0) + count
            generation = following
            if not generation:
                break


def validate_family_group_preview(report: Any) -> None:
    """Reject recursive family cycles and excessive expansion before writing."""
    if not report.recursive:
        return
    selected = report.selected_family_handles()
    report._preview_family_handles = selected
    database = report.db
    visiting: set[Any] = set()
    stack = [(handle, 1, False) for handle in reversed(selected)]
    visits = 0
    while stack:
        handle, depth, exiting = stack.pop()
        if exiting:
            visiting.remove(handle)
            continue
        if handle in visiting:
            raise ValidationError(
                _("A recursive family cycle prevents this report preview.")
            )
        visits += 1
        if visits > MAX_FAMILY_PREVIEW_VISITS or depth > MAX_FAMILY_PREVIEW_DEPTH:
            raise ValidationError(
                _(
                    "This family expansion exceeds the preview limit. "
                    "Use the normal report controls."
                )
            )
        visiting.add(handle)
        stack.append((handle, depth, True))
        family = database.get_family_from_handle(handle)
        if family is None:
            continue
        descendants: list[Any] = []
        for child_ref in family.get_child_ref_list():
            child = database.get_person_from_handle(child_ref.ref)
            if child is not None:
                descendants.extend(child.get_family_handle_list())
        for descendant in reversed(descendants):
            if descendant != handle:
                stack.append((descendant, depth + 1, False))


def validate_descendant_preview(report: Any) -> None:
    """Mirror descendant report traversal before recording any preview pages."""
    maximum = report.max_generations
    if type(maximum) is not int or not 1 <= maximum <= 15:
        raise ValidationError(
            _("The selected generation limit is not supported for preview.")
        )
    if report.center_person is None:
        raise ValidationError(_("The selected center person is unavailable."))

    database = report.database
    printed: set[Any] = set()
    work = 0

    def count_work() -> None:
        nonlocal work
        work += 1
        if work > MAX_DESCENDANT_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "The selected descendant expansion exceeds the preview "
                    "limit. Reduce the selected generations and generate a "
                    "new preview. No partial preview was produced."
                )
            )

    stack: list[tuple[str, Any, int, frozenset[PersonHandle]]] = [
        (
            "person",
            report.center_person.get_handle(),
            1,
            frozenset(),
        )
    ]
    while stack:
        kind, value, level, ancestors = stack.pop()
        if kind == "person":
            count_work()
            if value in ancestors:
                raise ValidationError(
                    _("A descendant cycle prevents this report preview.")
                )
            person = database.get_person_from_handle(value)
            if person is None:
                raise ValidationError(
                    _("A descendant record is unavailable for this preview.")
                )
            if value not in printed:
                printed.add(value)
            person_path = ancestors | {value}
            for family_handle in reversed(person.get_family_handle_list()):
                stack.append(
                    (
                        "family",
                        (person, family_handle),
                        level,
                        person_path,
                    )
                )
            continue

        person, family_handle = value
        count_work()
        family = database.get_family_from_handle(family_handle)
        if family is None:
            raise ValidationError(
                _("A descendant family is unavailable for this preview.")
            )
        spouse_handle = report_utils.find_spouse(person, family)
        if not report._showdups and spouse_handle in printed:
            continue
        if spouse_handle:
            printed.add(spouse_handle)
        if level >= maximum:
            continue
        child_handles = []
        for child_ref in family.get_child_ref_list():
            count_work()
            child_handles.append(child_ref.ref)
        for child_handle in reversed(child_handles):
            stack.append(("person", child_handle, level + 1, ancestors))


def validate_detailed_descendant_preview(report: Any) -> None:
    """Bound detailed descendant numbering and optional ancestry-path work."""
    from gramps.plugins.textreport.detdescendantreport import HENRY

    maximum = report.max_generations
    if type(maximum) is not int or not 1 <= maximum <= 100:
        raise ValidationError(
            _("The selected generation limit is not supported for preview.")
        )
    if report.center_person is None:
        raise ValidationError(_("The selected center person is unavailable."))
    if report.numbering not in {
        "Henry",
        "Modified Henry",
        "d'Aboville",
        "Record (Modified Register)",
    }:
        raise ValidationError(_("The selected numbering system is not supported."))
    if report.inc_sources and config.get("preferences.cite-plugin") != "cite-legacy":
        raise ValidationError(
            _(
                "The selected citation formatter has no detached preview adapter. "
                "Choose the Legacy citation formatter to preview this report."
            )
        )

    database = report._db
    work = 0
    map_scans = 0
    map_entries = 0
    numbered_handles: set[Any] = set()
    emitted_handles: set[Any] = set()

    def count_work(amount: int = 1) -> None:
        nonlocal work
        work += amount
        if work > MAX_DETAILED_DESCENDANT_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "The detailed descendant expansion exceeds the preview "
                    "limit. Reduce the selected generations or included details "
                    "and generate a new preview. No partial preview was produced."
                )
            )

    def enter_person(
        handle: Any, generation: int, ancestors: frozenset[Any]
    ) -> dict[str, Any] | None:
        nonlocal map_entries
        if not handle or generation > maximum:
            return None
        count_work()
        if handle in ancestors:
            raise ValidationError(_("A descendant cycle prevents this report preview."))
        person = database.get_person_from_handle(handle)
        if person is None:
            raise ValidationError(
                _("A descendant record is unavailable for this preview.")
            )
        map_entries += 1
        numbered_handles.add(handle)
        emitted_handles.add(handle)
        return {
            "handle": handle,
            "generation": generation,
            "ancestors": ancestors | {handle},
            "person": person,
            "families": person.get_family_handle_list(),
            "family_index": 0,
            "children": None,
            "child_index": 0,
            "child_number": 0,
        }

    root = enter_person(report.center_person.get_handle(), 1, frozenset())
    stack = [root] if root is not None else []
    while stack:
        frame = stack[-1]
        children = frame["children"]
        if children is not None and frame["child_index"] < len(children):
            child_ref = children[frame["child_index"]]
            frame["child_index"] += 1
            frame["child_number"] += 1
            count_work()
            if report.numbering == "Henry" and frame["child_number"] > len(HENRY):
                raise ValidationError(
                    _(
                        "Henry numbering cannot represent all children in this "
                        "preview. Choose another numbering system."
                    )
                )
            map_scans += map_entries
            if map_scans > MAX_DETAILED_DESCENDANT_MAP_SCANS:
                raise ValidationError(
                    _(
                        "Detailed descendant numbering exceeds the preview "
                        "work limit. Reduce the selected generations and "
                        "generate a new preview. No partial preview was produced."
                    )
                )
            child = enter_person(
                child_ref.ref,
                frame["generation"] + 1,
                frame["ancestors"],
            )
            if child is not None:
                stack.append(child)
            continue

        if children is not None:
            frame["children"] = None
        if frame["family_index"] >= len(frame["families"]):
            stack.pop()
            continue

        family_handle = frame["families"][frame["family_index"]]
        frame["family_index"] += 1
        count_work()
        family = database.get_family_from_handle(family_handle)
        if family is None:
            raise ValidationError(
                _("A descendant family is unavailable for this preview.")
            )
        frame["children"] = family.get_child_ref_list()
        frame["child_index"] = 0

    if report.inc_paths:
        for handle in emitted_handles:
            person = database.get_person_from_handle(handle)
            path_handles: set[Any] = {handle}
            while person is not None:
                count_work()
                family_handle = person.get_main_parents_family_handle()
                if not family_handle:
                    break
                family = database.get_family_from_handle(family_handle)
                if family is None:
                    raise ValidationError(
                        _("A parent family is unavailable for this preview.")
                    )
                mother_handle = family.get_mother_handle()
                father_handle = family.get_father_handle()
                parent_handle = None
                if mother_handle in numbered_handles:
                    parent_handle = mother_handle
                elif father_handle in numbered_handles:
                    parent_handle = father_handle
                if parent_handle is None:
                    break
                if parent_handle in path_handles:
                    raise ValidationError(
                        _("An ancestry cycle prevents this report preview.")
                    )
                path_handles.add(parent_handle)
                person = database.get_person_from_handle(parent_handle)
                if person is None:
                    raise ValidationError(
                        _("A parent record is unavailable for this preview.")
                    )

    for handle in emitted_handles:
        person = database.get_person_from_handle(handle)
        if person is None:
            raise ValidationError(_("A report record is unavailable for this preview."))
        count_work()
        family_handles = person.get_family_handle_list()
        count_work(len(family_handles))
        if person.get_main_parents_family_handle():
            count_work(3)
        if report.addimages and person.get_media_list():
            count_work()
        if report.inc_names:
            count_work(len(person.get_alternate_names()))
        if report.inc_events:
            count_work(len(person.get_primary_event_ref_list()))
        if report.inc_addr:
            count_work(len(person.get_address_list()))
        if report.inc_attrs:
            count_work(len(person.get_attribute_list()))
        if report.inc_notes:
            count_work(len(person.get_note_list()))

    if (
        report.inc_mates
        or report.listchildren
        or report.inc_notes
        or report.inc_events
        or report.inc_attrs
    ):
        for handle in emitted_handles:
            person = database.get_person_from_handle(handle)
            if person is None:
                raise ValidationError(
                    _("A report record is unavailable for this preview.")
                )
            for family_handle in person.get_family_handle_list():
                count_work()
                family = database.get_family_from_handle(family_handle)
                if family is None:
                    raise ValidationError(
                        _("A report family is unavailable for this preview.")
                    )
                if report.listchildren:
                    count_work(len(family.get_child_ref_list()))
                if report.inc_events:
                    count_work(len(family.get_event_ref_list()))
                if report.inc_attrs:
                    count_work(len(family.get_attribute_list()))
                if report.inc_notes:
                    count_work(len(family.get_note_list()))
                if report.listchildren:
                    for child_ref in family.get_child_ref_list():
                        child = database.get_person_from_handle(child_ref.ref)
                        if child is None:
                            raise ValidationError(
                                _("A listed child is unavailable for this " "preview.")
                            )
                        if report.list_children_spouses:
                            child_family_handles = child.get_family_handle_list()
                            count_work(len(child_family_handles))
                            for child_family_handle in child_family_handles:
                                child_family = database.get_family_from_handle(
                                    child_family_handle
                                )
                                if child_family is None:
                                    raise ValidationError(
                                        _(
                                            "A listed child's family is "
                                            "unavailable for this preview."
                                        )
                                    )
    if report.inc_sources:
        if not isinstance(report.bibli, Bibliography):
            raise ValidationError(
                _("The report's source list cannot be previewed safely.")
            )


def validate_detailed_ancestor_preview(report: Any) -> None:
    """Bound detailed ancestral traversal and selected report expansions."""
    maximum = report.max_generations
    if type(maximum) is not int or not 1 <= maximum <= 100:
        raise ValidationError(
            _("The selected generation limit is not supported for preview.")
        )
    if report.center_person is None:
        raise ValidationError(_("The selected center person is unavailable."))
    if report.inc_sources and config.get("preferences.cite-plugin") != "cite-legacy":
        raise ValidationError(
            _(
                "The selected citation formatter has no detached preview adapter. "
                "Choose the Legacy citation formatter to preview this report."
            )
        )

    database = report._db
    cutoff = 1 << maximum
    work = 0
    map_work = 0
    map_by_index: dict[int, Any] = {}

    def count_work(amount: int = 1) -> None:
        nonlocal work
        work += amount
        if work > MAX_DETAILED_ANCESTRAL_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "The selected ancestry and report details exceed the "
                    "preview limit. Reduce generations or included details and "
                    "generate a new preview. No partial preview was produced."
                )
            )

    def count_map_work(amount: int) -> None:
        nonlocal map_work
        map_work += amount
        if map_work > MAX_DETAILED_ANCESTRAL_MAP_SCANS:
            raise ValidationError(
                _(
                    "Detailed ancestral numbering exceeds the preview work "
                    "limit. Reduce generations or included details and generate "
                    "a new preview. No partial preview was produced."
                )
            )

    def count_iterable(items: Any) -> None:
        for _item in items:
            count_work()

    def validate_event_participants(event_ref: Any) -> None:
        """Bound the backlink and reference scans used for secondary events."""
        role = event_ref.get_role()
        if role in (EventRoleType.PRIMARY, EventRoleType.FAMILY):
            return

        people: set[Any] = set()
        families: set[Any] = set()
        for object_type, handle in database.find_backlink_handles(
            event_ref.ref, include_classes=["Person", "Family"]
        ):
            count_work()
            if object_type == "Person":
                people.add(handle)
            elif object_type == "Family":
                families.add(handle)

        participant_found = False
        for handle in people:
            count_work()
            person = database.get_person_from_handle(handle)
            if person is None:
                continue
            for reference in person.get_event_ref_list():
                count_work()
                if reference.ref == event_ref.ref and reference.get_role().is_primary():
                    if participant_found:
                        return
                    participant_found = True
                    break

        for handle in families:
            count_work()
            family = database.get_family_from_handle(handle)
            if family is None:
                continue
            for reference in family.get_event_ref_list():
                count_work()
                if reference.ref == event_ref.ref and reference.get_role().is_family():
                    if participant_found:
                        return
                    participant_found = True
                    count_work(2)
                    break

    def validate_event(event_ref: Any) -> None:
        count_work()
        event = database.get_event_from_handle(event_ref.ref)
        if event is None:
            raise ValidationError(_("An event is unavailable for this report preview."))
        if report.inc_sources:
            count_work(len(event.get_citation_list()))
        if report.inc_attrs:
            count_work(
                len(event.get_attribute_list()) + len(event_ref.get_attribute_list())
            )
        if report.includenotes:
            count_work(len(event.get_note_list()) + len(event_ref.get_note_list()))
        validate_event_participants(event_ref)

    stack: list[tuple[PersonHandle | None, int, frozenset[PersonHandle]]] = [
        (report.center_person.get_handle(), 1, frozenset())
    ]
    while stack:
        handle, index, ancestors = stack.pop()
        if not handle or index >= cutoff:
            continue
        count_work()
        if handle in ancestors:
            raise ValidationError(_("An ancestry cycle prevents this report preview."))
        person = database.get_person_from_handle(handle)
        if person is None:
            raise ValidationError(
                _("An ancestor is unavailable for this report preview.")
            )
        map_by_index[index] = handle
        family_handle = person.get_main_parents_family_handle()
        if family_handle:
            count_work()
            family = database.get_family_from_handle(family_handle)
            if family is None:
                raise ValidationError(
                    _("A parent family is unavailable for this preview.")
                )
            father_handle = family.get_father_handle()
            mother_handle = family.get_mother_handle()
            count_work(2)
            path = ancestors | {handle}
            stack.append((mother_handle, index * 2 + 1, path))
            stack.append((father_handle, index * 2, path))

    keys = sorted(map_by_index)
    handles = [map_by_index[key] for key in keys]
    handle_set = set(handles)
    if report.dupperson:
        for position in range(len(keys)):
            count_map_work(position)

    def validate_person_events(person: Any) -> None:
        if report.inc_events:
            birth_ref = person.get_birth_ref()
            death_ref = person.get_death_ref()
            for event_ref in person.get_primary_event_ref_list():
                if event_ref not in (birth_ref, death_ref):
                    validate_event(event_ref)
        if report.other_events:
            for event_ref in person.get_event_ref_list():
                role = event_ref.get_role()
                if role not in (EventRoleType.PRIMARY, EventRoleType.FAMILY):
                    validate_event(event_ref)

    seen: set[Any] = set()
    for index, handle in zip(keys, handles):
        count_work()
        person = database.get_person_from_handle(handle)
        if person is None:
            raise ValidationError(
                _("An ancestor is unavailable for this report preview.")
            )
        duplicate = handle in seen
        seen.add(handle)

        if report.addimages and person.get_media_list():
            count_work()
        if report.inc_sources:
            count_work(len(person.get_citation_list()))
        if duplicate and report.dupperson:
            continue

        if report.includenotes:
            count_work(len(person.get_note_list()))
        if report.inc_names:
            count_work(len(person.get_alternate_names()))
        if report.inc_addr:
            count_work(len(person.get_address_list()))
        if report.inc_attrs:
            count_work(len(person.get_attribute_list()))
        validate_person_events(person)

        parent_family_handle = person.get_main_parents_family_handle()
        if parent_family_handle:
            count_work()
            parent_family = database.get_family_from_handle(parent_family_handle)
            if parent_family is None:
                raise ValidationError(
                    _("A parent family is unavailable for this preview.")
                )
            count_work(2)

        family_handles = person.get_family_handle_list()
        if index == 1 or index % 2 == 0:
            count_work(len(family_handles))
        if index == 1:
            for family_handle in family_handles:
                family = database.get_family_from_handle(family_handle)
                if family is None:
                    raise ValidationError(
                        _("A spouse family is unavailable for this preview.")
                    )
                count_work()
                for spouse_handle in (
                    family.get_mother_handle(),
                    family.get_father_handle(),
                ):
                    if spouse_handle:
                        spouse = database.get_person_from_handle(spouse_handle)
                        if spouse is None:
                            continue
                        count_iterable(spouse.get_primary_event_ref_list())

        if report.listchildren or report.inc_events:
            for family_handle in family_handles:
                count_work()
                family = database.get_family_from_handle(family_handle)
                if family is None:
                    raise ValidationError(
                        _("A spouse family is unavailable for this preview.")
                    )
                mother_handle = family.get_mother_handle()
                if mother_handle is not None:
                    count_map_work(len(handles))
                    if (
                        mother_handle in handle_set
                        and person.get_gender() != Person.FEMALE
                    ):
                        continue
                if report.listchildren:
                    for child_ref in family.get_child_ref_list():
                        count_work()
                        child = database.get_person_from_handle(child_ref.ref)
                        if child is None:
                            raise ValidationError(
                                _("A listed child is unavailable for this preview.")
                            )
                        if report.inc_sources:
                            count_work(len(child.get_citation_list()))
                        if report.list_children_spouses:
                            child_family_handles = child.get_family_handle_list()
                            count_work(len(child_family_handles))
                            for child_family_handle in child_family_handles:
                                if (
                                    database.get_family_from_handle(child_family_handle)
                                    is None
                                ):
                                    raise ValidationError(
                                        _(
                                            "A listed child's family is "
                                            "unavailable for this preview."
                                        )
                                    )
                if report.inc_events:
                    for event_ref in family.get_event_ref_list():
                        validate_event(event_ref)

    if report.inc_sources and not isinstance(report.bibli, Bibliography):
        raise ValidationError(_("The report's source list cannot be previewed safely."))


def validate_kinship_preview(report: Any) -> None:
    """Bound native kinship traversal while preserving its directional paths."""
    if (
        type(report.max_descend) is not int
        or not 1 <= report.max_descend <= 50
        or type(report.max_ascend) is not int
        or not 1 <= report.max_ascend <= 50
    ):
        raise ValidationError(
            _("The selected generation limits are not supported for preview.")
        )

    database = report.database
    work = 0
    comparisons = 0
    kinship_map: dict[int, dict[int, list[Any]]] = {}
    spouse_map: dict[int, dict[int, list[Any]]] = {}

    def count_work(amount: int = 1) -> None:
        nonlocal work
        work += amount
        if work > MAX_KINSHIP_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "The kinship expansion exceeds the preview limit. Reduce "
                    "the generation limits and generate a new preview. No "
                    "partial preview was produced."
                )
            )

    def count_comparisons(amount: int) -> None:
        nonlocal comparisons
        comparisons += amount
        if comparisons > MAX_KINSHIP_PREVIEW_COMPARISONS:
            raise ValidationError(
                _(
                    "Kinship grouping exceeds the preview work limit. Reduce "
                    "the generation limits and generate a new preview. No "
                    "partial preview was produced."
                )
            )

    def get_person(handle: Any) -> Any:
        count_work()
        person = database.get_person_from_handle(handle)
        if person is None:
            raise ValidationError(
                _("A person is unavailable for this kinship preview.")
            )
        return person

    def get_family(handle: Any) -> Any:
        count_work()
        family = database.get_family_from_handle(handle)
        if family is None:
            raise ValidationError(
                _("A family is unavailable for this kinship preview.")
            )
        return family

    def add_to_map(
        target: dict[int, dict[int, list[Any]]],
        person_handle: Any,
        generations_up: int,
        generations_down: int,
    ) -> None:
        groups = target.setdefault(generations_up, {})
        handles = groups.setdefault(generations_down, [])
        count_comparisons(len(handles))
        if person_handle not in handles:
            handles.append(person_handle)

    def spouse_handles(person_handle: Any) -> list[Any]:
        person = get_person(person_handle)
        spouses: list[Any] = []
        for family_handle in person.get_family_handle_list():
            family = get_family(family_handle)
            father_handle = family.get_father_handle()
            mother_handle = family.get_mother_handle()
            spouse_handle = None
            if mother_handle and father_handle == person_handle:
                spouse_handle = mother_handle
            elif father_handle and mother_handle == person_handle:
                spouse_handle = father_handle
            if spouse_handle:
                count_comparisons(len(spouses))
                if spouse_handle not in spouses:
                    spouses.append(spouse_handle)
        return spouses

    def child_handles(person_handle: Any) -> list[Any]:
        person = get_person(person_handle)
        children: list[Any] = []
        for family_handle in person.get_family_handle_list():
            family = get_family(family_handle)
            for child_ref in family.get_child_ref_list():
                count_work()
                children.append(child_ref.get_reference_handle())
        return children

    def parent_handles(person_handle: Any) -> list[Any]:
        person = get_person(person_handle)
        family_handle = person.get_main_parents_family_handle()
        if not family_handle:
            return []
        family = get_family(family_handle)
        parents: list[Any] = []
        father_handle = family.get_father_handle()
        mother_handle = family.get_mother_handle()
        if father_handle:
            parents.append(father_handle)
        if mother_handle:
            parents.append(mother_handle)
        return parents

    def traverse_down(
        person_handle: Any,
        generations_up: int,
        generations_down: int,
        skip_handle: Any,
        path: frozenset[Any],
    ) -> None:
        if person_handle in path:
            raise ValidationError(
                _("A descendant cycle prevents this kinship preview.")
            )
        children = child_handles(person_handle)
        descendant_path = path | {person_handle}
        for child_handle in children:
            count_work()
            if child_handle == skip_handle:
                continue
            if child_handle in descendant_path:
                raise ValidationError(
                    _("A descendant cycle prevents this kinship preview.")
                )
            add_to_map(kinship_map, child_handle, generations_up, generations_down)
            if report.inc_spouses:
                for spouse_handle in spouse_handles(child_handle):
                    add_to_map(
                        spouse_map, spouse_handle, generations_up, generations_down
                    )
            if generations_down < report.max_descend:
                traverse_down(
                    child_handle,
                    generations_up,
                    generations_down + 1,
                    None,
                    descendant_path,
                )

    def traverse_up(
        person_handle: Any,
        generations_up: int,
        path: frozenset[Any],
    ) -> None:
        if person_handle in path:
            raise ValidationError(_("An ancestry cycle prevents this kinship preview."))
        ancestry_path = path | {person_handle}
        for parent_handle in parent_handles(person_handle):
            count_work()
            if parent_handle in ancestry_path:
                raise ValidationError(
                    _("An ancestry cycle prevents this kinship preview.")
                )
            add_to_map(kinship_map, parent_handle, generations_up, 0)
            traverse_down(
                parent_handle,
                generations_up,
                1,
                person_handle,
                frozenset(),
            )
            if generations_up < report.max_ascend:
                traverse_up(
                    parent_handle,
                    generations_up + 1,
                    ancestry_path,
                )

    root = report.person.get_handle()
    if report.inc_spouses:
        for spouse_handle in spouse_handles(root):
            add_to_map(spouse_map, spouse_handle, 0, 1)
    traverse_down(root, 0, 1, None, frozenset())
    traverse_up(root, 1, frozenset())

    def count_rendered_people(handles: list[Any]) -> None:
        for handle in handles:
            person = get_person(handle)
            # Birth/death fallback lookup can scan the primary-event iterator
            # independently for each date.
            count_work(2)
            for _ in range(2):
                for _event_ref in person.get_primary_event_ref_list():
                    count_work()

    if report.inc_spouses and spouse_map.get(0, {}).get(1):
        count_rendered_people(spouse_map[0][1])
    for generations_up, groups in kinship_map.items():
        for generations_down, handles in groups.items():
            near_generation = min(generations_up, generations_down)
            generation_difference = abs(generations_up - generations_down)
            if (
                near_generation == 1
                and generation_difference > 0
                and not report.inc_aunts
            ):
                continue
            if near_generation > 1 and not report.inc_cousins:
                continue
            count_rendered_people(handles)
            if (
                report.inc_spouses
                and generations_up in spouse_map
                and generations_down in spouse_map[generations_up]
            ):
                count_rendered_people(spouse_map[generations_up][generations_down])


def validate_place_preview(report: Any) -> None:
    """Bound both Place Report centre modes before recording page commands."""
    database = report._db
    work = 0

    def count_work(amount: int = 1) -> None:
        nonlocal work
        work += amount
        if work > MAX_PLACE_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "The selected places and linked records exceed the preview "
                    "limit. Narrow the selection and generate a new preview; "
                    "no partial preview was produced."
                )
            )

    def backlinks(handle: Any, include_classes: list[str] | None = None) -> list:
        result = []
        for backlink in database.find_backlink_handles(handle, include_classes):
            count_work()
            result.append(backlink)
        return result

    count_work(len(report.place_handles))
    for place_handle in report.place_handles:
        count_work()
        place = database.get_place_from_handle(place_handle)
        if place is None:
            raise ValidationError(
                _("A selected place is unavailable for this preview.")
            )
        count_work(len(place.get_all_names()))
        for place_name in place.get_all_names():
            count_work(len(place_name.get_value()))
        event_handles = [
            event_handle
            for _object_type, event_handle in backlinks(place_handle, ["Event"])
        ]
        count_work(len(event_handles))
        event_handles.sort(key=report.sort.by_date_key)

        if report.center == "Event":
            for event_handle in event_handles:
                count_work()
                event = database.get_event_from_handle(event_handle)
                if event is None:
                    continue
                count_work(len(event.get_description()))
                references = backlinks(event_handle)
                if not references:
                    continue
                people = []
                for record_type, record_handle in references:
                    count_work()
                    if record_type == "Person":
                        people.append(record_handle)
                    else:
                        family = database.get_family_from_handle(record_handle)
                        if family is None:
                            continue
                        count_work(2)
                        people.extend(
                            handle
                            for handle in (
                                family.get_father_handle(),
                                family.get_mother_handle(),
                            )
                            if handle
                        )
                unique_people = set(people)
                count_work(len(unique_people))
                for person_handle in unique_people:
                    person = database.get_person_from_handle(person_handle)
                    if person is not None:
                        count_work(len(report._nd.display(person)))
        elif report.center == "Person":
            person_events: dict[str, list[Any]] = {}
            for event_handle in event_handles:
                count_work()
                for record_type, record_handle in backlinks(event_handle):
                    count_work()
                    if record_type == "Person":
                        person = database.get_person_from_handle(record_handle)
                        if person is None:
                            continue
                        name = report._nd.display(person)
                        count_work(len(name))
                        name_entry = "%s (%s)" % (name, person.get_gramps_id())
                    else:
                        family = database.get_family_from_handle(record_handle)
                        if family is None:
                            continue
                        count_work(2)
                        parent_handles = [
                            handle
                            for handle in (
                                family.get_father_handle(),
                                family.get_mother_handle(),
                            )
                            if handle
                        ]
                        parents = [
                            database.get_person_from_handle(handle)
                            for handle in parent_handles
                        ]
                        count_work(len(parents))
                        if len(parents) == 2:
                            father, mother = parents
                            father_name = report._nd.display(father)
                            mother_name = report._nd.display(mother)
                            count_work(len(father_name) + len(mother_name))
                            name_entry = report._(
                                "%(father)s (%(father_id)s) and "
                                "%(mother)s (%(mother_id)s)"
                            ) % {
                                "father": father_name,
                                "father_id": father.get_gramps_id(),
                                "mother": mother_name,
                                "mother_id": mother.get_gramps_id(),
                            }
                        elif parents:
                            parent = parents[0]
                            name = report._nd.display(parent)
                            count_work(len(name))
                            name_entry = "%s (%s)" % (
                                name,
                                parent.get_gramps_id(),
                            )
                        else:
                            continue
                    person_events.setdefault(name_entry, []).append(event_handle)

            count_work(len(person_events))
            for event_list in person_events.values():
                count_work(len(event_list))
                event_list.sort(key=report.sort.by_date_key)
                for event_handle in event_list:
                    count_work()
                    event = database.get_event_from_handle(event_handle)
                    if event is not None:
                        count_work(len(event.get_description()))


def supported_renderer(renderer: type) -> bool:
    """Recognise native plugin-loader aliases without accepting replacements."""
    module = sys.modules.get(renderer.__module__)
    expected = (Path(gramps.__file__).parent / "plugins/docgen/cairodoc.py").resolve()
    try:
        return bool(
            renderer.__name__ in ("PdfDoc", "PsDoc")
            and module is not None
            and Path(inspect.getfile(renderer)).resolve() == expected
            and getattr(module, renderer.__name__, None) is renderer
        )
    except (TypeError, OSError):
        return False


def supported_report(dialog: Any, report_class: type) -> bool:
    """Verify the reviewed native implementation, including its options class."""
    adapter = PREVIEW_REPORTS.get(dialog.raw_name)
    if adapter is None:
        return False
    relative, report_name, options_name = adapter
    module = sys.modules.get(report_class.__module__)
    expected = (Path(gramps.__file__).parent / "plugins" / relative).resolve()
    try:
        return bool(
            module is not None
            and Path(inspect.getfile(report_class)).resolve() == expected
            and getattr(module, report_name, None) is report_class
            and getattr(module, options_name, None) is type(dialog.options)
        )
    except (TypeError, OSError):
        return False


# -------------------------------------------------------------------------
# PreviewDocument
# -------------------------------------------------------------------------
class PreviewDocument(CairoDocgen):
    """Record native report commands without opening an output file."""

    def __init__(self, styles: Any, paper_style: PaperStyle) -> None:
        """Give each document its own reusable font-layout context."""
        super().__init__(styles, paper_style)
        self._preview_layout: Pango.Layout | None = None

    def run(self) -> None:
        """Defer pagination until the report has finished recording commands."""

    def create_cairo_surface(self, *args: Any) -> None:
        """Reject physical output even if an extension calls this method."""
        raise ValidationError(_("A report preview cannot write an output document."))

    def layout(self) -> Pango.Layout:
        """Match the PDF/PostScript renderer's unhinted 72-DPI layout."""
        if self._preview_layout is not None:
            return self._preview_layout
        fontmap = PangoCairo.font_map_new()
        fontmap.set_resolution(DPI)
        context = fontmap.create_context()
        context.set_round_glyph_positions(False)
        options = cairo.FontOptions()
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        PangoCairo.context_set_resolution(context, DPI)
        PangoCairo.context_set_font_options(context, options)
        self._preview_layout = Pango.Layout(context)
        return self._preview_layout

    def dimensions(self) -> tuple[float, float]:
        """Return the native printable area in points."""
        return (
            round(self.paper.get_usable_width() * DPI / 2.54),
            round(self.paper.get_usable_height() * DPI / 2.54),
        )

    def page_count(self) -> int:
        """Return the completed page count."""
        return len(self._pages)


# -------------------------------------------------------------------------
# PreviewUser
# -------------------------------------------------------------------------
class PreviewUser(User):
    """Avoid nested event loops while a report reads the captured database."""

    def begin_progress(self, title: str, message: str, steps: int) -> None:
        """Keep the preview's existing progress message instead of a modal."""

    def step_progress(self) -> None:
        """Do not dispatch tree switches in a synchronous report method."""

    def end_progress(self) -> None:
        """No separate progress window needs closing."""

    def warn(self, title: str, warning: str = "") -> None:
        """Make a report warning visible as a failed preview."""
        raise ValidationError(title + "\n" + warning)


def prepare_preview_report(report: Any, ident: str, options: Any) -> None:
    """Retain the existing report-specific resource safeguards for detached previews."""
    validate_ancestor_preview(report, ident, options)
    preparations = {
        "family_group": validate_family_group_preview,
        "descend_report": validate_descendant_preview,
        "det_descendant_report": validate_detailed_descendant_preview,
        "det_ancestor_report": validate_detailed_ancestor_preview,
        "kinship_report": validate_kinship_preview,
        "place_report": validate_place_preview,
        "summary": validate_summary_preview,
        "notelinkreport": validate_note_link_preview,
        "tag_report": validate_tag_preview,
    }
    prepare = preparations.get(ident)
    if prepare is not None:
        prepare(report)


def record_preview(dialog: Any, report_class: type) -> tuple[PreviewDocument, dict]:
    """Generate detached report commands with no destination/default changes."""
    snapshot = capture_report(dialog)
    if not supported_report(dialog, report_class):
        raise ValidationError(_("This report needs its own preview adapter."))
    plugin = dialog.format_menu.get_active_plugin()
    if not supported_renderer(plugin.get_basedoc()):
        raise ValidationError(_("This format needs its own preview adapter."))
    if snapshot["document_options"]:
        raise ValidationError(_("These document options need a preview adapter."))
    _metric, name, orientation, dimensions = snapshot["paper"]
    width, height, left, right, top, bottom = dimensions
    paper = PaperStyle(
        PaperSize(name, height, width), orientation, left, right, top, bottom
    )
    if paper.get_usable_width() <= 0 or paper.get_usable_height() <= 0:
        raise ValidationError(_("The margins leave no printable area."))
    database = CacheProxyDb(dialog.db)
    with preserve_date_displayers(), report_callback_errors() as errors:
        options = type(dialog.options)(dialog.raw_name, database)
        options.is_preview = True
        options.handler = OptionHandler(options.name, options.options_dict)
        for option_name, item in snapshot["options"].items():
            option = options.menu.get_option_by_name(option_name)
            if option is None:
                raise ValidationError(_("The report's option schema has changed."))
            option.set_value(deepcopy(item["value"]))
        if errors or menu_snapshot(options, database) != snapshot["options"]:
            raise ValidationError(_("The report options could not be copied safely."))
        options.parse_user_options()
        style_name, style = dialog.style_menu.get_value()
        options.handler.set_default_stylesheet_name(style_name)
        options.handler.set_format_name(plugin.get_extension())
        options.handler.set_paper_metric(_metric)
        options.handler.set_paper_name(name)
        options.handler.set_orientation(orientation)
        options.handler.set_custom_paper_size([width, height])
        options.handler.set_margins([left, right, top, bottom])
        document = PreviewDocument(deepcopy(style), paper)
        document.EXT = plugin.get_extension()
        options.set_document(document)

        with TemporaryDirectory(prefix="gramps-report-preview-") as directory:
            options.set_output(str(Path(directory) / ("preview." + document.EXT)))
            if dialog.raw_name in ("kinship_report", "birthday_report"):
                require_supported_relationship_calculator(options)
            with preserve_relationship_calculator(dialog.raw_name):
                report = report_class(database, options, PreviewUser())
                prepare_preview_report(report, dialog.raw_name, options)
                document.init()
                report.begin_report()
                report.write_report()
                report.end_report()
        if errors or capture_report(dialog) != snapshot:
            raise ValidationError(
                _("The report changed while its preview was created.")
            )
    return document, snapshot


# -------------------------------------------------------------------------
# ReportPreview
# -------------------------------------------------------------------------
class ReportPreview(Gtk.Box):
    """Keep original report options beside an explicit, discardable page view."""

    def __init__(self, dialog: Any, report_class: type | None) -> None:
        """Build controls without generating a report or changing any options."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dialog = dialog
        self.report_class = report_class
        self.document: PreviewDocument | None = None
        self.pending: PreviewDocument | None = None
        self.snapshot: dict | None = None
        self.page = 0
        self.job = 0
        self.layout_job = 0
        self.pending_scroll_restore: tuple[float, float] | None = None
        self.closed = False
        self.connections: list[tuple[Any, Any]] = []
        self.set_border_width(12)
        self.get_style_context().add_class("workspace-card")
        heading = Gtk.Label(label=_("Report preview"), xalign=0)
        heading.get_style_context().add_class("workspace-title")
        self.pack_start(heading, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(46)
        self.pack_start(self.status, False, False, 0)
        self.generate = Gtk.Button(label=_("Generate preview"))
        self.generate.connect("clicked", self.cb_generate)
        self.pack_start(self.generate, False, False, 0)
        navigation = Gtk.Box(spacing=6)
        self.previous = Gtk.Button.new_from_icon_name(
            "go-previous-symbolic", Gtk.IconSize.BUTTON
        )
        self.previous.set_tooltip_text(_("Previous page"))
        self.previous.get_accessible().set_name(_("Previous page"))
        self.previous.connect("clicked", self.cb_page, -1)
        self.next = Gtk.Button.new_from_icon_name(
            "go-next-symbolic", Gtk.IconSize.BUTTON
        )
        self.next.set_tooltip_text(_("Next page"))
        self.next.get_accessible().set_name(_("Next page"))
        self.next.connect("clicked", self.cb_page, 1)
        self.counter = Gtk.Label(label=_("No pages"))
        self.zoom = Gtk.ComboBoxText()
        for ident, label in (
            ("page", _("Fit page")),
            ("fit", _("Fit width")),
            ("0.75", "75%"),
            ("1", "100%"),
            ("1.5", "150%"),
        ):
            self.zoom.append(ident, label)
        self.zoom.set_active_id("page")
        self.zoom.get_accessible().set_name(_("Preview zoom"))
        self.zoom.connect("changed", self.cb_zoom)
        for widget in (self.previous, self.counter, self.next, self.zoom):
            navigation.pack_start(widget, widget is self.counter, True, 0)
        self.pack_start(navigation, False, False, 0)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_overlay_scrolling(False)
        self.scroller.set_min_content_height(220)
        self.drawing = Gtk.DrawingArea()
        self.drawing.set_halign(Gtk.Align.CENTER)
        self.drawing.set_valign(Gtk.Align.START)
        self.drawing.get_accessible().set_name(_("Report page preview"))
        self.drawing.connect("draw", self.cb_draw)
        self.drawing.connect("size-allocate", self.cb_drawing_allocate)
        self.scroller.add(self.drawing)
        self.scroller.connect("size-allocate", self.cb_viewport_allocate)
        self.pack_start(self.scroller, True, True, 0)
        self.connect("destroy", self.cb_destroy)
        for owner, signals in ((dialog.dbstate, ("database-changed", "no-database")),):
            for signal in signals:
                self.connections.append((owner, owner.connect(signal, self.cb_changed)))
        database_signals = {
            name
            for cls in type(dialog.db).__mro__
            for name in getattr(cls, "__signals__", {})
        }
        for signal in database_signals:
            if signal.endswith(("-add", "-update", "-delete", "-rebuild", "-changed")):
                self.connections.append(
                    (dialog.db, dialog.db.connect(signal, self.cb_changed))
                )
        menu = getattr(dialog.options, "menu", None)
        if menu is not None:
            for name in menu.get_all_option_names():
                option = menu.get_option_by_name(name)
                self.connections.append(
                    (option, option.connect("value-changed", self.cb_changed))
                )
        self.watch_widgets(dialog.notebook)
        self.watch_widgets(dialog.grid)
        self.cb_changed()

    def watch_widgets(self, widget: Gtk.Widget) -> None:
        """Observe existing controls without replacing their native handlers."""
        if isinstance(widget, (Gtk.Entry, Gtk.ComboBox)):
            widget.connect("changed", self.cb_changed)
        elif isinstance(widget, Gtk.ToggleButton):
            widget.connect("toggled", self.cb_changed)
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                self.watch_widgets(child)

    def supported(self) -> bool:
        """Use only the exact renderer whose page model is shared here."""
        combo = self.dialog.format_menu
        return bool(
            self.report_class is not None
            and hasattr(combo, "get_active_plugin")
            and supported_renderer(combo.get_active_plugin().get_basedoc())
            and supported_report(self.dialog, self.report_class)
            and self.tree_available()
        )

    def tree_available(self) -> bool:
        """Require the report's original family tree to remain open and current."""
        return self.dialog.dbstate.db is self.dialog.db and self.dialog.db.is_open()

    def record_document(self) -> tuple[PreviewDocument, dict[str, Any]]:
        """Record this pane's detached report using the supported native adapter."""
        if self.report_class is None:
            raise ValidationError(_("Select a supported report before previewing."))
        return record_preview(self.dialog, self.report_class)

    def capture_snapshot(self) -> dict[str, Any]:
        """Identify the complete live options that belong to this page preview."""
        return capture_report(self.dialog)

    def cb_changed(self, *args: Any) -> None:
        """Discard pages immediately when data, options or ownership change."""
        if self.closed:
            return
        had_preview = self.document is not None or self.pending is not None
        self.cancel_job()
        self.document = None
        self.snapshot = None
        self.generate.set_sensitive(self.supported())
        self.generate.set_label(_("Generate preview"))
        if not self.tree_available():
            status = _(
                "The family tree changed or closed. Open the intended tree "
                "and reopen the report to preview it."
            )
        elif not self.supported():
            status = _(
                "Preview is unavailable for this report or format. Original "
                "report options and output remain available."
            )
        elif had_preview:
            status = _("Options or tree data changed. Generate a new preview.")
        else:
            status = _(
                "Generate pages here without saving a document "
                "or changing report defaults."
            )
        self.status.set_text(status)
        self.update_page()

    def cancel_job(self) -> None:
        """Release only this pane's pending idle work and recorded document."""
        if self.job:
            GLib.source_remove(self.job)
            self.job = 0
        self.pending = None

    def cb_generate(self, _button: Gtk.Button) -> None:
        """Queue explicit generation so the busy message can be painted first."""
        if self.job:
            self.cb_changed()
            self.status.set_text(_("Preview cancelled. No document has been saved."))
            return
        if not self.supported():
            return
        self.document = None
        self.generate.set_sensitive(False)
        self.status.set_text(
            _("Building preview. Report calculation may take a while.")
        )
        self.update_page()
        self.job = GLib.idle_add(self.cb_record)

    def cb_record(self) -> bool:
        """Record the normal report lifecycle using detached options."""
        self.job = 0
        if self.closed:
            return False
        try:
            self.pending, self.snapshot = self.record_document()
            self.status.set_text(_("Paginating preview…"))
            self.generate.set_label(_("Cancel preview"))
            self.generate.set_sensitive(True)
            self.job = GLib.idle_add(self.cb_paginate)
        except Exception as error:
            self.fail(error)
        return False

    def cb_paginate(self) -> bool:
        """Paginate one body element per idle turn and retain native index logic."""
        self.job = 0
        if self.closed or self.pending is None:
            return False
        try:
            if not self.supported():
                self.cb_changed()
                return False
            document = self.pending
            layout = document.layout()
            width, height = document.dimensions()
            if not document.paginate(layout, width, height, DPI, DPI):
                self.job = GLib.idle_add(self.cb_paginate)
                return False
            document.prepare_pages(layout, width, height, body_paginated=True)
            if self.capture_snapshot() != self.snapshot:
                self.cb_changed()
                return False
            self.document, self.pending = document, None
            self.page = 0
            self.status.set_text(_("Preview ready. No document has been saved."))
            self.generate.set_sensitive(True)
            self.generate.set_label(_("Generate preview"))
            self.update_page()
        except Exception as error:
            self.fail(error)
        return False

    def fail(self, error: Exception) -> None:
        """Leave all native controls editable when preview generation fails."""
        self.cancel_job()
        self.document = None
        self.status.set_text(_("Preview could not be created: %s") % str(error))
        self.generate.set_sensitive(self.supported())
        self.generate.set_label(_("Generate preview"))
        self.update_page()
        LOG.debug("Report preview failed", exc_info=True)

    def cb_page(self, _button: Gtk.Button, delta: int) -> None:
        """Move through already generated pages without regenerating output."""
        if self.document:
            page = max(0, min(self.document.page_count() - 1, self.page + delta))
            if page != self.page:
                self.page = page
                horizontal = self.scroller.get_hadjustment()
                vertical = self.scroller.get_vadjustment()
                horizontal.set_value(horizontal.get_lower())
                vertical.set_value(vertical.get_lower())
                self.update_page()

    def scale(self) -> float:
        """Fit a page to the pane or use the selected explicit zoom."""
        if not self.document:
            return 1.0
        selected = self.zoom.get_active_id()
        if selected not in ("fit", "page"):
            return float(selected or "1")
        width = self.document.paper.get_size().get_width() * DPI / 2.54
        scale = (self.scroller.get_allocated_width() - 36) / width
        if selected == "page":
            height = self.document.paper.get_size().get_height() * DPI / 2.54
            scale = min(scale, (self.scroller.get_allocated_height() - 36) / height)
        return max(0.1, scale)

    def cb_zoom(self, *args: Any) -> None:
        """Resize the page surface without changing report paper or margins."""
        self.pending_scroll_restore = None
        if self.document:
            paper = self.document.paper.get_size()
            self.drawing.set_size_request(
                int(paper.get_width() * DPI / 2.54 * self.scale()) + 24,
                int(paper.get_height() * DPI / 2.54 * self.scale()) + 24,
            )
        else:
            self.drawing.set_size_request(1, 1)
        if self.zoom.get_active_id() in ("page", "fit"):
            self.scroller.get_hadjustment().set_value(0)
            self.scroller.get_vadjustment().set_value(0)
        self.drawing.queue_draw()

    def cb_viewport_allocate(self, *args: Any) -> None:
        """Defer size requests until GTK has finished allocating the viewport."""
        if not self.closed and not self.layout_job:
            self.layout_job = GLib.idle_add(self.cb_resize_page)

    def cb_resize_page(self) -> bool:
        """Resize passively while retaining the reader's current position."""
        self.layout_job = 0
        if not self.closed:
            horizontal = self.scroller.get_hadjustment()
            vertical = self.scroller.get_vadjustment()
            self.pending_scroll_restore = (
                horizontal.get_value(),
                vertical.get_value(),
            )
            if self.document:
                paper = self.document.paper.get_size()
                scale = self.scale()
                self.drawing.set_size_request(
                    int(paper.get_width() * DPI / 2.54 * scale) + 24,
                    int(paper.get_height() * DPI / 2.54 * scale) + 24,
                )
            else:
                self.drawing.set_size_request(1, 1)
            self.drawing.queue_draw()
        return False

    def cb_drawing_allocate(self, _drawing: Gtk.Widget, _allocation: Any) -> None:
        """Restore a clamped scroll position after passive page reallocation."""
        if self.pending_scroll_restore is None:
            return
        horizontal_value, vertical_value = self.pending_scroll_restore
        self.pending_scroll_restore = None
        for adjustment, value in (
            (self.scroller.get_hadjustment(), horizontal_value),
            (self.scroller.get_vadjustment(), vertical_value),
        ):
            maximum = max(
                adjustment.get_lower(),
                adjustment.get_upper() - adjustment.get_page_size(),
            )
            adjustment.set_value(min(max(value, adjustment.get_lower()), maximum))

    def update_page(self) -> None:
        """Keep the page count, navigation and drawing in agreement."""
        count = self.document.page_count() if self.document else 0
        self.counter.set_text(
            _("Page %(page)d of %(count)d") % {"page": self.page + 1, "count": count}
            if count
            else _("No pages")
        )
        self.previous.set_sensitive(count > 0 and self.page > 0)
        self.next.set_sensitive(self.page + 1 < count)
        self.cb_zoom()

    def cb_draw(self, _widget: Gtk.Widget, context: cairo.Context) -> bool:
        """Paint native page commands with the same margins as final output."""
        if not self.document:
            return False
        document = self.document
        paper = document.paper
        context.save()
        try:
            context.translate(12, 12)
            context.scale(self.scale(), self.scale())
            context.set_source_rgb(1, 1, 1)
            context.rectangle(
                0,
                0,
                paper.get_size().get_width() * DPI / 2.54,
                paper.get_size().get_height() * DPI / 2.54,
            )
            context.fill()
            context.set_source_rgb(0, 0, 0)
            context.translate(
                paper.get_left_margin() * DPI / 2.54,
                paper.get_top_margin() * DPI / 2.54,
            )
            width, height = document.dimensions()
            document.draw_page(
                self.page, context, document.layout(), width, height, DPI, DPI
            )
        except Exception as error:
            self.fail(error)
        finally:
            context.restore()
        return False

    def cb_destroy(self, *args: Any) -> None:
        """Prevent queued work or observers from outliving the report dialog."""
        self.closed = True
        if self.layout_job:
            GLib.source_remove(self.layout_job)
            self.layout_job = 0
        self.cancel_job()
        self.document = None
        for owner, connection in self.connections:
            owner.disconnect(connection)
        self.connections.clear()


def attach_preview(
    dialog: Any, report_class: type | None, pane: ReportPreview | None = None
) -> ReportPreview:
    """Reparent original option widgets without changing add-on constructors."""
    if pane is None:
        pane = ReportPreview(dialog, report_class)
    options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    for widget in (dialog.notebook, dialog.grid):
        widget.get_parent().remove(widget)
        options.pack_start(widget, widget is dialog.notebook, True, 0)
    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroller.set_overlay_scrolling(False)
    scroller.add(options)
    split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
    split.pack1(scroller, True, False)
    split.pack2(pane, True, False)
    split.set_position(730)
    orientation_job = {"source": 0}

    def cb_reorient(orientation: Gtk.Orientation) -> bool:
        """Change layout outside size allocation so GTK performs a new layout."""
        orientation_job["source"] = 0
        split.set_orientation(orientation)
        split.set_position(360 if orientation == Gtk.Orientation.VERTICAL else 730)
        dialog.window.queue_resize()
        return False

    def cb_destroy(_widget: Gtk.Widget) -> None:
        """Discard any pending responsive-layout callback on close."""
        if orientation_job["source"]:
            GLib.source_remove(orientation_job["source"])
            orientation_job["source"] = 0

    def cb_allocate(widget: Gtk.Paned, allocation: Any) -> None:
        """Stack the same controls at narrow widths without losing state."""
        orientation = (
            Gtk.Orientation.VERTICAL
            if allocation.width < 1150
            else Gtk.Orientation.HORIZONTAL
        )
        if widget.get_orientation() != orientation and not orientation_job["source"]:
            orientation_job["source"] = GLib.idle_add(cb_reorient, orientation)

    split.connect("size-allocate", cb_allocate)
    split.connect("destroy", cb_destroy)
    dialog.window.vbox.pack_start(split, True, True, 0)
    dialog.window.set_default_size(1140, 820)
    split.show_all()
    return pane
