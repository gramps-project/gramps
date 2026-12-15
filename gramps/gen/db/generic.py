#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2015-2016 Gramps Development Team
# Copyright (C) 2016      Nick Hall
# Copyright (C) 2024      Doug Blank
# Copyright (C) 2024,2025 Steve Youngs <steve@youngs.cc>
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
Gramps generic database handler
"""

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
from __future__ import annotations
import bisect
import logging
import os
import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Generator, Type

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from ..const import GRAMPS_LOCALE as glocale
from ..errors import HandleError
from ..lib import (
    Citation,
    DNAMatch,
    DNATest,
    Event,
    Family,
    Media,
    NameOriginType,
    Note,
    Person,
    Place,
    Repository,
    Source,
    Tag,
)
from ..lib.serialize import BlobSerializer, JSONSerializer
from ..lib.genderstats import GenderStats
from ..lib.researcher import Researcher
from ..types import (
    AnyHandle,
    CitationGrampsID,
    CitationHandle,
    DNAMatchGrampsID,
    DNAMatchHandle,
    DNATestGrampsID,
    DNATestHandle,
    EventGrampsID,
    EventHandle,
    FamilyGrampsID,
    FamilyHandle,
    MediaGrampsID,
    MediaHandle,
    NoteGrampsID,
    NoteHandle,
    PersonGrampsID,
    PersonHandle,
    PlaceGrampsID,
    PlaceHandle,
    PrimaryObject,
    RepositoryGrampsID,
    RepositoryHandle,
    SourceGrampsID,
    SourceHandle,
    TableObjectType,
    TagHandle,
)
from ..updatecallback import UpdateCallback
from ..utils.callback import Callback, capture_callback_errors
from ..utils.id import create_id
from . import (
    CITATION_KEY,
    DBLOGNAME,
    DBMODE_R,
    DBMODE_W,
    DBUNDOFN,
    DNAMATCH_KEY,
    DNATEST_KEY,
    EVENT_KEY,
    FAMILY_KEY,
    KEY_TO_NAME_MAP,
    MEDIA_KEY,
    NOTE_KEY,
    PERSON_KEY,
    PLACE_KEY,
    REFERENCE_KEY,
    REPOSITORY_KEY,
    SOURCE_KEY,
    TAG_KEY,
    TXNADD,
    TXNDEL,
    TXNUPD,
    DbReadBase,
    DbUndo,
    DbWriteBase,
)
from .bookmarks import DbBookmarks
from .exceptions import DbUpgradeRequiredError, DbVersionError
from .txn import DbTxn
from .utils import clear_lock_file

_ = glocale.translation.gettext

LOG = logging.getLogger(DBLOGNAME)

SIGBASE = (
    "person",
    "family",
    "source",
    "event",
    "media",
    "place",
    "repository",
    "reference",
    "note",
    "tag",
    "citation",
    "dnatest",
    "dnamatch",
)


# ------------------------------------------------------------------------
#
# DbGenericUndo class
#
# ------------------------------------------------------------------------
class DbGenericUndo(DbUndo):
    """
    Generic undo/redo handler
    """

    def __init__(self, grampsdb: DbWriteBase, path: str | None) -> None:
        """Start a separate in-memory journal for this tree."""
        super().__init__(grampsdb)
        self.undodb: list[bytes] = []
        self.history_result: dict[str, Any] = {}

    def open(self, value: str | None = None) -> None:
        """
        Open the backing storage.  Needs to be overridden in the derived
        class.
        """

    def close(self) -> None:
        """Release retained snapshots on close."""
        self.clear()

    def clear(self) -> None:
        """Invalidate old record numbers before freeing the backing store."""
        for queue in (self.undoq, self.redoq):
            for transaction in queue:
                transaction.first = transaction.last = None
        super().clear()
        self.undodb.clear()
        self.history_result = {}

    def commit(self, txn: DbTxn, msg: str) -> None:
        """Retire the abandoned branch only after the write has succeeded."""
        if txn.batch:
            self.clear()
            return
        if txn.first is None or txn.last is None:
            return
        if self.redoq:
            start = self.redoq[-1].first
            if start is not None and start < txn.first:
                del self.undodb[start : txn.first]
                txn.last -= txn.first - start
                txn.first = start
            for discarded in self.redoq:
                discarded.first = discarded.last = None
            self.redoq.clear()
            self.history_result = {}
        super().commit(txn, msg)

    def append(self, value: bytes) -> None:
        """
        Add a new entry on the end.  Needs to be overridden in the derived
        class.
        """
        self.undodb.append(value)

    def __getitem__(self, index: int) -> bytes:
        """
        Returns an entry by index number.  Needs to be overridden in the
        derived class.
        """
        return self.undodb[index]

    def __setitem__(self, index: int, value: bytes) -> None:
        """
        Set an entry to a value.  Needs to be overridden in the derived class.
        """
        self.undodb[index] = value

    def __len__(self) -> int:
        """
        Returns the number of entries.  Needs to be overridden in the derived
        class.
        """
        return len(self.undodb)

    def discard_pending(self, transaction: DbTxn) -> None:
        """Release only the aborted transaction's unpublished trailing records."""
        if (
            transaction.commitdb is self
            and transaction.first is not None
            and transaction.last == len(self.undodb) - 1
        ):
            del self.undodb[transaction.first :]

    def _redo(self, update_history: bool) -> bool:
        """Apply the next Redo transaction before publishing its queue movement."""
        return self._apply_history(False, update_history)

    def _undo(self, update_history: bool) -> bool:
        """Apply the next Undo transaction before publishing its queue movement."""
        return self._apply_history(True, update_history)

    def _apply_history(self, undo: bool, update_history: bool) -> bool:
        """Keep failed applications, uncertain commits and saved notifications distinct."""
        if getattr(self, "history_uncertain", False) or getattr(
            self, "history_busy", False
        ):
            return False
        origin, destination = (
            (self.undoq, self.redoq) if undo else (self.redoq, self.undoq)
        )
        if not origin or self.db.transaction is not None:
            return False
        transaction = origin[-1]
        self.history_busy = True
        self.history_result = {
            "transaction": transaction,
            "committed": None,
            "notification_errors": [],
        }
        commit_attempted = False
        began = False
        sigs: list[list[list[AnyHandle]]] = [
            [[] for _operation in range(3)] for _kind in range(DNAMATCH_KEY + 1)
        ]
        try:
            try:
                self.db._txn_begin()
                began = True
                for record_id in transaction.get_recnos(reverse=undo):
                    key, operation, handle, old_data, new_data = transaction.get_record(
                        record_id
                    )
                    data = old_data if undo else new_data
                    expected = new_data if undo else old_data
                    if key == REFERENCE_KEY:
                        if data is None and hasattr(self.db, "remove_exact_reference"):
                            self.db.remove_exact_reference(expected)
                        else:
                            self.db.undo_reference(data, handle)
                    else:
                        if hasattr(self.db, "check_history_record"):
                            self.db.check_history_record(key, handle, expected)
                        self.db.undo_data(data, handle, key)
                        if not isinstance(handle, tuple):
                            sigs[key][operation].append(handle)
                commit_attempted = True
                self.db._txn_commit()
            except Exception:
                aborted = False
                if began:
                    try:
                        self.db._txn_abort()
                        aborted = True
                    except Exception:
                        LOG.exception("Could not abort a failed history application")
                self.history_uncertain = commit_attempted or not aborted
                self.history_result["committed"] = (
                    None if self.history_uncertain else False
                )
                raise

            origin.pop()
            destination.append(transaction)
            self.history_result["committed"] = True

            def cb_notify(callback: Any, *args: Any) -> None:
                """A failed display notification cannot turn a saved change into a retry."""
                if callback is None:
                    return
                try:
                    with capture_callback_errors() as failures:
                        callback(*args)
                    if failures:
                        self.history_result["notification_errors"].append(
                            _("A saved-record observer failed")
                        )
                except Exception as error:
                    self.history_result["notification_errors"].append(str(error))
                    LOG.exception("History saved; a display notification failed")

            cb_notify(self.undo_sigs, sigs, undo)

            def cb_menu(callback: Any, queue: Any, pattern: str) -> None:
                """Retire an unreadable next-action label after a known commit."""
                try:
                    label = pattern % queue[-1].get_description() if queue else None
                except Exception as error:
                    self.history_result["notification_errors"].append(str(error))
                    label = None
                cb_notify(callback, label)

            cb_menu(self.db.undo_callback, self.undoq, _("_Undo %s"))
            cb_menu(self.db.redo_callback, self.redoq, _("_Redo %s"))
            if update_history:
                self.history_busy = False
                cb_notify(self.db.undo_history_callback)
            return True
        finally:
            self.history_busy = False

    def undo_sigs(self, sigs: list[list[list[AnyHandle]]], undo: bool) -> None:
        """
        Helper method to undo/redo the signals for changes made
        We want to do deletes and adds first
        Note that if 'undo' we swap emits
        """
        for trans_type in [TXNDEL, TXNADD, TXNUPD]:
            for obj_type in range(DNAMATCH_KEY + 1):
                handles = sigs[obj_type][trans_type]
                if handles:
                    if (
                        not undo
                        and trans_type == TXNDEL
                        or undo
                        and trans_type == TXNADD
                    ):
                        typ = "-delete"
                    else:
                        # don't update a handle if its been deleted, and note
                        # that 'deleted' handles are in the 'add' list if we
                        # are undoing
                        removed = set(sigs[obj_type][TXNADD if undo else TXNDEL])
                        handles = [
                            handle for handle in handles if handle not in removed
                        ]
                        if ((not undo) and trans_type == TXNADD) or (
                            undo and trans_type == TXNDEL
                        ):
                            typ = "-add"
                        else:  # TXNUPD
                            typ = "-update"
                    if handles:
                        self.db.emit(KEY_TO_NAME_MAP[obj_type] + typ, (handles,))


# ------------------------------------------------------------------------
#
# Cursor class
#
# ------------------------------------------------------------------------
class Cursor:
    """
    Simple iteration handler
    """

    def __init__(self, iterator):
        self.iterator = iterator
        self._iter = self.__iter__()

    def __enter__(self):
        return self

    def __iter__(self):
        for handle, data in self.iterator():
            yield (handle, data)

    def __next__(self):
        try:
            return self._iter.__next__()
        except StopIteration:
            return None

    def __exit__(self, *args, **kwargs):
        pass

    def iter(self):
        for handle, data in self.iterator():
            yield (handle, data)

    def first(self):
        self._iter = self.__iter__()
        try:
            return next(self._iter)
        except:
            return

    def next(self):
        try:
            return next(self._iter)
        except:
            return

    def close(self):
        pass


# ------------------------------------------------------------------------
#
# DbGeneric class
#
# ------------------------------------------------------------------------


class DbGeneric(DbWriteBase, DbReadBase, UpdateCallback, Callback):
    """
    A Gramps Database Backend. This replicates the grampsdb functions.
    """

    undolog: str | None

    __signals__: dict[str, Any] = dict(
        (obj + "-" + op, signal)
        for obj in [
            "person",
            "family",
            "event",
            "place",
            "repository",
            "source",
            "citation",
            "media",
            "note",
            "tag",
            "dnatest",
            "dnamatch",
        ]
        for op, signal in zip(
            ["add", "update", "delete", "rebuild"], [(list,), (list,), (list,), None]
        )
    )

    # 2. Signals for long operations
    __signals__.update(
        ("long-op-" + op, signal)
        for op, signal in zip(["start", "heartbeat", "end"], [(object,), None, None])
    )

    # 3. Special signal for change in home person
    __signals__["home-person-changed"] = None

    # 4. Signal for change in person group name, parameters are
    __signals__["person-groupname-rebuild"] = (str, str)

    __callback_map = {}

    VERSION = (23, 0, 0)

    def __init__(self, directory=None):
        DbReadBase.__init__(self)
        DbWriteBase.__init__(self)
        Callback.__init__(self)
        self.__tables = {
            "Person": {
                "handle_func": self.get_person_from_handle,
                "gramps_id_func": self.get_person_from_gramps_id,
                "class_func": Person,
                "cursor_func": self.get_person_cursor,
                "handles_func": self.get_person_handles,
                "add_func": self.add_person,
                "commit_func": self.commit_person,
                "iter_func": self.iter_people,
                "ids_func": self.get_person_gramps_ids,
                "has_handle_func": self.has_person_handle,
                "has_gramps_id_func": self.has_person_gramps_id,
                "count_func": self.get_number_of_people,
                "raw_func": self.get_raw_person_data,
                "raw_id_func": self._get_raw_person_from_id_data,
                "del_func": self.remove_person,
            },
            "Family": {
                "handle_func": self.get_family_from_handle,
                "gramps_id_func": self.get_family_from_gramps_id,
                "class_func": Family,
                "cursor_func": self.get_family_cursor,
                "handles_func": self.get_family_handles,
                "add_func": self.add_family,
                "commit_func": self.commit_family,
                "iter_func": self.iter_families,
                "ids_func": self.get_family_gramps_ids,
                "has_handle_func": self.has_family_handle,
                "has_gramps_id_func": self.has_family_gramps_id,
                "count_func": self.get_number_of_families,
                "raw_func": self.get_raw_family_data,
                "raw_id_func": self._get_raw_family_from_id_data,
                "del_func": self.remove_family,
            },
            "Source": {
                "handle_func": self.get_source_from_handle,
                "gramps_id_func": self.get_source_from_gramps_id,
                "class_func": Source,
                "cursor_func": self.get_source_cursor,
                "handles_func": self.get_source_handles,
                "add_func": self.add_source,
                "commit_func": self.commit_source,
                "iter_func": self.iter_sources,
                "ids_func": self.get_source_gramps_ids,
                "has_handle_func": self.has_source_handle,
                "has_gramps_id_func": self.has_source_gramps_id,
                "count_func": self.get_number_of_sources,
                "raw_func": self.get_raw_source_data,
                "raw_id_func": self._get_raw_source_from_id_data,
                "del_func": self.remove_source,
            },
            "Citation": {
                "handle_func": self.get_citation_from_handle,
                "gramps_id_func": self.get_citation_from_gramps_id,
                "class_func": Citation,
                "cursor_func": self.get_citation_cursor,
                "handles_func": self.get_citation_handles,
                "add_func": self.add_citation,
                "commit_func": self.commit_citation,
                "iter_func": self.iter_citations,
                "ids_func": self.get_citation_gramps_ids,
                "has_handle_func": self.has_citation_handle,
                "has_gramps_id_func": self.has_citation_gramps_id,
                "count_func": self.get_number_of_citations,
                "raw_func": self.get_raw_citation_data,
                "raw_id_func": self._get_raw_citation_from_id_data,
                "del_func": self.remove_citation,
            },
            "Event": {
                "handle_func": self.get_event_from_handle,
                "gramps_id_func": self.get_event_from_gramps_id,
                "class_func": Event,
                "cursor_func": self.get_event_cursor,
                "handles_func": self.get_event_handles,
                "add_func": self.add_event,
                "commit_func": self.commit_event,
                "iter_func": self.iter_events,
                "ids_func": self.get_event_gramps_ids,
                "has_handle_func": self.has_event_handle,
                "has_gramps_id_func": self.has_event_gramps_id,
                "count_func": self.get_number_of_events,
                "raw_func": self.get_raw_event_data,
                "raw_id_func": self._get_raw_event_from_id_data,
                "del_func": self.remove_event,
            },
            "Media": {
                "handle_func": self.get_media_from_handle,
                "gramps_id_func": self.get_media_from_gramps_id,
                "class_func": Media,
                "cursor_func": self.get_media_cursor,
                "handles_func": self.get_media_handles,
                "add_func": self.add_media,
                "commit_func": self.commit_media,
                "iter_func": self.iter_media,
                "ids_func": self.get_media_gramps_ids,
                "has_handle_func": self.has_media_handle,
                "has_gramps_id_func": self.has_media_gramps_id,
                "count_func": self.get_number_of_media,
                "raw_func": self.get_raw_media_data,
                "raw_id_func": self._get_raw_media_from_id_data,
                "del_func": self.remove_media,
            },
            "Place": {
                "handle_func": self.get_place_from_handle,
                "gramps_id_func": self.get_place_from_gramps_id,
                "class_func": Place,
                "cursor_func": self.get_place_cursor,
                "handles_func": self.get_place_handles,
                "add_func": self.add_place,
                "commit_func": self.commit_place,
                "iter_func": self.iter_places,
                "ids_func": self.get_place_gramps_ids,
                "has_handle_func": self.has_place_handle,
                "has_gramps_id_func": self.has_place_gramps_id,
                "count_func": self.get_number_of_places,
                "raw_func": self.get_raw_place_data,
                "raw_id_func": self._get_raw_place_from_id_data,
                "del_func": self.remove_place,
            },
            "Repository": {
                "handle_func": self.get_repository_from_handle,
                "gramps_id_func": self.get_repository_from_gramps_id,
                "class_func": Repository,
                "cursor_func": self.get_repository_cursor,
                "handles_func": self.get_repository_handles,
                "add_func": self.add_repository,
                "commit_func": self.commit_repository,
                "iter_func": self.iter_repositories,
                "ids_func": self.get_repository_gramps_ids,
                "has_handle_func": self.has_repository_handle,
                "has_gramps_id_func": self.has_repository_gramps_id,
                "count_func": self.get_number_of_repositories,
                "raw_func": self.get_raw_repository_data,
                "raw_id_func": self._get_raw_repository_from_id_data,
                "del_func": self.remove_repository,
            },
            "Note": {
                "handle_func": self.get_note_from_handle,
                "gramps_id_func": self.get_note_from_gramps_id,
                "class_func": Note,
                "cursor_func": self.get_note_cursor,
                "handles_func": self.get_note_handles,
                "add_func": self.add_note,
                "commit_func": self.commit_note,
                "iter_func": self.iter_notes,
                "ids_func": self.get_note_gramps_ids,
                "has_handle_func": self.has_note_handle,
                "has_gramps_id_func": self.has_note_gramps_id,
                "count_func": self.get_number_of_notes,
                "raw_func": self.get_raw_note_data,
                "raw_id_func": self._get_raw_note_from_id_data,
                "del_func": self.remove_note,
            },
            "Tag": {
                "handle_func": self.get_tag_from_handle,
                "gramps_id_func": None,
                "class_func": Tag,
                "cursor_func": self.get_tag_cursor,
                "handles_func": self.get_tag_handles,
                "add_func": self.add_tag,
                "commit_func": self.commit_tag,
                "has_handle_func": self.has_tag_handle,
                "iter_func": self.iter_tags,
                "count_func": self.get_number_of_tags,
                "raw_func": self.get_raw_tag_data,
                "del_func": self.remove_tag,
            },
            "DNATest": {
                "handle_func": self.get_dnatest_from_handle,
                "gramps_id_func": self.get_dnatest_from_gramps_id,
                "class_func": DNATest,
                "cursor_func": self.get_dnatest_cursor,
                "handles_func": self.get_dnatest_handles,
                "add_func": self.add_dnatest,
                "commit_func": self.commit_dnatest,
                "iter_func": self.iter_dnatests,
                "ids_func": self.get_dnatest_gramps_ids,
                "has_handle_func": self.has_dnatest_handle,
                "has_gramps_id_func": self.has_dnatest_gramps_id,
                "count_func": self.get_number_of_dnatests,
                "raw_func": self.get_raw_dnatest_data,
                "raw_id_func": self._get_raw_dnatest_from_id_data,
                "del_func": self.remove_dnatest,
            },
            "DNAMatch": {
                "handle_func": self.get_dnamatch_from_handle,
                "gramps_id_func": self.get_dnamatch_from_gramps_id,
                "class_func": DNAMatch,
                "cursor_func": self.get_dnamatch_cursor,
                "handles_func": self.get_dnamatch_handles,
                "add_func": self.add_dnamatch,
                "commit_func": self.commit_dnamatch,
                "iter_func": self.iter_dnamatches,
                "ids_func": self.get_dnamatch_gramps_ids,
                "has_handle_func": self.has_dnamatch_handle,
                "has_gramps_id_func": self.has_dnamatch_gramps_id,
                "count_func": self.get_number_of_dnamatches,
                "raw_func": self.get_raw_dnamatch_data,
                "raw_id_func": self._get_raw_dnamatch_from_id_data,
                "del_func": self.remove_dnamatch,
            },
        }
        self._directory = None
        self.path = None
        self.full_name = None
        self.brief_name = None
        self.readonly = False
        self.db_is_open = False
        self.name_formats = []
        # Bookmarks:
        self.bookmarks = DbBookmarks()
        self.family_bookmarks = DbBookmarks()
        self.event_bookmarks = DbBookmarks()
        self.place_bookmarks = DbBookmarks()
        self.citation_bookmarks = DbBookmarks()
        self.source_bookmarks = DbBookmarks()
        self.repo_bookmarks = DbBookmarks()
        self.media_bookmarks = DbBookmarks()
        self.note_bookmarks = DbBookmarks()
        self.dnatest_bookmarks = DbBookmarks()
        self.dnamatch_bookmarks = DbBookmarks()
        self.set_person_id_prefix("I%05d")
        self.set_media_id_prefix("O%05d")
        self.set_family_id_prefix("F%05d")
        self.set_citation_id_prefix("C%05d")
        self.set_source_id_prefix("S%05d")
        self.set_place_id_prefix("P%05d")
        self.set_event_id_prefix("E%05d")
        self.set_repository_id_prefix("R%05d")
        self.set_note_id_prefix("N%05d")
        self.set_dnatest_id_prefix("T%05d")
        self.set_dnamatch_id_prefix("M%05d")
        # Custom type values
        self.event_names = set()
        self.family_attributes = set()
        self.individual_attributes = set()
        self.source_attributes = set()
        self.marker_names = set()
        self.child_ref_types = set()
        self.family_rel_types = set()
        self.event_role_names = set()
        self.name_types = set()
        self.origin_types = set()
        self.repository_types = set()
        self.note_types = set()
        self.source_media_types = set()
        self.url_types = set()
        self.media_attributes = set()
        self.event_attributes = set()
        self.place_types = set()
        self.dnatest_attributes = set()
        self.dnamatch_attributes = set()
        # ----------------------------------
        self.undodb = None
        self.cmap_index = 0
        self.smap_index = 0
        self.emap_index = 0
        self.pmap_index = 0
        self.fmap_index = 0
        self.lmap_index = 0
        self.omap_index = 0
        self.rmap_index = 0
        self.nmap_index = 0
        self.tmap_index = 0
        self.mmap_index = 0
        self.undo_callback = None
        self.redo_callback = None
        self.undo_history_callback = None
        self.modified = 0
        self.transaction = None
        self.abort_possible = True
        self._bm_changes = 0
        self.has_changed = 0  # Also gives commits since startup
        self.surname_list = []
        self.genderStats = GenderStats()  # can pass in loaded stats as dict
        self.owner = Researcher()
        if directory:
            self.load(directory)

    def _initialize(self, directory, username, password):
        """
        Initialize database backend.
        """
        raise NotImplementedError

    def _schema_exists(self) -> bool:
        """Return whether the backend has an existing schema."""
        raise NotImplementedError

    def _create_schema(self, json_data: bool) -> None:
        """Initialise storage for a new tree."""
        raise NotImplementedError

    def upgrade_table_for_json_data(self, table_name):
        """
        Overload this method to upgrade the table to store data in JSON format
        """
        raise NotImplementedError

    def use_json_data(self):
        """
        Overload this method to check if the database stores objects in JSON format
        """
        raise NotImplementedError

    def __check_readonly(self, name: str | os.PathLike[str]) -> bool:
        """
        Return True if we don't have read/write access to the database,
        otherwise return False (that is, we DO have read/write access)
        """
        # In-memory databases always allow write access.
        if name == ":memory:":
            return False

        # See if we write to the target directory at all?
        if not os.access(name, os.W_OK):
            return True

        # See if we lack write access to the database file
        path = os.path.join(name, "sqlite.db")
        if os.path.isfile(path) and not os.access(path, os.W_OK):
            return True

        # All tests passed.  Inform caller that we are NOT read only
        return False

    def load(
        self,
        directory: str | os.PathLike[str],
        callback: Callable[..., object] | None = None,
        mode: str = DBMODE_W,
        force_schema_upgrade: bool = False,
        force_bsddb_upgrade: bool = False,
        force_bsddb_downgrade: bool = False,
        force_python_upgrade: bool = False,
        update: bool = True,
        username: str | None = None,
        password: str | None = None,
        json_data: bool = True,
    ) -> None:
        """
        If update is False: then don't update any files
        """
        directory = os.fspath(directory)
        if self.__check_readonly(directory):
            mode = DBMODE_R

        self.readonly = mode == DBMODE_R

        if not self.readonly and directory != ":memory:":
            clear_lock_file(directory)

        # run backend-specific code:
        self._initialize(directory, username, password)
        self.upgrade_statistics: str | None = None
        try:
            self._load_tree(directory, callback, force_schema_upgrade, json_data)
        except BaseException:
            try:
                self._close()
            finally:
                self.db_is_open = False
                self._set_save_path(None)
            raise

    def _load_tree(
        self, directory: str, callback: Any, force_schema_upgrade: bool, json_data: bool
    ) -> None:
        """Initialise the open backend without writing metadata on a failed load."""
        need_to_set_metadata = False
        if not self._schema_exists():
            self._create_schema(json_data)
            need_to_set_metadata = True

        if self.use_json_data():
            self.set_serializer("json")
        else:
            self.set_serializer("blob")

        if need_to_set_metadata:
            self._set_metadata("version", str(self.VERSION[0]))

        # Load metadata
        self.name_formats = self._get_metadata("name_formats")
        self.owner = self._get_metadata("researcher", default=Researcher())

        # Load bookmarks
        self.bookmarks.load(self._get_metadata("bookmarks"))
        self.family_bookmarks.load(self._get_metadata("family_bookmarks"))
        self.event_bookmarks.load(self._get_metadata("event_bookmarks"))
        self.source_bookmarks.load(self._get_metadata("source_bookmarks"))
        self.citation_bookmarks.load(self._get_metadata("citation_bookmarks"))
        self.repo_bookmarks.load(self._get_metadata("repo_bookmarks"))
        self.media_bookmarks.load(self._get_metadata("media_bookmarks"))
        self.place_bookmarks.load(self._get_metadata("place_bookmarks"))
        self.note_bookmarks.load(self._get_metadata("note_bookmarks"))
        self.dnatest_bookmarks.load(self._get_metadata("dnatest_bookmarks"))
        self.dnamatch_bookmarks.load(self._get_metadata("dnamatch_bookmarks"))

        # Custom type values
        self.event_names = self._get_metadata("event_names", set())
        self.family_attributes = self._get_metadata("fattr_names", set())
        self.individual_attributes = self._get_metadata("pattr_names", set())
        self.source_attributes = self._get_metadata("sattr_names", set())
        self.marker_names = self._get_metadata("marker_names", set())
        self.child_ref_types = self._get_metadata("child_refs", set())
        self.family_rel_types = self._get_metadata("family_rels", set())
        self.event_role_names = self._get_metadata("event_roles", set())
        self.name_types = self._get_metadata("name_types", set())
        self.origin_types = self._get_metadata("origin_types", set())
        self.repository_types = self._get_metadata("repo_types", set())
        self.note_types = self._get_metadata("note_types", set())
        self.source_media_types = self._get_metadata("sm_types", set())
        self.url_types = self._get_metadata("url_types", set())
        self.media_attributes = self._get_metadata("mattr_names", set())
        self.event_attributes = self._get_metadata("eattr_names", set())
        self.place_types = self._get_metadata("place_types", set())
        self.dnatest_attributes = self._get_metadata("dnatest_attr_names", set())
        self.dnamatch_attributes = self._get_metadata("dnamatch_attr_names", set())

        # surname list
        self.surname_list = self.get_surname_list()

        self._set_save_path(directory)

        if self._directory and self._directory != ":memory:":
            self.undolog = os.path.join(self._directory, DBUNDOFN)
        else:
            self.undolog = None
        self.undodb = self._create_undo_manager()
        self.undodb.open()

        # Other items to load
        gstats = self.get_gender_stats()
        self.genderStats = GenderStats(gstats)

        # Indexes:
        self.cmap_index = self._get_metadata("cmap_index", 0)
        self.smap_index = self._get_metadata("smap_index", 0)
        self.emap_index = self._get_metadata("emap_index", 0)
        self.pmap_index = self._get_metadata("pmap_index", 0)
        self.fmap_index = self._get_metadata("fmap_index", 0)
        self.lmap_index = self._get_metadata("lmap_index", 0)
        self.omap_index = self._get_metadata("omap_index", 0)
        self.rmap_index = self._get_metadata("rmap_index", 0)
        self.nmap_index = self._get_metadata("nmap_index", 0)
        self.tmap_index = self._get_metadata("tmap_index", 0)
        self.mmap_index = self._get_metadata("mmap_index", 0)

        if need_to_set_metadata:
            # for new db we always need blob metadata to allow prior Gramps versions
            # to make it to the downgrade version check
            # Note: downgrade check only works from v5.1.2 and later on sqlite
            self.set_serializer("blob")
            self.has_changed = 1  # to make sure genderstats gets saved
            self._set_all_metadata()
            if self.use_json_data():
                self.set_serializer("json")
                self._set_all_metadata()
            self.has_changed = 0  # number of commits

        self.db_is_open = True

        # Check on db version to see if we need upgrade or too new
        dbversion = int(self._get_metadata("version", default="0"))
        if dbversion > self.VERSION[0]:
            raise DbVersionError(dbversion, 18, self.VERSION[0])

        if not self.readonly and dbversion < self.VERSION[0]:
            LOG.debug(
                "Schema upgrade required from %s to %s", dbversion, self.VERSION[0]
            )
            if force_schema_upgrade:
                self._gramps_upgrade(dbversion, directory, callback)
            else:
                raise DbUpgradeRequiredError(dbversion, self.VERSION[0])

    def _create_undo_manager(self) -> DbGenericUndo:
        """
        Create the undo manager.
        """
        return DbGenericUndo(self, self.undolog)

    def _close(self):
        """
        Close database backend.
        """
        raise NotImplementedError

    def close(self, update: bool = True, user: object | None = None) -> None:
        """
        Close the database.
        if update is False, don't change access times, etc.
        """
        if self._directory is None and not self.db_is_open:
            return
        if self._directory != ":memory:":
            if update and not self.readonly:
                # This is just a dummy file to indicate last modified time of
                # the database for gramps.cli.clidbman:
                filename = os.path.join(self._directory, "meta_data.db")
                self._set_all_metadata()
                Path(filename).touch()

            self._close()

            if not self.readonly:
                try:
                    clear_lock_file(self.get_save_path())
                except IOError:
                    pass
        else:
            self._close()

        if isinstance(self.undodb, DbGenericUndo):
            self.undodb.close()
        self.db_is_open = False
        self._directory = None

    def is_open(self) -> bool:
        """Return whether initialisation completed and the tree remains open."""
        return self.db_is_open

    def _set_all_metadata(self):
        """
        sets all the metadata
        """
        # Save metadata
        self._set_metadata("version", str(self.VERSION[0]))
        self._set_metadata("name_formats", self.name_formats)
        self._set_metadata("researcher", self.owner)

        # Bookmarks
        self._set_metadata("bookmarks", self.bookmarks.get())
        self._set_metadata("family_bookmarks", self.family_bookmarks.get())
        self._set_metadata("event_bookmarks", self.event_bookmarks.get())
        self._set_metadata("place_bookmarks", self.place_bookmarks.get())
        self._set_metadata("repo_bookmarks", self.repo_bookmarks.get())
        self._set_metadata("source_bookmarks", self.source_bookmarks.get())
        self._set_metadata("citation_bookmarks", self.citation_bookmarks.get())
        self._set_metadata("media_bookmarks", self.media_bookmarks.get())
        self._set_metadata("note_bookmarks", self.note_bookmarks.get())
        self._set_metadata("dnatest_bookmarks", self.dnatest_bookmarks.get())
        self._set_metadata("dnamatch_bookmarks", self.dnamatch_bookmarks.get())

        # Custom type values, sets
        self._set_metadata("event_names", self.event_names)
        self._set_metadata("fattr_names", self.family_attributes)
        self._set_metadata("pattr_names", self.individual_attributes)
        self._set_metadata("sattr_names", self.source_attributes)
        self._set_metadata("marker_names", self.marker_names)
        self._set_metadata("child_refs", self.child_ref_types)
        self._set_metadata("family_rels", self.family_rel_types)
        self._set_metadata("event_roles", self.event_role_names)
        self._set_metadata("name_types", self.name_types)
        self._set_metadata("origin_types", self.origin_types)
        self._set_metadata("repo_types", self.repository_types)
        self._set_metadata("note_types", self.note_types)
        self._set_metadata("sm_types", self.source_media_types)
        self._set_metadata("url_types", self.url_types)
        self._set_metadata("mattr_names", self.media_attributes)
        self._set_metadata("eattr_names", self.event_attributes)
        self._set_metadata("place_types", self.place_types)
        self._set_metadata("dnatest_attr_names", self.dnatest_attributes)
        self._set_metadata("dnamatch_attr_names", self.dnamatch_attributes)

        # Save misc items:
        if self.has_changed:
            self.save_gender_stats(self.genderStats)

        # Indexes:
        self._set_metadata("cmap_index", self.cmap_index)
        self._set_metadata("smap_index", self.smap_index)
        self._set_metadata("emap_index", self.emap_index)
        self._set_metadata("pmap_index", self.pmap_index)
        self._set_metadata("fmap_index", self.fmap_index)
        self._set_metadata("lmap_index", self.lmap_index)
        self._set_metadata("omap_index", self.omap_index)
        self._set_metadata("rmap_index", self.rmap_index)
        self._set_metadata("nmap_index", self.nmap_index)
        self._set_metadata("tmap_index", self.tmap_index)
        self._set_metadata("mmap_index", self.mmap_index)

    def get_dbid(self):
        """
        We use the file directory name as the unique ID for
        this database on this computer.
        """
        return self.brief_name

    def get_dbname(self):
        """
        In DbGeneric, the database is in a text file at the path
        """
        name = None
        if self._directory:
            filepath = os.path.join(self._directory, "name.txt")
            try:
                with open(filepath, "r", encoding="utf8") as name_file:
                    name = name_file.readline().strip()
            except (OSError, IOError) as msg:
                LOG.error(str(msg))
        return name

    def version_supported(self):
        """Return True when the file has a supported version."""
        return True

    def _get_table_func(self, table=None, func=None):
        """
        Private implementation of get_table_func.
        """
        if table is None:
            return list(self.__tables.keys())
        if func is None:
            return self.__tables[table]  # dict of functions
        if func in self.__tables[table].keys():
            return self.__tables[table][func]
        return None

    def _txn_begin(self):
        """
        Lowlevel interface to the backend transaction.
        Executes a db BEGIN;
        """

    def _txn_commit(self):
        """
        Lowlevel interface to the backend transaction.
        Executes a db END;
        """

    def _txn_abort(self):
        """
        Lowlevel interface to the backend transaction.
        Executes a db ROLLBACK;
        """

    def transaction_begin(self, transaction: DbTxn) -> DbTxn:
        """
        Transactions are handled automatically by the db layer.
        """
        self.transaction = transaction
        return transaction

    def _get_metadata_keys(self):
        """
        Get all of the metadata setting names from the
        database.
        """
        raise NotImplementedError

    def _get_metadata(self, key, default=[]):
        """
        Get an item from the database.

        Default is an empty list, which is a mutable and
        thus a bad default (pylint will complain).

        However, it is just used as a value, and not altered, so
        its use here is ok.
        """
        raise NotImplementedError

    def _set_metadata(self, key, value, use_txn=True):
        """
        key: string
        value: item, will be serialized here

        Note: if use_txn, then begin/commit txn
        """
        raise NotImplementedError

    ################################################################
    #
    # set_*_id_prefix methods
    #
    ################################################################

    @staticmethod
    def _validated_id_prefix(val, default):
        if isinstance(val, str) and val:
            try:
                _ = val % 1
            except TypeError:  # missing conversion specifier
                prefix_var = val + "%d"
            except ValueError:  # incomplete format
                prefix_var = default + "%05d"
            else:
                prefix_var = val  # OK as given
        else:
            prefix_var = default + "%05d"  # not a string or empty string
        return prefix_var

    @staticmethod
    def __id2user_format(id_pattern):
        """
        Return a method that accepts a Gramps ID and adjusts it to the users
        format.
        """
        pattern_match = re.match(r"(.*)%[0 ](\d+)[diu]$", id_pattern)
        if pattern_match:
            str_prefix = pattern_match.group(1)

            # nr_width = int(pattern_match.group(2))
            def closure_func(gramps_id):
                if gramps_id and gramps_id.startswith(str_prefix):
                    id_number = gramps_id[len(str_prefix) :]
                    if id_number.isdigit():
                        id_value = int(id_number, 10)
                        # if len(str(id_value)) > nr_width:
                        #    # The ID to be imported is too large to fit in the
                        #    # users format. For now just create a new ID,
                        #    # because that is also what happens with IDs that
                        #    # are identical to IDs already in the database. If
                        #    # the problem of colliding import and already
                        #    # present IDs is solved the code here also needs
                        #    # some solution.
                        #    gramps_id = id_pattern % 1
                        # else:
                        gramps_id = id_pattern % id_value
                return gramps_id

        else:

            def closure_func(gramps_id):
                return gramps_id

        return closure_func

    def set_person_id_prefix(self, val):
        """
        Set the naming template for Gramps Person ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as I%d or I%05d.
        """
        self.person_prefix = self._validated_id_prefix(val, "I")
        self.id2user_format = self.__id2user_format(self.person_prefix)

    def set_citation_id_prefix(self, val):
        """
        Set the naming template for Gramps Citation ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as C%d or C%05d.
        """
        self.citation_prefix = self._validated_id_prefix(val, "C")
        self.cid2user_format = self.__id2user_format(self.citation_prefix)

    def set_source_id_prefix(self, val):
        """
        Set the naming template for Gramps Source ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as S%d or S%05d.
        """
        self.source_prefix = self._validated_id_prefix(val, "S")
        self.sid2user_format = self.__id2user_format(self.source_prefix)

    def set_media_id_prefix(self, val):
        """
        Set the naming template for Gramps Media ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as O%d or O%05d.
        """
        self.media_prefix = self._validated_id_prefix(val, "O")
        self.oid2user_format = self.__id2user_format(self.media_prefix)

    def set_place_id_prefix(self, val):
        """
        Set the naming template for Gramps Place ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as P%d or P%05d.
        """
        self.place_prefix = self._validated_id_prefix(val, "P")
        self.pid2user_format = self.__id2user_format(self.place_prefix)

    def set_family_id_prefix(self, val):
        """
        Set the naming template for Gramps Family ID values. The string is
        expected to be in the form of a simple text string, or in a format
        that contains a C/Python style format string using %d, such as F%d
        or F%05d.
        """
        self.family_prefix = self._validated_id_prefix(val, "F")
        self.fid2user_format = self.__id2user_format(self.family_prefix)

    def set_event_id_prefix(self, val):
        """
        Set the naming template for Gramps Event ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as E%d or E%05d.
        """
        self.event_prefix = self._validated_id_prefix(val, "E")
        self.eid2user_format = self.__id2user_format(self.event_prefix)

    def set_repository_id_prefix(self, val):
        """
        Set the naming template for Gramps Repository ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as R%d or R%05d.
        """
        self.repository_prefix = self._validated_id_prefix(val, "R")
        self.rid2user_format = self.__id2user_format(self.repository_prefix)

    def set_note_id_prefix(self, val):
        """
        Set the naming template for Gramps Note ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as N%d or N%05d.
        """
        self.note_prefix = self._validated_id_prefix(val, "N")
        self.nid2user_format = self.__id2user_format(self.note_prefix)

    def set_dnatest_id_prefix(self, val):
        """
        Set the naming template for Gramps DNATest ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as T%d or T%05d.
        """
        self.dnatest_prefix = self._validated_id_prefix(val, "T")
        self.tid2user_format = self.__id2user_format(self.dnatest_prefix)

    def set_dnamatch_id_prefix(self, val):
        """
        Set the naming template for Gramps DNAMatch ID values.

        The string is expected to be in the form of a simple text string, or
        in a format that contains a C/Python style format string using %d,
        such as M%d or M%05d.
        """
        self.dnamatch_prefix = self._validated_id_prefix(val, "M")
        self.mid2user_format = self.__id2user_format(self.dnamatch_prefix)

    def set_prefixes(
        self,
        person: str | None,
        media: str | None,
        family: str | None,
        source: str | None,
        citation: str | None,
        place: str | None,
        event: str | None,
        repository: str | None,
        note: str | None,
        dnatest: str | None,
        dnamatch: str | None,
    ) -> None:
        """Apply the caller's record ID conventions before an import."""
        self.set_person_id_prefix(person)
        self.set_media_id_prefix(media)
        self.set_family_id_prefix(family)
        self.set_source_id_prefix(source)
        self.set_citation_id_prefix(citation)
        self.set_place_id_prefix(place)
        self.set_event_id_prefix(event)
        self.set_repository_id_prefix(repository)
        self.set_note_id_prefix(note)
        self.set_dnatest_id_prefix(dnatest)
        self.set_dnamatch_id_prefix(dnamatch)

    ################################################################
    #
    # find_next_*_gramps_id methods
    #
    ################################################################

    def _find_next_gramps_id(self, prefix, map_index, obj_key):
        """
        Helper function for find_next_<object>_gramps_id methods
        """
        index = prefix % map_index
        while self._has_gramps_id(obj_key, index):
            map_index += 1
            index = prefix % map_index
        map_index += 1
        return (map_index, index)

    def find_next_person_gramps_id(self) -> PersonGrampsID:
        """
        Return the next available GRAMPS' ID for a Person object based off the
        person ID prefix.
        """
        self.pmap_index, gid = self._find_next_gramps_id(
            self.person_prefix, self.pmap_index, PERSON_KEY
        )
        return gid

    def find_next_place_gramps_id(self) -> PlaceGrampsID:
        """
        Return the next available GRAMPS' ID for a Place object based off the
        place ID prefix.
        """
        self.lmap_index, gid = self._find_next_gramps_id(
            self.place_prefix, self.lmap_index, PLACE_KEY
        )
        return gid

    def find_next_event_gramps_id(self) -> EventGrampsID:
        """
        Return the next available GRAMPS' ID for a Event object based off the
        event ID prefix.
        """
        self.emap_index, gid = self._find_next_gramps_id(
            self.event_prefix, self.emap_index, EVENT_KEY
        )
        return gid

    def find_next_media_gramps_id(self) -> MediaGrampsID:
        """
        Return the next available GRAMPS' ID for a Media object based
        off the media object ID prefix.
        """
        self.omap_index, gid = self._find_next_gramps_id(
            self.media_prefix, self.omap_index, MEDIA_KEY
        )
        return gid

    def find_next_citation_gramps_id(self) -> CitationGrampsID:
        """
        Return the next available GRAMPS' ID for a Citation object based off the
        citation ID prefix.
        """
        self.cmap_index, gid = self._find_next_gramps_id(
            self.citation_prefix, self.cmap_index, CITATION_KEY
        )
        return gid

    def find_next_source_gramps_id(self) -> SourceGrampsID:
        """
        Return the next available GRAMPS' ID for a Source object based off the
        source ID prefix.
        """
        self.smap_index, gid = self._find_next_gramps_id(
            self.source_prefix, self.smap_index, SOURCE_KEY
        )
        return gid

    def find_next_family_gramps_id(self) -> FamilyGrampsID:
        """
        Return the next available GRAMPS' ID for a Family object based off the
        family ID prefix.
        """
        self.fmap_index, gid = self._find_next_gramps_id(
            self.family_prefix, self.fmap_index, FAMILY_KEY
        )
        return gid

    def find_next_repository_gramps_id(self) -> RepositoryGrampsID:
        """
        Return the next available GRAMPS' ID for a Respository object based
        off the repository ID prefix.
        """
        self.rmap_index, gid = self._find_next_gramps_id(
            self.repository_prefix, self.rmap_index, REPOSITORY_KEY
        )
        return gid

    def find_next_note_gramps_id(self) -> NoteGrampsID:
        """
        Return the next available GRAMPS' ID for a Note object based off the
        note ID prefix.
        """
        self.nmap_index, gid = self._find_next_gramps_id(
            self.note_prefix, self.nmap_index, NOTE_KEY
        )
        return gid

    def find_next_dnatest_gramps_id(self) -> DNATestGrampsID:
        """
        Return the next available GRAMPS' ID for a DNATest object based off the
        dnatest ID prefix.
        """
        self.tmap_index, gid = self._find_next_gramps_id(
            self.dnatest_prefix, self.tmap_index, DNATEST_KEY
        )
        return gid

    def find_next_dnamatch_gramps_id(self) -> DNAMatchGrampsID:
        """
        Return the next available GRAMPS' ID for a DNAMatch object based off the
        dnamatch ID prefix.
        """
        self.mmap_index, gid = self._find_next_gramps_id(
            self.dnamatch_prefix, self.mmap_index, DNAMATCH_KEY
        )
        return gid

    ################################################################
    #
    # get_number_of_* methods
    #
    ################################################################

    def _get_number_of(self, obj_key: int) -> int:
        """
        Return the number of objects currently in the database.
        """
        raise NotImplementedError

    def get_number_of_people(self) -> int:
        """
        Return the number of people currently in the database.
        """
        return self._get_number_of(PERSON_KEY)

    def get_number_of_events(self) -> int:
        """
        Return the number of events currently in the database.
        """
        return self._get_number_of(EVENT_KEY)

    def get_number_of_places(self) -> int:
        """
        Return the number of places currently in the database.
        """
        return self._get_number_of(PLACE_KEY)

    def get_number_of_tags(self) -> int:
        """
        Return the number of tags currently in the database.
        """
        return self._get_number_of(TAG_KEY)

    def get_number_of_families(self) -> int:
        """
        Return the number of families currently in the database.
        """
        return self._get_number_of(FAMILY_KEY)

    def get_number_of_notes(self) -> int:
        """
        Return the number of notes currently in the database.
        """
        return self._get_number_of(NOTE_KEY)

    def get_number_of_citations(self) -> int:
        """
        Return the number of citations currently in the database.
        """
        return self._get_number_of(CITATION_KEY)

    def get_number_of_sources(self) -> int:
        """
        Return the number of sources currently in the database.
        """
        return self._get_number_of(SOURCE_KEY)

    def get_number_of_media(self) -> int:
        """
        Return the number of media objects currently in the database.
        """
        return self._get_number_of(MEDIA_KEY)

    def get_number_of_repositories(self) -> int:
        """
        Return the number of source repositories currently in the database.
        """
        return self._get_number_of(REPOSITORY_KEY)

    def get_number_of_dnatests(self) -> int:
        """
        Return the number of DNA tests currently in the database.
        """
        return self._get_number_of(DNATEST_KEY)

    def get_number_of_dnamatches(self) -> int:
        """
        Return the number of DNA matches currently in the database.
        """
        return self._get_number_of(DNAMATCH_KEY)

    ################################################################
    #
    # get_*_gramps_ids methods
    #
    ################################################################

    def _get_gramps_ids(self, obj_key):
        """
        Return a list of Gramps IDs, one ID for each object in the
        database.
        """
        raise NotImplementedError

    def get_person_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Person in the
        database.
        """
        return self._get_gramps_ids(PERSON_KEY)

    def get_family_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Family in the
        database.
        """
        return self._get_gramps_ids(FAMILY_KEY)

    def get_source_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Source in the
        database.
        """
        return self._get_gramps_ids(SOURCE_KEY)

    def get_citation_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Citation in the
        database.
        """
        return self._get_gramps_ids(CITATION_KEY)

    def get_event_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Event in the
        database.
        """
        return self._get_gramps_ids(EVENT_KEY)

    def get_media_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Media in the
        database.
        """
        return self._get_gramps_ids(MEDIA_KEY)

    def get_place_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Place in the
        database.
        """
        return self._get_gramps_ids(PLACE_KEY)

    def get_repository_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Repository in the
        database.
        """
        return self._get_gramps_ids(REPOSITORY_KEY)

    def get_note_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each Note in the
        database.
        """
        return self._get_gramps_ids(NOTE_KEY)

    def get_dnatest_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each DNATest in the
        database.
        """
        return self._get_gramps_ids(DNATEST_KEY)

    def get_dnamatch_gramps_ids(self):
        """
        Return a list of Gramps IDs, one ID for each DNAMatch in the
        database.
        """
        return self._get_gramps_ids(DNAMATCH_KEY)

    ################################################################
    #
    # get_*_from_handle methods
    #
    ################################################################

    def _get_from_handle(
        self, obj_key, obj_class: Type[TableObjectType], handle: AnyHandle
    ) -> TableObjectType:
        if handle is None:
            raise HandleError("Handle is None")
        if not handle:
            raise HandleError("Handle is empty")
        data = self._get_raw_data(obj_key, handle)
        if data:
            return self.serializer.data_to_object(data, obj_class)

        raise HandleError(f"Handle {handle} not found")

    def get_event_from_handle(self, handle: EventHandle) -> Event:
        return self._get_from_handle(EVENT_KEY, Event, handle)

    def get_family_from_handle(self, handle: FamilyHandle) -> Family:
        return self._get_from_handle(FAMILY_KEY, Family, handle)

    def get_repository_from_handle(self, handle: RepositoryHandle) -> Repository:
        return self._get_from_handle(REPOSITORY_KEY, Repository, handle)

    def get_person_from_handle(self, handle: PersonHandle) -> Person:
        return self._get_from_handle(PERSON_KEY, Person, handle)

    def get_place_from_handle(self, handle: PlaceHandle) -> Place:
        return self._get_from_handle(PLACE_KEY, Place, handle)

    def get_citation_from_handle(self, handle: CitationHandle) -> Citation:
        return self._get_from_handle(CITATION_KEY, Citation, handle)

    def get_source_from_handle(self, handle: SourceHandle) -> Source:
        return self._get_from_handle(SOURCE_KEY, Source, handle)

    def get_note_from_handle(self, handle: NoteHandle) -> Note:
        return self._get_from_handle(NOTE_KEY, Note, handle)

    def get_media_from_handle(self, handle: MediaHandle) -> Media:
        return self._get_from_handle(MEDIA_KEY, Media, handle)

    def get_tag_from_handle(self, handle: TagHandle) -> Tag:
        return self._get_from_handle(TAG_KEY, Tag, handle)

    def get_dnatest_from_handle(self, handle: DNATestHandle) -> DNATest:
        return self._get_from_handle(DNATEST_KEY, DNATest, handle)

    def get_dnamatch_from_handle(self, handle: DNAMatchHandle) -> DNAMatch:
        return self._get_from_handle(DNAMATCH_KEY, DNAMatch, handle)

    ################################################################
    #
    # get_*_from_gramps_id methods
    #
    ################################################################

    def get_person_from_gramps_id(self, gramps_id: PersonGrampsID) -> Person:
        data = self._get_raw_person_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Person)

    def get_family_from_gramps_id(self, gramps_id: FamilyGrampsID) -> Family:
        data = self._get_raw_family_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Family)

    def get_citation_from_gramps_id(self, gramps_id: CitationGrampsID) -> Citation:
        data = self._get_raw_citation_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Citation)

    def get_source_from_gramps_id(self, gramps_id: SourceGrampsID) -> Source:
        data = self._get_raw_source_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Source)

    def get_event_from_gramps_id(self, gramps_id: EventGrampsID) -> Event:
        data = self._get_raw_event_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Event)

    def get_media_from_gramps_id(self, gramps_id: MediaGrampsID) -> Media:
        data = self._get_raw_media_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Media)

    def get_place_from_gramps_id(self, gramps_id: PlaceGrampsID) -> Place:
        data = self._get_raw_place_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Place)

    def get_repository_from_gramps_id(
        self, gramps_id: RepositoryGrampsID
    ) -> Repository:
        data = self._get_raw_repository_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Repository)

    def get_note_from_gramps_id(self, gramps_id: NoteGrampsID) -> Note:
        data = self._get_raw_note_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, Note)

    def get_dnatest_from_gramps_id(self, gramps_id: DNATestGrampsID) -> DNATest:
        data = self._get_raw_dnatest_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, DNATest)

    def get_dnamatch_from_gramps_id(self, gramps_id: DNAMatchGrampsID) -> DNAMatch:
        data = self._get_raw_dnamatch_from_id_data(gramps_id)
        return self.serializer.data_to_object(data, DNAMatch)

    ################################################################
    #
    # has_*_handle methods
    #
    ################################################################

    def _has_handle(self, obj_key, handle) -> bool:
        """
        Return True if the handle exists in the database.
        """
        raise NotImplementedError

    def has_person_handle(self, handle: PersonHandle) -> bool:
        return self._has_handle(PERSON_KEY, handle)

    def has_family_handle(self, handle: FamilyHandle) -> bool:
        return self._has_handle(FAMILY_KEY, handle)

    def has_source_handle(self, handle: SourceHandle) -> bool:
        return self._has_handle(SOURCE_KEY, handle)

    def has_citation_handle(self, handle: CitationHandle) -> bool:
        return self._has_handle(CITATION_KEY, handle)

    def has_event_handle(self, handle: EventHandle) -> bool:
        return self._has_handle(EVENT_KEY, handle)

    def has_media_handle(self, handle: MediaHandle) -> bool:
        return self._has_handle(MEDIA_KEY, handle)

    def has_place_handle(self, handle: PlaceHandle) -> bool:
        return self._has_handle(PLACE_KEY, handle)

    def has_repository_handle(self, handle: RepositoryHandle) -> bool:
        return self._has_handle(REPOSITORY_KEY, handle)

    def has_note_handle(self, handle: NoteHandle) -> bool:
        return self._has_handle(NOTE_KEY, handle)

    def has_tag_handle(self, handle: TagHandle) -> bool:
        return self._has_handle(TAG_KEY, handle)

    def has_dnatest_handle(self, handle: DNATestHandle) -> bool:
        return self._has_handle(DNATEST_KEY, handle)

    def has_dnamatch_handle(self, handle: DNAMatchHandle) -> bool:
        return self._has_handle(DNAMATCH_KEY, handle)

    ################################################################
    #
    # has_*_gramps_id methods
    #
    ################################################################

    def _has_gramps_id(self, obj_key, gramps_id) -> bool:
        raise NotImplementedError

    def has_person_gramps_id(self, gramps_id: PersonGrampsID) -> bool:
        return self._has_gramps_id(PERSON_KEY, gramps_id)

    def has_family_gramps_id(self, gramps_id: FamilyGrampsID) -> bool:
        return self._has_gramps_id(FAMILY_KEY, gramps_id)

    def has_source_gramps_id(self, gramps_id: SourceGrampsID) -> bool:
        return self._has_gramps_id(SOURCE_KEY, gramps_id)

    def has_citation_gramps_id(self, gramps_id: CitationGrampsID) -> bool:
        return self._has_gramps_id(CITATION_KEY, gramps_id)

    def has_event_gramps_id(self, gramps_id: EventGrampsID) -> bool:
        return self._has_gramps_id(EVENT_KEY, gramps_id)

    def has_media_gramps_id(self, gramps_id: MediaGrampsID) -> bool:
        return self._has_gramps_id(MEDIA_KEY, gramps_id)

    def has_place_gramps_id(self, gramps_id: PlaceGrampsID) -> bool:
        return self._has_gramps_id(PLACE_KEY, gramps_id)

    def has_repository_gramps_id(self, gramps_id: RepositoryGrampsID) -> bool:
        return self._has_gramps_id(REPOSITORY_KEY, gramps_id)

    def has_note_gramps_id(self, gramps_id: NoteGrampsID) -> bool:
        return self._has_gramps_id(NOTE_KEY, gramps_id)

    def has_dnatest_gramps_id(self, gramps_id: DNATestGrampsID) -> bool:
        return self._has_gramps_id(DNATEST_KEY, gramps_id)

    def has_dnamatch_gramps_id(self, gramps_id: DNAMatchGrampsID) -> bool:
        return self._has_gramps_id(DNAMATCH_KEY, gramps_id)

    ################################################################
    #
    # get_*_cursor methods
    #
    ################################################################

    def get_place_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_place_data)

    def get_place_tree_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_place_tree_data)

    def get_person_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_person_data)

    def get_family_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_family_data)

    def get_event_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_event_data)

    def get_note_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_note_data)

    def get_tag_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_tag_data)

    def get_repository_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_repository_data)

    def get_media_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_media_data)

    def get_citation_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_citation_data)

    def get_source_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_source_data)

    def get_dnatest_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_dnatest_data)

    def get_dnamatch_cursor(self) -> Cursor:
        return Cursor(self._iter_raw_dnamatch_data)

    ################################################################
    #
    # iter_*_handles methods
    #
    ################################################################

    def _iter_handles(self, obj_key):
        raise NotImplementedError

    def iter_person_handles(self) -> Generator[PersonHandle]:
        """
        Return an iterator over handles for Persons in the database
        """
        return self._iter_handles(PERSON_KEY)

    def iter_family_handles(self) -> Generator[FamilyHandle]:
        """
        Return an iterator over handles for Families in the database
        """
        return self._iter_handles(FAMILY_KEY)

    def iter_citation_handles(self) -> Generator[CitationHandle]:
        """
        Return an iterator over database handles, one handle for each Citation
        in the database.
        """
        return self._iter_handles(CITATION_KEY)

    def iter_event_handles(self) -> Generator[EventHandle]:
        """
        Return an iterator over handles for Events in the database
        """
        return self._iter_handles(EVENT_KEY)

    def iter_media_handles(self) -> Generator[MediaHandle]:
        """
        Return an iterator over handles for Media in the database
        """
        return self._iter_handles(MEDIA_KEY)

    def iter_note_handles(self) -> Generator[NoteHandle]:
        """
        Return an iterator over handles for Notes in the database
        """
        return self._iter_handles(NOTE_KEY)

    def iter_place_handles(self) -> Generator[PlaceHandle]:
        """
        Return an iterator over handles for Places in the database
        """
        return self._iter_handles(PLACE_KEY)

    def iter_repository_handles(self) -> Generator[RepositoryHandle]:
        """
        Return an iterator over handles for Repositories in the database
        """
        return self._iter_handles(REPOSITORY_KEY)

    def iter_source_handles(self) -> Generator[SourceHandle]:
        """
        Return an iterator over handles for Sources in the database
        """
        return self._iter_handles(SOURCE_KEY)

    def iter_tag_handles(self) -> Generator[TagHandle]:
        """
        Return an iterator over handles for Tags in the database
        """
        return self._iter_handles(TAG_KEY)

    def iter_dnatest_handles(self) -> Generator[DNATestHandle]:
        """
        Return an iterator over handles for DNATests in the database
        """
        return self._iter_handles(DNATEST_KEY)

    def iter_dnamatch_handles(self) -> Generator[DNAMatchHandle]:
        """
        Return an iterator over handles for DNAMatches in the database
        """
        return self._iter_handles(DNAMATCH_KEY)

    ################################################################
    #
    # iter_* methods
    #
    ################################################################

    def _iter_objects(self, class_):
        """
        Iterate over items in a class.
        """
        cursor = self._get_table_func(class_.__name__, "cursor_func")
        for handle, data in cursor():
            yield self.serializer.data_to_object(data, class_)

    def iter_people(self) -> Generator[Person]:
        """Iterate over Person objects."""
        return self._iter_objects(Person)

    def iter_families(self) -> Generator[Family]:
        """Iterate over Family objects."""
        return self._iter_objects(Family)

    def iter_citations(self) -> Generator[Citation]:
        """Iterate over Citation objects."""
        return self._iter_objects(Citation)

    def iter_events(self) -> Generator[Event]:
        """Iterate over Event objects."""
        return self._iter_objects(Event)

    def iter_media(self) -> Generator[Media]:
        """Iterate over Media objects."""
        return self._iter_objects(Media)

    def iter_notes(self) -> Generator[Note]:
        """Iterate over Note objects."""
        return self._iter_objects(Note)

    def iter_places(self) -> Generator[Place]:
        """Iterate over Place objects."""
        return self._iter_objects(Place)

    def iter_repositories(self) -> Generator[Repository]:
        """Iterate over Repository objects."""
        return self._iter_objects(Repository)

    def iter_sources(self) -> Generator[Source]:
        """Iterate over Source objects."""
        return self._iter_objects(Source)

    def iter_tags(self) -> Generator[Tag]:
        """Iterate over Tag objects."""
        return self._iter_objects(Tag)

    def iter_dnatests(self) -> Generator[DNATest]:
        """Iterate over DNATest objects."""
        return self._iter_objects(DNATest)

    def iter_dnamatches(self) -> Generator[DNAMatch]:
        """Iterate over DNAMatch objects."""
        return self._iter_objects(DNAMatch)

    ################################################################
    #
    # _iter_raw_*_data methods
    #
    ################################################################

    def _iter_raw_data(self, obj_key):
        raise NotImplementedError

    def _iter_raw_person_data(self):
        """
        Return an iterator over raw Person data.
        """
        return self._iter_raw_data(PERSON_KEY)

    def _iter_raw_family_data(self):
        """
        Return an iterator over raw Family data.
        """
        return self._iter_raw_data(FAMILY_KEY)

    def _iter_raw_event_data(self):
        """
        Return an iterator over raw Event data.
        """
        return self._iter_raw_data(EVENT_KEY)

    def _iter_raw_place_data(self):
        """
        Return an iterator over raw Place data.
        """
        return self._iter_raw_data(PLACE_KEY)

    def _iter_raw_repository_data(self):
        """
        Return an iterator over raw Repository data.
        """
        return self._iter_raw_data(REPOSITORY_KEY)

    def _iter_raw_source_data(self):
        """
        Return an iterator over raw Source data.
        """
        return self._iter_raw_data(SOURCE_KEY)

    def _iter_raw_citation_data(self):
        """
        Return an iterator over raw Citation data.
        """
        return self._iter_raw_data(CITATION_KEY)

    def _iter_raw_media_data(self):
        """
        Return an iterator over raw Media data.
        """
        return self._iter_raw_data(MEDIA_KEY)

    def _iter_raw_note_data(self):
        """
        Return an iterator over raw Note data.
        """
        return self._iter_raw_data(NOTE_KEY)

    def _iter_raw_tag_data(self):
        """
        Return an iterator over raw Tag data.
        """
        return self._iter_raw_data(TAG_KEY)

    def _iter_raw_dnatest_data(self):
        """
        Return an iterator over raw DNATest data.
        """
        return self._iter_raw_data(DNATEST_KEY)

    def _iter_raw_dnamatch_data(self):
        """
        Return an iterator over raw DNAMatch data.
        """
        return self._iter_raw_data(DNAMATCH_KEY)

    def _iter_raw_place_tree_data(self):
        """
        Return an iterator over raw data in the place hierarchy.
        """
        raise NotImplementedError

    ################################################################
    #
    # get_raw_*_data methods
    #
    ################################################################

    def _get_raw_data(self, obj_key, handle):
        """
        Return raw (serialized) object from handle.
        """
        raise NotImplementedError

    def get_raw_person_data(self, handle):
        return self._get_raw_data(PERSON_KEY, handle)

    def get_raw_family_data(self, handle):
        return self._get_raw_data(FAMILY_KEY, handle)

    def get_raw_source_data(self, handle):
        return self._get_raw_data(SOURCE_KEY, handle)

    def get_raw_citation_data(self, handle):
        return self._get_raw_data(CITATION_KEY, handle)

    def get_raw_event_data(self, handle):
        return self._get_raw_data(EVENT_KEY, handle)

    def get_raw_media_data(self, handle):
        return self._get_raw_data(MEDIA_KEY, handle)

    def get_raw_place_data(self, handle):
        return self._get_raw_data(PLACE_KEY, handle)

    def get_raw_repository_data(self, handle):
        return self._get_raw_data(REPOSITORY_KEY, handle)

    def get_raw_note_data(self, handle):
        return self._get_raw_data(NOTE_KEY, handle)

    def get_raw_tag_data(self, handle):
        return self._get_raw_data(TAG_KEY, handle)

    def get_raw_dnatest_data(self, handle):
        return self._get_raw_data(DNATEST_KEY, handle)

    def get_raw_dnamatch_data(self, handle):
        return self._get_raw_data(DNAMATCH_KEY, handle)

    ################################################################
    #
    # get_raw_*_from_id_data methods
    #
    ################################################################

    def _get_raw_from_id_data(self, obj_key, gramps_id):
        raise NotImplementedError

    def _get_raw_person_from_id_data(self, gramps_id: PersonGrampsID):
        return self._get_raw_from_id_data(PERSON_KEY, gramps_id)

    def _get_raw_family_from_id_data(self, gramps_id: FamilyGrampsID):
        return self._get_raw_from_id_data(FAMILY_KEY, gramps_id)

    def _get_raw_source_from_id_data(self, gramps_id: SourceGrampsID):
        return self._get_raw_from_id_data(SOURCE_KEY, gramps_id)

    def _get_raw_citation_from_id_data(self, gramps_id: CitationGrampsID):
        return self._get_raw_from_id_data(CITATION_KEY, gramps_id)

    def _get_raw_event_from_id_data(self, gramps_id: EventGrampsID):
        return self._get_raw_from_id_data(EVENT_KEY, gramps_id)

    def _get_raw_media_from_id_data(self, gramps_id: MediaGrampsID):
        return self._get_raw_from_id_data(MEDIA_KEY, gramps_id)

    def _get_raw_place_from_id_data(self, gramps_id: PlaceGrampsID):
        return self._get_raw_from_id_data(PLACE_KEY, gramps_id)

    def _get_raw_repository_from_id_data(self, gramps_id: RepositoryGrampsID):
        return self._get_raw_from_id_data(REPOSITORY_KEY, gramps_id)

    def _get_raw_note_from_id_data(self, gramps_id: NoteGrampsID):
        return self._get_raw_from_id_data(NOTE_KEY, gramps_id)

    def _get_raw_dnatest_from_id_data(self, gramps_id: DNATestGrampsID):
        return self._get_raw_from_id_data(DNATEST_KEY, gramps_id)

    def _get_raw_dnamatch_from_id_data(self, gramps_id: DNAMatchGrampsID):
        return self._get_raw_from_id_data(DNAMATCH_KEY, gramps_id)

    ################################################################
    #
    # add_* methods
    #
    ################################################################

    def _add_base(self, obj, trans, set_gid: bool, find_func, commit_func):
        if not obj.handle:
            obj.handle = create_id()
        if (not obj.gramps_id) and set_gid:
            obj.gramps_id = find_func()
        if not obj.gramps_id:
            # give it a random value for the moment:
            obj.gramps_id = str(random.random())
        commit_func(obj, trans)
        return obj.handle

    def add_person(self, person: Person, transaction, set_gid=True):
        return self._add_base(
            person,
            transaction,
            set_gid,
            self.find_next_person_gramps_id,
            self.commit_person,
        )

    def add_family(self, family: Family, transaction, set_gid=True):
        return self._add_base(
            family,
            transaction,
            set_gid,
            self.find_next_family_gramps_id,
            self.commit_family,
        )

    def add_event(
        self, event: Event, transaction: DbTxn, set_gid: bool = True
    ) -> EventHandle:
        """Add an event and return its assigned handle."""
        return EventHandle(
            self._add_base(
                event,
                transaction,
                set_gid,
                self.find_next_event_gramps_id,
                self.commit_event,
            )
        )

    def add_place(self, place: Place, transaction, set_gid=True):
        return self._add_base(
            place,
            transaction,
            set_gid,
            self.find_next_place_gramps_id,
            self.commit_place,
        )

    def add_repository(self, repository: Repository, transaction, set_gid=True):
        return self._add_base(
            repository,
            transaction,
            set_gid,
            self.find_next_repository_gramps_id,
            self.commit_repository,
        )

    def add_source(
        self, source: Source, transaction: DbTxn, set_gid: bool = True
    ) -> SourceHandle:
        """Add a source and return its assigned handle."""
        return SourceHandle(
            self._add_base(
                source,
                transaction,
                set_gid,
                self.find_next_source_gramps_id,
                self.commit_source,
            )
        )

    def add_citation(
        self, citation: Citation, transaction: DbTxn, set_gid: bool = True
    ) -> CitationHandle:
        """Add a citation and return its assigned handle."""
        return CitationHandle(
            self._add_base(
                citation,
                transaction,
                set_gid,
                self.find_next_citation_gramps_id,
                self.commit_citation,
            )
        )

    def add_media(self, media: Media, transaction, set_gid=True):
        return self._add_base(
            media,
            transaction,
            set_gid,
            self.find_next_media_gramps_id,
            self.commit_media,
        )

    def add_note(self, note: Note, transaction, set_gid=True):
        return self._add_base(
            note, transaction, set_gid, self.find_next_note_gramps_id, self.commit_note
        )

    def add_tag(self, tag: Tag, transaction):
        if not tag.handle:
            tag.handle = create_id()
        self.commit_tag(tag, transaction)
        return tag.handle

    def add_dnatest(self, dnatest: DNATest, transaction, set_gid=True):
        return self._add_base(
            dnatest,
            transaction,
            set_gid,
            self.find_next_dnatest_gramps_id,
            self.commit_dnatest,
        )

    def add_dnamatch(self, dnamatch: DNAMatch, transaction, set_gid=True):
        return self._add_base(
            dnamatch,
            transaction,
            set_gid,
            self.find_next_dnamatch_gramps_id,
            self.commit_dnamatch,
        )

    ################################################################
    #
    # commit_* methods
    #
    ################################################################

    def _commit_base(self, obj, obj_key, trans, change_time):
        """
        Commit the specified object to the database, storing the changes as
        part of the transaction.
        """
        raise NotImplementedError

    def commit_person(
        self, person: Person, transaction: DbTxn, change_time: int | None = None
    ) -> None:
        """
        Commit the specified Person to the database, storing the changes as
        part of the transaction.
        """
        old_data = self._commit_base(person, PERSON_KEY, transaction, change_time)

        if old_data:
            old_person = self.serializer.data_to_object(old_data, Person)
            # Update gender statistics if necessary
            if old_person.gender != person.gender or (
                old_person.primary_name.first_name != person.primary_name.first_name
            ):
                self.genderStats.uncount_person(old_person)
                self.genderStats.count_person(person)
            # Update surname list if necessary
            if self._order_by_person_key(person) != self._order_by_person_key(
                old_person
            ):
                self.remove_from_surname_list(old_person)
                self.add_to_surname_list(person, transaction.batch)
        else:
            self.genderStats.count_person(person)
            self.add_to_surname_list(person, transaction.batch)

        # Other misc update tasks:
        self.individual_attributes.update(
            [
                str(attr.type)
                for attr in person.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

        self.event_role_names.update(
            [str(eref.role) for eref in person.event_ref_list if eref.role.is_custom()]
        )

        self.name_types.update(
            [
                str(name.type)
                for name in ([person.primary_name] + person.alternate_names)
                if name.type.is_custom()
            ]
        )
        all_surn = []  # new list we will use for storage
        all_surn += person.primary_name.get_surname_list()
        for asurname in person.alternate_names:
            all_surn += asurname.get_surname_list()
        self.origin_types.update(
            [str(surn.origintype) for surn in all_surn if surn.origintype.is_custom()]
        )
        self.url_types.update(
            [str(url.type) for url in person.urls if url.type.is_custom()]
        )
        attr_list = []
        for mref in person.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

    def commit_family(
        self, family: Family, transaction: DbTxn, change_time: int | None = None
    ) -> None:
        """
        Commit the specified Family to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(family, FAMILY_KEY, transaction, change_time)

        # Misc updates:
        self.family_attributes.update(
            [
                str(attr.type)
                for attr in family.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

        rel_list = []
        for ref in family.child_ref_list:
            if ref.frel.is_custom():
                rel_list.append(str(ref.frel))
            if ref.mrel.is_custom():
                rel_list.append(str(ref.mrel))
        self.child_ref_types.update(rel_list)

        self.event_role_names.update(
            [str(eref.role) for eref in family.event_ref_list if eref.role.is_custom()]
        )

        if family.type.is_custom():
            self.family_rel_types.add(str(family.type))

        attr_list = []
        for mref in family.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

    def commit_citation(self, citation, transaction, change_time=None):
        """
        Commit the specified Citation to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(citation, CITATION_KEY, transaction, change_time)

        # Misc updates:
        attr_list = []
        for mref in citation.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

        self.source_attributes.update(
            [
                str(attr.type)
                for attr in citation.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

    def commit_source(self, source, transaction, change_time=None):
        """
        Commit the specified Source to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(source, SOURCE_KEY, transaction, change_time)

        # Misc updates:
        self.source_media_types.update(
            [
                str(ref.media_type)
                for ref in source.reporef_list
                if ref.media_type.is_custom()
            ]
        )

        attr_list = []
        for mref in source.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)
        self.source_attributes.update(
            [
                str(attr.type)
                for attr in source.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

    def commit_repository(self, repository, transaction, change_time=None):
        """
        Commit the specified Repository to the database, storing the changes
        as part of the transaction.
        """
        self._commit_base(repository, REPOSITORY_KEY, transaction, change_time)

        # Misc updates:
        if repository.type.is_custom():
            self.repository_types.add(str(repository.type))

        self.url_types.update(
            [str(url.type) for url in repository.urls if url.type.is_custom()]
        )

    def commit_note(self, note, transaction, change_time=None):
        """
        Commit the specified Note to the database, storing the changes as part
        of the transaction.
        """
        self._commit_base(note, NOTE_KEY, transaction, change_time)

        # Misc updates:
        if note.type.is_custom():
            self.note_types.add(str(note.type))

    def commit_place(self, place, transaction, change_time=None):
        """
        Commit the specified Place to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(place, PLACE_KEY, transaction, change_time)

        # Misc updates:
        if place.get_type().is_custom():
            self.place_types.add(str(place.get_type()))

        self.url_types.update(
            [str(url.type) for url in place.urls if url.type.is_custom()]
        )

        attr_list = []
        for mref in place.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

    def commit_event(self, event, transaction, change_time=None):
        """
        Commit the specified Event to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(event, EVENT_KEY, transaction, change_time)

        # Misc updates:
        self.event_attributes.update(
            [
                str(attr.type)
                for attr in event.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )
        if event.type.is_custom():
            self.event_names.add(str(event.type))
        attr_list = []
        for mref in event.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

    def commit_tag(self, tag, transaction, change_time=None):
        """
        Commit the specified Tag to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(tag, TAG_KEY, transaction, change_time)

    def commit_media(self, media, transaction, change_time=None):
        """
        Commit the specified Media to the database, storing the changes
        as part of the transaction.
        """
        self._commit_base(media, MEDIA_KEY, transaction, change_time)

        # Misc updates:
        self.media_attributes.update(
            [
                str(attr.type)
                for attr in media.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

    def commit_dnatest(self, dnatest, transaction, change_time=None):
        """
        Commit the specified DNATest to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(dnatest, DNATEST_KEY, transaction, change_time)

        attr_list = []
        for mref in dnatest.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

        self.dnatest_attributes.update(
            [
                str(attr.type)
                for attr in dnatest.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

    def commit_dnamatch(self, dnamatch, transaction, change_time=None):
        """
        Commit the specified DNAMatch to the database, storing the changes as
        part of the transaction.
        """
        self._commit_base(dnamatch, DNAMATCH_KEY, transaction, change_time)

        attr_list = []
        for mref in dnamatch.media_list:
            attr_list += [
                str(attr.type)
                for attr in mref.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        self.media_attributes.update(attr_list)

        self.dnamatch_attributes.update(
            [
                str(attr.type)
                for attr in dnamatch.attribute_list
                if attr.type.is_custom() and str(attr.type)
            ]
        )

    def _after_commit(self, transaction):
        """
        Post-transaction commit processing
        """
        # Reset callbacks if necessary
        if not transaction.batch and not len(transaction):
            return
        if self.undo_callback:
            self.undo_callback(
                None
                if transaction.batch
                else _("_Undo %s") % transaction.get_description()
            )
        if self.redo_callback:
            self.redo_callback(None)
        if self.undo_history_callback:
            self.undo_history_callback()

    ################################################################
    #
    # remove_* methods
    #
    ################################################################

    def _do_remove(self, handle, transaction, obj_key):
        raise NotImplementedError

    def remove_person(self, handle, transaction):
        """
        Remove the Person specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, PERSON_KEY)

    def remove_source(self, handle, transaction):
        """
        Remove the Source specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, SOURCE_KEY)

    def remove_citation(self, handle, transaction):
        """
        Remove the Citation specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, CITATION_KEY)

    def remove_event(self, handle, transaction):
        """
        Remove the Event specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, EVENT_KEY)

    def remove_media(self, handle, transaction):
        """
        Remove the MediaPerson specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, MEDIA_KEY)

    def remove_place(self, handle, transaction):
        """
        Remove the Place specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, PLACE_KEY)

    def remove_family(self, handle, transaction):
        """
        Remove the Family specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, FAMILY_KEY)

    def remove_repository(self, handle, transaction):
        """
        Remove the Repository specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, REPOSITORY_KEY)

    def remove_note(self, handle, transaction):
        """
        Remove the Note specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, NOTE_KEY)

    def remove_tag(self, handle, transaction):
        """
        Remove the Tag specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, TAG_KEY)

    def remove_dnatest(self, handle, transaction):
        """
        Remove the DNATest specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, DNATEST_KEY)

    def remove_dnamatch(self, handle, transaction):
        """
        Remove the DNAMatch specified by the database handle from the
        database, preserving the change in the passed transaction.
        """
        self._do_remove(handle, transaction, DNAMATCH_KEY)

    ################################################################
    #
    # get_*_types methods
    #
    ################################################################

    def get_event_attribute_types(self):
        """
        Return a list of all Attribute types assocated with Event instances
        in the database.
        """
        return list(self.event_attributes)

    def get_event_types(self):
        """
        Return a list of all event types in the database.
        """
        return list(self.event_names)

    def get_person_event_types(self):
        """
        Deprecated:  Use get_event_types
        """
        return list(self.event_names)

    def get_person_attribute_types(self):
        """
        Return a list of all Attribute types assocated with Person instances
        in the database.
        """
        return list(self.individual_attributes)

    def get_family_attribute_types(self):
        """
        Return a list of all Attribute types assocated with Family instances
        in the database.
        """
        return list(self.family_attributes)

    def get_family_event_types(self):
        """
        Deprecated:  Use get_event_types
        """
        return list(self.event_names)

    def get_media_attribute_types(self):
        """
        Return a list of all Attribute types assocated with Media and MediaRef
        instances in the database.
        """
        return list(self.media_attributes)

    def get_family_relation_types(self):
        """
        Return a list of all relationship types assocated with Family
        instances in the database.
        """
        return list(self.family_rel_types)

    def get_child_reference_types(self):
        """
        Return a list of all child reference types assocated with Family
        instances in the database.
        """
        return list(self.child_ref_types)

    def get_event_roles(self):
        """
        Return a list of all custom event role names assocated with Event
        instances in the database.
        """
        return list(self.event_role_names)

    def get_name_types(self):
        """
        Return a list of all custom names types assocated with Person
        instances in the database.
        """
        return list(self.name_types)

    def get_origin_types(self):
        """
        Return a list of all custom origin types assocated with Person/Surname
        instances in the database.
        """
        return list(self.origin_types)

    def get_repository_types(self):
        """
        Return a list of all custom repository types assocated with Repository
        instances in the database.
        """
        return list(self.repository_types)

    def get_note_types(self):
        """
        Return a list of all custom note types assocated with Note instances
        in the database.
        """
        return list(self.note_types)

    def get_source_attribute_types(self):
        """
        Return a list of all Attribute types assocated with Source/Citation
        instances in the database.
        """
        return list(self.source_attributes)

    def get_dnatest_attribute_types(self):
        """
        Return a list of all Attribute types associated with DNATest instances
        in the database.
        """
        return list(self.dnatest_attributes)

    def get_dnamatch_attribute_types(self):
        """
        Return a list of all Attribute types associated with DNAMatch instances
        in the database.
        """
        return list(self.dnamatch_attributes)

    def get_source_media_types(self):
        """
        Return a list of all custom source media types assocated with Source
        instances in the database.
        """
        return list(self.source_media_types)

    def get_url_types(self):
        """
        Return a list of all custom url types assocated with Url instances
        in the database.
        """
        return list(self.url_types)

    def get_place_types(self):
        """
        Return a list of all custom place types assocated with Place instances
        in the database.
        """
        return list(self.place_types)

    ################################################################
    #
    # get_*_bookmarks methods
    #
    ################################################################

    def get_bookmarks(self):
        return self.bookmarks

    def get_citation_bookmarks(self):
        return self.citation_bookmarks

    def get_event_bookmarks(self):
        return self.event_bookmarks

    def get_family_bookmarks(self):
        return self.family_bookmarks

    def get_media_bookmarks(self):
        return self.media_bookmarks

    def get_note_bookmarks(self):
        return self.note_bookmarks

    def get_place_bookmarks(self):
        return self.place_bookmarks

    def get_repo_bookmarks(self):
        return self.repo_bookmarks

    def get_source_bookmarks(self):
        return self.source_bookmarks

    def get_dnatest_bookmarks(self):
        return self.dnatest_bookmarks

    def get_dnamatch_bookmarks(self):
        return self.dnamatch_bookmarks

    ################################################################
    #
    # Other methods
    #
    ################################################################

    def get_default_handle(self) -> PersonHandle | None:
        """Read the saved home person handle, if set."""
        handle: PersonHandle | None = self._get_metadata("default-person-handle", None)
        return handle

    def get_default_person(self) -> Person | None:
        """Resolve the saved home person in this tree."""
        handle = self.get_default_handle()
        if handle:
            return self.get_person_from_handle(handle)
        return None

    def set_default_person_handle(self, handle: PersonHandle | None) -> None:
        """Set or clear the home person and notify the views."""
        self._set_metadata("default-person-handle", handle)
        self.emit("home-person-changed")

    def get_mediapath(self):
        return self._get_metadata("media-path", None)

    def set_mediapath(self, mediapath):
        return self._set_metadata("media-path", mediapath)

    def get_surname_list(self):
        """
        Return the list of locale-sorted surnames contained in the database.
        """
        return self.surname_list

    def add_to_surname_list(self, person, batch_transaction):
        """
        Add surname to surname list
        """
        if batch_transaction:
            return
        name = None
        primary_name = person.get_primary_name()
        if primary_name:
            surname_list = primary_name.get_surname_list()
            if len(surname_list) > 0:
                name = surname_list[0].surname
        if name is None:
            return
        i = bisect.bisect(self.surname_list, name)
        if 0 < i <= len(self.surname_list):
            if self.surname_list[i - 1] != name:
                self.surname_list.insert(i, name)
        else:
            self.surname_list.insert(i, name)

    def remove_from_surname_list(self, person):
        """
        Check whether there are persons with the same surname left in
        the database.

        If not then we need to remove the name from the list.
        The function must be overridden in the derived class.
        """
        name = None
        primary_name = person.get_primary_name()
        if primary_name:
            surname_list = primary_name.get_surname_list()
            if len(surname_list) > 0:
                name = surname_list[0].surname
        if name is None:
            return
        if name in self.surname_list:
            self.surname_list.remove(name)

    def get_gender_stats(self):
        """
        Returns a dictionary of
        {given_name: (male_count, female_count, unknown_count)}
        """
        raise NotImplementedError

    def save_gender_stats(self, gstats):
        raise NotImplementedError

    def get_researcher(self):
        return self.owner

    def set_researcher(self, owner):
        self.owner.set_from(owner)

    def request_rebuild(self):
        self.emit("person-rebuild")
        self.emit("family-rebuild")
        self.emit("place-rebuild")
        self.emit("source-rebuild")
        self.emit("citation-rebuild")
        self.emit("media-rebuild")
        self.emit("event-rebuild")
        self.emit("repository-rebuild")
        self.emit("note-rebuild")
        self.emit("tag-rebuild")
        self.emit("dnatest-rebuild")
        self.emit("dnamatch-rebuild")

    def get_save_path(self):
        return self._directory

    def _set_save_path(self, directory):
        self._directory = directory
        if directory:
            self.full_name = os.path.abspath(self._directory)
            self.path = self.full_name
            self.brief_name = os.path.basename(self._directory)
        else:
            self.full_name = None
            self.path = None
            self.brief_name = None

    def report_bm_change(self):
        """
        Add 1 to the number of bookmark changes during this session.
        """
        self._bm_changes += 1

    def db_has_bm_changes(self):
        """
        Return whether there were bookmark changes during the session.
        """
        return self._bm_changes > 0

    def get_undodb(self):
        return self.undodb

    def undo(self, update_history: bool = True) -> bool:
        """Undo only when the current tree has a live journal."""
        journal: DbUndo | None = self.undodb
        if not self.is_open() or journal is None:
            return False
        return journal.undo(update_history)

    def redo(self, update_history: bool = True) -> bool:
        """Redo only when the current tree has a live journal."""
        journal: DbUndo | None = self.undodb
        if not self.is_open() or journal is None:
            return False
        return journal.redo(update_history)

    def get_summary(self):
        """
        Returns dictionary of summary item.
        Should include, if possible:

        _("Number of people")
        _("Version")
        _("Data version")
        """
        return {
            _("Number of people"): self.get_number_of_people(),
            _("Number of families"): self.get_number_of_families(),
            _("Number of sources"): self.get_number_of_sources(),
            _("Number of citations"): self.get_number_of_citations(),
            _("Number of events"): self.get_number_of_events(),
            _("Number of media"): self.get_number_of_media(),
            _("Number of places"): self.get_number_of_places(),
            _("Number of repositories"): self.get_number_of_repositories(),
            _("Number of notes"): self.get_number_of_notes(),
            _("Number of tags"): self.get_number_of_tags(),
            _("Schema version"): ".".join([str(v) for v in self.VERSION]),
        }

    def _order_by_person_key(self, person):
        """
        All non pa/matronymic surnames are used in indexing.
        pa/matronymic not as they change for every generation!
        returns a byte string
        """
        order_by = ""
        if person.primary_name:
            order_by_list = [
                surname.surname + " " + person.primary_name.first_name
                for surname in person.primary_name.surname_list
                if (
                    int(surname.origintype)
                    not in [NameOriginType.PATRONYMIC, NameOriginType.MATRONYMIC]
                )
            ]
            order_by = " ".join(order_by_list)
        return glocale.sort_key(order_by)

    def _get_person_data(self, person):
        """
        Given a Person, return primary_name.first_name and surname.
        """
        given_name = ""
        surname = ""
        if person:
            primary_name = person.get_primary_name()
            if primary_name:
                given_name = primary_name.get_first_name()
                surname_list = primary_name.get_surname_list()
                if len(surname_list) > 0:
                    surname_obj = surname_list[0]
                    if surname_obj:
                        surname = surname_obj.surname
        return (given_name, surname)

    def _get_place_data(self, place):
        """
        Given a Place, return the first PlaceRef handle.
        """
        enclosed_by = ""
        for placeref in place.get_placeref_list():
            enclosed_by = placeref.ref
            break
        return enclosed_by

    def _gramps_upgrade(self, version, directory, callback=None):
        """
        Here we do the calls for stepwise schema upgrades.
        We assume that we need to rebuild secondary and reference maps.
        """
        UpdateCallback.__init__(self, callback)

        start = time.time()

        from gramps.gen.db.upgrade import (
            gramps_upgrade_14,
            gramps_upgrade_15,
            gramps_upgrade_16,
            gramps_upgrade_17,
            gramps_upgrade_18,
            gramps_upgrade_19,
            gramps_upgrade_20,
            gramps_upgrade_21,
            gramps_upgrade_22,
            gramps_upgrade_23,
        )

        if version < 14:
            gramps_upgrade_14(self)
        if version < 15:
            gramps_upgrade_15(self)
        if version < 16:
            self.upgrade_statistics = gramps_upgrade_16(self)
        if version < 17:
            gramps_upgrade_17(self)
        if version < 18:
            gramps_upgrade_18(self)
        if version < 19:
            gramps_upgrade_19(self)
        if version < 20:
            gramps_upgrade_20(self)
        if version < 21:
            gramps_upgrade_21(self)
        if version < 22:
            gramps_upgrade_22(self)
        if version < 23:
            gramps_upgrade_23(self)

        self.rebuild_secondary(callback)
        self.reindex_reference_map(callback)
        self.surname_list = self.get_surname_list()
        self.reset()

        self.set_schema_version(self.VERSION[0])
        LOG.debug("Upgrade time: %d seconds", int(time.time() - start))

    def get_schema_version(self):
        """Return current schema version as an int"""
        return int(self._get_metadata("version", default="0"))

    def set_schema_version(self, value):
        """set the current schema version"""
        self._set_metadata("version", str(value))

    def set_serializer(self, serializer_name):
        """
        Set the serializer to 'blob' or 'json'
        """
        if serializer_name == "blob":
            self.serializer = BlobSerializer
        elif serializer_name == "json":
            self.serializer = JSONSerializer


Database = DbGeneric
