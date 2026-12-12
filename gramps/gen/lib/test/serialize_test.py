#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013 Doug Blank <doug.blank@gmail.com>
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

"""Unittest for object_to_data, data_to_object"""

from contextlib import closing
import os
import unittest

from ...const import TEST_DIR
from ...db.utils import import_as_dict
from ...user import User
from .. import (
    Citation,
    DNAMatch,
    DNATest,
    Event,
    Family,
    Media,
    Note,
    Person,
    Place,
    Repository,
    Source,
    Tag,
)
from ..date import Date
from ..json_utils import object_to_data, data_to_object

EXAMPLE = os.path.join(TEST_DIR, "example.gramps")


class BaseCheck:
    def test_data_to_object(self):
        data = object_to_data(self.object)
        self.assertIs(data.handle, None)
        self.assertIs(data["handle"], None)
        obj = data_to_object(data)
        self.assertEqual(id(self.object), id(obj))
        self.assertEqual(self.object.serialize(), obj.serialize())


class DateBaseCheck:
    """Mixin for classes with DateBase: verifies no_text_date=True strips
    stored text so that two objects with the same structured date but
    different text representations compare equal - the invariant relied on
    by data_has_changed() in the editor."""

    def test_serialize_no_text_date_strips_text(self):
        imported = self.cls()
        d1 = Date()
        d1.set_yr_mon_day(2020, 0, 0)
        imported.set_date_object(d1)

        displayed = self.cls()
        d2 = Date()
        d2.set_yr_mon_day(2020, 0, 0)
        d2.set_text_value("2020")
        displayed.set_date_object(d2)

        self.assertEqual(imported.serialize(True)[1:], displayed.serialize(True)[1:])


class PersonCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Person
        self.object = self.cls()


class FamilyCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Family
        self.object = self.cls()


class EventCheck(unittest.TestCase, BaseCheck, DateBaseCheck):
    def setUp(self):
        self.cls = Event
        self.object = self.cls()


class SourceCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Source
        self.object = self.cls()


class PlaceCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Place
        self.object = self.cls()


class CitationCheck(unittest.TestCase, BaseCheck, DateBaseCheck):
    def setUp(self):
        self.cls = Citation
        self.object = self.cls()


class RepositoryCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Repository
        self.object = self.cls()


class MediaCheck(unittest.TestCase, BaseCheck, DateBaseCheck):
    def setUp(self):
        self.cls = Media
        self.object = self.cls()


class NoteCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Note
        self.object = self.cls()


class TagCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = Tag
        self.object = self.cls()


class DNATestCheck(unittest.TestCase, BaseCheck, DateBaseCheck):
    def setUp(self):
        self.cls = DNATest
        self.object = self.cls()


class DNAMatchCheck(unittest.TestCase, BaseCheck):
    def setUp(self):
        self.cls = DNAMatch
        self.object = self.cls()


class DatabaseCheck(unittest.TestCase):
    maxDiff = None


def generate_cases(obj, data):
    """
    Dynamically generate tests and attach to DatabaseCheck.
    """

    def test(self):
        json_data = object_to_data(obj)
        obj2 = data_to_object(json_data)
        self.assertEqual(obj.serialize(), obj2.serialize())

    name = "test_serialize_%s_%s" % (obj.__class__.__name__, obj.handle)
    setattr(DatabaseCheck, name, test)

    def test_data(self):
        class_name = obj.__class__.__name__
        self.assertIsInstance(data, dict, "Ensure that the data is a dict")
        self.assertEqual(data.handle, data["handle"], "Test attribute access")

        if class_name == "Person":
            if (len(data.parent_family_list)) > 0:
                # Get a handle:
                self.assertIsInstance(
                    data.parent_family_list[0], str, "Test list access"
                )

        self.assertNotIn("_object", data.keys(), "Object not created")
        self.assertEqual(data.get_handle(), data["handle"], "Test method call")
        self.assertIn("_object", data.keys(), "Object created")
        self.assertEqual(data["_object"].handle, data["handle"], "Object is correct")
        self.assertEqual(
            data["_object"].__class__.__name__, class_name, "Object is correct type"
        )

    name = "test_data_%s_%s" % (obj.__class__.__name__, obj.handle)
    setattr(DatabaseCheck, name, test_data)


db = import_as_dict(EXAMPLE, User())
if db is None:
    raise AssertionError("Failed to import example database")
with closing(db):
    for obj_class in (
        "Person",
        "Family",
        "Event",
        "Place",
        "Repository",
        "Source",
        "Citation",
        "Media",
        "Note",
    ):
        for handle in db.method("get_%s_handles", obj_class)():
            obj = db.method("get_%s_from_handle", obj_class)(handle)
            data = db.method("get_raw_%s_data", obj_class)(handle)
            generate_cases(obj, data)

if __name__ == "__main__":
    unittest.main()
