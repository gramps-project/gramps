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
"""Review contextual relationships before handing staging to the native editor."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from functools import partial
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import ChildRef, Family, Person
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gui.editors import EditFamily
from gramps.gui.mediaattachments import attachment_edit_error
from gramps.gui.selectors import SelectorFactory

_ = glocale.translation.gettext


def relationship_person(
    database: DbReadBase, handle: PersonHandle | None
) -> Person | None:
    """Read a person without treating a missing record as an empty parent slot."""
    if not handle:
        return None
    try:
        return database.get_person_from_handle(handle)
    except HandleError:
        return None


def relationship_family(database: DbReadBase, handle: FamilyHandle) -> Family | None:
    """Read the exact family selected for a native relationship action."""
    try:
        return database.get_family_from_handle(handle)
    except HandleError:
        return None


def relationship_identity(database: DbReadBase, handle: PersonHandle | None) -> str:
    """Label empty slots and missing people separately, retaining recorded identity."""
    if not handle:
        return _("Not recorded")
    person = relationship_person(database, handle)
    if person is None:
        return _("Unavailable person (%s)") % handle
    return _("%(name)s · %(id)s") % {
        "name": name_displayer.display(person),
        "id": person.get_gramps_id(),
    }


def family_relationship_controls(
    manager: Any, database: DbReadBase, family: Family, role: str
) -> Gtk.FlowBox:
    """Offer create/reuse for an empty slot or a new independent child reference."""
    from gramps.gui.evidenceinspector import action_button

    controls = Gtk.FlowBox()
    controls.set_selection_mode(Gtk.SelectionMode.NONE)
    controls.set_column_spacing(8)
    controls.set_row_spacing(6)
    snapshot = deepcopy(family.serialize())
    occupied = (
        family.get_father_handle()
        if role == "father"
        else family.get_mother_handle() if role == "mother" else None
    )
    labels = {
        "father": (
            _("Create person in father slot"),
            _("Select person for father slot"),
        ),
        "mother": (
            _("Create person in mother slot"),
            _("Select person for mother slot"),
        ),
        "child": (_("Create child"), _("Select existing child")),
    }
    for reuse, label in enumerate(labels[role]):
        action = action_button(
            label,
            partial(
                add_family_relationship,
                manager,
                database,
                family.handle,
                role,
                bool(reuse),
                snapshot,
            ),
            database.readonly or bool(occupied),
        )
        action.get_children()[0].get_accessible().set_name(
            _("%(action)s · family %(id)s")
            % {"action": label, "id": family.get_gramps_id()}
        )
        controls.add(action)
    return controls


def add_family_relationship(
    manager: Any,
    database: DbReadBase,
    family_handle: FamilyHandle,
    role: str,
    reuse: bool,
    snapshot: Any,
) -> str:
    """Preview a captured family action, preserving occupied slots and all references."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    family = relationship_family(database, family_handle)
    if family is None or family.serialize() != snapshot:
        return _("This family changed or is unavailable. Refresh the record.")
    return review_relationship(manager, database, role, None, [family], reuse)


def add_person_relationship(
    manager: Any,
    database: DbReadBase,
    handle: PersonHandle,
    operation: str,
    family_handle: FamilyHandle | None = None,
) -> str:
    """Choose the exact family and explicit slot before invoking native authoring."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    person = relationship_person(database, handle)
    if person is None:
        return _("The person is unavailable. Refresh the record.")
    focus_snapshot = deepcopy(person.serialize())
    if operation == "existing-parents":
        selector = SelectorFactory("Family")
        skip = set(
            person.get_family_handle_list() + person.get_parent_family_handle_list()
        )
        selected = selector(manager.dbstate, manager.uistate, skip=skip).run()
        if not selected or isinstance(selected, list):
            return ""
        error = attachment_edit_error(manager, database)
        if error:
            return error
        person = relationship_person(database, handle)
        family = relationship_family(database, selected.handle)
        if person is None or person.serialize() != focus_snapshot or family is None:
            return _(
                "The selected relationship changed or is unavailable. Refresh the record."
            )
        if (
            family.handle
            in person.get_family_handle_list() + person.get_parent_family_handle_list()
            or handle in (family.get_father_handle(), family.get_mother_handle())
            or any(ref.ref == handle for ref in family.get_child_ref_list())
        ):
            return _("This person is already linked to the selected family.")
        return review_relationship(manager, database, operation, person, [family], True)
    if operation not in ("parents", "partner", "child", "existing-child"):
        return _("This relationship action is unavailable.")
    handles = (
        person.get_parent_family_handle_list()
        if operation == "parents"
        else person.get_family_handle_list()
    )
    families = []
    for candidate in handles:
        family = relationship_family(database, candidate)
        if family is not None and (
            any(ref.ref == handle for ref in family.get_child_ref_list())
            if operation == "parents"
            else handle in (family.get_father_handle(), family.get_mother_handle())
        ):
            families.append(family)
    if family_handle:
        families = [family for family in families if family.handle == family_handle]
        if not families:
            return _("This family relationship changed. Refresh the person.")
    else:
        families.append(Family())
    return review_relationship(
        manager,
        database,
        operation,
        person,
        families,
        operation in ("parents", "existing-child"),
    )


def review_relationship(
    manager: Any,
    database: DbReadBase,
    operation: str,
    focus: Person | None,
    families: list[Family],
    reuse: bool,
) -> str:
    """Review context without saving, then stage through EditFamily and its own tabs."""
    snapshots = [deepcopy(family.serialize()) for family in families]
    focus_snapshot = deepcopy(focus.serialize()) if focus is not None else None
    dialog = Gtk.Dialog(
        title=_("Add family relationship"),
        transient_for=manager.uistate.window,
        modal=True,
    )
    dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    proceed = dialog.add_button(_("Continue in Family editor"), Gtk.ResponseType.OK)
    dialog.set_default_size(540, -1)
    body = dialog.get_content_area()
    body.set_border_width(16)
    body.set_spacing(10)

    def field(title: str, widget: Gtk.Widget) -> Gtk.Label:
        """Associate a visible label with its keyboard-reachable choice."""
        label = Gtk.Label(label=title, xalign=0)
        label.set_mnemonic_widget(widget)
        widget.get_accessible().set_name(title)
        body.pack_start(label, False, False, 0)
        body.pack_start(widget, False, False, 0)
        return label

    target = Gtk.ComboBoxText()
    for index, family in enumerate(families):
        target.append(str(index), family.get_gramps_id() or _("New family"))
    target.set_active(0)
    field(_("Family"), target)
    slot = Gtk.ComboBoxText()
    slot.append("father", _("Father slot"))
    slot.append("mother", _("Mother slot"))
    needs_slot = focus is not None and operation != "existing-parents"
    slot_label = None
    if needs_slot:
        slot_label = field(
            (
                _("Parent slot to add")
                if operation == "parents"
                else _("Focus person's slot in a new family")
            ),
            slot,
        )
    mode = Gtk.ComboBoxText()
    mode.append("create", _("Create a new person"))
    mode.append("reuse", _("Select an existing person"))
    mode.set_active_id("reuse" if reuse else "create")
    if operation not in ("existing-parents", "child", "existing-child"):
        field(_("Person"), mode)
    preview = Gtk.Label(xalign=0)
    preview.set_line_wrap(True)
    preview.set_selectable(True)
    preview.set_max_width_chars(68)
    body.pack_start(preview, False, False, 0)
    note = Gtk.Label(
        label=_(
            "Slots retain the recorded structure; they do not determine gender or biological relationships. "
            "Review child relationship types, privacy and evidence in the native editor. "
            "The Family editor saves the family and reciprocal links together. "
            "A Person, Citation or Note saved in its own editor remains saved if the Family edit is cancelled."
        ),
        xalign=0,
    )
    note.set_line_wrap(True)
    note.set_max_width_chars(68)
    body.pack_start(note, False, False, 0)

    def selected_role(family: Family) -> str | None:
        """Use an explicit new slot or the saved focus slot without gender inference."""
        if operation in (
            "father",
            "mother",
            "child",
            "existing-child",
            "existing-parents",
        ):
            return "child" if operation == "existing-child" else operation
        if operation == "parents":
            return slot.get_active_id()
        if family.handle:
            if focus is None:
                return None
            return "mother" if family.get_father_handle() == focus.handle else "father"
        focus_slot = slot.get_active_id()
        return (
            ("mother" if focus_slot == "father" else "father") if focus_slot else None
        )

    def cb_preview(_widget: Gtk.Widget) -> None:
        """Make the exact target, role and existing occupants visible before staging."""
        error = attachment_edit_error(manager, database)
        if error:
            proceed.set_sensitive(False)
            preview.set_text(error)
            return
        family = families[target.get_active()]
        show_slot = needs_slot and (operation == "parents" or not family.handle)
        if slot_label is not None:
            slot.set_visible(show_slot)
            slot_label.set_visible(show_slot)
        role = selected_role(family)
        occupied = (
            family.get_father_handle()
            if role == "father"
            else family.get_mother_handle() if role == "mother" else None
        )
        explicit_focus = not (
            focus is not None
            and not family.handle
            and operation in ("child", "existing-child", "partner")
        ) or bool(slot.get_active_id())
        proceed.set_sensitive(bool(role) and not occupied and explicit_focus)
        labels = {
            "father": _("Father slot"),
            "mother": _("Mother slot"),
            "child": _("Child"),
            "existing-parents": _("Attach focus person as child"),
        }
        lines = [
            _("Family: %s") % (family.get_gramps_id() or _("New family")),
            _("Father slot: %s")
            % relationship_identity(database, family.get_father_handle()),
            _("Mother slot: %s")
            % relationship_identity(database, family.get_mother_handle()),
            _("Recorded child references: %d") % len(family.get_child_ref_list()),
            _("Relationship to add: %s") % labels.get(role or "", _("Choose a slot")),
        ]
        if focus is not None:
            lines.insert(
                0, _("Focus person: %s") % relationship_identity(database, focus.handle)
            )
            if not family.handle:
                lines.append(
                    _("Focus person's role: %s")
                    % (
                        _("Child")
                        if operation == "parents"
                        else labels.get(slot.get_active_id(), _("Choose a slot"))
                    )
                )
        if occupied:
            lines.append(
                _(
                    "This slot is occupied. Use the Family editor to review any replacement."
                )
            )
        preview.set_text("\n".join(lines))

    for choice in (target, slot, mode):
        choice.connect("changed", cb_preview)
    dialog.show_all()
    cb_preview(target)
    try:
        if dialog.run() != Gtk.ResponseType.OK:
            return ""
        index = target.get_active()
        family = families[index]
        role = selected_role(family)
        focus_slot = slot.get_active_id()
        reuse = mode.get_active_id() == "reuse"
    finally:
        dialog.destroy()
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if focus is not None:
        focus = relationship_person(database, focus.handle)
        if focus is None or focus.serialize() != focus_snapshot:
            return _("The focus person's relationships changed. Refresh the record.")
    if family.handle:
        current = relationship_family(database, family.handle)
        if current is None or current.serialize() != snapshots[index]:
            return _("This family changed during the review. Refresh the record.")
        family = current
    elif focus is not None:
        if operation == "parents":
            reference = ChildRef()
            reference.ref = focus.handle
            family.add_child_ref(reference)
        elif focus_slot == "father":
            family.set_father_handle(focus.handle)
        elif focus_slot == "mother":
            family.set_mother_handle(focus.handle)
        else:
            return _("Choose the focus person's slot before creating the family.")
    if role in ("father", "mother") and getattr(family, "get_%s_handle" % role)():
        return _("This parent slot is occupied. Refresh the family.")
    try:
        editor = EditFamily(manager.dbstate, manager.uistate, [], family)
    except WindowActiveError:
        return _("Finish the open Family editor before adding a relationship.")
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if operation == "existing-parents":
        editor.child_list.new_child_added(focus)
    elif role == "child":
        section = editor.child_list
        notebook = section.parent_notebook
        notebook.set_current_page(notebook.page_num(section))
        if operation == "existing-child" or reuse:
            section.share_button_clicked(None)
        else:
            section.add_button_clicked(None)
    elif role in ("father", "mother"):
        if not reuse and not getattr(editor, "%sbutton_add" % role[0]).get_sensitive():
            return _(
                "The Family editor is open. Its duplicate-family guidance requires selecting a parent before creating one."
            )
        getattr(editor, "%s_%s_clicked" % ("sel" if reuse else "add", role))(None)
    return ""
