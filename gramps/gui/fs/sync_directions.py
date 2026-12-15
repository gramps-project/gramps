# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gabriel Rios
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
# Push rules:
# - Default is always keep FamilySearch.
# - No deletions.
# - Only overwrite an existing FS conclusion when we have its FS conclusion id.
# - Notes: create new notes, update existing FS notes by note id, never delete.
# - Sources: create new SourceDescriptions, then attach them as Person SourceReferences.
#
# Export rules:
# - Create new FS people when the Gramps person has no usable FSID.
# - Basic export only: primary name + birth/death facts when available.
# - Optionally do the same for parents, spouse, and children.
# - Then create relationships.
# - Write created FSIDs back into Gramps through _FSFTID.

"""
gtk-side helpers for pushing changes to FamilySearch and doing the basic export
the core payload/build/api work lives in gen.fs.sync_directions.
"""

from __future__ import annotations

import os
from contextlib import ExitStack
from copy import deepcopy
from email.utils import formatdate
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from gi.repository import Gdk, Gtk, Pango

from gramps.gen.const import DATA_DIR, GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.fs import lifecycle
from gramps.gen.fs.constants import GRAMPS_TO_GEDCOMX_FACTS
from gramps.gen.fs.policy import require_website_writes
from gramps.gen.fs import tree as fs_tree_mod
from gramps.gen.errors import ValidationError
from gramps.gen.lib import Person
from gramps.gen.proxy.private import PrivateProxyDb, sanitize_person
from gramps.gen.types import CitationHandle, EventHandle, PersonHandle
from gramps.gui.dialog import WarningDialog
from gramps.gui.listmodel import COLOR, NOSORT, TOGGLE, ListModel

from gramps.gen.fs import sync_directions as fs_sync_core
from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.compare import compare_fs_to_gramps
import gramps.gen.fs.fs_import as fs_import_mod
import gramps.gui.fs.person.fsg_sync as fsg_sync

_ = glocale.translation.gettext

_SYNC_CSS_INSTALLED = False


COL_PROP = 1
COL_GR_DATE = 2
COL_GR_VAL = 3
COL_FS_DATE = 4
COL_FS_VAL = 5
COL_XTYPE = 8
COL_XGR_ID = 9
COL_XFS_ID = 10
COL_XGR2 = 11
COL_XFS2 = 12


def _live_editor_person(person: Any, editor: Any) -> Any:
    """
    Return the live editor person when it represents the same database person.

    The FamilySearch tools window may pass a database-backed person object
    while also passing the active EditPerson instance.  The editor object holds
    unsaved tab changes, such as note handles added before the person editor is
    closed.

    :param person: The person object passed by the caller.
    :type person: typing.Any
    :param editor: The active EditPerson instance, if any.
    :type editor: typing.Any
    :returns: The live editor person for matching handles, otherwise ``person``.
    :rtype: typing.Any
    """
    editor_person = getattr(editor, "obj", None) if editor is not None else None
    if editor_person is None:
        return person

    person_handle = fs_sync_core._person_handle(person)
    editor_handle = fs_sync_core._person_handle(editor_person)
    if person_handle and editor_handle and person_handle == editor_handle:
        return editor_person

    return person


def _repo_css_path(filename: str) -> str:
    """
    Return the repository copy of a data CSS file.

    :param filename: The CSS filename.
    :type filename: str
    :returns: Absolute path to the source-tree CSS file.
    :rtype: str
    """
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "data", filename)
    )


def _install_sync_css() -> None:
    """
    Install the shared FamilySearch CSS for the sync picker.

    :returns: ``None``.
    :rtype: None
    """
    global _SYNC_CSS_INSTALLED

    if _SYNC_CSS_INSTALLED:
        return

    screen = Gdk.Screen.get_default()
    if screen is None:
        return

    installed = False
    for filename in ("gramps.css", "familysearch.css"):
        for css_path in (_repo_css_path(filename), os.path.join(DATA_DIR, filename)):
            try:
                if not os.path.isfile(css_path):
                    continue
                provider = Gtk.CssProvider()
                provider.load_from_path(css_path)
                Gtk.StyleContext.add_provider_for_screen(
                    screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )
                installed = True
                break
            except Exception:
                continue

    _SYNC_CSS_INSTALLED = installed


def _add_style(widget: Gtk.Widget, *classes: str) -> None:
    """
    Add CSS classes to a widget, ignoring toolkit differences.

    :param widget: The GTK widget to style.
    :type widget: :py:class:`Gtk.Widget`
    :param classes: CSS classes to add.
    :type classes: str
    :returns: ``None``.
    :rtype: None
    """
    try:
        context = widget.get_style_context()
        for css_class in classes:
            if css_class:
                context.add_class(css_class)
    except Exception:
        pass


def _sync_item_status(item: Dict[str, Any]) -> str:
    """
    Return the visual status class suffix for a sync item.

    :param item: A sync item dictionary.
    :type item: dict[str, typing.Any]
    :returns: One of the FamilySearch sync status suffixes.
    :rtype: str
    """
    kind = str(item.get("kind") or "")
    fs_val = str(item.get("fs_val") or "").lower()
    fs_state = str(item.get("fs_state") or "").lower()

    if fs_state in ("deleted", "missing") or "deleted on familysearch" in fs_val:
        return "critical"

    if kind in ("note_create", "source_create", "memory_create"):
        return "only-gramps"

    return "different"


def _sync_item_action(kind: str) -> str:
    """
    Return the apply action label for a sync item kind.

    :param kind: The item kind.
    :type kind: str
    :returns: The localized action label.
    :rtype: str
    """
    if kind in ("primary_name", "name", "fact", "note_update"):
        return _("Overwrite with Gramps")
    if kind == "source_link":
        return _("Attach existing source")
    if kind in ("note_create", "source_create", "memory_create"):
        return _("Add from Gramps")
    return _("Apply from Gramps")


def _sync_label(text: str, css_class: str = "") -> Gtk.Label:
    """
    Build a wrapping label for sync picker cells.

    :param text: The label text.
    :type text: str
    :param css_class: Optional CSS class to apply.
    :type css_class: str
    :returns: A configured GTK label.
    :rtype: :py:class:`Gtk.Label`
    """
    label = Gtk.Label(label=text)
    label.set_xalign(0.0)
    label.set_yalign(0.0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_selectable(True)
    if css_class:
        _add_style(label, css_class)
    return label


def _sync_pill(text: str, css_class: str) -> Gtk.Widget:
    """
    Build a compact legend pill.

    :param text: The pill text.
    :type text: str
    :param css_class: The semantic pill CSS class.
    :type css_class: str
    :returns: A styled GTK widget.
    :rtype: :py:class:`Gtk.Widget`
    """
    pill = Gtk.EventBox()
    pill.set_visible_window(True)
    _add_style(pill, "fs-legend-pill", css_class)

    label = Gtk.Label(label=text)
    _add_style(label, "fs-legend-label")
    pill.add(label)
    return pill


def _bind_global_session(session: Any) -> None:
    """Mirror the active session onto the shared fs tree module."""
    setattr(fs_tree_mod, "_fs_session", session)


def _ensure_fs_tree(session: Any) -> Optional[Any]:
    """Return the shared FS tree object used by the compare/sync UI."""
    _bind_global_session(session)

    existing_tree: Optional[Any] = getattr(fsg_sync.FSG_Sync, "fs_Tree", None)
    if existing_tree is not None:
        return existing_tree

    new_tree: Any = fs_tree_mod.Tree()
    try:
        setattr(new_tree, "_getsources", False)
    except Exception:
        pass

    fsg_sync.FSG_Sync.fs_Tree = new_tree
    return new_tree


def _prime_person_cache(session: Any, fsid: str, force: bool = False) -> Optional[Any]:
    """Load one FS person into the shared tree cache, optionally forcing refresh."""
    fsid = (fsid or "").strip()
    if not fsid:
        return None

    tree_obj = _ensure_fs_tree(session)
    if tree_obj is None:
        return None

    if force:
        idx = getattr(deserialize.Person, "_index", None)
        if isinstance(idx, dict):
            idx.pop(fsid, None)

        for attr_name in ("_persons", "persons", "_person", "_people"):
            cache = getattr(tree_obj, attr_name, None)
            if isinstance(cache, dict):
                cache.pop(fsid, None)

    add_persons = getattr(tree_obj, "add_persons", None)
    if callable(add_persons):
        try:
            add_persons({fsid})
            return tree_obj
        except TypeError:
            try:
                add_persons([fsid])
                return tree_obj
            except Exception:
                pass
        except Exception:
            pass

    for method_name in ("add_person", "add_persons"):
        method = getattr(tree_obj, method_name, None)
        if not callable(method):
            continue
        try:
            method(fsid)
            return tree_obj
        except Exception:
            continue

    return tree_obj


def _unwrap_tree_model(model: Any) -> Optional[Any]:
    """peel until real gtk tree model"""
    if model is None:
        return None

    def looks_like_tree_model(obj: Any) -> bool:
        return (
            obj is not None
            and callable(getattr(obj, "get_iter_first", None))
            and callable(getattr(obj, "get_value", None))
            and callable(getattr(obj, "iter_children", None))
            and callable(getattr(obj, "iter_next", None))
        )

    if looks_like_tree_model(model):
        return model

    for attr_name in ("model", "_model", "store", "treestore", "liststore"):
        raw = getattr(model, attr_name, None)
        if looks_like_tree_model(raw):
            return raw

    for attr_name in ("treeview", "_treeview", "widget", "view"):
        treeview = getattr(model, attr_name, None)
        if treeview is None or not callable(getattr(treeview, "get_model", None)):
            continue
        try:
            raw = treeview.get_model()
        except Exception:
            raw = None
        if looks_like_tree_model(raw):
            return raw

    return None


def _walk(model: Any) -> Iterable[Any]:
    """walk over the compare tree rows."""
    raw = _unwrap_tree_model(model)
    if raw is None:
        return

    current = raw.get_iter_first()
    stack = [current] if current else []
    while stack:
        current = stack.pop()
        yield current
        sibling = raw.iter_next(current)
        if sibling:
            stack.append(sibling)
        child = raw.iter_children(current)
        if child:
            stack.append(child)


def _make_overview_model() -> ListModel:
    """Build the temporary compare model used for the overview prompt."""
    treeview = Gtk.TreeView()
    titles = [
        (" ", 1, 18, COLOR),
        (_("Property"), 2, 180),
        (_("Gramps date"), 3, 115),
        (_("Gramps value"), 4, 420),
        (_("FS date"), 5, 115),
        (_("FamilySearch value"), 6, 420),
        (" ", NOSORT, 1),
        ("x", 8, 5, TOGGLE, True, lambda *_a, **_k: None),
        (_("xType"), NOSORT, 0),
        (_("xGr"), NOSORT, 0),
        (_("xFs"), NOSORT, 0),
        (_("xGr2"), NOSORT, 0),
        (_("xFs2"), NOSORT, 0),
    ]
    return ListModel(treeview, titles, list_mode="tree")


def _collect_overview_push_items(
    model: Any, public: PrivateProxyDb
) -> List[Dict[str, Any]]:
    """Turn the compare model rows into pushable name/fact items."""
    raw = _unwrap_tree_model(model)
    if raw is None:
        return []

    items: List[Dict[str, Any]] = []

    for row_iter in _walk(raw):
        try:
            x_type_raw = str(raw.get_value(row_iter, COL_XTYPE) or "").strip()
        except Exception:
            x_type_raw = ""

        x_type = x_type_raw.lower()
        label = str(raw.get_value(row_iter, COL_PROP) or "")

        gr_date = str(raw.get_value(row_iter, COL_GR_DATE) or "")
        gr_val = str(raw.get_value(row_iter, COL_GR_VAL) or "")
        fs_date = str(raw.get_value(row_iter, COL_FS_DATE) or "")
        fs_val = str(raw.get_value(row_iter, COL_FS_VAL) or "")
        xfs_id = str(raw.get_value(row_iter, COL_XFS_ID) or "").strip()

        if x_type in ("primary_name", "name"):
            if not gr_val.strip():
                continue
            if gr_val.strip() == fs_val.strip():
                continue

            items.append(
                {
                    "kind": x_type,
                    "label": label or _("Primary Name"),
                    "fs_id": xfs_id,
                    "gr_val": gr_val,
                    "fs_val": fs_val,
                    "gr_surname": str(raw.get_value(row_iter, COL_XGR2) or "").strip(),
                    "gr_given": str(raw.get_value(row_iter, COL_XFS2) or "").strip(),
                    "create": not bool(xfs_id),
                }
            )
            continue

        if x_type == "fact":
            if not (gr_date.strip() or gr_val.strip()):
                continue
            if gr_date.strip() == fs_date.strip() and gr_val.strip() == fs_val.strip():
                continue
            event_handle = raw.get_value(row_iter, COL_XGR_ID)
            event = (
                public.get_event_from_handle(EventHandle(event_handle))
                if event_handle
                else None
            )
            if not event:
                continue
            fact_type = GRAMPS_TO_GEDCOMX_FACTS.get(int(event.get_type()), "")
            if not fact_type and not xfs_id:
                continue

            items.append(
                {
                    "kind": "fact",
                    "label": label,
                    "fs_id": xfs_id,
                    "gr_date": gr_date,
                    "gr_place": raw.get_value(row_iter, COL_XGR2) or "",
                    "gr_description": raw.get_value(row_iter, COL_XFS2) or "",
                    "gr_val": gr_val,
                    "fs_date": fs_date,
                    "fs_val": fs_val,
                    "fact_type": fact_type,
                    "create": not bool(xfs_id),
                }
            )

    return items


def _collect_note_push_items(
    dbstate: Any, person: Any, session: Any, fsid: str
) -> List[Dict[str, Any]]:
    """Compare Gramps notes to FS notes and build create/update items."""
    fs_notes = fs_sync_core._load_fs_person_notes(session, fsid)
    if fs_notes is None:
        return []
    remaining = {note.id: note for note in fs_notes}
    known = {
        (note.subject, fs_sync_core._normalize_note_text(note.text))
        for note in fs_notes
    }

    items: List[Dict[str, Any]] = []

    note_handles = dict.fromkeys(person.get_note_list() or [])
    for handle in note_handles:
        gr_note = dbstate.db.get_note_from_handle(handle)
        if not gr_note or gr_note.get_privacy():
            continue

        gr_subject = fs_sync_core._gramps_note_title(gr_note)
        gr_text = fs_sync_core._normalize_note_text(
            getattr(gr_note, "get", lambda: "")() or ""
        )
        note_id = fs_sync_core._extract_gramps_note_fsid(gr_note)

        fs_match = remaining.pop(note_id, None) if note_id else None
        if fs_match is None:
            if note_id or (gr_subject, gr_text) in known:
                continue
            if not (gr_subject.strip() or gr_text.strip()):
                continue

            items.append(
                {
                    "kind": "note_create",
                    "label": _("Note: {title}").format(
                        title=gr_subject or _("(untitled)")
                    ),
                    "fs_id": "",
                    "fs_val": _("(missing)"),
                    "gr_val": gr_text or _("(empty)"),
                    "gr_subject": gr_subject,
                    "gr_text": gr_text,
                }
            )
            continue

        fs_subject = getattr(fs_match, "subject", "") or ""
        fs_text = fs_sync_core._normalize_note_text(getattr(fs_match, "text", "") or "")
        fs_id = (getattr(fs_match, "id", "") or "").strip()

        if (
            fs_sync_core._normalize_note_text(gr_text)
            == fs_sync_core._normalize_note_text(fs_text)
            and gr_subject == fs_subject
        ):
            continue

        items.append(
            {
                "kind": "note_update",
                "label": _("Note: {title}").format(
                    title=gr_subject or fs_subject or _("(untitled)")
                ),
                "fs_id": fs_id,
                "fs_val": fs_text or _("(empty)"),
                "gr_val": gr_text or _("(empty)"),
                "gr_subject": gr_subject or fs_subject,
                "gr_text": gr_text,
                "fs_subject": fs_subject,
                "fs_text": fs_text,
            }
        )

    return items


def _collect_source_push_items(
    dbstate: Any, person: Any, session: Any, person_fsid: str
) -> List[Dict[str, Any]]:
    """Collect citations that still need source work on FamilySearch."""
    items: List[Dict[str, Any]] = []

    fs_import = fs_import_mod
    public = PrivateProxyDb(dbstate.db)

    attached_person_sdids: Optional[Set[str]] = None
    if session is not None and person_fsid:
        attached_person_sdids = (
            fs_sync_core._load_attached_person_source_description_ids(
                session, person_fsid
            )
        )

    citation_handles: Set[CitationHandle] = set()
    citation_scope: Dict[str, str] = {}

    for handle in list(person.get_citation_list() or []):
        citation_handles.add(handle)
        citation_scope.setdefault(handle, "person")

    for event_ref in list(person.get_event_ref_list() or []):
        event = public.get_event_from_handle(event_ref.ref)
        if not event:
            continue
        for handle in list(event.get_citation_list() or []):
            citation_handles.add(handle)
            citation_scope.setdefault(handle, "event")

    for family_handle in list(person.get_family_handle_list() or []):
        family = public.get_family_from_handle(family_handle)
        if not family:
            continue

        for handle in list(family.get_citation_list() or []):
            citation_handles.add(handle)
            citation_scope.setdefault(handle, "family")

        for event_ref in list(family.get_event_ref_list() or []):
            event = (
                public.get_event_from_handle(event_ref.ref) if event_ref.ref else None
            )
            if not event:
                continue
            for handle in list(event.get_citation_list() or []):
                citation_handles.add(handle)
                citation_scope.setdefault(handle, "family_event")

    for citation_handle in sorted(citation_handles):
        citation = public.get_citation_from_handle(citation_handle)
        if not citation:
            continue

        scope = citation_scope.get(citation_handle, "person")
        raw_sd_id = fs_sync_core.public_link_id(
            dbstate.db.get_citation_from_handle(citation_handle)
        )
        if raw_sd_id is None:
            continue

        resolved_sd_id = raw_sd_id
        sd_state = "missing"
        is_attached_to_person: Optional[bool] = None

        if raw_sd_id:
            if session is not None:
                resolved_sd_id, sd_state = (
                    fs_sync_core._resolve_active_source_description(session, raw_sd_id)
                )
            else:
                sd_state = "unknown"

            if scope == "person" and attached_person_sdids is not None:
                is_attached_to_person = bool(
                    (raw_sd_id and raw_sd_id in attached_person_sdids)
                    or (resolved_sd_id and resolved_sd_id in attached_person_sdids)
                )

            if sd_state == "unknown" or (
                sd_state in ("ok", "merged") and is_attached_to_person is not False
            ):
                continue

        title = ""
        note_text = ""
        url = ""
        date = ""

        if fs_import is not None and hasattr(fs_import, "IntermediateSource"):
            try:
                source_model = getattr(fs_import, "IntermediateSource")()
                source_model.from_gramps(public, citation)
                title = (getattr(source_model, "citation_title", "") or "").strip()
                note_text = (getattr(source_model, "note_text", "") or "").strip()
                url = (getattr(source_model, "url", "") or "").strip()
                date = str(getattr(source_model, "date", "") or "").strip()
            except Exception:
                pass

        if not title:
            title = (getattr(citation, "page", "") or "").strip()
        if not title:
            title = _("Source from Gramps")

        lines = [title]
        if url:
            lines.append(url)
        if date:
            lines.append(date)
        if note_text:
            lines.append(note_text)

        if raw_sd_id and sd_state == "deleted":
            fs_val = _("(deleted on FamilySearch)")
        elif raw_sd_id and sd_state == "missing":
            fs_val = _("(missing on FamilySearch)")
        elif scope == "person" and raw_sd_id and is_attached_to_person is False:
            fs_val = _("(not attached to this person on FamilySearch)")
        else:
            fs_val = _("(missing)")

        items.append(
            {
                "kind": (
                    "source_link" if sd_state in ("ok", "merged") else "source_create"
                ),
                "source_id": resolved_sd_id,
                "label": _("Source: {title}").format(title=title),
                "fs_val": fs_val,
                "gr_val": "\n".join([entry for entry in lines if entry]),
                "citation_handle": citation_handle,
                "title": title,
                "url": url,
                "note_text": note_text,
                "date": date,
                "old_fs_id": raw_sd_id,
                "fs_state": sd_state,
                "scope": scope,
            }
        )

    return items


def _prompt(
    parent: Gtk.Window, items: List[Dict[str, Any]]
) -> Tuple[str, List[Dict[str, Any]]]:
    """Show the sync picker and return the change message + chosen items."""
    _install_sync_css()

    dialog = Gtk.Dialog(title=_("Sync to FamilySearch"), transient_for=parent)
    dialog.set_modal(True)
    dialog.set_default_size(980, 660)
    _add_style(dialog, "fs-sync-dialog")

    try:
        headerbar = Gtk.HeaderBar()
        headerbar.set_show_close_button(True)
        headerbar.props.title = _("Sync to FamilySearch")
        headerbar.props.subtitle = _("Gramps to FamilySearch")
        dialog.set_titlebar(headerbar)
    except Exception:
        pass

    cancel = dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
    apply_button = dialog.add_button(_("_Apply selected"), Gtk.ResponseType.OK)
    _add_style(apply_button, "suggested-action")
    dialog.set_default_response(Gtk.ResponseType.CANCEL)

    box = dialog.get_content_area()
    box.set_spacing(10)
    box.set_margin_top(10)
    box.set_margin_bottom(10)
    box.set_margin_start(10)
    box.set_margin_end(10)

    intro_wrap = Gtk.EventBox()
    intro_wrap.set_visible_window(True)
    _add_style(intro_wrap, "fs-sync-instruction")

    intro_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    intro_wrap.add(intro_box)

    intro_title = Gtk.Label(label=_("Choose FamilySearch updates"))
    intro_title.set_xalign(0.0)
    _add_style(intro_title, "fs-sync-title")
    intro_box.pack_start(intro_title, False, False, 0)

    intro_body = Gtk.Label(
        label=_(
            "Review each Gramps value before pushing it to FamilySearch. "
            "The default action keeps FamilySearch unchanged and no deletions are performed."
        )
    )
    intro_body.set_xalign(0.0)
    intro_body.set_line_wrap(True)
    intro_box.pack_start(intro_body, False, False, 0)
    box.pack_start(intro_wrap, False, False, 0)

    controls_wrap = Gtk.EventBox()
    controls_wrap.set_visible_window(True)
    _add_style(controls_wrap, "fs-sync-panel")

    controls_grid = Gtk.Grid()
    controls_grid.set_border_width(10)
    controls_grid.set_column_spacing(8)
    controls_grid.set_row_spacing(8)
    controls_wrap.add(controls_grid)

    message_label = Gtk.Label.new_with_mnemonic(_("Change _message:"))
    message_label.set_xalign(0.0)
    controls_grid.attach(message_label, 0, 0, 2, 1)

    change_entry = Gtk.Entry()
    message_label.set_mnemonic_widget(change_entry)
    change_entry.set_hexpand(True)
    change_entry.set_text(_("Updated from Gramps"))
    change_entry.set_width_chars(10)
    controls_grid.attach(change_entry, 0, 1, 2, 1)

    select_all = Gtk.Button.new_with_mnemonic(_("Select a_ll"))
    select_none = Gtk.Button.new_with_mnemonic(_("Select _none"))
    for control in (select_all, select_none, change_entry, apply_button, cancel):
        control.set_size_request(-1, 44)
    selected_label = Gtk.Label()
    selected_label.set_xalign(1.0)
    _add_style(selected_label, "fs-sync-selected-count")

    controls_grid.attach(select_all, 0, 2, 1, 1)
    controls_grid.attach(select_none, 1, 2, 1, 1)
    controls_grid.attach(selected_label, 0, 3, 2, 1)
    box.pack_start(controls_wrap, False, False, 0)

    legend = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    _add_style(legend, "fs-sync-legend")
    legend.pack_start(_sync_pill(_("Different"), "fs-different"), False, False, 0)
    legend.pack_start(
        _sync_pill(_("Only in Gramps"), "fs-only-gramps"), False, False, 0
    )
    legend.pack_start(_sync_pill(_("Needs attention"), "fs-critical"), False, False, 0)
    legend_hint = Gtk.Label(
        label=_("Use the Action column to choose what FamilySearch receives.")
    )
    legend_hint.set_xalign(1.0)
    legend.pack_end(legend_hint, True, True, 0)
    box.pack_start(legend, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_hexpand(True)
    scroll.set_vexpand(True)
    scroll.set_min_content_height(132)
    box.pack_start(scroll, True, True, 0)

    list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    _add_style(list_box, "fs-sync-list")
    scroll.add(list_box)

    field_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)
    fs_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)
    gr_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)
    action_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)

    def configure_cell(
        widget: Gtk.Widget,
        group: Gtk.SizeGroup,
        width: int,
        max_width: int,
    ) -> None:
        """
        Align a cell across independent row grids.

        :param widget: The cell widget.
        :type widget: :py:class:`Gtk.Widget`
        :param group: The size group that aligns the column.
        :type group: :py:class:`Gtk.SizeGroup`
        :param width: Suggested label width in characters.
        :type width: int
        :param max_width: Maximum wrapping width in characters.
        :type max_width: int
        :returns: ``None``.
        :rtype: None
        """
        group.add_widget(widget)
        if isinstance(widget, Gtk.Label):
            widget.set_width_chars(width)
            widget.set_max_width_chars(max_width)

    header_wrap = Gtk.EventBox()
    header_wrap.set_visible_window(True)
    _add_style(header_wrap, "fs-sync-header")

    header_grid = Gtk.Grid()
    header_grid.set_border_width(8)
    header_grid.set_column_spacing(12)
    header_wrap.add(header_grid)
    list_box.pack_start(header_wrap, False, False, 0)

    headings = (
        (_("Field"), field_group, 24, 30),
        (_("FamilySearch"), fs_group, 24, 34),
        (_("Gramps"), gr_group, 34, 48),
        (_("Action"), action_group, 18, 22),
    )
    for column, (heading, group, width, max_width) in enumerate(headings):
        label = _sync_label(heading, "fs-sync-heading")
        configure_cell(label, group, width, max_width)
        header_grid.attach(label, column, 0, 1, 1)

    combos: List[Gtk.ComboBoxText] = []
    effective_items: List[Dict[str, Any]] = []
    rows: list[tuple[Gtk.Grid, Gtk.Label, Gtk.Label, Gtk.Label, Gtk.ComboBoxText]] = []

    def fmt(entry: dict[str, Any], side: str) -> str:
        """Show the date as well as the value, including date-only changes."""
        text = "\n".join(
            str(entry[key]).strip()
            for key in (side + "_date", side + "_val")
            if entry.get(key)
        )
        return text if text else _("(empty)")

    for item in items:
        kind = str(item.get("kind") or "")
        status = _sync_item_status(item)

        row_wrap = Gtk.EventBox()
        row_wrap.set_visible_window(True)
        _add_style(row_wrap, "fs-sync-row", "fs-sync-row-" + status)

        row_grid = Gtk.Grid()
        row_grid.set_column_spacing(12)
        row_grid.set_row_spacing(4)
        row_grid.set_border_width(8)
        row_wrap.add(row_grid)

        field_label = _sync_label(str(item.get("label") or ""), "fs-sync-field")
        configure_cell(field_label, field_group, 24, 30)

        fs_label = _sync_label(fmt(item, "fs"), "fs-sync-value")
        configure_cell(fs_label, fs_group, 24, 34)

        gr_label = _sync_label(fmt(item, "gr"), "fs-sync-value")
        configure_cell(gr_label, gr_group, 34, 48)

        combo = Gtk.ComboBoxText()
        combo.set_size_request(-1, 44)
        combo.get_accessible().set_name(_("Action for %s") % item["label"])
        combo.get_accessible().set_description(
            _("FamilySearch: %(remote)s. Gramps: %(local)s.")
            % {"remote": fs_label.get_text(), "local": gr_label.get_text()}
        )
        combo.append_text(_("Keep FamilySearch"))
        combo.append_text(_sync_item_action(kind))
        combo.set_active(0)
        combo.set_tooltip_text(
            _("Choose whether to keep FamilySearch or push this Gramps value.")
        )
        configure_cell(combo, action_group, 18, 22)

        row_grid.attach(field_label, 0, 0, 1, 1)
        row_grid.attach(fs_label, 1, 0, 1, 1)
        row_grid.attach(gr_label, 2, 0, 1, 1)
        row_grid.attach(combo, 3, 0, 1, 1)
        list_box.pack_start(row_wrap, False, False, 0)

        combos.append(combo)
        effective_items.append(item)
        rows.append((row_grid, field_label, fs_label, gr_label, combo))

    compact: bool | None = None

    def cb_reflow(_widget: Gtk.Widget, allocation: Gdk.Rectangle) -> None:
        """Stack labelled values without moving focus or discarding any decisions."""
        nonlocal compact
        narrow = allocation.width < max(header_grid.get_preferred_width()[0] + 32, 850)
        if narrow == compact:
            return
        compact = narrow
        legend.set_visible(not narrow)
        header_wrap.set_visible(not narrow)
        for group in (field_group, fs_group, gr_group, action_group):
            group.set_mode(
                Gtk.SizeGroupMode.NONE if narrow else Gtk.SizeGroupMode.HORIZONTAL
            )
        for entry, cells in zip(effective_items, rows):
            grid, field, remote, local, action = cells
            for column, cell in enumerate((field, remote, local, action)):
                grid.child_set_property(cell, "left-attach", 0 if narrow else column)
                grid.child_set_property(cell, "top-attach", column if narrow else 0)
                if isinstance(cell, Gtk.Label):
                    cell.set_width_chars(1 if narrow else headings[column][2])
                    cell.set_hexpand(narrow)
            for label, side, prefix in (
                (remote, "fs", _("FamilySearch: %s")),
                (local, "gr", _("Gramps: %s")),
            ):
                value = fmt(entry, side)
                label.set_text(prefix % value if narrow else value)

    scroll.connect("size-allocate", cb_reflow)

    bulk_change = False

    def cb_update_selected_count(*_args: Any) -> None:
        """
        Refresh the selected-row counter.

        :returns: ``None``.
        :rtype: None
        """
        if bulk_change:
            return
        selected = sum(1 for combo in combos if combo.get_active() == 1)
        apply_button.set_sensitive(selected > 0)
        selected_label.set_text(
            _("%(selected)d of %(total)d selected")
            % {"selected": selected, "total": len(combos)}
        )

    for combo in combos:
        combo.connect("changed", cb_update_selected_count)

    def set_all(apply_changes: bool) -> None:
        """
        Apply the same action to all rows.

        :param apply_changes: Whether every row should be selected for push.
        :type apply_changes: bool
        :returns: ``None``.
        :rtype: None
        """
        nonlocal bulk_change
        bulk_change = True
        try:
            for combo in combos:
                combo.set_active(int(apply_changes))
        finally:
            bulk_change = False
        cb_update_selected_count()

    select_all.connect("clicked", lambda *_: set_all(True))
    select_none.connect("clicked", lambda *_: set_all(False))
    cb_update_selected_count()

    dialog.show_all()
    try:
        run: Callable[[], int] = dialog.run
        if run() != Gtk.ResponseType.OK:
            return "", []
        return change_entry.get_text().strip(), [
            item
            for item, combo in zip(effective_items, combos)
            if combo.get_active() == 1
        ]
    finally:
        dialog.destroy()


def _reviewed_headers(session: Any, fsid: str, remote: Any) -> dict[str, str]:
    """Keep the reviewed revision instead of adopting a newer HEAD response."""
    expected: dict[str, str] = {}
    etag = getattr(remote, "_etag", None)
    modified = getattr(remote, "_last_modified", None)
    if etag:
        expected["If-Match"] = etag
    if modified:
        expected["If-Unmodified-Since"] = formatdate(modified, usegmt=True)
    target, response = fs_sync_core._head_person(session, fsid)
    if target != fsid or fs_sync_core._response_status(response) not in (200, 204):
        raise ValidationError(_("The FamilySearch link could not be confirmed."))
    headers = fs_sync_core._response_headers(response)
    if (
        not expected
        or (etag and etag != (headers.get("ETag") or headers.get("Etag")))
        or (
            modified and expected["If-Unmodified-Since"] != headers.get("Last-Modified")
        )
    ):
        raise ValidationError(_("The FamilySearch revision could not be confirmed."))
    return expected


def _choose_updates(
    db: Any, parent: Any, items: list[dict[str, Any]]
) -> tuple[str, list[dict[str, Any]]]:
    """Discard a modal review if a related record may have changed meanwhile."""
    changed = False

    def cb_changed(*args: Any) -> None:
        """Notice edits, removals and rebuilt indexes while GTK processes input."""
        nonlocal changed
        changed = True

    with ExitStack() as watches:
        for kind in (
            "person",
            "family",
            "event",
            "place",
            "citation",
            "source",
            "note",
            "media",
        ):
            for operation in ("add", "update", "delete", "rebuild"):
                key = db.connect(f"{kind}-{operation}", cb_changed)
                watches.callback(db.disconnect, key)
        message, chosen = _prompt(parent, items)
    if chosen and changed:
        raise ValidationError(_("Local data changed during review."))
    return message, chosen


def sync_to_familysearch(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Any,
    session: Any,
    parent: Any,
    editor: Any = None,
) -> None:
    """Review public differences and submit them only under the approved identity."""
    try:
        if not (
            getattr(session, "logged", False)
            or getattr(session, "access_token", None)
            or getattr(session, "connected", False)
        ):
            WarningDialog(_("Not connected to FamilySearch."), parent=parent)
            return
        db = dbstate.db
        handle = fs_sync_core._person_handle(person)
        saved = db.get_person_from_handle(handle) if handle and db.is_open() else None
        if not saved or db.readonly:
            WarningDialog(
                _("Save this person in a writable tree first."), parent=parent
            )
            return
        edited = _live_editor_person(saved, editor)
        fsid_raw = fs_sync_core.basic_export_id(edited)
        if not fsid_raw or fsid_raw != fs_sync_core.basic_export_id(saved):
            WarningDialog(
                _(
                    "Review the person's privacy and save a single public FamilySearch link first."
                ),
                parent=parent,
            )
            return
        require_website_writes()
        _bind_global_session(session)
        lifecycle.bind_context(session, db)
        generation = lifecycle.generation
        epoch = getattr(session, "authorization_epoch", None)
        saved_revision = deepcopy(saved.serialize())
        edited_revision = deepcopy(edited.serialize())

        def require_current() -> None:
            """Bind each operation to the same tree, account and saved and edited person."""
            if (
                dbstate.db is not db
                or not db.is_open()
                or db.readonly
                or fs_tree_mod._fs_session is not session
                or generation != lifecycle.generation
                or epoch != getattr(session, "authorization_epoch", None)
            ):
                raise ValidationError(_("The tree or account changed during review."))
            latest = db.get_person_from_handle(handle)
            if (
                not latest
                or latest.serialize() != saved_revision
                or _live_editor_person(latest, editor).serialize() != edited_revision
            ):
                raise ValidationError(_("The reviewed person changed."))
            require_website_writes()
            lifecycle.check_connection(session)

        fsid, state = fs_sync_core._resolve_active_person(session, fsid_raw)
        if state not in ("ok", "merged") or not fsid:
            WarningDialog(
                _(
                    "The FamilySearch person could not be verified. Check the saved ID and connection before sending changes."
                ),
                parent=parent,
            )
            return
        require_current()
        _prime_person_cache(session, fsid, force=True)
        remote = deserialize.Person.index.get(fsid)
        if remote is None or remote.id != fsid:
            WarningDialog(
                _("FamilySearch person could not be loaded from the API."),
                parent=parent,
            )
            return
        public = sanitize_person(db, edited)
        compare_model = _make_overview_model()
        public_db = PrivateProxyDb(db)
        compare_fs_to_gramps(
            remote, public, public_db, model=compare_model, persist=False
        )
        items = _collect_overview_push_items(compare_model, public_db)
        require_current()
        if public.get_note_list():
            items.extend(_collect_note_push_items(dbstate, public, session, fsid))
        items.extend(_collect_source_push_items(dbstate, public, session, fsid))
        items.extend(fs_sync_core._collect_memory_push_items(dbstate, public))
        if not items:
            WarningDialog(
                _("No public differences could be confirmed for upload."), parent=parent
            )
            return
        require_current()
        change_message, chosen = _choose_updates(db, parent, items)
        if not chosen:
            return
        require_current()
        headers = _reviewed_headers(session, fsid, remote)
        require_current()
        overview = [
            item for item in chosen if item["kind"] in ("primary_name", "name", "fact")
        ]
        payload = fs_sync_core._build_person_payload(fsid, overview, change_message)
        update = payload["persons"][0]
        if len(update.get("names", [])) + len(update.get("facts", [])) != len(overview):
            WarningDialog(
                _(
                    "Some selected facts could not be converted. Review the selection before sending."
                ),
                parent=parent,
            )
            return

        sources = [
            item for item in chosen if item["kind"] in ("source_create", "source_link")
        ]
        references: dict[str, dict[str, Any]] = {}
        for item in sources:
            require_current()
            citation = db.get_citation_from_handle(item["citation_handle"])
            if (
                not citation
                or fs_sync_core.public_link_id(citation) != item["old_fs_id"]
            ):
                raise ValidationError(_("The reviewed source changed."))
            if item["kind"] == "source_link":
                identifier, status = fs_sync_core._resolve_active_source_description(
                    session, item["source_id"]
                )
                if status != "ok" or identifier != item["source_id"]:
                    raise ValidationError(_("The linked source changed."))
            else:
                title = item["title"]
                citation_text = title
                if item["date"]:
                    citation_text += f" ({item['date']})"
                if item["note_text"]:
                    citation_text += "\n" + item["note_text"]
                created = fs_sync_core._create_source_description(
                    session, title, citation_text, item["url"], change_message
                )
                if not created:
                    WarningDialog(
                        _(
                            "Source creation was not confirmed. Check FamilySearch before sending again."
                        ),
                        parent=parent,
                    )
                    return
                identifier = created
                require_current()
                latest = db.get_citation_from_handle(item["citation_handle"])
                if not latest or latest.serialize() != citation.serialize():
                    raise ValidationError(_("The reviewed source changed."))
                fs_utilities.link_gramps_fs_id(db, latest, identifier)
            references[identifier] = fs_sync_core._build_source_ref(
                session, identifier, [], change_message
            )
        if references:
            update["sources"] = list(references.values())

        if overview or references:
            require_current()
            response = fs_sync_core._session_post_json(
                session, f"/platform/tree/persons/{fsid}", payload, headers=headers
            )
            if fs_sync_core._response_status(response) not in (200, 201, 204):
                WarningDialog(
                    _("FamilySearch did not confirm the person update. %s")
                    % fs_sync_core._err_text(response),
                    parent=parent,
                )
                return

        notes = fs_sync_core._build_notes_payload(fsid, chosen, change_message)
        if notes:
            require_current()
            response = fs_sync_core._session_post_json(
                session, f"/platform/tree/persons/{fsid}/notes", notes
            )
            if fs_sync_core._response_status(response) not in (200, 201, 204):
                WarningDialog(
                    _("FamilySearch did not confirm the notes. %s")
                    % fs_sync_core._err_text(response),
                    parent=parent,
                )
                return

        for item in chosen:
            if item["kind"] != "memory_create":
                continue
            require_current()
            media = db.get_media_from_handle(item["media_handle"])
            if (
                not media
                or fs_sync_core.public_link_id(media) != ""
                or fs_sync_core._resolve_media_path(db, media) != item["file_path"]
            ):
                raise ValidationError(_("The selected attachment changed."))
            memory_id, _reference, error = fs_sync_core._upload_person_memory(
                session,
                fsid,
                item["file_path"],
                title=item["title"],
                description=item["description"],
                filename=item["filename"],
                person_name=name_displayer.display(public),
                artifact_type=item["artifact_type"],
                file_revision=item["file_revision"],
            )
            if not memory_id:
                WarningDialog(_("Memory upload stopped. %s") % error, parent=parent)
                return
            require_current()
            latest = db.get_media_from_handle(item["media_handle"])
            if not latest or latest.serialize() != media.serialize():
                raise ValidationError(_("The selected attachment changed."))
            fs_utilities.link_gramps_fs_id(db, latest, memory_id)

        require_current()
        if fsid != fsid_raw:
            fs_utilities.link_gramps_fs_id(db, saved, fsid)
        _prime_person_cache(session, fsid, force=True)
        WarningDialog(_("FamilySearch updated successfully."), parent=parent)
    except ValidationError:
        WarningDialog(
            _(
                "The review is no longer valid. Check the tree, account, write permission and current FamilySearch record before trying again."
            ),
            parent=parent,
        )
    except Exception:
        WarningDialog(
            _(
                "FamilySearch sync stopped. Check which changes reached FamilySearch before sending again."
            ),
            parent=parent,
        )


def _export_picker_dialog(
    parent: Gtk.Window | None, db: Any, me: Person, session: Any
) -> tuple[bool, bool, bool, list[PersonHandle]] | None:
    """Show export picker for the main person + close relatives."""
    parents, spouses, children, _families = fs_sync_core._collect_relatives(db, me)

    dialog = Gtk.Dialog(title=_("Export to FamilySearch (basic)"), transient_for=parent)
    dialog.set_modal(True)
    dialog.set_default_size(760, 520)
    dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
    dialog.add_button(_("_Export"), Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.CANCEL)

    box = dialog.get_content_area()
    box.set_border_width(10)
    box.set_spacing(8)

    info = Gtk.Label()
    info.set_xalign(0.0)
    info.set_line_wrap(True)
    info.set_markup(
        _(
            "<b>Create missing people on FamilySearch and link relationships.</b>\n"
            "Creation sends the saved primary name, gender and public birth and death facts. "
            "Selected groups also link existing people. Untick a group to exclude it.\n"
            "<i>Private records and unverified links cannot be created. No deletions.</i>"
        )
    )
    box.pack_start(info, False, False, 0)

    info.set_max_width_chars(64)
    chk_parents = Gtk.CheckButton.new_with_mnemonic(_("Include _parents"))
    chk_spouses = Gtk.CheckButton.new_with_mnemonic(_("Include _spouses"))
    chk_children = Gtk.CheckButton.new_with_mnemonic(_("Include c_hildren"))

    chk_parents.set_active(True)
    chk_spouses.set_active(True)
    chk_children.set_active(True)

    groups = (chk_parents, chk_spouses, chk_children)
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    for group in groups:
        group.set_size_request(-1, 44)
        row.pack_start(group, False, False, 0)
    box.pack_start(row, False, False, 0)

    box.pack_start(
        Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0
    )

    store = Gtk.ListStore(bool, str, str, bool, int, bool)

    def display_label(prefix: str, person_obj: Person) -> tuple[str, bool]:
        """Do not look up or offer to recreate a protected or ambiguous link."""
        raw_fsid = fs_sync_core.basic_export_id(person_obj)
        if raw_fsid is None:
            return prefix + _("Private record or link requiring review"), True
        try:
            name = str(name_displayer.display(person_obj) or "")
        except Exception:
            name = _("(person)")

        if not raw_fsid:
            return f"{prefix}{name}", False

        resolved, state = fs_sync_core._resolve_active_person(session, raw_fsid)

        if state == "ok":
            return f"{prefix}{name}  [{raw_fsid}]", True
        if state == "merged":
            return f"{prefix}{name}  [{raw_fsid} → {resolved or raw_fsid}]", True
        if state == "deleted":
            return (
                f"{prefix}{name}  [{raw_fsid}; " + _("deleted on FamilySearch") + "]",
                False,
            )
        if state == "missing":
            return (
                f"{prefix}{name}  [{raw_fsid}; " + _("not found on FamilySearch") + "]",
                False,
            )

        return f"{prefix}{name}  [{raw_fsid}; " + _("status unknown") + "]", True

    me_label, me_has_active = display_label(_("This person: "), me)
    store.append([not me_has_active, me_label, me.handle, me_has_active, -1, True])

    def add_handles(title: str, handles: list[PersonHandle], group_index: int) -> None:
        """Keep the scope of each row independent of its creation status."""
        for handle in handles:
            person_obj = db.get_person_from_handle(handle)
            if not person_obj:
                continue

            label, has_active = display_label(f"{title}: ", person_obj)
            store.append([not has_active, label, handle, has_active, group_index, True])

    add_handles(_("Parent"), parents, 0)
    add_handles(_("Spouse"), spouses, 1)
    add_handles(_("Child"), children, 2)

    treeview = Gtk.TreeView(model=store)
    treeview.get_accessible().set_name(_("People to export to FamilySearch"))
    summary = Gtk.Label(xalign=0.0)
    summary.set_line_wrap(True)

    def selected() -> list[PersonHandle]:
        """Return each eligible identity once, even across repeated family roles."""
        return list(
            dict.fromkeys(
                PersonHandle(item[2])
                for item in store
                if item[0] and not item[3] and item[5] and item[2]
            )
        )

    def refresh_count() -> None:
        """Distinguish creation count from relationship updates."""
        summary.set_text(_("People selected for creation: %d") % len(selected()))

    def cb_scope_changed(_button: Gtk.CheckButton) -> None:
        """Deselect excluded rows without restoring prior consent when re-enabled."""
        for item in store:
            included = item[4] < 0 or groups[item[4]].get_active()
            item[5] = included
            if not included:
                item[0] = False
        refresh_count()

    for group in groups:
        group.connect("toggled", cb_scope_changed)
    try:
        treeview.set_headers_visible(True)
        treeview.set_rules_hint(True)
    except Exception:
        pass

    toggle_renderer = Gtk.CellRendererToggle()
    toggle_renderer.set_fixed_size(44, 44)

    def cb_toggle_create(_renderer: Gtk.CellRendererToggle, path: str) -> None:
        """Do not offer to recreate linked or unverified people."""
        row_data = store[path]
        if not row_data[3] and row_data[5]:
            row_data[0] = not row_data[0]
            refresh_count()

    toggle_renderer.connect("toggled", cb_toggle_create)
    create_column = Gtk.TreeViewColumn(_("Create"), toggle_renderer, active=0)

    def cb_create_state(
        _column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRenderer,
        model: Gtk.TreeModel,
        iterator: Gtk.TreeIter,
        _data: object,
    ) -> None:
        """Announce unavailable creation options to keyboard and screen reader users."""
        enabled = not model.get_value(iterator, 3) and model.get_value(iterator, 5)
        renderer.set_property("sensitive", enabled)
        renderer.set_property("activatable", enabled)

    create_column.set_cell_data_func(toggle_renderer, cb_create_state, None)
    treeview.append_column(create_column)

    text_renderer = Gtk.CellRendererText()
    treeview.append_column(
        Gtk.TreeViewColumn(_("Person"), text_renderer, text=1, sensitive=5)
    )

    button_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    btn_missing = Gtk.Button.new_with_mnemonic(_("Select all _missing"))
    btn_none = Gtk.Button.new_with_mnemonic(_("Select _none"))

    def cb_select(_button: Gtk.Button, active: bool) -> None:
        """Restrict bulk selection to available rows in the included groups."""
        for row_data in store:
            row_data[0] = active and not row_data[3] and row_data[5]
        refresh_count()

    btn_missing.connect("clicked", cb_select, True)
    btn_none.connect("clicked", cb_select, False)
    button_row.pack_start(btn_missing, False, False, 0)
    button_row.pack_start(btn_none, False, False, 0)
    box.pack_start(button_row, False, False, 0)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_hexpand(True)
    scroll.set_vexpand(True)
    scroll.add(treeview)
    box.pack_start(scroll, True, True, 0)
    box.pack_start(summary, False, False, 0)
    refresh_count()

    def cb_allocate(_widget: Gtk.Widget, allocation: Gdk.Rectangle) -> None:
        """Stack the controls when the translated labels no longer fit."""
        for controls in (row, button_row):
            children = controls.get_children()
            width = (
                sum(child.get_preferred_width()[1] for child in children)
                + (len(children) - 1) * controls.get_spacing()
            )
            orientation = (
                Gtk.Orientation.VERTICAL
                if width > allocation.width
                else Gtk.Orientation.HORIZONTAL
            )
            if controls.get_orientation() != orientation:
                controls.set_orientation(orientation)

    for control in (btn_missing, btn_none):
        control.set_size_request(-1, 44)
    row.set_orientation(Gtk.Orientation.VERTICAL)
    button_row.set_orientation(Gtk.Orientation.VERTICAL)
    box.connect("size-allocate", cb_allocate)

    dialog.show_all()
    run: Callable[[], int] = dialog.run
    try:
        if run() != Gtk.ResponseType.OK:
            return None
        return (
            chk_parents.get_active(),
            chk_spouses.get_active(),
            chk_children.get_active(),
            selected(),
        )
    finally:
        dialog.destroy()


def export_basic_people_to_familysearch(
    dbstate: Any,
    uistate: Any,
    track: Any,
    person: Any,
    session: Any,
    parent: Any,
    editor: Any = None,
) -> None:
    """Create only reviewed people and link confirmed identities in their native roles."""
    try:
        if not (
            getattr(session, "logged", False)
            or getattr(session, "access_token", None)
            or getattr(session, "connected", False)
        ):
            WarningDialog(_("Not connected to FamilySearch."), parent=parent)
            return

        db = dbstate.db
        me_handle = fs_sync_core._person_handle(person)

        if not me_handle:
            WarningDialog(_("Please save this person first."), parent=parent)
            return

        me = db.get_person_from_handle(me_handle)
        if not me:
            WarningDialog(
                _("Could not resolve this person from the database."), parent=parent
            )
            return

        if fs_sync_core.basic_export_id(me) is None or db.readonly:
            WarningDialog(
                _(
                    "Choose a public person with an unambiguous link in a writable tree."
                ),
                parent=parent,
            )
            return
        require_website_writes()
        _bind_global_session(session)
        lifecycle.bind_context(session, db)
        generation = lifecycle.generation
        epoch = getattr(session, "authorization_epoch", None)

        def current() -> bool:
            """Stop this review if its tree or signed-in account changes."""
            return (
                dbstate.db is db
                and db.is_open()
                and not db.readonly
                and generation == lifecycle.generation
                and epoch == getattr(session, "authorization_epoch", None)
            )

        def revision(record: Person) -> tuple[object, ...]:
            """Include the referenced vital events, not just their handles."""
            return (
                deepcopy(record.serialize()),
                fs_sync_core._birth_death_facts(db, record),
            )

        parents, spouses, children, family_handles = fs_sync_core._collect_relatives(
            db, me
        )
        selected_children = set(children)
        reviewed = {
            handle: revision(record)
            for handle in dict.fromkeys([me.handle, *parents, *spouses, *children])
            if (record := db.get_person_from_handle(handle)) is not None
            and fs_sync_core.basic_export_id(record) is not None
        }
        parents_family_handle = me.get_main_parents_family_handle()
        families = list(family_handles)
        if parents and parents_family_handle:
            families.append(parents_family_handle)
        family_revisions = {
            handle: deepcopy(db.get_family_from_handle(handle).serialize())
            for handle in families
        }
        picked = _export_picker_dialog(parent, db, me, session)
        if picked is None:
            return
        do_parents, do_spouses, do_children, create_handles = picked
        scope = {me.handle: None}
        for enabled, relatives in (
            (do_parents, parents),
            (do_spouses, spouses),
            (do_children, children),
        ):
            if enabled:
                scope.update(dict.fromkeys(relatives))
        to_create = set(create_handles).intersection(scope)
        handle_to_fsid: dict[PersonHandle, str] = {}
        change_message = _("Created from Gramps")
        changed = _(
            "The tree, account or reviewed records changed. Check existing FamilySearch changes and review the export again."
        )
        if not current() or any(
            (saved := db.get_family_from_handle(handle)) is None
            or saved.serialize() != snapshot
            for handle, snapshot in family_revisions.items()
        ):
            WarningDialog(changed, parent=parent)
            return
        for handle in scope:
            if handle not in reviewed:
                continue
            candidate = db.get_person_from_handle(handle)
            if not candidate or revision(candidate) != reviewed[handle]:
                WarningDialog(changed, parent=parent)
                return
        created_any = False
        attempted_relationships = False
        for handle in scope:
            if handle not in reviewed:
                continue
            if not current():
                WarningDialog(changed, parent=parent)
                return
            person_obj = db.get_person_from_handle(handle)
            if not person_obj or revision(person_obj) != reviewed[handle]:
                WarningDialog(changed, parent=parent)
                return
            raw_fsid = fs_sync_core.basic_export_id(person_obj)
            if raw_fsid is None:
                continue
            identifier = ""
            if raw_fsid:
                resolved, state = fs_sync_core._resolve_active_person(session, raw_fsid)
                if not current():
                    WarningDialog(changed, parent=parent)
                    return
                if state in ("ok", "merged"):
                    identifier = resolved
                elif state not in ("deleted", "missing") and handle in to_create:
                    WarningDialog(
                        _(
                            "The existing link could not be verified. Check FamilySearch before creating a new person."
                        ),
                        parent=parent,
                    )
                    return
            if not identifier:
                if handle not in to_create:
                    continue
                identifier = (
                    fs_sync_core._fs_create_person_basic(
                        session, db, person_obj, change_message
                    )
                    or ""
                )
                if not identifier:
                    WarningDialog(
                        _(
                            "FamilySearch did not confirm creation. Check the website for the person before trying again."
                        ),
                        parent=parent,
                    )
                    return
                created_any = True
            if not current():
                WarningDialog(changed, parent=parent)
                return
            if identifier != raw_fsid:
                latest = db.get_person_from_handle(handle)
                if not latest or revision(latest) != reviewed[handle]:
                    WarningDialog(changed, parent=parent)
                    return
                with DbTxn(_("FamilySearch: Save confirmed person link"), db):
                    fs_utilities.link_gramps_fs_id(db, latest, identifier)
            handle_to_fsid[handle] = identifier

        me_fsid = handle_to_fsid.get(me.handle, "")

        rel_errors: List[str] = []

        if (
            me_fsid
            and do_parents
            and parents_family_handle
            and any(handle in handle_to_fsid for handle in parents)
        ):
            family = db.get_family_from_handle(parents_family_handle)
            if (
                not current()
                or not family
                or family.serialize() != family_revisions[parents_family_handle]
            ):
                WarningDialog(changed, parent=parent)
                return
            attempted_relationships = True
            ok, err = fs_sync_core._post_family_child(
                session, family, me.handle, handle_to_fsid, change_message
            )
            if not ok:
                rel_errors.append(_("Parent link: %s") % err)

        if me_fsid and (do_spouses or do_children):
            for family_handle in family_handles:
                family = db.get_family_from_handle(family_handle)
                if (
                    not current()
                    or not family
                    or family.serialize() != family_revisions[family_handle]
                ):
                    WarningDialog(changed, parent=parent)
                    return

                spouse_handle = fs_sync_core._family_other_parent_handle(
                    family, me.handle
                )
                spouse_fsid = (
                    handle_to_fsid.get(spouse_handle, "")
                    if do_spouses and spouse_handle
                    else ""
                )

                if do_spouses and spouse_fsid:
                    attempted_relationships = True
                    ok, err = fs_sync_core._post_couple_relationship(
                        session, me_fsid, spouse_fsid, change_message
                    )
                    if not ok:
                        rel_errors.append(_("Partner link: %s") % err)

                if do_children:
                    identifiers = {me.handle: me_fsid}
                    if spouse_handle and spouse_fsid:
                        identifiers[spouse_handle] = spouse_fsid
                    child_links = fs_sync_core._family_children(family)
                    for child_handle in child_links:
                        if child_handle not in selected_children:
                            continue

                        child_fsid = handle_to_fsid.get(child_handle, "")
                        if not child_fsid:
                            continue

                        if not current():
                            WarningDialog(changed, parent=parent)
                            return
                        attempted_relationships = True
                        ok, err = fs_sync_core._post_family_child(
                            session,
                            family,
                            child_handle,
                            {**identifiers, child_handle: child_fsid},
                            change_message,
                            children=child_links,
                        )
                        if not ok:
                            rel_errors.append(_("Child link: %s") % err)

        if rel_errors:
            WarningDialog(
                _("Some relationships were not confirmed on FamilySearch:\n\n%s")
                % "\n".join(rel_errors[:12]),
                parent=parent,
            )

        if me_fsid:
            try:
                _prime_person_cache(session, me_fsid, force=True)
            except Exception:
                pass

        if rel_errors:
            return
        if created_any:
            WarningDialog(
                _("Export complete: created people on FamilySearch."),
                parent=parent,
            )
        elif attempted_relationships:
            WarningDialog(
                _(
                    "Export complete: no new people were created; relationships were attempted."
                ),
                parent=parent,
            )
        else:
            WarningDialog(_("Nothing was exported."), parent=parent)

    except Exception:
        WarningDialog(
            _(
                "FamilySearch export stopped. Check for people and relationships already created before trying again."
            ),
            parent=parent,
        )
