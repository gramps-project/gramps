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
"""A media grid sharing the native list's records, actions and selection."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections import OrderedDict
from copy import deepcopy
import hashlib
import logging
import ntpath
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale, SIZE_LARGE
from gramps.gen.db.base import DbReadBase
from gramps.gen.db import DbTxn
from gramps.gen.db.exceptions import DbException, DbWriteFailure
from gramps.gen.errors import ValidationError
from gramps.gen.lib import Media
from gramps.gen.mime import get_type
from gramps.gen.types import MediaHandle
from gramps.gen.utils.file import (
    create_checksum,
    media_path,
    media_path_full,
    relative_path,
)
from gramps.gen.utils.thumbnails import get_thumbnail_image
from gramps.gui.recordworkspace import (
    OriginalImagePreview,
    disconnect_records,
    record_object,
    record_label,
    record_signals,
    text_label,
)
from gramps.gui.display import display_url
from gramps.gui.workspace import workspace_grid, workspace_icon
from gramps.gui.utils import open_file_with_default_application
from gramps.gui.utils import is_right_click
from gramps.gui.dialog import ErrorDialog
from gramps.gui.views.pageview import scroll_position, restore_scroll_position
from gramps.gui.widgets.selectionwidget import Region, SelectionWidget

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# MediaReview
# -------------------------------------------------------------------------
class MediaReview(Gtk.Dialog):
    """Bind a media operation to the exact tree, record and shared owners."""

    def __init__(
        self, dbstate: Any, handle: MediaHandle | None, parent: Gtk.Window, title: str
    ) -> None:
        """Capture revisions without changing the database or preferences."""
        super().__init__(title=title, transient_for=parent, modal=True)
        self.get_style_context().add_class("gramps-managed-window")
        self.set_default_size(680, 560)
        self.set_destroy_with_parent(True)
        self.dbstate = dbstate
        self.database = dbstate.db
        self.handle = handle
        self.original = (
            self.database.get_media_from_handle(handle) if handle else Media()
        )
        if self.original is None:
            self.destroy()
            raise ValidationError(
                _("The selected media record is no longer available.")
            )
        self.baseline = deepcopy(self.original.serialize())
        self.base_path = media_path(self.database)
        try:
            self.owners = self.owner_snapshot()
        except ValidationError:
            self.destroy()
            raise
        self.invalidated = False
        self.signals = [
            dbstate.connect(signal, self.cb_invalidated)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("destroy", self.cb_destroy)

    def owner_snapshot(self) -> list[tuple[str, Any, Any]]:
        """Keep every backlink owner and its reference details revision-bound."""
        if self.handle is None:
            return []
        result = []
        for kind, handle in sorted(self.database.find_backlink_handles(self.handle)):
            owner = record_object(self.database, kind, handle)
            if owner is None:
                raise ValidationError(
                    _(
                        "A linked record is no longer available. "
                        "Reopen the media record before continuing."
                    )
                )
            result.append((kind, handle, deepcopy(owner.serialize())))
        return result

    def require_current(self) -> None:
        """Reject closed, replaced, read-only or changed shared-record reviews."""
        if (
            self.invalidated
            or self.dbstate.db is not self.database
            or not self.dbstate.is_open()
            or self.database.readonly
        ):
            raise ValidationError(
                _(
                    "This tree is no longer available for this change. "
                    "Open a new review in a writable tree."
                )
            )
        current = (
            self.database.get_media_from_handle(self.handle)
            if self.handle
            else self.original
        )
        if (
            current is None
            or current.serialize() != self.baseline
            or media_path(self.database) != self.base_path
            or self.owner_snapshot() != self.owners
        ):
            raise ValidationError(
                _(
                    "The media record or its references changed. "
                    "Open a new media review."
                )
            )

    @staticmethod
    def file_state(path: Path) -> tuple[int, int, int, int]:
        """Identify a regular local file without changing it."""
        if not path.is_file():
            raise ValidationError(_("Select an existing local file."))
        value = path.stat()
        return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns

    def cb_invalidated(self, *args: Any) -> None:
        """Never revive a review after an open-tree lifetime ends."""
        self.invalidated = True
        self.apply_button.set_sensitive(False)
        self.status.set_text(
            _("The tree changed. Close this review and open it again.")
        )

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release tree lifetime callbacks without persisting the draft."""
        for signal in self.signals:
            self.dbstate.disconnect(signal)
        self.signals.clear()


# -------------------------------------------------------------------------
# MediaRelink
# -------------------------------------------------------------------------
class MediaRelink(MediaReview):
    """Review local file linking, copying or replacement before one transaction."""

    def __init__(
        self,
        dbstate: Any,
        handle: MediaHandle | None,
        parent: Gtk.Window,
        operation: str = "relink",
    ) -> None:
        """Capture the exact open tree, record and affected owners for review."""
        self.operation = operation
        title = {
            "relink": _("Relink file"),
            "link": _("Link file"),
            "copy": _("Copy file and use copy"),
        }[operation]
        super().__init__(dbstate, handle, parent, title)
        self.replacement: Path | None = None
        self.file_signature: tuple[int, int, int, int] | None = None
        self.checksum = ""
        self.mime_type = ""
        self.source: Path | None = None
        self.destination_parent: tuple[int, int] | None = None
        if operation == "copy":
            try:
                self.source = Path(
                    media_path_full(self.database, self.original.get_path())
                ).resolve(strict=True)
                self.file_signature, self.checksum = self.inspect_file(self.source)
                self.mime_type = (
                    get_type(str(self.source)) or "application/octet-stream"
                )
            except (OSError, ValidationError):
                self.destroy()
                raise
        self.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        self.apply_button = self.add_button(title, Gtk.ResponseType.APPLY)
        self.apply_button.get_style_context().add_class("suggested-action")
        self.apply_button.set_sensitive(False)
        self.set_default_response(Gtk.ResponseType.CANCEL)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_border_width(16)
        body.get_style_context().add_class("gramps-person-workspace")
        body.pack_start(
            text_label(
                self.original.get_description() or self.original.gramps_id or title,
                "gramps-person-name",
            ),
            False,
            False,
            0,
        )
        body.pack_start(
            text_label(_("Recorded path"), "gramps-person-section"), False, False, 0
        )
        body.pack_start(text_label(self.original.get_path()), False, False, 0)
        choose = Gtk.Button(
            label=_("Choose destination…") if operation == "copy" else _("Choose file…")
        )
        choose.connect("clicked", self.cb_choose)
        body.pack_start(choose, False, False, 0)
        self.replacement_label = text_label(_("No file selected."))
        body.pack_start(self.replacement_label, False, False, 0)
        self.description = Gtk.Entry()
        self.description.get_accessible().set_name(_("Media title"))
        if operation == "link":
            body.pack_start(text_label(_("Media title")), False, False, 0)
            body.pack_start(self.description, False, False, 0)
        self.relative = Gtk.CheckButton(
            label=_("Store the path relative to the media folder")
        )
        self.relative.set_active(config.get("behavior.addmedia-relative-path"))
        self.relative.connect("toggled", self.cb_path)
        body.pack_start(self.relative, False, False, 0)
        self.path_label = text_label("")
        body.pack_start(self.path_label, False, False, 0)
        body.pack_start(
            text_label(
                _(
                    "The original stays in place. All references will use the verified copy. "
                    "Undo restores the previous path; the copy stays available for Redo."
                )
                if operation == "copy"
                else (
                    _(
                        "Create a media record linked to this file in its current location. "
                        "The file is not copied or changed."
                    )
                    if operation == "link"
                    else _(
                        "Every reference to this shared media record will use the "
                        "replacement. Existing crops and reference details are retained. "
                        "Files are left in their current locations."
                    )
                )
            ),
            False,
            False,
            0,
        )
        body.pack_start(
            text_label(
                ngettext("%d affected record", "%d affected records", len(self.owners))
                % len(self.owners),
                "gramps-person-section",
            ),
            False,
            False,
            0,
        )
        for kind, owner_handle, dummy_serialized in self.owners:
            owner = record_object(self.database, kind, owner_handle)
            body.pack_start(
                text_label(
                    _("%(kind)s: %(record)s")
                    % {
                        "kind": _(kind),
                        "record": record_label(self.database, kind, owner),
                    }
                ),
                False,
                False,
                0,
            )
        self.status = text_label("")
        body.pack_start(self.status, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(body)
        self.get_content_area().pack_start(scroll, True, True, 0)
        self.connect("response", self.cb_response)
        self.show_all()

    @classmethod
    def inspect_file(cls, path: Path) -> tuple[tuple[int, int, int, int], str]:
        """Capture stable local file identity and the native checksum."""
        before = cls.file_state(path)
        checksum = create_checksum(str(path))
        if not checksum or before != cls.file_state(path):
            raise ValidationError(
                _("The file could not be read consistently. Select it again.")
            )
        return before, checksum

    def choose_replacement(self, filename: str) -> None:
        """Inspect a selected file and stage only its path, MIME type and checksum."""
        self.require_current()
        self.replacement = None
        self.apply_button.set_sensitive(False)
        if self.operation == "copy":
            selected = Path(filename).absolute()
            path = selected.parent.resolve(strict=True) / selected.name
            if path.exists() or path.is_symlink():
                raise ValidationError(
                    _("Choose a new filename. Existing files are never overwritten.")
                )
            parent = path.parent.stat()
            self.destination_parent = parent.st_dev, parent.st_ino
            self.require_file()
        else:
            path = Path(filename).resolve(strict=True)
            self.file_signature, self.checksum = self.inspect_file(path)
            self.mime_type = get_type(str(path)) or "application/octet-stream"
            if self.operation == "link" and not self.description.get_text():
                self.description.set_text(path.name)
        self.replacement = path
        self.replacement_label.set_text(str(path) + "\n" + self.mime_type)
        self.status.set_text("")
        self.cb_path()
        self.apply_button.set_sensitive(True)

    def selected_path(self) -> str:
        """Follow the native relative-path preference without changing its value."""
        value = str(self.replacement)
        return (
            relative_path(value, self.base_path)
            if self.relative.get_active()
            else value
        )

    def require_file(self) -> None:
        """Reject changes to the file actually reviewed, including before copying."""
        path = self.source if self.operation == "copy" else self.replacement
        if path is None:
            raise ValidationError(_("Select a file first."))
        if self.inspect_file(path) != (self.file_signature, self.checksum):
            raise ValidationError(_("The reviewed file changed. Open a new review."))

    def apply_relink(self) -> None:
        """Commit one native transaction, retaining verified copies through Undo."""
        self.require_current()
        self.require_file()
        if self.replacement is None:
            raise ValidationError(_("Select a destination first."))
        if self.operation == "copy":
            self.copy_and_commit()
        else:
            self.commit_media()

    def commit_media(self) -> None:
        """Change only the file fields, or add a newly linked native Media record."""
        self.require_current()
        if self.replacement is None:
            raise ValidationError(_("Select a file first."))
        media = Media(self.original)
        media.set_path(self.selected_path())
        media.set_mime_type(self.mime_type)
        media.set_checksum(self.checksum)
        if self.operation == "link":
            media.set_description(
                self.description.get_text().strip() or self.replacement.name
            )
            with DbTxn(
                _("Link Media Object (%s)") % media.get_description(), self.database
            ) as transaction:
                self.database.add_media(media, transaction)
            self.invalidated = True
        elif media.serialize() != self.baseline:
            with DbTxn(
                (
                    _("Copy Media Object (%s)")
                    if self.operation == "copy"
                    else _("Relink Media Object (%s)")
                )
                % media.get_description(),
                self.database,
            ) as transaction:
                if self.operation == "copy":
                    transaction.on_completion(self.cb_copy_completed)
                self.database.commit_media(media, transaction)

    def cb_copy_completed(self, committed: bool) -> None:
        """Protect saved media from cleanup if a later view notification fails."""
        self._copy_committed = committed

    def copy_and_commit(self) -> None:
        """Exclusively create and verify a copy; clean up only unchanged owned bytes."""
        path = self.replacement
        source_path = self.source
        if path is None or source_path is None:
            raise ValidationError(_("Select a source and destination first."))
        parent = path.parent.stat()
        if (
            parent.st_dev,
            parent.st_ino,
        ) != self.destination_parent or path.parent.resolve() != path.parent:
            raise ValidationError(_("The destination folder changed. Select it again."))
        identity = None
        self._copy_committed = False
        digest = hashlib.sha256()
        try:
            with path.open("xb") as target:
                stat = os.fstat(target.fileno())
                identity = stat.st_dev, stat.st_ino
                with source_path.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        target.write(chunk)
                        digest.update(chunk)
                target.flush()
                os.fsync(target.fileno())
            if (
                self.file_state(path)[:2] != identity
                or create_checksum(str(path)) != self.checksum
            ):
                raise ValidationError(_("The copy could not be verified."))
            self.require_file()
            self.commit_media()
        except BaseException as error:
            if self._copy_committed:
                self.invalidated = True
                raise ValidationError(
                    _("The copy was saved. Reopen the media record to refresh it.")
                ) from error
            if identity is not None and path.exists():
                try:
                    before = path.lstat()
                    if (before.st_dev, before.st_ino) != identity:
                        raise OSError("The created copy changed") from error
                    current = hashlib.sha256()
                    with path.open("rb") as saved:
                        for chunk in iter(lambda: saved.read(1024 * 1024), b""):
                            current.update(chunk)
                    after = path.lstat()
                    if (
                        current.digest() != digest.digest()
                        or (after.st_dev, after.st_ino) != identity
                        or after.st_mtime_ns != before.st_mtime_ns
                        or after.st_size != before.st_size
                    ):
                        raise OSError("The created copy changed") from error
                    path.unlink()
                except OSError:
                    raise ValidationError(
                        _(
                            "The operation failed. An uncommitted copy was retained for inspection: %s"
                        )
                        % path
                    ) from error
            raise

    def cb_choose(self, button: Gtk.Button) -> None:
        """Use a local-only native chooser without saving chooser preferences."""
        chooser = Gtk.FileChooserDialog(
            title=(
                _("Choose destination")
                if self.operation == "copy"
                else _("Choose file")
            ),
            transient_for=self,
            action=(
                Gtk.FileChooserAction.SAVE
                if self.operation == "copy"
                else Gtk.FileChooserAction.OPEN
            ),
        )
        chooser.set_local_only(True)
        chooser.add_buttons(
            _("Cancel"), Gtk.ResponseType.CANCEL, _("Select"), Gtk.ResponseType.OK
        )
        try:
            if chooser.run() == Gtk.ResponseType.OK:
                self.choose_replacement(chooser.get_filename())
        except (OSError, ValidationError) as error:
            self.status.set_text(str(error))
        finally:
            chooser.destroy()

    def cb_path(self, *args: Any) -> None:
        """Show the exact stored path before Apply."""
        self.path_label.set_text(
            _("New recorded path: %s") % self.selected_path()
            if self.replacement is not None
            else ""
        )

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Cancel without writes or apply once and close the review."""
        if response == Gtk.ResponseType.APPLY:
            try:
                self.apply_relink()
            except (OSError, ValidationError, DbException, DbWriteFailure) as error:
                self.status.set_text(str(error))
                self.apply_button.set_sensitive(False)
                return
        self.destroy()


# -------------------------------------------------------------------------
# MediaCrop
# -------------------------------------------------------------------------
class MediaCrop(MediaReview):
    """Edit one owner's crop without changing the shared image or other references."""

    def __init__(self, dbstate: Any, handle: MediaHandle, parent: Gtk.Window) -> None:
        """Review a detached reference and display the original beside its preview."""
        super().__init__(dbstate, handle, parent, _("Portrait / reference crop"))
        self.references: list[tuple[str, Any, int]] = []
        self.syncing = False
        self.restoring_owner = False
        self.current_reference: int | None = None
        self.rectangle = (0, 0, 100, 100)
        self.saved_rectangle = self.rectangle
        try:
            self.path = Path(
                media_path_full(self.database, self.original.get_path())
            ).resolve(strict=True)
            self.file_signature = MediaRelink.inspect_file(self.path)
            self.pixels = GdkPixbuf.Pixbuf.new_from_file(str(self.path))
            if MediaRelink.inspect_file(self.path) != self.file_signature:
                raise ValidationError(
                    _("The original image changed. Open a new crop review.")
                )
        except (OSError, ValidationError, GLib.Error):
            self.destroy()
            raise ValidationError(
                _("Crop requires an available local image.")
            ) from None
        self.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        self.apply_button = self.add_button(_("Apply crop"), Gtk.ResponseType.APPLY)
        self.apply_button.get_style_context().add_class("suggested-action")
        self.set_default_response(Gtk.ResponseType.CANCEL)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_border_width(16)
        body.get_style_context().add_class("gramps-person-workspace")
        body.pack_start(
            text_label(
                self.original.get_description() or self.original.gramps_id,
                "gramps-person-name",
            ),
            False,
            False,
            0,
        )
        body.pack_start(
            text_label(
                _(
                    "Choose the reference to crop. Only that reference is saved; the original file and all other crops stay unchanged."
                )
            ),
            False,
            False,
            0,
        )
        body.pack_start(text_label(_("Linked record and reference")), False, False, 0)
        self.owner = Gtk.ComboBoxText()
        self.owner.get_accessible().set_name(_("Linked record and reference"))
        for cell in self.owner.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            cell.set_property("width-chars", 24)
        for kind, owner_handle, _serialized in self.owners:
            record = record_object(self.database, kind, owner_handle)
            for index, reference in enumerate(
                getattr(record, "get_media_list", lambda: [])()
            ):
                if reference.ref == handle:
                    self.references.append((kind, owner_handle, index))
                    label = _("%(kind)s: %(record)s · reference %(number)d") % {
                        "kind": _(kind),
                        "record": record_label(self.database, kind, record),
                        "number": index + 1,
                    }
                    if kind == "Person" and index == 0:
                        label += " · " + _("Primary portrait")
                    self.owner.append_text(label)
        body.pack_start(self.owner, False, False, 0)
        self.selection = SelectionWidget()
        self.selection.set_multiple_selection(False)
        self.selection.set_size_request(200, 220)
        body.pack_start(self.selection, True, True, 0)
        controls = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.coordinates: list[Gtk.SpinButton] = []
        for index, label in enumerate(
            (_("Left (%)"), _("Top (%)"), _("Right (%)"), _("Bottom (%)"))
        ):
            spin = Gtk.SpinButton.new_with_range(0, 100, 1)
            spin.get_accessible().set_name(label)
            spin.connect("value-changed", self.cb_coordinates)
            self.coordinates.append(spin)
            controls.attach(text_label(label), (index % 2) * 2, index // 2, 1, 1)
            controls.attach(spin, (index % 2) * 2 + 1, index // 2, 1, 1)
        body.pack_start(controls, False, False, 0)
        reset = Gtk.Button(label=_("Use full image"))
        reset.connect("clicked", self.cb_reset)
        body.pack_start(reset, False, False, 0)
        self.preview = Gtk.Image()
        self.preview.set_halign(Gtk.Align.START)
        body.pack_start(self.preview, False, False, 0)
        self.preview_label = text_label("")
        body.pack_start(self.preview_label, False, False, 0)
        self.status = text_label("")
        body.pack_start(self.status, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(body)
        self.get_content_area().pack_start(scroll, True, True, 0)
        self.owner.connect("changed", self.cb_owner)
        self.selection.connect("region-created", self.cb_region)
        self.selection.connect("region-modified", self.cb_region)
        self.connect("response", self.cb_response)
        self.show_all()
        self.selection.load_image(str(self.path))
        if self.references:
            self.owner.set_active(0)
        else:
            self.apply_button.set_sensitive(False)
            self.status.set_text(
                _(
                    "This image has no linked references to crop. Link it to a record first."
                )
            )

    def cb_owner(self, widget: Gtk.ComboBox) -> None:
        """Load the saved crop for precisely one owner and list position."""
        if self.restoring_owner:
            return
        selected = self.owner.get_active()
        if selected < 0 or selected == self.current_reference:
            return

        if (
            self.current_reference is not None
            and self.rectangle != self.saved_rectangle
            and not self.confirm_discard_crop()
        ):
            self.restoring_owner = True
            try:
                self.owner.set_active(self.current_reference)
            finally:
                self.restoring_owner = False
            return

        try:
            self.require_current()
            kind, handle, index = self.references[selected]
            record = record_object(self.database, kind, handle)
            expected = next(
                serial
                for owner_kind, owner_handle, serial in self.owners
                if (owner_kind, owner_handle) == (kind, handle)
            )
            references = record.get_media_list() if record is not None else []
            if (
                record is None
                or record.serialize() != expected
                or index >= len(references)
                or references[index].ref != self.handle
            ):
                raise ValidationError(
                    _("The linked reference changed. Open a new crop review.")
                )
        except (ValidationError, IndexError, StopIteration):
            self.cb_invalidated()
            return

        rectangle = references[index].get_rectangle() or (0, 0, 100, 100)
        self.current_reference = selected
        self.saved_rectangle = rectangle
        self.set_rectangle(rectangle)

    def confirm_discard_crop(self) -> bool:
        """Ask before discarding an edited crop while switching references."""
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=_("Discard this unsaved crop?"),
        )
        dialog.format_secondary_text(
            _("Switching references will discard your changes to the current crop.")
        )
        dialog.add_button(_("Keep editing"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Discard and switch"), Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        try:
            return dialog.run() == Gtk.ResponseType.ACCEPT
        finally:
            dialog.destroy()

    def set_rectangle(self, rectangle: tuple[int, int, int, int]) -> None:
        """Update keyboard controls, native selection and a 160-pixel output preview."""
        self.syncing = True
        try:
            for spin, value in zip(self.coordinates, rectangle):
                spin.set_value(value)
            self.rectangle = tuple(spin.get_value_as_int() for spin in self.coordinates)
            left, top, right, bottom = self.rectangle
            valid = 0 <= left < right <= 100 and 0 <= top < bottom <= 100
            self.apply_button.set_sensitive(
                valid and bool(self.references) and not self.invalidated
            )
            self.status.set_text(
                ""
                if valid
                else _("The right and bottom edges must follow the left and top edges.")
            )
            if not valid:
                self.preview.clear()
                self.preview_label.set_text("")
                return
            real = self.selection.proportional_to_real_rect(self.rectangle)
            region = Region(*real)
            self.selection.set_regions([region])
            self.selection.select(region)
            self.selection.refresh()
            width, height = self.pixels.get_width(), self.pixels.get_height()
            x, y = min(width - 1, int(width * left / 100)), min(
                height - 1, int(height * top / 100)
            )
            crop_width = max(1, int(width * right / 100) - x)
            crop_height = max(1, int(height * bottom / 100) - y)
            crop = self.pixels.new_subpixbuf(x, y, crop_width, crop_height)
            scale = min(160 / crop_width, 160 / crop_height)
            self.preview.set_from_pixbuf(
                crop.scale_simple(
                    max(1, round(crop_width * scale)),
                    max(1, round(crop_height * scale)),
                    GdkPixbuf.InterpType.BILINEAR,
                )
            )
            self.preview_label.set_text(
                _("160 px preview · original region: %(width)d × %(height)d px")
                % {"width": crop_width, "height": crop_height}
            )
        finally:
            self.syncing = False

    def cb_coordinates(self, widget: Gtk.SpinButton) -> None:
        """Allow the complete crop workflow without a pointer."""
        if not self.syncing:
            self.set_rectangle(
                tuple(spin.get_value_as_int() for spin in self.coordinates)
            )

    def cb_region(self, widget: SelectionWidget) -> None:
        """Translate a native dragged selection to the stored percentage rectangle."""
        if not self.syncing and self.selection.get_selection() is not None:
            self.set_rectangle(
                tuple(
                    round(value)
                    for value in self.selection.real_to_proportional_rect(
                        self.selection.get_selection()
                    )
                )
            )

    def cb_reset(self, widget: Gtk.Button) -> None:
        """Restore the full image without committing or modifying its bytes."""
        self.set_rectangle((0, 0, 100, 100))

    def apply_crop(self) -> None:
        """Commit one detached owner with only the selected reference crop changed."""
        self.require_current()
        if self.owner.get_active() < 0:
            raise ValidationError(_("Select a linked reference first."))
        left, top, right, bottom = self.rectangle
        if not (0 <= left < right <= 100 and 0 <= top < bottom <= 100):
            raise ValidationError(_("Choose a valid crop rectangle."))
        if MediaRelink.inspect_file(self.path) != self.file_signature:
            raise ValidationError(
                _("The original image changed. Open a new crop review.")
            )
        self.require_current()
        kind, handle, index = self.references[self.owner.get_active()]
        owner = deepcopy(record_object(self.database, kind, handle))
        before = owner.serialize()
        owner.get_media_list()[index].set_rectangle(
            None if self.rectangle == (0, 0, 100, 100) else self.rectangle
        )
        if owner.serialize() != before:
            with DbTxn(_("Crop Media Reference"), self.database) as transaction:
                self.database.method("commit_%s", kind)(owner, transaction)

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Keep failed reviews visible; Cancel never writes the staged crop."""
        if response == Gtk.ResponseType.APPLY:
            try:
                self.apply_crop()
            except (OSError, ValidationError, DbException, DbWriteFailure) as error:
                self.status.set_text(str(error))
                self.apply_button.set_sensitive(False)
                return
        self.destroy()


# -------------------------------------------------------------------------
# MediaLibrary
# -------------------------------------------------------------------------
class MediaLibrary(Gtk.Box):
    """Add a visual browsing surface while retaining the canonical Media list."""

    def __init__(self, view: Any) -> None:
        """Reuse native models, multi-selection, menus, editors and file-drop handling."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.view = view
        self.syncing = False
        self.pending: OrderedDict[MediaHandle, None] = OrderedDict()
        self.cache: OrderedDict[MediaHandle, tuple[GdkPixbuf.Pixbuf | None, str]] = (
            OrderedDict()
        )
        self.load_source = 0
        self.database_connections: list[tuple[Any, Any]] = []
        self.toolbar = workspace_grid(_("Media library"), 4)
        self.toolbar.get_style_context().add_class("gramps-media-actions")
        self.grid_toggle = Gtk.ToggleButton(label=_("Grid"))
        self.grid_toggle.set_tooltip_text(
            _("Switch between the media grid and the complete native list")
        )
        self.grid_toggle.set_active(view._config.get("interface.media-grid"))
        self.grid_toggle.connect("toggled", self.cb_mode)
        self.grid_toggle.set_image(workspace_icon("view-grid-symbolic", 18))
        self.grid_toggle.set_always_show_image(True)
        self.toolbar.add(self.grid_toggle)
        self.preview = Gtk.Button(label=_("Preview original"))
        self.preview.connect("clicked", self.cb_preview)
        self.toolbar.add(self.preview)
        operations = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        operations.set_border_width(10)
        self.relink = Gtk.Button(label=_("Relink file"))
        self.relink.connect("clicked", self.cb_relink)
        operations.pack_start(self.relink, False, False, 0)
        self.link = Gtk.Button(label=_("Link file"))
        self.link.connect("clicked", self.cb_link)
        self.link.get_style_context().add_class("suggested-action")
        self.toolbar.add(self.link)
        self.copy = Gtk.Button(label=_("Copy file"))
        self.copy.connect("clicked", self.cb_copy)
        operations.pack_start(self.copy, False, False, 0)
        self.crop = Gtk.Button(label=_("Portrait crop"))
        self.crop.connect("clicked", self.cb_crop)
        operations.pack_start(self.crop, False, False, 0)
        for label, action in (
            (_("Add media"), "win.Add"),
            (_("Edit details"), "win.Edit"),
            (_("Open file"), "win.OpenMedia"),
        ):
            button = Gtk.Button(label=label)
            button.set_action_name(action)
            operations.pack_start(button, False, False, 0)
        more = Gtk.MenuButton(label=_("File actions"))
        more.set_image(workspace_icon("view-more-horizontal-symbolic", 18))
        more.set_always_show_image(True)
        popover = Gtk.Popover.new(more)
        popover.add(operations)
        for action in operations.get_children():
            action.connect("clicked", self.cb_dismiss_actions, popover)
        operations.show_all()
        more.set_popover(popover)
        self.toolbar.add(more)
        self.toolbar_host = self.toolbar
        self.toolbar_host.show_all()
        self.pack_start(self.toolbar_host, False, False, 0)
        self.guidance = Gtk.Label()
        self.guidance.set_name("gramps-media-selection-guidance")
        self.guidance.set_xalign(0)
        self.guidance.set_line_wrap(True)
        self.guidance.set_margin_start(12)
        self.guidance.set_margin_end(12)
        self.guidance.set_margin_top(4)
        self.guidance.set_margin_bottom(4)
        self.pack_start(self.guidance, False, True, 0)
        self.stack = Gtk.Stack()
        self.stack.set_homogeneous(False)
        view.vbox.remove(view.task_scroll)
        self.stack.add_named(view.task_scroll, "list")
        self.grid = Gtk.IconView()
        self.grid.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        self.grid.set_item_width(196)
        self.grid.set_margin(12)
        self.grid.set_row_spacing(12)
        self.grid.set_column_spacing(12)
        self.grid.set_item_padding(12)
        self.grid.get_style_context().add_class("gramps-media-grid")
        picture = Gtk.CellRendererPixbuf()
        picture.set_fixed_size(160, 120)
        self.grid.pack_start(picture, False)
        self.grid.set_cell_data_func(picture, self.cb_picture)
        text = Gtk.CellRendererText()
        text.set_property("wrap-width", 180)
        text.set_property("wrap-mode", Pango.WrapMode.WORD_CHAR)
        text.set_property("ellipsize", Pango.EllipsizeMode.END)
        text.set_fixed_size(180, 90)
        self.grid.pack_start(text, False)
        self.grid.set_cell_data_func(text, self.cb_text)
        self.grid.connect("selection-changed", self.cb_grid_selection)
        self.grid.connect("item-activated", self.cb_activated)
        self.grid.connect("button-press-event", self.cb_button)
        self.grid.connect("unmap", self.cb_unmap)
        self.grid.set_has_tooltip(True)
        self.grid.connect("query-tooltip", self.cb_tooltip)
        self.grid.drag_source_set(
            Gdk.ModifierType.BUTTON1_MASK,
            [view.drag_info().target()],
            Gdk.DragAction.COPY,
        )
        self.grid.connect("drag-data-get", view.drag_data_get)
        self.grid.drag_dest_set(
            Gtk.DestDefaults.ALL, [view.drag_dest_info().target()], Gdk.DragAction.COPY
        )
        self.grid.connect("drag-data-received", self.cb_drop)
        self.grid_scroll = Gtk.ScrolledWindow()
        overlay = Gtk.Overlay()
        self.grid_scroll.add(self.grid)
        overlay.add(self.grid_scroll)
        self.empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.empty.set_valign(Gtk.Align.CENTER)
        self.empty.set_halign(Gtk.Align.CENTER)
        self.empty.get_style_context().add_class("gramps-library-empty")
        self.empty.add(workspace_icon("image-x-generic-symbolic", 48))
        self.empty.add(text_label(_("No media in this tree"), "gramps-card-title"))
        self.empty.show_all()
        self.empty.set_no_show_all(True)
        overlay.add_overlay(self.empty)
        overlay.set_overlay_pass_through(self.empty, True)
        self.stack.add_named(overlay, "grid")
        self.pack_start(self.stack, True, True, 0)
        self.model_signal = view.list.connect("notify::model", self.cb_model)
        self.selection_signal = view.selection.connect(
            "changed", self.cb_native_selection
        )
        self.appearance_signal = config.connect(
            "interface.modern-workspace", self.cb_appearance
        )
        self.state_signals = [
            view.dbstate.connect("database-changed", self.cb_database),
            view.dbstate.connect("no-database", self.cb_closed),
        ]
        self.connect("destroy", self.cb_destroy)
        self.cb_database(view.dbstate.db)
        self.cb_model(view.list)
        self.stack.show_all()
        self.cb_appearance()

    def cb_dismiss_actions(self, button: Gtk.Button, popover: Gtk.Popover) -> None:
        """Return keyboard focus to the library after dispatching an action."""
        popover.popdown()

    def cb_appearance(self, *args: Any) -> None:
        """Classic mode keeps the original list, columns and menu behaviour."""
        modern = config.get("interface.modern-workspace")
        self.toolbar_host.set_no_show_all(not modern)
        self.toolbar_host.set_visible(modern)
        self.stack.set_visible_child_name(
            "grid" if modern and self.grid_toggle.get_active() else "list"
        )
        self.guidance.set_no_show_all(not modern)
        self.guidance.set_visible(modern)
        self.update_relink()

    def cb_mode(self, button: Gtk.ToggleButton) -> None:
        """Remember the browsing mode without changing any media record."""
        self.view._config.set("interface.media-grid", button.get_active())
        self.cb_appearance()
        self.cb_native_selection(self.view.selection)

    def cb_model(self, tree: Gtk.TreeView, specification: Any = None) -> None:
        """Detach before native model destruction and follow filtering/sorting changes."""
        self.cancel_loading()
        self.cache.clear()
        self.syncing = True
        try:
            self.grid.set_model(tree.get_model())
        finally:
            self.syncing = False
        self.cb_native_selection(self.view.selection)

    def cb_database(self, database: DbReadBase) -> None:
        """Follow native edits and undo, including changes to media backlinks."""
        self.cb_closed()
        self.database_connections = record_signals(database, self.cb_changed)

    def cb_closed(self, *args: Any) -> None:
        """Release old-tree listeners and queued file reads immediately."""
        disconnect_records(self.database_connections)
        self.cancel_loading()
        self.cache.clear()
        self.relink.set_sensitive(False)
        self.preview.set_sensitive(False)
        self.update_relink()

    def cb_changed(self, *args: Any) -> None:
        """Invalidate the bounded tile cache after edit, delete, undo or redo."""
        self.cancel_loading()
        self.cache.clear()
        self.grid.queue_draw()
        self.update_relink()

    def cb_unmap(self, widget: Gtk.Widget) -> None:
        """Do not read files queued for a grid that is no longer visible."""
        self.cancel_loading()

    def cb_grid_selection(self, grid: Gtk.IconView) -> None:
        """Use the native selection as the single source for edit, tags and drag actions."""
        if self.syncing or self.grid.get_model() is None:
            return
        self.syncing = True
        model = self.view.model
        previous = getattr(model, "dont_change_active", False)
        model.dont_change_active = True
        try:
            self.view.selection.unselect_all()
            for path in sorted(
                grid.get_selected_items(), key=lambda item: item.get_indices()
            ):
                self.view.selection.select_path(path)
        finally:
            model.dont_change_active = previous
            self.syncing = False
        self.view.row_changed(self.view.selection)
        self.preview.set_sensitive(bool(grid.get_selected_items()))
        self.update_relink()
        self.update_drag_targets()

    def cb_native_selection(self, selection: Gtk.TreeSelection) -> None:
        """Reflect history, undo and list selection without creating a second history."""
        if self.syncing:
            return
        self.syncing = True
        try:
            self.grid.unselect_all()
            model, paths = selection.get_selected_rows()
            if model is self.grid.get_model():
                for path in paths:
                    self.grid.select_path(path)
                if paths:
                    self.grid.scroll_to_path(paths[0], False, 0.0, 0.0)
        finally:
            self.syncing = False
        self.preview.set_sensitive(bool(self.view.selected_handles()))
        self.update_relink()
        self.update_drag_targets()

    def update_drag_targets(self) -> None:
        """Advertise the same single-object or typed-list target as the native list."""
        target = (
            self.view.drag_list_info()
            if len(self.view.selected_handles()) > 1
            else self.view.drag_info()
        )
        self.grid.drag_source_set(
            Gdk.ModifierType.BUTTON1_MASK, [target.target()], Gdk.DragAction.COPY
        )

    def tile(
        self, model: Any, node: Gtk.TreeIter
    ) -> tuple[GdkPixbuf.Pixbuf | None, str]:
        """Queue only visible tiles; keep decoded thumbnails bounded in memory."""
        handle = model.get_handle_from_iter(node)
        if handle in self.cache:
            self.cache.move_to_end(handle)
            return self.cache[handle]
        path = model.get_path(node)
        visible = self.grid.get_visible_range()
        if visible and visible[0].compare(path) <= 0 and visible[1].compare(path) >= 0:
            self.pending[handle] = None
            if not self.load_source:
                self.load_source = GLib.idle_add(self.cb_load)
        return None, str(model.get_value(node, 0) or model.get_value(node, 1))

    def cb_load(self) -> bool:
        """Decode one visible thumbnail per main-loop turn without fetching remote files."""
        if not self.pending or not self.view.dbstate.is_open():
            self.load_source = 0
            self.pending.clear()
            return False
        handle, _value = self.pending.popitem(last=False)
        media = None
        title = str(handle)
        gramps_id = str(handle)
        mime_type = _("Unknown type")
        try:
            media = record_object(self.view.dbstate.db, "Media", handle)
            if media:
                path_value = media.get_path()
                title = (
                    media.get_description() or Path(path_value).name or media.gramps_id
                )
                gramps_id = media.gramps_id
                mime_type = media.get_mime_type() or _("Unknown type")
                path = media_path_full(self.view.dbstate.db, path_value)
                available = Path(path).is_file()
                linked = self.external_url(path_value) is not None
                status = (
                    _("Available")
                    if available
                    else (_("External link") if linked else _("File missing"))
                )
                pixels = None
                if available:
                    try:
                        pixels = get_thumbnail_image(path, mime_type, size=SIZE_LARGE)
                        if pixels is None:
                            raise ValueError("thumbnail decoder returned no image")
                        scale = min(
                            160 / pixels.get_width(), 120 / pixels.get_height(), 1.0
                        )
                        if scale < 1:
                            pixels = pixels.scale_simple(
                                max(1, round(pixels.get_width() * scale)),
                                max(1, round(pixels.get_height() * scale)),
                                GdkPixbuf.InterpType.BILINEAR,
                            )
                    except Exception:
                        LOG.exception("Unable to load thumbnail for media %s", handle)
                        pixels = None
                        status = _("Preview unavailable")
                try:
                    owners = sum(
                        1
                        for _owner in self.view.dbstate.db.find_backlink_handles(handle)
                    )
                    links = (
                        ngettext("%d linked record", "%d linked records", owners)
                        % owners
                    )
                except Exception:
                    LOG.exception("Unable to count records linked to media %s", handle)
                    links = _("Linked-record count unavailable")
                label = "%s\n%s · %s\n%s · %s" % (
                    title,
                    gramps_id,
                    mime_type,
                    status,
                    links,
                )
                self.cache[handle] = pixels, label
                while len(self.cache) > 128:
                    self.cache.popitem(last=False)
        except Exception:
            LOG.exception("Unable to load media tile %s", handle)
            title = (media.get_description() if media else None) or title
            gramps_id = media.gramps_id if media else gramps_id
            mime_type = (media.get_mime_type() if media else None) or mime_type
            label = "%s\n%s · %s\n%s · %s" % (
                title,
                gramps_id,
                mime_type,
                _("Preview unavailable"),
                _("Linked-record count unavailable"),
            )
            self.cache[handle] = None, label
            while len(self.cache) > 128:
                self.cache.popitem(last=False)
        self.grid.queue_draw()
        if self.pending:
            return True
        self.load_source = 0
        return False

    def cb_picture(
        self,
        layout: Gtk.CellLayout,
        renderer: Gtk.CellRendererPixbuf,
        model: Any,
        node: Gtk.TreeIter,
        data: Any = None,
    ) -> None:
        """Draw a local thumbnail or a neutral document icon."""
        pixels, _label = self.tile(model, node)
        renderer.set_property("icon-name", None if pixels else "image-x-generic")
        renderer.set_property("pixbuf", pixels)

    def cb_text(
        self,
        layout: Gtk.CellLayout,
        renderer: Gtk.CellRendererText,
        model: Any,
        node: Gtk.TreeIter,
        data: Any = None,
    ) -> None:
        """Display literal metadata, file availability and shared-record counts."""
        _pixels, label = self.tile(model, node)
        renderer.set_property("text", label)

    def cb_activated(self, grid: Gtk.IconView, path: Gtk.TreePath) -> None:
        """Retain native double-click/Enter editing for selected media."""
        if self.view.dbstate.is_open():
            self.view.edit(grid)

    def cb_tooltip(
        self, grid: Gtk.IconView, x: int, y: int, keyboard: bool, tooltip: Gtk.Tooltip
    ) -> bool:
        """Expose complete literal metadata even when a tile title is ellipsised."""
        if keyboard:
            has_cursor, path, _cell = grid.get_cursor()
            if not has_cursor:
                path = None
        else:
            path = grid.get_path_at_pos(*grid.convert_widget_to_bin_window_coords(x, y))
        if path is None or grid.get_model() is None:
            return False
        model = grid.get_model()
        try:
            iterator = model.get_iter(path)
        except (IndexError, TypeError, ValueError):
            return False
        handle = model.get_handle_from_iter(iterator)
        media = record_object(self.view.dbstate.db, "Media", handle)
        if media is None:
            return False
        label = (
            self.cache[handle][1] if handle in self.cache else media.get_description()
        )
        tooltip.set_text("%s\n%s" % (label, media.get_path()))
        grid.set_tooltip_item(tooltip, path)
        return True

    def cb_button(self, grid: Gtk.IconView, event: Gdk.EventButton) -> bool:
        """Retain the complete native context menu including add-on quick reports."""
        if is_right_click(event):
            path = grid.get_path_at_pos(int(event.x), int(event.y))
            if path is not None and not grid.path_is_selected(path):
                grid.unselect_all()
                grid.select_path(path)
            return self.view._button_press(grid, event)
        return False

    def cb_drop(
        self,
        widget: Gtk.Widget,
        context: Any,
        x: int,
        y: int,
        data: Any,
        info: int,
        time: int,
    ) -> None:
        """Use the native file-link workflow only for a writable open tree."""
        if self.view.dbstate.is_open() and not self.view.dbstate.db.readonly:
            self.view.drag_data_received(widget, context, x, y, data, info, time)

    def cb_preview(self, button: Gtk.Button) -> None:
        """Open selected originals in tree-local tasks without touching media files."""
        if not self.view.dbstate.is_open():
            return
        dbstate = self.view.dbstate
        database = dbstate.db
        base_path = media_path(database)
        for handle in self.view.selected_handles():
            media = record_object(database, "Media", handle)
            if media is None:
                continue
            stored_path = media.get_path()
            resolved_path = media_path_full(database, stored_path)
            external = self.external_url(stored_path)
            file_path = Path(resolved_path)
            try:
                file_signature = (
                    MediaRelink.file_state(file_path) if file_path.is_file() else None
                )
            except (OSError, ValidationError):
                file_signature = None
            local_available = file_signature is not None
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            panel.set_border_width(16)
            panel.get_style_context().add_class("gramps-person-workspace")
            title = media.get_description() or media.gramps_id
            panel.pack_start(text_label(title, "gramps-person-name"), False, False, 0)
            panel.pack_start(text_label(stored_path), False, False, 0)
            preview = OriginalImagePreview(resolved_path, media.get_mime_type())
            if external:
                preview.status.set_text(
                    _("External websites are not loaded in this preview.")
                )
                status_text = _(
                    "HTTP(S) website. It opens only when you choose Open external website."
                )
                action_label = _("Open external website")
            elif local_available:
                status_text = _(
                    "Available local file. Open it using its default desktop application."
                )
                action_label = _("Open original file")
            elif self.is_external_link(stored_path):
                preview.status.set_text(
                    _("This link is unsupported. Only valid HTTP(S) websites can open.")
                )
                status_text = _(
                    "Unsupported link. Only valid HTTP(S) websites and available local files can open."
                )
                action_label = _("Open original file")
            else:
                preview.status.set_text(
                    _("Original file unavailable at its linked location.")
                )
                status_text = _("Original file unavailable at its linked location.")
                action_label = _("Open original file")
            status = text_label(status_text)
            status.set_name("gramps-media-preview-availability")
            panel.pack_start(status, False, False, 0)
            open_button = Gtk.Button(label=action_label)
            open_button.set_name("gramps-media-preview-open")
            open_button.get_accessible().set_name(action_label)
            open_button.set_sensitive(bool(external or local_available))
            open_button.connect(
                "clicked",
                self.cb_open_preview,
                dbstate,
                database,
                handle,
                deepcopy(media.serialize()),
                base_path,
                stored_path,
                resolved_path,
                file_signature,
                external,
                status,
            )
            panel.pack_start(open_button, False, False, 0)
            panel.pack_start(
                preview,
                True,
                True,
                0,
            )
            self.view.uistate.viewmanager.workspace_tasks.open_panel(title, panel)

    @staticmethod
    def external_url(path: str) -> str | None:
        """Allow only explicit, well-formed HTTP(S) links in the preview."""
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
        """Identify unsupported URI schemes without mistaking Windows drives."""
        try:
            url = urlsplit(path)
        except ValueError:
            return path.lower().startswith(("http:", "https:")) or "://" in path
        return bool(url.scheme and not ntpath.splitdrive(path)[0])

    def cb_open_preview(
        self,
        button: Gtk.Button,
        dbstate: Any,
        database: DbReadBase,
        handle: MediaHandle,
        media_snapshot: Any,
        base_path: str,
        stored_path: str,
        resolved_path: str,
        file_signature: tuple[int, int, int, int] | None,
        external: str | None,
        status: Gtk.Label,
    ) -> None:
        """Open only the unchanged target captured by this preview panel."""
        if dbstate.db is not database or not dbstate.is_open():
            button.set_sensitive(False)
            status.set_text(
                _("The tree changed. Close this preview and open it again.")
            )
            return
        media = record_object(database, "Media", handle)
        if (
            media is None
            or media.serialize() != media_snapshot
            or media_path(database) != base_path
            or media.get_path() != stored_path
            or media_path_full(database, media.get_path()) != resolved_path
        ):
            button.set_sensitive(False)
            status.set_text(
                _("This media record changed. Close and reopen the preview.")
            )
            return
        if external is not None:
            if self.external_url(media.get_path()) != external:
                button.set_sensitive(False)
                status.set_text(
                    _("This website changed. Close and reopen the preview.")
                )
                return
            display_url(external)
            return
        if file_signature is None:
            button.set_sensitive(False)
            status.set_text(_("Original file unavailable at its linked location."))
            return
        try:
            current_signature = MediaRelink.file_state(Path(resolved_path))
        except ValidationError:
            button.set_sensitive(False)
            status.set_text(
                _("The original file is unavailable. Close and reopen the preview.")
            )
            return
        if current_signature != file_signature:
            button.set_sensitive(False)
            status.set_text(
                _("The original file changed. Close and reopen the preview.")
            )
            return
        open_file_with_default_application(resolved_path, self.view.uistate)

    def update_relink(self) -> None:
        """Enable record operations only for one selection in a writable tree."""
        is_open = self.view.dbstate.is_open()
        writable = is_open and not self.view.dbstate.db.readonly
        self.empty.set_visible(
            is_open and not self.view.dbstate.db.get_number_of_media()
        )
        selected = self.view.selected_handles()
        self.link.set_sensitive(writable)
        self.relink.set_sensitive(writable and len(selected) == 1)
        self.copy.set_sensitive(self.relink.get_sensitive())
        self.crop.set_sensitive(self.relink.get_sensitive())
        if not is_open:
            message = _("Open a family tree to use media actions.")
        elif not writable:
            message = _(
                "This tree is read-only. Browsing, previews and native details remain available; media changes are disabled."
            )
        elif len(selected) > 1:
            message = _(
                "%(count)s media records selected. Relink, Copy and Portrait crop require one selected record."
            ) % {"count": len(selected)}
        elif not selected:
            message = _(
                "Select a media record to preview, relink, copy or crop. Link file adds a media record."
            )
        else:
            message = _(
                "Relink and Copy update the shared media record. Portrait crop changes one linked reference."
            )
        self.guidance.set_text(
            message
            + "\n"
            + _(
                "Portrait crop requires an available local image and a linked reference."
            )
        )

    def cb_link(self, button: Gtk.Button) -> None:
        """Link an existing local file without copying or selecting another record."""
        self.update_relink()
        if self.link.get_sensitive():
            MediaRelink(self.view.dbstate, None, self.get_toplevel(), operation="link")

    def cb_copy(self, button: Gtk.Button) -> None:
        """Review a new verified copy and its shared-record path change."""
        self.update_relink()
        if self.copy.get_sensitive():
            try:
                MediaRelink(
                    self.view.dbstate,
                    self.view.selected_handles()[0],
                    self.get_toplevel(),
                    operation="copy",
                )
            except (OSError, ValidationError) as error:
                ErrorDialog(
                    _("Cannot copy media"), str(error), parent=self.get_toplevel()
                )

    def cb_crop(self, button: Gtk.Button) -> None:
        """Choose a specific owner's reference before changing a crop."""
        self.update_relink()
        if self.crop.get_sensitive():
            try:
                MediaCrop(
                    self.view.dbstate,
                    self.view.selected_handles()[0],
                    self.get_toplevel(),
                )
            except ValidationError as error:
                ErrorDialog(
                    _("Cannot crop media"), str(error), parent=self.get_toplevel()
                )

    def cb_relink(self, button: Gtk.Button) -> None:
        """Open an explicit shared-media review from either native representation."""
        self.update_relink()
        if self.relink.get_sensitive():
            try:
                MediaRelink(
                    self.view.dbstate,
                    self.view.selected_handles()[0],
                    self.get_toplevel(),
                )
            except ValidationError as error:
                ErrorDialog(
                    _("Cannot relink media"), str(error), parent=self.get_toplevel()
                )

    def capture_task_state(self) -> dict[str, Any]:
        """Retain browsing mode and grid position independently for each media task."""
        return {
            "grid": self.grid_toggle.get_active(),
            "scroll": scroll_position(self.grid_scroll),
        }

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Restore the saved representation and its native multi-selection."""
        self.grid_toggle.set_active(state["grid"])

    def restore_task_position(self, state: dict[str, Any]) -> None:
        """Apply the saved grid viewport after layout and native selection settle."""
        self.cb_native_selection(self.view.selection)
        restore_scroll_position(self.grid_scroll, state["scroll"])

    def cancel_loading(self) -> None:
        """Cancel queued file reads before model or database replacement."""
        if self.load_source:
            GLib.source_remove(self.load_source)
            self.load_source = 0
        self.pending.clear()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release thumbnail work and callbacks without deleting the native list."""
        self.cb_closed()
        for signal in self.state_signals:
            self.view.dbstate.disconnect(signal)
        self.view.list.disconnect(self.model_signal)
        self.view.selection.disconnect(self.selection_signal)
        config.disconnect(self.appearance_signal)
