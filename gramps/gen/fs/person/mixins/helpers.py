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

from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.lib import Person

_ = glocale.translation.gettext

FS_DIRECT_TAGS = {
    "http://gedcomx.org/Birth",
    "http://gedcomx.org/Death",
    "http://gedcomx.org/Baptism",
    "http://gedcomx.org/Christening",
    "http://gedcomx.org/Burial",
    "http://gedcomx.org/Marriage",
    "http://gedcomx.org/Divorce",
}

FS_MENTION_ONLY = {"http://gedcomx.org/Name", "http://gedcomx.org/Gender"}


def source_reference_metadata(person: Any) -> dict[str, dict[str, Any]]:
    """Collect cached reference metadata without fetching or mutating provider data."""
    metadata: dict[str, dict[str, Any]] = {}
    latest: dict[str, float] = {}
    for attachment in fs_utilities.source_attachments(person):
        reference = attachment.reference
        identifier = reference.descriptionId
        if not identifier:
            continue
        entry = metadata.setdefault(
            identifier,
            {"tags": set(), "kind": "Mention", "contributor": "", "modified": ""},
        )
        for tag in reference.tags or ():
            if tag.resource:
                entry["tags"].add(tag.resource)
        attribution = reference.attribution
        modified = getattr(attribution, "modified", None)
        contributor = (
            getattr(getattr(attribution, "contributor", None), "resourceId", "") or ""
        )
        if (
            isinstance(modified, (int, float))
            and not isinstance(modified, bool)
            and modified > 0
        ):
            try:
                formatted = datetime.fromtimestamp(
                    modified / 1000, timezone.utc
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
            except (ValueError, OverflowError, OSError):
                continue
            if modified >= latest.get(identifier, 0):
                latest[identifier] = modified
                entry["modified"] = formatted
                entry["contributor"] = contributor
        elif contributor and not entry["contributor"] and identifier not in latest:
            entry["contributor"] = contributor
    for entry in metadata.values():
        tags = entry["tags"]
        entry["kind"] = "Direct" if tags - FS_MENTION_ONLY else "Mention"
        entry["tags"] = sorted(tags)
    return metadata


class HelpersMixin:
    """
    - this mixin is used with CacheMixin (provides
      _ensure_person_cached/_ensure_sources_cached)
    - and a host object that provides dbstate (Gramps DBState).
    """

    dbstate: Any

    if TYPE_CHECKING:

        def _ensure_sources_cached(
            self,
            fsid: str,
            progress_callback: Any | None = None,
        ) -> None: ...

        def _ensure_person_cached(
            self, fsid: str, *, with_relatives: bool, force: bool = False
        ) -> Any: ...

    def _pretty_tags(self, tags: list[str]) -> str:
        labs: list[str] = []
        for t in tags:
            try:
                if t.startswith("http://gedcomx.org/"):
                    labs.append(t.split("/")[-1])
                else:
                    labs.append(t)
            except Exception:
                pass

        order = [
            "Birth",
            "Baptism",
            "Christening",
            "Marriage",
            "Divorce",
            "Death",
            "Burial",
            "Gender",
            "Name",
        ]
        labs = sorted(
            set(labs),
            key=lambda x: (order.index(x) if x in order else 99, x),
        )
        return ", ".join(labs)

    def _classify_simple(self, tags: list[str]) -> str:
        if not tags:
            return "Mention"
        if all(t in FS_MENTION_ONLY for t in tags):
            return "Mention"
        if any(t in FS_DIRECT_TAGS for t in tags):
            return "Direct"
        return "Direct"

    def _gather_sr_meta(self, fsid: str) -> dict[str, dict[str, Any]]:
        self._ensure_sources_cached(fsid)
        person = deserialize.Person.index.get(fsid)
        return source_reference_metadata(person) if person is not None else {}

    def _label_for_person_id(self, pid: str) -> str:
        try:
            self._ensure_person_cached(pid, with_relatives=False)
            person = deserialize.Person.index.get(pid)
            if person:
                name = person.preferred_name()
                return f"{name.akSurname()}, {name.akGiven()} [{pid}]"
        except Exception:
            pass
        return f"[{pid}]"

    def _find_person_by_fsid(self, fsid: str) -> Person | None:
        for handle in self.dbstate.db.iter_person_handles():
            person = self.dbstate.db.get_person_from_handle(handle)
            if fs_utilities.get_fsftid(person) == fsid:
                return person
        return None
