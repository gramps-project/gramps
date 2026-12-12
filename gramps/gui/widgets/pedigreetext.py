#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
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

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.lib import Family, Person
from gramps.gen.types import FamilyHandle, PersonHandle
from .fancharttext import ChartOccurrence, FanChartWorkspace

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# PedigreeOccurrence
#
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class PedigreeOccurrence(ChartOccurrence):
    """Retain the child and family targeted by a displayed empty parent slot."""

    child_handle: PersonHandle | None = None
    relationship_family_handle: FamilyHandle | None = None
    marriage_visible: bool = False

    @property
    def identity(self) -> tuple:
        """Keep empty-parent actions tied to their exact displayed child."""
        return (*super().identity, self.child_handle, self.relationship_family_handle)


# -------------------------------------------------------------------------
#
# PedigreeLayout
#
# -------------------------------------------------------------------------
class PedigreeLayout:
    """Adapt completed native Pedigree slots to the shared chart reader."""

    def __init__(self, owner: Any, canvas: Gtk.Widget) -> None:
        """Keep the original chart and database owners without copying widgets."""
        self.owner = owner
        self.canvas = canvas
        self.dbstate = owner.dbstate
        self.showid = True
        self.text_refresh_callback = None

    @property
    def rootpersonh(self) -> PersonHandle | None:
        """Return the focal person of the completed native layout snapshot."""
        return self.owner._chart_root

    def person_at(self, address: tuple[int, ...]) -> Person | None:
        """Return the person from an exact displayed native slot."""
        return self.owner._chart_slots[address[0]][0]

    def family_at(self, address: tuple[int, ...]) -> Family | None:
        """Return the native person-menu or missing-parent family context."""
        slot = self.owner._chart_slots[address[0]]
        if slot[0]:
            return slot[2]
        child = self.owner._chart_slots.get((address[0] - 1) // 2)
        return child[2] if child and child[0] else None

    def grab_focus(self) -> None:
        """Return keyboard focus to the existing native chart container."""
        self.canvas.child_focus(Gtk.DirectionType.TAB_FORWARD)


# -------------------------------------------------------------------------
#
# PedigreeChartWorkspace
#
# -------------------------------------------------------------------------
class PedigreeChartWorkspace(FanChartWorkspace):
    """Read displayed Pedigree slots and invoke their original native actions."""

    def __init__(self, owner: Any, canvas: Gtk.Widget) -> None:
        """Reuse chart reading while preserving the original Pedigree layout."""
        super().__init__(owner, canvas, "pedigree", PedigreeLayout(owner, canvas))
        self.branch_button.set_no_show_all(True)
        self.branch_button.hide()
        self.branch_button.get_parent().set_no_show_all(True)
        self.branch_button.get_parent().hide()
        self.edit_family_button.set_label(_("Edit parent family"))
        self.tree.get_accessible().set_name(_("Displayed Pedigree paths"))
        self.search.get_accessible().set_name(_("Find a displayed Pedigree slot"))
        self.tree.get_column(3).set_title(_("Pedigree context"))
        self.parents_button = self._button(
            self.actions, _("Add / edit parents"), self.cb_add_parents
        )
        self.relationship_button = self._button(
            self.actions, _("Edit relationship family"), self.cb_edit_relationship
        )
        copies = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.copy_person_button = self._button(
            copies, _("Copy person"), self.cb_copy_person
        )
        self.copy_family_button = self._button(
            copies, _("Copy parent family"), self.cb_copy_family
        )
        self.stack.get_child_by_name("text").pack_start(copies, False, False, 0)
        self._set_actions(None)

    def cb_rebuild_started(self) -> None:
        """Retire actions before the native chart replaces its slot snapshot."""
        self.cb_chart_changing()
        self.status.set_text(_("The native Pedigree chart is changing…"))

    def _occurrences(self) -> Generator[PedigreeOccurrence, None, None]:
        """Project only slots actually rendered by the native layout."""
        if not self.fan.dbstate.is_open() or not self.fan.rootpersonh:
            return
        slots = self.owner._chart_slots
        seen = set()
        for index, slot in sorted(slots.items()):
            person, birth_relationship, family, alive, marriage_visible = slot
            parent_index = (index - 1) // 2 if index else None
            child_slot = slots.get(parent_index)
            child = child_slot[0] if child_slot else None
            child_handle = child.handle if child and not person else None
            relationship_family = child_slot[2] if child else None
            action_family = family if person else child_slot[2] if child else None
            relationship = (
                _("Focal person")
                if index == 0
                else _("Father") if index % 2 else _("Mother")
            )
            context = [
                _("Generation %(generation)d; slot %(slot)d")
                % {"generation": (index + 1).bit_length() - 1, "slot": index + 1}
            ]
            if person:
                if person.handle in seen:
                    context.append(_("Repeated person occurrence"))
                seen.add(person.handle)
                if index:
                    recorded_relation = None
                    if relationship_family and child is not None:
                        for child_ref in relationship_family.get_child_ref_list():
                            if child_ref.ref == child.handle:
                                recorded_relation = (
                                    child_ref.get_father_relation()
                                    if index % 2
                                    else child_ref.get_mother_relation()
                                )
                    context.append(
                        _("Recorded child relationship: %s") % str(recorded_relation)
                        if recorded_relation is not None
                        else (
                            _("Birth relationship")
                            if birth_relationship
                            else _("Other parent relationship")
                        )
                    )
                    if relationship_family:
                        context.append(
                            _("Relationship family %s")
                            % relationship_family.get_gramps_id()
                        )
                if not alive:
                    context.append(_("Shown as deceased in the native chart"))
            elif child:
                context.append(
                    _("Missing recorded parent of %s") % name_displayer.display(child)
                )
            else:
                context.append(
                    _("Empty slot; no displayed child to attach a parent to")
                )
            if action_family:
                context.append(_("Parent family %s") % action_family.get_gramps_id())
            if marriage_visible and family:
                summary = self.owner.format_helper.format_relation(family, 1).strip()
                if summary:
                    context.append(summary.replace("\n", " "))
            yield PedigreeOccurrence(
                address=(index,),
                parent=(parent_index,) if parent_index is not None else None,
                person_handle=person.handle if person else None,
                family_handle=action_family.handle if action_family else None,
                relationship=relationship,
                name=name_displayer.display(person) if person else _("Unknown person"),
                public_id=person.get_gramps_id() if person else "",
                context="; ".join(context),
                child_handle=child_handle,
                relationship_family_handle=(
                    relationship_family.handle if relationship_family else None
                ),
                marriage_visible=marriage_visible,
                native_family_context=True,
            )

    def _selected(self) -> PedigreeOccurrence | None:
        """Reject inactive stale layouts before any original native action."""
        if self.owner.dirty or self.owner.get_active() != self.fan.rootpersonh:
            return None
        occurrence = super()._selected()
        if not isinstance(occurrence, PedigreeOccurrence):
            return None
        if occurrence.child_handle:
            child = self.owner._chart_slots.get((occurrence.address[0] - 1) // 2)
            if not child or not child[0] or child[0].handle != occurrence.child_handle:
                return None
        return occurrence

    def _set_actions(self, occurrence: ChartOccurrence | None) -> None:
        """Preserve read-only rules for existing and missing-parent slots."""
        if not isinstance(occurrence, PedigreeOccurrence):
            occurrence = None
        super()._set_actions(occurrence)
        if hasattr(self, "parents_button"):
            writable = self.fan.dbstate.is_open() and not self.fan.dbstate.db.readonly
            self.parents_button.set_sensitive(
                bool(occurrence and occurrence.child_handle and writable)
            )
            self.relationship_button.set_sensitive(
                bool(
                    occurrence
                    and occurrence.person_handle
                    and occurrence.relationship_family_handle
                    and writable
                )
            )
            self.copy_person_button.set_sensitive(
                bool(occurrence and occurrence.person_handle)
            )
            self.copy_family_button.set_sensitive(
                bool(occurrence and occurrence.family_handle)
            )

    def cb_no_database(self, *args: Any) -> None:
        """Clear snapshots and private text when the original tree closes."""
        self.owner._chart_slots = {}
        self.owner._chart_root = None
        super().cb_no_database(*args)

    def cb_focus_person(self, *args: Any) -> None:
        """Refocus using Pedigree's original navigation/history route."""
        occurrence = self._selected()
        if occurrence and occurrence.person_handle:
            self.owner.cb_childmenu_changed(None, occurrence.person_handle)

    def cb_edit_person(self, *args: Any) -> None:
        """Open the exact displayed Person through its original full editor."""
        occurrence = self._selected()
        if occurrence and occurrence.person_handle and not self.fan.dbstate.db.readonly:
            self.owner.cb_edit_person(None, occurrence.person_handle)

    def cb_edit_family(self, *args: Any) -> None:
        """Open the exact family used by the original Pedigree person menu."""
        occurrence = self._selected()
        if occurrence and occurrence.family_handle and not self.fan.dbstate.db.readonly:
            self.owner.cb_edit_family(None, occurrence.family_handle)

    def cb_add_parents(self, *args: Any) -> None:
        """Open the original missing-parent draft for its exact displayed child."""
        occurrence = self._selected()
        if occurrence and occurrence.child_handle and not self.fan.dbstate.db.readonly:
            if self.fan.dbstate.db.get_person_from_handle(occurrence.child_handle):
                self.owner.cb_add_parents(
                    None, occurrence.child_handle, occurrence.family_handle
                )

    def cb_edit_relationship(self, *args: Any) -> None:
        """Edit the child's exact displayed family without changing parent context."""
        occurrence = self._selected()
        if (
            occurrence
            and occurrence.relationship_family_handle
            and not self.fan.dbstate.db.readonly
        ):
            self.owner.cb_edit_family(None, occurrence.relationship_family_handle)

    def cb_copy_person(self, *args: Any) -> None:
        """Copy the original plain native person summary on explicit request."""
        occurrence = self._selected()
        if occurrence and occurrence.person_handle:
            copied = self.owner.cb_copy_person_to_clipboard(
                None, occurrence.person_handle
            )
            self.status.set_text(
                _("The native person summary was copied.")
                if copied
                else _("The person could not be read; the clipboard is unchanged.")
            )

    def cb_copy_family(self, *args: Any) -> None:
        """Copy the original plain native family summary on explicit request."""
        occurrence = self._selected()
        if occurrence and occurrence.family_handle:
            copied = self.owner.cb_copy_family_to_clipboard(
                None, occurrence.family_handle
            )
            self.status.set_text(
                _("The native parent-family summary was copied.")
                if copied
                else _("The family could not be read; the clipboard is unchanged.")
            )
