#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
GWizard Multi-Archive Record Scan: check every person in the Family Tree against the
installed record sources (WikiTree, NARA, ...) and count how many likely
matches each source has, at three match levels.

Record sources
--------------
A record source is any object with the RecordSource interface. An addon
offers its sources to the scan by registering a GENERAL plugin in its
``.gpr.py`` with ``category="GWizardRecordSource"`` and ``load_on_reg=True``,
whose module has a ``load_on_reg(dbstate, uistate, plugin)`` function that
returns a list of sources. ``discover_sources()`` collects them, so the scan
needs no list of the sites it can search.

Request allowances
------------------
Some sites limit how many requests a key may make (NARA allows 10,000 a
month). A source can cap the online searches one scan may make on it
(``max_searches_per_scan``) and report how many requests it has left
(``requests_left``); the scanner stops searching that source when either
runs out and counts the people it left for the next scan in
``RecordScanner.deferred``. Saved results cost nothing and are always
shown. ``wants_search`` lets a source skip people it could not find
anyway (no dates, say) before a request is spent on them.

Threads
-------
Everything that reads the database (``build_scan_items``, the source's
``linked_key``) runs on the main thread. ``scan_item`` only calls the
source's ``search``/``lookup`` with what was read before, so a dialog can run
it in a worker thread while the window stays responsive.

This module has no GTK dependency; the window is in
gramps/gui/gwizard/gwizard_filemerge_recordscandialog.py.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import abc
import dataclasses
import datetime
import json
import logging
import os
import re
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.const import USER_DATA
from gramps.gen.lib import NameType, Person
from gramps.gen.types import (
    AnyHandle,
    CitationHandle,
    EventHandle,
    PersonGrampsID,
    PersonHandle,
)
from gramps.gen.gwizard.gwizard_base import (
    ALL_TIERS,
    RECORD_TIERS,
    RecordCandidate,
    RecordQuery,
    RecordScore,
    score_record,
    score_record_tier,
    surname_text,
)

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)

# The GENERAL plugin category record sources register under.
RECORD_SOURCE_CATEGORY = "GWizardRecordSource"

# Default threshold (percent) for counting a match.
DEFAULT_THRESHOLD = 70
# Years before an estimated death taken as the birth, when relatives only
# bound the death.
ESTIMATED_LIFESPAN = 70

# Scan outcomes for one person and source.
STATUS_OK = "ok"  # searched (or looked up), results stored
STATUS_LINKED = "linked"  # already linked; the linked record was looked up
STATUS_SKIPPED = "skipped"  # not searched: no surname, or the source declined
STATUS_ERROR = "error"  # the search failed
STATUS_CITED = "cited"  # not searched: the person already cites the source

# The outcomes that sent a request to the site (and count toward a source's
# allowance).
REQUEST_STATUSES = (STATUS_OK, STATUS_LINKED, STATUS_ERROR)

# SourceMatch.data key set by a source's lookup when the person's linked
# record was merged on the site into another: the match is the surviving
# record and the value is the linked key. The person's link is out of date
# (see merged_links and RecordSource.update_link).
MERGED_FROM = "merged_from"

# Why the scanner stopped searching a source (RecordScanner.stopped).
STOP_SCAN_LIMIT = "scan_limit"  # max_searches_per_scan reached
STOP_ALLOWANCE = "allowance"  # requests_left() ran out
STOP_THROTTLED = "throttled"  # the site said too many requests (HTTP 429)
STOP_SIGNED_OUT = "signed_out"  # the site wants the user to sign in again
STOP_UNAVAILABLE = "unavailable"  # the site is down (e.g. for maintenance)

# Waiting out a site that said too many requests: the wait used when the
# site gives none (doubled after each refusal in a row, up to the most),
# and the longest single wait, whatever the site asks.
THROTTLE_FIRST_WAIT = 60.0
THROTTLE_MAX_BACKOFF = 15 * 60.0
THROTTLE_MAX_WAIT = 60 * 60.0

# A site that does not answer (RecordSourceNoAnswer) is asked once more after
# this many seconds; after no answer for this many people in a row it is not
# asked again in the scan, so that it does not hold up the other sites.
NO_ANSWER_PAUSE = 5.0
MAX_UNANSWERED = 3
# HTTP answers of a server that is overloaded or down for the moment.
BUSY_STATUSES = (500, 502, 503, 504)

_CACHE_VERSION = 1


# ------------------------------------------------------------
#
# SourceMatch
#
# ------------------------------------------------------------
@dataclass
class SourceMatch:
    """
    One record a source found for a person.

    ``key`` identifies the record on its site (a WikiTree ID, a NARA NAID);
    ``data`` is whatever the source needs to open its merge window for it
    later, and must be JSON-serializable so it can be cached.
    """

    key: str
    label: str
    candidate: RecordCandidate
    url: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable form of the match."""
        return {
            "key": self.key,
            "label": self.label,
            "url": self.url,
            "data": self.data,
            "candidate": dataclasses.asdict(self.candidate),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SourceMatch:
        """Return a match from its to_dict() form."""
        cand = dict(raw.get("candidate") or {})
        for key in ("birth_years", "death_years"):
            if cand.get(key) is not None:
                cand[key] = (int(cand[key][0]), int(cand[key][1]))
        known = {f.name for f in dataclasses.fields(RecordCandidate)}
        candidate = RecordCandidate(**{k: v for k, v in cand.items() if k in known})
        return cls(
            key=str(raw.get("key") or ""),
            label=str(raw.get("label") or ""),
            candidate=candidate,
            url=str(raw.get("url") or ""),
            data=dict(raw.get("data") or {}),
        )


# ------------------------------------------------------------
#
# RecordSourceThrottled
#
# ------------------------------------------------------------
class RecordSourceThrottled(RuntimeError):
    """
    Raised by a source's ``search`` or ``lookup`` when the site refuses
    requests for being sent too many (HTTP 429). The scan then stops
    searching that source, instead of sending every remaining person a
    request that is refused too (which can keep the site refusing longer).

    ``retry_after`` is how many seconds the site asked to wait, or None.
    """

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        """Remember how long the site asked to wait."""
        super().__init__(message)
        self.retry_after = retry_after


# ------------------------------------------------------------
#
# RecordSourceSignedOut
#
# ------------------------------------------------------------
class RecordSourceSignedOut(RuntimeError):
    """
    Raised by a source's ``search`` or ``lookup`` when the site refuses
    every request until the user signs in again (an expired or rejected
    sign-in). The scan then stops searching that source at once, instead
    of sending each remaining person a request that is bound to fail;
    nothing is cached, so the next scan (after signing in) searches them.
    """


# ------------------------------------------------------------
#
# RecordSourceUnavailable
#
# ------------------------------------------------------------
class RecordSourceUnavailable(RecordSourceSignedOut):
    """
    Raised by a source's ``search`` or ``lookup`` when the site itself is
    down: a maintenance page instead of an answer, or "service
    unavailable". Handled like RecordSourceSignedOut (the source is stopped
    for the rest of the scan and nothing is cached) but reported as the
    site being down, so the people are searched again in a later scan.
    """


# ------------------------------------------------------------
#
# RecordSourceNoAnswer
#
# ------------------------------------------------------------
class RecordSourceNoAnswer(RuntimeError):
    """
    Raised by a source's ``search`` or ``lookup`` when the site gave no
    answer this time: it was too slow, could not be reached or was
    overloaded. The scan asks once more, then shows the person as an error;
    nothing is cached, so the next scan searches them again. A site that
    does not answer for MAX_UNANSWERED people in a row is stopped for the
    rest of the scan, like RecordSourceUnavailable.

    A source must raise this (or another error) when any one of its queries
    for a person fails, rather than go on to the next: a person is only
    "nothing found" when every query was answered.
    """


def is_no_answer(err: BaseException | None) -> bool:
    """
    Return whether an error means that the site gave no answer: a
    RecordSourceNoAnswer, or an error that is or was raised from a timeout
    or a failed connection.
    """
    kinds: tuple[type[BaseException], ...] = (
        RecordSourceNoAnswer,
        TimeoutError,
        ConnectionError,
    )
    try:
        import requests

        kinds += (requests.Timeout, requests.ConnectionError)
    except ImportError:
        pass
    seen: set[int] = set()
    while err is not None and id(err) not in seen:
        if isinstance(err, kinds):
            return True
        seen.add(id(err))
        err = err.__cause__ or err.__context__
    return False


def search_failure(
    title: str,
    status: int = 0,
    err: BaseException | None = None,
    until: datetime.datetime | None = None,
    message: str = "",
) -> RuntimeError:
    """
    Return the error to raise for a request a site did not answer properly,
    so that every archive's failures are handled alike.

    :param title: The site's name.
    :param status: The HTTP status it answered with, if it answered; 429
        also when the site asked for a pause that is still on.
    :param until: When the pause the site asked for ends, if known.
    :param message: Text for a failure that is not one of the known kinds.
    """
    if isinstance(
        err, (RecordSourceThrottled, RecordSourceSignedOut, RecordSourceNoAnswer)
    ):
        return err
    if status == 429:
        wait = None
        if isinstance(until, datetime.datetime):
            now = datetime.datetime.now(until.tzinfo)
            wait = max(1.0, (until - now).total_seconds())
        return RecordSourceThrottled(
            _("%s said too many requests.") % title, retry_after=wait
        )
    if status in BUSY_STATUSES:
        return RecordSourceNoAnswer(
            _("%(site)s is busy or down (HTTP %(status)d).")
            % {"site": title, "status": status}
        )
    if err is not None and is_no_answer(err):
        return RecordSourceNoAnswer(_("%s did not answer.") % title)
    if message:
        return RuntimeError(message)
    if status:
        return RuntimeError(
            _("%(site)s refused the search (HTTP %(status)d).")
            % {"site": title, "status": status}
        )
    return RuntimeError(
        _("The %(site)s search failed: %(error)s") % {"site": title, "error": err}
    )


def client_failure(client: Any, message: str) -> RuntimeError:
    """
    Return why a site client's latest search failed: its ``last_failure``
    (see search_failure), or a plain error with ``message``.
    """
    failure = getattr(client, "last_failure", None)
    return failure if isinstance(failure, RuntimeError) else RuntimeError(message)


# ------------------------------------------------------------
#
# RecordSourceNoAccess
#
# ------------------------------------------------------------
class RecordSourceNoAccess(RuntimeError):
    """
    Raised by a source's ``lookup`` when the site has the linked record but
    will not show it to the signed-in user (for example a private or
    restricted profile). Only that person is affected: the scan goes on,
    the person is shown as linked with no access, and the outcome is
    cached, so later scans do not ask again until the person changes.
    """


# ------------------------------------------------------------
#
# RecordSource
#
# ------------------------------------------------------------
class RecordSource(abc.ABC):
    """
    A site the Multi-Archive Record Scan can search for the people in the Family Tree.

    Subclasses set ``source_id`` (short, stable, used in the cache) and
    ``title`` (the column heading), and implement ``search``. ``search`` and
    ``lookup`` run in a worker thread and must not touch the database.
    """

    source_id: str = ""
    title: str = ""
    # Seconds to wait between two requests to the site.
    min_interval: float = 1.0
    # Whether the source can tell that a person is already linked to one of
    # its records (shows the "Linked" column).
    has_links: bool = False
    # Skip the search for a person who already cites one of the source's
    # records (see cited_keys), to save requests on sites with an allowance.
    skip_cited: bool = False
    # The score columns the scan shows for this source, from ALL_TIERS
    # (gwizard_base). A source whose records rarely have middle names or
    # birth years can show just TIER_SCORE.
    tiers: tuple[str, ...] = RECORD_TIERS
    # Extra text columns the scan shows for this source after its scores, as
    # (key, heading) pairs, such as (("state", "State"),). Each cell is
    # extra_text(key, query, best match) for the person, shown before any
    # scan too (the best match is then None).
    extra_columns: tuple[tuple[str, str], ...] = ()
    # Most online searches (or linked-record lookups) one scan may make on
    # this source; 0 means no limit. People left over are searched by the
    # next scan, as the ones already searched are then saved results.
    max_searches_per_scan: int = 0
    # Raise this when a change to search or lookup makes results saved by
    # earlier versions wrong; those are then searched again, while other
    # sources keep theirs.
    results_version: int = 0
    # Set True by a source whose searches use RecordQuery.other_givens, so a
    # person's results saved before those names were known are not used.
    searches_other_names: bool = False

    def available(self) -> tuple[bool, str]:
        """Return (whether the source can be used now, why not)."""
        return True, ""

    def extra_text(
        self, key: str, query: RecordQuery, match: SourceMatch | None
    ) -> str:
        """
        Return the text of one of the source's extra_columns for a person
        (``query``) and their best match (None before a scan or when nothing
        was found). Runs on the main thread: no network.
        """
        return ""

    def wants_search(self, query: RecordQuery) -> bool:
        """
        Return False for a person the source should not be searched for
        (too little to search with, or outside the site's records), so no
        request is spent on them. Runs in the worker thread.
        """
        return True

    def requests_left(self) -> int | None:
        """
        Return how many more requests the scan may send to the site now
        (its allowance left, less anything kept back for other windows), or
        None when the site has no allowance. Checked before each request,
        possibly from the worker thread, so it must be quick and safe.
        """
        return None

    def linked_key(self, db: Any, person: Person) -> str:
        """
        Return the key of the record the person is already linked to, or
        ''. Runs on the main thread, so it may read the person.
        """
        return ""

    def update_link(self, db: Any, person_handle: PersonHandle, key: str) -> bool:
        """
        Point the person's link at another record of the source (the one
        their linked record was merged into; see MERGED_FROM). Return True
        when the person was changed. Sources that cannot do so return
        False. Runs on the main thread.
        """
        return False

    def cited_keys(self, db: Any, person: Person) -> list[str]:
        """
        Return the keys of the source's records the person already cites
        (NARA NAIDs on the person's citations, say). A person may cite many.
        The scan hides these records from its results, as they are already
        in the tree. Runs on the main thread, so it may read the database.
        """
        return []

    @abc.abstractmethod
    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """Return the records on the site that may be this person."""

    def lookup(self, key: str) -> SourceMatch | None:
        """
        Return the linked record with this key, or None. Raise
        RecordSourceNoAccess when the site has the record but will not
        show it to the signed-in user.
        """
        return None

    def usage_text(self) -> str:
        """
        Return a short note on how much of the site's request allowance
        has been used (such as "1,234 of 10,000 queries used in November"),
        or '' when the source has no allowance to report. Called on the
        main thread, also while a scan runs, so it must be quick.
        """
        return ""

    def open_merge(
        self,
        dbstate: Any,
        uistate: Any,
        person_handle: PersonHandle,
        match: SourceMatch,
        parent: Any = None,
    ) -> bool:
        """
        Open the source's merge window for this record and person. Return
        True when the person may have changed (so the row is refreshed).
        """
        raise NotImplementedError

    def open_search(
        self,
        dbstate: Any,
        uistate: Any,
        person_handle: PersonHandle,
        parent: Any = None,
    ) -> bool:
        """
        Open the source's own search window for this person. Return True
        when the person may have changed.
        """
        raise NotImplementedError


def source_tiers(source: RecordSource) -> tuple[str, ...]:
    """Return the score columns to show for a source (see RecordSource.tiers)."""
    tiers = tuple(
        tier for tier in (getattr(source, "tiers", None) or ()) if tier in ALL_TIERS
    )
    return tiers or RECORD_TIERS


def discover_sources(plugin_manager: Any = None) -> list[RecordSource]:
    """
    Return the record sources installed addons register (see the module
    docstring), each once, in title order.

    A source registered by a plugin whose ``load_on_reg`` has not run yet
    (Gramps runs it only at start-up) is loaded here.
    """
    if plugin_manager is None:
        from gramps.gen.plug import BasePluginManager

        plugin_manager = BasePluginManager.get_instance()
    found: dict[str, RecordSource] = {}
    for pdata in plugin_manager.get_reg_general(category=RECORD_SOURCE_CATEGORY):
        items = getattr(pdata, "data", None) or []
        if not items:
            module = plugin_manager.load_plugin(pdata)
            loader = getattr(module, "load_on_reg", None) if module else None
            if loader is None:
                continue
            try:
                items = loader(None, None, pdata) or []
            except Exception:
                LOG.exception("Record source plugin %s failed to load", pdata.id)
                continue
        if not isinstance(items, (list, tuple)):
            items = [items]
        for item in items:
            source_id = getattr(item, "source_id", "")
            if source_id and callable(getattr(item, "search", None)):
                found.setdefault(source_id, item)
    return sorted(found.values(), key=lambda src: src.title.casefold())


# ------------------------------------------------------------
#
# Reading the Family Tree
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# ScanItem
#
# ------------------------------------------------------------
@dataclass
class ScanItem:
    """What the scan needs to know about one person, read up front."""

    handle: PersonHandle
    gramps_id: PersonGrampsID
    surname: str
    given: str
    birth_year: int | None
    death_year: int | None
    change: int
    query: RecordQuery
    links: dict[str, str] = field(default_factory=dict)
    # source id -> keys of that source's records the person already cites
    cited: dict[str, list[str]] = field(default_factory=dict)
    # Handles the person refers to (citations, events, families) that are
    # no longer in the Family Tree; Check and Repair removes them.
    missing: list[str] = field(default_factory=list)

    def sort_key(self) -> tuple[str, str, int]:
        """Surname, then given name, then birth year (unknown last)."""
        return (
            self.surname.casefold(),
            self.given.casefold(),
            self.birth_year or 9999,
        )

    def display_name(self) -> str:
        """Return "Surname, Given"."""
        if self.surname and self.given:
            return f"{self.surname}, {self.given}"
        return self.surname or self.given


def _event_year(db: Any, ref: Any) -> int | None:
    """Return the year of the event a reference points at, or None."""
    if not ref:
        return None
    try:
        event = db.get_event_from_handle(ref.ref)
    except Exception:
        return None
    if event is None:
        return None
    year = event.get_date_object().get_year()
    return year if year and year > 0 else None


def _vital_year(db: Any, person: Person, kind: str) -> int | None:
    """
    Return the birth (or death) year, falling back to a baptism or
    christening (burial or cremation) when there is none.
    """
    if kind == "birth":
        year = _event_year(db, person.get_birth_ref())
    else:
        year = _event_year(db, person.get_death_ref())
    if year:
        return year
    from gramps.gen.utils.db import get_birth_or_fallback, get_death_or_fallback

    getter = get_birth_or_fallback if kind == "birth" else get_death_or_fallback
    try:
        event = getter(db, person)
    except Exception:
        event = None
    if event is None:
        return None
    year = event.get_date_object().get_year()
    return year if year and year > 0 else None


def estimated_birth_year(db: Any, person: Person) -> int | None:
    """
    Return a birth year estimated from the person's relatives (parents,
    spouses, siblings, children) with Gramps' probably-alive rules, or None.
    """
    from gramps.gen.utils.alive import probably_alive_range

    try:
        birth, death, _explain, _relative = probably_alive_range(person, db)
    except Exception:
        LOG.debug("No birth estimate for %s", person.get_gramps_id(), exc_info=True)
        return None
    if birth is not None and birth.get_year() > 0:
        return int(birth.get_year())
    if death is not None and death.get_year() > 0:
        return int(death.get_year()) - ESTIMATED_LIFESPAN
    return None


# What people type for a surname they do not know, as is_surname compares it:
# lower case, with punctuation and brackets read as spaces. "na" is left out,
# as Na is a real surname ("n/a" is "n a" here).
PLACEHOLDER_SURNAMES = {
    "last name unknown",
    "lnu",
    "maiden name unknown",
    "missing surname",
    "mnu",
    "n a",
    "n n",
    "nn",
    "no last name",
    "no surname",
    "none",
    "not known",
    "surname unknown",
    "unidentified",
    "unk",
    "unkn",
    "unknown",
    "unknown last name",
    "unknown maiden name",
    "unknown surname",
    "unnamed",
}


def is_surname(text: str) -> bool:
    """
    Return whether text is a real surname: not blank, not only punctuation
    ("?", "___", "[--?--]") and not a placeholder such as "Unknown".
    """
    words = re.findall(r"[^\W_]+", str(text or "").casefold())
    return bool(words) and " ".join(words) not in PLACEHOLDER_SURNAMES


def married_surnames(db: Any, person: Person) -> list[str]:
    """
    Return the person's married surnames: those of Married Name alternate
    names and, for a woman, the surname of each husband. Placeholders such
    as "Unknown" are left out.
    """
    found: list[str] = []
    for alt_name in person.get_alternate_names():
        if int(alt_name.get_type()) == NameType.MARRIED:
            married = surname_text(alt_name).strip()
            if is_surname(married) and married not in found:
                found.append(married)
    if person.get_gender() != Person.FEMALE:
        return found
    for family_handle in person.get_family_handle_list():
        try:
            family = db.get_family_from_handle(family_handle)
        except Exception:
            continue
        husband_handle = family.get_father_handle() if family else None
        if not husband_handle or husband_handle == person.get_handle():
            continue
        husband = db.get_person_from_handle(husband_handle)
        if husband:
            married = surname_text(husband.get_primary_name()).strip()
            if is_surname(married) and married not in found:
                found.append(married)
    return found


def spouse_names(db: Any, person: Person) -> list[tuple[str, str]]:
    """
    Return the (first given name, surname) of each of the person's spouses,
    in the order of the person's families; spouses with no given name and
    no surname are left out.
    """
    found: list[tuple[str, str]] = []
    for family_handle in person.get_family_handle_list():
        try:
            family = db.get_family_from_handle(family_handle)
        except Exception:
            continue
        if family is None:
            continue
        partner_handle = (
            family.get_mother_handle()
            if family.get_father_handle() == person.get_handle()
            else family.get_father_handle()
        )
        if not partner_handle or partner_handle == person.get_handle():
            continue
        partner = db.get_person_from_handle(partner_handle)
        if partner is None:
            continue
        name = partner.get_primary_name()
        given = str(name.get_first_name() or "").split()
        entry = (given[0] if given else "", surname_text(name).strip())
        if any(entry) and entry not in found:
            found.append(entry)
    return found


def _person_places_and_tags(db: Any, person: Person) -> tuple[list[str], set[str]]:
    """Extract place strings and normalized event tags from a Gramps Person."""
    places: list[str] = []
    tags: set[str] = set()
    event_map = {
        "Immigration": "IMMI",
        "Naturalization": "NATU",
        "Census": "CENS",
        "Military Service": "MILITARY",
        "Residence": "RESI",
    }
    for ref in person.get_event_ref_list() or []:
        try:
            event = db.get_event_from_handle(ref.ref)
        except Exception:
            continue
        if event is None:
            continue
        etype = str(event.get_type() or "").strip()
        if etype in event_map:
            tags.add(event_map[etype])
        elif etype:
            tags.add(etype.upper())

        phandle = event.get_place_handle()
        if phandle:
            try:
                place = db.get_place_from_handle(phandle)
            except Exception:
                place = None
            if place is not None:
                from gramps.gen.display.place import displayer as place_displayer

                ptitle = (
                    place_displayer.display(db, place)
                    or place.get_title()
                    or place.get_name().get_value()
                )
                if ptitle and ptitle not in places:
                    places.append(str(ptitle))
    return places, tags


def _parent_given_names(db: Any, person: Person) -> tuple[str, str]:
    """Return the given names of the person's father and mother (main family)."""
    family_handle = person.get_main_parents_family_handle()
    family = db.get_family_from_handle(family_handle) if family_handle else None
    if family is None:
        return "", ""
    names = []
    for handle in (family.get_father_handle(), family.get_mother_handle()):
        parent = db.get_person_from_handle(handle) if handle else None
        given = parent.get_primary_name().get_first_name() if parent else ""
        names.append(str(given or "").strip())
    return names[0], names[1]


# A nickname written inside the given name: John "Jack", Mary (Polly) or
# John 'Jack'. An apostrophe inside or ending a name (D'Arcy, Gio') is not one.
_EMBEDDED_NICKNAME = re.compile(
    r"""["\u201c]([^"\u201c\u201d]*)["\u201d]|\(([^)]*)\)|(?<!\S)'([^']+)'(?!\S)"""
)
# Given names that stand for "not known", so are never searched.
PLACEHOLDER_GIVENS = {"baby", "child", "infant", "n/a", "none", "stillborn"}


def split_given_names(given: str) -> tuple[list[str], list[str]]:
    """
    Return (the given names, the nicknames written among them): 'John Q.
    "Jack"' gives (["John", "Q."], ["Jack"]). A name that is nothing but a
    nickname is kept as the given name.
    """
    text = str(given or "")
    nicknames = [
        next((part for part in match.groups() if part), "").strip()
        for match in _EMBEDDED_NICKNAME.finditer(text)
    ]
    words = _EMBEDDED_NICKNAME.sub(" ", text).split()
    if not words:
        return " ".join(nicknames).split(), []
    return words, [name for name in nicknames if name]


def other_given_names(person: Person) -> list[str]:
    """
    Return the other first names a person went by, likeliest on a record
    first: the first name of each alternate name, the nicknames (their field
    may list several) and the nicknames written in a given name, then the
    call name. The person's own first name, initials and placeholders such
    as "Unknown" are left out.
    """
    primary = person.get_primary_name()
    own, embedded = split_given_names(primary.get_first_name())
    alternates: list[str] = []
    nicknames = re.split(r"[,;/]", str(primary.get_nick_name() or "")) + embedded
    call_names = [str(primary.get_call_name() or "")]
    for name in person.get_alternate_names():
        words, embedded = split_given_names(name.get_first_name())
        alternates.extend(words[:1])
        nicknames += re.split(r"[,;/]", str(name.get_nick_name() or "")) + embedded
        call_names.append(str(name.get_call_name() or ""))
    seen = {own[0].casefold()} if own else set()
    found: list[str] = []
    for text in alternates + nicknames + call_names:
        cleaned = " ".join(re.sub(r"[\"\u201c\u201d()?]", " ", text).split()).strip(
            " .,'"
        )
        key = cleaned.casefold()
        if len(cleaned) < 2 or key in seen or not is_surname(cleaned):
            continue
        if key in PLACEHOLDER_GIVENS:
            continue
        seen.add(key)
        found.append(cleaned)
    return found


def query_for_person(db: Any, person: Person) -> RecordQuery:
    """
    Return the details a person is matched on: the first given name, the
    other given names as middle names, the other first names the person went
    by (see other_given_names), the birth surname followed by any
    married surnames, the birth and death years, the gender, the parents'
    given names (main family), the spouses' names, and the places and event
    types (as tags) from the person's events.
    """
    name = person.get_primary_name()
    given_names, _nicknames = split_given_names(name.get_first_name())
    surnames: list[str] = []
    birth_surname = surname_text(name).strip()
    if birth_surname:
        surnames.append(birth_surname)
    for married in married_surnames(db, person):
        if married not in surnames:
            surnames.append(married)
    gender = {Person.MALE: "male", Person.FEMALE: "female"}.get(person.get_gender(), "")
    birth_year = _vital_year(db, person, "birth")
    death_year = _vital_year(db, person, "death")
    estimate = None if birth_year or death_year else estimated_birth_year(db, person)
    places, tags = _person_places_and_tags(db, person)
    father, mother = _parent_given_names(db, person)
    return RecordQuery(
        given=given_names[0] if given_names else "",
        middle=" ".join(given_names[1:]),
        surnames=surnames,
        birth_year=birth_year,
        death_year=death_year,
        estimated_birth_year=estimate,
        gender=gender,
        father_first_name=father,
        mother_first_name=mother,
        spouses=spouse_names(db, person),
        places=places,
        tags=tags,
        surname_missing=not is_surname(birth_surname),
        other_givens=other_given_names(person),
    )


def missing_references(db: Any, person: Person) -> list[str]:
    """
    Return the handles the person refers to that are no longer in the
    Family Tree (dangling references, which Check and Repair removes): the
    person's families, the events of the person and of those families, and
    the citations of the person and of those events. Each handle is listed
    once.
    """
    missing: list[str] = []
    citation_handles: list[CitationHandle] = list(person.get_citation_list())
    event_handles: list[EventHandle] = [ref.ref for ref in person.get_event_ref_list()]
    for family_handle in dict.fromkeys(person.get_family_handle_list()):
        if not db.has_family_handle(family_handle):
            missing.append(str(family_handle))
            continue
        family = db.get_family_from_handle(family_handle)
        event_handles.extend(ref.ref for ref in family.get_event_ref_list())
    for event_handle in dict.fromkeys(event_handles):
        if not db.has_event_handle(event_handle):
            missing.append(str(event_handle))
            continue
        event = db.get_event_from_handle(event_handle)
        citation_handles.extend(event.get_citation_list())
    for citation_handle in dict.fromkeys(citation_handles):
        if not db.has_citation_handle(citation_handle):
            missing.append(str(citation_handle))
    return missing


def merged_links(scans: Iterable[PersonScan]) -> list[tuple[PersonScan, SourceMatch]]:
    """
    Return the linked people whose linked record the site has merged into
    another, as (their scan, the surviving record), in the order given.
    """
    found: list[tuple[PersonScan, SourceMatch]] = []
    for scan in scans:
        if scan.status != STATUS_LINKED or not scan.linked_key:
            continue
        for match in scan.matches:
            if match.data.get(MERGED_FROM) and match.key != scan.linked_key:
                found.append((scan, match))
                break
    return found


def missing_summary(items: Iterable[Any]) -> tuple[int, int]:
    """
    Return how many items (people, or citations: anything with a ``missing``
    list) have dangling references and how many different missing handles
    they refer to.
    """
    people = 0
    handles: set[AnyHandle] = set()
    for item in items:
        if item.missing:
            people += 1
            handles.update(item.missing)
    return people, len(handles)


def build_scan_items(
    db: Any,
    handles: Iterable[PersonHandle] | None = None,
    sources: Iterable[RecordSource] = (),
) -> list[ScanItem]:
    """
    Read the people to scan (all people when ``handles`` is None) and return
    them sorted by surname, given name and birth year. Must run on the main
    thread.
    """
    sources = list(sources)
    items: list[ScanItem] = []
    for handle in db.iter_person_handles() if handles is None else handles:
        person = db.get_person_from_handle(handle)
        if person is None:
            continue
        name = person.get_primary_name()
        query = query_for_person(db, person)
        links: dict[str, str] = {}
        cited: dict[str, list[str]] = {}
        for source in sources:
            if source.has_links:
                try:
                    key = source.linked_key(db, person)
                except Exception:
                    key = ""
                if key:
                    links[source.source_id] = key
            try:
                keys = list(source.cited_keys(db, person) or [])
            except Exception:
                LOG.warning("%s: could not read citations", source.title, exc_info=True)
                keys = []
            if keys:
                cited[source.source_id] = keys
        try:
            missing = missing_references(db, person)
        except Exception:
            LOG.warning("could not check references of %s", handle, exc_info=True)
            missing = []
        items.append(
            ScanItem(
                handle=PersonHandle(str(handle)),
                gramps_id=PersonGrampsID(str(person.get_gramps_id())),
                surname=surname_text(name).strip(),
                given=str(name.get_first_name() or "").strip(),
                birth_year=query.birth_year,
                death_year=query.death_year,
                change=int(person.get_change_time() or 0),
                query=query,
                links=links,
                cited=cited,
                missing=missing,
            )
        )
    items.sort(key=ScanItem.sort_key)
    return items


# ------------------------------------------------------------
#
# Scanning
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# PersonScan
#
# ------------------------------------------------------------
@dataclass
class PersonScan:
    """The outcome of scanning one person on one source."""

    source_id: str
    handle: PersonHandle
    status: str
    change: int = 0
    matches: list[SourceMatch] = field(default_factory=list)
    linked_key: str = ""
    error: str = ""
    scanned_at: float = 0.0
    # Set when the site refused the request for too many requests (see
    # RecordSourceThrottled). Not saved: such a scan is never cached.
    throttled: bool = False
    retry_after: float | None = None
    # Set when the site wants the user to sign in again (see
    # RecordSourceSignedOut). Not saved: such a scan is never cached.
    signed_out: bool = False
    # Set when the site is down (RecordSourceUnavailable; signed_out is set
    # too). Not saved.
    unavailable: bool = False
    # Set when the site gave no answer (see RecordSourceNoAnswer). Not saved:
    # such a scan is never cached.
    no_answer: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable form for the cache."""
        return {
            "status": self.status,
            "change": self.change,
            "linked_key": self.linked_key,
            "error": self.error,
            "scanned_at": self.scanned_at,
            "matches": [match.to_dict() for match in self.matches],
        }

    @classmethod
    def from_dict(
        cls, source_id: str, handle: PersonHandle, raw: dict[str, Any]
    ) -> PersonScan:
        """Return a scan from its to_dict() form."""
        return cls(
            source_id=source_id,
            handle=handle,
            status=str(raw.get("status") or STATUS_OK),
            change=int(raw.get("change") or 0),
            matches=[SourceMatch.from_dict(m) for m in raw.get("matches") or []],
            linked_key=str(raw.get("linked_key") or ""),
            error=str(raw.get("error") or ""),
            scanned_at=float(raw.get("scanned_at") or 0.0),
        )


# ------------------------------------------------------------
#
# RateLimiter
#
# ------------------------------------------------------------
class RateLimiter:
    """Keep at least ``min_interval`` seconds between calls to ``wait``."""

    def __init__(
        self,
        min_interval: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Set up the limiter; clock and sleep can be replaced in tests."""
        self.min_interval = max(0.0, float(min_interval))
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    def wait(self, cancel: threading.Event | None = None) -> None:
        """Sleep until the next call is allowed (in short steps, so a
        cancel is noticed)."""
        if self._last is not None:
            remaining = self._last + self.min_interval - self._clock()
            while remaining > 0:
                if cancel is not None and cancel.is_set():
                    return
                self._sleep(min(remaining, 0.1))
                remaining = self._last + self.min_interval - self._clock()
        self._last = self._clock()


def _wants_search(source: RecordSource, query: RecordQuery) -> bool:
    """Return source.wants_search(query); a failing check means "search"."""
    wants = getattr(source, "wants_search", None)
    if wants is None:
        return True
    try:
        return bool(wants(query))
    except Exception:
        LOG.warning("%s: wants_search failed", source.title, exc_info=True)
        return True


def has_surname(query: RecordQuery) -> bool:
    """
    Return whether the person has a surname of their own, other than a
    placeholder such as "Unknown" (see is_surname). People without one are
    skipped by every record source: a given name alone finds too many
    strangers to be worth a request, and so does a wife's given name with
    only her husband's surname.
    """
    if query.surname_missing:
        return False
    return any(is_surname(surname) for surname in query.surnames)


def skipped_scan(source_id: str, item: ScanItem) -> PersonScan:
    """Return a skipped scan of a person on a source."""
    return PersonScan(
        source_id, item.handle, STATUS_SKIPPED, item.change, scanned_at=time.time()
    )


def needs_request(source: RecordSource, item: ScanItem) -> bool:
    """
    Return whether scanning this person on this source would send a request
    to the site (a search or a linked-record lookup). Safe in a worker
    thread.
    """
    if not has_surname(item.query):
        return False
    if item.links.get(source.source_id, ""):
        return True
    if getattr(source, "skip_cited", False) and item.cited.get(source.source_id):
        return False
    if not item.query.has_name():
        return False
    return _wants_search(source, item.query)


def scan_item(source: RecordSource, item: ScanItem) -> PersonScan:
    """
    Search one source for one person. Safe to run in a worker thread: it
    only uses what build_scan_items read. Errors are returned, not raised.
    """
    if not has_surname(item.query):
        return skipped_scan(source.source_id, item)
    now = time.time()
    linked = item.links.get(source.source_id, "")
    try:
        if linked:
            try:
                match = source.lookup(linked)
            except RecordSourceNoAccess as err:
                LOG.info(
                    "%s will not show %s (linked to %s): %s",
                    source.title,
                    item.display_name(),
                    linked,
                    err,
                )
                return PersonScan(
                    source.source_id,
                    item.handle,
                    STATUS_LINKED,
                    item.change,
                    linked_key=linked,
                    error=str(err),
                    scanned_at=now,
                )
            matches = [match] if match is not None else []
            return PersonScan(
                source.source_id,
                item.handle,
                STATUS_LINKED,
                item.change,
                matches,
                linked_key=linked,
                scanned_at=now,
            )
        if getattr(source, "skip_cited", False) and item.cited.get(source.source_id):
            return PersonScan(
                source.source_id,
                item.handle,
                STATUS_CITED,
                item.change,
                scanned_at=now,
            )
        if not item.query.has_name() or not _wants_search(source, item.query):
            return PersonScan(
                source.source_id,
                item.handle,
                STATUS_SKIPPED,
                item.change,
                scanned_at=now,
            )
        matches = source.search(item.query)
    except RecordSourceThrottled as err:
        LOG.warning(
            "%s refused a request for %s: %s", source.title, item.display_name(), err
        )
        return PersonScan(
            source.source_id,
            item.handle,
            STATUS_ERROR,
            item.change,
            error=str(err),
            scanned_at=now,
            throttled=True,
            retry_after=err.retry_after,
        )
    except RecordSourceSignedOut as err:
        down = isinstance(err, RecordSourceUnavailable)
        if down:
            LOG.warning("%s is unavailable: %s", source.title, err)
        else:
            LOG.warning("%s needs signing in again: %s", source.title, err)
        return PersonScan(
            source.source_id,
            item.handle,
            STATUS_ERROR,
            item.change,
            error=str(err),
            scanned_at=now,
            signed_out=True,
            unavailable=down,
        )
    except Exception as err:
        LOG.warning("%s scan failed for %s: %s", source.title, item.display_name(), err)
        return PersonScan(
            source.source_id,
            item.handle,
            STATUS_ERROR,
            item.change,
            error=str(err),
            scanned_at=now,
            no_answer=is_no_answer(err),
        )
    return PersonScan(
        source.source_id,
        item.handle,
        STATUS_OK,
        item.change,
        list(matches),
        scanned_at=now,
    )


def pause_before_retry(cancel: threading.Event | None) -> bool:
    """
    Wait NO_ANSWER_PAUSE seconds before asking a site that gave no answer
    once more. Return False when the scan was cancelled meanwhile.
    """
    if cancel is None:
        time.sleep(NO_ANSWER_PAUSE)
        return True
    return not cancel.wait(NO_ANSWER_PAUSE)


def split_cited(
    matches: Iterable[SourceMatch], cited: Iterable[str]
) -> tuple[list[SourceMatch], list[SourceMatch]]:
    """
    Return (new matches, matches the person already cites), keeping the
    order of ``matches``.
    """
    known = {str(key) for key in cited}
    new: list[SourceMatch] = []
    old: list[SourceMatch] = []
    for match in matches:
        (old if match.key in known else new).append(match)
    return new, old


# ------------------------------------------------------------
#
# Scores
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# ScoredMatch
#
# ------------------------------------------------------------
@dataclass
class ScoredMatch:
    """A match with its full score and its score at each tier."""

    match: SourceMatch
    full: RecordScore
    tiers: dict[str, RecordScore | None]


# ------------------------------------------------------------
#
# TierCell
#
# ------------------------------------------------------------
@dataclass
class TierCell:
    """
    What one tier column shows for a person: how many matches reach the
    threshold, the best score (None when no match could be judged at this
    tier) and whether any match could be judged.
    """

    count: int
    best: float | None

    @property
    def judged(self) -> bool:
        """Whether any match had the parts this tier needs."""
        return self.best is not None


def score_matches(
    query: RecordQuery,
    matches: Iterable[SourceMatch],
    tiers: Iterable[str] = RECORD_TIERS,
) -> list[ScoredMatch]:
    """
    Score each match in full and at each of ``tiers`` (the source's score
    columns), best full score first.
    """
    tiers = tuple(tiers)
    scored = [
        ScoredMatch(
            match,
            score_record(query, match.candidate),
            {tier: score_record_tier(query, match.candidate, tier) for tier in tiers},
        )
        for match in matches
    ]
    # Equal scores: a match whose years were compared is the better one.
    scored.sort(key=lambda s: (s.full.score, s.full.compared_years), reverse=True)
    return scored


def tier_cell(scored: Iterable[ScoredMatch], tier: str, threshold: float) -> TierCell:
    """Return the TierCell for one tier."""
    count = 0
    best: float | None = None
    for item in scored:
        result = item.tiers.get(tier)
        if result is None:
            continue
        best = result.score if best is None else max(best, result.score)
        if result.score >= threshold:
            count += 1
    return TierCell(count, best)


def matches_for_tier(
    scored: Iterable[ScoredMatch], tier: str | None, threshold: float
) -> list[ScoredMatch]:
    """
    Return the matches worth offering for a tier column (all matches when
    ``tier`` is None), best first: those reaching the threshold, or, when
    none does, every match.
    """
    scored = list(scored)

    def score_of(item: ScoredMatch) -> float:
        """Return the item's score for the tier, or -1.0 when it has none."""
        if tier is None:
            return item.full.score
        result = item.tiers.get(tier)
        return result.score if result is not None else -1.0

    passing = [s for s in scored if score_of(s) >= threshold]
    chosen = passing or scored
    return sorted(chosen, key=score_of, reverse=True)


# ------------------------------------------------------------
#
# ScanCache
#
# ------------------------------------------------------------
def saved_results_version(source: RecordSource, query: RecordQuery) -> int:
    """
    Return the version a person's results are saved under: the source's
    ``results_version``, changed for a person with other first names when the
    source searches them, so results saved without those names are not used.
    """
    version = int(getattr(source, "results_version", 0))
    if query.other_givens and getattr(source, "searches_other_names", False):
        version += 1 + zlib.crc32("|".join(query.other_givens).encode("utf-8"))
    return version


def default_cache_path(db: Any) -> str:
    """Return the cache file for a Family Tree, in the Gramps user folder."""
    try:
        dbid = str(db.get_dbid() or "")
    except Exception:
        dbid = ""
    safe = "".join(c for c in dbid if c.isalnum() or c in "-_") or "default"
    return os.path.join(USER_DATA, "gwizard", "recordscan", f"{safe}.json")


# ------------------------------------------------------------
#
# ScanCache
#
# ------------------------------------------------------------
class ScanCache:
    """
    Scan results kept between sessions, one JSON file per Family Tree.

    An entry is used only while the person is unchanged since the scan (same
    change time), so editing a person makes it be scanned again.
    """

    def __init__(self, path: str | None) -> None:
        """Load the cache at ``path`` (None keeps it in memory only)."""
        self.path = path
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self.dirty = False
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    raw = json.load(handle)
                if raw.get("version") == _CACHE_VERSION:
                    self._data = dict(raw.get("sources") or {})
            except (OSError, ValueError, AttributeError) as err:
                LOG.warning("Ignoring unreadable record scan cache %s: %s", path, err)

    def get(
        self, source_id: str, item: ScanItem, results_version: int = 0
    ) -> PersonScan | None:
        """
        Return the stored scan of an unchanged person, else None. A scan
        stored by an older ``results_version`` of the source is not used.
        """
        raw = self._data.get(source_id, {}).get(item.handle)
        if not raw or int(raw.get("change") or 0) != item.change:
            return None
        if int(raw.get("results_version") or 0) != results_version:
            return None
        # A person linked (or unlinked) since the scan is scanned again.
        if str(raw.get("linked_key") or "") != item.links.get(source_id, ""):
            return None
        try:
            return PersonScan.from_dict(source_id, item.handle, raw)
        except (TypeError, ValueError, KeyError):
            return None

    def put(self, scan: PersonScan, results_version: int = 0) -> None:
        """
        Store a scan (errors are not stored, so they are retried), marked
        with the source's ``results_version``.
        """
        if scan.status == STATUS_ERROR:
            return
        raw = scan.to_dict()
        if results_version:
            raw["results_version"] = results_version
        self._data.setdefault(scan.source_id, {})[scan.handle] = raw
        self.dirty = True

    def forget(self, source_id: str, handle: PersonHandle) -> None:
        """Drop the stored scan of one person."""
        if self._data.get(source_id, {}).pop(handle, None) is not None:
            self.dirty = True

    def clear(self, source_id: str | None = None) -> None:
        """Drop every stored scan (of one source, or of all)."""
        if source_id is None:
            self._data = {}
        else:
            self._data.pop(source_id, None)
        self.dirty = True

    def save(self) -> None:
        """Write the cache file, if anything changed."""
        if not self.path or not self.dirty:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"version": _CACHE_VERSION, "sources": self._data}, handle)
            os.replace(tmp, self.path)
            self.dirty = False
        except OSError as err:
            LOG.warning("Could not save the record scan cache %s: %s", self.path, err)


# ------------------------------------------------------------
#
# RecordScanner
#
# ------------------------------------------------------------
class RecordScanner:
    """
    Run a scan of some people on some sources, using and filling the cache.

    ``run`` works through the people in order and calls ``on_result`` after
    each person and source. It can be called from a worker thread; the
    callbacks then run in that thread too.

    A source with a request allowance (see RecordSource.max_searches_per_scan
    and requests_left) stops being searched when it runs out: ``on_result``
    is not called for the people it skipped, and after ``run``
    ``deferred[source_id]`` says how many there were and
    ``stopped[source_id]`` why (STOP_SCAN_LIMIT, STOP_ALLOWANCE, or
    STOP_THROTTLED when the site said too many requests; the person that
    happened on counts as deferred too, and ``retry_after[source_id]`` is
    the wait the site asked for, if it said).

    A site that says too many requests (RecordSourceThrottled) is waited
    out: the scan pauses for the wait the site asks for (or a growing wait
    when it gives none), then asks again for the same person, for as long
    as it takes. ``on_wait(source, seconds_left)`` is called about once a
    second meanwhile, and with 0 when the wait is over; ``waits[source_id]``
    counts the waits. Cancelling during a wait stops the scan, keeping what
    was found. With ``wait_when_throttled`` False the source is stopped at
    once instead (STOP_THROTTLED).

    A site that wants the user to sign in again (RecordSourceSignedOut) is
    stopped at once (STOP_SIGNED_OUT), as waiting would not help.

    A site that gives no answer (RecordSourceNoAnswer) is asked once more
    for the same person; after no answer for MAX_UNANSWERED people in a row
    it is stopped (STOP_UNAVAILABLE). ``unanswered[source_id]`` counts them.
    """

    def __init__(
        self, cache: ScanCache | None = None, wait_when_throttled: bool = True
    ) -> None:
        """Set up a scanner; with no cache nothing is kept."""
        self.cache = cache if cache is not None else ScanCache(None)
        self.wait_when_throttled = wait_when_throttled
        self._lock = threading.Lock()
        self._clock: Callable[[], float] = time.monotonic
        self.searched: dict[str, int] = {}
        self.deferred: dict[str, int] = {}
        self.stopped: dict[str, str] = {}
        self.retry_after: dict[str, float | None] = {}
        self.waits: dict[str, int] = {}
        self.unanswered: dict[str, int] = {}

    def _wait_out(
        self,
        source: RecordSource,
        scan: PersonScan,
        refusals: int,
        cancel: threading.Event | None,
        on_wait: Callable[[RecordSource, float], None] | None,
    ) -> bool:
        """
        Wait as a throttled site asked (see the class docstring). Return
        True to ask again, False when the scan was cancelled meanwhile.
        """
        if scan.retry_after:
            delay = float(scan.retry_after)
        else:
            delay = min(
                THROTTLE_FIRST_WAIT * 2 ** max(0, refusals - 1), THROTTLE_MAX_BACKOFF
            )
        delay = min(max(delay, 0.0), THROTTLE_MAX_WAIT)
        LOG.info("%s said too many requests; waiting %d s", source.title, int(delay))
        self.waits[source.source_id] = self.waits.get(source.source_id, 0) + 1
        end = self._clock() + delay
        try:
            while True:
                left = end - self._clock()
                if left <= 0:
                    return True
                if on_wait is not None:
                    on_wait(source, left)
                if cancel is None:
                    time.sleep(min(1.0, left))
                elif cancel.wait(min(1.0, left)):
                    return False
        finally:
            if on_wait is not None:
                on_wait(source, 0.0)

    @staticmethod
    def _out_of_requests(source: RecordSource, searched: int) -> str:
        """Return why the source may not be sent another request, or ''."""
        cap = int(getattr(source, "max_searches_per_scan", 0) or 0)
        if cap > 0 and searched >= cap:
            return STOP_SCAN_LIMIT
        left_of = getattr(source, "requests_left", None)
        if left_of is None:
            return ""
        try:
            left = left_of()
        except Exception:
            LOG.warning("%s: requests_left failed", source.title, exc_info=True)
            return ""
        if left is not None and left <= 0:
            return STOP_ALLOWANCE
        return ""

    def cached(self, source: RecordSource, item: ScanItem) -> PersonScan | None:
        """
        Return the cached scan of a person, if still valid. A person with
        no surname is always skipped, whatever was saved for them.
        """
        if not has_surname(item.query):
            return skipped_scan(source.source_id, item)
        with self._lock:
            return self.cache.get(
                source.source_id, item, saved_results_version(source, item.query)
            )

    def run(
        self,
        sources: Iterable[RecordSource],
        items: Iterable[ScanItem],
        on_result: Callable[[ScanItem, PersonScan, bool], None],
        use_cache: bool = True,
        cancel: threading.Event | None = None,
        limiters: dict[str, RateLimiter] | None = None,
        on_wait: Callable[[RecordSource, float], None] | None = None,
    ) -> int:
        """
        Scan each person on each source and return how many were scanned
        (cached results count). ``on_result(item, scan, from_cache)`` is
        called for each one; ``cancel`` stops the scan between people (and
        during a wait). People a source has no requests left for are
        skipped, and a throttled site is waited out (see the class
        docstring).
        """
        sources = list(sources)
        limiters = dict(limiters or {})
        for source in sources:
            limiters.setdefault(source.source_id, RateLimiter(source.min_interval))
        self.searched = {source.source_id: 0 for source in sources}
        self.deferred = {}
        self.stopped = {}
        self.retry_after = {}
        self.waits = {}
        self.unanswered = {}
        done = 0
        for item in items:
            if cancel is not None and cancel.is_set():
                break
            for source in sources:
                if cancel is not None and cancel.is_set():
                    break
                sid = source.source_id
                scan = self.cached(source, item) if use_cache else None
                from_cache = scan is not None
                if scan is None:
                    if needs_request(source, item):
                        reason = self.stopped.get(sid) or self._out_of_requests(
                            source, self.searched[sid]
                        )
                        if reason:
                            self.stopped[sid] = reason
                            self.deferred[sid] = self.deferred.get(sid, 0) + 1
                            continue
                        limiters[sid].wait(cancel)
                        if cancel is not None and cancel.is_set():
                            break
                    scan = scan_item(source, item)
                    refusals = 0
                    asked_again = False
                    while True:
                        if scan.throttled and self.wait_when_throttled:
                            refusals += 1
                            if not self._wait_out(
                                source, scan, refusals, cancel, on_wait
                            ):
                                break
                        elif scan.no_answer and not asked_again:
                            asked_again = True
                            if not pause_before_retry(cancel):
                                break
                        else:
                            break
                        limiters[sid].wait(cancel)
                        if cancel is not None and cancel.is_set():
                            break
                        scan = scan_item(source, item)
                    if scan.throttled:
                        # Leave this person (and everyone after) for the
                        # next scan; nothing is cached or reported.
                        self.stopped[sid] = STOP_THROTTLED
                        self.retry_after[sid] = scan.retry_after
                        self.deferred[sid] = self.deferred.get(sid, 0) + 1
                        continue
                    if scan.signed_out:
                        # Every later request would fail the same way:
                        # leave this person (and everyone after) for the
                        # next scan, after signing in.
                        self.stopped[sid] = (
                            STOP_UNAVAILABLE if scan.unavailable else STOP_SIGNED_OUT
                        )
                        self.deferred[sid] = self.deferred.get(sid, 0) + 1
                        continue
                    if scan.no_answer:
                        self.unanswered[sid] = self.unanswered.get(sid, 0) + 1
                        if self.unanswered[sid] >= MAX_UNANSWERED:
                            self.stopped[sid] = STOP_UNAVAILABLE
                            self.deferred[sid] = self.deferred.get(sid, 0) + 1
                            continue
                    elif scan.status in REQUEST_STATUSES:
                        self.unanswered[sid] = 0
                    if scan.status in REQUEST_STATUSES:
                        self.searched[sid] += 1
                    with self._lock:
                        self.cache.put(scan, saved_results_version(source, item.query))
                on_result(item, scan, from_cache)
            done += 1
        return done
