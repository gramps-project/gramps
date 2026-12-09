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
from unittest.mock import Mock, patch

from gramps.cli.arghandler import ArgHandler
from gramps.cli.clidbman import CLIDbManager
from gramps.cli.grampscli import CLIManager
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import (
    lookup_family_tree,
    make_database,
    open_database,
    write_lock_file,
)
from gramps.gen.lib import Person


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


# ------------------------------------------------------------
#
# DatabaseLockRemovalTest
#
# ------------------------------------------------------------
class DatabaseLockRemovalTest(unittest.TestCase):
    """Ensure application-level database lock files are never written or enforced."""

    def setUp(self) -> None:
        """Create an isolated temporary directory for fictional trees."""
        self.temporary = TemporaryDirectory()
        self.db_root = Path(self.temporary.name, "grampsdb")
        self.db_root.mkdir()
        self.tree_dir = self.db_root / "tree01"
        self.tree_dir.mkdir()
        (self.tree_dir / "name.txt").write_text("Fictional Tree\n", encoding="utf-8")
        (self.tree_dir / "database.txt").write_text("sqlite", encoding="utf-8")

    def tearDown(self) -> None:
        """Clean up temporary fictional tree files."""
        self.temporary.cleanup()

    def test_sqlite_load_writes_no_lock_and_clears_legacy_lock(self) -> None:
        """Opening a writable SQLite tree creates no lock file and removes legacy locks."""
        lock_file = self.tree_dir / "lock"
        lock_file.write_text("legacy@host", encoding="utf-8")

        db = make_database("sqlite")
        db.load(str(self.tree_dir))
        try:
            self.assertFalse(lock_file.exists())
            write_lock_file(str(self.tree_dir))
            self.assertFalse(lock_file.exists())
        finally:
            db.close()

        self.assertFalse(lock_file.exists())

    def test_concurrent_sqlite_handles_open_and_commit_cleanly(self) -> None:
        """Two open SQLite instances share a tree without lock files and configure busy_timeout."""
        first = make_database("sqlite")
        first.load(str(self.tree_dir))
        second = make_database("sqlite")
        second.load(str(self.tree_dir))
        try:
            first.dbapi.execute("PRAGMA busy_timeout;")
            self.assertGreaterEqual(first.dbapi.fetchone()[0], 30000)

            with DbTxn("Add first fictional person", first) as txn:
                person_one = Person()
                person_one.set_gramps_id("I00001")
                first.add_person(person_one, txn)

            with DbTxn("Add second fictional person", second) as txn:
                person_two = Person()
                person_two.set_gramps_id("I00002")
                second.add_person(person_two, txn)

            self.assertFalse((self.tree_dir / "lock").exists())
        finally:
            second.close()
            first.close()

        verify = make_database("sqlite")
        verify.load(str(self.tree_dir))
        try:
            self.assertEqual(verify.get_number_of_people(), 2)
        finally:
            verify.close()

    def test_cli_and_utils_ignore_legacy_lock_file(self) -> None:
        """CLI manager, ArgHandler, CLIManager and db utils never refuse a legacy lock file."""
        init_db = make_database("sqlite")
        init_db.load(str(self.tree_dir))
        init_db.close()

        lock_file = self.tree_dir / "lock"
        lock_file.write_text("legacy@host", encoding="utf-8")

        manager = CLIDbManager.__new__(CLIDbManager)
        self.assertFalse(manager.is_locked(str(self.tree_dir)))
        self.assertEqual(
            manager.icon_values(str(self.tree_dir), None, False), (False, None)
        )

        summary = manager.get_dbdir_summary(str(self.tree_dir), "Fictional Tree")
        self.assertFalse(summary["Locked?"])
        self.assertNotIn("Unavailable", summary)

        lock_file.write_text("legacy@host", encoding="utf-8")
        handler = ArgHandler.__new__(ArgHandler)
        handler.dbman = manager
        handler._ArgHandler__error = Mock()
        self.assertTrue(handler.check_db(str(self.tree_dir)))
        handler._ArgHandler__error.assert_not_called()

        cli_manager = CLIManager.__new__(CLIManager)
        cli_manager._errordialog = Mock()
        cli_manager.db_loader = Mock()
        cli_manager.db_loader.read_file.return_value = True
        cli_manager._post_load_newdb = Mock()
        cli_manager._read_recent_file(str(self.tree_dir))
        cli_manager._errordialog.assert_not_called()
        cli_manager.db_loader.read_file.assert_called_once_with(
            str(self.tree_dir), None, None
        )

        old_db_path = config.get("database.path")
        config.set("database.path", str(self.db_root))
        try:
            self.assertEqual(
                lookup_family_tree("Fictional Tree"),
                (str(self.tree_dir), False, None, "sqlite"),
            )
            opened = open_database("Fictional Tree")
            self.assertIsNotNone(opened)
            opened.close()
        finally:
            config.set("database.path", old_db_path)
