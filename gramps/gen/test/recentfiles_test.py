#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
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

"""Focused fictional-filesystem coverage for recent-tree persistence."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gramps.gen.recentfiles import MAX_GRAMPS_ITEMS, RecentFiles, RecentItem


def _windows_error(code: int) -> OSError:
    """Supply a Windows replacement error on every test platform."""
    error = OSError("registry not replaced")
    setattr(error, "winerror", code)
    return error


# ------------------------------------------------------------
#
# RecentFilesAtomicSaveTest
#
# ------------------------------------------------------------
class RecentFilesAtomicSaveTest(unittest.TestCase):
    """Keep the prior recent-tree registry when a replacement fails."""

    def setUp(self) -> None:
        """Create a bounded list and a fictional registry target."""
        self.temporary = TemporaryDirectory()
        self.path = Path(self.temporary.name, "recent.xml")
        self.path.write_text("previous recent list", encoding="utf-8")
        self.recent_files = RecentFiles.__new__(RecentFiles)
        self.recent_files.gramps_recent_files = [
            RecentItem("fictional/tree", "Fictional tree", 1)
        ]

    def tearDown(self) -> None:
        """Remove the fictional registry and lock file."""
        self.temporary.cleanup()

    def test_failed_write_preserves_registry_and_removes_staging_file(self) -> None:
        """An fsync error cannot truncate recent-tree metadata."""
        with (
            patch("gramps.gen.recentfiles.os.fsync", side_effect=OSError("disk full")),
            patch("gramps.gen.recentfiles.USE_LOCK", False),
        ):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.recent_files.do_save(str(self.path))

        self.assertEqual(self.path.read_text(encoding="utf-8"), "previous recent list")
        self.assertEqual(list(self.path.parent.glob(".*.tmp")), [])

    def test_success_replaces_registry_with_complete_xml(self) -> None:
        """A completed save replaces the old registry with parseable XML."""
        with patch("gramps.gen.recentfiles.USE_LOCK", False):
            self.recent_files.do_save(str(self.path))

        contents = self.path.read_text(encoding="utf-8")
        self.assertTrue(contents.startswith('<?xml version="1.0" encoding="utf-8"?>'))
        self.assertIn("<Path><![CDATA[fictional/tree]]></Path>", contents)
        self.assertIn("<Name><![CDATA[Fictional tree]]></Name>", contents)
        self.assertTrue(contents.endswith("</RecentFiles>\n"))

    def test_reader_keeps_previous_registry_until_replacement(self) -> None:
        """Finish a save while another process briefly reads the old file."""
        with self.path.open("rb") as reader:

            def release_reader(delay: float) -> None:
                """Release a Windows sharing lock during the first wait."""
                self.assertEqual(reader.read(), b"previous recent list")
                reader.close()

            with patch("gramps.gen.recentfiles.time.sleep", release_reader):
                self.recent_files.do_save(str(self.path))
            if os.name == "nt":
                self.assertTrue(reader.closed)
            else:
                self.assertEqual(reader.read(), b"previous recent list")
        self.assertIn("Fictional tree", self.path.read_text(encoding="utf-8"))
        self.assertEqual(list(self.path.parent.glob(".*.tmp")), [])
        self.assertEqual(list(self.path.parent.glob(".gramps-previous-*")), [])

    def test_only_sharing_and_lock_conflicts_are_retried(self) -> None:
        """Bound retries and report access or storage failures immediately."""
        for code, waits in ((32, 2), (33, 2), (5, 0), (112, 0)):
            with (
                self.subTest(code=code),
                patch("gramps.gen.recentfiles.time.sleep") as sleep,
                patch(
                    "gramps.gen.recentfiles.replace_config_file",
                    side_effect=_windows_error(code),
                ) as replace,
            ):
                with self.assertRaisesRegex(OSError, "registry not replaced"):
                    self.recent_files.do_save(str(self.path))
                self.assertEqual(replace.call_count, waits + 1)
                self.assertEqual(sleep.call_count, waits)
                self.assertEqual(self.path.read_bytes(), b"previous recent list")
                self.assertEqual(list(self.path.parent.glob(".*.tmp")), [])

    def test_concurrent_save_during_wait_wins(self) -> None:
        """Do not retry over a new registry or remove a substituted staging file."""
        for staged in (False, True):
            with self.subTest(staged=staged):
                self.path.write_bytes(b"old registry")

                def substitute(delay: float) -> None:
                    """Publish another writer's file during the wait."""
                    path = (
                        next(self.path.parent.glob(".*.tmp")) if staged else self.path
                    )
                    other = self.path.with_name("other.xml")
                    other.write_bytes(b"newer file")
                    other.replace(path)

                with (
                    patch("gramps.gen.recentfiles.time.sleep", substitute),
                    patch(
                        "gramps.gen.recentfiles.replace_config_file",
                        side_effect=_windows_error(32),
                    ) as replace,
                    self.assertRaises(OSError),
                ):
                    self.recent_files.do_save(str(self.path))
                replace.assert_called_once()
                self.assertEqual(
                    self.path.read_bytes(), b"old registry" if staged else b"newer file"
                )
                self.assertEqual(
                    [item.read_bytes() for item in self.path.parent.glob(".*.tmp")],
                    [b"newer file"] if staged else [],
                )

    def test_first_save_and_later_permission_preservation(self) -> None:
        """Create the list and keep restrictive permissions across later saves."""
        self.path.unlink()
        self.recent_files.do_save(str(self.path))
        if os.name != "nt":
            self.path.chmod(0o640)
        original = self.path.stat().st_mode
        self.recent_files.do_save(str(self.path))
        self.assertEqual(self.path.stat().st_mode, original)
        self.assertEqual(list(self.path.parent.glob(".gramps-previous-*")), [])

    def test_directory_cannot_be_a_registry(self) -> None:
        """Reject non-file targets before staging personal information."""
        directory = self.path.parent / "subfolder"
        directory.mkdir()
        with self.assertRaises(OSError):
            self.recent_files.do_save(str(directory))
        self.assertTrue(directory.is_dir())
        self.assertEqual(list(self.path.parent.glob(".*.tmp")), [])

    def test_tree_name_round_trip(self) -> None:
        """CDATA delimiters and carriage returns are part of a valid name."""
        name = "A ]]>& B\r\n東京"
        self.recent_files.gramps_recent_files = [
            RecentItem(str(self.path.parent), name)
        ]
        with patch("gramps.gen.recentfiles.GRAMPS_FILENAME", str(self.path)):
            self.assertEqual(self.recent_files.save(), (True, ""))
            restored = RecentFiles().gramps_recent_files
        self.assertEqual([item.get_name() for item in restored], [name])

    def test_invalid_xml_text_preserves_previous_file(self) -> None:
        """Reject a control character rather than writing unreadable XML."""
        self.recent_files.gramps_recent_files[0].set_name("A\x00B")
        with self.assertRaises(OSError):
            self.recent_files.do_save(str(self.path))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "previous recent list")
        self.assertEqual(list(self.path.parent.glob(".*.tmp")), [])

    def test_malformed_metadata_does_not_prevent_startup(self) -> None:
        """Ignore orphan fields and retain valid directories with a bad timestamp."""
        self.path.write_text(
            "<RecentFiles><Name>orphan</Name><RecentItem>"
            f"<Path><![CDATA[{self.path.parent}]]></Path>"
            "<Name>Example</Name><Timestamp>unknown</Timestamp>"
            "</RecentItem><Name>other</Name></RecentFiles>",
            encoding="utf-8",
        )
        with patch("gramps.gen.recentfiles.GRAMPS_FILENAME", str(self.path)):
            restored = RecentFiles().gramps_recent_files
        self.assertEqual([(row.name, row.time) for row in restored], [("Example", 0)])

    def test_reopening_oldest_tree_keeps_it_within_limit(self) -> None:
        """Move a reopened tree before truncating, without duplicating it."""
        for index in range(MAX_GRAMPS_ITEMS + 1):
            self.recent_files.add(RecentItem(str(index), f"Tree {index}", index))
        self.recent_files.add(RecentItem("0", "Tree 0", 100))
        self.recent_files.do_save(str(self.path))
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.count("<RecentItem>"), MAX_GRAMPS_ITEMS)
        self.assertEqual(text.count("<![CDATA[Tree 0]]>"), 1)
        self.assertIn("<Timestamp>100</Timestamp>", text)
