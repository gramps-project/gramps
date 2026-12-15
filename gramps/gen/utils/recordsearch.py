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
"""Read catalogue replies and local index files without access to a tree or browser."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
import csv
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from hashlib import sha256
from http.client import HTTPException, HTTPResponse
from io import StringIO
import json
from math import ceil
import os
from pathlib import Path
import re
import stat
from sys import platform
from threading import Event, Lock
from time import monotonic
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import HTTPErrorProcessor, Request, build_opener

try:
    from lxml import etree
except ImportError:
    etree = None

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError
from gramps.gen.utils.hints import (
    GEDCOM_PROVIDERS,
    HintFact,
    HintRecord,
    HintSettings,
    HintSource,
    family_role,
    fingerprint,
    normal,
)

_ = glocale.translation.gettext
PAGE_SIZE = 10
MAX_RESPONSE = 1024 * 1024
MAX_OFFSET = 990
MAX_INDEX_BYTES = 256 * 1024
MAX_INDEX_ROWS = 50
MAX_GEDCOM_BYTES = 8 * 1024 * 1024
GEDCOM_PAGE_SIZE = 50
_WIKI_API = "https://api.wikitree.com/api.php"
_WIKI_FIELDS = (
    "Id,Name,Privacy,IsLiving,IsRedirect,FirstName,LastNameAtBirth,"
    "BirthDate,BirthLocation,DeathDate,DeathLocation,DataStatus"
)
_WIKI_ID = re.compile(r"[\w.'’\-]{1,128}-[1-9][0-9]{0,18}")
_WIKI_GROUPS = ("Parents", "Siblings", "Spouses", "Children")
_WIKI_BRANCHES = {"Ancestors": 4, "Descendants": 2}
_APE_SEARCH = "https://api.archivesportaleurope.net/ApeApi/services/search/"
_APE_MEDIA = "application/vnd.ape-v5+json"
_APE_RESULTS = {"ape_names": "eacSearchResults", "ape_records": "eadSearchResults"}
_GENI_FIELDS = "id,guid,public,is_alive,name,profile_url,birth,death"
_GENI_ID = re.compile(r"[1-9][0-9]{0,19}")
_PUBLICATION_LIST = "https://api.genealogieonline.nl/v1/publications"
_PUBLICATIONS = _PUBLICATION_LIST + "/"
_PUBLICATION_PATHS = {"genealogy_online": "gedcom", "publication_people": "individuals"}
_BEARER_METHODS = ("geni", "geni_search", *_PUBLICATION_PATHS)
ARCHIVE_EVENTS = {
    "archive_births": "getBirths",
    "archive_marriages": "getMarriages",
    "archive_deaths": "getDeaths",
}
_ENDPOINTS = {
    **{
        method: f"https://api.openarchieven.nl/1.1/records/{operation}.json"
        for method, operation in ARCHIVE_EVENTS.items()
    },
    **dict.fromkeys(_PUBLICATION_PATHS, _PUBLICATIONS),
    "geni": "https://www.geni.com/api/profile-",
    "geni_search": "https://www.geni.com/api/profile/search",
    "match": "https://api.openarchieven.nl/1.0/records/match.json",
    "archives": "https://api.openarchieven.nl/1.1/records/search.json",
    "archive_record": "https://api.openarchieven.nl/1.1/records/show.json",
    "transcriptions": "https://api.openarchieven.nl/1.1/transcriptions/search.json",
    "transcription_page": "https://api.openarchieven.nl/1.1/transcriptions/show.json",
    "wiki": _WIKI_API,
    "wiki_id": _WIKI_API,
    "library": "https://www.loc.gov/search/",
    "discovery": "https://discovery.nationalarchives.gov.uk/API/search/v1/records",
    "archive": "https://archive.org/advancedsearch.php",
    "digitalnz": "https://api.digitalnz.org/v3/records.json",
    "paperspast": "https://api.digitalnz.org/v3/records.json",
    "riksarkivet": "https://data.riksarkivet.se/api/records",
    "finna": "https://api.finna.fi/v1/search",
    "trove": "https://api.trove.nla.gov.au/v3/result",
    "nara": "https://catalog.archives.gov/api/v2/records/search",
    "europeana": "https://api.europeana.eu/record/v2/search.json",
    "dpla": "https://api.dp.la/v2/items",
    "ape_names": _APE_SEARCH + "eac-cpf",
    "ape_records": _APE_SEARCH + "ead",
    "gallica": "https://openapi.bnf.fr/recherche/sru/gallica/1.0.0/sru",
}
_KEY_HEADERS = {
    **dict.fromkeys(_PUBLICATION_PATHS, "Authorization"),
    "geni": "Authorization",
    "geni_search": "Authorization",
    "trove": "X-Api-Key",
    "nara": "X-Api-Key",
    "europeana": "X-Api-Key",
    "dpla": "Authorization",
    "ape_names": "APIkey",
    "ape_records": "APIkey",
}
KEYED_METHODS = frozenset(_KEY_HEADERS)
_CURSORS = {
    "trove": re.compile(r"[A-Za-z0-9+/_=-]{1,512}"),
    "nara": re.compile(r"[1-9][0-9]{0,18}"),
}
_LOCK = Lock()
_NEXT: dict[str, float] = {}
_ARCHIVE_KEY = re.compile(r"([A-Za-z0-9_-]{1,64}):([A-Za-z0-9_-]{1,256})")
_ARCHIVE_CODE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TRANSCRIPTION_BROWSE = "https://api.openarchieven.nl/1.1/transcriptions/browse.json"
_TRANSCRIPTION_SITE = "https://www.openarchieven.nl/transcripties/toon/"
_TRANSCRIPTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}[A-Za-z0-9]")
_ARCHIVE_SORT = frozenset(str(number) for number in range(-6, 7) if number)
_ARCHIVE_FILTERS = {
    "archives": {
        "archive_code",
        "not_archive",
        "eventplace",
        "birthplace",
        "relationtype",
        "sourcetype",
        "country_code",
        "sort",
    },
    "transcriptions": {
        "archive_code",
        "archive_number",
        "inventory_number",
        "year_start",
        "year_end",
    },
    "archive_births": {"eventyear", "eventplace", "eventprovince"},
    "archive_marriages": {"eventyear", "eventplace", "name2"},
    "archive_deaths": {"eventyear", "eventplace"},
}
_ARCHIVE_URL = re.compile(
    r"https://www\.openarchieven\.nl/" + _ARCHIVE_KEY.pattern + r"(?:/en)?"
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_INVALID = _("The service returned an unexpected response. No records were added.")
_SRU = "{http://www.loc.gov/zing/srw/}"
_OAI_DC = "{http://www.openarchives.org/OAI/2.0/oai_dc/}dc"
_DC = "{http://purl.org/dc/elements/1.1/}"
_GALLICA_ARK = re.compile(
    r"(?:https?://gallica\.bnf\.fr/)?ark:/12148/([a-zA-Z0-9]{4,80})"
)


def _publication_path(method: str, identifier: str) -> str:
    """Bind an approved operation to one positive 32-bit publication ID."""
    if not re.fullmatch(r"[1-9][0-9]{0,9}", identifier) or int(identifier) > 2147483647:
        raise ValidationError(_("Enter one numeric publication ID, not a URL."))
    return _PUBLICATIONS + identifier + "/" + _PUBLICATION_PATHS[method]


def gallica_unavailable() -> str:
    """Check the active native parser, not just the Python package metadata."""
    if etree is None:
        return _("Gallica search needs the optional lxml package. No request was sent.")
    if platform == "win32" and etree.LIBXML_VERSION < (2, 15, 4):
        return _(
            "Gallica search on Windows needs lxml with libxml2 2.15.4 or newer. No request was sent."
        )
    return ""


@dataclass(frozen=True)
class CatalogueKey:
    """One service's transient header, never a query parameter or review input."""

    method: str
    value: str = field(repr=False)

    def __post_init__(self) -> None:
        """Reject whitespace, header controls and unknown services."""
        pattern = r"[A-Za-z0-9-]{32}" if self.method == "dpla" else r"[!-~]{8,256}"
        if self.method in _BEARER_METHODS:
            pattern = r"[A-Za-z0-9._~+/-]{8,254}={0,2}"
        if self.method in _APE_RESULTS:
            pattern = r"[A-Za-z0-9._~-]{8,256}"
        if self.method not in KEYED_METHODS or not re.fullmatch(pattern, self.value):
            raise ValidationError(_("Enter a valid API key for the selected service."))


# -------------------------------------------------------------------------
# SearchQuery
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchQuery:
    """Only manually supplied search fields may cross the network boundary."""

    method: str
    terms: str
    surname: str = ""
    birth: str = ""
    death: str = ""
    cursor: str = field(default="", repr=False)
    index: str = ""
    event_place: str = ""
    birth_place: str = ""
    record_role: str = ""
    publication: str = ""
    archive_code: str = ""
    source_type: str = ""
    archive_sort: str = ""
    archive_number: str = ""
    inventory_number: str = ""
    year_start: str = ""
    year_end: str = ""
    second_name: str = ""
    event_year: str = ""
    event_province: str = ""
    country_code: str = ""
    exclude_archive: bool = False

    def _archive_filters(self) -> dict[str, str]:
        """Allow each operation only its own fields, with no silent broadening."""
        fields = {
            "archive_code": self.archive_code,
            "not_archive": "1" if self.exclude_archive else "",
            "name2": self.second_name,
            "eventplace": self.event_place,
            "eventyear": self.event_year,
            "eventprovince": self.event_province,
            "birthplace": self.birth_place,
            "relationtype": self.record_role,
            "sourcetype": self.source_type,
            "sort": self.archive_sort,
            "country_code": self.country_code,
            "archive_number": self.archive_number,
            "inventory_number": self.inventory_number,
            "year_start": self.year_start,
            "year_end": self.year_end,
        }
        allowed = _ARCHIVE_FILTERS.get(self.method, set())
        if (
            type(self.exclude_archive) is not bool
            or (self.exclude_archive and not self.archive_code)
            or (self.archive_code and not _ARCHIVE_CODE.fullmatch(self.archive_code))
            or (self.archive_sort and self.archive_sort not in _ARCHIVE_SORT)
            or (
                self.country_code
                and not re.fullmatch(r"[A-Za-z]{2}", self.country_code)
            )
            or any(
                value
                and (
                    key not in allowed
                    or not value.strip()
                    or len(value) > 150
                    or _CONTROL.search(value)
                )
                for key, value in fields.items()
            )
        ):
            raise ValidationError(_("Check the filters for this search method."))
        if self.method == "archive_marriages" and not self.second_name:
            raise ValidationError(_("Enter both names to search marriage records."))
        if self.method == "transcriptions":
            _check_collection(
                self.archive_code, self.archive_number, self.inventory_number
            )
        if any(
            value and (not re.fullmatch(r"[0-9]{4}", value) or value == "0000")
            for value in (self.event_year, self.year_start, self.year_end)
        ) or (self.year_start and self.year_end and self.year_start > self.year_end):
            raise ValidationError(
                _("Use four-digit years, earliest first, or leave them blank.")
            )
        fields["country_code"] = self.country_code.lower()
        return {key: value.strip() for key, value in fields.items() if value}

    def parameters(self, offset: int = 0) -> dict[str, str]:
        """Validate the chosen contract and reject hidden or unrelated fields."""
        if (
            self.method not in _ENDPOINTS
            or type(offset) is not int
            or not 0 <= offset <= MAX_OFFSET
            or offset % PAGE_SIZE
            or not self.terms.strip()
            or len(self.terms)
            > (360 if self.method in ("archive_record", "transcription_page") else 150)
            or _CONTROL.search(self.terms)
            or any(
                len(value) > 150 or _CONTROL.search(value)
                for value in (self.surname, self.birth, self.death)
            )
            or (self.method not in _PUBLICATION_PATHS and self.publication)
            or (self.method != "wiki" and (self.surname or self.death))
            or (self.method not in ("match", "wiki") and self.birth)
            or (self.index and self.method != "gallica")
            or (self.cursor and (not offset or self.method not in _CURSORS))
            or (
                offset
                and self.method in _CURSORS
                and not _CURSORS[self.method].fullmatch(self.cursor)
            )
        ):
            raise ValidationError(_("Check the search terms and page number."))
        archive_filters = self._archive_filters()
        if self.method in _ARCHIVE_FILTERS:
            name_field = {"archive_marriages": "name1", "transcriptions": "q"}.get(
                self.method, "name"
            )
            return {
                name_field: self.terms,
                **archive_filters,
                **({} if self.method in ARCHIVE_EVENTS else {"lang": "en"}),
                "number_show": str(PAGE_SIZE),
                "start": str(offset),
            }
        if self.method in _PUBLICATION_PATHS:
            _publication_path(self.method, self.publication)
            if self.method == "publication_people":
                return {"page": str(1 + offset // PAGE_SIZE), "gedcom_name": self.terms}
            if offset:
                raise ValidationError(_("Use the downloaded matches to change pages."))
            if not normal(self.terms).split():
                raise ValidationError(_("Enter a name to compare locally."))
            return {"gzip": "0"}
        if self.method == "archive_record":
            record = _ARCHIVE_KEY.fullmatch(self.terms) or _ARCHIVE_URL.fullmatch(
                self.terms
            )
            if offset or not record:
                raise ValidationError(
                    _("Enter one Open Archives record key or its public record link.")
                )
            return {"archive": record[1], "identifier": record[2], "lang": "en"}
        if self.method == "transcription_page":
            identifier = self.terms.removeprefix(_TRANSCRIPTION_SITE)
            if offset or not _valid_page_id(identifier):
                raise ValidationError(
                    _(
                        "Enter one Open Archives transcription ID or its public page link."
                    )
                )
            return {"id": identifier, "lang": "en"}
        if self.method == "geni":
            if offset or not _GENI_ID.fullmatch(self.terms):
                raise ValidationError(
                    _("Enter one numeric Geni profile ID, not a URL.")
                )
            return {"fields": _GENI_FIELDS, "only_ids": "true"}
        if self.method == "geni_search":
            if offset:
                raise ValidationError(_("Narrow the name to refine this Geni search."))
            return {
                "names": self.terms.strip(),
                "fields": _GENI_FIELDS,
                "only_ids": "true",
                "per_page": str(PAGE_SIZE),
                "page": "1",
            }
        if self.method == "gallica":
            if reason := gallica_unavailable():
                raise ValidationError(reason)
            if self.index not in ("", "gallica", "dc.title", "dc.creator") or any(
                char in self.terms for char in '"\\*?^'
            ):
                raise ValidationError(
                    _("Enter plain words without double quotes or search operators.")
                )
            return {
                "version": "1.2",
                "operation": "searchRetrieve",
                "query": f'{self.index or "gallica"} all "{self.terms}"',
                "startRecord": str(offset + 1),
                "maximumRecords": str(PAGE_SIZE),
            }
        if self.method in _APE_RESULTS:
            return {
                "query": self.terms,
                "startIndex": str(offset),
                "count": str(PAGE_SIZE),
            }
        if self.method == "dpla":
            return {
                "q": self.terms,
                "page": str(1 + offset // PAGE_SIZE),
                "page_size": str(PAGE_SIZE),
                "fields": "id,sourceResource.title,dataProvider",
            }
        if self.method == "trove":
            return {
                "q": self.terms,
                "category": "newspaper",
                "encoding": "json",
                "n": str(PAGE_SIZE),
                "s": self.cursor or "*",
            }
        if self.method == "nara":
            return {
                "q": self.terms,
                "limit": str(PAGE_SIZE),
                "searchAfter": self.cursor or "*",
            }
        if self.method == "europeana":
            return {
                "query": self.terms,
                "start": str(offset + 1),
                "rows": str(PAGE_SIZE),
            }
        if self.method == "match":
            if offset or not re.fullmatch(r"[1-9][0-9]{3}", self.birth):
                raise ValidationError(_("Enter a four-digit birth year."))
            return {"name": self.terms, "birthyear": self.birth, "lang": "en"}
        page = str(1 + offset // PAGE_SIZE)
        if self.method == "riksarkivet":
            return {
                "text": self.terms,
                "offset": str(offset),
                "limit": str(PAGE_SIZE),
            }
        if self.method == "finna":
            return {
                "lookfor": self.terms,
                "limit": str(PAGE_SIZE),
                "page": page,
                "field[]": "id,title,institutions",
            }
        if self.method == "discovery":
            return {
                "SearchQuery": self.terms,
                "Page": page,
                "ResultsPageSize": str(PAGE_SIZE),
                "ReturnHighlighted": "false",
            }
        if self.method == "archive":
            return {
                "q": self.terms,
                "fl[]": "identifier,title",
                "rows": str(PAGE_SIZE),
                "page": page,
                "output": "json",
            }
        if self.method in ("digitalnz", "paperspast"):
            params = {
                "text": self.terms,
                "page": page,
                "per_page": str(PAGE_SIZE),
                "fields": "id,title,content_partner,source_url,collection",
            }
            if self.method == "paperspast":
                params["and[collection][]"] = "Papers Past"
            return params
        if self.method == "library":
            return {
                "q": self.terms,
                "fo": "json",
                "at": "results,pagination",
                "c": str(PAGE_SIZE),
                "sp": page,
            }
        if self.method == "wiki_id":
            if offset or not _WIKI_ID.fullmatch(self.terms):
                raise ValidationError(
                    _("Enter one WikiTree ID, such as Fictionalzz-91, not a URL.")
                )
            return {
                "action": "getProfile",
                "appId": "GrampsDesktopResearch",
                "key": self.terms,
                "fields": _WIKI_FIELDS,
            }
        if not self.surname.strip():
            raise ValidationError(_("Enter a given name and surname."))
        params = {
            "action": "searchPerson",
            "appId": "GrampsDesktopResearch",
            "FirstName": self.terms,
            "LastName": self.surname,
            "fields": _WIKI_FIELDS,
            "limit": str(PAGE_SIZE),
            "start": str(offset),
        }
        for key, value in (("BirthDate", self.birth), ("DeathDate", self.death)):
            if value:
                try:
                    if date.fromisoformat(value).isoformat() != value:
                        raise ValueError
                except ValueError:
                    raise ValidationError(
                        _("Use YYYY-MM-DD or leave the date blank.")
                    ) from None
                params[key] = value
        return params


# -------------------------------------------------------------------------
# SearchHit
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchHit:
    """Keep the provider's description separate from comparable personal claims."""

    record: HintRecord
    title: str
    retrieved: str
    excerpts: tuple[str, ...] = ()
    transcript: str = field(default="", repr=False)
    project: str = ""

    @property
    def locator(self) -> str:
        """Return the public link or local row reference, never the query or path."""
        return self.record.sources[0].locator

    @property
    def local_index(self) -> bool:
        """Local index references are plain text, not links to follow."""
        return self.record.provider in ("FreeBMD", "GEDCOM")

    @property
    def gedcom_snapshot(self) -> bool:
        """Both local and downloaded GEDCOM references are text, not links."""
        return self.record.provider in GEDCOM_PROVIDERS

    @property
    def has_public_link(self) -> bool:
        """Do not activate a file reference or an authenticated download URL."""
        return not (self.local_index or self.gedcom_snapshot or self.portal_reference)

    @property
    def portal_reference(self) -> bool:
        """The portal supplies identifiers, not public links to individual hits."""
        return self.record.provider == "Archives Portal Europe"

    @property
    def archive_key(self) -> str:
        """Extract a validated public record key, never a URL for the transport."""
        match = _ARCHIVE_URL.fullmatch(self.locator)
        if self.record.provider != "Open Archives" or not match:
            return ""
        return f"{match[1]}:{match[2]}"

    @property
    def transcription_id(self) -> str:
        """Bind a page read to the validated listing, not a returned URL."""
        identifier = self.locator.removeprefix(_TRANSCRIPTION_SITE)
        if (
            self.record.provider == "Open Archives"
            and self.locator == _TRANSCRIPTION_SITE + identifier
            and self.record.identifier == "transcription/" + identifier
            and _valid_page_id(identifier)
        ):
            return identifier
        return ""

    @property
    def citation_locators(self) -> tuple[str, ...]:
        """Keep exact local references and both supported Open Archives links."""
        if self.archive_key:
            base = self.locator.removesuffix("/en")
            return base, base + "/en"
        return (self.locator,)

    def cites(self, locator: str) -> bool:
        """Treat translated Open Archives links as the same source document."""
        return locator in self.citation_locators


# -------------------------------------------------------------------------
# SearchPage
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchPage:
    """Distinguish withheld or unsupported results from no matches."""

    hits: tuple[SearchHit, ...]
    total: int
    omitted: int
    next_offset: int | None
    next_cursor: str = field(default="", repr=False)
    gedcom: GedcomIndex | None = field(default=None, repr=False, compare=False)
    publication: PublicationMatches | None = field(
        default=None, repr=False, compare=False
    )


def _text(value: object, maximum: int = 512) -> str:
    """Allow missing fields without rendering untrusted structure or controls."""
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > maximum or _CONTROL.search(value):
        raise ValueError
    return value.strip()


def _number(value: object) -> int:
    """Require a real count rather than treating errors or booleans as zero."""
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError
    return value


class ArchiveDirectory(Enum):
    """Fixed, anonymous Open Archives v1.1 catalogue requests, never person searches."""

    ARCHIVES = "https://api.openarchieven.nl/1.1/stats/archives.json"
    SOURCES = "https://api.openarchieven.nl/1.1/stats/sources.json"

    def load(self, cancelled: Event) -> ArchiveOptions:
        """Return validated filter values without following website or search links."""
        payload = _request_json(self.value, [], cancelled)
        choices: dict[str, str] = {}
        try:
            if not isinstance(payload, list) or len(payload) > 2000:
                raise ValueError
            for row in payload:
                if not isinstance(row, dict):
                    raise ValueError
                if self is ArchiveDirectory.ARCHIVES:
                    code = _text(row.get("archive_code"), 64)
                    label = _text(row.get("name"))
                    if not _ARCHIVE_CODE.fullmatch(code) or not label:
                        raise ValueError
                else:
                    code = _text(row.get("sourcetype"), 150)
                    label = _text(row.get("sourcetypeenglish")) or code
                if not code or code in choices:
                    raise ValueError
                choices[code] = label if code == label else f"{label} · {code}"
        except ValueError:
            raise ValidationError(_INVALID) from None
        return ArchiveOptions(
            self, tuple(sorted(choices.items(), key=lambda pair: pair[1].casefold()))
        )


class TranscriptionLevel(Enum):
    """Levels returned by the transcription catalogue, in parent-first order."""

    ARCHIVES = 1
    COLLECTIONS = 2
    INVENTORIES = 3


@dataclass(frozen=True)
class ArchiveOptions:
    """Keep provider identifiers separate from human-readable directory labels."""

    directory: ArchiveDirectory | TranscriptionLevel
    choices: tuple[tuple[str, str], ...]


def _valid_page_id(identifier: str) -> bool:
    """Accept one plain transcription identifier, never a path or query."""
    return bool(
        _TRANSCRIPTION_ID.fullmatch(identifier)
        and "_" in identifier
        and ".." not in identifier
    )


def _check_collection(code: str, collection: str, inventory: str = "") -> None:
    """Require complete parent keys and keep numbers as opaque identifiers."""
    if (
        (code and not _ARCHIVE_CODE.fullmatch(code))
        or (collection and not code)
        or (inventory and not collection)
        or any(
            value
            and (value != value.strip() or len(value) > 150 or _CONTROL.search(value))
            for value in (collection, inventory)
        )
    ):
        raise ValidationError(
            _("Choose an archive before its collection and inventory.")
        )


@dataclass(frozen=True)
class TranscriptionBrowse:
    """Read a single public directory level without search terms or a tree."""

    archive_code: str = ""
    archive_number: str = ""

    @property
    def level(self) -> TranscriptionLevel:
        """Identify the next available list from the selected parents."""
        if self.archive_number:
            return TranscriptionLevel.INVENTORIES
        if self.archive_code:
            return TranscriptionLevel.COLLECTIONS
        return TranscriptionLevel.ARCHIVES

    def load(self, cancelled: Event) -> ArchiveOptions:
        """Accept one unambiguous list for exactly the requested hierarchy."""
        _check_collection(self.archive_code, self.archive_number)
        parents = {
            "archive_code": self.archive_code or None,
            "archive_number": self.archive_number or None,
        }
        pairs = [(key, value) for key, value in parents.items() if value]
        payload = _request_json(
            _TRANSCRIPTION_BROWSE, pairs + [("lang", "en")], cancelled
        )
        choices: dict[str, str] = {}
        try:
            if (
                not isinstance(payload, dict)
                or "error_code" in payload
                or payload.get("filters") != parents
            ):
                raise ValueError
            response = payload["response"]
            rows = response["docs"]
            if (
                _number(response["level"]) != self.level.value
                or not isinstance(rows, list)
                or len(rows) > 2000
            ):
                raise ValueError
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError
                archive = self.level is TranscriptionLevel.ARCHIVES
                key = "archive_code" if archive else "nr"
                code = _text(row.get(key), 150)
                label = _text(row.get("name" if archive else "title"), 2048)
                if (
                    not code
                    or code != row[key]
                    or code in choices
                    or (archive and (not label or not _ARCHIVE_CODE.fullmatch(code)))
                ):
                    raise ValueError
                count = _number(row["count"])
                caption = f"{code} · {label}" if label else code
                choices[code] = _("%(label)s · Pages: %(count)d") % {
                    "label": caption,
                    "count": count,
                }
        except (KeyError, TypeError, ValueError):
            raise ValidationError(_INVALID) from None
        return ArchiveOptions(
            self.level,
            tuple(sorted(choices.items(), key=lambda pair: pair[1].casefold())),
        )


def _hit(
    provider: str,
    identifier: str,
    url: str,
    title: str,
    names: tuple[str, ...] = (),
    facts: tuple[HintFact, ...] = (),
    excerpts: tuple[str, ...] = (),
    *,
    version: str = "",
    relatives: tuple[tuple[str, str], ...] = (),
    retrieved: str = "",
) -> SearchHit:
    """Version returned metadata only, without inferring a match or inspection."""
    metadata: list[Any] = [
        title,
        url,
        names,
        [(fact.claim, fact.value) for fact in facts],
    ]
    if excerpts:
        metadata.append(excerpts)
    record = HintRecord(
        provider,
        identifier,
        version or fingerprint(metadata),
        names,
        facts,
        relatives=relatives,
        sources=(HintSource(identifier, url),),
    )
    return SearchHit(
        record,
        title,
        retrieved or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        excerpts,
    )


def _local_snapshot(path: Path, limit: int) -> bytes:
    """Bound one regular-file read and reject substitution, links and changes."""
    try:
        if path.drive.startswith("\\\\") or (os.name == "nt" and ":" in path.name):
            raise OSError
        before = path.lstat()
        if (
            not stat.S_ISREG(before.st_mode)
            or getattr(before, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or before.st_size > limit
        ):
            raise OSError
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise OSError
            data = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
            if (
                len(data) != before.st_size
                or after.st_size != len(data)
                or before.st_mtime_ns != after.st_mtime_ns
                or not os.path.samestat(after, path.lstat())
            ):
                raise OSError
        return data
    except (OSError, ValueError):
        raise ValidationError(
            _("Choose an unchanged, readable local file no larger than %d KiB.")
            % (limit // 1024)
        ) from None


# -------------------------------------------------------------------------
# FreeBMDIndex
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class FreeBMDIndex:
    """A bounded snapshot of a user-selected registration index download."""

    headings: tuple[str, ...] = field(repr=False)
    rows: tuple[tuple[str, ...], ...] = field(repr=False)

    @classmethod
    def load(cls, path: Path) -> FreeBMDIndex:
        """Read only a regular file, without retaining its name or guessing encodings."""
        return cls.parse(_local_snapshot(path, MAX_INDEX_BYTES))

    @classmethod
    def parse(cls, data: bytes) -> FreeBMDIndex:
        """Reject ambiguous headings, truncated rows and unsupported cell content."""
        try:
            if len(data) > MAX_INDEX_BYTES:
                raise ValueError
            text = data.decode("utf-8-sig")
            stream = StringIO(text, newline="")
            delimiter = "\t" if "\t" in stream.readline() else ","
            stream.seek(0)
            reader = csv.reader(stream, delimiter=delimiter, strict=True)
            headings = tuple(_text(value, 64) for value in next(reader, []))
            if (
                not 2 <= len(headings) <= 32
                or not all(headings)
                or len({title.casefold() for title in headings}) != len(headings)
            ):
                raise ValueError
            rows: list[tuple[str, ...]] = []
            for row in reader:
                if not row:
                    continue
                if len(rows) == MAX_INDEX_ROWS:
                    raise ValidationError(
                        _("Choose one FreeBMD download with at most 50 results.")
                    )
                if len(row) != len(headings):
                    raise ValueError
                if any(len(value) > 256 or _CONTROL.search(value) for value in row):
                    raise ValueError
                if not any(value.strip() for value in row):
                    raise ValueError
                rows.append(tuple(row))
        except (csv.Error, ValueError):
            raise ValidationError(
                _(
                    "Choose a UTF-8 CSV or TSV with distinct column headings and complete rows. Check the delimiter and cell contents."
                )
            ) from None
        if not rows:
            raise ValidationError(_("The file contains headings but no results."))
        return cls(headings, tuple(rows))

    def compare(self, name: int, given: int | None = None) -> SearchPage:
        """Use only mapped names; registration metadata never implies a life event."""
        columns = (name,) if given is None else (given, name)
        if (
            name == given
            or any(
                type(index) is not int or not 0 <= index < len(self.headings)
                for index in columns
            )
            or not any(row[name].strip() for row in self.rows)
        ):
            raise ValidationError(
                _(
                    "Choose a name column with values and a different column for any given names."
                )
            )
        hits: dict[str, SearchHit] = {}
        mapped = tuple(self.headings[index] for index in columns)
        for row in self.rows:
            fields = dict(zip(self.headings, row, strict=True))
            identifier = fingerprint(fields)
            if identifier in hits:
                continue
            full_name = " ".join(
                row[index].strip() for index in columns if row[index].strip()
            )
            reference = " · ".join(
                f"{title}: {json.dumps(value, ensure_ascii=False)}"
                for title, value in sorted(fields.items())
                if value
            )
            summary = " · ".join(
                value
                for title, value in sorted(fields.items())
                if value and title not in mapped
            )
            hits[identifier] = _hit(
                "FreeBMD",
                identifier,
                "FreeBMD · " + reference,
                (summary[:119] + "…" if len(summary) > 120 else summary)
                or _("Civil registration index"),
                (full_name,) if full_name else (),
                version=fingerprint([identifier, mapped]),
            )
        total = len(self.rows)
        return SearchPage(tuple(hits.values()), total, total - len(hits), None)


_GEDCOM_LINE = re.compile(
    r"([0-9]{1,2}) (?:@([A-Za-z0-9_.:-]{1,100})@ )?([A-Z_][A-Z0-9_-]{0,63})(?: (.*))?"
)
_GEDCOM_MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
_GEDCOM_RESTRICTED = {"RESN", "_PRIV", "_PRIVATE", "_LIVING", "_LIV", "_CONFIDENTIAL"}
_GEDCOM_POINTER = re.compile(r"@([A-Za-z0-9_.:-]{1,100})@")
_MAX_FAMILY_LINKS = 32
_GedcomFields = list[tuple[int, str, str]]
_GedcomEntry = tuple[str, tuple[str, ...], tuple[HintFact, ...]]
_FamilyOffsets = dict[int, tuple[tuple[str, int], ...]]


def _gedcom_records(
    stream: StringIO, cancelled: Event
) -> Iterator[tuple[int, str, str, _GedcomFields]]:
    """Yield character offsets in the normalised stream, not byte positions."""
    record = identifier = ""
    fields: _GedcomFields = []
    previous = -1
    position = stream.tell()
    for number, line in enumerate(stream, 1):
        if cancelled.is_set() or number > 250_000 or len(line) > 8192:
            raise ValueError
        match = _GEDCOM_LINE.fullmatch(line.removesuffix("\n"))
        if not match or "\x00" in line:
            raise ValueError
        level = int(match[1])
        tag, value = match[3], match[4] or ""
        if level > previous + 1 or record == "TRLR":
            raise ValueError
        previous = level
        if level == 0:
            if record:
                yield position, record, identifier, fields
            position = stream.tell() - len(line)
            if (position == 0) != (tag == "HEAD"):
                raise ValueError
            if tag in ("HEAD", "TRLR") and (match[2] or value):
                raise ValueError
            if tag in ("INDI", "FAM") and (not match[2] or value):
                raise ValueError
            record, identifier, fields = tag, match[2] or "", []
        elif record in ("HEAD", "INDI", "FAM"):
            if match[2] or len(fields) >= 4096:
                raise ValueError
            fields.append((level, tag, value))
    if record != "TRLR":
        raise ValueError


def _gedcom_year(value: str) -> int | None:
    """Compare only valid, unqualified Gregorian years, months or dates."""
    match = re.fullmatch(r"(?:(?:([0-9]{1,2}) )?([A-Z]{3}) )?([1-9][0-9]{3})", value)
    if not match or (match[2] and match[2] not in _GEDCOM_MONTHS):
        return None
    month = _GEDCOM_MONTHS.index(match[2]) + 1 if match[2] else 1
    return date(int(match[3]), month, int(match[1] or 1)).year


def _gedcom_person(
    fields: _GedcomFields,
) -> tuple[tuple[str, ...], tuple[HintFact, ...]]:
    """Project simple names and vital events, declining restricted or ambiguous rows."""
    names: list[str] = []
    values: dict[str, str] = {}
    events: set[str] = set()
    parent = ""
    for level, tag, value in fields:
        if tag in _GEDCOM_RESTRICTED:
            raise ValueError
        if level == 1:
            parent = tag
            if tag == "NAME":
                name = _text(value, 256)
                if name.count("/") not in (0, 2) or "@" in name or len(names) >= 12:
                    raise ValueError
                name = " ".join(name.replace("/", " ").split())
                if name and name not in names:
                    names.append(name)
            elif tag in ("BIRT", "DEAT"):
                if tag in events or value not in ("", "Y"):
                    raise ValueError
                events.add(tag)
        elif parent in ("NAME", "BIRT", "DEAT") and tag in ("CONC", "CONT"):
            raise ValueError
        elif level == 2 and parent in ("BIRT", "DEAT") and tag in ("DATE", "PLAC"):
            key = ("birth" if parent == "BIRT" else "death") + (
                ":date" if tag == "DATE" else ":place"
            )
            if key in values or "@" in value:
                raise ValueError
            values[key] = _text(value, 256)
    death = _gedcom_year(values.get("death:date", ""))
    if not names or not death or death >= date.today().year:
        raise ValueError
    facts = []
    for claim, text in values.items():
        year = _gedcom_year(text) if claim.endswith(":date") else None
        if year and year > death:
            raise ValueError
        if text:
            facts.append(HintFact(claim, text, (year, year) if year else None))
    return tuple(names), tuple(facts)


def _family_links(fields: _GedcomFields, *, family: bool) -> dict[str, str]:
    """Discard ambiguous, disputed or restricted links without discarding a person."""
    tags = ("HUSB", "WIFE", "CHIL") if family else ("FAMC", "FAMS")
    links: dict[str, str] = {}
    parent = ""
    for level, tag, value in fields:
        if tag in _GEDCOM_RESTRICTED:
            return {}
        if level == 1:
            parent = tag
            if tag not in tags:
                continue
            pointer = _GEDCOM_POINTER.fullmatch(value)
            if (
                not pointer
                or pointer[1] in links
                or pointer[1] == "VOID"
                or len(links) >= _MAX_FAMILY_LINKS
                or (tag in ("HUSB", "WIFE") and tag in links.values())
            ):
                return {}
            links[pointer[1]] = tag
        elif parent in tags and (
            tag in ("CONT", "CONC") or (tag == "STAT" and value.upper() != "PROVEN")
        ):
            return {}
    return links


@dataclass(repr=False)
class _GedcomFamilies:
    """Resolve reciprocal pointers only after screening both ends and the trailer."""

    people: dict[str, tuple[int, dict[str, str]]] = field(default_factory=dict)
    families: dict[str, dict[str, str]] = field(default_factory=dict)

    def offsets(self, cancelled: Event) -> _FamilyOffsets:
        """Retain only direct role and character offsets, never names or file IDs."""
        neighbours: dict[int, set[tuple[str, int]]] = {}
        for identifier, members in self.families.items():
            if cancelled.is_set():
                raise ValidationError(_("Search cancelled."))
            parents, children = [], []
            for member, role in members.items():
                if member not in self.people:
                    continue
                position, links = self.people[member]
                if role == "CHIL" and links.get(identifier) == "FAMC":
                    children.append(position)
                elif role != "CHIL" and links.get(identifier) == "FAMS":
                    parents.append(position)
            for parent in parents:
                group = neighbours.setdefault(parent, set())
                group.update(("partner", other) for other in parents if other != parent)
                for child in children:
                    group.add(("child", child))
                    neighbours.setdefault(child, set()).add(("parent", parent))
        return {
            position: tuple(sorted(group))
            for position, group in neighbours.items()
            if 0 < len(group) <= _MAX_FAMILY_LINKS
        }


def _gedcom_hit(
    digest: str,
    identifier: str,
    names: tuple[str, ...],
    facts: tuple[HintFact, ...],
    *,
    publication: str = "",
    relatives: tuple[tuple[str, str], ...] = (),
    retrieved: str = "",
) -> SearchHit:
    """Keep citations and decisions independent of the page and sort order."""
    reference = f"@{identifier}@"
    locator = f"GEDCOM SHA-256 {digest} · {reference}"
    if publication:
        return _hit(
            "Genealogy Online GEDCOM",
            fingerprint([publication, digest, identifier]),
            f"Genealogy Online {publication} · {locator}",
            reference,
            names,
            facts,
            relatives=relatives,
            retrieved=retrieved,
        )
    return _hit(
        "GEDCOM",
        fingerprint([digest, identifier]),
        locator,
        reference,
        names,
        facts,
        relatives=relatives,
    )


def _gedcom_page(
    data: bytes,
    digest: str,
    positions: tuple[int, ...],
    families: _FamilyOffsets,
    cancelled: Event,
) -> tuple[SearchHit, ...]:
    """Read one bounded page and its immediate eligible relatives from the same bytes."""
    if not positions:
        return ()
    hits = []
    labels: dict[int, str] = {}
    try:
        with StringIO(data.decode("utf-8-sig"), newline=None) as stream:

            def read(position: int) -> _GedcomEntry:
                """Recheck eligibility at each indexed offset without following links."""
                stream.seek(position)
                start, tag, identifier, fields = next(
                    _gedcom_records(stream, cancelled)
                )
                if tag != "INDI" or start != position:
                    raise ValueError
                names, facts = _gedcom_person(fields)
                return identifier, names, facts

            for position in positions:
                identifier, names, facts = read(position)
                labels[position] = names[0]
                relatives = []
                for role, neighbour in families.get(position, ()):
                    if neighbour not in labels:
                        labels[neighbour] = read(neighbour)[1][0]
                    relatives.append((role, labels[neighbour]))
                hits.append(
                    _gedcom_hit(
                        digest,
                        identifier,
                        names,
                        facts,
                        relatives=tuple(relatives),
                    )
                )
    except (ValueError, StopIteration):
        raise ValidationError(
            _("This page is unavailable. Choose the file again.")
        ) from None
    return tuple(hits)


def _event_years(facts: tuple[HintFact, ...]) -> Iterator[bytes]:
    """Use only one unambiguous year per vital event, never the screening tolerance."""
    for claim in ("birth:date", "death:date"):
        years = {fact.years for fact in facts if fact.claim == claim}
        if len(years) == 1:
            interval = years.pop()
            if interval is not None and interval[0] == interval[1]:
                yield f"{claim}:{interval[0]}".encode("ascii")


def _relative_keys(
    relatives: tuple[tuple[str, str], ...],
) -> frozenset[tuple[str, bytes]]:
    """Bind each normalised name to the supplied broad family role."""
    return frozenset(
        (family_role(role), sha256(value.encode()).digest())
        for role, display in relatives
        if (value := normal(display))
    )


class GedcomGroup(Enum):
    """Distinct local review scopes, independent of the per-page text filter."""

    NAMES = "names"
    YEAR = "year"
    FAMILY = "family"
    BOTH = "both"
    OTHER = "other"


@dataclass(frozen=True, repr=False)
class GedcomClues:
    """Carry enabled comparison keys, never a person, database or relative's text."""

    years: frozenset[bytes]
    relatives: frozenset[tuple[str, bytes]]

    @classmethod
    def capture(cls, local: HintRecord, settings: HintSettings) -> GedcomClues | None:
        """Leave manual text search and disabled screening outside the shortlist."""
        if settings.mode == "off":
            return None
        years = frozenset(_event_years(local.facts)) if settings.dates else frozenset()
        relatives = (
            _relative_keys(local.relatives)
            if settings.compare_relatives
            else frozenset()
        )
        return cls(years, relatives) if years or relatives else None

    def groups(
        self,
        names: tuple[int, ...],
        years: set[int],
        families: _FamilyOffsets,
        labels: dict[int, bytes],
        cancelled: Event,
    ) -> dict[GedcomGroup, tuple[int, ...]]:
        """Intersect evidence by file offset, not by a potentially shared name."""
        exact = set(names)
        related = set()
        if self.relatives:
            for position, links in families.items():
                if cancelled.is_set():
                    raise ValidationError(_("Search cancelled."))
                if position not in exact and position not in years:
                    continue
                if any(
                    (role, labels.get(other)) in self.relatives for role, other in links
                ):
                    related.add(position)
        both = years & related
        groups = {GedcomGroup.NAMES: names}
        for group, positions in (
            (GedcomGroup.YEAR, exact & years),
            (GedcomGroup.FAMILY, exact & related),
            (GedcomGroup.BOTH, exact & both),
            (GedcomGroup.OTHER, both - exact),
        ):
            if positions:
                groups[group] = tuple(sorted(positions))
        return groups if any(values != names for values in groups.values()) else {}


def _checked_gedcom(path: Path, digest: str) -> bytes:
    """Require the same file bytes even if a chart lookup found no candidates."""
    data = _local_snapshot(path, MAX_GEDCOM_BYTES)
    if sha256(data).hexdigest() != digest:
        raise ValidationError(_("The GEDCOM file changed. Choose the file again."))
    return data


# -------------------------------------------------------------------------
# GedcomIndex
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class GedcomIndex:
    """Keep only the local file identity, eligible offsets and roles between pages."""

    path: Path = field(repr=False)
    digest: str = field(repr=False)
    positions: tuple[int, ...] = field(repr=False)
    families: _FamilyOffsets = field(default_factory=dict, repr=False)
    groups: dict[GedcomGroup, tuple[int, ...]] = field(default_factory=dict, repr=False)
    group: GedcomGroup = GedcomGroup.NAMES

    def select(self, group: GedcomGroup) -> GedcomIndex:
        """Start one explicit group without changing the file or evidence identity."""
        if group not in self.groups:
            raise ValidationError(
                _("This comparison is unavailable. Choose the file again.")
            )
        return replace(self, group=group, positions=self.groups[group])

    def load(self, offset: int, cancelled: Event) -> SearchPage:
        """Recheck the whole file, then project only the requested matches."""
        if (
            type(offset) is not int
            or not 0 <= offset < max(1, len(self.positions))
            or (not self.positions and self.groups.get(self.group) != ())
            or offset % GEDCOM_PAGE_SIZE
            or cancelled.is_set()
        ):
            raise ValidationError(_("This page is unavailable. Choose the file again."))
        data = _checked_gedcom(self.path, self.digest)
        stop = offset + GEDCOM_PAGE_SIZE
        hits = _gedcom_page(
            data, self.digest, self.positions[offset:stop], self.families, cancelled
        )
        total = len(self.positions)
        return SearchPage(hits, total, 0, stop if stop < total else None, gedcom=self)


# -------------------------------------------------------------------------
# PublicationMatches
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class PublicationMatches:
    """Keep only eligible matches and the direct family labels needed for review."""

    publication: str
    digest: str
    retrieved: str
    rows: tuple[tuple[_GedcomEntry, tuple[tuple[str, str], ...]], ...]

    def load(self, offset: int, cancelled: Event) -> SearchPage:
        """Build one page of citations from the same approved download."""
        total = len(self.rows)
        if (
            type(offset) is not int
            or not 0 <= offset < max(total, 1)
            or offset % GEDCOM_PAGE_SIZE
        ):
            raise ValidationError(_("This page is unavailable. Search again."))
        if cancelled.is_set():
            raise ValidationError(_("Search cancelled."))
        stop = offset + GEDCOM_PAGE_SIZE
        hits = tuple(
            _gedcom_hit(
                self.digest,
                *person,
                publication=self.publication,
                relatives=relatives,
                retrieved=self.retrieved,
            )
            for person, relatives in self.rows[offset:stop]
        )
        return SearchPage(
            hits,
            total,
            0,
            stop if stop < total else None,
            publication=self if total > GEDCOM_PAGE_SIZE else None,
        )


# -------------------------------------------------------------------------
# GedcomSearch
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class GedcomSearch:
    """Compare a local snapshot, never passing a tree or file to a provider."""

    path: Path = field(repr=False)
    terms: str = field(repr=False)
    names: tuple[str, ...] = field(repr=False)
    clues: GedcomClues | None = field(default=None, repr=False)

    def load(self, cancelled: Event) -> SearchPage:
        """Find exact selected names or all typed fragments in the same name."""
        terms = normal(self.terms).split()
        names = {normal(name) for name in self.names if name.strip()}
        if len(self.terms) > 150 or _CONTROL.search(self.terms) or not (terms or names):
            raise ValidationError(_("Enter a name or select a person with a name."))
        if cancelled.is_set():
            raise ValidationError(_("Search cancelled."))
        data = _local_snapshot(self.path, MAX_GEDCOM_BYTES)
        return self.project(
            data,
            terms,
            names,
            cancelled,
            path=self.path,
            clues=None if terms else self.clues,
        )

    @staticmethod
    def _people(
        data: bytes, cancelled: Event, families: _GedcomFamilies, publication: str = ""
    ) -> Iterator[tuple[int, str, tuple[str, ...], tuple[HintFact, ...]]]:
        """Screen the entire file before any caller releases its results."""
        seen: set[str] = set()
        try:
            stream = StringIO(data.decode("utf-8-sig"), newline=None)
            for position, tag, identifier, fields in _gedcom_records(stream, cancelled):
                if identifier:
                    if identifier in seen or identifier == "VOID":
                        raise ValueError
                    seen.add(identifier)
                if tag == "HEAD":
                    GedcomSearch._check_header(fields)
                if tag == "FAM" and (members := _family_links(fields, family=True)):
                    families.families[identifier] = members
                if tag != "INDI":
                    continue
                try:
                    candidates, facts = _gedcom_person(fields)
                except ValueError:
                    continue
                if links := _family_links(fields, family=False):
                    families.people[identifier] = position, links
                yield position, identifier, candidates, facts
        except ValueError:
            if publication:
                raise ValidationError(
                    _(
                        "No usable publication returned. Check access and the GEDCOM version (UTF-8 5.5.1 or 7)."
                    )
                ) from None
            raise ValidationError(
                _(
                    "Cannot preview this file. Choose a complete UTF-8 GEDCOM 5.5.1 or 7 file with unique record IDs. Use Import in an empty tree for other formats or larger records."
                )
            ) from None

    @staticmethod
    def project(
        data: bytes,
        terms: list[str],
        names: set[str],
        cancelled: Event,
        *,
        path: Path | None = None,
        publication: str = "",
        clues: GedcomClues | None = None,
    ) -> SearchPage:
        """Project one complete snapshot without retaining downloaded tree bytes."""
        if (
            (path is None) != bool(publication)
            or not (terms or names)
            or (clues is not None and (path is None or terms))
        ):
            raise ValidationError(_INVALID)
        digest = sha256(data).hexdigest()
        families = _GedcomFamilies()
        positions: list[int] = []
        published: dict[int, _GedcomEntry] = {}
        family_names: dict[int, str] = {}
        years: set[int] = set()
        labels: dict[int, bytes] = {}
        for position, identifier, candidates, facts in GedcomSearch._people(
            data, cancelled, families, publication
        ):
            if publication and identifier in families.people:
                family_names[position] = candidates[0]
            if clues:
                if clues.years and not clues.years.isdisjoint(_event_years(facts)):
                    years.add(position)
                if clues.relatives and identifier in families.people:
                    labels[position] = sha256(normal(candidates[0]).encode()).digest()
            normalised = {normal(candidate) for candidate in candidates}
            if terms:
                if not any(all(term in name for term in terms) for name in normalised):
                    continue
            elif not normalised.intersection(names):
                continue
            if publication:
                published[position] = identifier, candidates, facts
            else:
                positions.append(position)
        offsets = families.offsets(cancelled)
        if path is None:
            snapshot = PublicationMatches(
                publication,
                digest,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                tuple(
                    (
                        person,
                        tuple(
                            (role, family_names[relative])
                            for role, relative in offsets.get(position, ())
                        ),
                    )
                    for position, person in published.items()
                ),
            )
            return snapshot.load(0, cancelled)
        total = len(positions)
        matches = tuple(positions)
        groups = (
            clues.groups(matches, years, offsets, labels, cancelled) if clues else {}
        )
        hits = _gedcom_page(
            data,
            digest,
            matches[:GEDCOM_PAGE_SIZE],
            offsets,
            cancelled,
        )
        if not groups and total <= GEDCOM_PAGE_SIZE:
            return SearchPage(hits, total, 0, None)
        index = GedcomIndex(path, digest, matches, offsets, groups)
        following = GEDCOM_PAGE_SIZE if total > GEDCOM_PAGE_SIZE else None
        return SearchPage(hits, total, 0, following, gedcom=index)

    @staticmethod
    def _check_header(fields: _GedcomFields) -> None:
        """Require an explicit supported version and compatible character set."""
        versions, charsets = [], []
        parent = ""
        for level, tag, value in fields:
            if level == 1:
                parent = tag
                if tag == "CHAR":
                    charsets.append(value.upper())
            elif level == 2 and parent == "GEDC" and tag == "VERS":
                versions.append(value)
        if versions == ["5.5.1"] and charsets == ["UTF-8"]:
            return
        if (
            len(versions) == 1
            and re.fullmatch(r"7\.0(?:\.[0-9]+)?", versions[0])
            and charsets in ([], ["UTF-8"])
        ):
            return
        raise ValueError


@dataclass(frozen=True)
class GedcomBranch:
    """An in-memory name index for one user-selected, screened GEDCOM snapshot."""

    path: Path = field(repr=False)
    digest: str = field(repr=False)
    offsets: dict[bytes, tuple[int, ...]] = field(repr=False)
    dated_offsets: dict[bytes, tuple[int, ...]] = field(
        default_factory=dict, repr=False
    )
    families: _FamilyOffsets = field(default_factory=dict, repr=False)
    relative_keys: dict[int, bytes] = field(default_factory=dict, repr=False)
    year_offsets: dict[bytes, tuple[int, ...]] = field(default_factory=dict, repr=False)

    @staticmethod
    def keys(names: tuple[str, ...]) -> set[bytes]:
        """Index exact names, not substrings, blank names or inferred identities."""
        return {
            sha256(value.encode("utf-8")).digest()
            for name in names
            if (value := normal(name))
        }

    @classmethod
    def dated_keys(
        cls, names: tuple[str, ...], facts: tuple[HintFact, ...]
    ) -> Iterator[bytes]:
        """Bind each name to a single unambiguous year for the same kind of event."""
        keys = cls.keys(names)
        for suffix in _event_years(facts):
            for key in keys:
                yield sha256(key + suffix).digest()

    @classmethod
    def load(cls, path: Path, cancelled: Event) -> GedcomBranch:
        """Read each eligible record once without sending local names to a worker."""
        if cancelled.is_set():
            raise ValidationError(_("Search cancelled."))
        data = _local_snapshot(path, MAX_GEDCOM_BYTES)
        offsets: dict[bytes, list[int]] = {}
        dated: dict[bytes, list[int]] = {}
        years: dict[bytes, list[int]] = {}
        families = _GedcomFamilies()
        relative_keys: dict[int, bytes] = {}
        for position, identifier, names, facts in GedcomSearch._people(
            data, cancelled, families
        ):
            if identifier in families.people:
                relative_keys[position] = sha256(normal(names[0]).encode()).digest()
            keys = cls.keys(names)
            for key in keys:
                offsets.setdefault(key, []).append(position)
            for suffix in _event_years(facts):
                years.setdefault(sha256(suffix).digest(), []).append(position)
                for key in keys:
                    dated.setdefault(sha256(key + suffix).digest(), []).append(position)
        return cls(
            path,
            sha256(data).hexdigest(),
            {key: tuple(values) for key, values in offsets.items()},
            {key: tuple(values) for key, values in dated.items()},
            families.offsets(cancelled),
            relative_keys,
            {key: tuple(values) for key, values in years.items()},
        )

    def matches(self, names: tuple[str, ...]) -> bool:
        """Test membership without materialising a list for every namesake."""
        return any(key in self.offsets for key in self.keys(names))

    def shares_year(self, names: tuple[str, ...], facts: tuple[HintFact, ...]) -> bool:
        """Flag a reason to compare records, not an identity or agreement on all dates."""
        return any(key in self.dated_offsets for key in self.dated_keys(names, facts))

    def can_check_other_names(self, facts: tuple[HintFact, ...]) -> bool:
        """Rule out impossible searches before reading local family names on GTK."""
        return bool(self.families) and any(
            sha256(suffix).digest() in self.year_offsets
            for suffix in _event_years(facts)
        )

    def shortlist(self, names: tuple[str, ...], clues: GedcomClues) -> GedcomShortlist:
        """Prepare a worker request without retaining the selected names or person."""
        keys = frozenset(self.keys(names))
        if not keys:
            raise ValidationError(_("Select a person with a name."))
        return GedcomShortlist(self, keys, clues)

    def relative_matches(
        self, names: tuple[str, ...], relatives: tuple[tuple[str, str], ...]
    ) -> Iterator[int]:
        """Require both names and the relative's role on the same eligible person."""
        expected = _relative_keys(relatives)
        if not expected:
            return
        for key in self.keys(names):
            for position in self.offsets.get(key, ()):
                if any(
                    (role, self.relative_keys.get(neighbour)) in expected
                    for role, neighbour in self.families.get(position, ())
                ):
                    yield position

    def review(
        self,
        names: tuple[str, ...],
        *,
        shared_year: tuple[HintFact, ...] | None = None,
        shared_relative: tuple[tuple[str, str], ...] | None = None,
    ) -> GedcomIndex:
        """Merge alternate-name hits in file order and recheck bytes on every page."""
        if shared_year is not None:
            positions = {
                position
                for key in self.dated_keys(names, shared_year)
                for position in self.dated_offsets.get(key, ())
            }
            if not positions:
                raise ValidationError(
                    _("No shared birth or death year. Review all name matches instead.")
                )
        else:
            positions = {
                position
                for key in self.keys(names)
                for position in self.offsets.get(key, ())
            }
        if shared_relative is not None:
            positions.intersection_update(self.relative_matches(names, shared_relative))
            if not positions:
                raise ValidationError(
                    _(
                        "No shared relative name and role. Review all name matches instead."
                    )
                )
        if not positions:
            raise ValidationError(_("No matching name. Check the person and file."))
        return GedcomIndex(
            self.path, self.digest, tuple(sorted(positions)), self.families
        )


@dataclass(frozen=True, repr=False)
class GedcomShortlist:
    """Resolve chart clues from screened offsets, not a second whole-file parse."""

    branch: GedcomBranch
    keys: frozenset[bytes]
    clues: GedcomClues

    def load(self, cancelled: Event) -> SearchPage:
        """Start with exact names, including an empty page before any wider review."""
        if cancelled.is_set():
            raise ValidationError(_("Search cancelled."))
        names: set[int] = set()
        years: set[int] = set()
        for key in self.keys:
            names.update(self.branch.offsets.get(key, ()))
        for suffix in self.clues.years:
            years.update(self.branch.year_offsets.get(sha256(suffix).digest(), ()))
        positions = tuple(sorted(names))
        groups = self.clues.groups(
            positions, years, self.branch.families, self.branch.relative_keys, cancelled
        )
        if not positions and not groups:
            _checked_gedcom(self.branch.path, self.branch.digest)
            return SearchPage((), 0, 0, None)
        index = GedcomIndex(
            self.branch.path,
            self.branch.digest,
            positions,
            self.branch.families,
            groups,
        )
        return index.load(0, cancelled)


def _publication_person(publication: str, row: dict[str, Any]) -> SearchHit:
    """Compare only named, dated deaths with a matching public listing path."""
    identifier = _text(row["id"], 100)
    link = _text(row["url"])
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]+", identifier)
        or not re.fullmatch(
            r"https://www\.genealogieonline\.nl/[A-Za-z0-9_-]+/"
            + re.escape(identifier)
            + r"\.php",
            link,
        )
        or any(
            flag in row
            for flag in ("private", "living", "restricted", "is_living", "is_private")
        )
    ):
        raise ValueError
    fields: _GedcomFields = [(1, "NAME", _text(row["gedcom_name"], 256))]
    for event, tag in (("birth", "BIRT"), ("death", "DEAT")):
        fields.append((1, tag, ""))
        for suffix, claim in (("date", "DATE"), ("place", "PLAC")):
            value = _text(row.get(event + "_" + suffix), 256)
            if value:
                fields.append((2, claim, value))
    names, facts = _gedcom_person(fields)
    return _hit(
        "Genealogy Online",
        f"{publication}:{identifier}",
        link,
        identifier,
        names,
        facts,
    )


def _publication_page(
    payload: object, collection: str, offset: int
) -> tuple[list[object], int, bool]:
    """Validate the provider's page envelope, not a guessed number of rows per page."""
    try:
        if not isinstance(payload, list) or len(payload) != 1:
            raise ValueError
        page = payload[0]
        if not isinstance(page, dict) or "error" in page:
            raise ValueError
        rows = page[collection]
        number = _number(page["page"])
        pages = _number(page["total_pages"])
        total = _number(page["total_count"])
        if (
            number != 1 + offset // PAGE_SIZE
            or not isinstance(rows, list)
            or len(rows) != _number(page["count"])
            or len(rows) > min(100, total)
            or (total and (not rows or not number <= pages <= total))
            or (not total and (offset or pages > 1))
            or (pages == 1 and len(rows) != total)
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ValidationError(_INVALID) from None
    return rows, total, number < pages


@dataclass(frozen=True)
class PublicationOptions:
    """A transient list of publication IDs and titles, never a list of people."""

    choices: tuple[tuple[str, str], ...] = field(repr=False)
    total: int


def load_publications(access: CatalogueKey, cancelled: Event) -> PublicationOptions:
    """Read the authorised list once, without using any returned link or tree data."""
    if access.method not in _PUBLICATION_PATHS:
        raise ValidationError(_INVALID)
    payload = _request_json(_PUBLICATION_LIST, [], cancelled, access=access)
    rows, total, _more = _publication_page(payload, "publications", 0)
    choices: dict[str, str] = {}
    try:
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError
            identifier = _number(row["id"])
            title = _text(row["title"])
            if (
                not 1 <= identifier <= 2147483647
                or not title
                or str(identifier) in choices
            ):
                raise ValueError
            choices[str(identifier)] = title
    except (KeyError, ValueError, TypeError):
        raise ValidationError(_INVALID) from None
    return PublicationOptions(tuple(choices.items()), total)


def _publication_people(publication: str, payload: Any, offset: int) -> SearchPage:
    """Withhold duplicate identifiers before screening eligible publication rows."""
    rows, total, more = _publication_page(payload, "individuals", offset)
    counts = Counter(
        row["id"]
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("id"), str)
    )
    hits = []
    for row in rows:
        try:
            if isinstance(row, dict) and counts[row["id"]] == 1:
                hits.append(_publication_person(publication, row))
        except (ValueError, KeyError, TypeError):
            continue
    following = offset + PAGE_SIZE if more and offset < MAX_OFFSET else None
    return SearchPage(tuple(hits), total, len(rows) - len(hits), following)


def _archive_event_date(event: object, match: bool) -> str:
    """Preserve a document's date precision without inferring a personal event."""
    if event is None or event == "":
        return ""
    if match and isinstance(event, str):
        if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?", event):
            raise ValueError
        date.fromisoformat(event + "-01" * (2 - event.count("-")))
        return event
    if not isinstance(event, dict):
        raise ValueError
    year, month, day = (_number(event.get(key, 0)) for key in ("year", "month", "day"))
    if not (year or month or day):
        return ""
    if not year or (day and not month):
        raise ValueError
    date(year, month or 1, day or 1)
    return (
        f"{year:04d}"
        + (f"-{month:02d}" if month else "")
        + (f"-{day:02d}" if day else "")
    )


def _archive_hit(row: dict[str, Any], match: bool) -> SearchHit:
    """Archive event time and place may describe a relative, not the subject."""
    url = _text(row.get("uri" if match else "url"))
    link = _ARCHIVE_URL.fullmatch(url)
    if (
        not link
        or ("archive_code" in row and row["archive_code"] != link[1])
        or ("identifier" in row and row["identifier"] != link[2])
    ):
        raise ValueError
    key = identifier = f"{link[1]}:{link[2]}"
    details = [_text(row.get(key)) for key in ("archive", "sourcetype", "eventtype")]
    name = ""
    if not match:
        name = _text(row.get("personname"))
        role = _text(row.get("relationtype"))
        participant = _text(row.get("pid"))
        identifier += "/" + (participant or fingerprint([name, role]))
        details.append(role)
    details.append(_archive_event_date(row.get("eventdate"), match))
    places = row.get("eventplace")
    if isinstance(places, list):
        if len(places) > 32 or not all(isinstance(place, str) for place in places):
            raise ValueError
        details.extend(dict.fromkeys(_text(place) for place in places))
    else:
        details.append(_text(places))
    title = " · ".join(filter(None, details)) or key
    return _hit("Open Archives", identifier, url, title, (name,) if name else ())


def _transcription_text(value: object, maximum: int) -> str:
    """Preserve line breaks and tabs without rendering other control characters."""
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    if _CONTROL.search(text.replace("\n", "").replace("\t", "")):
        raise ValueError
    return text


def _transcription_hit(row: dict[str, Any], requested: str = "") -> SearchHit:
    """Keep excerpts separate from identity claims and persistent citation titles."""
    identifier = _text(row.get("id"), 256)
    url = _text(row.get("uri"))
    archive = row.get("source_archive")
    snippets = row.get("snippets", [])
    if (
        not _valid_page_id(identifier)
        or row["id"] != identifier
        or url != _TRANSCRIPTION_SITE + identifier
        or row["uri"] != url
        or (requested and requested != identifier)
        or not isinstance(archive, dict)
        or not isinstance(snippets, list)
        or len(snippets) > 5
    ):
        raise ValueError
    details = [_text(archive.get("name"))]
    for key in ("archive_number", "inventory_number"):
        section = row.get(key)
        if section is not None:
            if not isinstance(section, dict):
                raise ValueError
            details.extend((_text(section.get("nr")), _text(section.get("title"))))
    details.append(_text(row.get("page")))
    title = " · ".join(filter(None, details)) or identifier
    if requested:
        project = _text(row.get("project"), 150)
        text = _transcription_text(row.get("transcript"), 128 * 1024)
        if not text.strip():
            raise ValueError
        return replace(
            _hit(
                "Open Archives",
                "transcription/" + identifier,
                url,
                title,
                version=fingerprint([title, url, project, text]),
            ),
            transcript=text,
            project=project,
        )
    excerpts = tuple(
        _transcription_text(fragment, 2048)
        .replace("<em>", "")
        .replace("</em>", "")
        .strip()
        for fragment in snippets
    )
    return _hit(
        "Open Archives",
        "transcription/" + identifier,
        url,
        title,
        excerpts=tuple(filter(None, excerpts)),
    )


def _check_transcription_filters(params: dict[str, str], payload: Any) -> None:
    """Do not present a broader search as a selected inventory or year range."""
    for key in (
        "archive_code",
        "archive_number",
        "inventory_number",
        "year_start",
        "year_end",
    ):
        if key not in params:
            continue
        query = payload.get("query") if isinstance(payload, dict) else None
        value = query.get(key) if isinstance(query, dict) else None
        if key in ("year_start", "year_end"):
            matches = type(value) is int and value == int(params[key])
        else:
            matches = value == params[key]
        if not matches:
            raise ValidationError(
                _("Open Archives did not confirm the selected transcription filters.")
            )


def _archive_rows(value: object) -> list[dict[str, Any]]:
    """Accept the single-object and repeated-element forms of an A2A field."""
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    if not isinstance(value, list) or len(value) > 256:
        raise ValueError
    if not all(isinstance(item, dict) for item in value):
        raise ValueError
    return value


def _archive_field(row: dict[str, Any], key: str, field: str) -> str:
    """Read a nested string without guessing among multiple possible values."""
    value = row.get(key)
    if value is None:
        return ""
    if not isinstance(value, dict):
        raise ValueError
    return _text(value.get(field))


def _archive_index(
    payload: dict[str, Any], group: str, key: str
) -> dict[str, dict[str, Any]]:
    """Reject ambiguous person and event references rather than merging rows."""
    result: dict[str, dict[str, Any]] = {}
    for row in _archive_rows(payload.get(group)):
        identifier = _text(row.get(key), 128)
        if not identifier or identifier in result:
            raise ValueError
        result[identifier] = row
    return result


def _participant(
    key: str, identifier: str, row: dict[str, Any], source: str, roles: list[str]
) -> SearchHit | None:
    """Use person-level claims only. A witness does not inherit the event date."""
    name = " ".join(
        filter(
            None,
            (
                _archive_field(row, "PersonName", field)
                for field in (
                    "PersonNameFirstName",
                    "PersonNamePrefixLastName",
                    "PersonNameLastName",
                )
            ),
        )
    )
    if not name:
        return None
    facts = []
    for event in ("Birth", "Death"):
        place = _archive_field(row, event + "Place", "Place")
        literal = _archive_field(row, event + "Date", "LiteralDate")
        if place:
            facts.append(HintFact(event.lower() + ":place", place))
        if literal:
            facts.append(HintFact(event.lower() + ":date", literal))
    profession = _text(row.get("Profession"))
    if profession:
        facts.append(HintFact("occupation", profession))
    return _hit(
        "Open Archives",
        key + "/participant/" + identifier,
        "https://www.openarchieven.nl/" + key,
        " · ".join(filter(None, [source, *roles])) or key,
        (name,),
        tuple(facts),
    )


def parse_participants(key: str, payload: Any) -> SearchPage:
    """Resolve record roles by key and preserve the distinction between people."""
    try:
        match = _ARCHIVE_KEY.fullmatch(key)
        if not match or not isinstance(payload, dict) or "error_code" in payload:
            raise ValueError
        source = payload.get("Source")
        if not isinstance(source, dict) or "Person" not in payload:
            raise ValueError
        guid = _text(source.get("RecordGUID"), 256).strip("{}")
        record = _text(source.get("RecordIdentifier"), 256)
        if match[2].casefold() not in (guid.casefold(), record.casefold()):
            raise ValueError
        reference = " · ".join(
            filter(
                None,
                (
                    _archive_field(source, "SourceReference", field)
                    for field in (
                        "InstitutionName",
                        "Collection",
                        "RegistryNumber",
                        "DocumentNumber",
                    )
                ),
            )
        )
        people = _archive_index(payload, "Person", "@pid")
        events = _archive_index(payload, "Event", "@eid")
        roles: dict[str, list[str]] = {identifier: [] for identifier in people}
        for relation in _archive_rows(payload.get("RelationEP")):
            person = _text(relation.get("PersonKeyRef"), 128)
            event = events[_text(relation.get("EventKeyRef"), 128)]
            context = (
                _text(relation.get("RelationType")),
                _text(event.get("EventType")),
                _archive_field(event, "EventDate", "LiteralDate"),
                _archive_field(event, "EventPlace", "Place"),
            )
            roles[person].append(" · ".join(filter(None, context)))
        hits = []
        for identifier, row in people.items():
            hit = _participant(key, identifier, row, reference, roles[identifier])
            if hit is not None:
                hits.append(hit)
        return SearchPage(tuple(hits), len(people), len(people) - len(hits), None)
    except (ValueError, TypeError, KeyError):
        raise ValidationError(_INVALID) from None


def load_participants(key: str, cancelled: Event) -> SearchPage:
    """Request only the selected archive and record identifiers, not a person."""
    if not _ARCHIVE_KEY.fullmatch(key):
        raise ValidationError(_INVALID)
    return search_records(SearchQuery("archive_record", key), 0, cancelled)


def _geni_events(profile: dict[str, Any]) -> tuple[HintFact, ...]:
    """Keep public event precision without treating ranges as exact dates."""
    facts = []
    for kind in ("birth", "death"):
        event = profile.get(kind)
        if event is None:
            continue
        if not isinstance(event, dict):
            raise ValueError
        location = event.get("location")
        if location is not None:
            if not isinstance(location, dict):
                raise ValueError
            parts = (
                _text(location.get(field), 128)
                for field in ("place_name", "city", "county", "state", "country")
            )
            place = ", ".join(dict.fromkeys(filter(None, parts)))
            if place:
                facts.append(HintFact(kind + ":place", place))
        value = event.get("date")
        if value is None:
            continue
        if not isinstance(value, dict):
            raise ValueError
        if not value.get("year") or value.get("range") or value.get("end_year"):
            continue
        year = _number(value["year"])
        month = _number(value.get("month", 0))
        day = _number(value.get("day", 0))
        circa = value.get("circa", False)
        if type(circa) is not bool or (day and not month) or year > 9999:
            raise ValueError
        date(year, month or 1, day or 1)
        text = f"{year:04d}"
        if month:
            text += f"-{month:02d}"
        if day:
            text += f"-{day:02d}"
        if circa:
            text = _("About %s") % text
        facts.append(HintFact(kind + ":date", text, None if circa else (year, year)))
    return tuple(facts)


def _geni_hit(identifier: str, payload: Any) -> SearchHit:
    """Accept only the requested public, explicitly deceased Geni profile."""
    if (
        not _GENI_ID.fullmatch(identifier)
        or not isinstance(payload, dict)
        or "error" in payload
        or payload.get("id") != "profile-" + identifier
    ):
        raise ValidationError(_INVALID)
    if payload.get("public") is not True or payload.get("is_alive") is not False:
        raise ValidationError(
            _("Only public Geni profiles explicitly marked deceased can be reviewed.")
        )
    try:
        name = _text(payload.get("name"), 256).strip()
        url = _text(payload.get("profile_url"))
    except ValueError:
        raise ValidationError(_INVALID) from None
    public_id = payload.get("guid")
    link = re.fullmatch(
        r"https://www\.geni\.com/people/([^/?#\\\s]+)/([1-9][0-9]{0,19})/?", url
    )
    if (
        not name
        or not link
        or link[1].lower().replace("%2e", ".") in (".", "..")
        or link[2] not in (identifier, public_id)
    ):
        raise ValidationError(_INVALID)
    try:
        facts = _geni_events(payload)
    except (ValueError, OverflowError):
        raise ValidationError(_INVALID) from None
    return _hit("Geni", "profile-" + identifier, url, name, (name,), facts)


def _geni_candidates(payload: Any) -> SearchPage:
    """Screen one bounded name search without following provider-supplied links."""
    if not isinstance(payload, dict) or "error" in payload:
        raise ValidationError(_INVALID)
    page = payload.get("page", 1)
    rows = payload.get("results")
    if (
        type(page) is not int
        or page != 1
        or not isinstance(rows, list)
        or len(rows) > PAGE_SIZE
    ):
        raise ValidationError(_INVALID)
    hits: dict[str, SearchHit] = {}
    seen: set[str] = set()
    for row in rows:
        identity = row.get("id") if isinstance(row, dict) else None
        if not isinstance(identity, str) or not identity.startswith("profile-"):
            continue
        if identity in seen:
            hits.pop(identity, None)
            continue
        seen.add(identity)
        try:
            hits[identity] = _geni_hit(identity.removeprefix("profile-"), row)
        except ValidationError:
            continue
    return SearchPage(tuple(hits.values()), len(rows), len(rows) - len(hits), None)


def _wiki_response(payload: Any) -> dict[str, Any]:
    """Accept one successful action and never expose provider error text."""
    if not isinstance(payload, list) or len(payload) != 1:
        raise ValueError
    result = payload[0]
    if (
        not isinstance(result, dict)
        or _number(result.get("status"))
        or "error" in result
    ):
        raise ValueError
    return result


def _wiki_hit(row: dict[str, Any]) -> SearchHit:
    """Never reconstruct withheld profiles or turn approximate dates into facts."""
    if (
        not isinstance(row, dict)
        or "redirectedFrom" in row
        or _number(row.get("Privacy")) not in (50, 60)
    ):
        raise ValueError
    for flag in (
        row.get("IsLiving"),
        row.get("IsRedirect", 0),
        row.get("do_not_display", 0),
    ):
        if flag != "0" and (type(flag) is not int or flag != 0):
            raise ValueError
    profile = _text(row.get("Name"), 148)
    identifier = _number(row["Id"])
    if not identifier or profile != row["Name"] or not _WIKI_ID.fullmatch(profile):
        raise ValueError
    url = "https://www.wikitree.com/wiki/" + quote(profile, safe="")
    first, last = _text(row.get("FirstName")), _text(row.get("LastNameAtBirth"))
    names = (first + " " + last,) if first and last else ()
    status = row.get("DataStatus") or {}
    if not isinstance(status, dict):
        raise ValueError
    facts = []
    for event in ("Birth", "Death"):
        key = event + "Date"
        value = _text(row.get(key))
        if value and value != "0000-00-00":
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError
            year, month, day = map(int, value.split("-"))
            if day and not month:
                raise ValueError
            date(year, month or 1, day or 1)
            precision = _text(status.get(key))
            years = (year, year) if precision == "certain" else None
            if precision:
                value += " (" + precision + ")"
            facts.append(HintFact(event.lower() + ":date", value, years))
        place = _text(row.get(event + "Location"))
        if place:
            facts.append(HintFact(event.lower() + ":place", place))
    return _hit("WikiTree", str(identifier), url, profile, names, tuple(facts))


def _wiki_profile(key: str, payload: Any) -> SearchPage:
    """Bind an exact lookup to both returned names, without following merges."""
    try:
        result = _wiki_response(payload)
        hit = _wiki_hit(result["profile"])
        if result.get("page_name") != key or hit.title != key:
            raise ValueError
        return SearchPage((hit,), 1, 0, None)
    except (ValueError, TypeError, KeyError):
        raise ValidationError(
            _("No matching public, non-living profile could be verified for this ID.")
        ) from None


# -------------------------------------------------------------------------
# WikiRelatives
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class WikiRelatives:
    """Request one relationship group, retaining the numeric identity locally."""

    key: str
    identifier: str
    group: str

    def load(self, cancelled: Event) -> SearchPage:
        """Send a public WikiTree ID only, never a local person or earlier query."""
        if (
            not _WIKI_ID.fullmatch(self.key)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", self.identifier)
            or (self.group not in _WIKI_GROUPS and self.group not in _WIKI_BRANCHES)
        ):
            raise ValidationError(_INVALID)
        if self.group in _WIKI_BRANCHES:
            payload = _request_json(
                _WIKI_API,
                [
                    ("action", "getPeople"),
                    ("appId", "GrampsDesktopResearch"),
                    ("keys", self.key),
                    ("fields", _WIKI_FIELDS + ",Father,Mother"),
                    (self.group.lower(), str(_WIKI_BRANCHES[self.group])),
                    ("limit", "100"),
                ],
                cancelled,
            )
            return self.parse(payload)
        payload = _request_json(
            _WIKI_API,
            [
                ("action", "getRelatives"),
                ("appId", "GrampsDesktopResearch"),
                ("keys", self.key),
                ("fields", _WIKI_FIELDS),
                ("get" + self.group, "1"),
            ],
            cancelled,
        )
        return self.parse(payload)

    def parse(self, payload: Any) -> SearchPage:
        """Reject a changed anchor; review each public relative independently."""
        try:
            if self.group in _WIKI_BRANCHES:
                return self._branch(payload)
            items = _wiki_response(payload)["items"]
            if not isinstance(items, list) or len(items) != 1:
                raise ValueError
            item = items[0]
            if not isinstance(item, dict) or self.group not in _WIKI_GROUPS:
                raise ValueError
            person = item["person"]
            anchor = _wiki_hit(person)
            if (
                item["key"] != self.key
                or item["user_name"] != self.key
                or str(_number(item["user_id"])) != self.identifier
                or anchor.title != self.key
                or anchor.record.identifier != self.identifier
            ):
                raise ValueError
            rows = person[self.group]
            if rows == []:
                rows = {}
            if not isinstance(rows, dict) or len(rows) > 50:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise ValidationError(_INVALID) from None
        hits = []
        names = {self.key}
        for identifier, row in rows.items():
            try:
                hit = _wiki_hit(row)
            except (ValueError, TypeError, KeyError):
                continue
            if (
                identifier != hit.record.identifier
                or identifier == self.identifier
                or hit.title in names
            ):
                continue
            names.add(hit.title)
            hits.append(hit)
        return SearchPage(tuple(hits), len(rows), len(rows) - len(hits), None)

    def _branch(self, payload: Any) -> SearchPage:
        """Follow only explicit parent links between eligible, unmerged profiles."""
        if not isinstance(payload, list) or len(payload) != 1:
            raise ValueError
        result = payload[0]
        if (
            not isinstance(result, dict)
            or "error" in result
            or result.get("status") != ""
        ):
            raise ValueError
        keys, people = result["resultByKey"], result["people"]
        if not isinstance(keys, dict) or set(keys) != {self.key}:
            raise ValueError
        anchor = keys[self.key]
        if (
            isinstance(anchor, dict)
            and isinstance(anchor.get("status"), str)
            and anchor["status"].strip()
            and not anchor.get("Id")
            and people in ([], {})
        ):
            raise ValidationError(
                _(
                    "WikiTree could not return this branch. Check the profile ID "
                    "and whether the profile is public. No records were added."
                )
            )
        if (
            not isinstance(anchor, dict)
            or anchor.get("status", "") != ""
            or str(_number(anchor["Id"])) != self.identifier
            or anchor.get("Name", self.key) != self.key
            or not isinstance(people, dict)
            or len(people) > 100
        ):
            raise ValueError
        eligible: dict[str, SearchHit] = {}
        names: set[str] = set()
        for identifier, row in people.items():
            try:
                hit = _wiki_hit(row)
            except (ValueError, TypeError, KeyError):
                continue
            if identifier != hit.record.identifier:
                continue
            if hit.title in names:
                raise ValueError
            names.add(hit.title)
            eligible[identifier] = hit
        if eligible[self.identifier].title != self.key:
            raise ValueError
        links: dict[str, list[str]] = {}
        for child in eligible:
            for role in ("Father", "Mother"):
                parent = people[child].get(role)
                if type(parent) is not int or str(parent) not in eligible:
                    continue
                source, target = (
                    (child, str(parent))
                    if self.group == "Ancestors"
                    else (str(parent), child)
                )
                links.setdefault(source, []).append(target)
        visited = {self.identifier}
        generation = [self.identifier]
        hits = []
        for _level in range(_WIKI_BRANCHES[self.group]):
            following = []
            for relative in generation:
                for identifier in links.get(relative, []):
                    if identifier not in visited:
                        visited.add(identifier)
                        hits.append(eligible[identifier])
                        following.append(identifier)
            generation = following
        total = len(people) - 1
        return SearchPage(tuple(hits), total, total - len(hits), None)


def _library_hit(row: dict[str, Any]) -> SearchHit:
    """Use Library item locators only; catalogue titles are not person names."""
    url = _text(row.get("url"))
    title = _text(row.get("title"), 1024)
    link = re.fullmatch(r"https://www\.loc\.gov/(item|resource)/([\w.-]+)/?", url)
    if not link or link[2] in (".", "..") or not title:
        raise ValueError
    return _hit("Library of Congress", link[1] + "/" + link[2], url, title)


def _discovery_hit(row: dict[str, Any]) -> SearchHit:
    """Link a Discovery catalogue reference, not a scan or an inferred event."""
    identifier = _text(row.get("id"))
    title = " · ".join(
        filter(
            None,
            (
                _text(row.get(key), 1024)
                for key in ("reference", "title", "coveringDates")
            ),
        )
    )
    if not title or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", identifier):
        raise ValueError
    return _hit(
        "The National Archives (UK)",
        identifier,
        "https://discovery.nationalarchives.gov.uk/details/r/" + identifier,
        title,
    )


def _internet_archive_hit(row: dict[str, Any]) -> SearchHit:
    """Construct a canonical item link, never a media download URL."""
    identifier = _text(row.get("identifier"))
    title = _text(row.get("title"), 1024)
    if not title or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", identifier):
        raise ValueError
    return _hit(
        "Internet Archive",
        identifier,
        "https://archive.org/details/" + identifier,
        title,
    )


def _digitalnz_hit(row: dict[str, Any], papers: bool) -> SearchHit:
    """Credit the partner and prefer DigitalNZ's click-through over outside links."""
    identifier = _number(row.get("id"))
    title = _text(row.get("title"), 1024)
    collection = row.get("collection", [])
    if (
        not identifier
        or not title
        or (
            papers
            and (not isinstance(collection, list) or "Papers Past" not in collection)
        )
    ):
        raise ValueError
    partners = row.get("content_partner") or []
    if not isinstance(partners, list):
        partners = [partners]
    credit = ", ".join(_text(partner) for partner in partners[:5])
    url = _text(row.get("source_url"))
    if not re.fullmatch(
        r"https://(?:api\.|www\.)?digitalnz\.org/(?:v3/)?records/"
        + str(identifier)
        + r"/(?:source|source_url)/?",
        url,
    ):
        url = "https://digitalnz.org/records/" + str(identifier)
    return _hit(
        "DigitalNZ", str(identifier), url, " · ".join(filter(None, (credit, title)))
    )


def _riksarkivet_hit(row: dict[str, Any]) -> SearchHit:
    """Use the archive's HTML link and distinguish children from other participants."""
    identifier = _text(row["id"])
    kind = _text(row["objectType"])
    caption = _text(row["caption"], 1024)
    metadata = row.get("metadata", {})
    link = _text(row["_links"]["html"], 2048)
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
        or kind not in ("Record", "RecordSet", "Agent", "Topography", "Register")
        or not caption
        or not isinstance(metadata, dict)
        or not re.fullmatch(
            r"https://sok\.riksarkivet\.se/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+/?",
            link,
        )
    ):
        raise ValueError
    details = [
        _text(metadata.get("referenceCode")),
        caption,
        _text(metadata.get("date")),
        _text(metadata.get("parish")),
    ]
    child = ""
    if kind == "Register" and row.get("type") == "BirthRecord":
        child = _text(metadata.get("childsName"))
    return _hit(
        "Riksarkivet",
        f"{kind}/{identifier}",
        link,
        " · ".join(filter(None, details)),
        (child,) if child else (),
    )


def _finna_hit(row: dict[str, Any]) -> SearchHit:
    """Credit the catalogue institutions without merging related editions."""
    identifier = _text(row["id"])
    title = _text(row["title"], 1024)
    institutions = row.get("institutions", [])
    if (
        not re.fullmatch(r"[\w-]+\.[\w.:-]+", identifier)
        or not title
        or not isinstance(institutions, list)
    ):
        raise ValueError
    credits = [_text(item["translated"]) for item in institutions[:5]]
    return _hit(
        "Finna",
        identifier,
        "https://www.finna.fi/Record/" + quote(identifier, safe=""),
        " · ".join(filter(None, (title, *credits))),
    )


def _trove_hit(row: dict[str, Any]) -> SearchHit:
    """Display the newspaper and issue, never a purported personal event."""
    identifier = str(row["id"])
    if not re.fullmatch(r"[1-9][0-9]{0,18}", identifier) or row.get("status"):
        raise ValueError
    newspaper = _text(row["title"]["title"])
    heading = _text(row.get("heading"), 1024)
    issue = _text(row.get("date"), 10)
    locator = "https://nla.gov.au/nla.news-article" + identifier
    if (
        not newspaper
        or not heading
        or (issue and date.fromisoformat(issue).isoformat() != issue)
        or (row.get("identifier") and row["identifier"] != locator)
    ):
        raise ValueError
    return _hit(
        "Trove",
        identifier,
        locator,
        " · ".join(filter(None, (newspaper, issue, heading))),
    )


def _nara_hit(row: dict[str, Any]) -> SearchHit:
    """Require the archival description and search hit to identify one item."""
    record = row["_source"]["record"]
    identifier = str(_number(record["naId"]))
    title = _text(record["title"], 1024)
    if identifier == "0" or identifier != row["_id"] or not title:
        raise ValueError
    return _hit(
        "US National Archives",
        identifier,
        "https://catalog.archives.gov/id/" + identifier,
        title,
    )


def _sru_field(parent: Any, name: str) -> str:
    """Read exactly one simple element, refusing duplicates and nested markup."""
    nodes = parent.findall(_SRU + name)
    if len(nodes) != 1 or len(nodes[0]):
        raise ValueError
    return _text(nodes[0].text, 32)


def _gallica_records(body: bytes, offset: int) -> tuple[list[Any], int]:
    """Read a bounded UTF-8 SRU page without DTDs, external data or recovery."""
    if (
        gallica_unavailable()
        or not isinstance(body, bytes)
        or len(body) > MAX_RESPONSE
        or b"\x00" in body
        or b"<!DOCTYPE" in body
        or not body.lstrip().startswith((b"<", b"\xef\xbb\xbf<"))
    ):
        raise ValueError
    parser = etree.XMLParser(
        encoding="UTF-8",
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        huge_tree=False,
        recover=False,
        remove_comments=True,
        remove_pis=True,
    )
    try:
        root = etree.fromstring(body, parser=parser)
    except etree.XMLSyntaxError:
        raise ValueError from None
    if (
        root.tag != _SRU + "searchRetrieveResponse"
        or root.getroottree().docinfo.doctype
        or _sru_field(root, "version") != "1.2"
        or root.find(_SRU + "diagnostics") is not None
        or root.find(".//{http://www.loc.gov/zing/srw/diagnostic/}diagnostic")
        is not None
    ):
        raise ValueError
    count = _sru_field(root, "numberOfRecords")
    if not re.fullmatch(r"[0-9]{1,19}", count):
        raise ValueError
    total = _number(int(count))
    containers = root.findall(_SRU + "records")
    if not containers and not total and not offset:
        return [], 0
    if len(containers) != 1:
        raise ValueError
    records = containers[0]
    if len(records) > PAGE_SIZE or (not len(records) and (offset or total)):
        raise ValueError
    for position, record in enumerate(records, offset + 1):
        if record.tag != _SRU + "record" or (
            (offset or record.find(_SRU + "recordPosition") is not None)
            and _sru_field(record, "recordPosition") != str(position)
        ):
            raise ValueError
    if (
        total > offset + len(records)
        and root.find(_SRU + "nextRecordPosition") is not None
        and _sru_field(root, "nextRecordPosition") != str(offset + len(records) + 1)
    ):
        raise ValueError
    return list(records), total


def _gallica_hit(record: Any) -> SearchHit:
    """Keep only a Dublin Core title and one unambiguous Gallica document ARK."""
    if record.find(_SRU + "recordPacking") is not None and (
        _sru_field(record, "recordPacking") != "xml"
    ):
        raise ValueError
    (data,) = record.findall(_SRU + "recordData")
    (notice,) = data.findall(_OAI_DC)
    title = notice.find(_DC + "title")
    if title is None or len(title) or not (label := _text(title.text, 1024)):
        raise ValueError
    identifiers = {
        match[1]
        for node in notice.findall(_DC + "identifier")
        if not len(node) and (match := _GALLICA_ARK.fullmatch(_text(node.text)))
    }
    (identifier,) = identifiers
    return _hit(
        "Gallica · BnF",
        identifier,
        "https://gallica.bnf.fr/ark:/12148/" + identifier,
        label,
    )


def _portal_hit(row: dict[str, Any], method: str) -> SearchHit:
    """Keep archival dates descriptive and compare only explicit person names."""
    internal = _text(row["id"], 128)
    repository = _text(row.get("repository")) or _text(row.get("repositoryCode"))
    if not repository or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", internal):
        raise ValueError
    names: tuple[str, ...] = ()
    if method == "ape_names":
        identifier = "EAC-CPF:" + internal
        entries = row["nameEntries"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= 50:
            raise ValueError
        aliases = tuple(dict.fromkeys(filter(None, map(_text, entries))))
        entity = _text(row.get("entityType"), 80)
        if entity.casefold() == "person":
            names = aliases
        heading = aliases[0]
        context = entity, _text(row.get("existDates")), _text(row.get("recordId"))
    else:
        identifier = "EAD:" + internal
        heading = _text(row.get("unitTitle"), 1024) or _text(
            row.get("findingAidTitle"), 1024
        )
        if not heading:
            raise ValueError
        context = (
            _text(row.get("docType")),
            _text(row.get("unitDate")),
            _text(row.get("unitId")) or _text(row.get("findingAidNo")),
        )
    title = " · ".join(filter(None, (repository, heading, *context)))
    return _hit("Archives Portal Europe", identifier, "APE " + identifier, title, names)


def _dpla_hit(row: dict[str, Any]) -> SearchHit:
    """Read the projected title and institution, never external object URLs."""
    identifier = row["id"]
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise ValueError
    titles = row["sourceResource.title"]
    title = _text(titles[0] if isinstance(titles, list) else titles, 1024)
    provider = row["dataProvider"]
    credit = _text(provider["name"] if isinstance(provider, dict) else provider)
    if not title or not credit:
        raise ValueError
    return _hit(
        "DPLA", identifier, "https://dp.la/item/" + identifier, credit + " · " + title
    )


def _europeana_hit(row: dict[str, Any]) -> SearchHit:
    """Credit the contributing institution and build a fixed-host item link."""
    identifier = _text(row["id"])
    titles = row["title"]
    partners = row["dataProvider"]
    if (
        not re.fullmatch(r"/[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9._~-]*", identifier)
        or not isinstance(titles, list)
        or not isinstance(partners, list)
    ):
        raise ValueError
    title = _text(titles[0], 1024)
    credit = ", ".join(filter(None, (_text(name) for name in partners[:5])))
    if not title or not credit:
        raise ValueError
    return _hit(
        "Europeana",
        identifier,
        "https://www.europeana.eu/item" + identifier,
        credit + " · " + title,
    )


def parse_page(
    method: str, payload: Any, offset: int = 0, *, cursor: str = ""
) -> SearchPage:
    """Reject invalid envelopes; count individual unverifiable hits separately."""
    next_cursor = ""
    try:
        if (
            type(offset) is not int
            or not 0 <= offset <= MAX_OFFSET
            or offset % PAGE_SIZE
            or (method == "match" and offset)
            or (method not in ("wiki", "gallica") and not isinstance(payload, dict))
        ):
            raise ValueError
        if method == "gallica":
            rows, total = _gallica_records(payload, offset)
        elif method in _APE_RESULTS:
            total = _number(payload["totalResults"])
            rows = payload[_APE_RESULTS[method]]
            pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
            if (
                "error" in payload
                or _number(payload["startIndex"]) != offset
                or _number(payload["totalPages"]) != pages
                or (not rows and total > offset)
                or any(
                    key in payload
                    for other, key in _APE_RESULTS.items()
                    if other != method
                )
            ):
                raise ValueError
        elif method == "trove":
            categories = payload["category"]
            if not isinstance(categories, list) or len(categories) != 1:
                raise ValueError
            category = categories[0]
            data = category["records"]
            if (
                category["code"] != "newspaper"
                or not isinstance(data, dict)
                or data.get("s") != (cursor or "*")
                or "error" in payload
            ):
                raise ValueError
            total = _number(data["total"])
            rows = data.get("article", []) if not total else data["article"]
            next_cursor = _text(data.get("nextStart"))
        elif method == "nara":
            data = payload["body"]["hits"]
            total = _number(data["total"]["value"])
            rows = data["hits"]
            if "error" in payload or payload.get("statusCode", 200) != 200:
                raise ValueError
            if rows and isinstance(rows[-1], dict):
                sort = rows[-1].get("sort")
                if (
                    isinstance(sort, list)
                    and sort
                    and str(sort[0]) == rows[-1].get("_id")
                ):
                    next_cursor = str(sort[0])
        elif method == "dpla":
            if (
                "error" in payload
                or _number(payload["start"]) != offset + 1
                or _number(payload["limit"]) != PAGE_SIZE
            ):
                raise ValueError
            rows, total = payload["docs"], _number(payload["count"])
        elif method == "europeana":
            if payload.get("success") is not True or "error" in payload:
                raise ValueError
            total = _number(payload["totalResults"])
            rows = payload.get("items", []) if not total else payload["items"]
            if _number(payload["itemsCount"]) != len(rows):
                raise ValueError
        elif method == "wiki":
            data = _wiki_response(payload)
            if _number(data["start"]) != offset:
                raise ValueError
            rows, total = data["matches"], _number(data["total"])
        elif method in ARCHIVE_EVENTS or method in (
            "archives",
            "match",
            "transcriptions",
        ):
            if "error_code" in payload:
                raise ValueError
            query = payload.get("query", {})
            if not isinstance(query, dict) or _number(query.get("start", 0)) != offset:
                raise ValueError
            data = payload["response"]
            if not isinstance(data, dict):
                raise ValueError
            total = _number(data["number_found"])
            rows = data.get("docs", []) if not total else data["docs"]
        elif method == "library":
            rows, total = payload["results"], _number(payload["pagination"]["total"])
            if (
                _number(payload["pagination"].get("current", 1))
                != 1 + offset // PAGE_SIZE
            ):
                raise ValueError
        elif method == "riksarkivet":
            rows, total = payload["items"], _number(payload["totalHits"])
            if _number(payload["offset"]) != offset or _number(payload["hits"]) != len(
                rows
            ):
                raise ValueError
        elif method == "finna":
            if payload.get("status") != "OK" or "error" in payload:
                raise ValueError
            rows, total = payload["records"], _number(payload["resultCount"])
        elif method == "discovery":
            rows, total = payload["records"], _number(payload["count"])
        elif method == "archive":
            data = payload["response"]
            if (
                _number(payload["responseHeader"]["status"])
                or _number(data["start"]) != offset
            ):
                raise ValueError
            rows, total = data["docs"], _number(data["numFound"])
        elif method in ("digitalnz", "paperspast"):
            data = payload["search"]
            if _number(data["page"]) != 1 + offset // PAGE_SIZE:
                raise ValueError
            rows, total = data["results"], _number(data["result_count"])
        else:
            raise ValueError
        if (
            not isinstance(rows, list)
            or len(rows) > max(0, total - offset)
            or len(rows) > (1000 if method == "match" else PAGE_SIZE)
        ):
            raise ValueError
    except (KeyError, ValueError, TypeError, IndexError):
        raise ValidationError(_INVALID) from None
    hits: dict[str, SearchHit] = {}
    for row in rows:
        if method != "gallica" and not isinstance(row, dict):
            continue
        try:
            if method == "gallica":
                hit = _gallica_hit(row)
            elif method in _APE_RESULTS:
                hit = _portal_hit(row, method)
            elif method == "trove":
                hit = _trove_hit(row)
            elif method == "nara":
                hit = _nara_hit(row)
            elif method == "dpla":
                hit = _dpla_hit(row)
            elif method == "europeana":
                hit = _europeana_hit(row)
            elif method == "wiki":
                hit = _wiki_hit(row)
            elif method == "library":
                hit = _library_hit(row)
            elif method == "discovery":
                hit = _discovery_hit(row)
            elif method == "riksarkivet":
                hit = _riksarkivet_hit(row)
            elif method == "finna":
                hit = _finna_hit(row)
            elif method == "archive":
                hit = _internet_archive_hit(row)
            elif method in ("digitalnz", "paperspast"):
                hit = _digitalnz_hit(row, method == "paperspast")
            elif method == "transcriptions":
                hit = _transcription_hit(row)
            else:
                hit = _archive_hit(row, method == "match")
        except (IndexError, KeyError, ValueError, TypeError, OverflowError):
            continue
        hits.setdefault(hit.record.identifier, hit)
    following = offset + PAGE_SIZE
    more = method != "match" and len(rows) == PAGE_SIZE and following < total
    if method in _APE_RESULTS:
        more = bool(rows) and following < total
    if method in _CURSORS:
        more = (
            more
            and next_cursor != cursor
            and bool(_CURSORS[method].fullmatch(next_cursor))
        )
    more = more and following <= MAX_OFFSET
    return SearchPage(
        tuple(hits.values()),
        total,
        len(rows) - len(hits),
        following if more else None,
        next_cursor if more else "",
    )


# -------------------------------------------------------------------------
# _NoRedirects
# -------------------------------------------------------------------------
class _NoRedirects(HTTPErrorProcessor):
    """Return the original status without redirecting or negotiating credentials."""

    def https_response(self, request: Request, response: Any) -> Any:
        """Leave even non-success responses to the bounded reader."""
        return response


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject ambiguous identifiers and status flags."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _retry_delay(value: str | None) -> float:
    """Honour a provider's delay or HTTP date, with a one-minute minimum."""
    if value:
        if re.fullmatch(r"[0-9]{1,12}", value):
            return max(60.0, float(value))
        try:
            until = parsedate_to_datetime(value)
            return max(60.0, (until - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    return 60.0


def _decode_json(body: bytes) -> Any:
    """Keep duplicate-key rejection common to all JSON providers."""
    return json.loads(body.decode("utf-8"), object_pairs_hook=_unique_fields)


def _read(response: HTTPResponse, cancelled: Event, deadline: float) -> Any:
    """Read JSON for the separate FamilySearch and Family Echo transports."""
    return _decode_json(_read_body(response, cancelled, deadline))


def _read_body(
    response: HTTPResponse,
    cancelled: Event,
    deadline: float,
    *,
    limit: int = MAX_RESPONSE,
) -> bytes:
    """Bound the uncompressed body even if the server omits a length."""
    if response.status == 429:
        raise ValidationError(_("The service is limiting requests. Try again later."))
    if response.status != 200:
        raise ValidationError(_("Search failed (HTTP %d).") % response.status)
    if response.getheader("Content-Encoding", "identity").lower() != "identity":
        raise ValidationError(_INVALID)
    body = bytearray()
    while not cancelled.is_set():
        if monotonic() > deadline:
            raise TimeoutError
        chunk = response.read1(32768)
        if not chunk:
            return bytes(body)
        body.extend(chunk)
        if len(body) > limit:
            if limit == MAX_GEDCOM_BYTES:
                raise ValidationError(
                    _(
                        "This publication exceeds the 8 MiB preview limit. No file was saved."
                    )
                )
            raise ValidationError(_("Response too large. Narrow your search."))
    raise ValidationError(_("Search cancelled."))


def search_records(
    query: SearchQuery,
    offset: int,
    cancelled: Event,
    *,
    access: CatalogueKey | None = None,
) -> SearchPage:
    """Submit one explicitly requested page, with process-wide host throttling."""
    params = query.parameters(offset)
    if (access is None and query.method in KEYED_METHODS) or (
        access is not None
        and (
            access.method != query.method
            or access.value in query.terms
            or access.value in query.publication
            or any(access.value in value for value in params.values())
        )
    ):
        raise ValidationError(_("Check the API key and the selected service."))
    endpoint = _ENDPOINTS[query.method]
    if query.method in _PUBLICATION_PATHS:
        endpoint = _publication_path(query.method, query.publication)
    if query.method == "genealogy_online":
        if access is None:
            raise ValidationError(_INVALID)
        data = _request_body(endpoint, list(params.items()), cancelled, access=access)
        if access.value.encode("ascii") in data:
            raise ValidationError(_INVALID)
        return GedcomSearch.project(
            data,
            normal(query.terms).split(),
            set(),
            cancelled,
            publication=query.publication,
        )
    if query.method == "geni":
        endpoint += query.terms
    pairs = list(params.items())
    if query.method in ("archive", "finna"):
        pairs = [
            (key, field)
            for key, value in pairs
            for field in (value.split(",") if key in ("fl[]", "field[]") else [value])
        ]
    if query.method == "gallica":
        return parse_page("gallica", _request_body(endpoint, pairs, cancelled), offset)
    payload = _request_json(endpoint, pairs, cancelled, access=access)
    if query.method == "match" and isinstance(payload, dict):
        echo = payload.get("query", {})
        if not isinstance(echo, dict) or echo.get("name", query.terms) != query.terms:
            raise ValidationError(_INVALID)
        year = echo.get("birthyear", query.birth)
        if type(year) not in (str, int) or str(year) != query.birth:
            raise ValidationError(_INVALID)
    if query.method == "transcriptions":
        _check_transcription_filters(params, payload)
    if query.method == "transcription_page":
        try:
            if not isinstance(payload, dict) or "error_code" in payload:
                raise ValueError
            hit = _transcription_hit(payload, params["id"])
        except (KeyError, TypeError, ValueError):
            raise ValidationError(
                _(
                    "Open Archives did not return a readable transcription for this page ID."
                )
            ) from None
        return SearchPage((hit,), 1, 0, None)
    if query.method == "publication_people":
        return _publication_people(query.publication, payload, offset)
    if query.method == "archive_record":
        if isinstance(payload, dict) and "error_code" in payload:
            raise ValidationError(
                _(
                    "Open Archives could not supply this record. Check the archive and record identifiers."
                )
            )
        return parse_participants(
            params["archive"] + ":" + params["identifier"], payload
        )
    if query.method == "geni":
        return SearchPage((_geni_hit(query.terms, payload),), 1, 0, None)
    if query.method == "geni_search":
        return _geni_candidates(payload)
    if query.method == "wiki_id":
        return _wiki_profile(query.terms, payload)
    page = parse_page(query.method, payload, offset, cursor=query.cursor)
    if query.method == "archives" and query.archive_code:
        visible = tuple(
            hit
            for hit in page.hits
            if (hit.archive_key.partition(":")[0] == query.archive_code)
            != query.exclude_archive
        )
        return replace(
            page, hits=visible, omitted=page.omitted + len(page.hits) - len(visible)
        )
    return page


def _request_json(
    endpoint: str,
    pairs: list[tuple[str, str]],
    cancelled: Event,
    *,
    access: CatalogueKey | None = None,
) -> Any:
    """Reject duplicate JSON fields and credentials reflected by a catalogue."""
    body = _request_body(endpoint, pairs, cancelled, access=access)
    try:
        payload = _decode_json(body)
        if access is not None:
            if access.method == "europeana" and isinstance(payload, dict):
                payload.pop("apikey", None)
            if json.dumps(access.value)[1:-1] in json.dumps(
                payload, ensure_ascii=False
            ):
                raise ValidationError(_INVALID)
        return payload
    except (RecursionError, ValueError):
        raise ValidationError(_INVALID) from None


def _request_body(
    endpoint: str,
    pairs: list[tuple[str, str]],
    cancelled: Event,
    *,
    access: CatalogueKey | None = None,
) -> bytes:
    """Share request limits between catalogue searches and explicit record reads."""
    library = endpoint == _ENDPOINTS["library"]
    gallica = endpoint == _ENDPOINTS["gallica"]
    portal = endpoint in (_ENDPOINTS["ape_names"], _ENDPOINTS["ape_records"])
    directory = endpoint == _PUBLICATION_LIST
    publication = directory or endpoint.startswith(_PUBLICATIONS)
    download = publication and endpoint.endswith("/gedcom")
    data = None
    address = endpoint
    media = "application/xml" if gallica else "application/json"
    if publication:
        if access is None or access.method not in _PUBLICATION_PATHS:
            raise ValidationError(_INVALID)
        if directory:
            if pairs:
                raise ValidationError(_INVALID)
        elif endpoint != _publication_path(
            access.method, endpoint.removeprefix(_PUBLICATIONS).partition("/")[0]
        ):
            raise ValidationError(_INVALID)
        if download:
            if pairs != [("gzip", "0")]:
                raise ValidationError(_INVALID)
            media = "text/plain"
    if portal:
        if access is None:
            raise ValidationError(_INVALID)
        media = _APE_MEDIA
        fields = dict(pairs)
        data = json.dumps(
            {
                "query": fields["query"],
                "startIndex": int(fields["startIndex"]),
                "count": int(fields["count"]),
            },
            ensure_ascii=False,
        ).encode("utf-8")
    elif pairs:
        address += "?" + urlencode(pairs)
    request = Request(
        address,
        data=data,
        headers={
            "User-Agent": "GrampsDesktopResearch/7 (+https://gramps-project.org/)",
            "Accept": media,
            "Accept-Encoding": "identity",
        },
    )
    if portal:
        request.add_header("Content-Type", _APE_MEDIA)
    if access is not None:
        if access.method == "geni":
            if not re.fullmatch(
                re.escape(_ENDPOINTS["geni"]) + _GENI_ID.pattern, endpoint
            ):
                raise ValidationError(_INVALID)
        elif not publication and endpoint != _ENDPOINTS[access.method]:
            raise ValidationError(_INVALID)
        header_value = (
            "Bearer " if access.method in _BEARER_METHODS else ""
        ) + access.value
        request.add_unredirected_header(_KEY_HEADERS[access.method], header_value)
    with _LOCK:
        now = monotonic()
        remaining = _NEXT.get(request.host, 0) - now
        if remaining > 0:
            raise ValidationError(
                _("Search temporarily paused. Seconds remaining: %d") % ceil(remaining)
            )
        if cancelled.is_set():
            raise ValidationError(_("Search cancelled."))
        _NEXT[request.host] = now + (6.1 if gallica else 3.1 if library else 0.5)
    try:
        with build_opener(_NoRedirects()).open(request, timeout=8) as response:
            if response.status == 429:
                delay = (
                    3600.0
                    if library
                    else _retry_delay(response.getheader("Retry-After"))
                )
                with _LOCK:
                    _NEXT[request.host] = max(_NEXT[request.host], monotonic() + delay)
            if (
                access is not None
                and access.method in ("geni", "geni_search")
                and response.status in (400, 401, 403)
            ):
                raise ValidationError(
                    _(
                        "Geni refused this request. Check the search fields, access token and profile permissions."
                    )
                )
            if directory and response.status in (400, 401, 403, 404):
                raise ValidationError(
                    _(
                        "Genealogy Online could not list your publications. Check your token and basic read access, or enter the publication ID manually."
                    )
                )
            if publication and response.status in (400, 401, 403, 404):
                raise ValidationError(
                    _(
                        "Genealogy Online could not provide this publication. Check your publication ID, access token and download permissions."
                    )
                )
            if endpoint == _ENDPOINTS["transcription_page"] and response.status == 404:
                raise ValidationError(
                    _(
                        "Open Archives could not find that transcription. Check the page ID."
                    )
                )
            if access is not None and response.status in (401, 403):
                raise ValidationError(
                    _("Access refused. Check your API key and service permissions.")
                )
            if (gallica or portal) and response.status == 200:
                media_type = response.getheader("Content-Type", "")
                accepted = (_APE_MEDIA,) if portal else ("application/xml", "text/xml")
                if media_type.partition(";")[0].strip().lower() not in accepted:
                    raise ValidationError(_INVALID)
            return _read_body(
                response,
                cancelled,
                now + 20,
                limit=MAX_GEDCOM_BYTES if download else MAX_RESPONSE,
            )
    except (OSError, HTTPException):
        raise ValidationError(
            _("Could not reach the service securely. Try again later.")
        ) from None
    except (RecursionError, ValueError):
        raise ValidationError(_INVALID) from None
