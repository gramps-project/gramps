# -*- python -*-
# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2005  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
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
This module provides management of all the drag and drop target information
required by gramps widgets.

Adding a new drag and drop target.
==================================

To add a new target: add a new _DdType to in _DdTargets.__init__ and
then add this new type to the list returned from either all_text_types()
and all_text_targets() or  or all_gramps_targets() and all_gramps_types().

Usage
=====

The module defines a singleton instance of _DdTargets called DdTargets.

from .ddtargets import DdTargets

drag_dest_set(Gtk.DestDefaults.ALL,
              DdTargets.all_targets(),
              Gdk.DragAction.COPY)

"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations

import pickle
from typing import Any, ClassVar, cast

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.lib.serialize import read_native_value
from gramps.gen.types import AnyHandle


class _DdType:
    """Represents the fields needed by a drag and drop target."""

    _APP_ID_OFFSET = 40  # Starting value of app_ids

    def __init__(
        self,
        container: "_DdTargets",
        drag_type: str,
        target_flags: int = Gtk.TargetFlags.SAME_APP,
        app_id: int | None = None,
    ) -> None:
        """Create a new DdType:

        drag_type: string holding the name of the type.
        target_flags: int value that will be passed to drop target.
        app_id: integer target id passed to drop target.
        """

        self.drag_type = drag_type
        self.atom_drag_type = Gdk.atom_intern(drag_type, False)
        self.target_flags = target_flags
        self.app_id = self._calculate_id() if app_id is None else app_id
        container.insert(self)

    def _calculate_id(self) -> int:
        """Return the next available app_id."""

        idval = _DdType._APP_ID_OFFSET
        _DdType._APP_ID_OFFSET += 1
        return idval

    def target(self) -> Gtk.TargetEntry:
        """
        Return the full target information in the format required by the
        Gtk functions.
        """
        return Gtk.TargetEntry.new(self.drag_type, self.target_flags, self.app_id)

    def target_data(self) -> list[str | int]:
        """
        Return the target information as a list in the format required by
        Gtk3 functions.
        """
        return [self.drag_type, self.target_flags, self.app_id]

    def target_data_atom(self) -> list[Gdk.Atom | int]:
        """
        Return the target information as a list in the format required by
        Gtk3 functions.
        """
        return [self.atom_drag_type, self.target_flags, self.app_id]


class _DdTargets:
    """A single class that manages all the drag and drop targets."""

    _instance: ClassVar[_DdTargets | None] = None

    def __new__(cls) -> _DdTargets:
        """Ensure that we never have more than one instance."""

        if _DdTargets._instance:
            return _DdTargets._instance
        _DdTargets._instance = object.__new__(cls)
        return _DdTargets._instance

    def __init__(self) -> None:
        """Set up the drag and drop targets."""
        if hasattr(self, "_type_map"):
            return
        self._type_map: dict[str, _DdType] = {}
        self._app_id_map: dict[int, _DdType] = {}

        self.ADDRESS = _DdType(self, "paddr")
        self.ATTRIBUTE = _DdType(self, "pattr")
        self.CHILDREF = _DdType(self, "childref")
        self.DATA = _DdType(self, "data_tuple")
        self.EVENT = _DdType(self, "pevent")
        self.EVENTREF = _DdType(self, "eventref")
        self.FAMILY_ATTRIBUTE = _DdType(self, "fattr")
        self.FAMILY_EVENT = _DdType(self, "fevent")
        self.LOCATION = _DdType(self, "location")
        self.MEDIAOBJ = _DdType(self, "media")
        self.MEDIAREF = _DdType(self, "mediaref")
        self.NAME = _DdType(self, "name")
        self.NOTE_LINK = _DdType(self, "note-link")
        self.PLACE_LINK = _DdType(self, "place-link")
        self.PLACENAME = _DdType(self, "placename")
        self.PLACEREF = _DdType(self, "placeref")
        self.REPO_LINK = _DdType(self, "repo-link")
        self.REPOREF = _DdType(self, "reporef")
        self.PERSON_LINK = _DdType(self, "person-link")
        self.FAMILY_LINK = _DdType(self, "family-link")
        self.LINK_LIST = _DdType(self, "link-list")
        self.RAW_LIST = _DdType(self, "raw-list")
        self.HANDLE_LIST = _DdType(self, "handle-list")
        self.PERSONREF = _DdType(self, "personref")
        self.SOURCEREF = _DdType(self, "srcref")
        self.SOURCE_LINK = _DdType(self, "source-link")
        self.SRCATTRIBUTE = _DdType(self, "sattr")
        self.DNAATTRIBUTE = _DdType(self, "dnaattr")
        self.URL = _DdType(self, "url")
        self.SURNAME = _DdType(self, "surname")
        self.CITATION_LINK = _DdType(self, "citation-link")
        self.DNATEST_LINK = _DdType(self, "dnatest-link")
        self.SHAREDANCESTOR = _DdType(self, "sharedancestor")

        # List of all types that are used between
        # gramps widgets but should not be exported
        # to non gramps widgets.
        self._all_gramps_types = [
            self.ADDRESS,
            self.ATTRIBUTE,
            self.CHILDREF,
            self.EVENT,
            self.EVENTREF,
            self.LOCATION,
            self.MEDIAOBJ,
            self.MEDIAREF,
            self.NAME,
            self.NOTE_LINK,
            self.PLACE_LINK,
            self.PLACEREF,
            self.PLACENAME,
            self.PERSON_LINK,
            self.FAMILY_LINK,
            self.LINK_LIST,
            self.RAW_LIST,
            self.HANDLE_LIST,
            self.PERSONREF,
            self.REPO_LINK,
            self.REPOREF,
            self.SOURCEREF,
            self.SOURCE_LINK,
            self.SRCATTRIBUTE,
            self.DNAATTRIBUTE,
            self.URL,
            self.SURNAME,
            self.CITATION_LINK,
            self.DNATEST_LINK,
            self.SHAREDANCESTOR,
        ]

        self.CHILD = _DdType(self, "child")
        self.SPOUSE = _DdType(self, "spouse")
        self.TEXT_MIME = _DdType(self, "text/plain", 0, 0)
        self.TEXT = _DdType(self, "TEXT", 0, 1)
        self.STRING = _DdType(self, "STRING", 0, 2)
        self.COMPOUND_TEXT = _DdType(self, "COMPOUND_TEXT", 0, 3)
        self.UTF8_STRING = _DdType(self, "UTF8_STRING", 0, 4)
        self.URI_LIST = _DdType(self, "text/uri-list", 0, 5)
        self.APP_ROOT = _DdType(self, "application/x-rootwin-drop", 0, 6)

        # List of all the text types. These are types
        # that can be interpreted as text.
        self._all_text_types = (
            self.UTF8_STRING,
            self.TEXT,
            self.TEXT_MIME,
            self.STRING,
            self.COMPOUND_TEXT,
        )

    def insert(self, dd_type: _DdType) -> None:
        """
        Add a target to the lookup lists. These lists are
        used purely for performance reasons.
        """

        self._type_map[dd_type.drag_type] = dd_type
        self._app_id_map[dd_type.app_id] = dd_type

    def get_dd_type_from_type_name(self, type_name: str) -> _DdType | None:
        """Resolve a target name without registering an unknown target."""
        return self._type_map.get(type_name)

    def get_dd_type_from_app_id(self, app_id: int) -> _DdType | None:
        """Look up a GTK application identifier, including zero."""
        return self._app_id_map.get(app_id)

    def is_text_type(self, type_name: str | None) -> bool:
        """Check whether a target may carry external text."""
        return bool(type_name and self._type_map.get(type_name) in self._all_text_types)

    def all_text(self) -> tuple[_DdType, ...]:
        """Return all plain-text descriptors."""
        return self._all_text_types

    def all_text_types(self) -> tuple[str, ...]:
        """
        Return a list of all the type names that could be
        used as the type of a string.
        """

        return tuple(entry.drag_type for entry in self._all_text_types)

    def is_gramps_type(self, type_name: str | None) -> bool:
        """Identify internal targets without building a temporary type list."""
        return bool(
            type_name and self._type_map.get(type_name) in self._all_gramps_types
        )

    def all_gramps_types(self) -> tuple[str, ...]:
        """Return a list of all the type names that are internal to gramps."""

        return tuple(entry.drag_type for entry in self._all_gramps_types)

    def all_text_targets(self) -> tuple[Gtk.TargetEntry, ...]:
        """Return a list of all the targets that could be used for text."""

        return tuple(entry.target() for entry in self._all_text_types)

    def all_gramps_targets(self) -> tuple[Gtk.TargetEntry, ...]:
        """Return a list off the internal gramps targets."""

        return tuple(entry.target() for entry in self._all_gramps_types)

    def all_targets(self) -> tuple[Gtk.TargetEntry, ...]:
        """Return a list of all the known targets."""
        return self.all_gramps_targets() + self.all_text_targets()

    def all_dtype(self) -> list[_DdType]:
        """Return all standard native and text target descriptors."""
        return [*self._all_gramps_types, *self._all_text_types]


# Create the singleton instance.

DdTargets = _DdTargets()


def native_drop_rows(
    context: Gdk.DragContext,
    selection: Gtk.SelectionData,
    *targets: _DdType | None,
) -> list[tuple[str, int, Any, int | tuple[int, int]]]:
    """Decode only a matching in-process record drag, before editing any rows."""
    if not selection or not context or Gtk.drag_get_source_widget(context) is None:
        return []
    target = selection.get_target().name()
    if not any(
        entry is not None
        and entry.target_flags & Gtk.TargetFlags.SAME_APP
        and entry.drag_type == target
        for entry in targets
    ):
        return []
    payload = selection.get_data()
    if not payload:
        return []
    try:
        data = read_native_value(payload)
        rows = (
            [read_native_value(item) for item in data]
            if isinstance(data, list)
            else [data]
        )
    except (
        pickle.UnpicklingError,
        EOFError,
        TypeError,
        ValueError,
        AttributeError,
        ImportError,
        IndexError,
        OverflowError,
    ):
        return []
    if any(
        not isinstance(row, tuple)
        or len(row) != 4
        or row[0] != target
        or type(row[1]) is not int
        or not (
            type(row[3]) is int
            or (
                isinstance(row[3], tuple)
                and len(row[3]) == 2
                and all(type(index) is int for index in row[3])
            )
        )
        for row in rows
    ):
        return []
    return rows


def native_drop_handle(
    context: Gdk.DragContext, selection: Gtk.SelectionData, target: _DdType
) -> AnyHandle | None:
    """Accept one non-empty record handle, never a batch or a foreign type."""
    rows = native_drop_rows(context, selection, target)
    if len(rows) == 1 and isinstance(rows[0][2], str) and rows[0][2]:
        return cast(AnyHandle, rows[0][2])
    return None


#
# Below here is test code.
#
if __name__ == "__main__":
    print(repr(DdTargets.all_text_types()))
    print(repr(DdTargets.URL))
    print(DdTargets.is_gramps_type("pevent"))
