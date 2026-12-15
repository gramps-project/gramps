# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011 Nick Hall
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

"""Read shared Events and author their exact Person/Family participations."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import get_date
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import HandleError
from gramps.gen.lib import Date, Event, EventRef, EventType, Family, Person
from gramps.gen.utils.db import (
    get_participant_from_event,
    get_birth_or_fallback,
    get_marriage_or_fallback,
)
from gramps.gui.dbguielement import DbGUIElement
from gramps.gui.eventinspector import (
    EventParticipation,
    add_owner_event,
    edit_participation,
)
from gramps.gui.listmodel import ListModel, NOSORT
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.plugins.gramplet.referencegramplet import ReferenceGramplet

_ = glocale.translation.gettext
age_precision = config.get("preferences.age-display-precision")


# -------------------------------------------------------------------------
# Events
# -------------------------------------------------------------------------
class Events(ReferenceGramplet, DbGUIElement):
    """Keep original Event columns and expose each native participation owner."""

    record_kind = "Event"
    edit_label = _("Edit Event")

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Retain the native Gramplet and database-element entry contract."""
        ReferenceGramplet.__init__(self, gui, nav_group)
        DbGUIElement.__init__(self, self.dbstate.db)

    def _connect_db_signals(self) -> None:
        """Retain the callback manager while the native scheduler observes saves."""

    def changed(self, handle: Any) -> None:
        """Refresh after an add-on explicitly reports an Event change."""
        self.cb_saved_records(handle)

    def build_gui(self) -> PersistentTreeView:
        """Keep every native column and sort key under its original preference key."""
        self.set_tooltip(
            _(
                "Double-click an Event to edit its shared facts. Reference actions edit the exact participation."
            )
        )
        top = PersistentTreeView(self.uistate, __name__)
        titles = [
            ("", NOSORT, 50),
            (_("Type"), 1, 100),
            (_("Description"), 2, 150),
            (_("Date"), 4, 100),
            ("", NOSORT, 50),
            (_("Age"), 6, 100),
            ("", NOSORT, 50),
            (_("Place"), 7, 400),
            (_("Main Participants"), 8, 200),
            (_("Role"), 9, 100),
        ]
        self.model = ListModel(top, titles, right_click=self.cb_right_click)
        return top

    def read_rows(
        self, run: dict[str, Any], root: Person | Family | None
    ) -> Iterator[None]:
        """Keep direct Person Events before each recorded partner Family occurrence."""
        if root is None:
            return
        self._age_precision = config.get("preferences.age-display-precision")
        self.cached_start_date = self.get_start_date()
        owner = self.capture_owner(run, self.root_kind, root, None)
        yield from self.read_owner(run, root, owner)
        if self.root_kind == "Person" and isinstance(root, Person):
            for occurrence, handle in enumerate(root.get_family_handle_list()):
                family = self.record(self.db, "Family", handle)
                if family is not None:
                    owner = self.capture_owner(run, "Family", family, occurrence)
                    yield from self.read_owner(run, family, owner)
                else:
                    run["missing_owners"].append(
                        _("Family occurrence %(position)d: unavailable %(handle)s")
                        % {"position": occurrence + 1, "handle": handle}
                    )
                yield None

    def read_owner(
        self, run: dict[str, Any], owner: Person | Family, owner_target: dict[str, Any]
    ) -> Iterator[None]:
        """Detach every ordered reference before preparing repeated participation rows."""
        snapshots = []
        for reference in owner.get_event_ref_list():
            snapshots.append(deepcopy(reference.serialize()))
            yield None
        references = tuple(snapshots)
        for index, reference in enumerate(owner.get_event_ref_list()):
            target = EventParticipation.capture(owner, index, references)
            event = self.record(self.db, "Event", reference.ref)
            entry = {
                "target": target,
                "owner": owner_target,
                "handle": reference.ref,
                "record_signature": deepcopy(event.serialize()) if event else None,
                "key": (
                    owner_target["kind"],
                    owner.handle,
                    owner_target["occurrence"],
                    index,
                ),
            }
            entry["detail"] = self.participation_detail(run, entry, event)
            self.append_row(run, self.event_values(reference, event), entry)
            yield None

    def participation_detail(
        self, run: dict[str, Any], entry: dict[str, Any], event: Event | None
    ) -> str:
        """Show literal role, privacy and evidence under the precise reference owner."""
        owner = entry["owner"]
        target = entry["target"]
        reference = target.reference
        lines = [
            _("Root: %s") % run["root_label"],
            _("Participation owner: %s") % owner["label"],
            _("Owner handle: %s") % owner["handle"],
            _("Recorded reference position: %d") % (target.index + 1),
        ]
        if owner["occurrence"] is not None:
            lines.append(
                _("Root's recorded Family-list occurrence: %d")
                % (owner["occurrence"] + 1)
            )
        lines.extend(
            [
                _("Event: %s")
                % (
                    self.identity(self.db, "Event", event)
                    if event
                    else _("Unavailable Event")
                ),
                _("Event handle: %s") % (reference.ref or _("Not recorded")),
                _("Role: %s") % str(reference.get_role()),
                _("Participation privacy: %s")
                % (_("Private") if reference.get_privacy() else _("Public")),
                _("Participation citation handles: %s")
                % repr(reference.get_citation_list()),
                _("Participation note handles: %s") % repr(reference.get_note_list()),
            ]
        )
        for index, attribute in enumerate(reference.get_attribute_list()):
            lines.append(
                _("Attribute %(position)d: %(type)s = %(value)r; %(privacy)s")
                % {
                    "position": index + 1,
                    "type": str(attribute.get_type()),
                    "value": attribute.get_value(),
                    "privacy": _("Private") if attribute.get_privacy() else _("Public"),
                }
            )
        lines.append(
            _(
                "Shared Event facts and this owner's role, privacy, attributes and evidence are separate. Save participation changes in the native owner editor."
            )
        )
        return "\n".join(lines)

    def event_values(self, reference: EventRef, event: Event | None) -> list[str]:
        """Keep native date, participant and age arithmetic; retain unavailable Events."""
        if event is None:
            return [
                reference.ref or "",
                _("Unavailable Event"),
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                str(reference.get_role()),
            ]
        return [
            event.get_handle(),
            str(event.get_type()),
            event.get_description(),
            get_date(event),
            "%012d" % event.get_date_object().get_sort_value(),
            self.column_age(event),
            self.column_sort_age(event),
            (
                place_displayer.display_event(self.db, event)
                if self.db is not None
                else ""
            ),
            get_participant_from_event(self.db, reference.ref),
            str(reference.get_role()),
        ]

    def column_age(self, event: Event) -> str:
        """Retain native interval precision and the same-date non-death exception."""
        date = event.get_date_object()
        start_date = self.cached_start_date
        if date and start_date:
            if (
                date == start_date
                and date.modifier == Date.MOD_NONE
                and not event.get_type().is_death_fallback()
                and event.get_type() != EventType.DEATH
            ):
                return ""
            return (date - start_date).format(precision=self._age_precision)
        return ""

    def column_sort_age(self, event: Event) -> str:
        """Keep the original native interval-day sort key."""
        date = event.get_date_object()
        if date and self.cached_start_date:
            return "%09d" % int(date - self.cached_start_date)
        return ""

    def get_start_date(self) -> Date | None:
        """Retain Person birth fallback or Family marriage fallback as the age origin."""
        active = self.record(self.db, self.root_kind, self.get_active(self.root_kind))
        if active is None:
            return None
        getter = (
            get_birth_or_fallback
            if self.root_kind == "Person"
            else get_marriage_or_fallback
        )
        try:
            event = getter(self.db, active)
        except HandleError:
            event = None
        return event.get_date_object() if event else None

    def get_has_data(self, active: Person | Family | None) -> bool:
        """Keep saved-reference visibility, including repeated and unavailable links."""
        if active is None:
            return False
        if active.get_event_ref_list():
            return True
        if self.root_kind == "Person" and isinstance(active, Person):
            for handle in active.get_family_handle_list():
                family = self.record(self.dbstate.db, "Family", handle)
                if family is not None and family.get_event_ref_list():
                    return True
        return False

    def edit_event(self, treeview: Gtk.TreeView) -> None:
        """Keep the original native Event-edit callback with captured ownership."""
        self.cb_edit()

    def menu_actions(self, entry: dict[str, Any]) -> list[tuple[str, str, bool]]:
        """Offer participation maintenance separately from shared Event editing."""
        target = entry["target"]
        return [
            (_("Edit participation"), "edit", entry["record_signature"] is not None),
            (_("Remove participation"), "remove", True),
            (_("Move participation up"), "up", target.index > 0),
            (
                _("Move participation down"),
                "down",
                target.index + 1 < len(target.references),
            ),
        ]

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Expose Create/Reuse for the root and every recorded Family occurrence."""
        manager = self.uistate.viewmanager
        writable = bool(
            self.current(snapshot)
            and manager is not None
            and not self.dbstate.db.readonly
            and manager.hpane.get_sensitive()
        )
        for owner in snapshot["owners"]:
            label = owner["label"]
            if owner["occurrence"] is not None:
                label += " · " + _("Family occurrence %d") % (owner["occurrence"] + 1)
            for operation, action in (
                ("create", _("Create Event")),
                ("reuse", _("Reuse Event")),
            ):
                self.menu_item(
                    menu,
                    _("%(action)s for %(owner)s") % {"action": action, "owner": label},
                    snapshot,
                    None,
                    operation,
                    writable,
                    owner,
                )

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Stage exact native participation edits; owner Save remains the write boundary."""
        if operation in ("create", "reuse"):
            return add_owner_event(
                manager,
                snapshot["db"],
                target["kind"],
                target["handle"],
                operation == "reuse",
            )
        if entry is not None and operation in ("edit", "remove", "up", "down"):
            return edit_participation(
                manager, snapshot["db"], entry["target"], operation
            )
        return super().dispatch(manager, snapshot, entry, operation, target)


# -------------------------------------------------------------------------
# PersonEvents
# -------------------------------------------------------------------------
class PersonEvents(Events):
    """Retain direct Person Events followed by every partner Family's Events."""


# -------------------------------------------------------------------------
# FamilyEvents
# -------------------------------------------------------------------------
class FamilyEvents(Events):
    """Retain only the active Family's recorded Event participations."""

    root_kind = "Family"
