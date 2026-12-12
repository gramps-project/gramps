# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011 Nick Hall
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

"""Retain each original Gallery's exact owner attachment and native thumbnail."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
import logging
import os
import stat
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.lib import MediaRef
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.thumbnails import get_thumbnail_image
from gramps.gui.listmodel import ListModel, NOSORT
from gramps.gui.mediaattachments import (
    MediaAttachmentTarget,
    add_media_attachment,
    edit_media_attachment,
)
from gramps.gui.utils import is_right_click, open_file_with_default_application
from gramps.gui.widgets import Photo
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.plugins.gramplet.referencegramplet import ReferenceGramplet

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# Gallery
# -------------------------------------------------------------------------
class Gallery(ReferenceGramplet):
    """Keep thumbnails, repeated crops and exact owner-reference authoring together."""

    record_kind = "Media"
    edit_label = _("Edit Media")
    observed_kinds = (
        "person",
        "family",
        "event",
        "place",
        "source",
        "citation",
        "media",
    )

    def init(self) -> None:
        """Retain the original thumbnail strip and add an optional keyboard table."""
        self.image_list: list[Gtk.Widget] = []
        self.top = Gtk.Box(spacing=3)
        self._orientation = Gtk.Orientation.HORIZONTAL
        super().init()
        self.gui.WIDGET.pack_start(self.top, True, True, 0)
        self.gui.WIDGET.reorder_child(self.top, 2)
        self.table_toggle = Gtk.CheckButton(label=_("Show attachment table"))
        self.table_toggle.connect("toggled", self.cb_table_toggle)
        self.gui.WIDGET.pack_start(self.table_toggle, False, False, 0)
        self.gui.WIDGET.reorder_child(self.table_toggle, 3)
        self.tree.set_no_show_all(True)
        self.tree.hide()
        self.table_toggle.show()
        self.top.show()

    def build_gui(self) -> PersistentTreeView:
        """Expose exact positions without replacing the original thumbnail gallery."""
        top = PersistentTreeView(self.uistate, __name__)
        titles = [
            (_("Position"), 4, 70),
            (_("Media description"), 1, 200),
            (_("Media ID"), 2, 100),
            (_("File/record availability"), 3, 180),
            ("", NOSORT, 1),
        ]
        self.model = ListModel(top, titles, right_click=self.cb_right_click)
        return top

    def cb_table_toggle(self, button: Gtk.CheckButton) -> None:
        """Keep the optional searchable keyboard table beside native thumbnails."""
        self.tree.set_visible(button.get_active())

    def set_orientation(self, orientation: Gtk.Orientation) -> None:
        """Keep original horizontal/vertical placement during staged replacement."""
        self._orientation = orientation
        self.top.set_orientation(orientation)
        if self._run is not None and "image_box" in self._run:
            self._run["image_box"].set_orientation(orientation)

    def clear_images(self) -> None:
        """Destroy only this Gallery's private thumbnail widgets."""
        for image in self.image_list:
            image.destroy()
        self.image_list = []

    def retire_content(self) -> None:
        """Clear private captured paths and images with the originating tree."""
        if hasattr(self, "top"):
            self.clear_images()

    def selection_signature(self, entry: dict[str, Any]) -> Any:
        """Keep the exact copied MediaRef without treating its Media handle as identity."""
        target = entry["target"]
        return target.references[target.index]

    @staticmethod
    def file_identity(path: str) -> tuple[int, int, int, int] | None:
        """Capture a regular local file identity without reading or changing its contents."""
        if not path:
            return None
        try:
            saved = os.stat(path)
        except OSError:
            return None
        if not stat.S_ISREG(saved.st_mode):
            return None
        return saved.st_dev, saved.st_ino, saved.st_size, saved.st_mtime_ns

    def read_rows(self, run: dict[str, Any], root: Any) -> Iterator[None]:
        """Stage all recorded MediaRefs and thumbnail widgets in native bounded slices."""
        run["image_box"] = Gtk.Box(orientation=self._orientation, spacing=3)
        run["images"] = []
        completed = False
        try:
            if root is None:
                completed = True
                return
            owner = self.capture_owner(run, self.root_kind, root, None)
            snapshots = []
            for reference in root.get_media_list():
                snapshots.append(deepcopy(reference.serialize()))
                yield None
            references = tuple(snapshots)
            for index, reference in enumerate(root.get_media_list()):
                media = self.record(self.db, "Media", reference.ref)
                stored_path = media.get_path() if media is not None else ""
                full_path = (
                    media_path_full(run["db"], stored_path) if stored_path else ""
                )
                file_identity = self.file_identity(full_path)
                target = MediaAttachmentTarget(
                    self.root_kind, root.handle, index, references
                )
                entry = {
                    "key": (self.root_kind, root.handle, index),
                    "target": target,
                    "owner": owner,
                    "handle": reference.ref,
                    "record_signature": deepcopy(media.serialize()) if media else None,
                    "stored_path": stored_path,
                    "full_path": full_path,
                    "file_identity": file_identity,
                    "snapshot": run,
                    "preview_error": False,
                }
                if media is None:
                    description = _("Unavailable Media (%s)") % (
                        reference.ref or _("empty reference")
                    )
                    availability = _("Media record unavailable")
                else:
                    description = media.get_description()
                    availability = (
                        _("Local file available")
                        if file_identity is not None
                        else _("Local file unavailable")
                    )
                photo = GalleryPhoto(self, entry, self.uistate.screen_height() < 1000)
                if media is not None:
                    mime_type = media.get_mime_type()
                    try:
                        if mime_type and mime_type.startswith("image"):
                            photo.set_image(
                                full_path, mime_type, reference.get_rectangle()
                            )
                        else:
                            photo.set_pixbuf(
                                full_path,
                                get_thumbnail_image(
                                    full_path, mime_type, reference.get_rectangle()
                                ),
                            )
                    except Exception:
                        LOG.warning("Could not prepare a native Gallery thumbnail")
                        entry["preview_error"] = True
                        photo.photo.set_from_icon_name(
                            "image-missing", Gtk.IconSize.DIALOG
                        )
                        availability += " · " + _("Thumbnail unavailable")
                    photo.set_uistate(self.uistate, reference.ref)
                else:
                    photo.photo.set_from_icon_name("image-missing", Gtk.IconSize.DIALOG)
                photo.set_can_focus(True)
                photo.get_accessible().set_name(
                    _("Attachment %(position)d: %(description)s")
                    % {"position": index + 1, "description": description}
                )
                photo.set_tooltip_text(
                    _(
                        "Attachment %(position)d · %(description)s\n%(availability)s\nDouble-click or Return to explicitly open the unchanged local file. Right-click or Shift-F10 for exact attachment actions."
                    )
                    % {
                        "position": index + 1,
                        "description": description,
                        "availability": availability,
                    }
                )
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                caption = Gtk.Label(
                    label=_("%(position)d. %(description)s\n%(availability)s")
                    % {
                        "position": index + 1,
                        "description": description,
                        "availability": availability,
                    }
                )
                caption.set_line_wrap(True)
                caption.set_max_width_chars(24)
                caption.set_selectable(True)
                card.pack_start(photo, False, False, 0)
                card.pack_start(caption, False, False, 0)
                run["image_box"].pack_start(card, False, False, 0)
                run["images"].append(card)
                entry["detail"] = self.attachment_detail(
                    run, entry, reference, media, availability
                )
                values = [
                    str(index + 1),
                    description,
                    media.get_gramps_id() if media else "",
                    availability,
                    "%012d" % index,
                ]
                self.append_row(run, values, entry)
                yield None
            completed = True
        finally:
            if not completed or not self.current(run) or run["cancelled"]:
                run["image_box"].destroy()
                run["images"].clear()

    def attachment_detail(
        self,
        run: dict[str, Any],
        entry: dict[str, Any],
        reference: MediaRef,
        media: Any,
        availability: str,
    ) -> str:
        """Retain reference-owned crop, privacy, evidence and exact local file paths."""
        lines = [
            _("Owner: %s") % run["root_label"],
            _("Owner handle: %s") % entry["owner"]["handle"],
            _("Recorded attachment position: %d") % (entry["target"].index + 1),
            _("Media handle: %s") % (reference.ref or _("Not recorded")),
            _("Media: %s")
            % (
                self.identity(self.db, "Media", media)
                if media is not None
                else _("Unavailable Media")
            ),
            _("Stored path: %r") % entry["stored_path"],
            _("Resolved local path: %r") % entry["full_path"],
            _("Availability: %s") % availability,
            _("Reference crop rectangle: %r") % (reference.get_rectangle(),),
            _("Reference privacy: %s")
            % (_("Private") if reference.get_privacy() else _("Public")),
            _("Reference citation handles: %s") % repr(reference.get_citation_list()),
            _("Reference note handles: %s") % repr(reference.get_note_list()),
        ]
        for index, attribute in enumerate(reference.get_attribute_list()):
            lines.append(
                _("Reference attribute %(position)d: %(type)s = %(value)r; %(privacy)s")
                % {
                    "position": index + 1,
                    "type": str(attribute.get_type()),
                    "value": attribute.get_value(),
                    "privacy": _("Private") if attribute.get_privacy() else _("Public"),
                }
            )
        lines.append(
            _(
                "Repeated attachments and crops remain independent. Attachment changes are saved in the native owner editor; editing Media is separate. Original files are not modified by these controls."
            )
        )
        return "\n".join(lines)

    def publish_content(self, run: dict[str, Any]) -> None:
        """Replace the thumbnail strip only with a complete same-revision reading."""
        old = self.top
        replacement = run["image_box"]
        replacement.set_orientation(self._orientation)
        self.gui.WIDGET.remove(old)
        self.gui.WIDGET.pack_start(replacement, True, True, 0)
        self.gui.WIDGET.reorder_child(replacement, 2)
        self.top = replacement
        self.image_list = run["images"]
        replacement.show_all()
        old.destroy()

    def get_has_data(self, obj: Any) -> bool:
        """Retain unavailable attachments rather than hiding their owner maintenance."""
        return bool(obj is not None and obj.get_media_list())

    def menu_actions(self, entry: dict[str, Any]) -> list[tuple[str, str, bool]]:
        """Separate Media editing from exact crop/privacy/evidence and owner-list order."""
        target = entry["target"]
        return [
            (_("Edit attachment"), "edit", entry["record_signature"] is not None),
            (_("Remove attachment from owner"), "remove", True),
            (_("Move attachment earlier"), "up", target.index > 0),
            (
                _("Move attachment later"),
                "down",
                target.index + 1 < len(target.references),
            ),
        ]

    def add_menu_actions(
        self, menu: Gtk.Menu, snapshot: dict[str, Any], entry: dict[str, Any] | None
    ) -> None:
        """Keep create/reuse available for the exact owner even when its Gallery is empty."""
        manager = self.uistate.viewmanager
        writable = bool(
            self.current(snapshot)
            and manager is not None
            and not self.dbstate.db.readonly
            and manager.hpane.get_sensitive()
        )
        for owner in snapshot["owners"]:
            for operation, label in (
                ("create", _("Create Media attachment")),
                ("reuse", _("Reuse Media attachment")),
            ):
                self.menu_item(
                    menu,
                    _("%(action)s for %(owner)s")
                    % {"action": label, "owner": owner["label"]},
                    snapshot,
                    None,
                    operation,
                    writable,
                    owner,
                )

    def build_menu(self) -> Gtk.Menu:
        """Preserve explicit local viewing and Make Active Media for read-only trees."""
        menu = super().build_menu()
        entry = self.selected()
        if entry is not None:
            snapshot = entry["snapshot"]
            current = self.current(snapshot) and entry["record_signature"] is not None
            menu.append(Gtk.SeparatorMenuItem())
            self.menu_item(
                menu,
                _("Open local file in default application"),
                snapshot,
                entry,
                "open",
                current and entry["file_identity"] is not None,
            )
            self.menu_item(
                menu, _("Make Active Media"), snapshot, entry, "active", current
            )
            menu.show_all()
        return menu

    def run_action(
        self,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        owner_target: dict[str, Any] | None = None,
    ) -> None:
        """Allow captured read-only gestures without bypassing native write safeguards."""
        if operation not in ("open", "active"):
            super().run_action(snapshot, entry, operation, owner_target)
            return
        if entry is None:
            return
        try:
            if self.fresh_owner(snapshot, entry["owner"]) is None:
                return
            media = self.record(snapshot["db"], "Media", entry["handle"])
            if media is None or media.serialize() != entry["record_signature"]:
                self.status.set_text(
                    _(
                        "The captured Media changed or is unavailable. Refresh the Gallery."
                    )
                )
                return
            if operation == "active":
                self.uistate.set_active(entry["handle"], "Media")
                return
            path = (
                media_path_full(snapshot["db"], media.get_path())
                if media.get_path()
                else ""
            )
            if (
                not entry["file_identity"]
                or path != entry["full_path"]
                or self.file_identity(path) != entry["file_identity"]
            ):
                self.status.set_text(
                    _(
                        "The captured local file changed or is unavailable. Refresh the Gallery before opening it."
                    )
                )
                return
            open_file_with_default_application(path, self.uistate)
        except Exception:
            LOG.warning("Could not perform captured Gallery read action")
            self.status.set_text(
                _(
                    "The captured Gallery action could not finish. No attachment change was requested. Inspect any external application before retrying."
                )
            )

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Use the original owner Gallery tab and exact native MediaRef payload."""
        if operation in ("create", "reuse"):
            return add_media_attachment(
                manager,
                snapshot["db"],
                target["kind"],
                target["handle"],
                operation == "reuse",
            )
        if entry is not None and operation in ("edit", "remove", "up", "down"):
            return edit_media_attachment(
                manager, snapshot["db"], entry["target"], operation
            )
        return super().dispatch(manager, snapshot, entry, operation, target)

    def select_attachment(self, entry: dict[str, Any]) -> bool:
        """Select the exact captured Photo occurrence independently of table sorting."""
        if self._snapshot is not entry["snapshot"]:
            self.status.set_text(
                _("This thumbnail belongs to an older reading. Refresh the Gallery.")
            )
            return False
        node = self._snapshot["rows"].get(entry["key"])
        if node is None:
            return False
        self.tree.get_selection().select_iter(node)
        return True


# -------------------------------------------------------------------------
# GalleryPhoto
# -------------------------------------------------------------------------
class GalleryPhoto(Photo):
    """Guard native Photo gestures with the original Gallery's exact attachment."""

    def __init__(self, gallery: Gallery, entry: dict[str, Any], small: bool) -> None:
        """Keep native thumbnail sizing while capturing its owner-reference context."""
        self.gallery = gallery
        self.entry = entry
        super().__init__(small)
        self.connect("key-press-event", self.cb_key)

    def handle_button_press(self, widget: Gtk.Widget, event: Any) -> bool:
        """Retain explicit file opening and media navigation without cached-path dispatch."""
        if not self.gallery.select_attachment(self.entry):
            return True
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            self.gallery.run_action(self.entry["snapshot"], self.entry, "open")
            return True
        if is_right_click(event):
            self.gallery.build_menu().popup_at_pointer(event)
            return True
        if event.button == 1:
            self.grab_focus()
        return False

    def cb_key(self, widget: Gtk.Widget, event: Any) -> bool:
        """Provide exact Photo selection, file opening and menus to keyboard users."""
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.gallery.select_attachment(self.entry):
                self.gallery.run_action(self.entry["snapshot"], self.entry, "open")
            return True
        if event.keyval == Gdk.KEY_Menu or (
            event.keyval == Gdk.KEY_F10 and event.state & Gdk.ModifierType.SHIFT_MASK
        ):
            if self.gallery.select_attachment(self.entry):
                self.gallery.build_menu().popup_at_widget(
                    self, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, event
                )
            return True
        if event.keyval == Gdk.KEY_space:
            self.gallery.select_attachment(self.entry)
            return True
        return False


# -------------------------------------------------------------------------
# PersonGallery
# -------------------------------------------------------------------------
class PersonGallery(Gallery):
    """Retain the original Person Gallery registration."""


# -------------------------------------------------------------------------
# FamilyGallery
# -------------------------------------------------------------------------
class FamilyGallery(Gallery):
    """Retain the original Family Gallery registration."""

    root_kind = "Family"


# -------------------------------------------------------------------------
# EventGallery
# -------------------------------------------------------------------------
class EventGallery(Gallery):
    """Retain the original Event Gallery registration."""

    root_kind = "Event"


# -------------------------------------------------------------------------
# PlaceGallery
# -------------------------------------------------------------------------
class PlaceGallery(Gallery):
    """Retain the original Place Gallery registration."""

    root_kind = "Place"


# -------------------------------------------------------------------------
# SourceGallery
# -------------------------------------------------------------------------
class SourceGallery(Gallery):
    """Observe the actual Source owner rather than an unrelated Event update."""

    root_kind = "Source"


# -------------------------------------------------------------------------
# CitationGallery
# -------------------------------------------------------------------------
class CitationGallery(Gallery):
    """Observe the actual Citation owner rather than an unrelated Event update."""

    root_kind = "Citation"
