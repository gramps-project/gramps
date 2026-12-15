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

from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from typing import Any, Iterable, Set
import calendar
import email.utils
import logging
import re

from requests import Response

from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.fs_import.deserializer import deserialize_json, to_string, DateFormal
from gramps.gen.fs.fs_import.deserializer import all_annotations, init_class
from gramps.gen.fs.fs_import.deserializer import (
    deserialize_json,
    serialize_json,
    to_string,
    parse,
)

from .constants import MAX_PERSONS
from . import lifecycle

LOG = logging.getLogger(__name__)

_fs_session: Any = None


class Tree(deserialize.Gedcomx):
    def __init__(self) -> None:
        """Register this volatile provider cache for sign-out and tree changes."""
        self.clear_cache()
        lifecycle.register_cache(self)

    def clear_cache(self) -> None:
        """Discard provider objects and local handles across account/tree changes."""
        deserialize.init_class(self)
        self._fam: dict[str, Any] = {}
        self._places: dict[str, Any] = {}
        self._persons: dict[str, deserialize.Person] = {}
        self._getsources = getattr(self, "_getsources", True)
        self._sources: dict[str, Any] = {}
        self._notes: list[Any] = []

    def _fetch_raw(
        self, fsid: str
    ) -> tuple[str, Response | None, dict[str, Any] | None]:
        """Read one matching person without modifying the shared object index."""
        session = _fs_session
        generation = lifecycle.generation
        if not session or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", fsid):
            return fsid, None, None
        response = session.get_url(f"/platform/tree/persons/{fsid}")
        if session is not _fs_session or generation != lifecycle.generation:
            return fsid, None, None
        if response is None or response.status_code != 200:
            return fsid, None, None
        try:
            data = response.json()
        except (ValueError, TypeError) as error:
            LOG.warning(
                "Invalid FamilySearch person response: %s", type(error).__name__
            )
            return fsid, response, None
        if session is not _fs_session or generation != lifecycle.generation:
            return fsid, None, None
        if not isinstance(data, dict) or not isinstance(data.get("persons"), list):
            return fsid, response, None
        if not any(
            isinstance(person, dict) and person.get("id") == fsid
            for person in data["persons"]
        ):
            return fsid, response, None
        return fsid, response, data

    def _store_person(
        self, fsid: str, response: Response, data: dict[str, Any]
    ) -> None:
        """Deserialise sequentially and preserve revision metadata for later edits."""
        deserialize.deserialize_json(self, data)
        person = deserialize.Person.index.get(fsid)
        if person is None:
            return
        if "Last-Modified" in response.headers:
            try:
                parsed = email.utils.parsedate(response.headers["Last-Modified"])
                if parsed is not None:
                    person._last_modified = calendar.timegm(parsed)
            except (ValueError, TypeError, OverflowError):
                pass
        if "Etag" in response.headers:
            person._etag = response.headers["Etag"]
        self._persons[fsid] = person

    def add_person(self, fsid: str) -> None:
        """Refresh one person only while the initiating account remains current."""
        generation = lifecycle.generation
        identifier, response, data = self._fetch_raw(fsid)
        if response is not None and data and generation == lifecycle.generation:
            self._store_person(identifier, response, data)

    def add_persons(self, fids: Iterable[str]) -> None:
        """Read each uncached ID once, with at most eight pending responses."""
        generation = lifecycle.generation
        session = _fs_session
        pending = iter(
            dict.fromkeys(fid for fid in fids if fid and fid not in self._persons)
        )
        batch = list(islice(pending, 8))
        if not batch:
            return
        with ThreadPoolExecutor(max_workers=len(batch)) as executor:
            while (
                batch and generation == lifecycle.generation and session is _fs_session
            ):
                futures = [executor.submit(self._fetch_raw, fid) for fid in batch]
                for future in futures:
                    try:
                        identifier, response, data = future.result()
                    except Exception as error:
                        LOG.warning(
                            "Could not fetch FamilySearch person: %s",
                            type(error).__name__,
                        )
                        continue
                    if generation != lifecycle.generation or session is not _fs_session:
                        return
                    if response is not None and data:
                        self._store_person(identifier, response, data)
                batch = list(islice(pending, 8))

    def add_parents(self, fids: Set[str]) -> Set[str]:
        rels: Set[str] = set()
        for fid in fids & set(self._persons.keys()):
            p = self._persons[fid]
            for rel in getattr(p, "_parents", []) or []:
                if rel.person1:
                    rels.add(rel.person1.resourceId)
                if rel.person2:
                    rels.add(rel.person2.resourceId)
            for cp in getattr(p, "_parentsCP", []) or []:
                if cp.parent1:
                    rels.add(cp.parent1.resourceId)
                if cp.parent2:
                    rels.add(cp.parent2.resourceId)

        rels.difference_update(fids)
        self.add_persons(rels)
        return set(filter(None, rels))

    def add_spouses(self, fids: Set[str]) -> Set[str]:
        rels: Set[str] = set()
        for fid in fids & set(self._persons.keys()):
            p = self._persons[fid]
            if getattr(p, "_spouses", None):
                for rel in p._spouses:
                    if rel.person1:
                        rels.add(rel.person1.resourceId)
                    if rel.person2:
                        rels.add(rel.person2.resourceId)
            display = getattr(p, "display", None)
            for family in getattr(display, "familiesAsParent", []) or []:
                if getattr(family, "parent1", None):
                    rels.add(family.parent1.resourceId)
                if getattr(family, "parent2", None):
                    rels.add(family.parent2.resourceId)

        rels.difference_update(fids)
        self.add_persons(rels)
        return set(filter(None, rels))

    def add_children(self, fids: Set[str]) -> Set[str]:
        rels: Set[str] = set()
        for fid in fids & set(self._persons.keys()):
            p = self._persons[fid]
            if getattr(p, "_children", None):
                for rel in p._children:
                    if getattr(rel, "person1", None):
                        rels.add(rel.person1.resourceId)
                    if getattr(rel, "person2", None):
                        rels.add(rel.person2.resourceId)
            for cp_rel in getattr(p, "_childrenCP", []) or []:
                if getattr(cp_rel, "parent1", None):
                    rels.add(cp_rel.parent1.resourceId)
                if getattr(cp_rel, "parent2", None):
                    rels.add(cp_rel.parent2.resourceId)
                if getattr(cp_rel, "child", None):
                    rels.add(cp_rel.child.resourceId)
            display = getattr(p, "display", None)
            for family in getattr(display, "familiesAsParent", []) or []:
                for child in getattr(family, "children", []) or []:
                    if getattr(child, "resourceId", None):
                        rels.add(child.resourceId)

        rels.difference_update(fids)
        self.add_persons(rels)
        return set(filter(None, rels))


__all__ = ["Tree", "_fs_session", "DateFormal"]
