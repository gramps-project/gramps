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

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gramps.gen.recentfiles import MAX_GRAMPS_ITEMS, RecentFiles, RecentItem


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
