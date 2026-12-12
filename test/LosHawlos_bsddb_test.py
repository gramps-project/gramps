#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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

"""Exercise the optional Berkeley environment in a private directory."""

import unittest
from contextlib import closing
from tempfile import TemporaryDirectory


class BerkeleyEnvironmentTest(unittest.TestCase):
    """Require a usable transaction environment when the binding is installed."""

    def test_environment_transactions(self) -> None:
        """Open, abort and commit without touching the configured tree catalogue."""
        try:
            from berkeleydb import db
        except ModuleNotFoundError as error:
            if error.name != "berkeleydb":
                raise
            try:
                from bsddb3 import db
            except ModuleNotFoundError as fallback:
                if fallback.name != "bsddb3":
                    raise
                self.skipTest("No Berkeley DB bindings installed")
        with TemporaryDirectory() as directory, closing(db.DBEnv()) as environment:
            environment.set_cachesize(0, 0x2000000)
            environment.set_lk_max_locks(25000)
            environment.set_lk_max_objects(25000)
            if hasattr(environment, "log_set_config") and hasattr(
                db, "DB_LOG_AUTO_REMOVE"
            ):
                environment.log_set_config(db.DB_LOG_AUTO_REMOVE, True)
            else:
                environment.set_flags(db.DB_LOG_AUTOREMOVE, True)
            flags = (
                db.DB_CREATE
                | db.DB_RECOVER
                | db.DB_PRIVATE
                | db.DB_INIT_MPOOL
                | db.DB_INIT_LOCK
                | db.DB_INIT_LOG
                | db.DB_INIT_TXN
                | db.DB_THREAD
            )
            environment.open(directory, flags)
            environment.txn_begin().abort()
            environment.txn_begin().commit()
            self.assertEqual(environment.txn_stat()["nactive"], 0)


if __name__ == "__main__":
    unittest.main()
