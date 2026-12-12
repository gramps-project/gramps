#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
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
Provide the database state class
"""

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
from collections.abc import Callable
import logging
from typing import Any

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from .db import DbReadBase
from .const import GRAMPS_LOCALE as glocale
from .errors import ValidationError
from .proxy.proxybase import ProxyDbBase
from .utils.callback import Callback
from .config import config
from .db.dbconst import DBLOGNAME
from .db.dummydb import DummyDb

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
_ = glocale.translation.gettext
_LOG = logging.getLogger(DBLOGNAME)


class DbState(Callback):
    """
    Provide a class to encapsulate the state of the database.
    """

    __signals__ = {
        "database-changed": ((DbReadBase, ProxyDbBase),),
        "no-database": None,
    }

    def __init__(self) -> None:
        """Start with an empty, read-only database and no prior views."""
        Callback.__init__(self)
        self._db: DbReadBase = DummyDb()
        self.open = False  #  Deprecated - use DbState.is_open()
        self.stack: list[DbReadBase] = []

    @property
    def db(self) -> DbReadBase:
        """Return the current view without unwrapping its privacy controls."""
        return self._db

    @db.setter
    def db(self, database: DbReadBase) -> None:
        """Retire previous views on replacement, including direct add-on assignment."""
        if database is not getattr(self, "_db", None):
            self.stack.clear()
        self._db = database

    @db.deleter
    def db(self) -> None:
        """Allow a temporary database binding to be removed without restoring views."""
        self.stack.clear()
        del self._db

    def is_open(self) -> bool:
        """
        Returns True if DbState.db refers to a database object instance, AND the
        database is open.

        This tests both for the existence of the database and its being open, so
        that for the time being, the use of the dummy database on closure can
        continue, but at some future time, this could be altered to just set the
        database to none.

        This replaces tests on DbState.open, DbState.db, DbState.db.is_open()
        and DbState.db.db_is_open all of which are deprecated.
        """
        if __debug__ and _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug("calling %s.is_open()", type(self).__name__, stacklevel=2)
        database: DbReadBase | None = getattr(self, "_db", None)
        return database is not None and database.is_open()

    def change_database(self, database: DbReadBase | None) -> None:
        """
        Closes the existing db, and opens a new one.
        Retained for backward compatibility.
        """
        if database:
            self.emit("no-database", ())
            if self.is_open():
                self.db.close()
            self.stack.clear()
            self.change_database_noclose(database)

    def change_database_noclose(self, database: DbReadBase) -> None:
        """Prepare ID prefixes before replacing the active database."""
        database.set_prefixes(
            config.get("preferences.iprefix"),
            config.get("preferences.oprefix"),
            config.get("preferences.fprefix"),
            config.get("preferences.sprefix"),
            config.get("preferences.cprefix"),
            config.get("preferences.pprefix"),
            config.get("preferences.eprefix"),
            config.get("preferences.rprefix"),
            config.get("preferences.nprefix"),
            config.get("preferences.tprefix"),
            config.get("preferences.mprefix"),
        )
        self.db = database
        self.open = True

    def signal_change(self) -> None:
        """
        Emits the database-changed signal with the new database
        """
        self.emit("database-changed", (self.db,))

    def no_database(self) -> None:
        """
        Closes the database without a new database (except for the DummyDb)
        """
        self.emit("no-database", ())
        if self.is_open():
            self.db.close()
        self.db = DummyDb()
        self.open = False
        self.emit("database-changed", (self.db,))

    def get_database(self) -> DbReadBase:
        """
        Get a reference to the current database.
        """
        return self.db

    def apply_proxy(
        self, proxy: Callable[..., DbReadBase], *args: Any, **kwargs: Any
    ) -> None:
        """
        Add a proxy to the current database. Use pop_proxy() to
        revert to previous db.

        >>> dbstate.apply_proxy(gramps.gen.proxy.LivingProxyDb, 0)
        >>> dbstate.apply_proxy(gramps.gen.proxy.PrivateProxyDb)

        >>> from gramps.gen.filters.rules.person import (IsDescendantOf,
                                                         IsAncestorOf)
        >>> from gramps.gen.filters import GenericFilter
        >>> filter = GenericFilter()
        >>> filter.set_logical_op("or")
        >>> filter.add_rule(IsDescendantOf([db.get_default_person().gramps_id,
                                            True]))
        >>> filter.add_rule(IsAncestorOf([db.get_default_person().gramps_id,
                                          True]))
        >>> dbstate.apply_proxy(gramps.gen.proxy.FilterProxyDb, filter)
        """
        previous = self.db
        view = proxy(previous, *args, **kwargs)
        if self.db is not previous:
            raise ValidationError(
                _("The family tree changed while preparing the view.")
            )
        self.stack.append(previous)
        self._db = view
        self.emit("database-changed", (self.db,))

    def pop_proxy(self) -> None:
        """
        Remove the previously applied proxy.

        >>> dbstate.apply_proxy(gen.proxy.LivingProxyDb, 1)
        >>> dbstate.pop_proxy()
        >>> dbstate.apply_proxy(gen.proxy.PrivateProxyDb)
        >>> dbstate.pop_proxy()
        """
        self._db = self.stack.pop()
        self.emit("database-changed", (self.db,))
