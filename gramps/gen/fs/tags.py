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
"""
Tags created (English, stable identifiers):
  - FS_Linked     (default: white)
  - FS_NotLinked  (default: black)
  - FS_Synced     (default: green)
  - FS_OutOfSync  (default: yellow)

- Never opens a DbTxn inside another DbTxn.
- If a transaction is already open (db.transaction), reuses it.

Public API:
- ensure_fs_tags(db) -> None
- retag_all_link_status(db) -> (total, linked, not_linked, changed)
- set_sync_status_for_person(db, person, is_synced=bool) -> None
- compute_sync_from_payload(data) -> bool
- explain_out_of_sync(data) -> list[str]
- get_tag_color_ui_note() -> str
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterable, Iterator

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.db.base import DbWriteBase
from gramps.gen.lib import Person, Tag

from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs.actions import FS_ATTR_CANON, FS_ATTR_OLD, FS_ATTR_HUMAN

_ = glocale.translation.gettext

TAG_LINKED = "FS_Linked"
TAG_NOT_LINKED = "FS_NotLinked"
TAG_SYNCED = "FS_Synced"
TAG_OUT_OF_SYNC = "FS_OutOfSync"

ALL_FS_TAGS: tuple[str, str, str, str] = (
    TAG_LINKED,
    TAG_NOT_LINKED,
    TAG_SYNCED,
    TAG_OUT_OF_SYNC,
)

DEFAULT_TAG_COLORS: dict[str, str] = {
    TAG_LINKED: "white",
    TAG_NOT_LINKED: "black",
    TAG_SYNCED: "green",
    TAG_OUT_OF_SYNC: "yellow",
}

EXCLUSIVE_SETS: tuple[tuple[str, str], tuple[str, str]] = (
    (TAG_LINKED, TAG_NOT_LINKED),
    (TAG_SYNCED, TAG_OUT_OF_SYNC),
)


@contextmanager
def _txn(db: DbWriteBase, title: str) -> Iterator[DbTxn]:
    """Use the current transaction even before it has received its first write."""
    existing = getattr(db, "transaction", None)
    if existing is not None:
        yield existing
        return
    with DbTxn(title, db) as txn:
        yield txn


def _ensure_tag(db: DbWriteBase, name: str, *, txn: DbTxn) -> Tag:
    """Create a missing tag once and preserve custom colours on existing tags."""
    tag = db.get_tag_from_name(name)
    if tag:
        return tag

    tag = Tag()
    tag.set_name(name)
    tag.set_color(DEFAULT_TAG_COLORS.get(name, "yellow"))

    db.add_tag(tag, txn)
    return tag


def ensure_fs_tags(db: DbWriteBase) -> None:
    """
    Ensure all FamilySearch tags exist. Does not override any user customizations.
    """
    with _txn(db, "Ensure FamilySearch tags") as txn:
        for name in ALL_FS_TAGS:
            _ensure_tag(db, name, txn=txn)


def _set_exclusive_tag(
    db: DbWriteBase, person: Person, target: str, *, txn: DbTxn
) -> bool:
    """Preserve unrelated tag order and skip writes when the status is unchanged."""
    tag = _ensure_tag(db, target, txn=txn)
    conflicting = {
        other.handle
        for group in EXCLUSIVE_SETS
        if target in group
        for name in group
        if name != target and (other := db.get_tag_from_name(name)) is not None
    }
    previous = person.get_tag_list()
    updated = [handle for handle in previous if handle not in conflicting]
    if tag.handle not in updated:
        updated.append(tag.handle)
    if updated == previous:
        return False
    person.set_tag_list(updated)
    return True


def _extract_fsftid(person: Person) -> str | None:
    """
    Return a normalized, stripped string if found.
    """
    try:
        fsid = fs_utilities.get_fsftid(person)
        if fsid:
            s = str(fsid).strip()
            return s or None
    except Exception:
        pass

    for attr in person.get_attribute_list() or []:
        try:
            atype = str(attr.get_type()).strip().upper()
        except Exception:
            continue

        if atype in {
            FS_ATTR_CANON.upper(),
            FS_ATTR_OLD.upper(),
            FS_ATTR_HUMAN.upper(),
        }:
            val = str(attr.get_value() or "").strip()
            if val:
                return val
    return None


def retag_all_link_status(db: DbWriteBase) -> tuple[int, int, int, int]:
    """
    Tag everyone by FS link status
      - FS_Linked (default white) if person has an FSID
      - FS_NotLinked (default black) otherwise

    Returns: (total, linked_count, not_linked_count, changed_count)
    """
    total = linked = not_linked = changed = 0

    with _txn(db, "Retag all (FamilySearch link status)") as txn:
        _ensure_tag(db, TAG_LINKED, txn=txn)
        _ensure_tag(db, TAG_NOT_LINKED, txn=txn)

        for handle in db.iter_person_handles():
            total += 1
            person = db.get_person_from_handle(handle)
            if not person:
                continue

            fsid = _extract_fsftid(person)
            target = TAG_LINKED if fsid else TAG_NOT_LINKED
            linked += int(bool(fsid))
            not_linked += int(not fsid)
            if _set_exclusive_tag(db, person, target, txn=txn):
                changed += 1
                db.commit_person(person, txn)

    return total, linked, not_linked, changed


def set_sync_status_for_person(
    db: DbWriteBase, person: Person, *, is_synced: bool
) -> None:
    """
    Apply FS_Synced (default green) or FS_OutOfSync (default yellow) exclusively.

    - Respects existing transactions (no nesting).
    - Ensures the needed tag(s) exist.
    - Commits the person only if tag list changed.
    """
    target = TAG_SYNCED if is_synced else TAG_OUT_OF_SYNC

    previous = person.get_tag_list()

    def cb_restore(committed: bool) -> None:
        """Match the editor's tag list to the database on rollback."""
        if not committed:
            person.set_tag_list(previous)

    with _txn(db, "Tag person FamilySearch sync state") as txn:
        if _set_exclusive_tag(db, person, target, txn=txn):
            txn.on_completion(cb_restore)
            db.commit_person(person, txn)


def _norm_color(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("color", value.get("status", ""))

    s = str(value).strip().lower()

    if s in {"green", "yellow", "red"}:
        return s

    if s in {
        "ok",
        "okay",
        "match",
        "matched",
        "equal",
        "same",
        "synced",
        "?",
        "?",
        "true",
        "yes",
        "y",
        "1",
    }:
        return "green"

    if s in {
        "warn",
        "warning",
        "diff",
        "different",
        "mismatch",
        "partial",
        "some",
        "changed",
    }:
        return "yellow"

    if s in {"error", "x", "no", "false", "n", "0", "bad"}:
        return "red"

    return s or "red"


def _all_green_simple_rows(rows: Iterable[Any]) -> bool:
    """Check each comparison row for a matching state."""
    if not rows:
        return True
    for r in rows:
        v = r[0] if isinstance(r, (list, tuple)) and r else r
        if _norm_color(v) != "green":
            return False
    return True


def compute_sync_from_payload(data: dict[str, Any]) -> bool:
    """
    Compute "synced" boolean from a compare payload structure.

    Expected structure:
    - data["overview"] = [{"title": "...", "rows": [row, ...]}, ...]
      Where each row may be dict with "columns", or list/tuple with first cell status
    - data["notes"] = [row, ...] with first cell status
    - data["sources"] = [row, ...] with first cell status
    """
    for group in data.get("overview") or []:
        for row in group.get("rows") or []:
            cols = row.get("columns") if isinstance(row, dict) else None
            v = (
                cols[0]
                if cols
                else (row[0] if isinstance(row, (list, tuple)) and row else row)
            )
            if _norm_color(v) != "green":
                return False

    if not _all_green_simple_rows(data.get("notes") or []):
        return False
    if not _all_green_simple_rows(data.get("sources") or []):
        return False

    return True


def explain_out_of_sync(data: dict[str, Any]) -> list[str]:
    """List comparison sections with discrepancies."""
    reasons: list[str] = []

    for gi, group in enumerate(data.get("overview") or []):
        title = group.get("title", _("Group %(num)d") % {"num": gi + 1})
        for ri, row in enumerate(group.get("rows") or []):
            cols = row.get("columns") if isinstance(row, dict) else None
            v = (
                cols[0]
                if cols
                else (row[0] if isinstance(row, (list, tuple)) and row else row)
            )
            c = _norm_color(v)
            if c != "green":
                reasons.append(
                    _("Overview ? %(title)s ? row %(row)d not green (%(color)s)")
                    % {"title": title, "row": ri + 1, "color": c}
                )
                break

    for ri, row in enumerate(data.get("notes") or []):
        v = row[0] if isinstance(row, (list, tuple)) and row else row
        c = _norm_color(v)
        if c != "green":
            reasons.append(
                _("Notes ? row %(row)d not green (%(color)s)")
                % {"row": ri + 1, "color": c}
            )
            break

    for ri, row in enumerate(data.get("sources") or []):
        v = row[0] if isinstance(row, (list, tuple)) and row else row
        c = _norm_color(v)
        if c != "green":
            reasons.append(
                _("Sources ? row %(row)d not green (%(color)s)")
                % {"row": ri + 1, "color": c}
            )
            break

    return reasons


def get_tag_color_ui_note() -> str:
    return _(
        "FamilySearch status tag colors can be customized in Gramps via "
        "Edit > Tag > Organize Tags. This integration only sets default "
        "colors when the tags are first created and will not override your "
        "custom choices."
    )


__all__ = [
    "TAG_LINKED",
    "TAG_NOT_LINKED",
    "TAG_SYNCED",
    "TAG_OUT_OF_SYNC",
    "ALL_FS_TAGS",
    "DEFAULT_TAG_COLORS",
    "EXCLUSIVE_SETS",
    "ensure_fs_tags",
    "retag_all_link_status",
    "set_sync_status_for_person",
    "compute_sync_from_payload",
    "explain_out_of_sync",
    "get_tag_color_ui_note",
]
