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

from gramps.gen.recentfiles import RecentFiles, RecentItem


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
