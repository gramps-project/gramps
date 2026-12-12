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

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------

from __future__ import annotations
from collections.abc import Iterable, Iterator
import json
from math import isfinite
from typing import Any, Protocol, SupportsIndex, cast

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------

import gramps.gen.lib as lib
from ..const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
NoneType = type(None)


class _StateReader(Protocol):
    """Native record interface restored by the JSON storage adapter."""

    def set_object_state(self, state: dict[str, Any]) -> None:
        """Restore a record from the supplied state."""
        ...


class DataDict(dict[str, Any]):
    """
    A wrapper around a data dict that also provides an
    object interface.
    """

    def __init__(self, data: object | None = None) -> None:
        """
        Wrap a data dict (raw data) or object
        with an attribute API. If data is an
        object, we use it to get the attributes.
        """
        if isinstance(data, dict):
            super().__init__(data)
        else:
            super().__init__()
            if data:
                # Data is actually a Gramps object
                self.update(object_to_data(data))

    def __str__(self) -> str:
        """Construct the native object only when its display value is needed."""
        if "_object" not in self:
            self["_object"] = data_to_object(self)
        return str(self["_object"])

    def __getattr__(self, key: str) -> Any:
        """Read raw fields before falling back to the native object interface."""
        if key.startswith("_"):
            raise AttributeError(
                "this method cannot be used to access hidden attributes"
            )

        if key in self:
            value = self[key]
            if isinstance(value, dict):
                return DataDict(value)
            elif isinstance(value, list):
                return DataList(value)
            else:
                return value
        else:
            # Some method or attribute not available
            # otherwise. Cache it:
            self["_object"] = data_to_object(self)
            # And return the attr from the object:
            return getattr(self["_object"], key)


class DataList(list[Any]):
    """
    A wrapper around a data list.
    """

    @staticmethod
    def _wrap(value: Any) -> Any:
        """Wrap nested collections lazily on access or iteration."""
        if isinstance(value, dict):
            return DataDict(value)
        elif isinstance(value, list):
            return DataList(value)
        else:
            return value

    def __getitem__(self, position: SupportsIndex | slice) -> Any:
        """Keep native list indexing and slicing with lazy nested records."""
        return self._wrap(super().__getitem__(position))

    def __iter__(self) -> Iterator[Any]:
        """Give each traversal its own cursor, including nested traversals."""
        return map(self._wrap, super().__iter__())

    def __add__(self, value: Iterable[Any]) -> DataList:
        """Concatenate two collections without losing the wrapper."""
        combined = DataList(self)
        combined.extend(value)
        return combined

    def __radd__(self, value: Iterable[Any]) -> DataList:
        """Keep the wrapper when another collection comes first."""
        combined = DataList(value)
        combined.extend(self)
        return combined


def remove_object(data: Any) -> Any:
    """
    Remove _object, if any, from dicts.
    """
    if isinstance(data, dict):
        return {
            key: remove_object(value) for key, value in data.items() if key != "_object"
        }
    elif isinstance(data, (list, tuple)):
        return [remove_object(item) for item in data]
    else:
        return data


def convert_state_to_object(obj_dict: dict[str, Any]) -> Any:
    """Construct only a registered library type with a state reader."""
    class_name = obj_dict.pop("_class", None)
    cls = vars(lib).get(class_name) if isinstance(class_name, str) else None
    if not isinstance(cls, type) or not callable(
        getattr(cls, "set_object_state", None)
    ):
        raise ValueError(_("Missing or unsupported stored record type."))
    record_class = cast(type[_StateReader], cls)
    obj = record_class.__new__(record_class)
    obj.set_object_state(obj_dict)
    return obj


def _check_integer(number: int) -> int:
    """Keep the signed and unsigned 64-bit ranges of existing records."""
    if not -(2**63) <= number < 2**64:
        raise ValueError(_("Integer outside the supported storage range."))
    return number


def _parse_integer(text: str) -> int:
    """Reject overlong integers before doing an arbitrary-precision conversion."""
    if len(text) > 20:
        raise ValueError(_("Integer outside the supported storage range."))
    return _check_integer(int(text))


def _parse_float(text: str) -> float:
    """Reject both non-standard constants and overflowing exponents."""
    number = float(text)
    if not isfinite(number):
        raise ValueError(_("A stored number must be finite."))
    return number


def _check_fields(value: object) -> None:
    """Protect field names and numbers that the JSON codec can coerce."""
    if isinstance(value, dict):
        for key in value:
            if not isinstance(key, str):
                raise TypeError(_("A stored field name must be text."))
        items: Iterable[object] = value.values()
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        if isinstance(value, int):
            _check_integer(value)
        return
    for item in items:
        if isinstance(item, int):
            _check_integer(item)
        elif isinstance(item, (dict, list, tuple)) and item:
            _check_fields(item)


def _check_decoded(value: object, record: bool) -> None:
    """Validate escaped Unicode and keep caches out of stored record data."""
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, dict):
        if record and "_object" in value:
            raise ValueError(_("A stored record cannot contain an object cache."))
        for key, item in value.items():
            key.encode("utf-8")
            _check_decoded(item, record)
    elif isinstance(value, list):
        for item in value:
            _check_decoded(item, record)


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Detect collisions after decoding escapes, before restoring record state."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError(_("A stored field occurs more than once."))
    return fields


def _native_fields(pairs: list[tuple[str, Any]]) -> Any:
    """Restore nested records bottom-up without a second tree traversal."""
    return convert_state_to_object(_unique_fields(pairs))


def _load(string: str | bytes, *, native: bool = False, record: bool = False) -> Any:
    """Decode only UTF-8, including valid pairs of escaped surrogates."""
    if isinstance(string, str):
        string.encode("utf-8")
        text = string
    else:
        text = string.decode("utf-8")
    check = "\\u" in text or ((native or record) and "_object" in text)
    result = json.loads(
        text,
        parse_int=_parse_integer,
        parse_float=_parse_float,
        parse_constant=_parse_float,
        object_pairs_hook=_native_fields if native and not check else _unique_fields,
    )
    if check:
        _check_decoded(result, native or record)
        if native:
            return data_to_object(result)
    return result


def _dump(value: object, *, native: bool = False) -> str:
    """Write compact, interoperable text without replacing malformed values."""
    _check_fields(value)
    result = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        default=convert_object_to_state if native else None,
    )
    result.encode("utf-8")
    return result


def convert_object_to_state(obj: Any) -> Any:
    """Return the native object state for the JSON encoder."""
    state = obj.get_object_state()
    _check_fields(state)
    return state


def string_to_data(string: str | bytes) -> DataDict:
    """
    Convert a JSON string into its data representation.
    """
    result = _load(string, record=True)
    if not isinstance(result, dict):
        raise ValueError(type(result).__name__)
    return DataDict(result)


def string_to_dict(string: str | bytes) -> dict[str, Any]:
    """
    Convert a JSON string into its dict representation.
    """
    result = _load(string)
    if not isinstance(result, dict):
        raise ValueError(type(result).__name__)
    return result


def dict_to_string(dict: dict[str, Any]) -> str:
    """
    Convert a dict into its JSON string representation.
    """
    return _dump(dict)


def object_to_dict(obj: Any) -> Any:
    """
    Convert any Gramps lib object into a dict representation.
    """
    if isinstance(obj, (float, int, str, NoneType)):
        return obj

    elif isinstance(obj, (list, tuple)):
        return [object_to_dict(item) for item in obj]

    state = obj.get_object_state()
    return {k: object_to_dict(v) for k, v in state.items()}


def object_to_data(obj: Any) -> Any:
    """
    Convert any Gramps lib object or other value into
    its dict or list representation or value, respectively.
    """
    if isinstance(obj, (float, int, str, NoneType)):
        return obj

    elif isinstance(obj, (list, tuple)):
        return DataList([object_to_data(item) for item in obj])

    state = obj.get_object_state()
    data = {k: object_to_data(v) for k, v in state.items()}
    # Stash the object in case we need it later:
    data["_object"] = obj
    return DataDict(data)


def data_to_object(data: Any, *, use_cache: bool = True) -> Any:
    """
    Convert any object dict representation to a Gramps lib object
    or other value.
    """
    if isinstance(data, dict):
        if "_object" in data:
            if not use_cache:
                raise ValueError(_("A stored record cannot contain an object cache."))
            return data["_object"]

        data = {
            key: data_to_object(value, use_cache=use_cache)
            for key, value in data.items()
        }
        return convert_state_to_object(data)

    elif isinstance(data, (list, tuple)):
        return [data_to_object(item, use_cache=use_cache) for item in data]

    return data


def object_to_string(obj: object) -> str:
    """
    Convert any Gramps object into a JSON string/bytes.
    """
    return _dump(obj, native=True)


def data_to_string(data: DataDict) -> str:
    """
    Convert a DataDict into a string.
    """
    return _dump(remove_object(data))


def string_to_object(string: str | bytes) -> Any:
    """
    Convert a JSON string/bytes into a Gramps lib object.
    """
    return _load(string, native=True)
