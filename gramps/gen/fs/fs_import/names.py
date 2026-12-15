#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2024-2025  Gabriel Rios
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

from __future__ import annotations

from typing import Any

from gramps.gen.db.base import DbWriteBase
from gramps.gen.db.txn import DbTxn
from gramps.gen.lib import Name, NameType, Person

from .notes import add_note


def add_name(db: DbWriteBase, txn: DbTxn, fs_name: Any, gr_person: Person) -> None:
    """Keep the provider name and its notes together when selecting a primary name."""
    name = Name()
    if fs_name.type == "http://gedcomx.org/MarriedName":
        name.set_type(NameType(NameType.MARRIED))
    elif fs_name.type == "http://gedcomx.org/AlsoKnownAs":
        name.set_type(NameType(NameType.AKA))
    elif fs_name.type == "http://gedcomx.org/BirthName":
        name.set_type(NameType(NameType.BIRTH))
    else:
        # nickName, AdoptiveName, FormalName, ReligiousName, #InformalName
        name.set_type(NameType(NameType.CUSTOM))

    name.set_first_name(fs_name.akGiven())
    name.get_primary_surname().set_surname(fs_name.akSurname())

    for fs_note in fs_name.notes:
        note = add_note(db, txn, fs_note, name.note_list)
        name.add_note(note.handle)

    if getattr(fs_name, "preferred", False):
        gr_person.set_primary_name(name)
    else:
        gr_person.add_alternate_name(name)


def add_names(db: DbWriteBase, txn: DbTxn, fs_person: Any, gr_person: Person) -> None:
    """Apply the provider's preferred and alternate names to their owner."""
    for fs_name in fs_person.names:
        add_name(db, txn, fs_name, gr_person)
