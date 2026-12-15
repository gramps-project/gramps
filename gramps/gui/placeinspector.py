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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Recorded place names, dated enclosures and explicit native map access."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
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
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import Date, Place, PlaceName
from gramps.gen.types import AnyHandle, PlaceHandle
from gramps.gui.pluginmanager import GuiPluginManager
from gramps.gui.editors import EditPlace
from gramps.gui.evidenceinspector import action_button, direct_evidence_panel
from gramps.gui.mediaattachments import attachment_edit_error, media_attachment_panel
from gramps.gui.recorddetails import (
    RecordDetailTarget,
    detail_controls,
    detail_snapshot,
    maintain_record_detail,
)
from gramps.gui.placehistory import HistoricalPlaceBrowser

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
Links = Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget]
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# PlaceDetailTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class PlaceDetailTarget:
    """Identify one detail within the complete ordered names or enclosure list."""

    owner_handle: PlaceHandle
    category: Literal["names", "enclosures"]
    index: int
    values: tuple[Any, ...]


def place_detail_snapshot(
    place: Place, category: Literal["names", "enclosures"]
) -> tuple[Any, ...]:
    """Retain complete dates, repeated values and stored order for exact editing."""
    details = (
        [place.get_name(), *place.get_alternative_names()]
        if category == "names"
        else place.get_placeref_list()
    )
    return tuple(deepcopy(detail.serialize()) for detail in details)


def read_place_owner(database: DbReadBase, handle: PlaceHandle) -> Place | None:
    """Re-read the captured owner without resolving by name or display position."""
    if not handle:
        return None
    try:
        return database.get_place_from_handle(handle)
    except HandleError:
        return None


def add_place_detail(
    manager: Any,
    database: DbReadBase,
    handle: PlaceHandle,
    category: Literal["names", "enclosures"],
    reuse: bool = False,
) -> str:
    """Use native name entry and cycle-aware enclosing-place selection routes."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    place = read_place_owner(database, handle)
    if place is None:
        return _("The owning place is unavailable. Refresh the record.")
    try:
        editor = EditPlace(manager.dbstate, manager.uistate, [], place)
    except WindowActiveError:
        return _("Finish the open Place editor before adding a detail.")
    section = editor.alt_name_list if category == "names" else editor.placeref_list
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if category == "enclosures" and reuse:
        section.share_button_clicked(None)
    else:
        section.add_button_clicked(None)
    return ""


def edit_place_detail(
    manager: Any, database: DbReadBase, target: PlaceDetailTarget, action: str = "edit"
) -> str:
    """Edit the captured name or enclosure by fresh native model-payload identity."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    methods = {
        "edit": "edit_button_clicked",
        "remove": "del_button_clicked",
        "up": "up_button_clicked",
        "down": "down_button_clicked",
    }
    if (
        action not in methods
        or target.category not in ("names", "enclosures")
        or (target.category == "names" and target.index == 0 and action != "edit")
    ):
        return _("This place detail action is unavailable.")
    place = read_place_owner(database, target.owner_handle)
    if (
        place is None
        or place_detail_snapshot(place, target.category) != target.values
        or not 0 <= target.index < len(target.values)
    ):
        return _("This place detail changed or is unavailable. Refresh the record.")
    if target.category == "enclosures" and action == "edit":
        reference = place.get_placeref_list()[target.index]
        if read_place_owner(database, reference.get_reference_handle()) is None:
            return _(
                "The enclosing place is unavailable. Its recorded enclosure is retained."
            )
    try:
        editor = EditPlace(manager.dbstate, manager.uistate, [], place)
    except WindowActiveError:
        return _("Finish the open Place editor before editing this detail.")
    error = attachment_edit_error(manager, database)
    if error:
        return error
    if place_detail_snapshot(editor.obj, target.category) != target.values:
        return _("The detail list changed. Select the detail in the open Place editor.")
    if target.category == "names" and target.index == 0:
        editor.edit_place_name(None)
        return ""
    if target.category == "names":
        section = editor.alt_name_list
        index = target.index - 1
        column = 3
        expected = target.values[1:]
    else:
        section = editor.placeref_list
        index = target.index
        column = 4
        expected = target.values
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    details = section.get_data()
    if tuple(detail.serialize() for detail in details) != expected:
        return _("The detail list changed. Select the detail in the open Place editor.")
    detail = details[index]
    paths = [row.path for row in section.model if row[column] is detail]
    if len(paths) == 1:
        selection = section.tree.get_selection()
        selection.unselect_all()
        selection.select_path(paths[0])
        if section.get_selected() is detail and detail.serialize() == expected[index]:
            section.tree.scroll_to_cell(paths[0])
            getattr(section, methods[action])(None)
            return ""
    return _("Select the detail in the open Place editor to continue.")


def place_detail_controls(
    manager: Any, database: DbReadBase, target: PlaceDetailTarget, description: str
) -> Gtk.FlowBox:
    """Keep exact removal and stored-order changes beside names and enclosures."""
    controls = Gtk.FlowBox()
    controls.set_selection_mode(Gtk.SelectionMode.NONE)
    controls.set_column_spacing(8)
    controls.set_row_spacing(6)
    first_index = 1 if target.category == "names" else 0
    if target.index < first_index:
        return controls
    for label, action, unavailable in (
        (_("Remove from place"), "remove", False),
        (_("Move earlier"), "up", target.index == first_index),
        (_("Move later"), "down", target.index == len(target.values) - 1),
    ):
        control = action_button(
            label,
            partial(edit_place_detail, manager, database, target, action),
            database.readonly or unavailable,
        )
        control.get_children()[0].get_accessible().set_name(
            _("%(action)s: %(detail)s") % {"action": label, "detail": description}
        )
        controls.add(control)
    return controls


def place_label(text: str, heading: bool = False) -> Gtk.Label:
    """Wrap saved names literally, including long identifiers and URLs."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(30)
    label.set_selectable(True)
    if heading:
        label.get_style_context().add_class("gramps-person-section")
    return label


def place_fields(fields: list[tuple[str, str]]) -> Gtk.Grid:
    """Label independently recorded values without inferring missing data."""
    grid = Gtk.Grid(column_spacing=12, row_spacing=8)
    for index, (name, value) in enumerate(fields):
        title = place_label(name)
        title.get_style_context().add_class("dim-label")
        title.set_valign(Gtk.Align.START)
        content = place_label(value or _("Not recorded"))
        content.set_valign(Gtk.Align.START)
        content.set_hexpand(True)
        grid.attach(title, 0, index, 1, 1)
        grid.attach(content, 1, index, 1, 1)
    return grid


def name_card(name: PlaceName, title: str) -> Gtk.Box:
    """Keep every name's own language and date, even when text is repeated."""
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    card.get_style_context().add_class("gramps-person-card")
    card.pack_start(place_label(title, True), False, False, 0)
    card.pack_start(
        place_fields(
            [
                (_("Name"), name.get_value()),
                (_("Language"), name.get_language()),
                (_("Date"), date_displayer.display(name.get_date_object())),
            ]
        ),
        False,
        False,
        0,
    )
    return card


def historical_place_names(place: Place, context_date: Date) -> list[PlaceName]:
    """Return names with recorded dates overlapping a place-link date."""
    if not context_date.sortval:
        return []
    return [
        name
        for name in [place.get_name(), *place.get_alternative_names()]
        if name.get_date_object().sortval
        and name.get_date_object().match(context_date, "=")
    ]


def show_place_map(manager: Any, database: DbReadBase, handle: PlaceHandle) -> str:
    """Open the captured place through the configured map add-on after a click."""
    if manager.dbstate.db is not database or not database.is_open():
        return _("The original family tree is no longer open.")
    if not manager.hpane.get_sensitive():
        return _("Wait for the current operation to finish.")
    try:
        place = database.get_place_from_handle(handle)
    except HandleError:
        place = None
    if place is None:
        return _("The selected place is no longer available.")
    plugins = GuiPluginManager.get_instance()
    configured = config.get("interface.mapservice")
    service = next(
        (
            item
            for item in plugins.get_reg_mapservices()
            if item.id.replace(" ", "-") == configured
        ),
        None,
    )
    if service is None:
        return _(
            "The configured map service is unavailable. Choose a service in the Places view."
        )
    try:
        module = plugins.load_plugin(service)
        if module is None:
            return _("The map service could not be loaded. Check the Add-on Manager.")
        factory = getattr(module, service.mapservice, None)
        if not callable(factory):
            return _("The map service could not be loaded. Check the Add-on Manager.")
        factory()(database, [(handle, None)], manager.uistate)
    except Exception as error:
        LOG.exception("Could not open configured map service %s", service.id)
        return _("Could not open the place with map service %(service)s: %(error)s") % {
            "service": service.id,
            "error": str(error) or type(error).__name__,
        }
    return ""


def place_pages(
    record: Place,
    links: Links,
    map_action: Callable[[], str],
    database: DbReadBase | None = None,
    event_date: Date | None = None,
    manager: Any | None = None,
    history_browser: HistoricalPlaceBrowser | None = None,
) -> list[tuple[str, Gtk.Widget]]:
    """Show place facts and use an originating event date only as context."""
    from gramps.gui.recordtags import record_tag_panel

    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    details.pack_start(record_tag_panel(record, links, manager), False, False, 0)
    details.pack_start(
        place_fields(
            [
                (_("Record ID"), record.get_gramps_id() or ""),
                (_("Title"), record.get_title()),
                (_("Type"), str(record.get_type())),
                (_("Code"), record.get_code()),
                (_("Latitude"), record.get_latitude()),
                (_("Longitude"), record.get_longitude()),
            ]
        ),
        False,
        False,
        0,
    )
    maps = Gtk.Button(label=_("Open in map service"))
    maps.set_tooltip_text(_("Open this place using the configured native map service"))
    result = place_label("")
    details.pack_start(maps, False, False, 0)
    details.pack_start(result, False, False, 0)

    def cb_map(button: Gtk.Button) -> None:
        """Report stale targets or unavailable services without changing settings."""
        result.set_text(map_action())

    maps.connect("clicked", cb_map)
    name_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    action_database = manager.dbstate.db if manager is not None else None
    name_snapshot = place_detail_snapshot(record, "names")
    if manager is not None and action_database is not None:
        name_page.pack_start(
            action_button(
                _("Add alternative name"),
                lambda: add_place_detail(
                    manager, action_database, record.handle, "names"
                ),
                action_database.readonly,
            ),
            False,
            False,
            0,
        )
    for index, name in enumerate([record.get_name(), *record.get_alternative_names()]):
        title = _("Primary name") if index == 0 else _("Alternative name %d") % index
        card = name_card(name, title)
        if manager is not None and action_database is not None:
            target = PlaceDetailTarget(record.handle, "names", index, name_snapshot)
            control = action_button(
                (
                    _("Edit primary name")
                    if index == 0
                    else _("Edit this alternative name")
                ),
                partial(edit_place_detail, manager, action_database, target),
                action_database.readonly,
            )
            control.get_children()[0].get_accessible().set_name(
                _("Edit %(position)s on this place") % {"position": title}
            )
            card.pack_start(control, False, False, 0)
            if index:
                card.pack_start(
                    place_detail_controls(
                        manager,
                        action_database,
                        target,
                        _("%(position)s · place %(id)s")
                        % {"position": title, "id": record.get_gramps_id()},
                    ),
                    False,
                    False,
                    0,
                )
        name_page.pack_start(card, False, False, 0)

    hierarchy = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    if history_browser is not None:
        hierarchy.pack_start(history_browser, False, False, 0)
    hierarchy.pack_start(
        place_label(_("Enclosing places and their recorded dates"), True),
        False,
        False,
        0,
    )
    hierarchy_snapshot = place_detail_snapshot(record, "enclosures")
    if manager is not None and action_database is not None:
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        for title, reuse in (
            (_("Create enclosing place"), False),
            (_("Use existing enclosing place"), True),
        ):
            controls.add(
                action_button(
                    title,
                    partial(
                        add_place_detail,
                        manager,
                        action_database,
                        record.handle,
                        "enclosures",
                        reuse,
                    ),
                    action_database.readonly,
                )
            )
        hierarchy.pack_start(controls, False, False, 0)
        hierarchy.pack_start(
            place_label(
                _(
                    "Enclosure changes are saved with this place. Shared enclosing-place "
                    "changes are saved separately and affect its other uses. Event dates "
                    "are viewing context and are not copied into these details."
                )
            ),
            False,
            False,
            0,
        )
    for index, reference in enumerate(record.get_placeref_list()):
        recorded_date = reference.get_date_object()
        event_date_context = (
            recorded_date.is_empty()
            and event_date is not None
            and not event_date.is_empty()
        )
        matching_date = recorded_date
        if event_date_context:
            assert event_date is not None
            matching_date = event_date
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.get_style_context().add_class("gramps-person-card")
        card.pack_start(
            links([("Place", reference.get_reference_handle())]), False, False, 0
        )
        card.pack_start(
            place_fields(
                [
                    (
                        _("Recorded enclosure date"),
                        date_displayer.display(recorded_date),
                    )
                ]
            ),
            False,
            False,
            0,
        )
        if event_date_context and event_date is not None:
            card.pack_start(
                place_label(
                    _("Event-date context: %(date)s")
                    % {"date": date_displayer.display(event_date)}
                ),
                False,
                False,
                0,
            )
            card.pack_start(
                place_label(
                    _("Used to match recorded names; no enclosure date is recorded.")
                ),
                False,
                False,
                0,
            )

        if not recorded_date.is_empty() and not recorded_date.is_valid():
            card.pack_start(
                place_label(
                    _("Historical name matching is unavailable for this recorded date.")
                ),
                False,
                False,
                0,
            )
        elif (
            event_date_context and event_date is not None and not event_date.is_valid()
        ):
            card.pack_start(
                place_label(
                    _("Historical name matching is unavailable for this event date.")
                ),
                False,
                False,
                0,
            )

        if database is not None and matching_date.is_valid():
            try:
                enclosing = database.get_place_from_handle(
                    reference.get_reference_handle()
                )
            except HandleError:
                enclosing = None
            if enclosing is not None:
                matching_names = historical_place_names(enclosing, matching_date)
                card.pack_start(
                    place_label(
                        _(
                            "Recorded names matching the event date"
                            if event_date_context
                            else "Recorded names matching the enclosure date"
                        ),
                        True,
                    ),
                    False,
                    False,
                    0,
                )
                if matching_names:
                    for name in matching_names:
                        card.pack_start(
                            name_card(name, _("Recorded name")), False, False, 0
                        )
                else:
                    card.pack_start(
                        place_label(_("No dated names match this context.")),
                        False,
                        False,
                        0,
                    )
        if manager is not None and action_database is not None:
            target = PlaceDetailTarget(
                record.handle, "enclosures", index, hierarchy_snapshot
            )
            control = action_button(
                _("Edit this enclosure"),
                partial(edit_place_detail, manager, action_database, target),
                action_database.readonly,
            )
            control.get_children()[0].get_accessible().set_name(
                _("Edit enclosure %d on this place") % (index + 1)
            )
            card.pack_start(control, False, False, 0)
            card.pack_start(
                place_detail_controls(
                    manager,
                    action_database,
                    target,
                    _("Enclosure %(position)d · place %(id)s")
                    % {"position": index + 1, "id": record.get_gramps_id()},
                ),
                False,
                False,
                0,
            )
        hierarchy.pack_start(card, False, False, 0)
    if not record.get_placeref_list():
        hierarchy.pack_start(
            place_label(_("No enclosing places recorded.")), False, False, 0
        )

    evidence = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    evidence.pack_start(
        place_label(_("Evidence attached to this place"), True), False, False, 0
    )
    evidence.pack_start(direct_evidence_panel(record, links, manager), False, False, 0)
    evidence.pack_start(place_label(_("Media"), True), False, False, 0)
    evidence.pack_start(media_attachment_panel(record, links, manager), False, False, 0)
    websites = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    website_snapshot = detail_snapshot(record, "websites")
    if manager is not None and action_database is not None:
        websites.pack_start(
            action_button(
                _("Add website"),
                lambda: maintain_record_detail(
                    manager, action_database, "Place", record.handle, "websites", "add"
                ),
                action_database.readonly,
            ),
            False,
            False,
            0,
        )
        websites.pack_start(
            place_label(_("Website changes stay in the Place editor until Save.")),
            False,
            False,
            0,
        )
    for index, url in enumerate(record.get_url_list(), 1):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("gramps-person-card")
        card.pack_start(place_label(_("Website %d") % index, True), False, False, 0)
        card.pack_start(
            place_fields(
                [
                    (_("Website description"), url.get_description()),
                    (_("Stored address"), url.get_path()),
                    (_("Address"), url.get_full_path()),
                    (_("Type"), str(url.get_type())),
                    (_("Privacy"), _("Private") if url.get_privacy() else _("Public")),
                ]
            ),
            False,
            False,
            0,
        )
        if manager is not None and action_database is not None:
            detail_target = RecordDetailTarget(
                "Place", record.handle, "websites", index - 1, website_snapshot
            )
            card.pack_start(
                detail_controls(
                    manager, action_database, detail_target, _("Website %d") % index
                ),
                False,
                False,
                0,
            )
        websites.pack_start(card, False, False, 0)
    if not record.get_url_list():
        websites.pack_start(place_label(_("No websites recorded")), False, False, 0)

    pages: list[tuple[str, Gtk.Widget]] = [
        (_("Details"), details),
        (
            ngettext("Name (%d)", "Names (%d)", 1 + len(record.get_alternative_names()))
            % (1 + len(record.get_alternative_names())),
            name_page,
        ),
        (_("Hierarchy"), hierarchy),
        (_("Evidence"), evidence),
        (_("Websites"), websites),
    ]
    if record.get_alternate_locations():
        legacy = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        location_snapshot = detail_snapshot(record, "locations")
        legacy.pack_start(
            place_label(
                _(
                    "These are retained legacy location fields. Changes stay in "
                    "the Place editor until Save; they do not change enclosing places."
                )
            ),
            False,
            False,
            0,
        )
        if manager is not None and action_database is not None:
            legacy.pack_start(
                action_button(
                    _("Add alternative location"),
                    lambda: maintain_record_detail(
                        manager,
                        action_database,
                        "Place",
                        record.handle,
                        "locations",
                        "add",
                    ),
                    action_database.readonly,
                ),
                False,
                False,
                0,
            )
        for index, location in enumerate(record.get_alternate_locations(), 1):
            group = Gtk.Expander(label=_("Alternative location %d") % index)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            content.pack_start(
                place_fields(
                    [
                        (_("Street"), location.get_street()),
                        (_("Locality"), location.get_locality()),
                        (_("City"), location.get_city()),
                        (_("Parish"), location.get_parish()),
                        (_("County"), location.get_county()),
                        (_("State"), location.get_state()),
                        (_("Country"), location.get_country()),
                        (_("Postal code"), location.get_postal_code()),
                        (_("Phone"), location.get_phone()),
                    ]
                ),
                False,
                False,
                0,
            )
            if manager is not None and action_database is not None:
                detail_target = RecordDetailTarget(
                    "Place", record.handle, "locations", index - 1, location_snapshot
                )
                content.pack_start(
                    detail_controls(
                        manager,
                        action_database,
                        detail_target,
                        _("Alternative location %d") % index,
                    ),
                    False,
                    False,
                    0,
                )
            group.add(content)
            legacy.pack_start(group, False, False, 0)
        pages.append((_("Alternative locations"), legacy))
    return pages
