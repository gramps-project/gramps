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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Inspect reusable Media metadata and evidence without opening its file."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.errors import HandleError
from gramps.gen.lib import Media, Note
from gramps.gui.eventinspector import event_field, event_label
from gramps.gui.evidenceinspector import (
    Links,
    direct_evidence_panel,
    evidence_card,
)
from gramps.gui.recordattributes import record_attribute_panel
from gramps.gui.recordtags import record_tag_panel
from gramps.gui.transcription import transcription_controls

_ = glocale.translation.gettext


def media_pages(
    record: Media,
    manager: Any,
    links: Links,
    note_preview: Callable[[Note], Gtk.Widget],
) -> list[tuple[str, Gtk.Widget]]:
    """Show recorded metadata, direct evidence and ordered attribute ownership."""
    database = manager.dbstate.db
    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for title, value in (
        (_("Record ID"), record.get_gramps_id()),
        (_("Description"), record.get_description()),
        (_("Recorded date"), date_displayer.display(record.get_date_object())),
        (_("MIME type"), record.get_mime_type()),
        (_("Stored path or URL"), record.get_path()),
        (_("Recorded checksum"), record.get_checksum()),
        (_("Privacy"), _("Private") if record.get_privacy() else _("Public")),
    ):
        details.pack_start(event_field(title, value), False, False, 0)
    details.pack_start(
        event_label(
            _(
                "The checksum is the recorded value; this view does not verify or "
                "open the file. Shared Media changes affect every owner. Attachment "
                "crops, privacy and evidence remain on each owner's media reference."
            )
        ),
        False,
        False,
        0,
    )
    details.set_name("gramps-media-details")
    evidence = direct_evidence_panel(record, links, manager)
    evidence.set_name("gramps-media-evidence")
    evidence.pack_start(record_tag_panel(record, links, manager), False, False, 0)
    evidence.pack_start(
        transcription_controls(manager, database, record), False, False, 0
    )
    for index, handle in enumerate(record.get_note_list(), 1):
        card = evidence_card(_("Record note %d") % index)
        try:
            note = database.get_note_from_handle(handle)
        except HandleError:
            note = None
        if note is None:
            card.pack_start(
                event_field(_("Unavailable note handle"), handle), False, False, 0
            )
        else:
            for title, value in (
                (_("Note ID"), note.get_gramps_id()),
                (_("Type"), str(note.get_type())),
                (_("Privacy"), _("Private") if note.get_privacy() else _("Public")),
            ):
                card.pack_start(event_field(title, value), False, False, 0)
            card.pack_start(links([("Note", handle)]), False, False, 0)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_height(120)
            scroll.add(note_preview(note))
            card.pack_start(scroll, True, True, 0)
        evidence.pack_start(card, False, False, 0)
    attributes = record_attribute_panel(record, links, manager)
    attributes.set_name("gramps-media-attributes")
    return [
        (_("Details"), details),
        (_("Evidence"), evidence),
        (_("Attributes"), attributes),
    ]
