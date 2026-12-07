#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2015-2016 Douglas S. Blank <doug.blank@gmail.com>
# Copyright (C) 2016-2017 Nick Hall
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

"""
Backend for SQLite database.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import logging
import json
import os
import re
import sqlite3
from typing import Dict, Any, Optional, List

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.dbconst import ARRAYSIZE
from gramps.plugins.db.dbapi.dbapi import DBAPI

_ = glocale.translation.gettext

sqlite3.paramstyle = "qmark"  # type: ignore[misc]

LOG = logging.getLogger(".sqlite")

# Database configuration
#
# Settings come from three places, each overriding the one before:
#
# 1. DEFAULT_DATABASE_CONFIG below. It sets no pragmas and turns no
#    options on, so a database behaves exactly as SQLite's own defaults
#    make it.
# 2. The GRAMPS_DATABASE_CONFIG environment variable, as JSON in the same
#    shape as the file, e.g. '{"pragmas": {"journal_mode": "WAL"}}'. This
#    lets a server (such as Gramps Web) choose settings for every tree it
#    opens without writing a file into each one.
# 3. A config.json file in the tree's own directory, for settings that
#    belong to one tree. It is only read, never created: without one, the
#    settings above apply.
#
# Pragmas are applied every time a tree is opened, which for a server can
# be every request, so only settings that are cheap to apply belong here.
# Nothing here rewrites the database file.
#
# Options:
#
# optimize_on_close: run "PRAGMA optimize" when closing a connection that
#    changed the database. This lets SQLite keep statistics that its query
#    planner then uses, which changes how queries run, so it is off unless
#    turned on with JSON true.
DEFAULT_DATABASE_CONFIG: Dict[str, Dict[str, Any]] = {
    "pragmas": {},
    "options": {"optimize_on_close": False},
}
DATABASE_CONFIG_ENV = "GRAMPS_DATABASE_CONFIG"
DATABASE_CONFIG_FILE = "config.json"

ALLOWED_PRAGMAS = {
    "journal_mode": {"DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF"},
    "synchronous": {"OFF", "NORMAL", "FULL", "EXTRA", "0", "1", "2", "3"},
    "busy_timeout": re.compile(r"^\d+$"),
    "cache_size": re.compile(r"^-?\d+$"),
    "temp_store": {"DEFAULT", "FILE", "MEMORY", "0", "1", "2"},
    "page_size": re.compile(r"^\d+$"),
    "mmap_size": re.compile(r"^\d+$"),
    "foreign_keys": {"ON", "OFF", "1", "0"},
    "auto_vacuum": {"NONE", "FULL", "INCREMENTAL", "0", "1", "2"},
    "journal_size_limit": re.compile(r"^-?\d+$"),
}

# These only take effect when the database file is new (has no tables
# yet): on an existing database they need a VACUUM, which rewrites the
# whole file, and page_size cannot change at all once the database is in
# WAL mode. They are applied first, before journal_mode, and skipped on an
# existing database.
NEW_DATABASE_PRAGMAS = ("page_size", "auto_vacuum")


# -------------------------------------------------------------------------
#
# SQLite class
#
# -------------------------------------------------------------------------
class SQLite(DBAPI):
    """
    SQLite interface.
    """

    def get_summary(self):
        """
        Return a dictionary of information about this database backend.
        """
        summary = super().get_summary()
        summary.update(
            {
                _("Database version"): sqlite3.sqlite_version,
                _("Database module location"): sqlite3.__file__,
            }
        )
        return summary

    def _initialize(self, directory, username, password):
        self._database_config = self._init_database_config(directory)
        if directory == ":memory:":
            path_to_db = ":memory:"
        else:
            path_to_db = os.path.join(directory, "sqlite.db")
        self.dbapi = Connection(
            path_to_db,
            pragmas=self.get_database_config("pragmas"),
            optimize_on_close=self.get_database_config("options", "optimize_on_close")
            is True,
        )

    def _init_database_config(self, directory: str) -> Dict[str, Dict[str, Any]]:
        """
        Return the database configuration for the tree in the given directory.

        Merges, section by section, the built-in defaults, the
        GRAMPS_DATABASE_CONFIG environment variable and the tree's own
        config.json, each overriding the one before. Nothing is written: a
        missing or unreadable source is skipped.
        """
        sources = [os.environ.get(DATABASE_CONFIG_ENV)]
        if directory != ":memory:":
            path = os.path.join(directory, DATABASE_CONFIG_FILE)
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as fp:
                        sources.append(fp.read())
                except OSError as err:
                    LOG.error("Could not read database config %s: %s", path, err)

        config: Dict[str, Dict[str, Any]] = {
            section: dict(values) for section, values in DEFAULT_DATABASE_CONFIG.items()
        }
        for source in sources:
            if not source:
                continue
            try:
                loaded = json.loads(source)
            except ValueError as err:
                LOG.error("Ignoring database config that is not valid JSON: %s", err)
                continue
            if not isinstance(loaded, dict):
                LOG.error("Ignoring database config that is not a JSON object")
                continue
            for section, values in loaded.items():
                if isinstance(values, dict):
                    config.setdefault(section, {}).update(values)
                else:
                    LOG.error(
                        "Ignoring database config section %r: not an object", section
                    )
        return config


# -------------------------------------------------------------------------
#
# Connection class
#
# -------------------------------------------------------------------------
class Connection:
    """
    The Sqlite class is an interface between the DBAPI class which is the Gramps
    backend for the DBAPI interface and the sqlite3 python module.
    """

    def __init__(
        self,
        *args,
        pragmas: Optional[Dict[str, str]] = None,
        optimize_on_close: bool = False,
        **kwargs,
    ):
        """
        Create a new Sqlite instance.

        This connects to a sqlite3 database and creates a cursor instance.

        :param args: arguments to be passed to the sqlite3 connect class at
                     creation.
        :type args: list
        :param pragmas: pragmas to apply to the connection, see
                        DEFAULT_DATABASE_CONFIG.
        :type pragmas: dict
        :param optimize_on_close: whether to run "PRAGMA optimize" when
                                  closing a connection that made changes.
        :type optimize_on_close: bool
        :param kwargs: arguments to be passed to the sqlite3 connect class at
                       creation.
        :type kwargs: list
        """
        self.log = logging.getLogger(".sqlite")
        self.__optimize_on_close = optimize_on_close
        self.__connection = sqlite3.connect(*args, **kwargs)

        if pragmas:
            self._apply_pragmas(pragmas)

        self.__cursor = self.__connection.cursor()
        self.__connection.create_function("regexp", 2, regexp)
        self.__collations: List[str] = []
        self.__tmap = str.maketrans("-.@=;", "_____")
        self.check_collation(glocale)

    def _apply_pragmas(self, pragmas: Dict[str, Any]) -> None:
        """
        Apply the configured pragmas to this connection.

        Pragmas that only work on a new database are applied first, and
        only when the database has no tables yet. The others are cheap to
        set on every open.
        """
        query = "SELECT COUNT(*) FROM sqlite_master"
        (table_count,) = self.__connection.execute(query).fetchone()
        is_new = table_count == 0
        # New-database pragmas first, then busy_timeout so that switching
        # the journal mode waits for other connections instead of failing.
        first = NEW_DATABASE_PRAGMAS + ("busy_timeout",)
        ordered = [key for key in first if key in pragmas] + [
            key for key in pragmas if key not in first
        ]
        for key in ordered:
            value = pragmas[key]
            if not self._is_valid_pragma(key, value):
                self.log.warning(
                    "Skipped unsafe or invalid PRAGMA: %s = %s", key, value
                )
                continue
            if key in NEW_DATABASE_PRAGMAS and not is_new:
                self.log.debug(
                    "Skipped PRAGMA %s: it only applies to a new database", key
                )
                continue
            self.__connection.execute(f"PRAGMA {key} = {value};")

    def _is_valid_pragma(self, key: str, value: str) -> bool:
        """
        Check to see if the key and value are valid.
        """
        if key not in ALLOWED_PRAGMAS:
            return False

        allowed = ALLOWED_PRAGMAS[key]
        if isinstance(allowed, set):
            return str(value).upper() in allowed
        elif isinstance(allowed, re.Pattern):
            return allowed.match(str(value)) is not None
        return False

    def check_collation(self, locale):
        """
        Checks that a collation exists and if not creates it.

        :param locale: Locale to be checked.
        :param type: A GrampsLocale object.
        """
        # PySQlite3 permits only ascii alphanumerics and underscores in
        # collation names so first translate any old-style Unicode locale
        # delimiters to underscores.
        collation = locale.get_collation().translate(self.__tmap)
        if collation not in self.__collations:
            self.__connection.create_collation(collation, locale.strcoll)
            self.__collations.append(collation)
        return collation

    def execute(self, *args, **kwargs):
        """
        Executes an SQL statement.

        :param args: arguments to be passed to the sqlite3 execute statement
        :type args: list
        :param kwargs: arguments to be passed to the sqlite3 execute statement
        :type kwargs: list
        """
        self.log.debug(args)
        self.__cursor.execute(*args, **kwargs)

    def fetchone(self):
        """
        Fetches the next row of a query result set, returning a single sequence,
        or None when no more data is available.
        """
        return self.__cursor.fetchone()

    def fetchall(self):
        """
        Fetches the next set of rows of a query result, returning a list. An
        empty list is returned when no more rows are available.
        """
        return self.__cursor.fetchall()

    def begin(self):
        """
        Start a transaction manually. This transactions usually persist until
        the next COMMIT or ROLLBACK command.
        """
        self.log.debug("BEGIN TRANSACTION;")
        self.execute("BEGIN TRANSACTION;")

    def commit(self):
        """
        Commit the current transaction.
        """
        self.log.debug("COMMIT;")
        self.__connection.commit()

    def rollback(self):
        """
        Roll back any changes to the database since the last call to commit().
        """
        self.log.debug("ROLLBACK;")
        self.__connection.rollback()

    def table_exists(self, table):
        """
        Test whether the specified SQL database table exists.

        :param table: table name to check.
        :type table: str
        :returns: True if the table exists, false otherwise.
        :rtype: bool
        """
        self.execute(
            "SELECT COUNT(*) "
            "FROM sqlite_master "
            f"WHERE type='table' AND name='{table}';"
        )
        return self.fetchone()[0] != 0

    def column_exists(self, table, column):
        """
        Test whether the specified SQL column exists in the specified table.

        :param table: table name to check.
        :type table: str
        :param column: column name to check.
        :type column: str
        :returns: True if the column exists, False otherwise.
        :rtype: bool
        """
        self.execute(
            "SELECT COUNT(*) "
            f"FROM pragma_table_info('{table}') "
            f"WHERE name = '{column}'"
        )
        return self.fetchone()[0] != 0

    def drop_column(self, table_name, column_name):
        # DROP COLUMN is available with Sqlite v 3.35.0, released 2021-03-12
        db_ver = sqlite3.sqlite_version.split(".")
        if int(db_ver[0]) == 3 and int(db_ver[1]) >= 35:
            self.execute(f"ALTER TABLE {table_name} DROP COLUMN {column_name};")

    def close(self):
        """
        Close the current database.
        """
        self.log.debug("closing database...")
        if self.__optimize_on_close and self.__connection.total_changes:
            # SQLite recommends this before closing a connection. It is
            # cheap, and only refreshes statistics that writes have made
            # stale, so read-only connections skip it.
            try:
                self.__connection.execute("PRAGMA optimize;")
            except sqlite3.Error as err:
                self.log.debug("PRAGMA optimize failed: %s", err)
        self.__connection.close()

    def cursor(self):
        """
        Return a new cursor.
        """
        return Cursor(self.__connection)


# -------------------------------------------------------------------------
#
# Cursor class
#
# -------------------------------------------------------------------------
class Cursor:
    """
    Exposes access to a SQLite cursor as an iterator
    """

    def __init__(self, connection):
        self.__connection = connection

    def __enter__(self):
        self.__cursor = self.__connection.cursor()
        self.__cursor.arraysize = ARRAYSIZE
        return self

    def __exit__(self, *args, **kwargs):
        self.__cursor.close()

    def execute(self, *args, **kwargs):
        """
        Executes an SQL statement.

        :param args: arguments to be passed to the sqlite3 execute statement
        :type args: list
        :param kwargs: arguments to be passed to the sqlite3 execute statement
        :type kwargs: list
        """
        self.__cursor.execute(*args, **kwargs)

    def fetchmany(self):
        """
        Fetches the next set of rows of a query result, returning a list. An
        empty list is returned when no more rows are available.
        """
        return self.__cursor.fetchmany()


def regexp(expr, value):
    """
    A user defined function that can be called from within an SQL statement.

    This function has two parameters.

    :param expr: pattern to look for.
    :type expr: str
    :param value: the string to search.
    :type value: list
    :returns: True if the expr exists within the value, false otherwise.
    :rtype: bool
    """
    return re.search(expr, value, re.MULTILINE) is not None
