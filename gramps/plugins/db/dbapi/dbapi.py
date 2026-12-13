#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2015-2016,2024 Douglas S. Blank <doug.blank@gmail.com>
# Copyright (C) 2016-2017      Nick Hall
# Copyright (C) 2026           Gabriel Rios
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
Database API interface
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import copy
import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.db.dbconst import (
    DBLOGNAME,
    DNAMATCH_KEY,
    KEY_TO_CLASS_MAP,
    KEY_TO_NAME_MAP,
    PERSON_KEY,
    REFERENCE_KEY,
    TXNADD,
    TXNDEL,
    TXNUPD,
)
from gramps.gen.db.generic import DbGeneric, DbGenericUndo
from gramps.gen.lib import (
    Citation,
    DNAMatch,
    DNATest,
    Event,
    Family,
    FamilySearchSync,
    Media,
    Note,
    Person,
    Place,
    Repository,
    Source,
    Tag,
)
from gramps.gen.lib.genderstats import GenderStats
from gramps.gen.lib.tableobj import TableObject
from gramps.gen.updatecallback import UpdateCallback

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError
from gramps.gen.db.exceptions import DbException, DbWriteFailure
from gramps.gen.types import (
    AnyHandle,
    CitationHandle,
    DNAMatchHandle,
    DNATestHandle,
    EventHandle,
    FamilyHandle,
    MediaHandle,
    NoteHandle,
    PersonHandle,
    PlaceHandle,
    RepositoryHandle,
    SourceHandle,
    TagHandle,
)
from gramps.gen.utils.grampslocale import GrampsLocale

if TYPE_CHECKING:
    from .sqlite import Connection

LOG = logging.getLogger(".dbapi")
_LOG = logging.getLogger(DBLOGNAME)

_ = glocale.translation.gettext


def count_from_row(row: Sequence[object] | None) -> int:
    """Require a single non-negative integer from an SQL count query."""
    if row is not None and len(row) == 1:
        count = row[0]
        if type(count) is int and count >= 0:
            return count
    raise DbException(_("The database did not return a valid record count."))


def _familysearch_status_from_raw_person_data(person_data):
    """
    Return compact FamilySearch status data from raw Person JSON data.
    """
    if not isinstance(person_data, dict):
        return {}

    sync_data = person_data.get("familysearch_sync")
    if not isinstance(sync_data, dict):
        return {}

    return FamilySearchSync(sync_data).to_status_dict()


def _familysearch_sync_data_from_status(status):
    """
    Return raw FamilySearch sync JSON data from compact status data.
    """
    return FamilySearchSync(status).serialize()


# -------------------------------------------------------------------------
#
# DBAPI class
#
# -------------------------------------------------------------------------
class DBAPI(DbGeneric):
    """
    Database backends class for DB-API 2.0 databases
    """

    dbapi: "Connection"
    _maintenance_active = False

    def _initialize(self, directory, username, password):
        raise NotImplementedError

    def use_json_data(self):
        """
        A DBAPI level method for testing if the
        database supports JSON access.
        """
        # Check if json_data exists on metadata as a proxy to see
        # if the database has been converted to use JSON data
        return self.dbapi.column_exists("metadata", "json_data")

    def upgrade_table_for_json_data(self, table_name):
        """
        A DBAPI level method for upgrading the given table
        adding a json_data column.
        """
        if not self.dbapi.column_exists(table_name, "json_data"):
            self.dbapi.execute("ALTER TABLE %s ADD COLUMN json_data TEXT;" % table_name)

    def _schema_exists(self) -> bool:
        """
        Check to see if the schema exists.

        We use the existence of the person table as a proxy for the database
        being new.
        """
        return self.dbapi.table_exists("person")

    def _create_schema(self, json_data: bool) -> None:
        """
        Create and update schema.
        """
        self.dbapi.begin()
        if json_data:
            col_data = "json_data TEXT"
            meta_col_data = "json_data TEXT, value BLOB"
        else:
            col_data = "blob_data BLOB"
            meta_col_data = "value BLOB"

        # make sure schema is up to date:
        self.dbapi.execute(
            "CREATE TABLE person "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            "given_name TEXT, "
            "surname TEXT, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE family "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE source "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE citation "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE event "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE media "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE place "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            "enclosed_by VARCHAR(50), "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE repository "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE note "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE tag "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE dnatest "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE dnamatch "
            "("
            "handle VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{col_data}"
            ")"
        )
        # Secondary:
        self.dbapi.execute(
            "CREATE TABLE reference "
            "("
            "obj_handle VARCHAR(50), "
            "obj_class TEXT, "
            "ref_handle VARCHAR(50), "
            "ref_class TEXT"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE name_group "
            "("
            "name VARCHAR(50) PRIMARY KEY NOT NULL, "
            "grouping TEXT"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE metadata "
            "("
            "setting VARCHAR(50) PRIMARY KEY NOT NULL, "
            f"{meta_col_data}"
            ")"
        )
        self.dbapi.execute(
            "CREATE TABLE gender_stats "
            "("
            "given_name TEXT, "
            "female INTEGER, "
            "male INTEGER, "
            "unknown INTEGER"
            ")"
        )

        self._create_secondary_columns()

        ## Indices:
        self.dbapi.execute("CREATE INDEX person_gramps_id ON person(gramps_id)")
        self.dbapi.execute("CREATE INDEX person_surname ON person(surname)")
        self.dbapi.execute("CREATE INDEX person_given_name ON person(given_name)")
        self.dbapi.execute("CREATE INDEX source_title ON source(title)")
        self.dbapi.execute("CREATE INDEX source_gramps_id ON source(gramps_id)")
        self.dbapi.execute("CREATE INDEX citation_page ON citation(page)")
        self.dbapi.execute("CREATE INDEX citation_gramps_id ON citation(gramps_id)")
        self.dbapi.execute("CREATE INDEX media_desc ON media(desc)")
        self.dbapi.execute("CREATE INDEX media_gramps_id ON media(gramps_id)")
        self.dbapi.execute("CREATE INDEX place_title ON place(title)")
        self.dbapi.execute("CREATE INDEX place_enclosed_by ON place(enclosed_by)")
        self.dbapi.execute("CREATE INDEX place_gramps_id ON place(gramps_id)")
        self.dbapi.execute("CREATE INDEX tag_name ON tag(name)")
        self.dbapi.execute("CREATE INDEX reference_ref_handle ON reference(ref_handle)")
        self.dbapi.execute("CREATE INDEX family_gramps_id ON family(gramps_id)")
        self.dbapi.execute("CREATE INDEX event_gramps_id ON event(gramps_id)")
        self.dbapi.execute("CREATE INDEX repository_gramps_id ON repository(gramps_id)")
        self.dbapi.execute("CREATE INDEX note_gramps_id ON note(gramps_id)")
        self.dbapi.execute("CREATE INDEX reference_obj_handle ON reference(obj_handle)")
        self.dbapi.execute("CREATE INDEX dnatest_gramps_id ON dnatest(gramps_id)")
        self.dbapi.execute("CREATE INDEX dnamatch_gramps_id ON dnamatch(gramps_id)")

        self.dbapi.commit()

    def _drop_column(self, table_name, column_name):
        """
        Used to remove a column of data which we don't need anymore.
        Must be used within a tranaction
        If db doesn't support, nothing happens
        """
        self.dbapi.drop_column(table_name, column_name)

    def _close(self):
        self.dbapi.close()

    def _txn_begin(self):
        """
        Lowlevel interface to the backend transaction.
        Executes a db BEGIN;
        """
        if self.transaction is None:
            _LOG.debug("    DBAPI %s transaction begin", hex(id(self)))
            self.dbapi.begin()

    def _txn_commit(self):
        """
        Lowlevel interface to the backend transaction.
        Executes a db END;
        """
        if self.transaction is None:
            _LOG.debug("    DBAPI %s transaction commit", hex(id(self)))
            try:
                self.dbapi.commit()
            except BaseException:
                self._txn_abort()
                raise

    def _txn_abort(self):
        """
        Lowlevel interface to the backend transaction.
        Executes a db ROLLBACK;
        """
        if self.transaction is None:
            self.dbapi.rollback()

    def _collation(self, locale: GrampsLocale) -> str:
        """Quote the registered collation as a single SQL identifier."""
        collation = self.dbapi.check_collation(locale)
        if collation is None:
            collation = locale.get_collation()
        return '"' + collation.replace('"', '""') + '"'

    def transaction_begin(self, transaction: DbTxn) -> DbTxn:
        """
        Transactions are handled automatically by the db layer.
        """
        _LOG.debug(
            "    %sDBAPI %s transaction begin for '%s'",
            "Batch " if transaction.batch else "",
            hex(id(self)),
            transaction.get_description(),
        )
        self.dbapi.begin()
        self.transaction = transaction
        self.genderStats.begin_changes()
        return transaction

    def transaction_commit(self, transaction: DbTxn) -> None:
        """
        Executed at the end of a transaction.
        """
        _LOG.debug(
            "    %sDBAPI %s transaction commit for '%s'",
            "Batch " if transaction.batch else "",
            hex(id(self)),
            transaction.get_description(),
        )

        try:
            self.dbapi.commit()
        except BaseException:
            self.transaction_abort(transaction)
            raise
        self.transaction = None
        self.genderStats.finish_changes(committed=True)
        transaction.finish(committed=True)
        if transaction.batch:
            self.abort_possible = False
        self.has_changed += 1
        self.undodb.commit(transaction, transaction.get_description())
        try:
            self._emit_changes(transaction)
            self._after_commit(transaction)
        finally:
            transaction.clear()

    def _emit_changes(self, transaction: DbTxn) -> None:
        """Publish changes only after a successful database commit."""
        if transaction.batch:
            return
        deleted: dict[int, set[AnyHandle]] = {}
        for operation, suffix in (
            (TXNDEL, "-delete"),
            (TXNADD, "-add"),
            (TXNUPD, "-update"),
        ):
            for kind in range(DNAMATCH_KEY + 1):
                changes = transaction.get((kind, operation))
                if kind == REFERENCE_KEY or not changes:
                    continue
                excluded = deleted.get(kind, ())
                handles = [
                    handle
                    for handle, _data in changes
                    if not isinstance(handle, tuple) and handle not in excluded
                ]
                if operation == TXNDEL:
                    deleted[kind] = set(handles)
                if handles:
                    self.emit(KEY_TO_NAME_MAP[kind] + suffix, (handles,))

    def transaction_abort(self, transaction: DbTxn) -> None:
        """Drop pending work without publishing a change or touching older history."""
        try:
            self.dbapi.rollback()
            if any(key == PERSON_KEY for key, _operation in transaction):
                self.surname_list = self.get_surname_list()
        finally:
            self.transaction = None
            self.genderStats.finish_changes(committed=False)
            transaction.finish(committed=False)
            if isinstance(self.undodb, DbGenericUndo):
                self.undodb.discard_pending(transaction)
            transaction.clear()
            transaction.first = None
            transaction.last = None

    def _get_metadata_keys(self):
        """
        Get all of the metadata setting names from the
        database.
        """
        self.dbapi.execute("SELECT setting FROM metadata;")
        return [row[0] for row in self.dbapi.fetchall()]

    def _get_metadata(self, key, default="_"):
        """
        Get an item from the database.

        Note we reserve and use _ to denote default value of []
        """
        self.dbapi.execute(
            f"SELECT {self.serializer.metadata_field} FROM metadata WHERE setting = ?",
            [key],
        )
        row = self.dbapi.fetchone()
        if row:
            return self.serializer.metadata_to_object(row[0])

        if default == "_":
            return []
        return default

    @contextmanager
    def _atomic_write(self) -> Iterator[None]:
        """Join an existing edit, otherwise own the entire maintenance write."""
        if self.transaction is not None or self._maintenance_active:
            yield
            return
        self._txn_begin()
        self._maintenance_active = True
        try:
            yield
        except BaseException:
            self._txn_abort()
            raise
        else:
            self._txn_commit()
        finally:
            self._maintenance_active = False

    def _set_all_metadata(self) -> None:
        """Persist bookmarks, identifiers, settings and statistics together."""
        with self._atomic_write():
            super()._set_all_metadata()

    def _set_metadata(self, key: str, value: Any, use_txn: bool = True) -> None:
        """Write one setting, preserving caller-owned upgrade transactions."""
        if use_txn:
            with self._atomic_write():
                self._write_setting(key, value)
        else:
            self._write_setting(key, value)

    def _write_setting(self, key: str, value: Any) -> None:
        """Write the active serialisation column without replacing legacy data."""
        self.dbapi.execute("SELECT 1 FROM metadata WHERE setting = ?", [key])
        row = self.dbapi.fetchone()
        if row:
            self.dbapi.execute(
                f"UPDATE metadata SET {self.serializer.metadata_field} = ? WHERE setting = ?",
                [self.serializer.object_to_metadata(value), key],
            )
        else:
            self.dbapi.execute(
                f"INSERT INTO metadata (setting, {self.serializer.metadata_field}) VALUES (?, ?)",
                [key, self.serializer.object_to_metadata(value)],
            )

    def get_name_group_keys(self):
        """
        Return the defined names that have been assigned to a default grouping.
        """
        self.dbapi.execute("SELECT name, grouping FROM name_group ORDER BY name")
        # not None test below fixes db corrupted by 11011 for export
        return [row[0] for row in self.dbapi.fetchall() if row[1] is not None]

    def get_name_group_mapping(self, surname):
        """
        Return the default grouping name for a surname.
        """
        self.dbapi.execute("SELECT grouping FROM name_group WHERE name = ?", [surname])
        row = self.dbapi.fetchone()
        if row and row[0] is not None:
            # not None test fixes db corrupted by 11011
            return row[0]
        return surname

    def get_person_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[PersonHandle]:
        """
        Return a list of database handles, one handle for each Person in
        the database.

        :param sort_handles: If True, the list is sorted by surnames.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            self.dbapi.execute(
                "SELECT handle FROM person "
                "ORDER BY surname "
                f"COLLATE {self._collation(locale)}"
            )
        else:
            self.dbapi.execute("SELECT handle FROM person")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_family_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[FamilyHandle]:
        """
        Return a list of database handles, one handle for each Family in
        the database.

        :param sort_handles: If True, the list is sorted by surnames.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            collation = self._collation(locale)
            self.dbapi.execute(
                "SELECT family.handle "
                "FROM family "
                "LEFT JOIN person AS father "
                "ON family.father_handle = father.handle "
                "LEFT JOIN person AS mother "
                "ON family.mother_handle = mother.handle "
                "ORDER BY (CASE WHEN father.handle IS NULL "
                "THEN mother.surname "
                "ELSE father.surname "
                f"END) COLLATE {collation}, "
                "(CASE WHEN father.handle IS NULL "
                "THEN mother.given_name "
                "ELSE father.given_name "
                "END) "
                f"COLLATE {collation}"
            )
        else:
            self.dbapi.execute("SELECT handle FROM family")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_event_handles(self) -> list[EventHandle]:
        """
        Return a list of database handles, one handle for each Event in the
        database.
        """
        self.dbapi.execute("SELECT handle FROM event")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_citation_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[CitationHandle]:
        """
        Return a list of database handles, one handle for each Citation in
        the database.

        :param sort_handles: If True, the list is sorted by Citation title.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            self.dbapi.execute(
                "SELECT handle FROM citation "
                "ORDER BY page "
                f"COLLATE {self._collation(locale)}"
            )
        else:
            self.dbapi.execute("SELECT handle FROM citation")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_source_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[SourceHandle]:
        """
        Return a list of database handles, one handle for each Source in
        the database.

        :param sort_handles: If True, the list is sorted by Source title.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            self.dbapi.execute(
                "SELECT handle FROM source "
                "ORDER BY title "
                f"COLLATE {self._collation(locale)}"
            )
        else:
            self.dbapi.execute("SELECT handle from source")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_place_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[PlaceHandle]:
        """
        Return a list of database handles, one handle for each Place in
        the database.

        :param sort_handles: If True, the list is sorted by Place title.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            self.dbapi.execute(
                "SELECT handle FROM place "
                "ORDER BY title "
                f"COLLATE {self._collation(locale)}"
            )
        else:
            self.dbapi.execute("SELECT handle FROM place")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_repository_handles(self) -> list[RepositoryHandle]:
        """
        Return a list of database handles, one handle for each Repository in
        the database.
        """
        self.dbapi.execute("SELECT handle FROM repository")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_media_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[MediaHandle]:
        """
        Return a list of database handles, one handle for each Media in
        the database.

        :param sort_handles: If True, the list is sorted by title.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            self.dbapi.execute(
                "SELECT handle FROM media "
                "ORDER BY desc "
                f"COLLATE {self._collation(locale)}"
            )
        else:
            self.dbapi.execute("SELECT handle FROM media")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_note_handles(self) -> list[NoteHandle]:
        """
        Return a list of database handles, one handle for each Note in the
        database.
        """
        self.dbapi.execute("SELECT handle FROM note")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_tag_handles(
        self, sort_handles: bool = False, locale: GrampsLocale = glocale
    ) -> list[TagHandle]:
        """
        Return a list of database handles, one handle for each Tag in
        the database.

        :param sort_handles: If True, the list is sorted by Tag name.
        :type sort_handles: bool
        :param locale: The locale to use for collation.
        :type locale: A GrampsLocale object.
        """
        if sort_handles:
            self.dbapi.execute(
                "SELECT handle FROM tag "
                "ORDER BY name "
                f"COLLATE {self._collation(locale)}"
            )
        else:
            self.dbapi.execute("SELECT handle FROM tag")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_dnatest_handles(self) -> list[DNATestHandle]:
        """
        Return a list of database handles, one handle for each DNATest in the
        database.
        """
        self.dbapi.execute("SELECT handle FROM dnatest")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_dnamatch_handles(self) -> list[DNAMatchHandle]:
        """
        Return a list of database handles, one handle for each DNAMatch in the
        database.
        """
        self.dbapi.execute("SELECT handle FROM dnamatch")
        return [row[0] for row in self.dbapi.fetchall()]

    def get_tag_from_name(self, name):
        """
        Find a Tag in the database from the passed Tag name.

        If no such Tag exists, None is returned.
        """
        self.dbapi.execute(
            f"SELECT {self.serializer.data_field} FROM tag WHERE name = ?", [name]
        )
        row = self.dbapi.fetchone()
        if row:
            return self.serializer.string_to_object(Tag, row[0])
        return None

    def _get_number_of(self, obj_key: int) -> int:
        """Return the table count without treating an unavailable count as zero."""
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(f"SELECT count(1) FROM {table}")
        return count_from_row(self.dbapi.fetchone())

    def has_name_group_key(self, key):
        """
        Return if a key exists in the name_group table.
        """
        self.dbapi.execute("SELECT grouping FROM name_group WHERE name = ?", [key])
        row = self.dbapi.fetchone()
        return row and row[0] is not None

    def set_name_group_mapping(self, name: str, group: str | None) -> None:
        """Set shared grouping, aborting body failure only in an owned transaction."""
        owns_transaction = self.transaction is None
        self._txn_begin()
        try:
            self.dbapi.execute("SELECT 1 FROM name_group WHERE name = ?", [name])
            row = self.dbapi.fetchone()
            if row and group is not None:
                self.dbapi.execute(
                    "UPDATE name_group SET grouping=? WHERE name = ?", [group, name]
                )
            elif row and group is None:
                self.dbapi.execute("DELETE FROM name_group WHERE name = ?", [name])
            else:
                self.dbapi.execute(
                    "INSERT INTO name_group (name, grouping) VALUES (?, ?)",
                    [name, group],
                )
        except BaseException as error:
            if owns_transaction:
                try:
                    self._txn_abort()
                except Exception as abort_error:
                    LOG.exception("Shared Name grouping rollback failed")
                    raise DbWriteFailure(
                        _(
                            "Shared Name grouping failed: %(error)s\n"
                            "Its transaction could not be rolled back: %(abort)s"
                        )
                        % {"error": str(error), "abort": str(abort_error)}
                    ) from error
            raise
        self._txn_commit()
        if group is None:
            group = ""
        self.emit("person-groupname-rebuild", (name, group))

    def _commit_base(self, obj, obj_key, trans, change_time):
        """
        Commit the specified object to the database, storing the changes as
        part of the transaction.
        """
        obj.change = int(change_time or time.time())
        table = KEY_TO_NAME_MAP[obj_key]
        old_data = self._get_raw_data(obj_key, obj.handle)
        payload = self.serializer.object_to_string(obj)
        if old_data is not None:
            # update the object:
            self.dbapi.execute(
                f"UPDATE {table} SET {self.serializer.data_field} = ? WHERE handle = ?",
                [payload, obj.handle],
            )
        else:
            # Insert the object:
            self.dbapi.execute(
                f"INSERT INTO {table} (handle, {self.serializer.data_field}) VALUES (?, ?)",
                [obj.handle, payload],
            )
        self._update_secondary_values(obj)
        self._update_backlinks(obj, trans)
        if not trans.batch:
            trans.add(
                obj_key,
                TXNUPD if old_data is not None else TXNADD,
                obj.handle,
                old_data,
                self.serializer.string_to_data(payload),
            )

        return old_data

    def _commit_raw(self, data, obj_key):
        """
        Commit a serialized primary object to the database, storing the
        changes as part of the transaction.
        """
        table = KEY_TO_NAME_MAP[obj_key]
        handle = self.serializer.get_from_data_by_name(data, "handle")

        if self._has_handle(obj_key, handle):
            # update the object:
            self.dbapi.execute(
                f"UPDATE {table} SET {self.serializer.data_field} = ? WHERE handle = ?",
                [self.serializer.data_to_string(data), handle],
            )
        else:
            # Insert the object:
            self.dbapi.execute(
                f"INSERT INTO {table} (handle, {self.serializer.data_field}) VALUES (?, ?)",
                [handle, self.serializer.data_to_string(data)],
            )

    def _commit_familysearch_person_raw(self, handle, old_data, new_data, transaction):
        """
        Commit raw Person JSON after updating FamilySearch sync status.
        """
        self._commit_raw(new_data, PERSON_KEY)
        if not transaction.batch:
            transaction.add(
                PERSON_KEY,
                TXNUPD,
                handle,
                old_data,
                copy.deepcopy(new_data),
            )

    def _update_backlinks(self, obj: TableObject, transaction: DbTxn) -> None:
        """Update this owner's edges without rewriting unchanged relationships."""
        self._replace_backlinks(
            type(obj).__name__,
            obj.handle,
            set(obj.get_referenced_handles_recursively()),
            transaction,
        )

    def _replace_backlinks(
        self,
        owner: str,
        handle: AnyHandle,
        current: set[tuple[str, AnyHandle]],
        transaction: DbTxn,
    ) -> None:
        """Scope bulk changes, journal deltas and duplicate repair to one owner."""
        if transaction.batch:
            self.dbapi.execute(
                "DELETE FROM reference WHERE obj_handle = ? AND obj_class = ?",
                [handle, owner],
            )
            for target, related in current:
                self._insert_reference((handle, owner, related, target))
            return

        self.dbapi.execute(
            "SELECT ref_class, ref_handle FROM reference WHERE obj_handle = ? AND obj_class = ?",
            [handle, owner],
        )
        existing: set[tuple[str, AnyHandle]] = set()
        duplicates: set[tuple[str, AnyHandle]] = set()
        for target, related in self.dbapi.fetchall():
            edge = (target, related)
            if edge in existing:
                duplicates.add(edge)
            existing.add(edge)
        for target, related in existing - current:
            data = (handle, owner, related, target)
            self.remove_exact_reference(data)
            transaction.add(REFERENCE_KEY, TXNDEL, (handle, related), data, None)
        for target, related in current - existing:
            data = (handle, owner, related, target)
            self._insert_reference(data)
            transaction.add(REFERENCE_KEY, TXNADD, (handle, related), None, data)
        for target, related in duplicates & current:
            data = (handle, owner, related, target)
            self.remove_exact_reference(data)
            self._insert_reference(data)

    def _do_remove(self, handle, transaction, obj_key):
        if self.readonly or not handle:
            return
        if self._has_handle(obj_key, handle):
            data = self._get_raw_data(obj_key, handle)
            obj_class = KEY_TO_CLASS_MAP[obj_key]
            self._remove_backlinks(obj_class, handle, transaction)
            table = KEY_TO_NAME_MAP[obj_key]
            self.dbapi.execute(f"DELETE FROM {table} WHERE handle = ?", [handle])
            if not transaction.batch:
                transaction.add(obj_key, TXNDEL, handle, data, None)

    def _remove_backlinks(
        self, obj_class: str, obj_handle: AnyHandle, transaction: DbTxn
    ) -> None:
        """Remove only the links belonging to the deleted object."""
        self._replace_backlinks(obj_class, obj_handle, set(), transaction)

    def find_backlink_handles(self, handle, include_classes=None):
        """
        Find all objects that hold a reference to the object handle.

        Returns an interator over a list of (class_name, handle) tuples.

        :param handle: handle of the object to search for.
        :type handle: database handle
        :param include_classes: list of class names to include in the results.
            Default: None means include all classes.
        :type include_classes: list of class names

        Note that this is a generator function, it returns a iterator for
        use in loops. If you want a list of the results use::

            result_list = list(find_backlink_handles(handle))
        """
        self.dbapi.execute(
            "SELECT obj_class, obj_handle FROM reference WHERE ref_handle = ?",
            [handle],
        )
        rows = self.dbapi.fetchall()
        for row in rows:
            if (include_classes is None) or (row[0] in include_classes):
                yield (row[0], row[1])

    def find_initial_person(self):
        """
        Returns first person in the database
        """
        handle = self.get_default_handle()
        person = None
        if handle:
            person = self.get_person_from_handle(handle)
            if person:
                return person
        self.dbapi.execute("SELECT handle FROM person")
        row = self.dbapi.fetchone()
        if row:
            return self.get_person_from_handle(row[0])
        return None

    def _iter_handles(self, obj_key):
        """
        Return an iterator over handles in the database
        """
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(f"SELECT handle FROM {table}")
        rows = self.dbapi.fetchall()
        for row in rows:
            yield row[0]

    def _iter_raw_data(self, obj_key):
        """
        Return an iterator over raw data in the database.
        """
        table = KEY_TO_NAME_MAP[obj_key]
        with self.dbapi.cursor() as cursor:
            cursor.execute(f"SELECT handle, {self.serializer.data_field} FROM {table}")
            rows = cursor.fetchmany()
            while rows:
                for row in rows:
                    yield (row[0], self.serializer.string_to_data(row[1]))
                rows = cursor.fetchmany()

    def _iter_raw_place_tree_data(self):
        """
        Return an iterator over raw data in the place hierarchy.
        """
        to_do = [""]
        while to_do:
            handle = to_do.pop()
            self.dbapi.execute(
                f"SELECT handle, {self.serializer.data_field} FROM place WHERE enclosed_by = ?",
                [handle],
            )
            rows = self.dbapi.fetchall()
            for row in rows:
                to_do.append(row[0])
                yield (row[0], self.serializer.string_to_data(row[1]))

    def reindex_reference_map(self, callback: object) -> None:
        """Reindex records, aborting body failures only in an owned transaction."""
        owns_transaction = self.transaction is None
        self._txn_begin()
        try:
            self.dbapi.execute("DELETE FROM reference")
            total = 0
            for tbl in (
                "people",
                "families",
                "events",
                "places",
                "sources",
                "citations",
                "media",
                "repositories",
                "notes",
                "tags",
                "dnatests",
                "dnamatches",
            ):
                total += self.method("get_number_of_%s", tbl)()
            UpdateCallback.__init__(self, callback)
            self.set_total(total)
            primary_table = (
                (self.get_person_cursor, Person),
                (self.get_family_cursor, Family),
                (self.get_event_cursor, Event),
                (self.get_place_cursor, Place),
                (self.get_source_cursor, Source),
                (self.get_citation_cursor, Citation),
                (self.get_media_cursor, Media),
                (self.get_repository_cursor, Repository),
                (self.get_note_cursor, Note),
                (self.get_tag_cursor, Tag),
                (self.get_dnatest_cursor, DNATest),
                (self.get_dnamatch_cursor, DNAMatch),
            )
            for cursor_func, class_func in primary_table:
                logging.info("Rebuilding %s reference map", class_func.__name__)
                with cursor_func() as cursor:
                    for _handle, val in cursor:
                        obj = self.serializer.data_to_object(val, class_func)
                        references = set(obj.get_referenced_handles_recursively())
                        for ref_class_name, ref_handle in references:
                            self.dbapi.execute(
                                "INSERT INTO reference "
                                "(obj_handle, obj_class, ref_handle, ref_class) "
                                "VALUES (?, ?, ?, ?)",
                                [
                                    obj.handle,
                                    obj.__class__.__name__,
                                    ref_handle,
                                    ref_class_name,
                                ],
                            )
                        self.update()
        except BaseException as error:
            if owns_transaction:
                try:
                    self._txn_abort()
                except Exception as abort_error:
                    LOG.exception("Reference-map rollback failed")
                    raise DbWriteFailure(
                        _(
                            "Reference-map rebuilding failed: %(error)s\n"
                            "Its transaction could not be rolled back: %(abort)s"
                        )
                        % {"error": str(error), "abort": str(abort_error)}
                    ) from error
            raise
        # A failed commit may already have saved the replacement map.
        self._txn_commit()

    def rebuild_secondary(self, callback=None):
        """
        Rebuild secondary indices
        """
        if self.readonly:
            return

        total = 0
        for tbl in (
            "people",
            "families",
            "events",
            "places",
            "sources",
            "citations",
            "media",
            "repositories",
            "notes",
            "tags",
            "dnatests",
            "dnamatches",
        ):
            total += self.method("get_number_of_%s", tbl)()
        UpdateCallback.__init__(self, callback)
        self.set_total(total)

        # First, expand blob to individual fields:
        with self._atomic_write():
            for obj_type in (
                "Person",
                "Family",
                "Event",
                "Place",
                "Repository",
                "Source",
                "Citation",
                "Media",
                "Note",
                "Tag",
                "DNATest",
                "DNAMatch",
            ):
                fetch = self.method("get_%s_from_handle", obj_type)
                for handle in self.method("get_%s_handles", obj_type)():
                    self._update_secondary_values(fetch(handle))
                    self.update()

        # Next, rebuild stats:
        gstats = self.get_gender_stats()
        self.genderStats = GenderStats(gstats)

    def _has_handle(self, obj_key, handle):
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(f"SELECT 1 FROM {table} WHERE handle = ?", [handle])
        return self.dbapi.fetchone() is not None

    def _has_gramps_id(self, obj_key, gramps_id):
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(f"SELECT 1 FROM {table} WHERE gramps_id = ?", [gramps_id])
        return self.dbapi.fetchone() is not None

    def _get_gramps_ids(self, obj_key):
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(f"SELECT gramps_id FROM {table}")
        return [row[0] for row in self.dbapi.fetchall()]

    def _get_raw_data(self, obj_key, handle):
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(
            f"SELECT {self.serializer.data_field} FROM {table} WHERE handle = ?",
            [handle],
        )
        row = self.dbapi.fetchone()
        if row:
            return self.serializer.string_to_data(row[0])
        return None

    def _get_raw_from_id_data(self, obj_key, gramps_id):
        table = KEY_TO_NAME_MAP[obj_key]
        self.dbapi.execute(
            f"SELECT {self.serializer.data_field} FROM {table} WHERE gramps_id = ?",
            [gramps_id],
        )
        row = self.dbapi.fetchone()
        if row:
            return self.serializer.string_to_data(row[0])
        return None

    def get_gender_stats(self):
        """
        Returns a dictionary of
        {given_name: (male_count, female_count, unknown_count)}
        """
        self.dbapi.execute("SELECT given_name, female, male, unknown FROM gender_stats")
        gstats = {}
        for row in self.dbapi.fetchall():
            gstats[row[0]] = (row[1], row[2], row[3])
        return gstats

    def save_gender_stats(self, gstats: GenderStats) -> None:
        """Replace all counts as one operation, including during metadata saves."""
        with self._atomic_write():
            self._write_gender_stats(gstats)

    def _write_gender_stats(self, gstats: GenderStats) -> None:
        """Update the statistics table within the caller's transaction."""
        self.dbapi.execute("DELETE FROM gender_stats")
        for key in gstats.stats:
            female, male, unknown = gstats.stats[key]
            self.dbapi.execute(
                "INSERT INTO gender_stats "
                "(given_name, female, male, unknown) "
                "VALUES (?, ?, ?, ?)",
                [key, female, male, unknown],
            )

    def check_history_record(self, kind: int, handle: AnyHandle, expected: Any) -> None:
        """Reject a stale history entry inside the active write transaction."""
        if self._get_raw_data(kind, handle) != expected:
            raise DbWriteFailure(
                _(
                    "This record has changed since the edit. Reopen the tree to review it."
                )
            )

    def _insert_reference(self, data: tuple[AnyHandle, str, AnyHandle, str]) -> None:
        """Insert one fully typed edge."""
        self.dbapi.execute(
            "INSERT INTO reference (obj_handle, obj_class, ref_handle, ref_class) "
            "VALUES(?, ?, ?, ?)",
            data,
        )

    def remove_exact_reference(
        self, data: tuple[AnyHandle, str, AnyHandle, str]
    ) -> None:
        """Retain other classes even when both handles coincide."""
        self.dbapi.execute(
            "DELETE FROM reference WHERE obj_handle = ? AND obj_class = ? "
            "AND ref_handle = ? AND ref_class = ?",
            data,
        )

    def undo_reference(
        self,
        data: tuple[AnyHandle, str, AnyHandle, str] | None,
        handle: tuple[AnyHandle, AnyHandle],
    ) -> None:
        """Support older callers only when the handle pair is unambiguous."""
        if data is not None:
            self._insert_reference(data)
            return
        self.dbapi.execute(
            "SELECT DISTINCT obj_class, ref_class FROM reference "
            "WHERE obj_handle = ? AND ref_handle = ?",
            handle,
        )
        rows = self.dbapi.fetchall()
        if len(rows) > 1:
            raise DbWriteFailure(_("More than one record type uses this link."))
        if rows:
            owner, target = rows[0]
            self.remove_exact_reference((handle[0], owner, handle[1], target))

    def undo_data(self, data: Any, handle: AnyHandle, obj_key: int) -> None:
        """Validate the journal record against the target table before writing."""
        table = KEY_TO_NAME_MAP[obj_key]
        if data is None:
            self.dbapi.execute(f"DELETE FROM {table} WHERE handle = ?", [handle])
        else:
            record_type = self._get_table_func(KEY_TO_CLASS_MAP[obj_key], "class_func")
            payload = self.serializer.data_to_string(data)
            obj = self.serializer.string_to_object(record_type, payload)
            if obj.handle != handle:
                raise DbWriteFailure(_("The history record has a different handle."))
            if self._has_handle(obj_key, handle):
                self.dbapi.execute(
                    f"UPDATE {table} SET {self.serializer.data_field} = ? WHERE handle = ?",
                    [payload, handle],
                )
            else:
                self.dbapi.execute(
                    f"INSERT INTO {table} (handle, {self.serializer.data_field}) VALUES (?, ?)",
                    [handle, payload],
                )
            self._update_secondary_values(obj)

    def get_surname_list(self):
        """
        Return the list of locale-sorted surnames contained in the database.
        """
        self.dbapi.execute("SELECT DISTINCT surname FROM person ORDER BY surname")
        surname_list = []
        for row in self.dbapi.fetchall():
            surname_list.append(row[0])
        return surname_list

    def _sql_type(self, schema_type, max_length):
        """
        Given a schema type, return the SQL type for
        a new column.
        """
        if schema_type == "string":
            if max_length:
                return f"VARCHAR({max_length})"
            return "TEXT"
        if schema_type in ["boolean", "integer"]:
            return "INTEGER"
        if schema_type == "number":
            return "REAL"
        return "BLOB"

    def _create_secondary_columns(self):
        """
        Create secondary columns.
        """
        LOG.debug("Creating secondary columns...")
        for cls in (
            Person,
            Family,
            Event,
            Place,
            Repository,
            Source,
            Citation,
            Media,
            Note,
            Tag,
            DNATest,
            DNAMatch,
        ):
            table_name = cls.__name__.lower()
            for field, schema_type, max_length in cls.get_secondary_fields():
                if field != "handle":
                    sql_type = self._sql_type(schema_type, max_length)
                    self.dbapi.execute(
                        f"ALTER TABLE {table_name} ADD COLUMN {field} {sql_type}"
                    )

    def _update_secondary_values(self, obj):
        """
        Given a primary object update its secondary field values
        in the database.
        Does not commit.
        """
        table = obj.__class__.__name__
        fields = [field[0] for field in obj.get_secondary_fields()]
        sets = []
        values = []
        for field in fields:
            sets.append(f"{field} = ?")
            values.append(getattr(obj, field))

        # Derived fields
        if table == "Person":
            given_name, surname = self._get_person_data(obj)
            sets.append("given_name = ?")
            values.append(given_name)
            sets.append("surname = ?")
            values.append(surname)
        if table == "Place":
            handle = self._get_place_data(obj)
            sets.append("enclosed_by = ?")
            values.append(handle)

        if len(values) > 0:
            table_name = table.lower()
            self.dbapi.execute(
                f'UPDATE {table_name} SET {", ".join(sets)} where handle = ?',
                self._sql_cast_list(values) + [obj.handle],
            )

    def _sql_cast_list(self, values):
        """
        Given a list of field names and values, return the values
        in the appropriate type.
        """
        return [v if not isinstance(v, bool) else int(v) for v in values]

    def get_familysearch_person_status(self, person_handle, default=None):
        """
        Return FamilySearch sync status for the given Person handle.
        """
        try:
            person_data = self.get_raw_person_data(person_handle)
        except HandleError:
            return {} if default is None else default

        data = _familysearch_status_from_raw_person_data(person_data)
        if not data:
            return {} if default is None else default

        return data

    def set_familysearch_person_status(self, person_handle, status, transaction=None):
        """
        Persist FamilySearch sync status for the given Person handle.

        Passing an empty dict clears the stored FamilySearch sync data.
        """
        if not person_handle:
            return

        if status is None:
            status = {}
        if not isinstance(status, dict):
            raise TypeError("status must be a dict")

        try:
            person_data = self.get_raw_person_data(person_handle)
        except HandleError:
            return

        if not status:
            self.delete_familysearch_person_status(person_handle, transaction)
            return

        if not isinstance(person_data, dict):
            return

        old_data = copy.deepcopy(person_data)
        person_data["familysearch_sync"] = _familysearch_sync_data_from_status(status)

        if transaction is not None:
            self._commit_familysearch_person_raw(
                person_handle, old_data, person_data, transaction
            )
            return

        with DbTxn(_("FamilySearch: status update"), self) as txn:
            self._commit_familysearch_person_raw(
                person_handle, old_data, person_data, txn
            )

    def delete_familysearch_person_status(self, person_handle, transaction=None):
        """
        Clear FamilySearch sync status for the given Person handle.
        """
        try:
            person_data = self.get_raw_person_data(person_handle)
        except HandleError:
            return

        if not isinstance(person_data, dict):
            return

        old_data = copy.deepcopy(person_data)
        person_data["familysearch_sync"] = FamilySearchSync().serialize()

        if transaction is not None:
            self._commit_familysearch_person_raw(
                person_handle, old_data, person_data, transaction
            )
            return

        with DbTxn(_("FamilySearch: status update"), self) as txn:
            self._commit_familysearch_person_raw(
                person_handle, old_data, person_data, txn
            )
