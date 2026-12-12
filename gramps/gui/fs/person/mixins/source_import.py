# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2024-2026 Gabriel Rios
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

from collections import defaultdict
from contextlib import nullcontext
import logging
from typing import Any, Callable, List, Optional, Tuple, cast

from gi.repository import GLib

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.fs.hints import (
    save_local_receipt,
    transaction_receipt,
    require_review_open,
    review_history,
)
from gramps.gen.fs.policy import mark_transaction_origin
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.lib import Citation, MediaRef, Source, SrcAttribute
from gramps.gen.utils.research import CitationTarget, resolve_citation_target
from gramps.gen.types import AnyHandle, MediaHandle
from gramps.gui.dialog import WarningDialog

import gramps.gen.fs.fs_import as fs_import
from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.fs_import.review import ImportCacheSnapshot
from gramps.gen.fs.fs_import.media import MediaBatch, ReviewedFile
from gramps.gen.fs import lifecycle, tree

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def _is_fs_web_url(url: str) -> bool:
    if not url:
        return False
    u = str(url).strip()
    return u.startswith(("http://", "https://")) and ("familysearch.org" in u)


def _get_sd_about_url(sd: Any) -> str:
    """
    return a usable FamilySearch *web* URL for a SourceDescription
    """
    if not sd:
        return ""

    about = getattr(sd, "about", None)
    if about is None and isinstance(sd, dict):
        about = sd.get("about")

    if isinstance(about, str) and _is_fs_web_url(about):
        return fs_import.normalize_source_url(about)

    try:
        isrc = fs_import.IntermediateSource()
        isrc.from_fs(sd, None)
        if isrc.url and _is_fs_web_url(isrc.url):
            return fs_import.normalize_source_url(isrc.url)
    except Exception:
        pass

    return ""


def _ensure_citation_has_source_and_link(
    db: Any, txn: Any, cit: Any, title: str, url: str
) -> None:
    """
    Ensure citation is not 'empty':
      - it references a Source
      - it has an Internet Address attribute (if url provided)
      - it has a Page value (only if currently empty)
    """
    if not cit:
        return

    # 1) ensure a Source exists
    src_handle = None
    try:
        get_ref = getattr(cit, "get_reference_handle", None)
        get_src = getattr(cit, "get_source_handle", None)
        if callable(get_ref):
            src_handle = get_ref()
        elif callable(get_src):
            src_handle = get_src()
        else:
            src_handle = getattr(cit, "source_handle", None)
    except Exception:
        src_handle = getattr(cit, "source_handle", None)

    if not src_handle:
        src = Source()
        src.set_title(title or "FamilySearch Source")
        if url:
            try:
                src.set_publication_info(url)
            except Exception:
                pass

        db.add_source(src, txn)
        db.commit_source(src, txn)

        try:
            set_ref = getattr(cit, "set_reference_handle", None)
            set_src = getattr(cit, "set_source_handle", None)
            if callable(set_ref):
                set_ref(src.handle)
            elif callable(set_src):
                set_src(src.handle)
            else:
                setattr(cit, "source_handle", src.handle)
        except Exception:
            pass

    # 2) make sure citation.page carries URL only if empty
    if url:
        try:
            page = cit.get_page() or ""
        except Exception:
            page = getattr(cit, "page", "") or ""

        if not page:
            try:
                cit.set_page(url)
            except Exception:
                pass

    # 3) make sure Internet Address attribute exists
    if url:
        try:
            if not fs_utilities.get_internet_address(cit):
                a = SrcAttribute()
                a.set_type("Internet Address")
                a.set_value(url)
                add_attr = getattr(cit, "add_attribute", None)
                if callable(add_attr):
                    add_attr(a)
        except Exception:
            pass


class SourceImportMixin:
    """
    Mypy notes:
    - This mixin expects to be combined into a host object that provides:
        self.dbstate, self.uistate, and sometimes get_active/set_active.
    - To keep runtime behavior unchanged and satisfy mypy, we:
        * annotate dbstate/uistate as Any
        * call get_active/set_active via getattr(callable) instead of direct access
    """

    dbstate: Any
    uistate: Any

    def _normalize_attr_name(self, s: str) -> str:
        return (s or "").strip().lower().replace("_", " ")

    def _set_attr_on_citation(self, cit: Citation, key: str, val: str) -> None:
        if not val:
            return
        key_norm = self._normalize_attr_name(key)
        try:
            updated = False
            for a in list(cit.get_attribute_list()):
                try:
                    t = a.get_type()
                    name_forms: List[str] = []
                    if hasattr(t, "xml_str"):
                        try:
                            name_forms.append(t.xml_str())
                        except Exception:
                            pass
                    if t is not None:
                        name_forms.append(str(t))
                    if any(
                        self._normalize_attr_name(n) == key_norm
                        for n in name_forms
                        if n
                    ):
                        a.set_value(val)
                        updated = True
                        break
                except Exception:
                    continue

            if not updated:
                a2 = SrcAttribute()
                a2.set_type(key)
                a2.set_value(val)
                cit.add_attribute(a2)
        except Exception as e:
            print(f"Failed to set citation attribute '{key}': {e}")

    # keep active person from snapping to Home
    def _try_set_active_person(self, handle: str) -> None:
        if not handle:
            return

        uis = getattr(self, "uistate", None)
        if uis is not None:
            fn = getattr(uis, "set_active", None)
            if callable(fn):
                try:
                    fn(handle, "Person")
                    return
                except Exception:
                    pass
                try:
                    fn("Person", handle)
                    return
                except Exception:
                    pass

        fn2 = getattr(self, "set_active", None)
        if callable(fn2):
            try:
                cast(Callable[..., Any], fn2)("Person", handle)
                return
            except Exception:
                pass
            try:
                cast(Callable[..., Any], fn2)(handle, "Person")
                return
            except Exception:
                pass

    def _pin_active_person(
        self, handle: str, ms: int = 15000, interval_ms: int = 150
    ) -> None:
        if not handle:
            return

        deadline = GLib.get_monotonic_time() + (ms * 1000)  # microseconds

        def _tick() -> bool:
            cur: Optional[str] = None

            fn = getattr(self, "get_active", None)
            if callable(fn):
                try:
                    cur = cast(Callable[..., Any], fn)("Person")
                except Exception:
                    cur = None

            if cur is None:
                uis = getattr(self, "uistate", None)
                if uis is not None:
                    fn2 = getattr(uis, "get_active", None)
                    if callable(fn2):
                        try:
                            cur = fn2("Person")
                        except Exception:
                            cur = None

            if cur != handle:
                self._try_set_active_person(handle)

            return GLib.get_monotonic_time() < deadline

        self._try_set_active_person(handle)
        GLib.timeout_add(interval_ms, _tick)

    def _get_restore_person_handle(self, gr: Any) -> Optional[str]:
        """Use the reviewed person's identity; navigation cannot retarget evidence."""
        return getattr(gr, "handle", None) or (gr if isinstance(gr, str) else None)

    # ------------------------------------------------------------------
    # Main import
    # ------------------------------------------------------------------

    def _import_fs_sources(
        self,
        gr: Any,
        items: List[Tuple[Any, ...]],
        attachments: dict[str, list[CitationTarget]] | None = None,
        expected_records: dict[tuple[str, AnyHandle], Any] | None = None,
        transaction: DbTxn | None = None,
        prepared_media: MediaBatch | None = None,
    ) -> int:
        """
        Import selected sources at their explicitly reviewed local attachment scopes.

        The selected batch is atomic and remains bound to the reviewed person.
        """
        db = self.dbstate.db
        receipt_session = tree._fs_session
        if receipt_session is None:
            message = _(
                "The FamilySearch session is no longer available. Reopen source review."
            )
            if transaction is not None:
                raise ValidationError(message)
            WarningDialog(message)
            return 0
        receipt_history = review_history(db, receipt_session)

        target_handle = self._get_restore_person_handle(gr)
        if not db.is_open() or db.readonly or not target_handle or not items:
            if transaction is not None:
                raise ValidationError(_("The source selection is no longer available."))
            return 0
        try:
            reviewed = db.get_person_from_handle(target_handle)
        except HandleError:
            reviewed = None
        if reviewed is None or (
            hasattr(gr, "serialize") and reviewed.serialize() != gr.serialize()
        ):
            if transaction is not None:
                raise ValidationError(
                    _("The reviewed person changed. Reopen source review.")
                )
            WarningDialog(_("The reviewed person changed. Reopen source review."))
            return 0
        generation = lifecycle.generation
        caches = ImportCacheSnapshot(db)

        def _cluster_citation_handles(person_obj: Any) -> set[str]:
            cl: set[str] = set(person_obj.get_citation_list() or [])

            for er in person_obj.get_event_ref_list() or []:
                cl.update(er.get_citation_list() or [])
                ev = db.get_event_from_handle(er.ref)
                if ev:
                    cl.update(ev.get_citation_list() or [])

            for fam_h in person_obj.get_family_handle_list() or []:
                fam = db.get_family_from_handle(fam_h)
                if not fam:
                    continue
                cl.update(fam.get_citation_list() or [])
                for er2 in fam.get_event_ref_list() or []:
                    cl.update(er2.get_citation_list() or [])
                    ev2 = db.get_event_from_handle(er2.ref)
                    if ev2:
                        cl.update(ev2.get_citation_list() or [])

            return cl

        imported = 0

        try:
            require_review_open(
                db, receipt_session, fs_utilities.get_fsftid(reviewed), target_handle
            )
            for item in items:
                require_review_open(
                    db, receipt_session, "source:" + item[0], target_handle
                )
            prepared_items = []
            files: list[ReviewedFile] = []
            for item in items:
                values = list(item)
                if len(values) >= 5:
                    values[4] = [
                        (
                            path
                            if isinstance(path, ReviewedFile)
                            else ReviewedFile.capture(path)
                        )
                        for path in values[4]
                    ]
                    files.extend(values[4])
                prepared_items.append(tuple(values))
            items = prepared_items
            with (
                (
                    nullcontext(prepared_media)
                    if prepared_media is not None
                    else MediaBatch(db, files)
                ) as media,
                (
                    nullcontext(transaction)
                    if transaction is not None
                    else DbTxn(_("Import FamilySearch sources"), db)
                ) as txn,
            ):
                person = (
                    db.get_person_from_handle(target_handle) if target_handle else None
                )
                if not person:
                    return 0

                owners: dict[tuple[str, AnyHandle], Any] = {
                    ("Person", person.handle): person
                }
                allowed = {("Person", person.handle)}
                allowed.update(
                    ("Event", ref.ref) for ref in person.get_event_ref_list()
                )
                for family_handle in person.get_family_handle_list():
                    family = db.get_family_from_handle(family_handle)
                    if family is not None:
                        allowed.add(("Family", family_handle))
                        allowed.update(
                            ("Event", ref.ref) for ref in family.get_event_ref_list()
                        )
                resolved: dict[str, list[Any]] = {}
                changed_owners = set()
                for item in items:
                    source_id = (item[0] or "").strip()
                    targets = (
                        attachments.get(source_id, [])
                        if attachments is not None
                        else [CitationTarget("Person", person.handle)]
                    )
                    if not targets:
                        raise ValidationError(
                            _("Choose where each source will attach.")
                        )
                    resolved[source_id] = []
                    for target in dict.fromkeys(targets):
                        key = (target.kind, target.handle)
                        if key not in allowed:
                            raise ValidationError(
                                _(
                                    "The source attachment is outside the reviewed family."
                                )
                            )
                        attachment = resolve_citation_target(db, target, owners)
                        keys = [key]
                        if target.event_handle is not None:
                            keys.append(("Event", target.event_handle))
                        for record_key in keys:
                            record = db.method("get_%s_from_handle", record_key[0])(
                                record_key[1]
                            )
                            if record is None or (
                                expected_records is not None
                                and record.serialize()
                                != expected_records.get(record_key)
                            ):
                                raise ValidationError(
                                    _("A source attachment changed. Review it again.")
                                )
                        resolved[source_id].append(attachment)
                        changed_owners.add(key)

                sdid_to_cits: dict[str, list[str]] = defaultdict(list)
                for ch in _cluster_citation_handles(person):
                    c = db.get_citation_from_handle(ch)
                    if not c:
                        continue
                    sdid0 = fs_utilities.get_fsftid(c)
                    if sdid0:
                        sdid_to_cits[sdid0].append(ch)

                for tup in items:
                    if len(tup) == 4:
                        sdid, fs_modified, contributor, final_kind = tup
                        image_paths: list[ReviewedFile] = []
                        add_to_person = False
                    elif len(tup) == 5:
                        sdid, fs_modified, contributor, final_kind, image_paths = tup
                        add_to_person = False
                    else:
                        (
                            sdid,
                            fs_modified,
                            contributor,
                            final_kind,
                            image_paths,
                            add_to_person,
                        ) = tup

                    sdid = (sdid or "").strip()
                    if not sdid:
                        continue
                    source_targets = resolved[sdid]

                    try:
                        existing_handles = sdid_to_cits.get(sdid, [])
                        target_citations: List[Citation] = []

                        if existing_handles:
                            for h in existing_handles:
                                c2 = db.get_citation_from_handle(h)
                                if c2:
                                    target_citations.append(c2)

                        else:
                            cit = fs_import.add_source(
                                db,
                                txn,
                                sdid,
                                source_targets[0],
                                source_targets[0].get_citation_list(),
                            )
                            if not cit:
                                raise ValidationError(
                                    _("A selected source could not be imported.")
                                )

                            sd = deserialize.SourceDescription._index.get(sdid)
                            url = _get_sd_about_url(sd)
                            title = ""
                            try:
                                if sd:
                                    isrc = fs_import.IntermediateSource()
                                    isrc.from_fs(sd, None)
                                    title = (
                                        isrc.citation_title or isrc.source_title or ""
                                    )
                                    if not url:
                                        url = isrc.url or ""
                            except Exception:
                                pass

                            _ensure_citation_has_source_and_link(
                                db, txn, cit, title, url
                            )
                            db.commit_citation(cit, txn)

                            target_citations = [cit]
                            sdid_to_cits[sdid].append(cit.handle)

                        for attachment in source_targets:
                            for citation in target_citations:
                                if (
                                    citation.handle
                                    not in attachment.get_citation_list()
                                ):
                                    attachment.add_citation(citation.handle)

                        all_created_media: List[str] = []
                        for cit2 in target_citations:
                            self._set_attr_on_citation(
                                cit2, "FS Modified", (fs_modified or "")
                            )
                            self._set_attr_on_citation(
                                cit2, "FS Contributor", (contributor or "")
                            )
                            self._set_attr_on_citation(
                                cit2, "FS Kind", (final_kind or "")
                            )

                            if image_paths:
                                created = self._attach_images_to_citation(
                                    cit2, image_paths, txn, media
                                )
                                all_created_media.extend(created)

                            db.commit_citation(cit2, txn)

                        if add_to_person and all_created_media:
                            self._attach_media_to_person_by_handles(
                                person, all_created_media, txn
                            )

                        imported += 1

                    except Exception as error:
                        raise ValidationError(
                            _("A selected source could not be imported.")
                        ) from error

                if (
                    self.dbstate.db is not db
                    or not db.is_open()
                    or generation != lifecycle.generation
                ):
                    raise ValidationError(
                        _("The tree or account changed during source import.")
                    )
                for kind, handle in sorted(
                    changed_owners - {("Person", person.handle)}
                ):
                    db.method("commit_%s", kind)(owners[kind, handle], txn)
                db.commit_person(person, txn)
                if transaction is None:
                    mark_transaction_origin(db, txn)
                receipt_items = transaction_receipt(txn) if transaction is None else []

        except Exception:
            caches.restore()
            if transaction is not None:
                raise
            LOG.warning(
                "Selected FamilySearch source import rolled back", exc_info=True
            )
            save_local_receipt(
                db,
                receipt_session,
                fs_utilities.get_fsftid(reviewed),
                target_handle,
                "failed",
                [],
                history=receipt_history,
            )
            WarningDialog(
                _("The source import failed. No selected sources were saved.")
            )
            return 0

        if transaction is not None:
            return imported

        receipt_error = save_local_receipt(
            db,
            receipt_session,
            fs_utilities.get_fsftid(person),
            target_handle,
            "applied",
            receipt_items,
            history=receipt_history,
        )
        for item in items:
            source_error = save_local_receipt(
                db,
                receipt_session,
                "source:" + item[0],
                target_handle,
                "applied",
                receipt_items,
                history=receipt_history,
            )
            receipt_error = receipt_error or source_error
        if receipt_error:
            WarningDialog(receipt_error)

        try:
            db.request_rebuild()
        except Exception:
            pass

        if self.dbstate.db is db and db.is_open():
            self._try_set_active_person(target_handle)

        return imported

    # --------------------------
    # Media attachment helpers
    # --------------------------

    def _attach_images_to_citation(
        self,
        cit: Citation,
        image_paths: list[ReviewedFile],
        txn: DbTxn,
        media: MediaBatch,
    ) -> list[str]:
        """Attach verified managed copies inside the current import transaction."""
        return list(media.attach(cit, image_paths, txn))

    def _attach_media_to_person_by_handles(
        self, person: Any, media_handles: List[str], txn: DbTxn
    ) -> None:
        if not media_handles:
            return
        try:
            existing = {mr.ref for mr in person.get_media_list()}
        except Exception:
            existing = set()

        for mh in media_handles:
            if not mh or mh in existing:
                continue
            mr = MediaRef()
            mr.ref = MediaHandle(mh)
            try:
                fn = getattr(person, "add_media_reference", None)
                if callable(fn):
                    fn(mr)
                else:
                    fn2 = getattr(person, "add_media_ref", None)
                    if callable(fn2):
                        fn2(mr)
            except Exception as error:
                raise ValidationError(
                    _("A selected media file could not be linked to the person.")
                ) from error

        self.dbstate.db.commit_person(person, txn)
