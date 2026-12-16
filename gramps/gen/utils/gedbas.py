#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""One-shot GEDBAS publication of a reviewed, privacy-screened branch."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from http.client import HTTPException, HTTPResponse
import re
from secrets import token_hex
from threading import Event
from time import monotonic
from typing import Any
from urllib.request import Request, build_opener

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.base import DbReadBase
from gramps.gen.errors import ValidationError
from gramps.gen.types import PersonHandle
from gramps.gen.utils.familyecho import public_branch
from gramps.gen.utils.recordsearch import _NoRedirects, _decode_json, _read_body

_ = glocale.translation.gettext
_BASE = "https://gedbas.genealogy.net/database/"
_STALE = _(
    "The branch or publication changed. Nothing was sent to GEDBAS for publication. Review it again."
)
_UNCERTAIN = _(
    "GEDBAS may have received the branch. Check your files on GEDBAS before trying again. No retry was made."
)
_INVALID = _(
    "Could not verify the GEDBAS file list. Check your API key and connection. No branch was sent."
)
_KEY = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


def account_id(key: str) -> bytes:
    """Bind a listing to the same key without keeping that key in the view model."""
    if not _KEY.fullmatch(key):
        raise ValidationError(_("Enter the GEDBAS API key in UUID format."))
    return sha256(key.encode("ascii")).digest()


def _count(value: Any, minimum: int = 0) -> int:
    """Do not treat a Boolean, string or floating-point identifier as an integer."""
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ValueError
    return value


def _caption(value: Any, limit: int) -> str:
    """Reject unsafe markup controls, multiline form fields and truncated metadata."""
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or len(value) > limit
        or _KEY.search(value)
    ):
        raise ValueError
    return value


# -------------------------------------------------------------------------
# GedbasFile
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class GedbasFile:
    """Identify one owned publication, ignoring unrelated changes to its view count."""

    owner: bytes
    number: int
    title: str
    description: str
    updated: str
    people: int
    families: int
    status: str

    @classmethod
    def parse(cls, row: Any, owner: bytes) -> GedbasFile:
        """Require a complete, dated identity before offering a replacement."""
        if not isinstance(row, dict) or row.get("status") not in (
            "ONLINE",
            "NEW",
            "DELETED",
        ):
            raise ValueError
        updated = _caption(row.get("last_updated"), 48)
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            updated,
        ):
            raise ValueError
        datetime.fromisoformat(updated.replace("Z", "+00:00"))
        return cls(
            owner,
            _count(row.get("id"), 1),
            _caption(row.get("title"), 256),
            _caption(row.get("description"), 2048),
            updated,
            _count(row.get("number_of_persons")),
            _count(row.get("number_of_families")),
            row["status"],
        )


# -------------------------------------------------------------------------
# GedbasUpload
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class GedbasUpload:
    """Only these immutable, reviewed fields can leave the GTK thread."""

    title: str
    description: str
    downloadable: bool
    target: GedbasFile | None
    text: str


# -------------------------------------------------------------------------
# GedbasPreview
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class GedbasPreview:
    """Keep the database and handles local and recheck after any network wait."""

    database: DbReadBase
    revision: int
    active: PersonHandle
    depth: int
    upload: GedbasUpload

    @classmethod
    def capture(
        cls,
        database: DbReadBase,
        active: PersonHandle | None,
        depth: int,
        title: str,
        description: str,
        downloadable: bool,
        target: GedbasFile | None,
    ) -> GedbasPreview:
        """Build the exact branch and verify a deliberate, unambiguous destination."""
        revision = getattr(database, "has_changed", None)
        if not active or not database.is_open() or type(revision) is not int:
            raise ValidationError(
                _("Select a person in an open tree with revision tracking.")
            )
        if target and target.status != "ONLINE":
            raise ValidationError(_("Only an online GEDBAS file may be replaced."))
        try:
            title = _caption(title, 256).strip()
            description = _caption(description, 2048).strip()
            if not title or not description or type(downloadable) is not bool:
                raise ValueError
        except ValueError:
            raise ValidationError(
                _(
                    "Enter a public title and description without line breaks or API keys."
                )
            ) from None
        text = public_branch(database, active, publication_depth=depth)
        if revision != getattr(database, "has_changed", None):
            raise ValidationError(_STALE)
        return cls(
            database,
            revision,
            active,
            depth,
            GedbasUpload(title, description, downloadable, target, text),
        )

    def approve(
        self,
        current: GedbasPreview,
        key: str,
        confirmed: str,
        files: tuple[GedbasFile, ...],
    ) -> GedbasUpload:
        """Reject a stale projection, a changed account or an unverified replacement."""
        owner = account_id(key)
        if current.database is not self.database or current != self:
            raise ValidationError(_STALE)
        target = self.upload.target
        if target is not None and (
            target.owner != owner
            or confirmed != str(target.number)
            or [item for item in files if item.number == target.number] != [target]
        ):
            raise ValidationError(_STALE)
        return self.upload


def _request(key: str, upload: GedbasUpload | None = None) -> Request:
    """Encode fixed multipart field names without exposing paths or using a query string."""
    owner = account_id(key)
    fields = {"apiKey": key}
    route = "myFiles"
    if upload:
        route = "saveWithApiKey"
        fields.update(
            title=upload.title,
            description=upload.description,
            downloadAllowed="true" if upload.downloadable else "false",
        )
        if upload.target:
            if upload.target.owner != owner or upload.target.status != "ONLINE":
                raise ValidationError(_STALE)
            fields["id"] = str(upload.target.number)
    boundary = "gramps-" + token_hex(24)
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in fields.items()
    ]
    if upload:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="branch.ged"\r\nContent-Type: application/octet-stream\r\n\r\n{upload.text}\r\n'
        )
    parts.append(f"--{boundary}--\r\n")
    return Request(
        _BASE + route,
        data="".join(parts).encode("utf-8"),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept-Encoding": "identity",
            "Accept": "text/plain, application/json" if upload else "application/json",
        },
    )


def _complete_body(
    response: HTTPResponse, cancelled: Event, deadline: float, limit: int
) -> bytes:
    """Reject truncated replies, including an empty read during an update."""
    length = response.getheader("Content-Length", "")
    if length and (not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > limit):
        raise ValueError
    body = _read_body(response, cancelled, deadline, limit=limit)
    if (
        cancelled.is_set()
        or monotonic() > deadline
        or (length and len(body) != int(length))
    ):
        raise ValueError
    return body


def gedbas_files(key: str, cancelled: Event) -> tuple[GedbasFile, ...]:
    """Request one account listing, with no branch data or redirect handling."""
    owner = account_id(key)
    try:
        request = _request(key)
        opener = build_opener(_NoRedirects())
        deadline = monotonic() + 20
        if cancelled.is_set():
            raise ValueError
        with opener.open(request, timeout=8) as response:
            body = _complete_body(response, cancelled, deadline, 512 * 1024)
        rows = _decode_json(body)
        if not isinstance(rows, list) or len(rows) > 1000 or cancelled.is_set():
            raise ValueError
        files = tuple(GedbasFile.parse(row, owner) for row in rows)
        if len({item.number for item in files}) != len(files):
            raise ValueError
        return files
    except (HTTPException, OSError, RecursionError, ValueError, ValidationError):
        raise ValidationError(_INVALID) from None


def publish_gedbas(key: str, upload: GedbasUpload, cancelled: Event) -> int | None:
    """Send once. A 204 creation has no number; never infer an ID from an error page."""
    request = _request(key, upload)
    try:
        opener = build_opener(_NoRedirects())
        deadline = monotonic() + 30
        if cancelled.is_set():
            raise ValueError
        with opener.open(request, timeout=15) as response:
            if cancelled.is_set() or monotonic() > deadline:
                raise ValueError
            if response.status == 204 and not upload.target:
                return None
            if response.status in (400, 401, 403):
                raise ValidationError(
                    _(
                        "GEDBAS refused the publication. Check your key, permission and file details."
                    )
                )
            if (
                response.status != 200
                or "html" in response.getheader("Content-Type", "").lower()
            ):
                raise ValueError
            try:
                body = _complete_body(response, cancelled, deadline, 64).strip()
            except ValidationError:
                raise ValueError from None
        if not body and upload.target:
            return upload.target.number
        if not re.fullmatch(rb"[1-9][0-9]{0,18}", body):
            raise ValueError
        number = _count(int(body), 1)
        if upload.target and number != upload.target.number:
            raise ValueError
        return number
    except (HTTPException, OSError, ValueError):
        raise ValidationError(_UNCERTAIN) from None
