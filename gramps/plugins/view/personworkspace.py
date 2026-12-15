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

"""A person-centred workspace using the existing records and native editors."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Iterator
from functools import partial
from copy import deepcopy
from dataclasses import dataclass
import math
import logging
import os
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango
import cairo

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.dbstate import DbState
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import ChildRef, Event, Family, Person, Surname
from gramps.gen.lib.baseobj import BaseObject
from gramps.gen.lib.primaryobj import BasicPrimaryObject
from gramps.gen.plug._pluginreg import PluginData
from gramps.gen.types import (
    AnyHandle,
    CitationHandle,
    FamilyHandle,
    PersonGrampsID,
    PersonHandle,
)
from gramps.gen.utils.db import navigation_label
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.lds import TEMPLES
from gramps.gen.utils.thumbnails import get_thumbnail_image
from gramps.gui.recordworkspace import (
    family_union_text,
    note_preview,
    person_avatar,
    person_lifespan,
    open_record,
)
from gramps.gui.displaystate import DisplayState
from gramps.gui.eventinspector import (
    EventParticipation,
    edit_participation,
    event_attributes,
    event_field,
    participation_card,
)
from gramps.gui.familyinspector import edit_child, family_children, family_evidence
from gramps.gui.familyrelationships import add_person_relationship
from gramps.gui.evidenceinspector import confidence_text, direct_evidence_panel
from gramps.gui.mediaattachments import MediaAttachmentTarget, media_attachment_controls
from gramps.gui.recordtags import record_tag_panel
from gramps.gui.dialog import WarningDialog
from gramps.gui.editors import EDITORS, EditFamily, EditPerson
from gramps.gui.editors.displaytabs.namemodel import NameModel
from gramps.gui.integrationstatus import (
    comparison_status_label,
    familysearch_status,
    linked_familysearch_id,
    open_familysearch_comparison,
    show_stale_comparison,
)
from gramps.gui.selectors import SelectorFactory
from gramps.gui.views.bookmarks import PersonBookmarks
from gramps.gui.views.navigationview import NavigationView
from gramps.gui.views.pageview import scroll_position, restore_scroll_position
from gramps.gui.workspace import cb_workspace_pair, workspace_icon, workspace_label
from gramps.gen.utils.researchplan import build_research_plan
from gramps.gui.researchassistant import ResearchAssistant

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


def read_record(database: DbReadBase, kind: str, handle: AnyHandle | None) -> Any:
    """Read a linked record, tolerating a missing or deleted reference."""
    if not handle or not database.is_open():
        return None
    try:
        return getattr(database, "get_%s_from_handle" % kind.lower())(handle)
    except HandleError:
        return None


# -------------------------------------------------------------------------
# PersonMediaAttachment
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class PersonMediaAttachment:
    """Identify an attachment by its owner, position and complete ordered list."""

    owner_handle: PersonHandle
    index: int
    references: tuple[Any, ...]


def media_attachment_snapshot(person: Person) -> tuple[Any, ...]:
    """Detach reference metadata so later edits cannot change the captured target."""
    return tuple(deepcopy(ref.serialize()) for ref in person.get_media_list())


# -------------------------------------------------------------------------
# PersonDetailTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class PersonDetailTarget:
    """Keep a secondary detail attached to its original ordered owner list."""

    owner_handle: PersonHandle
    tab: str
    index: int
    values: tuple[Any, ...]


def person_detail_objects(person: Person, tab: str) -> list[Any]:
    """Read the same secondary objects used by the native Person editor tabs."""
    if tab == "name_list":
        return [person.get_primary_name(), *person.get_alternate_names()]
    getters = {
        "attr_list": person.get_attribute_list,
        "addr_list": person.get_address_list,
        "web_list": person.get_url_list,
        "person_ref_list": person.get_person_ref_list,
        "lds_list": person.get_lds_ord_list,
    }
    return getters[tab]()


def person_detail_snapshot(person: Person, tab: str) -> tuple[Any, ...]:
    """Retain literal fields and nested evidence independently of live objects."""
    return tuple(
        deepcopy(obj.serialize()) for obj in person_detail_objects(person, tab)
    )


# -------------------------------------------------------------------------
# TimelineEntry
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class TimelineEntry:
    """Keep each timeline row attached to its exact native participation."""

    event: Event | None
    context: str
    participation: EventParticipation | None = None


def workspace_event_entries(
    database: DbReadBase, person: Person
) -> list[TimelineEntry]:
    """Order every personal and own-family participation without collapsing roles."""
    owners: list[tuple[Person | Family, str]] = [(person, _("Personal event"))]
    for handle in person.get_family_handle_list():
        family = read_record(database, "Family", handle)
        if family:
            owners.append((family, _("Family %s") % family.get_gramps_id()))
    result: list[TimelineEntry] = []
    event_cache: dict[AnyHandle | None, Event | None] = {None: None}
    for owner, context in owners:
        snapshots = tuple(
            deepcopy(ref.serialize()) for ref in owner.get_event_ref_list()
        )
        for index, ref in enumerate(owner.get_event_ref_list()):
            if ref.ref not in event_cache:
                event_cache[ref.ref] = read_record(database, "Event", ref.ref)
            result.append(
                TimelineEntry(
                    event_cache[ref.ref],
                    "%s · %s" % (context, ref.get_role()),
                    EventParticipation.capture(owner, index, snapshots),
                )
            )
    return sorted(
        result,
        key=lambda item: (
            not item.event or not item.event.get_date_object().get_sort_value(),
            item.event.get_date_object().get_sort_value() if item.event else 0,
        ),
    )


def workspace_events(
    database: DbReadBase, person: Person
) -> list[tuple[Event | None, str]]:
    """Retain the event/context interface for existing evidence consumers."""
    return [
        (entry.event, entry.context)
        for entry in workspace_event_entries(database, person)
    ]


def workspace_citations(
    database: DbReadBase, person: Person, events: list[tuple[Event | None, str]]
) -> dict[CitationHandle, list[str]]:
    """Collect evidence with its attachment context without changing any record."""
    return {
        CitationHandle(handle): contexts
        for handle, contexts in workspace_evidence_contexts(
            database, person, events, "Citation"
        ).items()
    }


def workspace_detail_owners(
    record: BaseObject, context: str
) -> Iterator[tuple[BaseObject, str]]:
    """Name each secondary evidence owner in its stored order without merging it."""
    yield record, context
    titles = {
        "Name": _("Alternate name %d"),
        "Attribute": _("Attribute %d"),
        "Address": _("Address %d"),
        "MediaRef": _("Media attachment %d"),
        "EventRef": _("Event participation %d"),
        "PersonRef": _("Association %d"),
        "ChildRef": _("Child relationship %d"),
        "LdsOrd": _("LDS ordinance %d"),
    }
    counts: dict[str, int] = {}
    for child in record.get_handle_referents():
        kind = child.__class__.__name__
        if isinstance(record, Person) and child is record.get_primary_name():
            title = _("Primary name")
        else:
            counts[kind] = counts.get(kind, 0) + 1
            title = titles.get(kind, _("Attached detail %d")) % counts[kind]
        yield from workspace_detail_owners(child, "%s · %s" % (context, title))


def workspace_evidence_contexts(
    database: DbReadBase,
    person: Person,
    events: list[tuple[Event | None, str]],
    kind: str,
) -> dict[AnyHandle, list[str]]:
    """Collect direct evidence under its exact Person, family, event or detail owner."""
    owners: list[tuple[BaseObject, str]] = [(person, _("Person"))]
    seen_events: set[AnyHandle] = set()
    for event, _context in events:
        if event is not None and event.handle not in seen_events:
            seen_events.add(event.handle)
            owners.append(
                (
                    event,
                    _("Shared event: %(type)s [%(id)s]")
                    % {
                        "type": str(event.get_type()),
                        "id": event.get_gramps_id(),
                    },
                )
            )
    for handle in dict.fromkeys(
        person.get_parent_family_handle_list() + person.get_family_handle_list()
    ):
        family = read_record(database, "Family", handle)
        if family:
            owners.append((family, _("Family %s") % family.get_gramps_id()))
    result: dict[AnyHandle, list[str]] = {}
    for root, title in owners:
        for record, context in workspace_detail_owners(root, title):
            for referenced_kind, handle in record.get_referenced_handles():
                if referenced_kind == kind:
                    contexts = result.setdefault(handle, [])
                    if context not in contexts:
                        contexts.append(context)
    return result


# -------------------------------------------------------------------------
#
# PersonWorkspaceView
#
# -------------------------------------------------------------------------
class PersonWorkspaceView(NavigationView):
    """Bring a person's timeline, connections and evidence into one native view."""

    def __init__(
        self,
        pdata: PluginData,
        dbstate: DbState,
        uistate: DisplayState,
        nav_group: int = 0,
    ) -> None:
        """Join the shared person history and existing Gramplet containers."""
        self.content: Gtk.Box | None = None
        self.notebook: Gtk.Notebook | None = None
        super().__init__(
            pdata.name, pdata, dbstate, uistate, PersonBookmarks, nav_group
        )
        dbstate.connect("database-changed", self.cb_database_changed)
        for signal in ("nameformat-changed", "placeformat-changed", "font-changed"):
            uistate.connect(signal, self.cb_records_changed)
        self.additional_uis.append(self.additional_ui)

    def navigation_type(self) -> str:
        """Use the same active person as People, Relationships and Ancestry."""
        return "Person"

    def get_active(self) -> PersonHandle | None:
        """Read the person handle from this workspace's Person history."""
        handle = super().get_active()
        return PersonHandle(handle) if handle is not None else None

    def get_stock(self) -> str:
        """Return the native person icon."""
        return "gramps-person"

    def get_viewtype_stock(self) -> str:
        """Identify this view in the view selector."""
        return "gramps-person"

    def get_handle_from_gramps_id(self, gid: PersonGrampsID) -> PersonHandle | None:
        """Resolve the standard Jump to Gramps ID action."""
        person = self.dbstate.db.get_person_from_gramps_id(gid)
        return person.handle if person else None

    def _connect_db_signals(self) -> None:
        """Refresh after edits, undo, deletion or import of displayed records."""
        for kind in (
            "person",
            "family",
            "event",
            "citation",
            "source",
            "place",
            "media",
            "note",
        ):
            for operation in ("add", "update", "delete", "rebuild"):
                self._add_db_signal(
                    "%s-%s" % (kind, operation), self.cb_records_changed
                )

    def cb_database_changed(self, database: DbReadBase) -> None:
        """Disconnect the old tree and clear its displayed information."""
        self._change_db(database)
        if self.active:
            self.bookmarks.redraw()
        self.build_tree()

    def cb_records_changed(self, *args: Any) -> None:
        """Rebuild visible information; defer work for an inactive workspace."""
        self.dirty = True
        if self.active:
            self.build_tree()

    def build_widget(self) -> Gtk.Widget:
        """Create the workspace inside the existing Gramplet-capable page."""
        self.section_scrolls: list[Gtk.ScrolledWindow] = []
        self.section_positions: dict[int, tuple[float, float]] = {}
        self.section_restores: set[int] = set()
        self.displayed_record: tuple[DbReadBase, PersonHandle | None] | None = None
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.content.set_border_width(12)
        self.content.get_style_context().add_class("gramps-person-workspace")
        backdrop = Gtk.EventBox()
        backdrop.get_style_context().add_class("gramps-person-backdrop")
        backdrop.add(self.content)
        return backdrop

    def capture_task_state(self) -> dict[str, Any]:
        """Keep the person's selected section and reading position in its own tab."""
        return {
            "section": self.notebook.get_current_page() if self.notebook else 0,
            "sections": {
                index: self.section_positions.get(index, scroll_position(scroll))
                for index, scroll in enumerate(self.section_scrolls)
            },
        }

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Restore the detail section after native record navigation rebuilds it."""
        if self.notebook:
            self.notebook.set_current_page(state["section"])

    def restore_task_position(self, state: dict[str, Any]) -> None:
        """Return to the saved point in the person's record."""
        positions = state.get("sections", {})
        if "scroll" in state:
            positions = {state.get("section", 0): state["scroll"]}
        self.section_positions = {
            index: position
            for index, position in positions.items()
            if 0 <= index < len(self.section_scrolls)
        }
        for index, scroll in enumerate(self.section_scrolls):
            if index in self.section_positions:
                scroll.queue_resize()

    def cb_section_allocated(
        self, scroll: Gtk.ScrolledWindow, allocation: Any, index: int
    ) -> None:
        """Restore each section only after its visible content has a scroll range."""
        if (
            scroll.get_mapped()
            and index in self.section_positions
            and index not in self.section_restores
        ):
            self.section_restores.add(index)
            GLib.idle_add(
                self.cb_restore_section_position, self.notebook, scroll, index
            )

    def cb_restore_section_position(
        self, notebook: Gtk.Notebook, scroll: Gtk.ScrolledWindow, index: int
    ) -> bool:
        """Restore after GTK's focus scrolling, rejecting replaced record widgets."""
        if notebook is self.notebook:
            self.section_restores.discard(index)
            if scroll.get_mapped() and index in self.section_positions:
                restore_scroll_position(scroll, self.section_positions.pop(index))
        return False

    def cb_section_changed(
        self, notebook: Gtk.Notebook, page: Gtk.Widget, index: int
    ) -> None:
        """Keep tab focus and each page's position when GTK switches content."""
        previous = notebook.get_current_page()
        if 0 <= previous < len(self.section_scrolls) and previous != index:
            self.section_positions.setdefault(
                previous, scroll_position(self.section_scrolls[previous])
            )
            notebook.grab_focus()
        if index in self.section_positions:
            self.section_scrolls[index].queue_resize()

    def build_interface(self) -> Gtk.Widget:
        """Start with room for the person, retaining every saved Gramplet layout."""
        widget = super().build_interface()
        for bar in (self.sidebar, self.bottombar):
            if bar is not None and bar.empty and not os.path.exists(bar.configfile):
                bar.hide()
        return widget

    def goto_active(self, active_handle: PersonHandle | None) -> None:
        """Also clear the workspace when the active person is removed."""
        super().goto_active(active_handle)
        if not self.get_active():
            self.goto_handle(None)

    def build_tree(self) -> None:
        """Render the current person or the empty-tree state."""
        self.goto_handle(self.get_active())

    @staticmethod
    def text(value: str, style: str = "") -> Gtk.Label:
        """Make selectable, wrapping text without interpreting record markup."""
        label = Gtk.Label(label=value, xalign=0)
        label.set_selectable(style != "gramps-person-section")
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(70)
        if style:
            label.get_style_context().add_class(style)
        return label

    def panel(self, title: str) -> Gtk.Box:
        """Create a themed section with a visible heading."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.get_style_context().add_class("gramps-person-card")
        box.set_valign(Gtk.Align.START)
        box.pack_start(self.text(title, "gramps-person-section"), False, False, 0)
        return box

    def editor_button(self, record: BasicPrimaryObject, label: str) -> Gtk.Button:
        """Use the existing editor, respecting the database's read-only state."""
        button = Gtk.Button(label=label)
        button.connect(
            "clicked",
            self.cb_edit_record,
            record.__class__.__name__,
            record.handle,
            self.dbstate.db,
        )
        button.set_sensitive(not self.dbstate.db.readonly)
        button.set_halign(Gtk.Align.START)
        return button

    def goto_handle(self, handle: PersonHandle | None = None) -> None:
        """Replace the overview while retaining the selected detail tab."""
        if self.content is None:
            return
        record = (self.dbstate.db, handle)
        saved = self.capture_task_state() if self.displayed_record == record else None
        selected_tab = self.notebook.get_current_page() if self.notebook else 0
        self.notebook = None
        self.section_scrolls = []
        self.section_positions = {}
        self.section_restores = set()
        self.displayed_record = record
        for child in self.content.get_children():
            child.destroy()
        person = read_record(self.dbstate.db, "Person", handle)
        if person is None:
            self.content.pack_start(
                self.text(
                    _("Choose a person to explore their story"), "gramps-person-name"
                ),
                False,
                False,
                0,
            )
            self.content.pack_start(
                self.text(
                    _(
                        "Select a person from People, use Find a person, or create a new record."
                    )
                ),
                False,
                False,
                0,
            )
            self.content.pack_start(self.person_actions(), False, False, 0)
        else:
            self.render_person(person, selected_tab)
        self.content.show_all()
        if saved is not None:
            self.restore_task_position(saved)
        self.dirty = False

    def render_person(self, person: Person, selected_tab: int) -> None:
        """Build the person summary and its record-backed sections."""
        assert self.content is not None
        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        header.connect("size-allocate", cb_workspace_pair, 740)
        header.get_style_context().add_class("gramps-person-identity")
        profile = Gtk.Box(spacing=16)
        header.pack_start(profile, True, True, 0)
        avatar = person_avatar(person, 76, self.dbstate.db)
        avatar.get_style_context().add_class("gramps-person-hero")
        profile.pack_start(avatar, False, False, 0)
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        identity.set_valign(Gtk.Align.CENTER)
        identity.pack_start(
            workspace_label(
                _("Person · %s") % person.get_gramps_id(), "gramps-eyebrow"
            ),
            False,
            False,
            0,
        )
        identity.pack_start(
            self.text(name_displayer.display(person), "gramps-person-name"),
            False,
            False,
            0,
        )
        details = [
            person_lifespan(self.dbstate.db, person, compact=True),
        ]
        metadata = Gtk.Box(spacing=10)
        metadata.pack_start(
            self.text("   |   ".join(filter(None, details))), False, False, 0
        )
        if person.get_privacy():
            metadata.pack_start(self.text("  |  " + _("Private")), False, False, 0)
            lock = Gtk.Image.new_from_icon_name(
                "changes-prevent-symbolic", Gtk.IconSize.MENU
            )
            lock.set_tooltip_text(_("Private record"))
            lock.get_accessible().set_name(_("Private record"))
            metadata.pack_start(lock, False, False, 0)
        identity.pack_start(metadata, False, False, 0)
        profile.pack_start(identity, True, True, 0)
        actions = Gtk.Box(spacing=8)
        actions.set_valign(Gtk.Align.CENTER)
        edit = self.editor_button(person, _("Edit full record"))
        edit.set_image(workspace_icon("document-edit-symbolic", 18))
        edit.set_always_show_image(True)
        edit.get_style_context().add_class("suggested-action")
        actions.pack_start(edit, False, False, 0)
        actions.pack_start(
            self.fact_actions(person.handle, _("Add fact"), False), False, False, 0
        )
        more = Gtk.MenuButton()
        more.add(
            Gtk.Image.new_from_icon_name("view-more-symbolic", Gtk.IconSize.BUTTON)
        )
        more.set_tooltip_text(_("Person navigation and actions"))
        popover = Gtk.Popover.new(more)
        popover.add(self.person_actions())
        more.set_popover(popover)
        popover.get_child().show_all()
        actions.pack_start(more, False, False, 0)
        header.pack_end(actions, False, False, 0)
        self.content.pack_start(header, False, False, 0)
        strip = self.research_strip(person)
        if strip is not None:
            self.content.pack_start(strip, False, False, 0)
        entries = workspace_event_entries(self.dbstate.db, person)
        events = [(entry.event, entry.context) for entry in entries]
        self.notebook = Gtk.Notebook()
        self.notebook.get_style_context().add_class("gramps-person-tabs")
        self.notebook.set_scrollable(True)
        self.notebook.connect("switch-page", self.cb_section_changed)
        self.content.pack_start(self.notebook, True, True, 0)

        overview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        overview.connect("size-allocate", cb_workspace_pair, 860)
        overview.pack_start(self.timeline(entries, person.handle), True, True, 0)
        overview.pack_start(self.family_summary(person), False, True, 0)
        for label, body in (
            (_("Overview"), overview),
            (_("Facts"), self.facts(person, entries)),
            (_("Family"), self.connections(person)),
            (_("Sources"), self.evidence(person, events)),
            (_("Media"), self.media(person)),
            (_("Notes"), self.notes(person, events)),
            (_("Connections"), self.provider_connections(person)),
        ):
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroll.connect(
                "size-allocate", self.cb_section_allocated, len(self.section_scrolls)
            )
            body.set_valign(Gtk.Align.START)
            scroll.add(body)
            self.section_scrolls.append(scroll)
            self.notebook.append_page(scroll, Gtk.Label(label=label))
        self.notebook.show_all()
        self.notebook.set_current_page(max(selected_tab, 0))

    def research_strip(self, person: Person) -> Gtk.Widget | None:
        """Summarise local research coverage beside the person's identity.

        The summary uses the same recorded-claim counting as the Research
        desk plan, without the bounded duplicate scan.  Any failure keeps
        the person workspace itself available without the strip.
        """
        if not config.get("research-assistant.enabled"):
            return None
        try:
            plan = build_research_plan(
                self.dbstate.db,
                person.handle,
                max_tasks=1,
                duplicate_scan_limit=0,
            )
        except Exception:
            LOG.exception("Unable to summarise research coverage")
            return None
        if plan is None:
            return None
        box = Gtk.Box(spacing=10)
        box.get_style_context().add_class("gramps-research-strip")
        box.pack_start(
            self.text(
                _("Research: %(cited)d of %(total)d recorded claims " "have citations")
                % {
                    "cited": plan.coverage.cited_claims,
                    "total": plan.coverage.total_claims,
                },
                "gramps-caption",
            ),
            False,
            False,
            0,
        )
        if plan.tasks:
            box.pack_start(
                self.text(_("Next lead: %s") % plan.tasks[0].title, "gramps-caption"),
                True,
                True,
                0,
            )
        else:
            box.pack_start(
                self.text(
                    _("No recorded gap detected by local checks"),
                    "gramps-caption",
                ),
                True,
                True,
                0,
            )
        button = Gtk.Button(label=_("Research plan…"))
        button.set_tooltip_text(
            _(
                "Build the full local research plan, staged research "
                "questions and privacy-checked brief for this person."
            )
        )
        button.connect("clicked", self.cb_research_plan, person.handle)
        box.pack_start(button, False, False, 0)
        return box

    def cb_research_plan(self, button: Gtk.Button, handle: PersonHandle) -> None:
        """Open the shared Research assistant for the displayed person."""
        manager = self.uistate.viewmanager
        database = self.dbstate.db
        person = read_record(database, "Person", handle)
        if manager is None or person is None:
            return
        if not hasattr(self, "_research_dialogs"):
            self._research_dialogs: dict[tuple[int, PersonHandle], Gtk.Dialog] = {}
        key = (id(database), handle)
        existing = self._research_dialogs.get(key)
        if existing is not None:
            existing.present()
            return
        dialog = Gtk.Dialog(
            title=_("Research plan — %s") % name_displayer.display(person),
            transient_for=self.uistate.window,
            modal=False,
        )
        dialog.set_default_size(920, 640)
        self._research_dialogs[key] = dialog
        assistant = ResearchAssistant(
            manager,
            database,
            handle,
            name_displayer.display(person),
            lambda kind, target: open_record(manager, kind, target),
        )
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(assistant)
        dialog.get_content_area().pack_start(scroll, True, True, 0)
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)

        def cb_research_response(
            widget: Gtk.Dialog, response: Gtk.ResponseType
        ) -> None:
            """Close the retained plan preview."""
            widget.destroy()

        def cb_research_destroy(widget: Gtk.Dialog) -> None:
            """Release the retained plan dialog."""
            self._research_dialogs.pop(key, None)

        dialog.connect("response", cb_research_response)
        dialog.connect("destroy", cb_research_destroy)
        dialog.show_all()
        assistant.cb_build(assistant.build_button)

    def person_actions(self) -> Gtk.Box:
        """Keep navigation and creation available without a duplicate control row."""
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        controls.set_border_width(8)
        for title, action in ((_("Back"), "win.Back"), (_("Forward"), "win.Forward")):
            button = Gtk.Button(label=title)
            button.set_action_name(action)
            controls.pack_start(button, False, False, 0)
        for title, callback in (
            (_("Find a person"), self.cb_choose_person),
            (_("Add a person"), self.cb_add_person),
        ):
            button = Gtk.Button(label=title)
            button.connect("clicked", callback)
            button.set_sensitive(
                self.dbstate.is_open()
                and (callback == self.cb_choose_person or not self.dbstate.db.readonly)
            )
            controls.pack_start(button, False, False, 0)
        return controls

    def cb_add_fact(self, button: Gtk.Button, handle: PersonHandle) -> None:
        """Start the native person's event workflow with its existing save semantics."""
        self.cb_add_detail(
            button, handle, "event_list", "add_button_clicked", self.dbstate.db
        )

    def fact_actions(
        self, handle: PersonHandle | None, title: str, suggested: bool = False
    ) -> Gtk.Box:
        """Offer direct event creation and the full native fact/attachment choices."""
        controls = Gtk.Box()
        controls.get_style_context().add_class("linked")
        add = Gtk.Button(label=title)
        add.set_image(
            Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.MENU)
        )
        add.set_always_show_image(True)
        add.connect(
            "clicked",
            self.cb_add_detail,
            handle,
            "event_list",
            "add_button_clicked",
            self.dbstate.db,
        )
        menu_button = Gtk.MenuButton()
        menu_button.set_tooltip_text(_("Choose a fact or attachment to add"))
        menu = Gtk.Menu()
        for label, tab, method in (
            (_("New event"), "event_list", "add_button_clicked"),
            (_("Share existing event"), "event_list", "share_button_clicked"),
            (_("Alternate name"), "name_list", "add_button_clicked"),
            (_("Attribute"), "attr_list", "add_button_clicked"),
            (_("Address"), "addr_list", "add_button_clicked"),
            (_("Website"), "web_list", "add_button_clicked"),
            (_("Association"), "person_ref_list", "add_button_clicked"),
        ):
            item = Gtk.MenuItem(label=label)
            item.connect(
                "activate", self.cb_add_detail, handle, tab, method, self.dbstate.db
            )
            menu.append(item)
        menu.show_all()
        menu_button.set_popup(menu)
        for button in (add, menu_button):
            if suggested:
                button.get_style_context().add_class("suggested-action")
            controls.pack_start(button, False, False, 0)
        controls.set_sensitive(bool(handle) and not self.dbstate.db.readonly)
        return controls

    def cb_add_detail(
        self,
        widget: Gtk.Widget,
        handle: PersonHandle | None,
        tab: str,
        method: str,
        expected_database: DbReadBase,
    ) -> None:
        """Re-read the captured person and let its native editor own the new detail."""
        database = self.dbstate.db
        message = self.detail_edit_blocker(expected_database)
        if message:
            WarningDialog(_("Person details"), message, parent=self.uistate.window)
            return
        person = read_record(database, "Person", handle)
        if person is None:
            WarningDialog(
                _("Person details"),
                _("This person is unavailable. Refresh the workspace."),
                parent=self.uistate.window,
            )
            return
        try:
            editor = EditPerson(self.dbstate, self.uistate, [], person)
            section = getattr(editor, tab)
            notebook = section.parent_notebook
            notebook.set_current_page(notebook.page_num(section))
            message = self.detail_edit_blocker(database)
            if message:
                WarningDialog(_("Person details"), message, parent=self.uistate.window)
                return
            getattr(section, method)(None)
        except WindowActiveError:
            WarningDialog(
                _("Person details"),
                _("Finish the open person editor before adding another detail."),
                parent=self.uistate.window,
            )

    def detail_edit_blocker(self, database: DbReadBase) -> str:
        """Explain why a captured person's native editing route is unavailable."""
        if (
            self.dbstate.db is not database
            or not self.dbstate.is_open()
            or not database.is_open()
        ):
            return _("The original family tree is no longer open.")
        if database.readonly:
            return _("This family tree is read-only.")
        if not self.uistate.viewmanager.hpane.get_sensitive():
            return _("Wait for the current operation to finish.")
        return ""

    def detail_links(
        self, database: DbReadBase, references: list[tuple[str, AnyHandle]]
    ) -> Gtk.Box:
        """Browse evidence in its originating tree, including read-only records."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for kind, handle in references:
            record = read_record(database, kind, handle)
            if record is None:
                box.pack_start(
                    self.text(
                        _("Linked %(kind)s unavailable: %(handle)s")
                        % {"kind": _(kind), "handle": handle}
                    ),
                    False,
                    False,
                    0,
                )
                continue
            try:
                title, _record = navigation_label(database, kind, record)
            except HandleError:
                title = ""
            if not title:
                # Tags and some add-on records have a name but no Gramps ID.
                for attr in ("get_gramps_id", "get_name"):
                    getter = getattr(record, attr, None)
                    if callable(getter):
                        try:
                            title = getter() or ""
                        except Exception:
                            title = ""
                    if title:
                        break
            button = Gtk.Button(label=title or _(kind))
            button.set_halign(Gtk.Align.START)
            button.get_accessible().set_name(
                _("Open %(kind)s: %(title)s")
                % {"kind": _(kind), "title": button.get_label()}
            )
            button.connect("clicked", self.cb_detail_link, database, kind, handle)
            box.pack_start(button, False, False, 0)
        if not references:
            box.pack_start(self.text(_("None recorded"), "dim-label"), False, False, 0)
        return box

    def cb_detail_link(
        self, button: Gtk.Button, database: DbReadBase, kind: str, handle: AnyHandle
    ) -> None:
        """Re-resolve an evidence target without changing trees or opening an editor."""
        if self.dbstate.db is not database or not open_record(
            self.uistate.viewmanager, kind, handle
        ):
            WarningDialog(
                _("Linked record"),
                _("This linked record is unavailable in the original tree."),
                parent=self.uistate.window,
            )

    def cb_edit_media_attachment(
        self, button: Gtk.Button, database: DbReadBase, target: PersonMediaAttachment
    ) -> None:
        """Open only the captured attachment in a fresh native Person Gallery."""
        message = self.detail_edit_blocker(database)
        person = (
            None if message else read_record(database, "Person", target.owner_handle)
        )
        if not message and (
            person is None
            or media_attachment_snapshot(person) != target.references
            or not 0 <= target.index < len(target.references)
            or read_record(database, "Media", person.get_media_list()[target.index].ref)
            is None
        ):
            message = _(
                "This attachment has changed or is unavailable. Refresh the workspace."
            )
        if message or person is None:
            WarningDialog(_("Media attachment"), message, parent=self.uistate.window)
            return
        try:
            editor = EditPerson(self.dbstate, self.uistate, [], person)
        except WindowActiveError:
            WarningDialog(
                _("Media attachment"),
                _("Finish the open person editor before editing this attachment."),
                parent=self.uistate.window,
            )
            return
        section = editor.gallery_tab
        notebook = section.parent_notebook
        notebook.set_current_page(notebook.page_num(section))
        references = section.get_data()
        if (
            self.detail_edit_blocker(database)
            or tuple(ref.serialize() for ref in references) != target.references
        ):
            WarningDialog(
                _("Media attachment"),
                _(
                    "The attachment list changed. Select the attachment in the open person editor."
                ),
                parent=self.uistate.window,
            )
            return
        reference = references[target.index]
        model = section.iconlist.get_model()
        paths = [row.path for row in model if row[2] is reference]
        if len(paths) == 1:
            section.iconlist.unselect_all()
            section.iconlist.select_path(paths[0])
            selected = section.get_selected()
            if (
                selected is reference
                and selected.serialize() == target.references[target.index]
            ):
                section.iconlist.scroll_to_path(paths[0], False, 0.0, 0.0)
                section.edit_button_clicked(None)
                return
        WarningDialog(
            _("Media attachment"),
            _("Select the attachment in the open person editor to continue."),
            parent=self.uistate.window,
        )

    def cb_edit_person_detail(
        self,
        button: Gtk.Button,
        database: DbReadBase,
        target: PersonDetailTarget,
        action: str = "edit",
    ) -> None:
        """Select the captured secondary object by native model identity before editing."""
        message = self.detail_edit_blocker(database)
        methods = {
            "edit": "edit_button_clicked",
            "promote": "name_button_clicked",
            "remove": "del_button_clicked",
            "up": "up_button_clicked",
            "down": "down_button_clicked",
        }
        if (
            action not in methods
            or (target.tab == "name_list" and target.index == 0 and action != "edit")
            or (action == "promote" and target.tab != "name_list")
        ):
            message = _("This detail action is unavailable.")
        person = (
            None if message else read_record(database, "Person", target.owner_handle)
        )
        if not message and (
            person is None
            or person_detail_snapshot(person, target.tab) != target.values
            or not 0 <= target.index < len(target.values)
        ):
            message = _(
                "This detail has changed or is unavailable. Refresh the workspace."
            )
        if message or person is None:
            WarningDialog(_("Person details"), message, parent=self.uistate.window)
            return
        try:
            editor = EditPerson(self.dbstate, self.uistate, [], person)
        except WindowActiveError:
            WarningDialog(
                _("Person details"),
                _("Finish the open person editor before editing this detail."),
                parent=self.uistate.window,
            )
            return
        section = getattr(editor, target.tab)
        notebook = section.parent_notebook
        notebook.set_current_page(notebook.page_num(section))
        if (
            self.detail_edit_blocker(database)
            or person_detail_snapshot(editor.obj, target.tab) != target.values
        ):
            WarningDialog(
                _("Person details"),
                _("The details changed. Select the detail in the open person editor."),
                parent=self.uistate.window,
            )
            return
        detail = person_detail_objects(editor.obj, target.tab)[target.index]
        group = NameModel.DEFINDEX if target.index == 0 else NameModel.ALTINDEX
        paths = []

        def cb_match(model: Any, path: Gtk.TreePath, iterator: Gtk.TreeIter) -> bool:
            """Match the actual object behind a row, independently of sorting."""
            payload = model.get_value(iterator, section._HANDLE_COL)
            if target.tab == "name_list":
                matches = payload[0] == group and payload[1] is detail
            else:
                matches = payload is detail
            if matches:
                paths.append(path.copy())
            return False

        section.tree.get_model().foreach(cb_match)
        if len(paths) == 1:
            section.tree.expand_to_path(paths[0])
            section.tree.get_selection().unselect_all()
            section.tree.get_selection().select_path(paths[0])
            selected = section.get_selected()
            if target.tab == "name_list":
                selected = selected[1] if selected and selected[0] == group else None
            if (
                selected is detail
                and selected.serialize() == target.values[target.index]
            ):
                section.tree.scroll_to_cell(paths[0])
                getattr(section, methods[action])(None)
                return
        WarningDialog(
            _("Person details"),
            _("Select the detail in the open person editor to continue."),
            parent=self.uistate.window,
        )

    def person_detail_button(
        self,
        title: str,
        database: DbReadBase,
        target: PersonDetailTarget,
        context: str,
        action: str = "edit",
        unavailable: bool = False,
    ) -> Gtk.Button:
        """Name repeated detail actions by their visible owner and stored position."""
        button = Gtk.Button(label=title)
        button.set_halign(Gtk.Align.START)
        button.set_sensitive(not database.readonly and not unavailable)
        button.get_accessible().set_name(
            _("%(action)s: %(context)s") % {"action": title, "context": context}
        )
        button.connect("clicked", self.cb_edit_person_detail, database, target, action)
        return button

    def person_detail_controls(
        self, database: DbReadBase, target: PersonDetailTarget, context: str
    ) -> Gtk.FlowBox:
        """Keep exact removal and stored-order actions beside their owned detail."""
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        actions = []
        first_index = 1 if target.tab == "name_list" else 0
        if target.tab == "name_list" and target.index == 0:
            return controls
        if target.tab == "name_list":
            actions.append((_("Set as preferred name"), "promote", False))
        actions.extend(
            (
                (_("Remove from person"), "remove", False),
                (_("Move earlier"), "up", target.index == first_index),
                (_("Move later"), "down", target.index == len(target.values) - 1),
            )
        )
        for title, action, unavailable in actions:
            controls.add(
                self.person_detail_button(
                    title, database, target, context, action, unavailable
                )
            )
        return controls

    def relationship_actions(self, person: Person) -> Gtk.MenuButton:
        """Choose the relationship and exact family before opening a native editor."""
        button = Gtk.MenuButton()
        caption = Gtk.Box(spacing=8)
        caption.pack_start(Gtk.Label(label=_("Add relationship")), False, False, 0)
        caption.pack_start(
            Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.MENU),
            False,
            False,
            0,
        )
        button.add(caption)
        menu = Gtk.Menu()
        choices: list[tuple[str, str, FamilyHandle | None]] = [
            (_("Add parent"), "parents", None),
            (_("Existing parents"), "existing-parents", None),
            (_("Partner"), "partner", None),
        ]
        families = [
            read_record(self.dbstate.db, "Family", handle)
            for handle in person.get_family_handle_list()
        ]
        families = [family for family in families if family]
        for label, operation in (
            (_("New child"), "child"),
            (_("Existing child"), "existing-child"),
        ):
            if families:
                choices.extend(
                    (
                        _("%(action)s in family %(id)s")
                        % {"action": label, "id": family.get_gramps_id()},
                        operation,
                        family.handle,
                    )
                    for family in families
                )
            else:
                choices.append((label, operation, None))
        choices.append((_("Association"), "association", None))
        for label, operation, family_handle in choices:
            item = Gtk.MenuItem(label=label)
            item.set_sensitive(not self.dbstate.db.readonly)
            item.connect(
                "activate",
                self.cb_add_relationship,
                person.handle,
                operation,
                family_handle,
                self.dbstate.db,
            )
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        all_families = Gtk.MenuItem(label=_("All families and relationships"))
        all_families.connect("activate", self.cb_family_section)
        menu.append(all_families)
        menu.show_all()
        button.set_popup(menu)
        return button

    def cb_add_relationship(
        self,
        widget: Gtk.Widget,
        handle: PersonHandle,
        operation: str,
        family_handle: FamilyHandle | None,
        expected_database: DbReadBase,
    ) -> None:
        """Review exact family context and retain the native relationship authoring flow."""
        if operation == "association":
            self.cb_add_detail(
                widget,
                handle,
                "person_ref_list",
                "add_button_clicked",
                expected_database,
            )
            return
        try:
            error = add_person_relationship(
                self.uistate.viewmanager,
                expected_database,
                handle,
                operation,
                family_handle,
            )
        except Exception as failure:
            LOG.exception("Could not open contextual family relationship")
            error = _("Could not open the relationship editor: %s") % (
                str(failure) or type(failure).__name__
            )
        if error:
            WarningDialog(_("Family relationship"), error, parent=self.uistate.window)

    def family_summary(self, person: Person) -> Gtk.Box:
        """Show close relatives in compact cards while retaining all family groups."""
        box = self.panel(_("Family (close relatives)"))
        columns = Gtk.FlowBox()
        columns.set_selection_mode(Gtk.SelectionMode.NONE)
        columns.set_min_children_per_line(1)
        columns.set_max_children_per_line(1)
        columns.set_row_spacing(12)
        columns.set_homogeneous(False)
        columns.set_column_spacing(12)
        for title, family_handles, relation in (
            (_("Parents"), person.get_parent_family_handle_list(), "parents"),
            (_("Partners"), person.get_family_handle_list(), "partners"),
            (_("Children"), person.get_family_handle_list(), "children"),
        ):
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            group_heading = self.text(title, "gramps-person-section")
            group.pack_start(group_heading, False, False, 0)
            cards = Gtk.FlowBox()
            cards.set_selection_mode(Gtk.SelectionMode.NONE)
            cards.set_min_children_per_line(1)
            cards.set_max_children_per_line(1)
            cards.set_column_spacing(6)
            cards.set_row_spacing(4)
            group.pack_start(cards, False, False, 0)
            seen = set()
            for family_handle in family_handles:
                family = read_record(self.dbstate.db, "Family", family_handle)
                if family is None:
                    continue
                relatives = (
                    [ref.ref for ref in family.get_child_ref_list()]
                    if relation == "children"
                    else [family.get_father_handle(), family.get_mother_handle()]
                )
                for handle in relatives:
                    if not handle or handle == person.handle or handle in seen:
                        continue
                    seen.add(handle)
                    relative = read_record(self.dbstate.db, "Person", handle)
                    if relative is None:
                        continue
                    card = Gtk.Button()
                    card.get_style_context().add_class("gramps-relative-card")
                    content = Gtk.Box(spacing=8)
                    content.pack_start(
                        person_avatar(relative, 36, self.dbstate.db), False, False, 0
                    )
                    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                    for value, style in (
                        (name_displayer.display(relative), ""),
                        (
                            person_lifespan(self.dbstate.db, relative, compact=True),
                            "dim-label",
                        ),
                    ):
                        label = self.text(value, style)
                        label.set_line_wrap(False)
                        label.set_width_chars(10)
                        label.set_max_width_chars(15)
                        label.set_ellipsize(Pango.EllipsizeMode.END)
                        text.pack_start(label, False, False, 0)
                    if relation == "partners":
                        union, details = family_union_text(self.dbstate.db, family)
                        if details:
                            caption = self.text(details.split("\n", 1)[0], "dim-label")
                            caption.set_tooltip_text("\n".join((union, details)))
                            text.pack_start(caption, False, False, 0)
                    content.pack_start(text, True, True, 0)
                    card.add(content)
                    card.set_tooltip_text(
                        name_displayer.display(relative)
                        + " · "
                        + person_lifespan(self.dbstate.db, relative)
                    )
                    card.connect("clicked", self.cb_person_link, handle)
                    cards.add(card)
            if not seen:
                group.pack_start(
                    self.text(_("None linked"), "dim-label"), False, False, 0
                )
            if relation == "children":
                group_heading.set_text(_("Children (%d)") % len(seen))
            columns.add(group)
            group.get_parent().get_style_context().add_class("gramps-relative-column")
        columns.connect("size-allocate", self.cb_family_columns_allocated)
        box.pack_start(columns, False, False, 0)
        details = self.relationship_actions(person)
        heading = box.get_children()[0]
        box.remove(heading)
        heading.destroy()
        heading = self.text(_("Close family"), "gramps-person-section")
        titlebar = Gtk.Box(spacing=10)
        titlebar.pack_start(heading, True, True, 0)
        tree = Gtk.Button(label=_("View tree"))
        tree.connect("clicked", self.cb_open_tree, person.handle, self.dbstate.db)
        titlebar.pack_end(tree, False, False, 0)
        box.pack_end(details, False, False, 0)
        box.pack_start(titlebar, False, False, 0)
        box.reorder_child(titlebar, 0)
        return box

    def cb_open_tree(
        self, button: Gtk.Button, handle: PersonHandle, database: DbReadBase
    ) -> None:
        """Move from the profile to its branch through the native navigation history."""
        if self.dbstate.db is database:
            open_record(
                self.uistate.viewmanager,
                "Person",
                handle,
                preferred_view="familyworkspaceview",
            )

    def cb_family_columns_allocated(
        self, columns: Gtk.FlowBox, _allocation: Any
    ) -> None:
        """Separate adjacent family columns without drawing lines on wrapped rows."""
        children = columns.get_children()
        if not children:
            return
        first_x = min(child.get_allocation().x for child in children)
        for child in children:
            context = child.get_style_context()
            if child.get_allocation().x > first_x:
                context.add_class("gramps-relative-separated")
            else:
                context.remove_class("gramps-relative-separated")

    def cb_family_section(self, button: Gtk.Widget) -> None:
        """Open all family references, roles and child relationships."""
        if self.notebook is not None:
            self.notebook.set_current_page(2)

    def facts(self, person: Person, events: list[TimelineEntry]) -> Gtk.Box:
        """Expose complete secondary details alongside the recorded event timeline."""
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.pack_start(self.names(person), False, False, 0)
        database = self.dbstate.db
        body.pack_start(
            record_tag_panel(
                person,
                lambda refs: self.detail_links(database, refs),
                self.uistate.viewmanager,
            ),
            False,
            False,
            0,
        )
        body.pack_start(self.personal_details(person), False, False, 0)
        body.pack_start(self.timeline(events, person.handle), False, False, 0)
        return body

    def detail_panel(
        self, person: Person, title: str, tab: str, add_title: str
    ) -> Gtk.Box:
        """Keep a contextual native creation action with its detail section."""
        box = self.panel(title)
        add = Gtk.Button(label=add_title)
        add.set_halign(Gtk.Align.START)
        add.set_sensitive(not self.dbstate.db.readonly)
        add.connect(
            "clicked",
            self.cb_add_detail,
            person.handle,
            tab,
            "add_button_clicked",
            self.dbstate.db,
        )
        box.pack_start(add, False, False, 0)
        return box

    def names(self, person: Person) -> Gtk.Box:
        """Show each stored name, surname component, preference and owned evidence."""
        database = self.dbstate.db
        box = self.detail_panel(
            person, _("Names and identity"), "name_list", _("Add alternate name")
        )
        snapshot = person_detail_snapshot(person, "name_list")
        links = lambda refs: self.detail_links(database, refs)
        formats = {
            item[0]: item[1]
            for item in name_displayer.get_name_format(
                also_default=True, only_active=False
            )
        }
        for index, name in enumerate(person_detail_objects(person, "name_list")):
            title = _("Primary name") if index == 0 else _("Alternate name %d") % index
            card = self.panel(title)
            card.pack_start(
                self.text(name_displayer.display_name(name)), False, False, 0
            )
            for label, value in (
                (_("Type"), str(name.get_type())),
                (_("Date"), date_displayer.display(name.get_date_object())),
                (_("Given name"), name.get_first_name()),
                (_("Call name"), name.get_call_name()),
                (_("Nickname"), name.get_nick_name()),
                (_("Family nickname"), name.get_family_nick_name()),
                (_("Title"), name.get_title()),
                (_("Suffix"), name.get_suffix()),
                (_("Group as"), name.get_group_as()),
                (
                    _("Sort format"),
                    formats.get(
                        name.get_sort_as(), _("Unknown format %s") % name.get_sort_as()
                    ),
                ),
                (
                    _("Display format"),
                    formats.get(
                        name.get_display_as(),
                        _("Unknown format %s") % name.get_display_as(),
                    ),
                ),
            ):
                card.pack_start(event_field(label, value), False, False, 0)
            if name.get_privacy():
                card.pack_start(self.text(_("Private name")), False, False, 0)
            for number, surname in enumerate(name.get_surname_list(), 1):
                part = self.panel(_("Surname component %d") % number)
                for label, value in (
                    (_("Prefix"), surname.get_prefix()),
                    (_("Surname"), surname.get_surname()),
                    (_("Origin"), str(surname.get_origintype())),
                    (_("Connector"), surname.get_connector()),
                    (
                        _("Primary surname"),
                        _("Yes") if surname.get_primary() else _("No"),
                    ),
                ):
                    part.pack_start(event_field(label, value), False, False, 0)
                card.pack_start(part, False, False, 0)
            card.pack_start(family_evidence(name, links), False, False, 0)
            card.pack_start(
                self.person_detail_button(
                    _("Edit this name"),
                    database,
                    PersonDetailTarget(person.handle, "name_list", index, snapshot),
                    title,
                ),
                False,
                False,
                0,
            )
            if index:
                card.pack_start(
                    self.person_detail_controls(
                        database,
                        PersonDetailTarget(person.handle, "name_list", index, snapshot),
                        title,
                    ),
                    False,
                    False,
                    0,
                )
            box.pack_start(card, False, False, 0)
        box.pack_start(
            self.editor_button(person, _("Edit person identity")), False, False, 0
        )
        box.pack_start(
            self.text(
                _(
                    "Name changes are saved with the Person editor. Global surname grouping retains its separate native confirmation."
                ),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        return box

    def personal_details(self, person: Person) -> Gtk.Box:
        """Keep literal detail fields, privacy and evidence under each precise owner."""
        database = self.dbstate.db
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        links = lambda refs: self.detail_links(database, refs)
        sections = [
            (_("Attributes"), "attr_list", _("Add attribute"), _("Attribute %d")),
            (_("Addresses"), "addr_list", _("Add address"), _("Address %d")),
            (
                _("Internet links"),
                "web_list",
                _("Add internet link"),
                _("Internet link %d"),
            ),
            (
                _("Associations"),
                "person_ref_list",
                _("Add association"),
                _("Association %d"),
            ),
        ]
        if person.get_lds_ord_list() or not config.get("interface.hide-lds"):
            sections.append(
                (
                    _("LDS ordinances"),
                    "lds_list",
                    _("Add LDS ordinance"),
                    _("LDS ordinance %d"),
                )
            )
        for title, tab, add_title, item_title in sections:
            box = self.detail_panel(person, title, tab, add_title)
            snapshot = person_detail_snapshot(person, tab)
            details = person_detail_objects(person, tab)
            for index, detail in enumerate(details):
                context = item_title % (index + 1)
                card = self.panel(context)
                if tab == "attr_list":
                    fields = [
                        (_("Type"), str(detail.get_type())),
                        (_("Value"), detail.get_value()),
                    ]
                elif tab == "addr_list":
                    fields = [
                        (_("Date"), date_displayer.display(detail.get_date_object())),
                        (_("Street"), detail.get_street()),
                        (_("Locality"), detail.get_locality()),
                        (_("City"), detail.get_city()),
                        (_("County"), detail.get_county()),
                        (_("State"), detail.get_state()),
                        (_("Postal code"), detail.get_postal_code()),
                        (_("Country"), detail.get_country()),
                        (_("Phone"), detail.get_phone()),
                    ]
                elif tab == "web_list":
                    fields = [
                        (_("Type"), str(detail.get_type())),
                        (_("Description"), detail.get_description()),
                        (_("Stored path"), detail.get_path()),
                    ]
                elif tab == "person_ref_list":
                    fields = [(_("Relationship"), detail.get_relation())]
                    card.pack_start(links([("Person", detail.ref)]), False, False, 0)
                else:
                    temple = detail.get_temple()
                    fields = [
                        (_("Type"), detail.type2str()),
                        (_("Date"), date_displayer.display(detail.get_date_object())),
                        (_("Status"), detail.status2str()),
                        (_("Temple"), TEMPLES.name(temple) if temple else ""),
                        (_("Temple code"), temple),
                    ]
                    references = []
                    if detail.get_place_handle():
                        references.append(("Place", detail.get_place_handle()))
                    if detail.get_family_handle():
                        references.append(("Family", detail.get_family_handle()))
                    card.pack_start(links(references), False, False, 0)
                for label, value in fields:
                    card.pack_start(event_field(label, value), False, False, 0)
                if detail.get_privacy():
                    card.pack_start(self.text(_("Private detail")), False, False, 0)
                if tab != "web_list":
                    card.pack_start(family_evidence(detail, links), False, False, 0)
                card.pack_start(
                    self.person_detail_button(
                        _("Edit this detail"),
                        database,
                        PersonDetailTarget(person.handle, tab, index, snapshot),
                        context,
                    ),
                    False,
                    False,
                    0,
                )
                card.pack_start(
                    self.person_detail_controls(
                        database,
                        PersonDetailTarget(person.handle, tab, index, snapshot),
                        context,
                    ),
                    False,
                    False,
                    0,
                )
                box.pack_start(card, False, False, 0)
            if not details:
                box.pack_start(
                    self.text(_("None recorded"), "dim-label"), False, False, 0
                )
            body.pack_start(box, False, False, 0)
        return body

    def provider_connections(self, person: Person) -> Gtk.Box:
        """Connect this person to real comparison and account controls."""
        box = self.panel(_("Online connections"))
        status, logged = familysearch_status()
        fsid = linked_familysearch_id(self.dbstate, person.handle)
        box.pack_start(self.text("FamilySearch · " + status), False, False, 0)
        box.pack_start(
            self.text(
                _("Linked profile: %s") % fsid
                if fsid
                else _("No FamilySearch profile is linked to this person.")
            ),
            False,
            False,
            0,
        )
        compare = Gtk.Button(label=_("Compare FamilySearch tree profile"))
        compare.set_sensitive(
            bool(
                logged
                and config.get("familysearch.enable")
                and not self.dbstate.db.readonly
            )
        )
        stale_status = comparison_status_label()
        compare.connect(
            "clicked",
            self.cb_compare_provider,
            person.handle,
            self.dbstate.db,
            fsid,
            stale_status,
        )
        box.pack_start(compare, False, False, 0)
        box.pack_start(stale_status, False, False, 0)
        box.pack_start(
            self.text(
                _(
                    "Tree-profile comparison and historical record hints are different. Historical hints require a supported provider connector."
                )
            ),
            False,
            False,
            0,
        )
        accounts = Gtk.Button(label=_("Manage integration accounts"))
        accounts.connect("clicked", self.cb_accounts)
        box.pack_start(accounts, False, False, 0)
        return box

    def cb_compare_provider(
        self,
        button: Gtk.Button,
        handle: PersonHandle,
        database: DbReadBase,
        expected_fsid: str,
        status_label: Gtk.Label,
    ) -> None:
        """Recheck the rendered tree, person and profile before comparison."""
        open_familysearch_comparison(
            self.dbstate,
            self.uistate,
            handle,
            expected_database=database,
            expected_fsid=expected_fsid,
            on_stale=lambda: show_stale_comparison(status_label),
        )

    def cb_accounts(self, button: Gtk.Button) -> None:
        """Open account management through the live registered view catalogue."""
        manager = self.uistate.viewmanager
        for category, views in enumerate(manager.get_views()):
            for index, (pdata, _viewclass) in enumerate(views):
                if pdata.id == "connectionsview":
                    manager.goto_page(category, index)
                    return

    def timeline(
        self,
        events: list[TimelineEntry],
        person_handle: PersonHandle | None = None,
    ) -> Gtk.Box:
        """Show recorded events, preserving their date wording and role."""
        box = self.panel(_("Life timeline"))
        box.set_spacing(0)
        box.get_style_context().add_class("gramps-timeline")
        title = box.get_children()[0]
        box.remove(title)
        titlebar = Gtk.Box(spacing=10)
        titlebar.pack_start(title, True, True, 0)
        add = self.fact_actions(person_handle, _("Add event"))
        titlebar.pack_end(add, False, False, 0)
        box.pack_start(titlebar, False, False, 0)
        if not events:
            box.pack_start(
                self.text(
                    _("No events are linked yet. Add events in the person editor.")
                ),
                False,
                False,
                0,
            )
        date_widths = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        for event_index, entry in enumerate(events):
            event, context = entry.event, entry.context
            row = Gtk.Box(spacing=22)
            row.get_style_context().add_class("gramps-person-row")
            row.get_style_context().add_class("gramps-timeline-row")
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            body.set_margin_top(8)
            body.set_margin_bottom(8)
            date_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            date_column.set_size_request(78, -1)
            date_column.set_valign(Gtk.Align.START)
            date_column.set_margin_top(8)
            date_column.set_margin_bottom(8)
            date_widths.add_widget(date_column)
            marker = Gtk.DrawingArea()
            marker.set_size_request(12, -1)
            marker.get_style_context().add_class("gramps-timeline-marker")
            marker.connect(
                "draw",
                self.cb_draw_timeline_marker,
                event_index == 0,
                event_index == len(events) - 1,
            )
            row.pack_start(date_column, False, False, 0)
            row.pack_start(marker, False, False, 0)
            row.pack_start(body, True, True, 0)
            if event is None:
                body.pack_start(
                    self.text(_("Linked event unavailable")), False, False, 0
                )
                if entry.participation is not None:
                    database = self.dbstate.db
                    body.pack_start(
                        participation_card(
                            entry.participation,
                            database,
                            partial(self.detail_links, database),
                            partial(
                                edit_participation, self.uistate.viewmanager, database
                            ),
                            database.readonly,
                            self.uistate.viewmanager,
                        ),
                        False,
                        False,
                        0,
                    )
            else:
                recorded_date = event.get_date_object()
                date = date_displayer.display(recorded_date) or _("Date unknown")
                date_label = self.text(date, "gramps-event-date")
                date_label.set_max_width_chars(14)
                date_column.pack_start(date_label, False, False, 0)
                heading = self.editor_button(event, str(event.get_type()))
                heading.get_style_context().add_class("gramps-timeline-title")
                heading_row = Gtk.Box(spacing=12)
                heading_row.pack_start(heading, False, False, 0)
                if recorded_date.is_regular():
                    precision = self.text(_("Exact"), "gramps-date-precision")
                    precision.set_tooltip_text(
                        _(
                            "The recorded date includes a day, month and year without a qualifier. This does not assess the evidence."
                        )
                    )
                    heading_row.pack_start(precision, False, False, 0)
                heading.set_tooltip_text(context)
                more = Gtk.MenuButton()
                more.set_image(workspace_icon("view-more-horizontal-symbolic", 18))
                more.set_always_show_image(True)
                more.set_tooltip_text(_("Event and participation: %s") % context)
                more.get_accessible().set_name(
                    _("Event and participation: %s") % context
                )
                more.get_style_context().add_class("gramps-timeline-title")
                popover = Gtk.Popover.new(more)
                choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                choices.set_border_width(10)
                context_label = self.text(context)
                context_label.set_selectable(False)
                choices.pack_start(context_label, False, False, 0)
                inspect = Gtk.Button(label=_("Open event record"))
                inspect.connect(
                    "clicked",
                    self.cb_inspect_event,
                    event.handle,
                    self.dbstate.db,
                    popover,
                )
                choices.pack_start(inspect, False, False, 0)
                shared = Gtk.Button(label=_("Edit shared event"))
                shared.set_sensitive(not self.dbstate.db.readonly)
                shared.connect(
                    "clicked",
                    self.cb_edit_shared_event,
                    event.handle,
                    self.dbstate.db,
                    popover,
                )
                choices.pack_start(shared, False, False, 0)
                if entry.participation is not None:
                    target = entry.participation
                    for label, action, unavailable in (
                        (_("Edit participation"), "edit", False),
                        (_("Remove participation from owner"), "remove", False),
                        (_("Move earlier in owner"), "up", target.index == 0),
                        (
                            _("Move later in owner"),
                            "down",
                            target.index == len(target.references) - 1,
                        ),
                    ):
                        participation = Gtk.Button(label=label)
                        participation.get_accessible().set_name(
                            _("%(action)s: %(kind)s %(owner)s, reference %(number)d")
                            % {
                                "action": label,
                                "kind": _(target.kind),
                                "owner": target.owner_handle,
                                "number": target.index + 1,
                            }
                        )
                        participation.set_sensitive(
                            not self.dbstate.db.readonly and not unavailable
                        )
                        participation.connect(
                            "clicked",
                            self.cb_edit_participation,
                            target,
                            self.dbstate.db,
                            popover,
                            action,
                        )
                        choices.pack_start(participation, False, False, 0)
                    choices.pack_start(
                        self.text(
                            _(
                                "Participation changes are saved in the owning person or family record. "
                                "Stored ordering does not change chronological timeline sorting."
                            ),
                            "dim-label",
                        ),
                        False,
                        False,
                        0,
                    )
                popover.add(choices)
                more.set_popover(popover)
                choices.show_all()
                heading_row.pack_end(more, False, False, 0)
                body.pack_start(heading_row, False, False, 0)
                place = place_displayer.display_event(self.dbstate.db, event)
                if place:
                    body.pack_start(self.text(place), False, False, 0)
                heading.get_accessible().set_description(date)
                if event.get_type().is_marriage() and person_handle:
                    person = read_record(self.dbstate.db, "Person", person_handle)
                    for family_handle in (
                        person.get_family_handle_list() if person else []
                    ):
                        family = read_record(self.dbstate.db, "Family", family_handle)
                        if family is None or not any(
                            ref.ref == event.handle
                            for ref in family.get_event_ref_list()
                        ):
                            continue
                        for handle in (
                            family.get_father_handle(),
                            family.get_mother_handle(),
                        ):
                            relative = read_record(self.dbstate.db, "Person", handle)
                            if relative is None or handle == person_handle:
                                continue
                            partner = Gtk.Button(
                                label=_("Partner: %s")
                                % name_displayer.display(relative)
                            )
                            partner.set_halign(Gtk.Align.START)
                            partner.get_style_context().add_class("gramps-person-link")
                            partner.connect("clicked", self.cb_person_link, handle)
                            body.pack_start(partner, False, False, 0)
                if event.get_description():
                    body.pack_start(self.text(event.get_description()), False, False, 0)
                citations = list(dict.fromkeys(event.get_citation_list()))
                citation_links = Gtk.Box(
                    orientation=Gtk.Orientation.VERTICAL, spacing=3
                )
                if citations:
                    citation_toggle = Gtk.Expander()
                    citation_toggle.set_label_widget(
                        self.text(
                            glocale.translation.ngettext(
                                "%d source citation",
                                "%d source citations",
                                len(citations),
                            )
                            % len(citations),
                            "gramps-caption",
                        )
                    )
                    citation_toggle.set_expanded(event_index == 0)
                    citation_toggle.add(citation_links)
                    body.pack_start(
                        citation_toggle,
                        False,
                        False,
                        0,
                    )
                for citation_handle in citations:
                    citation = read_record(self.dbstate.db, "Citation", citation_handle)
                    if citation:
                        source = read_record(
                            self.dbstate.db, "Source", citation.get_reference_handle()
                        )
                        label = " · ".join(
                            filter(
                                None,
                                (
                                    (
                                        source.get_title()
                                        if source
                                        else _("Source unavailable")
                                    ),
                                    citation.get_page(),
                                ),
                            )
                        )
                        evidence = self.editor_button(citation, label)
                        evidence.get_child().set_line_wrap(True)
                        evidence.get_child().set_max_width_chars(70)
                        evidence.get_style_context().add_class("gramps-evidence-link")
                        citation_links.pack_start(evidence, False, False, 0)
                if not citations:
                    body.pack_start(
                        self.text(_("No source citations"), "dim-label"),
                        False,
                        False,
                        0,
                    )
                if entry.participation is not None:
                    reference = entry.participation.reference
                    count = len(reference.get_citation_list())
                    reference_text = context
                    if reference.get_privacy():
                        reference_text += " · " + _("Private participation")
                    if count:
                        reference_text += (
                            " · "
                            + glocale.translation.ngettext(
                                "%d participation citation",
                                "%d participation citations",
                                count,
                            )
                            % count
                        )
                    # Primary roles remain in the action menu; other roles and
                    # reference evidence must be visible alongside the event.
                    if (
                        not reference.get_role().is_primary()
                        and not reference.get_role().is_family()
                        or count
                        or reference.get_privacy()
                    ):
                        body.pack_start(
                            self.text(reference_text, "gramps-caption"), False, False, 0
                        )
            if event is None:
                body.pack_start(self.text(context, "dim-label"), False, False, 0)
            box.pack_start(row, False, False, 0)
        return box

    def cb_edit_participation(
        self,
        button: Gtk.Button,
        target: EventParticipation,
        database: DbReadBase,
        popover: Gtk.Popover,
        action: str = "edit",
    ) -> None:
        """Open the captured owner reference through its managed native editor."""
        popover.popdown()
        message = edit_participation(self.uistate.viewmanager, database, target, action)
        if message:
            WarningDialog(_("Event participation"), message, parent=self.uistate.window)

    def cb_inspect_event(
        self,
        button: Gtk.Button,
        handle: AnyHandle,
        database: DbReadBase,
        popover: Gtk.Popover,
    ) -> None:
        """Show the captured event and its evidence in the native record inspector."""
        popover.popdown()
        if self.dbstate.db is database:
            open_record(self.uistate.viewmanager, "Event", handle)

    def cb_edit_shared_event(
        self,
        button: Gtk.Button,
        handle: AnyHandle,
        database: DbReadBase,
        popover: Gtk.Popover,
    ) -> None:
        """Close the timeline menu before opening the native shared-event editor."""
        popover.popdown()
        self.cb_edit_record(button, "Event", handle, database)

    def cb_draw_timeline_marker(
        self, marker: Gtk.DrawingArea, context: cairo.Context, first: bool, last: bool
    ) -> bool:
        """Join event rows with one aligned rail, ending at the first and last dot."""
        colour = marker.get_style_context().get_color(marker.get_state_flags())
        centre_x = marker.get_allocated_width() / 2
        centre_y = 8 + marker.create_pango_layout("M").get_pixel_size()[1] / 2
        context.set_source_rgba(colour.red, colour.green, colour.blue, 0.55)
        context.set_line_width(1)
        context.move_to(centre_x, centre_y if first else 0)
        context.line_to(centre_x, centre_y if last else marker.get_allocated_height())
        context.stroke()
        context.set_source_rgba(colour.red, colour.green, colour.blue, colour.alpha)
        context.arc(centre_x, centre_y, 4, 0, 2 * math.pi)
        context.fill()
        return False

    def connections(self, person: Person) -> Gtk.Box:
        """Keep whole family units and each relationship's evidence independently visible."""
        database = self.dbstate.db
        box = self.panel(_("Family connections"))
        box.pack_start(self.relationship_actions(person), False, False, 0)
        groups = [
            (_("Parents and siblings"), person.get_parent_family_handle_list()),
            (_("Partners and children"), person.get_family_handle_list()),
        ]
        if not any(handles for _title, handles in groups):
            box.pack_start(
                self.text(
                    _(
                        "No families are linked yet. Manage relationships in the person editor."
                    )
                ),
                False,
                False,
                0,
            )
        for title, handles in groups:
            for index, handle in enumerate(handles, 1):
                family = read_record(database, "Family", handle)
                row = self.panel(
                    _("%(group)s · Family %(position)d")
                    % {
                        "group": title,
                        "position": index,
                    }
                )
                if not family:
                    row.pack_start(
                        self.text(_("Linked family unavailable")), False, False, 0
                    )
                    row.pack_start(
                        event_field(_("Family handle"), handle), False, False, 0
                    )
                    box.pack_start(row, False, False, 0)
                    continue
                if (
                    title == groups[0][0]
                    and handle == person.get_main_parents_family_handle()
                ):
                    row.pack_start(
                        self.text(_("Main parents family"), "dim-label"),
                        False,
                        False,
                        0,
                    )
                row.pack_start(
                    event_field(_("Relationship"), str(family.get_relationship())),
                    False,
                    False,
                    0,
                )
                if family.get_privacy():
                    row.pack_start(self.text(_("Private family")), False, False, 0)
                row.pack_start(
                    self.detail_links(database, [("Family", handle)]), False, False, 0
                )
                row.pack_start(
                    self.editor_button(
                        family, _("Edit family %s") % family.get_gramps_id()
                    ),
                    False,
                    False,
                    0,
                )
                for label, parent in (
                    (_("Father slot"), family.get_father_handle()),
                    (_("Mother slot"), family.get_mother_handle()),
                ):
                    parents = self.panel(label)
                    parents.pack_start(
                        (
                            self.detail_links(database, [("Person", parent)])
                            if parent
                            else self.text(_("Not recorded"))
                        ),
                        False,
                        False,
                        0,
                    )
                    row.pack_start(parents, False, False, 0)
                links = lambda refs: self.detail_links(database, refs)
                row.pack_start(
                    family_children(
                        family,
                        links,
                        lambda target: edit_child(
                            self.uistate.viewmanager, database, target
                        ),
                        database.readonly,
                        self.uistate.viewmanager,
                    ),
                    False,
                    False,
                    0,
                )
                row.pack_start(family_evidence(family, links), False, False, 0)
                box.pack_start(row, False, False, 0)
        return box

    def person_link(
        self, box: Gtk.Box, handle: PersonHandle, label: str, active: PersonHandle
    ) -> None:
        """Navigate relatives through Gramps' shared person history."""
        person = read_record(self.dbstate.db, "Person", handle)
        if person:
            name = name_displayer.display(person)
            if handle == active:
                box.pack_start(
                    self.text(name, "gramps-person-section"), False, False, 0
                )
            else:
                button = Gtk.Button(label=name)
                button.set_halign(Gtk.Align.START)
                button.connect("clicked", self.cb_person_link, handle)
                box.pack_start(button, False, False, 0)
            box.pack_start(self.text(label, "dim-label"), False, False, 0)
        else:
            box.pack_start(self.text(_("Linked person unavailable")), False, False, 0)

    def evidence(
        self, person: Person, events: list[tuple[Event | None, str]]
    ) -> Gtk.Box:
        """Show citation provenance without guessing that uncited facts are proven."""
        database = self.dbstate.db
        box = self.panel(_("Sources and citations"))
        box.pack_start(
            direct_evidence_panel(
                person,
                lambda refs: self.detail_links(database, refs),
                self.uistate.viewmanager,
                "Citation",
            ),
            False,
            False,
            0,
        )
        box.pack_start(
            self.text(
                _(
                    "These actions attach a citation to the Person record. Name, detail and participation evidence is edited with its owning item. Shared citation changes affect every record that uses it."
                ),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        citations = workspace_citations(database, person, events)
        if not citations:
            box.pack_start(
                self.text(
                    _(
                        "No citations are attached to this person, their details, families or events."
                    )
                ),
                False,
                False,
                0,
            )
        for handle, contexts in citations.items():
            citation = read_record(database, "Citation", handle)
            if not citation:
                row = self.panel(_("Linked citation unavailable"))
                row.pack_start(
                    event_field(_("Citation handle"), handle), False, False, 0
                )
                row.pack_start(
                    self.text(_("Attached to: %s") % ", ".join(contexts)),
                    False,
                    False,
                    0,
                )
                box.pack_start(row, False, False, 0)
                continue
            source = read_record(database, "Source", citation.get_reference_handle())
            row = self.panel(source.get_title() if source else _("Source unavailable"))
            row.pack_start(
                self.text(_("Attached to: %s") % ", ".join(contexts)), False, False, 0
            )
            for label, value in (
                (_("Page"), citation.get_page()),
                (_("Date"), date_displayer.display(citation.get_date_object())),
                (_("Confidence"), confidence_text(citation)),
            ):
                row.pack_start(event_field(label, value), False, False, 0)
            if citation.get_privacy():
                row.pack_start(self.text(_("Private citation")), False, False, 0)
            row.pack_start(
                self.detail_links(database, [("Citation", handle)]), False, False, 0
            )
            row.pack_start(
                self.editor_button(citation, _("Edit shared citation")), False, False, 0
            )
            if source:
                row.pack_start(
                    self.detail_links(database, [("Source", source.handle)]),
                    False,
                    False,
                    0,
                )
            box.pack_start(row, False, False, 0)
        return box

    def attachment_actions(
        self, person: Person, tab: str, create_title: str, reuse_title: str
    ) -> Gtk.FlowBox:
        """Create or reuse a shared object through the original Person attachment tab."""
        box = Gtk.FlowBox()
        box.set_selection_mode(Gtk.SelectionMode.NONE)
        box.set_homogeneous(False)
        box.set_column_spacing(8)
        box.set_row_spacing(6)
        for title, method in (
            (create_title, "add_button_clicked"),
            (reuse_title, "share_button_clicked"),
        ):
            button = Gtk.Button(label=title)
            button.set_sensitive(not self.dbstate.db.readonly)
            button.connect(
                "clicked",
                self.cb_add_detail,
                person.handle,
                tab,
                method,
                self.dbstate.db,
            )
            box.add(button)
        return box

    def media(self, person: Person) -> Gtk.Box:
        """Keep each attachment's crop, privacy and evidence beside native actions."""
        database = self.dbstate.db
        box = self.panel(_("Media attached to this person"))
        box.pack_start(
            self.attachment_actions(
                person, "gallery_tab", _("New media"), _("Use existing media")
            ),
            False,
            False,
            0,
        )
        box.pack_start(
            self.text(
                _(
                    "Attachment changes are saved with the Person editor. "
                    "Changes to the shared Media record are saved separately in its editor."
                ),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        if not person.get_media_list():
            box.pack_start(
                self.text(
                    _(
                        "No media are linked yet. Create media or choose an existing record."
                    )
                ),
                False,
                False,
                0,
            )
        snapshot = media_attachment_snapshot(person)
        for index, ref in enumerate(person.get_media_list()):
            media = read_record(database, "Media", ref.ref)
            row = self.panel(_("Attachment %d") % (index + 1))
            if index == 0 and media and media.get_mime_type().startswith("image/"):
                row.pack_start(
                    self.text(_("Primary portrait"), "dim-label"), False, False, 0
                )
            if media:
                row.pack_start(
                    self.text(media.get_description() or media.get_gramps_id()),
                    False,
                    False,
                    0,
                )
                path = media_path_full(database, media.get_path())
                if os.path.isfile(path):
                    image = Gtk.Image.new_from_pixbuf(
                        get_thumbnail_image(
                            path, media.get_mime_type(), ref.get_rectangle()
                        )
                    )
                    image.set_halign(Gtk.Align.START)
                    row.pack_start(image, False, False, 0)
                else:
                    row.pack_start(
                        self.text(_("File unavailable at its linked location")),
                        False,
                        False,
                        0,
                    )
                row.pack_start(
                    event_field(_("Stored path"), media.get_path()), False, False, 0
                )
                if media.get_privacy():
                    row.pack_start(
                        self.text(_("Private shared media record")), False, False, 0
                    )
                row.pack_start(
                    self.detail_links(database, [("Media", media.handle)]),
                    False,
                    False,
                    0,
                )
            else:
                row.pack_start(
                    self.text(_("Linked media unavailable")), False, False, 0
                )
                if ref.ref:
                    row.pack_start(
                        event_field(_("Media handle"), ref.ref), False, False, 0
                    )
            rectangle = ref.get_rectangle()
            crop = (
                _("Whole image")
                if rectangle is None
                else _(
                    "Left %(left)s%%, top %(top)s%%, right %(right)s%%, bottom %(bottom)s%%"
                )
                % dict(zip(("left", "top", "right", "bottom"), rectangle))
            )
            row.pack_start(event_field(_("Image region"), crop), False, False, 0)
            if ref.get_privacy():
                row.pack_start(
                    self.text(_("Private media attachment")), False, False, 0
                )
            links = lambda refs: self.detail_links(database, refs)
            row.pack_start(family_evidence(ref, links), False, False, 0)
            row.pack_start(
                event_attributes(ref.get_attribute_list(), links), False, False, 0
            )
            actions = Gtk.FlowBox()
            actions.set_selection_mode(Gtk.SelectionMode.NONE)
            actions.set_column_spacing(8)
            actions.set_row_spacing(6)
            row.pack_start(
                media_attachment_controls(
                    self.uistate.viewmanager,
                    database,
                    MediaAttachmentTarget("Person", person.handle, index, snapshot),
                ),
                False,
                False,
                0,
            )
            if media:
                shared = self.editor_button(media, _("Edit shared media"))
                shared.get_accessible().set_name(
                    _("Edit shared media for attachment %d") % (index + 1)
                )
                actions.add(shared)
            row.pack_start(actions, False, False, 0)
            box.pack_start(row, False, False, 0)
        return box

    def notes(
        self, person: Person, events: list[tuple[Event | None, str]] | None = None
    ) -> Gtk.Box:
        """Keep formatted shared notes with every precise attachment context."""
        database = self.dbstate.db
        box = self.panel(_("Notes for this person, their details, families and events"))
        box.pack_start(
            direct_evidence_panel(
                person,
                lambda refs: self.detail_links(database, refs),
                self.uistate.viewmanager,
                "Note",
            ),
            False,
            False,
            0,
        )
        box.pack_start(
            self.text(
                _(
                    "These actions attach a note to the Person record. A shared note is saved separately; editing it changes the note for all its owners."
                ),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        if events is None:
            events = workspace_events(database, person)
        handles = workspace_evidence_contexts(database, person, events, "Note")
        if not handles:
            box.pack_start(
                self.text(
                    _(
                        "No notes are linked yet. Create a note or choose an existing record."
                    )
                ),
                False,
                False,
                0,
            )
        for handle, contexts in handles.items():
            note = read_record(database, "Note", handle)
            if not note:
                row = self.panel(_("Linked note unavailable"))
                row.pack_start(event_field(_("Note handle"), handle), False, False, 0)
                row.pack_start(
                    self.text(_("Attached to: %s") % ", ".join(contexts)),
                    False,
                    False,
                    0,
                )
                box.pack_start(row, False, False, 0)
                continue
            row = self.panel("%s · %s" % (note.get_gramps_id(), note.get_type()))
            row.pack_start(
                self.text(_("Attached to: %s") % ", ".join(contexts)), False, False, 0
            )
            if note.get_privacy():
                row.pack_start(self.text(_("Private note")), False, False, 0)
            preview = note_preview(note)
            preview.get_accessible().set_name(
                _("Formatted note preview: %s") % note.get_gramps_id()
            )
            row.pack_start(preview, False, False, 0)
            row.pack_start(
                self.detail_links(database, [("Note", handle)]), False, False, 0
            )
            row.pack_start(
                self.editor_button(note, _("Edit shared note")), False, False, 0
            )
            box.pack_start(row, False, False, 0)
        return box

    def cb_person_link(self, button: Gtk.Button, handle: PersonHandle) -> None:
        """Activate a relative without creating a separate navigation history."""
        self.change_active(handle)

    def cb_edit_record(
        self,
        button: Gtk.Button,
        kind: str,
        handle: AnyHandle,
        expected_database: DbReadBase | None = None,
    ) -> None:
        """Re-read before opening an editor so stale buttons cannot edit old data."""
        if (
            not self.dbstate.is_open()
            or self.dbstate.db.readonly
            or expected_database is not None
            and self.dbstate.db is not expected_database
        ):
            return
        record = read_record(self.dbstate.db, kind, handle)
        if record:
            try:
                EDITORS[kind](self.dbstate, self.uistate, [], record)
            except WindowActiveError:
                pass

    def cb_choose_person(self, *args: Any) -> None:
        """Open the existing person selector with its full filter capabilities."""
        if self.dbstate.is_open():
            selector = SelectorFactory("Person")
            person = selector(self.dbstate, self.uistate, []).run()
            if person and not isinstance(person, list):
                self.change_active(person.handle)

    def cb_add_person(self, *args: Any) -> None:
        """Create a person through the existing transactional editor."""
        if self.dbstate.is_open() and not self.dbstate.db.readonly:
            person = Person()
            person.get_primary_name().add_surname(Surname())
            person.get_primary_name().set_primary_surname(0)
            try:
                EditPerson(
                    self.dbstate,
                    self.uistate,
                    [],
                    person,
                    callback=self.cb_person_added,
                )
            except WindowActiveError:
                pass

    def cb_person_added(self, person: Person) -> None:
        """Select a newly saved person."""
        self.change_active(person.handle)

    additional_ui = [
        """
        <placeholder id="CommonGo">
          <section>
            <item><attribute name="action">win.Back</attribute>
              <attribute name="label" translatable="yes">_Back</attribute></item>
            <item><attribute name="action">win.Forward</attribute>
              <attribute name="label" translatable="yes">_Forward</attribute></item>
            <item><attribute name="action">win.HomePerson</attribute>
              <attribute name="label" translatable="yes">_Home</attribute></item>
          </section>
        </placeholder>
        """,
        """
        <section id="AddEditBook">
          <item><attribute name="action">win.AddBook</attribute>
            <attribute name="label" translatable="yes">_Add Bookmark</attribute></item>
          <item><attribute name="action">win.EditBook</attribute>
            <attribute name="label" translatable="yes">Edit Bookmarks</attribute></item>
        </section>
        """,
    ]
