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
"""Structured source, citation and repository details with native shared editing."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
import logging
from functools import partial
from typing import Any, Literal

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import (
    Citation,
    DNAMatch,
    DNATest,
    Event,
    Family,
    Media,
    Person,
    Place,
    Repository,
    Source,
)
from gramps.gen.types import AnyHandle, CitationHandle, SourceHandle
from gramps.gen.utils.research import citation_text
from gramps.gen.utils.string import conf_strings
from gramps.gui.editors import EDITORS, EditCitation, EditSource
from gramps.gui.mediaattachments import attachment_edit_error, media_attachment_panel
from gramps.gui.recordattributes import record_attribute_panel
from gramps.gui.recordtags import record_tag_panel
from gramps.gui.recorddetails import (
    RecordDetailTarget,
    detail_controls,
    detail_snapshot,
    maintain_record_detail,
)
from gramps.gui.dialog import WarningDialog

_ = glocale.translation.gettext
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
LOG = logging.getLogger(__name__)
EvidenceOwner = (
    Person
    | Family
    | Event
    | Place
    | Media
    | Source
    | Citation
    | Repository
    | DNATest
    | DNAMatch
)
EVIDENCE_TABS = {
    "Person": {"Citation": "srcref_list", "Note": "note_tab"},
    "Family": {"Citation": "citation_list", "Note": "note_tab"},
    "Event": {"Citation": "citation_list", "Note": "note_list"},
    "Place": {"Citation": "citation_list", "Note": "note_tab"},
    "Media": {"Citation": "citation_tab", "Note": "note_tab"},
    "Source": {"Note": "note_tab"},
    "Citation": {"Note": "note_tab"},
    "Repository": {"Note": "note_tab"},
    "DNATest": {"Citation": "citation_list", "Note": "note_list"},
    "DNAMatch": {"Citation": "citation_list", "Note": "note_list"},
}


def evidence_label(
    text: str, heading: bool = False, selectable: bool = True
) -> Gtk.Label:
    """Render literal recorded text with wrapping and selectable values."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(30)
    # Headings and field captions are not tab stops; values stay copyable.
    label.set_selectable(selectable and not heading)
    label.set_can_focus(selectable and not heading)
    if heading:
        label.get_style_context().add_class("gramps-person-section")
    return label


def evidence_fields(fields: Sequence[tuple[str, str | None]]) -> Gtk.Box:
    """Keep structured fields labelled at both wide and narrow inspector sizes."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    for name, value in fields:
        field = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title = evidence_label(name, selectable=False)
        title.get_style_context().add_class("dim-label")
        field.pack_start(title, False, False, 0)
        field.pack_start(evidence_label(value or _("Not recorded")), False, False, 0)
        box.pack_start(field, False, False, 0)
    return box


def evidence_card(title: str) -> Gtk.Box:
    """Reuse the native workspace card treatment for individually owned details."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.get_style_context().add_class("gramps-person-card")
    box.pack_start(evidence_label(title, True), False, False, 0)
    return box


def confidence_text(citation: Citation) -> str:
    """Display native confidence labels without discarding unrecognised values."""
    value = citation.get_confidence_level()
    return (
        _(conf_strings[value])
        if value in conf_strings
        else _("Unrecognised value: %s") % value
    )


def load_source_citations(
    database: DbReadBase, source_handle: SourceHandle
) -> tuple[Source | None, list[Citation], list[str], bool]:
    """Read one source and its citations while isolating backend failures."""
    try:
        source = database.get_source_from_handle(source_handle)
    except (HandleError, NotImplementedError):
        source = None
    except Exception as error:
        return (
            None,
            [],
            ["%s: %s" % (source_handle, str(error) or type(error).__name__)],
            True,
        )
    if source is None:
        return None, [], [_("The selected source is no longer available.")], False
    try:
        handles = list(
            dict.fromkeys(database.find_backlink_handles(source_handle, ["Citation"]))
        )
    except NotImplementedError:
        return (
            source,
            [],
            [_("Citations are unavailable for this database view.")],
            False,
        )
    except Exception as error:
        return (
            source,
            [],
            ["%s: %s" % (source_handle, str(error) or type(error).__name__)],
            True,
        )
    citations: list[Citation] = []
    errors: list[str] = []
    retryable = False
    for kind, handle in handles:
        if kind != "Citation":
            continue
        try:
            citation = database.get_citation_from_handle(CitationHandle(handle))
        except HandleError as error:
            errors.append("%s: %s" % (handle, str(error) or type(error).__name__))
            retryable = True
            continue
        except Exception as error:
            errors.append("%s: %s" % (handle, str(error) or type(error).__name__))
            retryable = True
            continue
        if citation is not None and citation.get_reference_handle() == source_handle:
            citations.append(citation)
    return source, citations, errors, retryable


# -------------------------------------------------------------------------
# SourceCitationList
# -------------------------------------------------------------------------
class SourceCitationList(Gtk.Box):
    """Show readable citation cards while keeping failures explicitly retryable."""

    def __init__(
        self, source: Source, manager: Any, database: DbReadBase, links: Links
    ) -> None:
        """Capture one source/tree identity and build the citation review panel."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.source_handle = source.handle
        self.manager = manager
        self.database = database
        self.links = links
        self.live = True
        self.status = evidence_label("")
        self.status.set_no_show_all(True)
        self.pack_start(self.status, False, False, 0)
        self.retry = Gtk.Button(label=_("Retry citation loading"))
        self.retry.set_no_show_all(True)
        self.retry.connect("clicked", self.cb_retry)
        self.pack_start(self.retry, False, False, 0)
        self.cards = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.pack_start(self.cards, False, False, 0)
        self.connections = [
            manager.dbstate.connect(signal, self.cb_tree_changed)
            for signal in ("no-database", "database-changed")
        ]
        self.connect("destroy", self.cb_destroy)
        self.refresh()

    def current(self) -> bool:
        """Reject retained actions after tree replacement or closure."""
        return (
            self.live
            and self.manager.dbstate.db is self.database
            and self.database.is_open()
        )

    def clear_cards(self) -> None:
        """Remove prior cards so retry never duplicates readable citations."""
        for child in self.cards.get_children():
            self.cards.remove(child)
            child.destroy()

    def refresh(self) -> None:
        """Re-fetch the source, then load unique citation cards independently."""
        if not self.current():
            self.cb_tree_changed()
            return
        self.clear_cards()
        source, citations, errors, retryable = load_source_citations(
            self.database, self.source_handle
        )
        if source is None:
            self.status.set_text(
                errors[0]
                if errors
                else _("The selected source is no longer available.")
            )
            self.status.show()
            self.retry.set_sensitive(retryable)
            self.retry.show() if retryable else self.retry.hide()
            return
        for citation in citations:
            card = evidence_card(citation.get_gramps_id() or _("Citation"))
            card.pack_start(
                self.links([("Citation", citation.handle)]), False, False, 0
            )
            card.pack_start(
                evidence_fields(
                    [
                        (_("Page / location"), citation.get_page()),
                        (_("Date"), date_displayer.display(citation.get_date_object())),
                        (_("Confidence"), confidence_text(citation)),
                    ]
                ),
                False,
                False,
                0,
            )
            if citation.get_privacy():
                card.pack_start(evidence_label(_("Private citation")), False, False, 0)
            card.pack_start(
                reuse_controls(self.manager, self.database, citation), False, False, 0
            )
            self.cards.pack_start(card, False, False, 0)
        if errors:
            title = (
                _("Some citations could not be read; readable citations remain shown.")
                if citations
                else _("Could not load citations from this source.")
            )
            self.status.set_text(title + "\n" + "\n".join(errors))
            self.status.show()
            self.retry.set_sensitive(retryable)
            self.retry.show() if retryable else self.retry.hide()
        else:
            self.status.set_text(
                _("No citations from this source") if not citations else ""
            )
            self.status.show() if not citations else self.status.hide()
            self.retry.hide()
        self.show_all()
        if errors and not retryable:
            self.retry.hide()

    def cb_retry(self, _button: Gtk.Button) -> None:
        """Retry only after explicit activation and retain button focus."""
        if not self.live:
            return
        if not self.current():
            self.cb_tree_changed()
            return
        self.refresh()

    def cb_tree_changed(self, *_args: Any) -> None:
        """Clear old-tree citation content and prevent retry against another tree."""
        self.live = False
        self.clear_cards()
        self.status.set_text(_("The family tree changed; reopen the source to retry."))
        self.status.show()
        self.retry.set_sensitive(False)
        self.retry.hide()

    def cb_destroy(self, _widget: Gtk.Widget) -> None:
        """Disconnect tree listeners when the source tab is removed."""
        self.live = False
        for connection in self.connections:
            self.manager.dbstate.disconnect(connection)
        self.connections.clear()


def evidence_action_error(manager: Any, database: DbReadBase) -> str:
    """Guard captured evidence actions against switched, closed or busy trees."""
    if manager.dbstate.db is not database or not database.is_open():
        return _("The original family tree is no longer open.")
    if database.readonly:
        return _("This family tree is read-only.")
    if not manager.hpane.get_sensitive():
        return _("Wait for the current operation to finish.")
    return ""


def new_source_citation(
    manager: Any, database: DbReadBase, handle: SourceHandle | None
) -> str:
    """Stage a new citation through its native editor while reusing the source."""
    error = evidence_action_error(manager, database)
    if error:
        return error
    if not handle:
        return _("The selected source is no longer available.")
    try:
        source = database.get_source_from_handle(handle)
    except HandleError:
        source = None
    if source is None:
        return _("The selected source is no longer available.")
    citation = Citation()
    citation.set_reference_handle(handle)
    try:
        EditCitation(manager.dbstate, manager.uistate, [], citation)
    except WindowActiveError:
        return _("Finish the open citation editor before creating another citation.")
    return ""


def reuse_citation(
    manager: Any,
    database: DbReadBase,
    handle: CitationHandle,
    kind: Literal["Person", "Family", "Event"],
    participation: bool,
) -> str:
    """Open the existing reviewed, atomic evidence-attachment workflow."""
    error = evidence_action_error(manager, database)
    if error:
        return error
    try:
        citation = database.get_citation_from_handle(handle)
        source_handle = citation.get_reference_handle() if citation else None
        source = (
            database.get_source_from_handle(source_handle) if source_handle else None
        )
    except HandleError:
        source = None
    if source is None:
        return _("The citation or its source is no longer available.")
    for category, views in enumerate(manager.get_views()):
        for index, view in enumerate(views):
            metadata = view[0]
            if metadata.id != "evidenceworkspaceview":
                continue
            manager.goto_page(category, index)
            page = manager.active_page
            attach = getattr(page, "cb_attach_records", None)
            if manager.dbstate.db is not database or not callable(attach):
                return _("The evidence workspace is unavailable.")
            manager.uistate.set_active(source.handle, "Source", page.navigation_group())
            attach(None, handle, kind, participation)
            return ""
    return _(
        "The evidence workspace is unavailable. "
        "Use the native citation selector in the record editor."
    )


def action_button(label: str, action: Callable[[], str], readonly: bool) -> Gtk.Box:
    """Keep action failures visible without opening another modal dialog."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    button = Gtk.Button(label=label)
    button.set_sensitive(not readonly)
    status = evidence_label("")
    status.set_no_show_all(True)
    live = True

    def cb_destroy(widget: Gtk.Widget) -> None:
        """Do not update controls destroyed while a modal workflow was open."""
        nonlocal live
        live = False

    box.connect("destroy", cb_destroy)

    def cb_action(button: Gtk.Button) -> None:
        """Report stale targets after the captured action has rechecked its tree."""
        try:
            message = action()
        except Exception as error:
            LOG.exception("Could not complete native inspector action %s", label)
            message = _("Could not complete %(action)s: %(error)s") % {
                "action": label,
                "error": str(error) or type(error).__name__,
            }
        if live:
            status.set_text(message)
            status.set_visible(bool(message))

    button.connect("clicked", cb_action)
    box.pack_start(button, False, False, 0)
    box.pack_start(status, False, False, 0)
    return box


def add_record_evidence(
    manager: Any,
    database: DbReadBase,
    kind: str,
    handle: AnyHandle,
    evidence_kind: str,
    reuse: bool,
) -> str:
    """Create or reuse direct evidence through the captured owner's native editor."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    tab = EVIDENCE_TABS.get(kind, {}).get(evidence_kind)
    if tab is None or not handle:
        return _("This evidence action is unavailable for the selected record.")
    try:
        record = database.method("get_%s_from_handle", kind)(handle)
    except HandleError:
        record = None
    if record is None:
        return _("The evidence owner is unavailable. Refresh the record.")
    try:
        editor = EDITORS[kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _("Finish the open owner editor before adding evidence.")
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if reuse:
        section.share_button_clicked(None)
    else:
        section.add_button_clicked(None)
    return ""


# -------------------------------------------------------------------------
# EvidenceAttachmentTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class EvidenceAttachmentTarget:
    """Identify one direct attachment occurrence in its complete ordered list."""

    kind: str
    owner_handle: AnyHandle
    evidence_kind: str
    index: int
    handles: tuple[AnyHandle, ...]


def maintain_evidence_attachment(
    manager: Any,
    database: DbReadBase,
    target: EvidenceAttachmentTarget,
    action: str,
) -> str:
    """Stage exact direct-evidence maintenance without deleting shared records."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    methods = {
        "edit": "edit_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    tab = EVIDENCE_TABS.get(target.kind, {}).get(target.evidence_kind)
    if tab is None or action not in methods:
        return _("This evidence action is unavailable for the selected record.")
    try:
        record = database.method("get_%s_from_handle", target.kind)(target.owner_handle)
    except HandleError:
        record = None
    if record is None:
        return _("The evidence owner is unavailable. Refresh the record.")
    getter = (
        "get_citation_list" if target.evidence_kind == "Citation" else "get_note_list"
    )
    if tuple(
        getattr(record, getter)()
    ) != target.handles or not 0 <= target.index < len(target.handles):
        return _("This attachment list changed. Refresh the record.")
    try:
        editor = EDITORS[target.kind](manager.dbstate, manager.uistate, [], record)
    except WindowActiveError:
        return _(
            "Finish the open owner editor before changing its evidence attachments."
        )
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if tuple(section.get_data()) != target.handles:
        return _("The attachment list changed. Select it in the open owner editor.")
    if (
        section.select_occurrence(target.index)
        and section.find_index(section.get_selected()) == target.index
    ):
        getattr(section, methods[action])(None)
        return ""
    return _("Select the attachment in the open owner editor to continue.")


def direct_evidence_panel(
    record: EvidenceOwner,
    links: Links,
    manager: Any | None = None,
    evidence_kind_filter: str | None = None,
) -> Gtk.Box:
    """Keep record-owned citations and notes separate from secondary-detail evidence."""
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    kind = record.__class__.__name__
    database = manager.dbstate.db if manager is not None else None
    page.pack_start(
        evidence_label(_("Evidence attached directly to this record"), True),
        False,
        False,
        0,
    )
    for evidence_kind in EVIDENCE_TABS[kind]:
        if evidence_kind_filter is not None and evidence_kind != evidence_kind_filter:
            continue
        handles: Sequence[AnyHandle]
        if evidence_kind == "Citation":
            title = _("Record citations")
            handles = record.get_citation_list()
            new_title = _("New citation")
            reuse_title = _("Use existing citation")
        else:
            title = _("Record notes")
            handles = record.get_note_list()
            new_title = _("New note")
            reuse_title = _("Use existing note")
        page.pack_start(evidence_label(title, True), False, False, 0)
        if manager is not None and database is not None:
            controls = Gtk.FlowBox()
            controls.set_selection_mode(Gtk.SelectionMode.NONE)
            controls.set_column_spacing(8)
            controls.set_row_spacing(6)
            for label, reuse in ((new_title, False), (reuse_title, True)):
                controls.add(
                    action_button(
                        label,
                        partial(
                            add_record_evidence,
                            manager,
                            database,
                            kind,
                            record.handle,
                            evidence_kind,
                            reuse,
                        ),
                        database.readonly,
                    )
                )
            page.pack_start(controls, False, False, 0)
        snapshot: tuple[AnyHandle, ...] = tuple(handles)
        for index, handle in enumerate(snapshot):
            description = (
                _("Citation attachment %d")
                if evidence_kind == "Citation"
                else _("Note attachment %d")
            ) % (index + 1)
            card = evidence_card(description)
            card.pack_start(links([(evidence_kind, handle)]), False, False, 0)
            if manager is not None and database is not None:
                target = EvidenceAttachmentTarget(
                    kind, record.handle, evidence_kind, index, snapshot
                )
                controls = Gtk.FlowBox()
                controls.set_selection_mode(Gtk.SelectionMode.NONE)
                controls.set_column_spacing(8)
                controls.set_row_spacing(6)
                for label, action, unavailable in (
                    (_("Edit shared record"), "edit", False),
                    (_("Remove from record"), "remove", False),
                    (_("Move earlier"), "up", index == 0),
                    (_("Move later"), "down", index == len(snapshot) - 1),
                ):
                    control = action_button(
                        label,
                        partial(
                            maintain_evidence_attachment,
                            manager,
                            database,
                            target,
                            action,
                        ),
                        database.readonly or unavailable,
                    )
                    control.get_children()[0].get_accessible().set_name(
                        _("%(action)s: %(attachment)s")
                        % {"action": label, "attachment": description}
                    )
                    controls.add(control)
                card.pack_start(controls, False, False, 0)
            page.pack_start(card, False, False, 0)
        if not snapshot:
            page.pack_start(
                evidence_label(
                    _("No direct citations recorded")
                    if evidence_kind == "Citation"
                    else _("No direct notes recorded")
                ),
                False,
                False,
                0,
            )
    if manager is not None and database is not None:
        page.pack_start(
            evidence_label(
                _(
                    "Attachments are saved with their owning record. Shared citations "
                    "and notes are saved separately and affect their other owners. "
                    "Cancelling the owner does not reverse shared-record changes "
                    "already saved."
                )
            ),
            False,
            False,
            0,
        )
    return page


def citation_details(citation: Citation, database: DbReadBase, links: Links) -> Gtk.Box:
    """Show citation fields alongside the configured native formatted output."""
    box = evidence_fields(
        [
            (_("Record ID"), citation.get_gramps_id()),
            (_("Page / location"), citation.get_page()),
            (_("Date"), date_displayer.display(citation.get_date_object())),
            (_("Confidence"), confidence_text(citation)),
        ]
    )
    box.pack_start(evidence_label(_("Source"), True), False, False, 0)
    source_handle = citation.get_reference_handle()
    box.pack_start(
        (
            links([("Source", source_handle)])
            if source_handle
            else evidence_label(_("No source assigned"))
        ),
        False,
        False,
        0,
    )
    box.pack_start(evidence_label(_("Formatted citation"), True), False, False, 0)
    formatted = citation_text(database, citation)
    box.pack_start(
        evidence_label(
            formatted
            if formatted is not None
            else _("The selected citation formatter could not produce a preview.")
        ),
        False,
        False,
        0,
    )
    box.pack_start(
        evidence_label(
            _("Editing this shared citation affects every record that uses it.")
        ),
        False,
        False,
        0,
    )
    return box


# -------------------------------------------------------------------------
# SourceRepositoryReference
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceRepositoryReference:
    """Identify the precise Source-owned reference, including repeated repositories."""

    source: SourceHandle
    index: int
    references: tuple[Any, ...]


def source_repository_snapshot(source: Source) -> tuple[Any, ...]:
    """Detach every ordered repository reference and its notes from mutable lists."""
    return tuple(deepcopy(ref.serialize()) for ref in source.get_reporef_list())


def add_source_repository(
    manager: Any, database: DbReadBase, handle: SourceHandle, reuse: bool
) -> str:
    """Let the native Source and Repository editors own new attachment saves."""
    error = evidence_action_error(manager, database)
    if error:
        return error
    try:
        source = database.get_source_from_handle(handle)
    except HandleError:
        source = None
    if source is None:
        return _("The selected source is no longer available.")
    try:
        editor = EditSource(manager.dbstate, manager.uistate, [], source)
    except WindowActiveError:
        return _("Finish the open source editor before attaching a repository.")
    section = editor.repo_tab
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = evidence_action_error(manager, database)
    if error:
        return error
    if reuse:
        section.share_button_clicked(None)
    else:
        section.add_button_clicked(None)
    return ""


def edit_source_repository(
    manager: Any,
    database: DbReadBase,
    target: SourceRepositoryReference,
    action: str = "edit",
) -> str:
    """Select the exact captured native RepoRef without conflating equal references."""
    error = evidence_action_error(manager, database)
    if error:
        return error
    methods = {
        "edit": "edit_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    if action not in methods:
        return _("This repository attachment action is unavailable.")
    try:
        source = database.get_source_from_handle(target.source)
    except HandleError:
        source = None
    if (
        source is None
        or source_repository_snapshot(source) != target.references
        or not 0 <= target.index < len(target.references)
    ):
        return _(
            "This repository attachment has changed or is unavailable. Refresh the source."
        )
    if action == "edit":
        try:
            repository = database.get_repository_from_handle(
                source.get_reporef_list()[target.index].ref
            )
        except HandleError:
            repository = None
        if repository is None:
            return _(
                "The linked repository is unavailable. Its reference details are retained."
            )
    try:
        editor = EditSource(manager.dbstate, manager.uistate, [], source)
    except WindowActiveError:
        return _(
            "Finish the open source editor before editing this repository reference."
        )
    section = editor.repo_tab
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    references = section.get_data()
    if (
        evidence_action_error(manager, database)
        or tuple(ref.serialize() for ref in references) != target.references
    ):
        return _(
            "The repository list changed. Select the reference in the open source editor."
        )
    reference = references[target.index]
    paths = []

    def cb_match(model: Any, path: Gtk.TreePath, iterator: Gtk.TreeIter) -> bool:
        """Use native row identity independently of sorting and repeated repository handles."""
        if model.get_value(iterator, section._HANDLE_COL) is reference:
            paths.append(path.copy())
        return False

    section.tree.get_model().foreach(cb_match)
    if len(paths) == 1:
        section.tree.get_selection().unselect_all()
        section.tree.get_selection().select_path(paths[0])
        selected = section.get_selected()
        if (
            selected is reference
            and selected.serialize() == target.references[target.index]
        ):
            section.tree.scroll_to_cell(paths[0])
            getattr(section, methods[action])(None)
            return ""
    return _("Select the reference in the open source editor to continue.")


def source_repositories(
    source: Source, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Retain repeated repository references with their own call numbers and notes."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    database = manager.dbstate.db if manager is not None else None
    if manager is not None and database is not None:
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_column_spacing(8)
        actions.set_row_spacing(6)
        for title, reuse in (
            (_("Create repository and attach"), False),
            (_("Use existing repository"), True),
        ):
            actions.add(
                action_button(
                    title,
                    partial(
                        add_source_repository, manager, database, source.handle, reuse
                    ),
                    database.readonly,
                )
            )
        box.pack_start(actions, False, False, 0)
        box.pack_start(
            evidence_label(
                _(
                    "Reference changes are saved with the Source editor. Shared Repository changes "
                    "are saved separately and affect every source that uses it."
                )
            ),
            False,
            False,
            0,
        )
    snapshot = source_repository_snapshot(source)
    for index, reference in enumerate(source.get_reporef_list(), 1):
        card = evidence_card(_("Repository reference %d") % index)
        card.pack_start(
            (
                links([("Repository", reference.ref)])
                if reference.ref
                else evidence_label(_("No repository assigned"))
            ),
            False,
            False,
            0,
        )
        card.pack_start(
            evidence_fields(
                [
                    (_("Call number"), reference.get_call_number()),
                    (_("Source media type"), str(reference.get_media_type())),
                ]
            ),
            False,
            False,
            0,
        )
        if reference.get_privacy():
            card.pack_start(
                evidence_label(_("Private repository reference")), False, False, 0
            )
        card.pack_start(evidence_label(_("Reference notes"), True), False, False, 0)
        card.pack_start(
            links([("Note", handle) for handle in reference.get_note_list()]),
            False,
            False,
            0,
        )
        if manager is not None and database is not None:
            target = SourceRepositoryReference(source.handle, index - 1, snapshot)
            controls = Gtk.FlowBox()
            controls.set_selection_mode(Gtk.SelectionMode.NONE)
            controls.set_column_spacing(8)
            controls.set_row_spacing(6)
            for label, action, unavailable in (
                (_("Edit this repository reference"), "edit", False),
                (_("Remove from source"), "remove", False),
                (_("Move earlier"), "up", index == 1),
                (_("Move later"), "down", index == len(snapshot)),
            ):
                control = action_button(
                    label,
                    partial(edit_source_repository, manager, database, target, action),
                    database.readonly or unavailable,
                )
                control.get_children()[0].get_accessible().set_name(
                    _("%(action)s: repository reference %(number)d")
                    % {"action": label, "number": index}
                )
                controls.add(control)
            card.pack_start(controls, False, False, 0)
        box.pack_start(card, False, False, 0)
    if not source.get_reporef_list():
        box.pack_start(
            evidence_label(_("No repository references recorded")), False, False, 0
        )
    return box


def record_attachments(
    record: Source | Citation | Repository, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Keep direct record notes, media and tags under their actual owner."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.pack_start(direct_evidence_panel(record, links, manager), False, False, 0)
    if isinstance(record, (Source, Citation)):
        box.pack_start(evidence_label(_("Media"), True), False, False, 0)
        box.pack_start(media_attachment_panel(record, links, manager), False, False, 0)
    box.pack_start(record_tag_panel(record, links, manager), False, False, 0)
    return box


def source_attributes(
    record: Source | Citation, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Source attributes own a value and privacy, without invented evidence fields."""
    return record_attribute_panel(record, links, manager)


def repository_addresses(
    repository: Repository, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Keep dated addresses, phone numbers, privacy and per-address evidence."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    database = manager.dbstate.db if manager is not None else None
    snapshot = detail_snapshot(repository, "addresses")
    if manager is not None and database is not None:
        box.pack_start(
            action_button(
                _("Add address"),
                lambda: maintain_record_detail(
                    manager,
                    database,
                    "Repository",
                    repository.handle,
                    "addresses",
                    "add",
                ),
                database.readonly,
            ),
            False,
            False,
            0,
        )
        box.pack_start(
            evidence_label(
                _("Address changes stay in the Repository editor until Save.")
            ),
            False,
            False,
            0,
        )
    for index, address in enumerate(repository.get_address_list(), 1):
        card = evidence_card(_("Address %d") % index)
        card.pack_start(
            evidence_fields(
                [
                    (_("Date"), date_displayer.display(address.get_date_object())),
                    (_("Street"), address.get_street()),
                    (_("Locality"), address.get_locality()),
                    (_("City"), address.get_city()),
                    (_("County"), address.get_county()),
                    (_("State"), address.get_state()),
                    (_("Country"), address.get_country()),
                    (_("Postal code"), address.get_postal_code()),
                    (_("Phone"), address.get_phone()),
                ]
            ),
            False,
            False,
            0,
        )
        if address.get_privacy():
            card.pack_start(evidence_label(_("Private address")), False, False, 0)
        card.pack_start(
            evidence_label(_("Address citations and notes"), True), False, False, 0
        )
        refs: list[tuple[str, AnyHandle]] = [
            ("Citation", handle) for handle in address.get_citation_list()
        ]
        refs.extend(("Note", handle) for handle in address.get_note_list())
        card.pack_start(links(refs), False, False, 0)
        if manager is not None and database is not None:
            target = RecordDetailTarget(
                "Repository", repository.handle, "addresses", index - 1, snapshot
            )
            card.pack_start(
                detail_controls(manager, database, target, _("Address %d") % index),
                False,
                False,
                0,
            )
        box.pack_start(card, False, False, 0)
    if not repository.get_address_list():
        box.pack_start(evidence_label(_("No addresses recorded")), False, False, 0)
    return box


def repository_websites(repository: Repository, manager: Any | None = None) -> Gtk.Box:
    """Show saved URL descriptions and privacy without fetching external pages."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    database = manager.dbstate.db if manager is not None else None
    snapshot = detail_snapshot(repository, "websites")
    if manager is not None and database is not None:
        box.pack_start(
            action_button(
                _("Add website"),
                lambda: maintain_record_detail(
                    manager,
                    database,
                    "Repository",
                    repository.handle,
                    "websites",
                    "add",
                ),
                database.readonly,
            ),
            False,
            False,
            0,
        )
        box.pack_start(
            evidence_label(
                _("Website changes stay in the Repository editor until Save.")
            ),
            False,
            False,
            0,
        )
    for index, url in enumerate(repository.get_url_list(), 1):
        card = evidence_card(str(url.get_type()))
        card.pack_start(
            evidence_fields(
                [
                    (_("Description"), url.get_description()),
                    (_("Address"), url.get_path()),
                    (_("Complete address"), url.get_full_path()),
                ]
            ),
            False,
            False,
            0,
        )
        if url.get_privacy():
            card.pack_start(
                evidence_label(_("Private website reference")), False, False, 0
            )
        if manager is not None and database is not None:
            target = RecordDetailTarget(
                "Repository", repository.handle, "websites", index - 1, snapshot
            )
            card.pack_start(
                detail_controls(manager, database, target, _("Website %d") % index),
                False,
                False,
                0,
            )
        box.pack_start(card, False, False, 0)
    if not repository.get_url_list():
        box.pack_start(evidence_label(_("No websites recorded")), False, False, 0)
    return box


def reuse_controls(
    manager: Any, database: DbReadBase, citation: Citation
) -> Gtk.MenuButton:
    """Distinguish primary record attachments from event participations."""
    button = Gtk.MenuButton(label=_("Reuse this citation…"))
    button.set_sensitive(not getattr(database, "readonly", True))
    popover = Gtk.Popover.new(button)
    choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    choices.set_border_width(10)
    for label, kind, participation in (
        (_("Person records"), "Person", False),
        (_("Family records"), "Family", False),
        (_("Event records"), "Event", False),
        (_("Person event participations"), "Person", True),
        (_("Family event participations"), "Family", True),
    ):

        def cb_reuse(kind: Any = kind, participation: bool = participation) -> str:
            """Close the menu before starting native target selection and review."""
            popover.popdown()
            message = reuse_citation(
                manager, database, citation.handle, kind, participation
            )
            if message:
                WarningDialog(
                    _("Reuse citation"), message, parent=manager.uistate.window
                )
            return ""

        choices.pack_start(action_button(label, cb_reuse, False), False, False, 0)
    popover.add(choices)
    choices.show_all()
    button.set_popover(popover)
    return button


def evidence_pages(
    record: Source | Citation | Repository, manager: Any, links: Links
) -> list[tuple[str, Gtk.Widget]]:
    """Present reusable evidence objects without flattening their reference data."""
    database = manager.dbstate.db
    readonly = getattr(database, "readonly", True)
    from gramps.gui.evidencereader import EvidenceReader

    if isinstance(record, Citation):
        details = citation_details(record, database, links)
        details.pack_start(reuse_controls(manager, database, record), False, False, 0)
        details.pack_start(
            action_button(
                _("New citation for this source"),
                lambda: new_source_citation(
                    manager, database, record.get_reference_handle()
                ),
                readonly or not record.get_reference_handle(),
            ),
            False,
            False,
            0,
        )
        return [
            (_("Citation"), details),
            (_("Attachments"), record_attachments(record, links, manager)),
            (_("Attributes"), source_attributes(record, links, manager)),
            (_("Read evidence"), EvidenceReader(record, manager, links)),
        ]
    if isinstance(record, Source):
        details = evidence_fields(
            [
                (_("Record ID"), record.get_gramps_id()),
                (_("Title"), record.get_title()),
                (_("Author"), record.get_author()),
                (_("Publication information"), record.get_publication_info()),
                (_("Abbreviation"), record.get_abbreviation()),
            ]
        )
        details.pack_start(
            action_button(
                _("Create citation from this source"),
                lambda: new_source_citation(manager, database, record.handle),
                readonly,
            ),
            False,
            False,
            0,
        )
        citations = SourceCitationList(record, manager, database, links)
        return [
            (_("Source"), details),
            (_("Citations"), citations),
            (_("Repositories"), source_repositories(record, links, manager)),
            (_("Attachments"), record_attachments(record, links, manager)),
            (_("Attributes"), source_attributes(record, links, manager)),
            (_("Read evidence"), EvidenceReader(record, manager, links)),
        ]
    return [
        (
            _("Repository"),
            evidence_fields(
                [
                    (_("Record ID"), record.get_gramps_id()),
                    (_("Name"), record.get_name()),
                    (_("Repository type"), str(record.get_type())),
                ]
            ),
        ),
        (_("Addresses"), repository_addresses(record, links, manager)),
        (_("Websites"), repository_websites(record, manager)),
        (_("Notes and tags"), record_attachments(record, links, manager)),
    ]
