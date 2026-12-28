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
Searching for a citation's record, not just its person: for the GWizard
Multi-Archive Citation Scan.

* ``CitationQuery`` is everything a citation says about its record: the
  record type, its date, the places of the events citing it, and every
  person on it (a census household, both people of a marriage).
* A record source's citation adapter may search with it
  (CitationSource.search_citation) and fetch a record the citation names by
  its identifier (CitationSource.fetch_record). ``CitationScanner`` runs
  both in a worker thread, with the Record Scan's request limits and its
  waiting out of "too many requests".
* ``CitationCache`` keeps every result, "nothing found" included, with the
  time it was asked, so a cancelled scan picks up where it stopped and a
  citation is not asked about again until its results are older than the
  chosen number of days (or the citation changes what it says).
* ``judge_citation`` puts the person scan's records and these together,
  best first, and says for each whether the site has an image of it and
  whether that image may be downloaded or only linked (``image_state``,
  ``ImagePolicy``).

No GTK; the worker functions do not touch the database.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale, USER_DATA
from gramps.gen.gwizard.gwizard_base import RecordQuery, score_record
from gramps.gen.gwizard.gwizard_filemerge_citationscan import (
    CITED_CONFIDENCE,
    MIN_CONFIDENCE,
    CitationItem,
    CitationMatch,
    CitationSource,
    confidence,
    people_to_search,
)
from gramps.gen.gwizard.gwizard_filemerge_citeids import (
    TYPE_CEMETERY,
    TYPE_CHURCH,
    TYPE_IMMIGRATION,
    TYPE_LAND,
    TYPE_MILITARY,
    TYPE_NEWSPAPER,
    TYPE_OTHER,
    TYPE_TREE,
    TYPE_VITAL,
    TREE_SOURCES,
    record_type,
    type_text,
    years_in,
    ROUTE_NO,
    RecordId,
    name_date,
    route,
)
from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
    MAX_UNANSWERED,
    STOP_SIGNED_OUT,
    STOP_UNAVAILABLE,
    STOP_THROTTLED,
    THROTTLE_FIRST_WAIT,
    THROTTLE_MAX_BACKOFF,
    THROTTLE_MAX_WAIT,
    PersonScan,
    RateLimiter,
    RecordScanner,
    RecordSource,
    RecordSourceSignedOut,
    RecordSourceUnavailable,
    is_no_answer,
    pause_before_retry,
    RecordSourceThrottled,
    SourceMatch,
    has_surname,
)
from gramps.gen.types import CitationHandle, PersonHandle, PlaceHandle

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)

# Saved results older than this many days are asked for again, by default.
DEFAULT_MAX_AGE_DAYS = 90
# How far each extra clue (place, household, exact date) moves a record's fit.
CLUE_POINTS = 0.25
_WORD_RE = re.compile(r"[a-z0-9]+")
_CACHE_VERSION = 1


# ------------------------------------------------------------
#
# CitationQuery
#
# ------------------------------------------------------------
@dataclass
class CitationQuery:
    """
    Everything a citation says about its record, for a site's search.

    ``people`` are the people on the citation, most important first (the
    first is the one the person scan searches for); ``event_types`` and
    ``places`` come from the events citing it; ``date`` is an ISO date
    (YYYY-MM-DD, or just the year) when one is known.
    """

    handle: CitationHandle
    record_type: str = ""
    source_title: str = ""
    page: str = ""
    year: int | None = None
    date: str = ""
    places: list[str] = field(default_factory=list)
    event_types: list[str] = field(default_factory=list)
    people: list[RecordQuery] = field(default_factory=list)
    ids: list[RecordId] = field(default_factory=list)

    def fingerprint(self) -> str:
        """
        Return a short hash of what the query asks, so saved results are
        used only while the citation still says the same.
        """
        raw = {
            "type": self.record_type,
            "title": self.source_title,
            "page": self.page,
            "year": self.year,
            "date": self.date,
            "places": self.places,
            "events": self.event_types,
            "people": [
                [p.given, p.middle, list(p.surnames), p.birth_year, p.death_year]
                + ([list(p.other_givens)] if p.other_givens else [])
                for p in self.people
            ],
        }
        text = json.dumps(raw, sort_keys=True, default=str)
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _iso_date(date: Any) -> str:
    """Return a Gramps date as YYYY-MM-DD (or YYYY-MM, YYYY), or ''."""
    try:
        if date is None or date.is_empty():
            return ""
        year, month, day = date.get_year(), date.get_month(), date.get_day()
    except Exception:
        return ""
    if not year:
        return ""
    if month and day:
        return f"{year:04d}-{month:02d}-{day:02d}"
    if month:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}"


def _place_title(db: Any, place_handle: PlaceHandle) -> str:
    """Return a place's full title, or ''."""
    if not place_handle:
        return ""
    try:
        from gramps.gen.display.place import displayer as place_displayer

        place = db.get_place_from_handle(place_handle)
        return str(place_displayer.display(db, place) or "") if place else ""
    except Exception:
        return ""


def build_citation_query(
    db: Any,
    item: CitationItem,
    person_queries: Mapping[PersonHandle, RecordQuery] | None = None,
) -> CitationQuery:
    """
    Return the search query for a citation (main thread: reads the events
    citing it and the people on it).

    :param person_queries: Record queries of people already read (the
        scan's ScanItems); others are read here.
    """
    from gramps.gen.gwizard.gwizard_filemerge_recordscan import query_for_person

    known = dict(person_queries or {})
    people: list[RecordQuery] = []
    for handle, _name in item.people:
        query = known.get(handle)
        if query is None:
            person = db.get_person_from_handle(handle)
            if person is None:
                continue
            query = query_for_person(db, person)
        people.append(query)
    places: list[str] = []
    events: list[str] = []
    date = ""
    # A family tree citation's date is when the tree was looked at (or the
    # tree exported), not when anything happened: search by the events.
    tree = item.record_type == TYPE_TREE
    citation = db.get_citation_from_handle(item.handle)
    if citation is not None and not tree:
        date = _iso_date(citation.get_date_object())
    if not date and len(item.text_date) == 10:
        # A full date in the page ("Publication Date: 26 Apr 1898").
        date = item.text_date
    try:
        backlinks = list(
            db.find_backlink_handles(item.handle, include_classes=["Event"])
        )
    except Exception:
        backlinks = []
    for _cls, event_handle in backlinks:
        event = db.get_event_from_handle(event_handle)
        if event is None:
            continue
        kind = str(event.get_type() or "")
        if kind and kind not in events:
            events.append(kind)
        title = _place_title(db, event.get_place_handle())
        if title and title not in places:
            places.append(title)
        if not date:
            date = _iso_date(event.get_date_object())
    if people:
        for title in people[0].places:
            if title and title not in places:
                places.append(title)
    if not date:
        date = item.text_date
    if not date or len(date) == 4:
        date = name_date(item.media_text) or date
    if not date and item.year and not tree:
        date = f"{item.year:04d}"
    return CitationQuery(
        handle=item.handle,
        record_type=item.record_type,
        source_title=item.source_title,
        page=item.page,
        year=None if tree else item.year,
        date=date,
        places=places,
        event_types=events,
        people=people,
        ids=list(item.ids),
    )


# ------------------------------------------------------------
#
# Routing
#
# ------------------------------------------------------------
def citation_route(item: CitationItem, source_id: str, adapter: CitationSource) -> str:
    """
    Return whether a source is worth searching for a citation: its adapter's
    say (CitationSource.route), else the record-type table.
    """
    try:
        level = adapter.route(item)
    except Exception:
        LOG.warning("%s: route failed", source_id, exc_info=True)
        level = None
    return level or route(item.record_type, source_id, item.ids)


def routed_people(
    items: Iterable[CitationItem],
    source_id: str,
    adapter: CitationSource,
    min_work: int,
    max_new: int,
    is_cached: Callable[[PersonHandle], bool],
    routed_only: bool = True,
) -> tuple[list[PersonHandle], int]:
    """
    Return the people to search a source for (see people_to_search), only
    counting citations the source is routed for when ``routed_only``.
    """
    chosen = [
        item
        for item in items
        if not routed_only or citation_route(item, source_id, adapter) != ROUTE_NO
    ]
    return people_to_search(chosen, min_work, max_new, is_cached)


# ------------------------------------------------------------
#
# Images
#
# ------------------------------------------------------------
IMAGE_YES = "yes"
IMAGE_NO = "no"
IMAGE_UNKNOWN = ""

DOWNLOAD_FILE = "file"
DOWNLOAD_LINK = "link"
DOWNLOAD_NO = "no"


def image_urls(match: SourceMatch) -> list[str]:
    """
    Return the web addresses of a record's images, from its data
    (``image_urls``: a list, or ``image_url``: one).
    """
    data = match.data if isinstance(match.data, dict) else {}
    urls: list[str] = []
    listed = data.get("image_urls")
    if isinstance(listed, (list, tuple)):
        urls.extend(str(u) for u in listed if u)
    one = data.get("image_url")
    if one and str(one) not in urls:
        urls.insert(0, str(one))
    return urls


def image_state(match: SourceMatch) -> str:
    """
    Return IMAGE_YES when the site has an image of a record, IMAGE_NO when
    it says it has none, IMAGE_UNKNOWN when it does not say. A source says
    so with ``data["image"]`` (True/False or "yes"/"no") or by giving
    ``image_url(s)``.
    """
    data = match.data if isinstance(match.data, dict) else {}
    flag = data.get("image")
    if flag is True or str(flag).lower() in ("yes", "true", "1"):
        return IMAGE_YES
    if image_urls(match):
        return IMAGE_YES
    if flag is False or str(flag).lower() in ("no", "false", "0"):
        return IMAGE_NO
    return IMAGE_UNKNOWN


def settings_path() -> str:
    """Return the Citation Scan settings file."""
    return os.path.join(USER_DATA, "gwizard", "citescan", "settings.json")


# ------------------------------------------------------------
#
# ImagePolicy
#
# ------------------------------------------------------------
class ImagePolicy:
    """
    Per record source, whether its images are downloaded (DOWNLOAD_FILE)
    or only linked (DOWNLOAD_LINK). Some sites' terms do not allow saving
    their images automatically; check each site's terms and set it here.
    A record may also say so itself (``data["download"]``), which wins.
    """

    # FamilySearch images generally need signing in and are not to be
    # bulk-downloaded, so they are linked unless set otherwise.
    DEFAULTS = {"familysearch": DOWNLOAD_LINK}

    def __init__(self, path: str | None = None) -> None:
        """Load the settings (None keeps them in memory only)."""
        self.path = path
        self._modes: dict[str, str] = {}
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    raw = json.load(handle)
                self._modes = {
                    str(k): str(v) for k, v in dict(raw.get("download") or {}).items()
                }
            except (OSError, ValueError, AttributeError) as err:
                LOG.warning("Ignoring unreadable settings %s: %s", path, err)

    def mode(self, source_id: str) -> str:
        """Return the source's mode (DOWNLOAD_FILE by default)."""
        return self._modes.get(source_id) or self.DEFAULTS.get(source_id, DOWNLOAD_FILE)

    def set_mode(self, source_id: str, mode: str) -> None:
        """Set a source's mode and save."""
        self._modes[source_id] = mode
        self.save()

    def for_match(self, source_id: str, match: SourceMatch) -> str:
        """Return the mode for one record (its own say first)."""
        data = match.data if isinstance(match.data, dict) else {}
        own = str(data.get("download") or "").lower()
        if own in (DOWNLOAD_FILE, DOWNLOAD_LINK, DOWNLOAD_NO):
            if own == DOWNLOAD_FILE and self.mode(source_id) == DOWNLOAD_LINK:
                return DOWNLOAD_LINK
            return own
        return self.mode(source_id)

    def save(self) -> None:
        """Write the settings file."""
        if not self.path:
            return
        try:
            raw: dict[str, Any] = {}
            if os.path.isfile(self.path):
                with open(self.path, encoding="utf-8") as handle:
                    raw = dict(json.load(handle) or {})
            raw["download"] = self._modes
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as handle:
                json.dump(raw, handle, indent=1)
        except (OSError, ValueError) as err:
            LOG.warning("Could not save settings %s: %s", self.path, err)


def image_cell(matches: Iterable[CitationMatch], mode: str, threshold: float) -> str:
    """
    Return the Image cell for a source: whether the best record at or above
    the threshold (or the record the citation cites) has an image, and
    whether it would be downloaded or linked.
    """
    best: CitationMatch | None = None
    for match in matches:
        if match.cited or match.confidence >= threshold:
            if best is None or image_state(match.match) == IMAGE_YES:
                best = match
            if image_state(match.match) == IMAGE_YES:
                break
    if best is None:
        return ""
    state = image_state(best.match)
    if state == IMAGE_NO:
        return "–"
    if state == IMAGE_UNKNOWN:
        return "?"
    if mode == DOWNLOAD_NO:
        return _("view")
    return _("file") if mode == DOWNLOAD_FILE else _("link")


# ------------------------------------------------------------
#
# Judging records for a citation
#
# ------------------------------------------------------------
def _flat_text(value: Any, depth: int = 0) -> str:
    """Return the text in a record's data, a couple of levels deep."""
    if depth > 2:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        return " ".join(_flat_text(v, depth + 1) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_flat_text(v, depth + 1) for v in list(value)[:50])
    return ""


def _words(text: str) -> set[str]:
    """Return the words of a text, lowercase."""
    return set(_WORD_RE.findall((text or "").casefold()))


def clue_bonus(query: CitationQuery | None, match: SourceMatch) -> float:
    """
    Return how much the citation's other clues raise a record's fit: a
    place of the events in the record, another person on the citation (a
    spouse, a child) named in it, the citation's exact date in it.
    """
    if query is None:
        return 0.0
    text = f"{match.label} {_flat_text(match.data)}"
    words = _words(text)
    bonus = 0.0
    place_words = {
        w
        for place in query.places
        for w in _words(place.split(",")[0])
        if len(w) > 3 and not w.isdigit()
    }
    if place_words & words:
        bonus += CLUE_POINTS
    others = {
        w for person in query.people[1:] for w in _words(person.given) if len(w) > 2
    }
    if others & words:
        bonus += CLUE_POINTS
    if query.date and len(query.date) == 10 and query.date in text:
        bonus += CLUE_POINTS
    return bonus


# How much a record's confidence is cut when it is another kind of record,
# from another time or another state than the citation.
TYPE_FACTOR = 0.5
YEAR_FACTOR = 0.6
PLACE_FACTOR = 0.6
# A tree profile with no dates at all: nothing but the name to go on. A tree
# profile without any of the person's surnames, written the same: the person
# match takes a soundex likeness (Ricciardi and Richards) as the surname.
NO_DATES_FACTOR = 0.8
OTHER_SURNAME_FACTOR = 0.8
# Years a record may be from a citation's year (more for kinds of record
# made long after the event: pensions, probate, naturalization).
YEAR_SLACK = 3
LONG_YEAR_SLACK = 15
_LONG_KINDS = frozenset({TYPE_MILITARY, TYPE_IMMIGRATION, TYPE_LAND, TYPE_CEMETERY})
# Kinds of record that often hold the same facts.
_RELATED_KINDS = (
    frozenset({TYPE_VITAL, TYPE_CHURCH}),
    frozenset({TYPE_VITAL, TYPE_NEWSPAPER}),
    frozenset({TYPE_CEMETERY, TYPE_NEWSPAPER}),
    frozenset({TYPE_CEMETERY, TYPE_VITAL}),
)
US_STATES = (
    "Alabama",
    "Alaska",
    "Arizona",
    "Arkansas",
    "California",
    "Colorado",
    "Connecticut",
    "Delaware",
    "Florida",
    "Georgia",
    "Hawaii",
    "Idaho",
    "Illinois",
    "Indiana",
    "Iowa",
    "Kansas",
    "Kentucky",
    "Louisiana",
    "Maine",
    "Maryland",
    "Massachusetts",
    "Michigan",
    "Minnesota",
    "Mississippi",
    "Missouri",
    "Montana",
    "Nebraska",
    "Nevada",
    "New Hampshire",
    "New Jersey",
    "New Mexico",
    "New York",
    "North Carolina",
    "North Dakota",
    "Ohio",
    "Oklahoma",
    "Oregon",
    "Pennsylvania",
    "Rhode Island",
    "South Carolina",
    "South Dakota",
    "Tennessee",
    "Texas",
    "Utah",
    "Vermont",
    "Virginia",
    "Washington",
    "West Virginia",
    "Wisconsin",
    "Wyoming",
)
_STATE_NAMES = "|".join(sorted(US_STATES, key=len, reverse=True))
_STATE_RE = re.compile(r"\b(" + _STATE_NAMES + r")\b", re.I)
# In record titles and citation pages a state is only taken where it is
# written as a place ("[Pennsylvania]", "State: Ohio", "..., Ohio, USA",
# "New York - Weaver, John"), not inside a name ("Emma Virginia Weaver").
_PLACED_STATE_RE = re.compile(
    r"(?:^|\[|\bstate:\s*|\bstate of\s+|,\s*)(" + _STATE_NAMES + r")"
    r"(?=\s*(?:\]|,|;|$|\s[-–]\s|\s(?:USA|United)))",
    re.I | re.M,
)


def _states(text: str, placed: bool = False) -> set[str]:
    """
    Return the US states named in a text; with ``placed``, only those
    written as a place.
    """
    regex = _PLACED_STATE_RE if placed else _STATE_RE
    return {m.group(1).title() for m in regex.finditer(text or "")}


def _flat(text: str) -> str:
    """Return a name lowercase, without spaces or punctuation."""
    return "".join(_WORD_RE.findall((text or "").casefold()))


def _has_surname(match: SourceMatch, people: Iterable[RecordQuery]) -> bool:
    """
    Return whether a record carries a surname of the people, written the
    same (a birth, married or other surname of a profile counts; Di Lauro is
    Dilauro). Sounding alike is not enough: Grime is not Groom.
    """
    words = _WORD_RE.findall((match.label or "").casefold())
    names = set(words) | {a + b for a, b in zip(words, words[1:])}
    candidate = match.candidate
    if candidate is not None:
        names.update(_flat(s) for s in candidate.surnames)
        if candidate.maiden_from_middle and candidate.middle:
            names.add(_flat(candidate.middle.split()[-1]))
    for person in people:
        for surname in person.surnames:
            flat = _flat(surname)
            if flat and flat in names:
                return True
    return False


def citation_fit(
    item: CitationItem,
    query: CitationQuery | None,
    match: SourceMatch,
    source_id: str = "",
) -> tuple[float, list[str]]:
    """
    Return how well a record fits the citation itself, not just its person,
    as a factor (1: nothing against it) and the reasons for any cut:

    * another kind of record (a soldier's file for a census citation);
    * none of the record's years near the citation's year;
    * the record in another US state than every place of the citation.
    * a tree profile (WikiTree, Geni, FamilySearch) for a record citation
      (a census, a death certificate): the person, not the record;
    * a tree profile with no dates to check,
      or without the person's surname (a soundex likeness: Moser and Moss).

    A family tree citation's own date is when the tree was looked at, so
    it is not held against a record.

    The person scan finds records by name and years only, so without this a
    person's best record was offered at 100% for every one of their
    citations.
    """
    factor = 1.0
    notes: list[str] = []
    label = match.label or ""
    kind = record_type(label)
    cite_kind = item.record_type
    if (
        cite_kind not in (TYPE_OTHER, TYPE_TREE)
        and kind not in (TYPE_OTHER, TYPE_TREE)
        and kind != cite_kind
        and frozenset({kind, cite_kind}) not in _RELATED_KINDS
    ):
        factor *= TYPE_FACTOR
        notes.append(
            _("%(record)s record, the citation %(citation)s")
            % {
                "record": type_text(kind),
                "citation": type_text(cite_kind).lower(),
            }
        )
    # Not the key at its end: WikiTree's Smith-1875 is no year.
    years = years_in(re.sub(r"\s*\[[^\]]*\]\s*$", "", label))
    if item.year and years and cite_kind != TYPE_TREE:
        slack = LONG_YEAR_SLACK if {kind, cite_kind} & _LONG_KINDS else YEAR_SLACK
        low, high = min(years) - slack, max(years) + slack
        if not low <= item.year <= high:
            factor *= YEAR_FACTOR
            notes.append(
                _("dated %(record)s, the citation %(citation)d")
                % {
                    "record": "–".join(
                        str(y) for y in sorted({min(years), max(years)})
                    ),
                    "citation": item.year,
                }
            )
    if source_id in TREE_SOURCES and cite_kind not in (TYPE_OTHER, TYPE_TREE):
        # A tree profile is the person, not the record: the census page
        # itself (and its image) is not there.
        factor *= TYPE_FACTOR
        notes.append(
            _("a family tree profile, not the %s record") % type_text(cite_kind).lower()
        )
    people = list(query.people) if query is not None else []
    if source_id in TREE_SOURCES and people:
        dateless = not years and any(p.birth_year or p.death_year for p in people)
        named = not any(p.surnames for p in people) or _has_surname(match, people)
        if dateless:
            factor *= NO_DATES_FACTOR
        if not named:
            factor *= OTHER_SURNAME_FACTOR
        surname = next((p.surnames[0] for p in people if p.surnames), "")
        if dateless and named:
            notes.append(_("no dates to check"))
        elif dateless:
            notes.append(_("no dates to check, and not named %s") % surname)
        elif not named:
            notes.append(_("not named %s") % surname)
    record_states = _states(label, placed=True)
    places = list(query.places) if query is not None else []
    cite_states = _states("\n".join(places)) | _states(
        "\n".join((item.page, item.source_title)), placed=True
    )
    if record_states and cite_states and not record_states & cite_states:
        factor *= PLACE_FACTOR
        notes.append(
            _("in %(record)s, the citation in %(citation)s")
            % {
                "record": ", ".join(sorted(record_states)),
                "citation": ", ".join(sorted(cite_states)),
            }
        )
    return factor, notes


def judge_citation(
    item: CitationItem,
    adapter: CitationSource,
    scan: PersonScan | None = None,
    person_query: RecordQuery | None = None,
    person_cited: Iterable[str] = (),
    found: Iterable[CitationSearch] = (),
    query: CitationQuery | None = None,
    min_confidence: float = MIN_CONFIDENCE,
) -> list[CitationMatch]:
    """
    Judge every record found for a citation, best first: those its person
    scan found, those a citation search found and those fetched by the
    identifiers the citation names (always cited, at 100).

    Records the citation cites come first. Records the person cites through
    other citations are dropped (they are in the tree already), and so are
    records below ``min_confidence``.
    """
    own = set(item.record_keys.get(adapter.source_id, []))
    elsewhere = {str(k) for k in person_cited} - own
    best: dict[str, CitationMatch] = {}

    def keep(judged: CitationMatch) -> None:
        """Keep the better judgement of each record."""
        old = best.get(judged.match.key)
        if old is None or (judged.cited, judged.confidence) > (
            old.cited,
            old.confidence,
        ):
            best[judged.match.key] = judged

    people = list(query.people) if query is not None else []
    if person_query is not None and not people:
        people = [person_query]
    candidates: list[tuple[SourceMatch, bool]] = [
        (m, False) for m in (scan.matches if scan is not None else [])
    ]
    for result in found:
        fetched = result.kind == KIND_FETCH
        candidates.extend((m, fetched) for m in result.matches)
    for match, fetched in candidates:
        if match.key in elsewhere:
            continue
        if fetched or match.key in own:
            keep(CitationMatch(match, 100.0, 1.0, CITED_CONFIDENCE, True))
            continue
        person = 0.0
        for record_query in people[:4]:
            try:
                person = max(person, score_record(record_query, match.candidate).score)
            except Exception:
                LOG.debug("Scoring failed", exc_info=True)
        try:
            fit = float(adapter.relevance(item, match))
        except Exception:
            LOG.warning("%s: relevance failed", adapter.source_id, exc_info=True)
            fit = 0.0
        fit = max(-1.0, min(1.0, fit + clue_bonus(query, match)))
        factor, notes = citation_fit(item, query, match, adapter.source_id)
        conf = confidence(person, fit) * factor
        if conf >= min_confidence:
            keep(CitationMatch(match, person, fit, conf, notes=notes))
    return sorted(best.values(), key=lambda m: (m.cited, m.confidence), reverse=True)


# ------------------------------------------------------------
#
# CitationSearch and CitationCache
#
# ------------------------------------------------------------
KIND_SEARCH = "search"
KIND_FETCH = "fetch"

STATUS_OK = "ok"
STATUS_ERROR = "error"
STATUS_UNSUPPORTED = "unsupported"


# ------------------------------------------------------------
#
# CitationSearch
#
# ------------------------------------------------------------
@dataclass
class CitationSearch:
    """
    The result of asking a source about one citation: a search with the
    citation's query (KIND_SEARCH), or the fetch of one record it names
    (KIND_FETCH, ``key`` is the record). ``matches`` empty with STATUS_OK
    means asked, nothing found.
    """

    source_id: str
    handle: CitationHandle
    kind: str
    status: str
    key: str = ""
    fingerprint: str = ""
    matches: list[SourceMatch] = field(default_factory=list)
    searched_at: float = 0.0
    error: str = ""
    throttled: bool = False
    retry_after: float | None = None
    # The site wants the user to sign in again (RecordSourceSignedOut).
    signed_out: bool = False
    # The site is down (RecordSourceUnavailable; signed_out is set too).
    unavailable: bool = False
    # The site gave no answer (see RecordSourceNoAnswer).
    no_answer: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable form."""
        return {
            "kind": self.kind,
            "status": self.status,
            "key": self.key,
            "fingerprint": self.fingerprint,
            "matches": [m.to_dict() for m in self.matches],
            "searched_at": self.searched_at,
        }

    @classmethod
    def from_dict(
        cls, source_id: str, handle: CitationHandle, raw: Mapping[str, Any]
    ) -> CitationSearch:
        """Return a result from its to_dict() form."""
        return cls(
            source_id=source_id,
            handle=handle,
            kind=str(raw.get("kind") or KIND_SEARCH),
            status=str(raw.get("status") or STATUS_OK),
            key=str(raw.get("key") or ""),
            fingerprint=str(raw.get("fingerprint") or ""),
            matches=[SourceMatch.from_dict(m) for m in raw.get("matches") or []],
            searched_at=float(raw.get("searched_at") or 0.0),
        )


def citation_cache_path(db: Any) -> str:
    """Return the Citation Scan's own cache file for a Family Tree."""
    try:
        dbid = str(db.get_dbid() or "")
    except Exception:
        dbid = ""
    safe = "".join(c for c in dbid if c.isalnum() or c in "-_") or "default"
    return os.path.join(USER_DATA, "gwizard", "citescan", f"{safe}.json")


def is_stale(searched_at: float, max_age_days: float, now: float | None = None) -> bool:
    """Whether a result is older than ``max_age_days`` (0: never stale)."""
    if not max_age_days or not searched_at:
        return False
    now = time.time() if now is None else now
    return now - searched_at > max_age_days * 86400.0


# ------------------------------------------------------------
#
# CitationCache
#
# ------------------------------------------------------------
class CitationCache:
    """
    Citation searches and record fetches kept between sessions, one JSON
    file per Family Tree. "Nothing found" is kept too. A search is used
    while the citation's query is unchanged and the result is not stale; a
    fetch while it is not stale.
    """

    def __init__(self, path: str | None) -> None:
        """Load the cache at ``path`` (None keeps it in memory only)."""
        self.path = path
        # source id -> entry id ("search:<handle>" or "fetch:<key>") -> raw
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self.dirty = False
        self._lock = threading.Lock()
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    raw = json.load(handle)
                if raw.get("version") == _CACHE_VERSION:
                    self._data = dict(raw.get("sources") or {})
            except (OSError, ValueError, AttributeError) as err:
                LOG.warning("Ignoring unreadable citation scan cache %s: %s", path, err)

    @staticmethod
    def _entry_id(kind: str, handle: CitationHandle, key: str) -> str:
        """Return where a result is kept."""
        return f"fetch:{key}" if kind == KIND_FETCH else f"search:{handle}"

    def get(
        self,
        source_id: str,
        handle: CitationHandle,
        kind: str,
        key: str = "",
        fingerprint: str = "",
        max_age_days: float = 0,
    ) -> CitationSearch | None:
        """Return a kept result that is still good, else None."""
        with self._lock:
            raw = self._data.get(source_id, {}).get(self._entry_id(kind, handle, key))
        if not raw:
            return None
        if kind == KIND_SEARCH and str(raw.get("fingerprint") or "") != fingerprint:
            return None
        if is_stale(float(raw.get("searched_at") or 0.0), max_age_days):
            return None
        try:
            result = CitationSearch.from_dict(source_id, handle, raw)
        except (TypeError, ValueError, KeyError):
            return None
        result.handle = handle
        return result

    def put(self, result: CitationSearch) -> None:
        """Keep a result (errors and unsupported searches are not kept)."""
        if result.status != STATUS_OK:
            return
        with self._lock:
            self._data.setdefault(result.source_id, {})[
                self._entry_id(result.kind, result.handle, result.key)
            ] = result.to_dict()
            self.dirty = True

    def results_for(
        self, source_id: str, handle: CitationHandle, keys: Iterable[str] = ()
    ) -> list[CitationSearch]:
        """
        Return every kept result for a citation on a source, whatever its
        age (for showing): its search and the fetches of its keys.
        """
        out: list[CitationSearch] = []
        with self._lock:
            entries = dict(self._data.get(source_id, {}))
        raw = entries.get(self._entry_id(KIND_SEARCH, handle, ""))
        if raw:
            out.append(CitationSearch.from_dict(source_id, handle, raw))
        for key in keys:
            raw = entries.get(self._entry_id(KIND_FETCH, handle, key))
            if raw:
                out.append(CitationSearch.from_dict(source_id, handle, raw))
        return out

    def clear(self, source_id: str | None = None) -> None:
        """Drop every kept result (of one source, or all)."""
        with self._lock:
            if source_id is None:
                self._data = {}
            else:
                self._data.pop(source_id, None)
            self.dirty = True

    def save(self) -> None:
        """Write the cache file, if anything changed."""
        if not self.path or not self.dirty:
            return
        with self._lock:
            data = json.dumps({"version": _CACHE_VERSION, "sources": self._data})
            self.dirty = False
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(data)
            os.replace(tmp, self.path)
        except OSError as err:
            self.dirty = True
            LOG.warning("Could not save the citation scan cache %s: %s", self.path, err)


# ------------------------------------------------------------
#
# Planning and running citation searches
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# CitationJob
#
# ------------------------------------------------------------
@dataclass
class CitationJob:
    """One question for a source: search for a citation, or fetch a record."""

    source: RecordSource
    adapter: CitationSource
    handle: CitationHandle
    kind: str
    query: CitationQuery | None = None
    key: str = ""

    @property
    def fingerprint(self) -> str:
        """The query's fingerprint ('' for a fetch)."""
        return self.query.fingerprint() if self.query is not None else ""


def can_search_citations(adapter: CitationSource) -> bool:
    """Whether a citation adapter has its own citation search."""
    return type(adapter).search_citation is not CitationSource.search_citation


def can_fetch_records(source: RecordSource, adapter: CitationSource) -> bool:
    """Whether a source can fetch a record by its key."""
    return (
        type(adapter).fetch_record is not CitationSource.fetch_record
        or type(source).lookup is not RecordSource.lookup
    )


def searchable_query(query: CitationQuery) -> CitationQuery | None:
    """
    Return a citation's query with only the people who have a surname, or
    None when its main person has none: they are skipped, as in the person
    scan. A citation with no people is searched by its other details.
    """
    if not query.people:
        return query
    if not has_surname(query.people[0]):
        return None
    people = [person for person in query.people if has_surname(person)]
    return query if len(people) == len(query.people) else replace(query, people=people)


def plan_citation_jobs(
    items: Iterable[CitationItem],
    sources: Iterable[RecordSource],
    adapters: Mapping[str, CitationSource],
    queries: Callable[[CitationItem], CitationQuery],
    cache: CitationCache,
    min_work: int,
    max_new: int,
    max_age_days: float = DEFAULT_MAX_AGE_DAYS,
    routed_only: bool = True,
    use_cache: bool = True,
) -> tuple[list[CitationJob], int]:
    """
    Return the citation searches and record fetches to make, worst
    citations first, and how many were left out by ``max_new`` (0: no
    limit). Fetches of named records come before searches. Jobs with a good
    saved result are included (they cost nothing) and do not count. A
    citation whose main person has no surname is not searched for.
    """
    ordered = sorted(items, key=CitationItem.sort_key)
    jobs: list[CitationJob] = []
    new = skipped = 0

    def add(job: CitationJob) -> None:
        """Add a job, counting the ones that need a request."""
        nonlocal new, skipped
        cached = use_cache and (
            cache.get(
                job.source.source_id,
                job.handle,
                job.kind,
                job.key,
                job.fingerprint,
                max_age_days,
            )
            is not None
        )
        if cached:
            jobs.append(job)
        elif not max_new or new < max_new:
            jobs.append(job)
            new += 1
        else:
            skipped += 1

    sources = list(sources)
    for item in ordered:
        if item.work < min_work:
            continue
        for source in sources:
            adapter = adapters.get(source.source_id)
            if adapter is None or not can_fetch_records(source, adapter):
                continue
            for key in item.record_keys.get(source.source_id, []):
                add(CitationJob(source, adapter, item.handle, KIND_FETCH, key=key))
    for item in ordered:
        if item.work < min_work:
            continue
        for source in sources:
            adapter = adapters.get(source.source_id)
            if adapter is None or not can_search_citations(adapter):
                continue
            if (
                routed_only
                and citation_route(item, source.source_id, adapter) == ROUTE_NO
            ):
                continue
            query = searchable_query(queries(item))
            if query is None:
                continue
            add(CitationJob(source, adapter, item.handle, KIND_SEARCH, query))
    return jobs, skipped


def ask(job: CitationJob) -> CitationSearch:
    """Ask a source one question (worker thread) and return the result."""
    sid = job.source.source_id
    result = CitationSearch(
        sid, job.handle, job.kind, STATUS_OK, job.key, job.fingerprint
    )
    try:
        if job.kind == KIND_FETCH:
            found = job.adapter.fetch_record(job.source, job.key)
            result.matches = [found] if found is not None else []
        else:
            found_list = job.adapter.search_citation(job.source, job.query)
            if found_list is None:
                result.status = STATUS_UNSUPPORTED
            else:
                result.matches = list(found_list)
    except RecordSourceThrottled as err:
        result.status = STATUS_ERROR
        result.throttled = True
        result.retry_after = err.retry_after
        result.error = str(err)
    except RecordSourceSignedOut as err:
        result.unavailable = isinstance(err, RecordSourceUnavailable)
        if result.unavailable:
            LOG.warning("%s is unavailable: %s", job.source.title, err)
        else:
            LOG.warning("%s needs signing in again: %s", job.source.title, err)
        result.status = STATUS_ERROR
        result.signed_out = True
        result.error = str(err)
    except NotImplementedError:
        result.status = STATUS_UNSUPPORTED
    except Exception as err:
        LOG.warning("%s: citation %s failed: %s", job.source.title, job.kind, err)
        result.status = STATUS_ERROR
        result.no_answer = is_no_answer(err)
        result.error = str(err)
    result.searched_at = time.time()
    return result


# ------------------------------------------------------------
#
# CitationScanner
#
# ------------------------------------------------------------
class CitationScanner:
    """
    Run citation jobs, using and filling the cache, with each source's
    request limits, and the Record Scan's waiting out of "too many requests"
    and asking again after no answer (see RecordScanner). After ``run``, ``deferred[source_id]`` counts jobs
    left for the next scan and ``stopped[source_id]`` says why.
    """

    def __init__(self, cache: CitationCache | None = None) -> None:
        """Set up a scanner; with no cache nothing is kept."""
        self.cache = cache if cache is not None else CitationCache(None)
        self.searched: dict[str, int] = {}
        self.deferred: dict[str, int] = {}
        self.stopped: dict[str, str] = {}
        self.waits: dict[str, int] = {}
        self.unanswered: dict[str, int] = {}
        self._clock: Callable[[], float] = time.monotonic

    def _wait(
        self,
        source: RecordSource,
        result: CitationSearch,
        refusals: int,
        cancel: threading.Event | None,
        on_wait: Callable[[RecordSource, float], None] | None,
    ) -> bool:
        """Wait as a throttled site asked; False when cancelled meanwhile."""
        if result.retry_after:
            delay = float(result.retry_after)
        else:
            delay = min(
                THROTTLE_FIRST_WAIT * 2 ** max(0, refusals - 1), THROTTLE_MAX_BACKOFF
            )
        delay = min(max(delay, 0.0), THROTTLE_MAX_WAIT)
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

    def run(
        self,
        jobs: Iterable[CitationJob],
        on_result: Callable[[CitationJob, CitationSearch, bool], None],
        use_cache: bool = True,
        max_age_days: float = DEFAULT_MAX_AGE_DAYS,
        cancel: threading.Event | None = None,
        on_wait: Callable[[RecordSource, float], None] | None = None,
        save_every: int = 25,
    ) -> int:
        """
        Run the jobs in order and return how many were answered (saved
        results count). The cache is saved every ``save_every`` answers, so
        a long scan that is stopped keeps what it found.
        """
        limiters: dict[str, RateLimiter] = {}
        self.searched, self.deferred, self.stopped, self.waits = {}, {}, {}, {}
        self.unanswered = {}
        done = 0
        for job in jobs:
            if cancel is not None and cancel.is_set():
                break
            source = job.source
            sid = source.source_id
            result = (
                self.cache.get(
                    sid, job.handle, job.kind, job.key, job.fingerprint, max_age_days
                )
                if use_cache
                else None
            )
            from_cache = result is not None
            if result is None:
                reason = self.stopped.get(sid) or RecordScanner._out_of_requests(
                    source, self.searched.get(sid, 0)
                )
                if reason:
                    self.stopped[sid] = reason
                    self.deferred[sid] = self.deferred.get(sid, 0) + 1
                    continue
                limiter = limiters.setdefault(sid, RateLimiter(source.min_interval))
                limiter.wait(cancel)
                if cancel is not None and cancel.is_set():
                    break
                result = ask(job)
                refusals = 0
                asked_again = False
                while True:
                    if result.throttled:
                        refusals += 1
                        if not self._wait(source, result, refusals, cancel, on_wait):
                            break
                    elif result.no_answer and not asked_again:
                        asked_again = True
                        if not pause_before_retry(cancel):
                            break
                    else:
                        break
                    limiter.wait(cancel)
                    result = ask(job)
                if result.throttled:
                    self.stopped[sid] = STOP_THROTTLED
                    self.deferred[sid] = self.deferred.get(sid, 0) + 1
                    continue
                if result.signed_out:
                    # Stop at once: every later request would fail too.
                    self.stopped[sid] = (
                        STOP_UNAVAILABLE if result.unavailable else STOP_SIGNED_OUT
                    )
                    self.deferred[sid] = self.deferred.get(sid, 0) + 1
                    continue
                if result.no_answer:
                    self.unanswered[sid] = self.unanswered.get(sid, 0) + 1
                    if self.unanswered[sid] >= MAX_UNANSWERED:
                        self.stopped[sid] = STOP_UNAVAILABLE
                        self.deferred[sid] = self.deferred.get(sid, 0) + 1
                        continue
                elif result.status != STATUS_UNSUPPORTED:
                    self.unanswered[sid] = 0
                if result.status != STATUS_UNSUPPORTED:
                    self.searched[sid] = self.searched.get(sid, 0) + 1
                self.cache.put(result)
            on_result(job, result, from_cache)
            done += 1
            if save_every and done % save_every == 0:
                self.cache.save()
        self.cache.save()
        return done


def result_age_text(searched_at: float, now: float | None = None) -> str:
    """Return how long ago something was searched, for a tooltip."""
    if not searched_at:
        return ""
    now = time.time() if now is None else now
    days = int(max(0.0, now - searched_at) // 86400)
    if days == 0:
        return _("today")
    if days == 1:
        return _("yesterday")
    return _("%d days ago") % days
