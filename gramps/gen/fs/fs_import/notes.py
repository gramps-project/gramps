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
from gramps.gen.lib import Note, NoteType, StyledText, StyledTextTag, StyledTextTagType
from gramps.gen.types import NoteHandle


def add_note(
    db: DbWriteBase, txn: DbTxn, fs_note: Any, existing_note_handles: list[NoteHandle]
) -> Note:
    """Reuse an exact note within its owner, retaining anonymous note text."""
    note_type = NoteType(fs_note.subject)
    text = fs_note.text or ""
    for handle in existing_note_handles:
        note = db.get_note_from_handle(handle)
        if note is None or note.get_type() != note_type:
            continue
        if not fs_note.id and note.get() == text:
            return note
        if (
            fs_note.id
            and note.get() == "\ufeff" + text
            and any(
                tag.name == StyledTextTagType.LINK
                and tag.value == "_fsftid=" + fs_note.id
                for tag in note.get_styledtext().get_tags()
            )
        ):
            return note

    gr_note = Note()
    gr_note.set_format(Note.FORMATTED)
    gr_note.set_type(note_type)
    if fs_note.id:
        # store FSFTID in a LINK tag on the first char
        tags = [
            StyledTextTag(
                StyledTextTagType.LINK,
                "_fsftid=" + fs_note.id,
                [(0, 1)],
            )
        ]
        gr_note.set_styledtext(StyledText("\ufeff" + text, tags))
    else:
        gr_note.set_styledtext(StyledText(text))

    db.add_note(gr_note, txn)
    db.commit_note(gr_note, txn)
    return gr_note
