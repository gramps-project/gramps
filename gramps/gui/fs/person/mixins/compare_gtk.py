#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2023-2026  Gabriel Rios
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

# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, replace
from copy import deepcopy
import logging
import os
import re
from typing import Any, Callable, ClassVar, Optional, TYPE_CHECKING, cast

LOG = logging.getLogger(__name__)

from gi.repository import Gtk, Gdk, GdkPixbuf, GLib

from gramps.gen.const import DATA_DIR, GRAMPS_LOCALE as glocale
from gramps.gen.config import config
from gramps.gen.fs import lifecycle
from gramps.gen.fs.policy import mark_transaction_origin
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.research import CitationTarget
from gramps.gen.types import AnyHandle, EventHandle
from gramps.gui.dialog import OkDialog, QuestionDialog2, WarningDialog
from gramps.gui.listmodel import ListModel, NOSORT, COLOR, TOGGLE
from gramps.gui.utils import ProgressMeter
from gramps.gui.recordworkspace import person_avatar, person_lifespan
from gramps.gui.integrationstatus import provider_icon
from gramps.gui.hintscreening import HintReview
from gramps.gen.fs.hints import (
    incoming_record,
    local_record,
    review_history,
    save_local_receipt,
    transaction_receipt,
    require_review_open,
)
from gramps.gui.fs.sourceinspector import (
    SourceInspector,
    media_attachments,
    media_reference_card,
    source_text,
    source_url,
    value_label,
)
from gramps.gui.fs.sourceselection import IncomingEventTarget, SourceSelection
from gramps.gen.lib import (
    Event,
    EventRef,
    EventRoleType,
    EventType,
    Name,
    Note,
    NoteType,
    Person,
    StyledText,
    StyledTextTag,
    StyledTextTagType,
)

from gramps.gen.fs import tree
from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs.compare import compare_fs_to_gramps
from gramps.gen.fs.compare.comparators import (
    compare_fact,
    compare_gender,
    compare_names,
    compare_other_facts,
    compare_parents,
    compare_spouses,
)
from gramps.gen.fs.compare.formatters import person_dates_str
import gramps.gen.fs.fs_import as fs_import
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.fs_import.media import MediaBatch
from gramps.gen.fs.fs_import.review import (
    ImportCacheSnapshot,
    ReviewedRelationshipImporter,
    apply_event_fields,
    fact_type,
    provider_review_state,
    relationship_identity,
    review_value,
)

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext


@dataclass
class _FSMergeRow:
    """One selectable FamilySearch-to-Gramps merge row."""

    status: str
    section: str
    field: str
    gramps_date: str
    gramps_value: str
    fs_date: str
    fs_value: str
    selected: bool
    selectable: bool
    kind: str
    gr_handle: str
    fs_id: str
    gr_extra: str
    fs_extra: str
    field_key: str = ""
    relative_state: Any = None


class CompareGtkMixin:
    fs_Tree: ClassVar[Any] = None
    _UI: ClassVar[dict[str, str]] = {}

    # Provided by the owning instance (tool/window) at runtime:
    dbstate: Any
    uistate: Any

    if TYPE_CHECKING:
        from gramps.gen.lib import Person as _GrPerson

        def get_active(self, category: str) -> Any:
            """Describe the owning controller's active-record callback."""
            raise NotImplementedError

        def _toggle_noop(self, *args: Any, **kwargs: Any) -> None: ...

        def _ensure_person_cached(
            self, fsid: str, *, with_relatives: bool, force: bool = False
        ) -> Any: ...

        def _ensure_notes_cached(self, fsid: str) -> None: ...

        def _ensure_sources_cached(
            self,
            fsid: str,
            progress_callback: Any | None = None,
        ) -> None: ...

        def _gather_sr_meta(self, fsid: str) -> dict[str, Any]: ...

        def _pretty_tags(self, tags: Any) -> str:
            """Describe the owning helper's translated tag labels."""
            raise NotImplementedError

        def _import_sources_dialog(self, gr: Optional[_GrPerson], fsid: str) -> int: ...

        def _import_fs_sources(
            self,
            gr: Any,
            items: list[tuple[Any, ...]],
            attachments: dict[str, list[CitationTarget]] | None = None,
            expected_records: dict[tuple[str, AnyHandle], Any] | None = None,
            transaction: DbTxn | None = None,
            prepared_media: MediaBatch | None = None,
        ) -> int: ...

        def _build_compare_json(self, gr: _GrPerson, fsid: str) -> dict[str, Any]: ...

    # Color tokens produced by compare code:
    #   green   -> match
    #   orange  -> different
    #   yellow  -> only in Gramps
    #   yellow3 -> only in FamilySearch
    #   red     -> critical mismatch
    _TINT_COLOR_NAME = {
        "green": "fs_compare_match_bg",
        "orange": "fs_compare_different_bg",
        "yellow": "fs_compare_only_gramps_bg",
        "yellow3": "fs_compare_only_fs_bg",
        "red": "fs_compare_critical_bg",
    }

    _TINT_FALLBACK_HEX = {
        "green": "#D8F3DC",
        "orange": "#FFE8CC",
        "yellow": "#FFF3BF",
        "yellow3": "#D0EBFF",
        "red": "#FFE3E3",
    }

    _CSS_INSTALLED = False
    _CSS_DEFINE_CACHE: ClassVar[Optional[dict[str, str]]] = None
    _FS_PHOTO_CACHE: ClassVar[dict[str, Any]] = {}
    lifecycle.register_mapping(_FS_PHOTO_CACHE)

    def _ui_color(self, semantic: str) -> str:
        return self._UI.get((semantic or "").strip(), semantic or "")

    def _ui_row(self, row: Any) -> Any:
        if not row:
            return row
        try:
            return list(row)
        except Exception:
            return row

    def _tint_rgba_from_css(self, color_name: str) -> Optional[Gdk.RGBA]:
        try:
            win = getattr(getattr(self, "uistate", None), "window", None)
            if win is None:
                raise ValueError("no ui window")
            ok, rgba = win.get_style_context().lookup_color(color_name)
            if ok:
                return rgba
        except Exception:
            pass

        color_value = self._css_define_value(color_name)
        if color_value:
            try:
                rgba = Gdk.RGBA()
                if rgba.parse(color_value):
                    return rgba
            except Exception:
                pass
        return None

    @classmethod
    def _css_define_value(cls, color_name: str) -> str:
        if not color_name:
            return ""

        cache = cls._CSS_DEFINE_CACHE
        if cache is None:
            cache = {}
            for css_file in ("gramps.css", "familysearch.css"):
                css_path = os.path.join(DATA_DIR, css_file)
                try:
                    with open(css_path, "r", encoding="utf-8") as handle:
                        css_text = handle.read()
                    for name, value in re.findall(
                        r"@define-color\s+([A-Za-z0-9_]+)\s+([^;]+);", css_text
                    ):
                        cache[name.strip()] = value.strip()
                except Exception:
                    pass
            cls._CSS_DEFINE_CACHE = cache

        return cache.get(color_name, "")

    def _resolve_tint_rgba(self, token: str) -> Optional[Gdk.RGBA]:
        token = (token or "").strip()
        if not token:
            return None

        css_name = self._TINT_COLOR_NAME.get(token)
        if css_name:
            rgba = self._tint_rgba_from_css(css_name)
            if rgba is not None:
                return rgba

        fallback = self._TINT_FALLBACK_HEX.get(token)
        if fallback:
            try:
                rgba = Gdk.RGBA()
                if rgba.parse(fallback):
                    return rgba
            except Exception:
                pass

        try:
            rgba = Gdk.RGBA()
            if rgba.parse(token):
                return rgba
        except Exception:
            pass

        return None

    def _install_compare_css(self) -> None:
        if self.__class__._CSS_INSTALLED:
            return

        screen = Gdk.Screen.get_default()
        if screen is None:
            return

        installed = False
        for css_file in ("gramps.css", "familysearch.css"):
            css_path = os.path.join(DATA_DIR, css_file)
            if not os.path.isfile(css_path):
                continue
            try:
                provider = Gtk.CssProvider()
                provider.load_from_path(css_path)
                Gtk.StyleContext.add_provider_for_screen(
                    screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )
                installed = True
            except Exception:
                pass

        if installed:
            self.__class__._CSS_INSTALLED = True

    def _wrap_scroller(self, child: Gtk.Widget, min_h: int = 420) -> Gtk.Widget:
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        try:
            sw.set_min_content_height(min_h)
        except Exception:
            pass
        sw.add(child)
        return sw

    def _tune_treeview(self, tv: Gtk.TreeView, kind: str) -> None:
        """
        kind in {"overview","notes","sources"}: tune column widths + renderer behavior.
        """
        try:
            tv.set_headers_visible(True)
        except Exception:
            pass

        try:
            tv.set_grid_lines(Gtk.TreeViewGridLines.BOTH)
        except Exception:
            pass

        try:
            tv.set_rules_hint(True)
        except Exception:
            pass

        cols = tv.get_columns() or []
        for i, col in enumerate(cols):
            try:
                col.set_resizable(True)
                col.set_reorderable(True)
            except Exception:
                pass

            try:
                if kind == "overview" and i in (3, 5):
                    col.set_expand(True)
                if kind == "notes" and i in (3, 5):
                    col.set_expand(True)
                if kind == "sources" and i in (3, 4, 6, 7, 8):
                    col.set_expand(True)
            except Exception:
                pass

            try:
                renderers = col.get_cells() or []
            except Exception:
                renderers = []

            for r in renderers:
                if not isinstance(r, Gtk.CellRendererText):
                    continue

                try:
                    # 3 == Pango.EllipsizeMode.END
                    r.set_property("ellipsize", 3)
                except Exception:
                    pass

                try:
                    if kind == "overview" and i in (3, 5):
                        # 2 == Pango.WrapMode.WORD_CHAR
                        r.set_property("wrap-mode", 2)
                        r.set_property("wrap-width", 520)
                    elif kind == "notes" and i in (3, 5):
                        r.set_property("wrap-mode", 2)
                        r.set_property("wrap-width", 520)
                    elif kind == "sources" and i in (4, 7):  # URL columns
                        # make URLs look link-ish
                        r.set_property("underline", 1)  # Pango.Underline.SINGLE
                        r.set_property("foreground", "steelblue")
                    elif kind == "sources" and i in (3, 6):  # titles
                        r.set_property("wrap-mode", 2)
                        r.set_property("wrap-width", 420)
                except Exception:
                    pass

    def _looks_like_color(self, v: Any) -> bool:
        try:
            if v is None:
                return False

            s = v.strip() if isinstance(v, str) else str(v).strip()
            if not s:
                return False

            if s.startswith("#") and len(s) in (4, 7, 9):
                return True

            if s in self._TINT_COLOR_NAME:
                return True

            if s in self._TINT_FALLBACK_HEX:
                return True

            return False
        except Exception:
            return False

    def _guess_color_model_col(self, model: Gtk.TreeModel) -> int:
        try:
            n = model.get_n_columns()
        except Exception:
            return 0

        def scan_iter(it: Any) -> Optional[int]:
            if it is None:
                return None
            for ci in range(n):
                try:
                    v = model.get_value(it, ci)
                except Exception:
                    continue
                if self._looks_like_color(v):
                    return ci
            return None

        try:
            it = model.get_iter_first()
        except Exception:
            it = None

        found = scan_iter(it)
        if found is not None:
            return found

        # If first row is a section header with blank color, try first child
        try:
            if it is not None and model.iter_has_child(it):
                child = model.iter_children(it)
                found = scan_iter(child)
                if found is not None:
                    return found
        except Exception:
            pass

        return 0

    def _install_treeview_row_tints(self, tv: Gtk.TreeView) -> None:
        """
        Force row tinting via cell_data_func so it works even if ListModel COLOR
        is not painting anything by itself.
        """
        try:
            model = tv.get_model()
        except Exception:
            model = None
        if model is None:
            return

        color_col = self._guess_color_model_col(model)
        tv_ctx = tv.get_style_context()

        def make_func(is_indicator_col: bool):
            def _func(column: Any, cell: Any, model2: Any, it: Any, _data: Any) -> None:
                try:
                    token = model2.get_value(it, color_col)
                except Exception:
                    token = None

                s = ""
                try:
                    if token is None:
                        s = ""
                    elif isinstance(token, str):
                        s = token.strip()
                    else:
                        s = str(token).strip()
                except Exception:
                    s = ""

                if not s:
                    try:
                        cell.set_property("cell-background-set", False)
                    except Exception:
                        pass
                    return

                # 1) Prefer the named CSS colors
                rgba = None
                css_name = self._TINT_COLOR_NAME.get(s)
                if css_name:
                    try:
                        ok, rgba2 = tv_ctx.lookup_color(css_name)
                        if ok:
                            rgba = rgba2
                    except Exception:
                        rgba = None

                # 2) Fall back to hardcoded hex
                if rgba is None:
                    rgba = self._resolve_tint_rgba(s)

                painted = False
                if rgba is not None:
                    try:
                        cell.set_property("cell-background-rgba", rgba)
                        cell.set_property("cell-background-set", True)
                        painted = True
                    except Exception:
                        painted = False

                if not painted:
                    try:
                        cell.set_property(
                            "cell-background", self._TINT_FALLBACK_HEX.get(s, s)
                        )
                        cell.set_property("cell-background-set", True)
                    except Exception:
                        pass

                if is_indicator_col and isinstance(cell, Gtk.CellRendererText):
                    try:
                        cell.set_property("text", "")
                    except Exception:
                        pass

            return _func

        cols = tv.get_columns() or []
        for idx, col in enumerate(cols):
            is_indicator = idx == 0
            try:
                cells = col.get_cells() or []
            except Exception:
                cells = []
            for cell in cells:
                if not isinstance(cell, Gtk.CellRendererText):
                    continue
                try:
                    col.set_cell_data_func(cell, make_func(is_indicator), None)
                except Exception:
                    pass

        try:
            if cols:
                cols[0].set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                cols[0].set_fixed_width(18)
        except Exception:
            pass

    def _build_legend(self) -> Gtk.Widget:
        wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        wrap.get_style_context().add_class("fs-compare-legend")

        def pill(token: str, text: str) -> Gtk.Widget:
            css_name = self._TINT_COLOR_NAME.get(token, "")
            color = self._css_define_value(css_name) or self._TINT_FALLBACK_HEX.get(
                token, "#CCCCCC"
            )
            label = Gtk.Label()
            label.set_use_markup(True)
            label.set_markup(
                '<span background="{color}">&#160;&#160;&#160;</span> {text}'.format(
                    color=GLib.markup_escape_text(color),
                    text=GLib.markup_escape_text(text),
                )
            )
            label.get_style_context().add_class("fs-legend-label")
            return label

        wrap.pack_start(pill("green", _("Match")), False, False, 0)
        wrap.pack_start(pill("orange", _("Different")), False, False, 0)
        wrap.pack_start(pill("yellow", _("Only in Gramps")), False, False, 0)
        wrap.pack_start(pill("yellow3", _("Only in FamilySearch")), False, False, 0)
        wrap.pack_start(pill("red", _("Critical mismatch")), False, False, 0)

        hint = Gtk.Label(
            label=_(
                "Tip: resize columns by dragging headers | scroll inside tabs | refresh to re-check FamilySearch"
            )
        )
        hint.set_xalign(1.0)
        try:
            hint.set_ellipsize(3)
        except Exception:
            pass
        wrap.pack_end(hint, True, True, 0)
        return wrap

    def _merge_value_text(self, date: Any, value: Any) -> str:
        """
        Combine a date and value into the compact merge-column display text.
        """
        parts = []
        for part in (date, value):
            text = str(part or "").strip()
            if text and text != "_":
                parts.append(text)
        return "\n".join(parts)

    def _merge_row_selectable(self, status: str, kind: str, fs_text: str) -> bool:
        """
        Return whether a compare row can be copied from FamilySearch to Gramps.
        """
        if not fs_text.strip():
            return False
        if status not in ("red", "orange", "yellow3"):
            return False
        return kind in {
            "gender",
            "primary_name",
            "name",
            "fact",
            "father",
            "mother",
            "spouse",
            "spouse_fact",
            "child",
        }

    def _merge_row_from_compare(self, section: str, row: Any) -> _FSMergeRow:
        """
        Convert a CompareRow into a merge preview row.
        """
        status = str(row.status or "")
        kind = str(row.kind or "")
        gramps_text = self._merge_value_text(row.gr_date, row.gr_value)
        fs_text = self._merge_value_text(row.fs_date, row.fs_value)
        selectable = self._merge_row_selectable(status, kind, fs_text)
        selected = False
        identity = None
        if kind in {"father", "mother", "spouse", "child"}:
            identity = relationship_identity(deserialize.Person.index.get(row.fs_id))
            if config.get("interface.modern-workspace"):
                selectable = selectable and identity is not None
                if identity is not None:
                    gender = {
                        "http://gedcomx.org/Male": _("Male"),
                        "http://gedcomx.org/Female": _("Female"),
                    }.get(getattr(identity.gender, "type", ""), _("Unknown"))
                    fs_text = (
                        str(row.fs_value or "")
                        + "\n"
                        + _(
                            "Link only. A missing person receives this name and gender: %s."
                        )
                        % gender
                    )
        return _FSMergeRow(
            status=status,
            section=section,
            field=str(row.field or "").strip(),
            gramps_date=str(row.gr_date or ""),
            gramps_value=str(row.gr_value or ""),
            fs_date=str(row.fs_date or ""),
            fs_value=(
                fs_text
                if identity is not None and config.get("interface.modern-workspace")
                else str(row.fs_value or "")
            ),
            selected=selected,
            selectable=selectable,
            kind=kind,
            gr_handle=str(row.gr_handle or ""),
            fs_id=str(row.fs_id or ""),
            gr_extra=str(row.gr_extra or ""),
            fs_extra=str(row.fs_extra or ""),
            relative_state=(review_value(identity) if identity is not None else None),
        )

    def _collect_merge_rows(self, gr: Person, fsid: str) -> list[_FSMergeRow]:
        """
        Build the side-by-side FamilySearch-to-Gramps merge rows.
        """
        fs_person = deserialize.Person.index.get(fsid) or deserialize.Person()
        rows: list[_FSMergeRow] = []

        essentials: list[Any] = []
        gender_row = compare_gender(gr, fs_person)
        if gender_row:
            essentials.append(gender_row)

        name_rows = compare_names(gr, fs_person)
        if name_rows:
            essentials.append(name_rows[0])

        for gr_event, fs_fact_tag in (
            (EventType.BIRTH, "http://gedcomx.org/Birth"),
            (EventType.BAPTISM, "http://gedcomx.org/Baptism"),
            (EventType.DEATH, "http://gedcomx.org/Death"),
            (EventType.BURIAL, "http://gedcomx.org/Burial"),
        ):
            fact_row = compare_fact(
                self.dbstate.db, gr, fs_person, gr_event, fs_fact_tag
            )
            if fact_row:
                essentials.append(fact_row)

        rows.extend(
            self._merge_row_from_compare(_("Essentials"), line) for line in essentials
        )

        rows.extend(
            self._merge_row_from_compare(_("Other names"), line)
            for line in name_rows[1:]
        )

        rows.extend(
            self._merge_row_from_compare(_("Parents"), line)
            for line in compare_parents(self.dbstate.db, gr, fs_person)
        )
        rows.extend(
            self._merge_row_from_compare(_("Families"), line)
            for line in compare_spouses(self.dbstate.db, gr, fs_person, persist=False)
        )
        rows.extend(
            self._merge_row_from_compare(_("Facts"), line)
            for line in compare_other_facts(
                self.dbstate.db, gr, fs_person, persist=False
            )
        )
        result = []
        for row in rows:
            result.extend(self._event_field_rows(fs_person, row))
        if config.get("interface.modern-workspace"):
            local_notes = [
                self.dbstate.db.get_note_from_handle(handle)
                for handle in gr.get_note_list()
            ]
            for index, note in enumerate(self._incoming_notes(fs_person)):
                matching = next(
                    (
                        local
                        for local in local_notes
                        if local is not None
                        and local.get().lstrip("\ufeff") == (note.text or "")
                        and str(local.get_type()) == (note.subject or "")
                    ),
                    None,
                )
                result.append(
                    _FSMergeRow(
                        "green" if matching else "yellow3",
                        _("Notes"),
                        note.subject or _("Note"),
                        "",
                        matching.get().lstrip("\ufeff") if matching else "",
                        "",
                        note.text or "",
                        False,
                        matching is None,
                        "note",
                        matching.handle if matching else "",
                        note.id or "",
                        "",
                        str(index),
                    )
                )
        return result

    @staticmethod
    def _incoming_notes(fs_person: Any) -> list[Any]:
        """Order cached person notes consistently, including notes without IDs."""
        return sorted(
            fs_person.notes or [],
            key=lambda note: (note.id or "", note.subject or "", note.text or ""),
        )

    def _merge_note_row(
        self,
        database: Any,
        transaction: Any,
        person: Person,
        incoming: Any,
        row: _FSMergeRow,
    ) -> bool:
        """Add the checked note independently, preserving existing shared notes."""
        notes = self._incoming_notes(incoming)
        index = int(row.fs_extra)
        if not 0 <= index < len(notes):
            raise ValidationError(_("The selected note is no longer available."))
        recorded = notes[index]
        if (
            (recorded.id or "") != row.fs_id
            or (recorded.text or "") != row.fs_value
            or (recorded.subject or _("Note")) != row.field
        ):
            raise ValidationError(
                _("The selected note changed. Refresh the comparison.")
            )
        note = Note()
        note.set_type(NoteType(recorded.subject or _("Note")))
        text = recorded.text or ""
        if recorded.id:
            note.set_styledtext(
                StyledText(
                    "\ufeff" + text,
                    [
                        StyledTextTag(
                            StyledTextTagType.LINK, "_fsftid=" + recorded.id, [(0, 1)]
                        )
                    ],
                )
            )
        else:
            note.set(text)
        database.add_note(note, transaction)
        person.add_note(note.handle)
        return True

    def _event_field_rows(self, fs_person: Any, row: _FSMergeRow) -> list[_FSMergeRow]:
        """Separate event date, place, description and type into explicit decisions."""
        if row.kind not in ("fact", "spouse_fact"):
            return [row]
        fact = (
            self._fs_fact_for_row(fs_person, row)
            if row.kind == "fact"
            else self._fs_couple_fact_for_row(fs_person, row)[1]
        )
        if fact is None:
            return [replace(row, selectable=False, selected=False)]
        event = (
            self.dbstate.db.get_event_from_handle(row.gr_handle)
            if row.gr_handle
            else None
        )
        incoming_date = fs_utilities.fs_date_to_gramps_date(fact.date)
        fields = (
            (
                "date",
                _("Date"),
                date_displayer.display(event.get_date_object()) if event else "",
                date_displayer.display(incoming_date) if incoming_date else "",
            ),
            (
                "place",
                _("Place"),
                place_displayer.display_event(self.dbstate.db, event) if event else "",
                getattr(fact.place, "original", "") if fact.place else "",
            ),
            (
                "description",
                _("Description"),
                event.get_description() if event else "",
                fact.value or "",
            ),
            (
                "type",
                _("Type"),
                str(event.get_type()) if event else "",
                str(EventType(fact_type(fact))),
            ),
        )
        return [
            replace(
                row,
                field="%s · %s" % (row.field, label),
                field_key=key,
                gramps_date="",
                fs_date="",
                gramps_value=local,
                fs_value=incoming,
                status=(
                    "green" if local == incoming else ("orange" if local else "yellow3")
                ),
                selected=False,
                selectable=bool(incoming and incoming != local),
            )
            for key, label, local, incoming in fields
        ]

    @staticmethod
    def _incoming_event_target(person: Person, row: _FSMergeRow) -> IncomingEventTarget:
        """Identify a reviewed event independently of its selected field rows."""
        return IncomingEventTarget(
            "Family" if row.kind == "spouse_fact" else "Person",
            (
                cast(AnyHandle, row.gr_extra)
                if row.kind == "spouse_fact"
                else person.handle
            ),
            row.fs_id,
            row.fs_extra if row.kind == "spouse_fact" else "",
        )

    def _incoming_source_events(
        self, person: Person, rows: list[_FSMergeRow]
    ) -> list[tuple[IncomingEventTarget, str]]:
        """Offer each new incoming event and participation as separate destinations."""
        result = []
        seen = set()
        for row in rows:
            if (
                row.kind not in ("fact", "spouse_fact")
                or row.gr_handle
                or not row.fs_id
            ):
                continue
            target = self._incoming_event_target(person, row)
            if target in seen or not target.handle:
                continue
            seen.add(target)
            title = row.field.split(" · ", 1)[0]
            owner = self.dbstate.db.method("get_%s_from_handle", target.kind)(
                target.handle
            )
            if owner is None:
                continue
            context = (
                _("This person")
                if target.kind == "Person"
                else _("Family %s") % owner.gramps_id
            )
            result.extend(
                [
                    (
                        target,
                        _("Incoming event: %(event)s · %(owner)s · %(id)s")
                        % {"event": title, "owner": context, "id": row.fs_id},
                    ),
                    (
                        replace(target, participation=True),
                        _(
                            "Participation in incoming event: %(event)s · %(owner)s · %(id)s"
                        )
                        % {"event": title, "owner": context, "id": row.fs_id},
                    ),
                ]
            )
        return result

    def _make_merge_tree(self) -> tuple[Gtk.TreeView, Gtk.TreeStore]:
        """
        Create the Compare/Merge tree with Gramps, FamilySearch, and result columns.
        """
        store = Gtk.TreeStore(
            bool,  # 0 selected
            bool,  # 1 selectable
            str,  # 2 status token
            str,  # 3 section
            str,  # 4 field
            str,  # 5 Gramps display
            str,  # 6 FamilySearch display
            str,  # 7 final display
            str,  # 8 row kind
            str,  # 9 Gramps handle/id
            str,  # 10 FamilySearch id
            str,  # 11 Gramps extra
            str,  # 12 FamilySearch extra
            str,  # 13 Gramps date
            str,  # 14 FamilySearch date
            str,  # 15 detail/status text
            str,  # 16 selected event field
        )
        treeview = Gtk.TreeView(model=store)
        treeview.get_style_context().add_class("fs-merge-treeview")
        treeview.set_headers_visible(True)
        try:
            treeview.set_grid_lines(Gtk.TreeViewGridLines.VERTICAL)
            treeview.set_rules_hint(True)
        except Exception:
            pass

        toggle = Gtk.CellRendererToggle()
        toggle.set_property("activatable", True)
        col_select = Gtk.TreeViewColumn(_("Use FS"), toggle)
        col_select.add_attribute(toggle, "active", 0)
        col_select.add_attribute(toggle, "activatable", 1)
        col_select.set_fixed_width(78)
        treeview.append_column(col_select)

        for title, column_id, width in (
            (_("Field"), 4, 150),
            (_("Current Gramps"), 5, 300),
            (_("FamilySearch"), 6, 300),
            (_("Final Gramps result"), 7, 320),
            (_("Status"), 15, 150),
        ):
            renderer = Gtk.CellRendererText()
            try:
                renderer.set_property("wrap-mode", 2)
                renderer.set_property("wrap-width", width)
            except Exception:
                pass
            column = Gtk.TreeViewColumn(title, renderer, text=column_id)
            column.set_resizable(True)
            column.set_min_width(width)
            if column_id in (5, 6, 7):
                column.set_expand(True)
            treeview.append_column(column)

        def update_final(tree_iter: Any) -> None:
            selected = bool(store.get_value(tree_iter, 0))
            gramps_text = str(store.get_value(tree_iter, 5) or "")
            fs_text = str(store.get_value(tree_iter, 6) or "")
            store.set_value(tree_iter, 7, fs_text if selected else gramps_text)
            store.set_value(
                tree_iter,
                15,
                _("Will copy from FamilySearch") if selected else _("Kept in Gramps"),
            )

        def cb_toggled(_cell: Gtk.CellRendererToggle, path: str) -> None:
            """Toggle a merge row and refresh its final-result preview."""
            tree_iter = store.get_iter(path)
            if tree_iter is None or not bool(store.get_value(tree_iter, 1)):
                return
            store.set_value(tree_iter, 0, not bool(store.get_value(tree_iter, 0)))
            update_final(tree_iter)

        toggle.connect("toggled", cb_toggled)
        return treeview, store

    def _install_merge_tree_row_tints(self, tv: Gtk.TreeView) -> None:
        """
        Paint merge rows from their explicit status-token column.
        """
        color_col = 2

        def _func(
            _column: Any, cell: Any, model: Any, tree_iter: Any, _data: Any
        ) -> None:
            token = str(model.get_value(tree_iter, color_col) or "").strip()
            rgba = self._resolve_tint_rgba(token)
            if rgba is not None:
                try:
                    cell.set_property("cell-background-rgba", rgba)
                    cell.set_property("cell-background-set", True)
                except Exception:
                    pass
            else:
                try:
                    cell.set_property("cell-background-set", False)
                except Exception:
                    pass

            if isinstance(cell, Gtk.CellRendererText):
                kind = str(model.get_value(tree_iter, 8) or "")
                try:
                    cell.set_property("weight", 700 if kind == "section" else 400)
                except Exception:
                    pass

        for column in tv.get_columns() or []:
            for cell in column.get_cells() or []:
                if isinstance(cell, Gtk.CellRendererText):
                    column.set_cell_data_func(cell, _func, None)

    def _append_merge_row(
        self, store: Gtk.TreeStore, parent: Any, row: _FSMergeRow
    ) -> None:
        """
        Append one merge row under a section header.
        """
        gramps_text = self._merge_value_text(row.gramps_date, row.gramps_value)
        fs_text = self._merge_value_text(row.fs_date, row.fs_value)
        final_text = fs_text if row.selected else gramps_text
        detail = (
            _("Will copy from FamilySearch")
            if row.selected
            else (
                _("Review and select to copy")
                if row.selectable
                else _("Not mergeable in this row")
            )
        )
        store.append(
            parent,
            [
                row.selected,
                row.selectable,
                row.status,
                row.section,
                row.field,
                gramps_text,
                fs_text,
                final_text,
                row.kind,
                row.gr_handle,
                row.fs_id,
                row.gr_extra,
                row.fs_extra,
                row.gramps_date,
                row.fs_date,
                detail,
                row.field_key,
            ],
        )

    def _fill_merge(self, store: Gtk.TreeStore, gr: Person, fsid: str) -> None:
        """
        Fill the Compare/Merge tree with grouped selectable rows.
        """
        store.clear()
        section_iters: dict[str, Any] = {}
        section_status: dict[str, str] = {}
        rows = self._collect_merge_rows(gr, fsid)

        for row in rows:
            current = section_status.get(row.section, "green")
            if row.status == "red" or current == "red":
                section_status[row.section] = "red"
            elif row.status in ("orange", "yellow3", "yellow") or current != "green":
                section_status[row.section] = "orange"
            else:
                section_status[row.section] = "green"

        for row in rows:
            parent = section_iters.get(row.section)
            if parent is None:
                token = section_status.get(row.section, "green")
                parent = store.append(
                    None,
                    [
                        False,
                        False,
                        token,
                        row.section,
                        row.section,
                        _("Current Gramps"),
                        _("FamilySearch"),
                        _("Final Gramps result"),
                        "section",
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                    ],
                )
                section_iters[row.section] = parent
            self._append_merge_row(store, parent, row)

    def _selected_merge_rows_from_list(
        self, rows: list[_FSMergeRow]
    ) -> list[_FSMergeRow]:
        """
        Return checked merge rows from the FamilySearch-style merge board.
        """
        return [row for row in rows if row.selected and row.selectable]

    def _status_label_text(self, status: str, selectable: bool) -> str:
        """
        Return short status text for a merge card.
        """
        if status == "green":
            return _("Match")
        if status == "red":
            return _("Critical")
        if status == "orange":
            return _("Different")
        if status == "yellow":
            return _("Only in Gramps")
        if status == "yellow3":
            return _("Only in FamilySearch")
        return _("Selectable") if selectable else ""

    def _status_badge(self, status: str, selectable: bool) -> Gtk.Widget:
        """
        Build a small status badge for a merge card.
        """
        text = self._status_label_text(status, selectable)
        label = Gtk.Label(label=text)
        label.get_style_context().add_class("fs-merge-badge")
        if status:
            label.get_style_context().add_class("fs-status-" + status)
        return label

    def _result_text_for_row(self, row: _FSMergeRow) -> str:
        """
        Return the current result preview text for a merge row.
        """
        gramps_text = self._merge_value_text(row.gramps_date, row.gramps_value)
        fs_text = self._merge_value_text(row.fs_date, row.fs_value)
        return fs_text if row.selected and fs_text else gramps_text

    def _make_value_label(self, text: str, *, bold: bool = False) -> Gtk.Label:
        """
        Create a wrapping value label.
        """
        label = Gtk.Label()
        label.set_xalign(0.0)
        label.set_yalign(0.0)
        label.set_line_wrap(True)
        label.set_selectable(True)
        text = text or ""
        if bold:
            label.set_markup("<b>%s</b>" % GLib.markup_escape_text(text))
        else:
            label.set_text(text)
        return label

    def _merge_cell(
        self,
        row: _FSMergeRow,
        side: str,
        result_label: Gtk.Label | None = None,
    ) -> Gtk.Widget:
        """
        Build one side of a FamilySearch-style merge row.
        """
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        box.get_style_context().add_class("fs-merge-cell")
        if row.status:
            box.get_style_context().add_class("fs-status-" + row.status)
        if side == "result":
            box.get_style_context().add_class("fs-merge-result-cell")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.set_valign(Gtk.Align.START)

        if side == "fs":
            check = Gtk.CheckButton()
            check.set_active(row.selected)
            check.set_sensitive(row.selectable)
            check.set_tooltip_text(
                _("Copy this FamilySearch value into Gramps")
                if row.selectable
                else _("This row cannot be merged directly")
            )
            header.pack_start(check, False, False, 0)

            def cb_toggled(button: Gtk.CheckButton) -> None:
                """Update the selected state and result preview."""
                row.selected = bool(button.get_active())
                if result_label is not None:
                    result_label.set_text(self._result_text_for_row(row))

            check.connect("toggled", cb_toggled)

        title = self._make_value_label(row.field or row.section, bold=True)
        header.pack_start(title, True, True, 0)
        if side != "result":
            header.pack_end(
                self._status_badge(row.status, row.selectable), False, False, 0
            )
        box.pack_start(header, False, False, 0)

        if side == "gramps":
            text = self._merge_value_text(row.gramps_date, row.gramps_value)
        elif side == "fs":
            text = self._merge_value_text(row.fs_date, row.fs_value)
        else:
            text = self._result_text_for_row(row)
        if not text:
            text = "-"

        if side == "result" and result_label is not None:
            value = result_label
            value.set_text(text)
        else:
            value = self._make_value_label(text)
        value.get_style_context().add_class("fs-merge-value")
        box.pack_start(value, True, True, 0)
        return box

    def _merge_inconsistency_box(self, row: _FSMergeRow) -> Gtk.Widget:
        """
        Build a FamilySearch-style inconsistency warning.
        """
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.get_style_context().add_class("fs-merge-inconsistency")
        title = self._make_value_label(_("Inconsistencies"), bold=True)
        box.pack_start(title, False, False, 0)
        details = []
        if row.gramps_date and row.fs_date and row.gramps_date != row.fs_date:
            details.append(_("The dates are different."))
        if row.gramps_value and row.fs_value and row.gramps_value != row.fs_value:
            details.append(_("The values are different."))
        if not details:
            details.append(_("Review this difference before merging."))
        body = self._make_value_label("- " + "\n- ".join(details))
        box.pack_start(body, False, False, 0)
        return box

    def _section_title(self, text: str) -> Gtk.Widget:
        """
        Build a section title for a merge column.
        """
        label = self._make_value_label(text, bold=True)
        label.get_style_context().add_class("fs-merge-section-title")
        return label

    def _person_photo_pixbuf(self, person: Person | None, size: int = 56):
        """
        Return a scaled local Gramps person photo if one is available.
        """
        if person is None:
            return None
        for media_ref in list(person.get_media_list() or []):
            handle = getattr(media_ref, "ref", "") or ""
            if not handle:
                continue
            try:
                media = self.dbstate.db.get_media_from_handle(handle)
            except Exception:
                try:
                    media = self.dbstate.db.get_media_object_from_handle(handle)
                except Exception:
                    media = None
            if media is None:
                continue
            mime = str(getattr(media, "mime", "") or "").lower()
            if mime and not mime.startswith("image/"):
                continue
            path = ""
            try:
                path = media_path_full(self.dbstate.db, media.get_path())
            except Exception:
                path = str(getattr(media, "path", "") or "")
            if not path or not os.path.exists(path):
                continue
            try:
                return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True)
            except Exception:
                continue
        return None

    def _fs_photo_pixbuf(self, fs_person: Any, size: int = 56):
        """
        Return a FamilySearch photo pixbuf if the cached payload exposes one.
        """
        fsid = str(getattr(fs_person, "id", "") or "")
        cache_key = "%s:%s" % (fsid, size)
        if cache_key in self.__class__._FS_PHOTO_CACHE:
            return self.__class__._FS_PHOTO_CACHE[cache_key]

        candidates = [
            getattr(fs_person, "portraitUrl", ""),
            getattr(fs_person, "profileImageUrl", ""),
            getattr(getattr(fs_person, "display", None), "portraitUrl", ""),
            getattr(getattr(fs_person, "display", None), "profileImageUrl", ""),
        ]
        for candidate in candidates:
            candidate = str(candidate or "")
            if candidate and os.path.exists(candidate):
                try:
                    return GdkPixbuf.Pixbuf.new_from_file_at_scale(
                        candidate, size, size, True
                    )
                except Exception:
                    continue

        session = getattr(tree, "_fs_session", None)
        generation = lifecycle.generation
        get_url = getattr(session, "get_url", None)
        if fsid and callable(get_url):
            try:
                response = cast(Callable[..., Any], get_url)(
                    "/platform/tree/persons/%s/portrait" % fsid
                )
                if (
                    session is not tree._fs_session
                    or generation != lifecycle.generation
                ):
                    return None
                content = getattr(response, "content", b"") if response else b""
                if content:
                    loader = GdkPixbuf.PixbufLoader()
                    loader.write(content)
                    loader.close()
                    pixbuf = loader.get_pixbuf()
                    if pixbuf is not None:
                        scaled = pixbuf.scale_simple(
                            size,
                            size,
                            GdkPixbuf.InterpType.BILINEAR,
                        )
                        if generation != lifecycle.generation:
                            return None
                        self.__class__._FS_PHOTO_CACHE[cache_key] = scaled
                        return scaled
            except Exception:
                pass
        return None

    def _photo_widget(self, pixbuf: Any, gender: int | None = None) -> Gtk.Widget:
        """
        Build a fixed-size photo/avatar slot.
        """
        image = Gtk.Image()
        image.set_size_request(58, 58)
        image.get_style_context().add_class("fs-person-photo")
        if pixbuf is not None:
            image.set_from_pixbuf(pixbuf)
            return image
        icon_name = "avatar-default-symbolic"
        if gender == Person.MALE:
            icon_name = "avatar-default-symbolic"
        elif gender == Person.FEMALE:
            icon_name = "avatar-default-symbolic"
        image.set_from_icon_name(icon_name, Gtk.IconSize.DIALOG)
        return image

    def _fs_gender_value(self, fs_person: Any) -> int:
        """
        Return a Gramps gender value for a FamilySearch person.
        """
        fs_type = getattr(getattr(fs_person, "gender", None), "type", "")
        if fs_type == "http://gedcomx.org/Male":
            return Person.MALE
        if fs_type == "http://gedcomx.org/Female":
            return Person.FEMALE
        return Person.UNKNOWN

    def _gr_header_text(self, gr: Person) -> tuple[str, str, str]:
        """
        Return name, life text, and id text for the Gramps header.
        """
        name = ""
        try:
            name = name_displayer.display(gr)
        except Exception:
            try:
                name = str(gr.get_primary_name())
            except Exception:
                name = _("Gramps person")
        try:
            gid = gr.get_gramps_id() or ""
        except Exception:
            gid = ""
        return name, person_dates_str(self.dbstate.db, gr), gid

    def _fs_header_text(self, fs_person: Any, fsid: str) -> tuple[str, str, str]:
        """
        Return name, life text, and id text for the FamilySearch header.
        """
        name = ""
        try:
            fs_name = fs_person.preferred_name()
            name = (fs_name.akGiven() + " " + fs_name.akSurname()).strip()
        except Exception:
            name = ""
        if not name:
            name = _("FamilySearch person")
        life = ""
        try:
            display = getattr(fs_person, "display", None)
            life = getattr(display, "lifespan", "") or ""
        except Exception:
            life = ""
        return name, life, fsid

    def _merge_person_header(
        self,
        title: str,
        name: str,
        life: str,
        ident: str,
        photo: Gtk.Widget,
        *,
        result: bool = False,
    ) -> Gtk.Widget:
        """
        Build one person header card for the merge board.
        """
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        wrap.get_style_context().add_class("fs-merge-person-wrap")
        label = self._make_value_label(title, bold=True)
        label.get_style_context().add_class("fs-merge-column-label")
        wrap.pack_start(label, False, False, 0)

        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        card.get_style_context().add_class("fs-merge-person-card")
        if result:
            card.get_style_context().add_class("fs-merge-result-card")
        card.pack_start(photo, False, False, 0)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.pack_start(self._make_value_label(name, bold=True), False, False, 0)
        meta = " - ".join(part for part in (life, ident) if part)
        text_box.pack_start(self._make_value_label(meta), False, False, 0)
        card.pack_start(text_box, True, True, 0)
        wrap.pack_start(card, False, False, 0)
        return wrap

    def _build_merge_board(
        self, gr: Person, fsid: str
    ) -> tuple[Gtk.Widget, list[_FSMergeRow]]:
        """
        Build a FamilySearch-style merge board and its backing rows.
        """
        fs_person = deserialize.Person.index.get(fsid) or deserialize.Person()
        rows = self._collect_merge_rows(gr, fsid)
        if config.get("interface.modern-workspace"):
            return self._build_review_board(rows), rows
        grid = Gtk.Grid()
        grid.get_style_context().add_class("fs-merge-board")
        grid.set_row_spacing(0)
        grid.set_column_spacing(10)
        try:
            grid.set_column_homogeneous(False)
        except Exception:
            pass

        gr_name, gr_life, gr_id = self._gr_header_text(gr)
        fs_name, fs_life, fs_id = self._fs_header_text(fs_person, fsid)
        result_name = gr_name
        result_life = _("Selected field changes are previewed below")
        result_id = gr_id

        grid.attach(
            self._merge_person_header(
                _("Current Gramps"),
                gr_name,
                gr_life,
                gr_id,
                self._photo_widget(self._person_photo_pixbuf(gr), gr.get_gender()),
            ),
            0,
            0,
            1,
            1,
        )
        grid.attach(
            self._merge_person_header(
                _("FamilySearch"),
                fs_name,
                fs_life,
                fs_id,
                self._photo_widget(
                    self._fs_photo_pixbuf(fs_person),
                    self._fs_gender_value(fs_person),
                ),
            ),
            1,
            0,
            1,
            1,
        )
        arrow = Gtk.Label(label="->")
        arrow.get_style_context().add_class("fs-merge-arrow")
        grid.attach(arrow, 2, 0, 1, 1)
        grid.attach(
            self._merge_person_header(
                _("Result in Gramps"),
                result_name,
                result_life,
                result_id,
                self._photo_widget(
                    self._person_photo_pixbuf(gr),
                    gr.get_gender(),
                ),
                result=True,
            ),
            3,
            0,
            1,
            1,
        )

        row_index = 1
        current_section = None
        for row in rows:
            if row.section != current_section:
                current_section = row.section
                grid.attach(self._section_title(row.section), 0, row_index, 1, 1)
                grid.attach(self._section_title(row.section), 1, row_index, 1, 1)
                grid.attach(Gtk.Label(label=""), 2, row_index, 1, 1)
                grid.attach(self._section_title(row.section), 3, row_index, 1, 1)
                row_index += 1

            result_label = self._make_value_label("")
            result_label.get_style_context().add_class("fs-merge-value")
            grid.attach(self._merge_cell(row, "gramps"), 0, row_index, 1, 1)
            grid.attach(self._merge_cell(row, "fs", result_label), 1, row_index, 1, 1)
            grid.attach(Gtk.Label(label=""), 2, row_index, 1, 1)
            grid.attach(
                self._merge_cell(row, "result", result_label), 3, row_index, 1, 1
            )
            row_index += 1

            if row.status == "red":
                grid.attach(
                    self._merge_inconsistency_box(row),
                    0,
                    row_index,
                    2,
                    1,
                )
                row_index += 1

        return grid, rows

    def _build_review_sources(self, fsid: str) -> SourceInspector:
        """Show cached source details and their explicit attachment owners."""
        return SourceInspector(deserialize.Person.index.get(fsid))

    def _review_tab(self, title: str, count: int, description: str) -> Gtk.Widget:
        """Label a review tab with an explained count, separate from decisions."""
        tab = Gtk.Box(spacing=8)
        tab.pack_start(Gtk.Label(label=title), False, False, 0)
        badge = Gtk.Label(label=str(count))
        badge.get_style_context().add_class("gramps-review-count")
        tab.pack_start(badge, False, False, 0)
        tab.set_tooltip_text(description)
        tab.get_accessible().set_name("%s (%d)" % (title, count))
        tab.show_all()
        return tab

    def _build_review_media(
        self, fsid: str, sources: SourceSelection | None = None
    ) -> Gtk.Widget:
        """Present explicitly cached media references without automatic downloads."""
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        panel.get_style_context().add_class("gramps-review-board")
        if sources is not None and sources.selected_files():
            panel.pack_start(
                value_label(_("Selected local attachments"), "gramps-person-section"),
                False,
                False,
                0,
            )
            for choice in sources.selected():
                for item in choice.files:
                    panel.pack_start(
                        value_label(
                            _("%(file)s · Source: %(source)s")
                            % {
                                "file": item.path.name,
                                "source": choice.title,
                            }
                        ),
                        False,
                        False,
                        0,
                    )
            panel.pack_start(
                value_label(
                    _(
                        "Apply saves verified copies with these citations. Manage the selected files in Sources."
                    )
                ),
                False,
                False,
                0,
            )
        references = media_attachments(deserialize.Person.index.get(fsid))
        panel.pack_start(
            value_label(_("Incoming media references"), "gramps-person-section"),
            False,
            False,
            0,
        )
        panel.pack_start(
            value_label(
                _(
                    "Open originals to inspect images and access conditions. "
                    "Choose any downloaded local files in Sources to include them in this Apply."
                )
            ),
            False,
            False,
            0,
        )
        for reference in references:
            panel.pack_start(media_reference_card(reference), False, False, 0)
        if not references:
            panel.pack_start(
                value_label(
                    _("No media references are available in the retrieved profile.")
                ),
                False,
                False,
                0,
            )
        return self._wrap_scroller(panel, min_h=180)

    def _build_review_board(
        self, rows: list[_FSMergeRow], on_change: Callable[[], None] | None = None
    ) -> Gtk.Widget:
        """Align each field, both values and its explicit decision in a native grid."""
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        body.get_style_context().add_class("gramps-review-board")
        grid = Gtk.Grid()
        grid.set_column_spacing(0)
        grid.set_row_spacing(0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(grid)
        body.pack_start(scroll, True, True, 0)
        unchanged = Gtk.CheckButton(label=_("Show matching fields"))
        matching_cells: list[Gtk.Widget] = []
        field_choices: list[tuple[_FSMergeRow, Gtk.CheckButton]] = []
        for column, title in enumerate(
            (
                _("Field"),
                _("My Gramps record"),
                _("Incoming FamilySearch record"),
                _("Status"),
                _("Decision"),
            )
        ):
            heading = self._make_value_label(title, bold=True)
            heading.set_selectable(False)
            heading.get_style_context().add_class("gramps-review-heading")
            grid.attach(heading, column, 0, 1, 1)
        for index, row in enumerate(rows, 1):
            field = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            field.pack_start(
                self._make_value_label(row.field or row.section, bold=True),
                False,
                False,
                0,
            )
            field.pack_start(self._make_value_label(row.section), False, False, 0)
            status = self._status_badge(row.status, row.selectable)
            status.set_halign(Gtk.Align.START)
            status.set_valign(Gtk.Align.CENTER)
            local = self._make_value_label(
                self._merge_value_text(row.gramps_date, row.gramps_value) or "—"
            )
            incoming = self._make_value_label(
                self._merge_value_text(row.fs_date, row.fs_value) or "—"
            )
            decision = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            incoming_label = (
                _("Add alternate name")
                if row.kind == "name"
                else (
                    _("Use as preferred name")
                    if row.kind == "primary_name"
                    else (
                        _("Add incoming note")
                        if row.kind == "note"
                        else _("Use incoming value")
                    )
                )
            )
            incoming_choice = Gtk.CheckButton(label=incoming_label)
            incoming_choice.set_name("incoming-field-choice")
            incoming_choice.set_sensitive(row.selectable)
            incoming_choice.set_active(row.selected and row.selectable)
            incoming_choice.connect("toggled", self.cb_review_choice, row, on_change)
            field_choices.append((row, incoming_choice))
            decision.pack_start(incoming_choice, False, False, 0)
            decision.set_tooltip_text(
                _("Tick to copy %s. Leave blank to retain the local value.") % row.field
            )
            decision.set_valign(Gtk.Align.CENTER)
            for column, widget in enumerate((field, local, incoming, status, decision)):
                cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                cell.get_style_context().add_class("gramps-review-cell")
                cell.set_hexpand(column in (1, 2))
                cell.pack_start(widget, True, True, 0)
                if isinstance(widget, Gtk.Label):
                    widget.set_max_width_chars(36)
                grid.attach(cell, column, index, 1, 1)
                if row.status == "green":
                    cell.set_no_show_all(True)
                    for child in cell.get_children():
                        child.show_all()
                    matching_cells.append(cell)

        def cb_show_matching(button: Gtk.CheckButton) -> None:
            """Reveal unchanged fields without losing any individual decision."""
            for cell in matching_cells:
                cell.set_visible(button.get_active())

        unchanged.connect("toggled", cb_show_matching)
        sections = Gtk.FlowBox()
        sections.set_selection_mode(Gtk.SelectionMode.NONE)
        sections.set_max_children_per_line(4)
        section_choices: dict[str, Gtk.CheckButton] = {}
        syncing = False

        def cb_sync_sections(button: Gtk.CheckButton) -> None:
            """Represent partial selection without silently choosing other fields."""
            nonlocal syncing
            if syncing:
                return
            syncing = True
            try:
                for name, control in section_choices.items():
                    selected = [
                        row.selected
                        for row, _choice in field_choices
                        if row.section == name and row.selectable
                    ]
                    control.set_active(bool(selected) and all(selected))
                    control.set_inconsistent(any(selected) and not all(selected))
            finally:
                syncing = False

        def cb_select_section(button: Gtk.CheckButton, section: str) -> None:
            """Expand a section checkbox into its individual incoming choices."""
            if syncing:
                return
            selected = button.get_active()
            for row, control in field_choices:
                if row.section == section and row.selectable:
                    control.set_active(selected)
            cb_sync_sections(button)

        for section in dict.fromkeys(row.section for row in rows if row.selectable):
            control = Gtk.CheckButton(label=_("All %(section)s") % {"section": section})
            section_choices[section] = control
            control.connect("toggled", cb_select_section, section)
            sections.add(control)
        for _row, control in field_choices:
            control.connect("toggled", cb_sync_sections)
        controls = Gtk.Box(spacing=12)
        controls.pack_start(sections, True, True, 0)
        controls.pack_end(unchanged, False, False, 0)
        body.pack_start(controls, False, False, 0)
        body.reorder_child(controls, 0)
        return body

    def _build_review_preview(
        self,
        person: Person,
        rows: list[_FSMergeRow],
        selected_sources: Callable[[], list[Any]] | None = None,
    ) -> tuple[Gtk.Widget, Callable[[], None]]:
        """Keep one proposed result visible across fact and relationship decisions."""
        preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        preview.get_style_context().add_class("gramps-person-card")
        preview.pack_start(
            self._make_value_label(_("Proposed result · local tree only"), bold=True),
            False,
            False,
            0,
        )
        content = Gtk.Box(spacing=24)
        identity = Gtk.Box(spacing=12)
        identity.set_valign(Gtk.Align.START)
        identity.pack_start(person_avatar(person, 60, self.dbstate.db), False, False, 0)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        name = self._make_value_label(name_displayer.display(person), bold=True)
        name.set_max_width_chars(26)
        details.pack_start(name, False, False, 0)
        details.pack_start(
            self._make_value_label(
                person_lifespan(self.dbstate.db, person, compact=True)
            ),
            False,
            False,
            0,
        )
        name_status = self._make_value_label(_("Preferred name unchanged"))
        name_status.set_max_width_chars(26)
        name_status.get_style_context().add_class("gramps-caption")
        details.pack_start(name_status, False, False, 0)
        identity.pack_start(details, True, True, 0)
        content.pack_start(identity, False, False, 0)
        content.pack_start(
            Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0
        )
        changes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        changes.set_hexpand(True)
        selected_count = self._make_value_label("", bold=True)
        changes.pack_start(selected_count, False, False, 0)
        proposed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        changes.pack_start(proposed, False, False, 0)
        content.pack_start(changes, True, True, 0)
        preview.pack_start(content, True, True, 0)

        def cb_refresh_preview() -> None:
            """Rebuild only proposed labels, without changing either record."""
            selected = [row for row in rows if row.selected and row.selectable]
            sources = selected_sources() if selected_sources else []
            selected_count.set_text(
                _("Selected changes: %d") % (len(selected) + len(sources))
            )
            primary = next(
                (row for row in selected if row.kind == "primary_name"), None
            )
            name.set_text(
                primary.fs_value if primary else name_displayer.display(person)
            )
            name_status.set_text(
                _("New preferred name") if primary else _("Preferred name unchanged")
            )
            for child in proposed.get_children():
                child.destroy()
            for row in selected:
                value = self._make_value_label(
                    "• %s: %s" % (row.field, self._result_text_for_row(row) or "—")
                )
                value.set_max_width_chars(58)
                proposed.pack_start(value, False, False, 0)
            for source in sources:
                value = self._make_value_label(
                    _("Source: %(title)s · %(count)d attachment(s)")
                    % {"title": source.title, "count": len(source.targets)}
                )
                value.set_max_width_chars(58)
                proposed.pack_start(value, False, False, 0)
                for item in source.files:
                    proposed.pack_start(
                        self._make_value_label(
                            _("Save attachment copy: %s") % item.path.name
                        ),
                        False,
                        False,
                        0,
                    )
            if any(
                row.kind in {"father", "mother", "spouse", "child"} for row in selected
            ):
                scope = self._make_value_label(
                    _(
                        "Only ticked relationships are linked. Missing relatives receive the displayed name and gender. Dates, other facts, notes, sources and unticked relatives stay unchanged."
                    )
                )
                scope.set_max_width_chars(58)
                proposed.pack_start(scope, False, False, 0)
            if not selected and not sources:
                proposed.pack_start(
                    self._make_value_label(
                        _("Choose individual changes above to preview the result.")
                    ),
                    False,
                    False,
                    0,
                )
            proposed.show_all()

        cb_refresh_preview()
        preview_scroll = Gtk.ScrolledWindow()
        preview_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        preview_scroll.set_propagate_natural_height(True)
        preview_scroll.set_min_content_height(145)
        preview_scroll.set_max_content_height(190)
        preview_scroll.add(preview)
        return preview_scroll, cb_refresh_preview

    def cb_review_choice(
        self,
        choice: Gtk.CheckButton,
        row: _FSMergeRow,
        on_change: Callable[[], None] | None,
    ) -> None:
        """Stage one checkbox without changing local or provider records."""
        row.selected = row.selectable and choice.get_active()
        if on_change:
            on_change()

    def _selected_merge_rows(self, store: Gtk.TreeStore) -> list[_FSMergeRow]:
        """
        Return the currently checked merge rows from a merge tree store.
        """
        rows: list[_FSMergeRow] = []

        def walk(parent: Any | None = None) -> None:
            tree_iter = (
                store.get_iter_first()
                if parent is None
                else store.iter_children(parent)
            )
            while tree_iter is not None:
                if bool(store.get_value(tree_iter, 0)) and bool(
                    store.get_value(tree_iter, 1)
                ):
                    rows.append(
                        _FSMergeRow(
                            status=str(store.get_value(tree_iter, 2) or ""),
                            section=str(store.get_value(tree_iter, 3) or ""),
                            field=str(store.get_value(tree_iter, 4) or ""),
                            gramps_date=str(store.get_value(tree_iter, 13) or ""),
                            gramps_value=str(store.get_value(tree_iter, 5) or ""),
                            fs_date=str(store.get_value(tree_iter, 14) or ""),
                            fs_value=str(store.get_value(tree_iter, 6) or ""),
                            selected=True,
                            selectable=True,
                            kind=str(store.get_value(tree_iter, 8) or ""),
                            gr_handle=str(store.get_value(tree_iter, 9) or ""),
                            fs_id=str(store.get_value(tree_iter, 10) or ""),
                            gr_extra=str(store.get_value(tree_iter, 11) or ""),
                            fs_extra=str(store.get_value(tree_iter, 12) or ""),
                            field_key=str(store.get_value(tree_iter, 16) or ""),
                        )
                    )
                if store.iter_has_child(tree_iter):
                    walk(tree_iter)
                tree_iter = store.iter_next(tree_iter)

        walk()
        return rows

    def _fs_name_for_row(self, fs_person: Any, row: _FSMergeRow) -> Any:
        """
        Find the FamilySearch name object represented by a merge row.
        """
        if row.fs_id:
            for name in list(getattr(fs_person, "names", []) or []):
                if getattr(name, "id", "") == row.fs_id:
                    return name
        if row.kind == "primary_name":
            return fs_person.preferred_name()
        return None

    def _name_parts_equal(self, left: Name, right: Any) -> bool:
        """
        Compare a Gramps name to a FamilySearch name by given and surname.
        """
        try:
            left_surname = left.get_surname()
        except Exception:
            left_surname = ""
        return (left_surname or "").strip() == (right.akSurname() or "").strip() and (
            left.first_name or ""
        ).strip() == (right.akGiven() or "").strip()

    def _person_has_fs_name(self, gr: Person, fs_name: Any) -> bool:
        """
        Return True when Gramps already has the FamilySearch name.
        """
        names = [gr.get_primary_name()] + list(gr.get_alternate_names() or [])
        return any(name and self._name_parts_equal(name, fs_name) for name in names)

    def _copy_primary_name_to_alternates(self, gr: Person, fs_name: Any) -> None:
        """
        Preserve the current primary Gramps name as an alternate before replacing it.
        """
        primary = gr.get_primary_name()
        if (
            primary is None
            or primary.is_empty()
            or self._name_parts_equal(primary, fs_name)
        ):
            return
        gr.add_alternate_name(Name(source=primary))

    def _merge_name_row(
        self,
        db: Any,
        txn: Any,
        gr: Person,
        fs_person: Any,
        row: _FSMergeRow,
    ) -> bool:
        """
        Copy one selected FamilySearch name into the Gramps person.
        """
        fs_name = self._fs_name_for_row(fs_person, row)
        if fs_name is None:
            return False
        if row.kind == "primary_name":
            self._copy_primary_name_to_alternates(gr, fs_name)
            fs_import.add_name(db, txn, fs_name, gr)
            return True
        if self._person_has_fs_name(gr, fs_name):
            return False
        fs_import.add_name(db, txn, fs_name, gr)
        return True

    def _merge_gender_row(self, gr: Person, fs_person: Any) -> bool:
        """
        Copy FamilySearch gender into the Gramps person.
        """
        fs_gender = getattr(fs_person, "gender", None)
        fs_type = getattr(fs_gender, "type", "")
        if fs_type == "http://gedcomx.org/Male":
            new_gender = Person.MALE
        elif fs_type == "http://gedcomx.org/Female":
            new_gender = Person.FEMALE
        else:
            new_gender = Person.UNKNOWN
        if gr.get_gender() == new_gender:
            return False
        gr.set_gender(new_gender)
        return True

    def _fs_fact_for_row(self, fs_person: Any, row: _FSMergeRow) -> Any:
        """
        Find the FamilySearch fact object represented by a merge row.
        """
        facts = list(getattr(fs_person, "facts", []) or [])
        if row.fs_id:
            for fact in facts:
                if getattr(fact, "id", "") == row.fs_id:
                    return fact
        return None

    def _fs_couple_for_row(self, fs_person: Any, row: _FSMergeRow) -> Any:
        """
        Find the FamilySearch couple relationship represented by a merge row.
        """
        for couple in list(getattr(fs_person, "_spouses", []) or []):
            if row.fs_extra:
                if getattr(couple, "id", "") == row.fs_extra:
                    return couple
                continue
            p1 = getattr(getattr(couple, "person1", None), "resourceId", "")
            p2 = getattr(getattr(couple, "person2", None), "resourceId", "")
            if row.fs_id and row.fs_id in (p1, p2):
                return couple
        return None

    def _fs_couple_fact_for_row(
        self, fs_person: Any, row: _FSMergeRow
    ) -> tuple[Any, Any]:
        """
        Find the FamilySearch couple relationship and fact for a spouse event row.
        """
        couple = self._fs_couple_for_row(fs_person, row)
        if couple is None:
            return None, None
        for fact in list(getattr(couple, "facts", []) or []):
            if row.fs_id and getattr(fact, "id", "") == row.fs_id:
                return couple, fact
        return couple, None

    def _ensure_event_ref(
        self, db: Any, txn: Any, gr: Any, event: Any, *, role: int
    ) -> EventRef:
        """
        Ensure the Gramps person has a reference to an event.
        """
        for event_ref in list(gr.get_event_ref_list() or []):
            if event_ref.ref == event.handle:
                return event_ref
        event_ref = EventRef()
        event_ref.set_role(role)
        event_ref.set_reference_handle(event.get_handle())
        db.commit_event(event, txn)
        gr.add_event_ref(event_ref)
        return event_ref

    def _merge_person_fact_row(
        self, db: Any, txn: Any, gr: Person, fs_person: Any, row: _FSMergeRow
    ) -> Event | bool:
        """
        Copy one selected FamilySearch fact into the Gramps person.
        """
        fs_fact = self._fs_fact_for_row(fs_person, row)
        if fs_fact is None:
            raise ValidationError(_("The incoming fact is no longer available."))

        if row.field_key:
            event = db.get_event_from_handle(row.gr_handle) if row.gr_handle else None
            if event is None:
                event = next(
                    (
                        candidate
                        for ref in gr.get_event_ref_list()
                        if (candidate := db.get_event_from_handle(ref.ref))
                        and fs_utilities.get_fsftid(candidate) == fs_fact.id
                    ),
                    None,
                )
            event = apply_event_fields(db, txn, fs_fact, event, {row.field_key})
            event_ref = self._ensure_event_ref(
                db, txn, gr, event, role=EventRoleType.PRIMARY
            )
            if event.get_type() == EventType.BIRTH:
                gr.set_birth_ref(event_ref)
            elif event.get_type() == EventType.DEATH:
                gr.set_death_ref(event_ref)
            return event

        if row.gr_handle:
            event = db.get_event_from_handle(row.gr_handle)
            if event:
                fs_import.update_event(db, txn, fs_fact, event)
                return event

        event = fs_import.add_event(db, txn, fs_fact, gr)
        if event is None:
            raise ValidationError(_("The selected event could not be imported."))

        event_ref = self._ensure_event_ref(
            db, txn, gr, event, role=EventRoleType.PRIMARY
        )
        try:
            event_type = (
                int(event.type) if hasattr(event.type, "__int__") else event.type
            )
            if event_type == EventType.BIRTH:
                gr.set_birth_ref(event_ref)
            elif event_type == EventType.DEATH:
                gr.set_death_ref(event_ref)
        except Exception:
            pass
        return event

    def _merge_family_fact_row(
        self, db: Any, txn: Any, fs_person: Any, row: _FSMergeRow
    ) -> Event | bool:
        """
        Copy one selected FamilySearch couple fact into a Gramps family.
        """
        _couple, fs_fact = self._fs_couple_fact_for_row(fs_person, row)
        if fs_fact is None or not row.gr_extra:
            raise ValidationError(_("The selected family fact is unavailable."))
        family = db.get_family_from_handle(row.gr_extra)
        if family is None:
            raise ValidationError(_("The selected family is unavailable."))

        if row.field_key:
            event = db.get_event_from_handle(row.gr_handle) if row.gr_handle else None
            if event is None:
                event = next(
                    (
                        candidate
                        for ref in family.get_event_ref_list()
                        if (candidate := db.get_event_from_handle(ref.ref))
                        and fs_utilities.get_fsftid(candidate) == fs_fact.id
                    ),
                    None,
                )
            event = apply_event_fields(db, txn, fs_fact, event, {row.field_key})
            self._ensure_event_ref(db, txn, family, event, role=EventRoleType.FAMILY)
            db.commit_family(family, txn)
            return event

        if row.gr_handle:
            event = db.get_event_from_handle(row.gr_handle)
            if event:
                fs_import.update_event(db, txn, fs_fact, event)
                return event

        event = fs_import.add_event(db, txn, fs_fact, family)
        if event is None:
            raise ValidationError(_("The selected family event could not be imported."))
        if not any(
            event_ref.ref == event.handle
            for event_ref in list(family.get_event_ref_list() or [])
        ):
            event_ref = EventRef()
            event_ref.set_role(EventRoleType.FAMILY)
            event_ref.set_reference_handle(event.get_handle())
            db.commit_event(event, txn)
            family.add_event_ref(event_ref)
        db.commit_family(family, txn)
        return event

    def _fs_child_parent_for_row(
        self, fs_person: Any, row: _FSMergeRow, *, reviewed: bool = False
    ) -> Any:
        """
        Find the FamilySearch child-and-parents relationship for a merge row.
        """
        fsid = getattr(fs_person, "id", "")
        relationships = list(getattr(fs_person, "_parentsCP", []) or []) + list(
            getattr(fs_person, "_childrenCP", []) or []
        )
        expected_parents = None
        if reviewed and row.kind == "child" and row.fs_extra:
            couple = self._fs_couple_for_row(fs_person, row)
            if couple is None:
                return None
            expected_parents = {
                getattr(getattr(couple, key, None), "resourceId", "")
                for key in ("person1", "person2")
            } - {""}
        matches = []
        for rel in relationships:
            child_id = getattr(getattr(rel, "child", None), "resourceId", "")
            parent1 = getattr(getattr(rel, "parent1", None), "resourceId", "")
            parent2 = getattr(getattr(rel, "parent2", None), "resourceId", "")
            if row.kind in ("father", "mother"):
                if child_id == fsid and row.fs_id in (parent1, parent2):
                    matches.append(rel)
            elif row.kind == "child":
                if row.fs_id == child_id and fsid in (parent1, parent2):
                    if (
                        expected_parents is None
                        or {parent1, parent2} - {""} == expected_parents
                    ):
                        matches.append(rel)
        if reviewed and len(matches) > 1:
            raise ValidationError(
                _("More than one parent relationship matches. Refresh the comparison.")
            )
        if matches:
            return matches[0]
        return None

    def _import_related_person(self, importer: Any, fsid: str) -> bool:
        """
        Ensure a FamilySearch relative exists as a Gramps person.
        """
        fsid = (fsid or "").strip()
        if not fsid:
            return False
        self._ensure_person_cached(fsid, with_relatives=False)
        fs_person = deserialize.Person.index.get(fsid)
        if fs_person is None:
            return False
        importer.add_person(self.dbstate.db, importer.txn, fs_person)
        return True

    def _merge_relative_row(
        self, importer: Any, gr: Person, fs_person: Any, row: _FSMergeRow
    ) -> bool:
        """
        Import and link a selected FamilySearch relative row.
        """
        fs_utilities.FS_INDEX_PEOPLE[getattr(fs_person, "id", "")] = gr.handle
        if isinstance(importer, ReviewedRelationshipImporter):
            if row.kind in ("father", "mother", "child"):
                relationship = self._fs_child_parent_for_row(
                    fs_person, row, reviewed=True
                )
                if relationship is None:
                    return False
                importer.add_child(relationship)
            elif row.kind == "spouse":
                relationship = self._fs_couple_for_row(fs_person, row)
                if relationship is None:
                    return False
                importer.add_family(relationship)
            else:
                return False
            return True
        if not self._import_related_person(importer, row.fs_id):
            return False

        if row.kind in ("father", "mother", "child"):
            rel = self._fs_child_parent_for_row(fs_person, row)
            if rel is None:
                return False
            if row.kind == "child":
                parent_ids = [
                    getattr(getattr(rel, "parent1", None), "resourceId", ""),
                    getattr(getattr(rel, "parent2", None), "resourceId", ""),
                ]
                for parent_id in parent_ids:
                    if parent_id and parent_id != getattr(fs_person, "id", ""):
                        self._import_related_person(importer, parent_id)
            importer.add_child(rel)
            return True

        if row.kind == "spouse":
            couple = self._fs_couple_for_row(fs_person, row)
            if couple is None:
                return False
            importer.add_family(couple)
            return True
        return False

    def _apply_selected_merge_rows(
        self,
        row_source: Any,
        gr: Optional[Person],
        fsid: str,
        parent: Gtk.Window,
        expected_revision: int | None = None,
        expected_provider: Any = None,
        expected_session: Any = None,
        expected_epoch: int | None = None,
        confirm: bool = True,
        sources: SourceSelection | None = None,
    ) -> int:
        """
        Apply selected FamilySearch rows into Gramps and return the change count.
        """
        if gr is None:
            WarningDialog(_("Could not resolve the selected person."), parent=parent)
            return 0

        if isinstance(row_source, list):
            rows = self._selected_merge_rows_from_list(row_source)
        else:
            rows = self._selected_merge_rows(row_source)
        selected_sources = sources.selected() if sources is not None else []
        if not rows and not selected_sources:
            WarningDialog(
                _("Select at least one FamilySearch row to merge."), parent=parent
            )
            return 0

        db = self.dbstate.db
        generation = lifecycle.generation
        session = expected_session or tree._fs_session
        if session is None:
            WarningDialog(
                _(
                    "The FamilySearch session is no longer available. Reopen the comparison before merging."
                ),
                parent=parent,
            )
            return 0
        receipt_history = review_history(db, session)
        revision = db.has_changed if expected_revision is None else expected_revision
        original = deepcopy(gr.serialize())
        if not db.is_open() or db.readonly or db.has_changed != revision:
            WarningDialog(
                _(
                    "This comparison is stale or the tree is not writable. Refresh and review the changes again."
                ),
                parent=parent,
            )
            return 0

        confirmation = _(
            "Copy {count} selected FamilySearch item(s) into the Gramps person?"
        ).format(count=len(rows))
        if any(row.kind in {"father", "mother", "spouse", "child"} for row in rows):
            confirmation += "\n\n" + _(
                "Relationship import can create a family and import its other participants, including their facts, notes and sources. Existing local records are retained."
            )
        if confirm:
            question = QuestionDialog2(
                _("FamilySearch Compare/Merge"),
                GLib.markup_escape_text(confirmation),
                _("_Merge"),
                _("_Cancel"),
                parent=parent,
            )
            if not question.run():
                return 0

        if expected_session is not None and (
            tree._fs_session is not expected_session
            or not expected_session.logged
            or expected_session.authorization_epoch != expected_epoch
        ):
            WarningDialog(
                _("The connected account changed. Refresh the comparison."),
                parent=parent,
            )
            return 0

        if (
            expected_provider is not None
            and provider_review_state(deserialize.Person.index.get(fsid))
            != expected_provider
        ):
            WarningDialog(
                _(
                    "The incoming profile changed. Refresh and review the affected fields."
                ),
                parent=parent,
            )
            return 0

        if (
            self.dbstate.db is not db
            or not db.is_open()
            or db.readonly
            or db.has_changed != revision
            or lifecycle.generation != generation
        ):
            WarningDialog(
                _("The tree changed. Refresh the comparison before applying."),
                parent=parent,
            )
            return 0
        try:
            fresh = db.get_person_from_handle(gr.handle)
        except HandleError:
            fresh = None
        if fresh is None or fresh.serialize() != original:
            WarningDialog(
                _(
                    "The person changed. Refresh the comparison before applying changes."
                ),
                parent=parent,
            )
            return 0
        fs_person = deepcopy(deserialize.Person.index.get(fsid))
        if fs_person is None:
            WarningDialog(
                _(
                    "The incoming profile is no longer available. Refresh the comparison."
                ),
                parent=parent,
            )
            return 0
        gr = deepcopy(fresh)
        changed = 0
        receipt_items: list[dict[str, str]] = []
        caches = ImportCacheSnapshot(db)
        try:
            require_review_open(
                db, expected_session or tree._fs_session, fsid, gr.handle
            )
            participants = {} if confirm else {fsid: relationship_identity(fs_person)}
            if not confirm:
                for row in rows:
                    if row.kind not in {"father", "mother", "spouse", "child"}:
                        continue
                    identity = relationship_identity(
                        deserialize.Person.index.get(row.fs_id)
                    )
                    if identity is None or review_value(identity) != row.relative_state:
                        raise ValidationError(
                            _("A relative changed. Refresh the comparison.")
                        )
                    participants[row.fs_id] = identity
            if sources is not None:
                if sources.database is not db:
                    raise ValidationError(
                        _("The source review belongs to another tree.")
                    )
                sources.validate()
            with (
                MediaBatch(
                    db, sources.selected_files() if sources is not None else []
                ) as media,
                DbTxn(_("FamilySearch: Merge selected rows"), db) as txn,
            ):
                applied_events: dict[tuple[str, AnyHandle, str, str], EventHandle] = {}
                attachment_records = (
                    deepcopy(sources.records) if sources is not None else {}
                )
                importer = (
                    fs_import.FSToGrampsImporter()
                    if confirm
                    else ReviewedRelationshipImporter(self.dbstate, txn, participants)
                )
                importer.dbstate = self.dbstate
                importer.txn = txn
                importer.noreimport = True
                importer.fs_TreeImp = self.__class__.fs_Tree

                # Flush direct changes before relationship importers reload this person.
                # Never overwrite their family links with the earlier detached object.
                for row in rows:
                    if row.kind == "gender":
                        changed += int(self._merge_gender_row(gr, fs_person))
                    elif row.kind in ("primary_name", "name"):
                        name_profile = fs_person
                        if not confirm:
                            name_profile = deepcopy(fs_person)
                            for incoming_name in name_profile.names:
                                incoming_name.notes = set()
                        changed += int(
                            self._merge_name_row(db, txn, gr, name_profile, row)
                        )
                    elif row.kind == "fact":
                        event = self._merge_person_fact_row(db, txn, gr, fs_person, row)
                        if isinstance(event, Event):
                            applied_events[self._incoming_event_target(gr, row).key] = (
                                event.handle
                            )
                            attachment_records["Event", event.handle] = deepcopy(
                                event.serialize()
                            )
                        changed += int(bool(event))
                    elif row.kind == "spouse_fact":
                        event = self._merge_family_fact_row(db, txn, fs_person, row)
                        if isinstance(event, Event):
                            applied_events[self._incoming_event_target(gr, row).key] = (
                                event.handle
                            )
                            attachment_records["Event", event.handle] = deepcopy(
                                event.serialize()
                            )
                            family = db.get_family_from_handle(row.gr_extra)
                            attachment_records["Family", family.handle] = deepcopy(
                                family.serialize()
                            )
                        changed += int(bool(event))
                    elif row.kind == "note":
                        changed += int(
                            self._merge_note_row(db, txn, gr, fs_person, row)
                        )
                if changed:
                    db.commit_person(gr, txn)
                    attachment_records["Person", gr.handle] = deepcopy(gr.serialize())
                if selected_sources:
                    assert sources is not None
                    attachments = sources.attachments(applied_events)
                    changed += self._import_fs_sources(
                        gr,
                        sources.items(),
                        attachments=attachments,
                        expected_records=attachment_records,
                        transaction=txn,
                        prepared_media=media,
                    )
                    gr = db.get_person_from_handle(gr.handle)
                for row in rows:
                    if row.kind in ("father", "mother", "spouse", "child"):
                        if not self._merge_relative_row(importer, gr, fs_person, row):
                            raise ValidationError(
                                _("A selected relationship could not be imported.")
                            )
                        changed += 1
                if (
                    self.dbstate.db is not db
                    or not db.is_open()
                    or db.readonly
                    or lifecycle.generation != generation
                    or (
                        expected_session is not None
                        and (
                            tree._fs_session is not expected_session
                            or not expected_session.logged
                            or expected_session.authorization_epoch != expected_epoch
                        )
                    )
                ):
                    raise ValidationError(
                        _("The tree or connected account changed during the import.")
                    )
                mark_transaction_origin(db, txn)
                receipt_items = transaction_receipt(txn)
        except Exception:
            caches.restore()
            save_local_receipt(
                db,
                expected_session or tree._fs_session,
                fsid,
                gr.handle,
                "failed",
                [],
                history=receipt_history,
            )
            LOG.warning("Selected FamilySearch import rolled back", exc_info=True)
            WarningDialog(
                _(
                    "No selected changes were saved. The import failed and was rolled back."
                ),
                parent=parent,
            )
            return 0

        if changed:
            receipt_error = save_local_receipt(
                db,
                expected_session or tree._fs_session,
                fsid,
                gr.handle,
                "applied",
                receipt_items,
                history=receipt_history,
            )
            for source in selected_sources:
                source_error = save_local_receipt(
                    db,
                    expected_session or tree._fs_session,
                    "source:" + source.identifier,
                    gr.handle,
                    "applied",
                    receipt_items,
                    history=receipt_history,
                )
                receipt_error = receipt_error or source_error
            if receipt_error:
                WarningDialog(receipt_error, parent=parent)
        if changed and confirm:
            OkDialog(
                _("FamilySearch Compare/Merge"),
                _("{count} item(s) copied into Gramps.").format(count=changed),
                parent=parent,
            )
        elif not changed:
            WarningDialog(
                _("FamilySearch Compare/Merge"),
                _("No selected rows could be copied into Gramps."),
                parent=parent,
            )
        return changed

    @staticmethod
    def _has_staged_review_choices(
        rows: list[_FSMergeRow], sources: SourceSelection | None
    ) -> bool:
        """Detect incoming selections before a comparison rebuild discards them."""
        return any(row.selected and row.selectable for row in rows) or bool(
            sources and sources.has_staged_choices()
        )

    def _on_compare(self, _btn: Any) -> None:
        active = self.get_active("Person")
        if not active:
            WarningDialog(_("Select a person first."))
            return

        if not (tree._fs_session and tree._fs_session.logged):
            WarningDialog(_("You must login first."))
            return

        # active may be a handle or a Person instance depending on caller
        gr_handle = getattr(active, "handle", None) or active
        comparison_db = self.dbstate.db
        comparison_session = tree._fs_session
        comparison_epoch = getattr(comparison_session, "authorization_epoch", 0)

        def _get_gr() -> Optional[Person]:
            if (
                self.dbstate.db is not comparison_db
                or not comparison_db.is_open()
                or tree._fs_session is not comparison_session
                or not comparison_session.logged
                or getattr(comparison_session, "authorization_epoch", 0)
                != comparison_epoch
            ):
                return None
            try:
                return comparison_db.get_person_from_handle(gr_handle)
            except HandleError:
                return None

        gr = _get_gr()
        if not gr:
            WarningDialog(_("Could not resolve the selected person in the database."))
            return

        fsid = fs_utilities.get_fsftid(gr)
        if not fsid:
            WarningDialog(
                _(
                    "This Gramps person is not linked to FamilySearch yet. Use 'Link person'."
                )
            )
            return

        self._ensure_person_cached(fsid, with_relatives=True)
        self._install_compare_css()

        # ---- Window ----
        modern = bool(config.get("interface.modern-workspace"))
        manager = getattr(self.uistate, "viewmanager", None)
        embedded = (
            modern and manager is not None and hasattr(manager, "workspace_tasks")
        )
        win = self.uistate.window if embedded else Gtk.Window()
        if not embedded:
            win.set_title(_("FamilySearch Compare/Merge"))
            win.set_transient_for(self.uistate.window)
            win.set_default_size(1420, 820)
            win.get_style_context().add_class("fs-compare-window")
            if modern:
                win.get_style_context().add_class("gramps-workspace")

        # headerbar
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.props.title = _("FamilySearch Compare/Merge")
        try:
            gid = gr.get_gramps_id() or ""
        except Exception:
            gid = ""
        subtitle = ("%s  <->  %s" % (gid, fsid)) if gid else fsid
        hb.props.subtitle = subtitle
        if not embedded:
            win.set_titlebar(hb)

        # Action buttons
        btn_refresh = Gtk.Button()
        btn_refresh.set_tooltip_text(_("Refresh from FamilySearch"))
        btn_refresh.add(
            Gtk.Image.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        )
        hb.pack_end(btn_refresh)

        btn_import_sources = Gtk.Button()
        btn_import_sources.set_tooltip_text(_("Import sources..."))
        btn_import_sources.add(
            Gtk.Image.new_from_icon_name(
                "document-import-symbolic", Gtk.IconSize.BUTTON
            )
        )
        hb.pack_end(btn_import_sources)

        btn_close = Gtk.Button()
        btn_close.set_tooltip_text(_("Close"))
        btn_close.add(
            Gtk.Image.new_from_icon_name("window-close-symbolic", Gtk.IconSize.BUTTON)
        )
        hb.pack_end(btn_close)

        # ---- Main layout ---
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.get_style_context().add_class("fs-compare-wrap")
        if embedded:
            outer.get_style_context().add_class("gramps-review-workspace")
        else:
            win.add(outer)

        def cb_close_review(*args: Any) -> None:
            """Close only this review, retaining the main application and its tree."""
            if embedded:
                outer.destroy()
            else:
                win.destroy()

        instruction = Gtk.Label(
            label=_(
                "Review FamilySearch differences, choose the rows to copy, "
                "then merge them into Gramps. The direction is FamilySearch "
                "to Gramps only."
            )
        )
        instruction.set_xalign(0.0)
        instruction.set_line_wrap(True)
        instruction.get_style_context().add_class("fs-merge-instruction")
        if not modern:
            outer.pack_start(instruction, False, False, 0)
        refresh_widgets: dict[str, Any] = {}
        if modern:
            heading = self._make_value_label(_("Review incoming changes"), bold=True)
            heading.set_selectable(False)
            heading.set_can_focus(True)
            heading.get_style_context().add_class("gramps-person-name")
            heading.set_max_width_chars(34)
            review_header = Gtk.Box(spacing=18)
            review_header.set_name("comparison-header")
            review_header.pack_start(heading, True, True, 0)
            branding = Gtk.Box(spacing=5)
            branding.set_valign(Gtk.Align.CENTER)
            branding.pack_start(provider_icon("FamilySearch", 38), False, False, 0)
            brand = Gtk.Label(label="FamilySearch")
            brand.get_style_context().add_class("gramps-comparison-provider")
            branding.pack_start(brand, False, False, 0)
            review_header.pack_end(branding, False, False, 0)
            outer.pack_start(review_header, False, False, 0)
            refresh_notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            refresh_notice.set_name("comparison-refresh-confirmation")
            refresh_notice.get_style_context().add_class("gramps-person-card")
            refresh_notice.set_no_show_all(True)
            refresh_message = self._make_value_label(
                _(
                    "Refreshing retrieves the FamilySearch comparison again and clears your current review choices, including staged file attachments. Nothing is applied to your tree."
                )
            )
            refresh_message.set_line_wrap(True)
            refresh_message.set_xalign(0)
            refresh_notice.pack_start(refresh_message, False, True, 0)
            refresh_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            keep_reviewing = Gtk.Button(label=_("Keep reviewing"))
            refresh_clear = Gtk.Button(label=_("Refresh and clear choices"))
            refresh_actions.pack_end(refresh_clear, False, False, 0)
            refresh_actions.pack_end(keep_reviewing, False, False, 0)
            refresh_notice.pack_start(refresh_actions, False, True, 0)
            outer.pack_start(refresh_notice, False, True, 0)
            refresh_status = Gtk.Label()
            refresh_status.set_xalign(0)
            refresh_status.set_line_wrap(True)
            refresh_status.set_no_show_all(True)
            refresh_status.set_name("comparison-refresh-status")
            outer.pack_start(refresh_status, False, True, 0)
            refresh_widgets = {
                "heading": heading,
                "notice": refresh_notice,
                "status": refresh_status,
                "keep": keep_reviewing,
                "confirm": refresh_clear,
                "refresh": btn_refresh,
            }
            name, _life, _identifier = self._gr_header_text(gr)
            context = self._make_value_label(
                _("%(person)s · FamilySearch tree profile · %(identifier)s")
                % {"person": name, "identifier": fsid}
            )
            context.set_selectable(False)
            context_row = Gtk.Box(spacing=12)
            context_row.pack_start(context, True, True, 0)
            source_button = Gtk.MenuButton(label=_("Source details"))
            source_button.set_name("comparison-source-toggle")
            source_button.set_no_show_all(True)
            context_row.pack_end(source_button, False, False, 0)
            outer.pack_start(context_row, False, False, 0)

        screening_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.pack_start(screening_host, False, False, 0)
        screening_history = review_history(comparison_db, comparison_session)
        notebook = Gtk.Notebook()
        notebook.set_scrollable(True)
        notebook.get_style_context().add_class("fs-compare-notebook")
        source_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        preview_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if modern:
            review_content = Gtk.Paned()
            review_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            review_left.pack_start(notebook, True, True, 0)
            review_left.pack_start(preview_host, False, False, 0)
            review_content.pack1(review_left, True, False)
            source_host.set_size_request(300, -1)
            review_content.pack2(source_host, False, False)
            outer.pack_start(review_content, True, True, 0)
            source_popover = Gtk.Popover.new(source_button)
            source_popover.get_style_context().add_class("gramps-workspace")
            source_button.set_popover(source_popover)
            source_layout: dict[str, Any] = {"compact": False, "idle": 0}

            def cb_resize_sources() -> bool:
                """Move the same inspector out of the main pane on small windows."""
                source_layout["idle"] = 0
                compact = source_layout["compact"]
                parent = source_host.get_parent()
                destination = source_popover if compact else review_content
                if parent is not destination:
                    source_popover.popdown()
                    if parent is not None:
                        parent.remove(source_host)
                    if compact:
                        source_host.set_size_request(
                            340, min(600, max(260, win.get_allocated_height() - 260))
                        )
                        source_popover.add(source_host)
                    else:
                        source_host.set_size_request(300, -1)
                        review_content.pack2(source_host, False, False)
                    source_host.show_all()
                source_button.set_visible(compact)
                for child in preview_host.get_children():
                    if isinstance(child, Gtk.Expander):
                        child.set_expanded(not compact)
                return False

            def cb_allocate_sources(widget: Gtk.Widget, allocation: Any) -> None:
                """Schedule reparenting outside the native size allocation callback."""
                compact = (
                    allocation.width
                    < 1100 * config.get("interface.workspace-text-scale") / 125
                )
                if compact != source_layout["compact"]:
                    source_layout["compact"] = compact
                    if not source_layout["idle"]:
                        source_layout["idle"] = GLib.idle_add(cb_resize_sources)

            review_content.connect("size-allocate", cb_allocate_sources)
        else:
            outer.pack_start(notebook, True, True, 0)

        # merge tab
        merge_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        merge_state: dict[str, Any] = {"rows": []}
        notebook.append_page(
            merge_host if modern else self._wrap_scroller(merge_host, min_h=560),
            Gtk.Label(
                label=(
                    _("Facts")
                    if config.get("interface.modern-workspace")
                    else _("Merge")
                )
            ),
        )
        relationship_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if modern:
            notebook.append_page(relationship_host, Gtk.Label(label=_("Relationships")))

        # audit/details tab: preserves the original overview table.
        tv_overview, model_overview = self._make_overview_tree_model()
        tv_overview.get_style_context().add_class("fs-compare-treeview")
        self._tune_treeview(tv_overview, "overview")
        self._install_treeview_row_tints(tv_overview)
        notebook.append_page(
            self._wrap_scroller(tv_overview, min_h=180 if modern else 420),
            Gtk.Label(label=_("Audit Details")),
        )

        # notes tab
        tv_notes, model_notes = self._make_notes_tree()
        tv_notes.get_style_context().add_class("fs-compare-treeview")
        self._tune_treeview(tv_notes, "notes")
        self._install_treeview_row_tints(tv_notes)
        note_choices_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        notes_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if modern:
            notes_page.pack_start(note_choices_host, True, True, 0)
            note_audit = Gtk.Expander(label=_("All person and relationship notes"))
            note_audit.add(self._wrap_scroller(tv_notes, min_h=140))
            notes_page.pack_start(note_audit, False, False, 0)
        else:
            notes_page.pack_start(
                self._wrap_scroller(tv_notes, min_h=420), True, True, 0
            )
        notebook.append_page(notes_page, Gtk.Label(label=_("Notes")))

        # sources tab
        tv_sources, model_sources = self._make_sources_tree()
        tv_sources.get_style_context().add_class("fs-compare-treeview")
        try:
            tv_sources.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        except Exception:
            pass
        self._tune_treeview(tv_sources, "sources")
        self._install_treeview_row_tints(tv_sources)
        source_choices_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        source_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if modern:
            source_page.pack_start(
                self._wrap_scroller(source_choices_host, min_h=180), True, True, 0
            )
            source_audit = Gtk.Expander(
                label=_("Existing citations and source comparison details")
            )
            source_audit.add(self._wrap_scroller(tv_sources, min_h=140))
            source_page.pack_start(source_audit, False, False, 0)
        else:
            source_page.pack_start(
                self._wrap_scroller(tv_sources, min_h=420), True, True, 0
            )
        notebook.append_page(source_page, Gtk.Label(label=_("Sources")))
        if modern:
            notebook.reorder_child(notebook.get_nth_page(notebook.get_n_pages() - 1), 2)

        media_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if modern:
            notebook.append_page(media_host, Gtk.Label(label=_("Media")))
            notebook.reorder_child(media_host, 3)

        # key/legend row
        if not modern:
            outer.pack_end(self._build_legend(), False, False, 0)

        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_box.get_style_context().add_class("gramps-review-actions")
        if modern:
            scope = self._make_value_label(
                _("Tick what to copy. Blank keeps your data. One Apply, one Undo.")
            )
            scope.set_selectable(False)
            action_box.pack_start(scope, True, True, 0)
        else:
            action_box.set_halign(Gtk.Align.END)

        btn_merge_text = Gtk.Button(
            label=(
                _("Apply selected")
                if config.get("interface.modern-workspace")
                else _("Merge selected")
            )
        )
        btn_refresh_text = Gtk.Button(label=_("Refresh"))
        btn_import_sources_text = Gtk.Button(label=_("Import sources..."))
        btn_close_text = Gtk.Button(label=_("Cancel") if modern else _("Close"))

        btn_merge_text.get_style_context().add_class("suggested-action")
        if modern:
            action_box.pack_end(btn_merge_text, False, False, 0)
            action_box.pack_end(btn_close_text, False, False, 0)
            select_all = Gtk.Button(label=_("Select all available"))
            clear_all = Gtk.Button(label=_("Clear selection"))
            context_row.pack_end(clear_all, False, False, 0)
            context_row.pack_end(select_all, False, False, 0)
            btn_refresh_text.set_valign(Gtk.Align.CENTER)
            review_header.pack_end(btn_refresh_text, False, False, 0)
        else:
            action_box.pack_end(btn_close_text, False, False, 0)
            action_box.pack_end(btn_merge_text, False, False, 0)
            action_box.pack_end(btn_import_sources_text, False, False, 0)
            action_box.pack_end(btn_refresh_text, False, False, 0)
        selected_summary = Gtk.Label()
        selected_summary.set_line_wrap(True)
        selected_summary.set_max_width_chars(30)
        selected_summary.get_style_context().add_class("gramps-person-section")
        if modern:
            action_box.pack_end(selected_summary, False, False, 12)
        inspector_state: dict[str, SourceInspector] = {}
        source_selection: dict[str, SourceSelection] = {}

        def cb_bulk_choices(button: Gtk.Button, selected: bool) -> None:
            """Select only the explicit supported operations shown in this review."""

            def choose(widget: Gtk.Widget) -> None:
                """Traverse visible field controls without touching audit toggles."""
                if (
                    isinstance(widget, Gtk.CheckButton)
                    and widget.get_name() == "incoming-field-choice"
                ):
                    if widget.get_sensitive():
                        widget.set_active(selected)
                elif isinstance(widget, Gtk.Container):
                    for child in widget.get_children():
                        choose(child)

            choose(merge_host)
            choose(relationship_host)
            choose(note_choices_host)
            sources = source_selection.get("widget")
            if sources is not None:
                sources.select_all(selected)

        if modern:
            select_all.connect("clicked", cb_bulk_choices, True)
            clear_all.connect("clicked", cb_bulk_choices, False)

        def cb_selected_source(selection: Gtk.TreeSelection) -> None:
            """Follow the last selected incoming source while preserving all choices."""
            model, paths = selection.get_selected_rows()
            inspector = inspector_state.get("widget")
            if inspector is not None and model is not None:
                for path in reversed(paths):
                    identifier = model[path][11]
                    if identifier in inspector.source_ids:
                        inspector.select_source(identifier)
                        break

        tv_sources.get_selection().connect("changed", cb_selected_source)

        outer.pack_end(action_box, False, False, 0)

        def do_fill_all(force: bool = False) -> bool:
            """Refresh a pure preview within the captured tree/account context."""
            if not _get_gr():
                cb_close_review()
                return False
            if force:
                self._ensure_person_cached(fsid, with_relatives=True, force=True)

            gr_local = _get_gr()
            if not gr_local:
                return False
            if fs_utilities.get_fsftid(gr_local) != fsid:
                cb_close_review()
                return False
            merge_state["revision"] = comparison_db.has_changed

            model_overview.clear()
            self._fill_overview(model_overview, gr_local, fsid)

            model_notes.clear()
            self._fill_notes(model_notes, gr_local, fsid)

            model_sources.clear()
            self._fill_sources(model_sources, gr_local, fsid, parent=win)
            for child in screening_host.get_children():
                child.destroy()
            try:
                screening_host.pack_start(
                    HintReview(
                        local_record(comparison_db, gr_local),
                        incoming_record(deserialize.Person.index.get(fsid)),
                        screening_history,
                    ),
                    False,
                    False,
                    0,
                )
            except (ValueError, TypeError, AttributeError, HandleError):
                LOG.warning("Incoming hint could not be assessed", exc_info=True)
                screening_host.pack_start(
                    Gtk.Label(
                        label=_(
                            "Cannot assess yet — screening data is unavailable. Review the original record."
                        )
                    ),
                    False,
                    False,
                    0,
                )
            screening_host.show_all()
            for child in list(merge_host.get_children() or []):
                child.destroy()
            if modern:
                merge_rows = self._collect_merge_rows(gr_local, fsid)
                for child in preview_host.get_children():
                    child.destroy()
                preview, refresh_result = self._build_review_preview(
                    gr_local,
                    merge_rows,
                    lambda: (
                        source_selection["widget"].selected()
                        if "widget" in source_selection
                        else []
                    ),
                )
                media_state: dict[str, Any] = {"files": None}

                def cb_refresh_preview() -> None:
                    """Keep the result and action summary on the same set of decisions."""
                    if refresh_widgets:
                        refresh_widgets["status"].hide()
                    refresh_result()
                    count = sum(row.selected and row.selectable for row in merge_rows)
                    sources = source_selection.get("widget")
                    if sources is not None:
                        sources.sync_events(
                            {
                                self._incoming_event_target(gr_local, row).key
                                for row in merge_rows
                                if row.kind in ("fact", "spouse_fact")
                                and row.selected
                                and row.selectable
                            }
                        )
                    selected_sources = sources.selected() if sources is not None else []
                    count += len(selected_sources)
                    selected_files = (
                        sources.selected_files() if sources is not None else []
                    )
                    file_state = tuple(
                        (choice.identifier, tuple(item.digest for item in choice.files))
                        for choice in selected_sources
                        if choice.files
                    )
                    if file_state != media_state["files"]:
                        media_state["files"] = file_state
                        for child in media_host.get_children():
                            child.destroy()
                        media_host.pack_start(
                            self._build_review_media(fsid, sources), True, True, 0
                        )
                        media_host.show_all()
                        notebook.set_tab_label(
                            media_host,
                            self._review_tab(
                                _("Media"),
                                len(
                                    media_attachments(
                                        deserialize.Person.index.get(fsid)
                                    )
                                )
                                + len({item.digest for item in selected_files}),
                                _(
                                    "Retrieved media references and selected local attachment files."
                                ),
                            ),
                        )
                    changes_text = (
                        ngettext("%d selected change", "%d selected changes", count)
                        % count
                    )
                    file_count = len({item.digest for item in selected_files})
                    files_text = (
                        ngettext("%d file", "%d files", file_count) % file_count
                        if file_count
                        else _("Local tree only")
                    )
                    selected_summary.set_text(
                        _("%(changes)s · %(files)s")
                        % {"changes": changes_text, "files": files_text}
                    )
                    btn_merge_text.set_sensitive(
                        bool(count)
                        and not comparison_db.readonly
                        and all(choice.targets for choice in selected_sources)
                    )

                cb_refresh_preview()
                preview_expander = Gtk.Expander(label=_("Selected changes"))
                preview_expander.set_expanded(not source_layout["compact"])
                preview_expander.add(preview)
                preview_host.pack_start(preview_expander, False, False, 0)
                preview_host.show_all()
                relationship_kinds = {"father", "mother", "spouse", "child"}
                nonfact_kinds = relationship_kinds | {"note"}
                merge_board = self._build_review_board(
                    [row for row in merge_rows if row.kind not in nonfact_kinds],
                    cb_refresh_preview,
                )
                for child in note_choices_host.get_children():
                    child.destroy()
                note_choices_host.pack_start(
                    self._build_review_board(
                        [row for row in merge_rows if row.kind == "note"],
                        cb_refresh_preview,
                    ),
                    True,
                    True,
                    0,
                )
                note_choices_host.show_all()
                for child in relationship_host.get_children():
                    child.destroy()
                relationship_host.pack_start(
                    self._build_review_board(
                        [row for row in merge_rows if row.kind in relationship_kinds],
                        cb_refresh_preview,
                    ),
                    True,
                    True,
                    0,
                )
                relationship_host.show_all()
                for child in source_host.get_children():
                    child.destroy()
                inspector = self._build_review_sources(fsid)
                inspector_state["widget"] = inspector
                source_host.pack_start(inspector, True, True, 0)
                source_host.show_all()
                for child in source_choices_host.get_children():
                    child.destroy()
                sources = SourceSelection(
                    comparison_db,
                    gr_local,
                    deserialize.Person.index.get(fsid),
                    cb_refresh_preview,
                    inspector.select_source,
                    incoming_events=self._incoming_source_events(gr_local, merge_rows),
                )
                source_selection["widget"] = sources
                source_choices_host.pack_start(sources, True, True, 0)
                source_choices_host.show_all()
                cb_refresh_preview()
                for page, title, count, description in (
                    (
                        merge_host,
                        _("Facts"),
                        sum(row.kind not in nonfact_kinds for row in merge_rows),
                        _(
                            "Comparison fields, including matching fields. These are not selected changes."
                        ),
                    ),
                    (
                        relationship_host,
                        _("Relationships"),
                        sum(row.kind in relationship_kinds for row in merge_rows),
                        _("Relationship comparison rows, including matches."),
                    ),
                    (
                        notebook.get_nth_page(2),
                        _("Sources"),
                        len(sources.choices),
                        _(
                            "Incoming sources available for selection. Existing citations remain in the expandable audit details."
                        ),
                    ),
                ):
                    notebook.set_tab_label(
                        page, self._review_tab(title, count, description)
                    )
            else:
                merge_board, merge_rows = self._build_merge_board(gr_local, fsid)
            merge_state["rows"] = merge_rows
            merge_host.pack_start(merge_board, True, True, 0)
            merge_host.show_all()

            merge_state["provider"] = provider_review_state(
                deserialize.Person.index.get(fsid)
            )
            return True

        def do_import_sources(_btn: Any) -> None:
            """Recheck the tree before opening the native source import workflow."""
            person = _get_gr()
            if not person or comparison_db.readonly:
                return
            if fs_utilities.get_fsftid(person) != fsid:
                cb_close_review()
                return
            if self._import_sources_dialog(person, fsid):
                do_fill_all()

        def do_merge_selected(_btn: Any) -> None:
            """Apply only against the database revision used to draw this preview."""
            changed = self._apply_selected_merge_rows(
                merge_state.get("rows", []),
                _get_gr(),
                fsid,
                win,
                expected_revision=merge_state.get("revision"),
                expected_provider=merge_state.get("provider"),
                expected_session=comparison_session,
                expected_epoch=comparison_epoch,
                confirm=not modern,
                sources=source_selection.get("widget") if modern else None,
            )
            if changed:
                do_fill_all(False)
                if modern:
                    selected_summary.set_text(
                        _("%d items saved · Undo is available") % changed
                    )

        def perform_refresh() -> None:
            """Refresh from FamilySearch only after explicit review-choice consent."""
            refreshed = do_fill_all(True)
            if modern and refreshed and _get_gr():
                refresh_widgets["status"].set_text(
                    _("Comparison refreshed. Review choices cleared.")
                )
                refresh_widgets["status"].show()
                refresh_widgets["heading"].grab_focus()

        def cb_request_refresh(_button: Any) -> None:
            """Keep staged review choices until the user confirms discarding them."""
            if modern and self._has_staged_review_choices(
                merge_state.get("rows", []), source_selection.get("widget")
            ):
                refresh_widgets["status"].hide()
                refresh_widgets["notice"].set_visible(True)
                for child in refresh_widgets["notice"].get_children():
                    child.show_all()
                refresh_widgets["keep"].grab_focus()
                return
            perform_refresh()

        def cb_keep_reviewing(_button: Any) -> None:
            """Dismiss the notice without rebuilding or clearing staged choices."""
            refresh_widgets["notice"].hide()
            refresh_widgets["refresh"].grab_focus()

        def cb_confirm_refresh(_button: Any) -> None:
            """Discard only staged in-memory review choices after explicit consent."""
            refresh_widgets["notice"].hide()
            perform_refresh()

        btn_refresh.connect("clicked", cb_request_refresh)
        btn_refresh_text.connect("clicked", cb_request_refresh)
        if modern:
            refresh_widgets["keep"].connect("clicked", cb_keep_reviewing)
            refresh_widgets["confirm"].connect("clicked", cb_confirm_refresh)

        btn_import_sources.connect("clicked", do_import_sources)
        btn_import_sources_text.connect("clicked", do_import_sources)
        btn_merge_text.connect("clicked", do_merge_selected)

        btn_close.connect("clicked", cb_close_review)
        btn_close_text.connect("clicked", cb_close_review)

        if not embedded:
            win.set_destroy_with_parent(True)

        def cb_tree_changed(*args: Any) -> None:
            """Invalidate comparisons immediately when their tree lifetime ends."""
            cb_close_review()

        connections = [
            self.dbstate.connect(signal, cb_tree_changed)
            for signal in ("database-changed", "no-database")
        ]

        def cb_destroy(*args: Any) -> None:
            """Release tree observers when the comparison closes."""
            for ident in connections:
                self.dbstate.disconnect(ident)
            connections.clear()
            if modern:
                if source_layout["idle"]:
                    GLib.source_remove(source_layout["idle"])
                    source_layout["idle"] = 0
                source_popover.destroy()

        outer.connect("destroy", cb_destroy)
        do_fill_all(False)
        if not _get_gr():
            cb_close_review()
            return
        if embedded:
            assert manager is not None
            manager.workspace_tasks.open_panel(_("Review incoming changes"), outer)
        else:
            win.show_all()
        notebook.set_current_page(0)

    def _canon_fs_web(self, url: Optional[str]) -> str:
        return fs_import.normalize_source_url(url)

    def _step_progress_meter(self, progress: ProgressMeter, header: str) -> None:
        """
        Advance a progress meter while updating its header text.
        """
        progress.set_header(header)
        progress.step()

    def _collect_compare_source_ids(self, fs_person: Any) -> list[str]:
        """
        Return ordered FamilySearch source description IDs for a compare person.
        """
        return list(
            dict.fromkeys(
                attachment.reference.descriptionId
                for attachment in fs_utilities.source_attachments(fs_person)
            )
        )

    def _prepare_compare_sources(
        self, fsid: str, parent: Any | None = None
    ) -> tuple[Any, dict[str, Any], list[str]]:
        """
        Load and hydrate FamilySearch sources for the compare dialog.
        """
        parent_window = parent
        try:
            if parent_window and not parent_window.get_visible():
                parent_window = None
        except Exception:
            parent_window = None
        if parent_window is None:
            parent_window = getattr(self.uistate, "window", None)
        progress = ProgressMeter(
            _("FamilySearch Compare"),
            _("Preparing FamilySearch sources"),
            parent=parent_window,
        )
        try:
            fs_person = deserialize.Person.index.get(fsid) or deserialize.Person()
            fetch_total = 1 + len(getattr(fs_person, "_spouses", []) or [])
            progress.set_pass(_("Loading source links (1/2)"), max(fetch_total, 1))
            self._ensure_sources_cached(
                fsid,
                progress_callback=lambda header: self._step_progress_meter(
                    progress, header
                ),
            )

            fs_person = deserialize.Person.index.get(fsid) or deserialize.Person()
            source_ids = self._collect_compare_source_ids(fs_person)
            for sdid in source_ids:
                if sdid in deserialize.SourceDescription._index:
                    continue
                sd_new = deserialize.SourceDescription()
                sd_new.id = sdid
                deserialize.SourceDescription._index[sdid] = sd_new
                try:
                    if self.__class__.fs_Tree is not None:
                        self.__class__.fs_Tree.sourceDescriptions.add(sd_new)
                except Exception:
                    pass
            progress.set_pass(
                _("Parsing source details (2/2)"), max(len(source_ids), 1)
            )
            if self.__class__.fs_Tree is not None and source_ids:
                fs_import.fetch_source_dates(
                    self.__class__.fs_Tree,
                    source_ids=source_ids,
                    progress_callback=lambda header: self._step_progress_meter(
                        progress, header
                    ),
                )

            return fs_person, self._gather_sr_meta(fsid), source_ids
        finally:
            progress.close()

    # ------------------ models / columns ------------------

    def _make_overview_tree_model(self):
        titles = [
            (" ", 1, 18, COLOR),  # color pill column
            (_("Property"), 2, 180),
            (_("Gramps date"), 3, 115),
            (_("Gramps value"), 4, 420),
            (_("FS date"), 5, 115),
            (_("FamilySearch value"), 6, 420),
            (" ", NOSORT, 1),
            ("x", 8, 5, TOGGLE, True, self._toggle_noop),
            (_("xType"), NOSORT, 0),
            (_("xGr"), NOSORT, 0),
            (_("xFs"), NOSORT, 0),
            (_("xGr2"), NOSORT, 0),
            (_("xFs2"), NOSORT, 0),
        ]
        treeview = Gtk.TreeView()
        model = ListModel(treeview, titles, list_mode="tree")
        return treeview, model

    def _make_notes_tree(self):
        treeview = Gtk.TreeView()
        titles = [
            (" ", 1, 18, COLOR),
            (_("Scope"), 2, 110),
            (_("Title"), 3, 220),
            (_("Gramps"), 4, 460),
            (_("FS Title"), 5, 220),
            (_("FamilySearch"), 6, 460),
        ]
        model = ListModel(treeview, titles, list_mode="tree")
        return treeview, model

    def _make_sources_tree(self):
        treeview = Gtk.TreeView()
        titles = [
            (" ", 1, 18, COLOR),
            (_("Kind"), 2, 90),
            (_("Gramps date"), 3, 110),
            (_("Gramps title"), 4, 260),
            (_("Gramps URL"), 5, 280),
            (_("FS date"), 6, 110),
            (_("FS title"), 7, 260),
            (_("FS URL"), 8, 280),
            (_("Tags"), 9, 220),
            (_("Contributor"), 10, 130),
            (_("Modified"), 11, 165),
            (_("FS ID"), NOSORT, 0),
        ]
        model = ListModel(treeview, titles, list_mode="tree")
        return treeview, model

    # ------------------ fills ------------------

    def _fill_overview(self, model: ListModel, gr: Person, fsid: str):
        fs_person = deserialize.Person.index.get(fsid) or deserialize.Person()
        try:
            compare_fs_to_gramps(
                fs_person, gr, self.dbstate.db, model=model, dupdoc=True, persist=False
            )
        except Exception as e:
            WarningDialog(_("Compare failed: {e}").format(e=str(e)))

    def _fill_notes(self, model: Any, gr: Person, fsid: str):
        self._ensure_notes_cached(fsid)
        fs_person = deserialize.Person.index.get(fsid) or deserialize.Person()
        if not fs_person:
            return

        em = "_"
        fs_placeholder = (
            em if self.__class__.fs_Tree else _("Not connected to FamilySearch")
        )

        note_handles = gr.get_note_list()
        fs_notes_remaining = fs_person.notes.copy()

        def _take_matching_note(notes: Any, note_id: Optional[str], subject: str):
            match = None
            if note_id:
                for fs_note in notes:
                    if getattr(fs_note, "id", None) == note_id:
                        match = fs_note
                        break
            if match is None:
                for fs_note in notes:
                    if getattr(fs_note, "subject", None) == subject:
                        match = fs_note
                        break
            if match is not None:
                try:
                    notes.remove(match)
                except Exception:
                    pass
            return match

        # person notes
        for nh in note_handles:
            n = self.dbstate.db.get_note_from_handle(nh)
            note_text = n.get()
            title = _(n.type.xml_str())
            fs_text = fs_placeholder
            fs_title = ""
            gr_note_id = None
            try:
                for t in n.text.get_tags():
                    if t.name.name == "LINK" and t.value.startswith("_fsftid="):
                        gr_note_id = t.value[8:]
                        break
            except Exception:
                pass

            found = _take_matching_note(fs_notes_remaining, gr_note_id, title)
            if found:
                fs_title = found.subject or ""
                fs_text = found.text or ""
                color = (
                    "green"
                    if (
                        fs_title == title
                        and (
                            fs_text == note_text
                            or (
                                note_text.startswith("\ufeff")
                                and fs_text == note_text[1:]
                            )
                        )
                    )
                    else "orange"
                )
            else:
                color = "yellow"

            model.add(
                self._ui_row(
                    [
                        color,
                        _("Person"),
                        title,
                        note_text,
                        fs_title or em,
                        fs_text or em,
                    ]
                )
            )

        # FS-only person notes
        for fs_note in fs_notes_remaining:
            model.add(
                self._ui_row(
                    [
                        "yellow3",
                        _("Person"),
                        _("(missing in Gramps)"),
                        em,
                        fs_note.subject or "",
                        fs_note.text or "",
                    ]
                )
            )

        # family (spouse) notes
        fs_couples_remaining = fs_person._spouses.copy()
        for fam_h in gr.get_family_handle_list():
            fam = self.dbstate.db.get_family_from_handle(fam_h)
            if not fam:
                continue
            spouse_h = (
                fam.mother_handle
                if fam.mother_handle != gr.handle
                else fam.father_handle
            )
            spouse = (
                self.dbstate.db.get_person_from_handle(spouse_h) if spouse_h else None
            )
            spouse_fsid = fs_utilities.get_fsftid(spouse) if spouse else ""
            fs_rel = None
            for rel in list(fs_couples_remaining):
                p1 = rel.person1.resourceId if rel.person1 else ""
                p2 = rel.person2.resourceId if rel.person2 else ""
                if spouse_fsid in (p1, p2):
                    fs_rel = rel
                    fs_couples_remaining.remove(rel)
                    break

            rel_notes: set = set()
            if fs_rel:
                rel_notes = fs_rel.notes.copy()

            for nh in fam.get_note_list():
                n = self.dbstate.db.get_note_from_handle(nh)
                note_text = n.get()
                title = _(n.type.xml_str())
                fs_text = fs_placeholder
                fs_title = ""
                gr_note_id = None
                try:
                    for t in n.text.get_tags():
                        if t.name.name == "LINK" and t.value.startswith("_fsftid="):
                            gr_note_id = t.value[8:]
                            break
                except Exception:
                    pass

                found = _take_matching_note(rel_notes, gr_note_id, title)
                if found:
                    fs_title = found.subject or ""
                    fs_text = found.text or ""
                    color = (
                        "green"
                        if (
                            fs_title == title
                            and (
                                fs_text == note_text
                                or (
                                    note_text.startswith("\ufeff")
                                    and fs_text == note_text[1:]
                                )
                            )
                        )
                        else "orange"
                    )
                else:
                    color = "yellow"

                model.add(
                    self._ui_row(
                        [
                            color,
                            _("Family"),
                            title,
                            note_text,
                            fs_title or em,
                            fs_text or em,
                        ]
                    )
                )

            for fs_note in rel_notes:
                model.add(
                    self._ui_row(
                        [
                            "yellow3",
                            _("Family"),
                            _("(missing in Gramps)"),
                            em,
                            fs_note.subject or "",
                            fs_note.text or "",
                        ]
                    )
                )

        for rel in fs_couples_remaining:
            for fs_note in rel.notes:
                model.add(
                    self._ui_row(
                        [
                            "yellow3",
                            _("Family"),
                            _("(missing in Gramps)"),
                            em,
                            fs_note.subject or "",
                            fs_note.text or "",
                        ]
                    )
                )

    def _fill_sources(
        self, model: Any, gr: Person, fsid: str, parent: Any | None = None
    ) -> None:
        fs_person, source_meta, source_ids = self._prepare_compare_sources(
            fsid, parent=parent
        )
        em = "_"
        fs_placeholder = (
            em if self.__class__.fs_Tree else _("Not connected to FamilySearch")
        )

        # Collect FS SourceDescription IDs referenced by person + spouse relationships
        fs_source_ids: dict[str, None] = {sdid: None for sdid in source_ids}

        # Collect Gramps citations across person + events + families
        citation_handles: set[str] = set(gr.get_citation_list() or [])

        for er in gr.get_event_ref_list() or []:
            try:
                ev = self.dbstate.db.get_event_from_handle(er.ref)
                if ev:
                    citation_handles.update(ev.get_citation_list() or [])
            except Exception:
                pass

        for fam_h in gr.get_family_handle_list() or []:
            try:
                fam = self.dbstate.db.get_family_from_handle(fam_h)
            except Exception:
                fam = None
            if not fam:
                continue

            try:
                citation_handles.update(fam.get_citation_list() or [])
            except Exception:
                pass

            for er in fam.get_event_ref_list() or []:
                try:
                    ev = self.dbstate.db.get_event_from_handle(er.ref)
                    if ev:
                        citation_handles.update(ev.get_citation_list() or [])
                except Exception:
                    pass

        # Row-per-Gramps-citation
        for ch in citation_handles:
            c = self.dbstate.db.get_citation_from_handle(ch)
            if not c:
                continue

            src_gr = fs_import.IntermediateSource()
            src_gr.from_gramps(self.dbstate.db, c)

            title: str = src_gr.citation_title or ""
            note_text = (src_gr.note_text or "").strip()
            gr_url: str = self._canon_fs_web(getattr(src_gr, "url", None))
            date: str = fs_import.normalize_source_date(
                fs_utilities.gramps_date_to_formal(c.date)
            )

            sd_id: str = fs_utilities.get_fsftid(c) or ""

            color = "yellow"
            fs_title: str = ""
            fs_date: str = ""
            fs_url: str = ""
            fs_text: str = fs_placeholder
            kind: str = ""
            tags_disp: str = ""
            contributor: str = ""
            modified: str = ""

            sd_obj: Optional[deserialize.SourceDescription] = (
                deserialize.SourceDescription._index.get(sd_id) if sd_id else None
            )

            if sd_obj is not None:
                src_fs = fs_import.IntermediateSource()
                src_fs.from_fs(sd_obj, None)

                fs_title = src_fs.citation_title or ""
                fs_text = src_fs.note_text or ""
                fs_date = fs_import.normalize_source_date(src_fs.date)
                fs_url = self._canon_fs_web(getattr(src_fs, "url", None))

                meta = source_meta.get(sd_id, {}) or {}
                kind = str(meta.get("kind") or "")
                tags_disp = self._pretty_tags(meta.get("tags", []))
                contributor = str(meta.get("contributor") or "")
                modified = str(meta.get("modified") or "")

                color = "orange"
                if fs_import.source_values_match(
                    date,
                    title,
                    gr_url,
                    note_text,
                    fs_date,
                    fs_title,
                    fs_url,
                    fs_text,
                ):
                    color = "green"

                fs_source_ids.pop(sd_id, None)
            else:
                fs_date = fs_title = fs_url = em

            model.add(
                self._ui_row(
                    [
                        color,
                        kind,
                        date,
                        title,
                        gr_url,
                        fs_date,
                        fs_title or em,
                        fs_url or em,
                        tags_disp,
                        contributor,
                        modified,
                        sd_id,
                    ]
                )
            )

        # FS-only sources
        for sdid in list(fs_source_ids.keys()):
            if not sdid:
                continue

            sd_obj2: Optional[deserialize.SourceDescription] = (
                deserialize.SourceDescription._index.get(sdid)
            )

            fs_title = ""
            if sd_obj2 is not None and getattr(sd_obj2, "titles", None):
                try:
                    for t in sd_obj2.titles:
                        fs_title += getattr(t, "value", None) or ""
                except Exception:
                    pass

            fs_date_val = (
                fs_import.normalize_source_date(getattr(sd_obj2, "_date", ""))
                if sd_obj2 is not None
                else ""
            )
            fs_url2 = self._canon_fs_web(
                getattr(sd_obj2, "about", None) if sd_obj2 is not None else None
            )

            meta = source_meta.get(sdid, {}) or {}
            kind = str(meta.get("kind") or _("Mention"))
            tags_disp = self._pretty_tags(meta.get("tags", []))
            contributor = str(meta.get("contributor") or "")
            modified = str(meta.get("modified") or "")

            model.add(
                self._ui_row(
                    [
                        "yellow3",
                        kind,
                        em,
                        em,
                        em,
                        fs_date_val or em,
                        fs_title or em,
                        fs_url2 or em,
                        tags_disp,
                        contributor,
                        modified,
                        sdid,
                    ]
                )
            )
