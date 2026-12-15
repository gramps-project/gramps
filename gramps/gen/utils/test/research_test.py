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
"""Exercise evidence scope and rollback with native records in a disposable tree."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from typing import Any
import unittest

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.lib import Citation, Event, EventRef, EventRoleType, Family, Person
from gramps.gen.plug.report import Bibliography
from gramps.gen.types import CitationHandle, SourceHandle
from gramps.gen.utils.research import (
    CitationTarget,
    attach_citation_to_targets,
    citation_text,
)


# -------------------------------------------------------------------------
# EvidenceAttachmentTest
# -------------------------------------------------------------------------
class EvidenceAttachmentTest(unittest.TestCase):
    """A shared citation must only support the explicitly selected object or role."""

    def setUp(self) -> None:
        """Create two distinct participations in the same event."""
        self.directory = TemporaryDirectory()
        self.database = make_database("sqlite")
        self.database.load(self.directory.name)
        self.citation = Citation()
        self.event = Event()
        self.person = Person()
        self.family = Family()
        with DbTxn("Evidence scope fixture", self.database) as txn:
            self.database.add_citation(self.citation, txn)
            self.database.add_event(self.event, txn)
            for role in (EventRoleType.PRIMARY, EventRoleType.WITNESS):
                reference = EventRef()
                reference.ref = self.event.handle
                reference.set_role(role)
                self.person.add_event_ref(reference)
            self.database.add_person(self.person, txn)
            self.database.add_family(self.family, txn)
        self.person = self.database.get_person_from_handle(self.person.handle)
        self.family = self.database.get_family_from_handle(self.family.handle)

    def tearDown(self) -> None:
        """Close the disposable backend before removing its temporary directory."""
        self.database.close()
        self.directory.cleanup()

    def test_participation_and_family_attachment_are_precise_and_undoable(self) -> None:
        """Citing the witness does not cite the event, main role or person record."""
        targets = [
            CitationTarget("Person", self.person.handle, 1, self.event.handle),
            CitationTarget("Family", self.family.handle),
        ]
        before = (self.person.serialize(), self.family.serialize())
        self.assertEqual(
            attach_citation_to_targets(
                self.database, self.citation.handle, targets + targets
            ),
            2,
        )
        person = self.database.get_person_from_handle(self.person.handle)
        self.assertFalse(person.get_citation_list())
        self.assertFalse(person.get_event_ref_list()[0].get_citation_list())
        self.assertEqual(
            person.get_event_ref_list()[1].get_citation_list(), [self.citation.handle]
        )
        self.assertFalse(
            self.database.get_event_from_handle(self.event.handle).get_citation_list()
        )
        self.assertEqual(
            self.database.get_family_from_handle(
                self.family.handle
            ).get_citation_list(),
            [self.citation.handle],
        )
        self.assertEqual(
            attach_citation_to_targets(self.database, self.citation.handle, targets), 0
        )
        self.database.undo()
        self.assertEqual(
            (
                self.database.get_person_from_handle(self.person.handle).serialize(),
                self.database.get_family_from_handle(self.family.handle).serialize(),
            ),
            before,
        )

    def test_invalid_reference_aborts_before_any_attachment(self) -> None:
        """A removed or reordered reference cannot redirect evidence silently."""
        valid = CitationTarget("Event", self.event.handle)
        for invalid in (
            CitationTarget("Person", self.person.handle, -1, self.event.handle),
            CitationTarget("Person", self.person.handle, 2, self.event.handle),
            CitationTarget("Person", self.person.handle, 0, None),
            CitationTarget("Event", self.event.handle, 0, self.event.handle),
        ):
            with self.subTest(target=invalid), self.assertRaises(ValidationError):
                attach_citation_to_targets(
                    self.database, self.citation.handle, [valid, invalid]
                )
        self.assertFalse(
            self.database.get_event_from_handle(self.event.handle).get_citation_list()
        )

    def test_stale_review_and_readonly_database_reject_writes(self) -> None:
        """The reviewed revision and database writability are checked before commit."""
        target = CitationTarget("Event", self.event.handle)
        revision = self.database.has_changed
        with DbTxn("Change after review", self.database) as txn:
            self.event.set_description("Changed after review")
            self.database.commit_event(self.event, txn)
        with self.assertRaises(ValidationError):
            attach_citation_to_targets(
                self.database, self.citation.handle, [target], revision
            )
        self.database.readonly = True
        try:
            with self.assertRaises(ValidationError):
                attach_citation_to_targets(
                    self.database, self.citation.handle, [target]
                )
        finally:
            self.database.readonly = False

    def test_late_edit_during_target_lookup_preserves_all_owners(self) -> None:
        """Resolving a second owner must not permit overwriting the first one."""
        database = self.database
        revision = database.has_changed
        targets = [
            CitationTarget("Person", self.person.handle),
            CitationTarget("Family", self.family.handle),
        ]
        resolver = database.method

        def cb_lookup(method: str, kind: str) -> Any:
            """Apply an independent edit while resolving another target."""
            if (
                kind == "Family"
                and method == "get_%s_from_handle"
                and database.has_changed == revision
            ):
                person = database.get_person_from_handle(self.person.handle)
                person.get_primary_name().set_first_name("Later fictional edit")
                with DbTxn("Later edit", database) as transaction:
                    database.commit_person(person, transaction)
            return resolver(method, kind)

        with patch.object(database, "method", side_effect=cb_lookup):
            with self.assertRaises(ValidationError):
                attach_citation_to_targets(
                    database, self.citation.handle, targets, revision
                )
        person = database.get_person_from_handle(self.person.handle)
        self.assertEqual(
            person.get_primary_name().get_first_name(), "Later fictional edit"
        )
        self.assertFalse(person.get_citation_list())
        self.assertFalse(
            database.get_family_from_handle(self.family.handle).get_citation_list()
        )

    def test_missing_citation_never_creates_dangling_references(self) -> None:
        """Evidence selection is invalidated if its citation was deleted."""
        with DbTxn("Delete fixture citation", self.database) as txn:
            self.database.remove_citation(self.citation.handle, txn)
        with self.assertRaises(HandleError):
            attach_citation_to_targets(
                self.database,
                self.citation.handle,
                [CitationTarget("Person", self.person.handle)],
            )

    def test_citation_preview_uses_formatter_with_an_independent_citation(self) -> None:
        """Formatter output retains literal text without modifying the native citation."""
        self.citation.set_page("Original page")
        original = self.citation.serialize()

        def format_citation(bibliography: Any, database: Any, locale: Any) -> list[Any]:
            """Exercise the same bibliography contract used by report formatters."""
            self.assertIs(database, self.database)
            reference = bibliography.get_citation_list()[0].get_ref_list()[0][1]
            reference.set_page("Formatter temporary value")
            return [[[None, "<Source & author>"], [[reference, "a", "Page 12"]]]]

        formatter = Mock()
        formatter.format.side_effect = format_citation
        with patch("gramps.gen.utils.research.get_cite", return_value=formatter):
            self.assertEqual(
                citation_text(self.database, self.citation),
                "<Source & author>\nPage 12",
            )
        self.assertEqual(self.citation.serialize(), original)

    def test_bibliography_reference_keys_remain_unique(self) -> None:
        """Multi-letter anchors must identify exactly one reference in long reports."""
        bibliography = Bibliography()
        labels = []
        for index in range(730):
            citation = Citation()
            citation.handle = CitationHandle("citation-%d" % index)
            citation.set_reference_handle(SourceHandle("source-1"))
            citation.set_page(str(index))
            source, label = bibliography.add_reference(citation)
            self.assertEqual(source, 0)
            labels.append(label)
        self.assertEqual(len(set(labels)), 730)
        self.assertEqual(labels[25:28], ["z", "aa", "ab"])
        self.assertEqual(labels[701:704], ["zz", "aaa", "aab"])
        self.assertEqual(labels[727:730], ["aaz", "aba", "abb"])
        self.assertEqual(bibliography.add_reference(citation), (0, "abb"))

    def test_existing_bibliography_order_and_modes(self) -> None:
        """Keep page-only deduplication, live add-on lists and source-only links."""
        bibliography = Bibliography(Bibliography.MODE_PAGE)
        for index in range(4):
            citation = Citation()
            citation.set_reference_handle(SourceHandle("source-%d" % index))
            self.assertEqual(bibliography.add_reference(citation), (index, ""))
        citation.set_page("007")
        self.assertEqual(bibliography.add_reference(citation), (3, "a"))
        duplicate = Citation()
        duplicate.set_reference_handle(SourceHandle("source-3"))
        duplicate.set_page("007")
        self.assertEqual(bibliography.add_reference(duplicate), (3, "a"))
        bibliography.get_citation_list().reverse()
        self.assertEqual(bibliography.add_reference(duplicate), (0, "a"))
        self.assertEqual(bibliography.get_citation_count(), 4)

    def test_unavailable_or_failed_formatter_keeps_evidence_readable(self) -> None:
        """A formatter failure returns no preview without changing stored evidence."""
        with patch("gramps.gen.utils.research.get_cite", return_value=None):
            self.assertIsNone(citation_text(self.database, self.citation))
        with patch(
            "gramps.gen.utils.research.get_cite",
            side_effect=RuntimeError("Test formatter failure"),
        ):
            with self.assertLogs(
                "gramps.gen.utils.research", level="WARNING"
            ) as messages:
                self.assertIsNone(citation_text(self.database, self.citation))
            self.assertNotIn("Test formatter failure", "".join(messages.output))

    def test_later_commit_failure_rolls_back_every_record(self) -> None:
        """An event committed before a failing family commit cannot remain changed."""
        targets = [
            CitationTarget("Event", self.event.handle),
            CitationTarget("Family", self.family.handle),
        ]
        with (
            patch.object(
                self.database,
                "commit_family",
                side_effect=ValueError("Synthetic commit failure"),
            ),
            self.assertRaises(ValueError),
        ):
            attach_citation_to_targets(self.database, self.citation.handle, targets)
        self.assertFalse(
            self.database.get_event_from_handle(self.event.handle).get_citation_list()
        )
        self.assertFalse(
            self.database.get_family_from_handle(self.family.handle).get_citation_list()
        )


if __name__ == "__main__":
    unittest.main()
