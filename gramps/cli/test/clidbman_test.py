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

from email.message import Message
from io import BytesIO
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.response import addinfo

from gramps.cli.arghandler import ArgHandler
from gramps.cli.clidbman import CLIDbManager
from gramps.cli.grampscli import CLIManager
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.db.dbconst import DBMODE_R, PERSON_KEY
from gramps.gen.db.exceptions import DbVersionError, DbWriteFailure
from gramps.gen.db.utils import (
    TreeCheck,
    check_sqlite_tree,
    import_as_dict,
    lookup_family_tree,
    make_database,
    open_database,
    write_lock_file,
)
from gramps.gen.lib import Family, Person
from gramps.plugins.db.dbapi.sqlite import SQLite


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
        self.addCleanup(self.temporary.cleanup)
        self.db_root = Path(self.temporary.name, "grampsdb")
        self.db_root.mkdir()
        self.tree_dir = self.db_root / "tree01"
        self.tree_dir.mkdir()
        (self.tree_dir / "name.txt").write_text("Fictional Tree\n", encoding="utf-8")
        (self.tree_dir / "database.txt").write_text("sqlite", encoding="utf-8")

    def removal_manager(self) -> CLIDbManager:
        """Restrict the catalogue and all removal operations to this fixture."""
        self.addCleanup(config.set, "database.path", config.get("database.path"))
        config.set("database.path", str(self.db_root))
        return CLIDbManager(None)

    def test_removal_matches_the_whole_pattern_and_respects_decline(self) -> None:
        """Alternation must not silently select additional trees by prefix."""
        manager = self.removal_manager()
        user = Mock()
        other = self.db_root / "tree02"
        other.mkdir()
        (other / "name.txt").write_text("Fictional Tree Two", encoding="utf-8")
        nested = self.tree_dir / "archive" / "nested"
        nested.mkdir(parents=True)
        (nested / "history").write_bytes(b"fixture")
        user.prompt.return_value = False
        manager.remove_database("Fictional Tree|Third", user)
        user.prompt.assert_called_once()
        self.assertTrue(nested.exists())
        user.prompt.return_value = True
        manager.remove_database("Fictional Tree|Third", user)
        self.assertFalse(self.tree_dir.exists())
        self.assertTrue((other / "name.txt").exists())

    def test_removal_rechecks_name_and_open_tree_after_prompt(self) -> None:
        """A rename or opening the tree invalidates a pending confirmation."""
        manager = self.removal_manager()
        user = Mock()
        name = self.tree_dir / "name.txt"

        def cb_rename(*args: object, **kwargs: object) -> bool:
            """Simulate a second window renaming the tree before confirmation."""
            name.write_text("Updated tree", encoding="utf-8")
            return True

        user.prompt.side_effect = cb_rename
        with patch.object(CLIDbManager, "ERROR") as error:
            manager.remove_database("Fictional Tree", user)
            error.assert_called_once()
            self.assertTrue(name.exists())
            user.prompt.side_effect = None
            user.prompt.return_value = True
            manager.dbstate = Mock()
            manager.dbstate.db.get_save_path.return_value = str(self.tree_dir)
            manager.remove_database("Updated tree", user)
            self.assertEqual(error.call_count, 2)
        self.assertTrue(name.exists())

    def test_removal_rejects_redirects_before_unlinking(self) -> None:
        """Model a Windows reparse point without requiring link privileges."""
        manager = self.removal_manager()
        nested = self.tree_dir / "nested"
        nested.mkdir()
        original = Path.lstat
        for redirected in (self.tree_dir, self.tree_dir / "name.txt", nested):

            def cb_stat(path: Path) -> object:
                """Expose the redirection bit on one entry at a time."""
                info = original(path)
                if path == redirected:
                    return SimpleNamespace(
                        st_mode=info.st_mode,
                        st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                    )
                return info

            with (
                self.subTest(redirected=redirected.name),
                patch.object(Path, "lstat", cb_stat),
                patch.object(CLIDbManager, "ERROR") as error,
            ):
                manager.remove_database("Fictional Tree")
                error.assert_called_once()
                self.assertTrue((self.tree_dir / "name.txt").exists())
                self.assertTrue((self.tree_dir / "database.txt").exists())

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
        first = SQLite()
        first.load(str(self.tree_dir))
        second = make_database("sqlite")
        second.load(str(self.tree_dir))
        try:
            first.dbapi.execute("PRAGMA busy_timeout;")
            timeout = first.dbapi.fetchone()
            assert timeout is not None
            self.assertGreaterEqual(timeout[0], 30000)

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

    def test_undo_cannot_overwrite_a_newer_connection_edit(self) -> None:
        """Roll back the whole journal if another connection changed one row."""
        first = make_database("sqlite")
        first.load(str(self.tree_dir))
        self.addCleanup(first.close, update=False)
        second = make_database("sqlite")
        second.load(str(self.tree_dir))
        self.addCleanup(second.close, update=False)
        with DbTxn("Two fictional people", first) as transaction:
            handle = first.add_person(Person(), transaction)
            first.add_person(Person(), transaction)
        changed = second.get_person_from_handle(handle)
        changed.primary_name.set_first_name("Newer")
        with DbTxn("Independent edit", second) as transaction:
            second.commit_person(changed, transaction)
        with self.assertRaises(DbWriteFailure):
            first.undo()
        self.assertEqual(first.get_number_of_people(), 2)
        self.assertEqual(
            first.get_person_from_handle(handle).primary_name.first_name, "Newer"
        )
        self.assertEqual(first.undodb.undo_count, 1)
        self.assertEqual(first.undodb.redo_count, 0)
        self.assertTrue(second.undo())
        self.assertTrue(first.undo())
        self.assertEqual(first.get_number_of_people(), 0)

    def test_history_validates_persisted_identity_before_writing(self) -> None:
        """Reject a mismatched snapshot even if its cache still looks valid."""
        database = SQLite()
        database.load(str(self.tree_dir))
        self.addCleanup(database.close, update=False)
        person = Person()
        with DbTxn("Fictional identity", database) as transaction:
            handle = database.add_person(person, transaction)
            other = database.add_person(Person(), transaction)
        original = database.get_person_from_handle(handle).serialize()
        snapshot = database.serializer.object_to_data(person)
        snapshot["handle"] = other
        with self.assertRaises(DbWriteFailure):
            database.undo_data(snapshot, handle, PERSON_KEY)
        family = Family()
        family.set_handle(handle)
        with self.assertRaises(ValueError):
            database.undo_data(
                database.serializer.object_to_data(family), handle, PERSON_KEY
            )
        self.assertEqual(database.get_person_from_handle(handle).serialize(), original)
        self.assertTrue(database.undo())
        self.assertTrue(database.redo())
        self.assertEqual(database.get_person_from_handle(handle).serialize(), original)

    def test_read_only_tree_cannot_write_or_clear_a_marker(self) -> None:
        """Enforce read-only access for tree writes and URI characters."""
        directory = self.db_root / "Fictional %23 # tree"
        directory.mkdir()
        writer = make_database("sqlite")
        writer.load(str(directory))
        writer.close()
        marker = directory / "lock"
        marker.write_bytes(b"legacy")
        database = directory / "sqlite.db"
        original = database.read_bytes()
        reader = make_database("sqlite")
        reader.load(str(directory), mode=DBMODE_R)
        try:
            self.assertEqual(reader.get_number_of_people(), 0)
            with self.assertRaises(sqlite3.OperationalError):
                with DbTxn("Read only", reader) as txn:
                    reader.add_person(Person(), txn)
            self.assertIsNone(reader.transaction)
        finally:
            reader.close()
        self.assertEqual(database.read_bytes(), original)
        self.assertEqual(marker.read_bytes(), b"legacy")

    def test_read_only_open_does_not_create_a_missing_tree(self) -> None:
        """A missing database is not an invitation to create a new schema."""
        reader = make_database("sqlite")
        with self.assertRaises(sqlite3.OperationalError):
            reader.load(str(self.tree_dir), mode=DBMODE_R)
        self.assertFalse((self.tree_dir / "sqlite.db").exists())
        manager = CLIDbManager.__new__(CLIDbManager)
        summary = manager.get_dbdir_summary(str(self.tree_dir), "Missing tree")
        self.assertIn("Unavailable", summary)
        self.assertFalse((self.tree_dir / "sqlite.db").exists())

    def test_busy_begin_preserves_batch_state_and_allows_retry(self) -> None:
        """A second writer cannot take ownership before BEGIN succeeds."""
        tree = SQLite()
        tree.load(str(self.tree_dir))
        self.addCleanup(tree.close, update=False)
        tree.dbapi.execute("PRAGMA busy_timeout=0")
        other = sqlite3.connect(self.tree_dir / "sqlite.db", timeout=0)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        with self.assertRaises(sqlite3.OperationalError):
            with DbTxn("Blocked batch", tree, batch=True):
                self.fail("Failed BEGIN entered the body")
        self.assertIsNone(tree.transaction)
        self.assertTrue(tree.abort_possible)
        other.rollback()
        with DbTxn("Fresh edit", tree) as txn:
            tree.add_person(Person(), txn)
        self.assertEqual(tree.get_number_of_people(), 1)

    def test_busy_commit_rolls_back_without_publishing_or_leaking_undo(self) -> None:
        """An active reader blocks COMMIT, not BEGIN, in rollback journal mode."""
        tree = SQLite()
        tree.load(str(self.tree_dir))
        self.addCleanup(tree.close, update=False)
        tree.dbapi.execute("PRAGMA journal_mode=DELETE")
        tree.dbapi.fetchone()
        tree.dbapi.execute("PRAGMA busy_timeout=0")
        other = sqlite3.connect(self.tree_dir / "sqlite.db", timeout=0)
        self.addCleanup(other.close)
        with DbTxn("Earlier edit", tree) as txn:
            tree.add_person(Person(), txn)
        previous = len(tree.get_undodb())
        notify = Mock()
        tree.connect("person-add", lambda handles: notify(handles))
        other.execute("BEGIN")
        other.execute("SELECT count(*) FROM person").fetchone()
        for attempt in range(3):
            with self.assertRaises(sqlite3.OperationalError):
                with DbTxn(f"Blocked save {attempt}", tree) as txn:
                    person = Person()
                    person.primary_name.set_first_name("Fictional")
                    tree.add_person(person, txn)
            self.assertIsNone(tree.transaction)
            self.assertEqual(tree.get_number_of_people(), 1)
            self.assertNotIn("Fictional", tree.genderStats.stats)
            self.assertEqual(len(tree.get_undodb()), previous)
            self.assertEqual(tree.has_changed, 1)
            notify.assert_not_called()
        other.rollback()
        with DbTxn("Fresh edit", tree) as txn:
            tree.add_person(Person(), txn)
        notify.assert_called_once()
        self.assertEqual(other.execute("SELECT count(*) FROM person").fetchone()[0], 2)
        tree.undo()
        tree.undo()
        self.assertEqual(tree.get_number_of_people(), 0)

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
        self.assertEqual(lock_file.read_text(encoding="utf-8"), "legacy@host")

        lock_file.write_text("legacy@host", encoding="utf-8")
        handler = ArgHandler.__new__(ArgHandler)
        handler.dbman = manager
        with patch.object(handler, "_ArgHandler__error") as error:
            self.assertTrue(handler.check_db(str(self.tree_dir)))
            error.assert_not_called()

        cli_manager = CLIManager.__new__(CLIManager)
        cli_manager.db_loader = Mock()
        cli_manager.db_loader.read_file.return_value = True
        with (
            patch.object(cli_manager, "_errordialog") as dialog,
            patch.object(cli_manager, "_post_load_newdb"),
        ):
            cli_manager._read_recent_file(str(self.tree_dir))
            dialog.assert_not_called()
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
            if opened is None:
                self.fail("The fictional database was not opened")
            opened.close()
        finally:
            config.set("database.path", old_db_path)

    def test_metadata_save_is_atomic_and_retryable(self) -> None:
        """A late failure cannot persist an earlier part of a close or mark success."""
        tree = SQLite()
        tree.load(str(self.tree_dir))
        self.addCleanup(tree.close, update=False)
        before = tree._get_metadata("cmap_index")
        tree.cmap_index = before + 17
        write_setting = tree._write_setting

        def fail_late(key: str, value: object) -> None:
            """Interrupt the settings write after the changed counter."""
            if key == "mmap_index":
                raise OSError("Fictional full disk")
            write_setting(key, value)

        with patch.object(tree, "_write_setting", side_effect=fail_late):
            with self.assertRaises(OSError):
                tree.close()
        self.assertTrue(tree.is_open())
        self.assertEqual(tree._get_metadata("cmap_index"), before)
        self.assertFalse((self.tree_dir / "meta_data.db").exists())
        with patch.object(tree.dbapi, "commit", wraps=tree.dbapi.commit) as commit:
            tree._set_all_metadata()
        commit.assert_called_once()
        self.assertEqual(tree._get_metadata("cmap_index"), before + 17)

    def test_storage_check_never_creates_files_or_opens_records(self) -> None:
        """Only report on the SQLite file, not ancestry, privacy or backup quality."""
        directory = str(self.tree_dir)
        self.assertIs(check_sqlite_tree(directory), TreeCheck.MISSING)
        self.assertFalse((self.tree_dir / "sqlite.db").exists())
        tree = make_database("sqlite")
        tree.load(directory)
        tree.close()
        original = {path.name: path.read_bytes() for path in self.tree_dir.iterdir()}
        with patch("gramps.gen.db.utils.make_database") as load:
            self.assertIs(check_sqlite_tree(directory), TreeCheck.OK)
            load.assert_not_called()
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.tree_dir.iterdir()}, original
        )
        cancel = Event()
        cancel.set()
        self.assertIs(check_sqlite_tree(directory, cancel), TreeCheck.CANCELLED)
        other = sqlite3.connect(self.tree_dir / "sqlite.db", timeout=0)
        try:
            other.execute("BEGIN EXCLUSIVE")
            self.assertIs(check_sqlite_tree(directory), TreeCheck.BUSY)
        finally:
            other.close()
        self.assertIs(check_sqlite_tree(directory), TreeCheck.OK)

    def test_storage_check_rejects_unrelated_and_invalid_files(self) -> None:
        """A valid unrelated SQLite file is not a healthy Gramps tree."""
        directory = str(self.tree_dir)
        path = self.tree_dir / "sqlite.db"
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE fictional (entry TEXT)")
        finally:
            connection.close()
        self.assertIs(check_sqlite_tree(directory), TreeCheck.UNRECOGNISED)
        path.write_bytes(b"Fictional unreadable file")
        self.assertIs(check_sqlite_tree(directory), TreeCheck.UNRECOGNISED)
        (self.tree_dir / "database.txt").write_text("other", encoding="utf-8")
        self.assertIs(check_sqlite_tree(directory), TreeCheck.UNSUPPORTED)

    def test_future_schema_rejected_without_downgrading_version(self) -> None:
        """Closing a refused newer tree must not overwrite its version number."""
        tree = make_database("sqlite")
        tree.load(str(self.tree_dir))
        tree.set_schema_version(tree.VERSION[0] + 1)
        tree.close(update=False)
        database = self.tree_dir / "sqlite.db"
        original = database.read_bytes()
        with self.assertRaises(DbVersionError):
            tree.load(str(self.tree_dir))
        self.assertFalse(tree.is_open())
        self.assertEqual(database.read_bytes(), original)

    def test_failed_memory_import_does_not_return_an_empty_database(self) -> None:
        """Release the transient database on both rejection and importer errors."""
        manager = Mock()
        manager.get_reg_importers.return_value = [
            Mock(extension="fictional", import_function="read")
        ]
        importer = manager.load_plugin.return_value.read
        with (
            patch("gramps.gen.db.utils.make_database") as make,
            patch(
                "gramps.gen.db.utils.BasePluginManager.get_instance",
                return_value=manager,
            ),
        ):
            importer.return_value = False
            self.assertIsNone(import_as_dict("input.fictional", Mock()))
            make.return_value.close.assert_called_once_with(update=False)
            make.reset_mock()
            importer.side_effect = OSError("Fictional import error")
            with self.assertRaises(OSError):
                import_as_dict("input.fictional", Mock())
            make.return_value.close.assert_called_once_with(update=False)

    def test_memory_import_releases_database_on_configuration_error(self) -> None:
        """Do not leak an open connection if initialising an import fails."""
        for operation in ("set_feature", "set_prefixes"):
            with (
                self.subTest(operation=operation),
                patch("gramps.gen.db.utils.make_database") as make,
            ):
                getattr(make.return_value, operation).side_effect = ValueError(
                    operation
                )
                with self.assertRaisesRegex(ValueError, operation):
                    import_as_dict("input.fictional", Mock())
                make.return_value.close.assert_called_once_with(update=False)

    def test_downloaded_import_preserves_bytes_and_cleans_up_on_failure(self) -> None:
        """A failing plug-in must not keep a database or downloaded file open."""
        manager = CLIDbManager.__new__(CLIDbManager)
        user = Mock()
        database = Mock()
        data = b"\xff\x00\r\nFictional record"
        headers = Message()
        headers["Content-Length"] = str(len(data))
        response = addinfo(BytesIO(data), headers)
        paths: list[Path] = []

        def fail_import(target: object, path: str, owner: object) -> None:
            """Check that the complete file is closed before the plug-in reads it."""
            paths.append(Path(path))
            self.assertIs(target, database)
            self.assertIs(owner, user)
            self.assertEqual(paths[0].read_bytes(), data)
            raise OSError("Fictional import failure")

        plugin = Mock()
        plugin.get_extension.return_value = "gpkg"
        plugin.get_import_function.return_value = fail_import
        with (
            patch.object(
                manager,
                "_create_new_db",
                return_value=(str(self.tree_dir), "Fictional"),
            ),
            patch.object(manager, "_CLIDbManager__start_cursor") as start_cursor,
            patch.object(manager, "_CLIDbManager__end_cursor") as end_cursor,
            patch("gramps.cli.clidbman.BasePluginManager.get_instance") as plugins,
            patch("gramps.cli.clidbman.make_database", return_value=database),
            patch("gramps.cli.clidbman.open_resource", return_value=response),
        ):
            plugins.return_value.get_import_plugins.return_value = [plugin]
            with self.assertRaisesRegex(OSError, "Fictional import failure"):
                manager.import_new_db("https://example.invalid/tree.gpkg", user)
        self.assertTrue(response.closed)
        self.assertFalse(paths[0].exists())
        database.close.assert_called_once()
        start_cursor.assert_called_once()
        end_cursor.assert_called_once()

    def test_short_download_never_creates_a_tree(self) -> None:
        """Reject incomplete transfers and avoid fetching unsupported extensions."""
        manager = CLIDbManager.__new__(CLIDbManager)
        user = Mock()
        headers = Message()
        headers["Content-Length"] = "80"
        response = addinfo(BytesIO(b"short"), headers)
        plugin = Mock()
        plugin.get_extension.return_value = "ged"
        with (
            patch.object(manager, "_create_new_db") as create,
            patch("gramps.cli.clidbman.BasePluginManager.get_instance") as plugins,
            patch("gramps.cli.clidbman.open_resource", return_value=response) as fetch,
        ):
            plugins.return_value.get_import_plugins.return_value = [plugin]
            for suffix in ("unknown", "ged"):
                result = manager.import_new_db(
                    f"https://example.invalid/in.{suffix}", user
                )
                self.assertEqual(result, (None, None))
        fetch.assert_called_once_with("https://example.invalid/in.ged", timeout=30)
        create.assert_not_called()
        user.notify_error.assert_called_once()
        self.assertTrue(response.closed)
