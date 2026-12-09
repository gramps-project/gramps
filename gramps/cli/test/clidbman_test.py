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

"""Focused fictional-filesystem coverage for CLI tree management."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gramps.cli.clidbman import CLIDbManager


# ------------------------------------------------------------
#
# RenameDatabaseTest
#
# ------------------------------------------------------------
class RenameDatabaseTest(unittest.TestCase):
    """Ensure failed tree renames preserve the existing display name."""

    def setUp(self) -> None:
        """Create a fictional name file and a side-effect-free manager."""
        self.temporary = TemporaryDirectory()
        self.name_file = Path(self.temporary.name, "name.txt")
        self.name_file.write_text("Fictional tree\n", encoding="utf-8")
        self.manager = CLIDbManager.__new__(CLIDbManager)

    def tearDown(self) -> None:
        """Remove the fictional tree files."""
        self.temporary.cleanup()

    def test_success_replaces_the_name_and_returns_the_old_value(self) -> None:
        """A successful atomic replacement returns the exact prior contents."""
        with patch.object(CLIDbManager, "ERROR") as report_error:
            result = self.manager.rename_database(str(self.name_file), "New name")

        self.assertEqual(result, ("Fictional tree", "New name"))
        self.assertEqual(self.name_file.read_text(encoding="utf-8"), "New name")
        report_error.assert_not_called()
        self.assertEqual(list(self.name_file.parent.iterdir()), [self.name_file])

    def test_failed_replace_preserves_existing_name_and_removes_temporary_file(
        self,
    ) -> None:
        """A failed commit leaves the old name and no incomplete sibling file."""
        with (
            patch("gramps.cli.clidbman.os.replace", side_effect=OSError("disk error")),
            patch.object(CLIDbManager, "ERROR") as report_error,
        ):
            result = self.manager.rename_database(str(self.name_file), "New name")

        self.assertEqual(result, (None, None))
        self.assertEqual(self.name_file.read_text(encoding="utf-8"), "Fictional tree\n")
        report_error.assert_called_once()
        self.assertEqual(list(self.name_file.parent.iterdir()), [self.name_file])

    def test_failed_staged_write_preserves_existing_name_and_cleans_up(self) -> None:
        """A write-to-disk failure before replace cannot truncate the tree name."""
        with (
            patch("gramps.cli.clidbman.os.fsync", side_effect=OSError("disk full")),
            patch.object(CLIDbManager, "ERROR") as report_error,
        ):
            result = self.manager.rename_database(str(self.name_file), "New name")

        self.assertEqual(result, (None, None))
        self.assertEqual(self.name_file.read_text(encoding="utf-8"), "Fictional tree\n")
        report_error.assert_called_once()
        self.assertEqual(list(self.name_file.parent.iterdir()), [self.name_file])
