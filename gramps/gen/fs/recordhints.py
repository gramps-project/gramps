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
"""Read pending FamilySearch leads without downloading restricted records."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from http.client import HTTPException
import math
import os
import re
import ssl
from threading import Event
from time import monotonic
from typing import Any, ClassVar, TypeVar
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, Request, build_opener

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.base import DbReadBase
from gramps.gen.errors import ValidationError
from gramps.gen.fs.credentials import endpoint_identity
from gramps.gen.fs.hints import require_review_open
from gramps.gen.fs.policy import require_tree_connection
from gramps.gen.fs.session import AccountIdentity, Session
from gramps.gen.fs.utils import get_fsftid
from gramps.gen.types import PersonHandle
from gramps.gen.utils.hints import HintFact, HintRecord
from gramps.gen.utils.recordsearch import _NoRedirects, _read, _text

_ = glocale.translation.gettext
_INVALID = _(
    "FamilySearch returned unexpected hint metadata. Check the linked profile."
)
_STALE = _("The FamilySearch account, tree or link changed. Reopen the review.")
_ID = re.compile(r"[A-Z0-9]{2,12}-[A-Z0-9]{2,12}")
_TREE = re.compile(r"GLOBAL|[A-Z0-9]{2,12}-[A-Z0-9]{2,12}")
_ARK = re.compile(
    r"https://(?:www\.|beta\.)?familysearch\.org/ark:/61903/1:1:([A-Z0-9]+-[A-Z0-9]+)"
)
_API = {
    "beta": "https://apibeta.familysearch.org/",
    "prod": "https://api.familysearch.org/",
}
_WEB = {"beta": "https://beta.familysearch.org", "prod": "https://www.familysearch.org"}
_PROFILE_ARK = re.compile(
    r"https://(?:www\.|beta\.)?familysearch\.org/ark:/61903/4:1:([A-Z0-9]{2,12}-[A-Z0-9]{2,12})"
)
_Request = TypeVar("_Request", bound="_MatchRequest")
_Lead = TypeVar("_Lead")


def _environment(tree_matches: bool) -> str:
    """Never infer permission to search the tree from record hint approval."""
    key = "GRAMPS_FS_TREE_MATCHES" if tree_matches else "GRAMPS_FS_RECORD_HINTS"
    return os.environ.get(key, "")


def hints_enabled(session: Session | None, *, tree_matches: bool = False) -> bool:
    """Allow deployment opt-in only in the configured application environment."""
    environment = _environment(tree_matches)
    return bool(
        session
        and environment in _API
        and session.api_url == _API[environment]
        and session.web_url.rstrip("/") == _WEB[environment]
        and config.get("familysearch.enable")
    )


def require_hint_scope(
    database: DbReadBase,
    handle: PersonHandle,
    pid: str,
    session: Session,
    epoch: int,
    *,
    tree_matches: bool = False,
) -> None:
    """Revalidate local access, account, connection and linked identity on GTK."""
    if not hints_enabled(session, tree_matches=tree_matches):
        raise ValidationError(
            _(
                "This FamilySearch lookup requires an approved application configuration."
            )
        )
    if (
        not database.is_open()
        or not handle
        or not _ID.fullmatch(pid)
        or not session.authentication_current(epoch)
        or not session.logged
        or not session.connected
        or not isinstance(session.account_identity, AccountIdentity)
    ):
        raise ValidationError(_STALE)
    person = database.get_person_from_handle(handle)
    if not person or get_fsftid(person) != pid:
        raise ValidationError(_STALE)
    require_tree_connection(session, database)
    require_review_open(database, session, pid, handle)


# -------------------------------------------------------------------------
# HistoricalHint
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class HistoricalHint:
    """Keep only transient provider ranking and a contextual review link."""

    collection: str
    score: float | None
    confidence: int | None
    review_url: str


def _check_person(data: dict[str, Any], pid: str, environment: str) -> None:
    """Reject an envelope or result for a different person."""
    if not isinstance(data.get("links", {}), dict):
        raise ValueError
    if "person" not in data.get("links", {}):
        return
    link = urlsplit(_text(data["links"]["person"]["href"]))
    if (
        link.scheme != "https"
        or link.netloc != urlsplit(_API[environment]).netloc
        or link.path != "/platform/tree/persons/" + pid
        or link.query not in ("", "flag=fsh")
        or link.fragment
    ):
        raise ValueError


def _review_link(
    entry: dict[str, Any],
    data: dict[str, Any],
    environment: str,
    tree: str,
    pid: str,
    rid: str,
) -> str:
    """Preserve validated provider links, otherwise use the contextual linking service."""
    base = _WEB[environment]
    context = f"{base}/tree-page-links/trees/{tree}/persons/{pid}/records/{rid}"
    for item in (entry, data):
        links = item.get("links", {})
        for relation in ("source-linker", "record-hints"):
            if relation in links:
                href = _text(links[relation]["href"], 2048)
                if re.fullmatch(
                    re.escape(context)
                    + r"\?view=(?:sourceLinker|recordDetails)(?:&cid=partner-[A-Za-z0-9_-]+)?",
                    href,
                ):
                    return href
    return context + "?view=sourceLinker"


def pending_hints(
    data: Any, environment: str, tree: str, pid: str
) -> tuple[HistoricalHint, ...]:
    """Use only pending record matches and provider-scoped review links."""
    try:
        if (
            not _TREE.fullmatch(tree)
            or not _ID.fullmatch(pid)
            or environment not in _WEB
        ):
            raise ValueError
        if (
            not isinstance(data, dict)
            or not isinstance(data["entries"], list)
            or len(data["entries"]) > 20
        ):
            raise ValueError
        _check_person(data, pid, environment)
        hints: dict[str, HistoricalHint] = {}
        for entry in data["entries"]:
            if not isinstance(entry, dict):
                raise ValueError
            _check_person(entry, pid, environment)
            info = entry["matchInfo"]
            if not isinstance(info, list) or len(info) != 1:
                raise ValueError
            match = info[0]
            if (
                match["collection"]
                != "https://familysearch.org/platform/collections/records"
            ):
                raise ValueError
            if match["status"] in (
                "http://familysearch.org/v1/Accepted",
                "http://familysearch.org/v1/Rejected",
            ):
                continue
            if match["status"] != "http://familysearch.org/v1/Pending":
                raise ValueError
            ark = _ARK.fullmatch(_text(entry["id"]))
            title = _text(entry["title"])
            score, confidence = entry.get("score"), entry.get("confidence")
            if (
                not ark
                or not title
                or (
                    score is not None
                    and (type(score) not in (int, float) or not math.isfinite(score))
                )
                or (
                    confidence is not None
                    and (type(confidence) is not int or not 1 <= confidence <= 5)
                )
            ):
                raise ValueError
            url = _review_link(entry, data, environment, tree, pid, ark[1])
            hints[ark[1]] = HistoricalHint(title, score, confidence, url)
        return tuple(hints.values())
    except (TypeError, KeyError, ValueError, OverflowError):
        raise ValidationError(_INVALID) from None


@dataclass(frozen=True, repr=False)
class TreeMatch:
    """A transient deceased principal, not a record or an identity decision."""

    record: HintRecord
    confidence: int | None


def _candidate_name(principal: dict[str, Any], display: dict[str, Any]) -> str:
    """Prefer an explicit name form to a provider-generated display string."""
    names = principal.get("names", [])
    if not isinstance(names, list):
        raise ValueError
    if not names:
        return _text(display.get("name"))
    for item in names:
        if not isinstance(item, dict) or not isinstance(item.get("nameForms"), list):
            raise ValueError
        if item.get("private", False) is not False:
            continue
        for form in item["nameForms"]:
            if not isinstance(form, dict):
                raise ValueError
            if text := _text(form.get("fullText")):
                return text
    return ""


def _principal(entry: dict[str, Any], identifier: str) -> TreeMatch | None:
    """Do not display relatives, private people or profiles without death evidence."""
    people = entry["content"]["gedcomx"]["persons"]
    if not isinstance(people, list) or not all(
        isinstance(person, dict) for person in people
    ):
        raise ValueError
    (principal,) = (person for person in people if person.get("id") == identifier)
    if principal.get("principal", True) is not True or any(
        person is not principal and person.get("principal") is True for person in people
    ):
        raise ValueError
    if any(
        principal.get(flag, False) is not False
        for flag in ("private", "restricted", "living")
    ):
        return None
    identifiers = principal.get("identifiers", {})
    if not isinstance(identifiers, dict):
        raise ValueError
    persistent = identifiers.get("http://gedcomx.org/Persistent", [])
    if not isinstance(persistent, list) or any(
        not (ark := _PROFILE_ARK.fullmatch(_text(value))) or ark[1] != identifier
        for value in persistent
    ):
        raise ValueError
    display = principal["display"]
    if not isinstance(display, dict):
        raise ValueError
    details = {
        key: _text(display.get(key))
        for key in ("birthDate", "birthPlace", "deathDate", "deathPlace")
    }
    events = principal.get("facts", [])
    if not isinstance(events, list):
        raise ValueError
    for event in events:
        if not isinstance(event, dict):
            raise ValueError
        kind = {
            "http://gedcomx.org/Birth": "birth",
            "http://gedcomx.org/Death": "death",
        }.get(_text(event.get("type")))
        if kind and event.get("private", False) is not False:
            return None
        if kind:
            for field in ("date", "place"):
                key = kind + field.title()
                value = event.get(field, {})
                if isinstance(value, dict) and not details[key]:
                    details[key] = _text(value.get("original"))
    death = details["deathDate"]
    years = re.findall(r"(?<!\d)[1-9]\d{3}(?!\d)", death)
    if (death or principal.get("living") is not False) and (
        len(years) != 1 or int(years[0]) >= date.today().year
    ):
        return None
    confidence = entry.get("confidence")
    name = _candidate_name(principal, display)
    if not name:
        return None
    if confidence is not None and (
        type(confidence) is not int or not 1 <= confidence <= 5
    ):
        raise ValueError
    facts = tuple(
        HintFact(claim, value)
        for field, claim in (
            ("birthDate", "birth:date"),
            ("birthPlace", "birth:place"),
            ("deathDate", "death:date"),
            ("deathPlace", "death:place"),
        )
        if (value := details[field])
    )
    return TreeMatch(
        HintRecord("FamilySearch", identifier, names=(name,), facts=facts), confidence
    )


def possible_duplicates(
    data: Any, environment: str, tree: str, pid: str
) -> tuple[TreeMatch, ...]:
    """Read tree suggestions without inferring a decision from omitted status."""
    try:
        if (
            not _TREE.fullmatch(tree)
            or not _ID.fullmatch(pid)
            or environment not in _WEB
            or not isinstance(data, dict)
            or not isinstance(data["entries"], list)
            or len(data["entries"]) > 20
        ):
            raise ValueError
        _check_person(data, pid, environment)
        seen = {pid}
        candidates = []
        for entry in data["entries"]:
            if not isinstance(entry, dict):
                raise ValueError
            identifier = _text(entry["id"])
            if not _ID.fullmatch(identifier) or identifier in seen:
                raise ValueError
            seen.add(identifier)
            _check_person(entry, identifier, environment)
            if "matchInfo" in entry:
                info = entry["matchInfo"]
                if (
                    not isinstance(info, list)
                    or len(info) != 1
                    or not isinstance(info[0], dict)
                ):
                    raise ValueError
                match = info[0]
                if (
                    match["collection"]
                    != "https://familysearch.org/platform/collections/tree"
                ):
                    raise ValueError
                if match.get("status") in (
                    "http://familysearch.org/v1/Accepted",
                    "http://familysearch.org/v1/Rejected",
                ):
                    continue
                if (
                    "status" in match
                    and match["status"] != "http://familysearch.org/v1/Pending"
                ):
                    raise ValueError
            elif "person" not in entry.get("links", {}):
                raise ValueError
            candidate = _principal(entry, identifier)
            if candidate is not None:
                candidates.append(candidate)
        return tuple(candidates)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValidationError(
            _(
                "FamilySearch returned unexpected tree match data. Check the linked profile."
            )
        ) from None


@dataclass(frozen=True, repr=False)
class _MatchRequest:
    """One detached read, without access to GTK, the database or future logins."""

    environment: str
    root: str
    pid: str
    headers: dict[str, str]
    cafile: str | None
    tree_matches: ClassVar[bool] = False

    @classmethod
    def prepare(
        cls: type[_Request],
        database: DbReadBase,
        handle: PersonHandle,
        pid: str,
        session: Session,
        epoch: int,
    ) -> _Request:
        """Capture a scoped request using the configured direct or middleware route."""
        environment = _environment(cls.tree_matches)
        require_hint_scope(
            database, handle, pid, session, epoch, tree_matches=cls.tree_matches
        )
        if environment != _environment(cls.tree_matches):
            raise ValidationError(_STALE)
        root = _API[environment]
        if session._using_foundation_middleware():
            base = endpoint_identity(session.foundation_base_url)
            if (
                not base
                or not base.startswith("https://")
                or not session.foundation_session_token
            ):
                raise ValidationError(
                    _("A secure, authenticated middleware connection is required.")
                )
            root = base.rstrip("/") + "/v1/fs/proxy/"
        elif not session.app_key:
            raise ValidationError(_("An approved application key is required."))
        if not session.verify:
            raise ValidationError(_("FamilySearch requires certificate verification."))
        options: dict[str, Any] = {"headers": {"accept": "application/x-fs-v1+json"}}
        session._ensure_api_headers(options)
        if not options["headers"].get("authorization"):
            raise ValidationError(_STALE)
        return cls(
            environment,
            root,
            pid,
            options["headers"],
            session.verify if isinstance(session.verify, str) else None,
        )

    def _fetch(
        self,
        cancelled: Event,
        project: Callable[[Any, str, str, str], tuple[_Lead, ...]],
    ) -> tuple[_Lead, ...]:
        """Bound a single review and reject changes in remote tree context."""
        deadline = monotonic() + 25

        def read(path: str, matches: bool = False) -> Any:
            """Send credentials only on the original request, never a redirect."""
            if cancelled.is_set() or monotonic() > deadline:
                raise ValidationError(_("FamilySearch hint lookup stopped."))
            request = Request(self.root + path, headers={"Accept-Encoding": "identity"})
            for key, value in self.headers.items():
                request.add_unredirected_header(key, value)
            if matches:
                request.add_unredirected_header(
                    "Accept", "application/x-gedcomx-atom+json"
                )
            with opener.open(request, timeout=8) as response:
                if matches and response.status == 204:
                    return {"entries": []}
                if response.status in (401, 403):
                    raise ValidationError(
                        _(
                            "FamilySearch access was refused. Check sign-in and application approval."
                        )
                    )
                if response.status in (301, 404, 410):
                    raise ValidationError(
                        _("Check the linked FamilySearch profile. No link was changed.")
                    )
                return _read(response, cancelled, deadline)

        def current_tree() -> str:
            """Accept exactly one current user tree identifier."""
            trees = read("platform/trees/current")["trees"]
            if not isinstance(trees, list) or len(trees) != 1:
                raise ValueError
            identifier = _text(trees[0]["id"])
            if not _TREE.fullmatch(identifier):
                raise ValueError
            return identifier

        try:
            context = ssl.create_default_context(cafile=self.cafile)
            opener = build_opener(_NoRedirects(), HTTPSHandler(context=context))
            tree = current_tree()
            query = (
                "collection=tree&status=pending"
                if self.tree_matches
                else "collection=records"
            )
            result = read(
                f"platform/tree/persons/{self.pid}/matches?{query}&count=20",
                True,
            )
            hints = project(result, self.environment, tree, self.pid)
            if hints and current_tree() != tree:
                raise ValidationError(_STALE)
            return hints
        except (OSError, HTTPException):
            raise ValidationError(
                _("Could not reach FamilySearch securely. Try again later.")
            ) from None
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ValidationError(_INVALID) from None


class HistoricalHintRequest(_MatchRequest):
    """Read historical record metadata under the record hint permission."""

    def fetch(self, cancelled: Event) -> tuple[HistoricalHint, ...]:
        """Return provider-scoped record review links."""
        return self._fetch(cancelled, pending_hints)


class TreeMatchRequest(_MatchRequest):
    """Compare potential duplicate profiles under a separate permission."""

    tree_matches = True

    def fetch(self, cancelled: Event) -> tuple[TreeMatch, ...]:
        """Return only displayable deceased tree principals."""
        return self._fetch(cancelled, possible_duplicates)
