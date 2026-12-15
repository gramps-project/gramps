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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Tree-local record discovery and a shared native selection inspector."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Generator, Iterable, Iterator
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
import logging
from pathlib import Path
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GdkPixbuf, GLib, GObject, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen import filters
from gramps.gen.config import config
from gramps.gen.const import CUSTOM_FILTERS, IMAGE_DIR, GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError
from gramps.gen.errors import WindowActiveError
from gramps.gen.errors import ValidationError
from gramps.gen.lib import (
    DNAMatch,
    DNATest,
    Date,
    Event,
    EventType,
    Family,
    Media,
    Note,
    NoteType,
    Person,
    Place,
    Source,
    Citation,
    Repository,
)
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.lib.baseobj import BaseObject
from gramps.gen.types import (
    AnyHandle,
    CitationHandle,
    EventHandle,
    PersonHandle,
    SourceHandle,
    NoteHandle,
)
from gramps.gui.workspace import (
    cb_workspace_pair,
    workspace_card,
    workspace_grid,
    workspace_icon,
    workspace_label,
    workspace_status,
)
from gramps.gen.utils.db import navigation_label
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.thumbnails import get_thumbnail_image, get_thumbnail_path
from gramps.gui.utils import edit_object
from gramps.gui.editors import EditNote, EditPerson, FilterEditor
from gramps.gui.widgets.styledtextbuffer import StyledTextBuffer
from gramps.gui.widgets.grampletbar import GrampletBar
from gramps.gui.notedock import NoteDraft, NoteDrafts
from gramps.gui.dnainspector import (
    DNASegmentViewState,
    capture_dna_segment_view_state,
    dna_pages,
)
from gramps.gui.placeinspector import place_pages, show_place_map
from gramps.gui.placehistory import HistoricalPlaceBrowser
from gramps.gui.eventinspector import event_pages, edit_participation
from gramps.gui.evidenceinspector import action_button, evidence_pages
from gramps.gui.familyinspector import family_pages
from gramps.gui.mediainspector import media_pages
from gramps.gui.researchquestions import (
    new_question_choices,
    question_attachment_choices,
    question_context_panel,
)
from gramps.gui.treestarter import show_tree_starter, starter_state
from gramps.gui.hintscreening import HintQueue
from gramps.gui.researchassistant import ResearchAssistant, choose_research_file
from gramps.gen.utils.researchplan import Coverage, iter_person_coverage
from gramps.gui.integrationstatus import (
    comparison_status_label,
    familysearch_status,
    linked_familysearch_id,
    open_familysearch_comparison,
    provider_icon,
    show_stale_comparison,
)

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)

RECORD_VIEWS = {
    "Person": ("personlistview", _("People")),
    "Family": ("familyview", _("Families")),
    "Event": ("eventview", _("Events")),
    "Source": ("sourceview", _("Sources")),
    "Citation": ("citationlistview", _("Citations")),
    "Media": ("mediaview", _("Media")),
    "Place": ("placelistview", _("Places")),
    "Note": ("noteview", _("Notes")),
    "Repository": ("repoview", _("Repositories")),
    "Tag": ("", _("Tags")),
    "DNATest": ("dnatestview", _("DNA tests")),
    "DNAMatch": ("dnamatchview", _("DNA matches")),
}


def record_object(database: DbReadBase, kind: str, handle: AnyHandle | None) -> Any:
    """Resolve through the current backend/proxy without bypassing its access rules."""
    if not handle or not database.is_open():
        return None
    getter = database.method("get_%s_from_handle", kind)
    if getter is None:
        return None
    try:
        return getter(handle)
    except (HandleError, NotImplementedError):
        return None


def record_label(database: DbReadBase, kind: str, record: Any) -> str:
    """Display a record even when one of its linked records has been deleted."""
    if kind == "Tag":
        return str(record.get_name() or RECORD_VIEWS[kind][1])
    try:
        label, _record = navigation_label(database, kind, record)
    except (HandleError, NotImplementedError):
        label = None
    return str(label or record.get_gramps_id() or RECORD_VIEWS.get(kind, ("", kind))[1])


def question_record_links(
    manager: Any, database: DbReadBase, references: list[tuple[str, AnyHandle]]
) -> Gtk.Box:
    """Navigate question contexts only inside the tree that supplied their handles."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    for kind, handle in dict.fromkeys(references):
        record = record_object(database, kind, handle)
        if record is None:
            box.pack_start(
                text_label(
                    _("Linked %(kind)s unavailable: %(handle)s")
                    % {
                        "kind": _(kind),
                        "handle": handle,
                    }
                ),
                False,
                False,
                0,
            )
            continue
        label = _("%(kind)s · %(record)s") % {
            "kind": _(kind),
            "record": record_label(database, kind, record),
        }

        def cb_context(kind: str = kind, handle: AnyHandle = handle) -> str:
            """Re-read a captured owner before opening its native navigation view."""
            if manager.dbstate.db is not database or not database.is_open():
                return _("The original family tree is no longer open.")
            if not manager.hpane.get_sensitive():
                return _("Wait for the current operation to finish.")
            if not open_record(manager, kind, handle):
                return _("The linked record is unavailable. Refresh the record.")
            return ""

        box.pack_start(action_button(label, cb_context, False), False, False, 0)
    return box


def record_text(record: BaseObject) -> Iterator[str]:
    """Collect searchable saved text without traversing linked primary records."""
    for value in record.get_text_data_list():
        if value:
            yield str(value)
    for child in record.get_text_data_child_list():
        yield from record_text(child)


def cb_workspace_view(
    button: Gtk.Button, manager: Any, database: DbReadBase, identifier: str
) -> None:
    """Resolve a live view by ID; never dispatch a shortcut from another tree."""
    if manager.dbstate.db is not database or not database.is_open():
        return
    for category, views in enumerate(manager.get_views()):
        for index, (metadata, _factory) in enumerate(views):
            if metadata.id == identifier:
                manager.goto_page(category, index)
                return
    button.set_sensitive(False)
    button.set_tooltip_text(_("This view is no longer available."))


def open_record(
    manager: Any,
    kind: str,
    handle: AnyHandle,
    edit: bool = False,
    *,
    preferred_view: str | None = None,
) -> bool:
    """Re-resolve a search/inspector target and preserve native view/editor dispatch."""
    if not manager.hpane.get_sensitive():
        return False
    database = manager.dbstate.db
    record = record_object(database, kind, handle)
    if record is None:
        return False
    if kind == "Tag":
        if edit:
            return bool(manager.tags.cb_edit_tag(handle))
        return bool(manager.tags.cb_organize_tags(tag_handle=handle))
    if edit:
        if manager.dbstate.db.readonly:
            return False
        edit_object(manager.dbstate, manager.uistate, kind, handle)
        return True
    if not manager.dbstate.is_open() or not database.is_open():
        return False
    view_id = RECORD_VIEWS.get(kind, (None, None))[0]
    if preferred_view and any(
        meta.id == preferred_view
        for group in manager.get_views()
        for meta, _factory in group
    ):
        view_id = preferred_view
    for category, views in enumerate(manager.get_views()):
        for index, (pdata, _viewclass) in enumerate(views):
            if pdata.id == view_id:
                try:
                    page = manager.goto_page(category, index)
                    navigation_type = getattr(page, "navigation_type", None)
                    navigation_group = getattr(page, "navigation_group", None)
                    if (
                        manager.dbstate.db is not database
                        or not manager.dbstate.is_open()
                        or not database.is_open()
                        or record_object(database, kind, handle) is None
                        or page is not manager.active_page
                        or getattr(getattr(page, "pdata", None), "id", None) != view_id
                        or not callable(navigation_type)
                        or navigation_type() != kind
                        or not callable(navigation_group)
                    ):
                        return False
                    group = navigation_group()
                    if group is None:
                        return False
                    manager.uistate.set_active(handle, kind, group)
                except Exception:
                    LOG.exception(
                        "Unable to open record in registered view %s", view_id
                    )
                    return False
                return True
    return False


def record_signals(database: DbReadBase, callback: Any) -> list[tuple[Any, int]]:
    """Observe every supported record type, including DNA and tags."""
    connections: list[tuple[Any, int]] = []
    signals = getattr(database, "__signals__", {})
    connect = getattr(database, "connect", None)
    if connect is None:
        return connections
    for kind in RECORD_VIEWS:
        for operation in ("add", "update", "delete", "rebuild"):
            signal = "%s-%s" % (kind.lower(), operation)
            if signal in signals:
                connections.append((database, connect(signal, callback)))
    return connections


def disconnect_records(connections: list[tuple[Any, int]]) -> None:
    """Disconnect observers without retaining a previous tree."""
    for owner, ident in connections:
        owner.disconnect(ident)
    connections.clear()


def text_label(value: str, style: str = "") -> Gtk.Label:
    """Display record text literally with accessible wrapping."""
    label = Gtk.Label(label=value, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(40)
    label.set_selectable(True)
    if style:
        label.get_style_context().add_class(style)
    return label


def person_evidence(
    database: DbReadBase, person: Person
) -> tuple[list[Event], set[CitationHandle], set[SourceHandle]]:
    """Collect existing personal/family facts and their distinct linked evidence."""
    events: dict[EventHandle, Event] = {}
    references = list(person.get_referenced_handles_recursively())
    event_refs = list(person.get_event_ref_list())
    for handle in person.get_family_handle_list():
        family = record_object(database, "Family", handle)
        if family:
            references.extend(family.get_referenced_handles_recursively())
            event_refs.extend(family.get_event_ref_list())
    for reference in event_refs:
        event = record_object(database, "Event", reference.ref)
        if event:
            events[event.handle] = event
            references.extend(event.get_referenced_handles_recursively())
    citations: set[CitationHandle] = set()
    sources: set[SourceHandle] = set()
    for kind, reference_handle in references:
        if kind != "Citation":
            continue
        citation = record_object(database, kind, reference_handle)
        if citation:
            citations.add(citation.handle)
            source = record_object(database, "Source", citation.get_reference_handle())
            if source:
                sources.add(source.handle)
    return list(events.values()), citations, sources


def family_union_text(database: DbReadBase, family: Family) -> tuple[str, str]:
    """Describe the saved union and every marriage event without inferring dates."""
    details: list[str] = []
    for reference in family.get_event_ref_list():
        event = record_object(database, "Event", reference.ref)
        if event and event.get_type() == EventType.MARRIAGE:
            details.extend(
                value
                for value in (
                    date_displayer.display(event.get_date_object()),
                    place_displayer.display_event(database, event),
                )
                if value
            )
    return str(family.get_relationship()), "\n".join(details)


def person_avatar(
    person: Person,
    size: int = 64,
    database: DbReadBase | None = None,
    portrait: bool = False,
) -> Gtk.Widget:
    """Use the native primary gallery image/crop, with initials when unavailable."""
    references = person.get_media_list()
    if database is not None and references:
        reference = references[0]
        media = record_object(database, "Media", reference.ref)
        if media is not None and media.get_mime_type().startswith("image/"):
            path = media_path_full(database, media.get_path())
            if Path(path).is_file():
                try:
                    thumbnail = get_thumbnail_path(
                        path, media.get_mime_type(), reference.get_rectangle()
                    )
                    if Path(thumbnail).parent == Path(IMAGE_DIR):
                        raise ValueError("No portrait thumbnail available")
                    pixbuf = GdkPixbuf.Pixbuf.new_from_file(thumbnail)
                    if pixbuf is None:
                        raise ValueError("No portrait pixels available")
                    height = round(size * 1.18) if portrait else size
                    ratio = min(size / pixbuf.get_width(), height / pixbuf.get_height())
                    scaled = pixbuf.scale_simple(
                        max(1, round(pixbuf.get_width() * ratio)),
                        max(1, round(pixbuf.get_height() * ratio)),
                        GdkPixbuf.InterpType.BILINEAR,
                    )
                    if scaled is None:
                        raise ValueError("Portrait scaling failed")
                    image = Gtk.Image.new_from_pixbuf(scaled)
                    image.set_size_request(size, height)
                    image.get_style_context().add_class("gramps-person-portrait")
                    image.get_accessible().set_name(name_displayer.display(person))
                    image.set_tooltip_text(media.get_description())
                    return image
                except (GLib.Error, OSError, ValueError, MemoryError):
                    pass
    name = person.get_primary_name()
    initials = "".join(
        part[0] for part in (name.get_first_name(), name.get_surname()) if part
    )
    avatar = Gtk.Label(label=initials.upper() or "?")
    avatar.set_size_request(size, size)
    avatar.set_valign(Gtk.Align.CENTER)
    avatar.get_style_context().add_class("gramps-person-avatar")
    avatar.get_accessible().set_name(name_displayer.display(person))
    return avatar


def person_lifespan(database: DbReadBase, person: Person, compact: bool = False) -> str:
    """Display birth/death date wording without claiming a person is deceased."""
    dates = []
    for ref in (person.get_birth_ref(), person.get_death_ref()):
        event = record_object(database, "Event", ref.ref) if ref else None
        date = event.get_date_object() if event else None
        dates.append(
            str(date.get_year())
            if compact
            and date
            and date.get_year()
            and date.get_modifier() == 0
            and date.get_quality() == 0
            and date.get_calendar() == Date.CAL_GREGORIAN
            and not date.get_slash()
            and date.get_new_year() == Date.NEWYEAR_JAN1
            else date_displayer.display(date) if date else ""
        )
    if dates[0] and dates[1]:
        return " – ".join(dates)
    if dates[0]:
        return _("Born %s") % dates[0]
    return _("Died %s") % dates[1] if dates[1] else _("Dates not recorded")


def note_preview(note: Note) -> Gtk.TextView:
    """Render native note styles read-only without flattening the stored content."""
    buffer = StyledTextBuffer()
    buffer.set_text(note.get_styledtext())
    view = Gtk.TextView(buffer=buffer)
    view.set_editable(False)
    view.set_cursor_visible(False)
    view.set_wrap_mode(
        Gtk.WrapMode.NONE if note.get_format() else Gtk.WrapMode.WORD_CHAR
    )
    view.set_left_margin(8)
    view.set_right_margin(8)
    view.get_accessible().set_name(_("Note preview"))
    return view


# -------------------------------------------------------------------------
# SearchRecord
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchRecord:
    """A local search entry with a typed object identity and no persistent cache."""

    kind: str
    handle: AnyHandle
    label: str
    text: str

    def matches(self, query: str) -> bool:
        """Match all literal terms, including IDs and saved provider attributes."""
        return all(term in self.text for term in query.casefold().split())


def search_records(database: DbReadBase) -> Iterator[SearchRecord]:
    """Yield local entries incrementally on the database's owning thread."""
    for kind in RECORD_VIEWS:
        iterator = database.method("iter_%s_handles", kind)
        if iterator is None:
            continue
        try:
            for handle in iterator():
                record = record_object(database, kind, handle)
                if record is None:
                    continue
                label = record_label(database, kind, record)
                text = " ".join((label, *record_text(record))).casefold()
                yield SearchRecord(kind, handle, label, text)
        except NotImplementedError:
            continue


# -------------------------------------------------------------------------
# OriginalImagePreview
# -------------------------------------------------------------------------
class OriginalImagePreview(Gtk.Box):
    """Read a linked original at its native resolution without editing its file."""

    MIN_ZOOM = 0.05
    MAX_ZOOM = 2.0

    def __init__(self, path: str, mime_type: str) -> None:
        """Decode only a requested local image; other formats keep native open actions."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.original: GdkPixbuf.Pixbuf | None = None
        self.scale: float | None = None
        self.rendered_size = (0, 0)
        self.get_style_context().add_class("gramps-original-preview")
        toolbar = Gtk.FlowBox()
        toolbar.set_selection_mode(Gtk.SelectionMode.NONE)
        toolbar.set_min_children_per_line(1)
        toolbar.set_max_children_per_line(4)
        toolbar.set_column_spacing(6)
        toolbar.set_row_spacing(6)
        self.controls = []
        for title, scale in ((_("Fit"), None), (_("Actual size"), 1.0)):
            button = Gtk.Button(label=title)
            button.connect("clicked", self.cb_scale, scale)
            self.controls.append(button)
            toolbar.add(button)
        self.zoom_out = Gtk.Button(label=_("Zoom out"))
        self.zoom_out.connect("clicked", self.cb_zoom, 0.8)
        self.controls.append(self.zoom_out)
        toolbar.add(self.zoom_out)
        self.zoom_in = Gtk.Button(label=_("Zoom in"))
        self.zoom_in.connect("clicked", self.cb_zoom, 1.25)
        self.controls.append(self.zoom_in)
        toolbar.add(self.zoom_in)
        self.status = text_label("")
        self.pack_start(toolbar, False, False, 0)
        self.pack_start(self.status, False, False, 0)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_size_request(-1, 360)
        self.scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.image = Gtk.Image()
        self.image.get_accessible().set_name(_("Linked original image"))
        self.scroll.add(self.image)
        self.pack_start(self.scroll, True, True, 0)
        self.scroll.connect("size-allocate", self.cb_allocate)
        if Path(path).is_file() and mime_type.startswith("image/"):
            try:
                image = GdkPixbuf.Pixbuf.new_from_file(path)
                if image is not None:
                    self.original = image.apply_embedded_orientation() or image
            except (GLib.Error, OSError, MemoryError):
                pass
        if self.original is None:
            self.status.set_text(
                _("This original cannot be previewed here. Use Open original file.")
            )
            self.scroll.hide()
            self.scroll.set_no_show_all(True)
            for button in self.controls:
                button.set_sensitive(False)
        else:
            self.render()

    def fitted_scale(self) -> float:
        """Fit the whole original into the viewport without enlarging small images."""
        if self.original is None:
            return 1.0
        width = max(1, self.scroll.get_allocated_width() - 20)
        height = max(1, self.scroll.get_allocated_height() - 20)
        return min(
            1.0,
            width / self.original.get_width(),
            height / self.original.get_height(),
        )

    def render(self) -> None:
        """Scale display pixels only, leaving the original and saved crop unchanged."""
        if self.original is None:
            return
        factor = self.fitted_scale() if self.scale is None else self.scale
        self.zoom_out.set_sensitive(factor > self.MIN_ZOOM)
        self.zoom_in.set_sensitive(factor < self.MAX_ZOOM)
        width, height = self.original.get_width(), self.original.get_height()
        size = max(1, round(width * factor)), max(1, round(height * factor))
        if size != self.rendered_size:
            try:
                pixels = (
                    self.original
                    if factor == 1.0
                    else self.original.scale_simple(
                        *size, GdkPixbuf.InterpType.BILINEAR
                    )
                )
            except (GLib.Error, MemoryError, OverflowError):
                pixels = None
            if pixels is None:
                self.status.set_text(
                    _("This zoom level is unavailable. Try Fit or Actual size.")
                )
                return
            self.image.set_from_pixbuf(pixels)
            self.rendered_size = size
        self.status.set_text(
            _("%(width)d × %(height)d pixels · %(zoom)d%%")
            % {"width": width, "height": height, "zoom": round(factor * 100)}
        )

    def cb_scale(self, button: Gtk.Button, scale: float | None) -> None:
        """Choose fit-to-view or one displayed pixel per original pixel."""
        self.scale = scale
        self.render()

    def cb_zoom(self, button: Gtk.Button, factor: float) -> None:
        """Adjust the displayed scale while keeping scrollbars available."""
        scale = self.fitted_scale() if self.scale is None else self.scale
        if (factor < 1 and scale <= self.MIN_ZOOM) or (
            factor > 1 and scale >= self.MAX_ZOOM
        ):
            return
        self.scale = min(self.MAX_ZOOM, max(self.MIN_ZOOM, scale * factor))
        self.render()

    def cb_allocate(self, widget: Gtk.Widget, allocation: Any) -> None:
        """Refit when the available pane changes size."""
        if self.scale is None:
            self.render()


# -------------------------------------------------------------------------
# RecordSearch
# -------------------------------------------------------------------------
class RecordSearch(Gtk.Dialog):
    """Search all local record types without blocking GTK or touching network data."""

    def __init__(self, manager: Any) -> None:
        """Build an in-memory index that expires with this dialog/tree lifetime."""
        super().__init__(
            title=_("Search this family tree"), transient_for=manager.window
        )
        self.manager = manager
        self.set_destroy_with_parent(True)
        self.set_default_size(800, 580)
        self.get_style_context().add_class("gramps-command-palette")
        self.add_button(_("Close"), Gtk.ResponseType.CLOSE)
        self.connect("response", self.cb_response)
        self.connect("destroy", self.cb_destroy)
        self.entries: list[SearchRecord] = []
        self.indexer: Iterator[SearchRecord] | None = None
        self.idle = 0
        self.database_connections: list[tuple[Any, int]] = []
        self.connections = [
            (manager.dbstate, manager.dbstate.connect(signal, self.cb_tree_changed))
            for signal in ("database-changed", "no-database")
        ]
        box = self.get_content_area()
        box.set_spacing(10)
        box.set_border_width(16)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(
            _("Search names, text, Record IDs and saved provider IDs")
        )
        self.search.connect("search-changed", self.cb_query)
        box.pack_start(self.search, False, False, 0)
        controls = Gtk.Box(spacing=10)
        self.kind = Gtk.ComboBoxText()
        self.kind.append("", _("All record types"))
        for key, (_view, label) in RECORD_VIEWS.items():
            self.kind.append(key, label)
        self.kind.set_active(0)
        self.kind.connect("changed", self.cb_query)
        controls.pack_start(self.kind, False, False, 0)
        commands = Gtk.Button(label=_("Search commands, tools and settings"))
        commands.connect("clicked", self.cb_commands)
        controls.pack_end(commands, False, False, 0)
        box.pack_start(controls, False, False, 0)
        self.status = text_label("")
        box.pack_start(self.status, False, False, 0)
        self.results = Gtk.ListBox()
        self.results.set_selection_mode(Gtk.SelectionMode.NONE)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.results)
        box.pack_start(scroll, True, True, 0)
        self.cb_reindex()
        self.show_all()
        self.search.grab_focus()

    def cb_tree_changed(self, *args: Any) -> None:
        """Close immediately so no old-tree text survives a switch or close."""
        self.destroy()

    def cb_reindex(self, *args: Any) -> None:
        """Cancel stale work and rebuild after actual data changes."""
        if self.idle:
            GLib.source_remove(self.idle)
        self.entries.clear()
        self.indexer = None
        disconnect_records(self.database_connections)
        if self.manager.dbstate.is_open():
            self.database_connections = record_signals(
                self.manager.dbstate.db, self.cb_reindex
            )
            self.indexer = search_records(self.manager.dbstate.db)
            self.idle = GLib.idle_add(self.cb_index_batch)
        else:
            self.idle = 0
        self.cb_query()

    def cb_index_batch(self) -> bool:
        """Limit database work to a short main-thread slice per GTK iteration."""
        end = monotonic() + 0.008
        if self.indexer is None:
            self.idle = 0
            return False
        while monotonic() < end:
            try:
                self.entries.append(next(self.indexer))
            except StopIteration:
                self.indexer = None
                self.idle = 0
                self.cb_query()
                return False
        self.status.set_text(_("Indexing local records: %s") % len(self.entries))
        return True

    def cb_query(self, *args: Any) -> None:
        """Group literal matches and keep result counts distinct from loading."""
        for child in self.results.get_children():
            child.destroy()
        query = self.search.get_text()
        kind = self.kind.get_active_id()
        matches = [
            entry
            for entry in self.entries
            if (not kind or entry.kind == kind) and entry.matches(query)
        ]
        for entry in matches[:200]:
            row = Gtk.Box(spacing=10)
            row.set_border_width(8)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            text.pack_start(text_label(entry.label), False, False, 0)
            text.pack_start(
                text_label(RECORD_VIEWS[entry.kind][1], "dim-label"), False, False, 0
            )
            row.pack_start(text, True, True, 0)
            for label, edit in ((_("Show"), False), (_("Edit"), True)):
                button = Gtk.Button(label=label)
                button.get_accessible().set_name(
                    _("%(action)s: %(record)s — %(type)s")
                    % {
                        "action": label,
                        "record": entry.label,
                        "type": RECORD_VIEWS[entry.kind][1],
                    }
                )
                button.set_sensitive(not edit or not self.manager.dbstate.db.readonly)
                button.connect("clicked", self.cb_open, entry, edit)
                row.pack_end(button, False, False, 0)
            self.results.add(row)
        if self.idle:
            status = _("Indexing local records: %s") % len(self.entries)
        else:
            status = _("%(matches)s matches in %(tree)s") % {
                "matches": len(matches),
                "tree": (
                    self.manager.dbstate.db.get_dbname()
                    if self.manager.dbstate.is_open()
                    else _("No tree open")
                ),
            }
            if not matches:
                status += "\n" + _("Change the search text or choose All record types.")
            if len(matches) > 200:
                status += " · " + _(
                    "Showing the first 200; refine your search or record type."
                )
        self.status.set_text(status)
        self.results.show_all()

    def cb_open(self, button: Gtk.Button, entry: SearchRecord, edit: bool) -> None:
        """Verify the result still exists before navigation or editing."""
        if open_record(self.manager, entry.kind, entry.handle, edit):
            self.destroy()
        else:
            self.status.set_text(
                _(
                    "Could not open this record in its registered view. "
                    "Your search is still available; check Plugin Manager or try again."
                )
            )

    def cb_commands(self, button: Gtk.Button) -> None:
        """Keep the live action catalogue available beside record search."""
        self.manager.workspace_header.cb_open_palette()

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close with standard native dialog keyboard semantics."""
        self.destroy()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Cancel pending work and remove all local record text and observers."""
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        self.indexer = None
        self.entries.clear()
        disconnect_records(self.database_connections)
        disconnect_records(self.connections)


# -------------------------------------------------------------------------
# RetryableBacklinks
# -------------------------------------------------------------------------
class RetryableBacklinks(Gtk.Box):
    """Keep Source backlinks readable and recoverable after backend failures."""

    def __init__(
        self, inspector: Any, database: DbReadBase, handle: SourceHandle
    ) -> None:
        """Capture the source and tree identity without retaining stale records."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.inspector = inspector
        self.database = database
        self.handle = handle
        self.live = True
        self.status = text_label("")
        self.status.set_no_show_all(True)
        self.pack_start(self.status, False, False, 0)
        self.retry = Gtk.Button(label=_("Retry backlink loading"))
        self.retry.set_no_show_all(True)
        self.retry.connect("clicked", self.cb_retry)
        self.pack_start(self.retry, False, False, 0)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.pack_start(self.body, True, True, 0)
        self.connections = [
            inspector.manager.dbstate.connect(signal, self.cb_tree_changed)
            for signal in ("no-database", "database-changed")
        ]
        self.connect("destroy", self.cb_destroy)
        self.refresh()

    def current(self) -> bool:
        """Reject retries after a switch, closure or inspector teardown."""
        return (
            self.live
            and self.inspector.manager.dbstate.db is self.database
            and self.database.is_open()
        )

    def clear_body(self) -> None:
        """Discard rendered links before replacing the loaded state."""
        for child in self.body.get_children():
            self.body.remove(child)
            child.destroy()

    def refresh(self) -> None:
        """Re-fetch the Source and enumerate its backlinks once per action."""
        if not self.current():
            self.cb_tree_changed()
            return
        self.clear_body()
        try:
            source = self.database.get_source_from_handle(self.handle)
            if source is None:
                raise HandleError("The selected source is no longer available.")
            backlinks = list(self.database.find_backlink_handles(self.handle))
            links = self.inspector.links(backlinks)
        except NotImplementedError:
            self.status.set_text(_("Backlinks are unavailable for this database view."))
            self.status.show()
            self.retry.hide()
            return
        except HandleError as error:
            self.show_error(str(error) or type(error).__name__, False)
            return
        except Exception as error:
            self.show_error(str(error) or type(error).__name__, True)
            return
        if backlinks:
            self.body.pack_start(links, True, True, 0)
            self.status.hide()
            self.retry.hide()
        else:
            self.status.set_text(_("No records refer to this source."))
            self.status.show()
            self.retry.hide()
        self.show_all()
        if backlinks:
            self.status.hide()
            self.retry.hide()

    def show_error(self, diagnostic: str, retryable: bool) -> None:
        """Expose literal diagnostics without replacing the stable Retry button."""
        self.status.set_text(
            _("Could not load records that use this source.") + "\n" + diagnostic
        )
        self.status.show()
        self.retry.set_sensitive(retryable)
        self.retry.show() if retryable else self.retry.hide()

    def cb_retry(self, _button: Gtk.Button) -> None:
        """Retry only on explicit keyboard or pointer activation."""
        if not self.live:
            return
        if not self.current():
            self.cb_tree_changed()
            return
        self.refresh()

    def cb_tree_changed(self, *_args: Any) -> None:
        """Clear old-tree references and disable future reads."""
        self.live = False
        self.clear_body()
        self.show_error(
            _("The family tree changed; reopen the source to load its links."), False
        )

    def cb_destroy(self, _widget: Gtk.Widget) -> None:
        """Disconnect tree listeners when the inspector removes the tab."""
        self.live = False
        for connection in self.connections:
            self.inspector.manager.dbstate.disconnect(connection)
        self.connections.clear()


# -------------------------------------------------------------------------
# RecordInspector
# -------------------------------------------------------------------------
class RecordInspector(Gtk.Box):
    """Follow or pin selection while retaining every native Gramplet container."""

    def __init__(self, manager: Any) -> None:
        """Observe native histories and keep references within a tree lifetime."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.manager = manager
        self.target: tuple[str, AnyHandle] | None = None
        self.place_event_context: tuple[DbReadBase, AnyHandle, Date] | None = None
        self.place_history: HistoricalPlaceBrowser | None = None
        self.place_history_state: dict[str, Any] | None = None
        self.place_history_cache: dict[AnyHandle, dict[str, Any]] = {}
        self.place_history_target: tuple[DbReadBase, tuple[str, AnyHandle]] | None = (
            None
        )
        self.record_tabs: Gtk.Notebook | None = None
        self.record_tab_target: tuple[DbReadBase, tuple[str, AnyHandle]] | None = None
        self.dna_segment_state: DNASegmentViewState | None = None
        self.dna_segment_target: tuple[DbReadBase, tuple[str, AnyHandle]] | None = None
        self.history: tuple[Any, int] | None = None
        self.database_connections: list[tuple[Any, int]] = []
        self.idle = 0
        self.closing_tree = False
        self.compact = False
        self.popover: Gtk.Popover | None = None
        self.gramplet_popover: Gtk.Popover | None = None
        self.gramplet_anchor: tuple[Gtk.Button, int] | None = None
        self.note_drafts = NoteDrafts(manager)
        self.note_choices: dict[PersonHandle, NoteHandle] = {}
        self.dock_collapsed: set[str] = {"notes", "places"}
        self.dock_hidden: set[str] = set()
        self.resize_idle = 0
        self.set_name("record-inspector")
        self.set_size_request(376, -1)
        self.set_no_show_all(True)
        self.dock = Gtk.Box(spacing=8)
        self.dock.set_no_show_all(True)
        self.dock.get_style_context().add_class("gramps-research-dock")
        if hasattr(manager, "workspace_host"):
            manager.workspace_host.pack_end(self.dock, False, False, 0)
        controls = Gtk.Box(spacing=8)
        controls.get_style_context().add_class("gramps-inspector-heading")
        self.heading = text_label(_("Research inspector"), "gramps-person-section")
        self.heading.set_selectable(False)
        controls.pack_start(self.heading, True, True, 0)
        self.pin = Gtk.ToggleButton()
        self.pin.add(
            Gtk.Image.new_from_icon_name("view-pin-symbolic", Gtk.IconSize.MENU)
        )
        self.pin.set_tooltip_text(_("Pin this record"))
        self.pin.connect("toggled", self.cb_follow)
        controls.pack_end(self.pin, False, False, 0)
        close = Gtk.Button.new_from_icon_name(
            "window-close-symbolic", Gtk.IconSize.BUTTON
        )
        close.set_tooltip_text(_("Hide inspector"))
        close.connect("clicked", self.cb_hide)
        controls.pack_end(close, False, False, 0)
        self.pack_start(controls, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.body.set_border_width(10)
        scroll.add(self.body)
        self.pack_start(scroll, True, True, 0)
        self.connections = [
            (
                manager.dbstate,
                manager.dbstate.connect("database-changed", self.cb_database),
            ),
            (manager.dbstate, manager.dbstate.connect("no-database", self.cb_closed)),
        ]
        self.appearance = [
            config.connect(key, self.cb_visibility)
            for key in (
                "interface.modern-workspace",
                "interface.workspace-inspector",
                "interface.workspace-text-scale",
            )
        ]
        self.resize_handler = manager.window.connect(
            "size-allocate", self.cb_window_size
        )
        self.owner_destroy_handler = manager.window.connect(
            "destroy", self.cb_owner_destroyed
        )
        self.connect("destroy", self.cb_destroy)
        for child in self.get_children():
            child.show_all()
        self.cb_visibility()

    def compact_layout(self, width: int) -> bool:
        """Reserve room for filters and Gramplets before docking a second inspector."""
        page = self.manager.active_page
        minimum = 1570 if getattr(page, "record_header", None) is not None else 1220
        scale = config.get("interface.workspace-text-scale")
        return width * 125 < minimum * scale or bool(
            getattr(page, "reading_evidence", False)
        )

    def cb_visibility(self, *args: Any) -> None:
        """Respect the saved inspector choice and the classic shell setting."""
        width = self.manager.window.get_allocated_width()
        if width > 1:
            self.compact = self.compact_layout(width)
        modern = config.get("interface.modern-workspace")
        if self.popover is not None and (not self.compact or not modern):
            self.popover.popdown()
        split = getattr(self.manager, "workspace_split", None)
        if isinstance(split, Gtk.Paned) and self.popover is None:
            if self.compact and self.get_parent() is split:
                split.remove(self)
            elif not self.compact and width > 1 and self.get_parent() is None:
                split.pack2(self, False, False)
        page = self.manager.active_page
        contextual = (
            page is None or bool(page.navigation_type()) or self.pin.get_active()
        )
        self.set_visible(
            bool(
                modern
                and (
                    config.get("interface.workspace-inspector")
                    or self.popover is not None
                )
                and contextual
                and (not self.compact or self.popover is not None)
            )
        )
        self.dock.set_visible(
            bool(
                config.get("interface.modern-workspace")
                and not self.compact
                and self.target
                and getattr(getattr(page, "pdata", None), "id", None)
                == "familyworkspaceview"
            )
        )

    def cb_window_size(self, window: Gtk.Window, allocation: Any) -> None:
        """Collapse the secondary pane before it can clip the main record."""
        compact = self.compact_layout(allocation.width)
        if compact != self.compact:
            self.compact = compact
            if not self.resize_idle:
                self.resize_idle = GLib.idle_add(self.cb_resize)

    def cb_resize(self) -> bool:
        """Reparent outside GTK's active allocation to let the main pane expand."""
        self.resize_idle = 0
        self.cb_visibility()
        self.manager.window.queue_draw()
        return False

    def open_popover(self, button: Gtk.Button) -> None:
        """Offer the same live inspector as an anchored panel on compact windows."""
        if self.popover is not None:
            self.popover.popdown()
            return
        parent = self.get_parent()
        if parent is not None:
            if (
                not isinstance(parent, Gtk.Container)
                or parent is not self.manager.workspace_split
            ):
                return
            parent.remove(self)
        self.popover = Gtk.Popover.new(button)
        self.popover.set_size_request(
            400, max(280, self.manager.window.get_allocated_height() - 120)
        )
        self.popover.add(self)
        self.popover.connect("closed", self.cb_popover_closed)
        self.popover.show_all()
        self.set_visible(True)
        self.popover.popup()

    def cb_popover_closed(self, popover: Gtk.Popover) -> None:
        """Return the inspector to its native pane without changing saved preferences."""
        owned = self.popover
        if owned is None or owned is not popover:
            return
        owned.remove(self)
        self.popover = None
        if not self.compact:
            self.manager.workspace_split.pack2(self, False, False)
        owned.destroy()
        self.cb_visibility()

    def cb_hide(self, button: Gtk.Button) -> None:
        """Keep reopening available from the workspace header."""
        if self.popover is not None:
            self.popover.popdown()
            return
        config.set("interface.workspace-inspector", False)

    def cb_closed(self, *args: Any) -> None:
        """Erase old-tree selection immediately, including pinned records."""
        self.closing_tree = True
        self.note_choices.clear()
        self.close_gramplet_controls()
        disconnect_records(self.database_connections)
        if self.history:
            self.history[0].disconnect(self.history[1])
            self.history = None
        self.target = None
        self.place_event_context = None
        self.place_history_state = None
        self.place_history_cache.clear()
        self.place_history_target = None
        if self.popover is not None:
            self.popover.popdown()
        self.pin.set_active(False)
        self.render()

    def cb_database(self, database: DbReadBase) -> None:
        """Bind only the newly selected database's supported record signals."""
        self.cb_closed()
        self.closing_tree = False
        self.database_connections = record_signals(database, self.cb_changed)
        self.update_view()

    def update_view(self) -> None:
        """Follow the active view's own navigation group, including add-on groups."""
        self.close_gramplet_controls()
        if self.history:
            self.history[0].disconnect(self.history[1])
            self.history = None
        page = self.manager.active_page
        if page is not None and page.navigation_type():
            history = self.manager.uistate.get_history(
                page.navigation_type(), page.navigation_group()
            )
            self.history = (history, history.connect("active-changed", self.cb_follow))
        self.cb_follow()

    def cb_follow(self, *args: Any) -> None:
        """Resolve current selection unless an existing reference is pinned."""
        if self.closing_tree:
            return
        if not self.pin.get_active():
            page = self.manager.active_page
            kind = page.navigation_type() if page else None
            handle = (
                self.manager.uistate.get_active(kind, page.navigation_group())
                if kind
                else None
            )
            self.target = (kind, handle) if kind and handle else None
        if self.place_event_context is not None:
            database, place_handle, _event_date = self.place_event_context
            page = self.manager.active_page
            kind = page.navigation_type() if page else None
            handle = (
                self.manager.uistate.get_active(kind, page.navigation_group())
                if kind
                else None
            )
            if (
                database is not self.manager.dbstate.db
                or kind != "Place"
                or handle != place_handle
            ):
                self.place_event_context = None
        self.cb_visibility()
        self.render()

    def cb_changed(self, *args: Any) -> None:
        """Coalesce transaction signal bursts without reading a half-finished edit."""
        if not self.idle:
            self.idle = GLib.idle_add(self.cb_refresh)

    def cb_refresh(self) -> bool:
        """Refresh the selection after pending native transaction signals settle."""
        self.idle = 0
        self.render()
        return False

    def capture_task_state(
        self, kind: str | None, handle: AnyHandle | None
    ) -> dict[str, Any]:
        """Retain historical browsing only for the task's exact native Place target."""
        if kind != "Place" or handle is None or not self.manager.dbstate.db.is_open():
            return {}
        browser = self.place_history
        history = (
            browser.capture_state()
            if browser is not None
            and browser.live
            and browser.handle == handle
            and browser.database is self.manager.dbstate.db
            else deepcopy(self.place_history_cache.get(handle))
        )
        return {"kind": kind, "handle": handle, "history": history} if history else {}

    def restore_task_state(
        self, state: dict[str, Any], kind: str | None, handle: AnyHandle | None
    ) -> None:
        """Restore copied viewing controls after native task selection has settled."""
        database = self.manager.dbstate.db
        if (
            kind != "Place"
            or self.target != (kind, handle)
            or state.get("kind") != kind
            or state.get("handle") != handle
            or not database.is_open()
            or not isinstance(state.get("history"), dict)
        ):
            return
        self.place_history_state = deepcopy(state["history"])
        self.place_history_target = (database, self.target)
        if self.place_history is not None:
            self.place_history.cb_destroy(self.place_history)
            self.place_history = None
        self.render()

    def render(self) -> None:
        """Show current object, linked evidence and backlinks as separate concepts."""
        from gramps.gui.evidencereader import EvidenceReader
        from gramps.gui.recordtags import record_tag_panel
        from gramps.gui.dnasegmentresearch import capture_segment_research

        record = (
            record_object(self.manager.dbstate.db, *self.target)
            if self.target
            else None
        )
        reader_state = None
        selected_section = None
        segment_state = None
        research_state = None
        current_target = (
            (self.manager.dbstate.db, self.target) if self.target is not None else None
        )
        if (
            self.place_history is not None
            and self.place_history.live
            and self.place_history.database is self.manager.dbstate.db
            and self.place_history.database.is_open()
        ):
            self.place_history_cache = {
                self.place_history.handle: self.place_history.capture_state()
            }
        if self.place_history_target != current_target:
            self.place_history_state = None
            self.place_history_target = current_target
        elif self.place_history is not None and self.place_history.live:
            self.place_history_state = self.place_history.capture_state()
        self.place_history = None
        if self.dna_segment_target != current_target:
            self.dna_segment_state = None
            self.dna_segment_target = current_target
        if self.record_tabs is not None and self.record_tab_target == (
            self.manager.dbstate.db,
            self.target,
        ):
            previous = self.record_tabs.get_nth_page(
                self.record_tabs.get_current_page()
            )
            if previous is not None:
                previous_name = previous.get_name()
                selected_section = (
                    previous_name
                    if previous_name.startswith("gramps-dna-")
                    else self.record_tabs.get_tab_label_text(previous)
                )
            if isinstance(record, DNAMatch):
                segment_state = capture_dna_segment_view_state(self.record_tabs, record)
                if segment_state is not None and segment_state.had_selection:
                    self.dna_segment_state = segment_state
                elif self.dna_segment_state is not None:
                    segment_state = self.dna_segment_state
            if isinstance(record, (DNATest, DNAMatch)):
                research_state = capture_segment_research(self.record_tabs)
            for page in self.record_tabs.get_children():
                if isinstance(page, EvidenceReader):
                    reader_state = page.capture_state()
        self.record_tabs = None
        self.record_tab_target = None
        self.note_drafts.detach()
        for child in self.body.get_children():
            child.destroy()
        for child in self.dock.get_children():
            child.destroy()
        self.dock.hide()
        self.note_drafts.prune()
        if record is None:
            self.body.pack_start(
                text_label(_("Select a record to inspect its details and links.")),
                False,
                False,
                0,
            )
        else:
            assert self.target is not None
            kind, handle = self.target
            database = self.manager.dbstate.db
            if kind == "Person":
                page = self.manager.active_page
                pdata = getattr(page, "pdata", None)
                if getattr(pdata, "id", None) == "familyworkspaceview":
                    self.heading.set_text(_("Person details"))
                    self.render_tree_person(record)
                    self.render_research_dock(record)
                else:
                    self.heading.set_text(_("Research inspector"))
                    self.render_person(record)
                self.body.pack_start(
                    record_tag_panel(record, self.links, self.manager), False, False, 0
                )
                self.body.show_all()
                return
            self.body.pack_start(
                text_label(
                    record_label(database, kind, record), "gramps-person-section"
                ),
                False,
                False,
                0,
            )
            private = getattr(record, "get_privacy", lambda: False)()
            self.body.pack_start(
                text_label(
                    (
                        _("Private record")
                        if private
                        else RECORD_VIEWS.get(kind, ("", kind))[1]
                    ),
                    "dim-label",
                ),
                False,
                False,
                0,
            )
            edit = Gtk.Button(label=_("Open full editor"))
            edit.set_sensitive(not database.readonly)
            edit.connect("clicked", self.cb_open, kind, handle, True)
            self.body.pack_start(edit, False, False, 0)
            tabs = Gtk.Notebook()
            tabs.set_scrollable(True)
            tabs.get_style_context().add_class("gramps-inspector-tabs")
            self.body.pack_start(tabs, True, True, 0)
            if isinstance(record, (DNATest, DNAMatch)):
                if isinstance(record, DNAMatch) and segment_state is not None:
                    self.dna_segment_state = segment_state
                for title, content in dna_pages(
                    record,
                    database,
                    self.links,
                    segment_state,
                    manager=self.manager,
                    research_state=research_state,
                ):
                    tabs.append_page(content, Gtk.Label(label=title))
            elif isinstance(record, Place):
                event_date = None
                if self.place_event_context is not None:
                    context_database, context_handle, event_date = (
                        self.place_event_context
                    )
                    if context_database is not database or context_handle != handle:
                        event_date = None
                self.place_history = HistoricalPlaceBrowser(
                    self.manager,
                    database,
                    record.handle,
                    lambda refs: question_record_links(self.manager, database, refs),
                    lambda: self.target == ("Place", handle),
                    event_date=event_date,
                    state=self.place_history_state,
                )
                for title, content in place_pages(
                    record,
                    self.links,
                    lambda: show_place_map(self.manager, database, record.handle),
                    database=database,
                    event_date=event_date,
                    manager=self.manager,
                    history_browser=self.place_history,
                ):
                    tabs.append_page(content, Gtk.Label(label=title))
            elif isinstance(record, Event):
                event_snapshot = record.serialize()

                def event_context_current() -> bool:
                    """Bind deferred participant loading to this exact event state."""
                    if (
                        database is not self.manager.dbstate.db
                        or self.target != (kind, handle)
                        or not database.is_open()
                    ):
                        return False
                    try:
                        current_event = database.get_event_from_handle(handle)
                    except HandleError:
                        return False
                    return (
                        current_event is not None
                        and current_event.serialize() == event_snapshot
                    )

                for title, content in event_pages(
                    record,
                    database,
                    self.links,
                    lambda target: edit_participation(self.manager, database, target),
                    (
                        self.cb_open_place_with_event_date
                        if not self.pin.get_active()
                        else None
                    ),
                    defer_participants=True,
                    is_current=event_context_current,
                    manager=self.manager,
                ):
                    tabs.append_page(content, Gtk.Label(label=title))
            elif isinstance(record, (Source, Citation, Repository)):
                for title, content in evidence_pages(record, self.manager, self.links):
                    if isinstance(content, EvidenceReader) and reader_state:
                        content.restore_state(reader_state)
                    tabs.append_page(content, Gtk.Label(label=title))
            elif isinstance(record, Family):
                for title, content in family_pages(record, self.manager, self.links):
                    tabs.append_page(content, Gtk.Label(label=title))
            elif isinstance(record, Media):
                for title, content in media_pages(
                    record, self.manager, self.links, note_preview
                ):
                    tabs.append_page(content, Gtk.Label(label=title))
            elif isinstance(record, Note):
                details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                fields = Gtk.Grid(column_spacing=12, row_spacing=6)
                note_format = (
                    _("Preformatted")
                    if record.get_format() == Note.FORMATTED
                    else _("Flowed")
                )
                for row, (title, value) in enumerate(
                    (
                        (_("Note ID"), record.get_gramps_id()),
                        (_("Type"), str(record.get_type())),
                        (_("Format"), note_format),
                    )
                ):
                    label = text_label(title, "gramps-caption")
                    value_label = text_label(str(value) if value else _("Not recorded"))
                    fields.attach(label, 0, row, 1, 1)
                    fields.attach(value_label, 1, row, 1, 1)
                details.pack_start(fields, False, False, 0)
                preview = note_preview(record)
                scroll = Gtk.ScrolledWindow()
                scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
                scroll.set_min_content_height(180)
                scroll.add(preview)
                details.pack_start(scroll, True, True, 0)
                tabs.append_page(details, Gtk.Label(label=_("Details")))
                tabs.append_page(
                    record_tag_panel(record, self.links, self.manager),
                    Gtk.Label(label=_("Tags")),
                )
            else:
                details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                seen = set()
                for value in record.get_text_data_list():
                    if value and value not in seen:
                        seen.add(value)
                        details.pack_start(text_label(str(value)), False, False, 0)
                tabs.append_page(details, Gtk.Label(label=_("Details")))
            outgoing = record.get_referenced_handles_recursively()
            tabs.append_page(self.links(outgoing), Gtk.Label(label=_("Links")))
            used: Gtk.Widget
            if kind == "Source":
                used = RetryableBacklinks(self, database, SourceHandle(handle))
            else:
                try:
                    backlinks = list(database.find_backlink_handles(handle))
                    used = self.links(backlinks)
                except NotImplementedError:
                    used = text_label(
                        _("Backlinks are unavailable for this database view.")
                    )
            tabs.append_page(used, Gtk.Label(label=_("Used by")))
            self.record_tabs = tabs
            self.record_tab_target = (database, self.target)
            tabs.show_all()
            if selected_section:
                for index in range(tabs.get_n_pages()):
                    section_page = tabs.get_nth_page(index)
                    if section_page is not None and (
                        section_page.get_name() == selected_section
                        or tabs.get_tab_label_text(section_page) == selected_section
                    ):
                        tabs.set_current_page(index)
                        break
        self.body.show_all()

    def section(self, title: str) -> Gtk.Box:
        """Create a distinct, compact inspector section."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.get_style_context().add_class("gramps-inspector-section")
        box.pack_start(text_label(title, "gramps-person-section"), False, False, 0)
        self.body.pack_start(box, False, False, 0)
        return box

    def render_tree_person(self, person: Person) -> None:
        """Keep a chart selection's facts, family and evidence beside the tree."""
        database = self.manager.dbstate.db
        header = Gtk.Box(spacing=12)
        portrait = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        portrait.pack_start(
            person_avatar(person, 88, database, portrait=True), False, False, 0
        )
        edit = Gtk.Button(label=_("Edit"))
        edit.set_sensitive(not database.readonly)
        edit.connect("clicked", self.cb_open, "Person", person.handle, True)
        portrait.pack_start(edit, False, False, 0)
        header.pack_start(portrait, False, False, 0)
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        identity.pack_start(
            text_label(name_displayer.display(person), "gramps-person-section"),
            False,
            False,
            0,
        )
        identity.pack_start(
            text_label(person_lifespan(database, person, compact=True)), False, False, 0
        )
        for title, reference in (
            (_("Birth"), person.get_birth_ref()),
            (_("Death"), person.get_death_ref()),
        ):
            event = (
                record_object(database, "Event", reference.ref) if reference else None
            )
            if event:
                identity.pack_start(
                    text_label(
                        "%s · %s\n%s"
                        % (
                            title,
                            date_displayer.display(event.get_date_object()),
                            place_displayer.display_event(database, event),
                        ),
                        "gramps-caption",
                    ),
                    False,
                    False,
                    0,
                )
        header.pack_start(identity, True, True, 0)
        self.body.pack_start(header, False, False, 0)
        tabs = Gtk.Notebook()
        tabs.get_style_context().add_class("gramps-inspector-tabs")
        tabs.set_scrollable(True)
        summary = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        for title, family_handles, child_links in (
            (_("Parents"), person.get_parent_family_handle_list(), False),
            (_("Partners"), person.get_family_handle_list(), False),
            (_("Children"), person.get_family_handle_list(), True),
        ):
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            group.pack_start(
                text_label(title, "gramps-person-section"), False, False, 0
            )
            relatives: list[tuple[str, AnyHandle]] = []
            for family_handle in family_handles:
                family = record_object(database, "Family", family_handle)
                if family:
                    handles = (
                        [ref.ref for ref in family.get_child_ref_list()]
                        if child_links
                        else [family.get_father_handle(), family.get_mother_handle()]
                    )
                    relatives.extend(
                        ("Person", handle)
                        for handle in handles
                        if handle and handle != person.handle
                    )
            group.pack_start(self.links(relatives), False, False, 0)
            if title == _("Partners"):
                for family_handle in family_handles:
                    family = record_object(database, "Family", family_handle)
                    if family:
                        relationship, detail = family_union_text(database, family)
                        if detail:
                            group.pack_start(
                                text_label(
                                    "%s · %s"
                                    % (relationship, detail.replace("\n", " · ")),
                                    "gramps-caption",
                                ),
                                False,
                                False,
                                0,
                            )
            summary.pack_start(group, False, False, 0)
        facts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        events, _citations, sources = person_evidence(database, person)
        for event in events:
            facts.pack_start(
                text_label(str(event.get_type()), "gramps-person-section"),
                False,
                False,
                0,
            )
            facts.pack_start(
                text_label(
                    " · ".join(
                        filter(
                            None,
                            (
                                date_displayer.display(event.get_date_object()),
                                place_displayer.display_event(database, event),
                            ),
                        )
                    )
                ),
                False,
                False,
                0,
            )
        summary.pack_start(Gtk.Separator(), False, False, 0)
        summary.pack_start(
            text_label(_("Evidence coverage"), "gramps-person-section"), False, False, 0
        )
        cited = sum(
            any(
                record_object(database, "Citation", handle)
                for handle in event.get_citation_list()
            )
            for event in events
        )
        coverage = Gtk.ProgressBar()
        coverage.set_fraction(cited / len(events) if events else 0)
        coverage.set_tooltip_text(
            _(
                "Events with at least one linked citation; this does not assess the quality or completeness of the evidence."
            )
        )
        summary.pack_start(coverage, False, False, 0)
        summary.pack_start(
            text_label(
                _("%(cited)d of %(total)d events have citations")
                % {"cited": cited, "total": len(events)},
                "gramps-caption",
            ),
            False,
            False,
            0,
        )
        summary.pack_start(
            text_label(
                ngettext("%d linked source", "%d linked sources", len(sources))
                % len(sources),
                "gramps-caption",
            ),
            False,
            False,
            0,
        )
        for title, widget in (
            (_("Summary"), summary),
            (_("Facts (%d)") % len(events), facts),
            (
                _("Sources (%d)") % len(sources),
                self.links([("Source", handle) for handle in sorted(sources)]),
            ),
            (
                _("Media (%d)") % len(person.get_media_list()),
                self.links([("Media", ref.ref) for ref in person.get_media_list()]),
            ),
        ):
            tabs.append_page(widget, Gtk.Label(label=title))
        self.body.pack_start(tabs, False, False, 0)
        open_person = Gtk.Button(label=_("Open full person record"))
        open_person.connect("clicked", self.cb_person_workspace, person.handle)
        self.body.pack_start(open_person, False, False, 0)

    def cb_person_workspace(self, button: Gtk.Button, handle: PersonHandle) -> None:
        """Open the complete person workspace using the same native selection."""
        if not self.manager.hpane.get_sensitive() or not record_object(
            self.manager.dbstate.db, "Person", handle
        ):
            return
        for category, views in enumerate(self.manager.get_views()):
            for index, (pdata, _factory) in enumerate(views):
                if pdata.id == "personworkspaceview":
                    self.manager.goto_page(category, index)
                    self.manager.uistate.set_active(
                        handle, "Person", self.manager.active_page.navigation_group()
                    )
                    return

    def render_research_dock(self, person: Person) -> None:
        """Keep native notes and event places in view below the family chart."""
        for title, kind in (
            (_("Research notes"), "notes"),
            (_("Places and maps"), "places"),
        ):
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            panel.get_style_context().add_class("gramps-dock-panel")
            heading = Gtk.Box(spacing=8)
            heading.get_style_context().add_class("gramps-inspector-heading")
            heading.pack_start(
                text_label(title, "gramps-person-section"), True, True, 0
            )
            tools = Gtk.Button(label=_("Research Widgets"))
            tools.set_tooltip_text(_("Configure native and add-on panels"))
            tools.connect("clicked", self.cb_gramplets)
            heading.pack_end(tools, False, False, 0)
            collapse = Gtk.Button.new_from_icon_name(
                (
                    "pan-down-symbolic"
                    if kind in self.dock_collapsed
                    else "pan-up-symbolic"
                ),
                Gtk.IconSize.MENU,
            )
            collapse.set_tooltip_text(
                _("Expand panel")
                if kind in self.dock_collapsed
                else _("Collapse panel")
            )
            collapse.connect("clicked", self.cb_toggle_dock, kind)
            heading.pack_end(collapse, False, False, 0)
            close = Gtk.Button.new_from_icon_name(
                "window-close-symbolic", Gtk.IconSize.MENU
            )
            close.set_tooltip_text(_("Hide panel; reopen from View tools"))
            close.connect("clicked", self.cb_close_dock, kind)
            heading.pack_end(close, False, False, 0)
            panel.pack_start(heading, False, False, 0)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_height(148)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            content.set_border_width(10)
            content.pack_start(
                (
                    self.notes_dock(person)
                    if kind == "notes"
                    else self.places_dock(person)
                ),
                True,
                True,
                0,
            )
            scroll.add(content)
            panel.pack_start(scroll, True, True, 0)
            self.dock.pack_start(panel, True, True, 0)
            panel.show_all()
            scroll.set_visible(kind not in self.dock_collapsed)
            panel.set_visible(kind not in self.dock_hidden)
        self.dock.set_homogeneous(True)
        self.cb_visibility()

    def cb_toggle_dock(self, button: Gtk.Button, kind: str) -> None:
        """Collapse the panel without discarding any note draft."""
        self.dock_collapsed.symmetric_difference_update({kind})
        self.render()

    def cb_close_dock(self, button: Gtk.Button, kind: str) -> None:
        """Hide this panel while keeping unsaved drafts available."""
        self.dock_hidden.add(kind)
        self.render()

    def show_dock(self) -> None:
        """Restore both research panels from the permanent view-tools control."""
        self.dock_hidden.clear()
        self.dock_collapsed.clear()
        self.render()

    def cb_gramplets(self, button: Gtk.Button) -> None:
        """Control the current view's real Gramplet bars with their native actions."""
        self.close_gramplet_controls()
        page = self.manager.active_page
        if page is None:
            return
        popover = Gtk.Popover.new(button)
        self.gramplet_popover = popover
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_border_width(16)
        content.pack_start(
            text_label(_("Research Widgets for this view"), "gramps-person-section"),
            False,
            False,
            0,
        )
        content.pack_start(
            text_label(
                _(
                    "Panels follow this view's active record. Each view keeps its own add-ons and settings."
                )
            ),
            False,
            False,
            0,
        )
        for attribute, label, action in (
            ("sidebar", _("Side panels"), "win.Sidebar"),
            ("bottombar", _("Bottom panels"), "win.Bottombar"),
        ):
            bar = getattr(page, attribute, None)
            if not isinstance(bar, GrampletBar):
                continue
            row = Gtk.Box(spacing=12)
            visible = Gtk.CheckButton.new_with_label(label)
            visible.set_action_name(action)
            row.pack_start(visible, True, True, 0)
            menu = bar.create_menu_button(_("Add / remove"))
            menu.set_name("research-dock-" + attribute + "-menu")
            menu.set_tooltip_text(
                _("Choose compatible Research Widgets for %s") % label
            )
            row.pack_end(menu, False, False, 0)
            content.pack_start(row, False, False, 0)
        configure = Gtk.Button(label=_("Panel and view settings…"))

        def cb_configure(_button: Gtk.Button) -> None:
            """Open the original options only while their captured view is current."""
            if self.manager.active_page is page and not self.closing_tree:
                self.close_gramplet_controls()
                page.configure()

        configure.connect("clicked", cb_configure)
        content.pack_start(configure, False, False, 0)
        restore = Gtk.Button(label=_("Show research panels"))
        restore.connect("clicked", self.cb_restore_dock)
        content.pack_start(restore, False, False, 0)
        popover.add(content)
        popover.connect("closed", self.cb_gramplet_controls_closed)
        self.gramplet_anchor = (
            button,
            button.connect("destroy", self.cb_gramplet_anchor_destroyed, popover),
        )
        popover.show_all()
        popover.popup()

    def cb_restore_dock(self, button: Gtk.Button) -> None:
        """Restore hidden panels without changing native add-on configuration."""
        self.close_gramplet_controls()
        self.show_dock()

    def cb_gramplet_anchor_destroyed(
        self, button: Gtk.Button, popover: Gtk.Popover
    ) -> None:
        """Release controls when the record dock is rebuilt or removed."""
        if self.gramplet_popover is popover:
            self.close_gramplet_controls()

    def cb_gramplet_controls_closed(self, popover: Gtk.Popover) -> None:
        """Drop actions bound to a dismissed Gramplet chooser."""
        if self.gramplet_popover is popover:
            self.close_gramplet_controls()

    def close_gramplet_controls(self) -> None:
        """Discard the chooser without destroying or moving any native panel."""
        if self.gramplet_anchor is not None:
            button, handler = self.gramplet_anchor
            self.gramplet_anchor = None
            button.disconnect(handler)
        popover, self.gramplet_popover = self.gramplet_popover, None
        if popover is not None:
            popover.destroy()

    def notes_dock(self, person: Person) -> Gtk.Box:
        """Choose among all saved notes and edit through the native styled editor."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        choices = Gtk.ComboBoxText()
        for renderer in choices.get_cells():
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            renderer.set_property("width-chars", 20)
            renderer.set_property("max-width-chars", 40)
        handles = list(person.get_note_list())
        for draft in self.note_drafts.drafts:
            if (
                draft.database is self.manager.dbstate.db
                and draft.dirty()
                and draft.handle not in handles
            ):
                handles.append(draft.handle)
        for handle in handles:
            note = record_object(self.manager.dbstate.db, "Note", handle)
            if note:
                choices.append(
                    handle, note.get().split("\n", 1)[0][:80] or str(note.get_type())
                )
            else:
                choices.append(handle, _("Unsaved draft — note unavailable"))
        toolbar = Gtk.Box(spacing=8)
        toolbar.pack_start(choices, True, True, 0)
        box.pack_start(toolbar, False, False, 0)
        preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(preview, True, True, 0)
        selected = self.note_choices.get(person.handle)
        if not selected or not choices.set_active_id(selected):
            choices.set_active(0)
        choices.connect("changed", self.cb_dock_note, preview, person.handle)
        self.cb_dock_note(choices, preview, person.handle)
        return box

    def cb_dock_note(
        self, choices: Gtk.ComboBoxText, preview: Gtk.Box, person_handle: PersonHandle
    ) -> None:
        """Re-resolve a note when selection changes, preserving all saved text styles."""
        for child in preview.get_children():
            if isinstance(child, NoteDraft):
                preview.remove(child)
            else:
                child.destroy()
        selected = choices.get_active_id()
        note_handle = NoteHandle(selected) if selected else None
        if note_handle:
            self.note_choices[person_handle] = note_handle
        else:
            self.note_choices.pop(person_handle, None)
        note = record_object(self.manager.dbstate.db, "Note", note_handle)
        retained = next(
            (
                draft
                for draft in self.note_drafts.drafts
                if draft.database is self.manager.dbstate.db
                and draft.handle == note_handle
            ),
            None,
        )
        preview.pack_start(
            (
                self.note_drafts.get(note)
                if note
                else (
                    retained
                    if retained is not None
                    else text_label(_("No notes linked to this person."))
                )
            ),
            True,
            True,
            0,
        )
        preview.show_all()
        self.note_drafts.prune()

    def cb_edit_dock_note(self, button: Gtk.Button, choices: Gtk.ComboBoxText) -> None:
        """Open the currently selected note without changing its owners or formatting."""
        handle = choices.get_active_id()
        if handle:
            open_record(self.manager, "Note", NoteHandle(handle), True)

    def places_dock(self, person: Person) -> Gtk.Box:
        """Show original place media, hierarchy and recorded participants together."""
        database = self.manager.dbstate.db
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        events, _citations, _sources = person_evidence(database, person)
        seen = set()
        for event in events:
            handle = event.get_place_handle()
            if not handle or handle in seen:
                continue
            seen.add(handle)
            place = record_object(database, "Place", handle)
            if not place:
                continue
            row = Gtk.Box(spacing=14)
            for reference in place.get_media_list()[:1]:
                media = record_object(database, "Media", reference.ref)
                path = media_path_full(database, media.get_path()) if media else ""
                if (
                    media
                    and media.get_mime_type().startswith("image/")
                    and Path(path).is_file()
                ):
                    row.pack_start(
                        Gtk.Image.new_from_pixbuf(
                            get_thumbnail_image(
                                path, media.get_mime_type(), reference.get_rectangle()
                            )
                        ),
                        False,
                        False,
                        0,
                    )
            identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            identity.pack_start(
                text_label(
                    place_displayer.display(database, place), "gramps-person-section"
                ),
                False,
                False,
                0,
            )
            identity.pack_start(
                text_label(str(place.get_type()), "gramps-caption"), False, False, 0
            )
            for parent in place.get_placeref_list():
                enclosing = record_object(database, "Place", parent.ref)
                if enclosing:
                    identity.pack_start(
                        text_label(
                            place_displayer.display(database, enclosing),
                            "gramps-caption",
                        ),
                        False,
                        False,
                        0,
                    )
            if place.get_latitude() and place.get_longitude():
                identity.pack_start(
                    text_label(
                        _("Coordinates: %(lat)s, %(lon)s")
                        % {"lat": place.get_latitude(), "lon": place.get_longitude()},
                        "gramps-caption",
                    ),
                    False,
                    False,
                    0,
                )
            open_place = Gtk.Button(label=_("Open place and map tools"))
            open_place.set_halign(Gtk.Align.START)
            open_place.connect("clicked", self.cb_open, "Place", handle, False)
            identity.pack_start(open_place, False, False, 0)
            row.pack_start(identity, True, True, 0)
            related = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            related.pack_start(
                text_label(_("Associated people"), "gramps-person-section"),
                False,
                False,
                0,
            )
            participants: set[PersonHandle] = set()
            try:
                for owner_kind, owner_handle in database.find_backlink_handles(
                    handle, ["Event"]
                ):
                    for kind, record_handle in database.find_backlink_handles(
                        owner_handle, ["Person", "Family"]
                    ):
                        if kind == "Person":
                            participants.add(record_handle)
                        elif kind == "Family":
                            family = record_object(database, kind, record_handle)
                            if family:
                                participants.update(
                                    value
                                    for value in (
                                        family.get_father_handle(),
                                        family.get_mother_handle(),
                                    )
                                    if value
                                )
                        if len(participants) >= 6:
                            break
                    if len(participants) >= 6:
                        break
                related.pack_start(
                    self.links(
                        [("Person", value) for value in sorted(participants)[:6]]
                    ),
                    False,
                    False,
                    0,
                )
                if len(participants) >= 6:
                    related.pack_start(
                        text_label(
                            _(
                                "Showing up to six people. Open the place record for all references."
                            ),
                            "gramps-caption",
                        ),
                        False,
                        False,
                        0,
                    )
            except NotImplementedError:
                related.pack_start(
                    text_label(_("Backlinks are unavailable for this database view.")),
                    False,
                    False,
                    0,
                )
            row.pack_end(related, True, True, 0)
            box.pack_start(row, False, False, 0)
        if not seen:
            box.pack_start(
                text_label(_("No event places linked to this person.")), False, False, 0
            )
        return box

    def render_person(self, person: Person) -> None:
        """Show actual research context instead of the person's internal ID alone."""
        database = self.manager.dbstate.db
        page_id = getattr(getattr(self.manager.active_page, "pdata", None), "id", None)
        if self.pin.get_active() or page_id != "personworkspaceview":
            self.body.pack_start(
                text_label(name_displayer.display(person), "gramps-person-section"),
                False,
                False,
                0,
            )
        providers = self.section(_("Hints & matches"))
        status, logged = familysearch_status()
        hints = self.provider_section(
            providers, "FamilySearch", "system-search-symbolic"
        )
        hints.pack_start(
            text_label(_("Historical record hints are not connected."), "dim-label"),
            False,
            False,
            0,
        )
        accounts = Gtk.Button(label=_("Manage hint connectors"))
        accounts.set_halign(Gtk.Align.START)
        accounts.connect("clicked", self.cb_accounts)
        hints.pack_start(accounts, False, False, 0)
        providers.pack_start(Gtk.Separator(), False, False, 4)
        profile = self.provider_section(
            providers, _("Linked tree profile"), "view-family-symbolic"
        )
        fsid = linked_familysearch_id(self.manager.dbstate, person.handle)
        profile.pack_start(
            text_label(
                _("Linked profile: %s") % fsid if fsid else _("No linked profile")
            ),
            False,
            False,
            0,
        )
        profile.pack_start(text_label(status, "dim-label"), False, False, 0)
        compare = Gtk.Button(label=_("Compare tree profile"))
        compare.set_halign(Gtk.Align.START)
        compare.set_sensitive(
            bool(
                fsid
                and logged
                and config.get("familysearch.enable")
                and not database.readonly
            )
        )
        stale_status = comparison_status_label()
        compare.connect(
            "clicked",
            self.cb_compare,
            person.handle,
            database,
            fsid,
            stale_status,
        )
        profile.pack_start(compare, False, False, 0)
        profile.pack_start(stale_status, False, False, 0)
        providers.pack_start(Gtk.Separator(), False, False, 4)
        wikitree = self.provider_section(
            providers, "WikiTree", "applications-internet-symbolic"
        )
        wikitree.pack_start(
            text_label(
                _("Profile matching needs a connected integration."), "dim-label"
            ),
            False,
            False,
            0,
        )
        accounts = Gtk.Button(label=_("Manage integrations"))
        accounts.set_halign(Gtk.Align.START)
        accounts.connect("clicked", self.cb_accounts)
        wikitree.pack_start(accounts, False, False, 0)
        questions = self.section(_("Research questions"))
        found = False
        for handle in person.get_note_list():
            note = record_object(database, "Note", handle)
            if note is not None and note.get_type() == NoteType.TODO:
                preview = note_preview(note)
                preview.get_style_context().add_class("gramps-research-question")
                questions.pack_start(preview, False, False, 0)
                found = True
        if not found:
            questions.pack_start(
                text_label(
                    _("No research question attached to this person."), "dim-label"
                ),
                False,
                False,
                0,
            )
        add_note = Gtk.Button(label=_("Add research question"))
        add_note.set_sensitive(not database.readonly)
        add_note.connect("clicked", self.cb_question, person.handle, database)
        questions.pack_start(add_note, False, False, 0)
        references = list(person.get_referenced_handles_recursively())
        for ref in person.get_event_ref_list():
            event = record_object(database, "Event", ref.ref)
            if event:
                references.extend(event.get_referenced_handles_recursively())
        for family_handle in person.get_family_handle_list():
            family = record_object(database, "Family", family_handle)
            if family:
                references.extend(family.get_referenced_handles_recursively())
                for ref in family.get_event_ref_list():
                    event = record_object(database, "Event", ref.ref)
                    if event:
                        references.extend(event.get_referenced_handles_recursively())
        source_links = []
        for kind, reference_handle in references:
            citation = (
                record_object(database, "Citation", reference_handle)
                if kind == "Citation"
                else None
            )
            if citation:
                source_links.append(("Source", citation.get_reference_handle()))
        source_links = list(dict.fromkeys(source_links))
        sources = self.section(
            glocale.translation.ngettext(
                "Related source (%d)", "Related sources (%d)", len(source_links)
            )
            % len(source_links)
        )
        sources.pack_start(self.links(source_links, numbered=True), False, False, 0)
        add_note = Gtk.Button(label=_("Add note"))
        add_note.set_image(workspace_icon("text-x-generic-symbolic", 18))
        add_note.set_always_show_image(True)
        add_note.set_halign(Gtk.Align.START)
        add_note.set_sensitive(not database.readonly)
        add_note.connect("clicked", self.cb_note, person.handle, database)
        sources.pack_start(add_note, False, False, 8)
        links = Gtk.Expander(label=_("All record links and references"))
        links.add(self.links(person.get_referenced_handles_recursively()))
        self.body.pack_start(links, False, False, 0)
        used = Gtk.Expander(label=_("Used by"))
        try:
            used.add(self.links(list(database.find_backlink_handles(person.handle))))
        except NotImplementedError:
            used.add(text_label(_("Backlinks are unavailable for this database view.")))
        self.body.pack_start(used, False, False, 0)

    @staticmethod
    def provider_section(parent: Gtk.Box, title: str, icon_name: str) -> Gtk.Box:
        """Align provider evidence and actions with the approved inspector hierarchy."""
        row = Gtk.Box(spacing=12)
        icon = (
            provider_icon(title, 36)
            if title in ("FamilySearch", "WikiTree")
            else workspace_icon(icon_name, 36)
        )
        icon.set_valign(Gtk.Align.START)
        row.pack_start(icon, False, False, 0)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        details.pack_start(text_label(title, "gramps-person-section"), False, False, 0)
        row.pack_start(details, True, True, 0)
        parent.pack_start(row, False, False, 0)
        return details

    def cb_compare(
        self,
        button: Gtk.Button,
        handle: PersonHandle,
        database: DbReadBase,
        expected_fsid: str,
        status_label: Gtk.Label,
    ) -> None:
        """Recheck the rendered tree, person and profile before comparison."""
        open_familysearch_comparison(
            self.manager.dbstate,
            self.manager.uistate,
            handle,
            expected_database=database,
            expected_fsid=expected_fsid,
            on_stale=lambda: show_stale_comparison(status_label),
        )

    def cb_accounts(self, button: Gtk.Button) -> None:
        """Open the registered integration management view."""
        for category, views in enumerate(self.manager.get_views()):
            for index, (pdata, _viewclass) in enumerate(views):
                if pdata.id == "connectionsview":
                    self.manager.goto_page(category, index)
                    return

    def cb_question(
        self, button: Gtk.Button, handle: AnyHandle, database: DbReadBase | None = None
    ) -> None:
        """Create a To Do note through the native person's notes workflow."""
        if database is not None and database is not self.manager.dbstate.db:
            return
        self.add_person_note(handle, question=True)

    def cb_note(
        self, button: Gtk.Button, handle: AnyHandle, database: DbReadBase | None = None
    ) -> None:
        """Open the original add-note workflow for the inspected person."""
        if database is not None and database is not self.manager.dbstate.db:
            return
        self.add_person_note(handle, question=False)

    def add_person_note(self, handle: AnyHandle, question: bool) -> None:
        """Preserve native note ownership, draft handling and read-only guards."""
        database = self.manager.dbstate.db
        person = record_object(database, "Person", handle)
        if (
            person is None
            or database.readonly
            or not self.manager.hpane.get_sensitive()
        ):
            return
        try:
            editor = EditPerson(self.manager.dbstate, self.manager.uistate, [], person)
            if not question:
                editor.note_tab.add_button_clicked(None)
                return
            note = Note()
            note.set_type(NoteType.TODO)
            EditNote(
                self.manager.dbstate,
                self.manager.uistate,
                editor.track,
                note,
                editor.note_tab.capture_append(editor.note_tab.add_callback),
                extratype=[NoteType.TODO],
            )
        except WindowActiveError:
            pass

    def links(
        self, references: Iterable[tuple[str, AnyHandle | None]], numbered: bool = False
    ) -> Gtk.Box:
        """Keep distinct record types and handles when showing shared references."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for index, (kind, handle) in enumerate(dict.fromkeys(references), 1):
            record = record_object(self.manager.dbstate.db, kind, handle)
            if record is None or not handle:
                box.pack_start(
                    text_label(_("Linked record unavailable")), False, False, 0
                )
                continue
            button = Gtk.Button()
            button.get_style_context().add_class("gramps-inspector-link")
            label = (
                "%s (%s)"
                % (
                    name_displayer.display(record),
                    person_lifespan(self.manager.dbstate.db, record, compact=True),
                )
                if kind == "Person"
                else record_label(self.manager.dbstate.db, kind, record)
            )
            if numbered:
                row = Gtk.Box(spacing=8)
                icon = workspace_icon("text-x-generic-symbolic", 18)
                icon.set_valign(Gtk.Align.START)
                row.pack_start(icon, False, False, 0)
                title = record.get_title() if kind == "Source" else label
                row.pack_start(
                    text_label("%d. %s" % (index, title or label)), True, True, 0
                )
                button.add(row)
                button.set_tooltip_text(label)
            else:
                button.add(text_label(label))
            button.connect("clicked", self.cb_open, kind, handle, False)
            box.pack_start(button, False, False, 0)
        if not references:
            box.pack_start(text_label(_("No linked records")), False, False, 0)
        return box

    def cb_open(
        self, button: Gtk.Button, kind: str, handle: AnyHandle, edit: bool
    ) -> None:
        """Resolve the target again before using native navigation or editing."""
        if kind == "Place":
            self.place_event_context = None
        open_record(self.manager, kind, handle, edit)

    def cb_open_place_with_event_date(
        self, handle: AnyHandle, event_date: Date
    ) -> None:
        """Open the linked place with a transient date from its originating event."""
        if self.pin.get_active():
            return
        database = self.manager.dbstate.db
        self.place_event_context = (
            (database, handle, deepcopy(event_date))
            if not event_date.is_empty()
            else None
        )
        if not open_record(self.manager, "Place", handle):
            self.place_event_context = None

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Remove all callbacks and scheduled work on window destruction."""
        self.note_drafts.detach()
        self.note_drafts.destroy()
        self.close_gramplet_controls()
        self.manager.window.disconnect(self.resize_handler)
        self.manager.window.disconnect(self.owner_destroy_handler)
        popover, self.popover = self.popover, None
        if popover is not None:
            popover.destroy()
        if self.resize_idle:
            GLib.source_remove(self.resize_idle)
        self.dock.destroy()
        if self.idle:
            GLib.source_remove(self.idle)
        if self.history:
            self.history[0].disconnect(self.history[1])
        disconnect_records(self.connections)
        disconnect_records(self.database_connections)
        for ident in self.appearance:
            config.disconnect(ident)

    def cb_owner_destroyed(self, window: Gtk.Window) -> None:
        """Release a compact inspector even while it is detached from the pane."""
        self.destroy()


# -------------------------------------------------------------------------
# ResearchDesk
# -------------------------------------------------------------------------
class ResearchDesk(Gtk.Box):
    """A tree-local starting point above the original configurable Gramplet grid."""

    def __init__(self, manager: Any) -> None:
        """Use existing records, TODO notes and native history without a new schema."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.manager = manager
        self.question_idle = 0
        self.refresh_idle = 0
        self.question_handles: Iterator[NoteHandle] | None = None
        self.question_database: DbReadBase | None = None
        self.question_count = 0
        self.question_limit = 8
        self.sections: Gtk.Notebook | None = None
        self.question_failures: list[str] = []
        self.question_failure_count = 0
        self.question_status: Gtk.Label | None = None
        self.question_diagnostics: Gtk.Label | None = None
        self.question_retry: Gtk.Button | None = None
        self.question_more: Gtk.Button | None = None
        self.questions: Gtk.Box | None = None
        self.saved_search_kind = "Person"
        self.saved_search_query = ""
        self.saved_search_position = 0
        self.search_database: DbReadBase | None = None
        self.search_rows: Gtk.Box | None = None
        self.search_query: Gtk.SearchEntry | None = None
        self.search_status: Gtk.Label | None = None
        self.assistant_slot: Gtk.Box | None = None
        self.coverage_idle = 0
        self.coverage_handles: (
            Generator[tuple[PersonHandle, Coverage | None], None, None] | None
        ) = None
        self.coverage_all: Gtk.CheckButton | None = None
        self.coverage_revision: int | None = None
        self.coverage_database: DbReadBase | None = None
        self.coverage_results: list[tuple[Fraction, int, PersonHandle, Coverage]] = []
        self.coverage_summary_lines: list[str] = []
        self.coverage_scanned = 0
        self.coverage_unavailable = 0
        self.coverage_gaps = 0
        self.coverage_limited = False
        self.coverage_status: Gtk.Label | None = None
        self.coverage_rows: Gtk.Box | None = None
        self.coverage_button: Gtk.Button | None = None
        self.coverage_cancel: Gtk.Button | None = None
        self.coverage_export: Gtk.Button | None = None
        self.database_connections: list[tuple[Any, int]] = []
        self.set_border_width(18)
        self.set_no_show_all(True)
        self.get_style_context().add_class("gramps-research-desk")
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.pack_start(self.body, True, True, 0)
        self.connections = [
            (
                manager.dbstate,
                manager.dbstate.connect("database-changed", self.cb_changed),
            ),
            (manager.dbstate, manager.dbstate.connect("no-database", self.cb_closed)),
            (
                manager.uistate,
                manager.uistate.connect("filters-changed", self.cb_filters_changed),
            ),
        ]
        self.callback = config.connect("interface.modern-workspace", self.cb_appearance)
        self.connect("destroy", self.cb_destroy)
        self.cb_appearance()
        self.cb_changed()

    def cb_appearance(self, *args: Any) -> None:
        """Leave the established dashboard available in classic appearance."""
        self.set_visible(config.get("interface.modern-workspace"))

    def cb_closed(self, *args: Any) -> None:
        """Erase the old tree's titles before its database is closed."""
        self.manager._tree_starter_state = None
        disconnect_records(self.database_connections)
        self.question_limit = 8
        self.reset_search_context()
        self.clear_body()

    def reset_search_context(self) -> None:
        """Discard query and focus state when its family tree is no longer current."""
        self.search_database = None
        self.saved_search_query = ""
        self.saved_search_position = 0
        self.saved_search_kind = "Person"

    def clear_body(self) -> None:
        """Cancel pending reads and discard the previous research context."""
        self.sections = None
        if self.question_idle:
            GLib.source_remove(self.question_idle)
            self.question_idle = 0
        if self.refresh_idle:
            GLib.source_remove(self.refresh_idle)
            self.refresh_idle = 0
        self.question_handles = None
        self.question_database = None
        self.question_count = 0
        self.question_failures = []
        self.question_failure_count = 0
        self.question_status = None
        self.question_diagnostics = None
        self.question_retry = None
        self.question_more = None
        self.questions = None
        self.search_rows = None
        self.search_query = None
        self.search_status = None
        if self.coverage_idle:
            GLib.source_remove(self.coverage_idle)
            self.coverage_idle = 0
        self._close_coverage_iterator()
        self.assistant_slot = None
        self.coverage_database = None
        self.coverage_all = None
        self.coverage_revision = None
        self.coverage_results = []
        self.coverage_summary_lines = []
        self.coverage_scanned = 0
        self.coverage_limited = False
        self.coverage_status = None
        self.coverage_rows = None
        self.coverage_button = None
        self.coverage_cancel = None
        self.coverage_export = None
        for child in self.body.get_children():
            child.destroy()

    def _close_coverage_iterator(self) -> None:
        """Close any active raw coverage cursor before dropping references."""
        iterator = self.coverage_handles
        self.coverage_handles = None
        if iterator is not None:
            try:
                iterator.close()
            except Exception:
                LOG.debug("Coverage iterator close skipped", exc_info=True)

    def cb_changed(self, *args: Any) -> None:
        """Refresh the starting point on an explicit tree switch."""
        database = self.manager.dbstate.db
        if database is not self.search_database:
            self.question_limit = 8
            self.reset_search_context()
            self.search_database = database
        disconnect_records(self.database_connections)
        self.database_connections = record_signals(database, self.cb_records_changed)
        self.refresh(preserve_search=False)

    def cb_records_changed(self, *args: Any) -> None:
        """Coalesce updates while the dashboard is visible."""
        if self.coverage_database is not None:
            self.invalidate_coverage()
        if self.get_mapped() and not self.refresh_idle:
            self.refresh_idle = GLib.idle_add(self.cb_refresh)

    def cb_refresh(self) -> bool:
        """Apply a pending native-record update on the GTK thread."""
        self.refresh_idle = 0
        self.refresh()
        return False

    def start_panel(self) -> Gtk.Widget:
        """Offer safe tree entry, recovery and setup before a tree is open."""
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        panel.get_style_context().add_class("gramps-start-panel")
        panel.pack_start(workspace_icon("view-family-symbolic", 60), False, False, 0)
        heading = text_label(_("Start your family history"), "gramps-person-name")
        heading.set_halign(Gtk.Align.CENTER)
        panel.pack_start(heading, False, False, 0)
        message = text_label(
            _("Open a tree, create one or restore a backup in the family tree manager.")
        )
        message.set_halign(Gtk.Align.CENTER)
        message.set_justify(Gtk.Justification.CENTER)
        panel.pack_start(message, False, False, 0)
        start = Gtk.Button(label=_("Manage family trees"))
        start.get_style_context().add_class("suggested-action")
        start.set_action_name("win.Open")
        start.set_halign(Gtk.Align.CENTER)
        panel.pack_start(start, False, False, 0)
        actions = workspace_grid(_("Getting started"), 3)
        for title, detail, icon, action in (
            (
                _("Saved copies"),
                _("Review recent backups"),
                "computer-symbolic",
                "win.SavedCopies",
            ),
            (
                _("Preferences"),
                _("Appearance and language"),
                "emblem-system-symbolic",
                "app.preferences",
            ),
            (
                _("Shortcuts"),
                _("Learn the keyboard controls"),
                "dialog-information-symbolic",
                "win.KeyBindings",
            ),
        ):
            card = workspace_card(title, detail, icon)
            card.set_action_name(action)
            actions.add(card)
        panel.pack_start(actions, False, False, 16)
        return panel

    def tree_summary(self, database: DbReadBase, record: Person | None) -> Gtk.Widget:
        """Turn live tree totals and the active person into research entry points."""
        summary = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        heading.connect("size-allocate", cb_workspace_pair, 680)
        heading.get_style_context().add_class("gramps-desk-heading")
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        identity.set_valign(Gtk.Align.CENTER)
        state = _("Read-only tree") if database.readonly else _("Family tree")
        identity.pack_start(workspace_label(state, "gramps-eyebrow"), False, False, 0)
        identity.pack_start(
            workspace_label(
                database.get_dbname() or _("Family tree"), "gramps-person-name"
            ),
            False,
            False,
            0,
        )
        heading.pack_start(identity, True, True, 0)
        if record is not None:
            resume = Gtk.Button()
            resume.get_style_context().add_class("gramps-resume")
            name = name_displayer.display(record)
            row = Gtk.Box(spacing=12)
            row.pack_start(person_avatar(record, 46, database), False, False, 0)
            labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            labels.pack_start(
                workspace_label(_("Continue research"), "gramps-eyebrow"),
                False,
                False,
                0,
            )
            labels.pack_start(
                workspace_label(name, "gramps-card-title", 22), False, False, 0
            )
            labels.pack_start(
                workspace_label(
                    person_lifespan(database, record, compact=True),
                    "gramps-card-detail",
                ),
                False,
                False,
                0,
            )
            row.pack_start(labels, True, True, 0)
            resume.add(row)
            resume.get_accessible().set_name(
                _("Resume: %s") % record_label(database, "Person", record)
            )
            resume.connect("clicked", self.cb_resume, database, record.handle)
            heading.pack_end(resume, False, False, 0)
        summary.pack_start(heading, False, False, 0)
        grid = workspace_grid(_("Browse this tree"), 4)
        catalogue = getattr(self.manager, "get_views", None)
        routes = (
            {meta.id for group in catalogue() for meta, _factory in group}
            if catalogue
            else set()
        )
        for title, count, icon, identifier in (
            (
                _("People"),
                database.get_number_of_people(),
                "avatar-default-symbolic",
                "personlistview",
            ),
            (
                _("Families"),
                database.get_number_of_families(),
                "view-family-symbolic",
                "familyworkspaceview",
            ),
            (
                _("Events"),
                database.get_number_of_events(),
                "view-list-symbolic",
                "eventview",
            ),
            (
                _("Sources"),
                database.get_number_of_sources(),
                "text-x-generic-symbolic",
                "evidenceworkspaceview",
            ),
        ):
            card = workspace_card(str(count), title, icon)
            card.set_sensitive(identifier in routes)
            card.connect(
                "clicked", cb_workspace_view, self.manager, database, identifier
            )
            grid.add(card)
        summary.pack_start(grid, False, False, 0)
        return summary

    def refresh(self, preserve_search: bool = True) -> None:
        """Show current research context and native entry actions."""
        database = self.manager.dbstate.db
        if database is not self.search_database:
            self.question_limit = 8
            self.reset_search_context()
            self.search_database = database
            preserve_search = False
        restore_focus = False
        if preserve_search and self.search_query is not None:
            self.saved_search_query = self.search_query.get_text()
            self.saved_search_position = self.search_query.get_position()
            restore_focus = self.search_query.is_focus()
        section = (
            self.sections.get_current_page() if preserve_search and self.sections else 0
        )
        self.clear_body()
        if not database.is_open():
            self.body.pack_start(self.start_panel(), True, True, 0)
            self.body.show_all()
            return
        handle = self.manager.uistate.get_active("Person", 0)
        record = record_object(database, "Person", handle)
        self.body.pack_start(self.tree_summary(database, record), False, False, 0)
        controls = workspace_grid(_("Research actions"), 4)
        trees = Gtk.Button(label=_("Manage family trees"))
        trees.set_action_name("win.Open")
        controls.add(trees)
        question = Gtk.Button(label=_("New research question"))
        question.get_style_context().add_class("suggested-action")
        question.set_sensitive(
            database.is_open() and not getattr(database, "readonly", True)
        )
        question.connect("clicked", self.cb_question)
        controls.add(question)
        if database.is_open():
            controls.add(new_question_choices(self.manager, database))
        history = Gtk.Button(label=_("Review change history"))
        history.set_action_name("win.UndoHistory")
        controls.add(history)
        for child in controls.get_children():
            child.set_can_focus(False)
        self.body.pack_start(controls, False, False, 0)
        state = starter_state(self.manager)
        if database.is_open() and (
            (state is not None and not state.finished)
            or (state is None and database.get_number_of_people() == 0)
        ):
            starter = Gtk.Button(
                label=(
                    _("Continue first-person and evidence guide")
                    if state
                    else _("Optional first-person and evidence guide")
                )
            )
            starter.set_sensitive(not database.readonly)
            starter.connect("clicked", self.cb_tree_starter)
            self.body.pack_start(starter, False, False, 0)
        if database.is_open():
            self.sections = Gtk.Notebook()
            self.sections.get_style_context().add_class("gramps-desk-tabs")
            self.sections.set_scrollable(True)
            self.sections.get_accessible().set_name(_("Research desk sections"))
            self.body.pack_start(self.sections, True, True, 0)
            primary_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            primary_column.connect("size-allocate", cb_workspace_pair, 920)
            self.assistant_slot = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=0
            )
            self.assistant_slot.set_valign(Gtk.Align.START)
            if record:
                self.assistant_slot.pack_start(
                    ResearchAssistant(
                        self.manager,
                        database,
                        handle,
                        record_label(database, "Person", record),
                        lambda kind, target: open_record(self.manager, kind, target),
                    ),
                    False,
                    False,
                    0,
                )
            for title, panel in (
                (_("Questions & assistant"), primary_column),
                (_("Saved searches"), self.saved_searches()),
                (
                    _("Hints & matches"),
                    HintQueue(self.manager.dbstate, self.manager.uistate),
                ),
                (_("Evidence coverage"), self.coverage_worklist(database)),
            ):
                scroll = Gtk.ScrolledWindow()
                scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
                scroll.set_min_content_height(160)
                scroll.get_accessible().set_name(title)
                panel.set_border_width(10)
                scroll.add(panel)
                self.sections.append_page(scroll, Gtk.Label(label=title))
            self.question_panel = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=10
            )
            self.question_panel.set_valign(Gtk.Align.START)
            self.question_panel.get_style_context().add_class("gramps-research-panel")
            self.question_panel.pack_start(
                text_label(_("Research questions"), "gramps-person-section"),
                False,
                False,
                0,
            )
            self.question_panel.pack_start(
                text_label(
                    _(
                        "Shows To Do notes in batches. Load more to continue reading questions in this tree."
                    )
                ),
                False,
                False,
                0,
            )
            self.question_status = text_label(_("Loading research questions…"))
            self.question_diagnostics = Gtk.Label(xalign=0)
            self.question_diagnostics.set_selectable(True)
            self.question_diagnostics.set_line_wrap(True)
            self.question_diagnostics.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            workspace_status(self.question_status)
            workspace_status(self.question_diagnostics)
            self.questions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            question_scroll = Gtk.ScrolledWindow()
            question_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            question_scroll.set_min_content_height(42)
            question_scroll.set_max_content_height(420)
            question_scroll.set_propagate_natural_height(True)
            question_scroll.add(self.questions)
            self.question_retry = Gtk.Button(label=_("Retry questions"))
            self.question_retry.set_sensitive(False)
            self.question_retry.connect("clicked", self.cb_retry_questions)
            self.question_more = Gtk.Button(label=_("Load more questions"))
            self.question_more.set_sensitive(False)
            self.question_more.connect("clicked", self.cb_more_questions)
            for action in (self.question_more, self.question_retry):
                action.set_no_show_all(True)
                action.bind_property(
                    "sensitive", action, "visible", GObject.BindingFlags.SYNC_CREATE
                )
            for child in (
                self.question_status,
                self.question_diagnostics,
                question_scroll,
                self.question_more,
                self.question_retry,
            ):
                self.question_panel.pack_start(child, False, False, 0)
            primary_column.pack_start(self.question_panel, True, True, 0)
            primary_column.pack_start(
                self.assistant_slot,
                bool(record and config.get("research-assistant.enabled")),
                True,
                0,
            )
            self.start_question_scan(database)
        self.body.show_all()
        if self.sections is not None:
            self.sections.set_current_page(max(0, section))
        if (
            restore_focus
            and self.search_query is not None
            and self.search_database is self.manager.dbstate.db
            and self.search_query.get_mapped()
        ):
            self.search_query.grab_focus()
            self.search_query.set_position(self.saved_search_position)

    def saved_searches(self) -> Gtk.Frame:
        """Expose existing application-wide filters against the current tree."""
        frame = Gtk.Frame()
        frame.get_style_context().add_class("gramps-saved-searches")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.set_border_width(12)
        frame.add(content)
        heading = Gtk.Box(spacing=8)
        heading.pack_start(
            text_label(_("Saved searches"), "gramps-person-section"), True, True, 0
        )
        self.search_kind = Gtk.ComboBoxText()
        for kind, (view_id, label) in RECORD_VIEWS.items():
            if view_id:
                self.search_kind.append(kind, label)
        self.search_kind.set_active_id(self.saved_search_kind)
        self.search_kind.connect("changed", self.cb_search_kind)
        heading.pack_start(self.search_kind, False, False, 0)
        manage = Gtk.Button(label=_("Manage saved searches"))
        manage.connect("clicked", self.cb_manage_searches, self.manager.dbstate.db)
        heading.pack_end(manage, False, False, 0)
        content.pack_start(heading, False, False, 0)
        content.pack_start(
            text_label(
                _("Custom filters are shared across trees. Results use the open tree."),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        self.search_query = Gtk.SearchEntry()
        self.search_query.set_placeholder_text(_("Find a saved search…"))
        self.search_query.set_text(self.saved_search_query)
        self.search_query.set_position(self.saved_search_position)
        self.search_query.connect("search-changed", self.cb_search_query)
        content.pack_start(self.search_query, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(96)
        scroll.set_max_content_height(190)
        scroll.set_propagate_natural_height(True)
        self.search_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scroll.add(self.search_rows)
        content.pack_start(scroll, False, False, 0)
        self.search_status = text_label("")
        content.pack_start(self.search_status, False, False, 0)
        self.populate_searches()
        return frame

    def populate_searches(self) -> None:
        """Refresh definitions without copying, changing or saving their rules."""
        if self.search_rows is None or self.search_query is None:
            return
        if self.search_status is not None:
            self.search_status.set_text("")
        for child in self.search_rows.get_children():
            child.destroy()
        query = self.search_query.get_text().strip().casefold()
        kind = self.saved_search_kind
        definitions: list[Any] = (
            filters.CustomFilters.get_filters(kind) if filters.CustomFilters else []
        )
        for definition in sorted(
            definitions, key=lambda item: item.get_name().casefold()
        ):
            name, comment = definition.get_name(), definition.get_comment()
            if query not in (name + " " + comment).casefold():
                continue
            row = Gtk.Box(spacing=12)
            row.get_style_context().add_class("gramps-saved-search-row")
            labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            labels.pack_start(
                text_label(name, "gramps-person-section"), False, False, 0
            )
            if comment:
                labels.pack_start(text_label(comment, "dim-label"), False, False, 0)
            row.pack_start(labels, True, True, 0)
            launch = Gtk.Button(label=_("Open results"))
            launch.set_valign(Gtk.Align.CENTER)
            launch.connect(
                "clicked", self.cb_saved_search, kind, name, self.manager.dbstate.db
            )
            row.pack_end(launch, False, False, 0)
            self.search_rows.pack_start(row, False, False, 0)
        if not self.search_rows.get_children():
            self.search_rows.pack_start(
                text_label(
                    _("No saved searches match.")
                    if query
                    else _("Create a custom filter with Manage saved searches.")
                ),
                False,
                False,
                0,
            )
        self.search_rows.show_all()

    def cb_search_kind(self, choice: Gtk.ComboBoxText) -> None:
        """Keep identically named filters in different categories distinct."""
        self.saved_search_kind = choice.get_active_id() or "Person"
        self.populate_searches()

    def cb_search_query(self, entry: Gtk.SearchEntry) -> None:
        """Narrow the visible definitions without running a database query."""
        self.populate_searches()

    def cb_filters_changed(self, *args: Any) -> None:
        """Reflect editor changes even while the research desk is unmapped."""
        if self.manager.dbstate.is_open():
            self.populate_searches()

    def cb_manage_searches(self, button: Gtk.Button, database: DbReadBase) -> None:
        """Keep native rule editing, plugin rules and persistence in FilterEditor."""
        if self.manager.dbstate.db is not database or not database.is_open():
            return
        try:
            FilterEditor(
                self.saved_search_kind,
                CUSTOM_FILTERS,
                self.manager.dbstate,
                self.manager.uistate,
            )
        except WindowActiveError:
            pass

    def cb_saved_search(
        self, button: Gtk.Button, kind: str, name: str, database: DbReadBase
    ) -> None:
        """Resolve the current definition and registered list before applying it."""
        if (
            self.manager.dbstate.db is not database
            or not database.is_open()
            or not self.manager.hpane.get_sensitive()
        ):
            return
        definition = (
            filters.CustomFilters.get_filters_dict(kind).get(name)
            if filters.CustomFilters
            else None
        )
        if definition is None:
            self.populate_searches()
            return
        view_id = RECORD_VIEWS.get(kind, (None, None))[0]
        view_name = RECORD_VIEWS.get(kind, (None, kind))[1]

        def show_apply_failure() -> None:
            """Keep the saved definition and explain how to retry this launch."""
            if self.search_status is not None:
                self.search_status.set_text(
                    _(
                        "The saved search could not be applied in the %(view)s view. "
                        "Open that view successfully, then try again."
                    )
                    % {"view": view_name}
                )

        for category, views in enumerate(self.manager.get_views()):
            for index, (metadata, _factory) in enumerate(views):
                if metadata.id == view_id:
                    try:
                        page = self.manager.goto_page(category, index)
                    except Exception:
                        LOG.exception("Unable to open saved-search view %s", view_id)
                        show_apply_failure()
                        return
                    page_metadata = getattr(page, "pdata", None)
                    apply_filter = getattr(page, "apply_saved_search", None)
                    if (
                        database is not self.manager.dbstate.db
                        or not database.is_open()
                        or page is not self.manager.active_page
                        or getattr(page_metadata, "id", None) != view_id
                        or not callable(apply_filter)
                    ):
                        show_apply_failure()
                        return
                    latest_definition = (
                        filters.CustomFilters.get_filters_dict(kind).get(name)
                        if filters.CustomFilters
                        else None
                    )
                    if latest_definition is None:
                        self.populate_searches()
                        show_apply_failure()
                        return
                    try:
                        applied = apply_filter(latest_definition)
                    except Exception:
                        LOG.exception(
                            "Unable to apply saved search in view %s", view_id
                        )
                        show_apply_failure()
                        return
                    if (
                        applied is False
                        or database is not self.manager.dbstate.db
                        or not database.is_open()
                        or page is not self.manager.active_page
                    ):
                        show_apply_failure()
                        return
                    if self.search_status is not None:
                        self.search_status.set_text("")
                    return
        if self.search_status is not None:
            view_name = RECORD_VIEWS.get(kind, (None, kind))[1]
            self.search_status.set_text(
                _(
                    "The %(view)s view is unavailable. Check Plugin Manager to enable the required view."
                )
                % {"view": view_name}
            )

    def coverage_worklist(self, database: DbReadBase) -> Gtk.Frame:
        """Offer a bounded, on-demand scan for people with the least evidence."""
        frame = Gtk.Frame()
        frame.get_style_context().add_class("gramps-coverage-worklist")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.set_border_width(12)
        frame.add(content)
        content.pack_start(
            text_label(_("People who most need evidence"), "gramps-person-section"),
            False,
            False,
            0,
        )
        content.pack_start(
            text_label(
                _(
                    "Scan this tree locally and list people with the "
                    "lowest share of recorded claims carrying a citation. "
                    "Coverage counts citations; it does not grade whether "
                    "a claim is correct."
                ),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_homogeneous(False)
        actions.set_min_children_per_line(1)
        actions.set_max_children_per_line(3)
        actions.set_column_spacing(6)
        actions.set_row_spacing(6)
        self.coverage_all = Gtk.CheckButton.new_with_mnemonic(
            _("Scan the _entire tree instead of the first 2,000 people")
        )
        scope_label = self.coverage_all.get_child()
        if isinstance(scope_label, Gtk.Label):
            scope_label.set_line_wrap(True)
            scope_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            scope_label.set_max_width_chars(36)
        content.pack_start(self.coverage_all, False, False, 0)
        self.coverage_button = Gtk.Button(label=_("Scan evidence coverage"))
        self.coverage_button.connect("clicked", self.cb_coverage_scan, database)
        actions.add(self.coverage_button)
        self.coverage_cancel = Gtk.Button(label=_("Cancel scan"))
        self.coverage_cancel.set_sensitive(False)
        self.coverage_cancel.connect("clicked", self.cb_coverage_cancel)
        actions.add(self.coverage_cancel)
        self.coverage_export = Gtk.Button(label=_("Save summary…"))
        self.coverage_export.set_sensitive(False)
        self.coverage_export.set_tooltip_text(
            _(
                "The plain-text summary includes the tree name and the people shown here."
            )
        )
        self.coverage_export.connect("clicked", self.cb_export_coverage)
        actions.add(self.coverage_export)
        content.pack_start(actions, False, False, 0)
        self.coverage_status = text_label("")
        workspace_status(self.coverage_status)
        content.pack_start(self.coverage_status, False, False, 0)
        self.coverage_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        content.pack_start(self.coverage_rows, False, False, 0)
        return frame

    def cb_coverage_scan(self, button: Gtk.Button, database: DbReadBase) -> None:
        """Start a bounded idle coverage scan for the captured tree."""
        if (
            self.coverage_idle
            or database is not self.manager.dbstate.db
            or not database.is_open()
            or self.coverage_rows is None
        ):
            return
        self._close_coverage_iterator()
        for child in self.coverage_rows.get_children():
            child.destroy()
        self.coverage_database = database
        self.coverage_revision = getattr(database, "has_changed", None)
        self.coverage_results = []
        self.coverage_summary_lines = []
        self.coverage_scanned = 0
        self.coverage_unavailable = 0
        self.coverage_gaps = 0
        self.coverage_limited = False
        if self.coverage_all is not None:
            self.coverage_all.set_sensitive(False)
        if self.coverage_status is not None:
            self.coverage_status.set_text(_("Scanning recorded claims…"))
        if self.coverage_button is not None:
            self.coverage_button.set_sensitive(False)
        if self.coverage_cancel is not None:
            self.coverage_cancel.set_sensitive(True)
        if self.coverage_export is not None:
            self.coverage_export.set_sensitive(False)
        self.coverage_handles = iter_person_coverage(database)
        self.coverage_idle = GLib.idle_add(self.cb_coverage_batch)

    def coverage_current(self, database: DbReadBase) -> bool:
        """Accept rows only for the same visible tree and scan revision."""
        return (
            database is self.coverage_database
            and database is self.manager.dbstate.db
            and database.is_open()
            and getattr(database, "has_changed", None) == self.coverage_revision
        )

    def invalidate_coverage(self) -> None:
        """Retire results and cursors even while the Research Desk is hidden."""
        if self.coverage_idle:
            GLib.source_remove(self.coverage_idle)
            self.coverage_idle = 0
        self._close_coverage_iterator()
        self.coverage_database = None
        self.coverage_results = []
        self.coverage_summary_lines = []
        if self.coverage_rows is not None:
            for child in self.coverage_rows.get_children():
                child.destroy()
        if self.coverage_export is not None:
            self.coverage_export.set_sensitive(False)
        if self.coverage_button is not None:
            self.coverage_button.set_sensitive(True)
        if self.coverage_all is not None:
            self.coverage_all.set_sensitive(True)
        if self.coverage_cancel is not None:
            self.coverage_cancel.set_sensitive(False)
        if self.coverage_status is not None:
            self.coverage_status.set_text(
                _("The tree changed. Scan evidence coverage again.")
            )

    def cb_coverage_cancel(self, button: Gtk.Button) -> None:
        """Stop an in-progress coverage scan cleanly without changing records."""
        self.invalidate_coverage()
        if self.coverage_status is not None:
            self.coverage_status.set_text(
                _("Coverage scan cancelled after %(count)d people.")
                % {"count": self.coverage_scanned}
            )

    def cb_coverage_batch(self) -> bool:
        """Count coverage for a small batch of people per idle tick."""
        database = self.coverage_database
        if (
            self.coverage_handles is None
            or database is None
            or not self.coverage_current(database)
            or self.coverage_rows is None
        ):
            self.coverage_idle = 0
            self.invalidate_coverage()
            return False
        scan_all = self.coverage_all is not None and self.coverage_all.get_active()
        deadline = monotonic() + 0.008
        while monotonic() < deadline:
            if not scan_all and self.coverage_scanned >= 2000:
                self.coverage_limited = True
                self.finish_coverage_scan()
                return False
            try:
                handle, coverage = next(self.coverage_handles)
            except StopIteration:
                self.finish_coverage_scan()
                return False
            except Exception as error:
                self.finish_coverage_scan(error)
                return False
            self.coverage_scanned += 1
            if coverage is None:
                self.coverage_unavailable += 1
                continue
            if coverage.cited_claims < coverage.total_claims:
                self.coverage_gaps += 1
                self.coverage_results.append(
                    (
                        Fraction(coverage.cited_claims, coverage.total_claims),
                        coverage.cited_claims - coverage.total_claims,
                        handle,
                        coverage,
                    )
                )
                self.coverage_results.sort(key=lambda row: row[:3])
                del self.coverage_results[8:]
        if self.coverage_status is not None:
            self.coverage_status.set_text(
                _("Scanning recorded claims… (%(count)d checked)")
                % {"count": self.coverage_scanned}
            )
        return True

    def finish_coverage_scan(self, error: Exception | None = None) -> None:
        """Show the eight lowest-coverage people from the completed scan."""
        self.coverage_idle = 0
        self._close_coverage_iterator()
        database = self.coverage_database
        if self.coverage_all is not None:
            self.coverage_all.set_sensitive(True)
        if self.coverage_button is not None:
            self.coverage_button.set_sensitive(True)
        if self.coverage_cancel is not None:
            self.coverage_cancel.set_sensitive(False)
        if (
            database is None
            or not self.coverage_current(database)
            or self.coverage_rows is None
            or self.coverage_status is None
        ):
            self.invalidate_coverage()
            return
        if error is not None:
            LOG.exception("Evidence coverage scan failed")
            self.coverage_status.set_text(
                _("The coverage scan could not finish: %s")
                % (str(error) or type(error).__name__)
            )
            return
        assistant_enabled = bool(config.get("research-assistant.enabled"))
        summary_lines = [
            _("Evidence coverage worklist — %s")
            % (database.get_dbname() or _("Family tree")),
            _(
                "Coverage counts citations on recorded claims; it does not "
                "grade whether a cited claim is correct."
            ),
            "",
        ]
        shown = 0
        for _fraction, _order, handle, coverage in self.coverage_results:
            try:
                person = record_object(database, "Person", handle)
                if person is not None:
                    person_name = record_label(database, "Person", person)
            except Exception:
                person = None
            if person is None:
                self.coverage_unavailable += 1
                continue
            summary_text = _("%(person)s — %(cited)d of %(total)d claims cited") % {
                "person": person_name,
                "cited": coverage.cited_claims,
                "total": coverage.total_claims,
            }
            summary_lines.append(f"- {summary_text} ({coverage.percent}%)")
            row = Gtk.Box(spacing=6)
            row.pack_start(text_label(summary_text), True, True, 0)
            if assistant_enabled:
                plan_button = Gtk.Button(label=_("Plan"))
                plan_button.set_tooltip_text(
                    _(
                        "Build a local research plan for this person in the "
                        "Research assistant panel."
                    )
                )
                plan_button.get_accessible().set_name(
                    _("Build research plan for %s") % person_name
                )
                plan_button.connect(
                    "clicked", self.cb_plan_coverage_person, database, handle
                )
                row.pack_start(plan_button, False, False, 0)
            open_button = Gtk.Button(label=_("Open"))
            open_button.get_accessible().set_name(_("Open %s") % person_name)
            open_button.connect(
                "clicked", self.cb_open_coverage_person, database, handle
            )
            row.pack_start(open_button, False, False, 0)
            self.coverage_rows.pack_start(row, False, False, 0)
            shown += 1
        status = [
            _(
                "People scanned: %(count)d. People with uncited claims: %(gaps)d. Shown: %(shown)d."
            )
            % {
                "count": self.coverage_scanned,
                "gaps": self.coverage_gaps,
                "shown": shown,
            }
        ]
        if self.coverage_limited:
            status.append(
                _(
                    "Stopped at the local limit. Select the entire tree to scan beyond it."
                )
            )
        if self.coverage_unavailable:
            status.append(
                _("Incomplete results. Unavailable records: %d. Scan again to retry.")
                % self.coverage_unavailable
            )
        if not self.coverage_scanned:
            status.append(_("No people are available in this tree."))
        self.coverage_status.set_text(" ".join(status))
        summary_lines.extend(["", *status])
        self.coverage_summary_lines = summary_lines if shown > 0 else []
        if self.coverage_export is not None:
            self.coverage_export.set_sensitive(shown > 0)
        self.coverage_rows.show_all()

    def cb_plan_coverage_person(
        self, button: Gtk.Button, database: DbReadBase, handle: PersonHandle
    ) -> None:
        """Build a local research plan for a worklist person right on the desk."""
        if not self.coverage_current(database) or self.assistant_slot is None:
            return
        person = record_object(database, "Person", handle)
        if person is None:
            return
        self.manager.uistate.set_active(handle, "Person")
        for child in self.assistant_slot.get_children():
            child.destroy()
        assistant = ResearchAssistant(
            self.manager,
            database,
            handle,
            record_label(database, "Person", person),
            lambda kind, target: open_record(self.manager, kind, target),
        )
        self.assistant_slot.pack_start(assistant, False, False, 0)
        assistant.set_visible(True)
        if self.sections is not None:
            self.sections.set_current_page(0)
            assistant.build_button.grab_focus()
        assistant.cb_build(assistant.build_button)

    def cb_export_coverage(self, button: Gtk.Button) -> None:
        """Write the local evidence-coverage summary to a user-chosen file."""
        database = self.coverage_database
        summary = self.coverage_summary_lines
        if (
            not summary
            or database is None
            or self.coverage_status is None
            or button is not self.coverage_export
        ):
            return
        if not self.coverage_current(database):
            self.invalidate_coverage()
            return
        choose_research_file(
            self.manager.window,
            button,
            database,
            _("Save evidence coverage summary"),
            _("evidence-coverage-summary.txt"),
            "\n".join(summary) + "\n",
            lambda: self.coverage_current(database)
            and self.coverage_summary_lines is summary,
            self.coverage_status,
        )

    def cb_open_coverage_person(
        self, button: Gtk.Button, database: DbReadBase, handle: PersonHandle
    ) -> None:
        """Open a worklist person only in the tree that supplied the row."""
        if not self.coverage_current(database):
            return
        open_record(self.manager, "Person", handle)

    def start_question_scan(self, database: DbReadBase) -> None:
        """Start or retry only the To Do preview for its captured open tree."""
        if database is not self.manager.dbstate.db or not database.is_open():
            return
        if self.question_idle:
            GLib.source_remove(self.question_idle)
            self.question_idle = 0
        if self.questions is None:
            return
        for child in self.questions.get_children():
            self.questions.remove(child)
            child.destroy()
        self.question_database = database
        self.question_count = 0
        self.question_failures = []
        self.question_failure_count = 0
        if self.question_status is not None:
            self.question_status.set_text(_("Loading research questions…"))
        if self.question_diagnostics is not None:
            self.question_diagnostics.set_text("")
        if self.question_retry is not None:
            self.question_retry.set_sensitive(False)
        if self.question_more is not None:
            self.question_more.set_sensitive(False)
        try:
            self.question_handles = iter(database.iter_note_handles())
        except Exception as error:
            self.question_handles = None
            self.finish_question_scan(error)
            return
        self.question_idle = GLib.idle_add(self.cb_questions)

    def question_failure(self, error: Exception) -> None:
        """Retain a short selectable diagnostic without stopping other note reads."""
        LOG.exception("Unable to read a research question")
        self.question_failure_count += 1
        if len(self.question_failures) >= 4:
            return
        try:
            detail = str(error)
        except Exception:
            detail = _("No error detail is available.")
        self.question_failures.append(f"{type(error).__name__}: {detail}")

    def finish_question_scan(
        self, iterator_error: Exception | None = None, limited: bool = False
    ) -> None:
        """Report complete, empty or incomplete results while retaining readable rows."""
        self.question_idle = 0
        if not limited:
            self.question_handles = None
        if iterator_error is not None:
            self.question_failure(iterator_error)
        if self.question_database is not self.manager.dbstate.db:
            return
        if self.question_more is not None:
            self.question_more.set_sensitive(
                limited and self.question_handles is not None
            )
        if self.question_failures:
            if self.question_status is not None:
                self.question_status.set_text(
                    _(
                        "Results are incomplete. Readable questions remain available; retry to check again."
                    )
                )
            if self.question_diagnostics is not None:
                details = self.question_failures[:4]
                omitted = max(0, self.question_failure_count - len(details))
                message = "\n".join(details)
                if omitted:
                    message += "\n" + (_("Additional read failures: %d") % omitted)
                self.question_diagnostics.set_text(message)
            if self.question_retry is not None:
                self.question_retry.set_sensitive(True)
        elif limited:
            if self.question_status is not None:
                self.question_status.set_text(
                    ngettext(
                        "%d research question shown.",
                        "%d research questions shown.",
                        self.question_count,
                    )
                    % self.question_count
                )
        elif self.question_count == 0 and self.questions is not None:
            self.questions.pack_start(
                text_label(
                    _(
                        "No research questions yet. Create a To Do note to keep one with this tree."
                    )
                ),
                False,
                False,
                0,
            )
            if self.question_status is not None:
                self.question_status.set_text("")
        elif self.question_status is not None:
            self.question_status.set_text("")
        if self.questions is not None:
            self.questions.show_all()
        if self.question_diagnostics is not None:
            self.question_diagnostics.show_all()

    def cb_questions(self) -> bool:
        """Read To Do notes in bounded idle batches and reveal each valid row."""
        database = self.question_database
        if (
            self.question_handles is None
            or database is None
            or database is not self.manager.dbstate.db
            or not database.is_open()
            or self.questions is None
        ):
            self.question_idle = 0
            self.question_handles = None
            return False
        deadline = monotonic() + 0.008
        while monotonic() < deadline:
            if self.question_count >= self.question_limit:
                self.finish_question_scan(limited=True)
                return False
            try:
                handle = next(self.question_handles)
            except StopIteration:
                self.finish_question_scan()
                return False
            except Exception as error:
                self.finish_question_scan(error)
                return False
            try:
                note = record_object(database, "Note", handle)
                if note is None or note.get_type() != NoteType.TODO:
                    continue
                text = note.get()
                title = text.strip().splitlines()
                label = Gtk.Label(
                    label=title[0] if title else note.get_gramps_id(), xalign=0
                )
                label.set_ellipsize(Pango.EllipsizeMode.END)
                label.set_max_width_chars(55)
                button = Gtk.Button()
                button.add(label)
                button.set_tooltip_text(
                    (_("Research question · %s") % note.get_gramps_id()) + "\n" + text
                )
                button.connect("clicked", self.cb_open_question, database, handle)
                row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                row.pack_start(button, False, False, 0)
                row.pack_start(
                    question_attachment_choices(self.manager, database, note),
                    False,
                    False,
                    0,
                )
                row.pack_start(
                    question_context_panel(
                        self.manager,
                        database,
                        note,
                        lambda refs: question_record_links(
                            self.manager, database, refs
                        ),
                    ),
                    False,
                    False,
                    0,
                )
                self.questions.pack_start(row, False, False, 0)
                row.show_all()
                self.question_count += 1
            except Exception as error:
                self.question_failure(error)
        return True

    def cb_retry_questions(self, button: Gtk.Button) -> None:
        """Retry question discovery without rebuilding searches or Gramplets."""
        database = self.question_database
        if database is not None:
            self.start_question_scan(database)

    def cb_more_questions(self, button: Gtk.Button) -> None:
        """Continue the captured note iterator without replacing already readable rows."""
        database = self.question_database
        if (
            self.question_idle
            or self.question_handles is None
            or database is None
            or database is not self.manager.dbstate.db
            or not database.is_open()
        ):
            return
        self.question_limit += 8
        button.set_sensitive(False)
        if self.question_status is not None:
            self.question_status.set_text(_("Loading more research questions…"))
        self.question_idle = GLib.idle_add(self.cb_questions)

    def cb_open_question(
        self, button: Gtk.Button, database: DbReadBase, handle: AnyHandle
    ) -> None:
        """Open a question only in the tree that supplied its displayed row."""
        if (
            self.question_database is not database
            or database is not self.manager.dbstate.db
            or not database.is_open()
        ):
            return
        open_record(self.manager, "Note", handle, edit=not database.readonly)

    def cb_question(self, button: Gtk.Button) -> None:
        """Create a native To Do note, compatible with existing task Gramplets."""
        if not self.manager.dbstate.is_open() or self.manager.dbstate.db.readonly:
            return
        note = Note()
        note.set_type(NoteType.TODO)
        try:
            EditNote(
                self.manager.dbstate,
                self.manager.uistate,
                [],
                note,
                extratype=[NoteType.TODO],
            )
        except WindowActiveError:
            pass

    def cb_resume(
        self, button: Gtk.Button, database: DbReadBase, handle: PersonHandle
    ) -> None:
        """Resolve a previous selection before returning to its native view."""
        if self.manager.dbstate.db is not database or not database.is_open():
            return
        if not record_object(database, "Person", handle):
            self.refresh()
            return
        open_record(
            self.manager, "Person", handle, preferred_view="personworkspaceview"
        )

    def cb_tree_starter(self, button: Gtk.Button) -> None:
        """Open an optional full-native person/source guide in the current tree."""
        try:
            show_tree_starter(
                self.manager,
                lambda kind, handle: open_record(self.manager, kind, handle),
            )
        except ValidationError as error:
            from gramps.gui.dialog import WarningDialog

            WarningDialog(_("Tree starter"), str(error), parent=self.manager.window)

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release tree and configuration callbacks with the dashboard."""
        self.reset_search_context()
        self.clear_body()
        disconnect_records(self.database_connections)
        disconnect_records(self.connections)
        config.disconnect(self.callback)
