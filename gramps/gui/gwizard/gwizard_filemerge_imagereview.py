#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
The review window of the GWizard Multi-Archive Citation Scan: each image
fetched for a citation, side by side with what the citation has now, to
attach, reject or skip. Nothing is attached without a click here.

The engine is gramps/gen/gwizard/gwizard_filemerge_imagefetch.py.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
import os
import threading
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GdkPixbuf
from gi.repository import GLib
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.gwizard.gwizard_filemerge_citationscan import CitationItem
from gramps.gen.gwizard.gwizard_filemerge_citeids import gap_text, type_text
from gramps.gen.gwizard.gwizard_filemerge_imagefetch import (
    KIND_LINK,
    STAGED_ACCEPTED,
    STAGED_REJECTED,
    Duplicate,
    MediaHashIndex,
    StagedImage,
    StagingIndex,
    attach_image,
    link_record,
    use_existing_image,
)
from gramps.gen.types import CitationHandle, MediaHandle
from gramps.gui.gwizard.gwizard_filemerge_widgets import SelectableLabel

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)

PREVIEW_SIZE = 520
NEW_IMAGE = "new"

RESPONSE_ATTACH = 1
RESPONSE_EXISTING = 2
RESPONSE_REJECT = 3
RESPONSE_SKIP = 4
RESPONSE_OPEN = 5


# ------------------------------------------------------------
#
# ImageReviewDialog
#
# ------------------------------------------------------------
class ImageReviewDialog(Gtk.Dialog):
    """
    Show the staged images one at a time, best first. ``changed`` holds the
    citations given an image or link, to be redrawn afterwards.
    """

    def __init__(
        self,
        db: Any,
        staging: StagingIndex,
        items: dict[CitationHandle, CitationItem],
        parent: Any = None,
        hashes: MediaHashIndex | None = None,
    ) -> None:
        """Build the window (run_review shows it)."""
        super().__init__(
            title=_("Review fetched images"),
            transient_for=parent,
            modal=True,
            destroy_with_parent=True,
        )
        self.db = db
        self.staging = staging
        self.items = items
        self.hashes = hashes
        self.changed: set[CitationHandle] = set()
        self.current: StagedImage | None = None
        self.duplicate: Duplicate | None = None
        self.set_default_size(1000, 640)

        content = self.get_content_area()
        content.set_spacing(8)
        content.set_border_width(12)
        self.heading = Gtk.Label(xalign=0.0)
        content.pack_start(self.heading, False, False, 0)

        panes = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        content.pack_start(panes, True, True, 0)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_size_request(PREVIEW_SIZE, PREVIEW_SIZE)
        self.preview = Gtk.Image()
        scrolled.add(self.preview)
        panes.pack_start(scrolled, True, True, 0)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panes.pack_start(side, False, False, 0)
        self.grid = Gtk.Grid(row_spacing=4, column_spacing=12)
        side.pack_start(self.grid, False, False, 0)
        self.duplicate_label = SelectableLabel()
        side.pack_start(self.duplicate_label, False, False, 0)
        target_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        target_box.pack_start(Gtk.Label(label=_("Put it in:")), False, False, 0)
        self.target_combo = Gtk.ComboBoxText()
        self.target_combo.set_tooltip_text(
            _(
                "Fill in an image of the citation whose file is missing (it keeps "
                "its description and everything that refers to it), or add a "
                "new image to the citation."
            )
        )
        target_box.pack_start(self.target_combo, True, True, 0)
        side.pack_start(target_box, False, False, 0)

        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.btn_open = self.add_button(_("_Open"), RESPONSE_OPEN)
        self.btn_open.set_tooltip_text(
            _("Open the file in its program, or the record's page in a browser.")
        )
        self.add_button(_("_Skip"), RESPONSE_SKIP)
        self.btn_reject = self.add_button(_("_Reject"), RESPONSE_REJECT)
        self.btn_reject.set_tooltip_text(_("Not this record: forget the image."))
        self.btn_existing = self.add_button(_("Use _Existing Image"), RESPONSE_EXISTING)
        self.btn_existing.set_tooltip_text(
            _("The tree has this picture already: attach that one instead.")
        )
        self.btn_attach = self.add_button(_("_Attach"), RESPONSE_ATTACH)
        self.btn_attach.get_style_context().add_class("suggested-action")

    # -----------------------------------------------------------------
    # Duplicates
    # -----------------------------------------------------------------
    def _ensure_hashes(self) -> None:
        """Hash the tree's images once (in a thread, keeping the window alive)."""
        if self.hashes is not None and self.hashes.ready:
            return
        if self.hashes is None:
            self.hashes = MediaHashIndex()
        index = self.hashes
        index.collect(self.db)
        done = threading.Event()

        def work() -> None:
            """Hash the files."""
            try:
                index.compute()
            except Exception:
                LOG.warning("Could not hash the tree's images", exc_info=True)
            finally:
                done.set()

        self.heading.set_text(_("Comparing with the images already in the tree..."))
        threading.Thread(target=work, name="gwizard-media-hash", daemon=True).start()
        while not done.wait(0.05):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)

    # -----------------------------------------------------------------
    # Showing an image
    # -----------------------------------------------------------------
    def _row(self, row: int, title: str, value: str) -> None:
        """Add one line to the details."""
        label = Gtk.Label(xalign=0.0)
        label.set_markup("<b>%s</b>" % GLib.markup_escape_text(title))
        self.grid.attach(label, 0, row, 1, 1)
        text = SelectableLabel()
        text.set_text(value)
        self.grid.attach(text, 1, row, 1, 1)

    def show_item(self, staged: StagedImage, position: int, count: int) -> None:
        """Show one staged image and what its citation has now."""
        self.current = staged
        item = self.items.get(staged.citation)
        self.heading.set_text(
            _("Image %(n)d of %(count)d, from %(source)s")
            % {"n": position, "count": count, "source": staged.source_title}
        )
        for child in self.grid.get_children():
            self.grid.remove(child)
        rows = [
            (_("Found"), staged.label),
            (_("Record"), staged.record_key),
            (_("Confidence"), f"{staged.confidence:.0f}%"),
            (_("Record page"), staged.url),
        ]
        if item is not None:
            rows.extend(
                [
                    (_("Citation"), f"{item.gramps_id}  {item.source_title}"),
                    (_("Page"), item.page),
                    (_("Date"), item.date_text),
                    (_("Person"), item.person_text()),
                    (_("Record type"), type_text(item.record_type)),
                    (
                        _("Images now"),
                        _("%(count)d (%(gap)s)")
                        % {"count": item.media_count, "gap": gap_text(item.gap) or "-"},
                    ),
                ]
            )
            for missing in item.missing_media[:4]:
                rows.append((_("Missing file"), missing.path))
        for number, (title, value) in enumerate(rows):
            self._row(number, title, value or "")
        self.grid.show_all()

        self.target_combo.remove_all()
        if item is not None:
            for missing in item.missing_media:
                name = os.path.basename(missing.path.replace("\\", "/"))
                self.target_combo.append(
                    missing.handle, _("Fill missing file: %s") % name
                )
        self.target_combo.append(NEW_IMAGE, _("Add as a new image"))
        self.target_combo.set_active(0)

        self.duplicate = None
        is_link = staged.kind == KIND_LINK or not staged.path
        if is_link:
            self.preview.set_from_icon_name("emblem-web", Gtk.IconSize.DIALOG)
            self.duplicate_label.set_text(
                _(
                    "Link only: the citation gets the image's web address, no "
                    "file is saved."
                )
            )
            self.btn_attach.set_label(_("_Add Link"))
        else:
            self._show_file(staged.path)
            self.btn_attach.set_label(_("_Attach"))
            self._ensure_hashes()
            self.heading.set_text(
                _("Image %(n)d of %(count)d, from %(source)s")
                % {"n": position, "count": count, "source": staged.source_title}
            )
            try:
                self.duplicate = self.hashes.find(staged.path) if self.hashes else None
            except Exception:
                self.duplicate = None
            if self.duplicate is not None:
                self.duplicate_label.set_text(
                    (
                        _("The tree already has this file: %s")
                        if self.duplicate.exact()
                        else _("The tree has a very similar picture: %s")
                    )
                    % (self.duplicate.gramps_id or self.duplicate.path)
                )
            else:
                self.duplicate_label.set_text("")
        self.target_combo.set_sensitive(not is_link)
        self.btn_existing.set_visible(self.duplicate is not None)

    def _show_file(self, path: str) -> None:
        """Show a picture scaled to fit, or an icon for a PDF."""
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                path, PREVIEW_SIZE, PREVIEW_SIZE, True
            )
            self.preview.set_from_pixbuf(pixbuf)
        except Exception:
            self.preview.set_from_icon_name("x-office-document", Gtk.IconSize.DIALOG)

    # -----------------------------------------------------------------
    # Acting on an image
    # -----------------------------------------------------------------
    def act(self, response: int) -> bool:
        """
        Do what a button asks for the current image. Return True to go on to
        the next image, False to stay on this one.
        """
        staged = self.current
        if staged is None:
            return True
        if response == RESPONSE_OPEN:
            self._open(staged)
            return False
        if response == RESPONSE_SKIP:
            return True
        if response == RESPONSE_REJECT:
            self.staging.set_status(staged.staged_id, STAGED_REJECTED)
            return True
        try:
            if response == RESPONSE_EXISTING and self.duplicate is not None:
                use_existing_image(self.db, staged, self.duplicate.handle)
                self.staging.set_status(staged.staged_id, STAGED_REJECTED)
            elif response == RESPONSE_ATTACH:
                if staged.kind == KIND_LINK or not staged.path:
                    link_record(self.db, staged)
                else:
                    target = self.target_combo.get_active_id() or NEW_IMAGE
                    attach_image(
                        self.db,
                        staged,
                        None if target == NEW_IMAGE else MediaHandle(target),
                    )
                self.staging.set_status(staged.staged_id, STAGED_ACCEPTED)
            else:
                return True
        except Exception as err:
            LOG.exception("Could not attach %s", staged.label)
            self.duplicate_label.set_text(_("Could not attach: %s") % err)
            return False
        self.changed.add(staged.citation)
        if self.hashes is not None:
            self.hashes.ready = False
        return True

    def _open(self, staged: StagedImage) -> None:
        """Open the file, or the record's page."""
        target = staged.path if staged.path and os.path.isfile(staged.path) else ""
        target = target or staged.image_url or staged.url
        if not target:
            return
        try:
            from gramps.gui.utils import open_file_with_default_application

            open_file_with_default_application(target, None)
        except Exception:
            LOG.warning("Could not open %s", target, exc_info=True)

    def run_review(self) -> None:
        """Show the staged images one by one until done or closed."""
        pending = self.staging.pending()
        try:
            self.show_all()
            for position, staged in enumerate(pending, 1):
                self.show_item(staged, position, len(pending))
                while True:
                    response = self.run()
                    if response in (
                        Gtk.ResponseType.CLOSE,
                        Gtk.ResponseType.DELETE_EVENT,
                    ):
                        return
                    if self.act(response):
                        break
        finally:
            self.destroy()
