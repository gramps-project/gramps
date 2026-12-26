#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2016 Tom Samstag
# Copyright (C) 2025 Doug Blank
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
Unittest that tests person-specific filter rules
"""

import unittest
import os

from ...db import DbTxn
from ...db.utils import import_as_dict, make_database
from ...const import TEST_DIR
from ...user import User
from ...lib import Event, EventRef, Place, PlaceRef, Tag
from ...lib.person import Person
from ...lib.json_utils import remove_object
from ...types import TagHandle

from ...proxy import (
    LivingProxyDb,
    PrivateProxyDb,
    ReferencedBySelectionProxyDb,
)

EXAMPLE = os.path.join(TEST_DIR, "example.gramps")


class PrivateProxyTest(unittest.TestCase):
    """
    Person rule tests.
    """

    @classmethod
    def setUpClass(cls):
        """
        Import example database.
        """
        cls.db = PrivateProxyDb(
            import_as_dict(
                EXAMPLE,
                User(),
                # the test results depend on specific grampsIds, so we need to use the same prefixes as the example database
                person_prefix="I%04d",
                media_prefix="O%04d",
                family_prefix="F%04d",
                source_prefix="S%04d",
                citation_prefix="C%04d",
                place_prefix="P%04d",
                event_prefix="E%04d",
                repository_prefix="R%04d",
                note_prefix="N%04d",
            )
        )

    def assertDataEquals(self, data1, data2):
        self.assertIsInstance(data1, dict)
        self.assertIsInstance(data2, dict)
        self.assertEqual(
            remove_object(data1),
            remove_object(data2),
        )

    def test_person_count(self):
        count = self.db.get_number_of_people()
        # One private person:
        self.assertEqual(count, 2127)
        # No proxy:
        count = self.db.basedb.get_number_of_people()
        self.assertEqual(count, 2128)

    def test_private_person_data(self):
        # A private person:
        handle = "0GDKQC54XKSWZKEBWW"
        data = self.db.get_raw_person_data(handle)
        self.assertIs(data, None)
        # But they are visible without proxy:
        data = self.db.basedb.get_raw_person_data(handle)
        self.assertIsNot(data, None)

    def test_not_private_person_data(self):
        # A non-private person:
        handle = "0FWJQCLYEP736P3YZK"
        data = self.db.get_raw_person_data(handle)
        self.assertIsNot(data, None)
        self.assertIsInstance(data, dict)
        self.assertEqual(data.handle, handle)
        # Should be same:
        data_orig = self.db.basedb.get_raw_person_data(handle)
        self.assertDataEquals(data, data_orig)

    def test_private_person(self):
        # A private person:
        handle = "0GDKQC54XKSWZKEBWW"
        person = self.db.get_person_from_handle(handle)
        self.assertIs(person, None)
        # But they are visible without proxy:
        person = self.db.basedb.get_person_from_handle(handle)
        self.assertIsNot(person, None)

    def test_not_private_person(self):
        # A non-private person:
        handle = "0FWJQCLYEP736P3YZK"
        person = self.db.get_person_from_handle(handle)
        self.assertIsNot(person, None)
        self.assertIsInstance(person, Person)
        person_orig = self.db.basedb.get_person_from_handle(handle)
        # Same person:
        self.assertEqual(person.gramps_id, person_orig.gramps_id)

    def test_person_with_private_data(self):
        # A person with private data:
        handle = "GNUJQCL9MD64AM56OH"
        person = self.db.get_person_from_handle(handle)
        self.assertTrue(len(person.attribute_list) == 2)
        # Unfiltered person has three attributes
        person = self.db.basedb.get_person_from_handle(handle)
        self.assertTrue(len(person.attribute_list) == 3)


class LivingProxyTest(unittest.TestCase):
    """
    Person rule tests.
    """

    @classmethod
    def setUpClass(cls):
        """
        Import example database.
        """
        cls.db = LivingProxyDb(
            import_as_dict(
                EXAMPLE,
                User(),
                # the test results depend on specific grampsIds, so we need to use the same prefixes as the example database
                person_prefix="I%04d",
                media_prefix="O%04d",
                family_prefix="F%04d",
                source_prefix="S%04d",
                citation_prefix="C%04d",
                place_prefix="P%04d",
                event_prefix="E%04d",
                repository_prefix="R%04d",
                note_prefix="N%04d",
            ),
            mode=LivingProxyDb.MODE_EXCLUDE_ALL,
            current_year=2006,
            years_after_death=10,
        )

    def test_person_count(self):
        count = self.db.get_number_of_people()
        self.assertEqual(count, 1245)

    def test_live_person_data(self):
        handle = "004KQCGYT27EEPQHK"
        data = self.db.get_raw_person_data(handle)
        self.assertIsInstance(data, dict)
        self.assertEqual(data.primary_name.first_name, "Martha")

    def test_dead_person_data(self):
        handle = "66TJQC6CC7ZWL9YZ64"
        data = self.db.get_raw_person_data(handle)
        self.assertIs(data, None)

    def test_live_person(self):
        handle = "004KQCGYT27EEPQHK"
        person = self.db.get_person_from_handle(handle)
        self.assertIsInstance(person, Person)

    def test_dead_person(self):
        handle = "66TJQC6CC7ZWL9YZ64"
        person = self.db.get_person_from_handle(handle)
        self.assertIs(person, None)


class LivingPrivateProxyTest(unittest.TestCase):
    """
    Person rule tests.
    """

    @classmethod
    def setUpClass(cls):
        """
        Import example database.
        """
        cls.db = LivingProxyDb(
            PrivateProxyDb(
                import_as_dict(
                    EXAMPLE,
                    User(),
                    # the test results depend on specific grampsIds, so we need to use the same prefixes as the example database
                    person_prefix="I%04d",
                    media_prefix="O%04d",
                    family_prefix="F%04d",
                    source_prefix="S%04d",
                    citation_prefix="C%04d",
                    place_prefix="P%04d",
                    event_prefix="E%04d",
                    repository_prefix="R%04d",
                    note_prefix="N%04d",
                )
            ),
            mode=LivingProxyDb.MODE_EXCLUDE_ALL,
            current_year=2006,
            years_after_death=10,
        )

    def test_person_count(self):
        count = self.db.get_number_of_people()
        self.assertEqual(count, 1244)

    def test_private_person(self):
        # A private person:
        handle = "0GDKQC54XKSWZKEBWW"
        person = self.db.get_person_from_handle(handle)
        self.assertIs(person, None)
        # But they are visible without proxy:
        person = self.db.basedb.get_person_from_handle(handle)
        self.assertIsNot(person, None)


# ------------------------------------------------------------
#
# ReferencedBySelectionProxyTest
#
# ------------------------------------------------------------
class ReferencedBySelectionProxyTest(unittest.TestCase):
    """
    Tests of the records collected from the places people refer to.
    """

    def setUp(self) -> None:
        """
        Create a person with an event in a place enclosed by another place,
        each place with its own tag.
        """
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        with DbTxn("Add test data", self.db) as trans:
            self.inner_tag = self.add_tag("inner", trans)
            self.outer_tag = self.add_tag("outer", trans)
            self.add_tag("unused", trans)

            self.outer = Place()
            self.outer.add_tag(self.outer_tag)
            self.db.add_place(self.outer, trans)

            placeref = PlaceRef()
            placeref.ref = self.outer.handle
            self.inner = Place()
            self.inner.add_tag(self.inner_tag)
            self.inner.add_placeref(placeref)
            self.db.add_place(self.inner, trans)

            event = Event()
            event.set_place_handle(self.inner.handle)
            self.db.add_event(event, trans)

            event_ref = EventRef()
            event_ref.ref = event.handle
            person = Person()
            person.add_event_ref(event_ref)
            self.db.add_person(person, trans)

    def tearDown(self) -> None:
        """
        Close the database.
        """
        self.db.close()

    def add_tag(self, name: str, trans: DbTxn) -> TagHandle:
        """
        Add a tag to the database.

        :param name: The name of the tag.
        :type name: str
        :param trans: The transaction to add it in.
        :type trans: DbTxn
        :returns: The handle of the new tag.
        :rtype: TagHandle
        """
        tag = Tag()
        tag.set_name(name)
        return self.db.add_tag(tag, trans)

    def test_enclosed_place_tags(self) -> None:
        """
        An enclosed place keeps its own tags.
        """
        proxy = ReferencedBySelectionProxyDb(self.db, all_people=True)
        self.assertEqual(
            set(proxy.iter_place_handles()), {self.inner.handle, self.outer.handle}
        )
        # The tags of both places:
        self.assertEqual(
            set(proxy.iter_tag_handles()), {self.inner_tag, self.outer_tag}
        )

    def test_private_enclosing_place(self) -> None:
        """
        An enclosing place hidden by another proxy is left out.
        """
        self.outer.set_privacy(True)
        with DbTxn("Make place private", self.db) as trans:
            self.db.commit_place(self.outer, trans)
        proxy = ReferencedBySelectionProxyDb(PrivateProxyDb(self.db), all_people=True)
        # Only the place that isn't private, with its tag:
        self.assertEqual(set(proxy.iter_place_handles()), {self.inner.handle})
        self.assertEqual(set(proxy.iter_tag_handles()), {self.inner_tag})
