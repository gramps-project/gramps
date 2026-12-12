#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2012,2024  Doug Blank <doug.blank@gmail.com>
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

"""
This package implements an object difference engine.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TypeAlias

from ..const import GRAMPS_LOCALE as glocale
from ..db.base import DbReadBase
from ..db.utils import import_as_dict
from ..lib import Date
from ..lib.json_utils import object_to_dict
from ..lib.tableobj import TableObject
from ..types import AnyHandle
from ..user import UserBase

_ = glocale.translation.gettext

_RECORDS = (
    "Person",
    "Family",
    "Source",
    "Citation",
    "Event",
    "Media",
    "Place",
    "Repository",
    "Note",
    "Tag",
)
_DNA_RECORDS = ("DNATest", "DNAMatch")
ChangedRecord: TypeAlias = tuple[str, TableObject, TableObject]
UnpairedRecord: TypeAlias = tuple[str, TableObject]
TreeDifferences: TypeAlias = tuple[
    list[ChangedRecord], list[UnpairedRecord], list[UnpairedRecord]
]


def diff_dates(json1: object, json2: object) -> bool:
    """Ignore display text only for equivalent structured dates."""
    if json1 == json2:
        return False
    if not isinstance(json1, dict) or not isinstance(json2, dict):
        return True
    value = json1.get("dateval")
    if (
        not isinstance(value, (tuple, list))
        or len(value) not in (4, 8)
        or not any(value)
        or json1.get("modifier") == Date.MOD_TEXTONLY
    ):
        return True
    ignored = {"text", "sortval"}
    keys = json1.keys() - ignored
    return keys != json2.keys() - ignored or any(
        json1[key] != json2[key] for key in keys
    )


def diff_items(path: str, json1: object, json2: object) -> bool:
    """Compare nested fields symmetrically, excluding record change timestamps."""
    if json1 == json2:
        return False
    if isinstance(json1, list) and isinstance(json2, list):
        return len(json1) != len(json2) or any(
            diff_items(path, first, second) for first, second in zip(json1, json2)
        )
    if isinstance(json1, dict) and isinstance(json2, dict):
        if (json1.keys() ^ json2.keys()) - {"change"}:
            return True
        for key, first in json1.items():
            if key == "change":
                continue
            second = json2[key]
            if key == "date":
                if diff_dates(first, second):
                    return True
            elif diff_items(path, first, second):
                return True
        return False
    return True


def diff_dbs(
    db1: DbReadBase, db2: DbReadBase, user: UserBase, *, include_dna: bool = False
) -> TreeDifferences:
    """Return changed, added and removed records by class and handle.

    DNA tests and matches require an explicit request and compatible databases.
    Neither database is owned or modified by the comparison.
    """
    changed: list[ChangedRecord] = []
    added: list[UnpairedRecord] = []
    removed: list[UnpairedRecord] = []
    kinds = _RECORDS + _DNA_RECORDS if include_dna else _RECORDS
    with user.progress(
        _("Family Tree Differences"), _("Searching..."), len(kinds)
    ) as step:
        for kind in kinds:
            step()
            old_handles: Callable[[], Iterable[AnyHandle]] = db1.method(
                "get_%s_handles", kind
            )
            new_handles: Callable[[], Iterable[AnyHandle]] = db2.method(
                "get_%s_handles", kind
            )
            get_old: Callable[[AnyHandle], TableObject] = db1.method(
                "get_%s_from_handle", kind
            )
            get_new: Callable[[AnyHandle], TableObject] = db2.method(
                "get_%s_from_handle", kind
            )
            remaining = iter(sorted(new_handles()))
            current = next(remaining, None)
            for handle in sorted(old_handles()):
                while current is not None and current < handle:
                    added.append((kind, get_new(current)))
                    current = next(remaining, None)
                before = get_old(handle)
                if current is None or handle != current:
                    removed.append((kind, before))
                    continue
                after = get_new(current)
                if diff_items(kind, object_to_dict(before), object_to_dict(after)):
                    changed.append((kind, before, after))
                current = next(remaining, None)
            while current is not None:
                added.append((kind, get_new(current)))
                current = next(remaining, None)
    return changed, added, removed


def diff_db_to_file(
    old_db: DbReadBase, filename: str, user: UserBase, *, include_dna: bool = False
) -> TreeDifferences | None:
    """Compare with a disposable import, returning None on importer rejection."""
    new_db = import_as_dict(filename, user)
    if new_db is None:
        return None
    try:
        return diff_dbs(old_db, new_db, user, include_dna=include_dna)
    finally:
        new_db.close(update=False)
