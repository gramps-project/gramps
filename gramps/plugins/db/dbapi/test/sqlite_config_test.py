#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Douglas S. Blank <doug.blank@gmail.com>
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"""Tests for the SQLite backend's database configuration (pragmas)."""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from gramps.gen.db import DbTxn
from gramps.gen.db.dbconst import DBMODE_R, DBMODE_W
from gramps.gen.db.utils import make_database
from gramps.gen.lib import Person
from gramps.plugins.db.dbapi.sqlite import DATABASE_CONFIG_ENV, DATABASE_CONFIG_FILE


class SQLiteConfigTest(unittest.TestCase):
    """Where settings come from, and what opening a tree does to it."""

    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.db_path = os.path.join(self.directory, "sqlite.db")
        env = {k: v for k, v in os.environ.items() if k != DATABASE_CONFIG_ENV}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.directory)

    def open_tree(self, mode=DBMODE_W):
        db = make_database("sqlite")
        db.load(self.directory, mode=mode)
        return db

    def pragma(self, name):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(f"PRAGMA {name}").fetchone()[0]

    def write_config(self, config):
        with open(
            os.path.join(self.directory, DATABASE_CONFIG_FILE), "w", encoding="utf-8"
        ) as fp:
            json.dump(config, fp)

    def statements_on_close_after_edit(self):
        """Open the tree, change it, close it; return the SQL run by close."""
        db = self.open_tree()
        with DbTxn("test", db) as trans:
            person = Person()
            person.set_gender(Person.MALE)
            db.add_person(person, trans)
        statements = []
        # pylint: disable=protected-access
        db.dbapi._Connection__connection.set_trace_callback(statements.append)
        db.close()
        return statements

    def test_optimize_off_by_default(self):
        """Closing after changes doesn't run PRAGMA optimize unless asked to."""
        statements = self.statements_on_close_after_edit()
        self.assertNotIn("PRAGMA optimize;", statements)

    def test_optimize_on_close_option(self):
        """optimize_on_close turns it on."""
        self.write_config({"options": {"optimize_on_close": True}})
        statements = self.statements_on_close_after_edit()
        self.assertIn("PRAGMA optimize;", statements)

    def test_optimize_option_needs_json_true(self):
        """Only JSON true turns it on; the string "false" must not."""
        self.write_config({"options": {"optimize_on_close": "false"}})
        statements = self.statements_on_close_after_edit()
        self.assertNotIn("PRAGMA optimize;", statements)

    def test_defaults_change_nothing(self):
        """Without any configuration, SQLite's own defaults apply."""
        db = self.open_tree()
        db.close()
        self.assertEqual(self.pragma("journal_mode"), "delete")

    def test_no_config_file_written(self):
        """Opening a tree never creates a config file."""
        db = self.open_tree()
        db.close()
        self.assertFalse(
            os.path.exists(os.path.join(self.directory, DATABASE_CONFIG_FILE))
        )

    def test_environment_variable(self):
        """A server can choose settings for every tree it opens."""
        os.environ[DATABASE_CONFIG_ENV] = json.dumps(
            {"pragmas": {"journal_mode": "WAL"}}
        )
        db = self.open_tree()
        db.close()
        self.assertEqual(self.pragma("journal_mode"), "wal")

    def test_tree_file_overrides_environment(self):
        """A tree's own config.json wins over the server-wide setting."""
        os.environ[DATABASE_CONFIG_ENV] = json.dumps(
            {"pragmas": {"journal_mode": "WAL"}}
        )
        self.write_config({"pragmas": {"journal_mode": "TRUNCATE"}})
        db = self.open_tree()
        # Unlike WAL, TRUNCATE is not stored in the file, so read it from
        # the tree's own connection.
        db.dbapi.execute("PRAGMA journal_mode")
        mode = db.dbapi.fetchone()[0]
        db.close()
        self.assertEqual(mode, "truncate")

    def test_settings_merge(self):
        """Each source only overrides the pragmas it names."""
        os.environ[DATABASE_CONFIG_ENV] = json.dumps(
            {"pragmas": {"journal_mode": "WAL", "busy_timeout": "1234"}}
        )
        self.write_config({"pragmas": {"cache_size": "-2000"}})
        db = self.open_tree()
        self.assertEqual(
            db.get_database_config("pragmas"),
            {"journal_mode": "WAL", "busy_timeout": "1234", "cache_size": "-2000"},
        )
        db.close()

    def test_invalid_json_is_ignored(self):
        """A broken config file doesn't stop the tree from opening."""
        with open(
            os.path.join(self.directory, DATABASE_CONFIG_FILE), "w", encoding="utf-8"
        ) as fp:
            fp.write("{not json")
        db = self.open_tree()
        db.close()
        self.assertEqual(self.pragma("journal_mode"), "delete")

    def test_invalid_pragma_is_skipped(self):
        """Unknown pragmas and bad values are not executed."""
        self.write_config(
            {
                "pragmas": {
                    "journal_mode": "WAL; DROP TABLE person",
                    "writable_schema": "ON",
                    "busy_timeout": "-5",
                }
            }
        )
        db = self.open_tree()
        db.close()
        self.assertEqual(self.pragma("journal_mode"), "delete")

    def test_new_database_pragmas(self):
        """page_size applies to a new tree, even with WAL requested."""
        self.write_config({"pragmas": {"journal_mode": "WAL", "page_size": "8192"}})
        db = self.open_tree()
        db.close()
        self.assertEqual(self.pragma("page_size"), 8192)
        self.assertEqual(self.pragma("journal_mode"), "wal")

    def test_new_database_pragmas_skipped_on_existing(self):
        """An existing tree is not rewritten to change its page size."""
        db = self.open_tree()
        db.close()
        before = self.pragma("page_size")
        self.write_config({"pragmas": {"page_size": str(before * 2)}})
        db = self.open_tree()
        db.close()
        self.assertEqual(self.pragma("page_size"), before)

    def test_open_while_another_connection_writes(self):
        """Opening a tree works while another connection is writing to it,
        as happens on a server when one request opens the tree during
        another's import or edit. Opening must not rewrite the file."""
        self.write_config({"pragmas": {"journal_mode": "WAL", "busy_timeout": "100"}})
        db = self.open_tree()
        db.close()
        writer = sqlite3.connect(self.db_path, isolation_level=None)
        try:
            writer.execute("BEGIN IMMEDIATE")
            db = self.open_tree(mode=DBMODE_R)
            db.get_number_of_people()
            db.close()
        finally:
            writer.execute("ROLLBACK")
            writer.close()

    def test_open_does_not_rewrite_database(self):
        """Opening an existing tree writes nothing to the database file."""
        self.write_config({"pragmas": {"journal_mode": "WAL"}})
        db = self.open_tree()
        db.close()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = os.path.getmtime(self.db_path), os.path.getsize(self.db_path)
        db = self.open_tree(mode=DBMODE_R)
        db.close()
        wal = self.db_path + "-wal"
        self.assertEqual(
            (os.path.getmtime(self.db_path), os.path.getsize(self.db_path)), before
        )
        self.assertFalse(os.path.exists(wal) and os.path.getsize(wal) > 0)


if __name__ == "__main__":
    unittest.main()
