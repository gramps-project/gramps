#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2004-2006 Donald N. Allingham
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
Exports the DbTxn class for managing Gramps transactions and the undo
database.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations

import logging
import pickle
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..const import GRAMPS_LOCALE as glocale
from ..lib.json_utils import DataDict, remove_object
from ..lib.serialize import read_legacy_value
from ..types import AnyHandle
from .dbconst import DBLOGNAME, KEY_TO_NAME_MAP, REFERENCE_KEY, TXNADD, TXNDEL, TXNUPD

if TYPE_CHECKING:
    from .base import DbWriteBase

_LOG = logging.getLogger(DBLOGNAME)
_ = glocale.translation.gettext
_Key = AnyHandle | tuple[AnyHandle, AnyHandle]
_Change = tuple[int, int, _Key, Any, Any]


def _snapshot(data: Any) -> Any:
    """Discard cached objects without changing legacy tuple or reference layouts."""
    if isinstance(data, dict):
        return remove_object(data) if "_object" in data else dict(data)
    return data


# -------------------------------------------------------------------------
#
# Gramps transaction class
#
# -------------------------------------------------------------------------
class DbTxn(defaultdict[tuple[int, int], list[tuple[_Key, Any]]]):
    """
    Define a group of database commits that define a single logical operation.
    """

    __slots__ = (
        "msg",
        "commitdb",
        "db",
        "batch",
        "first",
        "last",
        "start_time",
        "__dict__",
    )

    timestamp: float

    def __enter__(self) -> DbTxn:
        """
        Context manager entry method
        """
        _LOG.debug("    DbTxn %s entered", hex(id(self)))
        self.start_time = time.time()
        self.db.transaction_begin(self)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> Literal[False]:
        """
        Context manager exit method
        """
        if exc_type is None:
            self.db.transaction_commit(self)
        else:
            self.db.transaction_abort(self)

        _LOG.debug(
            "DbTxn %s exited in %.2f seconds",
            hex(id(self)),
            time.time() - self.start_time,
            stacklevel=2,
        )
        return False

    def __init__(
        self, msg: str, grampsdb: DbWriteBase, batch: bool = False, **kwargs: object
    ) -> None:
        """
        Create a new transaction.

        The grampsdb should have transaction_begin/commit/abort methods, and
        a get_undodb method to store undo actions.

        A Transaction instance can be created directly, but it is advised to
        use a context to do this. Like this the user must not worry about
        calling the transaction_xx methods on the database.

        The grampsdb parameter is a reference to the DbWrite object to which
        this transaction will be applied.
        grampsdb.get_undodb() should return a list-like interface that
        stores the commit data. This could be a simple list, or a RECNO-style
        database object.

        The data structure used to handle the transactions (see the add method)
        is a Python dictionary where:

        key = (object type, transaction type) where:
            object type = the numeric type of an object. These are
                          defined as PERSON_KEY = 0, FAMILY_KEY = 1, etc.
                          as imported from dbconst.
            transaction type = a numeric representation of the type of
                          transaction: TXNADD = 0, TXNUPD = 1, TXNDEL = 2

        data = Python list where:
            list element = (handle, data) where:
                handle = handle (database key) of the object in the transaction
                data = pickled representation of the object
        """

        _LOG.debug("DbTxn %s created, batch=%s", hex(id(self)), batch, stacklevel=2)
        super().__init__(list)

        self.msg = msg
        self.commitdb = grampsdb.get_undodb()
        self.db = grampsdb
        self.batch = batch
        for key, value in kwargs.items():
            setattr(self, key, value)
        self.first: int | None = None
        self.last: int | None = None
        self.start_time = 0.0
        self._completion: list[Callable[[bool], None]] = []

    def on_completion(self, callback: Callable[[bool], None]) -> None:
        """Defer dependent in-memory updates until storage confirms the outcome."""
        self._completion.append(callback)

    def finish(self, committed: bool) -> None:
        """Publish in order, or unwind in reverse, without retaining observers."""
        callbacks, self._completion = self._completion, []
        if not committed:
            callbacks.reverse()
        for callback in callbacks:
            try:
                callback(committed)
            except Exception:
                _LOG.warning("Transaction completion observer failed")

    def get_description(self) -> str:
        """
        Return the text string that describes the logical operation performed
        by the Transaction.
        """
        return self.msg

    def set_description(self, msg: str) -> None:
        """
        Set the text string that describes the logical operation performed by
        the Transaction.
        """
        self.msg = msg

    def add(
        self, obj_type: int, trans_type: int, handle: _Key, old_data: Any, new_data: Any
    ) -> None:
        """
        Add a commit operation to the Transaction.

        The obj_type is a constant that indicates what type of PrimaryObject
        is being added. The handle is the object's database handle, and the
        data is the tuple returned by the object's serialize method.
        """
        record = (
            obj_type,
            trans_type,
            handle,
            _snapshot(old_data),
            _snapshot(new_data),
        )
        self.last = self.commitdb.append(pickle.dumps(record, protocol=4))
        if self.last is None:
            self.last = len(self.commitdb) - 1
        if self.first is None:
            self.first = self.last
        self[(obj_type, trans_type)].append((handle, new_data))

    def get_recnos(self, reverse: bool = False) -> Sequence[int]:
        """
        Return a list of record numbers associated with the transaction.

        While the list is an arbitrary index of integers, it can be used
        to indicate record numbers for a database.
        """

        if self.first is None or self.last is None:
            return []
        if not reverse:
            return range(self.first, self.last + 1)
        return range(self.last, self.first - 1, -1)

    def get_record(self, recno: int) -> _Change:
        """Read an owned change without restoring executable application objects."""
        if (
            self.first is None
            or self.last is None
            or not self.first <= recno <= self.last
        ):
            raise IndexError(recno)
        record = read_legacy_value(self.commitdb[recno])
        if not isinstance(record, tuple) or len(record) != 5:
            raise pickle.UnpicklingError(_("Invalid transaction record."))
        kind, operation, handle, before, after = record
        if (
            type(kind) is not int
            or (kind not in KEY_TO_NAME_MAP and kind != REFERENCE_KEY)
            or type(operation) is not int
            or operation not in (TXNADD, TXNDEL, TXNUPD)
            or (before is None) != (operation == TXNADD)
            or (after is None) != (operation == TXNDEL)
        ):
            raise pickle.UnpicklingError(_("Invalid transaction record."))
        for value in (before, after):
            if value is None:
                continue
            if kind == REFERENCE_KEY:
                valid = (
                    isinstance(value, tuple)
                    and len(value) == 4
                    and handle == (value[0], value[2])
                )
            elif isinstance(value, dict):
                valid = value.get("handle") == handle and "_object" not in value
            else:
                valid = isinstance(value, tuple) and bool(value) and value[0] == handle
            if not valid:
                raise pickle.UnpicklingError(_("Invalid transaction record."))
        return (
            kind,
            operation,
            handle,
            DataDict(before) if isinstance(before, dict) else before,
            DataDict(after) if isinstance(after, dict) else after,
        )

    def __len__(self) -> int:
        """
        Return the number of commits associated with the Transaction.
        """
        if self.first is None or self.last is None:
            return 0
        return self.last - self.first + 1
