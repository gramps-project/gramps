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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Consent-based catalogue search and evidence review in Connections."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from typing import TYPE_CHECKING, Any
from weakref import ReferenceType, ref

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Atk", "1.0")
from gi.repository import Atk, Gdk, GLib, GObject, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.dbstate import DbState
from gramps.gen.errors import HandleError, ValidationError, WindowActiveError
from gramps.gen.types import PersonHandle
from gramps.gen.utils.familyecho import EchoPreview, request_view
from gramps.gen.utils.hints import (
    CLAIM_LABELS,
    FAMILY_LABELS,
    GEDCOM_PROVIDERS,
    LABELS,
    HintRecord,
    HintSettings,
    assess_hint,
    order_hints,
    record_names,
    record_relatives,
    vital_dates,
    visible_hint,
)
from gramps.gen.utils.recordsearch import (
    ARCHIVE_EVENTS,
    GEDCOM_PAGE_SIZE,
    KEYED_METHODS,
    PAGE_SIZE,
    ArchiveDirectory,
    ArchiveOptions,
    CatalogueKey,
    FreeBMDIndex,
    GedcomBranch,
    GedcomClues,
    GedcomGroup,
    GedcomIndex,
    GedcomSearch,
    GedcomShortlist,
    PublicationMatches,
    PublicationOptions,
    SearchHit,
    SearchPage,
    SearchQuery,
    TranscriptionBrowse,
    TranscriptionLevel,
    WikiRelatives,
    gallica_unavailable,
    load_participants,
    load_publications,
    search_records,
)
from gramps.gen.utils.research import MAX_COMPARISON, SearchReview
from gramps.gen.utils.services import (
    SERVICES_BY_NAME,
    Service,
    ServiceTask,
    matching_services,
)
from gramps.gui.workspace import cb_workspace_pair, reveal_workspace_target

if TYPE_CHECKING:
    from gramps.gui.displaystate import DisplayState

_ = glocale.translation.gettext
_SearchTask = (
    SearchQuery
    | ArchiveDirectory
    | CatalogueKey
    | TranscriptionBrowse
    | WikiRelatives
    | GedcomSearch
    | GedcomShortlist
    | GedcomIndex
    | PublicationMatches
    | str
    | Path
)
_SearchReply = SearchPage | ArchiveOptions | PublicationOptions | FreeBMDIndex | None
_Directory = ArchiveDirectory | TranscriptionLevel
_DIRECTORY_LABELS: dict[_Directory, tuple[str, str, str]] = {
    ArchiveDirectory.ARCHIVES: (
        _("Load archives"),
        _("Choose archive"),
        _("Any archive"),
    ),
    ArchiveDirectory.SOURCES: (
        _("Load source types"),
        _("Choose source type"),
        _("Any source type"),
    ),
    TranscriptionLevel.ARCHIVES: (
        _("Load transcription archives"),
        _("Choose archive"),
        _("Any archive"),
    ),
    TranscriptionLevel.COLLECTIONS: (
        _("Load collections"),
        _("Choose collection"),
        _("Any collection"),
    ),
    TranscriptionLevel.INVENTORIES: (
        _("Load inventories"),
        _("Choose inventory"),
        _("Any inventory"),
    ),
}
_WORKERS = BoundedSemaphore(3)
_LOCAL_METHODS = ("freebmd", "gedcom")
_GEDCOM_GROUPS = {
    GedcomGroup.NAMES: _("All name matches"),
    GedcomGroup.YEAR: _("Name + year"),
    GedcomGroup.FAMILY: _("Name + relative"),
    GedcomGroup.BOTH: _("Name + year + relative"),
    GedcomGroup.OTHER: _("Different name · year + relative"),
}
_SERVICE_TASKS = {
    ServiceTask.ALL: _("All services"),
    ServiceTask.SEARCH: _("Search online records"),
    ServiceTask.HINTS: _("Review hints or find matches"),
    ServiceTask.PROFILE: _("Find a profile by ID"),
    ServiceTask.ACCOUNT: _("Manage a native account"),
    ServiceTask.NO_KEY: _("Search without a key or token"),
    ServiceTask.KEY: _("Search with an API key or token"),
    ServiceTask.COMPARE: _("Compare a local GEDCOM"),
    ServiceTask.EXCHANGE: _("Compare and prepare GEDCOM files"),
    ServiceTask.INDEX: _("Review a CSV or TSV index"),
    ServiceTask.GEDCOM: _("Prepare a GEDCOM"),
    ServiceTask.XML: _("Prepare Gramps XML"),
    ServiceTask.CONDITIONAL: _("Unconfirmed services"),
}
_SEARCH_ACTIONS = {
    "genealogy_online": _("Compare a publication"),
    "publication_people": _("Search a publication by name"),
    "archives": _("Search names"),
    "archive_births": _("Find birth records"),
    "archive_marriages": _("Find marriage records"),
    "archive_deaths": _("Find death records"),
    "archive_record": _("Look up a record"),
    "match": _("Find matches"),
    "transcriptions": _("Search transcriptions"),
    "transcription_page": _("Read a transcription by ID"),
    "wiki": _("Search by name"),
    "wiki_id": _("Find profile by ID"),
    "geni": _("Find profile by ID"),
    "geni_search": _("Search by name"),
    "ape_names": _("Search names"),
}
_SECTION_ACTIONS = {
    ServiceTask.ACCOUNT: _("Open FamilySearch account"),
    ServiceTask.HINTS: _("Review FamilySearch hints"),
}
_METHODS = {
    "archives": _("Open Archives · name search"),
    "archive_births": _("Open Archives · birth records"),
    "archive_marriages": _("Open Archives · marriage records"),
    "archive_deaths": _("Open Archives · death records"),
    "archive_record": _("Open Archives · participants by record key"),
    "match": _("Open Archives · record matches"),
    "transcriptions": _("Open Archives · transcriptions"),
    "transcription_page": _("Open Archives · transcription by ID"),
    "wiki": _("WikiTree · public profiles"),
    "wiki_id": _("WikiTree · profile by ID"),
    "geni": _("Geni · public profile by ID"),
    "geni_search": _("Geni · public profiles by name"),
    "genealogy_online": _("Genealogy Online · publication comparison"),
    "publication_people": _("Genealogy Online · people by name"),
    "library": _("Library of Congress · catalogue"),
    "dpla": _("DPLA · library collections"),
    "ape_records": _("Archives Portal Europe · records"),
    "ape_names": _("Archives Portal Europe · names"),
    "gallica": _("Gallica · French national library"),
    "discovery": _("UK National Archives · Discovery"),
    "archive": _("Internet Archive · catalogue"),
    "digitalnz": _("DigitalNZ · catalogue"),
    "paperspast": _("DigitalNZ · Papers Past subset"),
    "riksarkivet": _("Riksarkivet · Swedish archives"),
    "finna": _("Finna · Finnish collections"),
    "trove": _("Trove · newspapers and gazettes"),
    "europeana": _("Europeana · collections"),
    "nara": _("US National Archives · catalogue"),
}
_RELATIVES = {
    "Parents": _("Parents"),
    "Siblings": _("Siblings"),
    "Spouses": _("Spouses"),
    "Children": _("Children"),
    "Ancestors": _("Ancestors · up to 4 generations"),
    "Descendants": _("Descendants · up to 2 generations"),
}
_ACCESS_LINKS = {
    "genealogy_online": "https://api.genealogieonline.nl/docs/",
    "publication_people": "https://api.genealogieonline.nl/docs/",
    "geni": "https://www.geni.com/platform/developer/help/api?path=profile",
    "geni_search": "https://www.geni.com/platform/developer/help/api?path=profile%2Fsearch",
    "ape_names": "https://api.archivesportaleurope.net/ApeApi/",
    "ape_records": "https://api.archivesportaleurope.net/ApeApi/",
    "dpla": "https://pro.dp.la/developers/policies",
    "trove": "https://trove.nla.gov.au/about/create-something/using-api",
    "nara": "https://www.archives.gov/research/catalog/help/api",
    "europeana": "https://europeana.atlassian.net/wiki/spaces/EF/pages/2462351393",
}
_DECISIONS = {
    "ignored": _("Ignored"),
    "deferred": _("Deferred"),
    "rejected": _("Rejected"),
    "reopened": _("Reopened"),
    "": _("Not reviewed"),
}


def _label(value: str, heading: bool = False) -> Gtk.Label:
    """Wrap plain text without interpreting provider-supplied markup."""
    label = Gtk.Label(label=value, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(50)
    if heading:
        label.get_style_context().add_class("gramps-person-section")
    return label


def cb_action_added(flow: Gtk.FlowBox, widget: Gtk.Widget) -> None:
    """Keep non-selectable layout wrappers out of the keyboard focus order."""
    row = widget if isinstance(widget, Gtk.FlowBoxChild) else widget.get_parent()
    if isinstance(row, Gtk.FlowBoxChild) and row.get_parent() is flow:
        row.set_can_focus(False)


def _actions() -> Gtk.FlowBox:
    """Allow action rows and comparison columns to stack when space is tight."""
    flow = Gtk.FlowBox()
    flow.set_selection_mode(Gtk.SelectionMode.NONE)
    flow.connect_after("add", cb_action_added)
    flow.set_min_children_per_line(1)
    flow.set_max_children_per_line(3)
    flow.set_row_spacing(6)
    flow.set_column_spacing(10)
    return flow


def wrap_review_action(button: Gtk.Button) -> None:
    """Keep a full text label and usable target at narrow widths and high zoom."""
    button.set_size_request(-1, 44)
    caption = button.get_child()
    if isinstance(caption, Gtk.Label):
        caption.set_line_wrap(True)
        caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        caption.set_justify(Gtk.Justification.CENTER)
        caption.show()


def _button(title: str, callback: Callable[..., None], *args: Any) -> Gtk.Button:
    """Provide a full-size keyboard action."""
    button = Gtk.Button(label=title)
    wrap_review_action(button)
    button.connect("clicked", callback, *args)
    return button


def _check(title: str) -> Gtk.CheckButton:
    """Keep review choices keyboard accessible and legible at high zoom."""
    button = Gtk.CheckButton(label=title)
    button.get_accessible().set_name(title)
    wrap_review_action(button)
    return button


def _link(url: str, title: str) -> Gtk.LinkButton:
    """Share action sizing without changing native link behaviour."""
    link = Gtk.LinkButton.new_with_label(url, title)
    wrap_review_action(link)
    return link


def _combo(title: str) -> Gtk.ComboBoxText:
    """Avoid widening the page to fit the longest provider or result title."""
    combo = Gtk.ComboBoxText()
    combo.get_accessible().set_name(title)
    combo.set_size_request(-1, 44)
    for renderer in combo.get_cells():
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        renderer.set_property("max-width-chars", 36)
    return combo


def _focus_result(target: Gtk.Widget) -> None:
    """Move focus now and reveal the new control after its first layout."""
    target.grab_focus()
    first_frame = True

    def cb_reveal(widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        """Never scroll after a later focus change or a detached result."""
        nonlocal first_frame
        window = widget.get_toplevel()
        focus = window.get_focus() if isinstance(window, Gtk.Window) else None
        if (
            not widget.get_mapped()
            or focus is None
            or not (focus is widget or focus.is_ancestor(widget))
        ):
            return False
        if first_frame:
            first_frame = False
            return True
        reveal_workspace_target(widget, margin=12)
        return False

    target.add_tick_callback(cb_reveal)


def _selected_filter(combo: Gtk.ComboBox | None) -> str:
    """Distinguish an explicit unrestricted choice from a lost selection."""
    if combo is None:
        return ""
    selected = combo.get_active_id()
    if selected is None:
        raise ValidationError(_("Choose a value for each search filter first."))
    return selected


def transcription_reader(hit: SearchHit) -> Gtk.Box:
    """Read and search one page locally without interpreting markup or links."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    heading = _("Page transcription · check against the original")
    box.pack_start(_label(heading, True), False, False, 0)
    if hit.project:
        box.pack_start(
            _label(_("Transcription project: %s") % hit.project), False, False, 0
        )
    view = Gtk.TextView()
    view.set_editable(False)
    view.set_accepts_tab(False)
    view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    view.set_left_margin(10)
    view.set_right_margin(10)
    view.set_top_margin(8)
    view.set_bottom_margin(8)
    view.get_style_context().add_class("gramps-transcription")
    view.get_accessible().set_name(heading)
    buffer = view.get_buffer()
    buffer.set_text(hit.transcript)
    buffer.place_cursor(buffer.get_start_iter())
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_shadow_type(Gtk.ShadowType.IN)
    scroll.set_min_content_height(220)
    scroll.add(view)
    entry = Gtk.SearchEntry()
    entry.set_width_chars(12)
    entry.set_max_length(256)
    entry.set_size_request(-1, 44)
    title = _("Find on this page locally")
    entry.get_accessible().set_name(title)
    caption = _label(title)
    caption.set_mnemonic_widget(entry)
    status = _label("")
    status.get_accessible().set_role(Atk.Role.STATUSBAR)
    reveal = 0

    def cb_reveal() -> bool:
        """Use the final wrapped line geometry once GTK has validated the page."""
        nonlocal reveal
        reveal = 0
        bounds = buffer.get_selection_bounds()
        if view.get_mapped() and bounds:
            match = view.get_iter_location(bounds[0])
            area = view.get_visible_rect()
            if match.y < area.y or match.y + match.height > area.y + area.height:
                adjustment = scroll.get_vadjustment()
                adjustment.set_value(
                    adjustment.get_value()
                    + match.y
                    - area.y
                    - (area.height - match.height) / 2
                )
        return False

    def cb_cancel_reveal(widget: Gtk.Widget) -> None:
        """Do not keep a retired transcript or a previous search alive."""
        nonlocal reveal
        if reveal:
            GLib.source_remove(reveal)
            reveal = 0

    def cb_reset(widget: Gtk.SearchEntry) -> None:
        """Start each new literal search at the beginning of the page."""
        cb_cancel_reveal(widget)
        buffer.place_cursor(buffer.get_start_iter())
        status.set_text("")

    def cb_find(widget: Gtk.Widget, backwards: bool) -> None:
        """Select the next occurrence with one wrap, including from the keyboard."""
        nonlocal reveal
        terms = entry.get_text()
        if not terms:
            entry.grab_focus()
            return
        bounds = buffer.get_selection_bounds()
        cursor = (
            bounds[0 if backwards else 1]
            if bounds
            else buffer.get_iter_at_mark(buffer.get_insert())
        )
        edge = buffer.get_end_iter() if backwards else buffer.get_start_iter()
        for position in (cursor, edge):
            search = position.backward_search if backwards else position.forward_search
            match = search(terms, Gtk.TextSearchFlags.CASE_INSENSITIVE)
            if match:
                start, end = match
                buffer.select_range(start, end)
                if not reveal:
                    reveal = GLib.idle_add(cb_reveal, priority=GLib.PRIORITY_LOW)
                status.set_text(_("Match on line %d") % (start.get_line() + 1))
                return
        status.set_text(_("No match on this page."))

    view.connect("destroy", cb_cancel_reveal)
    entry.connect("changed", cb_reset)
    entry.connect("activate", cb_find, False)
    actions = _actions()
    actions.add(_button(_("Previous occurrence"), cb_find, True))
    actions.add(_button(_("Next occurrence"), cb_find, False))
    for child in (caption, entry, actions, status, scroll):
        box.pack_start(child, False, False, 0)
    return box


def comparison_board(local: HintRecord, incoming: HintRecord) -> Gtk.Box:
    """Align equivalent claims without treating equal wording as a proven match."""
    board = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    board.get_style_context().add_class("gramps-review-comparison")
    heading = _label(_("Compare records"), True)
    board.pack_start(heading, False, False, 0)
    filter_button = _check(_("Show only differences and missing values"))
    board.pack_start(filter_button, False, False, 0)
    fields = (("names", _("Names")), *CLAIM_LABELS.items())
    if incoming.provider in GEDCOM_PROVIDERS and incoming.relatives:
        fields = (*fields, *FAMILY_LABELS.items())
    same = []
    different = 0

    def values(record: HintRecord, claim: str) -> tuple[str, ...]:
        """Retain every supplied value, including contradictory assertions."""
        if claim == "names" or claim in FAMILY_LABELS:
            names = record.names if claim == "names" else record.family_names(claim)
            return tuple(name for name in names if name.strip())
        return tuple(
            fact.value for fact in record.facts if fact.claim == claim and fact.value
        )

    def wording(claim: str, entries: tuple[str, ...]) -> list[str]:
        """Ignore name formatter padding, not spelling, duplicates or event text."""
        if claim == "names" or claim in FAMILY_LABELS:
            return sorted(name.strip() for name in entries)
        return sorted(entries)

    for claim, caption in fields:
        left, right = values(local, claim), values(incoming, claim)
        if not left and not right:
            continue
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        row.get_style_context().add_class("gramps-claim-pair")
        if wording(claim, left) == wording(claim, right):
            status = _("Same wording")
            same.append(row)
        else:
            different += 1
            status = (
                _("Different wording")
                if left and right
                else _("Only in %s") % (local.provider if left else incoming.provider)
            )
            row.get_style_context().add_class("gramps-claim-difference")
        row.pack_start(
            _label(
                _("%(field)s · %(status)s") % {"field": caption, "status": status}, True
            ),
            False,
            False,
            0,
        )
        pair = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8, homogeneous=True
        )
        pair.connect("size-allocate", cb_workspace_pair, 680)
        for source, entries in ((local.provider, left), (incoming.provider, right)):
            text = _("%(provider)s: %(value)s") % {
                "provider": source,
                "value": "\n".join(entries) or _("Not supplied"),
            }
            cell = _label(text)
            cell.set_selectable(True)
            cell.set_valign(Gtk.Align.START)
            cell.get_accessible().set_name(
                _("%(claim)s · %(text)s") % {"claim": caption, "text": text}
            )
            pair.pack_start(cell, True, True, 0)
        row.pack_start(pair, False, False, 0)
        board.pack_start(row, False, False, 0)
    summary = _label(
        _(
            "Fields to check: %(different)d · Same wording: %(same)d. Wording alone does not establish identity."
        )
        % {"different": different, "same": len(same)}
        if different or same
        else _("Neither record supplies comparable names or events.")
    )
    board.pack_start(summary, False, False, 0)
    filter_button.set_sensitive(bool(same))

    def cb_filter(button: Gtk.CheckButton) -> None:
        """Keep the filter effective when a parent window calls show_all."""
        hidden = button.get_active()
        for row in same:
            row.set_no_show_all(hidden)
            row.set_visible(not hidden)

    filter_button.connect("toggled", cb_filter)
    return board


def _clear(container: Gtk.Container) -> None:
    """Retire callbacks and all data shown for the previous selection."""
    for child in container.get_children():
        child.destroy()


def _file_dialog(parent: Gtk.Widget, gedcom: bool) -> Gtk.FileChooserDialog:
    """Use the same local-only picker for one record and the current branch."""
    chooser = Gtk.FileChooserDialog(
        title=_("Choose GEDCOM file") if gedcom else _("Choose FreeBMD results"),
        transient_for=parent if isinstance(parent, Gtk.Window) else None,
        action=Gtk.FileChooserAction.OPEN,
        modal=True,
    )
    chooser.set_local_only(True)
    chooser.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
    chooser.add_button(_("_Open"), Gtk.ResponseType.OK)
    formats = Gtk.FileFilter()
    formats.set_name(
        _("GEDCOM files") if gedcom else _("CSV and tab-separated results")
    )
    patterns = (
        ("*.ged", "*.GED", "*.gedcom", "*.GEDCOM")
        if gedcom
        else ("*.csv", "*.CSV", "*.tsv", "*.TSV", "*.txt", "*.TXT")
    )
    for pattern in patterns:
        formats.add_pattern(pattern)
    chooser.add_filter(formats)
    return chooser


def _fetch(
    target: ReferenceType[RecordSearch],
    token: Event,
    query: _SearchTask,
    offset: int,
    access: CatalogueKey | None = None,
) -> None:
    """Read a single file or service reply without accessing GTK or the tree."""
    page: _SearchReply = None
    error = ""
    try:
        if token.is_set():
            return
        if isinstance(query, Path):
            page = FreeBMDIndex.load(query)
        elif isinstance(query, CatalogueKey):
            page = load_publications(query, token)
        elif isinstance(query, (GedcomIndex, PublicationMatches)):
            page = query.load(offset, token)
        elif isinstance(
            query,
            (
                ArchiveDirectory,
                TranscriptionBrowse,
                WikiRelatives,
                GedcomSearch,
                GedcomShortlist,
            ),
        ):
            page = query.load(token)
        elif isinstance(query, str):
            page = load_participants(query, token)
        elif access is None:
            page = search_records(query, offset, token)
        else:
            page = search_records(query, offset, token, access=access)
    except ValidationError as failure:
        error = str(failure)
    except Exception:
        error = (
            _("The index file could not be read. No records were changed.")
            if isinstance(query, (Path, GedcomSearch, GedcomIndex, GedcomShortlist))
            else _("Search could not be completed. No records were changed.")
        )
    finally:
        _WORKERS.release()
    if not token.is_set():
        GLib.idle_add(
            _deliver, target, token, page, error, priority=GLib.PRIORITY_DEFAULT
        )


def _deliver(
    target: ReferenceType[RecordSearch],
    token: Event,
    page: _SearchReply,
    error: str,
) -> bool:
    """Resolve the widget only on the GTK thread."""
    widget = target()
    if widget is not None and not token.is_set():
        widget.finish(token, page, error)
    return False


class ArchiveFilter(Gtk.Box):
    """Browse a public directory locally; never silently replace a selected filter."""

    def __init__(
        self,
        title: str,
        options: ArchiveOptions,
        changed: Callable[[Gtk.Widget], None],
    ) -> None:
        """Keep the current choice visible even when narrowing the list."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.options = dict(options.choices)
        self.title = title
        self.choice = Gtk.ComboBox.new_with_model(Gtk.ListStore(str, str))
        self.choice.set_id_column(0)
        self.choice.set_size_request(-1, 44)
        self.choice.get_accessible().set_name(title)
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        renderer.set_property("max-width-chars", 36)
        self.choice.pack_start(renderer, True)
        self.choice.add_attribute(renderer, "text", 1)
        self.count = _label("")
        self.count.get_accessible().set_role(Atk.Role.STATUSBAR)
        self.caption = _label(title, True)
        self.caption.set_mnemonic_widget(self.choice)
        entry = Gtk.SearchEntry()
        entry.set_width_chars(12)
        entry.set_size_request(-1, 44)
        prompt = _("Filter this list locally")
        prompt_label = _label(prompt)
        prompt_label.set_mnemonic_widget(entry)
        entry.get_accessible().set_name(f"{title} · {prompt}")
        entry.connect("changed", self.cb_filter)
        entry.connect("activate", self.cb_focus)
        self.signal = self.choice.connect("changed", self.cb_selected, changed)
        self.pack_start(self.caption, False, False, 0)
        self.pack_start(prompt_label, False, False, 0)
        self.pack_start(entry, False, False, 0)
        self.pack_start(self.choice, False, False, 0)
        self.pack_start(self.count, False, False, 0)
        self.cb_filter(entry)

    def cb_focus(self, entry: Gtk.SearchEntry) -> None:
        """Move to the list without submitting any data."""
        self.choice.grab_focus()

    def cb_selected(
        self, choice: Gtk.ComboBox, changed: Callable[[Gtk.Widget], None]
    ) -> None:
        """Expose the entire label and withdraw consent on an actual selection."""
        code = choice.get_active_id()
        self.caption.set_text(
            self.options.get(code, self.title)
            if code is not None
            else _("Choose a filter")
        )
        changed(self)

    def cb_filter(self, entry: Gtk.SearchEntry) -> None:
        """Keep the active identifier and the unrestricted option available."""
        current = self.choice.get_active_id() if len(self.choice.get_model()) else ""
        terms = entry.get_text().casefold().split()
        model = Gtk.ListStore(str, str)
        model.append(("", self.title))
        count = 0
        for code, label in self.options.items():
            folded = label.casefold()
            matches = all(term in folded for term in terms)
            if matches or code == current:
                model.append((code, label))
            if matches:
                count += 1
        with self.choice.handler_block(self.signal):
            self.choice.set_model(model)
            if current is not None:
                self.choice.set_active_id(current)
        self.count.set_text(
            _("Matching options: %(count)d of %(total)d")
            % {"count": count, "total": len(self.options)}
        )


class BranchFile(Gtk.Box):
    """Keep a cancellable local comparison scoped to the displayed branch."""

    __gsignals__ = {"index-changed": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self) -> None:
        """Offer a local file only on explicit request."""
        super().__init__(spacing=4)
        self.index: GedcomBranch | None = None
        self.chooser: Gtk.FileChooserDialog | None = None
        self.token: Event | None = None
        self.choose = _button(_("Compare tree…"), self.cb_choose)
        description = _(
            "Find exact names in a local UTF-8 GEDCOM 5.5.1 or 7 file up to 8 MiB. Nothing is imported or uploaded."
        )
        self.choose.set_tooltip_text(description)
        self.choose.get_accessible().set_description(description)
        self.pack_start(self.choose, True, True, 0)
        self.clear = Gtk.Button.new_from_icon_name(
            "window-close-symbolic", Gtk.IconSize.MENU
        )
        self.clear.set_size_request(44, 44)
        clear_label = _("Cancel or clear tree comparison")
        self.clear.set_tooltip_text(clear_label)
        self.clear.get_accessible().set_name(clear_label)
        self.clear.set_no_show_all(True)
        self.clear.connect("clicked", self.cb_clear)
        self.status = _label("")
        self.status.set_no_show_all(True)
        self.status.set_margin_start(12)
        self.status.set_margin_end(12)
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        explanation = _(
            "Only exact names on eligible records with a past death date are compared. A name alone does not prove identity."
        )
        self.status.set_tooltip_text(explanation)
        self.status.get_accessible().set_description(explanation)

    def cb_choose(self, button: Gtk.Button) -> None:
        """Keep the current comparison if the picker is cancelled."""
        if self.chooser is None and self.is_sensitive():
            self.chooser = _file_dialog(self.get_toplevel(), True)
            self.chooser.connect("response", self.cb_chosen)
            self.chooser.show()

    def cb_chosen(self, chooser: Gtk.FileChooserDialog, response: int) -> None:
        """Ignore a picker belonging to a branch that has already closed."""
        if self.chooser is None or chooser is not self.chooser:
            return
        path = chooser.get_filename() if response == Gtk.ResponseType.OK else None
        self.chooser = None
        chooser.destroy()
        if path and self.is_sensitive():
            self.start(Path(path))

    def reset(self, message: str = "") -> None:
        """Retire the file, picker, worker and any dependent reviews together."""
        if self.chooser:
            chooser, self.chooser = self.chooser, None
            chooser.destroy()
        if self.token:
            self.token.set()
            self.token = None
        had_index = self.index is not None
        self.index = None
        self.choose.set_sensitive(True)
        self.clear.set_visible(bool(message))
        self.status.set_text(message)
        self.status.set_visible(bool(message))
        if had_index:
            self.emit("index-changed")

    def cb_clear(self, button: Gtk.Button) -> None:
        """Return focus to the picker after removing a comparison."""
        self.reset()
        self.choose.grab_focus()

    def start(self, path: Path) -> None:
        """Reserve one of the same bounded workers as a single-person lookup."""
        self.reset(_("Checking names in the local GEDCOM…"))
        if not _WORKERS.acquire(blocking=False):
            self.reset(_("A previous search is still finishing. Try again shortly."))
            return
        self.token = Event()
        self.choose.set_sensitive(False)
        try:
            Thread(
                target=_read_branch,
                args=(ref(self), self.token, path),
                daemon=True,
            ).start()
        except RuntimeError:
            _WORKERS.release()
            self.reset(_("The search could not start."))

    def finish(self, token: Event, index: GedcomBranch | None, error: str) -> None:
        """Publish only this branch's most recent completed read."""
        if token is not self.token or token.is_set():
            return
        if index is None:
            self.reset(error)
            return
        self.token = None
        self.choose.set_sensitive(True)
        self.index = index
        self.emit("index-changed")


def _read_branch(target: ReferenceType[BranchFile], token: Event, path: Path) -> None:
    """Never access the database or any GTK object on the file worker."""
    index = None
    error = ""
    try:
        index = GedcomBranch.load(path, token)
    except ValidationError as failure:
        error = str(failure)
    except Exception:
        error = _("The GEDCOM could not be read. No records were changed.")
    finally:
        _WORKERS.release()

    def cb_deliver() -> bool:
        """Resolve the widget on the main thread only."""
        widget = target()
        if widget is not None and not token.is_set():
            widget.finish(token, index, error)
        return GLib.SOURCE_REMOVE

    if not token.is_set():
        GLib.idle_add(cb_deliver, priority=GLib.PRIORITY_DEFAULT)


# -------------------------------------------------------------------------
# _PageFilters
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class _PageFilters:
    """Local display choices, never part of a request or a saved decision."""

    text: str = ""
    relatives: bool = False
    hide_cited: bool = False
    pending: bool = False

    @property
    def active(self) -> bool:
        """Keep a way back even when no records match."""
        return bool(self.text or self.relatives or self.hide_cited or self.pending)


# -------------------------------------------------------------------------
# _Listing
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class _Listing:
    """Restore the parent page after a single, separately requested lookup."""

    page: SearchPage
    selection: str
    relatives: WikiRelatives | None
    filters: _PageFilters
    include_hidden: bool


# -------------------------------------------------------------------------
# RecordSearch
# -------------------------------------------------------------------------
class RecordSearch(Gtk.Box):
    """Review one bounded page without copying tree data into a query."""

    def __init__(
        self,
        dbstate: DbState,
        uistate: DisplayState,
        *,
        person: PersonHandle | None = None,
        on_decision: Callable[[], None] | None = None,
        branch: BranchFile | None = None,
    ) -> None:
        """Build a local-only initial view; no requests on launch or navigation."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_border_width(12)
        self.get_style_context().add_class("gramps-record-search")
        self.dbstate, self.uistate = dbstate, uistate
        self.target = (dbstate.db, person) if person else None
        self.on_decision = on_decision
        self.closed = False
        self.token: Event | None = None
        self.review: SearchReview | None = None
        self.context: tuple[Any, PersonHandle | None] | None = None
        self.page: SearchPage | None = None
        self.listing: _Listing | None = None
        self.page_filters = _PageFilters()
        self.result_position = 0
        self.selection = ""
        self.offset = 0
        self.cursors: dict[int, str] = {}
        self.rows: list[tuple[SearchHit, dict[str, Any], str]] = []
        self.cited: frozenset[str] | None = None
        self.chooser: Gtk.FileChooserDialog | None = None
        self.branch = branch
        self.file_clues: GedcomClues | None = None
        self.reviewing_branch = False
        self.branch_filter = ""
        if branch is not None:
            self.file_action = _button(_("Review GEDCOM matches"), self.cb_review_file)
            self.file_action.get_style_context().add_class("suggested-action")
            self.file_action.set_no_show_all(True)
            self.pack_start(self.file_action, False, False, 0)
            self.other_action = _button(
                _("Check other names by year and relative"),
                self.cb_review_file,
                "other",
            )
            self.other_action.set_tooltip_text(
                _(
                    "No exact name match. Check whether another record shares a birth or death year and a relative's name in the same role."
                )
            )
            self.other_action.set_no_show_all(True)
            self.pack_start(self.other_action, False, False, 0)
            self.year_action = _button(
                _("Compare names with a shared year"), self.cb_review_file, "year"
            )
            self.year_action.set_tooltip_text(
                _(
                    "Compare only records with the same name and birth or death year. Other facts may conflict."
                )
            )
            self.year_action.set_no_show_all(True)
            self.pack_start(self.year_action, False, False, 0)
            self.family_action = _button(
                _("Compare names with a shared relative"), self.cb_review_file, "family"
            )
            self.family_action.set_tooltip_text(
                _(
                    "Find namesakes across the file with a matching parent, partner or child name. Other facts may conflict."
                )
            )
            self.family_action.set_no_show_all(True)
            self.pack_start(self.family_action, False, False, 0)
            self.branch_signal = branch.connect("index-changed", self.cb_branch_index)
            self.cb_branch_index(branch)
        self.pack_start(_label(_("Find and compare records"), True), False, False, 0)
        self.instructions = _label("")
        self.pack_start(self.instructions, False, False, 0)
        self.method = _combo(_("Search service"))
        for code, title in _METHODS.items():
            self.method.append(code, title)
        self.method.append("freebmd", _("FreeBMD · local CSV or TSV"))
        self.method.append("gedcom", _("GEDCOM · compare a local tree"))
        self.pack_start(self.method, False, False, 0)
        self.fields = _actions()
        self.pack_start(self.fields, False, False, 0)
        self.entries: dict[str, Gtk.Entry] = {}
        self.search_index: Gtk.ComboBoxText | None = None
        self.archive_filters: dict[_Directory, ArchiveFilter] = {}
        self.directory_buttons: dict[_Directory, Gtk.Button] = {}
        self.archive_order: Gtk.ComboBoxText | None = None
        self.exclude_archive: Gtk.CheckButton | None = None
        self.key_field: tuple[str, Gtk.Entry] | None = None
        self.picked_publication = False
        self.access_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.pack_start(self.access_box, False, False, 0)
        self.network = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.pack_start(self.network, False, False, 0)
        self.consent = Gtk.CheckButton()
        self.consent.set_size_request(-1, 44)
        self.consent_text = _label("")
        self.consent.add(self.consent_text)
        self.network.pack_start(self.consent, False, False, 0)
        bar = _actions()
        self.search = _button(_("Search"), self.cb_search, 0)
        self.search.get_style_context().add_class("suggested-action")
        self.cancel = _button(_("Cancel search"), self.cb_cancel)
        self.cancel.set_sensitive(False)
        self.search.set_sensitive(False)
        bar.add(self.search)
        bar.add(self.cancel)
        bar.add(_button(_("Clear search"), self.cb_clear))
        self.network.pack_start(bar, False, False, 0)
        self.status = _label("")
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        self.pack_start(self.status, False, False, 0)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.results, False, False, 0)
        self.detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.detail, False, False, 0)
        self.selected: set[str] = set()
        self.comparison = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.comparison, False, False, 0)
        self.all_results = _check(_("Include hidden and rejected results"))
        self.all_results.connect("toggled", self.cb_filter)
        self.all_results.set_no_show_all(True)
        self.pack_start(self.all_results, False, False, 0)
        self.method.connect("changed", self.cb_method)
        self.consent.connect("toggled", self.cb_consent)
        if self.target:
            self.method.set_active_id("match")
        else:
            self.method.set_active(0)
        self.history = None if self.target else uistate.get_history("Person")
        self.subscription = (
            self.history.connect("active-changed", self.cb_scope)
            if self.history
            else None
        )
        self.tree_signals = [
            dbstate.connect(signal, self.cb_scope)
            for signal in ("no-database", "database-changed")
        ]
        self.connect("destroy", self.cb_destroy)
        self.connect("unmap", self.cb_unmap)

    def cb_scope(self, *args: Any) -> None:
        """Discard even manually entered fields when the selected person changes."""
        if not self.closed and self.target:
            self.destroy()
        elif not self.closed:
            self.cb_method(self.method)

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Detach listeners and prevent late requests from reaching another tree."""
        self.closed = True
        if self.branch is not None:
            if self.branch.handler_is_connected(self.branch_signal):
                self.branch.disconnect(self.branch_signal)
            self.branch = None
        self.on_decision = None
        self.target = None
        self.close_chooser()
        self.clear_key()
        self.cursors.clear()
        if self.token is not None:
            self.token.set()
        if self.history and self.subscription is not None:
            self.history.disconnect(self.subscription)
        for signal in self.tree_signals:
            self.dbstate.disconnect(signal)
        self.review = self.context = self.page = None
        self.file_clues = None
        self.listing = None
        self.page_filters = _PageFilters()
        self.selection = ""
        self.rows.clear()
        self.cited = None
        self.selected.clear()

    def cb_unmap(self, widget: Gtk.Widget) -> None:
        """Forget local downloads and authenticated searches on leaving the panel."""
        if self.closed:
            return
        if self.method.get_active_id() in _LOCAL_METHODS:
            self.close_chooser()
            if self.method.get_active_id() == "gedcom":
                self.entries["terms"].set_text("")
            _clear(self.access_box)
            self.invalidate("")
        elif self.key_field:
            self.clear_key()
            if self.method.get_active_id() in (
                "genealogy_online",
                "publication_people",
            ):
                for entry in self.entries.values():
                    entry.set_text("")
            self.invalidate("")
        elif self.method.get_active_id() in ("transcriptions", "transcription_page"):
            self.invalidate("")
        elif self.selected or (
            self.archive_order is not None and self.token is not None
        ):
            self.invalidate("")

    def clear_key(self) -> None:
        """Reset the GTK entry before retiring an authenticated search."""
        if self.key_field:
            self.key_field[1].set_text("")

    def show_access(self, method: str) -> None:
        """Keep masked credentials outside the serialisable search fields."""
        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        if method == "dpla":
            entry.set_placeholder_text(_("32-character key"))
        entry.set_max_length(257)
        entry.set_width_chars(14)
        entry.set_size_request(-1, 44)
        title = _("API key for %s") % _METHODS[method]
        if method in ("geni", "geni_search"):
            title = _("Geni access token (without Bearer)")
        elif method in ("genealogy_online", "publication_people"):
            title = _("Genealogy Online access token (without Bearer)")
        entry.get_accessible().set_name(title)
        caption = _label(title)
        caption.set_mnemonic_widget(entry)
        self.key_field = (method, entry)
        entry.connect("changed", self.cb_edit)
        entry.connect("activate", self.cb_activate)
        self.access_box.pack_start(caption, False, False, 0)
        self.access_box.pack_start(entry, False, False, 0)
        self.access_box.pack_start(
            _label(
                _(
                    "Use only your authorised API key or access token, not a password. Gramps does not save it. Clear the search or leave this panel to remove it."
                )
            ),
            False,
            False,
            0,
        )
        links = _actions()
        links.add(_link(_ACCESS_LINKS[method], _("API access and terms")))
        if method in ("publication_people", "genealogy_online"):
            self.access_box.pack_start(
                _label(
                    _(
                        "Need the publication ID? List my publications sends only the token to Genealogy Online. This requires basic read access. It does not search names or download a tree."
                    )
                ),
                False,
                False,
                0,
            )
            links.add(_button(_("List my publications"), self.cb_list_publications))
        elif method in ("ape_names", "ape_records"):
            self.access_box.pack_start(
                _label(
                    _(
                        "Only names explicitly listed for a person are compared. Dates describe catalogue entries, not verified births or deaths. The portal returns references rather than direct links."
                    )
                ),
                False,
                False,
                0,
            )
        elif method == "trove":
            links.add(_link("https://trove.nla.gov.au/", _("Data sourced from Trove")))
        elif method == "nara":
            self.access_box.pack_start(
                _label(
                    _(
                        "This product uses the National Archives Catalog API but is not endorsed or certified by the National Archives and Records Administration."
                    )
                ),
                False,
                False,
                0,
            )
        self.access_box.pack_start(links, False, False, 0)
        self.access_box.show_all()

    def cb_method(self, combo: Gtk.ComboBoxText) -> None:
        """Create only the fields submitted for this exact search method."""
        self.close_chooser()
        self.clear_key()
        self.key_field = None
        self.picked_publication = False
        self.archive_filters.clear()
        self.directory_buttons.clear()
        self.archive_order = None
        self.exclude_archive = None
        _clear(self.access_box)
        self.invalidate("")
        self.search_index = None
        _clear(self.fields)
        self.entries.clear()
        method = combo.get_active_id()
        combo.set_tooltip_text(combo.get_active_text())
        reason = gallica_unavailable() if method == "gallica" else ""
        self.network.set_no_show_all(method in _LOCAL_METHODS or bool(reason))
        if reason:
            self.network.hide()
            self.instructions.set_text(reason)
            self.fields.add(_link("https://gallica.bnf.fr/", _("Open Gallica")))
            self.fields.show_all()
            return
        if method == "gedcom":
            self.network.hide()
            self.instructions.set_text(
                _(
                    "Choose a local UTF-8 GEDCOM 5.5.1 or 7 file up to 8 MiB. Leave the name blank for exact names and enabled year or family comparisons across the file. Enter parts of a name for a text search instead. Nothing is imported or sent."
                )
            )
            title = _("Name in the file (optional)")
            entry = Gtk.Entry()
            entry.set_max_length(150)
            entry.set_width_chars(14)
            entry.set_size_request(-1, 44)
            entry.get_accessible().set_name(title)
            entry.connect("changed", self.cb_edit)
            entry.connect("activate", self.cb_activate)
            self.entries["terms"] = entry
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            caption = _label(title)
            caption.set_mnemonic_widget(entry)
            group.pack_start(caption, False, False, 0)
            group.pack_start(entry, False, False, 0)
            self.fields.add(group)
            self.fields.add(_button(_("Choose GEDCOM file"), self.cb_choose_file))
            self.fields.add(_button(_("Clear file"), self.cb_clear))
            self.fields.show_all()
            return
        if method == "freebmd":
            self.network.hide()
            self.instructions.set_text(
                _(
                    "Choose one downloaded FreeBMD CSV or TSV with headings and up to 50 results. Nothing is sent. Registration periods and districts do not establish birth or death dates or places."
                )
            )
            self.fields.add(_button(_("Choose results file"), self.cb_choose_file))
            self.fields.add(_button(_("Clear file"), self.cb_clear))
            self.fields.show_all()
            return
        self.network.show_all()
        self.instructions.set_text(
            _(
                "Enter only details you may share. No tree fields are filled in or uploaded. Do not enter private, living-person or restricted information."
            )
        )
        if method not in _METHODS:
            return
        names = {
            "terms": (
                _("Full name")
                if method in ("archives", "match")
                else _("Name or keywords")
            )
        }
        if method == "gallica":
            title = _("Search within Gallica")
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.search_index = _combo(title)
            self.search_index.append("gallica", _("All metadata"))
            self.search_index.append("dc.title", _("Document title"))
            self.search_index.append("dc.creator", _("Creator"))
            self.search_index.set_active(0)
            self.search_index.connect("changed", self.cb_edit)
            caption = _label(title)
            caption.set_mnemonic_widget(self.search_index)
            group.pack_start(caption, False, False, 0)
            group.pack_start(self.search_index, False, False, 0)
            self.fields.add(group)
            self.access_box.pack_start(
                _label(
                    _(
                        "Allow at least seven seconds between searches. The limit is shared with others on your network. A creator or title is not a personal match."
                    )
                ),
                False,
                False,
                0,
            )
            self.access_box.pack_start(
                _link(
                    "https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica",
                    _("Gallica access and limits"),
                ),
                False,
                False,
                0,
            )
            self.access_box.show_all()
        elif method == "publication_people":
            self.instructions.set_text(
                _(
                    "Search one publication with basic read access. Enter only a name you may share. Gramps skips entries without a supported death date before this year."
                )
            )
            names = {
                "terms": _("Name to send to Genealogy Online"),
                "publication": _("Numeric publication ID"),
            }
        elif method == "genealogy_online":
            self.instructions.set_text(
                _(
                    "Use only a publication you have permission to download. Gramps reads the whole GEDCOM in memory (UTF-8 5.5.1 or 7, up to 8 MiB). It keeps screened matches for paging, without saving the file or importing the tree."
                )
            )
            names = {
                "terms": _("Name to compare on this computer"),
                "publication": _("Numeric publication ID"),
            }
        elif method == "archives":
            self.show_archive_filters()
            names.update(
                {
                    "event_place": _("Event place (optional)"),
                    "birth_place": _("Birthplace (optional)"),
                    "record_role": _("Role, e.g. Bride or Groom (optional)"),
                    "country_code": _("Country code, e.g. NL or BE (optional)"),
                }
            )
        elif method in ARCHIVE_EVENTS:
            names = {"terms": _("Full name")}
            if method == "archive_marriages":
                names = {
                    "terms": _("First partner's name"),
                    "second_name": _("Second partner's name"),
                }
            names["event_year"] = _("Event year (optional)")
            names["event_place"] = _("Event place (optional)")
            if method == "archive_births":
                names["event_province"] = _("Province of birth (optional)")
        elif method == "transcriptions":
            self.show_archive_filters(transcriptions=True)
            names = {
                "terms": _("Words or quoted phrase"),
                "year_start": _("Inventory start year (optional)"),
                "year_end": _("Inventory end year (optional)"),
            }
        elif method == "transcription_page":
            names = {"terms": _("Open Archives transcription ID or public page link")}
        elif method == "match":
            names["birth"] = _("Birth year")
        elif method == "archive_record":
            names = {"terms": _("Open Archives record key or public record link")}
        elif method == "geni":
            names = {"terms": _("Numeric Geni profile ID")}
        elif method == "geni_search":
            names = {"terms": _("Name to search on Geni")}
        elif method == "wiki_id":
            names = {"terms": _("WikiTree ID")}
        elif method == "wiki":
            names = {
                "terms": _("Given name"),
                "surname": _("Surname"),
                "birth": _("Birth date (optional)"),
                "death": _("Death date (optional)"),
            }
        for key, title in names.items():
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            entry = Gtk.Entry()
            entry.set_width_chars(14)
            entry.set_size_request(-1, 44)
            entry.set_max_length(
                360 if method in ("archive_record", "transcription_page") else 150
            )
            entry.get_accessible().set_name(title)
            if method == "wiki_id":
                entry.set_placeholder_text(_("Fictionalzz-91"))
            elif method == "archive_record":
                entry.set_placeholder_text(_("archive:identifier"))
            elif method == "transcription_page":
                entry.set_placeholder_text(_("NL-Test_1.23_04"))
            elif key in ("year_start", "year_end", "event_year"):
                entry.set_placeholder_text(_("YYYY"))
            elif key in ("birth", "death"):
                entry.set_placeholder_text(
                    _("YYYY") if method == "match" else _("YYYY-MM-DD")
                )
            entry.connect("changed", self.cb_edit)
            entry.connect("activate", self.cb_activate)
            caption = _label(title)
            caption.set_mnemonic_widget(entry)
            box.pack_start(caption, False, False, 0)
            box.pack_start(entry, False, False, 0)
            self.entries[key] = entry
            self.fields.add(box)
        self.fields.show_all()
        if method in KEYED_METHODS:
            self.show_access(method)
            prompt = (
                _(
                    "Send these terms and my API key to %s only when I request a page. Each request may count towards my quota."
                )
                % _METHODS[method]
            )
            if method == "genealogy_online":
                prompt = _(
                    "Send only the publication ID and my access token to Genealogy Online to download this GEDCOM. The name stays on this computer."
                )
            elif method == "publication_people":
                prompt = _(
                    "Send the name I typed, publication ID, page and access token to Genealogy Online when I request a page. Do not download the whole tree."
                )
            elif method == "geni":
                prompt = _(
                    "Send this profile ID and my access token to Geni to compare the name, birth and death details of a public deceased profile."
                )
            elif method == "geni_search":
                prompt = _(
                    "Send the name I typed and my access token to Geni for one page of public deceased profiles, including birth and death details."
                )
        elif method == "archive_record":
            prompt = _(
                "Send only the archive and record identifiers to Open Archives to look up participants. The link itself is not opened."
            )
        elif method == "transcription_page":
            prompt = _(
                "Send only the transcription ID to Open Archives to read this page. The link itself is not opened."
            )
        else:
            prompt = (
                _("Send these fields to %s when I request a page of results.")
                % _METHODS[method]
            )
        self.consent_text.set_text(prompt)
        self.consent.get_accessible().set_name(prompt)

    def show_archive_filters(self, *, transcriptions: bool = False) -> None:
        """Offer separate, explicit directory requests and a local order selector."""
        self.access_box.pack_start(
            _label(_("Browse public lists · no name or tree details sent"), True),
            False,
            False,
            0,
        )
        controls = _actions()
        if transcriptions:
            self.access_box.pack_start(
                _label(
                    _(
                        "Each list request sends only the selected archive and collection codes. Years refer to the inventory, not to a person's life."
                    )
                ),
                False,
                False,
                0,
            )
        for directory, labels in _DIRECTORY_LABELS.items():
            if isinstance(directory, TranscriptionLevel) != transcriptions:
                continue
            control = _button(labels[0], self.cb_directory, directory)
            if isinstance(directory, TranscriptionLevel):
                control.set_sensitive(directory is TranscriptionLevel.ARCHIVES)
            self.directory_buttons[directory] = control
            controls.add(control)
        if not transcriptions:
            controls.add(self.archive_order_selector())
        self.access_box.pack_start(controls, False, False, 0)
        self.directory_choices = _actions()
        self.access_box.pack_start(self.directory_choices, False, False, 0)
        if not transcriptions:
            self.exclude_archive = _check(
                _("Exclude the selected archive instead of searching only there")
            )
            self.exclude_archive.set_sensitive(False)
            self.exclude_archive.connect("toggled", self.cb_edit)
            self.access_box.pack_start(self.exclude_archive, False, False, 0)
        self.access_box.show_all()

    def archive_order_selector(self) -> Gtk.ComboBoxText:
        """Offer record ordering only for the name search endpoint."""
        self.archive_order = _combo(_("Order Open Archives results by"))
        for code, title in (
            ("", _("Default order")),
            ("1", _("Name · A to Z")),
            ("-1", _("Name · Z to A")),
            ("2", _("Role · A to Z")),
            ("-2", _("Role · Z to A")),
            ("3", _("Event · A to Z")),
            ("-3", _("Event · Z to A")),
            ("4", _("Date · earliest first")),
            ("-4", _("Date · latest first")),
            ("5", _("Place · A to Z")),
            ("-5", _("Place · Z to A")),
            ("6", _("Source · A to Z")),
            ("-6", _("Source · Z to A")),
        ):
            self.archive_order.append(code, title)
        self.archive_order.set_active(0)
        self.archive_order.connect("changed", self.cb_edit)
        return self.archive_order

    def cb_directory(self, button: Gtk.Button, directory: _Directory) -> None:
        """Request public metadata only, without capturing a local person or key."""
        if (
            self.closed
            or directory not in self.directory_buttons
            or self.directory_buttons[directory] is not button
            or not button.get_sensitive()
            or not button.is_ancestor(self.access_box)
        ):
            return
        if directory in self.archive_filters:
            self.archive_filters[directory].choice.grab_focus()
            return
        if self.token is not None:
            self.status.set_text(_("Wait for the current request or cancel it first."))
            return
        request: ArchiveDirectory | TranscriptionBrowse
        if isinstance(directory, TranscriptionLevel):
            try:
                request = TranscriptionBrowse(
                    self.archive_value(TranscriptionLevel.ARCHIVES),
                    self.archive_value(TranscriptionLevel.COLLECTIONS),
                )
            except ValidationError as failure:
                self.status.set_text(str(failure))
                return
            if request.level is not directory:
                return
        else:
            request = directory
        self.start_directory(request)

    def cb_list_publications(self, button: Gtk.Button) -> None:
        """Request the authorised list separately from any search or download."""
        if (
            self.closed
            or not self.key_field
            or not button.is_ancestor(self.access_box)
            or not button.get_sensitive()
        ):
            return
        method, entry = self.key_field
        if (
            method not in ("publication_people", "genealogy_online")
            or method != self.method.get_active_id()
        ):
            return
        if self.token is not None:
            self.status.set_text(_("Wait for the current request or cancel it first."))
            return
        try:
            access = CatalogueKey(method, entry.get_text())
        except ValidationError:
            self.status.set_text(
                _("Enter a Genealogy Online token with basic read access.")
            )
            _focus_result(entry)
            return
        self.start_directory(access)

    def start_directory(
        self, request: ArchiveDirectory | TranscriptionBrowse | CatalogueKey
    ) -> None:
        """Retire previous approvals before loading choices in the current scope."""
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(
                _("A previous search is still finishing. Try again shortly.")
            )
            return
        try:
            self.invalidate("")
            self.context = self.scope()
        except Exception:
            _WORKERS.release()
            self.status.set_text(_("The selection changed. Reopen the search."))
            return
        self.start_loading(request)

    def show_publications(self, options: PublicationOptions) -> None:
        """Show transient publication titles without preselecting a destination."""
        if not options.choices:
            self.status.set_text(
                _("No publications returned. Check your basic read access.")
            )
            return
        self.status.set_text(
            _(
                "Showing %(shown)d of %(total)d publications. Choose one or enter an ID manually."
            )
            % {"shown": len(options.choices), "total": options.total}
        )
        choice = _combo(_("My publications"))
        for identifier, title in options.choices:
            choice.append(identifier, f"{identifier} · {title}")
        selected = _label("")
        use = _button(_("Use publication ID"), self.cb_use_publication, choice)
        use.set_sensitive(False)

        def cb_selected(combo: Gtk.ComboBoxText) -> None:
            """Wrap the whole title before asking the user to confirm its ID."""
            selected.set_text(combo.get_active_text() or "")
            use.set_sensitive(bool(combo.get_active_id()))

        choice.connect("changed", cb_selected)
        for control in (choice, selected, use):
            self.results.pack_start(control, False, False, 0)
        self.results.show_all()
        _focus_result(choice)

    def cb_use_publication(self, button: Gtk.Button, choice: Gtk.ComboBoxText) -> None:
        """Copy only the selected ID and require fresh approval for the next action."""
        if (
            self.closed
            or not button.is_ancestor(self.results)
            or not choice.is_ancestor(self.results)
            or not self.current()
        ):
            return
        identifier = choice.get_active_id()
        entry = self.entries.get("publication")
        if not identifier or entry is None:
            return
        self.invalidate("")
        entry.set_text(identifier)
        self.picked_publication = True
        self.status.set_text(
            _("Publication ID selected. Review the search fields before continuing.")
        )
        _focus_result(entry)

    def show_directory(self, options: ArchiveOptions) -> None:
        """Add only a validated, non-empty list to the current service."""
        if not options.choices:
            self.status.set_text(
                _("Open Archives returned an empty list. Try again later.")
            )
            return
        _load, choose, title = _DIRECTORY_LABELS[options.directory]
        control = ArchiveFilter(title, options, self.cb_directory_selection)
        self.archive_filters[options.directory] = control
        button = self.directory_buttons[options.directory]
        button.set_label(choose)
        wrap_review_action(button)
        self.directory_choices.add(control)
        self.directory_choices.show_all()
        self.status.set_text(
            _("List loaded. Choose a filter before submitting the search.")
        )
        control.choice.grab_focus()

    def cb_directory_selection(self, widget: Gtk.Widget) -> None:
        """Withdraw consent and retire every child of a changed catalogue key."""
        if self.closed or not widget.is_ancestor(self.directory_choices):
            return
        self.invalidate("")
        archive = self.archive_filters.get(ArchiveDirectory.ARCHIVES)
        if self.exclude_archive and archive is widget:
            self.exclude_archive.set_active(False)
            self.exclude_archive.set_sensitive(bool(archive.choice.get_active_id()))
        for level in TranscriptionLevel:
            control = self.archive_filters.get(level)
            if control is not widget:
                continue
            for child in TranscriptionLevel:
                if child.value <= level.value:
                    continue
                previous = self.archive_filters.pop(child, None)
                if previous and (parent := previous.get_parent()):
                    parent.destroy()
                button = self.directory_buttons[child]
                button.set_label(_DIRECTORY_LABELS[child][0])
                wrap_review_action(button)
                button.set_sensitive(
                    child.value == level.value + 1
                    and bool(control.choice.get_active_id())
                )
            break

    def archive_value(self, directory: _Directory) -> str:
        """Only pass the selected provider value, never the local filter text."""
        control = self.archive_filters.get(directory)
        return _selected_filter(control.choice if control else None)

    def cb_clear(self, button: Gtk.Button) -> None:
        """Remove search fields, consent and all provider content."""
        self.cb_method(self.method)
        self.entries.get("terms", self.method).grab_focus()

    def select_method(self, method: str) -> bool:
        """Start a fresh search even when reopening the same destination."""
        if self.closed or method not in _METHODS and method not in _LOCAL_METHODS:
            return False
        if self.method.get_active_id() == method:
            self.cb_method(self.method)
            return True
        return bool(self.method.set_active_id(method))

    def close_chooser(self) -> None:
        """Retire a file selection belonging to an earlier person or tree."""
        chooser, self.chooser = self.chooser, None
        if chooser is not None:
            chooser.destroy()

    def cb_branch_index(self, branch: BranchFile) -> None:
        """Do not retire unrelated provider searches when a file is removed."""
        if self.reviewing_branch:
            self.invalidate(_("The chart comparison changed. Review the file again."))
        self.file_action.hide()
        self.other_action.hide()
        self.year_action.hide()
        self.family_action.hide()
        if branch.index is None or self.closed or not self.target:
            return
        try:
            database, active = self.scope()
            person = database.get_person_from_handle(active) if active else None
            if not person:
                return
            names = record_names(person)
            settings = HintSettings.current()
            if branch.index.matches(names):
                self.file_action.show()
                if branch.index.shares_year(names, vital_dates(database, person)):
                    self.year_action.show()
                if branch.index.families and settings.compare_relatives:
                    matches = branch.index.relative_matches(
                        names, record_relatives(database, person, public_only=True)
                    )
                    if next(matches, None) is not None:
                        self.family_action.show()
            elif (
                settings.dates
                and settings.compare_relatives
                and any(name.strip() for name in names)
                and branch.index.can_check_other_names(vital_dates(database, person))
                and any(
                    name.strip()
                    for _, name in record_relatives(database, person, public_only=True)
                )
            ):
                self.other_action.show()
        except (HandleError, ValidationError, RuntimeError):
            return

    def cb_review_file(self, button: Gtk.Button, criterion: str = "") -> None:
        """Resolve the current card again before opening a digest-checked page."""
        if not self.branch or not self.branch.index or not self.target or self.closed:
            return
        self.select_method("gedcom")
        try:
            self.context = self.scope()
            database, active = self.context
            if not active:
                raise ValidationError(_("Select a person in an open family tree."))
            self.review = SearchReview.capture(database, active)
            local = self.review.local
            settings = HintSettings.current()
            if criterion == "family" and not settings.compare_relatives:
                raise ValidationError(
                    _("Relative screening is off. Review all name matches instead.")
                )
            if criterion in ("", "other"):
                self.file_clues = GedcomClues.capture(local, settings)
            if criterion == "other" and (
                not self.file_clues
                or not self.file_clues.years
                or not self.file_clues.relatives
                or self.branch.index.matches(local.names)
            ):
                raise ValidationError(
                    _("The comparison criteria changed. Reopen the person's card.")
                )
            query: GedcomShortlist | GedcomIndex
            if self.file_clues:
                query = self.branch.index.shortlist(local.names, self.file_clues)
            else:
                query = self.branch.index.review(
                    local.names,
                    shared_year=local.facts if criterion == "year" else None,
                    shared_relative=local.relatives if criterion == "family" else None,
                )
        except ValidationError as failure:
            self.invalidate(str(failure))
            return
        except Exception:
            self.invalidate(_("The selected person could not be read. Try again."))
            return
        if not _WORKERS.acquire(blocking=False):
            self.invalidate(
                _("A previous search is still finishing. Try again shortly.")
            )
            return
        self.reviewing_branch = True
        self.branch_filter = criterion
        self.start_loading(query)

    def cb_choose_file(self, button: Gtk.Widget) -> None:
        """Open the file picker only after an explicit request."""
        method = self.method.get_active_id()
        if self.closed or self.chooser or method not in _LOCAL_METHODS:
            return
        chooser = _file_dialog(self.get_toplevel(), method == "gedcom")
        chooser.connect("response", self.cb_file_chosen)
        self.chooser = chooser
        chooser.show()

    def cb_file_chosen(self, chooser: Gtk.FileChooserDialog, response: int) -> None:
        """Preserve the previous comparison on cancellation, never on replacement."""
        if self.closed or self.chooser is None or chooser is not self.chooser:
            return
        path = self.chooser.get_filename() if response == Gtk.ResponseType.OK else None
        self.close_chooser()
        method = self.method.get_active_id()
        if not path or method not in _LOCAL_METHODS:
            return
        _clear(self.access_box)
        self.invalidate("")
        try:
            self.context = self.scope()
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        query: Path | GedcomSearch = Path(path)
        if method == "gedcom":
            database, active = self.context
            try:
                self.review = SearchReview.capture(database, active) if active else None
                terms = self.entries["terms"].get_text()
                if self.review and not terms.strip():
                    self.file_clues = GedcomClues.capture(
                        self.review.local, HintSettings.current()
                    )
                query = GedcomSearch(
                    Path(path),
                    terms,
                    self.review.local.names if self.review else (),
                    self.file_clues,
                )
            except Exception:
                self.invalidate(_("The selected person could not be read. Try again."))
                return
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(
                _("A previous search is still finishing. Try again shortly.")
            )
            return
        self.start_loading(query)

    def show_columns(self, table: FreeBMDIndex) -> None:
        """Let the researcher assign names rather than guessing a file schema."""
        self.status.set_text(_("Select the name columns, then compare the results."))
        fields = _actions()
        choices = []
        for optional, title in enumerate(
            (_("Full name or surname"), _("Given names (if separate)"))
        ):
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            combo = _combo(title)
            combo.append("", _("Not separate") if optional else _("Choose a column"))
            for index, heading in enumerate(table.headings):
                combo.append(str(index), heading)
            combo.set_active(0)
            combo.connect("changed", self.cb_column)
            caption = _label(title)
            caption.set_mnemonic_widget(combo)
            column.pack_start(caption, False, False, 0)
            column.pack_start(combo, False, False, 0)
            fields.add(column)
            choices.append(combo)
        self.access_box.pack_start(fields, False, False, 0)
        compare = _button(
            _("Compare results"), self.cb_compare, table, self.scope(), *choices
        )
        self.access_box.pack_start(compare, False, False, 0)
        self.access_box.show_all()
        choices[0].grab_focus()

    def cb_column(self, combo: Gtk.ComboBoxText) -> None:
        """Discard reviews and confirmations if the name mapping changes."""
        self.invalidate("")

    def cb_compare(
        self,
        button: Gtk.Button,
        table: FreeBMDIndex,
        original: tuple[Any, PersonHandle | None],
        name: Gtk.ComboBoxText,
        given: Gtk.ComboBoxText,
    ) -> None:
        """Screen this immutable snapshot without constructing a network request."""
        if (
            self.closed
            or not button.is_ancestor(self.access_box)
            or self.method.get_active_id() != "freebmd"
        ):
            return
        self.invalidate("")
        try:
            database, active = self.scope()
            if original != (database, active):
                _clear(self.access_box)
                self.status.set_text(_("Selection changed. Reopen the index file."))
                return
            name_id, given_id = name.get_active_id(), given.get_active_id()
            if not name_id:
                raise ValidationError(_("Choose the full name or surname column."))
            page = table.compare(int(name_id), int(given_id) if given_id else None)
            self.review = SearchReview.capture(database, active) if active else None
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        except Exception:
            self.invalidate(
                _("The selected record could not be read. No records were changed.")
            )
            return
        self.context = database, active
        self.page = page
        self.render()

    def cb_edit(self, entry: Gtk.Widget) -> None:
        """Do not transfer previous consent to new data."""
        if not self.closed:
            if self.picked_publication:
                if entry is self.entries.get("publication"):
                    self.picked_publication = False
                elif self.key_field and entry is self.key_field[1]:
                    self.picked_publication = False
                    self.entries["publication"].set_text("")
            self.invalidate("")

    def cb_activate(self, entry: Gtk.Entry) -> None:
        """Permit keyboard submission only with current consent."""
        if self.method.get_active_id() == "gedcom":
            self.cb_choose_file(entry)
        elif self.search.get_sensitive():
            self.search.clicked()
        else:
            self.consent.grab_focus()

    def cb_consent(self, button: Gtk.CheckButton) -> None:
        """Withdraw consent immediately and suppress stale replies."""
        if not button.get_active():
            self.invalidate("")
        self.search.set_sensitive(
            button.get_sensitive() and button.get_active() and self.token is None
        )

    def invalidate(self, message: str) -> None:
        """Retire the current generation, irrespective of transport completion."""
        self.reviewing_branch = False
        self.branch_filter = ""
        self.file_clues = None
        if self.token is not None:
            self.token.set()
        self.token = self.review = self.context = self.page = None
        self.offset = 0
        self.cursors.clear()
        self.listing = None
        self.page_filters = _PageFilters()
        self.result_position = 0
        self.selection = ""
        self.rows.clear()
        self.cited = None
        self.consent.set_active(False)
        self.consent.set_sensitive(True)
        self.cancel.set_sensitive(False)
        self.all_results.hide()
        self.all_results.set_active(False)
        self.clear_comparison()
        _clear(self.results)
        _clear(self.detail)
        self.status.set_text(message)

    def cb_cancel(self, button: Gtk.Button) -> None:
        """A sent request cannot be recalled, but its result is discarded."""
        if self.listing is not None:
            self.cb_back(button)
            return
        self.clear_key()
        self.invalidate(_("Search cancelled. Any reply will be discarded."))

    def scope(self) -> tuple[Any, PersonHandle | None]:
        """Resolve the selected person only in the currently open tree."""
        database = self.dbstate.db
        if self.target:
            if database is not self.target[0] or not database.is_open():
                raise ValidationError(_("The tree changed. Reopen the person's card."))
            return self.target
        active = self.uistate.get_active("Person") if database.is_open() else None
        return database, active or None

    def cb_gedcom_page(
        self, button: Gtk.Widget, offset: int, group: GedcomGroup | None = None
    ) -> None:
        """Page through a checked local file or the approved publication results."""
        page = self.page
        if (
            self.closed
            or self.token is not None
            or page is None
            or type(offset) is not int
            or offset < 0
            or not button.is_ancestor(self.results)
            or not self.current()
            or page is not self.page
        ):
            return
        method = self.method.get_active_id()
        index: GedcomIndex | PublicationMatches
        if page.gedcom and method == "gedcom":
            index = page.gedcom
        elif (
            page.publication
            and method == "genealogy_online"
            and self.consent.get_active()
        ):
            index = page.publication
        else:
            return
        if group is not None:
            if (
                not isinstance(index, GedcomIndex)
                or offset
                or group not in index.groups
                or group == index.group
            ):
                return
            index = index.select(group)
        elif offset == self.offset or offset >= page.total or offset % GEDCOM_PAGE_SIZE:
            return
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(
                _("A previous search is still finishing. Try again shortly.")
            )
            return
        self.selection = ""
        self.offset = offset
        self.start_loading(index)
        if group is not None:
            self.all_results.set_active(False)

    def cb_search(self, button: Gtk.Button, offset: int) -> None:
        """Snapshot the local review on GTK; send only the separate query."""
        if (
            self.closed
            or self.token is not None
            or not self.consent.get_sensitive()
            or not self.consent.get_active()
        ):
            return
        method_id = self.method.get_active_id()
        if method_id is None or method_id not in _METHODS:
            return
        try:
            if not offset:
                self.cursors.clear()
            query = SearchQuery(
                method_id,
                cursor=self.cursors.get(offset, ""),
                index=_selected_filter(self.search_index),
                archive_code=self.archive_value(
                    TranscriptionLevel.ARCHIVES
                    if method_id == "transcriptions"
                    else ArchiveDirectory.ARCHIVES
                ),
                archive_number=self.archive_value(TranscriptionLevel.COLLECTIONS),
                inventory_number=self.archive_value(TranscriptionLevel.INVENTORIES),
                source_type=self.archive_value(ArchiveDirectory.SOURCES),
                archive_sort=_selected_filter(self.archive_order),
                exclude_archive=bool(
                    self.exclude_archive and self.exclude_archive.get_active()
                ),
                **{
                    key: entry.get_text().strip() for key, entry in self.entries.items()
                },
            )
            query.parameters(offset)
            access = None
            if self.key_field:
                method, entry = self.key_field
                access = CatalogueKey(method, entry.get_text())
            if query.method in KEYED_METHODS and (
                access is None or access.method != query.method
            ):
                raise ValidationError(
                    _("Enter a valid API key for the selected service.")
                )
            database, active = self.scope()
            if self.context is not None and self.context != (database, active):
                self.invalidate(_("Selection changed. Review the search fields again."))
                return
            review = SearchReview.capture(database, active) if active else None
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        except Exception:
            self.invalidate(
                _("The selected record could not be read. No search was sent.")
            )
            return
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(
                _("A previous search is still finishing. Try again shortly.")
            )
            return
        self.review, self.context = review, (database, active)
        self.listing = None
        self.selection = ""
        self.offset = offset
        self.start_loading(query, access)

    def cb_follow_up(self, button: Gtk.Button, hit: SearchHit, group: str = "") -> None:
        """Limit each follow-up request to a visible result and one explicit action."""
        if (
            self.token is not None
            or self.page is None
            or self.listing is not None
            or not self.consent.get_active()
            or not button.is_ancestor(self.detail)
            or self.selection != hit.record.identifier
            or not any(
                row is hit and state not in ("rejected", "ignored", "unavailable")
                for row, _result, state in self.rows
            )
            or not self.current()
        ):
            return
        request: WikiRelatives | SearchQuery | str
        if group in _RELATIVES and hit.record.provider == "WikiTree":
            request = WikiRelatives(hit.title, hit.record.identifier, group)
        elif not group and hit.archive_key:
            request = hit.archive_key
        elif not group and hit.transcription_id and not hit.transcript:
            request = SearchQuery("transcription_page", hit.transcription_id)
        else:
            return
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(
                _("A previous search is still finishing. Try again shortly.")
            )
            return
        self.listing = _Listing(
            self.page,
            self.selection,
            request if isinstance(request, WikiRelatives) else None,
            self.page_filters,
            self.all_results.get_active(),
        )
        self.selection = ""
        self.start_loading(request)

    def cb_back(self, button: Gtk.Button) -> None:
        """Return to the original listing and row without repeating the search."""
        if (
            self.listing is None
            or (button is not self.cancel and not button.is_ancestor(self.results))
            or not self.current()
        ):
            return
        if self.token is not None:
            self.token.set()
            self.token = None
        self.cancel.set_sensitive(False)
        self.search.set_sensitive(True)
        parent = self.listing
        self.listing = None
        self.page = None
        self.all_results.set_active(parent.include_hidden)
        self.page, self.selection = parent.page, parent.selection
        self.page_filters = parent.filters
        self.result_position = 0
        self.render()

    def start_loading(
        self,
        query: _SearchTask,
        access: CatalogueKey | None = None,
    ) -> None:
        """Use a reserved worker for one request, never an automatic follow-up."""
        self.token, self.page = Event(), None
        self.page_filters = _PageFilters()
        self.result_position = 0
        if self.listing:
            self.all_results.set_active(False)
        self.rows.clear()
        self.cited = None
        self.clear_comparison()
        _clear(self.results)
        _clear(self.detail)
        self.all_results.hide()
        self.search.set_sensitive(False)
        self.cancel.set_sensitive(True)
        if isinstance(query, (ArchiveDirectory, TranscriptionBrowse)):
            self.status.set_text(_("Loading a public list from Open Archives…"))
        elif isinstance(query, CatalogueKey):
            self.consent.set_sensitive(False)
            self.status.set_text(_("Listing your Genealogy Online publications…"))
        elif isinstance(query, SearchQuery) and query.method == "transcription_page":
            self.status.set_text(_("Reading the selected transcription…"))
        elif isinstance(query, GedcomShortlist):
            self.status.set_text(_("Checking the chart's GEDCOM for shared clues…"))
        elif isinstance(query, PublicationMatches):
            self.status.set_text(_("Reading matches from this download…"))
        elif isinstance(query, (GedcomSearch, GedcomIndex)):
            self.status.set_text(_("Comparing names in the local GEDCOM…"))
        elif isinstance(query, Path):
            self.status.set_text(_("Reading index locally…"))
        elif isinstance(query, WikiRelatives):
            self.status.set_text(_("Loading public relatives…"))
        elif isinstance(query, SearchQuery) and query.method == "genealogy_online":
            self.status.set_text(
                _("Reading the publication and comparing names locally…")
            )
        else:
            self.status.set_text(
                _("Loading participants…") if self.listing else _("Searching…")
            )
        try:
            Thread(
                target=_fetch,
                args=(
                    ref(self),
                    self.token,
                    query,
                    0 if self.listing else self.offset,
                    access,
                ),
                daemon=True,
            ).start()
        except RuntimeError:
            _WORKERS.release()
            self.invalidate(_("The search could not start."))

    def current(self) -> bool:
        """Never reuse a result when the person, tree or revision changed."""
        if self.closed:
            return False
        try:
            database, active = self.scope()
            if self.context == (database, active):
                if self.review:
                    self.review.require_current(database, active)
                    if (
                        self.file_clues is not None
                        and self.file_clues
                        != GedcomClues.capture(
                            self.review.local, HintSettings.current()
                        )
                    ) or (
                        self.branch_filter == "family"
                        and not HintSettings.current().compare_relatives
                    ):
                        self.invalidate(
                            _("Screening settings changed. Review the file again.")
                        )
                        return False
                return True
        except Exception:
            self.invalidate(
                _("The selected record is no longer available. Search again.")
            )
            return False
        self.invalidate(
            _("The person or tree changed. Search again to review results.")
        )
        return False

    def finish(self, token: Event, page: _SearchReply, error: str) -> None:
        """Receive one still-current result from the worker."""
        if token is not self.token or token.is_set() or not self.current():
            return
        self.token = None
        self.cancel.set_sensitive(False)
        self.consent.set_sensitive(
            not isinstance(page, PublicationOptions) or not page.choices
        )
        if isinstance(page, ArchiveOptions):
            self.show_directory(page)
            self.search.set_sensitive(self.consent.get_active())
            return
        if isinstance(page, PublicationOptions):
            self.show_publications(page)
            return
        if isinstance(page, FreeBMDIndex):
            self.show_columns(page)
            return
        self.search.set_sensitive(self.consent.get_active())
        self.page = page
        if page is None:
            if self.method.get_active_id() == "gedcom":
                if self.reviewing_branch and self.branch:
                    self.branch.reset(error)
                self.invalidate(error)
                return
            if self.listing:
                self.cb_back(self.cancel)
            self.status.set_text(error)
            return
        if page.next_offset is not None and page.next_cursor:
            previous = {
                index: value
                for index, value in self.cursors.items()
                if index <= self.offset
            }
            if page.next_cursor in previous.values():
                self.invalidate(
                    _("The service repeated a page. Narrow the search and try again.")
                )
                return
            previous[page.next_offset] = page.next_cursor
            self.cursors = previous
        self.render()
        if (
            page.gedcom
            or page.publication
            or self.listing
            or self.method.get_active_id() == "transcription_page"
        ) and self.get_mapped():
            window = self.get_toplevel()
            if isinstance(window, Gtk.Window) and window.get_focus() is None:
                self.results.child_focus(Gtk.DirectionType.TAB_FORWARD)
                target = window.get_focus()
                if target and target.is_ancestor(self.results):
                    _focus_result(target)

    def cb_filter(self, button: Gtk.CheckButton) -> None:
        """Restore hidden candidates without querying the service again."""
        if self.page and self.current():
            self.render()

    def cb_clear_page_filters(self, button: Gtk.Button) -> None:
        """Clear local filters only; never reveal dismissed records by default."""
        if button.is_ancestor(self.results) and self.current():
            self.page_filters = _PageFilters()
            self.render()

    def render(self) -> None:
        """Apply native screening settings without writing provider payloads."""
        page = self.page
        if page is None:
            return
        window = self.get_toplevel()
        focus = window.get_focus() if isinstance(window, Gtk.Window) else None
        restore_focus = focus is not None and any(
            focus.is_ancestor(area)
            for area in (self.results, self.detail, self.comparison)
        )
        self.clear_comparison()
        _clear(self.results)
        _clear(self.detail)
        settings = HintSettings.current()
        local = self.review.local if self.review else None
        assessed = [assess_hint(local, hit.record, settings) for hit in page.hits]
        hits = {hit.record.identifier: hit for hit in page.hits}
        self.rows = []
        errors = False
        for result in order_hints(assessed, settings):
            hit = hits[result["identifier"]]
            try:
                state = self.review.decision(hit) if self.review else ""
            except (OSError, ValueError, TypeError, KeyError):
                state = "unavailable"
                errors = True
            if not local or visible_hint(
                result,
                settings,
                dismissed=state in ("ignored", "rejected"),
                include_hidden=self.all_results.get_active(),
            ):
                self.rows.append((hit, result, state))
        message = _(
            "Found: %(total)d · On this page: %(shown)d · Hidden: %(hidden)d · Unavailable or repeated: %(omitted)d"
        ) % {
            "total": page.total,
            "shown": len(self.rows),
            "hidden": len(page.hits) - len(self.rows),
            "omitted": page.omitted,
        }
        if self.method.get_active_id() in ("gedcom", "genealogy_online"):
            message = _(
                "Found: %(total)d · On this page: %(shown)d · Hidden: %(hidden)d"
            ) % {
                "total": page.total,
                "shown": len(self.rows),
                "hidden": len(page.hits) - len(self.rows),
            }
        if self.branch_filter == "year" and page.gedcom:
            message = (
                _("Shared birth or death year only. Other facts may conflict.")
                + " "
                + message
            )
        elif self.branch_filter == "family" and page.gedcom:
            message = (
                _("Shared relative name and role only. Other facts may conflict.")
                + " "
                + message
            )
        if page.gedcom and page.gedcom.groups:
            self.show_gedcom_groups(page.gedcom)
        if not page.total and page.gedcom and page.gedcom.groups:
            message = _(
                "No exact name matches. You can review different names separately."
            )
        elif not page.total and self.branch_filter == "other":
            message = _("No eligible record shares both a year and a relative.")
        elif not page.total:
            message = _("No records found. Try a different spelling or fewer details.")
        elif (
            not self.listing
            and self.method.get_active_id() != "publication_people"
            and page.next_offset is None
            and self.offset + len(page.hits) + page.omitted < page.total
        ):
            message += " " + _(
                "More records may exist. Narrow the search to see other results."
            )
        if (
            self.method.get_active_id() in ARCHIVE_EVENTS
            and page.total
            and not self.listing
        ):
            message += " " + _(
                "Check the event, place and roles in the original record. Search filters are not evidence about a person."
            )
        if self.method.get_active_id() == "geni_search" and page.total:
            message += " " + _(
                "First page only. Narrow the name to refine the search. A shared name does not establish identity."
            )
        if self.method.get_active_id() in ("gedcom", "genealogy_online"):
            if page.total > len(page.hits) and page.hits:
                message += "\n" + _("Matches %(start)d–%(end)d in file order.") % {
                    "start": self.offset + 1,
                    "end": self.offset + len(page.hits),
                }
            if page.publication:
                message += " " + _("Changing pages does not download the file again.")
            message += "\n" + _(
                "Local preview only. Records need an explicit death date before this year. Restricted or ambiguous entries are skipped. Only direct family links in the file are checked."
            )
        choice_title = _("Search results")
        if self.listing or self.method.get_active_id() == "archive_record":
            if self.listing:
                self.results.pack_start(
                    _button(_("Back to listings"), self.cb_back), False, False, 0
                )
            relatives = self.listing.relatives if self.listing else None
            if self.method.get_active_id() == "transcriptions":
                choice_title = _("Transcription page")
                heading = _("Selected page")
                guidance = _(
                    "The page text stays in this view. Return to the listings without sending another search."
                )
            elif relatives:
                choice_title = _("WikiTree relatives")
                heading = _("%(group)s · WikiTree profile %(key)s") % {
                    "group": _RELATIVES[relatives.group],
                    "key": relatives.key,
                }
                guidance = _(
                    "Compare a relative with the selected person in your tree. The relationship is a lead only. Adding a citation will not link the two people."
                )
                if not page.total:
                    message = _("WikiTree returned no profiles for this group.")
                if relatives.group in ("Ancestors", "Descendants"):
                    guidance += " " + _(
                        "One page of up to 100 profiles. Branches stop at unavailable, private or living people. This is not a complete pedigree."
                    )
            else:
                choice_title = _("Record participants")
                heading = _("People in this record")
                guidance = _(
                    "Choose a participant to compare. The event describes the record, not necessarily this person's birth or death."
                )
                if not page.total:
                    message = _("The record lists no participants.")
            self.results.pack_start(_label(heading, True), False, False, 0)
            self.results.pack_start(_label(guidance), False, False, 0)
        if errors:
            message += " " + _(
                "Some decisions could not be read. Those results are view-only."
            )
        self.cited = None
        review = self.review
        if review and self.rows:
            try:
                cited = review.cited_ids(
                    *self.scope(), tuple(row[0] for row in self.rows)
                )
            except Exception:
                cited = None
                message += " " + _(
                    "Could not check existing citations. Compare the records, then review the person's sources before trying again."
                )
            if self.page is not page or self.review is not review or not self.current():
                return
            self.cited = cited
        self.status.set_text(message)
        self.all_results.set_visible(bool(local and page.hits))
        target: Gtk.Widget = self.all_results
        if self.rows or self.page_filters.active:
            target = self.show_result_browser(choice_title)
        else:
            self.selection = ""
            self.result_position = 0
        if self.page is not page:
            return
        if not self.listing:
            pages = _actions()
            snapshot = page.gedcom or page.publication
            navigate = self.cb_gedcom_page if snapshot else self.cb_search
            page_size = GEDCOM_PAGE_SIZE if snapshot else PAGE_SIZE
            if self.offset:
                pages.add(
                    _button(_("Previous page"), navigate, self.offset - page_size)
                )
            if page.next_offset is not None:
                pages.add(_button(_("Next page"), navigate, page.next_offset))
            self.results.pack_start(pages, False, False, 0)
            if snapshot and page.total > 2 * GEDCOM_PAGE_SIZE:
                self.show_page_jump(page.total)
        self.results.show_all()
        if restore_focus and target.get_mapped():
            _focus_result(target)

    def show_page_jump(self, total: int) -> None:
        """Offer direct keyboard navigation only for locally screened matches."""
        count = (total + GEDCOM_PAGE_SIZE - 1) // GEDCOM_PAGE_SIZE
        number = self.offset // GEDCOM_PAGE_SIZE + 1
        title = _("Page %(number)d of %(count)d") % {"number": number, "count": count}
        prompt = _label(title)
        prompt.get_accessible().set_role(Atk.Role.STATUSBAR)
        entry = Gtk.Entry()
        entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
        entry.set_width_chars(6)
        entry.set_size_request(-1, 44)
        entry.set_text(str(number))
        entry.get_accessible().set_name(_("GEDCOM page number"))
        entry.get_accessible().set_description(title)
        prompt.set_mnemonic_widget(entry)

        def cb_jump(widget: Gtk.Widget) -> None:
            """Reject invalid input without leaving the current review."""
            if not entry.is_ancestor(self.results):
                return
            value = entry.get_text().strip()
            if not (
                len(value) <= len(str(count))
                and value.isdecimal()
                and 1 <= int(value) <= count
            ):
                message = _("Enter a page number from 1 to %d.") % count
                prompt.set_text(message)
                entry.get_accessible().set_description(message)
                _focus_result(entry)
                entry.select_region(0, -1)
                return
            prompt.set_text(title)
            entry.get_accessible().set_description(title)
            self.cb_gedcom_page(widget, (int(value) - 1) * GEDCOM_PAGE_SIZE)

        entry.connect("activate", cb_jump)
        controls = _actions()
        controls.add(prompt)
        controls.add(entry)
        controls.add(_button(_("Go to page"), cb_jump))
        self.results.pack_start(controls, False, False, 0)

    def show_gedcom_groups(self, index: GedcomIndex) -> None:
        """Offer whole-file offsets separately from the current page and its decisions."""
        heading = _("Across the file · %s") % _GEDCOM_GROUPS[index.group]
        self.results.pack_start(_label(heading, True), False, False, 0)
        if index.group == GedcomGroup.OTHER:
            guidance = _(
                "The names differ. The same record shares a birth or death year and a relative's name in the same role. Check the original before deciding."
            )
        else:
            guidance = _(
                "Compare the same birth or death year, or a parent, partner or child with the same name and role. Counts include hidden results."
            )
        self.results.pack_start(_label(guidance), False, False, 0)
        actions = _actions()
        actions.set_max_children_per_line(2)
        for group, positions in index.groups.items():
            if group != index.group:
                title = _("%(group)s: %(count)d") % {
                    "group": _GEDCOM_GROUPS[group],
                    "count": len(positions),
                }
                actions.add(_button(title, self.cb_gedcom_page, 0, group))
        self.results.pack_start(actions, False, False, 0)

    def show_result_browser(self, title: str) -> Gtk.Widget:
        """Browse locally and return the keyboard target for a rebuilt page."""
        browser = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        browser.get_style_context().add_class("gramps-result-browser")
        self.results.pack_start(browser, False, False, 0)
        position = _label("", True)
        position.get_accessible().set_role(Atk.Role.STATUSBAR)
        browser.pack_start(position, False, False, 0)
        choice = _combo(title)
        filters = self.page_filters
        search = Gtk.SearchEntry()
        search.set_text(filters.text)
        search.set_width_chars(12)
        search.set_size_request(-1, 44)
        search.get_accessible().set_name(_("Filter results on this page locally"))
        search.set_tooltip_text(
            _(
                "Find names, relatives, dates, places, references or decisions. Filtering clears the comparison. Nothing is sent."
            )
        )
        prompt = _label(_("Filter this page locally"))
        prompt.set_mnemonic_widget(search)
        controls = _actions()
        controls.set_max_children_per_line(2)
        previous = _button(_("Previous result"), self.cb_step_result, choice, -1)
        following = _button(_("Next result"), self.cb_step_result, choice, 1)
        controls.add(previous)
        controls.add(following)
        if len(self.rows) <= 1:
            controls.set_no_show_all(True)
        if len(self.rows) <= 1 and not filters.text:
            search.set_no_show_all(True)
            prompt.set_no_show_all(True)
        browser.pack_start(prompt, False, False, 0)
        browser.pack_start(search, False, False, 0)
        shared = _check(_("Only results with a matching relative"))
        shared.set_active(filters.relatives)
        shared.set_tooltip_text(
            _(
                "Show results on this page with a matching parent, partner or child name. This does not prove a relationship."
            )
        )
        browser.pack_start(shared, False, False, 0)
        cited = self.cited or frozenset()
        hide_cited = None
        if filters.hide_cited or (cited and len(cited) < len(self.rows)):
            hide_cited = _check(_("Hide records already cited for this person"))
            hide_cited.set_active(filters.hide_cited)
            browser.pack_start(hide_cited, False, False, 0)
        pending = _check(_("New or reopened results only"))
        pending.set_active(filters.pending)
        pending.set_tooltip_text(
            _(
                "Hide deferred, ignored, rejected and unreadable decisions on this page. Citation status is separate."
            )
        )
        if not filters.pending and not (
            self.review and self.review.history and len(self.rows) > 1
        ):
            pending.set_no_show_all(True)
        browser.pack_start(pending, False, False, 0)
        clear = _button(_("Clear page filters"), self.cb_clear_page_filters)
        clear.set_no_show_all(True)
        browser.pack_start(clear, False, False, 0)
        browser.pack_start(choice, False, False, 0)
        browser.pack_start(controls, False, False, 0)
        labels = []
        family_matches = set()
        for number, (hit, assessment, state) in enumerate(self.rows, 1):
            name = " · ".join(dict.fromkeys((*hit.record.names, hit.title)))
            if hit.record.provider == "Geni":
                name = f"{name} · {hit.record.identifier}"
            terms = [
                name,
                hit.locator,
                *hit.excerpts,
                *(fact.value for fact in hit.record.facts),
            ]
            if hit.gedcom_snapshot:
                terms.extend(relative for _role, relative in hit.record.relatives)
                if any(
                    "relative:" + role in assessment["claims"] for role in FAMILY_LABELS
                ):
                    family_matches.add(hit.record.identifier)
                    name += " · " + _("Shared relative name")
            if self.review:
                terms.extend((LABELS[assessment["outcome"]], _DECISIONS.get(state, "")))
            if hit.record.identifier in cited:
                name += " · " + _("Already cited")
                terms.append(_("Already cited"))
            labels.append((f"{number}. {name}", " ".join(terms).casefold()))
        if not filters.relatives and (
            not family_matches or len(family_matches) == len(self.rows)
        ):
            shared.set_no_show_all(True)

        def cb_position(combo: Gtk.ComboBoxText) -> None:
            """Announce the list position separately from the stable result number."""
            index = combo.get_active()
            count = len(combo.get_model())
            previous.set_sensitive(index > 0)
            following.set_sensitive(0 <= index < count - 1)
            combo.set_sensitive(index >= 0)
            combo.set_tooltip_text(combo.get_active_text())
            if index < 0:
                position.set_text(
                    _("No matches on this page. Clear the filter to see all results.")
                )
            else:
                position.set_text(
                    _("%(title)s · %(current)d of %(total)d")
                    % {"title": title, "current": index + 1, "total": count}
                )

        def cb_narrow(widget: Gtk.Widget, preferred: int = 0) -> None:
            """Withdraw old actions before applying a local visibility change."""
            if not choice.is_ancestor(self.results):
                return
            self.clear_comparison()
            _clear(self.detail)
            selected = self.selection
            self.selection = ""
            current = _PageFilters(
                search.get_text(),
                shared.get_active(),
                hide_cited is not None and hide_cited.get_active(),
                pending.get_active(),
            )
            self.page_filters = current
            clear.set_visible(current.active)
            terms = current.text.casefold().split()
            with choice.handler_block(handler):
                choice.remove_all()
                active = preferred
                for index, (label, values) in enumerate(labels):
                    hit, _assessment, state = self.rows[index]
                    identifier = hit.record.identifier
                    if current.relatives and identifier not in family_matches:
                        continue
                    if current.hide_cited and (
                        self.cited is None or identifier in cited
                    ):
                        continue
                    if current.pending and state not in ("", "reopened"):
                        continue
                    if all(term in values for term in terms):
                        if identifier == selected:
                            active = len(choice.get_model())
                        choice.append(str(index), label)
            count = len(choice.get_model())
            if count:
                choice.set_active(min(active, count - 1))
            else:
                self.result_position = 0
                cb_position(choice)

        choice.connect("changed", cb_position)
        handler = choice.connect("changed", self.cb_result)
        search.connect("changed", cb_narrow)
        shared.connect("toggled", cb_narrow)
        if hide_cited is not None:
            hide_cited.connect("toggled", cb_narrow)
        pending.connect("toggled", cb_narrow)
        search.connect("activate", self.cb_step_result, choice, 1)
        cb_narrow(search, self.result_position)
        return choice if choice.get_active() >= 0 else clear

    def cb_step_result(
        self, widget: Gtk.Widget, choice: Gtk.ComboBoxText, step: int
    ) -> None:
        """Never issue another page request when stepping past a boundary."""
        if choice.is_ancestor(self.results):
            target = choice.get_active() + step
            if 0 <= target < len(choice.get_model()):
                choice.set_active(target)

    def cb_result(self, combo: Gtk.ComboBoxText) -> None:
        """Show the original description and the local comparison as distinct columns."""
        key = combo.get_active_id()
        if not combo.is_ancestor(self.results) or not key or not key.isdecimal():
            return
        index = int(key)
        if index >= len(self.rows) or not self.current():
            return
        _clear(self.detail)
        hit, result, state = self.rows[index]
        self.selection = hit.record.identifier
        self.result_position = combo.get_active()
        self.detail.pack_start(_label(hit.title, True), False, False, 0)
        if hit.transcript:
            self.detail.pack_start(transcription_reader(hit), False, False, 0)
        elif hit.excerpts:
            self.detail.pack_start(
                _label(_("Transcription excerpts · check against the original"), True),
                False,
                False,
                0,
            )
            for fragment in hit.excerpts:
                excerpt = _label(fragment)
                excerpt.set_selectable(True)
                self.detail.pack_start(excerpt, False, False, 0)
        can_expand = not self.listing and state not in (
            "ignored",
            "rejected",
            "unavailable",
        )
        if can_expand and hit.record.provider == "WikiTree":
            self.detail.pack_start(
                _label(_("Find public relatives"), True), False, False, 0
            )
            self.detail.pack_start(
                _label(
                    _(
                        "Choose a group to send only this profile ID and the group to WikiTree: %s"
                    )
                    % hit.title
                ),
                False,
                False,
                0,
            )
            groups = _actions()
            for group, caption in _RELATIVES.items():
                groups.add(_button(caption, self.cb_follow_up, hit, group))
            self.detail.pack_start(groups, False, False, 0)
        elif can_expand and hit.transcription_id and not hit.transcript:
            self.detail.pack_start(
                _label(
                    _("Reading this page sends only its ID to Open Archives: %s")
                    % hit.transcription_id
                ),
                False,
                False,
                0,
            )
            self.detail.pack_start(
                _button(_("Read full transcription"), self.cb_follow_up, hit),
                False,
                False,
                0,
            )
        elif (
            can_expand
            and hit.archive_key
            and self.method.get_active_id() != "archive_record"
        ):
            self.detail.pack_start(
                _label(
                    _(
                        "Loading participants sends only this record key to Open Archives: %s"
                    )
                    % hit.archive_key
                ),
                False,
                False,
                0,
            )
            self.detail.pack_start(
                _button(_("Load participants"), self.cb_follow_up, hit), False, False, 0
            )
        comparison = (
            comparison_board(self.review.local, hit.record)
            if self.review
            else self.column(hit.record)
        )
        self.detail.pack_start(comparison, False, False, 0)
        if hit.gedcom_snapshot and hit.record.relatives:
            self.detail.pack_start(
                _label(
                    _(
                        "Only eligible relatives linked both ways are shown. Roles do not establish marriage or biological parentage. Missing names are not evidence against a match."
                    )
                ),
                False,
                False,
                0,
            )
        if not hit.has_public_link:
            heading = (
                _("GEDCOM snapshot · private citation preview")
                if hit.gedcom_snapshot
                else (
                    _("Index row · private citation preview")
                    if hit.local_index
                    else _("Archives Portal Europe · catalogue reference")
                )
            )
            self.detail.pack_start(_label(heading, True), False, False, 0)
            reference = _label(hit.locator)
            reference.set_selectable(True)
            self.detail.pack_start(reference, False, False, 0)
            if hit.portal_reference:
                self.detail.pack_start(
                    _link(
                        "https://www.archivesportaleurope.net/",
                        _("Open Archives Portal Europe"),
                    ),
                    False,
                    False,
                    0,
                )
        else:
            link = _link(hit.locator, _("Inspect original listing"))
            self.detail.pack_start(link, False, False, 0)
        if self.review is None:
            self.detail.pack_start(
                _label(
                    _("Select a person and reopen the file to compare or cite a row.")
                    if hit.local_index
                    else _(
                        "Select a person and search again to compare or cite this result."
                    )
                ),
                False,
                False,
                0,
            )
        else:
            headline = " · ".join(
                (
                    LABELS[result["outcome"]],
                    _DECISIONS.get(state, _("Decision unavailable")),
                )
            )
            self.detail.pack_start(_label(headline, True), False, False, 0)
            if self.cited and hit.record.identifier in self.cited:
                self.detail.pack_start(
                    _label(
                        _(
                            "Already cited for this person. A citation does not establish identity."
                        ),
                        True,
                    ),
                    False,
                    False,
                    0,
                )
            for reason in (*result["matches"], *result["conflicts"]):
                self.detail.pack_start(_label(reason), False, False, 0)
            if hit.record.provider == "Genealogy Online GEDCOM":
                notice = _(
                    "A name match is not proof of identity. A private citation saves the publication ID, file fingerprint and record ID, not the token, downloaded tree or personal facts."
                )
            elif hit.record.provider == "GEDCOM":
                notice = _(
                    "A lead is not proof of identity. Keep the original file. A private citation saves its fingerprint and record ID, not the path, personal facts or documents."
                )
            elif hit.local_index:
                notice = _(
                    "Check every field. Adding a private citation copies the displayed index row, including any third-party details, but does not change personal facts. Decisions stay local."
                )
            elif hit.transcription_id:
                notice = _(
                    "Check the original. A private citation saves the page title and link, not the transcription or personal facts. Decisions apply to this version only."
                )
            elif hit.portal_reference:
                notice = _(
                    "A private citation saves the listing title and reference, not personal facts. Check the original with the holding archive. Decisions stay local."
                )
            else:
                notice = _(
                    "A lead is not proof of identity. A private citation adds the catalogue link, not facts. Reject, ignore and defer only affect this person's local review."
                )
            self.detail.pack_start(_label(notice), False, False, 0)
            if state != "unavailable":
                self.add_decisions(hit, state)
        self.detail.show_all()

    @staticmethod
    def column(record: HintRecord, *, family: bool = False) -> Gtk.Box:
        """Keep equivalent fields in the same order on both sides."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        box.get_style_context().add_class("gramps-person-card")
        box.pack_start(_label(record.provider, True), False, False, 0)
        values = {_("Names"): list(record.names)}
        for claim, title in CLAIM_LABELS.items():
            if claim != "occupation" or any(
                fact.claim == claim for fact in record.facts
            ):
                values[title] = [
                    fact.value
                    for fact in record.facts
                    if fact.claim == claim and fact.value
                ]
        if family or record.provider in GEDCOM_PROVIDERS:
            for role, caption in FAMILY_LABELS.items():
                if names := record.family_names(role):
                    values[caption] = list(names)
        for caption, entries in values.items():
            text = "; ".join(entries) or _("Not supplied")
            box.pack_start(
                _label(_("%(field)s: %(value)s") % {"field": caption, "value": text}),
                False,
                False,
                0,
            )
        return box

    def add_decisions(self, hit: SearchHit, state: str) -> None:
        """Keep private evidence consent separate from search and identity."""
        review = self.review
        if review is None:
            return
        actions = _actions()
        if review.history:
            if state in ("ignored", "rejected", "deferred"):
                actions.add(_button(_("Reopen"), self.cb_decide, hit, "reopened"))
            if state not in ("ignored", "rejected"):
                for title, action in (
                    (_("Defer"), "deferred"),
                    (_("Reject"), "rejected"),
                    (_("Ignore"), "ignored"),
                ):
                    if state != action:
                        actions.add(_button(title, self.cb_decide, hit, action))
        self.detail.pack_start(actions, False, False, 0)
        if state in ("ignored", "rejected"):
            return
        if len(self.rows) > 1:
            select = _check(_("Select for comparison"))
            select.set_active(hit.record.identifier in self.selected)
            select.set_sensitive(
                select.get_active() or len(self.selected) < MAX_COMPARISON
            )
            select.connect("toggled", self.cb_select, hit)
            self.detail.pack_start(select, False, False, 0)
        if review.database.readonly or review.revision is None:
            self.detail.pack_start(
                _label(_("This tree is view-only for evidence attachment.")),
                False,
                False,
                0,
            )
            return
        if self.cited is None or hit.record.identifier in self.cited:
            return
        confirm = _check(_("I reviewed this source"))
        accept = _button(_("Add private citation"), self.cb_cite, hit, confirm)
        confirm.bind_property(
            "active", accept, "sensitive", GObject.BindingFlags.SYNC_CREATE
        )
        self.detail.pack_start(confirm, False, False, 0)
        self.detail.pack_start(accept, False, False, 0)

    def clear_comparison(self) -> None:
        """Retire the entire selection and all individual confirmations."""
        self.selected.clear()
        _clear(self.comparison)

    def cb_clear_comparison(self, button: Gtk.Button) -> None:
        """Restore the current result without requesting a new page."""
        if button.is_ancestor(self.comparison) and self.current():
            self.render()

    def cb_select(self, button: Gtk.CheckButton, hit: SearchHit) -> None:
        """Compare only visible records in this page and review generation."""
        if not (
            self.review
            and button.is_ancestor(self.detail)
            and self.selection == hit.record.identifier
            and self.current()
        ):
            return
        if button.get_active():
            if len(self.selected) >= MAX_COMPARISON:
                button.set_active(False)
                return
            self.selected.add(self.selection)
        else:
            self.selected.discard(self.selection)
        _clear(self.comparison)
        if not self.selected:
            return
        self.comparison.pack_start(
            _label(_("Compare records on this page"), True), False, False, 0
        )
        self.comparison.pack_start(
            _label(
                _(
                    "Choose up to %d results from the list. Changing pages, filters or review decisions clears the comparison."
                )
                % MAX_COMPARISON
            ),
            False,
            False,
            0,
        )
        clear = _button(_("Clear comparison"), self.cb_clear_comparison)
        self.comparison.pack_start(clear, False, False, 0)
        if len(self.selected) > 1:
            self.show_comparison(self.review)
        else:
            remaining = next(
                row
                for row, _assessment, _state in self.rows
                if row.record.identifier in self.selected
            )
            self.comparison.pack_start(_label(remaining.title), False, False, 0)
        self.comparison.show_all()

    def show_comparison(self, review: SearchReview) -> None:
        """Rebuild plain-text cards and withdraw consent whenever membership changes."""
        cards = _actions()
        cards.set_max_children_per_line(MAX_COMPARISON + 1)
        cards.set_homogeneous(True)
        include_family = any(
            hit.gedcom_snapshot and hit.record.relatives
            for hit, _assessment, _state in self.rows
            if hit.record.identifier in self.selected
        )
        cards.add(self.column(review.local, family=include_family))
        selected = [
            hit
            for hit, _assessment, _state in self.rows
            if hit.record.identifier in self.selected
        ]
        repeated = any(
            hit.cites(other.locator)
            for position, hit in enumerate(selected)
            for other in selected[:position]
        )
        already_cited = self.selected.intersection(self.cited or ())
        confirmations = []
        writable = (
            not review.database.readonly
            and review.revision is not None
            and self.cited is not None
            and not repeated
            and not already_cited
        )
        for number, (hit, assessment, state) in enumerate(self.rows, 1):
            if hit.record.identifier not in self.selected:
                continue
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.pack_start(_label(_("Result %d") % number, True), False, False, 0)
            card.pack_start(_label(hit.title), False, False, 0)
            if hit.record.identifier in already_cited:
                card.pack_start(_label(_("Already cited"), True), False, False, 0)
            if hit.record.facts or hit.record.names:
                card.pack_start(self.column(hit.record), False, False, 0)
            card.pack_start(
                _label(LABELS[assessment["outcome"]], True), False, False, 0
            )
            for reason in (*assessment["matches"], *assessment["conflicts"]):
                card.pack_start(_label(reason), False, False, 0)
            reference = _label(hit.locator)
            reference.set_selectable(True)
            card.pack_start(reference, False, False, 0)
            if hit.has_public_link:
                card.pack_start(
                    _link(hit.locator, _("Open result %d") % number), False, False, 0
                )
            if writable and state not in ("ignored", "rejected", "unavailable"):
                confirm = _check(_("I reviewed result %d") % number)
                confirmations.append(confirm)
                card.pack_start(confirm, False, False, 0)
            cards.add(card)
        self.comparison.pack_start(cards, False, False, 0)
        if already_cited or repeated:
            self.comparison.pack_start(
                _label(
                    _(
                        "To add citations together, deselect records already cited for this person."
                    )
                    if already_cited
                    else _(
                        "Several results refer to the same record. Select only one of them to add a citation."
                    )
                ),
                False,
                False,
                0,
            )
        if len(confirmations) != len(self.selected):
            return
        self.comparison.pack_start(
            _label(
                _(
                    "Check every person. Save the file fingerprint and selected record IDs as private citations in one undo step, without importing facts."
                )
                if selected[0].gedcom_snapshot
                else (
                    _(
                        "Review every selected row, including third-party details. Add the displayed rows as private citations in one undo step without changing personal facts."
                    )
                    if selected[0].local_index
                    else _(
                        "Review every selected listing. Add private citations in one undo step without changing personal facts or relationships."
                    )
                )
            ),
            False,
            False,
            0,
        )
        checks = tuple(confirmations)
        save = _button(
            _("Add selected private citations"),
            self.cb_cite_group,
            tuple(selected),
            checks,
        )
        save.set_sensitive(False)
        for check in checks:
            check.connect("toggled", self.cb_group_consent, save, checks)
        self.comparison.pack_start(save, False, False, 0)

    def cb_group_consent(
        self,
        check: Gtk.CheckButton,
        save: Gtk.Button,
        checks: tuple[Gtk.CheckButton, ...],
    ) -> None:
        """Require explicit approval for every record currently displayed."""
        if check.is_ancestor(self.comparison):
            save.set_sensitive(all(item.get_active() for item in checks))

    def cb_cite_group(
        self,
        button: Gtk.Button,
        hits: tuple[SearchHit, ...],
        checks: tuple[Gtk.CheckButton, ...],
    ) -> None:
        """Reject detached controls, withdrawn approvals and superseded snapshots."""
        if (
            button.is_ancestor(self.comparison)
            and 2 <= len(hits) == len(checks)
            and {hit.record.identifier for hit in hits} == self.selected
            and all(
                check.is_ancestor(self.comparison) and check.get_active()
                for check in checks
            )
            and self.current()
        ):
            self.save_evidence(hits)

    def cb_decide(self, button: Gtk.Button, hit: SearchHit, action: str) -> None:
        """Apply only to the visible record, without changing the tree."""
        review = self.review
        if (
            review is None
            or self.selection != hit.record.identifier
            or not button.is_ancestor(self.detail)
            or not self.current()
        ):
            return
        try:
            review.decide(*self.scope(), hit, action)
        except Exception:
            if self.review is review:
                self.invalidate(
                    _(
                        "Could not save the local review decision. Review the results again."
                    )
                )
            return
        if self.review is not review or not self.current():
            return
        saved = _("Local decision saved: %s") % _DECISIONS[action]
        try:
            self.render()
        except Exception:
            if self.review is not review:
                return
            self.invalidate(
                saved
                + "\n"
                + _(
                    "Could not refresh the results. Search again to see the saved decision."
                )
            )
        else:
            if self.review is not review:
                return
            self.status.set_text(saved + "\n" + self.status.get_text())
        if self.on_decision:
            try:
                self.on_decision()
            except Exception:
                if self.review is review:
                    self.status.set_text(
                        self.status.get_text()
                        + "\n"
                        + _(
                            "Could not refresh the chart. Reopen it to see the saved decision."
                        )
                    )

    def cb_cite(
        self, button: Gtk.Button, hit: SearchHit, confirm: Gtk.CheckButton
    ) -> None:
        """Retire the snapshot after a write; never retry an ambiguous commit."""
        if not (
            self.review
            and self.selection == hit.record.identifier
            and confirm.get_active()
            and button.is_ancestor(self.detail)
            and self.current()
        ):
            return
        self.save_evidence((hit,))

    def save_evidence(self, hits: tuple[SearchHit, ...]) -> None:
        """Share the transaction and ambiguous-write handling across both actions."""
        if self.review is None:
            return
        try:
            self.review.cite_many(*self.scope(), hits)
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        except Exception:
            self.invalidate(
                _(
                    "Could not confirm the citation. Check the person's sources before retrying."
                )
            )
            return
        if not self.closed:
            self.invalidate(
                _("Private citation added. Use Undo to remove it.")
                if len(hits) == 1
                else _("Private citations added. Use Undo to remove the group.")
            )


# -------------------------------------------------------------------------
# EchoPanel
# -------------------------------------------------------------------------
class EchoPanel(Gtk.Box):
    """Require separate local review, transmission and browser actions."""

    def __init__(self, dbstate: DbState, uistate: DisplayState) -> None:
        """Do not read a person or request a URL when showing the directory."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dbstate, self.uistate = dbstate, uistate
        self.preview: EchoPreview | None = None
        self.pending: Event | None = None
        self.viewer = ""
        self.expiry = 0.0
        self.closed = False
        self.pack_start(_label(_("Temporary online diagram"), True), False, False, 0)
        self.pack_start(
            _label(
                _(
                    "Preview the selected person and up to two generations of birth parents from their main families. Only public names with a public, dated death before this year qualify. Dates, sources and local IDs are not sent."
                )
            ),
            False,
            False,
            0,
        )
        self.prepare = _button(_("Preview locally"), self.cb_prepare)
        self.pack_start(self.prepare, False, False, 0)
        self.status = _label("")
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        self.pack_start(self.status, False, False, 0)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.content, False, False, 0)
        self.history = uistate.get_history("Person")
        self.subscription = (
            self.history.connect("active-changed", self.cb_reset)
            if self.history
            else None
        )
        self.signals = [
            dbstate.connect(signal, self.cb_reset)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("destroy", self.cb_destroy)

    def cb_reset(self, *args: Any) -> None:
        """Retire the preview and link without suggesting the request can be recalled."""
        if self.closed:
            return
        if self.pending:
            self.pending.set()
        self.pending = None
        self.preview = None
        self.viewer = ""
        self.prepare.set_sensitive(True)
        _clear(self.content)
        self.status.set_text("")

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Keep stale links and worker responses out of the next selection."""
        self.cb_reset()
        self.closed = True
        if self.history and self.subscription is not None:
            self.history.disconnect(self.subscription)
        for signal in self.signals:
            self.dbstate.disconnect(signal)

    def cb_prepare(self, button: Gtk.Button) -> None:
        """Show the complete, immutable outgoing GEDCOM as plain text."""
        if self.pending or self.closed:
            return
        self.cb_reset()
        try:
            preview = EchoPreview.capture(
                self.dbstate.db, self.uistate.get_active("Person") or None
            )
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        except Exception:
            self.status.set_text(
                _("Could not prepare the selected branch. Nothing was sent.")
            )
            return
        self.preview = preview
        self.status.set_text(_("Local preview only. Nothing has been sent."))
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(preview.text)
        view.get_accessible().set_name(_("Exact GEDCOM for Family Echo"))
        scrolling = Gtk.ScrolledWindow()
        scrolling.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolling.set_min_content_height(180)
        scrolling.add(view)
        self.content.pack_start(scrolling, False, False, 0)
        self.content.pack_start(
            _label(
                _(
                    "Family Echo says its viewer link lasts 24 hours and it keeps the data for up to 7 days. Anyone with the link may see it. Clearing this panel does not delete a sent diagram or browser history."
                )
            ),
            False,
            False,
            0,
        )
        consent = _check(
            _(
                "I reviewed these names and relationships and have permission to share them with Family Echo."
            )
        )
        self.content.pack_start(consent, False, False, 0)
        actions = _actions()
        send = _button(_("Send once"), self.cb_send, consent, preview)
        consent.bind_property(
            "active", send, "sensitive", GObject.BindingFlags.SYNC_CREATE
        )
        actions.add(send)
        actions.add(_button(_("Clear preview"), self.cb_reset))
        self.content.pack_start(actions, False, False, 0)
        self.content.show_all()
        view.grab_focus()

    def current_text(self) -> str:
        """Revalidate the same person before sending, displaying or opening a link."""
        if not self.closed and self.preview:
            try:
                return self.preview.reviewed_text(
                    self.dbstate.db, self.uistate.get_active("Person") or None
                )
            except Exception:
                self.cb_reset()
                self.status.set_text(_("The selection changed. Prepare a new preview."))
        return ""

    def cb_send(
        self, button: Gtk.Button, consent: Gtk.CheckButton, preview: EchoPreview
    ) -> None:
        """Consume the confirmation once, and send no database objects to the worker."""
        if (
            self.pending
            or self.preview is not preview
            or not button.get_parent()
            or not consent.get_active()
        ):
            return
        text = self.current_text()
        if not text:
            return
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(_("Another lookup is finishing. Try again shortly."))
            return
        consent.set_active(False)
        token = self.pending = Event()
        self.expiry = monotonic() + 86400
        self.prepare.set_sensitive(False)
        _clear(self.content)
        self.status.set_text(
            _("Requesting a temporary viewer. A sent request cannot be recalled.")
        )
        self.content.pack_start(
            _button(_("Discard reply"), self.cb_reset), False, False, 0
        )
        self.content.show_all()
        owner = ref(self)

        def cb_result(url: str) -> bool:
            """Deliver only to the same live panel and the same approved revision."""
            panel = owner()
            if (
                panel
                and token is panel.pending
                and not token.is_set()
                and panel.current_text()
            ):
                panel.finish(url)
            return False

        def submit() -> None:
            """Keep provider errors and temporary URLs out of logs."""
            try:
                url = request_view(text, token)
            except Exception:
                url = ""
            finally:
                _WORKERS.release()
            GLib.idle_add(cb_result, url)

        try:
            Thread(target=submit, daemon=True).start()
        except RuntimeError:
            _WORKERS.release()
            self.cb_reset()
            self.status.set_text(_("The diagram request could not start."))

    def finish(self, url: str) -> None:
        """Never launch a browser on delivery or retry a failed POST."""
        self.pending = None
        self.prepare.set_sensitive(True)
        _clear(self.content)
        if not url:
            self.preview = None
            self.status.set_text(
                _(
                    "No viewer link was returned. Family Echo may have received the diagram. No retry was made."
                )
            )
            return
        self.viewer = url
        self.status.set_text(_("Temporary link ready. Keep it private."))
        actions = _actions()
        actions.add(_button(_("Open viewer"), self.cb_open))
        actions.add(_button(_("Clear link"), self.cb_reset))
        self.content.pack_start(actions, False, False, 0)
        self.content.show_all()

    def cb_open(self, button: Gtk.Button) -> None:
        """Open the validated provider link only on a separate deliberate action."""
        if not self.viewer or not self.current_text():
            return
        if monotonic() >= self.expiry:
            self.cb_reset()
            self.status.set_text(_("The temporary link has expired."))
            return
        try:
            Gtk.show_uri_on_window(
                self.uistate.window, self.viewer, Gtk.get_current_event_time()
            )
        except GLib.Error:
            self.status.set_text(_("The browser could not open the temporary link."))


# -------------------------------------------------------------------------
# ServiceDirectory
# -------------------------------------------------------------------------
class ServiceDirectory(Gtk.Box):
    """Separate local file handoffs from direct searches and external accounts."""

    def __init__(
        self,
        dbstate: DbState,
        uistate: DisplayState,
        open_search: Callable[[str], bool | None],
        open_section: Callable[[ServiceTask], None] | None = None,
    ) -> None:
        """Build the service selector from fixed links, without contacting a provider."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_border_width(12)
        self.dbstate, self.uistate = dbstate, uistate
        self.open_search = open_search
        self.open_section = open_section
        self.displayed: Service | None = None
        self.connect("size-allocate", self.cb_layout)
        self.set_spacing(16)
        browse = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        browse.get_style_context().add_class("gramps-research-panel")
        browse.set_valign(Gtk.Align.START)
        self.pack_start(browse, False, False, 0)
        browse.pack_start(_label(_("Find a service"), True), False, False, 0)
        self.task = _combo(_("Service task"))
        self.task.get_accessible().set_description(
            _(
                "Show services with a matching desktop action. This does not check an account."
            )
        )
        for task, title in _SERVICE_TASKS.items():
            self.task.append(task.value, title)
        self.task.set_active_id(ServiceTask.ALL.value)
        task_label = _label(_("What do you want to do?"))
        task_label.set_mnemonic_widget(self.task)
        browse.pack_start(task_label, False, False, 0)
        browse.pack_start(self.task, False, False, 0)
        self.filter = Gtk.SearchEntry()
        self.filter.set_placeholder_text(_("Name or website"))
        self.filter.get_accessible().set_name(_("Filter by service name or website"))
        self.filter.get_accessible().set_description(
            _(
                "Enter a name or website. For HTTP and HTTPS links, only the hostname is matched. Filtering stays on this computer."
            )
        )
        self.filter.set_size_request(-1, 44)
        browse.pack_start(self.filter, False, False, 0)
        self.reset = _button(_("Clear filters"), self.cb_reset_filters)
        self.reset.show_all()
        self.reset.set_no_show_all(True)
        browse.pack_start(self.reset, False, False, 0)
        self.status = _label("")
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        browse.pack_start(self.status, False, False, 0)
        self.choice = _combo(_("Genealogy service"))
        self.picker = Gtk.Stack()
        self.picker.set_transition_type(Gtk.StackTransitionType.NONE)
        self.picker.set_homogeneous(False)
        self.picker.add_named(self.choice, "compact")
        self.browser = Gtk.TreeView(model=self.choice.get_model())
        self.browser.set_headers_visible(False)
        self.browser.get_accessible().set_name(_("Matching services"))
        renderer = Gtk.CellRendererText(
            ellipsize=Pango.EllipsizeMode.END, ypad=13, xpad=8
        )
        self.browser.append_column(Gtk.TreeViewColumn(_("Service"), renderer, text=0))
        self.browser.set_search_column(0)
        selection = self.browser.get_selection()
        self.browse_handler = selection.connect("changed", self.cb_browse)
        results = Gtk.ScrolledWindow()
        results.set_min_content_height(300)
        results.set_min_content_width(264)
        results.add(self.browser)
        self.picker.add_named(results, "list")
        browse.pack_start(self.picker, True, True, 0)
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.details.get_style_context().add_class("gramps-research-panel")
        self.details.set_valign(Gtk.Align.START)
        self.pack_start(self.details, True, True, 0)
        self.task.connect("changed", self.cb_filter)
        self.filter.connect("changed", self.cb_filter)
        self.choice_handler = self.choice.connect("changed", self.cb_service)
        self.cb_filter(self.filter)

    def cb_layout(self, widget: Gtk.Box, allocation: Gdk.Rectangle) -> None:
        """Use a keyboard list alongside the review, or a compact selector above it."""
        cb_workspace_pair(widget, allocation, 850)
        wide = self.get_orientation() == Gtk.Orientation.HORIZONTAL
        target = "list" if wide else "compact"
        if self.picker.get_visible_child_name() != target:
            focused = self.browser.has_focus() or self.choice.has_focus()
            self.picker.set_visible_child_name(target)
            if focused:
                self.focus_service()

    def focus_service(self) -> None:
        """Focus whichever view of the service catalogue is on screen."""
        if self.picker.get_visible_child_name() == "list":
            self.browser.grab_focus()
        else:
            self.choice.grab_focus()

    def cb_browse(self, selection: Gtk.TreeSelection) -> None:
        """Use a single selection model without starting a request or changing consent."""
        model, selected = selection.get_selected()
        if selected is not None:
            self.choice.set_active_iter(selected)

    def cb_reset_filters(self, button: Gtk.Button) -> None:
        """Remove both filters and return keyboard focus to the search field."""
        self.task.set_active_id(ServiceTask.ALL.value)
        self.filter.set_text("")
        self.filter.grab_focus()

    def cb_filter(self, widget: Gtk.Widget) -> None:
        """Keep a selected service and its draft while it remains in the results."""
        task = ServiceTask(self.task.get_active_id() or ServiceTask.ALL.value)
        query = self.filter.get_text()
        self.reset.set_visible(bool(query) or task is not ServiceTask.ALL)
        selected = self.choice.get_active_id()
        matches = matching_services(query, task)
        with (
            self.choice.handler_block(self.choice_handler),
            self.browser.get_selection().handler_block(self.browse_handler),
        ):
            self.choice.remove_all()
            for service in matches:
                self.choice.append(service.name, service.name)
            if matches and (not selected or not self.choice.set_active_id(selected)):
                self.choice.set_active(0)
        self.choice.set_sensitive(bool(matches))
        self.cb_service(self.choice)

    def cb_service(self, combo: Gtk.ComboBoxText) -> None:
        """Never infer credentials or a signed-in state from an available route."""
        count = len(combo.get_model())
        self.status.set_text(
            glocale.translation.ngettext(
                "%(count)d matching service", "%(count)d matching services", count
            )
            % {"count": count}
            if count
            else _("No matching services. Change the task or clear the filters.")
        )
        service = SERVICES_BY_NAME.get(combo.get_active_id() or "")
        selected = combo.get_active_iter()
        if selected is not None:
            selection = self.browser.get_selection()
            with selection.handler_block(self.browse_handler):
                selection.select_iter(selected)
                self.browser.scroll_to_cell(
                    combo.get_model().get_path(selected), None, False, 0.0, 0.0
                )
        if service is self.displayed:
            return
        self.displayed = service
        _clear(self.details)
        if service is None:
            return
        tasks = service.tasks
        name = _label(service.name, True)
        name.get_style_context().add_class("gramps-card-title")
        self.details.pack_start(name, False, False, 0)
        host = _label(service.site)
        host.set_selectable(True)
        self.details.pack_start(host, False, False, 0)
        self.details.pack_start(_label(service.guidance), False, False, 0)
        actions = self.provider_actions(service)
        if ServiceTask.INDEX in tasks:
            actions.add(_button(_("Review CSV or TSV"), self.cb_search, "freebmd"))
        if ServiceTask.SEARCH in tasks:
            if ServiceTask.KEY in tasks and service.search not in (
                "geni",
                "genealogy_online",
                "publication_people",
            ):
                self.details.pack_start(
                    _label(_("This search requires a provider API key.")),
                    False,
                    False,
                    0,
                )
            if service.search == "gallica" and (reason := gallica_unavailable()):
                self.details.pack_start(_label(reason), False, False, 0)
            if ServiceTask.NO_KEY in tasks:
                self.details.pack_start(
                    _label(
                        _("No key required. Review the fields before sending a search.")
                    ),
                    False,
                    False,
                    0,
                )
        if service.name == "Gramps Web":
            addons = Gtk.Button(label=_("Manage add-ons"))
            wrap_review_action(addons)
            addons.set_action_name("win.AddonManager")
            actions.add(addons)
        actions.add(_link("https://" + service.site, _("Open website")))
        self.details.pack_start(actions, False, False, 0)
        if service.name == "Family Echo":
            self.details.pack_start(
                EchoPanel(self.dbstate, self.uistate), False, False, 0
            )
        if ServiceTask.COMPARE in tasks or ServiceTask.GEDCOM in tasks:
            self.details.pack_start(
                _label(_("Manual file exchange"), True), False, False, 0
            )
            self.details.pack_start(
                _label(
                    _(
                        "Confirm the format and direction with the service and your plan. These are local file assistants, not verified website transfers. Nothing is uploaded automatically."
                    )
                ),
                False,
                False,
                0,
            )
            files = _actions()
            if ServiceTask.COMPARE in tasks:
                self.details.pack_start(
                    _label(
                        _(
                            "Back up first. Import into a new, empty tree to review records, duplicates and missing media before combining data."
                        )
                    ),
                    False,
                    False,
                    0,
                )
                load = Gtk.Button(
                    label=(
                        _("Import GEDCOM")
                        if ServiceTask.INDEX in tasks
                        else _("Import downloaded file")
                    )
                )
                wrap_review_action(load)
                load.set_action_name("win.Import")
                files.add(load)
                files.add(_button(_("Compare local GEDCOM"), self.cb_search, "gedcom"))
            if ServiceTask.GEDCOM in tasks:
                self.details.pack_start(
                    _label(
                        _(
                            "Choose a new filename. Service copies exclude private and presumed living people, unlinked records and researcher contact headers. Review notes and sources before sharing. Upload only the reviewed file, never its recovery folder. GEDCOM may lose details."
                        )
                    ),
                    False,
                    False,
                    0,
                )
                files.add(_button(_("Prepare GEDCOM"), self.cb_export, service, "ged"))
                if ServiceTask.XML in tasks:
                    self.details.pack_start(
                        _label(
                            _(
                                "Service XML keeps relative media links only. Absolute paths need review. It omits bookmarks and name grouping preferences."
                            )
                        ),
                        False,
                        False,
                        0,
                    )
                    files.add(
                        _button(
                            _("Prepare Gramps XML"), self.cb_export, service, "gramps"
                        )
                    )
            self.details.pack_start(files, False, False, 0)
        self.details.show_all()

    def provider_actions(self, service: Service) -> Gtk.FlowBox:
        """Use the same native destinations on account and directory cards."""
        actions = _actions()
        for method in service.methods:
            title = _SEARCH_ACTIONS.get(method, _("Search records"))
            button = _button(title, self.cb_search, method)
            button.get_accessible().set_description(_METHODS[method])
            actions.add(button)
        if self.open_section is not None:
            for section in service.sections:
                actions.add(
                    _button(_SECTION_ACTIONS[section], self.cb_section, section)
                )
        return actions

    def cb_section(self, button: Gtk.Button, section: ServiceTask) -> None:
        """Navigate locally without starting sign-in or retrieving records."""
        if self.open_section and self.displayed and section in self.displayed.sections:
            self.open_section(section)

    def cb_search(self, button: Gtk.Button, method: str) -> None:
        """Select a blank query on the appropriate search tab."""
        self.open_search(method)

    def cb_export(self, button: Gtk.Button, service: Service, extension: str) -> None:
        """Select the precise native exporter without skipping privacy or review pages."""
        from gramps.gui.plug.export import ExportAssistant

        window = self.get_toplevel()
        action = (
            window.lookup_action("Export")
            if isinstance(window, Gtk.ApplicationWindow)
            else None
        )
        if (
            not self.dbstate.is_open()
            or action is None
            or not action.get_enabled()
            or service.name != self.choice.get_active_id()
        ):
            self.status.set_text(_("Open a tree and check that export is available."))
            return
        try:
            assistant = ExportAssistant(self.dbstate, self.uistate)
        except WindowActiveError:
            self.status.set_text(
                _("Finish the current export before starting another.")
            )
            return
        if not assistant.select_exchange_format(extension):
            assistant.do_cancel()
            self.status.set_text(
                _("The required exporter is unavailable. No file was created.")
            )
