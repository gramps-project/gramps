#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2017,2024       Nick Hall
# Copyright (C) 2024-2025       Doug Blank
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
Serialization utilities for Gramps.
"""

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
import io
import pickle
import pickletools
from collections.abc import Sequence
from typing import Any, Protocol, TypeVar

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from .. import lib
from ..const import GRAMPS_LOCALE as glocale
from .baseobj import BaseObject
from .grampstype import GrampsType
from .researcher import Researcher
from .json_utils import (
    DataDict,
    dict_to_string,
    data_to_object,
    string_to_object,
    string_to_data,
    string_to_dict,
    object_to_data,
    object_to_dict,
    object_to_string,
    data_to_string,
)

_ = glocale.translation.gettext
_Record = TypeVar("_Record", covariant=True)


# -------------------------------------------------------------------------
# Legacy data contracts
# -------------------------------------------------------------------------
class _RecordFactory(Protocol[_Record]):
    """Construct the requested record type from its legacy tuple."""

    def create(self, data: Any) -> _Record:
        """Restore one record."""
        ...


class _Serialisable(Protocol):
    """Provide the storage representation used by legacy database tables."""

    def serialize(self) -> Any:
        """Return the object's legacy representation."""
        ...


class _LegacyRecord(pickle.Unpickler):
    """Read legacy values without importing classes requested by a file."""

    metadata = False

    def find_class(self, module: str, name: str) -> Any:
        """Limit class lookup to supported legacy storage types."""
        if module in ("builtins", "__builtin__") and name in ("set", "frozenset"):
            return set if name == "set" else frozenset
        if (module, name) == ("_codecs", "encode"):
            return _legacy_bytes
        if self.metadata and (module, name) == (Researcher.__module__, "Researcher"):
            return Researcher
        raise pickle.UnpicklingError(_("Unsupported object in the legacy data."))


# -------------------------------------------------------------------------
# Native clipboard data
# -------------------------------------------------------------------------
class _NativeRecord(pickle.Unpickler):
    """Resolve native record types without importing modules named by a drag."""

    def find_class(self, module: str, name: str) -> type:
        """Permit only exported data objects and their enumerated field types."""
        record = vars(lib).get(name)
        if (
            isinstance(record, type)
            and module.startswith("gramps.gen.lib.")
            and record.__module__ == module
            and issubclass(record, (BaseObject, GrampsType))
        ):
            return record
        raise pickle.UnpicklingError(_("Unsupported clipboard object."))


def _legacy_bytes(value: str, encoding: str) -> bytes:
    """Recover protocol 2 bytes without consulting external codecs."""
    if encoding != "latin1" or not isinstance(value, str):
        raise pickle.UnpicklingError(_("Invalid legacy byte string."))
    return value.encode("latin1")


def read_legacy_value(payload: bytes, *, metadata: bool = False) -> Any:
    """Read storage data, permitting owner objects only in metadata."""
    reader = _LegacyRecord(io.BytesIO(payload), encoding="utf-8")
    reader.metadata = metadata
    return _read_value(payload, reader)


def read_native_value(payload: bytes) -> Any:
    """Read same-application GTK selections, never files or database values."""
    return _read_value(payload, _NativeRecord(io.BytesIO(payload)))


def _read_value(payload: bytes, reader: pickle.Unpickler) -> Any:
    """Reject extension lookups, oversized memo slots and extra records."""
    try:
        end = 0
        for opcode, argument, position in pickletools.genops(payload):
            if isinstance(reader, _NativeRecord) and opcode.name in (
                "REDUCE",
                "INST",
                "OBJ",
                "NEWOBJ_EX",
                "PERSID",
                "BINPERSID",
            ):
                raise pickle.UnpicklingError(_("Unsupported clipboard operation."))
            if opcode.name in ("EXT1", "EXT2", "EXT4"):
                raise pickle.UnpicklingError(_("Unsupported legacy extension."))
            if opcode.name in ("LONG_BINPUT", "PUT") and not (
                isinstance(argument, int) and 0 <= argument <= len(payload)
            ):
                raise pickle.UnpicklingError(_("Invalid legacy reference."))
            if opcode.name == "STOP" and position is not None:
                end = position + 1
        if end != len(payload):
            raise pickle.UnpicklingError(_("Unexpected data after a legacy record."))
        return reader.load()
    except (
        AttributeError,
        EOFError,
        IndexError,
        KeyError,
        OverflowError,
        RecursionError,
        TypeError,
        ValueError,
    ) as error:
        raise pickle.UnpicklingError(_("Invalid legacy record.")) from error


# -------------------------------------------------------------------------
# BlobSerializer
# -------------------------------------------------------------------------
class BlobSerializer:
    """Store legacy nested tuples and metadata without logging record data."""

    data_field = "blob_data"
    metadata_field = "value"

    @staticmethod
    def get_from_data_by_name(data: Sequence[Any], item: str) -> Any:
        """Locate the handle shared by all primary object tuples."""
        if item != "handle":
            raise ValueError(_("Unknown data name: %s") % item)
        return data[0]

    @staticmethod
    def data_to_object(data: Any, obj_class: _RecordFactory[_Record]) -> _Record:
        """Restore a record using the caller's factory."""
        return obj_class.create(data)

    @staticmethod
    def string_to_object(obj_class: _RecordFactory[_Record], bytes: bytes) -> _Record:
        """Restore a record from a legacy storage column."""
        return obj_class.create(read_legacy_value(bytes))

    @staticmethod
    def string_to_data(bytes: bytes) -> Any:
        """Decode raw primary object data."""
        return read_legacy_value(bytes)

    @staticmethod
    def object_to_string(obj: _Serialisable) -> bytes:
        """Encode the object's tuple rather than its implementation class."""
        return pickle.dumps(obj.serialize())

    @staticmethod
    def object_to_data(obj: _Serialisable) -> Any:
        """Supply tuple data to transactions using the blob backend."""
        return obj.serialize()

    @staticmethod
    def data_to_string(data: Any) -> bytes:
        """Encode raw primary object data."""
        return pickle.dumps(data)

    @staticmethod
    def metadata_to_object(blob: bytes) -> Any:
        """Permit the database owner's historical Researcher representation."""
        return read_legacy_value(blob, metadata=True)

    @staticmethod
    def object_to_metadata(value: Any) -> bytes:
        """Encode one metadata value."""
        return pickle.dumps(value)


# -------------------------------------------------------------------------
# JSONSerializer
# -------------------------------------------------------------------------
class JSONSerializer:
    """Store current records as JSON with explicitly typed metadata."""

    data_field = "json_data"
    metadata_field = "json_data"

    @staticmethod
    def get_from_data_by_name(data: dict[str, Any], item: str) -> Any:
        """Read a named field from a data dictionary."""
        return data[item]

    @staticmethod
    def _require_type(record: Any, expected: type | None) -> Any:
        """Keep a mismatched record out of the requested table or owner slot."""
        if expected is not None and not isinstance(record, expected):
            raise ValueError(_("The stored record has an unexpected type."))
        return record

    @staticmethod
    def data_to_object(data: Any, obj_class: type | None = None) -> Any:
        """Keep absent lookup results distinct from a malformed stored record."""
        if data is None:
            return None
        return JSONSerializer._require_type(data_to_object(data), obj_class)

    @staticmethod
    def string_to_object(obj_class: type, string: str | bytes) -> Any:
        """Decode one JSON record."""
        return JSONSerializer._require_type(string_to_object(string), obj_class)

    @staticmethod
    def string_to_data(string: str | bytes) -> DataDict:
        """Return the lazy record wrapper."""
        return string_to_data(string)

    @staticmethod
    def object_to_string(obj: object) -> str:
        """Encode a native object as JSON."""
        return object_to_string(obj)

    @staticmethod
    def object_to_data(obj: object) -> Any:
        """Return transaction data without a JSON round trip."""
        return object_to_data(obj)

    @staticmethod
    def data_to_string(data: DataDict) -> str:
        """Encode raw data, excluding cached objects."""
        return data_to_string(data)

    @staticmethod
    def metadata_to_object(string: str | bytes) -> Any:
        """Restore non-JSON metadata types explicitly."""
        doc = string_to_dict(string)
        type_name = doc["type"]
        if type_name == "set":
            return set(doc["value"])
        if type_name == "tuple":
            return tuple(doc["value"])
        if type_name == "Researcher":
            return JSONSerializer._require_type(
                data_to_object(doc["value"], use_cache=False), Researcher
            )
        return doc["value"]

    @staticmethod
    def object_to_metadata(value: Any) -> str:
        """Keep the original type alongside the JSON value."""
        type_name = type(value).__name__
        if type_name in ("set", "tuple"):
            value = list(value)
        elif type_name == "Researcher":
            value = object_to_dict(value)
        return dict_to_string({"type": type_name, "value": value})
