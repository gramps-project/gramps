#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2016       Tim G L Lyons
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

"""Exercise cross-record transactions without creating a profile tree."""

import unittest
from contextlib import closing
from tempfile import TemporaryDirectory

from gramps.gen.db import DbTxn
from gramps.gen.lib import Person, Source
from gramps.plugins.db.dbapi.sqlite import SQLite


class DurableTransactionTest(unittest.TestCase):
    """Check mixed transaction outcomes after opening a new connection."""

    def test_abort_then_commit_and_reopen(self) -> None:
        """A rejected source and person cannot leak into the next transaction."""
        with TemporaryDirectory() as directory:
            with closing(SQLite()) as tree:
                tree.load(directory)
                with DbTxn("First fictional person", tree) as first:
                    person = Person()
                    person.get_primary_name().set_first_name("Rowan")
                    handle = tree.add_person(person, first)
                with self.assertRaisesRegex(ValueError, "cancelled"):
                    with DbTxn("Abandoned fictional records", tree) as abandoned:
                        tree.add_person(Person(), abandoned)
                        tree.add_source(Source(), abandoned)
                        raise ValueError("cancelled")
                with DbTxn("Fictional source", tree) as last:
                    source = Source()
                    source.set_title("Fictional register")
                    source_handle = tree.add_source(source, last)
            with closing(SQLite()) as reopened:
                reopened.load(directory)
                self.assertEqual(reopened.get_person_handles(), [handle])
                self.assertEqual(reopened.get_source_handles(), [source_handle])
                saved = reopened.get_person_from_handle(handle)
                self.assertEqual(saved.get_primary_name().get_first_name(), "Rowan")
                self.assertEqual(
                    reopened.get_source_from_handle(source_handle).get_title(),
                    "Fictional register",
                )


if __name__ == "__main__":
    unittest.main()
