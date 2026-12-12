#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2015 Douglas S. Blank <doug.blank@gmail.com>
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

"""
Base class for undo/redo functionality.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations

import time
from abc import ABCMeta, abstractmethod
from collections import deque
from types import TracebackType
from typing import Any, Literal

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from .txn import DbTxn


# -------------------------------------------------------------------------
#
# DbUndo class
#
# -------------------------------------------------------------------------
class DbUndo(metaclass=ABCMeta):
    """
    Base class for the Gramps undo/redo manager.  Needs to be subclassed
    for use with a real backend.
    """

    __slots__ = ("undodb", "db", "undo_history_timestamp", "undoq", "redoq")

    def __init__(self, db: Any) -> None:
        """
        Class constructor. Set up main instance variables
        """
        self.db = db
        self.undoq: deque[DbTxn] = deque()
        self.redoq: deque[DbTxn] = deque()
        self.undo_history_timestamp = time.time()

    def clear(self) -> None:
        """
        Clear the undo/redo list (but not the backing storage)
        """
        self.undoq.clear()
        self.redoq.clear()
        self.undo_history_timestamp = time.time()

    def __enter__(self, value: str | None = None) -> DbUndo:
        """
        Context manager method to establish the context
        """
        self.open(value)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> Literal[False]:
        """
        Context manager method to finish the context
        """
        self.close()
        return False

    @abstractmethod
    def open(self, value: str | None) -> None:
        """
        Open the backing storage.  Needs to be overridden in the derived
        class.
        """

    @abstractmethod
    def close(self) -> None:
        """
        Close the backing storage.  Needs to be overridden in the derived
        class.
        """

    @abstractmethod
    def append(self, value: bytes) -> int | None:
        """
        Add a new entry on the end.  Needs to be overridden in the derived
        class.
        """

    @abstractmethod
    def __getitem__(self, index: int) -> bytes:
        """
        Returns an entry by index number.  Needs to be overridden in the
        derived class.
        """

    @abstractmethod
    def __setitem__(self, index: int, value: bytes) -> None:
        """
        Set an entry to a value.  Needs to be overridden in the derived class.
        """

    @abstractmethod
    def __len__(self) -> int:
        """
        Returns the number of entries.  Needs to be overridden in the derived
        class.
        """

    @abstractmethod
    def _redo(self, update_history: bool) -> bool:
        """Reapply one previously undone change."""

    @abstractmethod
    def _undo(self, update_history: bool) -> bool:
        """Revert one committed change."""

    def commit(self, txn: DbTxn, msg: str) -> None:
        """
        Commit the transaction to the undo/redo database.  "txn" should be
        an instance of Gramps transaction class
        """
        txn.set_description(msg)
        txn.timestamp = time.time()
        self.undoq.append(txn)
        self._after_commit(txn)

    def _after_commit(self, transaction: DbTxn) -> None:
        """
        Post-transaction commit processing.
        """

    def undo(self, update_history: bool = True) -> bool:
        """
        Undo a previously committed transaction
        """
        if self.db.readonly or self.undo_count == 0:
            return False
        return self._undo(update_history)

    def redo(self, update_history: bool = True) -> bool:
        """
        Redo a previously committed, then undone, transaction
        """
        if self.db.readonly or self.redo_count == 0:
            return False
        return self._redo(update_history)

    @property
    def undo_count(self) -> int:
        """Count available undo operations."""
        return len(self.undoq)

    @property
    def redo_count(self) -> int:
        """Count available redo operations."""
        return len(self.redoq)
