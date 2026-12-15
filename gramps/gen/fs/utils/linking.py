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

from contextlib import nullcontext
import logging
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from gramps.gen.db import DbTxn
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.fs import lifecycle
from gramps.gen.lib import Attribute, Citation, Event, Media, Person, SrcAttribute
from .index import FS_INDEX_PEOPLE

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def resolved_head(
    session: Any, identifier: str, kind: Literal["person", "source"] = "person"
) -> tuple[str, Any]:
    """Resolve at most eight same-resource forwards, returning only confirmed IDs."""
    prefix = (
        "/platform/tree/persons/"
        if kind == "person"
        else "/platform/sources/descriptions/"
    )
    original = (identifier or "").strip()
    head = getattr(session, "head_url", None)
    if not callable(head):
        return original, None
    generation = lifecycle.generation
    epoch = getattr(session, "authorization_epoch", None)
    seen: set[str] = set()
    current = original
    for _hop in range(9):
        if current in seen or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", current):
            return original, None
        seen.add(current)
        try:
            response = head(prefix + current)
            if generation != lifecycle.generation or epoch != getattr(
                session, "authorization_epoch", None
            ):
                return original, None
            status = int(getattr(response, "status_code", 0))
            if status != 301:
                return (current if status in (200, 204) else original), response
            headers = response.headers
            forwarded = headers.get("X-Entity-Forwarded-Id") or headers.get(
                "x-entity-forwarded-id"
            )
            if not forwarded and kind == "source":
                location = urlsplit(
                    headers.get("Location") or headers.get("location") or ""
                )
                if location.path.startswith(prefix) and (
                    not location.netloc
                    or (
                        location.scheme == "https"
                        and location.netloc == urlsplit(session.api_url).netloc
                    )
                ):
                    forwarded = location.path[len(prefix) :]
            current = str(forwarded or "").strip()
        except Exception:
            LOG.debug("FamilySearch resource resolution failed")
            return original, None
    return original, None


def link_gramps_fs_id(db: Any, gr_object: Any, fsid: str) -> None:
    """
    Attach or update the _FSFTID attribute on a Gramps object and commit.
    Updates global FS_INDEX_PEOPLE if the object is a Person.
    """
    if not fsid or gr_object is None:
        return

    if isinstance(gr_object, Person):
        commit = db.commit_person
    elif isinstance(gr_object, Event):
        commit = db.commit_event
    elif isinstance(gr_object, Citation):
        commit = db.commit_citation
    elif isinstance(gr_object, Media):
        commit = db.commit_media
    else:
        LOG.warning("Unsupported FamilySearch link object")
        return

    active = getattr(db, "transaction", None)
    scope = (
        nullcontext(active) if active is not None else DbTxn(_("FamilySearch tags"), db)
    )
    existing = next(
        (
            item
            for item in gr_object.get_attribute_list()
            if item.get_type() == "_FSFTID"
        ),
        None,
    )
    previous = existing.get_value() if existing is not None else ""
    attribute = existing
    if attribute is None:
        attribute = SrcAttribute() if isinstance(gr_object, Citation) else Attribute()
        attribute.set_type("_FSFTID")
    generation = lifecycle.generation

    def cb_link_finished(committed: bool) -> None:
        """Keep caller objects and the account-scoped index in sync with storage."""
        if not committed:
            if existing is None:
                gr_object.remove_attribute(attribute)
            else:
                existing.set_value(previous)
        elif generation == lifecycle.generation and isinstance(gr_object, Person):
            handle = gr_object.handle
            if previous and FS_INDEX_PEOPLE.get(previous) == handle:
                FS_INDEX_PEOPLE.pop(previous, None)
            FS_INDEX_PEOPLE[fsid] = handle

    with scope as transaction:
        attribute.set_value(fsid)
        if existing is None:
            gr_object.add_attribute(attribute)
        try:
            commit(gr_object, transaction)
        except BaseException:
            cb_link_finished(False)
            raise
        transaction.on_completion(cb_link_finished)
