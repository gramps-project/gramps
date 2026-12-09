# -*- coding: utf-8 -*-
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

from __future__ import annotations

import json
import logging
import os
from typing import Any, Callable, ClassVar, Optional, Tuple

from gramps.gen.const import GRAMPS_LOCALE as glocale

LOG = logging.getLogger(__name__)

from gramps.gen.fs import tree
from gramps.gen.fs import lifecycle
from gramps.gen.fs.fs_import import deserializer as deserialize

_ = glocale.translation.gettext


class _FsCacheEntry:
    """In-memory metadata for an FSID cached on disk."""

    def __init__(self, etag: Optional[str], last_mod: Optional[int]) -> None:
        self.etag: Optional[str] = etag
        self.last_modified: Optional[int] = last_mod
        self.loaded_notes: bool = False
        self.loaded_sources: bool = False


class _FsCache:
    """Simple JSON-on-disk cache: one file per FSID under <base>/fs_cache/."""

    def __init__(self, base_dir: str) -> None:
        self.mem: dict[str, _FsCacheEntry] = {}
        self.base_dir = os.path.join(base_dir, "fs_cache")
        os.makedirs(self.base_dir, exist_ok=True)
        lifecycle.register_cache(self)

    def clear_cache(self) -> None:
        """Discard volatile metadata; unscoped legacy disk data is never reused."""
        self.mem.clear()

    def _path(self, fsid: str) -> str:
        return os.path.join(self.base_dir, f"{fsid}.json")

    def get_meta(self, fsid: str) -> Optional[_FsCacheEntry]:
        return self.mem.get(fsid)

    def set_meta(self, fsid: str, etag: Optional[str], last_mod: Optional[int]) -> None:
        entry = self.mem.get(fsid) or _FsCacheEntry(etag, last_mod)
        entry.etag = etag
        entry.last_modified = last_mod
        self.mem[fsid] = entry

    def mark_loaded(
        self, fsid: str, *, notes: bool = False, sources: bool = False
    ) -> None:
        e = self.mem.get(fsid)
        if not e:
            e = _FsCacheEntry(None, None)
            self.mem[fsid] = e
        if notes:
            e.loaded_notes = True
        if sources:
            e.loaded_sources = True

    def write_json(
        self,
        fsid: str,
        data: dict[str, Any],
        etag: Optional[str],
        last_mod: Optional[int],
    ) -> None:
        """
        Atomically write the cache blob to disk (fsync + replace).
        File layout:
          {
            "etag": "...",
            "last_modified": 1690000000,
            "person": { "persons": [ <GedcomX Person JSON> ] }
          }
        """
        path = self._path(fsid)
        tmp_path = path + ".tmp"
        try:
            os.makedirs(self.base_dir, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(
                    {"etag": etag, "last_modified": last_mod, "person": data},
                    f,
                    ensure_ascii=False,
                )
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, path)
        except Exception as e:
            LOG.warning("FS Cache: failed to write %s: %s", fsid, e)
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass

    def read_json(
        self, fsid: str
    ) -> Optional[Tuple[dict[str, Any], Optional[str], Optional[int]]]:
        """
        Read cache file for FSID.
        Returns: (person_blob, etag, last_modified) or None on error/missing.
        """
        p = self._path(fsid)
        if not os.path.exists(p):
            return None
        try:
            with open(p, "r", encoding="utf-8") as f:
                blob = json.load(f)

            person_blob = blob.get("person")
            if not isinstance(person_blob, dict):
                return None

            return person_blob, blob.get("etag"), blob.get("last_modified")
        except Exception:
            return None

    def clear(self) -> None:
        """Clear all cached FS JSON files on disk and reset in-memory metadata."""
        self.mem.clear()
        try:
            for fname in os.listdir(self.base_dir):
                if not fname.endswith(".json"):
                    continue
                try:
                    os.remove(os.path.join(self.base_dir, fname))
                except Exception:
                    pass
        except Exception as e:
            LOG.warning("FS Cache: failed to clear cache dir %s: %s", self.base_dir, e)


class CacheMixin:
    """
    Mix-in that ensures a person (and optionally relatives) is available
    in the in-memory Tree for the current authorisation and database only.

    Typing note:
    `fs_Tree` and `_cache` are initialized by the addon at runtime (session/init).
    Declaring them here documents the contract and prevents mypy attr-defined errors.
    """

    fs_Tree: ClassVar[Any] = None
    _cache: ClassVar[Optional[_FsCache]] = None

    @classmethod
    def _get_fs_tree(cls) -> Any:
        fs_tree = cls.fs_Tree
        if fs_tree is None:
            raise RuntimeError("CacheMixin.fs_Tree was not initialized")
        return fs_tree

    @staticmethod
    def _get_fs_session() -> Any:
        fs_session = getattr(tree, "_fs_session", None)
        if fs_session is None:
            raise RuntimeError(
                "FamilySearch session (tree._fs_session) is not initialized"
            )
        return fs_session

    def _hydrate_relative_payloads(
        self, fsid: str, fs_tree: Any, fs_session: Any
    ) -> None:
        """
        Fetch relative payloads when the base person payload omits them.
        """
        person = deserialize.Person.index.get(fsid)
        if person is None:
            return

        missing_endpoints: list[str] = []
        if not list(getattr(person, "_spouses", []) or []):
            missing_endpoints.append("spouses")
        if not (
            list(getattr(person, "_children", []) or [])
            or list(getattr(person, "_childrenCP", []) or [])
        ):
            missing_endpoints.append("children")
        if not (
            list(getattr(person, "_parents", []) or [])
            or list(getattr(person, "_parentsCP", []) or [])
        ):
            missing_endpoints.append("parents")
        if not missing_endpoints:
            return

        get_json = getattr(fs_session, "get_jsonurl", None) or getattr(
            fs_session, "get_json", None
        )
        if not callable(get_json):
            return

        for endpoint in missing_endpoints:
            generation = lifecycle.generation
            try:
                payload = get_json(f"/platform/tree/persons/{fsid}/{endpoint}")
            except Exception as exc:
                LOG.warning(
                    "FS Cache: failed to fetch %s for %s: %s", endpoint, fsid, exc
                )
                continue

            if generation != lifecycle.generation:
                return
            if not isinstance(payload, dict) or not payload:
                continue

            try:
                deserialize.deserialize_json(fs_tree, payload)
            except Exception as exc:
                LOG.warning(
                    "FS Cache: failed to deserialize %s for %s: %s",
                    endpoint,
                    fsid,
                    exc,
                )

        person = deserialize.Person.index.get(fsid)
        if person is not None:
            fs_tree._persons[fsid] = person

    def _ensure_person_cached(
        self,
        fsid: str,
        *,
        with_relatives: bool,
        force: bool = False,
    ) -> deserialize.Person:
        """Fetch into the current authorisation/tree context; never read legacy disk data."""
        fs_session = self._get_fs_session()
        dbstate = getattr(self, "dbstate", None)
        if dbstate is not None:
            lifecycle.watch_database(dbstate)
        lifecycle.bind_context(fs_session, getattr(dbstate, "db", None))
        fs_tree = self.__class__._get_fs_tree()
        if force:
            # Deserialisation merges object collections. A refresh must replace them
            # so deleted facts and relationships cannot survive from the old payload.
            lifecycle.invalidate()
        generation = lifecycle.generation
        if fsid not in fs_tree._persons:
            response = fs_session.head_url(f"/platform/tree/persons/{fsid}")
            if generation != lifecycle.generation:
                return deserialize.Person()
            if response is not None and response.status_code == 301:
                fsid = response.headers.get("X-Entity-Forwarded-Id", fsid)
            fs_tree.add_persons([fsid])
        if with_relatives and fsid in fs_tree._persons:
            self._hydrate_relative_payloads(fsid, fs_tree, fs_session)
            if generation != lifecycle.generation:
                return deserialize.Person()
            fs_tree.add_spouses({fsid})
            fs_tree.add_children({fsid})
            fs_tree.add_parents({fsid})
        if generation != lifecycle.generation:
            return deserialize.Person()
        return fs_tree._persons.get(fsid) or deserialize.Person()

    def _ensure_notes_cached(self, fsid: str) -> None:
        cache = self.__class__._cache
        if cache:
            ce = cache.get_meta(fsid)
            if ce and ce.loaded_notes and deserialize.Person.index.get(fsid):
                return

        fs_session = self._get_fs_session()
        _get_json = getattr(fs_session, "get_jsonurl", None) or getattr(
            fs_session, "get_json", None
        )
        if _get_json:
            _get_json(f"/platform/tree/persons/{fsid}/notes")

        # compute spouses if not already present
        p0 = deserialize.Person.index.get(fsid)
        if not (p0 and getattr(p0, "_spouses", None) is not None):
            self.__class__._get_fs_tree().add_spouses({fsid})

        p = deserialize.Person.index.get(fsid)
        if p:
            for rel in getattr(p, "_spouses", []) or []:
                if _get_json:
                    _get_json(f"/platform/tree/couple-relationships/{rel.id}/notes")

        if cache:
            cache.mark_loaded(fsid, notes=True)

    def _ensure_sources_cached(
        self,
        fsid: str,
        progress_callback: Callable[[str], None] | None = None,
    ) -> None:
        """
        Ensure FamilySearch source payloads are cached for a person.
        """
        cache = self.__class__._cache
        # loaded this session, dont fetch again
        if cache:
            ce = cache.get_meta(fsid)
            if ce and ce.loaded_sources and deserialize.Person.index.get(fsid):
                return

        fs_session = self._get_fs_session()
        _get_json = getattr(fs_session, "get_jsonurl", None) or getattr(
            fs_session, "get_json", None
        )
        total_steps = 1

        p0 = deserialize.Person.index.get(fsid)
        spouses = list(getattr(p0, "_spouses", []) or []) if p0 else []
        if not spouses:
            try:
                spouses = list(self.__class__._get_fs_tree().add_spouses({fsid}) or [])
            except Exception:
                spouses = []
            p0 = deserialize.Person.index.get(fsid)
            spouses = list(getattr(p0, "_spouses", []) or spouses or [])

        total_steps += len(spouses)
        step_index = 0

        def _notify_progress(header: str) -> None:
            nonlocal step_index

            step_index += 1
            if progress_callback:
                progress_callback(
                    _("%(header)s (%(current)d/%(total)d)")
                    % {
                        "header": header,
                        "current": step_index,
                        "total": total_steps,
                    }
                )

        if _get_json:
            _notify_progress(_("Loading FamilySearch person sources"))
            _get_json(f"/platform/tree/persons/{fsid}/sources")

        p = deserialize.Person.index.get(fsid)
        if p:
            for rel in getattr(p, "_spouses", []) or []:
                try:
                    if _get_json:
                        _notify_progress(_("Loading FamilySearch relationship sources"))
                        _get_json(
                            f"/platform/tree/couple-relationships/{rel.id}/sources"
                        )
                except Exception:
                    pass

        if cache:
            cache.mark_loaded(fsid, sources=True)

    def _clear_fs_cache(self) -> None:
        """
        Clear disk + in-memory FS compare cache.
        (Used by the UI 'Clear cache' button.)
        """
        lifecycle.invalidate()
        cache = self.__class__._cache
        if cache:
            cache.clear()
