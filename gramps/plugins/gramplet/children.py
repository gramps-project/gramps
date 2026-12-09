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

"""Read exact Family-owned ChildRefs and keep native child authoring separate."""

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
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import get_date
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import HandleError
from gramps.gen.lib import ChildRef, Event, Family, Person
from gramps.gen.plug.report.utils import find_spouse
from gramps.gen.utils.db import get_birth_or_fallback, get_death_or_fallback
from gramps.gui.familyinspector import FamilyChild, edit_child
from gramps.gui.familyrelationships import (
    add_family_relationship,
    add_person_relationship,
)
from gramps.gui.listmodel import ListModel, NOSORT
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.plugins.gramplet.referencegramplet import ReferenceGramplet

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# Children
# -------------------------------------------------------------------------
class Children(ReferenceGramplet):
    """Keep native child columns beside each Family-owned relationship."""

    edit_label = _("Edit child Person")

    def build_gui(self) -> PersistentTreeView:
        """Keep original date sort keys, column sizes and Person Spouse meaning."""
        self.set_tooltip(
            _(
                "Double-click a child to edit the Person. Reference actions edit the exact Family-owned child relationship."
            )
        )
        top = PersistentTreeView(self.uistate, __name__)
        titles = [
            ("", NOSORT, 50),
            (_("Child"), 1, 250),
            (_("Birth Date"), 3, 100),
            ("", 3, 100),
            (_("Death Date"), 5, 100),
            ("", 5, 100),
        ]
        if self.root_kind == "Person":
            titles.append((_("Spouse"), 6, 250))
        self.model = ListModel(top, titles, right_click=self.cb_right_click)
        return top

    def read_rows(
        self, run: dict[str, Any], root: Person | Family | None
    ) -> Iterator[None]:
        """Visit every Family/ChildRef in saved order without biological filtering."""
        if root is None:
            return
        if self.root_kind == "Family":
            owner = self.capture_owner(run, "Family", root, None)
            yield from self.read_family(run, root, owner, None)
            return
        self.capture_owner(run, "Person", root, None)
        for occurrence, handle in enumerate(root.get_family_handle_list()):
            family = self.record(self.db, "Family", handle)
            if family is not None:
                owner = self.capture_owner(run, "Family", family, occurrence)
                spouse = self.record(self.db, "Person", find_spouse(root, family))
                yield from self.read_family(run, family, owner, spouse)
            else:
                run["missing_owners"].append(
                    _("Family occurrence %(position)d: unavailable %(handle)s")
                    % {"position": occurrence + 1, "handle": handle}
                )
            yield None

    def read_family(
        self,
        run: dict[str, Any],
        family: Family,
        owner: dict[str, Any],
        spouse: Person | None,
    ) -> Iterator[None]:
        """Capture exact parent slots and ordered references, retaining repeated children."""
        references = []
        for reference in family.get_child_ref_list():
            references.append(deepcopy(reference.serialize()))
            yield None
        references = tuple(references)
        for index, reference in enumerate(family.get_child_ref_list()):
            target = FamilyChild.capture(family, index, references)
            child = self.record(self.db, "Person", reference.ref)
            entry = {
                "target": target,
                "owner": owner,
                "handle": reference.ref,
                "record_signature": deepcopy(child.serialize()) if child else None,
                "key": (family.handle, owner["occurrence"], index),
            }
            entry["detail"] = self.child_detail(run, entry, child)
            self.append_row(run, self.child_values(reference, child, spouse), entry)
            yield None

    def child_detail(
        self, run: dict[str, Any], entry: dict[str, Any], child: Person | None
    ) -> str:
        """Expose literal paternal/maternal relationships and reference-owned evidence."""
        target = entry["target"]
        reference = target.reference
        owner = entry["owner"]
        lines = [
            _("Root: %s") % run["root_label"],
            _("Relationship owner: %s") % owner["label"],
            _("Family handle: %s") % target.family,
            _("Recorded ChildRef position: %d") % (target.index + 1),
        ]
        if owner["occurrence"] is not None:
            lines.append(
                _("Root's recorded Family-list occurrence: %d")
                % (owner["occurrence"] + 1)
            )
        lines.extend(
            [
                _("Child: %s")
                % (
                    self.identity(self.db, "Person", child)
                    if child
                    else _("Unavailable child")
                ),
                _("Child handle: %s") % (reference.ref or _("Not recorded")),
                _("Father slot: %s") % self.parent_label(target.father),
                _("Mother slot: %s") % self.parent_label(target.mother),
                _("Relationship to father slot: %s")
                % str(reference.get_father_relation()),
                _("Relationship to mother slot: %s")
                % str(reference.get_mother_relation()),
                _("Relationship privacy: %s")
                % (_("Private") if reference.get_privacy() else _("Public")),
                _("Relationship citation handles: %s")
                % repr(reference.get_citation_list()),
                _("Relationship note handles: %s") % repr(reference.get_note_list()),
                _(
                    "Parent slots and recorded relationship types remain separate. This table includes every recorded ChildRef; it does not infer biological relationships. Save relationship changes in the native Family editor."
                ),
            ]
        )
        return "\n".join(lines)

    def parent_label(self, handle: Any) -> str:
        """Distinguish an empty parent slot from an unavailable saved Person."""
        if not handle:
            return _("Not recorded")
        parent = self.record(self.db, "Person", handle)
        return (
            self.identity(self.db, "Person", parent)
            if parent is not None
            else _("Unavailable Person (%s)") % handle
        )

    def get_date_place(self, event: Event | None) -> tuple[str, str, str]:
        """Retain native fallback formatting, twelve-digit sorting and place labels."""
        if event is None:
            return "", "%012d" % 0, ""
        return (
            get_date(event),
            "%012d" % event.get_date_object().get_sort_value(),
            place_displayer.display_event(self.db or self.dbstate.db, event),
        )

    def child_values(
        self, reference: ChildRef, child: Person | None, spouse: Person | None
    ) -> list[str]:
        """Keep native Birth/Death fallbacks and Spouse as the other Family parent."""
        if child is None:
            values = [
                reference.ref or "",
                _("Unavailable child (%s)") % (reference.ref or _("empty reference")),
                "",
                "%012d" % 0,
                "",
                "%012d" % 0,
            ]
        else:
            try:
                birth = get_birth_or_fallback(self.db, child)
            except HandleError:
                birth = None
            try:
                death = get_death_or_fallback(self.db, child)
            except HandleError:
                death = None
            birth_date, birth_sort, _birth_place = self.get_date_place(birth)
            death_date, death_sort, _death_place = self.get_date_place(death)
            values = [
                child.get_handle(),
                name_displayer.display(child),
                birth_date,
                birth_sort,
                death_date,
                death_sort,
            ]
        if self.root_kind == "Person":
            values.append(name_displayer.display(spouse) if spouse is not None else "")
        return values

    def get_has_data(self, active: Person | Family | None) -> bool:
        """Keep native tab visibility based on actual saved ChildRefs."""
        if active is None:
            return False
        if self.root_kind == "Family":
            return bool(active.get_child_ref_list())
        for handle in active.get_family_handle_list():
            family = self.record(self.dbstate.db, "Family", handle)
            if family is not None and family.get_child_ref_list():
                return True
        return False

    def edit_person(self, treeview: Gtk.TreeView) -> None:
        """Retain the original child Person edit callback with exact tree ownership."""
        self.cb_edit()

    def menu_actions(self, entry: dict[str, Any]) -> list[tuple[str, str, bool]]:
        """Expose child-relationship changes independently of shared Person fields."""
        target = entry["target"]
        return [
            (
                _("Edit child relationship"),
                "edit",
                entry["record_signature"] is not None,
            ),
            (_("Remove child relationship"), "remove", True),
            (_("Move child relationship up"), "up", target.index > 0),
            (
                _("Move child relationship down"),
                "down",
                target.index + 1 < len(target.references),
            ),
        ]

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Retain exact create/reuse context for empty Families and new Family units."""
        manager = self.uistate.viewmanager
        writable = bool(
            self.current(snapshot)
            and manager is not None
            and not self.dbstate.db.readonly
            and manager.hpane.get_sensitive()
        )
        for owner in snapshot["owners"]:
            if owner["kind"] == "Person":
                label = _("Choose Family for %s") % owner["label"]
            else:
                label = owner["label"]
                if owner["occurrence"] is not None:
                    label += " · " + _("Family occurrence %d") % (
                        owner["occurrence"] + 1
                    )
            for operation, action in (
                ("create", _("Create child")),
                ("reuse", _("Reuse child")),
            ):
                self.menu_item(
                    menu,
                    _("%(action)s · %(owner)s") % {"action": action, "owner": label},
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
        """Stage child relationships through existing native previews and Family tabs."""
        if operation in ("create", "reuse"):
            if target["kind"] == "Person":
                return add_person_relationship(
                    manager,
                    snapshot["db"],
                    target["handle"],
                    "child" if operation == "create" else "existing-child",
                )
            return add_family_relationship(
                manager,
                snapshot["db"],
                target["handle"],
                "child",
                operation == "reuse",
                target["signature"],
            )
        if entry is not None and operation in ("edit", "remove", "up", "down"):
            return edit_child(manager, snapshot["db"], entry["target"], operation)
        return super().dispatch(manager, snapshot, entry, operation, target)


# -------------------------------------------------------------------------
# PersonChildren
# -------------------------------------------------------------------------
class PersonChildren(Children):
    """Retain every partner Family's ChildRefs and native other-parent column."""


# -------------------------------------------------------------------------
# FamilyChildren
# -------------------------------------------------------------------------
class FamilyChildren(Children):
    """Retain the active Family's own ChildRefs in their original recorded order."""

    root_kind = "Family"
