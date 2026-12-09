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
from typing import Any, Literal

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.db.base import DbReadBase, DbWriteBase
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.lib import Citation
from gramps.gen.plug.report import Bibliography
from gramps.gen.plug.utils import get_cite
from gramps.gen.types import AnyHandle, CitationHandle, EventHandle, PersonHandle

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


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
    if not database.is_open() or getattr(database, "readonly", True):
        raise ValidationError(_("The family tree is not writable."))
    if (
        expected_revision is not None
        and getattr(database, "has_changed", None) != expected_revision
    ):
        raise ValidationError(_("The tree changed. Review the evidence targets again."))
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
        with DbTxn(_("Attach shared citation to selected records"), database) as txn:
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
