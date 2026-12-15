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
"""Source-led research with shared citations, originals and linked claims."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any, Literal
from collections.abc import Iterator
from time import monotonic
import os

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.dbstate import DbState
from gramps.gen.errors import HandleError, ValidationError, WindowActiveError
from gramps.gen.lib import Citation, Source
from gramps.gen.plug._pluginreg import PluginData
from gramps.gen.types import (
    AnyHandle,
    CitationHandle,
    NoteHandle,
    SourceGrampsID,
    SourceHandle,
)
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.research import (
    CitationTarget,
    attach_citation_to_targets,
    citation_text,
)
from gramps.gen.utils.thumbnails import get_thumbnail_image
from gramps.gui.dialog import QuestionDialog2, WarningDialog
from gramps.gui.displaystate import DisplayState
from gramps.gui.editors import EditCitation, EditSource
from gramps.gui.recordworkspace import (
    OriginalImagePreview,
    open_record,
    note_preview,
    record_label,
    record_object,
    text_label,
)
from gramps.gui.evidencereader import EvidenceReader
from gramps.gui.selectors import SelectorFactory
from gramps.gui.views.bookmarks import SourceBookmarks
from gramps.gui.views.navigationview import NavigationView
from gramps.gui.views.pageview import scroll_position, restore_scroll_position
from gramps.gui.utils import open_file_with_default_application
from gramps.gui.workspace import (
    cb_workspace_pair,
    workspace_card,
    workspace_grid,
    workspace_icon,
)

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext


# -------------------------------------------------------------------------
# EvidenceWorkspaceView
# -------------------------------------------------------------------------
class EvidenceWorkspaceView(NavigationView):
    """Keep a source, its citations and the supported claims in one native view."""

    def __init__(
        self,
        pdata: PluginData,
        dbstate: DbState,
        uistate: DisplayState,
        nav_group: int = 0,
    ) -> None:
        """Use native source history, editors, transactions and Gramplet panels."""
        self.body: Gtk.Box | None = None
        self.tabs: Gtk.Notebook | None = None
        self.catalogue: Gtk.ListStore | None = None
        self.refreshing = False
        self.closing = False
        self.catalogue_idle = 0
        self.catalogue_iterator: Iterator[SourceHandle] | None = None
        self.catalogue_complete = False
        self.catalogue_rows: dict[SourceHandle, Gtk.TreeIter] = {}
        self.catalogue_position: tuple[float, float] | None = None
        self.attachment_status: Gtk.Label | None = None
        self.first_source: Gtk.Button | None = None
        super().__init__(
            _("Evidence workspace"), pdata, dbstate, uistate, SourceBookmarks, nav_group
        )
        dbstate.connect("database-changed", self.cb_database_changed)
        dbstate.connect("no-database", self.cb_database_closed)

    def navigation_type(self) -> str:
        """Share selection and bookmarks with all native source views."""
        return "Source"

    def get_active(self) -> SourceHandle | None:
        """Read the source handle from this workspace's Source history."""
        handle = super().get_active()
        return SourceHandle(handle) if handle is not None else None

    def get_stock(self) -> str:
        """Return the standard source icon."""
        return "gramps-source"

    def get_viewtype_stock(self) -> str:
        """Identify the evidence workspace in the view chooser."""
        return self.get_stock()

    def get_handle_from_gramps_id(self, gid: SourceGrampsID) -> SourceHandle | None:
        """Retain native Jump to Gramps ID navigation."""
        source = self.dbstate.db.get_source_from_gramps_id(gid)
        return source.handle if source else None

    def _connect_db_signals(self) -> None:
        """Observe both evidence and claim owners, including undo and import."""
        for kind in (
            "source",
            "citation",
            "repository",
            "media",
            "note",
            "person",
            "family",
            "event",
        ):
            for operation in ("add", "update", "delete", "rebuild"):
                self._add_db_signal(
                    "%s-%s" % (kind, operation), self.cb_records_changed
                )

    def cb_database_changed(self, database: DbReadBase) -> None:
        """Discard old source widgets and bind to the newly selected tree."""
        self.closing = False
        self.clear_attachment_status()
        self._change_db(database)
        self.build_tree()

    def cb_database_closed(self, *args: Any) -> None:
        """Clear text before the old database is closed by its owner."""
        self.closing = True
        self.clear_attachment_status()
        self.cancel_catalogue()
        if self.catalogue is not None:
            self.catalogue.clear()
            self.catalogue_rows.clear()
            self.add_source.set_sensitive(False)
            self.catalogue_status.set_text("")
        self.clear_body()

    def cb_records_changed(self, *args: Any) -> None:
        """Update evidence after native changes without creating duplicate records."""
        self.dirty = True
        if self.active:
            self.build_tree()

    def build_widget(self) -> Gtk.Widget:
        """Build a searchable source catalogue beside its native evidence sections."""
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        root.get_style_context().add_class("gramps-evidence-workspace")
        toolbar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        toolbar.connect("size-allocate", cb_workspace_pair, 630)
        toolbar.get_style_context().add_class("gramps-library-title")
        heading = Gtk.Box(spacing=12)
        heading.pack_start(
            workspace_icon("text-x-generic-symbolic", 30), False, False, 0
        )
        heading.pack_start(
            text_label(_("Evidence"), "gramps-person-name"), True, True, 0
        )
        toolbar.pack_start(heading, True, True, 0)
        actions = workspace_grid(_("Source actions"), 2)
        sources = Gtk.ToggleButton(label=_("Sources"))
        self.sources_toggle = sources
        sources.set_active(True)
        sources.get_accessible().set_name(_("Show source catalogue"))
        actions.add(sources)
        toolbar.pack_end(actions, False, False, 0)
        root.pack_start(toolbar, False, False, 0)
        self.attachment_status = text_label("")
        self.attachment_status.set_no_show_all(True)
        root.pack_start(self.attachment_status, False, False, 0)
        split = Gtk.Paned()
        root.pack_start(split, True, True, 0)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        left.get_style_context().add_class("gramps-library-catalogue")
        left.set_border_width(10)
        search = Gtk.SearchEntry()
        self.search = search
        search.set_placeholder_text(_("Find a source"))
        search.get_accessible().set_name(_("Find a source by title or ID"))
        left.pack_start(search, False, False, 0)
        self.catalogue = Gtk.ListStore(str, str)
        filtered = self.catalogue.filter_new()
        self.filtered = filtered
        filtered.set_visible_func(
            lambda model, itr, _data: all(
                term in model[itr][1].casefold()
                for term in search.get_text().casefold().split()
            )
        )
        search.connect("search-changed", self.cb_source_search)
        tree = Gtk.TreeView(model=filtered)
        self.source_tree = tree
        renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=12)
        column = Gtk.TreeViewColumn(_("Source catalogue"), renderer, text=1)
        tree.get_accessible().set_name(_("Source catalogue"))
        tree.set_headers_visible(False)
        column.set_resizable(True)
        tree.append_column(column)
        tree.get_selection().connect("changed", self.cb_source_selected)
        scroll = Gtk.ScrolledWindow()
        self.catalogue_scroll = scroll
        scroll.set_min_content_width(230)
        scroll.add(tree)
        left.pack_start(scroll, True, True, 0)
        self.catalogue_status = text_label("")
        left.pack_start(self.catalogue_status, False, False, 0)
        add = Gtk.Button(label=_("Create a source"))
        self.add_source = add
        add.set_sensitive(self.dbstate.is_open() and not self.dbstate.db.readonly)
        add.connect("clicked", self.cb_add_source)
        add.get_style_context().add_class("suggested-action")
        actions.add(add)
        full = Gtk.Button(label=_("Full source list and filters"))
        full.connect("clicked", self.cb_full_list)
        left.pack_start(full, False, False, 0)
        catalogue = Gtk.Revealer()
        catalogue.set_transition_type(Gtk.RevealerTransitionType.NONE)
        catalogue.add(left)
        catalogue.set_reveal_child(True)
        sources.connect("toggled", self.cb_sources, catalogue)
        split.pack1(catalogue, False, False)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.body.get_style_context().add_class("gramps-person-workspace")
        self.body.set_border_width(16)
        scroll = Gtk.ScrolledWindow()
        backdrop = Gtk.EventBox()
        backdrop.get_style_context().add_class("gramps-person-backdrop")
        backdrop.add(self.body)
        scroll.add(backdrop)
        self.body_scroll = scroll
        split.pack2(scroll, True, False)
        split.connect("size-allocate", self.cb_catalogue_layout)
        split.connect("destroy", self.cb_destroy)
        return root

    def cb_catalogue_layout(self, split: Gtk.Paned, allocation: Gdk.Rectangle) -> None:
        """Stack the source catalogue over the reader when columns no longer fit."""
        unit = split.create_pango_layout("0").get_pixel_size()[0]
        narrow = allocation.width < max(690, unit * 86)
        orientation = Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL
        if split.get_orientation() != orientation and allocation.width > 1:
            split.set_orientation(orientation)
            split.set_position(
                allocation.height // 3 if narrow else max(250, allocation.width // 4)
            )

    def cb_sources(self, button: Gtk.ToggleButton, catalogue: Gtk.Revealer) -> None:
        """Make room for reading without discarding the source query or selection."""
        catalogue.set_reveal_child(button.get_active())

    def capture_task_state(self) -> dict[str, Any]:
        """Keep the source query, section and reading positions together."""
        return {
            "section": self.tabs.get_current_page() if self.tabs else 0,
            "query": self.search.get_text(),
            "catalogue_scroll": self.catalogue_position
            or scroll_position(self.catalogue_scroll),
            "body_scroll": scroll_position(self.body_scroll),
            "reader": (
                self.tabs.get_nth_page(4).capture_state()
                if self.tabs and self.tabs.get_n_pages() > 4
                else None
            ),
            "sources_visible": self.sources_toggle.get_active(),
        }

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Restore filters without moving the native Source selection."""
        self.refreshing = True
        try:
            self.search.set_text(state["query"])
            self.filtered.refilter()
        finally:
            self.refreshing = False
        self.sync_selection(self.get_active())
        self.catalogue_position = state["catalogue_scroll"]
        if self.tabs:
            self.tabs.set_current_page(state["section"])
            reader = self.tabs.get_nth_page(4)
            if isinstance(reader, EvidenceReader) and state.get("reader"):
                reader.restore_state(state["reader"])
        self.sources_toggle.set_active(state.get("sources_visible", True))

    def restore_task_position(self, state: dict[str, Any]) -> None:
        """Wait for source loading before restoring its catalogue position."""
        restore_scroll_position(self.body_scroll, state["body_scroll"])
        if not self.catalogue_idle:
            restore_scroll_position(self.catalogue_scroll, state["catalogue_scroll"])
            self.catalogue_position = None

    def build_interface(self) -> Gtk.Widget:
        """Leave room for evidence while preserving saved and populated add-on panes."""
        widget = super().build_interface()
        for bar in (self.sidebar, self.bottombar):
            if bar is not None and bar.empty and not os.path.exists(bar.configfile):
                bar.hide()
        return widget

    def cancel_catalogue(self) -> None:
        """Cancel pending database reads before a tree switch or view destruction."""
        if self.catalogue_idle:
            GLib.source_remove(self.catalogue_idle)
            self.catalogue_idle = 0
        self.catalogue_iterator = None
        self.catalogue_complete = False
        self.catalogue_position = None

    def cb_source_search(self, _entry: Gtk.SearchEntry) -> None:
        """Update only the filtered model and its completed-result count."""
        if self.filtered is None:
            return
        self.filtered.refilter()
        self.update_catalogue_status()

    def update_catalogue_status(self) -> None:
        """Describe completed catalogue results without changing source history."""
        if not self.catalogue_complete or self.catalogue is None:
            return
        total = len(self.catalogue_rows)
        visible = len(self.filtered)
        if total == 0:
            message = _("No sources in this catalogue.")
        elif visible == 0:
            message = _("No sources match this search. Clear or change the search.")
        else:
            message = ngettext(
                "Showing %(visible)d of %(total)d source.",
                "Showing %(visible)d of %(total)d sources.",
                total,
            ) % {"visible": visible, "total": total}
        self.catalogue_status.set_text(message)
        if self.tabs is None and self.first_source is not None:
            self.first_source.set_sensitive(visible > 0)

    def cb_first_source(self, button: Gtk.Button) -> None:
        """Open only the first visible search result, following native history."""
        if self.closing or not self.catalogue_complete or not self.dbstate.is_open():
            return
        first = self.filtered.get_iter_first()
        if first is not None:
            self.change_active(SourceHandle(self.filtered[first][0]))

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release pending main-thread work when the native view is removed."""
        self.cancel_catalogue()

    def clear_body(self) -> None:
        """Remove prior-tree record text without touching stored data."""
        if self.body is not None:
            for widget in self.body.get_children():
                widget.destroy()
        self.tabs = None
        self.first_source = None

    def build_tree(self) -> None:
        """Populate the catalogue in small main-thread batches through the proxy."""
        if self.catalogue is None:
            return
        self.cancel_catalogue()
        self.refreshing = True
        try:
            self.catalogue.clear()
            self.catalogue_rows.clear()
            self.catalogue_complete = False
            opened = self.dbstate.is_open() and not self.closing
            self.add_source.set_sensitive(opened and not self.dbstate.db.readonly)
            self.catalogue_status.set_text(_("Loading sources…") if opened else "")
            if opened:
                self.catalogue_iterator = iter(self.dbstate.db.iter_source_handles())
                self.catalogue_idle = GLib.idle_add(self.cb_catalogue_batch)
        finally:
            self.refreshing = False
        self.goto_handle(self.get_active())
        self.dirty = False

    def cb_catalogue_batch(self) -> bool:
        """Yield frequently so large source catalogues do not block GTK input."""
        deadline = monotonic() + 0.008
        if self.catalogue_iterator is None or self.catalogue is None:
            self.catalogue_idle = 0
            return False
        while monotonic() < deadline:
            handle = next(self.catalogue_iterator, None)
            if handle is None:
                self.catalogue_idle = 0
                self.catalogue_iterator = None
                self.catalogue_complete = True
                self.update_catalogue_status()
                self.sync_selection(self.get_active())
                if self.catalogue_position is not None:
                    restore_scroll_position(
                        self.catalogue_scroll, self.catalogue_position
                    )
                    self.catalogue_position = None
                return False
            source = record_object(self.dbstate.db, "Source", handle)
            if source:
                self.catalogue_rows[handle] = self.catalogue.append(
                    (handle, record_label(self.dbstate.db, "Source", source))
                )
        return True

    def sync_selection(self, handle: SourceHandle | None) -> None:
        """Follow shared Source history without selecting another filtered row."""
        selection = self.source_tree.get_selection()
        self.refreshing = True
        try:
            selection.unselect_all()
            child = self.catalogue_rows.get(handle) if handle else None
            if child is not None:
                valid, filtered = self.filtered.convert_child_iter_to_iter(child)
                if valid:
                    selection.select_iter(filtered)
                    self.source_tree.scroll_to_cell(self.filtered.get_path(filtered))
        finally:
            self.refreshing = False

    def cb_source_selected(self, selection: Gtk.TreeSelection) -> None:
        """Use the filtered model's handle and native source history."""
        if self.refreshing or self.closing:
            return
        model, itr = selection.get_selected()
        if itr is not None:
            self.change_active(SourceHandle(model[itr][0]))

    def goto_handle(self, handle: SourceHandle | None = None) -> None:
        """Keep all source evidence separate and retain the selected section."""
        if self.body is None:
            return
        self.sync_selection(handle)
        selected = self.tabs.get_current_page() if self.tabs else 4
        reader_state = None
        if self.tabs:
            for page in self.tabs.get_children():
                if isinstance(page, EvidenceReader):
                    reader_state = page.capture_state()
        self.clear_body()
        source = (
            None if self.closing else record_object(self.dbstate.db, "Source", handle)
        )
        if source is None:
            guide = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            guide.get_style_context().add_class("gramps-library-empty")
            guide.set_valign(Gtk.Align.CENTER)
            guide.pack_start(
                workspace_icon("text-x-generic-symbolic", 52), False, False, 0
            )
            for message, style in (
                (_("Read the original record"), "gramps-card-title"),
                (
                    _(
                        "Choose a source to review its evidence and the people it supports."
                    ),
                    "",
                ),
            ):
                label = text_label(message, style)
                label.set_halign(Gtk.Align.CENTER)
                label.set_justify(Gtk.Justification.CENTER)
                guide.pack_start(label, False, False, 0)
            actions = workspace_grid(_("Explore evidence"), 2)
            self.first_source = workspace_card(
                _("Open first result"),
                _("Read citations and media"),
                "document-properties-symbolic",
            )
            self.first_source.set_sensitive(
                self.catalogue_complete and bool(len(self.filtered))
            )
            self.first_source.connect("clicked", self.cb_first_source)
            actions.add(self.first_source)
            browse = workspace_card(
                _("All sources"),
                _("Browse the full list and filters"),
                "view-list-symbolic",
            )
            browse.connect("clicked", self.cb_full_list)
            actions.add(browse)
            guide.pack_start(actions, False, False, 0)
            self.body.pack_start(guide, True, True, 0)
            self.body.show_all()
            return
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        heading.connect("size-allocate", cb_workspace_pair, 520)
        heading.get_style_context().add_class("gramps-person-identity")
        self.body.pack_start(heading, False, False, 0)
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading.pack_start(identity, True, True, 0)
        identity.pack_start(
            text_label(_("Source · %s") % source.get_gramps_id(), "gramps-eyebrow"),
            False,
            False,
            0,
        )
        identity.pack_start(
            text_label(source.get_title() or _("Untitled source"), "gramps-card-title"),
            True,
            True,
            0,
        )
        edit = self.record_button("Source", source.handle, _("Edit source…"), True)
        edit.set_valign(Gtk.Align.CENTER)
        heading.pack_end(edit, False, False, 0)
        self.source_details = Gtk.Expander(label=_("Source details"))
        source_fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.source_details.add(source_fields)
        self.body.pack_start(self.source_details, False, False, 0)
        for label, value in (
            (_("Author"), source.get_author()),
            (_("Publication"), source.get_publication_info()),
            (_("Abbreviation"), source.get_abbreviation()),
        ):
            if value:
                source_fields.pack_start(
                    text_label("%s: %s" % (label, value)), False, False, 0
                )
        self.tabs = Gtk.Notebook()
        self.tabs.connect_after("switch-page", self.cb_reader_page)
        self.tabs.get_style_context().add_class("gramps-person-tabs")
        self.tabs.set_scrollable(True)
        self.body.pack_start(self.tabs, True, True, 0)
        reader = EvidenceReader(source, self.uistate.viewmanager, self.reader_links)
        if reader_state:
            reader.restore_state(reader_state)
        for title, content in (
            (_("Citations and claims"), self.citations(source)),
            (_("Media and originals"), self.media(source)),
            (_("Notes and transcriptions"), self.notes(source)),
            (_("Repositories"), self.repositories(source)),
            (
                _("Read evidence"),
                reader,
            ),
        ):
            if isinstance(content, EvidenceReader):
                page = content
            else:
                page = Gtk.ScrolledWindow()
                page.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
                page.add(content)
            self.tabs.append_page(page, Gtk.Label(label=title))
        self.body.show_all()
        self.tabs.set_current_page(max(0, selected))

    @property
    def reading_evidence(self) -> bool:
        """Identify the self-contained reader so the inspector can remain transient."""
        return self.tabs is None or isinstance(
            self.tabs.get_nth_page(self.tabs.get_current_page()), EvidenceReader
        )

    def cb_reader_page(
        self, notebook: Gtk.Notebook, page: Gtk.Widget, index: int
    ) -> None:
        """Update the inspector after GTK commits the newly selected page."""
        self.source_details.set_expanded(not isinstance(page, EvidenceReader))
        inspector = getattr(self.uistate.viewmanager, "workspace_inspector", None)
        if inspector is not None:
            inspector.cb_window_size(
                self.uistate.window, self.uistate.window.get_allocation()
            )

    def reader_links(self, records: list[tuple[str, AnyHandle]]) -> Gtk.Widget:
        """Keep full native records reachable from the shared reading pane."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for kind, handle in records:
            record = record_object(self.dbstate.db, kind, handle)
            if record:
                box.pack_start(
                    self.record_button(
                        kind, handle, record_label(self.dbstate.db, kind, record)
                    ),
                    False,
                    False,
                    0,
                )
        return box

    def record_button(
        self, kind: str, handle: AnyHandle, title: str, edit: bool = False
    ) -> Gtk.Button:
        """Open records through native actions while preserving shared identities."""
        button = Gtk.Button(label=title)
        label = button.get_child()
        label.set_line_wrap(True)
        label.set_max_width_chars(40)
        label.set_xalign(0)
        button.set_sensitive(not edit or not self.dbstate.db.readonly)
        button.connect("clicked", self.cb_open_record, kind, handle, edit)
        return button

    def cb_open_record(
        self, button: Gtk.Button, kind: str, handle: AnyHandle, edit: bool
    ) -> None:
        """Resolve the record again before navigation or editing."""
        open_record(self.uistate.viewmanager, kind, handle, edit)

    def citations(self, source: Source) -> Gtk.Box:
        """Show citation details beside their affected people/events and other owners."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        add = Gtk.Button(label=_("Create a citation from this source"))
        add.set_sensitive(not self.dbstate.db.readonly)
        add.connect("clicked", self.cb_add_citation, source.handle)
        box.pack_start(add, False, False, 0)
        for kind, handle in self.dbstate.db.find_backlink_handles(
            source.handle, include_classes=["Citation"]
        ):
            citation = record_object(self.dbstate.db, kind, handle)
            if citation is None:
                continue
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.get_style_context().add_class("gramps-person-card")
            card.pack_start(
                text_label(
                    citation.get_page() or citation.get_gramps_id(),
                    "gramps-person-section",
                ),
                False,
                False,
                0,
            )
            card.pack_start(
                text_label(date_displayer.display(citation.get_date_object())),
                False,
                False,
                0,
            )
            levels = {
                Citation.CONF_VERY_LOW: _("Very Low"),
                Citation.CONF_LOW: _("Low"),
                Citation.CONF_NORMAL: _("Normal"),
                Citation.CONF_HIGH: _("High"),
                Citation.CONF_VERY_HIGH: _("Very High"),
            }
            card.pack_start(
                text_label(
                    _("Confidence: %s")
                    % levels.get(citation.get_confidence_level(), _("Unknown"))
                ),
                False,
                False,
                0,
            )
            card.pack_start(
                self.record_button("Citation", handle, _("Edit shared citation"), True),
                False,
                False,
                0,
            )
            preview = Gtk.Expander(label=_("Formatted citation"))
            formatted = citation_text(self.dbstate.db, citation)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            content.pack_start(
                text_label(
                    formatted
                    if formatted is not None
                    else _(
                        "The selected citation formatter could not produce a preview."
                    )
                ),
                False,
                False,
                0,
            )
            copy = Gtk.Button(label=_("Copy citation"))
            copy.set_name("gramps-evidence-copy-citation")
            copy.set_halign(Gtk.Align.START)
            copy.set_sensitive(bool(formatted))
            copy_status = Gtk.Label(label="")
            copy_status.set_name("gramps-evidence-copy-citation-status")
            copy_status.set_xalign(0)
            copy_status.set_line_wrap(True)
            copy_status.set_selectable(True)
            copy.connect(
                "clicked", self.cb_copy_citation, CitationHandle(handle), copy_status
            )
            content.pack_start(copy, False, False, 0)
            content.pack_start(copy_status, False, False, 0)
            preview.add(content)
            card.pack_start(preview, False, False, 0)
            owners = list(self.dbstate.db.find_backlink_handles(handle))
            card.pack_start(
                text_label(_("Used by %s records") % len(owners)), False, False, 0
            )
            for owner_kind, owner_handle in owners:
                owner = record_object(self.dbstate.db, owner_kind, owner_handle)
                if owner:
                    card.pack_start(
                        self.record_button(
                            owner_kind,
                            owner_handle,
                            record_label(self.dbstate.db, owner_kind, owner),
                        ),
                        False,
                        False,
                        0,
                    )
            attach = Gtk.Button(label=_("Attach this citation to selected people…"))
            attach.set_sensitive(not self.dbstate.db.readonly)
            attach.connect("clicked", self.cb_attach, CitationHandle(handle))
            card.pack_start(attach, False, False, 0)
            other = Gtk.MenuButton(label=_("Attach to a fact or relationship…"))
            other.set_sensitive(not self.dbstate.db.readonly)
            menu = Gtk.Menu()
            for label, record_kind, participation in (
                (_("Event records"), "Event", False),
                (_("Family records"), "Family", False),
                (_("Person event participations"), "Person", True),
                (_("Family event participations"), "Family", True),
            ):
                item = Gtk.MenuItem(label=label)
                item.connect(
                    "activate",
                    self.cb_attach_records,
                    CitationHandle(handle),
                    record_kind,
                    participation,
                )
                menu.append(item)
            menu.show_all()
            other.set_popup(menu)
            card.pack_start(other, False, False, 0)
            box.pack_start(card, False, False, 0)
        return box

    def cb_copy_citation(
        self, button: Gtk.Button, handle: CitationHandle, status: Gtk.Label
    ) -> None:
        """Copy formatted citation text and report success or the exact failure."""
        status.set_text("")
        citation = record_object(self.dbstate.db, "Citation", handle)
        if citation is None:
            status.set_text(
                _(
                    "This citation is no longer available. Refresh the Evidence workspace."
                )
            )
            return
        text = citation_text(self.dbstate.db, citation)
        if not text:
            status.set_text(
                _(
                    "The selected citation formatter produced no text. "
                    "Nothing was copied."
                )
            )
            return
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
        status.set_text(_("Citation copied."))

    def media(self, source: Source) -> Gtk.Box:
        """Preview existing local files and crops without downloading or relocating them."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        owners: list[tuple[str, Source | Citation]] = [(_("Source originals"), source)]
        for _kind, handle in self.dbstate.db.find_backlink_handles(
            source.handle, include_classes=["Citation"]
        ):
            citation = record_object(self.dbstate.db, "Citation", handle)
            if citation:
                owners.append(
                    (
                        _("Citation: %s")
                        % (citation.get_page() or citation.get_gramps_id()),
                        citation,
                    )
                )
        for owner_label, owner in owners:
            for ref in owner.get_media_list():
                media = record_object(self.dbstate.db, "Media", ref.ref)
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                card.get_style_context().add_class("gramps-person-card")
                box.pack_start(card, False, False, 0)
                card.pack_start(
                    text_label(owner_label, "gramps-person-section"), False, False, 0
                )
                if media is None:
                    card.pack_start(
                        text_label(_("Linked media record is unavailable")),
                        False,
                        False,
                        0,
                    )
                    continue
                path = media_path_full(self.dbstate.db, media.get_path())
                if os.path.isfile(path):
                    card.pack_start(
                        Gtk.Image.new_from_pixbuf(
                            get_thumbnail_image(
                                path, media.get_mime_type(), ref.get_rectangle()
                            )
                        ),
                        False,
                        False,
                        0,
                    )
                else:
                    card.pack_start(
                        text_label(
                            _("Original file unavailable at its linked location")
                        ),
                        False,
                        False,
                        0,
                    )
                card.pack_start(text_label(media.get_description()), False, False, 0)
                card.pack_start(text_label(media.get_path()), False, False, 0)
                if ref.get_rectangle():
                    card.pack_start(
                        text_label(
                            _(
                                "The thumbnail uses this attachment's saved crop. The original remains complete."
                            )
                        ),
                        False,
                        False,
                        0,
                    )
                preview = Gtk.Expander(label=_("View original here"))
                preview.connect(
                    "notify::expanded", self.cb_preview_original, media.handle
                )
                preview.set_sensitive(os.path.isfile(path))
                card.pack_start(preview, False, False, 0)
                original = Gtk.Button(label=_("Open original file"))
                original.set_sensitive(os.path.isfile(path))
                original.connect("clicked", self.cb_original, media.handle)
                card.pack_start(original, False, False, 0)
                card.pack_start(
                    self.record_button(
                        "Media",
                        media.handle,
                        _("Open media and original-file details"),
                        True,
                    ),
                    False,
                    False,
                    0,
                )
        if not box.get_children():
            box.pack_start(
                text_label(
                    _("Attach originals using the source editor's Gallery section.")
                ),
                False,
                False,
                0,
            )
        return box

    def cb_preview_original(
        self, expander: Gtk.Expander, specification: Any, handle: AnyHandle
    ) -> None:
        """Load an original only on request and release its pixels when collapsed."""
        child = expander.get_child()
        if not expander.get_expanded():
            if child:
                child.destroy()
            return
        media = record_object(self.dbstate.db, "Media", handle)
        if child is None and media is not None:
            preview = OriginalImagePreview(
                media_path_full(self.dbstate.db, media.get_path()),
                media.get_mime_type(),
            )
            expander.add(preview)
            preview.show_all()

    def cb_original(self, button: Gtk.Button, handle: AnyHandle) -> None:
        """Open the current linked file through the established desktop viewer."""
        media = record_object(self.dbstate.db, "Media", handle)
        if media is not None:
            path = media_path_full(self.dbstate.db, media.get_path())
            if os.path.isfile(path):
                open_file_with_default_application(path, self.uistate)

    def notes(self, source: Source) -> Gtk.Box:
        """Keep each formatted note/transcription a separate native object."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        owners = [(record_label(self.dbstate.db, "Source", source), source)]
        for kind, handle in self.dbstate.db.find_backlink_handles(
            source.handle, include_classes=["Citation"]
        ):
            citation = record_object(self.dbstate.db, kind, handle)
            if citation:
                owners.append(
                    (citation.get_page() or citation.get_gramps_id(), citation)
                )
        for owner_label, owner in owners:
            if owner.get_note_list():
                box.pack_start(
                    text_label(owner_label, "gramps-person-section"), False, False, 0
                )
            self.append_notes(box, owner.get_note_list())
        if not box.get_children():
            box.pack_start(
                text_label(
                    _(
                        "Add a transcription or note using the source or citation editor."
                    )
                ),
                False,
                False,
                0,
            )
        return box

    def append_notes(self, box: Gtk.Box, handles: list[NoteHandle]) -> None:
        """Display note content with the original styles and a full editor route."""
        for handle in handles:
            note = record_object(self.dbstate.db, "Note", handle)
            if note:
                box.pack_start(
                    text_label(str(note.get_type()), "gramps-person-section"),
                    False,
                    False,
                    0,
                )
                box.pack_start(note_preview(note), False, False, 0)
                box.pack_start(
                    self.record_button("Note", handle, _("Open formatted note"), True),
                    False,
                    False,
                    0,
                )

    def repositories(self, source: Source) -> Gtk.Box:
        """Retain call numbers and media types on each repository reference."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for ref in source.get_reporef_list():
            repository = record_object(self.dbstate.db, "Repository", ref.ref)
            if repository:
                box.pack_start(
                    self.record_button(
                        "Repository", repository.handle, repository.get_name()
                    ),
                    False,
                    False,
                    0,
                )
                box.pack_start(
                    text_label(
                        "%s · %s" % (ref.get_call_number(), ref.get_media_type())
                    ),
                    False,
                    False,
                    0,
                )
        box.pack_start(
            self.record_button(
                "Source",
                source.handle,
                _("Edit source references and call numbers"),
                True,
            ),
            False,
            False,
            0,
        )
        return box

    def cb_add_source(self, button: Gtk.Button) -> None:
        """Create through the existing source editor and select only after Save."""
        if self.dbstate.is_open() and not self.dbstate.db.readonly:
            try:
                EditSource(
                    self.dbstate,
                    self.uistate,
                    [],
                    Source(),
                    callback=self.cb_source_saved,
                )
            except WindowActiveError:
                pass

    def cb_source_saved(self, source: Source) -> None:
        """Follow the newly committed source in shared history."""
        self.change_active(source.handle)

    def cb_add_citation(self, button: Gtk.Button, handle: SourceHandle) -> None:
        """Reuse the selected source without cloning its publication metadata."""
        if (
            self.dbstate.is_open()
            and not self.dbstate.db.readonly
            and record_object(self.dbstate.db, "Source", handle)
        ):
            citation = Citation()
            citation.set_reference_handle(handle)
            try:
                EditCitation(self.dbstate, self.uistate, [], citation)
            except WindowActiveError:
                pass

    def cb_attach(self, button: Gtk.Button, handle: CitationHandle) -> None:
        """Review a native multiple selection and attach one citation in one undo step."""
        self.cb_attach_records(button, handle, "Person", False)

    def cb_attach_records(
        self,
        button: Gtk.Widget,
        handle: CitationHandle,
        kind: Literal["Person", "Family", "Event"],
        participation: bool,
    ) -> None:
        """Choose native objects, show the attachment scope and preserve shared evidence."""
        database = self.dbstate.db
        if not database.is_open() or database.readonly:
            return
        self.clear_attachment_status()
        selector = SelectorFactory(kind)(
            self.dbstate, self.uistate, [], allow_multiple_selection=True
        )
        selected = selector.run()
        if not selected or self.dbstate.db is not database or not database.is_open():
            return
        if not isinstance(selected, list):
            selected = [selected]
        records = [record_object(database, kind, record.handle) for record in selected]
        if any(record is None for record in records):
            WarningDialog(
                _("A selected record is no longer available."),
                parent=self.uistate.window,
            )
            return
        revision = database.has_changed
        targets = (
            self.choose_participations(kind, records)
            if participation
            else [CitationTarget(kind, record.handle) for record in records]
        )
        if not targets:
            return
        scope = {
            "Person": _("person records"),
            "Family": _("family records"),
            "Event": _("event records"),
        }[kind]
        if participation:
            scope = _("selected event participations")
        question = QuestionDialog2(
            _("Attach shared citation"),
            _(
                "Attach this shared citation to %(count)d %(scope)s? Existing citations and source information will be retained."
            )
            % {"count": len(targets), "scope": scope},
            _("Attach"),
            _("Cancel"),
            parent=self.uistate.window,
        )
        if not question.run():
            return
        if (
            self.dbstate.db is not database
            or not database.is_open()
            or database.has_changed != revision
        ):
            WarningDialog(
                _("The tree changed. Review the selected evidence targets again."),
                parent=self.uistate.window,
            )
            return
        try:
            distinct_targets = list(dict.fromkeys(targets))
            attached = attach_citation_to_targets(
                database, handle, distinct_targets, revision
            )
        except (HandleError, ValidationError) as error:
            WarningDialog(str(error), parent=self.uistate.window)
            return
        already = len(distinct_targets) - attached
        citation = record_object(database, "Citation", handle)
        if citation is None:
            return
        citation_label = record_label(database, "Citation", citation)
        singular, plural = (
            (_("event participation"), _("event participations"))
            if participation
            else {
                "Person": (_("person record"), _("person records")),
                "Family": (_("family record"), _("family records")),
                "Event": (_("event record"), _("event records")),
            }[kind]
        )
        if attached:
            message = _(
                "Attached shared citation %(citation)s to %(attached)d %(scope)s; %(already)d already had this citation.",
            ) % {
                "citation": citation_label,
                "attached": attached,
                "scope": singular if attached == 1 else plural,
                "already": already,
            }
        else:
            message = _(
                "No changes were needed: shared citation %(citation)s was already attached to all %(count)d %(scope)s."
            ) % {
                "citation": citation_label,
                "count": len(distinct_targets),
                "scope": plural,
            }
        self.show_attachment_status(message)

    def clear_attachment_status(self) -> None:
        """Clear completion feedback when a new review or tree begins."""
        if self.attachment_status is not None:
            self.attachment_status.set_text("")
            self.attachment_status.set_visible(False)

    def show_attachment_status(self, message: str) -> None:
        """Keep the last successful attachment result visible through refresh."""
        if self.attachment_status is not None:
            self.attachment_status.set_text(message)
            self.attachment_status.set_visible(bool(message))

    def choose_participations(
        self, kind: Literal["Person", "Family", "Event"], records: list[Any]
    ) -> list[CitationTarget]:
        """Select exact event references; citing a role never cites the whole event."""
        if kind == "Event":
            return []
        dialog = Gtk.Dialog(
            title=_("Choose event participations"),
            transient_for=self.uistate.window,
            modal=True,
        )
        dialog.add_buttons(
            _("Cancel"),
            Gtk.ResponseType.CANCEL,
            _("Review attachments"),
            Gtk.ResponseType.OK,
        )
        dialog.set_default_size(760, 420)
        dialog.get_style_context().add_class("gramps-managed-window")
        box = dialog.get_content_area()
        box.set_border_width(12)
        explanation = text_label(
            _(
                "Select the person's or family's participation supported by this citation. The event itself and other participants will keep their existing citations."
            )
        )
        explanation.set_margin_top(12)
        explanation.set_margin_bottom(12)
        box.pack_start(explanation, False, False, 0)
        model = Gtk.ListStore(bool, str, str, str, int, str, str, str)
        for record in records:
            owner = record_label(self.dbstate.db, kind, record)
            for index, reference in enumerate(record.get_event_ref_list()):
                event = record_object(self.dbstate.db, "Event", reference.ref)
                if event:
                    reference_position = str(index + 1)
                    model.append(
                        [
                            False,
                            owner,
                            record_label(self.dbstate.db, "Event", event),
                            str(reference.get_role()),
                            index,
                            record.handle,
                            GLib.markup_escape_text(
                                "%s\n%s\n%s\n%s"
                                % (
                                    owner,
                                    record_label(self.dbstate.db, "Event", event),
                                    str(reference.get_role()),
                                    _("Reference: %s") % reference_position,
                                )
                            ),
                            reference_position,
                        ]
                    )
        tree = Gtk.TreeView(model=model)
        tree.set_tooltip_column(6)
        toggle = Gtk.CellRendererToggle()

        def cb_toggle(cell: Gtk.CellRendererToggle, path: str) -> None:
            """Toggle one reference without preselecting other participants."""
            model[path][0] = not model[path][0]

        toggle.connect("toggled", cb_toggle)
        tree.append_column(Gtk.TreeViewColumn(_("Attach"), toggle, active=0))
        for column, title in (
            (1, _("Record")),
            (2, _("Event")),
            (3, _("Role")),
            (7, _("Reference")),
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            view_column = Gtk.TreeViewColumn(title, renderer, text=column)
            view_column.set_resizable(True)
            view_column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            view_column.set_fixed_width({1: 190, 2: 300, 3: 90, 7: 100}[column])
            view_column.set_expand(column == 2)
            tree.append_column(view_column)
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)
        box.pack_start(scroll, True, True, 0)

        def cb_tree_changed(*args: Any) -> None:
            """Discard the old tree's participation choices as soon as it closes."""
            dialog.response(Gtk.ResponseType.CANCEL)

        connections = [
            self.dbstate.connect(signal, cb_tree_changed)
            for signal in ("no-database", "database-changed")
        ]
        dialog.show_all()
        result = []
        try:
            response = dialog.run()
        finally:
            for connection in connections:
                self.dbstate.disconnect(connection)
        if response == Gtk.ResponseType.OK:
            owners = {record.handle: record for record in records}
            for row in model:
                if row[0]:
                    reference = owners[row[5]].get_event_ref_list()[row[4]]
                    result.append(CitationTarget(kind, row[5], row[4], reference.ref))
        dialog.destroy()
        return result

    def cb_full_list(self, button: Gtk.Button) -> None:
        """Keep every source column, filter, bulk action and context menu available."""
        manager = self.uistate.viewmanager
        for category, views in enumerate(manager.get_views()):
            for index, (pdata, _viewclass) in enumerate(views):
                if pdata.id == "sourceview":
                    manager.goto_page(category, index)
                    return
