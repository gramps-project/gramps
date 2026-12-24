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

"""Database scanning and report text for the GWizard Citation Fix tool."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
import os
import re
import traceback
from collections import Counter, defaultdict
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.plugins.tool.gwizardcitationshared import (
    detect_title_elements,
    is_debris_text,
    is_tree_source_title,
    normalize_source_title,
    note_text,
    repeated_citation_holders,
    repeated_note_holders,
)

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)


LONG_NOTE_CHARS = 2000

_VITAL_EVENT_PRIORITY_ORDER = (
    "Birth",
    "Death",
    "Marriage",
    "Burial",
    "Baptism",
    "Census",
    "Residence",
)
_VITAL_EVENT_PRIORITY_BASE = {
    "Birth": 400,
    "Death": 400,
    "Marriage": 400,
    "Burial": 300,
    "Baptism": 300,
    "Census": 200,
    "Residence": 100,
}
_VITAL_EVENT_SOURCE_HINTS = {
    "Birth": ("birth", "births"),
    "Death": ("death", "deaths", "obituary", "obituaries"),
    "Marriage": ("marriage", "marriages", "wedding", "weddings"),
    "Burial": ("burial", "burials", "grave", "cemetery", "memorial", "funeral"),
    "Baptism": ("baptism", "baptisms", "christening", "christenings"),
    "Census": ("census", "censuses", "enumeration"),
    "Residence": ("residence", "residences", "directory", "directories", "address"),
}
_INTERNAL_EVENT_TYPES = {
    "_PPEXCLUDE",
    "_PREF",
    "_FSLINK",
    "_STAT",
    "_UID",
    "_FSFTID",
}


def _is_reportable_event_type(event_type: str) -> bool:
    """Return whether an event type represents evidence-bearing life data."""
    return bool(event_type) and event_type not in _INTERNAL_EVENT_TYPES


def _source_matches_vital_event(event_type: str, source_title: str) -> bool:
    """Return whether a source title suggests evidence for an event type."""
    title = source_title.casefold()
    return any(
        re.search(r"\b%s\b" % re.escape(hint), title)
        for hint in _VITAL_EVENT_SOURCE_HINTS.get(event_type, ())
    )


def _date_priority_bonus(event_date: Any) -> tuple[int, str]:
    """Return a date-completeness score and its report label."""
    if event_date.get_year_valid():
        if event_date.get_month_valid() and event_date.get_day_valid():
            return 20, _("complete date")
        if event_date.get_month_valid():
            return 15, _("year and month")
        return 10, _("year only")
    return 0, ""


# --- Heuristics used by the placement / hygiene checks ----------------------
_MARKUP_RE = re.compile(r"</?[A-Za-z][^<>]*>")
_ACCESS_RE = re.compile(
    r"\b(?:accessed|viewed|retrieved|downloaded)\s+(?:on\s+)?"
    r"(?:\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)
_YEAR_RANGE_RE = re.compile(r"\b\d{4}\s*[-\u2013]\s*(?:\d{4}|current|present)\b", re.I)
_URL_RE = re.compile(r"^(?:https?://|www\.)", re.IGNORECASE)
_URL_IN_TEXT_RE = re.compile(r"(?:https?://|www\.)", re.IGNORECASE)
_FILENAME_RE = re.compile(r"\.(?:jpe?g|png|gif|tiff?|bmp|pdf|docx?|txt|html?)$", re.I)
_DOMAIN_RE = re.compile(r"^[\w-]+(?:\.[\w-]+)+$")
_PLACEHOLDER_TITLES = {"", "unknown", "untitled", "none", "n/a", "na", "source"}
# Words that suggest text names a collection/record set (source-level data).
_COLLECTION_WORDS = re.compile(
    r"\b(index|indexes|indices|records?|registry|registries|collection|"
    r"lists?|crossings|manifests?|database|census|certificates)\b",
    re.IGNORECASE,
)
# Words that suggest real pinpoint detail (citation-level data).
_PINPOINT_WORDS = re.compile(
    r"\b(sheet|line|page|pg|enumeration|ed|roll|frame|image|film|folio|"
    r"book|volume|vol|number|entry|person id|item|certificate (?:no|number)|"
    r"plot|section|lot)\b|\b(?:pp?|no)\.|#",
    re.IGNORECASE,
)


def _citation_detail_category(title: str) -> str:
    """Return the report category that describes a source's expected detail."""
    text = (title or "").casefold()
    if "familysearch family tree" in text:
        return "tree"
    if "find a grave" in text or "billiongraves" in text:
        return "memorial"
    if "census" in text:
        return "census"
    if "death certificate" in text:
        return "death_certificate"
    if "familysearch" in text:
        return "familysearch"
    if "ancestry" in text or "index" in text or "database" in text:
        return "index"
    return ""


def _citation_has_expected_detail(category: str, page: str) -> bool:
    """Return whether Page/detail has the expected identifier for its source."""
    text = (page or "").casefold()
    patterns = {
        "tree": r"\b(?:entry for|person id)\b",
        "memorial": r"\bmemorial id\b",
        "census": r"\b(?:roll|page|sheet|ed|enumeration district|image|film)\b",
        "death_certificate": r"\b(?:certificate|record|file|registration)\s*(?:no\.?|number|#)?\b",
        "familysearch": r"\b(?:familysearch record|entry for|person id)\b",
        "index": r"\b(?:entry|record|certificate|file|image|page|number)\b|\bno\.",
    }
    return bool(patterns.get(category) and re.search(patterns[category], text, re.I))


def _note_has_recoverable_detail(text: str) -> bool:
    """Return whether note text contains a supported structured identifier."""
    return bool(
        re.search(
            r"(?:entry\s+for|person\s+id|memorial\s+id|ark:/\d+/1:1:|"
            r"certificate\s+(?:no|number)|registration\s+(?:no|number)|"
            r"file\s+(?:no|number)|\b(?:roll|sheet|image|film|enumeration district)\b)",
            text or "",
            re.I,
        )
    )


def _page_template(page: str) -> str:
    """Collapse names, ids, dates and numbers so look-alike pages group together."""
    text = " ".join((page or "").split())
    text = re.sub(r"person ID [A-Z0-9]{3,5}-[A-Z0-9]{2,5}", "person ID <ID>", text)
    text = re.sub(r"entry for [^,]+,", "entry for <NAME>,", text)
    text = re.sub(r"\b\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}\b", "<DATE>", text)
    text = re.sub(r"\d+", "#", text)
    return text


# Lowercase words that properly start a page: Evidence Explained style
# "entry for ...", and pinpoint detail such as "page 5" or "roll 12".
_LEGIT_LOWER_START = re.compile(
    r"^(?:(?:entry|page|pages|pg|sheet|roll|frame|image|film|folio|vol|"
    r"volume|book|line|item|plot|section|lot|number|digital|record)\b|(?:pp?|no)\.)",
    re.IGNORECASE,
)


def _page_is_fragment(page: str) -> bool:
    """True if the text looks cut off at the start (begins lowercase, or has a
    closing parenthesis before any opening one).

    A web address and the usual lowercase openers ("entry for ...",
    "page 5") are complete values, not fragments.
    """
    text = (page or "").strip()
    if not text:
        return False
    if _URL_RE.match(text):
        return False
    if text[0].islower():
        return not _LEGIT_LOWER_START.match(text)
    close, opened = text.find(")"), text.find("(")
    return close != -1 and (opened == -1 or close < opened)


def _page_looks_like_source_text(page: str) -> bool:
    """Collection-style wording with no pinpoint detail: probably belongs in the
    source title, not the citation page."""
    text = (page or "").strip()
    if not text or _ACCESS_RE.search(text) or _URL_RE.match(text):
        return False
    return bool(_COLLECTION_WORDS.search(text)) and not _PINPOINT_WORDS.search(text)


def _strip_the(text: str) -> str:
    """
    Return the text in lower case with spaces collapsed and a leading "the " removed.
    """
    low = " ".join((text or "").lower().split())
    return low[4:] if low.startswith("the ") else low


def _loose_key(title: str, strip_year_ranges: bool = False) -> str:
    """Very forgiving title key: case, punctuation, '&', 'U.S.' and 'the' ignored."""
    text = (title or "").lower().replace("&", " and ")
    if strip_year_ranges:
        text = _YEAR_RANGE_RE.sub(" ", text)
    tokens = re.sub(r"[^a-z0-9]+", " ", text).split()
    return " ".join(t for t in tokens if t not in ("u", "s", "the"))


def _title_problems(text: str) -> list[str]:
    """Hygiene problems in a source title/author/publication string."""
    problems = []
    if _MARKUP_RE.search(text):
        problems.append("html markup")
    if text != text.strip() or "  " in text:
        problems.append("stray whitespace")
    stripped = text.strip()
    if stripped[:1] in ('"', "'", "\u201c") and len(stripped) > 1:
        problems.append("leading quote mark")
    return problems


def _known_site_names() -> set[str]:
    """Return lower-cased gold-standard repository names ("Legacy.com")."""
    try:
        from gramps.plugins.tool.gw_goldstandardrepos import GoldStandardRepositories

        return {name.casefold() for name in GoldStandardRepositories.get_names()}
    except Exception:
        return set()


def kind_of_non_title(title: str) -> str:
    """Return 'url', 'filename', 'domain' when the title is not a real title.

    A proper site name that merely looks like a domain ("Legacy.com") is a
    real title, so names of known repositories are not flagged.
    """
    t = (title or "").strip()
    if _URL_RE.match(t):
        return "url"
    if _FILENAME_RE.search(t):
        return "filename"
    if " " not in t and _DOMAIN_RE.match(t) and t.casefold() not in _known_site_names():
        return "domain"
    return ""


_kind_of_non_title = kind_of_non_title  # backward-compatible private name


# ------------------------------------------------------------
#
# _ScanErrors
#
# ------------------------------------------------------------
class _ScanErrors:
    """Collects exceptions raised by Gramps methods during a scan.

    Identical failures are grouped (same step, same function, same message) so
    one broken method on 3,000 citations gives one line with a count and one
    example id, not 3,000 lines. Only the first of each kind goes to the log.
    """

    def __init__(self) -> None:
        """Start with no errors."""
        self._groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    def record(self, where: str, exc: BaseException, obj: Any = None) -> None:
        """Count an error, grouped by where, function, type and message."""
        try:
            frames = traceback.extract_tb(exc.__traceback__)
            func = frames[-1].name if frames else "?"
        except Exception:
            func = "?"
        message = " ".join(str(exc).split())[:120]
        key = (where, func, type(exc).__name__, message)
        group = self._groups.get(key)
        if group is None:
            group = {
                "where": where,
                "function": func,
                "error_type": type(exc).__name__,
                "message": message,
                "count": 0,
                "example": self._describe(obj),
            }
            self._groups[key] = group
            LOG.warning(
                "GWizard report: %s failed in %s: %s: %s",
                where,
                func,
                group["error_type"],
                message,
                exc_info=exc,
            )
        group["count"] += 1

    @staticmethod
    def _describe(obj: Any) -> str:
        """Best-effort id of the object being inspected; must never raise."""
        if obj is None:
            return ""
        for name in ("get_gramps_id", "get_handle"):
            try:
                value = getattr(obj, name)()
                if value:
                    return str(value)
            except Exception:
                pass
        return ""

    def as_list(self) -> list[dict[str, Any]]:
        """Return the error groups, most frequent first."""
        return sorted(self._groups.values(), key=lambda g: -g["count"])


# ------------------------------------------------------------
#
# GWizardCitationReport
#
# ------------------------------------------------------------
class GWizardCitationReport:
    """Handles the algorithmic parsing, database scanning, and text generation."""

    def __init__(self) -> None:
        """Start with no scan errors."""
        self._errors = _ScanErrors()

    @staticmethod
    def normalize_source_title(title: str) -> str:
        """Return the normalized form of a source title."""
        return normalize_source_title(title)

    @staticmethod
    def _person_has_citation(
        person: Any, db: DbReadBase | None = None, errors: Any = None
    ) -> bool:
        """True when the person, a name, or one of their events has a citation."""
        try:
            if person.get_citation_list():
                return True
            names = [person.get_primary_name()] + list(person.get_alternate_names())
            if any(name.get_citation_list() for name in names):
                return True
            if db is not None:
                for ref in person.get_event_ref_list():
                    event = db.get_event_from_handle(ref.ref)
                    if event is not None and event.get_citation_list():
                        return True
        except Exception as exc:
            if errors is not None:
                errors.record("people: citation check", exc, person)
            else:
                LOG.exception("Failed to inspect person citations")
        return False

    @staticmethod
    def _note_text(note: Any) -> str:
        """Return the plain text of a note."""
        return note_text(note)

    def collect_placement_stats(
        self,
        sources: list[Any],
        citations: list[Any],
        repos: list[Any],
        cites_by_source: Counter,
        near_duplicates: list[list[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Checks for data sitting in the wrong field and for source hygiene.

        Read-only: nothing is modified. Each result is a plain list/dict so the
        dialogs can reuse it later.
        """
        out: dict[str, Any] = {}
        src_by_handle = {str(s.get_handle()): s for s in sources}

        def _label(src: Any) -> str:
            """Return "ID 'title'" for a source."""
            return "%s '%s'" % (src.get_gramps_id(), str(src.get_title() or ""))

        # --- Source field hygiene ---------------------------------------
        markup_sources, citation_style, non_titles, placeholders = [], [], [], []
        for src in sources:
            try:
                title = str(src.get_title() or "")
                fields = {
                    "title": title,
                    "author": str(src.get_author() or ""),
                    "publication": str(src.get_publication_info() or ""),
                    "abbreviation": str(src.get_abbreviation() or ""),
                }
                row = {
                    "gramps_id": str(src.get_gramps_id() or ""),
                    "title": title,
                    "citations": cites_by_source.get(str(src.get_handle()), 0),
                }
                bad = {
                    name: _title_problems(text)
                    for name, text in fields.items()
                    if text and _title_problems(text)
                }
                if bad:
                    markup_sources.append(dict(row, problems=bad))
                low = title.lower()
                if len(title) > 40 and (
                    "database," in low or '",' in title or "(http" in low
                ):
                    citation_style.append(row)
                kind = _kind_of_non_title(title)
                if kind:
                    non_titles.append(dict(row, kind=kind))
                if low.strip() in _PLACEHOLDER_TITLES:
                    placeholders.append(row)
            except Exception as exc:
                self._errors.record("sources: field checks", exc, src)
        out["sources_bad_fields"] = markup_sources
        out["sources_citation_style"] = citation_style
        out["sources_non_titles"] = non_titles
        out["sources_placeholder"] = placeholders
        out["sources_unused"] = [
            {
                "gramps_id": str(s.get_gramps_id() or ""),
                "title": str(s.get_title() or ""),
            }
            for s in sources
            if cites_by_source.get(str(s.get_handle()), 0) == 0
        ]

        # --- Citation text placement ------------------------------------
        templates: Counter = Counter()
        fragments: Counter = Counter()  # source label -> count
        access_in_page = 0
        access_in_page_no_date = 0
        source_like_pages: dict[str, set] = defaultdict(set)
        empty_cits = 0
        empty_by_source: Counter = Counter()
        distinct_pages = set()
        for cit in citations:
            try:
                page = (cit.get_page() or "").strip()
                src = src_by_handle.get(str(cit.get_reference_handle()))
                label = _label(src) if src is not None else "(missing source)"
                has_date = not cit.get_date_object().is_empty()
                if page:
                    distinct_pages.add(page)
                    templates[_page_template(page)] += 1
                    if _page_is_fragment(page):
                        fragments[label] += 1
                    if _ACCESS_RE.search(page):
                        access_in_page += 1
                        if not has_date:
                            access_in_page_no_date += 1
                    if _page_looks_like_source_text(page):
                        source_like_pages[label].add(page)
                if not (
                    page
                    or has_date
                    or cit.get_attribute_list()
                    or cit.get_note_list()
                    or cit.get_media_list()
                ):
                    empty_cits += 1
                    empty_by_source[label] += 1
            except Exception as exc:
                self._errors.record("citations: page/date/empty checks", exc, cit)
                continue
        out["page_distinct"] = len(distinct_pages)
        out["page_templates"] = templates.most_common(5)
        out["page_fragments"] = fragments.most_common()
        out["page_access_dates"] = access_in_page
        out["page_access_dates_no_date"] = access_in_page_no_date
        out["page_source_like"] = {k: sorted(v) for k, v in source_like_pages.items()}
        out["citations_empty"] = empty_cits
        out["citations_empty_by_source"] = empty_by_source.most_common(5)

        # --- Duplicate sources the strict title match misses ------------
        known = [frozenset(r["gramps_id"] for r in g) for g in near_duplicates]
        rows = []
        for src in sources:
            rows.append(
                {
                    "gramps_id": str(src.get_gramps_id() or ""),
                    "title": str(src.get_title() or ""),
                }
            )

        def _groups(strip: bool) -> list[list[dict[str, Any]]]:
            """
            Return the groups of two or more sources with the same loose title key.
            """
            buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in rows:
                key = _loose_key(row["title"], strip)
                if key and row["title"].strip().lower() not in _PLACEHOLDER_TITLES:
                    buckets[key].append(row)
            return [g for g in buckets.values() if len(g) > 1]

        safe = [
            g
            for g in _groups(False)
            if frozenset(r["gramps_id"] for r in g) not in known
        ]
        safe_sets = known + [frozenset(r["gramps_id"] for r in g) for g in safe]
        versions = [
            g
            for g in _groups(True)
            if frozenset(r["gramps_id"] for r in g) not in safe_sets
        ]
        out["dupes_loose"] = safe  # same title once 'U.S.' etc. is ignored
        out["dupes_year_variants"] = versions  # same title, different year range

        # --- Repository hygiene -----------------------------------------
        used_repos = set()
        for src in sources:
            try:
                for ref in src.get_reporef_list():
                    used_repos.add(str(ref.ref))
            except Exception as exc:
                self._errors.record("sources: repository links", exc, src)
                continue
        repo_unused, repo_dup_addr, repo_packed_name = [], [], []
        for repo in repos:
            try:
                name = str(repo.get_name() or "")
                rid = str(repo.get_gramps_id() or "")
                if str(repo.get_handle()) not in used_repos:
                    repo_unused.append({"gramps_id": rid, "name": name})
                for addr in repo.get_address_list():
                    street = str(addr.get_street() or "").strip()
                    if street and _strip_the(street) == _strip_the(name):
                        repo_dup_addr.append({"gramps_id": rid, "name": name})
                        break
                    if street and (
                        len(street) > 60
                        or (
                            len(street) > len(name)
                            and _strip_the(street).startswith(_strip_the(name))
                        )
                    ):
                        repo_packed_name.append({"gramps_id": rid, "name": name})
                        break
            except Exception as exc:
                self._errors.record("repositories: address checks", exc, repo)
                continue
        out["repos_unused"] = repo_unused
        out["repos_address_is_name"] = repo_dup_addr
        out["repos_packed_address"] = repo_packed_name
        repo_names = {
            str(repo.get_handle()): str(repo.get_name() or "") for repo in repos
        }
        out["sources_multiple_repositories"] = []
        for source in sources:
            refs = list(source.get_reporef_list())
            if len(refs) > 1:
                out["sources_multiple_repositories"].append(
                    {
                        "gramps_id": str(source.get_gramps_id() or ""),
                        "title": str(source.get_title() or ""),
                        "repositories": [
                            repo_names.get(str(ref.ref), str(ref.ref or ""))
                            for ref in refs
                        ],
                        "citations": cites_by_source.get(str(source.get_handle()), 0),
                    }
                )
        return out

    def collect_db_stats(self, db: DbReadBase) -> dict[str, Any]:
        """Scan records needed for citation coverage and hygiene reports."""
        self._errors = _ScanErrors()

        def _safe_list(method_name: str) -> list[Any]:
            """Return all objects from a database iterator, recording any error."""
            try:
                return list(getattr(db, method_name)())
            except Exception as exc:
                self._errors.record("database iteration (%s)" % method_name, exc, None)
                return []

        people = _safe_list("iter_people")
        families = _safe_list("iter_families")
        sources = _safe_list("iter_sources")
        citations = _safe_list("iter_citations")
        repos = _safe_list("iter_repositories")
        notes = _safe_list("iter_notes")
        media_objs = _safe_list("iter_media")
        events = _safe_list("iter_events")

        stats: dict[str, Any] = {
            "people": len(people),
            "sources": len(sources),
            "repositories": len(repos),
            "citations": len(citations),
            "notes": len(notes),
            "media": len(media_objs),
        }

        # Citations ----------------------------------------------------
        cites_by_source: Counter = Counter()
        no_page = 0
        with_media = 0
        source_handles = {str(source.get_handle() or "") for source in sources}
        citations_missing_source: list[dict[str, str]] = []
        for cit in citations:
            try:
                src_handle = cit.get_reference_handle()
                if src_handle:
                    cites_by_source[str(src_handle)] += 1
                if not src_handle or str(src_handle) not in source_handles:
                    citations_missing_source.append(
                        {
                            "gramps_id": str(cit.get_gramps_id() or ""),
                            "source_handle": str(src_handle or ""),
                            "page": str(cit.get_page() or "").strip(),
                        }
                    )
                if not (cit.get_page() or "").strip():
                    no_page += 1
                if cit.get_media_list():
                    with_media += 1
            except Exception as exc:
                self._errors.record(
                    "citations: source link/page/media counts", exc, cit
                )
                continue
        stats["citations_no_page"] = no_page
        stats["citations_with_media"] = with_media
        stats["citations_without_media"] = max(0, len(citations) - with_media)
        stats["citations_with_page"] = max(0, len(citations) - no_page)
        stats["citations_missing_source"] = citations_missing_source

        # Citation linkage integrity -----------------------------------
        referenced_citations: Counter = Counter()
        citation_backlink_examples: dict[str, list[str]] = defaultdict(list)
        for object_type, iterator_name in (
            ("Person", "iter_people"),
            ("Family", "iter_families"),
            ("Event", "iter_events"),
            ("Place", "iter_places"),
            ("Source", "iter_sources"),
            ("Repository", "iter_repositories"),
        ):
            try:
                for obj in getattr(db, iterator_name)():
                    handles = (
                        obj.get_all_citation_lists()
                        if hasattr(obj, "get_all_citation_lists")
                        else obj.get_citation_list()
                    )
                    for handle in handles or []:
                        citation_handle = str(handle or "")
                        if not citation_handle:
                            continue
                        referenced_citations[citation_handle] += 1
                        if len(citation_backlink_examples[citation_handle]) < 3:
                            citation_backlink_examples[citation_handle].append(
                                object_type
                            )
            except Exception as exc:
                self._errors.record(
                    "citations: linkage scan (%s)" % object_type, exc, None
                )
        stats["citation_reference_count"] = sum(referenced_citations.values())
        stats["citation_referenced_objects"] = len(referenced_citations)
        stats["citation_orphans"] = [
            str(citation.get_gramps_id() or "")
            for citation in citations
            if str(citation.get_handle() or "") not in referenced_citations
        ]
        stats["citation_missing_backlinks"] = [
            {
                "gramps_id": str(citation.get_gramps_id() or ""),
                "handle": str(citation.get_handle() or ""),
            }
            for citation in citations
            if str(citation.get_handle() or "") not in referenced_citations
        ]
        stats["citation_fanout"] = Counter(referenced_citations.values())
        missing_page_by_source: Counter = Counter()
        citation_notes_with_urls: Counter = Counter()
        for cit in citations:
            try:
                source_handle = str(cit.get_reference_handle() or "")
                if not (cit.get_page() or "").strip():
                    missing_page_by_source[source_handle] += 1
                    for note_handle in cit.get_note_list():
                        note = db.get_note_from_handle(note_handle)
                        if note is not None and _URL_IN_TEXT_RE.search(
                            self._note_text(note)
                        ):
                            citation_notes_with_urls[source_handle] += 1
                            break
            except Exception as exc:
                self._errors.record("citations: evidence placement scan", exc, cit)
        stats["citations_no_page_by_source"] = missing_page_by_source
        stats["citation_notes_with_urls_by_source"] = citation_notes_with_urls

        # Sources ------------------------------------------------------
        conflated_sources = []
        source_rows = []
        norm_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        tree_handles = set()
        for src in sources:
            title = str(src.get_title() or "")
            handle = str(src.get_handle() or "")
            row = {
                "title": title,
                "gramps_id": str(src.get_gramps_id() or ""),
                "handle": handle,
                "repo_count": len(list(src.get_reporef_list())),
                "citations": cites_by_source.get(handle, 0),
            }
            source_rows.append(row)
            if is_tree_source_title(title):
                tree_handles.add(handle)
            elements = detect_title_elements(title)
            if len(elements) >= 2:
                conflated_sources.append(dict(row, elements_detected=elements))
            key = normalize_source_title(title)
            if key:
                norm_groups[key].append(row)

        stats["source_rows"] = source_rows
        stats["conflated_sources"] = conflated_sources
        stats["sources_no_repo"] = [r for r in source_rows if r["repo_count"] == 0]
        stats["near_duplicates"] = [g for g in norm_groups.values() if len(g) > 1]
        stats["tree_citations"] = sum(cites_by_source[h] for h in tree_handles)
        tree_high = 0
        for cit in citations:
            try:
                if (
                    str(cit.get_reference_handle()) in tree_handles
                    and int(cit.get_confidence_level()) >= 3
                ):
                    tree_high += 1
            except Exception as exc:
                self._errors.record("citations: confidence level", exc, cit)
                continue
        stats["tree_conf_high"] = tree_high
        stats["tree_source_rows"] = [
            row
            for row in source_rows
            if row["handle"] in tree_handles and row["citations"]
        ]

        # Citation detail completeness by source type ------------------
        source_titles = {
            str(source.get_handle() or ""): str(source.get_title() or "")
            for source in sources
        }
        detail_audit: dict[str, dict[str, Any]] = {}
        for citation in citations:
            try:
                source_handle = str(citation.get_reference_handle() or "")
                title = source_titles.get(source_handle, "")
                category = _citation_detail_category(title)
                if not category:
                    continue
                page = str(citation.get_page() or "").strip()
                detail_row = detail_audit.setdefault(
                    category,
                    {"total": 0, "missing": 0, "sources": Counter(), "examples": []},
                )
                detail_row["total"] += 1
                if not _citation_has_expected_detail(category, page):
                    detail_row["missing"] += 1
                    detail_row["sources"][title] += 1
                    if any(
                        _note_has_recoverable_detail(self._note_text(note))
                        for note_handle in citation.get_note_list() or []
                        if (note := db.get_note_from_handle(note_handle)) is not None
                    ):
                        detail_row.setdefault("recoverable", 0)
                        detail_row["recoverable"] += 1
                    if len(detail_row["examples"]) < 5:
                        detail_row["examples"].append(
                            {
                                "gramps_id": str(citation.get_gramps_id() or ""),
                                "page": page,
                            }
                        )
            except Exception as exc:
                self._errors.record(
                    "citations: detail completeness scan", exc, citation
                )
        stats["citation_detail_audit"] = detail_audit

        # Citation evidence profile ------------------------------------
        evidence_profile: Counter = Counter()
        unclassified = 0
        for citation in citations:
            try:
                attributes = {
                    str(attribute.get_type() or ""): str(attribute.get_value() or "")
                    for attribute in citation.get_attribute_list()
                }
                source_type = attributes.get("Source Type", "")
                information_type = attributes.get("Information Type", "")
                evidence_type = attributes.get("Evidence Type", "")
                if source_type and information_type and evidence_type:
                    evidence_profile[
                        (source_type, information_type, evidence_type)
                    ] += 1
                else:
                    unclassified += 1
            except Exception as exc:
                self._errors.record("citations: evidence profile scan", exc, citation)
        stats["citation_evidence_profile"] = evidence_profile
        stats["citations_unclassified"] = unclassified

        # Repositories -------------------------------------------------
        stats["repo_rows"] = [
            {
                "name": str(repo.get_name() or ""),
                "gramps_id": str(repo.get_gramps_id() or ""),
                "handle": str(repo.get_handle() or ""),
            }
            for repo in repos
        ]

        # Placement / hygiene checks (read-only) ------------------------
        try:
            stats.update(
                self.collect_placement_stats(
                    sources,
                    citations,
                    repos,
                    cites_by_source,
                    stats["near_duplicates"],
                )
            )
        except Exception as exc:
            self._errors.record("new placement checks (all skipped)", exc, None)

        # People -------------------------------------------------------
        stats["people_unsourced"] = sum(
            1
            for person in people
            if not self._person_has_citation(person, db, self._errors)
        )

        # Event citation coverage --------------------------------------
        coverage: dict[str, Counter] = defaultdict(Counter)
        unsourced_events: dict[str, list[dict[str, str]]] = defaultdict(list)
        for event in events:
            try:
                event_type = str(event.get_type() or "")
                if not _is_reportable_event_type(event_type):
                    continue
                if not event_type:
                    event_type = _("Unknown event")
                coverage[event_type]["total"] += 1
                if event.get_citation_list():
                    coverage[event_type]["cited"] += 1
                else:
                    coverage[event_type]["uncited"] += 1
                    if len(unsourced_events[event_type]) < 5:
                        unsourced_events[event_type].append(
                            {
                                "gramps_id": str(event.get_gramps_id() or ""),
                                "description": str(event.get_description() or ""),
                            }
                        )
            except Exception as exc:
                self._errors.record("events: citation coverage scan", exc, event)
        stats["event_citation_coverage"] = {
            event_type: dict(counts)
            for event_type, counts in coverage.items()
            if counts["total"]
        }
        stats["events_uncited_examples"] = dict(unsourced_events)

        marriage_signatures: dict[tuple[str, str], list[str]] = defaultdict(list)
        for event in events:
            try:
                if str(event.get_type() or "") != "Marriage":
                    continue
                date = event.get_date_object()
                date_key = str(date.serialize()) if date and not date.is_empty() else ""
                place_handle = str(event.get_place_handle() or "")
                place = db.get_place_from_handle(place_handle) if place_handle else None
                place_key = str(place.get_title() or "").casefold() if place else ""
                if date_key or place_key:
                    marriage_signatures[(date_key, place_key)].append(
                        str(event.get_gramps_id() or "")
                    )
            except Exception as exc:
                self._errors.record("events: duplicate marriage scan", exc, event)
        stats["duplicate_marriage_events"] = [
            {"date": date, "place": place, "event_ids": ids}
            for (date, place), ids in marriage_signatures.items()
            if len(ids) > 1
        ]

        # Person-facing vital event coverage ---------------------------
        source_titles_by_handle = {
            str(source.get_handle() or ""): str(source.get_title() or "")
            for source in sources
        }
        citation_source_titles: dict[str, str] = {}
        for citation in citations:
            try:
                citation_source_titles[str(citation.get_handle() or "")] = (
                    source_titles_by_handle.get(
                        str(citation.get_reference_handle() or ""), ""
                    )
                )
            except Exception as exc:
                self._errors.record(
                    "citations: vital event source index", exc, citation
                )

        event_rows: dict[str, dict[str, Any]] = {}
        for event in events:
            try:
                event_date = event.get_date_object()
                date_bonus, date_label = _date_priority_bonus(event_date)
                date_text = (
                    str(glocale.date_displayer.display(event_date) or "").strip()
                    if not event_date.is_empty()
                    else ""
                )
                place_text = ""
                place_handle = str(event.get_place_handle() or "")
                if place_handle:
                    try:
                        place = db.get_place_from_handle(place_handle)
                        place_text = str(place.get_title() or "") if place else ""
                    except Exception as exc:
                        self._errors.record("events: vital place lookup", exc, event)
                event_rows[str(event.get_handle() or "")] = {
                    "gramps_id": str(event.get_gramps_id() or ""),
                    "type": str(event.get_type() or _("Unknown event")),
                    "description": str(event.get_description() or ""),
                    "cited": bool(event.get_citation_list()),
                    "citation_handles": {
                        str(handle) for handle in event.get_citation_list() if handle
                    },
                    "date": date_text,
                    "date_bonus": date_bonus,
                    "date_label": date_label,
                    "place": place_text,
                    "has_place": bool(place_handle and place_text),
                }
            except Exception as exc:
                self._errors.record("events: person coverage index", exc, event)

        linked_events_by_person: dict[str, set[str]] = defaultdict(set)
        direct_citations_by_person: dict[str, set[str]] = defaultdict(set)
        citations_by_person: dict[str, set[str]] = defaultdict(set)
        for person in people:
            try:
                person_handle = str(person.get_handle() or "")
                direct_handles = {
                    str(handle) for handle in person.get_citation_list() if handle
                }
                direct_citations_by_person[person_handle].update(direct_handles)
                citations_by_person[person_handle].update(direct_handles)
                for ref in person.get_event_ref_list():
                    event_handle = str(ref.ref or "")
                    event = event_rows.get(event_handle)
                    if event is None:
                        continue
                    linked_events_by_person[person_handle].add(event_handle)
                    citations_by_person[person_handle].update(event["citation_handles"])
            except Exception as exc:
                self._errors.record("people: vital event citation index", exc, person)

        for family in families:
            try:
                person_handles = {
                    str(handle)
                    for handle in (
                        family.get_father_handle(),
                        family.get_mother_handle(),
                    )
                    if handle
                }
                family_citations = {
                    str(handle) for handle in family.get_citation_list() if handle
                }
                family_events = []
                for ref in family.get_event_ref_list():
                    event_handle = str(ref.ref or "")
                    event = event_rows.get(event_handle)
                    if event is not None:
                        family_events.append((event_handle, event))
                for person_handle in person_handles:
                    citations_by_person[person_handle].update(family_citations)
                    for event_handle, event in family_events:
                        citations_by_person[person_handle].update(
                            event["citation_handles"]
                        )
                        if event["type"] == "Marriage":
                            linked_events_by_person[person_handle].add(event_handle)
            except Exception as exc:
                self._errors.record("families: vital event citation index", exc, family)

        # Enrich possible duplicate marriage groups for manual review.
        person_names = {
            str(person.get_handle() or ""): str(
                person.get_primary_name().get_name()
                if person.get_primary_name() is not None
                else ""
            )
            for person in people
        }
        marriage_details: dict[str, dict[str, Any]] = {}
        for event in events:
            event_id = str(event.get_gramps_id() or "")
            if event_id not in {
                event_id
                for group in stats["duplicate_marriage_events"]
                for event_id in group["event_ids"]
            }:
                continue
            marriage_details[event_id] = {
                "event_id": event_id,
                "families": [],
                "citations": [],
            }
            for citation_handle in event.get_citation_list() or []:
                citation = next(
                    (
                        item
                        for item in citations
                        if str(item.get_handle()) == str(citation_handle)
                    ),
                    None,
                )
                if citation is not None:
                    marriage_details[event_id]["citations"].append(
                        {
                            "citation_id": str(citation.get_gramps_id() or ""),
                            "source": source_titles_by_handle.get(
                                str(citation.get_reference_handle() or ""), ""
                            ),
                            "page": str(citation.get_page() or ""),
                            "notes": len(citation.get_note_list() or []),
                            "media": len(citation.get_media_list() or []),
                        }
                    )
        for family in families:
            spouses = [
                person_names.get(str(handle), "")
                for handle in (
                    family.get_father_handle(),
                    family.get_mother_handle(),
                )
                if handle
            ]
            family_id = str(family.get_gramps_id() or "")
            for ref in family.get_event_ref_list():
                event = event_rows.get(str(ref.ref or ""))
                if event and event["gramps_id"] in marriage_details:
                    marriage_details[event["gramps_id"]]["families"].append(
                        {"family_id": family_id, "spouses": spouses}
                    )
        for group in stats["duplicate_marriage_events"]:
            group["details"] = [
                marriage_details.get(event_id, {"event_id": event_id})
                for event_id in group["event_ids"]
            ]
            scores = [
                len(detail.get("families", [])) * 10
                + len(detail.get("citations", [])) * 5
                + sum(
                    bool(item.get("page"))
                    + bool(item.get("notes"))
                    + bool(item.get("media"))
                    for item in detail.get("citations", [])
                )
                for detail in group["details"]
            ]
            group["recommended_event_id"] = (
                group["event_ids"][scores.index(max(scores))] if scores else ""
            )

        person_event_coverage: dict[str, Counter] = defaultdict(Counter)
        person_event_examples: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for person in people:
            try:
                primary_name = person.get_primary_name()
                person_name = (
                    str(primary_name.get_name() or "")
                    if primary_name is not None and hasattr(primary_name, "get_name")
                    else ""
                )
                person_id = str(person.get_gramps_id() or "")
                person_handle = str(person.get_handle() or "")
                for event_handle in linked_events_by_person[person_handle]:
                    event = event_rows.get(event_handle)
                    if event is None or event["type"] not in _VITAL_EVENT_PRIORITY_BASE:
                        continue
                    event_type = event["type"]
                    person_event_coverage[event_type]["total"] += 1
                    if event["cited"]:
                        person_event_coverage[event_type]["cited"] += 1
                    else:
                        person_event_coverage[event_type]["uncited"] += 1
                        all_citation_handles = citations_by_person[person_handle]
                        direct_citation_handles = direct_citations_by_person[
                            person_handle
                        ]
                        direct_matches = sorted(
                            (
                                citation_source_titles.get(handle, "")
                                for handle in direct_citation_handles
                                if _source_matches_vital_event(
                                    event_type, citation_source_titles.get(handle, "")
                                )
                            )
                        )
                        other_matches = sorted(
                            (
                                citation_source_titles.get(handle, "")
                                for handle in all_citation_handles
                                - direct_citation_handles
                                if _source_matches_vital_event(
                                    event_type, citation_source_titles.get(handle, "")
                                )
                            )
                        )
                        score = _VITAL_EVENT_PRIORITY_BASE[event_type]
                        score_factors = [
                            _("event type priority (+{points})").format(
                                points=_VITAL_EVENT_PRIORITY_BASE[event_type]
                            )
                        ]
                        if event["date_bonus"]:
                            score += event["date_bonus"]
                            score_factors.append(
                                _("{date_detail} (+{points})").format(
                                    date_detail=event["date_label"],
                                    points=event["date_bonus"],
                                )
                            )
                        if event["has_place"]:
                            score += 10
                            score_factors.append(_("place recorded (+10)"))
                        if not all_citation_handles:
                            score += 15
                            score_factors.append(
                                _("no other citations in this person's records (+15)")
                            )
                        if direct_matches:
                            score += 25
                            score_factors.append(_("matching citation on person (+25)"))
                        if other_matches:
                            score += 15
                            score_factors.append(
                                _("matching source on another personal record (+15)")
                            )
                        priority = (
                            _("HIGH")
                            if event_type
                            in ("Birth", "Death", "Marriage", "Burial", "Baptism")
                            else _("MEDIUM") if event_type == "Census" else _("LOW")
                        )
                        person_event_examples[event_type].append(
                            {
                                "person_id": person_id,
                                "person_name": person_name,
                                "event_id": event["gramps_id"],
                                "description": event["description"],
                                "date": event["date"],
                                "place": event["place"],
                                "priority": priority,
                                "priority_score": score,
                                "score_factors": score_factors,
                                "citation_count": len(all_citation_handles),
                                "matching_person_source": (
                                    direct_matches[0] if direct_matches else ""
                                ),
                                "matching_record_source": (
                                    other_matches[0] if other_matches else ""
                                ),
                            }
                        )
            except Exception as exc:
                self._errors.record("people: vital event coverage scan", exc, person)
        for event_type in person_event_examples:
            person_event_examples[event_type].sort(
                key=lambda row: (
                    -row["priority_score"],
                    row["person_name"].casefold(),
                    row["event_id"],
                )
            )
            person_event_examples[event_type] = person_event_examples[event_type][:10]
        stats["person_event_citation_coverage"] = {
            event_type: dict(counts)
            for event_type, counts in person_event_coverage.items()
            if counts["total"]
        }
        stats["person_events_uncited_examples"] = dict(person_event_examples)

        # Notes --------------------------------------------------------
        debris = []
        long_notes = []
        repeated_notes = []
        for note in notes:
            try:
                text = self._note_text(note).strip()
                preview = " ".join(text.split())[:80]
                gid = str(note.get_gramps_id() or "")
                if is_debris_text(text):
                    debris.append({"gramps_id": gid, "preview": preview})
                elif len(text) >= LONG_NOTE_CHARS:
                    long_notes.append(
                        {"gramps_id": gid, "length": len(text), "preview": preview}
                    )
            except Exception as exc:
                self._errors.record("notes: text scan", exc, note)
                continue
            try:
                holders = repeated_note_holders(db, note.get_handle())
                if holders:
                    repeated_notes.append(
                        {
                            "gramps_id": str(note.get_gramps_id() or ""),
                            "records": ", ".join(
                                row["gramps_id"] for row in holders[:5]
                            ),
                            "extra": sum(row["extra"] for row in holders),
                        }
                    )
            except Exception as exc:
                self._errors.record("notes: repeated references", exc, note)
        stats["notes_debris"] = debris
        stats["notes_repeated"] = repeated_notes

        repeated_citations = []
        for citation in citations:
            try:
                holders = repeated_citation_holders(db, citation.get_handle())
                if holders:
                    repeated_citations.append(
                        {
                            "gramps_id": str(citation.get_gramps_id() or ""),
                            "records": ", ".join(
                                row["gramps_id"] for row in holders[:5]
                            ),
                            "extra": sum(row["extra"] for row in holders),
                        }
                    )
            except Exception as exc:
                self._errors.record("citations: repeated references", exc, citation)
        stats["citations_repeated"] = repeated_citations
        stats["notes_long"] = long_notes

        # Media --------------------------------------------------------
        base_dir = ""
        try:
            from gramps.plugins.tool.gwizardmediafix import get_media_base_path

            base_dir = get_media_base_path(db)
        except Exception:
            if hasattr(db, "get_mediapath"):
                try:
                    base_dir = db.get_mediapath() or ""
                except Exception:
                    base_dir = ""

        absolute = 0
        found = 0
        missing = 0
        with_checksum = 0
        zero_refs = 0
        multi_refs = 0
        path_counts: Counter = Counter()
        basenames: Counter = Counter()

        for media in media_objs:
            try:
                raw_path = str(media.get_path() or "").strip()
                is_abs = os.path.isabs(raw_path) or raw_path[1:3] in (":\\", ":/")
                if is_abs:
                    absolute += 1
                    full_path = raw_path
                else:
                    full_path = (
                        os.path.join(base_dir, raw_path) if base_dir else raw_path
                    )

                if raw_path and os.path.exists(full_path):
                    found += 1
                elif raw_path:
                    missing += 1

                chk = str(media.get_checksum() or "").strip()
                if chk:
                    with_checksum += 1

                if raw_path:
                    path_counts[raw_path.replace("\\", "/").lower()] += 1
                    basenames[
                        os.path.basename(raw_path.replace("\\", "/")).lower()
                    ] += 1

                m_handle = media.get_handle()
                if m_handle and hasattr(db, "find_backlink_handles"):
                    try:
                        blinks = list(db.find_backlink_handles(m_handle))
                        if len(blinks) == 0:
                            zero_refs += 1
                        elif len(blinks) > 1:
                            multi_refs += 1
                    except Exception:
                        pass
            except Exception as exc:
                self._errors.record("media: path scan", exc, media)
                continue

        stats["media_absolute_count"] = absolute
        stats["media_found_count"] = found
        stats["media_missing_count"] = missing
        stats["media_with_checksum"] = with_checksum
        stats["media_zero_refs"] = zero_refs
        stats["media_multi_refs"] = multi_refs
        stats["media_duplicate_records"] = sum(
            c - 1 for c in path_counts.values() if c > 1
        )
        stats["media_dup_basenames"] = {
            base: count for base, count in basenames.items() if base and count > 1
        }

        # Media & Citation hygiene -------------------------------------
        try:
            from gramps.plugins.tool.gwizardcitationmediaengine import (
                audit_existing_citation_media_links,
                find_promotable_gallery_media,
                find_unpackable_source_media,
            )

            promotable = find_promotable_gallery_media(db)
            unpackable = find_unpackable_source_media(db)
            suspect_links = audit_existing_citation_media_links(db)

            stats["media_in_galleries_promotable"] = len(promotable)
            stats["media_on_sources_unpackable"] = len(unpackable)
            stats["suspect_citation_media"] = [
                {
                    "citation_handle": s["citation_handle"],
                    "media_handle": s["media_handle"],
                    "cit_display": s["citation_identity"].source_title
                    + (
                        " " + s["citation_identity"].page
                        if s["citation_identity"].page
                        else ""
                    ),
                    "media_name": s["media_identity"].filename,
                    "conflicts": s["compatibility"].conflicts,
                }
                for s in suspect_links
            ]
        except Exception as exc:
            self._errors.record("media: citation linking scan", exc, None)
            stats["media_in_galleries_promotable"] = 0
            stats["media_on_sources_unpackable"] = 0
            stats["suspect_citation_media"] = []

        # Events -------------------------------------------------------
        custom = 0
        for event in events:
            try:
                event_type = str(event.get_type() or "")
                if (
                    _is_reportable_event_type(event_type)
                    and event.get_type().is_custom()
                ):
                    custom += 1
            except Exception as exc:
                self._errors.record("events: custom type scan", exc, event)
                continue
        stats["custom_events_total"] = custom
        stats["scan_errors"] = self._errors.as_list()
        return stats

    @staticmethod
    def _format_scan_errors(stats: dict[str, Any]) -> list[str]:
        """Report which Gramps calls failed, so a low count is not mistaken for
        a clean database."""
        errors = stats.get("scan_errors", [])
        if not errors:
            return [_("Scan health: every check completed without errors."), ""]
        total = sum(e["count"] for e in errors)
        lines = [
            ngettext(
                "Scan health: {number_of} error in {places} place(s). Counts below "
                "for the affected steps may be incomplete.",
                "Scan health: {number_of} errors in {places} place(s). Counts below "
                "for the affected steps may be incomplete.",
                total,
            ).format(number_of=total, places=len(errors))
        ]
        for err in errors[:10]:
            first_seen = (
                " " + _("[first seen on {object}]").format(object=err["example"])
                if err["example"]
                else ""
            )
            lines.append(
                "- %s: %dx %s in %s(): %s%s"
                % (
                    err["where"],
                    err["count"],
                    err["error_type"],
                    err["function"],
                    err["message"] or _("(no message)"),
                    first_seen,
                )
            )
        if len(errors) > 10:
            lines.append(
                "- "
                + _("... and {number_of} more (see the Gramps log).").format(
                    number_of=len(errors) - 10
                )
            )
        lines.append("")
        return lines

    @staticmethod
    def _format_placement(stats: dict[str, Any]) -> list[str]:
        """Report lines for the placement / hygiene checks."""
        get = stats.get
        out: list[str] = []

        def on_source(number: int, label: str) -> str:
            """Return an indented "N on source" line."""
            return "  ↳ " + _("{number_of} on {source}").format(
                number_of=number, source=label
            )

        def id_title(row: dict[str, Any], width: int) -> str:
            """Return "ID 'title'" with the title cut to ``width``."""
            return "%s '%s'" % (row["gramps_id"], row["title"][:width])

        # Citation text in the wrong place
        frag = get("page_fragments", [])
        frag_total = sum(n for _label, n in frag)
        if frag_total:
            out.append(
                "- "
                + ngettext(
                    "Citation pages that start mid-sentence (text cut from the "
                    "source title): {number_of}.",
                    "Citation pages that start mid-sentence (text cut from the "
                    "source title): {number_of}.",
                    frag_total,
                ).format(number_of=frag_total)
            )
            out += [on_source(n, label) for label, n in frag[:3]]
        if get("page_access_dates"):
            out.append(
                "- "
                + _(
                    "Access dates typed into the page field: {number_of} "
                    "({no_date} of them have an empty citation Date)."
                ).format(
                    number_of=get("page_access_dates", 0),
                    no_date=get("page_access_dates_no_date", 0),
                )
            )
        templates = get("page_templates", [])
        if templates and get("citations_no_page", 0) < get("citations", 0):
            out.append(
                "- "
                + _(
                    "Page text is repetitive: {number_of} distinct values; most "
                    "common patterns:"
                ).format(number_of=get("page_distinct", 0))
            )
            for tmpl, n in templates[:3]:
                out.append("  ↳ %dx %s" % (n, tmpl[:90]))
        like_src = get("page_source_like", {})
        if like_src:
            out.append(
                "- "
                + ngettext(
                    "Citation pages that read like a collection name (belongs in "
                    "the source title?): {number_of} source affected.",
                    "Citation pages that read like a collection name (belongs in "
                    "the source title?): {number_of} sources affected.",
                    len(like_src),
                ).format(number_of=len(like_src))
            )
            for label, pages in list(like_src.items())[:4]:
                out.append("  ↳ %s: %s" % (label, "; ".join(pages[:2])[:100]))
        if get("citations_empty"):
            out.append(
                "- "
                + _(
                    "Completely empty citations (no page, date, attribute, note "
                    "or media): {number_of} of {total}."
                ).format(number_of=get("citations_empty", 0), total=get("citations", 0))
            )
            out += [
                on_source(n, label)
                for label, n in get("citations_empty_by_source", [])[:3]
            ]

        # Source field hygiene
        bad = get("sources_bad_fields", [])
        if bad:
            out.append(
                "- "
                + _(
                    "Sources with markup, stray quotes or stray whitespace in a "
                    "field: {number_of}."
                ).format(number_of=len(bad))
            )
            for row in bad[:4]:
                detail = "; ".join(
                    "%s (%s)" % (f, ", ".join(p)) for f, p in row["problems"].items()
                )
                out.append("  ↳ %s: %s" % (id_title(row, 50), detail))
        cstyle = get("sources_citation_style", [])
        if cstyle:
            out.append(
                "- "
                + _(
                    "Source titles that look like a pasted citation string: "
                    "{number_of}."
                ).format(number_of=len(cstyle))
            )
            for row in cstyle[:3]:
                out.append(
                    "  ↳ %s (%s)"
                    % (
                        id_title(row, 60),
                        ngettext(
                            "{number_of} citation",
                            "{number_of} citations",
                            row["citations"],
                        ).format(number_of=row["citations"]),
                    )
                )
        non_titles = get("sources_non_titles", [])
        if non_titles:
            out.append(
                "- "
                + _(
                    "Source titles that are really a URL, domain or filename: "
                    "{number_of}."
                ).format(number_of=len(non_titles))
            )
            for row in non_titles[:4]:
                out.append("  ↳ %s (%s)" % (id_title(row, 200), row["kind"]))
        placeholders = get("sources_placeholder", [])
        if placeholders:
            cites = sum(r["citations"] for r in placeholders)
            out.append(
                "- "
                + ngettext(
                    "Placeholder sources ('Unknown' / blank): {sources}, holding "
                    "{number_of} citation.",
                    "Placeholder sources ('Unknown' / blank): {sources}, holding "
                    "{number_of} citations.",
                    cites,
                ).format(number_of=cites, sources=len(placeholders))
            )
        unused = get("sources_unused", [])
        if unused:
            out.append(
                "- "
                + _("Sources with no citations at all: {number_of}.").format(
                    number_of=len(unused)
                )
            )

        # Duplicates the strict title match misses
        for key, text, limit in (
            (
                "dupes_loose",
                _(
                    "Duplicate sources hidden by 'U.S.' / punctuation differences "
                    "(safe to merge): {number_of} clusters."
                ),
                5,
            ),
            (
                "dupes_year_variants",
                _(
                    "Same collection, different year range (check before "
                    "merging): {number_of} clusters."
                ),
                4,
            ),
        ):
            groups = get(key, [])
            if groups:
                out.append("- " + text.format(number_of=len(groups)))
                for group in groups[:limit]:
                    out.append("  ↳ " + "; ".join(id_title(r, 45) for r in group[:3]))

        # Repository hygiene
        for key, text in (
            ("repos_unused", _("Repositories not linked to any source: {number_of}.")),
            (
                "repos_address_is_name",
                _("Repositories whose address just repeats the name: {number_of}."),
            ),
            (
                "repos_packed_address",
                _(
                    "Repositories with a long address field (likely several "
                    "places or notes packed in): {number_of}."
                ),
            ),
        ):
            value = get(key)
            if value and hasattr(value, "__len__"):
                out.append("- " + text.format(number_of=len(value)))
        return out

    @staticmethod
    def _format_citation_evidence_audit(stats: dict[str, Any]) -> list[str]:
        """Format actionable source and citation evidence findings."""
        get = stats.get
        out = ["", _("CITATION EVIDENCE AUDIT")]
        source_rows = {
            row["handle"]: row for row in get("source_rows", []) if row.get("handle")
        }
        missing_sources = get("citations_missing_source", [])
        if missing_sources:
            out.append(
                _(
                    "Citations with a missing or blank source reference: "
                    "{number_of}."
                ).format(number_of=len(missing_sources))
            )
            for row in missing_sources[:10]:
                source = row.get("source_handle") or _("(blank source handle)")
                page = row.get("page")
                out.append(
                    "  ↳ %(citation)s → %(source)s%(page)s"
                    % {
                        "citation": row.get("gramps_id") or _("(no citation ID)"),
                        "source": source,
                        "page": " — " + page if page else "",
                    }
                )
        missing = get("citations_no_page_by_source", Counter())
        missing_rows = sorted(missing.items(), key=lambda item: -item[1])
        if missing_rows:
            out.append(
                _("Citations without record-level pinpoint detail, ranked by source:")
            )
            for handle, count in missing_rows[:10]:
                row = source_rows.get(handle, {})
                out.append(
                    "  ↳ %(count)d — %(id)s '%(title)s'"
                    % {
                        "count": count,
                        "id": row.get("gramps_id", _("(missing source)")),
                        "title": row.get("title", "")[:100],
                    }
                )
        tree_sources = sorted(
            get("tree_source_rows", []), key=lambda row: -row.get("citations", 0)
        )
        if tree_sources:
            out.append(
                _(
                    "Collaborative or online tree sources should be reviewed as "
                    "derivative evidence, not automatically treated as primary proof:"
                )
            )
            for row in tree_sources[:5]:
                out.append(
                    "  ↳ %(id)s '%(title)s' — %(count)d citations"
                    % {
                        "id": row.get("gramps_id", ""),
                        "title": row.get("title", "")[:100],
                        "count": row.get("citations", 0),
                    }
                )
        note_urls = get("citation_notes_with_urls_by_source", Counter())
        if note_urls:
            out.append(
                _(
                    "Citations lacking a page field but containing a URL in a "
                    "citation note (review whether the URL belongs in citation detail):"
                )
            )
            for handle, count in sorted(note_urls.items(), key=lambda item: -item[1])[
                :10
            ]:
                row = source_rows.get(handle, {})
                out.append(
                    "  ↳ %(count)d — %(id)s '%(title)s'"
                    % {
                        "count": count,
                        "id": row.get("gramps_id", _("(missing source)")),
                        "title": row.get("title", "")[:100],
                    }
                )
        multi_repos = get("sources_multiple_repositories", [])
        if multi_repos:
            out.append(
                _(
                    "Sources linked to multiple repositories (review whether these "
                    "are alternate access points, distinct database versions, or a "
                    "custodial repository plus an online provider):"
                )
            )
            for row in multi_repos[:10]:
                out.append(
                    "  ↳ %(id)s '%(title)s' — %(repos)s (%(count)d citations)"
                    % {
                        "id": row.get("gramps_id", ""),
                        "title": row.get("title", "")[:80],
                        "repos": "; ".join(row.get("repositories", [])),
                        "count": row.get("citations", 0),
                    }
                )
        if len(out) == 2:
            out.append(_("No citation-evidence placement issues were detected."))
        return out

    @staticmethod
    def _format_event_citation_coverage(stats: dict[str, Any]) -> list[str]:
        """Format citation coverage by event type with uncited examples."""
        coverage = stats.get("event_citation_coverage", {})
        if not coverage:
            return []
        lines = ["", _("EVENT CITATION COVERAGE")]
        rows = sorted(
            coverage.items(),
            key=lambda item: (-item[1].get("uncited", 0), item[0]),
        )
        for event_type, counts in rows:
            total = counts.get("total", 0)
            cited = counts.get("cited", 0)
            uncited = counts.get("uncited", 0)
            if not uncited:
                continue
            lines.append(
                _(
                    "{event_type}: {cited} of {total} events have citations; "
                    "{uncited} need evidence."
                ).format(
                    event_type=event_type,
                    cited=cited,
                    total=total,
                    uncited=uncited,
                )
            )
            for example in stats.get("events_uncited_examples", {}).get(event_type, []):
                label = example.get("gramps_id") or _("(no ID)")
                description = example.get("description")
                lines.append(
                    "  ↳ %s%s" % (label, ": " + description if description else "")
                )
        if len(lines) == 2:
            lines.append(_("All event records have at least one citation."))
        return lines

    @staticmethod
    def _format_person_event_coverage(stats: dict[str, Any]) -> list[str]:
        """Format uncited vital events with the people they affect."""
        coverage = stats.get("person_event_citation_coverage", {})
        if not coverage:
            return []
        lines = ["", _("PERSON VITAL-EVENT CITATION COVERAGE")]
        rows = sorted(
            coverage.items(),
            key=lambda item: (-item[1].get("uncited", 0), item[0]),
        )
        for event_type, counts in rows:
            uncited = counts.get("uncited", 0)
            if not uncited:
                continue
            lines.append(
                _(
                    "{event_type}: {uncited} person-linked events need citations."
                ).format(event_type=event_type, uncited=uncited)
            )
            for example in stats.get("person_events_uncited_examples", {}).get(
                event_type, []
            ):
                person = example.get("person_name") or _("(unnamed person)")
                person_id = example.get("person_id") or _("(no person ID)")
                event_id = example.get("event_id") or _("(no event ID)")
                detail = example.get("description")
                lines.append(
                    "  ↳ %s (%s), %s%s"
                    % (
                        person,
                        person_id,
                        event_id,
                        ": " + detail if detail else "",
                    )
                )
        if len(lines) == 2:
            lines.append(
                _("All person-linked vital events have at least one citation.")
            )
        return lines

    @staticmethod
    def _format_vital_event_review_queue(stats: dict[str, Any]) -> list[str]:
        """Format a prioritized queue of person-linked uncited vital events."""
        examples = stats.get("person_events_uncited_examples", {})
        if not any(
            examples.get(event_type) for event_type in _VITAL_EVENT_PRIORITY_ORDER
        ):
            return []
        lines = ["", _("VITAL-EVENT SOURCING REVIEW QUEUE")]
        lines.append(
            _(
                "Review these uncited events first. This queue does not attach "
                "sources automatically or change genealogical facts."
            )
        )
        for event_type in _VITAL_EVENT_PRIORITY_ORDER:
            rows = examples.get(event_type, [])
            if not rows:
                continue
            total = (
                stats.get("person_event_citation_coverage", {})
                .get(event_type, {})
                .get("uncited", len(rows))
            )
            lines.append(
                _("{event_type}: {number_of} uncited person-linked events.").format(
                    event_type=event_type, number_of=total
                )
            )
            for row in rows:
                person = row.get("person_name") or _("(unnamed person)")
                person_id = row.get("person_id") or _("(no person ID)")
                event_id = row.get("event_id") or _("(no event ID)")
                details = ", ".join(
                    value for value in (row.get("date"), row.get("place")) if value
                )
                detail = row.get("description")
                lines.append(
                    "  ↳ %s"
                    % _(
                        "{priority} PRIORITY — {event_type} (score {score}): "
                        "{person} ({person_id}), {event_id}{details}{description}"
                    ).format(
                        priority=row.get("priority", "LOW"),
                        event_type=event_type,
                        score=row.get("priority_score", 0),
                        person=person,
                        person_id=person_id,
                        event_id=event_id,
                        details=" — " + details if details else "",
                        description=": " + detail if detail else "",
                    )
                )
                citation_count = row.get("citation_count", 0)
                if citation_count:
                    lines.append(
                        "    "
                        + ngettext(
                            "No citation on event; this person's records have "
                            "{number_of} other citation.",
                            "No citation on event; this person's records have "
                            "{number_of} other citations.",
                            citation_count,
                        ).format(number_of=citation_count)
                    )
                else:
                    lines.append(
                        "    "
                        + _(
                            "No citation on event; this person has no citations "
                            "elsewhere in their records."
                        )
                    )
                if row.get("matching_person_source"):
                    lines.append(
                        "    "
                        + _(
                            "Potentially supporting citation already attached "
                            "to person, not this event: {source}."
                        ).format(source=row["matching_person_source"])
                    )
                if row.get("matching_record_source"):
                    lines.append(
                        "    "
                        + _(
                            "Matching source pattern on another personal or "
                            "family event: {source}."
                        ).format(source=row["matching_record_source"])
                    )
                lines.append(
                    "    "
                    + _("Score factors: {factors}.").format(
                        factors="; ".join(row.get("score_factors", []))
                    )
                )
        return lines

    @staticmethod
    def _format_citation_evidence_profile(stats: dict[str, Any]) -> list[str]:
        """Format a concise breakdown of stored citation GPS attributes."""
        profile = stats.get("citation_evidence_profile", Counter())
        total = stats.get("citations", 0)
        if not total:
            return []
        lines = ["", _("CITATION EVIDENCE PROFILE")]
        if profile:
            lines.append(_("Citations classified by stored GPS attributes:"))
            for (
                source_type,
                information_type,
                evidence_type,
            ), count in profile.most_common():
                lines.append(
                    "  ↳ %(count)d — %(source)s / %(information)s / %(evidence)s"
                    % {
                        "count": count,
                        "source": source_type,
                        "information": information_type,
                        "evidence": evidence_type,
                    }
                )
        unclassified = stats.get("citations_unclassified", 0)
        if unclassified:
            lines.append(
                _(
                    "Citations missing one or more GPS attributes: {number_of} of {total}."
                ).format(number_of=unclassified, total=total)
            )
        return lines

    @staticmethod
    def _format_citation_detail_audit(stats: dict[str, Any]) -> list[str]:
        """Format missing record-detail findings by source category."""
        audit = stats.get("citation_detail_audit", {})
        if not audit:
            return []
        labels = {
            "tree": _("FamilySearch Family Tree"),
            "memorial": _("cemetery and memorial sources"),
            "census": _("census sources"),
            "death_certificate": _("death certificate sources"),
            "familysearch": _("FamilySearch record sources"),
            "index": _("index and database sources"),
        }
        lines = ["", _("CITATION DETAIL COMPLETENESS")]
        for category, row in sorted(
            audit.items(), key=lambda item: -item[1].get("missing", 0)
        ):
            missing = row.get("missing", 0)
            if not missing:
                continue
            total = row.get("total", 0)
            label = labels.get(category, category)
            lines.append(
                _(
                    "{missing} of {total} citations from {source_type} lack the "
                    "expected record detail ({recoverable} recoverable from "
                    "existing Citation Notes; {manual} need manual review)."
                ).format(
                    missing=missing,
                    total=total,
                    source_type=label,
                    recoverable=row.get("recoverable", 0),
                    manual=missing - row.get("recoverable", 0),
                )
            )
            for source, count in row.get("sources", Counter()).most_common(3):
                lines.append("  ↳ %d — %s" % (count, source[:100]))
            for example in row.get("examples", [])[:3]:
                citation_id = example.get("gramps_id") or _("(no citation ID)")
                page = example.get("page") or _("(blank Page/detail)")
                lines.append("     %s: %s" % (citation_id, page[:120]))
        if len(lines) == 2:
            lines.append(_("All categorized citations have expected record detail."))
        return lines

    @staticmethod
    def _format_duplicate_marriages(stats: dict[str, Any]) -> list[str]:
        """Format marriage-event groups sharing the same date and place."""
        groups = stats.get("duplicate_marriage_events", [])
        if not groups:
            return []
        lines = ["", _("POSSIBLE DUPLICATE MARRIAGE EVENTS")]
        lines.append(
            _(
                "These marriage events share a date and place; review before "
                "merging or deleting anything."
            )
        )
        for group in groups[:20]:
            date = group.get("date") or _("(no date)")
            place = group.get("place") or _("(no place)")
            lines.append("  ↳ %s — %s" % (date, place))
            for detail in group.get("details", []):
                family_ids = ", ".join(
                    family.get("family_id", "")
                    for family in detail.get("families", [])
                    if family.get("family_id")
                )
                spouses = sorted(
                    {
                        spouse
                        for family in detail.get("families", [])
                        for spouse in family.get("spouses", [])
                        if spouse
                    }
                )
                citation_text = ", ".join(
                    citation.get("source", "")
                    + (" — " + citation.get("page", "") if citation.get("page") else "")
                    for citation in detail.get("citations", [])
                ) or _("none")
                lines.append(
                    "     %s — %s; family %s; citations: %s"
                    % (
                        detail.get("event_id", ""),
                        ", ".join(spouses) or _("spouses unavailable"),
                        family_ids or _("unlinked"),
                        citation_text,
                    )
                )
            if group.get("recommended_event_id"):
                lines.append(
                    "     "
                    + _(
                        "Likely keeper for review: {event_id} (more complete family "
                        "or citation evidence; do not merge automatically)."
                    ).format(event_id=group["recommended_event_id"])
                )
        return lines

    @staticmethod
    def _format_citation_linkage_integrity(stats: dict[str, Any]) -> list[str]:
        """Format citation-reference preservation and orphan diagnostics."""
        total = stats.get("citations", 0)
        if not total:
            return []
        referenced = stats.get("citation_referenced_objects", 0)
        references = stats.get("citation_reference_count", 0)
        orphans = stats.get("citation_orphans", [])
        lines = ["", _("CITATION LINKAGE INTEGRITY")]
        lines.append(
            _(
                "{references} citation references point to {referenced} distinct "
                "referenced Citation records out of {total} total Citation records."
            ).format(
                references=references,
                referenced=referenced,
                total=total,
            )
        )
        if referenced:
            lines.append(
                _(
                    "Average references per referenced Citation record: {average:.2f}."
                ).format(average=references / referenced)
            )
        if orphans:
            lines.append(
                _(
                    "Citation records with no direct Person, Family, Event, Place, "
                    "Source, or Repository backlink: {number_of}."
                ).format(number_of=len(orphans))
            )
            lines.append("  ↳ " + ", ".join(orphans[:20]))
        fanout = stats.get("citation_fanout", Counter())
        if fanout:
            distribution = ", ".join(
                "%dx: %d" % (fanout_count, citation_count)
                for fanout_count, citation_count in sorted(fanout.items())
            )
            lines.append(
                _(
                    "Citation fan-out distribution (references per citation): "
                    "{distribution}."
                ).format(distribution=distribution)
            )
        return lines

    def _format_overall_health(self, stats: dict[str, Any]) -> list[str]:
        """Format the consolidated Citation and Media Health summary section."""
        get = stats.get
        lines: list[str] = []
        lines.append("")
        lines.append("=" * 72)
        lines.append(_("OVERALL CITATION & MEDIA HEALTH SUMMARY"))
        lines.append("=" * 72)

        total_cits = get("citations", 0)
        with_media = get("citations_with_media", 0)
        without_media = total_cits - with_media
        no_page = get("citations_no_page", 0)
        with_page = max(0, total_cits - no_page)

        total_people = get("people", 0)
        unsourced_people = get("people_unsourced", 0)
        sourced_people = max(0, total_people - unsourced_people)

        total_sources = get("sources", 0)
        sources_no_repo = len(get("sources_no_repo", []))
        sources_with_repo = max(0, total_sources - sources_no_repo)
        conflated_sources = len(get("conflated_sources", []))

        total_media = get("media", 0)
        media_found = get("media_found_count", 0)
        media_missing = get("media_missing_count", 0)
        media_abs = get("media_absolute_count", 0)
        media_rel = max(0, total_media - media_abs)
        media_chk = get("media_with_checksum", 0)
        media_no_chk = max(0, total_media - media_chk)
        media_dups = get("media_duplicate_records", 0)
        media_zero = get("media_zero_refs", 0)
        promotable = get("media_in_galleries_promotable", 0)
        unpackable = get("media_on_sources_unpackable", 0)
        suspect = len(get("suspect_citation_media", []))

        def _pct(num: int, denom: int) -> float:
            """Return ``num`` as a percentage of ``denom`` (0 when ``denom`` is 0)."""
            return (num / denom * 100.0) if denom > 0 else 0.0

        # --- Citation Health Highlights ---
        lines.append("")
        lines.append(_("--- Citation Health Highlights ---"))

        # 1. Citations without images
        if total_cits > 0:
            lines.append(
                _(
                    "* Citation Image Coverage: %(with_img)d of %(total)d citations "
                    "(%(pct_with).1f%%) have attached media/scans."
                )
                % {
                    "with_img": with_media,
                    "total": total_cits,
                    "pct_with": _pct(with_media, total_cits),
                }
            )
            lines.append(
                _(
                    "  ↳ Citations without images: %(without_img)d of %(total)d "
                    "(%(pct_without).1f%%)."
                )
                % {
                    "without_img": without_media,
                    "total": total_cits,
                    "pct_without": _pct(without_media, total_cits),
                }
            )
        else:
            lines.append(_("* Citation Image Coverage: No citations in database."))

        # 2. Individual sourcing
        if total_people > 0:
            lines.append(
                _(
                    "* Individual Sourcing: %(sourced)d of %(total)d people "
                    "(%(pct_sourced).1f%%) have at least one citation."
                )
                % {
                    "sourced": sourced_people,
                    "total": total_people,
                    "pct_sourced": _pct(sourced_people, total_people),
                }
            )
            if unsourced_people > 0:
                lines.append(
                    _(
                        "  ↳ Unsourced individuals: %(unsourced)d of %(total)d "
                        "(%(pct_unsourced).1f%%)."
                    )
                    % {
                        "unsourced": unsourced_people,
                        "total": total_people,
                        "pct_unsourced": _pct(unsourced_people, total_people),
                    }
                )
        else:
            lines.append(_("* Individual Sourcing: No individuals in database."))

        # 3. Pinpoint detail
        if total_cits > 0:
            lines.append(
                _(
                    "* Pinpoint Detail Quality: %(with_page)d of %(total)d citations "
                    "(%(pct_page).1f%%) cite specific Volume/Page/Entry."
                )
                % {
                    "with_page": with_page,
                    "total": total_cits,
                    "pct_page": _pct(with_page, total_cits),
                }
            )
            if no_page > 0:
                lines.append(
                    _(
                        "  ↳ Citations lacking pinpoint detail: %(no_page)d of "
                        "%(total)d (%(pct_no_page).1f%%)."
                    )
                    % {
                        "no_page": no_page,
                        "total": total_cits,
                        "pct_no_page": _pct(no_page, total_cits),
                    }
                )

        # 4. Repository links
        if total_sources > 0:
            lines.append(
                _(
                    "* Repository Linkage: %(with_repo)d of %(total)d sources "
                    "(%(pct_repo).1f%%) link to an archive/repository."
                )
                % {
                    "with_repo": sources_with_repo,
                    "total": total_sources,
                    "pct_repo": _pct(sources_with_repo, total_sources),
                }
            )
            if sources_no_repo > 0:
                lines.append(
                    _(
                        "  ↳ Sources missing repository link: %(no_repo)d of "
                        "%(total)d (%(pct_no_repo).1f%%)."
                    )
                    % {
                        "no_repo": sources_no_repo,
                        "total": total_sources,
                        "pct_no_repo": _pct(sources_no_repo, total_sources),
                    }
                )

        # 5. Conflated titles
        if total_sources > 0 and conflated_sources > 0:
            lines.append(
                _(
                    "* Source Title Conflation: %(conflated)d of %(total)d sources "
                    "(%(pct_conflated).1f%%) mix repository, source, or citation text."
                )
                % {
                    "conflated": conflated_sources,
                    "total": total_sources,
                    "pct_conflated": _pct(conflated_sources, total_sources),
                }
            )

        # --- Media Health Highlights (from Media Fix) ---
        lines.append("")
        lines.append(_("--- Media Health Highlights (from Media Fix) ---"))
        if total_media > 0:
            lines.append(
                _(
                    "* File Accessibility: %(found)d of %(total)d files "
                    "(%(pct_found).1f%%) verified on disk."
                )
                % {
                    "found": media_found,
                    "total": total_media,
                    "pct_found": _pct(media_found, total_media),
                }
            )
            if media_missing > 0:
                lines.append(
                    _(
                        "  ↳ Missing media files: %(missing)d of %(total)d "
                        "(%(pct_missing).1f%%)."
                    )
                    % {
                        "missing": media_missing,
                        "total": total_media,
                        "pct_missing": _pct(media_missing, total_media),
                    }
                )

            lines.append(
                _(
                    "* Path Portability: %(relative)d of %(total)d media records "
                    "(%(pct_rel).1f%%) use portable relative paths."
                )
                % {
                    "relative": media_rel,
                    "total": total_media,
                    "pct_rel": _pct(media_rel, total_media),
                }
            )
            if media_abs > 0:
                lines.append(
                    _(
                        "  ↳ Non-portable absolute paths: %(abs)d of %(total)d "
                        "(%(pct_abs).1f%%)."
                    )
                    % {
                        "abs": media_abs,
                        "total": total_media,
                        "pct_abs": _pct(media_abs, total_media),
                    }
                )

            lines.append(
                _(
                    "* File Integrity (Checksums): %(chk)d of %(total)d files "
                    "(%(pct_chk).1f%%) have stored checksums."
                )
                % {
                    "chk": media_chk,
                    "total": total_media,
                    "pct_chk": _pct(media_chk, total_media),
                }
            )
            if media_no_chk > 0:
                lines.append(
                    _(
                        "  ↳ Unverified files lacking checksum: %(no_chk)d of "
                        "%(total)d (%(pct_no_chk).1f%%)."
                    )
                    % {
                        "no_chk": media_no_chk,
                        "total": total_media,
                        "pct_no_chk": _pct(media_no_chk, total_media),
                    }
                )

            if media_dups > 0 or media_zero > 0:
                lines.append(
                    _(
                        "* Reference Redundancy: %(dups)d duplicate records pointing "
                        "to identical files; %(zero)d unreferenced orphaned records."
                    )
                    % {"dups": media_dups, "zero": media_zero}
                )

            if promotable > 0 or unpackable > 0 or suspect > 0:
                lines.append(
                    _(
                        "* Citation Media Alignment: %(promotable)d gallery scans "
                        "promotable to citations; %(unpackable)d source scans "
                        "unpackable; %(suspect)d suspect conflicts."
                    )
                    % {
                        "promotable": promotable,
                        "unpackable": unpackable,
                        "suspect": suspect,
                    }
                )
        else:
            lines.append(_("* Media Status: No media objects in database."))

        # --- Overall Score Calculation ---
        weights_total = 0.0
        points = 0.0

        if total_people > 0:
            weights_total += 25.0
            points += 25.0 * (sourced_people / total_people)
        if total_cits > 0:
            weights_total += 20.0
            points += 20.0 * (with_media / total_cits)
            weights_total += 20.0
            points += 20.0 * (with_page / total_cits)
        if total_sources > 0:
            weights_total += 15.0
            points += 15.0 * (sources_with_repo / total_sources)
        if total_media > 0:
            weights_total += 20.0
            media_score = (
                (media_found / total_media * 0.5)
                + (media_rel / total_media * 0.25)
                + (media_chk / total_media * 0.25)
            )
            points += 20.0 * media_score

        if weights_total > 0:
            health_score = int(round(points / weights_total * 100.0))
        else:
            health_score = 100

        if health_score >= 90:
            rating = _("Excellent")
        elif health_score >= 75:
            rating = _("Good")
        elif health_score >= 50:
            rating = _("Fair (Needs Attention)")
        else:
            rating = _("Poor (Action Recommended)")

        lines.append("")
        lines.append(_("--- Overall Health Score ---"))
        lines.append(
            _("Overall Health Score: %(score)d/100 (%(rating)s)")
            % {"score": health_score, "rating": rating}
        )
        return lines

    def format_analysis(self, stats: dict[str, Any]) -> str:
        """Formats the collected statistics dictionary into a deep, descriptive report body."""
        get = stats.get
        lines = []

        total_cits = get("citations", 0)
        with_media = get("citations_with_media", 0)
        without_media = get("citations_without_media", max(0, total_cits - with_media))
        pct_without_media = (
            (without_media / total_cits * 100.0) if total_cits > 0 else 0.0
        )

        total_media = get("media", 0)
        media_missing = get("media_missing_count", 0)

        # 1. Database Totals Block
        lines.append(
            _(
                "Database totals: {people} people, {sources} sources, "
                "{repositories} repositories, {citations} citations "
                "({with_media} with images, {without_media} without images), "
                "{notes} notes, {media} media."
            ).format(
                people=get("people", 0),
                sources=get("sources", 0),
                repositories=get("repositories", 0),
                citations=total_cits,
                with_media=with_media,
                without_media=without_media,
                notes=get("notes", 0),
                media=total_media,
            )
        )
        lines.append("")

        # 1b. Scan health: Gramps methods that raised exceptions
        lines.extend(self._format_scan_errors(stats))

        # 2. Positive Alignments / Best Practices
        lines.append(_("Where it matches best practice:"))
        lines.append(
            "- "
            + _(
                "Most sources are collection-level with specifics in citations "
                "(Evidence Explained approach)."
            )
        )
        lines.append("")

        # 3. Deficiencies / Diagnostic Room for Improvement
        lines.append(_("Where it falls short:"))

        def of_total(text: str, number: int, total: int) -> str:
            """Return a bulleted line with the number and total filled in."""
            return "- " + text.format(number_of=number, total=total)

        if total_cits > 0 and without_media > 0:
            lines.append(
                "- "
                + _(
                    "Citations without attached images/media: {number_of} of {total} ({percent:.1f}%)."
                ).format(
                    number_of=without_media,
                    total=total_cits,
                    percent=pct_without_media,
                )
            )

        if total_media > 0 and media_missing > 0:
            lines.append(
                "- "
                + _(
                    "Missing media files on disk: {number_of} of {total} ({percent:.1f}%)."
                ).format(
                    number_of=media_missing,
                    total=total_media,
                    percent=(media_missing / total_media * 100.0),
                )
            )

        media_no_chk = get(
            "media_without_checksum",
            max(0, total_media - get("media_with_checksum", 0)),
        )
        if total_media > 0 and media_no_chk > 0:
            lines.append(
                "- "
                + _(
                    "Media files lacking stored checksums: {number_of} of {total} ({percent:.1f}%)."
                ).format(
                    number_of=media_no_chk,
                    total=total_media,
                    percent=(media_no_chk / total_media * 100.0),
                )
            )

        media_dups = get("media_duplicate_records", 0)
        if media_dups > 0:
            lines.append(
                "- "
                + _(
                    "Duplicate media records pointing to identical files: {number_of} duplicate references."
                ).format(
                    number_of=media_dups,
                )
            )

        media_zero = get("media_zero_refs", 0)
        if media_zero > 0:
            lines.append(
                "- "
                + _(
                    "Orphaned media records unreferenced in database: {number_of}."
                ).format(
                    number_of=media_zero,
                )
            )

        lines.append(
            of_total(
                _("Sources without a repository link: {number_of} of {total}."),
                len(get("sources_no_repo", [])),
                get("sources", 0),
            )
        )

        conflated = get("conflated_sources", [])
        lines.append(
            "- "
            + ngettext(
                "Conflated fields: {number_of} source mixes repository, source "
                "and citation text.",
                "Conflated fields: {number_of} sources mix repository, source "
                "and citation text.",
                len(conflated),
            ).format(number_of=len(conflated))
        )
        for row in conflated[:10]:
            lines.append(
                "  * %s: '%s'\n    ↳ %s"
                % (
                    row.get("gramps_id"),
                    row.get("title"),
                    _("Found elements: {elements}").format(
                        elements=", ".join(row.get("elements_detected", []))
                    ),
                )
            )

        lines.append(
            of_total(
                _(
                    "Citations with no pinpoint Volume/Page detail: {number_of} "
                    "of {total}."
                ),
                get("citations_no_page", 0),
                get("citations", 0),
            )
        )

        if get("tree_citations"):
            lines.append(
                "- "
                + _(
                    "Collaborative tree citations found: {number_of} (rated "
                    "High/Very High confidence: {high})."
                ).format(
                    number_of=get("tree_citations", 0), high=get("tree_conf_high", 0)
                )
            )

        lines.append(
            of_total(
                _(
                    "Individuals with zero attached source citations: {number_of} "
                    "of {total}."
                ),
                get("people_unsourced", 0),
                get("people", 0),
            )
        )

        dupes = get("near_duplicates", [])
        lines.append(
            "- "
            + _("Near-duplicate source title clusters found: {number_of}.").format(
                number_of=len(dupes)
            )
        )
        for group in dupes[:7]:
            joined = "; ".join(
                "%s '%s'" % (r.get("gramps_id"), r.get("title")) for r in group[:4]
            )
            lines.append("  ↳ " + _("Cluster: {titles}").format(titles=joined))

        # Extra placement & hygiene findings ----------------------------
        lines.extend(self._format_placement(stats))
        lines.extend(self._format_citation_evidence_audit(stats))
        lines.extend(self._format_event_citation_coverage(stats))
        lines.extend(self._format_person_event_coverage(stats))
        lines.extend(self._format_vital_event_review_queue(stats))
        lines.extend(self._format_citation_evidence_profile(stats))
        lines.extend(self._format_citation_detail_audit(stats))
        lines.extend(self._format_duplicate_marriages(stats))
        lines.extend(self._format_citation_linkage_integrity(stats))

        debris = get("notes_debris", [])
        lines.append(
            "- "
            + ngettext(
                "Import debris and migration logs inside notes: {number_of} note.",
                "Import debris and migration logs inside notes: {number_of} notes.",
                len(debris),
            ).format(number_of=len(debris))
        )
        for row in debris[:5]:
            lines.append(
                "  ↳ "
                + _("Note {gramps_id}: {preview}").format(
                    gramps_id=row.get("gramps_id"), preview=row.get("preview")
                )
            )

        repeated_citations = get("citations_repeated", [])
        lines.append(
            "- "
            + ngettext(
                "Citations listed more than once on the same record: "
                "{number_of} citation.",
                "Citations listed more than once on the same record: "
                "{number_of} citations.",
                len(repeated_citations),
            ).format(number_of=len(repeated_citations))
        )
        for row in repeated_citations[:5]:
            lines.append(
                "  ↳ "
                + _("Citation {gramps_id}: {extra} extra on {records}").format(
                    gramps_id=row.get("gramps_id"),
                    extra=row.get("extra"),
                    records=row.get("records"),
                )
            )

        repeated_notes = get("notes_repeated", [])
        lines.append(
            "- "
            + ngettext(
                "Notes listed more than once on the same record: {number_of} note.",
                "Notes listed more than once on the same record: {number_of} notes.",
                len(repeated_notes),
            ).format(number_of=len(repeated_notes))
        )
        for row in repeated_notes[:5]:
            lines.append(
                "  ↳ "
                + _("Note {gramps_id}: {extra} extra on {records}").format(
                    gramps_id=row.get("gramps_id"),
                    extra=row.get("extra"),
                    records=row.get("records"),
                )
            )

        long_notes = get("notes_long", [])
        if long_notes:
            lines.append("- " + _("Long life-sketch narrative notes:"))
            for row in long_notes[:3]:
                lines.append(
                    "  ↳ "
                    + _("Note {gramps_id} ({length} characters): {preview}...").format(
                        gramps_id=row.get("gramps_id"),
                        length=row.get("length"),
                        preview=row.get("preview"),
                    )
                )

        lines.append(
            "- "
            + _(
                "Media objects with absolute file paths: {number_of} (citations "
                "with attached media: {with_media} of {total})."
            ).format(
                number_of=get("media_absolute_count", 0),
                with_media=get("citations_with_media", 0),
                total=get("citations", 0),
            )
        )

        promotable_count = get("media_in_galleries_promotable", 0)
        if promotable_count:
            lines.append(
                "  ↳ "
                + ngettext(
                    "Document scans in Person/Event galleries matching "
                    "citations: {number_of} item.",
                    "Document scans in Person/Event galleries matching "
                    "citations: {number_of} items.",
                    promotable_count,
                ).format(number_of=promotable_count)
            )

        unpackable_count = get("media_on_sources_unpackable", 0)
        if unpackable_count:
            lines.append(
                "  ↳ "
                + ngettext(
                    "Media on top-level sources that belongs on specific "
                    "citations: {number_of} item.",
                    "Media on top-level sources that belongs on specific "
                    "citations: {number_of} items.",
                    unpackable_count,
                ).format(number_of=unpackable_count)
            )

        suspect = get("suspect_citation_media", [])
        if suspect:
            lines.append(
                "- "
                + ngettext(
                    "Suspect media attachments on citations: {number_of} conflict.",
                    "Suspect media attachments on citations: {number_of} conflicts.",
                    len(suspect),
                ).format(number_of=len(suspect))
            )
            for item in suspect[:5]:
                lines.append(
                    "  ⚠ "
                    + _(
                        "Citation '{citation}' <-> Media '{media}': {conflicts}"
                    ).format(
                        citation=item.get("cit_display"),
                        media=item.get("media_name"),
                        conflicts="; ".join(item.get("conflicts", [])),
                    )
                )

        dup_media = get("media_dup_basenames", {})
        if dup_media:
            lines.append(
                "- " + _("File names imported several times as different records:")
            )
            for base, count in list(dup_media.items())[:5]:
                lines.append(
                    "  * "
                    + _("{file_name} (imported {number_of} times)").format(
                        file_name=base, number_of=count
                    )
                )

        if get("custom_events_total"):
            lines.append(
                "- "
                + _("Custom (non-standard) event types in use: {number_of}.").format(
                    number_of=get("custom_events_total", 0)
                )
            )

        lines.append("")

        # 4. Suggested order: the wizard's steps, then any extra hand work.
        steps = [
            _("Run 'Unpack Conflated Source' to separate repository text from titles."),
            _("Run 'Repository Consolidate' to merge duplicate repositories."),
            _("Run 'Fix Repositories' to link every source to a repository."),
            _("Run 'Fix Sources' to merge duplicate census and collection sources."),
            _(
                "Run 'Unpack Conflated Citation' to separate access dates, URLs "
                "and Volume/Page text."
            ),
            _(
                "Run 'Citation Attributes' to add GPS quality attributes and "
                "lower the confidence of online tree citations."
            ),
            _(
                "Run 'Link Citation Media' to link document scans that pass "
                "Media Fix to citations."
            ),
            _("Run 'Fix Notes' to remove leftover import logs from notes."),
        ]
        if (
            get("sources_bad_fields")
            or get("sources_citation_style")
            or get("page_fragments")
            or get("page_access_dates_no_date")
        ):
            steps.append(
                _(
                    "Clean source titles (markup, quotes) and move access dates "
                    "and entry detail out of the source and into the citation."
                )
            )
        if get("page_source_like") or get("sources_non_titles"):
            steps.append(
                _(
                    "Review the flagged pages and URL/filename titles by hand; "
                    "there are usually only a handful."
                )
            )
        if get("sources_placeholder"):
            steps.append(_("Merge or delete the placeholder 'Unknown' sources."))
        lines.append(_("Suggested order of fixes:"))
        lines += ["%d. %s" % (number, step) for number, step in enumerate(steps, 1)]

        # 5. Overall Health Summary
        lines.extend(self._format_overall_health(stats))

        return "\n".join(lines)


def collect_db_stats(db: DbReadBase) -> dict[str, Any]:
    """Module-level convenience wrapper used by the fix dialogs."""
    return GWizardCitationReport().collect_db_stats(db)
