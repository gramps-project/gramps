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
from typing import Any, Protocol, SupportsIndex, cast
import orjson

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------

import gramps.gen.lib as lib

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
    class_name = obj_dict.pop("_class")
    cls = lib.__dict__[class_name]
    if not isinstance(cls, type) or not callable(
        getattr(cls, "set_object_state", None)
    ):
        raise ValueError(class_name)
    record_class = cast(type[_StateReader], cls)
    obj = record_class.__new__(record_class)
    obj.set_object_state(obj_dict)
    return obj


def convert_object_to_state(obj: Any) -> Any:
    """Return the native object state for the JSON encoder."""
    return obj.get_object_state()


def string_to_data(string: str | bytes) -> DataDict:
    """
    Convert a JSON string into its data representation.
    """
    return DataDict(string_to_dict(string))


def string_to_dict(string: str | bytes) -> dict[str, Any]:
    """
    Convert a JSON string into its dict representation.
    """
    result = orjson.loads(string)
    if not isinstance(result, dict):
        raise ValueError(type(result).__name__)
    return result


def dict_to_string(dict: dict[str, Any]) -> str:
    """
    Convert a dict into its JSON string representation.
    """
    return orjson.dumps(dict).decode()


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


def data_to_object(data: Any) -> Any:
    """
    Convert any object dict representation to a Gramps lib object
    or other value.
    """
    if isinstance(data, dict):
        if "_object" in data:
            return data["_object"]

        data = {k: data_to_object(v) for k, v in data.items()}
        return convert_state_to_object(data)

    elif isinstance(data, (list, tuple)):
        return [data_to_object(item) for item in data]

    return data


def object_to_string(obj: object) -> str:
    """
    Convert any Gramps object into a JSON string/bytes.
    """
    return orjson.dumps(obj, default=convert_object_to_state).decode()


def data_to_string(data: DataDict) -> str:
    """
    Convert a DataDict into a string.
    """
    return orjson.dumps(remove_object(data)).decode()


def string_to_object(string: str | bytes) -> Any:
    """
    Convert a JSON string/bytes into a Gramps lib object.
    """
    return data_to_object(orjson.loads(string))
