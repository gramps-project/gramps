"""Compare legacy v20 blobs with converted JSON without opening a user's tree."""

import unittest

from gramps.gen import lib
from gramps.gen.db.conversion_tools import convert_21
from gramps.gen.db.upgrade import _upgrade_person_json_22
from gramps.gen.lib.json_utils import dict_to_string, object_to_dict
from gramps.gen.lib.serialize import BlobSerializer, JSONSerializer
from gramps.gen.lib.tableobj import TableObject


class BlobConversionTest(unittest.TestCase):
    """Compare both the stored fields and the reloaded object for all v20 tables."""

    def test_legacy_records_survive_json_conversion(self) -> None:
        """Apply the real v21 conversion and v22 person upgrade in order."""
        records: list[TableObject] = [
            lib.Person(),
            lib.Family(),
            lib.Event(),
            lib.Place(),
            lib.Repository(),
            lib.Source(),
            lib.Citation(),
            lib.Media(),
            lib.Note(),
            lib.Tag(),
        ]
        for record in records:
            kind = type(record).__name__
            with self.subTest(kind=kind):
                record.set_handle("fixture-" + kind)
                record.change = 42
                if isinstance(record, lib.PrimaryObject):
                    record.set_gramps_id("F0001")
                    record.set_privacy(True)
                if isinstance(record, lib.Person):
                    record.primary_name.first_name = "Álvaro & 美"
                elif isinstance(record, lib.Event):
                    record.set_date_object(lib.Date(1890, 2, 12))
                elif isinstance(record, lib.Note):
                    record.set("Testing & <fictional>")
                blob = BlobSerializer.object_to_string(record)
                legacy = BlobSerializer.string_to_data(blob)
                if isinstance(record, lib.Person):
                    self.assertEqual(len(legacy), 22)
                    legacy = legacy[:21]
                converted = convert_21(kind, legacy)
                if isinstance(record, lib.Person):
                    self.assertTrue(_upgrade_person_json_22(converted))
                    self.assertFalse(_upgrade_person_json_22(converted))
                self.assertEqual(converted, object_to_dict(record))
                restored = JSONSerializer.string_to_object(
                    type(record), dict_to_string(converted)
                )
                self.assertEqual(restored.serialize(), record.serialize())


if __name__ == "__main__":
    unittest.main()
