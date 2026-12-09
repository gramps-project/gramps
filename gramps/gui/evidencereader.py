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
"""Read local originals beside independently owned citation details and notes."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import ntpath
import os
from typing import Any
from urllib.parse import urlsplit

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.lib import Citation, Source
from gramps.gen.types import AnyHandle
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.thumbnails import get_thumbnail_image
from gramps.gui.evidenceinspector import (
    Links,
    citation_details,
    evidence_fields,
    evidence_label,
    load_source_citations,
)
from gramps.gui.recordworkspace import OriginalImagePreview, note_preview, record_object
from gramps.gui.utils import open_file_with_default_application
from gramps.gui.display import display_url

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# EvidenceReader
# -------------------------------------------------------------------------
class EvidenceReader(Gtk.Box):
    """Present saved evidence without inferring an image-to-note relationship."""

    def __init__(self, record: Source | Citation, manager: Any, links: Links) -> None:
        """Capture one tree lifetime and retain each reference as a separate choice."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.manager = manager
        self.database = manager.dbstate.db
        self.links = links
        self.live = True
        self.layout_source = 0
        self.position_source = 0
        self.restore_source = 0
        self.pending_state: dict[str, Any] | None = None
        self.note_scroll: Gtk.ScrolledWindow | None = None
        self.layout_size = (0, 0)
        self.split_positions: dict[int, int] = {}
        self.target = (self.database, type(record), record.handle)
        self.preview: OriginalImagePreview | None = None
        self.availability_status: Gtk.Label | None = None
        self.availability_handle: AnyHandle | None = None
        self.copy_status: Gtk.Label | None = None
        self.copy_handle: AnyHandle | None = None
        self.owners: list[Source | Citation] = []
        self.attachments: list[tuple[str, AnyHandle, int, AnyHandle, Any]] = []
        self.notes: list[tuple[str, AnyHandle, AnyHandle]] = []
        self.source_handle = (
            record.handle
            if isinstance(record, Source)
            else record.get_reference_handle()
        )
        self.citation_errors: list[str] = []
        self.citation_retryable = False
        if self.source_handle:
            source, citations, errors, retryable = load_source_citations(
                self.database, self.source_handle
            )
            self.citation_errors = errors
            self.citation_retryable = retryable
            if source:
                self.owners.append(source)
            self.owners.extend(citations)
        if isinstance(record, Citation):
            if all(owner.handle != record.handle for owner in self.owners):
                self.owners.append(record)
        self.citation_status = evidence_label("")
        self.citation_status.set_no_show_all(True)
        self.pack_start(self.citation_status, False, False, 0)
        self.citation_retry = Gtk.Button(label=_("Retry citation loading"))
        self.citation_retry.set_no_show_all(True)
        self.citation_retry.connect("clicked", self.cb_retry_citations)
        self.pack_start(self.citation_retry, False, False, 0)
        if self.citation_errors:
            self.citation_status.set_text(
                _("Could not load all source citations.")
                + "\n"
                + "\n".join(self.citation_errors)
            )
            self.citation_status.show()
            if self.citation_retryable:
                self.citation_retry.show()
            else:
                self.citation_retry.set_sensitive(False)
        self.context = self.selector(_("Evidence context"), self)
        for owner in self.owners:
            kind = "Source" if isinstance(owner, Source) else "Citation"
            self.context.append_text(
                "%s · %s"
                % (
                    _("Source evidence") if kind == "Source" else _("Citation"),
                    owner.get_gramps_id(),
                )
            )
        self.panes = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        self.pack_start(self.panes, True, True, 0)
        self.media_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.media_choice = self.selector(_("Original attachment"), self.media_box)
        self.media_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.media_box.pack_start(self.media_body, True, True, 0)
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.details_box.pack_start(self.details, False, False, 0)
        self.note_choice = self.selector(_("Note or transcription"), self.details_box)
        self.details_box.pack_start(
            evidence_label(
                _(
                    "Notes are selected independently; no image-to-note pairing is assumed."
                )
            ),
            False,
            False,
            0,
        )
        self.note_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.details_box.pack_start(self.note_body, True, True, 0)
        for index, child in enumerate((self.media_box, self.details_box)):
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_width(260)
            scroll.set_min_content_height(240)
            scroll.add(child)
            (self.panes.pack1 if index == 0 else self.panes.pack2)(scroll, True, False)
        self.connect("size-allocate", self.cb_allocate)
        self.connect("map", self.cb_mapped)
        self.connect("destroy", self.cb_destroy)
        self.connections = [
            manager.dbstate.connect(signal, self.cb_close)
            for signal in ("no-database", "database-changed")
        ]
        self.context.connect("changed", self.cb_context)
        self.media_choice.connect("changed", self.cb_media)
        self.note_choice.connect("changed", self.cb_note)
        self.context.set_active(
            next(
                (
                    index
                    for index, owner in enumerate(self.owners)
                    if owner.handle == record.handle
                ),
                -1,
            )
        )

    def cb_retry_citations(self, _button: Gtk.Button) -> None:
        """Reload source owners for this captured, still-open family tree."""
        if not self.live:
            return
        if not self.current() or not self.source_handle:
            self.cb_close()
            return
        source, citations, errors, retryable = load_source_citations(
            self.database, self.source_handle
        )
        selected_handle = (
            self.owners[self.context.get_active()].handle
            if hasattr(self, "context")
            and 0 <= self.context.get_active() < len(self.owners)
            else None
        )
        if source is None and not retryable and self.target[1] is Source:
            self.owners = []
        else:
            refreshed: list[Source | Citation] = [source] if source is not None else []
            refreshed.extend(citations)
            if source is None and self.target[1] is Citation:
                citation = record_object(self.database, "Citation", self.target[2])
                if citation is not None:
                    refreshed.append(citation)
            if errors and retryable and not citations:
                for owner in self.owners:
                    if isinstance(owner, Citation):
                        current = record_object(self.database, "Citation", owner.handle)
                        if (
                            current
                            and current.get_reference_handle() == self.source_handle
                        ):
                            refreshed.append(current)
            self.owners = list({owner.handle: owner for owner in refreshed}.values())
        self.citation_errors = errors
        self.citation_retryable = retryable
        self.context.remove_all()
        for owner in self.owners:
            kind = "Source" if isinstance(owner, Source) else "Citation"
            self.context.append_text(
                "%s · %s"
                % (
                    _("Source evidence") if kind == "Source" else _("Citation"),
                    owner.get_gramps_id(),
                )
            )
        self.context.set_active(
            next(
                (
                    index
                    for index, owner in enumerate(self.owners)
                    if owner.handle == selected_handle
                ),
                0 if self.owners else -1,
            )
        )
        if errors:
            self.citation_status.set_text(
                _("Could not load all source citations.") + "\n" + "\n".join(errors)
            )
            self.citation_status.show()
            self.citation_retry.set_sensitive(retryable)
            self.citation_retry.show() if retryable else self.citation_retry.hide()
        else:
            self.citation_status.set_text("")
            self.citation_status.hide()
            self.citation_retry.hide()
        self.context.grab_focus()

    def selector(self, title: str, box: Gtk.Box) -> Gtk.ComboBoxText:
        """Use a labelled keyboard selector whose text cannot force window width."""
        label = Gtk.Label.new_with_mnemonic(title)
        label.set_xalign(0)
        box.pack_start(label, False, False, 0)
        choice = Gtk.ComboBoxText()
        choice.get_accessible().set_name(title)
        label.set_mnemonic_widget(choice)
        for cell in choice.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            cell.set_property("width-chars", 24)
        box.pack_start(choice, False, False, 0)
        return choice

    def clear(self, box: Gtk.Box) -> None:
        """Release prior images and formatted text before replacing a selection."""
        for child in box.get_children():
            child.destroy()

    def current(self) -> bool:
        """Reject callbacks from a closed or replaced tree."""
        return (
            self.live
            and self.manager.dbstate.db is self.database
            and self.database.is_open()
        )

    def capture_state(self) -> dict[str, Any]:
        """Retain reading choices only for this record in this live tree."""
        context = self.context.get_active()
        media = self.media_choice.get_active()
        note = self.note_choice.get_active()
        return {
            "target": self.target,
            "context": self.owners[context].handle if context >= 0 else None,
            "attachment": self.attachments[media] if media >= 0 else None,
            "note": self.notes[note] if note >= 0 else None,
            "orientation": self.panes.get_orientation(),
            "position": self.panes.get_position(),
            "split_positions": dict(self.split_positions),
            "note_scroll": self.scroll_values(self.note_scroll),
            "image_scroll": self.scroll_values(
                self.preview.scroll if self.preview else None
            ),
            "scale": self.preview.scale if self.preview else None,
        }

    @staticmethod
    def scroll_values(scroll: Gtk.ScrolledWindow | None) -> tuple[float, float]:
        """Capture a viewport without retaining its widget or file pixels."""
        return (
            (scroll.get_hadjustment().get_value(), scroll.get_vadjustment().get_value())
            if scroll
            else (0.0, 0.0)
        )

    def restore_state(self, state: dict[str, Any]) -> None:
        """Restore exact choices; a removed reference does not select its neighbour."""
        if not self.current() or state.get("target") != self.target:
            return
        self.context.set_active(
            next(
                (
                    index
                    for index, owner in enumerate(self.owners)
                    if owner.handle == state["context"]
                ),
                -1,
            )
        )
        for selector, values, key in (
            (self.media_choice, self.attachments, "attachment"),
            (self.note_choice, self.notes, "note"),
        ):
            selector.set_active(
                next(
                    (
                        index
                        for index, value in enumerate(values)
                        if value == state[key]
                    ),
                    -1,
                )
            )
        self.panes.set_orientation(state["orientation"])
        self.panes.set_position(state["position"])
        self.split_positions = dict(state.get("split_positions", {}))
        self.split_positions[int(state["orientation"])] = state["position"]
        self.pending_state = state
        if self.get_mapped():
            self.cb_mapped(self)

    def cb_mapped(self, widget: Gtk.Widget) -> None:
        """Decode the selected original only when the reading page becomes visible."""
        if self.preview is None and self.current():
            self.cb_media(self.media_choice)
        if self.pending_state and not self.restore_source:
            if self.preview:
                self.preview.cb_scale(None, self.pending_state["scale"])
            self.restore_source = GLib.timeout_add(75, self.cb_restore_reading)

    def cb_restore_reading(self) -> bool:
        """Restore reading positions only for selections which survived refresh."""
        self.restore_source = 0
        state, self.pending_state = self.pending_state, None
        if not state or not self.current():
            return False
        media = self.media_choice.get_active()
        note = self.note_choice.get_active()
        if (
            self.preview
            and media >= 0
            and self.attachments[media] == state["attachment"]
        ):
            self.preview.cb_scale(None, state["scale"])
            self.preview.scroll.get_hadjustment().set_value(state["image_scroll"][0])
            self.preview.scroll.get_vadjustment().set_value(state["image_scroll"][1])
        if self.note_scroll and note >= 0 and self.notes[note] == state["note"]:
            self.note_scroll.get_hadjustment().set_value(state["note_scroll"][0])
            self.note_scroll.get_vadjustment().set_value(state["note_scroll"][1])
        return False

    def cb_context(self, choice: Gtk.ComboBoxText) -> None:
        """Show one owner with explicitly labelled source-level fallback evidence."""
        if not self.current():
            return
        if choice.get_active() < 0:
            self.attachments.clear()
            self.notes.clear()
            self.media_choice.remove_all()
            self.note_choice.remove_all()
            for box in (self.details, self.media_body, self.note_body):
                self.clear(box)
            self.media_choice.set_active(-1)
            self.note_choice.set_active(-1)
            self.details.pack_start(
                evidence_label(_("Selected evidence is no longer available.")),
                False,
                False,
                0,
            )
            self.details.show_all()
            return
        selected = self.owners[choice.get_active()]
        kind = "Source" if isinstance(selected, Source) else "Citation"
        owner = record_object(self.database, kind, selected.handle)
        self.clear(self.details)
        self.attachments.clear()
        self.notes.clear()
        self.media_choice.remove_all()
        self.note_choice.remove_all()
        if owner is None:
            self.details.pack_start(
                evidence_label(_("Selected evidence is no longer available.")),
                False,
                False,
                0,
            )
            self.show_all()
            return
        fields = (
            citation_details(owner, self.database, self.links)
            if isinstance(owner, Citation)
            else evidence_fields(
                [
                    (_("Title"), owner.get_title()),
                    (_("Author"), owner.get_author()),
                    (_("Publication information"), owner.get_publication_info()),
                ]
            )
        )
        summary = owner.get_page() if isinstance(owner, Citation) else owner.get_title()
        self.details.pack_start(
            evidence_label(summary or owner.get_gramps_id(), True), False, False, 0
        )
        full_details = Gtk.Expander(
            label=(
                _("Citation and source details")
                if isinstance(owner, Citation)
                else _("Source details")
            )
        )
        fields.pack_start(self.links([(kind, owner.handle)]), False, False, 0)
        full_details.add(fields)
        self.details.pack_start(full_details, False, False, 0)
        owners = [owner]
        if (
            isinstance(owner, Citation)
            and self.owners
            and isinstance(self.owners[0], Source)
        ):
            source = record_object(self.database, "Source", self.owners[0].handle)
            if source:
                owners.append(source)
        for item in owners:
            owner_kind = "Source" if isinstance(item, Source) else "Citation"
            title = "%s %s" % (
                _("Source") if owner_kind == "Source" else _("Citation"),
                item.get_gramps_id(),
            )
            for index, ref in enumerate(item.get_media_list()):
                media = record_object(self.database, "Media", ref.ref)
                self.attachments.append(
                    (owner_kind, item.handle, index, ref.ref, ref.serialize())
                )
                self.media_choice.append_text(
                    _("%(owner)s · reference %(index)d · %(media)s")
                    % {
                        "owner": title,
                        "index": index + 1,
                        "media": (
                            media.get_gramps_id() if media else _("Unavailable media")
                        ),
                    }
                )
            for handle in item.get_note_list():
                note = record_object(self.database, "Note", handle)
                self.notes.append((owner_kind, item.handle, handle))
                self.note_choice.append_text(
                    "%s · %s"
                    % (
                        title,
                        (
                            "%s · %s" % (note.get_type(), note.get_gramps_id())
                            if note
                            else _("Unavailable note")
                        ),
                    )
                )
        self.media_choice.set_active(0 if self.attachments else -1)
        self.note_choice.set_active(0 if self.notes else -1)
        self.cb_media(self.media_choice)
        self.cb_note(self.note_choice)
        self.show_all()

    def cb_media(self, choice: Gtk.ComboBoxText) -> None:
        """Read only the selected local original and preserve exact reference identity."""
        self.clear(self.media_body)
        self.preview = None
        self.availability_status = None
        self.availability_handle = None
        self.copy_status = None
        self.copy_handle = None
        if not self.current():
            return
        index = choice.get_active()
        if index < 0:
            self.media_body.pack_start(
                evidence_label(_("No original attachments for this evidence.")),
                False,
                False,
                0,
            )
        else:
            attachment = self.attachments[index]
            resolved = self.resolve_attachment(attachment)
            if resolved is None:
                self.media_body.pack_start(
                    evidence_label(_("Selected attachment is no longer available.")),
                    False,
                    False,
                    0,
                )
            else:
                ref, media = resolved
                media_handle = attachment[3]
                path = media_path_full(self.database, media.get_path())
                self.media_body.set_tooltip_text(choice.get_active_text())
                metadata = Gtk.Expander(label=_("Stored path and attachment details"))
                metadata_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                metadata.add(metadata_box)
                metadata_box.pack_start(
                    evidence_label(media.get_path()), False, False, 0
                )
                stored_path = media.get_path()
                external = self.external_url(stored_path)
                unsupported_external = external is None and self.is_external_link(
                    stored_path
                )
                if external:
                    status = _("External link — not loaded")
                elif unsupported_external:
                    status = self.unsupported_link_status()
                elif not os.path.isfile(path):
                    status = _("Original file unavailable at its linked location")
                elif not media.get_mime_type().startswith("image/"):
                    status = _("Available document — open with its desktop application")
                else:
                    status = _("Full original")
                self.availability_status = evidence_label(status)
                self.availability_handle = media_handle
                self.media_body.pack_start(self.availability_status, False, False, 0)
                if ref.get_privacy():
                    self.media_body.pack_start(
                        evidence_label(_("Private media reference")), False, False, 0
                    )
                if self.get_mapped():
                    self.preview = OriginalImagePreview(path, media.get_mime_type())
                    self.preview.scroll.set_size_request(-1, 80)
                    self.media_body.pack_start(self.preview, True, True, 0)
                if ref.get_rectangle() and os.path.isfile(path) and self.get_mapped():
                    crop = Gtk.Expander(label=_("Saved reference crop — thumbnail"))
                    crop.add(
                        Gtk.Image.new_from_pixbuf(
                            get_thumbnail_image(
                                path, media.get_mime_type(), ref.get_rectangle()
                            )
                        )
                    )
                    self.media_body.pack_start(crop, False, False, 0)
                button = Gtk.Button(
                    label=(
                        _("Open external website")
                        if external or unsupported_external
                        else _("Open original file")
                    )
                )
                button.set_sensitive(
                    bool(external)
                    or (not unsupported_external and os.path.isfile(path))
                )
                button.connect("clicked", self.cb_open, media_handle, attachment)
                self.media_body.pack_start(button, False, False, 0)
                copy = Gtk.Button(label=_("Copy stored path or link"))
                copy.connect("clicked", self.cb_copy, media_handle)
                metadata_box.pack_start(copy, False, False, 0)
                self.copy_status = evidence_label("")
                self.copy_handle = media_handle
                metadata_box.pack_start(self.copy_status, False, False, 0)
                metadata_box.pack_start(
                    self.links([("Media", media_handle)]), False, False, 0
                )
                for record_kind, handles in (
                    ("Note", ref.get_note_list()),
                    ("Citation", ref.get_citation_list()),
                ):
                    if handles:
                        metadata_box.pack_start(
                            self.links([(record_kind, value) for value in handles]),
                            False,
                            False,
                            0,
                        )
                self.media_body.pack_start(metadata, False, False, 0)
        self.media_body.show_all()

    def resolve_attachment(
        self, attachment: tuple[str, AnyHandle, int, AnyHandle, Any]
    ) -> tuple[Any, Any] | None:
        """Resolve only the exact still-owned reference captured by the reader."""
        kind, owner_handle, position, media_handle, signature = attachment
        owner = record_object(self.database, kind, owner_handle)
        refs = owner.get_media_list() if owner else []
        if position < 0 or position >= len(refs):
            return None
        reference = refs[position]
        if reference.ref != media_handle or reference.serialize() != signature:
            return None
        media = record_object(self.database, "Media", media_handle)
        if media is None:
            return None
        return reference, media

    def cb_note(self, choice: Gtk.ComboBoxText) -> None:
        """Keep note ownership and formatting independent of the selected image."""
        self.clear(self.note_body)
        self.note_scroll = None
        if not self.current():
            return
        index = choice.get_active()
        note = None
        if index >= 0:
            kind, handle, note_handle = self.notes[index]
            owner = record_object(self.database, kind, handle)
            if owner and note_handle in owner.get_note_list():
                note = record_object(self.database, "Note", note_handle)
        if note:
            self.note_body.set_tooltip_text(choice.get_active_text())
            note_scroll = Gtk.ScrolledWindow()
            self.note_scroll = note_scroll
            note_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            note_scroll.set_min_content_height(120)
            note_scroll.add(note_preview(note))
            self.note_body.pack_start(note_scroll, True, True, 0)
            self.note_body.pack_start(
                self.links([("Note", note.handle)]), False, False, 0
            )
        else:
            self.note_body.pack_start(
                evidence_label(_("No note available for this selection.")),
                False,
                False,
                0,
            )
        self.note_body.show_all()

    def cb_open(
        self,
        button: Gtk.Button,
        handle: AnyHandle,
        attachment: tuple[str, AnyHandle, int, AnyHandle, Any] | None = None,
    ) -> None:
        """Recheck the exact reference and local target before native opening."""
        if self.current():
            if attachment is not None and self.resolve_attachment(attachment) is None:
                button.set_sensitive(False)
                if (
                    self.availability_status is not None
                    and self.availability_handle == handle
                ):
                    self.availability_status.set_text(
                        _(
                            "This attachment changed or is no longer available. "
                            "Select it again."
                        )
                    )
                return
            media = record_object(self.database, "Media", handle)
            stored_path = media.get_path() if media else ""
            path = media_path_full(self.database, stored_path) if media else ""
            external = self.external_url(stored_path) if media else None
            if external:
                display_url(external)
            elif media and self.is_external_link(stored_path):
                button.set_sensitive(False)
                if (
                    self.availability_status is not None
                    and self.availability_handle == handle
                ):
                    self.availability_status.set_text(self.unsupported_link_status())
            elif os.path.isfile(path):
                open_file_with_default_application(path, self.manager.uistate)
            else:
                button.set_sensitive(False)
                if (
                    self.availability_status is not None
                    and self.availability_handle == handle
                ):
                    self.availability_status.set_text(
                        _("Original file unavailable at its linked location")
                    )

    @staticmethod
    def external_url(path: str) -> str | None:
        """Allow an explicit website action only for an ordinary HTTP(S) address."""
        try:
            url = urlsplit(path)
            return (
                path
                if url.scheme.lower() in ("http", "https")
                and url.hostname
                and not any(char.isspace() for char in path)
                else None
            )
        except ValueError:
            return None

    @staticmethod
    def is_external_link(path: str) -> bool:
        """Identify URI-shaped values without treating Windows drives as schemes."""
        try:
            url = urlsplit(path)
        except ValueError:
            return path.lower().startswith(("http:", "https:")) or "://" in path
        return bool(url.scheme and not ntpath.splitdrive(path)[0])

    @staticmethod
    def unsupported_link_status() -> str:
        """Explain why a stored external URI cannot be opened from this reader."""
        return _(
            "This stored link cannot be opened here. Only valid HTTP and HTTPS links are supported."
        )

    def cb_copy(self, button: Gtk.Button, handle: AnyHandle) -> None:
        """Copy the saved path without opening, retrieving or rewriting its target."""
        if self.current():
            media = record_object(self.database, "Media", handle)
            if media:
                path = media.get_path()
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(path, -1)
                if self.copy_status is not None and self.copy_handle == handle:
                    self.copy_status.set_text(_("Stored path or link copied"))

    def cb_allocate(self, widget: Gtk.Widget, allocation: Any) -> None:
        """Stack the same live panes when their available reading width is narrow."""
        self.layout_size = (allocation.width, allocation.height)
        orientation = (
            Gtk.Orientation.HORIZONTAL
            if allocation.width >= 800
            else Gtk.Orientation.VERTICAL
        )
        if self.panes.get_orientation() != orientation and not self.layout_source:
            if self.panes.get_position() > 0:
                self.split_positions[int(self.panes.get_orientation())] = (
                    self.panes.get_position()
                )
            self.layout_source = GLib.idle_add(self.cb_layout)

    def cb_layout(self) -> bool:
        """Reflow after GTK finishes allocating the previous orientation."""
        self.layout_source = 0
        if self.live:
            width, height = self.layout_size
            orientation = (
                Gtk.Orientation.HORIZONTAL if width >= 800 else Gtk.Orientation.VERTICAL
            )
            self.panes.set_orientation(orientation)
            if not self.position_source:
                self.position_source = GLib.timeout_add(50, self.cb_position)
        return False

    def cb_position(self) -> bool:
        """Set the initial split only after the new pane orientation is allocated."""
        self.position_source = 0
        if self.live:
            width, height = (
                self.panes.get_allocated_width(),
                self.panes.get_allocated_height(),
            )
            self.panes.set_position(
                self.split_positions.get(
                    int(self.panes.get_orientation()),
                    round(
                        (
                            width
                            if self.panes.get_orientation()
                            == Gtk.Orientation.HORIZONTAL
                            else height
                        )
                        * (
                            0.55
                            if self.panes.get_orientation()
                            == Gtk.Orientation.HORIZONTAL
                            else 0.4
                        )
                    ),
                )
            )
        return False

    def cb_close(self, *args: Any) -> None:
        """Erase old-tree content immediately, including decoded image pixels."""
        self.live = False
        if self.restore_source:
            GLib.source_remove(self.restore_source)
            self.restore_source = 0
        self.pending_state = None
        self.preview = None
        self.owners.clear()
        self.attachments.clear()
        self.notes.clear()
        if self.position_source:
            GLib.source_remove(self.position_source)
            self.position_source = 0
        if self.layout_source:
            GLib.source_remove(self.layout_source)
            self.layout_source = 0
        self.clear(self)

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release tree listeners when the hosting workspace rebuilds."""
        self.live = False
        self.preview = None
        if self.restore_source:
            GLib.source_remove(self.restore_source)
            self.restore_source = 0
        self.pending_state = None
        if self.position_source:
            GLib.source_remove(self.position_source)
            self.position_source = 0
        if self.layout_source:
            GLib.source_remove(self.layout_source)
            self.layout_source = 0
        for connection in self.connections:
            self.manager.dbstate.disconnect(connection)
        self.connections.clear()
