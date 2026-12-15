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
"""Keep shared event facts and each owner's participation independently visible."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass
import logging
from time import monotonic
from functools import partial
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import Attribute, Date, Event, EventRef, Family, Person
from gramps.gen.lib.dnaattr import DNAAttribute
from gramps.gen.types import AnyHandle, EventHandle, FamilyHandle, PersonHandle
from gramps.gen.utils.db import navigation_label
from gramps.gui.editors import EditFamily, EditPerson
from gramps.gui.editors.displaytabs.eventrefmodel import EventRefModel
from gramps.gui.evidenceinspector import action_button, direct_evidence_panel
from gramps.gui.recordattributes import record_attribute_panel
from gramps.gui.recordtags import record_tag_panel
from gramps.gui.mediaattachments import attachment_edit_error, media_attachment_panel
from gramps.gui.selectors import SelectorFactory

_ = glocale.translation.gettext
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# EventParticipation
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class EventParticipation:
    """Identify a reference within its owner without inventing a persistent handle."""

    kind: str
    owner_handle: PersonHandle | FamilyHandle
    index: int
    reference: EventRef
    references: tuple[Any, ...] = ()

    @classmethod
    def capture(
        cls,
        owner: Person | Family,
        index: int,
        references: tuple[Any, ...] | None = None,
    ) -> "EventParticipation":
        """Snapshot reference evidence independently of mutable record lists."""
        return cls(
            "Person" if isinstance(owner, Person) else "Family",
            owner.handle,
            index,
            EventRef().unserialize(
                deepcopy(owner.get_event_ref_list()[index].serialize())
            ),
            (
                references
                if references is not None
                else tuple(
                    deepcopy(ref.serialize()) for ref in owner.get_event_ref_list()
                )
            ),
        )


def event_participations(
    database: DbReadBase, handle: EventHandle
) -> list[EventParticipation] | None:
    """Enumerate every matching reference once per owner, including repeated roles."""
    result = []
    try:
        owners = dict.fromkeys(
            database.find_backlink_handles(handle, ["Person", "Family"])
        )
    except NotImplementedError:
        return None
    for kind, owner_handle in owners:
        if kind not in ("Person", "Family"):
            continue
        try:
            owner = database.method("get_%s_from_handle", kind)(owner_handle)
        except HandleError:
            continue
        if owner is not None:
            snapshots = tuple(
                deepcopy(ref.serialize()) for ref in owner.get_event_ref_list()
            )
            for index, reference in enumerate(owner.get_event_ref_list()):
                if reference.ref == handle:
                    result.append(EventParticipation.capture(owner, index, snapshots))
    return result


@dataclass(frozen=True)
class EventParticipationScanItem:
    """Report one visible reference, failure, unsupported source or scan checkpoint."""

    target: EventParticipation | None = None
    error: Exception | None = None
    unsupported: bool = False
    checkpoint: bool = False


def iter_event_participation_items(
    database: DbReadBase, handle: EventHandle
) -> Iterator[EventParticipationScanItem]:
    """Yield visible references and failures without materializing all backlinks."""
    try:
        owners = iter(database.find_backlink_handles(handle, ["Person", "Family"]))
    except NotImplementedError:
        yield EventParticipationScanItem(unsupported=True)
        return
    seen: set[tuple[str, AnyHandle]] = set()
    while True:
        try:
            kind, owner_handle = next(owners)
        except StopIteration:
            return
        except NotImplementedError:
            yield EventParticipationScanItem(unsupported=True)
            return
        if kind not in ("Person", "Family"):
            continue
        key = (kind, owner_handle)
        if key in seen:
            continue
        seen.add(key)
        try:
            owner = database.method("get_%s_from_handle", kind)(owner_handle)
        except HandleError:
            continue
        except Exception as error:
            yield EventParticipationScanItem(error=error)
            continue
        if owner is None:
            continue
        try:
            references = owner.get_event_ref_list()
        except Exception as error:
            yield EventParticipationScanItem(error=error)
            continue
        snapshots = []
        snapshot_complete = True
        for index, reference in enumerate(references):
            try:
                snapshots.append(deepcopy(reference.serialize()))
            except Exception as error:
                snapshot_complete = False
                yield EventParticipationScanItem(error=error)
            if (index + 1) % 64 == 0:
                yield EventParticipationScanItem(checkpoint=True)
        ordered_snapshot = tuple(snapshots) if snapshot_complete else ()
        for index, reference in enumerate(references):
            try:
                if reference.ref == handle:
                    yield EventParticipationScanItem(
                        target=EventParticipation.capture(
                            owner, index, ordered_snapshot
                        )
                    )
            except Exception as error:
                yield EventParticipationScanItem(error=error)
            if (index + 1) % 64 == 0:
                yield EventParticipationScanItem(checkpoint=True)


def resolve_participation(
    database: DbReadBase, target: EventParticipation, require_event: bool = True
) -> Person | Family | None:
    """Reject deleted, reordered, changed or ambiguous references before editing."""
    if not database.is_open() or target.kind not in ("Person", "Family"):
        return None
    try:
        owner = database.method("get_%s_from_handle", target.kind)(target.owner_handle)
        event = (
            database.get_event_from_handle(target.reference.require_reference_handle())
            if require_event
            else None
        )
    except HandleError:
        return None
    if owner is None or (require_event and event is None):
        return None
    refs = owner.get_event_ref_list()
    snapshot = target.reference.serialize()
    if (
        not 0 <= target.index < len(refs)
        or refs[target.index].serialize() != snapshot
        or (
            tuple(ref.serialize() for ref in refs) != target.references
            if target.references
            else sum(ref.serialize() == snapshot for ref in refs) != 1
        )
    ):
        return None
    return owner


def edit_participation(
    manager: Any, database: DbReadBase, target: EventParticipation, action: str = "edit"
) -> str:
    """Dispatch through a fresh native owner editor and its event-reference tab."""
    if manager.dbstate.db is not database or not database.is_open():
        return _("The original family tree is no longer open.")
    if database.readonly:
        return _("This family tree is read-only.")
    if not manager.hpane.get_sensitive():
        return _("Wait for the current operation to finish.")
    methods = {
        "edit": "edit_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    if action not in methods:
        return _("This participation action is unavailable.")
    owner = resolve_participation(database, target, require_event=action == "edit")
    if owner is None:
        return _(
            "This participation has changed or is unavailable. Refresh the record."
        )
    try:
        editor: EditPerson | EditFamily
        if isinstance(owner, Person) and target.kind == "Person":
            editor = EditPerson(manager.dbstate, manager.uistate, [], owner)
        elif isinstance(owner, Family) and target.kind == "Family":
            editor = EditFamily(manager.dbstate, manager.uistate, [], owner)
        else:
            return _(
                "This participation has changed or is unavailable. Refresh the record."
            )
    except WindowActiveError:
        return _("Finish the open record editor before editing this participation.")
    section = editor.event_list
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    references = editor.obj.get_event_ref_list()
    if (
        not 0 <= target.index < len(references)
        or references[target.index].serialize() != target.reference.serialize()
        or (
            target.references
            and tuple(ref.serialize() for ref in references) != target.references
        )
    ):
        return _("The participation list changed. Select it in the open record editor.")
    captured_reference = references[target.index]
    model = section.tree.get_model()
    paths = []

    def cb_match(model: Any, path: Gtk.TreePath, iterator: Gtk.TreeIter) -> bool:
        """Select by native row payload, never by its sorted visual position."""
        group, reference = model.get_value(iterator, EventRefModel.COL_EVENTREF[0])
        if group == 0 and reference is not None and reference is captured_reference:
            paths.append(path.copy())
        return False

    model.foreach(cb_match)
    if len(paths) == 1:
        section.tree.expand_to_path(paths[0])
        section.tree.get_selection().select_path(paths[0])
        selected = section.get_selected()
        if (
            selected
            and selected[0] == 0
            and selected[1] is not None
            and selected[1] is captured_reference
            and selected[1].serialize() == target.reference.serialize()
        ):
            section.tree.scroll_to_cell(paths[0])
            getattr(section, methods[action])(None)
            return ""
    return _("Select the participation in the open record editor to continue.")


def add_owner_event(
    manager: Any,
    database: DbReadBase,
    kind: str,
    handle: PersonHandle | FamilyHandle,
    reuse: bool,
) -> str:
    """Create or reuse an Event through its owning native participation tab."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if kind not in ("Person", "Family"):
        return _("Events can be attached to a Person or Family record.")
    try:
        owner = database.method("get_%s_from_handle", kind)(handle)
    except HandleError:
        owner = None
    if owner is None:
        return _("The event owner is unavailable. Refresh the record.")
    try:
        factory = EditPerson if kind == "Person" else EditFamily
        editor = factory(manager.dbstate, manager.uistate, [], owner)
    except WindowActiveError:
        return _("Finish the open owner editor before adding an event.")
    section = editor.event_list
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


def add_event_participant(
    manager: Any,
    database: DbReadBase,
    event_handle: EventHandle,
    event_snapshot: Any,
    kind: str,
) -> str:
    """Attach the inspected Event through a chosen owner's native reference editor."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if kind not in ("Person", "Family"):
        return _("Choose a Person or Family participant.")
    try:
        event = database.get_event_from_handle(event_handle)
    except HandleError:
        event = None
    if event is None or event.serialize() != event_snapshot:
        return _("This event changed or is unavailable. Refresh the record.")
    selected = SelectorFactory(kind)(manager.dbstate, manager.uistate).run()
    if not selected or isinstance(selected, list):
        return ""
    owner_snapshot = deepcopy(selected.serialize())
    error = attachment_edit_error(manager, database)
    if error:
        return error
    try:
        event = database.get_event_from_handle(event_handle)
        owner = database.method("get_%s_from_handle", kind)(selected.handle)
    except HandleError:
        event, owner = None, None
    if event is None or event.serialize() != event_snapshot:
        return _("This event changed during selection. Refresh the record.")
    if owner is None or owner.serialize() != owner_snapshot:
        return _("The selected participant changed or is unavailable. Select it again.")
    references = tuple(deepcopy(ref.serialize()) for ref in owner.get_event_ref_list())
    try:
        factory = EditPerson if kind == "Person" else EditFamily
        editor = factory(manager.dbstate, manager.uistate, [], owner)
    except WindowActiveError:
        return _("Finish the open participant editor before adding its participation.")
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if tuple(ref.serialize() for ref in editor.obj.get_event_ref_list()) != references:
        return _(
            "The participant's event list changed. Continue in the open owner editor."
        )
    section = editor.event_list
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    reference = EventRef()
    reference.set_role(section.default_role())
    try:
        section.get_ref_editor()(
            manager.dbstate,
            manager.uistate,
            editor.track,
            event,
            reference,
            section.capture_event_added(),
        )
    except WindowActiveError:
        return _(
            "Finish the open Event or participation editor before attaching this event."
        )
    return ""


def participation_action_name(database: DbReadBase, target: EventParticipation) -> str:
    """Name the action with its visible owner, literal role and true position."""
    owner = None
    try:
        owner = database.method("get_%s_from_handle", target.kind)(target.owner_handle)
    except (HandleError, NotImplementedError):
        pass
    if owner is None:
        owner_name = _("Unavailable %s owner") % target.kind
    else:
        label, _record = navigation_label(database, target.kind, owner)
        owner_name = label or owner.get_gramps_id() or target.kind
    return _("Edit participation: %(owner)s, %(role)s, reference %(position)d") % {
        "owner": owner_name,
        "role": str(target.reference.get_role()),
        "position": target.index + 1,
    }


def event_label(text: str, heading: bool = False, selectable: bool = True) -> Gtk.Label:
    """Wrap recorded text literally, including custom roles and long descriptions."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(30)
    label.set_selectable(selectable)
    label.set_can_focus(selectable)
    if heading:
        label.get_style_context().add_class("gramps-person-section")
    return label


def event_field(
    title: str, value: str | None, title_selectable: bool = False
) -> Gtk.Box:
    """Keep each field labelled and readable at narrow inspector widths."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    label = event_label(title, selectable=title_selectable)
    label.get_style_context().add_class("dim-label")
    box.pack_start(label, False, False, 0)
    box.pack_start(event_label(value or _("Not recorded")), False, False, 0)
    return box


def event_evidence(
    record: Event | EventRef | Attribute | DNAAttribute, links: Links
) -> Gtk.Box:
    """Keep direct citations and notes under the specific evidence owner."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    for title, kind, handles in (
        (_("Citations"), "Citation", record.get_citation_list()),
        (_("Notes"), "Note", record.get_note_list()),
    ):
        box.pack_start(event_label(title, True, False), False, False, 0)
        box.pack_start(links([(kind, handle) for handle in handles]), False, False, 0)
    return box


def event_attributes(attributes: list[Attribute], links: Links) -> Gtk.Box:
    """Present every attribute with its own privacy, citations and notes."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for attribute in attributes:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("gramps-person-card")
        card.pack_start(
            event_field(
                str(attribute.get_type()), attribute.get_value(), title_selectable=True
            ),
            False,
            False,
            0,
        )
        if attribute.get_privacy():
            card.pack_start(event_label(_("Private attribute")), False, False, 0)
        card.pack_start(event_evidence(attribute, links), False, False, 0)
        box.pack_start(card, False, False, 0)
    if not attributes:
        box.pack_start(event_label(_("No attributes recorded")), False, False, 0)
    return box


def participation_card(
    target: EventParticipation,
    database: DbReadBase,
    links: Links,
    edit: Callable[[EventParticipation], str],
    readonly: bool,
    manager: Any | None = None,
) -> Gtk.Box:
    """Separate this owner's role and evidence from the shared event's facts."""
    reference = target.reference
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.get_style_context().add_class("gramps-person-card")
    box.pack_start(links([(target.kind, target.owner_handle)]), False, False, 0)
    box.pack_start(event_field(_("Role"), str(reference.get_role())), False, False, 0)
    if reference.get_privacy():
        box.pack_start(event_label(_("Private participation")), False, False, 0)
    button = Gtk.Button(label=_("Edit participation"))
    button.get_accessible().set_name(participation_action_name(database, target))
    button.set_sensitive(not readonly)
    button.set_tooltip_text(_("Open the owning record and its participation editor"))
    status = event_label("")
    status.set_no_show_all(True)

    def cb_edit(button: Gtk.Button) -> None:
        """Report a changed target without silently choosing another reference."""
        message = edit(target)
        status.set_text(message)
        status.set_visible(bool(message))

    button.connect("clicked", cb_edit)
    box.pack_start(button, False, False, 0)
    box.pack_start(status, False, False, 0)
    if manager is not None:
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        for label, action, unavailable in (
            (_("Remove from owner"), "remove", False),
            (_("Move earlier"), "up", target.index == 0),
            (_("Move later"), "down", target.index == len(target.references) - 1),
        ):
            control = action_button(
                label,
                partial(edit_participation, manager, database, target, action),
                readonly or unavailable,
            )
            control.get_children()[0].get_accessible().set_name(
                _("%(action)s · %(participation)s")
                % {
                    "action": label,
                    "participation": participation_action_name(database, target),
                }
            )
            controls.add(control)
        box.pack_start(controls, False, False, 0)
    evidence = Gtk.Expander(label=_("Participation evidence"))
    evidence.add(event_evidence(reference, links))
    box.pack_start(evidence, False, False, 0)
    attributes = Gtk.Expander(
        label=_("Participation attributes (%d)") % len(reference.get_attribute_list())
    )
    attributes.add(event_attributes(reference.get_attribute_list(), links))
    box.pack_start(attributes, False, False, 0)
    return box


class EventParticipantsPanel(Gtk.Box):
    """Load each visible participation incrementally without blocking other tabs."""

    def __init__(
        self,
        record: Event,
        database: DbReadBase,
        links: Links,
        edit: Callable[[EventParticipation], str],
        readonly: bool,
        is_current: Callable[[], bool],
        deferred: bool,
        manager: Any | None = None,
    ) -> None:
        """Create the panel and optionally defer scanning to GTK idle batches."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.database = database
        self.manager = manager
        self.event_handle = record.handle
        self.links = links
        self.edit = edit
        self.readonly = readonly
        self.is_current = is_current
        self.deferred = deferred
        self.idle = 0
        self.scan: Iterator[EventParticipationScanItem] | None = None
        self.targets = 0
        self.failure_count = 0
        self.failures: list[str] = []
        self.unsupported = False
        self.status = event_label(_("Loading participants…"))
        self.diagnostics = event_label("")
        self.cards = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.retry = Gtk.Button(label=_("Retry participants"))
        self.retry.set_sensitive(False)
        self.retry.connect("clicked", self.cb_retry)
        self.pack_start(self.status, False, False, 0)
        self.pack_start(self.diagnostics, False, False, 0)
        self.pack_start(self.cards, False, False, 0)
        self.pack_start(self.retry, False, False, 0)
        self.connect("destroy", self.cb_destroy)
        self.start_scan(schedule=deferred)

    def _context_is_current(self) -> bool:
        """Reject work when the inspector no longer displays this event/tree."""
        try:
            return (
                self.database.is_open()
                and self.is_current()
                and self.database.get_event_from_handle(self.event_handle) is not None
            )
        except Exception:
            return False

    def _clear_cards(self) -> None:
        """Remove prior result rows before one explicit retry."""
        for child in self.cards.get_children():
            self.cards.remove(child)
            child.destroy()

    def start_scan(self, schedule: bool = True) -> None:
        """Reset only this panel and begin a fresh scan against its captured event."""
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        self.scan = None
        self._clear_cards()
        self.targets = 0
        self.failure_count = 0
        self.failures = []
        self.unsupported = False
        self.diagnostics.set_text("")
        self.retry.set_sensitive(False)
        if not self._context_is_current():
            self.status.set_text(
                _("This event changed or is no longer available. Refresh the record.")
            )
            return
        self.status.set_text(_("Loading participants…"))
        self.scan = iter_event_participation_items(self.database, self.event_handle)
        if schedule:
            self.idle = GLib.idle_add(self.cb_scan)
        else:
            while self.cb_scan():
                pass

    def _record_failure(self, error: Exception) -> None:
        """Keep bounded literal errors without exposing hidden owner identities."""
        self.failure_count += 1
        if len(self.failures) >= 4:
            return
        try:
            detail = str(error)
        except Exception:
            detail = _("No error detail is available.")
        self.failures.append(f"{type(error).__name__}: {detail}")

    def _finish(self, iterator_error: Exception | None = None) -> None:
        """Distinguish incomplete, unsupported and confirmed no-visible results."""
        self.idle = 0
        self.scan = None
        if iterator_error is not None:
            self._record_failure(iterator_error)
        if not self._context_is_current():
            self._clear_cards()
            self.status.set_text(
                _("This event changed or is no longer available. Refresh the record.")
            )
            self.diagnostics.set_text("")
            self.retry.set_sensitive(False)
        elif self.unsupported:
            self.status.set_text(
                _("Participants are unavailable for this database view.")
            )
        elif self.failure_count:
            self.status.set_text(
                _(
                    "Results are incomplete. Readable participations remain available; retry to check again."
                )
            )
            details = "\n".join(self.failures)
            omitted = self.failure_count - len(self.failures)
            if omitted:
                details += "\n" + (_("Additional read failures: %d") % omitted)
            self.diagnostics.set_text(details)
            self.retry.set_sensitive(True)
        elif self.targets == 0:
            self.status.set_text(
                _("No participants are visible in this database view.")
            )
        else:
            self.status.set_text("")
        self.cards.show_all()
        self.show_all()

    def cb_scan(self) -> bool:
        """Build cards in bounded batches, yielding within large owner records."""
        if self.scan is None:
            self.idle = 0
            return False
        if not self._context_is_current():
            self._finish()
            return False
        deadline = monotonic() + 0.008
        steps = 0
        while steps < 64 and monotonic() < deadline:
            try:
                item = next(self.scan)
            except StopIteration:
                self._finish()
                return False
            except Exception as error:
                self._finish(error)
                return False
            steps += 1
            if item.unsupported:
                self.unsupported = True
                self._finish()
                return False
            if item.error is not None:
                self._record_failure(item.error)
                continue
            if item.target is None:
                continue
            try:
                card = participation_card(
                    item.target,
                    self.database,
                    self.links,
                    self.edit,
                    self.readonly,
                    self.manager,
                )
            except Exception as error:
                self._record_failure(error)
                continue
            self.cards.pack_start(card, False, False, 0)
            card.show_all()
            self.targets += 1
        return True

    def cb_retry(self, button: Gtk.Button) -> None:
        """Retry participant discovery without rebuilding other event tabs."""
        self.start_scan()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Cancel pending iterator work when its inspector page is replaced."""
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        self.scan = None


def event_pages(
    record: Event,
    database: DbReadBase,
    links: Links,
    edit: Callable[[EventParticipation], str],
    open_place: Callable[[AnyHandle, Date], None] | None = None,
    defer_participants: bool = False,
    is_current: Callable[[], bool] | None = None,
    manager: Any | None = None,
) -> list[tuple[str, Gtk.Widget]]:
    """Show event facts, all participations and separately owned evidence."""
    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for title, value in (
        (_("Record ID"), record.get_gramps_id()),
        (_("Type"), str(record.get_type())),
        (_("Description"), record.get_description()),
        (_("Date"), date_displayer.display(record.get_date_object())),
        (_("Place at the event date"), place_displayer.display_event(database, record)),
    ):
        details.pack_start(event_field(title, value), False, False, 0)
    place_handle = record.get_place_handle()
    if place_handle:
        details.pack_start(links([("Place", place_handle)]), False, False, 0)
        event_date = deepcopy(record.get_date_object())
        if open_place is not None and not event_date.is_empty():
            open_place_button = Gtk.Button(label=_("Open place using event date"))
            open_place_button.set_tooltip_text(
                _(
                    "Use this event's saved date only to find matching historical "
                    "place names. This does not change the place record."
                )
            )
            open_place_button.set_halign(Gtk.Align.START)
            open_place_button.connect(
                "clicked",
                lambda _button: open_place(place_handle, deepcopy(event_date)),
            )
            details.pack_start(open_place_button, False, False, 0)
    details.pack_start(
        event_label(
            _(
                "These facts belong to the shared event. "
                "Each participation keeps its own role and evidence."
            )
        ),
        False,
        False,
        0,
    )
    participants = EventParticipantsPanel(
        record,
        database,
        links,
        edit,
        getattr(database, "readonly", True),
        is_current or database.is_open,
        deferred=defer_participants,
        manager=manager,
    )
    participant_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    if manager is not None:
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        snapshot = deepcopy(record.serialize())
        for kind, label in (
            ("Person", _("Add Person participation")),
            ("Family", _("Add Family participation")),
        ):
            controls.add(
                action_button(
                    label,
                    partial(
                        add_event_participant,
                        manager,
                        database,
                        record.handle,
                        snapshot,
                        kind,
                    ),
                    database.readonly,
                )
            )
        participant_page.pack_start(controls, False, False, 0)
        participant_page.pack_start(
            event_label(
                _(
                    "Choose an existing owner, then review its participation role, privacy and evidence. "
                    "Repeated participations remain separate. Save the Person or Family to keep the reference; "
                    "shared Event changes saved in the reference editor remain saved if the owner edit is cancelled."
                )
            ),
            False,
            False,
            0,
        )
    participant_page.pack_start(participants, False, False, 0)
    evidence = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    evidence.pack_start(
        event_label(_("Evidence attached to the shared event"), True, False),
        False,
        False,
        0,
    )
    evidence.pack_start(direct_evidence_panel(record, links, manager), False, False, 0)
    evidence.pack_start(event_label(_("Media"), True, False), False, False, 0)
    evidence.pack_start(media_attachment_panel(record, links, manager), False, False, 0)
    evidence.pack_start(record_tag_panel(record, links, manager), False, False, 0)
    return [
        (_("Event"), details),
        (_("Participants"), participant_page),
        (_("Evidence"), evidence),
        (_("Attributes"), record_attribute_panel(record, links, manager)),
    ]
