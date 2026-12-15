# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2025-2026 Gabriel Rios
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

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlencode, urlparse

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Gdk  # noqa: F401 (Gdk used in some UI flows)

from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.fs import tags as fs_tags
from gramps.gen.fs import tree as fs_tree
from gramps.gen.fs import lifecycle
from gramps.gen.fs.session import Session
from gramps.gen.fs.hints import review_history, save_local_receipt
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.lib import Family, Person, EventRef, EventRoleType, EventType
from gramps.gen.fs.actions import (
    _bind_global_session,
    _dbg,
    _ensure_child_in_family,
    _ensure_person_has_family_handle,
    _ensure_person_has_parent_family_handle,
    _ensure_status_schema,
    _family_other_parent_handle,
    _find_existing_family_for_parents,
    _find_person_by_fsid,
    _fs_display_name,
    _get_fs_id,
    _place_parent_in_family,
    _platform_json,
    _resolve_redirected_fsid,
    _set_fs_id,
    _strip_unknowns_inplace,
)
from gramps.gen.fs.compare import compare_fs_to_gramps
from gramps.gen.fs.fs_import.events import add_event
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.fs_import.notes import add_note
import gramps.gen.fs.person.mixins.cache as cache_mod
from gramps.gui.dialog import ErrorDialog, OkDialog, QuestionDialog2

from . import sync_directions
from . import ui as fs_ui
from .compare.window import CompareWindow
from .relatives import review_relatives
from .fs_import.importer import FSToGrampsImporter
from .person import fsg_sync as FSG_Sync

_ = glocale.translation.gettext

_FS_ID_RE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{3})\b", re.IGNORECASE)


def change_tree_connection(
    dbstate: Any,
    session: Any,
    parent: Gtk.Window,
    connected: bool,
) -> bool:
    """Change this account/tree binding without editing evidence or signing out."""
    database = dbstate.db
    if not dbstate.is_open() or not session or not session.logged:
        return False
    epoch = session.authorization_epoch
    text = (
        _(
            "Enable native FamilySearch requests for this tree and account? "
            "No request is sent by reconnecting. Existing provider links are retained."
        )
        if connected
        else _(
            "Stop new native FamilySearch requests for this tree and account? "
            "Cached provider data and active review drafts will expire. Account "
            "sign-in, imported local records, evidence, media and provider links "
            "are retained. A request already sent cannot be recalled."
        )
    )
    question = QuestionDialog2(
        _("Reconnect this tree") if connected else _("Disconnect this tree"),
        GLib.markup_escape_text(text),
        _("Reconnect") if connected else _("Disconnect"),
        _("Cancel"),
        parent=parent,
    )
    if not question.run():
        return False
    if (
        dbstate.db is not database
        or not database.is_open()
        or session is not fs_tree._fs_session
        or not session.logged
        or session.authorization_epoch != epoch
    ):
        _error(
            parent,
            _("Connection unchanged"),
            _("The tree or account changed. Reopen Connections."),
        )
        return False
    try:
        review_history(database, session).set_connected(connected)
        lifecycle.invalidate()
    except (OSError, ValueError) as error:
        _error(parent, _("Connection unchanged"), str(error))
        return False
    return True


def remove_provider_link(
    dbstate: Any,
    session: Any,
    handle: Any,
    parent: Gtk.Window,
) -> bool:
    """Remove one reviewed local mapping with native Undo and no remote delete."""
    database = dbstate.db
    if not dbstate.is_open() or database.readonly or database.transaction is not None:
        return False
    try:
        person = database.get_person_from_handle(handle) if handle else None
    except HandleError:
        return False
    identifier = _get_fs_id(person)
    if person is None or not identifier:
        return False
    snapshot, revision = person.serialize(), database.has_changed
    message = _(
        "Remove the FamilySearch link %(id)s from %(name)s? Imported facts, "
        "citations, media and restricted-origin tags stay in the tree. This "
        "does not delete a website profile or sign out. Undo can restore the link."
    ) % {"id": identifier, "name": person.get_primary_name().get_regular_name()}
    question = QuestionDialog2(
        _("Remove provider link"),
        GLib.markup_escape_text(message),
        _("Remove link"),
        _("Cancel"),
        parent=parent,
    )
    if not question.run():
        return False
    try:
        if (
            dbstate.db is not database
            or not database.is_open()
            or database.readonly
            or database.has_changed != revision
            or database.transaction is not None
        ):
            raise ValidationError(_("The tree changed. Review the link again."))
        current = database.get_person_from_handle(handle)
        if current is None or current.serialize() != snapshot:
            raise ValidationError(_("The person changed. Review the link again."))
        with DbTxn(_("Remove FamilySearch provider link"), database) as txn:
            _set_fs_id(current, "")
            database.commit_person(current, txn)
        lifecycle.invalidate()
    except Exception as error:
        _error(parent, _("Provider link could not be removed"), str(error))
        return False
    if session and session.logged:
        failure = save_local_receipt(
            database,
            session,
            identifier,
            handle,
            "applied",
            [
                {
                    "record_type": "Person",
                    "handle": str(handle),
                    "operation": "provider-link-removed",
                    "fields": "_FSFTID",
                }
            ],
        )
        if failure:
            _info(parent, _("Provider link removed"), failure)
    return True


# ------------------------------------------------------------
#
# _FamilySearchSearchResult
#
# ------------------------------------------------------------
@dataclass
class _FamilySearchSearchResult:
    """Small display model for a FamilySearch search result."""

    fsid: str
    name: str
    life: str = ""


def _info(parent: Any, title: str, body: str) -> None:
    try:
        OkDialog(title, body, parent=parent)
        return
    except TypeError:
        try:
            OkDialog(title, body, parent)
            return
        except Exception:
            pass
    except Exception:
        pass

    try:
        fs_ui.info_dialog(parent, title, body)
    except Exception:
        dlg = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
            text=title,
        )
        dlg.format_secondary_text(body)
        dlg.run()
        dlg.destroy()


def _error(parent: Any, title: str, body: str) -> None:
    try:
        ErrorDialog(title, body, parent=parent)
        return
    except TypeError:
        try:
            ErrorDialog(title, body, parent)
            return
        except Exception:
            pass
    except Exception:
        pass

    try:
        fs_ui.error_dialog(parent, title, body)
    except Exception:
        dlg = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=title,
        )
        dlg.format_secondary_text(body)
        dlg.run()
        dlg.destroy()


def _require_ready_person(dbstate, parent, person):
    db = dbstate.db
    handle = getattr(person, "get_handle", lambda: None)()
    if not handle or not getattr(db, "has_person_handle", lambda _h: True)(handle):
        _error(
            parent,
            _("FamilySearch"),
            _("Please save/commit this person to the database first, then try again."),
        )
        return None
    return handle


# ---------------
# Link/Compare
# ---------------


def link_familysearch_id(dbstate, uistate, track, person, session, parent, editor=None):
    _bind_global_session(session)
    edit_person = getattr(editor, "obj", None) if editor is not None else None
    target_person = edit_person or person

    dlg = Gtk.Dialog(title=_("Link FamilySearch ID"), transient_for=parent, modal=True)
    fs_ui.set_headerbar(dlg, _("Link FamilySearch ID"))
    dlg.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    dlg.add_button(_("OK"), Gtk.ResponseType.OK)

    box = dlg.get_content_area()
    box.set_spacing(8)
    box.set_border_width(10)

    lbl = Gtk.Label(label=_("Enter FamilySearch Person ID (e.g. GSVF-SGV):"))
    lbl.set_xalign(0.0)
    box.pack_start(lbl, False, False, 0)

    entry = Gtk.Entry()
    entry.set_text(_get_fs_id(target_person))
    box.pack_start(entry, False, False, 0)

    dlg.show_all()
    resp = dlg.run()
    if resp == Gtk.ResponseType.OK:
        _set_fs_id(target_person, entry.get_text())

        if editor is not None and hasattr(editor, "attr_list"):
            try:
                editor.attr_list.data = target_person.get_attribute_list()
                editor.attr_list.rebuild_callback()
            except Exception:
                pass

    dlg.destroy()


def compare_person(
    dbstate: Any,
    uistate: Any,
    track: list[Any],
    person: Person,
    session: Session,
    parent: Gtk.Window | None,
    editor: Any = None,
) -> None:
    """Open a comparison only for a linked person on the connected tree."""
    _bind_global_session(session)
    try:
        lifecycle.bind_context(session, dbstate.db)
    except ValidationError as error:
        _info(parent, _("FamilySearch connection"), str(error))
        return

    fsid = _get_fs_id(person)
    if not fsid:
        _info(
            parent,
            _("FamilySearch"),
            _("No FamilySearch ID linked.\nClick 'Link FamilySearch ID' first."),
        )
        return

    _ensure_status_schema(dbstate.db)

    try:
        CompareWindow(
            dbstate,
            uistate,
            track,
            person,
            fsid=fsid,
            session=session,
            parent=parent,
            editor=editor,
        )
    except TypeError:
        CompareWindow(dbstate, uistate, track, person, fsid, session, parent)


# --------------------------
# Relatives chooser dialog
# --------------------------


def _familysearch_integration_enabled() -> bool:
    """Return whether FamilySearch integration is enabled in preferences."""
    try:
        return bool(config.get("familysearch.enable"))
    except Exception:
        return True


def _dbstate_is_empty_tree(dbstate: Any) -> bool:
    """Return whether a dbstate points at an open tree with no people."""
    if dbstate is None:
        return False

    is_open = getattr(dbstate, "is_open", None)
    if callable(is_open):
        try:
            if not is_open():
                return False
        except Exception:
            return False

    db = getattr(dbstate, "db", None)
    if db is None:
        return False

    count_people = getattr(db, "get_number_of_people", None)
    if callable(count_people):
        try:
            return int(count_people() or 0) == 0
        except Exception:
            pass

    get_person_handles = getattr(db, "get_person_handles", None)
    if callable(get_person_handles):
        try:
            return len(list(get_person_handles())) == 0
        except Exception:
            return False

    return False


def _familysearch_id_from_text(text: str) -> str:
    """Return a normalized FamilySearch person ID from pasted text or a URL."""
    text = (text or "").strip()
    if not text:
        return ""

    candidates = [text]
    if text.startswith(("http://", "https://")):
        try:
            parsed = urlparse(text)
            candidates.extend([parsed.path, parsed.query, parsed.fragment])
        except Exception:
            pass

    for candidate in candidates:
        match = _FS_ID_RE.search(candidate or "")
        if match:
            return match.group(1).upper()
    return ""


def _familysearch_id_from_links(links: Any) -> str:
    """Find a FamilySearch person ID in a GEDCOM X links object."""
    if isinstance(links, dict):
        values = list(links.values())
    elif isinstance(links, list):
        values = links
    else:
        values = []

    for value in values:
        if isinstance(value, dict):
            fsid = _familysearch_id_from_text(
                str(value.get("href") or value.get("resource") or "")
            )
            if fsid:
                return fsid
            fsid = _familysearch_id_from_links(value.get("links"))
            if fsid:
                return fsid
        elif isinstance(value, list):
            fsid = _familysearch_id_from_links(value)
            if fsid:
                return fsid
        else:
            fsid = _familysearch_id_from_text(str(value or ""))
            if fsid:
                return fsid
    return ""


def _search_entries(data: Any) -> list[dict[str, Any]]:
    """Return search entries from a FamilySearch Atom/GEDCOM X payload."""
    if not isinstance(data, dict):
        return []
    entries = data.get("entries")
    if entries is None:
        entries = (data.get("feed") or {}).get("entries")
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _first_search_person(entry: dict[str, Any]) -> dict[str, Any]:
    """Return the first GEDCOM X person embedded in a search entry."""
    content = entry.get("content") or {}
    gedcomx = content.get("gedcomx") or content.get("gedcomX") or {}
    persons = gedcomx.get("persons") or entry.get("persons") or []
    if isinstance(persons, list) and persons and isinstance(persons[0], dict):
        return persons[0]
    return {}


def _search_result_life(person_data: dict[str, Any]) -> str:
    """Return a compact life summary from FamilySearch display fields."""
    display = person_data.get("display") or {}
    lifespan = (display.get("lifespan") or display.get("lifeSpan") or "").strip()
    if lifespan:
        return lifespan

    birth = (display.get("birthDate") or display.get("birthPlace") or "").strip()
    death = (display.get("deathDate") or display.get("deathPlace") or "").strip()
    if birth and death:
        return _("%(birth)s - %(death)s") % {"birth": birth, "death": death}
    return birth or death


def _search_result_from_entry(
    entry: dict[str, Any],
) -> _FamilySearchSearchResult | None:
    """Build a display result from one FamilySearch search entry."""
    person_data = _first_search_person(entry)
    display = person_data.get("display") or {}
    fsid = (
        _familysearch_id_from_text(str(person_data.get("id") or ""))
        or _familysearch_id_from_links(person_data.get("links") or {})
        or _familysearch_id_from_text(str(entry.get("id") or ""))
        or _familysearch_id_from_links(entry.get("links") or {})
    )
    if not fsid:
        return None

    title = str(entry.get("title") or "").strip()
    name = (
        str(display.get("name") or display.get("fullName") or "").strip()
        or title
        or fsid
    )
    return _FamilySearchSearchResult(
        fsid=fsid, name=name, life=_search_result_life(person_data)
    )


def _search_familysearch_people(
    session: Any, query: str
) -> list[_FamilySearchSearchResult]:
    """Search FamilySearch Tree and return person choices for the dialog."""
    query = (query or "").strip()
    if not query:
        return []

    data = None
    headers = {"Accept": "application/x-gedcomx-atom+json"}
    get_url = getattr(session, "get_url", None)
    if callable(get_url):
        response = get_url(
            "/platform/tree/search",
            headers=headers,
            params={"q": query, "count": "25"},
        )
        if isinstance(response, dict):
            data = response
        else:
            status_code = getattr(response, "status_code", 200)
            if status_code and status_code >= 400:
                raise RuntimeError(
                    _("FamilySearch search failed (HTTP %(status)s).")
                    % {"status": status_code}
                )
            try:
                data = response.json()
            except Exception as err:
                raise RuntimeError(
                    _("FamilySearch search returned invalid data.")
                ) from err
    else:
        get_json = getattr(session, "get_jsonurl", None) or getattr(
            session, "get_json", None
        )
        if callable(get_json):
            endpoint = "/platform/tree/search?" + urlencode({"q": query, "count": "25"})
            data = get_json(endpoint, headers=headers)

    if not isinstance(data, dict) or not data or data.get("errors"):
        raise RuntimeError(_("FamilySearch did not return a readable search response."))
    results: list[_FamilySearchSearchResult] = []
    seen: set[str] = set()
    for entry in _search_entries(data):
        result = _search_result_from_entry(entry)
        if result is None or result.fsid in seen:
            continue
        seen.add(result.fsid)
        results.append(result)
    return results


def _person_name_for_ui(person: Any) -> str:
    """Return a display name for the selected Gramps person."""
    display_name = str(getattr(person, "name", "") or "").strip()
    if display_name:
        return display_name
    try:
        return name_displayer.display(person)
    except Exception:
        return _("selected person")


def _new_generation_spin(default: int = 0) -> Gtk.SpinButton:
    """Create a spin button for a generation count."""
    adj = Gtk.Adjustment(
        value=default,
        lower=0,
        upper=99,
        step_increment=1,
        page_increment=5,
        page_size=0,
    )
    spinner = Gtk.SpinButton(adjustment=adj, climb_rate=0.0, digits=0)
    spinner.set_numeric(True)
    spinner.set_hexpand(True)
    return spinner


def _attach_grid_row(
    grid: Gtk.Grid,
    row: int,
    label_text: str,
    widget: Gtk.Widget,
    tooltip: str = "",
) -> None:
    """Attach a labeled row to an options grid."""
    label = Gtk.Label(label=_("%s: ") % label_text)
    label.set_xalign(0.0)
    label.set_halign(Gtk.Align.START)
    widget.set_halign(Gtk.Align.FILL)

    if tooltip:
        label.set_tooltip_text(tooltip)
        widget.set_tooltip_text(tooltip)

    grid.attach(label, 0, row, 1, 1)
    grid.attach(widget, 1, row, 1, 1)


def _bulk_import_options_dialog(
    parent: Gtk.Window,
    person: Any,
    fsid: str,
) -> dict[str, Any] | None:
    """Ask for FamilySearch bulk import options."""
    dlg = Gtk.Dialog(title=_("Bulk import relatives"), transient_for=parent, modal=True)
    dlg.get_style_context().add_class("fs-bulk-import-dialog")
    fs_ui.set_headerbar(dlg, _("Bulk import relatives"))

    dlg.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    import_button = dlg.add_button(_("Review records"), Gtk.ResponseType.OK)
    import_button.get_style_context().add_class("suggested-action")

    box = dlg.get_content_area()
    box.set_spacing(10)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(12)
    box.set_margin_end(12)

    selected_label = Gtk.Label(
        label=_("Starting person: %(name)s [%(fsid)s]")
        % {
            "name": _person_name_for_ui(person),
            "fsid": fsid,
        }
    )
    selected_label.set_xalign(0.0)
    selected_label.set_line_wrap(True)
    box.pack_start(selected_label, False, False, 0)

    grid = Gtk.Grid()
    grid.set_column_spacing(10)
    grid.set_row_spacing(8)
    grid.set_hexpand(True)
    box.pack_start(grid, False, False, 0)

    ancestor_spin = _new_generation_spin(default=1)
    descendant_spin = _new_generation_spin(default=0)

    _attach_grid_row(
        grid,
        0,
        _("Ancestor generations"),
        ancestor_spin,
        _("Number of generations to import upward from the starting person."),
    )
    _attach_grid_row(
        grid,
        1,
        _("Descendant generations"),
        descendant_spin,
        _("Number of generations to import downward from the starting person."),
    )

    checks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.pack_start(checks, False, False, 0)

    include_spouses = Gtk.CheckButton(label=_("Include spouses"))
    include_spouses.set_tooltip_text(
        _("When off, import only the direct parent/child bloodline.")
    )

    noreimport = Gtk.CheckButton(label=_("Do not re-import existing people"))
    noreimport.set_active(True)
    noreimport.set_tooltip_text(
        _("Keep existing linked Gramps people unchanged during the import.")
    )

    include_sources = Gtk.CheckButton(label=_("Include sources"))
    include_sources.set_tooltip_text(_("Fetch and import FamilySearch sources."))

    include_notes = Gtk.CheckButton(label=_("Include notes"))
    include_notes.set_tooltip_text(_("Fetch and import FamilySearch notes."))

    import_cpr = Gtk.CheckButton(label=_("Link imported parent/child relationships"))
    import_cpr.set_active(True)
    import_cpr.set_tooltip_text(
        _("Create or reuse families so imported parents and children are connected.")
    )

    for check in (
        include_spouses,
        noreimport,
        include_sources,
        include_notes,
        import_cpr,
    ):
        checks.pack_start(check, False, False, 0)

    dlg.show_all()
    response = dlg.run()

    options = None
    if response == Gtk.ResponseType.OK:
        options = {
            "asc": ancestor_spin.get_value_as_int(),
            "desc": descendant_spin.get_value_as_int(),
            "include_spouses": include_spouses.get_active(),
            "noreimport": noreimport.get_active(),
            "include_sources": include_sources.get_active(),
            "include_notes": include_notes.get_active(),
            "import_cpr": import_cpr.get_active(),
        }

    dlg.destroy()
    return options


def _empty_tree_start_person_dialog(
    parent: Gtk.Window, session: Any, *, current: Callable[[], bool] | None = None
) -> _FamilySearchSearchResult | None:
    """Choose a provider profile for a new tree or for evidence review."""
    title = (
        _("Find a FamilySearch profile") if current else _("Start FamilySearch import")
    )
    dlg = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    fs_ui.set_headerbar(dlg, title)

    dlg.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    import_button = dlg.add_button(_("Continue"), Gtk.ResponseType.OK)
    import_button.get_style_context().add_class("suggested-action")
    import_button.set_sensitive(False)
    dlg.set_default_response(Gtk.ResponseType.OK)

    box = dlg.get_content_area()
    box.set_spacing(10)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.set_margin_start(12)
    box.set_margin_end(12)

    intro = Gtk.Label(
        label=(
            _(
                "Choose the FamilySearch person to use as the starting point for "
                "this new Gramps tree."
            )
            if not current
            else _(
                "Enter an ID or search FamilySearch using only the terms you choose to send. "
                "Select a profile to review as a possible match for the selected person."
            )
        )
    )
    intro.set_xalign(0.0)
    intro.set_line_wrap(True)
    box.pack_start(intro, False, False, 0)

    id_grid = Gtk.Grid()
    id_grid.set_column_spacing(10)
    id_grid.set_row_spacing(8)
    id_grid.set_hexpand(True)
    box.pack_start(id_grid, False, False, 0)

    id_entry = Gtk.Entry()
    id_entry.set_activates_default(True)
    id_entry.set_hexpand(True)
    id_entry.set_placeholder_text(_("FamilySearch ID or person URL"))
    _attach_grid_row(id_grid, 0, _("FamilySearch ID or URL"), id_entry)

    search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    search_entry = Gtk.Entry()
    search_entry.set_hexpand(True)
    search_entry.set_placeholder_text(_("Name, date, place, or FamilySearch ID"))
    search_button = Gtk.Button(label=_("Search"))
    search_box.pack_start(search_entry, True, True, 0)
    search_box.pack_start(search_button, False, False, 0)
    box.pack_start(search_box, False, False, 0)

    status_label = Gtk.Label(label="")
    status_label.set_xalign(0.0)
    status_label.set_line_wrap(True)
    box.pack_start(status_label, False, False, 0)

    store = Gtk.ListStore(str, str, str)
    treeview = Gtk.TreeView(model=store)
    treeview.set_headers_visible(True)
    treeview.set_vexpand(True)
    fs_ui.tune_treeview(treeview)

    for title, column_id, width in (
        (_("Name"), 1, 260),
        (_("Life"), 2, 220),
        (_("FamilySearch ID"), 0, 120),
    ):
        renderer = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn(title, renderer, text=column_id)
        column.set_resizable(True)
        column.set_min_width(width)
        treeview.append_column(column)

    box.pack_start(fs_ui.wrap_scroller(treeview, min_h=220), True, True, 0)

    selection = treeview.get_selection()

    def selected_result() -> _FamilySearchSearchResult | None:
        """Return the selected result row, if any."""
        model, tree_iter = selection.get_selected()
        if tree_iter is None:
            return None
        return _FamilySearchSearchResult(
            fsid=model.get_value(tree_iter, 0),
            name=model.get_value(tree_iter, 1),
            life=model.get_value(tree_iter, 2),
        )

    def refresh_import_button() -> None:
        """Enable import when the ID entry contains a recognizable FSID."""
        import_button.set_sensitive(
            bool(_familysearch_id_from_text(id_entry.get_text()))
        )

    def cb_id_changed(_entry: Gtk.Entry) -> None:
        """Refresh the Continue button as the ID text changes."""
        refresh_import_button()

    def cb_selection_changed(_selection: Gtk.TreeSelection) -> None:
        """Copy the selected search result into the ID entry."""
        result = selected_result()
        if result is not None:
            id_entry.set_text(result.fsid)

    def cb_row_activated(
        _treeview: Gtk.TreeView, _path: Gtk.TreePath, _column: Gtk.TreeViewColumn
    ) -> None:
        """Continue when a search result is activated."""
        if _familysearch_id_from_text(id_entry.get_text()):
            dlg.response(Gtk.ResponseType.OK)

    dlg_alive = [True]
    dlg.connect("destroy", lambda *_: dlg_alive.__setitem__(0, False))

    def cb_search(*_args: Any) -> None:
        """Search FamilySearch on a worker thread and populate the result list."""
        if current and not current():
            dlg.response(Gtk.ResponseType.CANCEL)
            return
        if not search_button.get_sensitive():
            return
        raw_query = (search_entry.get_text() or "").strip()
        direct_fsid = _familysearch_id_from_text(raw_query)
        if direct_fsid:
            id_entry.set_text(direct_fsid)
            status_label.set_text(_("FamilySearch ID ready."))
            return

        if not raw_query:
            status_label.set_text(_("Enter a name, date, place, ID, or URL to search."))
            return

        store.clear()
        id_entry.set_text("")
        search_button.set_sensitive(False)
        status_label.set_text(_("Searching FamilySearch..."))

        def _do_search() -> None:
            outcome: list[_FamilySearchSearchResult] | Exception
            try:
                if current and not current():
                    GLib.idle_add(_on_search_done, [])
                    return
                outcome = _search_familysearch_people(session, raw_query)
            except Exception as exc:
                outcome = exc
            GLib.idle_add(_on_search_done, outcome)

        def _on_search_done(outcome: Any) -> bool:
            if not dlg_alive[0]:
                return False
            if current and not current():
                dlg.response(Gtk.ResponseType.CANCEL)
                return False
            if isinstance(outcome, Exception):
                status_label.set_text(
                    _("Search failed: %(error)s") % {"error": str(outcome)}
                )
                search_button.set_sensitive(True)
                return False
            results = outcome
            for result in results:
                store.append([result.fsid, result.name, result.life])
            if results:
                if not current:
                    selection.select_path(0)
                status_label.set_text(
                    _("Search results: %(count)d · %(screening)s")
                    % {
                        "count": len(results),
                        "screening": (
                            _("Unscreened")
                            if current or config.get("hints.mode") == "off"
                            else _(
                                "Cannot assess yet — choose a local person before identity comparison"
                            )
                        ),
                    }
                )
            else:
                status_label.set_text(_("No FamilySearch people found."))
            search_button.set_sensitive(True)
            return False

        threading.Thread(target=_do_search, daemon=True).start()

    id_entry.connect("changed", cb_id_changed)
    selection.connect("changed", cb_selection_changed)
    treeview.connect("row-activated", cb_row_activated)
    search_entry.connect("activate", cb_search)
    search_button.connect("clicked", cb_search)

    dlg.show_all()
    response = dlg.run()
    fsid = _familysearch_id_from_text(id_entry.get_text())
    result = selected_result()
    dlg.destroy()

    if response != Gtk.ResponseType.OK or not fsid:
        return None

    if result is not None and result.fsid == fsid:
        return result

    return _FamilySearchSearchResult(fsid=fsid, name=_("FamilySearch person"))


def find_profile_for_review(
    dbstate: Any, uistate: Any, handle: str, session: Any
) -> None:
    """Search deliberately, then review the chosen identity without automatic linking."""
    from gramps.gui.fs.session import get_active_session

    database = dbstate.db
    if session is None or database.readonly or not database.has_person_handle(handle):
        return
    epoch = session.authorization_epoch
    try:
        lifecycle.bind_context(session, database)
    except ValidationError as error:
        _info(uistate.window, _("FamilySearch connection"), str(error))
        return
    generation = lifecycle.generation

    def current() -> bool:
        """Reject requests and replies from a retired tree or account."""
        return (
            dbstate.db is database
            and get_active_session() is session
            and session is not None
            and session.logged
            and session.authorization_epoch == epoch
            and lifecycle.generation == generation
            and _familysearch_integration_enabled()
        )

    if not current():
        return
    result = _empty_tree_start_person_dialog(uistate.window, session, current=current)
    if (
        not result
        or not current()
        or not database.is_open()
        or database.readonly
        or not database.has_person_handle(handle)
    ):
        return
    try:
        lifecycle.check_connection(session)
        review_history(database, session).offer("FamilySearch", result.fsid, handle)
    except (ValidationError, ValueError, OSError) as error:
        _info(uistate.window, _("Could not open profile review"), str(error))
        return
    _bind_global_session(session)
    review_incoming_identity(dbstate, uistate, session, result.fsid, uistate.window)


def _run_bulk_import_from_options(
    dbstate: Any,
    uistate: Any,
    parent: Gtk.Window,
    fsid: str,
    options: dict[str, Any],
    session: Any = None,
) -> bool:
    """Run the GUI FamilySearch bulk importer from a raw FSID."""
    if session is not None:
        _bind_global_session(session)

    _ensure_status_schema(dbstate.db)

    class _Caller:
        """Minimal object expected by the GUI importer."""

        def __init__(self, dbstate: Any, uistate: Any) -> None:
            """Store the active database and UI state."""
            self.dbstate = dbstate
            self.uistate = uistate

    caller = _Caller(dbstate, uistate)

    importer = FSToGrampsImporter()
    importer.asc = int(options["asc"])
    importer.desc = int(options["desc"])
    importer.include_spouses = bool(options["include_spouses"])
    importer.noreimport = bool(options["noreimport"])
    importer.include_sources = bool(options["include_sources"])
    importer.include_notes = bool(options["include_notes"])
    importer.import_cpr = bool(options["import_cpr"])
    importer.verbosity = 0

    return importer.import_tree(caller, fsid)


def review_incoming_identity(
    dbstate: Any,
    uistate: Any,
    session: Any,
    fsid: str,
    parent: Gtk.Window,
) -> bool:
    """Review one provider identity against local matches before creating data."""
    database = dbstate.db
    if (
        not dbstate.is_open()
        or database.readonly
        or not session
        or not session.logged
        or not _familysearch_integration_enabled()
    ):
        _info(
            parent,
            _("Review incoming identity"),
            _(
                "Open a writable tree and sign in to FamilySearch before reviewing an identity."
            ),
        )
        return False
    epoch = session.authorization_epoch
    dialog = Gtk.Dialog(
        title=_("Review a FamilySearch identity"), transient_for=parent, modal=True
    )
    dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
    dialog.add_button(_("Retrieve for review"), Gtk.ResponseType.OK)
    body = dialog.get_content_area()
    body.set_border_width(16)
    body.set_spacing(10)
    explanation = Gtk.Label(
        label=_(
            "Retrieve this profile and its permitted source metadata by ID. No local "
            "names or dates are sent. Review existing local matches, choose another "
            "unlinked person, or deliberately create a new person. Nothing is saved "
            "until Apply selected. Relatives are excluded from this retrieval."
        ),
        xalign=0,
    )
    explanation.set_line_wrap(True)
    explanation.set_max_width_chars(70)
    body.pack_start(explanation, False, False, 0)
    entry = Gtk.Entry()
    entry.set_text(fsid)
    entry.set_placeholder_text(_("FamilySearch Person ID"))
    entry.get_accessible().set_name(_("FamilySearch Person ID to retrieve"))
    entry.set_activates_default(True)
    dialog.set_default_response(Gtk.ResponseType.OK)
    body.pack_start(entry, False, False, 0)
    dialog.show_all()
    response = dialog.run()
    identifier = _familysearch_id_from_text(entry.get_text())
    dialog.destroy()
    if response != Gtk.ResponseType.OK:
        return False
    if not identifier:
        _error(
            parent,
            _("Review incoming identity"),
            _("Enter a valid FamilySearch Person ID."),
        )
        return False
    if (
        dbstate.db is not database
        or not database.is_open()
        or session is not fs_tree._fs_session
        or not session.logged
        or session.authorization_epoch != epoch
    ):
        _error(
            parent,
            _("Review incoming identity"),
            _("The tree or account changed. Reopen review."),
        )
        return False
    return _run_bulk_import_from_options(
        dbstate,
        uistate,
        parent,
        identifier,
        {
            "asc": 0,
            "desc": 0,
            "include_spouses": False,
            "noreimport": False,
            "include_sources": True,
            "include_notes": True,
            "import_cpr": False,
        },
        session,
    )


def offer_empty_tree_import(
    dbstate: Any,
    uistate: Any,
    track: Any,
    session: Any,
    parent: Gtk.Window,
) -> None:
    """Offer a guided FamilySearch bulk import for an empty Gramps tree."""
    if not _familysearch_integration_enabled():
        return

    try:
        setattr(session, "_fs_empty_tree_import_prompted", True)
    except Exception:
        pass

    _bind_global_session(session)

    dialog = QuestionDialog2(
        _("FamilySearch"),
        _("Your tree is empty! Would you like to bulk import from " "FamilySearch?"),
        _("Choose Starting Person"),
        _("Not now"),
        parent=parent,
    )
    if not dialog.run():
        return

    start_person = _empty_tree_start_person_dialog(parent, session)
    if start_person is None:
        return

    options = _bulk_import_options_dialog(parent, start_person, start_person.fsid)
    if options is None:
        return

    if _run_bulk_import_from_options(
        dbstate, uistate, parent, start_person.fsid, options, session
    ):
        _info(parent, _("FamilySearch"), _("Bulk import complete."))


def offer_empty_tree_import_if_empty(
    dbstate: Any,
    uistate: Any,
    track: Any,
    session: Any,
    parent: Gtk.Window,
) -> bool:
    """Offer the starter import only when all activation conditions match."""
    if not _familysearch_integration_enabled():
        return False
    if getattr(session, "_fs_empty_tree_import_prompted", False) is True:
        return False
    if not _dbstate_is_empty_tree(dbstate):
        return False

    offer_empty_tree_import(dbstate, uistate, track, session, parent)
    return True


def bulk_import_relatives(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Any,
    session: Any,
    parent: Gtk.Window,
    editor: Any = None,
) -> None:
    """Import multiple generations of relatives from FamilySearch."""
    _bind_global_session(session)

    fsid = _get_fs_id(person)
    if not fsid:
        _info(
            parent,
            _("FamilySearch"),
            _("No FamilySearch ID linked. Click 'Link FamilySearch ID' first."),
        )
        return

    if not _require_ready_person(dbstate, parent, person):
        return

    options = _bulk_import_options_dialog(parent, person, fsid)
    if options is None:
        return

    if not _run_bulk_import_from_options(
        dbstate, uistate, parent, fsid, options, session
    ):
        return

    if editor is not None and hasattr(editor, "_update_families"):
        try:
            editor._update_families()
        except Exception:
            pass

    _info(parent, _("FamilySearch"), _("Bulk import complete."))


# ---------------------------------------
# Import: Parents / Children / Spouses
# ---------------------------------------


def import_parents(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Person,
    session: Any,
    parent: Gtk.Window,
    editor: Any = None,
) -> None:
    """Review parents, their evidence and explicit links before one Apply."""
    _bind_global_session(session)
    if not _get_fs_id(person) or not _require_ready_person(dbstate, parent, person):
        return
    if (
        review_relatives(
            dbstate,
            person,
            session,
            parent,
            "parents",
            lambda endpoint: _platform_json(session, endpoint),
        )
        and editor is not None
        and hasattr(editor, "_update_families")
    ):
        editor._update_families()


def import_children(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Person,
    session: Any,
    parent: Gtk.Window,
    editor: Any = None,
) -> None:
    """Review children, their evidence and explicit links before one Apply."""
    _bind_global_session(session)
    if not _get_fs_id(person) or not _require_ready_person(dbstate, parent, person):
        return
    if (
        review_relatives(
            dbstate,
            person,
            session,
            parent,
            "children",
            lambda endpoint: _platform_json(session, endpoint),
        )
        and editor is not None
        and hasattr(editor, "_update_families")
    ):
        editor._update_families()


def import_spouse(dbstate, uistate, track, person, session, parent, editor=None):
    return import_spouses(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


def import_spouses(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Person,
    session: Any,
    parent: Gtk.Window,
    editor: Any = None,
) -> None:
    """Review spouses, their evidence and explicit links before one Apply."""
    _bind_global_session(session)
    if not _get_fs_id(person) or not _require_ready_person(dbstate, parent, person):
        return
    if (
        review_relatives(
            dbstate,
            person,
            session,
            parent,
            "spouses",
            lambda endpoint: _platform_json(session, endpoint),
        )
        and editor is not None
        and hasattr(editor, "_update_families")
    ):
        editor._update_families()


def import_parent_family(dbstate, uistate, track, person, session, parent, editor=None):
    return import_parents(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


def import_family_parents(
    dbstate, uistate, track, person, session, parent, editor=None
):
    return import_parents(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


def import_child(dbstate, uistate, track, person, session, parent, editor=None):
    return import_children(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


def import_family_children(
    dbstate, uistate, track, person, session, parent, editor=None
):
    return import_children(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


def import_partner(dbstate, uistate, track, person, session, parent, editor=None):
    return import_spouses(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


# -------------------------------------
# clear json cache, tags, sync Person
# -------------------------------------


def clear_cache(dbstate, uistate, track, person, session, parent, editor=None) -> None:
    """Preview and forget volatile provider data without deleting local evidence."""
    database = dbstate.db
    if not dbstate.is_open() or not session or not session.logged:
        return
    epoch, generation = session.authorization_epoch, lifecycle.generation
    records, metadata = lifecycle.cache_summary()
    message = _(
        "Discard %(records)d cached provider entries and %(metadata)d transient "
        "metadata entries? Active comparison/import drafts will expire and must "
        "be reopened. Imported records, local source files, copied media, "
        "provider links, credentials and saved review receipts remain. Legacy "
        "unscoped disk caches are not used or deleted by this action."
    ) % {"records": records, "metadata": metadata}
    question = QuestionDialog2(
        _("Forget transient provider data"),
        GLib.markup_escape_text(message),
        _("Forget transient data"),
        _("Cancel"),
        parent=parent,
    )
    if not question.run():
        return
    if (
        dbstate.db is not database
        or not database.is_open()
        or session is not fs_tree._fs_session
        or not session.logged
        or session.authorization_epoch != epoch
        or lifecycle.generation != generation
    ):
        _info(
            parent,
            _("Cache unchanged"),
            _("The tree or account changed. Review the cache again."),
        )
        return
    lifecycle.invalidate()
    _info(
        parent,
        _("Transient provider data forgotten"),
        _(
            "Reopen comparisons to retrieve fresh data. Imported local evidence and review history were retained."
        ),
    )


def tags_dialog(dbstate, uistate, track, person, session, parent, editor=None) -> None:
    _bind_global_session(session)

    dlg = Gtk.Dialog(title=_("FamilySearch Tags"), transient_for=parent, flags=0)
    fs_ui.set_headerbar(dlg, _("FamilySearch Tags"))
    dlg.add_button(_("Close"), Gtk.ResponseType.CLOSE)
    dlg.add_button(_("Retag all (Linked/NotLinked)"), Gtk.ResponseType.OK)

    box = dlg.get_content_area()
    box.set_margin_top(10)
    box.set_margin_bottom(10)
    box.set_margin_start(10)
    box.set_margin_end(10)
    box.set_spacing(8)

    box.add(
        Gtk.Label(
            label=_(
                "This will scan your whole tree and apply FS_Linked / FS_NotLinked tags.\n"
                "It does NOT change any person data."
            )
        )
    )

    dlg.show_all()
    resp = dlg.run()
    dlg.destroy()

    if resp != Gtk.ResponseType.OK:
        return

    try:
        db = dbstate.db
        total, linked, not_linked, changed = fs_tags.retag_all_link_status(db)
        _info(
            parent,
            _("FamilySearch"),
            _(
                "Retag complete.\n\n"
                "Total persons: {total}\n"
                "Linked: {linked}\n"
                "Not linked: {not_linked}\n"
                "Changed: {changed}"
            ).format(
                total=total, linked=linked, not_linked=not_linked, changed=changed
            ),
        )
    except Exception as err:
        _error(parent, _("FamilySearch"), _("Retag failed: {e}").format(e=err))


def _refresh_editor_person_views(editor) -> None:
    if editor is None:
        return

    for name in (
        "_update_events",
        "_update_event_list",
        "_update_notebook",
        "_update_notes",
        "_update_facts",
        "_update_families",
        "update",
        "reload",
    ):
        fn = getattr(editor, name, None)
        if callable(fn):
            try:
                fn()
                return
            except Exception:
                pass


def sync_this_person(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Person,
    session: Any,
    parent: Gtk.Window,
    editor: Any = None,
) -> None:
    """Review incoming changes with screening and explicit choices before Apply."""
    compare_person(dbstate, uistate, track, person, session, parent, editor=editor)


def sync_person(dbstate, uistate, track, person, session, parent, editor=None):
    return sync_this_person(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


# --------------------------
# sync to FS
# --------------------------


def sync_from_familysearch(
    dbstate, uistate, track, person, session, parent, editor=None
) -> None:
    return sync_this_person(
        dbstate, uistate, track, person, session, parent, editor=editor
    )


def export_basic_to_familysearch(
    dbstate, uistate, track, person, session, parent, editor=None
) -> None:
    """
    Create missing people on FamilySearch (basic) and link relationships.
    This is the Gramps -> FamilySearch "create" path.
    """
    _bind_global_session(session)

    me_handle = _require_ready_person(dbstate, parent, person)
    if not me_handle:
        return

    try:
        sync_directions.export_basic_people_to_familysearch(
            dbstate, uistate, track, person, session, parent, editor=editor
        )
    except Exception as err:
        _error(
            parent,
            _("FamilySearch"),
            _("Export to FamilySearch failed: {e}").format(e=err),
        )


def sync_to_familysearch(
    dbstate, uistate, track, person, session, parent, editor=None
) -> None:
    _bind_global_session(session)

    person = sync_directions._live_editor_person(person, editor)

    fsid = _get_fs_id(person)
    if not fsid:
        _info(
            parent,
            _("FamilySearch"),
            _("No FamilySearch ID linked. Click 'Link FamilySearch ID' first."),
        )
        return

    me_handle = _require_ready_person(dbstate, parent, person)
    if not me_handle:
        return

    try:
        sync_directions.sync_to_familysearch(
            dbstate, uistate, track, person, session, parent, editor=editor
        )
    except Exception as err:
        _error(
            parent,
            _("FamilySearch"),
            _("Sync to FamilySearch failed: {e}").format(e=err),
        )
