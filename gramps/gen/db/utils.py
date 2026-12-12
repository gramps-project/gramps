#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
# Copyright (C) 2012       Doug Blank <doug.blank@gmail.com>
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
Database utilites
"""

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
import logging
import os
import sqlite3
import stat
from contextlib import closing
from enum import Enum
from pathlib import Path
from threading import Event as _CancellationEvent
from typing import TYPE_CHECKING

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from ..config import config
from ..const import PLUGINS_DIR, USER_PLUGINS
from ..lib import NameOriginType
from ..plug import BasePluginManager
from ..user import User
from .dbconst import DBBACKEND, DBLOCKFN, DBLOGNAME

if TYPE_CHECKING:
    from .generic import DbGeneric

_LOG = logging.getLogger(DBLOGNAME)


class TreeCheck(Enum):
    """Storage outcomes that contain no tree names, paths or record data."""

    OK = "ok"
    MISSING = "missing"
    UNSUPPORTED = "unsupported"
    UNRECOGNISED = "unrecognised"
    DAMAGED = "damaged"
    BUSY = "busy"
    CHANGED = "changed"
    CANCELLED = "cancelled"
    UNAVAILABLE = "unavailable"


def sqlite_readonly_uri(database: str | os.PathLike[str]) -> str:
    """Open the exact existing file, escaping URI delimiters and UNC roots."""
    uri = Path(database).absolute().as_uri()
    if not uri.startswith("file:///"):
        uri = uri.replace("file://", "file:////", 1)
    return uri + "?mode=ro"


def _storage_identity(path: Path) -> tuple[int, int, int, int]:
    """Identify a regular file without following redirected catalogue entries."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise OSError
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def check_sqlite_tree(
    directory: str, cancelled: _CancellationEvent | None = None
) -> TreeCheck:
    """Check SQLite storage without loading a plug-in or deserialising records."""
    if cancelled is None:
        cancelled = _CancellationEvent()
    if cancelled.is_set():
        return TreeCheck.CANCELLED
    folder = Path(directory)
    database = folder / "sqlite.db"
    marker = folder / DBBACKEND
    try:
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return TreeCheck.UNAVAILABLE
        backend = _storage_identity(marker)
        if backend[2] > 128 or get_dbid_from_path(directory) != "sqlite":
            return TreeCheck.UNSUPPORTED
        identity = _storage_identity(database)
        if not identity[2]:
            return TreeCheck.UNRECOGNISED
        with closing(
            sqlite3.connect(sqlite_readonly_uri(database), uri=True, timeout=0.25)
        ) as connection:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.set_progress_handler(cancelled.is_set, 1000)
            version = connection.execute("PRAGMA data_version").fetchone()
            tables = connection.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' "
                "AND name IN ('person', 'family', 'metadata', 'reference')"
            ).fetchone()
            if tables != (4,):
                return TreeCheck.UNRECOGNISED
            result = connection.execute("PRAGMA quick_check(1)").fetchall()
            if cancelled.is_set():
                return TreeCheck.CANCELLED
            if (
                version != connection.execute("PRAGMA data_version").fetchone()
                or identity != _storage_identity(database)
                or backend != _storage_identity(marker)
            ):
                return TreeCheck.CHANGED
            return TreeCheck.OK if result == [("ok",)] else TreeCheck.DAMAGED
    except FileNotFoundError:
        return TreeCheck.MISSING
    except sqlite3.Error as error:
        if cancelled.is_set():
            return TreeCheck.CANCELLED
        code = getattr(error, "sqlite_errorcode", 0) & 255
        busy_codes = (
            getattr(sqlite3, "SQLITE_BUSY", 5),
            getattr(sqlite3, "SQLITE_LOCKED", 6),
        )
        if code in busy_codes or str(error) == "database is locked":
            return TreeCheck.BUSY
        if code == getattr(sqlite3, "SQLITE_CORRUPT", 11):
            return TreeCheck.DAMAGED
        if (
            code == getattr(sqlite3, "SQLITE_NOTADB", 26)
            or str(error) == "file is not a database"
        ):
            return TreeCheck.UNRECOGNISED
        return TreeCheck.UNAVAILABLE
    except (OSError, ValueError):
        return TreeCheck.UNAVAILABLE


def make_database(plugin_id):
    """
    Make a database, given a plugin id.
    """
    pmgr = BasePluginManager.get_instance()
    pdata = pmgr.get_plugin(plugin_id)

    if not pdata:
        # This might happen if using gramps from outside, and
        # we haven't loaded plugins yet
        pmgr.reg_plugins(PLUGINS_DIR, None, None)
        pmgr.reg_plugins(USER_PLUGINS, None, None, load_on_reg=True)
        pdata = pmgr.get_plugin(plugin_id)

    if pdata:
        mod = pmgr.load_plugin(pdata)
        if mod:
            database = getattr(mod, pdata.databaseclass)
            db = database()
            if __debug__ and _LOG.isEnabledFor(logging.DEBUG):
                import inspect

                frame = inspect.currentframe()
                c_frame = frame.f_back
                c_code = c_frame.f_code
                _LOG.debug(
                    "Database class instance created Class:%s instance:%s. "
                    "Called from File %s, line %s, in %s",
                    db.__class__.__name__,
                    hex(id(db)),
                    c_code.co_filename,
                    c_frame.f_lineno,
                    c_code.co_name,
                )
            return db
        raise Exception(f"can't load database backend: '{plugin_id}'")
    raise Exception(f"no such database backend: '{plugin_id}'")


def open_database(dbname, force_unlock=False, callback=None):
    """
    Open a database by name and return the database.

    ``force_unlock`` is retained for compatibility; application-level database
    locking is disabled so databases always open directly.
    """
    data = lookup_family_tree(dbname)
    database = None
    if data:
        dbpath, _, _, backend = data
        database = make_database(backend)
        database.load(dbpath, callback=callback)
    return database


def lookup_family_tree(dbname):
    """
    Find a Family Tree given its name, and return properties.
    """
    dbdir = os.path.expanduser(config.get("database.path"))
    for dpath in os.listdir(dbdir):
        dirpath = os.path.join(dbdir, dpath)
        path_name = os.path.join(dirpath, "name.txt")
        if os.path.isfile(path_name):
            with open(path_name, "r", encoding="utf8") as file:
                name = file.readline().strip()
            if dbname == name:
                backend = get_dbid_from_path(dirpath)
                return (dirpath, False, None, backend)
    return None


def get_dbid_from_path(dirpath):
    """
    Return a database backend from a directory path.
    """
    dbid = "bsddb"
    dbid_path = os.path.join(dirpath, DBBACKEND)
    if os.path.isfile(dbid_path):
        with open(dbid_path, encoding="utf8") as file:
            dbid = file.read().strip()
    return dbid


def import_as_dict(
    filename: str,
    user: User,
    skp_imp_adds: bool = True,
    person_prefix: str | None = None,
    media_prefix: str | None = None,
    family_prefix: str | None = None,
    source_prefix: str | None = None,
    citation_prefix: str | None = None,
    place_prefix: str | None = None,
    event_prefix: str | None = None,
    repository_prefix: str | None = None,
    note_prefix: str | None = None,
    dnatest_prefix: str | None = None,
    dnamatch_prefix: str | None = None,
) -> "DbGeneric | None":
    """
    Import a genealogy file into a new in-memory database with custom ID prefixes.

    This function creates a temporary in-memory database, loads the specified
    genealogy file into it, and returns the populated database. All ID prefixes
    can be customized to support different ID formats.

    :param filename: Path to the genealogy file to import.
    :type filename: str
    :param user: User object for the database operation.
    :type user: User
    :param skp_imp_adds: Whether to skip import additions. Defaults to True.
    :type skp_imp_adds: bool
    :param person_prefix: Custom prefix format for Person IDs (e.g., 'I%05d').
        If None, uses the configured default.
    :type person_prefix: str | None
    :param media_prefix: Custom prefix format for Media IDs (e.g., 'O%05d').
        If None, uses the configured default.
    :type media_prefix: str | None
    :param family_prefix: Custom prefix format for Family IDs (e.g., 'F%05d').
        If None, uses the configured default.
    :type family_prefix: str | None
    :param source_prefix: Custom prefix format for Source IDs (e.g., 'S%05d').
        If None, uses the configured default.
    :type source_prefix: str | None
    :param citation_prefix: Custom prefix format for Citation IDs (e.g., 'C%05d').
        If None, uses the configured default.
    :type citation_prefix: str | None
    :param place_prefix: Custom prefix format for Place IDs (e.g., 'P%05d').
        If None, uses the configured default.
    :type place_prefix: str | None
    :param event_prefix: Custom prefix format for Event IDs (e.g., 'E%05d').
        If None, uses the configured default.
    :type event_prefix: str | None
    :param repository_prefix: Custom prefix format for Repository IDs (e.g., 'R%05d').
        If None, uses the configured default.
    :type repository_prefix: str | None
    :param note_prefix: Custom prefix format for Note IDs (e.g., 'N%05d').
        If None, uses the configured default.
    :type note_prefix: str | None
    :returns: In-memory database with imported data, or None if import failed.
    :rtype: DbGeneric | None
    """
    # Evaluate default prefixes at function call time, not module load time
    if person_prefix is None:
        person_prefix = config.get("preferences.iprefix")
    if media_prefix is None:
        media_prefix = config.get("preferences.oprefix")
    if family_prefix is None:
        family_prefix = config.get("preferences.fprefix")
    if source_prefix is None:
        source_prefix = config.get("preferences.sprefix")
    if citation_prefix is None:
        citation_prefix = config.get("preferences.cprefix")
    if place_prefix is None:
        place_prefix = config.get("preferences.pprefix")
    if event_prefix is None:
        event_prefix = config.get("preferences.eprefix")
    if repository_prefix is None:
        repository_prefix = config.get("preferences.rprefix")
    if note_prefix is None:
        note_prefix = config.get("preferences.nprefix")
    if dnatest_prefix is None:
        dnatest_prefix = config.get("preferences.tprefix")
    if dnamatch_prefix is None:
        dnamatch_prefix = config.get("preferences.mprefix")

    db = make_database("sqlite")
    db.load(":memory:")
    db.set_feature("skip-import-additions", skp_imp_adds)
    db.set_prefixes(
        person_prefix,
        media_prefix,
        family_prefix,
        source_prefix,
        citation_prefix,
        place_prefix,
        event_prefix,
        repository_prefix,
        note_prefix,
        dnatest_prefix,
        dnamatch_prefix,
    )
    try:
        if import_from_filename(db, filename, user):
            return db
    except BaseException:
        db.close(update=False)
        raise
    db.close(update=False)
    return None


def import_from_filename(db, filename, user):
    """
    Import a file into a database.
    """
    _, ext = os.path.splitext(os.path.basename(filename))
    extension = ext[1:].lower()
    pmgr = BasePluginManager.get_instance()
    import_list = pmgr.get_reg_importers()
    for pdata in import_list:
        if extension == pdata.extension:
            mod = pmgr.load_plugin(pdata)
            if not mod:
                return False
            import_function = getattr(mod, pdata.import_function)
            results = import_function(db, filename, user)
            return results is not None and results is not False
    return False


def find_surname_name(surname_list):
    """
    Create a surname-string to use for sort and index.

    All non pa/matronymic surnames are used in indexing.
    pa/matronymic not as they change for every generation!

    Returns a string.
    """
    if surname_list:
        surn = " ".join(
            [
                surname.surname
                for surname in surname_list
                if surname.origintype.value
                not in [NameOriginType.PATRONYMIC, NameOriginType.MATRONYMIC]
            ]
        )
    else:
        surn = ""
    return surn


def clear_lock_file(name):
    """
    Clear the lock file.
    """
    try:
        os.unlink(os.path.join(name, DBLOCKFN))
    except OSError:
        return


def write_lock_file(name):
    """
    Compatibility no-op: application-level database lock files are disabled.

    Retains directory creation when ``name`` does not yet exist so legacy
    callers keep working without creating a ``lock`` marker file.
    """
    if name and name != ":memory:" and not os.path.isdir(name):
        os.mkdir(name)
