# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gabriel Rios
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.

"""
helpers for syncing between Gramps and FamilySearch.
a lot of this file is fetch/normalize/build for notes, sources, memories,
and relationship pushes.
"""

from __future__ import annotations

import mimetypes
import os
import re
import stat
import urllib.parse
from inspect import signature
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.lib import (
    ChildRef,
    ChildRefType,
    Citation,
    EventType,
    Family,
    Media,
    Person,
    StyledTextTagType,
)
from gramps.gen.proxy.private import PrivateProxyDb
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.recordsearch import _local_snapshot

from gramps.gen.fs import lifecycle, utils as fs_utilities
from gramps.gen.fs.actions import FS_ATTR_CANON, FS_ATTR_HUMAN, FS_ATTR_OLD
from gramps.gen.fs.constants import GRAMPS_TO_GEDCOMX_PARENTAGE
from gramps.gen.fs.credentials import endpoint_identity
from gramps.gen.fs.utils.linking import resolved_head
from gramps.gen.fs.policy import require_website_writes
from gramps.gen.errors import ValidationError
from gramps.gen.fs.fs_import import deserializer as deserialize

_ = glocale.translation.gettext
MAX_MEMORY_BYTES = 64 * 1024 * 1024


def _response_status(resp: Any) -> int:
    """return an int status code"""
    try:
        return int(getattr(resp, "status_code", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _response_headers(resp: Any) -> Dict[str, Any]:
    """return response headers or an empty dict."""
    headers = getattr(resp, "headers", None)
    return headers if headers is not None else {}


def _person_handle(obj: Any) -> Optional[str]:
    """pull a handle off an object if it exposes one."""
    handle = getattr(obj, "handle", None)
    if handle:
        return str(handle)

    getter = getattr(obj, "get_handle", None)
    if callable(getter):
        value = getter()
        return str(value) if value else None

    return None


def _extract_sdid_from_refish(obj: Any) -> str:
    if obj is None:
        return ""

    if isinstance(obj, str):
        text = obj.strip()
        if not text:
            return ""
        match = re.search(r"/descriptions/([^/?#]+)", text)
        return match.group(1).strip() if match else ""

    if not isinstance(obj, dict):
        return ""

    value = str(obj.get("descriptionId") or "").strip()
    if value:
        return value

    desc = obj.get("description")
    if isinstance(desc, dict):
        value = str(desc.get("resourceId") or desc.get("descriptionId") or "").strip()
        if value:
            return value

        ref = str(desc.get("resource") or desc.get("href") or "").strip()
        if ref:
            match = re.search(r"/descriptions/([^/?#]+)", ref)
            if match:
                return match.group(1).strip()

    elif isinstance(desc, str):
        match = re.search(r"/descriptions/([^/?#]+)", desc)
        if match:
            return match.group(1).strip()

    for key in ("resource", "href", "about"):
        ref = str(obj.get(key) or "").strip()
        if not ref:
            continue
        match = re.search(r"/descriptions/([^/?#]+)", ref)
        if match:
            return match.group(1).strip()

    return ""


def _load_attached_person_source_description_ids(
    session: Any, person_fsid: str
) -> Optional[Set[str]]:
    """Load the source description ids already attached to a person."""
    person_fsid = (person_fsid or "").strip()
    if not person_fsid:
        return set()

    data = _session_get_json(session, f"/platform/tree/persons/{person_fsid}/sources")
    if not isinstance(data, dict) or not data:
        return None

    people = data.get("persons")
    if not isinstance(people, list):
        return None
    matches = [
        item
        for item in people
        if isinstance(item, dict) and item.get("id") == person_fsid
    ]
    if len(matches) != 1:
        return None
    sources = matches[0].get("sources", [])
    if not isinstance(sources, list):
        return None
    attached: set[str] = set()
    for source in sources:
        identifier = _extract_sdid_from_refish(source)
        if not identifier:
            return None
        attached.add(identifier)
    return attached


def _head_source_description(session: Any, sdid: str) -> Tuple[str, Any]:
    """Resolve source descriptions without following arbitrary locations."""
    return resolved_head(session, sdid, "source")


def _resolve_active_source_description(session: Any, sdid: str) -> Tuple[str, str]:
    """Return the usable source description id plus a rough status."""
    original = (sdid or "").strip()
    if not original:
        return "", "missing"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", original):
        return original, "unknown"

    resolved, resp = _head_source_description(session, original)
    status = _response_status(resp)

    if status == 410:
        return original, "deleted"
    if status == 404:
        return original, "missing"
    if status in (200, 204):
        if resolved and resolved != original:
            return resolved, "merged"
        return resolved or original, "ok"
    if status == 301 and resolved and resolved != original:
        return resolved, "merged"

    data = _session_get_json(session, f"/platform/sources/descriptions/{original}")
    descriptions = data.get("sourceDescriptions") if data else None
    if isinstance(descriptions, list) and any(
        isinstance(item, dict) and item.get("id") == original for item in descriptions
    ):
        return original, "ok"

    return resolved or original, "unknown"


def _legacy_route(session: Any, endpoint: str, headers: dict[str, str]) -> str:
    """Resolve one secure destination for an adapter without request wrappers."""
    lifecycle.check_connection(session)
    uses_proxy = getattr(session, "_using_foundation_middleware", None)
    if callable(uses_proxy) and uses_proxy():
        base = getattr(session, "foundation_base_url", "") or getattr(
            session, "FOUNDATION_BASE_URL", ""
        )
        url = endpoint_identity(base) + "/v1/fs/proxy" + endpoint
        token = getattr(session, "foundation_session_token", "")
        code = getattr(session, "foundation_access_code", "")
        if code:
            headers["x-gramps-access-code"] = code
    else:
        url = endpoint_identity(_api_base(session)) + endpoint
        token = getattr(session, "access_token", "")
    if token and not any(key.lower() == "authorization" for key in headers):
        headers["Authorization"] = f"Bearer {token}"
    return url


def _submit_once(
    session: Any, endpoint: str, body: bytes | dict[str, Any], headers: dict[str, str]
) -> Any:
    """Choose an adapter before sending; an uncertain POST must never be replayed."""
    require_website_writes()
    lifecycle.check_connection(session)
    endpoint = "/" + endpoint.lstrip("/")
    binary = isinstance(body, bytes)
    options: dict[str, Any] = {"data" if binary else "json": body, "headers": headers}
    has_adapter = False
    for name in ("post", "post_url"):
        send = getattr(session, name, None)
        if not callable(send):
            continue
        has_adapter = True
        positional = False
        try:
            contract = signature(send)
        except (TypeError, ValueError):
            contract = None
        if contract is not None:
            try:
                contract.bind(endpoint, **options)
            except TypeError:
                try:
                    contract.bind(endpoint, body, headers)
                except TypeError:
                    continue
                positional = True
        require_website_writes()
        try:
            if positional:
                return send(endpoint, body, headers)
            return send(endpoint, **options)
        except ValidationError:
            raise
        except Exception:
            require_website_writes()
            return None

    if has_adapter:
        return None
    url = _legacy_route(session, endpoint, headers)
    require_website_writes()
    try:
        return requests.post(
            url, **options, timeout=90 if binary else 30, allow_redirects=False
        )
    except requests.RequestException:
        return None


def _session_post_binary(
    session: Any, endpoint: str, data: bytes, headers: dict[str, str]
) -> Any:
    """Upload one memory without changing the caller's header mapping."""
    return _submit_once(session, endpoint, data, dict(headers))


def _extract_memory_ids_from_upload_response(resp: Any) -> Tuple[str, str]:
    """pull memory ids out of upload response headers."""
    mem_id = ""
    mem_ref_id = ""

    headers = _response_headers(resp)
    entity = headers.get("X-Entity-Id") or headers.get("X-entity-id")
    if not isinstance(entity, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entity):
        return "", ""
    mem_id = entity

    location = str(headers.get("Location") or headers.get("location") or "").strip()
    if location:
        match = re.search(r"/memory-references/([^/?#]+)", location)
        if match:
            mem_ref_id = match.group(1).strip()
        else:
            tail = re.search(r"/([^/?#]+)$", location)
            if tail:
                mem_ref_id = tail.group(1).strip()

    return mem_id, mem_ref_id


def _resolve_media_path(db: Any, media_obj: Any) -> Optional[str]:
    """Figure out the local file path for a Gramps media object."""
    path = ""

    for method_name in ("get_path", "get_file_path", "get_filename", "get_file_name"):
        method = getattr(media_obj, method_name, None)
        if not callable(method):
            continue

        try:
            path = str(method() or "").strip()
        except Exception:
            path = ""

        if path:
            break

    if not path:
        path = str(
            getattr(media_obj, "path", "") or getattr(media_obj, "filename", "") or ""
        ).strip()

    if not path:
        return None

    if "://" in path or path.startswith(("\\\\", "//")):
        return None

    path = os.path.expanduser(path)

    if os.path.isabs(path):
        return path

    return media_path_full(db, path)


def _memory_revision(file_path: str) -> tuple[int, ...] | None:
    """Bind upload consent to one local regular file without reading its contents."""
    path = Path(file_path)
    if (
        not path.is_absolute()
        or path.drive.startswith("\\\\")
        or (os.name == "nt" and ":" in path.name)
    ):
        return None
    try:
        metadata = path.lstat()
    except (OSError, ValueError):
        return None
    if (
        not stat.S_ISREG(metadata.st_mode)
        or getattr(metadata, "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not 0 < metadata.st_size <= MAX_MEMORY_BYTES
    ):
        return None
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _collect_memory_push_items(dbstate: Any, person: Any) -> List[Dict[str, Any]]:
    """build the list of media items that can be pushed as memories."""
    items: List[Dict[str, Any]] = []
    db = dbstate.db

    media_refs = list(person.get_media_list() or [])

    seen: set[str] = set()
    for media_ref in media_refs:
        if media_ref.get_privacy():
            continue
        handle = str(getattr(media_ref, "ref", "") or "").strip()
        if not handle:
            ref_getter = getattr(media_ref, "get_reference_handle", None)
            if callable(ref_getter):
                value = ref_getter()
                handle = str(value or "").strip()

        if not handle or handle in seen:
            continue
        seen.add(handle)

        media_obj = None
        for getter_name in ("get_media_from_handle", "get_media_object_from_handle"):
            getter = getattr(db, getter_name, None)
            if not callable(getter):
                continue
            media_obj = getter(handle)
            if media_obj:
                break

        if not media_obj or public_link_id(media_obj) != "":
            continue

        file_path = _resolve_media_path(db, media_obj)
        if not file_path or not (revision := _memory_revision(file_path)):
            continue

        description = ""
        for method_name in ("get_description", "get_desc"):
            method = getattr(media_obj, method_name, None)
            if not callable(method):
                continue

            try:
                description = str(method() or "").strip()
            except Exception:
                description = ""

            if description:
                break

        if not description:
            description = os.path.basename(file_path)

        mime = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
        artifact_type = "Photo" if mime.startswith("image/") else "Document"

        items.append(
            {
                "kind": "memory_create",
                "label": _("Memory: {t}").format(t=description),
                "fs_val": _("(missing)"),
                "gr_val": file_path,
                "media_handle": handle,
                "file_revision": revision,
                "file_path": file_path,
                "mime": mime,
                "artifact_type": artifact_type,
                "title": description,
                "description": description,
                "filename": os.path.basename(file_path),
            }
        )

    return items


def _upload_person_memory(
    session: Any,
    person_fsid: str,
    file_path: str,
    *,
    title: str,
    description: str,
    filename: str,
    person_name: str,
    artifact_type: str,
    file_revision: tuple[int, ...],
) -> Tuple[Optional[str], Optional[str], str]:
    """upload one local media file as a FamilySearch memory."""
    person_fsid = (person_fsid or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", person_fsid):
        return None, None, _("Review the linked FamilySearch person.")
    if not file_revision or file_revision != _memory_revision(file_path):
        return None, None, _("The selected file changed or is unavailable.")

    mime = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
    final_filename = filename or os.path.basename(file_path)

    params: Dict[str, str] = {}
    if title:
        params["title"] = title
    if description:
        params["description"] = description
    if person_name:
        params["personName"] = person_name
    if final_filename:
        params["filename"] = final_filename
    if artifact_type:
        params["type"] = artifact_type

    endpoint = f"/platform/tree/persons/{person_fsid}/memories"
    if params:
        endpoint = f"{endpoint}?{urllib.parse.urlencode(params)}"

    try:
        data = _local_snapshot(Path(file_path), MAX_MEMORY_BYTES)
    except ValidationError:
        return None, None, _("The selected file could not be read safely.")
    if file_revision != _memory_revision(file_path):
        return None, None, _("The selected file changed while being read.")

    headers = {
        "accept": "application/x-fs-v1+json",
        "content-type": mime,
        "content-disposition": f'attachment; filename="{urllib.parse.quote(final_filename, safe="")}"',
    }

    resp = _session_post_binary(session, endpoint, data, headers=headers)
    if resp is None:
        return None, None, _err_text(resp)

    status = _response_status(resp)
    if status not in (200, 201):
        return None, None, _err_text(resp)

    mem_id, mem_ref_id = _extract_memory_ids_from_upload_response(resp)
    if not mem_id:
        return (
            None,
            None,
            _("Check FamilySearch before retrying. No memory ID was confirmed."),
        )

    return mem_id, (mem_ref_id or None), ""


def _session_get_json(session: Any, endpoint: str) -> dict[str, Any] | None:
    """Use a single read route and honour denials and empty results."""
    endpoint = "/" + endpoint.lstrip("/")
    lifecycle.check_connection(session)
    headers = {"Accept": "application/x-gedcomx-v1+json"}
    try:
        for name in ("get_jsonurl", "get_json", "get_gedcomx", "get_url"):
            method = getattr(session, name, None)
            if callable(method):
                response = (
                    method(endpoint, headers=headers)
                    if name == "get_url"
                    else method(endpoint)
                )
                break
        else:
            url = _legacy_route(session, endpoint, headers)
            response = requests.get(
                url, headers=headers, timeout=30, allow_redirects=False
            )
        if isinstance(response, dict):
            return response
        if response is None or not 200 <= _response_status(response) < 300:
            return None
        payload = response.json()
        return payload if isinstance(payload, dict) else None
    except ValidationError:
        raise
    except Exception:
        return None


def _session_post_json(
    session: Any,
    endpoint: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> Any:
    """Upload GEDCOM X through one authorised transport."""
    final_headers = {
        "accept": "application/x-gedcomx-v1+json",
        "content-type": "application/x-gedcomx-v1+json",
    }
    if headers:
        final_headers.update(headers)
    return _submit_once(session, endpoint, payload, final_headers)


def _head_person(session: Any, fsid: str) -> Tuple[str, Any]:
    """Resolve merged people within the current session."""
    return resolved_head(session, fsid)


def _err_text(resp: Any) -> str:
    """Give actionable guidance without reflecting provider data into dialogs."""
    status = _response_status(resp)
    if status in (401, 403):
        return _("Check your sign-in and permission to change this record.")
    if status in (409, 412):
        return _("Review the latest FamilySearch record before trying again.")
    if status == 429:
        return _("FamilySearch is limiting requests. Wait before trying again.")
    if not status or status >= 500:
        return _("The outcome is uncertain. Check FamilySearch before sending again.")
    return _("FamilySearch did not confirm the change (HTTP %d).") % status


def _resolve_active_person(session: Any, fsid: str) -> Tuple[str, str]:
    """return the active person id plus a rough status."""
    original = (fsid or "").strip()
    if not original:
        return "", "missing"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", original):
        return original, "unknown"

    resolved, resp = _head_person(session, original)
    status = _response_status(resp)

    if status == 410:
        return original, "deleted"
    if status == 404:
        return original, "missing"
    if status in (200, 204):
        if resolved and resolved != original:
            return resolved, "merged"
        return resolved or original, "ok"
    if status == 301 and resolved and resolved != original:
        return resolved, "merged"

    data = _session_get_json(session, f"/platform/tree/persons/{original}")
    people = data.get("persons") if data else None
    if isinstance(people, list) and any(
        isinstance(person, dict) and person.get("id") == original for person in people
    ):
        return original, "ok"

    return resolved or original, "unknown"


def _extract_gramps_note_fsid(gr_note_obj: Any) -> str:
    """Read the linked FS note id from a tagged Gramps note."""
    text_obj = getattr(gr_note_obj, "text", None)
    if text_obj is None or not hasattr(text_obj, "get_tags"):
        return ""

    tags = text_obj.get_tags()
    if not tags:
        return ""

    for tag in tags:
        try:
            name = getattr(tag, "name", None)
            value = getattr(tag, "value", "") or ""
        except Exception:
            continue

        if (
            name == StyledTextTagType.LINK
            and isinstance(value, str)
            and value.startswith("_fsftid=")
        ):
            return value[8:].strip()

    return ""


def _gramps_note_title(gr_note_obj: Any) -> str:
    """Return display title for Gramps note."""
    note_type = getattr(gr_note_obj, "type", None)
    if note_type is not None and hasattr(note_type, "xml_str"):
        try:
            return _(note_type.xml_str())
        except Exception:
            pass

    value = getattr(gr_note_obj, "type", "Note")
    return str(value) if value is not None else _("Note")


def _normalize_note_text(text: str) -> str:
    cleaned = text or ""
    if cleaned.startswith("\ufeff"):
        cleaned = cleaned[1:]
    return cleaned.strip()


def _load_fs_person_notes(session: Any, fsid: str) -> list[Any] | None:
    """Keep an unavailable or ambiguous list distinct from an empty one."""
    data = _session_get_json(session, f"/platform/tree/persons/{fsid}/notes")
    if not data:
        return None
    if "persons" in data:
        people = data["persons"]
        if not isinstance(people, list):
            return None
        matches = [
            person
            for person in people
            if isinstance(person, dict) and person.get("id") == fsid
        ]
        if len(matches) != 1:
            return None
        notes = matches[0].get("notes", [])
    else:
        notes = data.get("notes")
    if not isinstance(notes, list):
        return None
    result: list[Any] = []
    seen: set[str] = set()
    for entry in notes:
        if not isinstance(entry, dict):
            return None
        identifier = entry.get("id")
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in seen
            or any(
                not isinstance(entry.get(key, ""), str) for key in ("subject", "text")
            )
        ):
            return None
        seen.add(identifier)
        note = deserialize.Note()
        note.id = identifier
        note.subject = entry.get("subject", "")
        note.text = entry.get("text", "")
        result.append(note)
    return result


def _build_person_payload(
    fsid: str, chosen: List[Dict[str, Any]], change_message: str
) -> Dict[str, Any]:
    """Build the person update payload from the chosen sync items."""
    message = (change_message or "").strip() or _("Updated from Gramps")

    person_obj: Dict[str, Any] = {"id": fsid}
    names: List[Dict[str, Any]] = []
    facts: List[Dict[str, Any]] = []

    for item in chosen:
        kind = item.get("kind")

        if kind in ("primary_name", "name"):
            full = str(item.get("gr_val") or "").strip()
            given = str(item.get("gr_given") or "").strip()
            surname = str(item.get("gr_surname") or "").strip()

            if not full and not (given or surname):
                continue

            name_form: Dict[str, Any] = {
                "fullText": full or f"{given} {surname}".strip()
            }

            parts: List[Dict[str, str]] = []
            if given:
                parts.append({"type": "http://gedcomx.org/Given", "value": given})
            if surname:
                parts.append({"type": "http://gedcomx.org/Surname", "value": surname})
            if parts:
                name_form["parts"] = parts

            name_obj: Dict[str, Any] = {
                "preferred": kind == "primary_name",
                "nameForms": [name_form],
                "attribution": {"changeMessage": message},
            }

            name_id = str(item.get("fs_id") or "").strip()
            if name_id:
                name_obj["id"] = name_id

            names.append(name_obj)
            continue

        # fact updates can carry date, place, or both
        if kind == "fact":
            fact_id = str(item.get("fs_id") or "").strip()
            fact_type = ""

            if fact_id:
                fs_person = deserialize.Person.index.get(fsid)
                if fs_person and getattr(fs_person, "facts", None):
                    for fact_obj in fs_person.facts:
                        if getattr(fact_obj, "id", None) == fact_id and getattr(
                            fact_obj, "type", None
                        ):
                            fact_type = str(fact_obj.type)
                            break

            if not fact_type:
                fact_type = str(item.get("fact_type") or "").strip()

            if not fact_type:
                continue

            fact: Dict[str, Any] = {
                "type": fact_type,
                "attribution": {"changeMessage": message},
            }

            if fact_id:
                fact["id"] = fact_id

            gr_date = str(item.get("gr_date") or "").strip()
            gr_place = str(item.get("gr_place") or "").strip()
            description = str(item.get("gr_description") or "").strip()

            if gr_date:
                fact["date"] = {"formal": gr_date, "original": gr_date}
            if gr_place:
                fact["place"] = {"original": gr_place}

            if description:
                fact["value"] = description
            if not any(key in fact for key in ("date", "place", "value")):
                continue

            facts.append(fact)

    if names:
        person_obj["names"] = names
    if facts:
        person_obj["facts"] = facts

    return {"persons": [person_obj]}


def _build_notes_payload(
    fsid: str, chosen: List[Dict[str, Any]], change_message: str
) -> Optional[Dict[str, Any]]:
    """build the notes payload for note creates/updates"""
    message = (change_message or "").strip() or _("Updated from Gramps")
    notes: List[Dict[str, Any]] = []

    for item in chosen:
        if item.get("kind") not in ("note_create", "note_update"):
            continue

        subject = str(item.get("gr_subject") or "").strip()
        text = str(item.get("gr_text") or "").strip()

        note: Dict[str, Any] = {
            "subject": subject,
            "text": text,
            "attribution": {"changeMessage": message},
        }

        fs_note_id = str(item.get("fs_id") or "").strip()
        if item.get("kind") == "note_update" and fs_note_id:
            note["id"] = fs_note_id

        notes.append(note)

    if not notes:
        return None

    return {"persons": [{"id": fsid, "notes": notes}]}


def _build_source_description_payload(
    title: str, citation_text: str, about: str, change_message: str
) -> Dict[str, Any]:
    message = (change_message or "").strip() or _("Updated from Gramps")

    sd: Dict[str, Any] = {
        "titles": [{"value": title}],
        "citations": [{"value": citation_text}],
        "attribution": {"changeMessage": message},
    }

    if about:
        sd["about"] = about

    return {"sourceDescriptions": [sd]}


def _created_id(resp: Any, session: Any, prefix: str, *collections: str) -> str:
    """Accept exactly one identity from matching header, resource and body claims."""
    headers = _response_headers(resp)
    identifiers: list[Any] = []
    for key, value in headers.items():
        if key.lower() == "x-entity-id":
            identifiers.append(value)
        elif key.lower() == "location":
            if (
                not isinstance(value, str)
                or value != value.strip()
                or any(ord(char) < 32 for char in value)
            ):
                return ""
            try:
                location = urllib.parse.urlsplit(value)
                if location.netloc or location.scheme:
                    if not location.netloc or not location.scheme:
                        return ""
                    base = endpoint_identity(_api_base(session))
                    absolute = endpoint_identity(value)
                    if not absolute.startswith(base + prefix):
                        return ""
                    path = absolute[len(base) :]
                else:
                    path = location.path
            except (ValueError, ValidationError):
                return ""
            if location.query or location.fragment or not path.startswith(prefix):
                return ""
            identifiers.append(path[len(prefix) :].removesuffix("/"))
    try:
        data = resp.json() if hasattr(resp, "json") else None
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        for key in collections:
            if key not in data:
                continue
            entries = data[key]
            if (
                not isinstance(entries, list)
                or len(entries) != 1
                or not isinstance(entries[0], dict)
            ):
                return ""
            identifiers.append(entries[0].get("id"))
    if not identifiers or not all(
        isinstance(identifier, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
        for identifier in identifiers
    ):
        return ""
    return str(identifiers[0]) if len(set(identifiers)) == 1 else ""


def _create_source_description(
    session: Any, title: str, citation_text: str, about: str, change_message: str
) -> Optional[str]:
    """create a source description and return its id if we can find it"""
    resp = _session_post_json(
        session,
        "/platform/sources/descriptions",
        _build_source_description_payload(title, citation_text, about, change_message),
    )
    if resp is None or _response_status(resp) not in (200, 201):
        return None

    return (
        _created_id(
            resp,
            session,
            "/platform/sources/descriptions/",
            "sourceDescriptions",
            "sourceDescription",
        )
        or None
    )


def _api_base(session: Any) -> str:
    base = (
        getattr(session, "api_url", "")
        or getattr(session, "API_URL", "")
        or "https://api.familysearch.org"
    )
    return str(base).rstrip("/")


def _build_source_ref(
    session: Any, sdid: str, tags: List[str], change_message: str
) -> Dict[str, Any]:
    """Build one person source ref pointed at a source description id."""
    desc_url = f"{_api_base(session)}/platform/sources/descriptions/{sdid}"
    out: Dict[str, Any] = {
        "description": desc_url,
        "tags": [{"resource": tag} for tag in tags if tag],
        "attribution": {
            "changeMessage": (change_message or "").strip() or _("Updated from Gramps")
        },
    }

    if not out["tags"]:
        out.pop("tags", None)

    return out


def basic_export_id(person: Person) -> str | None:
    """Return an empty ID only for an eligible person with no provider link."""
    if person.primary_name.get_privacy():
        return None
    return public_link_id(person)


def public_link_id(person: Person | Citation | Media) -> str | None:
    """Distinguish an absent link from a protected, legacy or conflicting link."""
    if person.get_privacy():
        return None
    links = [
        attribute
        for attribute in person.get_attribute_list()
        if str(attribute.get_type()) in (FS_ATTR_CANON, FS_ATTR_OLD, FS_ATTR_HUMAN)
    ]
    if len(links) > 1 or any(attribute.get_privacy() for attribute in links):
        return None
    identifier = fs_utilities.get_fsftid(person).strip()
    if links and not identifier:
        return None
    if identifier and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier):
        return None
    return identifier


def _gramps_name_parts(gr_person: Person) -> Tuple[str, str]:
    """Return the primary given/surname pair from a Gramps person."""
    name = gr_person.primary_name
    if name is None:
        return "", ""

    given = (getattr(name, "first_name", "") or "").strip()

    try:
        surname = (name.get_surname() or "").strip()
    except Exception:
        surname = (getattr(name, "surname", "") or "").strip()

    return given, surname


def _gender_uri(gr_person: Person) -> str:
    """Map Gramps gender to a GEDCOM X gender URI."""
    gender = gr_person.get_gender()
    if gender == Person.MALE:
        return "http://gedcomx.org/Male"
    if gender == Person.FEMALE:
        return "http://gedcomx.org/Female"
    return "http://gedcomx.org/Unknown"


def _event_to_fact(db: Any, event: Any, fact_type_uri: str) -> Optional[Dict[str, Any]]:
    """Turn a Gramps event into a simple GEDCOM X fact payload."""
    if event is None:
        return None

    try:
        date_formal = fs_utilities.gramps_date_to_formal(event.date) or ""
    except Exception:
        date_formal = ""

    place_text = ""
    if getattr(event, "place", None):
        try:
            public = PrivateProxyDb(db)
            place = public.get_place_from_handle(event.place)
            if place is not None:
                place_text = (place_displayer.display(public, place) or "").strip()
        except Exception:
            place_text = ""

    if not date_formal and not place_text:
        return None

    fact: Dict[str, Any] = {"type": fact_type_uri}
    if date_formal:
        fact["date"] = {"formal": date_formal, "original": date_formal}
    if place_text:
        fact["place"] = {"original": place_text}
    return fact


def _birth_death_facts(db: Any, gr_person: Person) -> List[Dict[str, Any]]:
    """Collect birth/death facts we can safely send to FS."""
    facts: List[Dict[str, Any]] = []

    for reference, expected, uri in (
        (gr_person.get_birth_ref(), EventType.BIRTH, "http://gedcomx.org/Birth"),
        (gr_person.get_death_ref(), EventType.DEATH, "http://gedcomx.org/Death"),
    ):
        if not reference or reference.get_privacy() or not reference.ref:
            continue
        event = db.get_event_from_handle(reference.ref)
        if not event or event.get_privacy() or event.get_type() != expected:
            continue
        fact = _event_to_fact(db, event, uri)
        if fact:
            facts.append(fact)

    return facts


def _extract_created_person_id(resp: Any, session: Any = None) -> str:
    """Confirm the created person belongs to the selected deployment."""
    return _created_id(resp, session, "/platform/tree/persons/", "persons")


def _fs_create_person_basic(
    session: Any, db: Any, gr_person: Person, change_message: str
) -> Optional[str]:
    """create a basic FS person from Gramps name/gender/facts data."""
    if basic_export_id(gr_person) is None:
        return None
    given, surname = _gramps_name_parts(gr_person)
    full = f"{given} {surname}".strip() if (given or surname) else ""

    if not full:
        return None

    message = (change_message or "").strip() or _("Created from Gramps")

    parts: List[Dict[str, str]] = []
    if given:
        parts.append({"type": "http://gedcomx.org/Given", "value": given})
    if surname:
        parts.append({"type": "http://gedcomx.org/Surname", "value": surname})

    name_form: Dict[str, Any] = {"fullText": full}
    if parts:
        name_form["parts"] = parts

    person_payload: Dict[str, Any] = {
        "names": [
            {
                "preferred": True,
                "nameForms": [name_form],
                "attribution": {"changeMessage": message},
            }
        ],
        "gender": {
            "type": _gender_uri(gr_person),
            "attribution": {"changeMessage": message},
        },
        "attribution": {"changeMessage": message},
    }

    facts = _birth_death_facts(db, gr_person)
    if facts:
        person_payload["facts"] = facts

    payload = {"persons": [person_payload]}

    resp = _session_post_json(session, "/platform/tree/persons", payload)
    if resp is None or _response_status(resp) not in (200, 201):
        return None

    fsid = _extract_created_person_id(resp, session)
    return fsid.strip() or None


def _ok_or_duplicate(resp: Any) -> bool:
    """Accept only success or an explicit duplicate relationship response."""
    if resp is None:
        return False

    status = _response_status(resp)
    if status in (200, 201, 204):
        return True

    if status in (400, 409):
        try:
            error = resp.json()["errors"][0]
            message = str(error.get("message") or "").lower()
            return (
                "relationship already exists" in message
                or "duplicate relationship" in message
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return False

    return False


def _post_couple_relationship(
    session: Any, fsid1: str, fsid2: str, change_message: str
) -> Tuple[bool, str]:
    """Create the couple relationship between two linked FS people."""
    fsid1 = (fsid1 or "").strip()
    fsid2 = (fsid2 or "").strip()
    if not fsid1 or not fsid2 or fsid1 == fsid2:
        return False, _("Check the two partner links before sending this relationship.")

    message = (change_message or "").strip() or _("Created from Gramps")
    base = _api_base(session)

    rel = {
        "type": "http://gedcomx.org/Couple",
        "person1": {
            "resource": f"{base}/platform/tree/persons/{fsid1}",
            "resourceId": fsid1,
        },
        "person2": {
            "resource": f"{base}/platform/tree/persons/{fsid2}",
            "resourceId": fsid2,
        },
        "attribution": {"changeMessage": message},
    }

    payload = {"relationships": [rel]}
    headers = {
        "accept": "application/x-fs-v1+json",
        "content-type": "application/x-fs-v1+json",
    }

    return _post_relationship(session, payload, headers)


def _family_children(family: Family) -> dict[PersonHandle, ChildRef | None]:
    """Index each public child once, marking duplicate or private links ineligible."""
    children: dict[PersonHandle, ChildRef | None] = {}
    for reference in family.get_child_ref_list():
        handle = reference.ref
        if handle:
            children[handle] = (
                None if handle in children or reference.get_privacy() else reference
            )
    return children


def _post_family_child(
    session: Any,
    family: Family,
    child_handle: PersonHandle,
    identifiers: dict[PersonHandle, str],
    change_message: str,
    *,
    children: dict[PersonHandle, ChildRef | None] | None = None,
) -> tuple[bool, str]:
    """Bind each reviewed parent to the matching side of the child's native link."""
    if children is None:
        children = _family_children(family)
    reference = children.get(child_handle)
    if (
        family.get_privacy()
        or not reference
        or reference.ref != child_handle
        or reference.get_privacy()
    ):
        return False, _("The child link is private, missing or ambiguous.")
    father, mother = family.get_father_handle(), family.get_mother_handle()
    return _post_child_and_parents(
        session,
        identifiers.get(child_handle, ""),
        identifiers.get(father, "") if father else "",
        identifiers.get(mother, "") if mother else "",
        change_message,
        parentage=(
            int(reference.get_father_relation()),
            int(reference.get_mother_relation()),
        ),
    )


def _post_child_and_parents(
    session: Any,
    child_fsid: str,
    parent1_fsid: str,
    parent2_fsid: str,
    change_message: str,
    *,
    parentage: tuple[int, int] = (ChildRefType.UNKNOWN, ChildRefType.UNKNOWN),
) -> Tuple[bool, str]:
    """Create the child-and-parents relationship and post it."""
    child_fsid = (child_fsid or "").strip()
    parent1_fsid = (parent1_fsid or "").strip()
    parent2_fsid = (parent2_fsid or "").strip()

    if not child_fsid:
        return False, _("Check the child's FamilySearch link.")

    message = (change_message or "").strip() or _("Created from Gramps")
    base = _api_base(session)

    capr: Dict[str, Any] = {
        "child": {
            "resource": f"{base}/platform/tree/persons/{child_fsid}",
            "resourceId": child_fsid,
        },
        "attribution": {"changeMessage": message},
    }

    seen = {child_fsid}
    for number, identifier in enumerate((parent1_fsid, parent2_fsid), 1):
        relation = parentage[number - 1]
        if not identifier or relation == ChildRefType.NONE:
            continue
        if identifier in seen:
            return False, _("A person cannot occupy two roles in this relationship.")
        seen.add(identifier)
        key = f"parent{number}"
        capr[key] = {
            "resource": f"{base}/platform/tree/persons/{identifier}",
            "resourceId": identifier,
        }
        if relation == ChildRefType.UNKNOWN:
            continue
        uri = GRAMPS_TO_GEDCOMX_PARENTAGE.get(relation)
        if uri is None:
            return False, _(
                "This parent relationship type needs individual review on FamilySearch."
            )
        capr[key + "Facts"] = [{"type": uri, "attribution": {"changeMessage": message}}]
    if len(seen) == 1:
        return False, _("No eligible parent link was selected.")

    payload: Dict[str, Any] = {"childAndParentsRelationships": [capr]}
    headers: Dict[str, str] = {
        "accept": "application/x-fs-v1+json",
        "content-type": "application/x-fs-v1+json",
    }

    return _post_relationship(session, payload, headers)


def _post_relationship(
    session: Any, payload: dict[str, Any], headers: dict[str, str]
) -> tuple[bool, str]:
    """Do not replay a relationship after a timeout or ambiguous server response."""
    response = _session_post_json(
        session, "/platform/tree/relationships", payload, headers=headers
    )
    if _ok_or_duplicate(response):
        return True, ""
    return False, _err_text(response)


def _family_other_parent_handle(
    family: Family, me_handle: PersonHandle
) -> PersonHandle | None:
    """Given one family member handle, return the other parent."""
    father = family.get_father_handle()
    mother = family.get_mother_handle()

    if father == me_handle:
        return mother
    if mother == me_handle:
        return father
    return None


def _collect_relatives(
    db: Any, me: Person
) -> tuple[
    list[PersonHandle], list[PersonHandle], list[PersonHandle], list[FamilyHandle]
]:
    """Collect only public family roles in stable display order."""
    parent_handles: list[PersonHandle] = []
    spouse_handles: dict[PersonHandle, None] = {}
    child_handles: dict[PersonHandle, None] = {}
    family_handles: list[FamilyHandle] = []

    parents_family_handle = me.get_main_parents_family_handle()
    if parents_family_handle:
        family = db.get_family_from_handle(parents_family_handle)
        if family and not family.get_privacy():
            references = [
                item for item in family.get_child_ref_list() if item.ref == me.handle
            ]
            if len(references) == 1 and not references[0].get_privacy():
                for handle, relation in (
                    (family.get_father_handle(), references[0].get_father_relation()),
                    (family.get_mother_handle(), references[0].get_mother_relation()),
                ):
                    if handle and relation != ChildRefType.NONE:
                        parent_handles.append(handle)

    for family_handle in dict.fromkeys(me.get_family_handle_list()):
        family = db.get_family_from_handle(family_handle)
        if (
            not family
            or family.get_privacy()
            or me.handle not in (family.get_father_handle(), family.get_mother_handle())
        ):
            continue
        family_handles.append(family_handle)

        spouse_handle = _family_other_parent_handle(family, me.handle)
        if spouse_handle:
            spouse_handles[spouse_handle] = None

        for child_ref in family.get_child_ref_list():
            relation = (
                child_ref.get_father_relation()
                if me.handle == family.get_father_handle()
                else child_ref.get_mother_relation()
            )
            if (
                child_ref.ref
                and not child_ref.get_privacy()
                and relation != ChildRefType.NONE
            ):
                child_handles[child_ref.ref] = None

    return parent_handles, list(spouse_handles), list(child_handles), family_handles
