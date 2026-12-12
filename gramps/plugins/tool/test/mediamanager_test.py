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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Review Media Manager path changes against fictional SQLite records."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.lib import Media
from gramps.gen.types import MediaHandle
from gramps.gui.managedwindow import ManagedWindow
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.tool.mediamanager import (
    BatchAbortedError,
    ConfirmationPage,
    Convert2Abs,
    Convert2Rel,
    ImagesNotIncluded,
    MediaMan,
    MediaManOptions,
    PathChange,
    PostCommitRefreshError,
    ReviewedPlanError,
)


class FakeDbState:
    """Provide a current-tree identity for the isolated tool fixture."""

    def __init__(self, db: SQLite) -> None:
        self.db: object = db

    def is_open(self) -> bool:
        """Keep the fixture open when swapping the active database."""
        return True


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class MediaManagerReviewTest(unittest.TestCase):
    """Exercise review and apply without touching files or real family data."""

    def setUp(self) -> None:
        self.db = SQLite()
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)

    def tearDown(self) -> None:
        self.db.close()

    def add_media(
        self,
        media_id: str,
        path: str,
        description: str = "Fictional description",
    ) -> MediaHandle:
        """Insert one fictional media record and return its handle."""
        media = Media()
        media.set_gramps_id(media_id)
        media.set_path(path)
        media.set_description(description)
        with DbTxn("Add fictional media", self.db) as transaction:
            return self.db.add_media(media, transaction)

    def make_path_change(self, old: str, new: str) -> PathChange:
        """Build a PathChange instance with explicit fictional settings."""
        operation = PathChange(self.db, None, dbstate=self.dbstate)
        operation.from_entry = Gtk.Entry()
        operation.from_entry.set_text(old)
        operation.to_entry = Gtk.Entry()
        operation.to_entry.set_text(new)
        return operation

    def make_image_discovery(self, base: Path) -> tuple[ImagesNotIncluded, Path]:
        """Create a fictional referenced directory and image discovery operation."""
        image_directory = base / "photos"
        image_directory.mkdir(parents=True)
        registered = image_directory / "already-registered.jpg"
        registered.write_bytes(b"fictional-existing-image")
        self.db.set_mediapath(str(base))
        self.add_media("M001", os.path.join("photos", registered.name))
        operation = ImagesNotIncluded(self.db, None, dbstate=self.dbstate)
        return operation, image_directory

    def media(self, handle: MediaHandle) -> Media:
        """Require a surviving fictional media record."""
        record = self.db.get_media_from_handle(handle)
        if record is None:
            self.fail("Missing fictional media record")
        return record

    def test_assistant_retires_review_when_tree_changes(self) -> None:
        """Exercise the real assistant and operations without registering a window."""
        state = Mock(db=self.db)
        state.is_open.return_value = True
        user = SimpleNamespace(uistate=Mock(busy=False))
        with (
            patch.object(ManagedWindow, "__init__", return_value=None),
            patch.object(ManagedWindow, "set_window"),
            patch.object(ManagedWindow, "setup_configs"),
            patch.object(ManagedWindow, "show"),
            patch.object(ManagedWindow, "clean_up"),
        ):
            manager = MediaMan(state, user, MediaManOptions, "MediaMan")
            try:
                self.assertTrue(manager.same_tree())
                self.assertEqual(len(manager.batch_ops), 4)
                for operation in manager.batch_ops:
                    self.assertIs(operation.dbstate, state)
                    operation.prepared = True
                state.db = object()
                manager.cb_tree_changed()
                self.assertFalse(manager.same_tree())
                self.assertFalse(
                    any(operation.prepared for operation in manager.batch_ops)
                )
            finally:
                manager.clean_up()
                manager.assistant.destroy()

    def test_preview_applies_literal_path_and_keeps_file_and_metadata(self) -> None:
        """The reviewed destination changes only the media record path."""
        with tempfile.TemporaryDirectory() as temporary:
            original = Path(temporary, "old", "José & family.jpg")
            original.parent.mkdir()
            original.write_bytes(b"fictional-media-bytes")
            self.db.set_mediapath(temporary)
            relative = os.path.join("old", "José & family.jpg")
            handle = self.add_media("M001", relative)
            operation = self.make_path_change("old" + os.sep, "new" + os.sep)

            operation.prepare()

            self.assertEqual(
                operation.review_rows,
                [
                    (
                        "M001",
                        os.path.join("old", "José & family.jpg"),
                        os.path.join("new", "José & family.jpg"),
                    )
                ],
            )
            operation.run_tool()

            result = self.media(handle)
            self.assertEqual(
                result.get_path(), os.path.join("new", "José & family.jpg")
            )
            self.assertEqual(result.get_description(), "Fictional description")
            self.assertEqual(original.read_bytes(), b"fictional-media-bytes")
            self.assertFalse(Path(temporary, "new", "José & family.jpg").exists())

    def test_batch_path_changes_remain_one_batch_transaction(self) -> None:
        """The preview applies all paths in the existing single batch txn."""
        handles = [
            self.add_media("M001", os.path.join("old", "first.jpg")),
            self.add_media("M002", os.path.join("old", "second.jpg")),
        ]
        operation = self.make_path_change("old", "new")
        operation.prepare()
        with patch.object(
            self.db, "transaction_begin", wraps=self.db.transaction_begin
        ) as transaction_begin:
            operation.run_tool()
            transaction_begin.assert_called_once()
            self.assertTrue(transaction_begin.call_args.args[0].batch)

        self.assertEqual(
            [self.media(handle).get_path() for handle in handles],
            [os.path.join("new", "first.jpg"), os.path.join("new", "second.jpg")],
        )

    def test_stale_second_path_blocks_all_writes(self) -> None:
        """Preflight rejects the complete plan before changing an earlier row."""
        first = self.add_media("M001", "old/first.jpg")
        second = self.add_media("M002", "old/second.jpg")
        operation = self.make_path_change("old" + os.sep, "new" + os.sep)
        operation.prepare()

        changed = self.media(second)
        changed.set_path("elsewhere/second.jpg")
        with DbTxn("Change fictional source path", self.db) as transaction:
            self.db.commit_media(changed, transaction)

        with self.assertRaisesRegex(ReviewedPlanError, "changed after preview"):
            operation.run_tool()

        self.assertEqual(self.media(first).get_path(), os.path.join("old", "first.jpg"))
        self.assertEqual(
            self.media(second).get_path(), os.path.join("elsewhere", "second.jpg")
        )

    def test_changed_settings_and_tree_identity_require_fresh_review(self) -> None:
        """Apply refuses edited settings or a different active database."""
        handle = self.add_media("M001", "old/family.jpg")
        operation = self.make_path_change("old" + os.sep, "new" + os.sep)
        operation.prepare()
        operation.to_entry.set_text("other/")
        with self.assertRaisesRegex(ReviewedPlanError, "settings changed"):
            operation.run_tool()
        self.assertEqual(
            self.media(handle).get_path(), os.path.join("old", "family.jpg")
        )

        operation.to_entry.set_text("new/")
        operation.prepare()
        self.dbstate.db = SQLite()
        with self.assertRaisesRegex(ReviewedPlanError, "active family tree changed"):
            operation.run_tool()
        self.assertEqual(
            self.media(handle).get_path(), os.path.join("old", "family.jpg")
        )

    def test_absolute_conversion_marks_unchanged_web_paths(self) -> None:
        """URL paths remain unchanged and are not presented as planned writes."""
        self.add_media("M001", "https://example.invalid/family.jpg")
        self.add_media("M002", "relative/family.jpg")
        operation = Convert2Abs(self.db, None, dbstate=self.dbstate)

        operation.prepare()

        self.assertEqual(operation.unchanged_count, 1)
        self.assertEqual([row[0] for row in operation.review_rows], ["M002"])
        self.assertEqual(
            operation.review_rows[0][1], os.path.join("relative", "family.jpg")
        )
        self.assertNotEqual(operation.review_rows[0][2], operation.review_rows[0][1])

    def test_relative_conversion_previews_the_exact_reviewed_destination(self) -> None:
        """Relative conversion uses the current media base in its proposal."""
        with tempfile.TemporaryDirectory() as base:
            self.db.set_mediapath(base)
            absolute_path = os.path.join(base, "archive", "family.jpg")
            handle = self.add_media("M001", absolute_path)
            operation = Convert2Rel(self.db, None, dbstate=self.dbstate)

            operation.prepare()

            self.assertEqual(
                operation.review_rows,
                [("M001", absolute_path, os.path.join("archive", "family.jpg"))],
            )
            operation.run_tool()
            self.assertEqual(
                self.media(handle).get_path(), os.path.join("archive", "family.jpg")
            )

    def test_changed_media_base_rejects_absolute_conversion(self) -> None:
        """A changed media base invalidates every proposed conversion."""
        with (
            tempfile.TemporaryDirectory() as first_base,
            tempfile.TemporaryDirectory() as second_base,
        ):
            self.db.set_mediapath(first_base)
            handle = self.add_media("M001", os.path.join("relative", "family.jpg"))
            operation = Convert2Abs(self.db, None, dbstate=self.dbstate)
            operation.prepare()
            reviewed_destination = operation.review_rows[0][2]

            self.db.set_mediapath(second_base)

            with self.assertRaisesRegex(ReviewedPlanError, "settings changed"):
                operation.run_tool()
            self.assertEqual(
                self.media(handle).get_path(), os.path.join("relative", "family.jpg")
            )
            self.assertEqual(
                os.path.normcase(
                    os.path.dirname(os.path.dirname(reviewed_destination))
                ),
                os.path.normcase(first_base),
            )

    def test_unchanged_proposal_cannot_be_applied(self) -> None:
        """Identical source and destination values leave Apply disabled."""
        handle = self.add_media("M001", os.path.join("same", "family.jpg"))
        operation = self.make_path_change("same", "same")

        operation.prepare()

        self.assertEqual(operation.unchanged_count, 1)
        self.assertFalse(operation.has_changes())
        with self.assertRaisesRegex(ReviewedPlanError, "No media paths would change"):
            operation.run_tool()
        self.assertEqual(
            self.media(handle).get_path(), os.path.join("same", "family.jpg")
        )

    def test_readonly_tree_rejects_reviewed_changes(self) -> None:
        """Apply verifies current write access even after a valid preview."""
        handle = self.add_media("M001", os.path.join("old", "family.jpg"))
        operation = self.make_path_change("old", "new")
        operation.prepare()
        self.db.readonly = True

        with self.assertRaisesRegex(ReviewedPlanError, "read-only"):
            operation.run_tool()

        self.assertEqual(
            self.media(handle).get_path(), os.path.join("old", "family.jpg")
        )

    def test_failed_batch_rolls_back_and_restores_database_signals(self) -> None:
        """An apply error aborts the single transaction and keeps paths intact."""
        handles = [
            self.add_media("M001", os.path.join("old", "first.jpg")),
            self.add_media("M002", os.path.join("old", "second.jpg")),
        ]
        operation = self.make_path_change("old", "new")
        operation.prepare()
        original_commit = self.db.commit_media
        calls = 0

        def fail_second(media, transaction):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("fictional write failure")
            return original_commit(media, transaction)

        with patch.object(self.db, "commit_media", side_effect=fail_second):
            with self.assertRaisesRegex(BatchAbortedError, "rolled back"):
                operation.run_tool()

        self.assertEqual(
            [self.media(handle).get_path() for handle in handles],
            [os.path.join("old", "first.jpg"), os.path.join("old", "second.jpg")],
        )

    def test_refresh_failure_reports_committed_path_update(self) -> None:
        """A refresh failure is distinct and does not misreport the commit."""
        handle = self.add_media("M001", os.path.join("old", "family.jpg"))
        operation = self.make_path_change("old", "new")
        operation.prepare()

        with patch.object(
            self.db, "request_rebuild", side_effect=OSError("fictional refresh failure")
        ):
            with self.assertRaisesRegex(
                PostCommitRefreshError, "database changes were saved"
            ):
                operation.run_tool()

        self.assertEqual(
            self.media(handle).get_path(), os.path.join("new", "family.jpg")
        )

    def test_image_discovery_previews_and_applies_only_exact_reviewed_candidates(
        self,
    ) -> None:
        """The displayed image plan is the exact batch added to the tree."""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            operation, image_directory = self.make_image_discovery(base)
            nested = image_directory / "nested"
            nested.mkdir()
            self.add_media("M002", os.path.join("photos", "nested", "anchor.png"))
            registered_nested = nested / "anchor.png"
            registered_nested.write_bytes(b"fictional-registered-image")
            candidate = nested / "José & family.jpg"
            candidate.write_bytes(b"fictional-candidate-image")
            non_image = nested / "notes.txt"
            non_image.write_text("fictional note", encoding="utf-8")
            git_image = image_directory / ".git"
            git_image.mkdir()
            (git_image / "ignored.jpg").write_bytes(b"fictional-git-image")

            operation.prepare()

            expected = (
                "image/jpeg",
                os.path.abspath(str(candidate)),
                "José & family",
            )
            self.assertEqual(operation.review_rows[0][0], expected[0])
            self.assertEqual(
                os.path.normcase(operation.review_rows[0][1]),
                os.path.normcase(expected[1]),
            )
            self.assertEqual(operation.review_rows[0][2], expected[2])
            self.assertEqual(
                operation.build_review_columns(),
                ("MIME type", "Image path", "Proposed description"),
            )
            self.assertTrue(operation.has_changes())
            self.assertIn("1 image will be added", operation.build_confirm_text())
            original_count = self.db.get_number_of_media()
            candidate_bytes = candidate.read_bytes()

            operation.run_tool()

            self.assertEqual(self.db.get_number_of_media(), original_count + 1)
            media = next(
                self.db.get_media_from_handle(handle)
                for handle in self.db.get_media_handles()
                if self.db.get_media_from_handle(handle).get_path()
                == operation.image_candidates[0][0]
            )
            self.assertEqual(media.get_path(), operation.image_candidates[0][0])
            self.assertEqual(media.get_mime_type(), "image/jpeg")
            self.assertEqual(media.get_description(), "José & family")
            self.assertEqual(candidate.read_bytes(), candidate_bytes)
            self.assertTrue(non_image.exists())
            self.assertTrue((git_image / "ignored.jpg").exists())

    def test_image_confirmation_uses_operation_columns_and_preserves_selection(
        self,
    ) -> None:
        """Review refresh keeps a surviving selected candidate and its focus."""
        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            candidate = image_directory / "candidate.jpg"
            candidate.write_bytes(b"fictional-image")
            operation.prepare()
            page = ConfirmationPage([operation])
            self.addCleanup(page.destroy)
            page.prepare(0)
            self.assertEqual(
                [column.get_title() for column in page.path_columns],
                ["MIME type", "Image path", "Proposed description"],
            )
            self.assertIn("1 image will be added", page.confirm.get_text())
            self.assertTrue(page.confirm.get_selectable())
            page.path_tree.get_selection().select_path(
                Gtk.TreePath.new_from_indices([0])
            )
            page.path_tree.grab_focus()

            page.prepare(0)

            model, paths = page.path_tree.get_selection().get_selected_rows()
            self.assertEqual(len(paths), 1)
            self.assertEqual(tuple(model[paths[0]]), operation.review_rows[0])

    def test_empty_or_incomplete_image_scan_disables_apply_with_details(self) -> None:
        """No findings or any inaccessible path keep image Apply unavailable."""
        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            (image_directory / "ordinary.txt").write_text("text", encoding="utf-8")
            operation.prepare()
            self.assertFalse(operation.has_changes())
            self.assertEqual(operation.build_review_rows(), [])
            self.assertIn("No unregistered image files", operation.build_confirm_text())
            with self.assertRaisesRegex(ReviewedPlanError, "non-empty image discovery"):
                operation.run_tool()

        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            (image_directory / "candidate.jpg").write_bytes(b"fictional-image")
            denied = PermissionError(
                13, "fictional <&> scan failure", str(image_directory)
            )

            def failed_walk(directory, onerror):
                onerror(denied)
                return iter(())

            with patch(
                "gramps.plugins.tool.mediamanager.os.walk", side_effect=failed_walk
            ):
                operation.prepare()
            self.assertFalse(operation.has_changes())
            self.assertFalse(operation.scan_complete)
            self.assertIn(
                "Image discovery is incomplete", operation.build_confirm_text()
            )
            self.assertIn("fictional <&> scan failure", operation.build_confirm_text())
            with self.assertRaisesRegex(
                ReviewedPlanError, "Image discovery was incomplete"
            ):
                operation.run_tool()

    def test_changed_or_new_image_files_require_fresh_review(self) -> None:
        """Deleted, edited and newly found candidates never enter without review."""
        cases = ("deleted", "changed", "new")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                operation, image_directory = self.make_image_discovery(Path(temporary))
                original_count = self.db.get_number_of_media()
                candidate = image_directory / "candidate.jpg"
                candidate.write_bytes(b"fictional-original-image")
                operation.prepare()
                if case == "deleted":
                    candidate.unlink()
                elif case == "changed":
                    candidate.write_bytes(b"fictional-image-with-changed-content")
                else:
                    (image_directory / "newly-found.jpg").write_bytes(
                        b"fictional-new-image"
                    )
                with self.assertRaisesRegex(ReviewedPlanError, "Image files changed"):
                    operation._validate_reviewed_plan()
                with self.assertRaisesRegex(ReviewedPlanError, "Image files changed"):
                    operation.run_tool()
                self.assertEqual(self.db.get_number_of_media(), original_count)

    def test_newly_registered_candidate_tree_or_media_base_invalidates_review(
        self,
    ) -> None:
        """Current tree, media inventory and media base must still match review."""
        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            candidate = image_directory / "candidate.jpg"
            candidate.write_bytes(b"fictional-image")
            operation.prepare()
            self.add_media("M002", str(candidate.resolve()))
            with self.assertRaisesRegex(ReviewedPlanError, "Media records changed"):
                operation.run_tool()

        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            (image_directory / "candidate.jpg").write_bytes(b"fictional-image")
            operation.prepare()
            self.db.set_mediapath(str(Path(temporary) / "different-base"))
            with self.assertRaisesRegex(ReviewedPlanError, "settings changed"):
                operation.run_tool()

        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            (image_directory / "candidate.jpg").write_bytes(b"fictional-image")
            operation.prepare()
            self.dbstate.db = object()
            with self.assertRaisesRegex(
                ReviewedPlanError, "active family tree changed"
            ):
                operation.run_tool()

    def test_cancelled_image_review_leaves_files_and_media_records_unchanged(
        self,
    ) -> None:
        """Preparing and leaving the review does not import or rewrite images."""
        with tempfile.TemporaryDirectory() as temporary:
            operation, image_directory = self.make_image_discovery(Path(temporary))
            candidate = image_directory / "candidate.jpg"
            original_bytes = b"fictional-image"
            candidate.write_bytes(original_bytes)
            original_count = self.db.get_number_of_media()

            operation.prepare()

            self.assertTrue(operation.has_changes())
            self.assertEqual(self.db.get_number_of_media(), original_count)
            self.assertEqual(candidate.read_bytes(), original_bytes)

    def test_apply_shows_progress_and_restores_cursor_on_error(
        self,
    ) -> None:
        """Long apply work has visible progress and always cleans up."""
        tool = object.__new__(MediaMan)
        events = []
        tool.uistate = Mock()
        tool.uistate.set_busy_cursor.side_effect = lambda value: events.append(
            ("cursor", value)
        )
        tool.uistate.progress.show.side_effect = lambda: events.append(
            ("progress", "show")
        )
        tool.uistate.progress.hide.side_effect = lambda: events.append(
            ("progress", "hide")
        )
        tool._applying = False
        tool._closed = False
        tool._retired = False
        tool.assistant = Mock()
        tool.conclusion = Mock()
        operation = Mock()
        operation.run_tool.side_effect = RuntimeError("fictional scan failure")

        with patch.object(tool, "same_tree", return_value=True):
            MediaMan.execute_apply(tool, operation)

        self.assertEqual(
            events,
            [
                ("cursor", True),
                ("progress", "show"),
                ("cursor", False),
                ("progress", "hide"),
            ],
        )
        self.assertFalse(tool._applying)
        tool.conclusion.set_result.assert_called_once()
        self.assertFalse(tool.conclusion.set_result.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
