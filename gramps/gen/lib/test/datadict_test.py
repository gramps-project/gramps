#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2025      Doug Blank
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

"""Unittest for DataDict"""

# See also tests in ./serialize_test.py

import pickle
import unittest

from gramps.gen.lib.json_utils import (
    DataDict,
    DataList,
    data_to_object,
    dict_to_string,
    object_to_data,
    string_to_dict,
    string_to_object,
)
from gramps.gen.lib.serialize import BlobSerializer, JSONSerializer
from gramps.gen.lib import (
    Date,
    Person,
    Family,
    Researcher,
)


# -------------------------------------------------------------------------
# StorageContractTest
# -------------------------------------------------------------------------
class StorageContractTest(unittest.TestCase):
    """Preserve both supported record representations across storage changes."""

    def test_historical_json(self) -> None:
        """Read pre-upgrade dates, UTF-8 and the integer boundaries losslessly."""
        legacy = (
            b'{"format":null,"calendar":0,"modifier":0,"quality":0,'
            b'"dateval":[0,0,0,false],"text":"","sortval":0,"newyear":0,'
            b'"_class":"Date"}'
        )
        date = string_to_object(legacy)
        self.assertIsInstance(date, Date)
        self.assertEqual(JSONSerializer.object_to_string(date).encode(), legacy)
        record = {
            "handle": "Fictional-Ł-家-🌳",
            "values": [-(2**63), 2**64 - 1, None, False, -0.0, 1.2e-7, 12.345],
        }
        encoded = dict_to_string(dict=record)
        self.assertIn('"handle":"Fictional-Ł-家-🌳"', encoded)
        self.assertEqual(string_to_dict(encoded.encode()), record)
        self.assertEqual(string_to_dict(r'{"name":"\ud83c\udf33"}'), {"name": "🌳"})
        self.assertIsNone(string_to_object("null"))

    def test_json_rejects_lossy_values(self) -> None:
        """Invalid text or numbers must not become nulls, rounded IDs or keys."""
        for value in (
            float("nan"),
            float("inf"),
            float("-inf"),
            -(2**63) - 1,
            2**64,
            "\ud800",
            {2: "ambiguous"},
        ):
            with self.subTest(value=value), self.assertRaises((ValueError, TypeError)):
                dict_to_string({"nested": [value]})
        for text in (
            b'{"name":"\xff"}',
            '{"a":1}'.encode("utf-16"),
            r'{"name":["\ud800"]}',
            r'{"\udfff":1}',
            '{"value":NaN}',
            '{"value":-Infinity}',
            '{"value":1e999}',
            '{"value":18446744073709551616}',
            '{"value":-9223372036854775809}',
            "{}{}",
            "[]",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                string_to_dict(text)

    def test_json_rejects_persisted_object_cache(self) -> None:
        """Only the in-memory wrapper may provide a preconstructed object."""
        for payload in ('{"_object":42}', r'{"\u005fobject":false}'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                string_to_object(payload)
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                JSONSerializer.string_to_data(payload)
        metadata = {"_object": "a metadata field, not a cache"}
        self.assertEqual(string_to_dict(dict_to_string(metadata)), metadata)

    def test_ambiguous_json_fields(self) -> None:
        """Do not lose an earlier value when two decoded field names match."""
        for payload in (
            '{"handle":"first","handle":"last","_class":"Person"}',
            r'{"name":[{"id":1,"\u0069d":2}],"_class":"Person"}',
            '{"_class":"Person","_class":"Family"}',
        ):
            for decode in (
                string_to_dict,
                JSONSerializer.string_to_data,
                string_to_object,
            ):
                with (
                    self.subTest(payload=payload, decode=decode),
                    self.assertRaises(ValueError),
                ):
                    decode(payload)

    def test_wrong_record_type(self) -> None:
        """Refuse the wrong table, cached class and fabricated researcher values."""
        self.assertIsNone(JSONSerializer.data_to_object(None, Person))
        with self.assertRaises(ValueError):
            JSONSerializer.string_to_object(Person, "null")
        family = Family()
        encoded = JSONSerializer.object_to_string(family)
        with self.assertRaises(ValueError):
            JSONSerializer.string_to_object(Person, encoded)
        for data in (object_to_data(family), JSONSerializer.string_to_data(encoded)):
            with self.assertRaises(ValueError):
                JSONSerializer.data_to_object(data, Person)
            self.assertIsInstance(JSONSerializer.data_to_object(data, Family), Family)
        for payload in ("{}", '{"_class":[]}', '{"_class":"UnknownRecord"}'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                string_to_object(payload)
        for value in (
            None,
            {"_object": 42},
            {"_class": "Family"},
            {"_class": "Researcher", "name": {"_object": 42}},
        ):
            payload = dict_to_string({"type": "Researcher", "value": value})
            with self.subTest(value=value), self.assertRaises(ValueError):
                JSONSerializer.metadata_to_object(payload)

    def test_metadata_types_and_researcher(self) -> None:
        """A database owner is a metadata type, not an arbitrary record class."""
        owner = Researcher()
        owner.set_name("Fictional Researcher")
        for value in ({"one", "two"}, (0, False), "", None, owner):
            blob = BlobSerializer.metadata_to_object(
                BlobSerializer.object_to_metadata(value)
            )
            decoded = JSONSerializer.metadata_to_object(
                JSONSerializer.object_to_metadata(value)
            )
            if isinstance(value, Researcher):
                self.assertEqual(blob.serialize(), value.serialize())
                self.assertEqual(decoded.serialize(), value.serialize())
            else:
                self.assertEqual(blob, value)
                self.assertEqual(decoded, value)
        with self.assertRaises(pickle.UnpicklingError):
            BlobSerializer.string_to_data(BlobSerializer.object_to_metadata(owner))

    def test_blob_rejects_incomplete_and_concatenated_values(self) -> None:
        """Neither trailing bytes nor truncation may become a valid record."""
        person = Person()
        payload = BlobSerializer.object_to_string(person)
        self.assertEqual(
            BlobSerializer.string_to_object(Person, payload).serialize(),
            person.serialize(),
        )
        self.assertEqual(BlobSerializer.object_to_data(person), person.serialize())
        for invalid in (b"", payload[:-1], payload + payload):
            with self.assertRaises(pickle.UnpicklingError):
                BlobSerializer.string_to_data(invalid)


class DataDictTest(unittest.TestCase):
    def test_person(self):
        p = Person()
        d = DataDict(p)
        # Get the object from the dict:
        self.assertEqual(id(p), id(data_to_object(d)))

    def test_person_to_data(self):
        p = Person()
        d = object_to_data(p)
        self.assertFalse(hasattr(d, "_object"))

    def test_family(self):
        p = Family()
        d = DataDict(p)
        # Get the object from the dict:
        self.assertEqual(id(p), id(data_to_object(d)))

    def test_family_to_data(self):
        p = Family()
        d = object_to_data(p)
        self.assertFalse(hasattr(d, "_object"))


class DataListTest(unittest.TestCase):
    def test_nested_iteration_is_independent(self) -> None:
        """One relationship traversal must not advance a second traversal."""
        rows = DataList([{"value": 1}, {"value": 2}])
        self.assertEqual(
            [(left.value, right.value) for left in rows for right in rows],
            [(1, 1), (1, 2), (2, 1), (2, 2)],
        )

    def test_empty_1(self):
        dl = DataList()
        self.assertIsInstance(dl, DataList)
        self.assertEqual(len(dl), 0)

    def test_empty_2(self):
        dl = DataList([])
        self.assertIsInstance(dl, DataList)
        self.assertEqual(len(dl), 0)

    def test_value_1(self):
        dl = DataList([42])
        self.assertIsInstance(dl, DataList)
        self.assertIsInstance(dl[0], int)
        self.assertEqual(dl[0], 42)

    def test_value_exception(self):
        with self.assertRaises(TypeError):
            dl = DataList(42)

    def test_access_exception(self):
        dl = DataList([1, 2, 3])
        self.assertIsInstance(dl, DataList)
        self.assertEqual(dl[0], 1)
        self.assertEqual(dl[1], 2)
        self.assertEqual(dl[2], 3)
        with self.assertRaises(IndexError):
            dl[3]

    def test_nested(self):
        dl = DataList([[42]])
        self.assertIsInstance(dl, DataList)
        self.assertIsInstance(dl[0], DataList)
        self.assertEqual(dl[0][0], 42)

    def test_data(self):
        p = Person()
        p_data = object_to_data(p)
        dl = DataList([p_data])
        self.assertIsInstance(dl, DataList)
        self.assertIsInstance(dl[0], DataDict)
        self.assertEqual(dl[0], p_data)
        self.assertEqual(dl[0].gender, 2)

    def test_append_list(self):
        dl = DataList([])
        dl.append([])
        self.assertIsInstance(dl, DataList)
        self.assertEqual(dl[0], [])
        self.assertIsInstance(dl[0], DataList)

    def test_append_value(self):
        dl = DataList([])
        dl.append(42)
        self.assertIsInstance(dl, DataList)
        self.assertEqual(dl[0], 42)
        self.assertIsInstance(dl[0], int)

    def test_combined_list(self):
        dl = DataList([])
        self.assertIsInstance(dl + [], DataList)
