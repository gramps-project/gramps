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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Reviewed evidence attachment using native shared citations and transactions."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass
from copy import deepcopy
import logging
from os import PathLike
from typing import Any, Literal

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.db.base import DbReadBase, DbWriteBase
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.lib import Citation, Person, Source
from gramps.gen.plug.report import Bibliography
from gramps.gen.plug.utils import get_cite
from gramps.gen.types import AnyHandle, CitationHandle, EventHandle, PersonHandle
from gramps.gen.utils.hints import HintHistory, HintRecord, fingerprint, local_record
from gramps.gen.utils.recordsearch import SearchHit

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
MAX_COMPARISON = 3


def catalogue_history(database: DbReadBase) -> HintHistory | None:
    """Use the same local journal for chart badges and catalogue decisions."""
    path = database.get_save_path()
    if not isinstance(path, (str, PathLike)) or not path or str(path) == ":memory:":
        return None
    return HintHistory(fingerprint(["public-catalogues-v1", str(path)]))


def _require_evidence_revision(database: DbReadBase, revision: int | None) -> None:
    """Recheck the write boundary after all record and reference lookups."""
    if not database.is_open() or getattr(database, "readonly", True):
        raise ValidationError(_("The family tree is not writable."))
    if revision is not None and getattr(database, "has_changed", None) != revision:
        raise ValidationError(_("The tree changed. Review the evidence targets again."))


def _cited_ids(
    database: DbReadBase, person: Person, hits: tuple[SearchHit, ...]
) -> frozenset[str]:
    """Read each direct citation once and return only matching page identifiers."""
    handles = person.get_citation_list()
    if not hits or not handles:
        return frozenset()
    locators: dict[str, set[str]] = {}
    for hit in hits:
        for locator in hit.citation_locators:
            locators.setdefault(locator, set()).add(hit.record.identifier)
    matches: set[str] = set()
    for handle in dict.fromkeys(handles):
        existing = database.get_citation_from_handle(handle)
        if existing is None:
            raise HandleError(handle)
        matches.update(locators.get(existing.get_page() or "", ()))
    return frozenset(matches)


# -------------------------------------------------------------------------
# SearchReview
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchReview:
    """Bind a review to one selected person, open tree and revision."""

    database: DbWriteBase
    handle: PersonHandle
    revision: int | None
    local: HintRecord
    history: HintHistory | None

    @classmethod
    def capture(cls, database: DbWriteBase, handle: PersonHandle) -> "SearchReview":
        """Keep the selected record and all local context on the caller's thread."""
        if not database.is_open() or not handle:
            raise ValidationError(_("Select a person in an open family tree."))
        revision = getattr(database, "has_changed", None)
        person = database.get_person_from_handle(handle)
        if person is None:
            raise HandleError(handle)
        review = cls(
            database,
            handle,
            revision,
            local_record(database, person, public_relatives=True),
            catalogue_history(database),
        )
        review._check_snapshot()
        return review

    def _check_snapshot(self) -> None:
        """A read-only tree is valid, but all reads must share one revision."""
        if (
            not self.database.is_open()
            or getattr(self.database, "has_changed", None) != self.revision
        ):
            raise ValidationError(
                _("The person or tree changed. Review the search results again.")
            )

    def require_current(
        self, database: DbReadBase, active: PersonHandle | None
    ) -> Person:
        """Check again immediately before a decision, including after undo or reload."""
        if database is self.database and active == self.handle:
            self._check_snapshot()
            person = database.get_person_from_handle(self.handle)
            if (
                person is not None
                and local_record(database, person, public_relatives=True) == self.local
            ):
                self._check_snapshot()
                return person
        raise ValidationError(
            _("The person or tree changed. Review the search results again.")
        )

    def _identity(self, hit: SearchHit) -> tuple[str, str, str]:
        """Keep search terms, profile names and provider payloads out of history."""
        return (
            hit.record.provider,
            fingerprint([hit.record.identifier, hit.record.version]),
            fingerprint(self.handle),
        )

    def decision(self, hit: SearchHit) -> str:
        """Only apply remembered decisions to the same version of a lead."""
        if self.history is None:
            return ""
        actions = self.history.actions(self.history.key(*self._identity(hit)))
        return str(actions[-1]["action"]) if actions else ""

    def decide(
        self,
        database: DbReadBase,
        active: PersonHandle | None,
        hit: SearchHit,
        action: str,
    ) -> None:
        """Record reversible research choices outside both the tree and provider."""
        self.require_current(database, active)
        if self.history is None or action not in {
            "deferred",
            "rejected",
            "ignored",
            "reopened",
        }:
            raise ValidationError(_("The decision cannot be saved for this tree."))
        self.history.record_action(*self._identity(hit), action)

    def cited_ids(
        self,
        database: DbReadBase,
        active: PersonHandle | None,
        hits: tuple[SearchHit, ...],
    ) -> frozenset[str]:
        """Match this page to the reviewed person without exposing other citations."""
        person = self.require_current(database, active)
        cited = _cited_ids(database, person, hits)
        self._check_snapshot()
        return cited

    def cite(
        self, database: DbWriteBase, active: PersonHandle | None, hit: SearchHit
    ) -> CitationHandle:
        """Add a private catalogue citation without changing personal facts."""
        return self.cite_many(database, active, (hit,))[0]

    def cite_many(
        self,
        database: DbWriteBase,
        active: PersonHandle | None,
        hits: tuple[SearchHit, ...],
    ) -> tuple[CitationHandle, ...]:
        """Validate the whole selection before adding evidence in one undo step."""
        if not 1 <= len(hits) <= MAX_COMPARISON:
            raise ValidationError(_("Check the number of selected records."))
        person = self.require_current(database, active)
        if database.readonly or self.revision is None:
            raise ValidationError(
                _("The family tree is not writable or lacks revision tracking.")
            )
        for position, hit in enumerate(hits):
            if self.decision(hit) in ("rejected", "ignored"):
                raise ValidationError(_("Reopen this result before adding evidence."))
            if any(hit.cites(other.locator) for other in hits[:position]):
                raise ValidationError(_("Select only one result from the same record."))
        if _cited_ids(database, person, hits):
            raise ValidationError(
                _("This person already has a citation for that record.")
            )
        _require_evidence_revision(database, self.revision)
        person = deepcopy(person)
        description = (
            _("Attach private catalogue citation")
            if len(hits) == 1
            else _("Attach selected private catalogue citations")
        )
        handles = []
        with DbTxn(description, database) as transaction:
            _require_evidence_revision(database, self.revision)
            for hit in hits:
                source, citation = self._evidence(hit)
                source_handle = database.add_source(source, transaction)
                citation.set_reference_handle(source_handle)
                citation_handle = database.add_citation(citation, transaction)
                if not person.add_citation(citation_handle):
                    raise ValidationError(_("The citation is already attached."))
                handles.append(citation_handle)
            database.commit_person(person, transaction)
        return tuple(handles)

    @staticmethod
    def _evidence(hit: SearchHit) -> tuple[Source, Citation]:
        """Prepare one private source and locator without asserting personal facts."""
        source = Source()
        source.set_privacy(True)
        if hit.record.provider == "GEDCOM":
            source.set_title(_("Local GEDCOM snapshot · %s") % hit.title)
            source.set_publication_info(
                _("File compared locally %s; original sources not verified.")
                % hit.retrieved
            )
        elif hit.local_index:
            source.set_title(
                _("FreeBMD · civil registration index (www.freebmd.org.uk)")
            )
            source.set_publication_info(
                _("Index row read locally %s; original record not verified.")
                % hit.retrieved
            )
        else:
            source.set_title(
                _("Trove · newspaper article %s") % hit.record.identifier
                if hit.record.provider == "Trove"
                else "%s · %s" % (hit.record.provider, hit.title)
            )
            source.set_publication_info(
                _("Catalogue entry retrieved %s; original not verified.")
                % hit.retrieved
            )
        citation = Citation()
        citation.set_privacy(True)
        citation.set_confidence_level(Citation.CONF_LOW)
        citation.set_page(hit.locator)
        return source, citation


def citation_text(database: DbReadBase, citation: Citation) -> str | None:
    """Use the selected native citation formatter for a plain-text preview."""
    if not database.is_open():
        return None
    try:
        formatter = get_cite()
        if formatter is None:
            return None
        bibliography = Bibliography()
        bibliography.add_reference(deepcopy(citation))
        lines = []
        for source, references in formatter.format(bibliography, database, glocale):
            if source[1]:
                lines.append(str(source[1]))
            lines.extend(str(text) for _reference, _key, text in references if text)
        return "\n".join(lines)
    except Exception as error:
        # Formatting add-ons must not prevent opening the underlying evidence.
        LOG.warning("Citation preview failed: %s", type(error).__name__)
        return None


# -------------------------------------------------------------------------
# CitationTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class CitationTarget:
    """A primary record or a specific recorded participation in an event."""

    kind: Literal["Person", "Family", "Event"]
    handle: AnyHandle
    event_index: int | None = None
    event_handle: EventHandle | None = None


def resolve_citation_target(
    database: DbReadBase,
    target: CitationTarget,
    owners: dict[tuple[str, AnyHandle], Any],
) -> Any:
    """Resolve an attachment in caller-owned records without opening a transaction."""
    if target.kind not in ("Person", "Family", "Event"):
        raise ValidationError(
            _("This record type cannot receive this evidence attachment.")
        )
    key = (target.kind, target.handle)
    if key not in owners:
        record = database.method("get_%s_from_handle", target.kind)(target.handle)
        if record is None:
            raise HandleError(target.handle)
        owners[key] = record
    record = owners[key]
    if target.event_index is not None:
        if target.kind == "Event" or target.event_handle is None:
            raise ValidationError(_("Choose a person or family event participation."))
        references = record.get_event_ref_list()
        if not 0 <= target.event_index < len(references):
            raise ValidationError(
                _("The selected event participation is no longer available.")
            )
        attachment = references[target.event_index]
        if attachment.ref != target.event_handle:
            raise ValidationError(
                _("The selected event participation changed. Review it again.")
            )
        return attachment
    if target.event_handle is not None:
        raise ValidationError(
            _("An event participation needs an explicit reference selection.")
        )
    return record


def attach_citation_to_targets(
    database: DbWriteBase,
    citation_handle: CitationHandle,
    targets: list[CitationTarget],
    expected_revision: int | None = None,
) -> int:
    """Attach shared evidence at the chosen record/reference scope in one undo step."""
    if expected_revision is None:
        expected_revision = getattr(database, "has_changed", None)
    _require_evidence_revision(database, expected_revision)
    if database.get_citation_from_handle(citation_handle) is None:
        raise HandleError(citation_handle)
    owners: dict[tuple[str, AnyHandle], Any] = {}
    attachments = []
    for target in dict.fromkeys(targets):
        key = (target.kind, target.handle)
        attachment = resolve_citation_target(database, target, owners)
        if citation_handle not in attachment.get_citation_list():
            attachments.append((key, attachment))
    if attachments:
        _require_evidence_revision(database, expected_revision)
        with DbTxn(_("Attach shared citation to selected records"), database) as txn:
            _require_evidence_revision(database, expected_revision)
            changed = set()
            for key, attachment in attachments:
                attachment.add_citation(citation_handle)
                changed.add(key)
            for kind, handle in sorted(changed):
                database.method("commit_%s", kind)(owners[kind, handle], txn)
    return len(attachments)


def attach_citation_to_people(
    database: DbWriteBase, citation_handle: CitationHandle, people: list[PersonHandle]
) -> int:
    """Attach one shared citation atomically, preserving all existing references."""
    return attach_citation_to_targets(
        database,
        citation_handle,
        [CitationTarget("Person", handle) for handle in people],
    )
