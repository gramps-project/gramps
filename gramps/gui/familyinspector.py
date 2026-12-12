#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps developers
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
"""Family details that retain parent slots and independently owned references."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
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
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import (
    Address,
    Attribute,
    ChildRef,
    Family,
    LdsOrd,
    MediaRef,
    Name,
    PersonRef,
)
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gen.utils.lds import TEMPLES
from gramps.gui.editors import EditFamily
from gramps.gui.familyrelationships import family_relationship_controls
from gramps.gui.eventinspector import (
    EventParticipation,
    Links,
    add_owner_event,
    edit_participation,
    event_attributes,
    event_field,
    event_label,
    participation_card,
)
from gramps.gui.evidenceinspector import (
    direct_evidence_panel,
    action_button,
    evidence_action_error,
    evidence_card,
)
from gramps.gui.mediaattachments import media_attachment_panel
from gramps.gui.recordattributes import record_attribute_panel
from gramps.gui.recordtags import record_tag_panel
from gramps.gui.recorddetails import (
    RecordDetailTarget,
    detail_controls,
    detail_snapshot,
    maintain_record_detail,
)

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# FamilyChild
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class FamilyChild:
    """Capture a family-owned relationship without inventing a reference handle."""

    family: FamilyHandle
    father: PersonHandle | None
    mother: PersonHandle | None
    index: int
    reference: ChildRef
    references: tuple[Any, ...] = ()

    @classmethod
    def capture(
        cls, family: Family, index: int, references: tuple[Any, ...] | None = None
    ) -> "FamilyChild":
        """Keep parent context and child evidence detached from mutable lists."""
        return cls(
            family.handle,
            family.get_father_handle(),
            family.get_mother_handle(),
            index,
            ChildRef().unserialize(
                deepcopy(family.get_child_ref_list()[index].serialize())
            ),
            (
                references
                if references is not None
                else tuple(
                    deepcopy(ref.serialize()) for ref in family.get_child_ref_list()
                )
            ),
        )


def resolve_child(
    database: DbReadBase, target: FamilyChild, require_person: bool = True
) -> Family | None:
    """Reject changed parents, reordered or ambiguous references, and missing people."""
    if not database.is_open():
        return None
    try:
        family = database.get_family_from_handle(target.family)
        child = (
            database.get_person_from_handle(target.reference.require_reference_handle())
            if require_person
            else True
        )
    except HandleError:
        return None
    if (
        family is None
        or child is None
        or (family.get_father_handle(), family.get_mother_handle())
        != (target.father, target.mother)
    ):
        return None
    references = family.get_child_ref_list()
    snapshot = target.reference.serialize()
    if (
        not 0 <= target.index < len(references)
        or references[target.index].serialize() != snapshot
        or (
            tuple(ref.serialize() for ref in references) != target.references
            if target.references
            else sum(reference.serialize() == snapshot for reference in references) != 1
        )
    ):
        return None
    return family


def edit_child(
    manager: Any, database: DbReadBase, target: FamilyChild, action: str = "edit"
) -> str:
    """Open the native family-owned ChildRef workflow without writing from the inspector."""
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
        return _("This child relationship action is unavailable.")
    family = resolve_child(database, target, require_person=False)
    if family is None:
        return _(
            "This family relationship has changed or is unavailable. Refresh the record."
        )
    try:
        editor = EditFamily(manager.dbstate, manager.uistate, [], family)
    except WindowActiveError:
        return _("Finish the open family editor before editing this relationship.")
    section = editor.child_list
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    references = editor.obj.get_child_ref_list()
    if (
        not 0 <= target.index < len(references)
        or references[target.index].serialize() != target.reference.serialize()
        or (
            target.references
            and tuple(ref.serialize() for ref in references) != target.references
        )
    ):
        return _("The child list changed. Select it in the open Family editor.")
    reference = references[target.index]
    paths = []

    def cb_match(model: Any, path: Gtk.TreePath, iterator: Gtk.TreeIter) -> bool:
        """Match the native payload rather than its sorted visual position."""
        payload = model.get_value(iterator, section._HANDLE_COL)
        if payload is reference:
            paths.append(path.copy())
        return False

    section.tree.get_model().foreach(cb_match)
    if len(paths) == 1:
        section.tree.get_selection().select_path(paths[0])
        selected = section.get_selected()
        if (
            selected is not None
            and selected is reference
            and selected.serialize() == target.reference.serialize()
        ):
            section.tree.scroll_to_cell(paths[0])
            getattr(section, methods[action])(None)
            return ""
    return _("Select the child relationship in the open family editor to continue.")


def family_evidence(
    record: (
        Family | ChildRef | LdsOrd | MediaRef | Name | Address | Attribute | PersonRef
    ),
    links: Links,
) -> Gtk.Box:
    """Keep citations and notes under the precise record or reference that owns them."""
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    for title, kind, handles in (
        (_("Citations"), "Citation", record.get_citation_list()),
        (_("Notes"), "Note", record.get_note_list()),
    ):
        body.pack_start(event_label(title, True), False, False, 0)
        body.pack_start(links([(kind, handle) for handle in handles]), False, False, 0)
    return body


def family_children(
    family: Family,
    links: Links,
    edit: Callable[[FamilyChild], str],
    readonly: bool,
    manager: Any | None = None,
) -> Gtk.Box:
    """Retain stored child order, missing people and each paternal/maternal relation."""
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    snapshot = tuple(deepcopy(ref.serialize()) for ref in family.get_child_ref_list())
    for index, reference in enumerate(family.get_child_ref_list()):
        target = FamilyChild.capture(family, index, snapshot)
        card = evidence_card(_("Child %d") % (index + 1))
        link = (
            links([("Person", reference.ref)])
            if reference.ref
            else event_label(_("No child assigned"))
        )
        card.pack_start(link, False, False, 0)
        for title, value in (
            (_("Relationship to father slot"), str(reference.get_father_relation())),
            (_("Relationship to mother slot"), str(reference.get_mother_relation())),
        ):
            card.pack_start(event_field(title, value), False, False, 0)
        if reference.get_privacy():
            card.pack_start(
                event_label(_("Private child relationship")), False, False, 0
            )
        button = Gtk.Button(label=_("Edit relationship"))
        button.get_accessible().set_name(_("Edit relationship: Child %d") % (index + 1))
        button.set_sensitive(not readonly)
        status = event_label("")

        def cb_edit(
            _button: Gtk.Button, captured: FamilyChild, message: Gtk.Label
        ) -> None:
            """Let the existing family editor own Save, Cancel and Undo."""
            message.set_text(edit(captured))

        button.connect("clicked", cb_edit, target, status)
        card.pack_start(button, False, False, 0)
        card.pack_start(status, False, False, 0)
        if manager is not None:
            database = manager.dbstate.db
            controls = Gtk.FlowBox()
            controls.set_selection_mode(Gtk.SelectionMode.NONE)
            controls.set_column_spacing(8)
            controls.set_row_spacing(6)
            for label, action, unavailable in (
                (_("Remove from family"), "remove", False),
                (_("Move earlier"), "up", index == 0),
                (_("Move later"), "down", index == len(target.references) - 1),
            ):
                control = action_button(
                    label,
                    partial(edit_child, manager, database, target, action),
                    readonly or unavailable,
                )
                control.get_children()[0].get_accessible().set_name(
                    _("%(action)s: Child %(position)d · family %(id)s")
                    % {
                        "action": label,
                        "position": index + 1,
                        "id": family.get_gramps_id(),
                    }
                )
                controls.add(control)
            card.pack_start(controls, False, False, 0)
        card.pack_start(family_evidence(reference, links), False, False, 0)
        body.pack_start(card, False, False, 0)
    if not family.get_child_ref_list():
        body.pack_start(event_label(_("No children recorded")), False, False, 0)
    return body


def family_ordinances(
    family: Family, links: Links, manager: Any | None = None
) -> Gtk.Box:
    """Preserve existing ordinances and unknown temple codes even when LDS is hidden."""
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    database = manager.dbstate.db if manager is not None else None
    snapshot = detail_snapshot(family, "ordinances")
    if manager is not None and database is not None:
        body.pack_start(
            action_button(
                _("Add LDS ordinance"),
                lambda: maintain_record_detail(
                    manager, database, "Family", family.handle, "ordinances", "add"
                ),
                database.readonly,
            ),
            False,
            False,
            0,
        )
        body.pack_start(
            event_label(
                _(
                    "Ordinance changes stay in the Family editor until Save. "
                    "Shared Place, Citation and Note changes have separate saves."
                )
            ),
            False,
            False,
            0,
        )
    for index, ordinance in enumerate(family.get_lds_ord_list(), 1):
        card = evidence_card(ordinance.type2str())
        temple = ordinance.get_temple()
        for title, value in (
            (_("Date"), get_date(ordinance)),
            (_("Status"), ordinance.status2str()),
            (_("Temple"), TEMPLES.name(temple) if temple else ""),
            (_("Temple code"), temple),
        ):
            card.pack_start(event_field(title, value), False, False, 0)
        refs = []
        if ordinance.get_place_handle():
            refs.append(("Place", ordinance.get_place_handle()))
        if ordinance.get_family_handle():
            refs.append(("Family", ordinance.get_family_handle()))
        card.pack_start(links(refs), False, False, 0)
        if ordinance.get_privacy():
            card.pack_start(event_label(_("Private ordinance")), False, False, 0)
        card.pack_start(family_evidence(ordinance, links), False, False, 0)
        if manager is not None and database is not None:
            target = RecordDetailTarget(
                "Family", family.handle, "ordinances", index - 1, snapshot
            )
            card.pack_start(
                detail_controls(manager, database, target, _("Ordinance %d") % index),
                False,
                False,
                0,
            )
        body.pack_start(card, False, False, 0)
    if not family.get_lds_ord_list():
        body.pack_start(event_label(_("No LDS ordinances recorded")), False, False, 0)
    return body


def family_media(family: Family, links: Links, manager: Any | None = None) -> Gtk.Box:
    """Show each media reference with its crop and individually owned evidence."""
    return media_attachment_panel(family, links, manager)


def family_pages(
    family: Family, manager: Any, links: Links
) -> list[tuple[str, Gtk.Widget]]:
    """Present complete family context while retaining native editors and storage."""
    database = manager.dbstate.db
    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    details.pack_start(
        event_field(_("Record ID"), family.get_gramps_id()), False, False, 0
    )
    details.pack_start(
        event_field(_("Relationship"), str(family.get_relationship())), False, False, 0
    )
    for title, handle, role in (
        (_("Father slot"), family.get_father_handle(), "father"),
        (_("Mother slot"), family.get_mother_handle(), "mother"),
    ):
        card = evidence_card(title)
        card.pack_start(
            links([("Person", handle)]) if handle else event_label(_("Not recorded")),
            False,
            False,
            0,
        )
        if not handle:
            card.pack_start(
                family_relationship_controls(manager, database, family, role),
                False,
                False,
                0,
            )
        details.pack_start(card, False, False, 0)
    details.pack_start(
        event_label(
            _(
                "Slots preserve the recorded family structure; they do not assign gender or a biological relationship."
            )
        ),
        False,
        False,
        0,
    )
    details.pack_start(record_tag_panel(family, links, manager), False, False, 0)
    events = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    actions = Gtk.FlowBox()
    actions.set_selection_mode(Gtk.SelectionMode.NONE)
    actions.set_column_spacing(8)
    actions.set_row_spacing(6)
    for label, reuse in (
        (_("New family event"), False),
        (_("Use existing event"), True),
    ):
        actions.add(
            action_button(
                label,
                partial(
                    add_owner_event, manager, database, "Family", family.handle, reuse
                ),
                database.readonly,
            )
        )
    events.pack_start(actions, False, False, 0)
    events.pack_start(
        event_label(
            _(
                "Participation changes stay in the Family editor until Save. "
                "Shared Event changes are saved separately."
            )
        ),
        False,
        False,
        0,
    )
    event_snapshot = tuple(
        deepcopy(ref.serialize()) for ref in family.get_event_ref_list()
    )
    for index, reference in enumerate(family.get_event_ref_list()):
        card = evidence_card(_("Family event %d") % (index + 1))
        link = (
            links([("Event", reference.ref)])
            if reference.ref
            else event_label(_("No event assigned"))
        )
        card.pack_start(link, False, False, 0)
        card.pack_start(
            participation_card(
                EventParticipation.capture(family, index, event_snapshot),
                database,
                links,
                lambda target: edit_participation(manager, database, target),
                database.readonly,
                manager,
            ),
            False,
            False,
            0,
        )
        events.pack_start(card, False, False, 0)
    if not family.get_event_ref_list():
        events.pack_start(event_label(_("No family events recorded")), False, False, 0)
    children = family_children(
        family,
        links,
        lambda target: edit_child(manager, database, target),
        database.readonly,
        manager,
    )
    children.pack_start(
        family_relationship_controls(manager, database, family, "child"),
        False,
        False,
        0,
    )
    children.pack_start(
        event_label(
            _(
                "Relationship changes remain staged until the Family editor is saved. A Person saved in its own editor remains saved when the Family edit is cancelled."
            )
        ),
        False,
        False,
        0,
    )
    pages = [
        (_("Family"), details),
        (
            _("Children"),
            children,
        ),
        (_("Events"), events),
        (_("Evidence"), direct_evidence_panel(family, links, manager)),
        (_("Attributes"), record_attribute_panel(family, links, manager)),
        (_("Media"), family_media(family, links, manager)),
    ]
    if family.get_lds_ord_list() or not config.get("interface.hide-lds"):
        pages.append((_("LDS"), family_ordinances(family, links, manager)))
    return pages
