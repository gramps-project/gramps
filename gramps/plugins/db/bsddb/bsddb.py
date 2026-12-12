#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2020 Paul Culley <paulr2787@gmail.com>
# Copyright (C) 2020 Nick Hall
# Copyright (C) 2024 Doug Blank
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
"""BSDDB upgrade module"""

# ------------------------------------------------------------------------
#
# Python Modules
#
# ------------------------------------------------------------------------
import io
import os
import pickle
import pickletools
import stat
from collections.abc import Callable
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NoReturn

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.dbconst import DBBACKEND, DBLOCKFN, DBMODE_W, NAME_FILE, SCHVERSFN
from gramps.gen.db.exceptions import (
    DbException,
    DbSupportedError,
    DbUpgradeRequiredError,
    DbVersionError,
)
from gramps.gen.db.utils import TreeCheck, check_sqlite_tree, get_dbid_from_path
from gramps.gen.lib import Researcher
from gramps.gen.updatecallback import UpdateCallback
from gramps.plugins.db.dbapi.sqlite import SQLite

_ = glocale.translation.gettext
_MINVERSION = 9
_DBVERSION = 19
_TABLES = {
    "person": "person",
    "family": "family",
    "event": "event",
    "place": "place",
    "repo": "repository",
    "source": "source",
    "citation": "citation",
    "media": "media",
    "note": "note",
    "tag": "tag",
    "meta_data": "metadata",
    "name_group": "name_group",
}
_INPUTS = (DBBACKEND, NAME_FILE, SCHVERSFN, *(name + ".db" for name in _TABLES))
_SIDECARS = ("sqlite.db-shm", "sqlite.db-wal", "sqlite.db-journal")
_Snapshot = dict[str, tuple[int, int, int, int, int]]


# -------------------------------------------------------------------------
#
# Legacy record reader
#
# -------------------------------------------------------------------------
class _LegacyRecord(pickle.Unpickler):
    """Read serialised values without importing classes from a legacy tree."""

    def find_class(self, module: str, name: str) -> Any:
        """Allow only historical set containers and byte strings."""
        if module in ("builtins", "__builtin__") and name in ("set", "frozenset"):
            return set if name == "set" else frozenset
        if (module, name) == ("_codecs", "encode"):
            return _legacy_bytes
        raise pickle.UnpicklingError(_("Unsupported object in the legacy tree."))


def _legacy_bytes(value: str, encoding: str) -> bytes:
    """Recover protocol 2 bytes without consulting external codecs."""
    if encoding != "latin1" or not isinstance(value, str):
        raise pickle.UnpicklingError(_("Invalid legacy byte string."))
    return value.encode("latin1")


def _decode_record(payload: bytes) -> Any:
    """Reject extension references which can bypass the class lookup hook."""
    for opcode, _argument, _position in pickletools.genops(payload):
        if opcode.name in ("EXT1", "EXT2", "EXT4"):
            raise pickle.UnpicklingError(_("Unsupported legacy extension."))
    return _LegacyRecord(io.BytesIO(payload), encoding="utf-8").load()


def _source_state(folder: Path, *, linked: bool = False) -> _Snapshot:
    """Identify the exact inputs and reject locks, redirection and collisions."""
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise DbException(_("The legacy tree must be a local directory."))
    protected = (
        (DBLOCKFN, *_SIDECARS) if linked else (DBLOCKFN, "sqlite.db", *_SIDECARS)
    )
    for filename in protected:
        try:
            (folder / filename).lstat()
        except FileNotFoundError:
            continue
        raise DbException(
            _("Close the legacy tree and check for existing SQLite files.")
        )
    state: _Snapshot = {}
    for filename in _INPUTS:
        try:
            info = (folder / filename).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise DbException(_("The legacy tree contains a redirected file."))
        state[filename] = (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    if "person.db" not in state or get_dbid_from_path(str(folder)) != "bsddb":
        raise DbException(_("The legacy tree is missing or its database type changed."))
    return state


def _publish(folder: Path, stage: Path, expected: _Snapshot) -> None:
    """Publish the closed database without replacing any existing tree data."""
    database = stage / "sqlite.db"
    target = folder / database.name
    marker = stage / DBBACKEND
    if check_sqlite_tree(str(stage)) != TreeCheck.OK or any(
        (stage / filename).exists() for filename in _SIDECARS
    ):
        raise DbException(_("The converted SQLite tree failed its storage check."))
    for path in (database, marker):
        path.chmod(0o600)
        with path.open("r+b") as stream:
            os.fsync(stream.fileno())
    if _source_state(folder) != expected:
        raise DbException(_("The legacy tree changed during conversion."))
    os.link(database, target)
    try:
        if _source_state(folder, linked=True) != expected or not target.samefile(
            database
        ):
            raise DbException(_("The legacy tree changed during conversion."))
        if DBBACKEND in expected:
            os.replace(marker, folder / DBBACKEND)
        else:
            os.link(marker, folder / DBBACKEND)
    except BaseException:
        if not target.is_symlink() and target.exists() and target.samefile(database):
            target.unlink()
        raise


# -------------------------------------------------------------------------
#
# DbBsddb
#
# -------------------------------------------------------------------------
class DbBsddb(SQLite):
    """Convert a closed Berkeley DB tree before reopening it as SQLite."""

    def load(
        self,
        directory: str | None = None,
        callback: Callable[..., Any] | None = None,
        mode: str = DBMODE_W,
        force_schema_upgrade: bool = False,
        *options: bool | str | None,
        force_bsddb_upgrade: bool = False,
        force_bsddb_downgrade: bool = False,
        force_python_upgrade: bool = False,
        update: bool = True,
        username: str | None = None,
        password: str | None = None,
        json_data: bool = False,
        dirname: str | None = None,
    ) -> NoReturn:
        """Accept historical BSDDB and generic load calls; reopen after conversion."""
        if directory is None:
            directory = dirname
        elif dirname is not None:
            raise TypeError(_("Specify only one database directory."))
        if not directory or len(options) > 7:
            raise TypeError(_("Invalid legacy database options."))
        if options:
            update = update and options[0 if len(options) <= 4 else 3] is True
            if len(options) == 4 and all(
                isinstance(flag, bool) for flag in options[:3]
            ):
                update = update and options[3] is True
        if not update or mode != DBMODE_W:
            raise DbException(_("Cannot upgrade a read-only tree."))
        if not force_schema_upgrade:
            raise DbSupportedError(_("BSDDB"))
        folder = Path(directory)
        expected = _source_state(folder)
        with TemporaryDirectory(dir=folder, prefix=".gramps-upgrade-") as temporary:
            stage = Path(temporary)
            (stage / DBBACKEND).write_text("sqlite", encoding="utf-8")
            super().load(temporary, json_data=False)
            try:
                version = self._copy_tree(folder, expected, UpdateCallback(callback))
            finally:
                self.close(update=False)
            upgraded = SQLite()
            upgraded.disable_signals()
            upgraded.load(temporary, callback=callback, force_schema_upgrade=True)
            try:
                if upgraded.get_schema_version() != self.VERSION[0]:
                    raise DbException(_("The legacy database upgrade did not finish."))
                self.upgrade_statistics = upgraded.upgrade_statistics
            finally:
                upgraded.close(update=False)
            _publish(folder, stage, expected)
        raise DbUpgradeRequiredError(version, self.VERSION[0])

    def _copy_tree(
        self, folder: Path, expected: _Snapshot, progress: UpdateCallback
    ) -> int:
        """Stream the original tables into a single rollback-capable transaction."""
        try:
            from berkeleydb.db import DB, DB_DUP, DB_HASH, DB_RDONLY
        except ImportError:
            try:
                from bsddb3.db import DB, DB_DUP, DB_HASH, DB_RDONLY
            except ImportError as error:
                raise DbException(
                    _("Berkeley DB support is required to convert this tree.")
                ) from error

        with ExitStack() as stack:
            tables = {}
            for name, destination in _TABLES.items():
                filename = name + ".db"
                if filename not in expected:
                    continue
                table = stack.enter_context(closing(DB()))
                if name == "name_group":
                    table.set_flags(DB_DUP)
                table.open(str(folder / filename), name, DB_HASH, DB_RDONLY)
                tables[destination] = table
            progress.set_total(sum(len(table) for table in tables.values()))
            version = None
            with self._atomic_write():
                for destination, table in tables.items():
                    with closing(table.cursor()) as cursor:
                        record = cursor.first()
                        while record is not None:
                            raw_key, payload = record
                            key = raw_key.decode("utf-8")
                            if destination == "name_group":
                                self.dbapi.execute(
                                    "INSERT INTO name_group (name, grouping) VALUES (?, ?)",
                                    [key, payload.decode("utf-8")],
                                )
                            elif destination == "metadata":
                                value = _decode_record(payload)
                                if key == "version":
                                    version = int(value) if value is not None else None
                                else:
                                    self._copy_setting(key, value)
                            else:
                                self.dbapi.execute(
                                    f"INSERT INTO {destination} (handle, blob_data) VALUES (?, ?)",
                                    [key, pickle.dumps(_decode_record(payload))],
                                )
                            progress.update()
                            record = cursor.next()
                if version is None:
                    version = (
                        int((folder / SCHVERSFN).read_text(encoding="ascii"))
                        if SCHVERSFN in expected
                        else 0
                    )
                if not _MINVERSION <= version <= _DBVERSION:
                    raise DbVersionError(version, _MINVERSION, _DBVERSION)
                self._set_metadata("version", version, use_txn=False)
            return version

    def _copy_setting(self, key: str, value: Any) -> None:
        """Adapt legacy metadata and retain every saved display format."""
        if value is None or key in ("surname_list", "pevent_names", "fevent_names"):
            return
        if key == "researcher":
            if len(value[0]) == 7:
                address = (value[0][0], "", *value[0][1:])
                value = (address, *value[1:])
            value = Researcher().unserialize(value)
        elif key == "name_formats":
            value = [(*entry, True) if len(entry) == 3 else entry for entry in value]
        elif key == "gender_stats":
            for name, counts in value.items():
                female, male, unknown = counts
                self.dbapi.execute(
                    "INSERT INTO gender_stats (given_name, female, male, unknown) VALUES (?, ?, ?, ?)",
                    [name, female, male, unknown],
                )
            return
        elif key == "default":
            key = "default-person-handle"
            if isinstance(value, bytes):
                value = value.decode("utf-8")
        elif key == "mediapath":
            key = "media-path"
        elif any(
            part in key for part in ("_names", "refs", "_roles", "rels", "_types")
        ):
            value = set(value)
        self._set_metadata(key, value, use_txn=False)
