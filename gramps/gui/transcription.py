#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Stage uncertainty-aware media transcriptions in the native Note editor.

A transcription is a reading of a record, not the record itself.  The
template keeps the source wording separate from editorial insertions
and uncertainty markers.  Nothing is saved here: the researcher
finishes the Note editor, then saves the media owner to keep the
staged attachment, exactly as with research questions.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from copy import deepcopy
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import Media, Note, NoteType
from gramps.gen.types import MediaHandle
from gramps.gui.editors import EDITORS, EditNote
from gramps.gui.evidenceinspector import EVIDENCE_TABS, evidence_label
from gramps.gui.mediaattachments import attachment_edit_error

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def transcription_template(record: Media) -> str:
    """Build the editable starting text for one media transcription."""
    lines = [
        _("Transcription of %s") % (record.get_description() or record.get_gramps_id()),
        "",
        _("Media record: %s") % record.get_gramps_id(),
        _("Stored path or URL: %s") % record.get_path(),
        _("Transcribed by / date:"),
        "",
        _(
            "Conventions — copy the wording, spelling and line breaks as "
            "written. Mark an uncertain reading as [word?], unreadable "
            "text as [illegible], and anything you add yourself in "
            "[square brackets]. Do not silently modernise names, dates "
            "or places; note the original wording first."
        ),
        "",
        _("Transcription:"),
        "",
    ]
    return "\n".join(lines)


def create_transcript_for_media(
    manager: Any, database: DbReadBase, media_handle: MediaHandle
) -> str:
    """Stage a new Transcript note on its exact media owner for review."""
    error = attachment_edit_error(manager, database)
    if error:
        return error
    tab = EVIDENCE_TABS.get("Media", {}).get("Note")
    if tab is None:
        return _("Transcriptions cannot be attached to this record type.")
    try:
        owner = database.get_media_from_handle(media_handle)
    except HandleError:
        owner = None
    if owner is None:
        return _("The media record is unavailable. Refresh the record.")
    snapshot = deepcopy(owner.serialize())
    notes = tuple(owner.get_note_list())
    try:
        editor = EDITORS["Media"](manager.dbstate, manager.uistate, [], owner)
    except WindowActiveError:
        return _("Finish the open media editor before starting a transcription.")
    section = getattr(editor, tab)
    notebook = section.parent_notebook
    notebook.set_current_page(notebook.page_num(section))
    error = attachment_edit_error(manager, database)
    if error:
        return error
    try:
        current = database.get_media_from_handle(media_handle)
    except HandleError:
        current = None
    if current is None or current.serialize() != snapshot:
        return _("The media record changed. Continue in the open media editor.")
    if tuple(section.get_data()) != notes:
        return _("The media note list changed. Continue in the open media editor.")
    note = Note()
    note.set_type(NoteType.TRANSCRIPT)
    note.set(transcription_template(owner))
    try:
        EditNote(
            manager.dbstate,
            manager.uistate,
            editor.track,
            note,
            section.capture_append(section.add_callback),
            extratype=[NoteType.TRANSCRIPT],
        )
    except WindowActiveError:
        return _("Finish the open Note editor before starting a transcription.")
    return _(
        "Finish the Note editor, then save the media record to keep its "
        "transcription. A separately saved Note remains if the media "
        "record is cancelled."
    )


# -------------------------------------------------------------------------
#
# Transcription controls
#
# -------------------------------------------------------------------------
def transcription_controls(
    manager: Any, database: DbReadBase, record: Media
) -> Gtk.Box:
    """Offer guided transcription beside a media record's existing notes."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.get_style_context().add_class("gramps-transcription-controls")
    status = evidence_label("")
    status.set_no_show_all(True)
    live = True

    def cb_destroy(widget: Gtk.Widget) -> None:
        """Retire feedback when the inspector row is rebuilt."""
        nonlocal live
        live = False

    box.connect("destroy", cb_destroy)
    transcripts = 0
    for handle in record.get_note_list():
        try:
            note = database.get_note_from_handle(handle)
        except HandleError:
            note = None
        if note is not None and note.get_type() == NoteType.TRANSCRIPT:
            transcripts += 1
    heading = (
        _("Transcribe this media")
        if not transcripts
        else _("Add another transcription")
    )
    button = Gtk.Button(label=heading)
    button.set_tooltip_text(
        _(
            "Open a Transcript Note with uncertainty conventions, staged "
            "on this media record for its owner's Save."
        )
    )
    button.set_sensitive(not database.readonly)
    button.get_accessible().set_name(_("Transcribe media %s") % record.get_gramps_id())

    def cb_transcribe(widget: Gtk.Button) -> None:
        """Open the staged transcription workflow and keep its feedback."""
        try:
            message = create_transcript_for_media(manager, database, record.handle)
        except Exception as error:
            LOG.exception("Could not open transcription workflow")
            message = _("Could not open the transcription workflow: %s") % (
                str(error) or type(error).__name__
            )
        if live:
            status.set_text(message)
            status.set_visible(bool(message))

    button.connect("clicked", cb_transcribe)
    box.pack_start(button, False, False, 0)
    if transcripts:
        box.pack_start(
            evidence_label(
                glocale.translation.ngettext(
                    "%d transcription is already attached below.",
                    "%d transcriptions are already attached below.",
                    transcripts,
                )
                % transcripts
            ),
            False,
            False,
            0,
        )
    box.pack_start(status, False, False, 0)
    return box
