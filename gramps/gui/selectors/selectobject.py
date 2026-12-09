#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2003-2006  Donald N. Allingham
#               2009       Gary Burton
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

# Written by Alex Roitman,
# largely based on the MediaView and SelectPerson by Don Allingham

# -------------------------------------------------------------------------
#
# internationalization
#
# -------------------------------------------------------------------------
from __future__ import annotations
from time import perf_counter
from typing import Any

# -------------------------------------------------------------------------
#
# GTK+
#
# -------------------------------------------------------------------------
from gi.repository import GdkPixbuf, Gtk
from gi.repository import GObject
from gi.repository import Pango
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gen.const import THUMBSCALE
from gramps.gen.utils.file import media_path_full
from gramps.gen.utils.thumbnails import get_thumbnail_image
from ..views.treemodels import MediaModel
from .baseselector import BaseSelector
from gramps.gen.const import URL_MANUAL_SECT1
from gramps.gen.errors import HandleError

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------


# -------------------------------------------------------------------------
#
# SelectObject
#
# -------------------------------------------------------------------------
class SelectObject(BaseSelector):
    def get_window_title(self):
        return _("Select Media Object")

    def get_model_class(self):
        return MediaModel

    def get_from_handle_func(self):
        return self.db.get_media_from_handle

    def get_column_titles(self):
        return [
            (_("Title"), 350, BaseSelector.TEXT, 0),
            (_("ID"), 75, BaseSelector.TEXT, 1),
            (_("Type"), 75, BaseSelector.TEXT, 2),
            (_("Last Change"), 150, BaseSelector.TEXT, 7),
            (_("Path"), 150, BaseSelector.TEXT, 3),
        ]

    def _local_init(self):
        """
        Perform local initialisation for this class
        """
        self.setup_configs("interface.media-sel", 600, 450)
        self._preview_source = None
        self._preview_generation = 0
        self._media_revision = 0
        self._preview_pending = None
        self._preview_failed = False
        self._preview_signals = []

        # insert a ScrolledWindow containing an IconView to display thumbnails
        # of the selected media

        # pixels to pad the image
        padding = 6

        self.iconmodel = Gtk.ListStore(GdkPixbuf.Pixbuf, GObject.TYPE_STRING, str)
        self.iconlist = Gtk.IconView()
        self.track_ref_for_deletion("iconlist")
        self.iconlist.set_pixbuf_column(0)
        self.iconlist.set_item_width(int(THUMBSCALE) + padding * 2)

        text_renderer = Gtk.CellRendererText()
        text_renderer.set_property("wrap-mode", Pango.WrapMode.WORD_CHAR)
        text_renderer.set_property("wrap-width", THUMBSCALE)
        text_renderer.set_property("alignment", Pango.Alignment.CENTER)
        self.iconlist.pack_end(text_renderer, True)
        self.iconlist.add_attribute(text_renderer, "text", 1)

        self.iconlist.set_margin(padding)
        self.iconlist.set_column_spacing(padding)
        self.iconlist.set_model(self.iconmodel)

        # create the scrolled window
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(int(THUMBSCALE) + padding * 2)
        scroll.add(self.iconlist)

        vbox = self.glade.get_object("select_person_vbox")
        vbox.pack_start(scroll, False, True, 0)
        vbox.reorder_child(scroll, 1)
        scroll.show()
        self.preview_status = Gtk.Label()
        self.preview_status.set_line_wrap(True)
        self.preview_status.set_selectable(True)
        self.preview_status.set_xalign(0)
        self.preview_status.set_no_show_all(True)
        vbox.pack_start(self.preview_status, False, False, 0)
        self.preview_retry = Gtk.Button.new_with_mnemonic(_("Retry _Preview"))
        self.preview_retry.set_no_show_all(True)
        self.preview_retry.connect("clicked", self.cb_retry_preview)
        vbox.pack_start(self.preview_retry, False, False, 0)
        self._preview_selection_signal = self.selection.connect(
            "changed", self._row_change
        )
        self._preview_signals = [
            self.db.connect(signal, self.cb_media_changed)
            for signal in ("media-update", "media-delete", "media-rebuild")
        ]

    def _cancel_preview(self) -> None:
        """Retire pending thumbnails without discarding the complete preview."""
        self._preview_generation += 1
        if self._preview_source is not None:
            GLib.source_remove(self._preview_source)
            self._preview_source = None
        self._preview_pending = None

    def _row_change(self, obj: Any) -> None:
        """Prepare the complete current selection in bounded GTK slices."""
        if self._retired or self._publishing_model:
            return
        self._cancel_preview()
        self._preview_failed = False
        handles = tuple(handle for handle in self.get_selected_ids() if handle)
        if not handles:
            self.iconmodel.clear()
            self.preview_status.hide()
            self.preview_retry.hide()
            return
        self._preview_pending = {
            "generation": self._preview_generation,
            "revision": self._media_revision,
            "handles": handles,
            "index": 0,
            "model": Gtk.ListStore(GdkPixbuf.Pixbuf, GObject.TYPE_STRING, str),
        }
        self.preview_status.set_text(
            _(
                "Preparing the current selection's preview. The preceding complete preview remains until preparation succeeds."
            )
        )
        self.preview_status.show()
        self.preview_retry.hide()
        self._preview_source = GLib.idle_add(self.cb_prepare_preview)

    def cb_prepare_preview(self) -> bool:
        """Read at most four thumbnails per slice and publish a complete strip."""
        pending = self._preview_pending
        if pending is None or self._retired:
            self._preview_source = None
            return False
        generation = pending["generation"]
        try:
            if not self._preview_current(pending):
                raise HandleError(_("The media selection changed during preparation."))
            started = perf_counter()
            count = 0
            while pending["index"] < len(pending["handles"]):
                handle = pending["handles"][pending["index"]]
                media = self.db.get_media_from_handle(handle)
                if media is None:
                    raise HandleError(
                        _("A selected media record is no longer available.")
                    )
                pixbuf = get_thumbnail_image(media_path_full(self.db, media.get_path()))
                pending["model"].append((pixbuf, media.get_description(), handle))
                if not self._preview_current(pending):
                    raise HandleError(
                        _("The media selection changed during preparation.")
                    )
                pending["index"] += 1
                count += 1
                if count >= 4 or perf_counter() - started >= 0.012:
                    break
            if pending["index"] < len(pending["handles"]):
                return True
            self.iconmodel = pending["model"]
            self.iconlist.set_model(self.iconmodel)
            self._preview_pending = None
            self._preview_source = None
            self.preview_status.hide()
            self.preview_retry.hide()
            return False
        except Exception:
            # A reentrant selection/tree change owns its new request and UI.
            if not self._retired and generation == self._preview_generation:
                self._preview_pending = None
                self._preview_source = None
                self._preview_failed = True
                self.preview_status.set_text(
                    _(
                        "The complete media preview could not be prepared. The preceding preview is retained and may describe earlier choices. Retry Preview reads the current selection; OK reads the selected records separately."
                    )
                )
                self.preview_status.show()
                self.preview_retry.show()
            return False

    def _preview_current(self, pending: dict) -> bool:
        """Bind preview publication to the original tree, revision and marks."""
        return (
            self._tree_available()
            and pending["generation"] == self._preview_generation
            and pending["revision"] == self._media_revision
            and pending["handles"]
            == tuple(handle for handle in self.get_selected_ids() if handle)
        )

    def cb_retry_preview(self, button: Gtk.Button) -> None:
        """Explicitly reread thumbnails for the current complete selection."""
        self._row_change(self.selection)

    def cb_media_changed(self, *args: Any) -> None:
        """Invalidate stale thumbnails without automatically retrying reads."""
        if self._retired:
            return
        self._media_revision += 1
        self._cancel_preview()
        if self.get_selected_ids():
            self._preview_failed = True
            self.preview_status.set_text(
                _(
                    "Media records changed. The preceding preview may be out of date. Retry Preview reads the current selection."
                )
            )
            self.preview_status.show()
            self.preview_retry.show()

    def selection_published(self) -> None:
        """Refresh thumbnails only after every surviving mark is restored."""
        self._row_change(self.selection)

    def _cleanup_on_exit(self) -> None:
        """Remove slice/record observers and release private preview contents."""
        self._cancel_preview()
        for signal in self._preview_signals:
            self.db.disconnect(signal)
        self._preview_signals.clear()
        self.iconmodel.clear()
        super()._cleanup_on_exit()

    def get_config_name(self):
        return __name__

    WIKI_HELP_PAGE = URL_MANUAL_SECT1
    WIKI_HELP_SEC = _("Select_Media_Object_selector", "manual")
