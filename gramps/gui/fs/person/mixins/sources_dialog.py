# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2024-2026  Gabriel Rios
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

from __future__ import annotations

import os
import re
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple, TYPE_CHECKING, cast
from types import ModuleType

from gi.repository import Gtk, Gdk

# mypy Pango
Pango: Any = None
try:
    from gi.repository import Pango as _Pango  # type: ignore

    Pango = cast(Any, _Pango)
except Exception:
    Pango = None

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config
from gramps.gui.dialog import OkDialog, WarningDialog

import gramps.gen.fs.fs_import as fs_import
from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs import lifecycle, tree
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.fs_import.review import provider_review_state
from gramps.gen.fs.fs_import.media import ReviewedFile
from gramps.gen.fs.hints import local_record, review_history, source_record
from gramps.gen.types import AnyHandle
from gramps.gen.utils.db import navigation_label
from gramps.gen.utils.research import CitationTarget
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gui.fs import ui as fs_ui
from gramps.gui.hintscreening import HintReview

_has_img_picker = False
fs_source_image: Optional[ModuleType] = None

try:
    from gramps.gui.fs import fs_source_image as _fs_source_image

    fs_source_image = cast(ModuleType, _fs_source_image)
    _has_img_picker = True
except Exception:
    fs_source_image = None
    _has_img_picker = False

_ = glocale.translation.gettext

if TYPE_CHECKING:
    from typing import Protocol

    class _SourcesDialogDeps(Protocol):
        # provided by host class / other mixins
        dbstate: Any
        uistate: Any
        CONFIG: Any
        fs_Tree: Any

        def _ensure_sources_cached(
            self,
            fsid: str,
            progress_callback: Any | None = None,
        ) -> None: ...

        def _gather_sr_meta(self, fsid: str) -> dict[str, Any]: ...

        def _import_fs_sources(
            self,
            gr: Any,
            selected_items: Any,
            attachments: dict[str, list[CitationTarget]] | None = None,
            expected_records: dict[tuple[str, AnyHandle], Any] | None = None,
        ) -> int: ...

        def _pretty_tags(self, tags: Any) -> str: ...


class SourcesDialogMixin:
    # Sources import dialog UI

    _CSS_KEY = "fs.sources_dialog"

    def _install_sources_css(self) -> None:
        css = b"""
        .fs-sources-dialog { }
        .fs-sources-wrap { padding: 10px; }

        .fs-sources-panel {
            padding: 8px 10px;
            border-radius: 10px;
            border: 1px solid rgba(0,0,0,0.10);
            background-color: rgba(0,0,0,0.03);
        }

        .fs-sources-legend {
            padding: 6px 8px;
            border-radius: 10px;
            border: 1px solid rgba(0,0,0,0.10);
            background-color: rgba(0,0,0,0.03);
        }

        .fs-sources-treeview header button {
            font-weight: 700;
        }
        .fs-source-details { padding: 16px; }
        .fs-source-heading { font-size: 18px; font-weight: bold; }
        """
        fs_ui.install_css_once(self._CSS_KEY, css)

    def _import_sources_dialog(self, gr: Any, fsid: str) -> int:
        """Review sources for this linked profile and return the committed count."""
        deps = cast("_SourcesDialogDeps", self)

        database = deps.dbstate.db
        session = tree._fs_session
        authorization_epoch = getattr(session, "authorization_epoch", 0)
        generation = lifecycle.generation
        revision = database.has_changed
        original = deepcopy(gr.serialize()) if gr is not None else None

        def review_valid() -> bool:
            """Reject a changed person, tree or account after nested UI/network calls."""
            if (
                original is None
                or deps.dbstate.db is not database
                or not database.is_open()
                or database.readonly
                or database.has_changed != revision
                or tree._fs_session is not session
                or session is None
                or not session.logged
                or getattr(session, "authorization_epoch", 0) != authorization_epoch
                or not config.get("familysearch.enable")
                or lifecycle.generation != generation
            ):
                return False
            try:
                person = database.get_person_from_handle(gr.handle)
                return (
                    person is not None
                    and person.serialize() == original
                    and fs_utilities.get_fsftid(person) == fsid
                )
            except HandleError:
                return False

        if not review_valid():
            WarningDialog(
                _("The person, account or tree changed. Reopen source review.")
            )
            return 0

        items = self._collect_fs_sources(fsid)
        if not review_valid():
            WarningDialog(
                _("The person, account or tree changed. Reopen source review.")
            )
            return 0
        if not items:
            OkDialog(_("No FamilySearch sources found to import."))
            return 0

        self._install_sources_css()

        by_sdid: Dict[str, List[Any]] = {}
        citation_handles: set[str] = set(gr.get_citation_list())

        for er in gr.get_event_ref_list():
            citation_handles.update(er.get_citation_list())
            ev = deps.dbstate.db.get_event_from_handle(er.ref)
            if ev:
                citation_handles.update(ev.get_citation_list())

        for fam_h in gr.get_family_handle_list():
            fam = deps.dbstate.db.get_family_from_handle(fam_h)
            if fam is None:
                continue
            citation_handles.update(fam.get_citation_list())
            for er in fam.get_event_ref_list():
                citation_handles.update(er.get_citation_list())
                ev = deps.dbstate.db.get_event_from_handle(er.ref)
                if ev:
                    citation_handles.update(ev.get_citation_list())

        for ch in citation_handles:
            c = deps.dbstate.db.get_citation_from_handle(ch)
            sdid = fs_utilities.get_fsftid(c)
            if sdid:
                by_sdid.setdefault(sdid, []).append(c)

        def detect_color_for_sdid(sdid: str) -> str:
            if sdid not in by_sdid:
                return "yellow3"

            sd = deserialize.SourceDescription._index.get(sdid)
            if not sd:
                return "orange"

            src_fs = fs_import.IntermediateSource()
            src_fs.from_fs(sd, None)

            fs_title = src_fs.citation_title or ""
            fs_text = src_fs.note_text or ""
            fs_date = fs_import.normalize_source_date(src_fs.date)
            fs_url = fs_import.normalize_source_url(src_fs.url)

            for c in by_sdid.get(sdid, []):
                src_gr = fs_import.IntermediateSource()
                src_gr.from_gramps(deps.dbstate.db, c)

                title = src_gr.citation_title or ""
                note_text = (src_gr.note_text or "").strip()
                gr_url = fs_import.normalize_source_url(src_gr.url)
                date = fs_import.normalize_source_date(
                    fs_utilities.gramps_date_to_formal(c.date)
                )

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
                    return "green"

            return "orange"

        dlg = Gtk.Dialog(
            title=_("Import FamilySearch sources"),
            transient_for=deps.uistate.window,
            flags=0,
        )
        dlg.get_style_context().add_class("fs-sources-dialog")
        dlg.get_style_context().add_class("gramps-managed-window")
        dlg.set_default_size(1180, 760)
        dlg.set_destroy_with_parent(True)
        fs_ui.set_headerbar(dlg, _("Import FamilySearch sources"), subtitle=fsid or "")

        dlg.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dlg.add_button(_("Import selected"), Gtk.ResponseType.OK)

        box = dlg.get_content_area()
        box.set_spacing(10)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)

        images_by_sdid: Dict[str, List[str]] = {}
        reviewed_files: dict[str, ReviewedFile] = {}
        last_dir = deps.CONFIG.get("preferences.fs_image_download_dir") or ""

        # Retain identities and complete reviewed records, including EventRef order.
        local_targets: list[tuple[CitationTarget, str]] = []
        target_descriptions: dict[CitationTarget, str] = {}
        reviewed_records: dict[tuple[str, AnyHandle], Any] = {}
        default_target = CitationTarget("Person", gr.handle)
        local_targets.append((default_target, _("This person")))
        owners = [("Person", gr)]
        for family_handle in gr.get_family_handle_list():
            family = database.get_family_from_handle(family_handle)
            if family is not None:
                owners.append(("Family", family))
        seen_events = set()
        for owner_kind, owner in owners:
            reviewed_records[owner_kind, owner.handle] = deepcopy(owner.serialize())
            if owner_kind == "Family":
                family_name, _record = navigation_label(database, "Family", owner)
                family_label = family_name or owner.get_gramps_id() or _("Family")
                local_targets.append(
                    (CitationTarget("Family", owner.handle), family_label)
                )
            for index, reference in enumerate(owner.get_event_ref_list()):
                event = database.get_event_from_handle(reference.ref)
                if event is None:
                    continue
                reviewed_records["Event", event.handle] = deepcopy(event.serialize())
                full_label, _record = navigation_label(database, "Event", event)
                label = " · ".join(
                    filter(
                        None,
                        (
                            str(event.get_type()),
                            date_displayer.display(event.get_date_object()),
                            event.gramps_id,
                        ),
                    )
                )
                event_target = CitationTarget("Event", event.handle)
                target_descriptions[event_target] = full_label or label
                if event.handle not in seen_events:
                    seen_events.add(event.handle)
                    local_targets.append(
                        (
                            event_target,
                            _("Whole event: %(event)s") % {"event": label},
                        )
                    )
                scope = _("This person's participation")
                if owner_kind == "Family":
                    scope = _("Family participation: %(family)s") % {
                        "family": family_label
                    }
                participation = CitationTarget(
                    cast(Any, owner_kind), owner.handle, index, event.handle
                )
                target_descriptions[participation] = full_label or label
                local_targets.append(
                    (
                        participation,
                        _("%(scope)s · %(event)s · %(role)s · reference %(number)d")
                        % {
                            "scope": scope,
                            "event": label,
                            "role": str(reference.get_role()),
                            "number": index + 1,
                        },
                    )
                )
        attachments = {item[0]: [default_target] for item in items}

        # store:
        # 0 import?, 1 bg_color_token, 2 action text, 3 auto_kind, 4 chosen kind,
        # 5 title, 6 date, 7 url, 8 tags, 9 contributor, 10 sdid, 11 img_count,
        # 12 add_to_person_gallery, 13 attachment summary
        store = Gtk.ListStore(
            bool, str, str, str, str, str, str, str, str, str, str, int, bool, str
        )

        for sdid, auto_kind, title, date_s, url, tags, contributor in items:
            color_token = detect_color_for_sdid(sdid)
            store.append(
                [
                    False,
                    color_token,
                    "",
                    auto_kind or "",
                    "Auto",
                    title or "",
                    date_s or "",
                    url or "",
                    tags or "",
                    contributor or "",
                    sdid,
                    0,
                    False,
                    _("This person"),
                ]
            )

        treeview = Gtk.TreeView(model=store)
        treeview.set_activate_on_single_click(True)
        treeview.get_style_context().add_class("fs-sources-treeview")
        treeview.set_name("familysearch-source-review")
        fs_ui.tune_treeview(treeview)

        # import toggle
        toggle = Gtk.CellRendererToggle()
        toggle.connect(
            "toggled", lambda _w, path: store[path].__setitem__(0, not store[path][0])
        )
        col0 = Gtk.TreeViewColumn(_("Import"), toggle, active=0)

        # color indicator column
        color_cell = Gtk.CellRendererText()
        color_col = Gtk.TreeViewColumn(" ", color_cell)

        def _color_cell_data_func(_col, cell, model, itr, _data=None):
            token = model.get_value(itr, 1) or ""
            fs_ui.set_cell_bg(cell, token, widget=treeview)
            try:
                cell.set_property("text", "")
            except Exception:
                pass

        color_col.set_cell_data_func(color_cell, _color_cell_data_func)

        try:
            color_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            color_col.set_fixed_width(20)
        except Exception:
            pass

        # detected kind
        col_auto = Gtk.TreeViewColumn(_("Detected"), Gtk.CellRendererText(), text=3)

        # Combo: Import as
        kind_model = Gtk.ListStore(str)
        for v in ("Auto", "Direct", "Mention"):
            kind_model.append([v])

        cell_combo = Gtk.CellRendererCombo()
        cell_combo.set_property("editable", True)
        cell_combo.set_property("model", kind_model)
        cell_combo.set_property("text-column", 0)
        cell_combo.set_property("has-entry", False)

        def on_combo_edited(_cell, path, new_text):
            if new_text in ("Auto", "Direct", "Mention"):
                store[path][4] = new_text

        cell_combo.connect("edited", on_combo_edited)
        col_kind = Gtk.TreeViewColumn(_("Import as"), cell_combo, text=4)

        # Text columns
        cr_title = Gtk.CellRendererText()
        try:
            cr_title.set_property("wrap-mode", 2)
            cr_title.set_property("wrap-width", 520)
        except Exception:
            pass
        col_title = Gtk.TreeViewColumn(_("Title"), cr_title, text=5)

        col_date = Gtk.TreeViewColumn(_("FS Date"), Gtk.CellRendererText(), text=6)

        cr_url = Gtk.CellRendererText()
        try:
            cr_url.set_property("underline", 1)
            cr_url.set_property("foreground", "steelblue")
        except Exception:
            pass
        col_url = Gtk.TreeViewColumn(_("URL"), cr_url, text=7)

        cr_tags = Gtk.CellRendererText()
        try:
            cr_tags.set_property("wrap-mode", 2)
            cr_tags.set_property("wrap-width", 360)
        except Exception:
            pass
        col_tags = Gtk.TreeViewColumn(_("Tags"), cr_tags, text=8)

        col_con = Gtk.TreeViewColumn(_("Contributor"), Gtk.CellRendererText(), text=9)
        col_img_ct = Gtk.TreeViewColumn(_("Images"), Gtk.CellRendererText(), text=11)

        cr_person = Gtk.CellRendererToggle()

        def _on_person_gallery_toggled(_w, path):
            store[path][12] = not store[path][12]

        cr_person.connect("toggled", _on_person_gallery_toggled)
        col_person = Gtk.TreeViewColumn(_("To Person gallery"), cr_person, active=12)

        # Actions
        action_cell = Gtk.CellRendererText()
        if Pango is not None:
            try:
                action_cell.set_property("underline", Pango.Underline.SINGLE)
                action_cell.set_property("foreground", "steelblue")
            except Exception:
                pass
        else:
            try:
                action_cell.set_property("underline", 1)
                action_cell.set_property("foreground", "steelblue")
            except Exception:
                pass

        action_col = Gtk.TreeViewColumn(_("Actions"), action_cell, text=2)

        def _action_cell_data_func(_col, cell, _model, _itr, _data=None):
            cell.set_property("text", _("Manage Images…"))

        action_col.set_cell_data_func(action_cell, _action_cell_data_func)
        target_cell = Gtk.CellRendererText()
        target_cell.set_property("wrap-mode", 2)
        target_cell.set_property("wrap-width", 180)
        target_column = Gtk.TreeViewColumn(_("Attach to"), target_cell, text=13)

        for col in (
            col0,
            color_col,
            col_auto,
            col_kind,
            col_title,
            col_date,
            target_column,
            col_url,
            col_tags,
            col_con,
            col_img_ct,
            col_person,
            action_col,
        ):
            treeview.append_column(col)
            header = Gtk.Label(label=col.get_title())
            header.show()
            col.set_widget(header)

        try:
            col_title.set_expand(True)
        except Exception:
            pass
        cr_title.set_property("wrap-width", 260)
        for column in (
            col_auto,
            col_kind,
            col_url,
            col_tags,
            col_con,
            col_person,
            action_col,
        ):
            column.set_visible(False)

        # ---------------- Manage images dialog ----------------

        def manage_images_for_sdid(sdid: str, url_for_picker: str) -> int:
            nonlocal last_dir

            def _sanitize_base(name: str) -> str:
                base = (name or "").strip()
                if not base:
                    base = "image"
                base = re.sub(r'[\\\/<>:"|?*\n\r\t]+', "_", base)
                return base

            imgs = images_by_sdid.setdefault(sdid, [])

            dlg2 = Gtk.Dialog(title=_("Manage images"), transient_for=dlg, flags=0)
            dlg2.get_style_context().add_class("fs-sources-dialog")
            fs_ui.set_headerbar(dlg2, _("Manage images"), subtitle=sdid or "")
            dlg2.add_button(_("Close"), Gtk.ResponseType.CLOSE)

            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            actions.get_style_context().add_class("fs-sources-panel")

            btn_add = Gtk.Button(label=_("Add from source…"))
            btn_add.set_tooltip_text(_("Open the source page and download images"))

            btn_choose = Gtk.Button(label=_("Choose file…"))
            btn_choose.set_tooltip_text(_("Pick existing files from disk"))

            btn_rename = Gtk.Button(label=_("Rename files"))
            btn_rename.set_tooltip_text(_("Rename selected files on disk"))

            actions.pack_start(btn_add, False, False, 0)
            actions.pack_start(btn_choose, False, False, 0)
            actions.pack_end(btn_rename, False, False, 0)

            box2 = dlg2.get_content_area()
            box2.set_spacing(10)
            box2.set_margin_top(10)
            box2.set_margin_bottom(10)
            box2.set_margin_start(10)
            box2.set_margin_end(10)

            box2.pack_start(actions, False, False, 0)

            # cols: dir, base, ext, fullpath
            model = Gtk.ListStore(str, str, str, str)

            def _split_path(p: str) -> Tuple[str, str, str]:
                d, fname = os.path.split(p)
                base, ext = os.path.splitext(fname)
                return d, base, ext or ""

            for p in imgs:
                d, b, ext = _split_path(p)
                model.append([d, b, ext, p])

            tv = Gtk.TreeView(model=model)
            fs_ui.tune_treeview(tv)

            cr_base = Gtk.CellRendererText()
            cr_base.set_property("editable", True)

            def on_base_edited(_cell, path, new_text):
                row = model[path]
                row[1] = _sanitize_base(new_text)

            cr_base.connect("edited", on_base_edited)
            col_base = Gtk.TreeViewColumn(
                _("Filename (without extension)"), cr_base, text=1
            )

            cr_ext = Gtk.CellRendererText()
            col_ext = Gtk.TreeViewColumn(_("Extension"), cr_ext, text=2)

            tv.append_column(col_base)
            tv.append_column(col_ext)

            sw2 = fs_ui.wrap_scroller(tv, min_h=260)

            help_lbl = Gtk.Label()
            help_lbl.set_xalign(0)
            help_lbl.set_line_wrap(True)
            help_lbl.get_style_context().add_class("fs-muted")
            help_lbl.set_text(
                _(
                    "Tips:\n"
                    "• Double-click the name to edit.\n"
                    "• Extensions are preserved.\n"
                    "• If a file with the new name exists, a numeric suffix will be added."
                )
            )

            v2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            v2.pack_start(help_lbl, False, False, 0)
            v2.pack_start(sw2, True, True, 0)
            box2.add(v2)

            def _refresh_imgs_from_model() -> List[str]:
                new_list: List[str] = []
                for _directory, _base, _extension, actual_path in model:
                    new_list.append(actual_path)
                return new_list

            def capture_files(paths: list[str]) -> bool:
                """Capture selected bytes before returning to source acceptance."""
                try:
                    snapshots = {path: ReviewedFile.capture(path) for path in paths}
                except ValidationError as error:
                    WarningDialog(str(error), parent=dlg2)
                    return False
                reviewed_files.update(snapshots)
                return True

            def do_add(_btn):
                nonlocal last_dir
                if not _has_img_picker or fs_source_image is None:
                    WarningDialog(_("Image picker module is not available."))
                    return
                try:
                    saved = fs_source_image.pick_images(
                        url_for_picker,
                        parent_window=dlg2,
                        start_dir=last_dir,
                        title=_("Add Source Image"),
                    )
                except Exception as ex:
                    WarningDialog(
                        _("Could not open image picker:\n{e}").format(e=str(ex))
                    )
                    return
                if not saved:
                    return
                if not capture_files(saved):
                    return
                for p in saved:
                    d, b, ext = _split_path(p)
                    model.append([d, b, ext, p])

                last_dir_local = os.path.dirname(saved[0]) if saved else last_dir
                if last_dir_local:
                    last_dir = last_dir_local
                    deps.CONFIG.set("preferences.fs_image_download_dir", last_dir)
                    deps.CONFIG.save()

            def do_choose(_btn):
                nonlocal last_dir
                dlg_pick = Gtk.FileChooserDialog(
                    title=_("Choose image file(s)"),
                    parent=dlg2,
                    action=Gtk.FileChooserAction.OPEN,
                    buttons=(
                        _("Cancel"),
                        Gtk.ResponseType.CANCEL,
                        _("Select"),
                        Gtk.ResponseType.OK,
                    ),
                )
                try:
                    dlg_pick.set_select_multiple(True)
                except Exception:
                    pass

                try:
                    flt = Gtk.FileFilter()
                    flt.set_name(_("Images"))
                    flt.add_mime_type("image/*")
                    dlg_pick.add_filter(flt)
                    flt2 = Gtk.FileFilter()
                    flt2.set_name(_("All files"))
                    flt2.add_pattern("*")
                    dlg_pick.add_filter(flt2)
                except Exception:
                    pass

                if last_dir and os.path.isdir(last_dir):
                    try:
                        dlg_pick.set_current_folder(last_dir)
                    except Exception:
                        pass

                resp = dlg_pick.run()
                paths: List[str] = []
                if resp == Gtk.ResponseType.OK:
                    try:
                        paths = dlg_pick.get_filenames() or []
                    except Exception:
                        p = dlg_pick.get_filename()
                        paths = [p] if p else []
                dlg_pick.destroy()

                if not paths:
                    return
                if not capture_files(paths):
                    return

                for p in paths:
                    d, b, ext = _split_path(p)
                    model.append([d, b, ext, p])

                last_dir_local = os.path.dirname(paths[0]) if paths else last_dir
                if last_dir_local:
                    last_dir = last_dir_local
                    deps.CONFIG.set("preferences.fs_image_download_dir", last_dir)
                    deps.CONFIG.save()

            def do_rename(_btn):
                for row in list(model):
                    d, b_new, ext, full_old = row[:]
                    d = d or ""
                    b_new = (b_new or "").strip()

                    d_old, fname_old = os.path.split(full_old)
                    base_old, ext_old = os.path.splitext(fname_old)

                    if d_old and not d:
                        d = d_old
                    if not ext:
                        ext = ext_old

                    if base_old == b_new and d_old == d and ext_old == ext:
                        continue

                    def _unique_path(dirpath: str, base: str, ext2: str) -> str:
                        candidate = os.path.join(dirpath, base + ext2)
                        if not os.path.exists(candidate):
                            return candidate
                        i = 1
                        while True:
                            candidate = os.path.join(dirpath, f"{base} ({i}){ext2}")
                            if not os.path.exists(candidate):
                                return candidate
                            i += 1

                    target = _unique_path(d or d_old, b_new, ext)
                    try:
                        os.rename(full_old, target)
                        d_new, fname_new = os.path.split(target)
                        base_new, ext_new = os.path.splitext(fname_new)
                        row[0] = d_new
                        row[1] = base_new
                        row[2] = ext_new
                        row[3] = target
                        capture_files([target])
                    except Exception as ex:
                        WarningDialog(
                            _("Rename failed for:\n{p}\n\n{err}").format(
                                p=full_old, err=str(ex)
                            )
                        )

                images_by_sdid[sdid] = _refresh_imgs_from_model()

            btn_add.connect("clicked", do_add)
            btn_choose.connect("clicked", do_choose)
            btn_rename.connect("clicked", do_rename)

            dlg2.show_all()
            dlg2.run()
            dlg2.destroy()

            images_by_sdid[sdid] = _refresh_imgs_from_model()
            return len(images_by_sdid[sdid])

        def on_row_activated(_tv, path, column):
            if column is not action_col:
                return
            row = store[path]
            sdid = row[10]
            source_url = row[7] or ""
            new_count = manage_images_for_sdid(sdid, source_url)
            row[11] = new_count

        treeview.connect("row-activated", on_row_activated)

        # top controls row
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top.get_style_context().add_class("fs-sources-panel")

        btn_all = Gtk.CheckButton.new_with_label(_("Select all"))
        btn_all.set_active(False)

        def on_all_toggled(btn):
            val = btn.get_active()
            for row in store:
                row[0] = val

        btn_all.connect("toggled", on_all_toggled)
        top.pack_start(btn_all, False, False, 0)

        selection_summary = Gtk.Label(xalign=1)
        top.pack_end(selection_summary, False, False, 0)

        def cb_selection_summary(*args: Any) -> None:
            """Keep selection count and missing attachment decisions visible."""
            selected = [row for row in store if row[0]]
            selection_summary.set_text(
                _("Selected sources: %(count)d · Local tree only")
                % {"count": len(selected)}
            )
            dlg.set_response_sensitive(
                Gtk.ResponseType.OK,
                bool(selected) and all(attachments[row[10]] for row in selected),
            )

        store.connect("row-changed", cb_selection_summary)
        cb_selection_summary()

        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        details.get_style_context().add_class("fs-source-details")
        screening_local = local_record(database, gr)
        screening_history = review_history(database, session)

        def detail_label(text: str, heading: bool = False) -> Gtk.Label:
            """Create literal, wrapping evidence text without interpreting markup."""
            label = Gtk.Label(label=text, xalign=0)
            label.set_line_wrap(True)
            label.set_max_width_chars(42)
            label.set_selectable(True)
            if heading:
                label.get_style_context().add_class("fs-source-heading")
            details.pack_start(label, False, False, 0)
            return label

        def cb_source_selected(selection: Gtk.TreeSelection) -> None:
            """Review one source and independently choose its local evidence scopes."""
            for child in details.get_children():
                child.destroy()
            model, selected_iter = selection.get_selected()
            if selected_iter is None:
                detail_label(_("Select a source to review its attachments."))
                details.show_all()
                return
            row = model[selected_iter]
            sdid = row[10]
            detail_label(row[5] or _("Untitled source"), True)
            detail_label(_("Record ID: %s") % sdid)
            details.pack_start(
                HintReview(screening_local, source_record(sdid), screening_history),
                False,
                False,
                0,
            )
            description = deserialize.SourceDescription._index.get(sdid)
            if description is not None:
                incoming_source = fs_import.IntermediateSource()
                incoming_source.from_fs(description, None)
                citation_text = "\n".join(
                    getattr(citation, "value", "") or ""
                    for citation in getattr(description, "citations", ()) or ()
                )
                if citation_text:
                    detail_label(citation_text)
                if incoming_source.note_text:
                    transcription = Gtk.Expander(
                        label=_("Source text and transcription")
                    )
                    text = Gtk.Label(label=incoming_source.note_text, xalign=0)
                    text.set_line_wrap(True)
                    text.set_max_width_chars(42)
                    text.set_selectable(True)
                    transcription.add(text)
                    details.pack_start(transcription, False, False, 0)
            for caption, value in (
                (_("Contributor"), row[9]),
                (_("Date"), row[6]),
                (_("Tags"), row[8]),
            ):
                if value:
                    detail_label(
                        _("%(label)s: %(value)s") % {"label": caption, "value": value}
                    )
            if row[7]:
                link = Gtk.LinkButton.new_with_label(row[7], _("View original source"))
                details.pack_start(link, False, False, 0)
            for incoming in fs_utilities.source_attachments(
                deserialize.Person.index.get(fsid)
            ):
                if incoming.reference.descriptionId == sdid:
                    detail_label(
                        _("Incoming attachment: %(owner)s · %(type)s · %(id)s")
                        % {
                            "owner": incoming.owner_id,
                            "type": incoming.conclusion_type.rsplit("/", 1)[-1]
                            or incoming.owner_kind,
                            "id": incoming.conclusion_id,
                        }
                    )
            detail_label(_("Attach this source to"), True)
            detail_label(
                _(
                    "Whole-event evidence is shared by everyone linked to that event. Participation evidence applies only to the chosen person or family reference."
                )
            )
            for target, label in local_targets:
                checkbox = Gtk.CheckButton()
                text = Gtk.Label(label=label, xalign=0)
                text.set_line_wrap(True)
                text.set_max_width_chars(40)
                checkbox.add(text)
                checkbox.set_active(target in attachments[sdid])
                checkbox.set_name("source-attachment-target")
                checkbox.set_tooltip_text(target_descriptions.get(target, label))
                checkbox.get_accessible().set_name(label)

                def cb_target_changed(
                    button: Gtk.CheckButton, target: CitationTarget = target
                ) -> None:
                    """Change only this source's reviewed local attachments."""
                    chosen = attachments[sdid]
                    if button.get_active() and target not in chosen:
                        chosen.append(target)
                    elif not button.get_active() and target in chosen:
                        chosen.remove(target)
                    row[13] = (
                        next(
                            label for item, label in local_targets if item == chosen[0]
                        )
                        if len(chosen) == 1
                        else _("Attachment scopes: %d") % len(chosen)
                    )

                checkbox.connect("toggled", cb_target_changed)
                details.pack_start(checkbox, False, False, 0)
            detail_label(
                _(
                    "Existing citation links are retained. Citation details and images are shared wherever the citation is used."
                )
            )
            detail_label(_("Import options"), True)
            kind = Gtk.ComboBoxText()
            for value, label in (
                ("Auto", _("Automatic: %s") % (row[3] or _("Mention"))),
                ("Direct", _("Direct")),
                ("Mention", _("Mention")),
            ):
                kind.append(value, label)
            kind.set_active_id(row[4])
            kind.set_tooltip_text(_("Evidence classification"))
            kind.get_accessible().set_name(_("Evidence classification"))
            kind.connect(
                "changed", lambda combo: row.__setitem__(4, combo.get_active_id())
            )
            details.pack_start(kind, False, False, 0)
            gallery = Gtk.CheckButton.new_with_label(
                _("Also add images to person gallery")
            )
            gallery.set_active(row[12])
            gallery.connect(
                "toggled", lambda button: row.__setitem__(12, button.get_active())
            )
            details.pack_start(gallery, False, False, 0)
            media = Gtk.Button.new_with_label(_("Manage Images…"))

            def cb_manage_images(_button: Gtk.Button) -> None:
                """Keep the original local-file selection and image-management workflow."""
                row[11] = manage_images_for_sdid(sdid, row[7] or "")

            media.connect("clicked", cb_manage_images)
            details.pack_start(media, False, False, 0)
            details.show_all()

        treeview.get_selection().connect("changed", cb_source_selected)

        # main layout
        box.pack_start(top, False, False, 0)
        box.pack_start(
            fs_ui.build_legend_row(
                [
                    ("green", _("Match")),
                    ("orange", _("Different")),
                    ("yellow3", _("Only in FamilySearch")),
                ],
                wrap_class="fs-sources-legend",
            ),
            False,
            False,
            0,
        )
        guidance = Gtk.Label(
            label=_(
                "Select sources, then review their local attachments. All selected sources and attachments are saved together in one undo step."
            ),
            xalign=0,
        )
        guidance.set_line_wrap(True)
        box.pack_start(guidance, False, False, 0)
        split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        split.pack1(fs_ui.wrap_scroller(treeview, min_h=280), True, False)
        detail_scroll = fs_ui.wrap_scroller(details, min_h=280)
        detail_scroll.set_min_content_width(330)
        split.pack2(detail_scroll, False, False)
        split.set_position(700)
        box.pack_start(split, True, True, 0)
        treeview.get_selection().select_path(Gtk.TreePath.new_first())

        source_meta = deps._gather_sr_meta(fsid)
        reviewed_provider = provider_review_state(deserialize.Person.index.get(fsid))
        reviewed_sources = {
            item[0]: deepcopy(
                deserialize.serialize_json(
                    deserialize.SourceDescription._index[item[0]]
                )
            )
            for item in items
            if item[0] in deserialize.SourceDescription._index
        }
        if not review_valid():
            dlg.destroy()
            WarningDialog(
                _("The person, account or tree changed. Reopen source review.")
            )
            return 0

        def cb_tree_changed(*args: Any) -> None:
            """Cancel the source dialogue when its owning tree changes."""
            dlg.response(Gtk.ResponseType.CANCEL)

        connections = [
            deps.dbstate.connect(signal, cb_tree_changed)
            for signal in ("database-changed", "no-database")
        ]
        dlg.show_all()
        try:
            resp = dlg.run()
        finally:
            for connection in connections:
                deps.dbstate.disconnect(connection)
        if resp != Gtk.ResponseType.OK:
            dlg.destroy()
            return 0

        if not review_valid():
            dlg.destroy()
            WarningDialog(
                _("The person, account or tree changed. Reopen source review.")
            )
            return 0

        selected_items: list[tuple[str, str, str, str, list[ReviewedFile], bool]] = []
        for row in store:
            if not row[0]:
                continue

            sdid = row[10]
            auto_kind = row[3] or "Mention"
            chosen = row[4] or "Auto"
            final_kind = auto_kind if chosen == "Auto" else chosen
            contributor = row[9] or ""

            modified = (source_meta.get(sdid, {}) or {}).get("modified", "")
            try:
                img_list = [
                    reviewed_files[path] for path in images_by_sdid.get(sdid, [])
                ]
            except KeyError:
                WarningDialog(
                    _("Review the source files again before importing."), parent=dlg
                )
                return 0
            add_to_person = bool(row[12])

            selected_items.append(
                (sdid, modified, contributor, final_kind, img_list, add_to_person)
            )

        dlg.destroy()
        if not selected_items:
            return 0

        for sdid, *_details in selected_items:
            source = deserialize.SourceDescription._index.get(sdid)
            if source is None or deserialize.serialize_json(
                source
            ) != reviewed_sources.get(sdid):
                WarningDialog(
                    _("The incoming source changed. Review it again before importing.")
                )
                return 0

        if (
            provider_review_state(deserialize.Person.index.get(fsid))
            != reviewed_provider
        ):
            WarningDialog(
                _("The incoming source attachments changed. Review them again.")
            )
            return 0
        count = deps._import_fs_sources(
            gr,
            selected_items,
            attachments=attachments,
            expected_records=reviewed_records,
        )
        if count:
            OkDialog(_("{n} source(s) imported.").format(n=count))
        return count

    # ------------------
    # Data collection
    # ------------------

    def _collect_fs_sources(
        self, fsid: str
    ) -> List[Tuple[str, str, str, str, str, str, str]]:
        deps = cast("_SourcesDialogDeps", self)

        deps._ensure_sources_cached(fsid)
        fs_person = deserialize.Person.index.get(fsid)
        if not fs_person:
            return []

        meta = deps._gather_sr_meta(fsid)

        sdids = {
            attachment.reference.descriptionId
            for attachment in fs_utilities.source_attachments(fs_person)
        }

        for sdid in list(sdids):
            if not sdid:
                continue
            if sdid not in deserialize.SourceDescription._index:
                sd_new = deserialize.SourceDescription()
                sd_new.id = sdid
                deserialize.SourceDescription._index[sdid] = sd_new
                deps.fs_Tree.sourceDescriptions.add(sd_new)

        fs_import.fetch_source_dates(deps.fs_Tree, source_ids=sdids)

        out: List[Tuple[str, str, str, str, str, str, str]] = []
        for sdid in sdids:
            if not sdid:
                continue
            sd_obj = deserialize.SourceDescription._index.get(sdid)
            if sd_obj is None:
                continue

            isrc = fs_import.IntermediateSource()
            isrc.from_fs(sd_obj, None)
            title = isrc.citation_title or ""
            date_s = fs_import.normalize_source_date(isrc.date)
            url = fs_import.normalize_source_url(isrc.url)
            m = meta.get(sdid, {})
            auto_kind = m.get("kind", "Mention")
            tags_disp = deps._pretty_tags(m.get("tags", []))
            contributor = m.get("contributor", "")
            out.append((sdid, auto_kind, title, date_s, url, tags_disp, contributor))

        return out
