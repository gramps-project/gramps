from unittest import TestCase

from ..json_utils import DataDict, data_to_string


class TestJsonUtils(TestCase):
    """
    Basic tests of JSON encoding to ensure backward compatibility between
    stdlib json and previous json encoder.
    """

    def test_reject_nan(self):
        """
        Ensure that JSON encoding utils reject NaN
        """
        with self.assertRaises(ValueError):
            data_to_string(DataDict({"x": float("nan")}))

    def test_compact_json(self):
        """
        Ensure compact format is used with raw UTF-8 and no extra whitespace
        """
        self.assertEqual(
            data_to_string(DataDict({"a": [1, 2], "n": "Łukasz 王"})),
            '{"a":[1,2],"n":"Łukasz 王"}',
        )
