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
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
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
from ..const import GRAMPS_LOCALE as glocale, PLUGINS_DIR, USER_PLUGINS
from ..lib import NameOriginType, Surname
from ..plug import BasePluginManager
from ..user import UserBase
from .dbconst import DBBACKEND, DBLOCKFN, DBLOGNAME, NAME_FILE

if TYPE_CHECKING:
    from .generic import DbGeneric

_LOG = logging.getLogger(DBLOGNAME)
_ = glocale.translation.gettext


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
        raise OSError(_("Expected a regular Family Tree file, not a redirected entry."))
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _directory_identity(path: Path) -> tuple[int, int]:
    """Require a direct directory, not a link, junction or mounted subtree."""
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or os.path.ismount(path)
    ):
        raise OSError(_("The Family Tree folder is not a local, direct folder."))
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class TreeRemoval:
    """Bind a removal decision to one catalogue entry, not a mutable row."""

    folder: Path
    parent_id: tuple[int, int]
    folder_id: tuple[int, int]
    marker_id: tuple[int, int, int, int] | None
    name: str | None

    @classmethod
    def capture(cls, directory: str | Path) -> "TreeRemoval":
        """Identify the folder and its name without following redirected entries."""
        root = Path(config.get("database.path")).expanduser().absolute()
        folder = Path(directory).absolute()
        if folder.parent != root or folder.name in ("", ".", ".."):
            raise OSError(_("The selected folder is outside the Family Tree list."))
        parent_id = _directory_identity(root)
        folder_id = _directory_identity(folder)
        marker = folder / NAME_FILE
        try:
            marker_id = _storage_identity(marker)
        except FileNotFoundError:
            return cls(folder, parent_id, folder_id, None, None)
        with marker.open(encoding="utf-8") as stream:
            name = stream.readline().strip()
        return cls(folder, parent_id, folder_id, marker_id, name)

    def verify(self) -> None:
        """Refuse a replaced folder, changed catalogue or renamed tree."""
        if self != self.capture(self.folder):
            raise OSError(_("The selected Family Tree has changed. Select it again."))

    def member_identity(self, filename: str) -> tuple[int, int, int, int]:
        """Identify a direct, regular file belonging to the confirmed tree."""
        self.verify()
        if not self.name or Path(filename).name != filename:
            raise OSError(_("Invalid Family Tree file."))
        return _storage_identity(self.folder / filename)

    def finish_empty_retry(self, original: "TreeRemoval") -> None:
        """Retry only the last rmdir; never unlink new or unidentified files."""
        self.verify()
        if (
            self.marker_id is not None
            or not original.name
            or self.folder != original.folder
            or self.parent_id != original.parent_id
            or self.folder_id != original.folder_id
        ):
            raise OSError(_("The selected Family Tree has changed. Select it again."))
        os.rmdir(self.folder)

    def remove(self) -> None:
        """Inspect every entry before removal and recheck identities before use."""
        self.verify()
        if not self.name or self.marker_id is None:
            raise OSError(_("Cannot identify the selected Family Tree."))
        directories = {self.folder: self.folder_id}
        files: dict[Path, tuple[int, int, int, int]] = {}

        def cb_walk_error(error: OSError) -> None:
            """Do not remove anything from an incompletely inspected tree."""
            raise error

        def check_directory(path: Path) -> None:
            """Check all parents so a replacement cannot redirect a child path."""
            while path != self.folder.parent:
                if (
                    path not in directories
                    or _directory_identity(path) != directories[path]
                ):
                    raise OSError(_("A Family Tree subfolder changed during removal."))
                path = path.parent
            if _directory_identity(path) != self.parent_id:
                raise OSError(_("The Family Tree list changed during removal."))

        for current, children, names in os.walk(
            self.folder, topdown=True, onerror=cb_walk_error
        ):
            directory = Path(current)
            check_directory(directory)
            for child in children:
                path = directory / child
                directories[path] = _directory_identity(path)
            for filename in names:
                path = directory / filename
                files[path] = _storage_identity(path)
        self.verify()
        marker = self.folder / NAME_FILE
        for path, identity in files.items():
            if path == marker:
                continue
            check_directory(path.parent)
            if _storage_identity(path) != identity:
                raise OSError(_("A Family Tree file changed during removal."))
            os.unlink(path)
        for path in reversed(directories):
            check_directory(path)
            if path == self.folder:
                self.verify()
                os.unlink(marker)
            os.rmdir(path)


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


def make_database(plugin_id: str) -> "DbGeneric":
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
            database: Callable[[], DbGeneric] = getattr(mod, pdata.databaseclass)
            db = database()
            _LOG.debug(
                "Database class instance created Class:%s instance:%s",
                db.__class__.__name__,
                hex(id(db)),
                stacklevel=2,
            )
            return db
        raise Exception(f"can't load database backend: '{plugin_id}'")
    raise Exception(f"no such database backend: '{plugin_id}'")


def open_database(
    dbname: str,
    force_unlock: bool = False,
    callback: Callable[..., object] | None = None,
) -> "DbGeneric | None":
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


def lookup_family_tree(dbname: str) -> tuple[str, bool, None, str] | None:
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


def get_dbid_from_path(dirpath: str | os.PathLike[str]) -> str:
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
    user: UserBase,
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
    :type user: UserBase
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
    :returns: An open database owned by the caller, or None on rejection.
        Call ``close(update=False)`` after consuming the imported records.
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
    try:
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
        if import_from_filename(db, filename, user):
            return db
    except BaseException:
        db.close(update=False)
        raise
    db.close(update=False)
    return None


def import_from_filename(db: "DbGeneric", filename: str, user: UserBase) -> bool:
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


def find_surname_name(surname_list: Iterable[Surname] | None) -> str:
    """
    Create a surname-string to use for sort and index.

    All non pa/matronymic surnames are used in indexing.
    pa/matronymic not as they change for every generation!

    Returns a string.
    """
    excluded = (NameOriginType.PATRONYMIC, NameOriginType.MATRONYMIC)
    return " ".join(
        surname.surname
        for surname in surname_list or ()
        if surname.origintype.value not in excluded
    )


def clear_lock_file(name: str | os.PathLike[str]) -> None:
    """
    Clear the lock file.
    """
    try:
        os.unlink(os.path.join(name, DBLOCKFN))
    except OSError:
        return


def write_lock_file(name: str | os.PathLike[str]) -> None:
    """
    Compatibility no-op: application-level database lock files are disabled.

    Retains directory creation when ``name`` does not yet exist so legacy
    callers keep working without creating a ``lock`` marker file.
    """
    if name and name != ":memory:" and not os.path.isdir(name):
        os.mkdir(name)
