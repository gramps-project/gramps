#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps developers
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Provider-neutral, local hint screening; never an import or identity decision."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections import Counter
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from hashlib import sha256
from heapq import nlargest
import json
import logging
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from threading import Event
import unicodedata
from typing import Any
from uuid import uuid4

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale, USER_DATA
from gramps.gen.db import DbReadBase
from gramps.gen.datehandler import displayer as date_display
from gramps.gen.lib import Date, Event as LifeEvent, EventRef, EventType, Person
from gramps.gen.types import PersonHandle

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
METHOD = "native-documentary-screening-2"
MODES = ("off", "basic", "standard", "strong_first")
REVIEW_ACTIONS = {"applied", "failed", "rejected", "reopened", "deferred", "ignored"}
LABELS = {
    "unscreened": _("Unscreened"),
    "recommended": _("Recommended for review"),
    "possible": _("Possible match"),
    "unrelated": _("Likely unrelated"),
    "unknown": _("Cannot assess yet"),
}
CLAIM_LABELS = {
    "birth:date": _("Birth date"),
    "birth:place": _("Birth place"),
    "death:date": _("Death date"),
    "death:place": _("Death place"),
    "occupation": _("Occupation"),
}
GEDCOM_PROVIDERS = ("GEDCOM", "Genealogy Online GEDCOM")
FAMILY_LABELS = {
    "parent": _("Parents"),
    "partner": _("Partners"),
    "child": _("Children"),
}


def family_role(role: str) -> str:
    """Group family links without treating a GEDCOM role as a gender assertion."""
    if role in ("mother", "father"):
        return "parent"
    return "partner" if role == "spouse" else role


def normal(value: str) -> str:
    """Compare spacing/case without altering original names or place wording."""
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


# -------------------------------------------------------------------------
# HintSettings
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class HintSettings:
    """Assessment controls are independent of presentation and feedback."""

    mode: str = "basic"
    date_tolerance: int = 2
    dates: bool = True
    places: bool = True
    relatives: bool = True
    occupations: bool = True
    show_uncertain: bool = True
    hide_unrelated: bool = False

    @classmethod
    def current(cls) -> "HintSettings":
        """Read persistent native settings without contacting any integration."""
        values = {
            field.name: config.get("hints." + field.name) for field in fields(cls)
        }
        if values["mode"] not in MODES:
            values["mode"] = "off"
        values["date_tolerance"] = min(20, max(0, values["date_tolerance"]))
        return cls(**values)

    def assessment_options(self) -> dict[str, Any]:
        """Exclude display preferences from the assessment dependency version."""
        values = asdict(self)
        del values["show_uncertain"], values["hide_unrelated"]
        if values["mode"] == "strong_first":
            values["mode"] = "standard"
        return values

    @property
    def compare_relatives(self) -> bool:
        """Use the same screening preference for file filters and result assessment."""
        return self.relatives and self.mode in ("standard", "strong_first")


# -------------------------------------------------------------------------
# HintFact, HintSource, HintRecord
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class HintFact:
    """One exact claim, optionally normalised to an explicitly bounded year range."""

    claim: str
    value: str
    years: tuple[int, int] | None = None
    evidence_ids: tuple[str, ...] = ()
    identifier: str = ""


@dataclass(frozen=True)
class HintSource:
    """A source locator and inspection limits; quantity is not corroboration."""

    identifier: str
    locator: str
    lineage: str = ""
    inspection: str = "NOT_ACCESSED"
    form: str = ""
    limitations: str = ""
    creator: str = ""
    informant: str = ""
    recorded_at: str = ""


@dataclass(frozen=True)
class HintRecord:
    """Immutable input shared by native integrations and cooperating add-ons."""

    provider: str
    identifier: str
    version: str = ""
    names: tuple[str, ...] = ()
    facts: tuple[HintFact, ...] = ()
    relatives: tuple[tuple[str, str], ...] = ()
    sources: tuple[HintSource, ...] = ()
    alternatives: tuple[str, ...] = ()
    connection: str = ""

    def family_names(self, role: str) -> tuple[str, ...]:
        """Compare household roles without inferring sex, marriage or biological ties."""
        return tuple(
            name for key, name in self.relatives if family_role(key) == role and name
        )


def fingerprint(value: Any) -> str:
    """Version a bounded review input, never a whole tree or master file."""
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def year_interval(date: Date | None) -> tuple[int, int] | None:
    """Respect qualified years; leave non-Gregorian and free text unresolved."""
    if (
        date is None
        or date.get_calendar() != Date.CAL_GREGORIAN
        or not date.get_year_valid()
        or date.get_quality() != Date.QUAL_NONE
    ):
        return None
    year = date.get_year()
    modifier = date.get_modifier()
    if modifier == Date.MOD_BEFORE:
        boundary = (
            year
            if date.get_month() and (date.get_month(), date.get_day()) != (1, 1)
            else year - 1
        )
        return (-9999, boundary)
    if modifier == Date.MOD_AFTER:
        boundary = (
            year
            if date.get_month() and (date.get_month(), date.get_day()) != (12, 31)
            else year + 1
        )
        return (boundary, 9999)
    if modifier in (Date.MOD_RANGE, Date.MOD_SPAN):
        end = date.get_stop_year()
        return (min(year, end), max(year, end)) if end else None
    if modifier != Date.MOD_NONE:
        # About/estimated dates have no justified fixed-width interval.
        return None
    return year, year


def record_names(person: Person) -> tuple[str, ...]:
    """Collect the same primary and alternate names for charts and reviews."""
    return tuple(
        sorted(
            {
                display
                for name in [person.get_primary_name(), *person.get_alternate_names()]
                if (display := name.get_regular_name())
            }
        )
    )


def primary_events(
    database: DbReadBase, person: Person
) -> Iterator[tuple[str, EventRef, LifeEvent]]:
    """Use the same personal event roles for branch badges and record reviews."""
    for reference in person.get_event_ref_list():
        if not reference.ref or not reference.get_role().is_primary():
            continue
        event = database.get_event_from_handle(reference.ref)
        if event is None:
            continue
        kind = {
            EventType.BIRTH: "birth",
            EventType.DEATH: "death",
            EventType.OCCUPATION: "occupation",
        }.get(int(event.type))
        if kind:
            yield kind, reference, event


def vital_dates(database: DbReadBase, person: Person) -> tuple[HintFact, ...]:
    """Read only primary birth and death claims, without resolving places or kin."""
    return tuple(
        HintFact(kind + ":date", "", year_interval(event.get_date_object()))
        for kind, _reference, event in primary_events(database, person)
        if kind in {"birth", "death"}
    )


def local_record(
    database: DbReadBase, person: Person, *, public_relatives: bool = False
) -> HintRecord:
    """Read only the person, directly linked relatives and event assertions."""
    names = record_names(person)
    facts: list[HintFact] = []
    for kind, reference, event in primary_events(database, person):
        evidence = tuple(
            sorted(set(event.get_citation_list() + reference.get_citation_list()))
        )
        if kind == "occupation":
            facts.append(
                HintFact(
                    "occupation",
                    event.get_description(),
                    evidence_ids=evidence,
                    identifier=event.handle,
                )
            )
            continue
        date = event.get_date_object()
        facts.append(
            HintFact(
                kind + ":date",
                date_display.display(date),
                year_interval(date),
                evidence,
                event.handle,
            )
        )
        place_handle = event.get_place_handle()
        place = database.get_place_from_handle(place_handle) if place_handle else None
        facts.append(
            HintFact(
                kind + ":place",
                place.get_name().get_value() if place else "",
                evidence_ids=evidence,
                identifier=event.handle,
            )
        )
    return HintRecord(
        "Gramps",
        person.handle,
        fingerprint(person.serialize()),
        names,
        tuple(sorted(facts, key=repr)),
        record_relatives(database, person, public_only=public_relatives),
    )


def record_relatives(
    database: DbReadBase, person: Person, *, public_only: bool
) -> tuple[tuple[str, str], ...]:
    """Read direct relative names only, respecting the scope of the comparison."""
    relatives: list[tuple[str, str]] = []
    relative_names: dict[PersonHandle, str | None] = {}

    def add_relative(role: str, handle: PersonHandle | None) -> None:
        """Read each relative once per snapshot, preserving all recorded roles."""
        if not handle or handle == person.handle:
            return
        if handle not in relative_names:
            relative = database.get_person_from_handle(handle)
            name = relative.get_primary_name() if relative else None
            if (
                relative
                and name
                and public_only
                and (relative.get_privacy() or name.get_privacy())
            ):
                name = None
            relative_names[handle] = name.get_regular_name() if name else None
        display_name = relative_names[handle]
        if display_name is not None:
            relatives.append((role, display_name))

    for handle in person.get_parent_family_handle_list():
        family = database.get_family_from_handle(handle)
        if not family:
            continue
        if public_only:
            links = [
                ref for ref in family.get_child_ref_list() if ref.ref == person.handle
            ]
            if family.get_privacy() or len(links) != 1 or links[0].get_privacy():
                continue
        add_relative("father", family.get_father_handle())
        add_relative("mother", family.get_mother_handle())
    for handle in person.get_family_handle_list():
        family = database.get_family_from_handle(handle)
        if not family or (public_only and family.get_privacy()):
            continue
        parents = (family.get_father_handle(), family.get_mother_handle())
        if public_only and person.handle not in parents:
            continue
        for relative_handle in parents:
            if relative_handle and relative_handle != person.handle:
                add_relative("spouse", relative_handle)
        children = family.get_child_ref_list()
        counts = Counter(child.ref for child in children) if public_only else None
        for child_ref in children:
            if counts is None or (
                counts[child_ref.ref] == 1 and not child_ref.get_privacy()
            ):
                add_relative("child", child_ref.ref)
    return tuple(sorted(relatives))


def assess_hint(
    local: HintRecord | None, incoming: HintRecord, settings: HintSettings
) -> dict[str, Any]:
    """Explain documentary similarities and conflicts without proving identity."""
    for record in (local, incoming):
        if record:
            for fact in record.facts:
                if fact.years is not None and (
                    len(fact.years) != 2
                    or not all(isinstance(year, int) for year in fact.years)
                    or fact.years[0] > fact.years[1]
                ):
                    raise ValueError("Invalid hint year interval")
    result: dict[str, Any] = {
        "method": METHOD,
        "version": fingerprint(
            [
                asdict(local) if local else None,
                asdict(incoming),
                settings.assessment_options(),
                METHOD,
            ]
        ),
        "provider": incoming.provider,
        "identifier": incoming.identifier,
        "context_versions": {
            "local": local.version if local else "",
            "incoming": incoming.version,
        },
        "basis": {
            "local": asdict(local) if local else None,
            "incoming": asdict(incoming),
            "settings": settings.assessment_options(),
        },
        "claim_evidence": {},
        "claim_assessments": [],
        "outcome": "unknown",
        "matches": [],
        "conflicts": [],
        "unknown": [],
        "claims": {},
        "sources": [asdict(source) for source in incoming.sources],
        "alternatives": list(incoming.alternatives),
        "connection": incoming.connection
        or _("Family connection has not been assessed."),
        "limitations": [
            _(
                "Tree values and incoming records are assertions; either can contain errors."
            ),
            _("Identity, event accuracy and family connection are separate questions."),
            _(
                "This local check cannot establish authenticity or resolve historical jurisdictions."
            ),
        ],
        "next_fact": _(
            "Inspect a source that identifies a relative, date and place together."
        ),
    }
    if settings.mode == "off":
        result["outcome"] = "unscreened"
        result["limitations"].append(
            _("Screening is off; privacy and access controls still apply.")
        )
        return result
    if local is None:
        result["unknown"].append(_("No local person is available for comparison."))
        return result
    matches, conflicts, unknown = (
        result["matches"],
        result["conflicts"],
        result["unknown"],
    )
    claims = result["claims"]
    left = {normal(name) for name in local.names if normal(name)}
    right = {normal(name) for name in incoming.names if normal(name)}
    if left & right:
        matches.append(_("A recorded name or attested alias agrees."))
        claims["name"] = "agrees"
    elif left and right:
        claims["name"] = "unresolved"
        result["limitations"].append(
            _("Different names may reflect marriage, spelling or a namesake.")
        )
    else:
        unknown.append(_("Identifying name"))
    support_domains: set[str] = set()
    conflict_domains: set[str] = set()
    local_facts: dict[str, list[HintFact]] = {}
    for fact in local.facts:
        local_facts.setdefault(fact.claim, []).append(fact)
    for fact in incoming.facts:
        evidence = result["claim_evidence"].setdefault(fact.claim, [])
        evidence.extend(
            identifier for identifier in fact.evidence_ids if identifier not in evidence
        )
        caption = CLAIM_LABELS.get(fact.claim, fact.claim)
        domain = fact.claim.rsplit(":", 1)[-1]
        enabled = (
            (domain == "date" and settings.dates)
            or (domain == "place" and settings.places)
            or (
                domain == "occupation"
                and settings.occupations
                and settings.mode != "basic"
            )
        )
        if not enabled:
            continue
        assertion = {
            "claim": fact.claim,
            "identifier": fact.identifier,
            "value": fact.value,
            "evidence_ids": list(fact.evidence_ids),
            "state": "unknown",
            "local": [
                asdict(candidate) for candidate in local_facts.get(fact.claim, [])
            ],
        }
        result["claim_assessments"].append(assertion)
        candidates = local_facts.get(fact.claim, [])
        candidates = [
            candidate for candidate in candidates if candidate.value and fact.value
        ]
        if not candidates:
            unknown.append(caption)
            continue
        if domain == "date":
            candidates = [candidate for candidate in candidates if candidate.years]
            if not fact.years or not candidates:
                unknown.append(caption)
                continue
            agrees = any(
                max(candidate.years[0], fact.years[0])
                <= min(candidate.years[1], fact.years[1]) + settings.date_tolerance
                for candidate in candidates
                if candidate.years
            )
        else:
            agrees = any(
                normal(candidate.value) == normal(fact.value)
                for candidate in candidates
            )
        assertion["state"] = "agrees" if agrees else "conflicts"
        if agrees:
            if domain != "date" or (
                fact.years
                and fact.years[0] == fact.years[1]
                and all(
                    candidate.years and candidate.years[0] == candidate.years[1]
                    for candidate in candidates
                )
            ):
                support_domains.add(domain)
            if domain == "date":
                exact_text = any(
                    normal(candidate.value) == normal(fact.value)
                    for candidate in candidates
                )
                assertion["state"] = (
                    "agrees" if exact_text else "year-compatible; exact date unresolved"
                )
                matches.append(
                    _(
                        "%(claim)s: years fall within the selected tolerance; check the exact date."
                    )
                    % {"claim": caption}
                )
            else:
                matches.append(
                    _("%(claim)s agrees with a recorded assertion.")
                    % {"claim": caption}
                )
        else:
            conflict_domains.add(domain)
            conflicts.append(
                _("%(claim)s differs; inspect the underlying evidence.")
                % {"claim": caption}
            )
    for assertion in result["claim_assessments"]:
        claim, state = assertion["claim"], assertion["state"]
        previous = claims.get(claim)
        claims[claim] = state if previous in (None, state) else "mixed"
    for claim, candidates in local_facts.items():
        assessed = [
            item for item in result["claim_assessments"] if item["claim"] == claim
        ]
        if (
            assessed
            and len({normal(item.value) for item in candidates if item.value}) > 1
        ):
            conflicts.append(
                _(
                    "Multiple local assertions for %s need review; no single value was assumed correct."
                )
                % CLAIM_LABELS.get(claim, claim)
            )
    if settings.compare_relatives:
        partial_family = incoming.provider in GEDCOM_PROVIDERS
        if partial_family and incoming.relatives:
            for role, caption in FAMILY_LABELS.items():
                recorded = {normal(name) for name in local.family_names(role)}
                supplied = {normal(name) for name in incoming.family_names(role)}
                if (recorded & supplied) - {""}:
                    support_domains.add("relative")
                    claims["relative:" + role] = "agrees"
                    matches.append(
                        _("%s: at least one recorded name agrees.") % caption
                    )
            result["limitations"].append(
                _("Family links are incomplete. An absent name is not a conflict.")
            )
        for role, name in (() if partial_family else incoming.relatives):
            relatives = {
                normal(value) for key, value in local.relatives if key == role and value
            }
            if not name or not relatives:
                unknown.append(_("Relative: %s") % role)
                continue
            if normal(name) in relatives:
                support_domains.add("relative")
                matches.append(_("A recorded %(role)s name agrees.") % {"role": role})
            else:
                conflict_domains.add("relative")
                conflicts.append(
                    _(
                        "The recorded %(role)s names differ; roles and identity need review."
                    )
                    % {"role": role}
                )
        streams = [source.lineage for source in incoming.sources if source.lineage]
        if len(streams) != len(set(streams)):
            result["limitations"].append(
                _(
                    "Some sources repeat one information stream; they are not independent corroboration."
                )
            )
    if not incoming.sources:
        result["limitations"].append(_("No inspectable source metadata was supplied."))
    for source in incoming.sources:
        if source.limitations:
            result["limitations"].append(source.limitations)
        if settings.mode != "basic" and not all(
            (source.creator, source.informant, source.recorded_at)
        ):
            result["limitations"].append(
                _(
                    "Source creator, informant or recording time is unknown; reliability needs inspection."
                )
            )
    result["limitations"].append(
        _(
            "A source's form alone does not establish its accuracy. No automatic namesake search was performed."
        )
    )
    if any(not source.lineage for source in incoming.sources):
        result["limitations"].append(_("Source independence is unknown."))
    if incoming.alternatives:
        result["limitations"].append(_("Competing identities remain to be resolved."))
    if {"date", "place", "relative"} <= conflict_domains and not support_domains:
        result["outcome"] = "unrelated"
        result["next_fact"] = _(
            "Check the conflicting relatives against dated original records before excluding this lead."
        )
    elif (
        len(support_domains) >= 2
        and not conflicts
        and not incoming.alternatives
        and left & right
    ):
        result["outcome"] = "recommended"
    elif matches or conflicts or (left and right):
        result["outcome"] = "possible"
    if conflicts:
        result["limitations"].append(
            _("A conflicting event does not by itself establish a different person.")
        )
    return result


def visible_hint(
    result: dict[str, Any],
    settings: HintSettings,
    *,
    dismissed: bool = False,
    include_hidden: bool = False,
) -> bool:
    """Filter presentation only; retain every result and explicit dismissal."""
    if include_hidden:
        return True
    if result.get("screening_error") or result.get("history_error"):
        return True
    if dismissed:
        return False
    if settings.mode == "off":
        return True
    outcome = result["outcome"]
    if outcome == "unrelated" and settings.hide_unrelated:
        return False
    return outcome not in {"unknown", "possible"} or settings.show_uncertain


def order_hints(
    results: list[dict[str, Any]], settings: HintSettings
) -> list[dict[str, Any]]:
    """Strong-first changes ordering only; it does not invent a stricter score."""
    if settings.mode != "strong_first":
        return list(results)
    ranks = {
        "recommended": 0,
        "possible": 1,
        "unknown": 2,
        "unscreened": 2,
        "unrelated": 3,
    }
    return sorted(results, key=lambda result: ranks.get(result["outcome"], 2))


# -------------------------------------------------------------------------
# HintHistory
# -------------------------------------------------------------------------
class HintHistory:
    """Keep a local review journal in the profile, outside family-tree data."""

    def __init__(self, scope: str, directory: Path | None = None) -> None:
        """Partition the journal by tree/account; never store credentials."""
        self.scope = scope
        self.directory = (
            directory or Path(USER_DATA) / "hint-screening"
        ) / fingerprint(scope)
        if os.name == "nt":
            path = os.path.abspath(self.directory)
            if not path.startswith("\\\\?\\"):
                path = (
                    "\\\\?\\UNC\\" + path[2:]
                    if path.startswith("\\\\")
                    else "\\\\?\\" + path
                )
            self.directory = Path(path)

    def key(self, provider: str, identifier: str, person: str) -> str:
        """Separate identical provider IDs across local people, trees and accounts."""
        return fingerprint([self.scope, provider, identifier, person])

    @staticmethod
    def _present(path: Path, *, folder: bool = False) -> bool:
        """Distinguish a new journal from inaccessible or redirected state."""
        try:
            info = path.lstat()
        except FileNotFoundError:
            return False
        expected = stat.S_ISDIR if folder else stat.S_ISREG
        if not expected(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("Unexpected review history location")
        return True

    def _folder(self, key: str) -> Path:
        """Check the account and receipt directories before reading or writing."""
        directory = self.directory / fingerprint(key)
        self._present(self.directory, folder=True)
        self._present(directory, folder=True)
        return directory

    @staticmethod
    def _fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        """Reject ambiguous policy, decision and assessment values."""
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate review field")
        return result

    @classmethod
    def _read(cls, path: Path) -> dict[str, Any]:
        """Read one existing journal document, propagating all storage errors."""
        if not cls._present(path):
            raise FileNotFoundError(path)
        try:
            value = json.loads(
                path.read_text(encoding="utf-8"), object_pairs_hook=cls._fields
            )
        except RecursionError:
            raise ValueError("Invalid nested review history") from None
        if not isinstance(value, dict):
            raise ValueError("Invalid review history")
        return value

    def _flag(self, key: str, filename: str, field: str, default: bool) -> bool:
        """Use the compatibility default only when the setting is absent."""
        path = self._folder(key) / filename
        if not self._present(path):
            return default
        value = self._read(path).get(field)
        if not isinstance(value, bool):
            raise ValueError("Invalid review preference")
        return value

    def _documents(self, key: str, prefix: str) -> Iterator[dict[str, Any]]:
        """Enumerate without glob's suppression of directory access errors."""
        directory = self._folder(key)
        if self._present(directory, folder=True):
            for path in sorted(directory.iterdir()):
                if path.match(prefix + "-*.json"):
                    yield self._read(path)

    def offer(self, provider: str, identifier: str, person: str) -> str:
        """Remember an explicitly retrieved lead without copying provider content."""
        key = self.key(provider, identifier, person)
        path = self._folder(key) / "item.json"
        if not self._present(path):
            self._save(
                key,
                "item.json",
                {
                    "key": key,
                    "provider": provider,
                    "identifier": identifier,
                    "person": person,
                    "recorded_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        return key

    def enabled(self) -> bool:
        """Keep the review queue off until enabled for this tree and account."""
        return self._flag("queue-settings", "settings.json", "enabled", False)

    def set_enabled(self, enabled: bool) -> None:
        """Pause presentation without deleting history or contacting a provider."""
        self._save("queue-settings", "settings.json", {"enabled": bool(enabled)})

    def connected(self) -> bool:
        """Preserve existing connections until deliberately disconnected."""
        return self._flag("tree-connection", "settings.json", "connected", True)

    def set_connected(self, connected: bool) -> None:
        """Keep the account/tree request policy separate from record mappings."""
        self._save("tree-connection", "settings.json", {"connected": bool(connected)})

    def record_action(
        self,
        provider: str,
        identifier: str,
        person: str,
        action: str,
        items: list[dict[str, str]] | None = None,
    ) -> None:
        """Append an itemised local receipt; never imply a remote or undo result."""
        if action not in REVIEW_ACTIONS:
            raise ValueError("Invalid review action")
        key = self.offer(provider, identifier, person)
        self._save(
            key,
            "action-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
            + "-"
            + uuid4().hex
            + ".json",
            {
                "action": action,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "items": deepcopy(items or []),
                "destination": "local-tree",
            },
        )

    def actions(self, key: str) -> list[dict[str, Any]]:
        """Read append-only receipts without treating them as current tree state."""
        values = []
        for value in self._documents(key, "action"):
            if (
                value.get("action") not in REVIEW_ACTIONS
                or not isinstance(value.get("recorded_at"), str)
                or not isinstance(value.get("items"), list)
                or any(
                    not isinstance(item, dict)
                    or any(not isinstance(part, str) for part in item.values())
                    for item in value.get("items", [])
                )
            ):
                raise ValueError("Invalid local review receipt")
            values.append(value)
        return values

    def _references(
        self, people: set[str] | None, cancelled: Event | None
    ) -> Iterator[dict[str, Any]]:
        """Validate each scoped reference before it can affect queue ordering."""
        if not self._present(self.directory, folder=True):
            return
        with os.scandir(self.directory) as records:
            for record in records:
                if cancelled is not None and cancelled.is_set():
                    return
                if not record.is_dir(follow_symlinks=False) and not record.is_symlink():
                    continue
                directory = Path(record.path)
                if not self._present(directory, folder=True):
                    raise FileNotFoundError(directory)
                path = directory / "item.json"
                if not self._present(path):
                    continue
                value = self._read(path)
                if (
                    any(
                        not isinstance(value.get(field), str)
                        for field in (
                            "key",
                            "provider",
                            "identifier",
                            "person",
                            "recorded_at",
                        )
                    )
                    or value["key"]
                    != self.key(value["provider"], value["identifier"], value["person"])
                    or directory.name != fingerprint(value["key"])
                ):
                    raise ValueError("Invalid review queue reference")
                if people is None or value["person"] in people:
                    yield value

    def entries(
        self,
        limit: int = 50,
        *,
        people: set[str] | None = None,
        cancelled: Event | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Keep only the newest requested entries and one overflow marker."""
        if type(limit) is not int or limit < 0:
            raise ValueError("Invalid review queue limit")
        values = nlargest(
            limit + 1,
            self._references(people, cancelled),
            key=lambda item: item["recorded_at"],
        )
        truncated = len(values) > limit
        result = []
        for value in values[:limit]:
            if cancelled is not None and cancelled.is_set():
                return [], False
            value.update(self.get(value["key"]))
            value["actions"] = self.actions(value["key"])
            result.append(value)
        return result, truncated

    def get(self, key: str) -> dict[str, Any]:
        """Return a detached history so callers cannot rewrite prior decisions."""
        versions = list(self._documents(key, "assessment"))
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("version"), str)
            or item.get("outcome") not in LABELS
            or not all(
                isinstance(item.get(field), list) for field in ("matches", "conflicts")
            )
            for item in versions
        ):
            raise ValueError("Invalid hint assessment history")
        versions.sort(key=lambda item: item.get("recorded_at", ""))
        dismissed = self._flag(key, "feedback.json", "dismissed", False)
        return {"versions": versions, "dismissed": dismissed}

    def remember(self, key: str, assessment: dict[str, Any]) -> dict[str, Any]:
        """Append only changed assessment dependencies, preserving prior outcomes."""
        entry = self.get(key)
        versions = entry["versions"]
        if not any(value["version"] == assessment["version"] for value in versions):
            record = deepcopy(assessment)
            record["recorded_at"] = datetime.now(timezone.utc).isoformat()
            self._save(
                key,
                "assessment-" + fingerprint(assessment["version"]) + ".json",
                record,
            )
            versions.append(record)
        return entry

    def dismiss(self, key: str, dismissed: bool) -> None:
        """Record reversible feedback without treating a click as evidence."""
        self._save(key, "feedback.json", {"dismissed": dismissed})

    def _save(self, key: str, filename: str, value: dict[str, Any]) -> None:
        """Atomically save review metadata and propagate storage failures."""
        directory = self._folder(key)
        directory.mkdir(parents=True, exist_ok=True)
        self._present(directory / filename)
        temporary: str | None = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory, delete=False
            ) as stream:
                temporary = stream.name
                json.dump(value, stream, ensure_ascii=False, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, directory / filename)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)


def screen_hints(
    local: HintRecord | None,
    incoming: list[HintRecord],
    settings: HintSettings,
    history: HintHistory | None = None,
    *,
    include_hidden: bool = False,
) -> list[dict[str, Any]]:
    """Shared connector ingress: assess, retain versions, then filter and sort."""
    results = []
    for candidate in incoming:
        try:
            result = assess_hint(local, candidate, settings)
        except (ValueError, TypeError, AttributeError, IndexError):
            LOG.warning("Incoming hint could not be assessed")
            result = {
                "provider": candidate.provider,
                "identifier": candidate.identifier,
                "outcome": "unknown",
                "screening_error": _(
                    "Screening could not assess this record. Inspect the original data before accepting changes."
                ),
                "matches": [],
                "conflicts": [],
                "unknown": [],
                "claims": {},
                "claim_assessments": [],
                "sources": [],
                "limitations": [],
                "connection": _("Family connection has not been assessed."),
                "next_fact": _("Inspect the original record and its source."),
            }
        entry: dict[str, Any] = {"versions": [], "dismissed": False}
        if history and not result.get("screening_error"):
            key = history.key(
                candidate.provider,
                candidate.identifier,
                local.identifier if local else "",
            )
            try:
                history.offer(
                    candidate.provider,
                    candidate.identifier,
                    local.identifier if local else "",
                )
                entry = history.remember(key, result)
                result["history_key"] = key
                result["reassessed"] = len(entry["versions"]) > 1
            except (OSError, ValueError, TypeError, KeyError):
                LOG.warning("Hint screening history could not be saved")
                result["history_error"] = _(
                    "Review history could not be saved or read. This result remains visible for this session; earlier files have been retained."
                )
        result["dismissed"] = entry["dismissed"]
        result["hidden"] = not visible_hint(
            result, settings, dismissed=entry["dismissed"]
        )
        if visible_hint(
            result,
            settings,
            dismissed=entry["dismissed"],
            include_hidden=include_hidden,
        ):
            results.append(result)
    return order_hints(results, settings)
