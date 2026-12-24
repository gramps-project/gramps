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
The image preview window shared by the GWizard archive merges (NARA,
WikiTree, ...): look through a found record's images before merging it.

Nothing in the Family Tree or its media folder changes. Only the image being
looked at is downloaded, in a worker thread, to a temporary folder that is
deleted when Gramps closes.

An archive's search window opens it with the record's images and, where the
archive has them, a function that returns the images' machine-read text:

    ImagePreviewDialog(
        [PreviewImage(url, "page1.jpg", size)],
        title="NAID 12345",
        page_url="https://...",
        load_texts=lambda: ["text of image 1", ...],
        given="Mary",
        surnames=["Smith"],
        parent=self,
    ).run_preview()

An archive that already knows which images name the person gives ``texts``
and ``found`` instead: the window opens at the first of them. With
``choose_label`` it has a button to use the image being looked at, and
run_preview returns that image's index.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import atexit
import hashlib
import logging
import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from typing import Any, Callable

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import GdkPixbuf
from gi.repository import GLib
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.gwizard.gwizard_filemerge_imagefetch import (
    ACCEPTED_TYPES,
    DownloadError,
    download,
)
from gramps.gui.gwizard.gwizard_filemerge_widgets import (
    SelectableLabel,
    install_worker_safe_error_popups,
)

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)

# Largest image previewed; some archive scans are over 50 MB.
MAX_PREVIEW_BYTES = 250 * 1024 * 1024
# Downloaded previews kept while Gramps runs; the oldest go first.
MAX_CACHE_BYTES = 1024 * 1024 * 1024
# File servers often send images without saying what they are.
PREVIEW_TYPES = ACCEPTED_TYPES + ("application/octet-stream", "binary/octet-stream")
# Longest side a picture is loaded at, to bound the memory it takes.
MAX_PIXELS = 6000
# Wait before downloading, so stepping quickly past pages fetches none.
PAGE_DELAY_MS = 250
ZOOM_STEP = 1.25
MIN_ZOOM = 0.05
MAX_ZOOM = 4.0

RESPONSE_OPEN = 1
RESPONSE_PAGE = 2
RESPONSE_CHOOSE = 3

# How well the pages find_name_pages returns fit the name.
FOUND_NAME = "name"
FOUND_WORDS = "words"
FOUND_SURNAME = "surname"


# ------------------------------------------------------------
#
# PreviewImage
#
# ------------------------------------------------------------
@dataclass
class PreviewImage:
    """One image of a record: its address, file name and size in bytes."""

    url: str
    name: str = ""
    size: int = 0


# ------------------------------------------------------------
#
# PreviewCache
#
# ------------------------------------------------------------
class PreviewCache:
    """
    Images downloaded for previewing, in a temporary folder outside the
    Family Tree. Looking at an image again does not download it again.
    """

    def __init__(self, max_bytes: int = MAX_CACHE_BYTES) -> None:
        """Start empty; the folder is made with the first download."""
        self.max_bytes = max_bytes
        self.folder = ""
        self.files: dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, url: str) -> str:
        """Return the downloaded file of an address, or ''."""
        with self._lock:
            path = self.files.get(url, "")
        return path if path and os.path.isfile(path) else ""

    def fetch(
        self,
        url: str,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> str:
        """
        Return the file of an address, downloading it when needed. Raises
        DownloadError. Worker thread.
        """
        path = self.get(url)
        if path:
            return path
        with self._lock:
            if not self.folder or not os.path.isdir(self.folder):
                self.folder = tempfile.mkdtemp(prefix="gramps-gwizard-preview-")
            folder = self.folder
        # Each download has a file of its own: a cancelled one may still be
        # finishing when the same page is asked for again.
        stem = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        stem = f"{stem}-{threading.get_ident()}"
        path = download(
            url,
            folder,
            stem,
            max_bytes=MAX_PREVIEW_BYTES,
            cancel=cancel,
            accepted=PREVIEW_TYPES,
            progress=progress,
        )
        with self._lock:
            self.files.pop(url, None)
            self.files[url] = path
            self._prune(url)
        return path

    def _prune(self, keep: str) -> None:
        """Delete the oldest files over the size limit, but not 'keep'."""
        sizes = {
            url: os.path.getsize(path) if os.path.isfile(path) else 0
            for url, path in self.files.items()
        }
        total = sum(sizes.values())
        for url in list(self.files):
            if total <= self.max_bytes:
                break
            if url == keep:
                continue
            try:
                os.remove(self.files[url])
            except OSError:
                # Open in a viewer (Windows); it goes when Gramps closes.
                continue
            del self.files[url]
            total -= sizes[url]

    def clear(self) -> None:
        """Delete the folder and everything in it."""
        with self._lock:
            if self.folder:
                shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = ""
            self.files.clear()


# Shared by every preview window until Gramps closes.
PREVIEW_CACHE = PreviewCache()
atexit.register(PREVIEW_CACHE.clear)


# ------------------------------------------------------------
#
# Finding a name in page text
#
# ------------------------------------------------------------
def _pattern(name: str) -> str:
    """Return a pattern for a name, allowing any spacing within it."""
    return r"\s+".join(re.escape(word) for word in name.split())


def find_name_pages(
    texts: list[str], given: str, surnames: list[str]
) -> tuple[list[int], str]:
    """
    Return the indexes of the pages naming a person, and how they fit: the
    full name in either order (FOUND_NAME); failing that, the given name and
    a surname apart on one page (FOUND_WORDS); failing that, a surname
    (FOUND_SURNAME). ([], '') when there is nothing.
    """
    first = _pattern(given)
    lasts = [_pattern(name) for name in surnames if name.strip()]
    if not lasts:
        return [], ""
    last = "(?:%s)" % "|".join(lasts)

    def pages(*patterns: str) -> list[int]:
        """Return the pages on which every pattern is found."""
        tests = [re.compile(rf"\b{pattern}\b", re.IGNORECASE) for pattern in patterns]
        return [
            index
            for index, text in enumerate(texts)
            if text and all(test.search(text) for test in tests)
        ]

    if first:
        # Only spaces and punctuation, or one middle name or initial, between.
        gap = r"[\s.,;:]+(?:[^\W\d_]+[\s.,]+)?"
        found = pages(rf"(?:{last}[\s.,;:]+{first}|{first}{gap}{last})")
        if found:
            return found, FOUND_NAME
        found = pages(first, last)
        if found:
            return found, FOUND_WORDS
    found = pages(last)
    return (found, FOUND_SURNAME) if found else ([], "")


def found_text(count: int, fit: str) -> str:
    """Describe what find_name_pages found."""
    if fit == FOUND_NAME:
        return _("Pages with the full name: %d.") % count
    if fit == FOUND_WORDS:
        return (
            _(
                "The full name is on no page. Pages with the first and last name "
                "apart: %d."
            )
            % count
        )
    if fit == FOUND_SURNAME:
        return (
            _("The first name is on no page with the last name. Pages with it: %d.")
            % count
        )
    return _("The name is not in the text of any page.")


def megabytes(size: int) -> str:
    """Return a size as text, such as "7.7 MB"."""
    return _("%.1f MB") % (size / (1024 * 1024))


def load_picture(path: str) -> Any:
    """
    Return a picture file as a GdkPixbuf, turned the way its camera data
    says, no side longer than MAX_PIXELS; None for a file GTK cannot show
    (such as a PDF).
    """
    try:
        info = GdkPixbuf.Pixbuf.get_file_info(path)
        width, height = info[1], info[2]
        if info[0] is not None and max(width, height) > MAX_PIXELS:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                path, MAX_PIXELS, MAX_PIXELS, True
            )
        else:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
        return pixbuf.apply_embedded_orientation() or pixbuf
    except Exception as err:
        LOG.debug("Cannot show %s: %s", path, err)
        return None


# ------------------------------------------------------------
#
# ImagePreviewDialog
#
# ------------------------------------------------------------
class ImagePreviewDialog(Gtk.Dialog):
    """Look through the images of a record that is not in the tree yet."""

    def __init__(
        self,
        images: list[PreviewImage],
        title: str = "",
        page_url: str = "",
        load_texts: Callable[[], list[str] | None] | None = None,
        given: str = "",
        surnames: list[str] | None = None,
        texts_tooltip: str = "",
        parent: Any = None,
        uistate: Any = None,
        cache: PreviewCache | None = None,
        texts: list[str] | None = None,
        found: list[int] | None = None,
        found_message: str = "",
        choose_label: str = "",
        choose_tooltip: str = "",
    ) -> None:
        """
        :param images: The record's images, in page order.
        :param title: What the record is, shown above the image.
        :param page_url: The record's web page, for Open Web Page.
        :param load_texts: Returns the machine-read text of every image, in
            the same order ('' for none), or None on failure. Called in a
            worker thread, once, when Find Name is clicked. Without it or a
            surname there is no Find Name.
        :param given: Given name to find.
        :param surnames: Surnames to find (birth and married).
        :param texts_tooltip: More to say on the Find Name button, such as
            what it costs.
        :param uistate: Gramps' UI state (lets a viewer report errors).
        :param cache: Where downloads are kept; the shared cache by default.
        :param texts: Every image's text ('' for none), when known already.
        :param found: With ``texts``, the indexes of the images that name the
            person; the window opens at the first.
        :param found_message: With ``texts``, what to say about them.
        :param choose_label: Label of a button that closes the window and
            has run_preview return the image shown; none without it.
        :param choose_tooltip: That button's tooltip.
        """
        super().__init__(
            title=_("Image Preview"),
            transient_for=parent,
            modal=True,
            destroy_with_parent=True,
        )
        self.images = images
        self.page_url = page_url
        self.load_texts = load_texts
        self.given = given.strip()
        self.surnames = [name.strip() for name in surnames or [] if name.strip()]
        self.uistate = uistate
        self.cache = cache or PREVIEW_CACHE

        self.index = 0
        self.path = ""
        self.pixbuf: Any = None
        self.zoom = 1.0
        self.fit = True
        self.texts = texts
        self.found: list[int] = sorted(found or [])
        self.found_message = found_message
        self.closed = False
        self._message = ""
        self._cancel = threading.Event()
        self._timer = 0
        self._drawn = (0, 0)

        # The archive's client may log an error in a worker thread.
        install_worker_safe_error_popups()
        self.set_default_size(1000, 760)
        self.set_resizable(True)
        content = self.get_content_area()
        content.set_spacing(8)
        content.set_border_width(12)
        content.pack_start(SelectableLabel(label=title), False, False, 0)
        content.pack_start(
            self._build_toolbar(texts_tooltip),
            False,
            False,
            0,
        )
        self.status = SelectableLabel()
        content.pack_start(self.status, False, False, 0)

        self.picture = Gtk.Image()
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_min_content_height(240)
        self.scroll.add(self.picture)
        self.scroll.connect("size-allocate", self.cb_resized)
        self.scroll.connect("scroll-event", self.cb_scroll)

        self.text_view = Gtk.TextView()
        self.text_view.set_editable(False)
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD)
        self.text_view.set_tooltip_text(
            _("This page's machine-read text. Handwriting often comes out garbled.")
        )
        self.text_tag = self.text_view.get_buffer().create_tag(
            "name", background="#ffe066", foreground="#000000"
        )
        self.text_scroll = Gtk.ScrolledWindow()
        self.text_scroll.set_min_content_height(110)
        self.text_scroll.add(self.text_view)
        # Shown once there is text (show_page_text).
        self.text_scroll.show_all()
        self.text_scroll.set_no_show_all(True)
        self.text_scroll.hide()
        panes = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        panes.pack1(self.scroll, True, False)
        panes.pack2(self.text_scroll, False, False)
        content.pack_start(panes, True, True, 0)

        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        if page_url:
            button = self.add_button(_("Open _Web Page"), RESPONSE_PAGE)
            button.set_tooltip_text(_("Open the record's page in your browser."))
        self.btn_open = self.add_button(_("Open in _Viewer"), RESPONSE_OPEN)
        self.btn_open.set_tooltip_text(
            _("Open this image at full size in its usual program.")
        )
        self.btn_choose: Any = None
        if choose_label:
            self.btn_choose = self.add_button(choose_label, RESPONSE_CHOOSE)
            self.btn_choose.get_style_context().add_class("suggested-action")
            self.btn_choose.set_tooltip_text(choose_tooltip)
        self.connect("response", self.cb_response)
        self.connect("destroy", self.cb_destroy)
        self.show_all()
        self.show_index(self.found[0] if self.found else 0, delay=0)

    # -----------------------------------------------------------------
    # Layout
    # -----------------------------------------------------------------
    def _button(self, box: Any, label: str, tooltip: str, handler: Any) -> Any:
        """Add a button to the toolbar."""
        button = Gtk.Button(label=label, use_underline=True)
        button.set_tooltip_text(tooltip)
        button.connect("clicked", handler)
        box.pack_start(button, False, False, 0)
        return button

    def _build_toolbar(self, texts_tooltip: str) -> Any:
        """Return the row of page, name and zoom controls."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.btn_previous = self._button(
            box, _("_Previous"), _("Show the image before."), self.cb_previous
        )
        count = max(1, len(self.images))
        self.page_spin = Gtk.SpinButton.new_with_range(1, count, 1)
        self.page_spin.set_tooltip_text(_("Go to an image by its number."))
        self.page_spin.connect("value-changed", self.cb_page_changed)
        box.pack_start(self.page_spin, False, False, 0)
        box.pack_start(Gtk.Label(label=_("of %d") % count), False, False, 0)
        self.btn_next = self._button(
            box, _("_Next"), _("Show the image after."), self.cb_next
        )
        self.btn_find: Any = None
        self.btn_found_previous: Any = None
        self.btn_found_next: Any = None
        can_find = self.load_texts is not None and bool(self.surnames)
        if can_find or self.texts is not None:
            box.pack_start(
                Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 6
            )
        if can_find:
            tooltip = (
                _(
                    'Find the pages whose machine-read text has "%s", and go to the '
                    "first one."
                )
                % " ".join([self.given, "/".join(self.surnames)]).strip()
            )
            self.btn_find = self._button(
                box, _("_Find Name"), f"{tooltip} {texts_tooltip}".strip(), self.cb_find
            )
        if can_find or self.texts is not None:
            self.btn_found_previous = self._button(
                box,
                _("P_revious Match"),
                _("Go to the page before this one with the name."),
                self.cb_found_previous,
            )
            self.btn_found_next = self._button(
                box,
                _("Next _Match"),
                _("Go to the next page with the name."),
                self.cb_found_next,
            )
        # Packed from the right, so in reverse.
        zoom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._button(zoom, _("Zoom _Out"), _("Show it smaller."), self.cb_zoom_out)
        self._button(zoom, _("Fi_t"), _("Fit the window."), self.cb_zoom_fit)
        self._button(
            zoom,
            _("Zoom _In"),
            _("Show it larger. Ctrl and the mouse wheel zoom too."),
            self.cb_zoom_in,
        )
        box.pack_end(zoom, False, False, 0)
        return box

    # -----------------------------------------------------------------
    # Moving between images
    # -----------------------------------------------------------------
    def show_index(self, index: int, delay: int = PAGE_DELAY_MS) -> None:
        """
        Go to an image (0 is the first) and get it.

        :param delay: Milliseconds to wait before downloading it.
        """
        if not self.images:
            self.status.set_text(_("This record has no images."))
            self.btn_open.set_sensitive(False)
            if self.btn_choose is not None:
                self.btn_choose.set_sensitive(False)
            self._update_buttons()
            return
        self.index = max(0, min(index, len(self.images) - 1))
        if self.page_spin.get_value_as_int() != self.index + 1:
            self.page_spin.handler_block_by_func(self.cb_page_changed)
            self.page_spin.set_value(self.index + 1)
            self.page_spin.handler_unblock_by_func(self.cb_page_changed)
        # Give up on the image before.
        self._cancel.set()
        self._cancel = threading.Event()
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self.path = ""
        self.pixbuf = None
        self.fit = True
        self.picture.clear()
        self.btn_open.set_sensitive(False)
        if self.btn_choose is not None:
            self.btn_choose.set_sensitive(False)
        self._update_buttons()
        self.show_page_text()
        self._say(_("Downloading..."))
        if delay and not self.cache.get(self.images[self.index].url):
            self._timer = GLib.timeout_add(delay, self.cb_start_download)
        else:
            self.cb_start_download()

    def cb_start_download(self) -> bool:
        """Get the current image in a worker thread."""
        self._timer = 0
        threading.Thread(
            target=self._work,
            args=(self.images[self.index], self._cancel),
            name="gwizard-image-preview",
            daemon=True,
        ).start()
        return False

    def _work(self, image: PreviewImage, cancel: threading.Event) -> None:
        """Download and read one image. Worker thread."""
        shown = [0]

        def progress(done: int, total: int) -> None:
            """Show the progress of a download, once per megabyte."""
            if done - shown[0] >= 1024 * 1024:
                shown[0] = done
                GLib.idle_add(self.cb_show_progress, cancel, done, total or image.size)

        path, pixbuf, error = "", None, ""
        try:
            path = self.cache.fetch(image.url, cancel, progress)
            if not cancel.is_set():
                pixbuf = load_picture(path)
        except DownloadError as err:
            error = str(err)
        except Exception as err:
            LOG.warning("Preview of %s failed: %s", image.url, err)
            error = str(err)
        GLib.idle_add(self.cb_show_result, cancel, path, pixbuf, error)

    def cb_show_progress(self, cancel: threading.Event, done: int, total: int) -> bool:
        """Show how much of the current image has arrived."""
        if not cancel.is_set() and not self.closed:
            if total:
                self._say(
                    _("Downloading... %(done)s of %(total)s")
                    % {"done": megabytes(done), "total": megabytes(total)}
                )
            else:
                self._say(_("Downloading... %s") % megabytes(done))
        return False

    def cb_show_result(
        self, cancel: threading.Event, path: str, pixbuf: Any, error: str
    ) -> bool:
        """Show a downloaded image, unless the user has moved on."""
        if cancel.is_set() or self.closed:
            return False
        self.path = path
        self.btn_open.set_sensitive(bool(path))
        if self.btn_choose is not None:
            self.btn_choose.set_sensitive(bool(path))
        if error:
            self._say(_("Could not get this image: %s") % error)
        elif pixbuf is None:
            self._say(_("It cannot be shown here; click Open in Viewer."))
        else:
            self._say("")
            self.pixbuf = pixbuf
            self.draw()
        return False

    def _say(self, message: str) -> None:
        """Show the image's file name, a message and what Find Name found."""
        image = self.images[self.index]
        parts = [image.name or image.url]
        if image.size:
            parts[0] = f"{parts[0]} ({megabytes(image.size)})"
        lines = [" - ".join(parts + ([message] if message else []))]
        if self.found_message:
            lines.append(self.found_message)
        self.status.set_text("\n".join(lines))
        self._message = message

    def cb_page_changed(self, _widget: Any = None) -> None:
        """Go to the image number typed or stepped to."""
        self.show_index(self.page_spin.get_value_as_int() - 1)

    def cb_previous(self, _widget: Any = None) -> None:
        """Go to the image before."""
        self.show_index(self.index - 1)

    def cb_next(self, _widget: Any = None) -> None:
        """Go to the image after."""
        self.show_index(self.index + 1)

    def _update_buttons(self) -> None:
        """Enable the buttons that lead somewhere."""
        self.btn_previous.set_sensitive(self.index > 0)
        self.btn_next.set_sensitive(self.index < len(self.images) - 1)
        if self.btn_find is not None:
            self.btn_find.set_sensitive(self.texts is None and bool(self.images))
        if self.btn_found_next is not None:
            self.btn_found_previous.set_sensitive(
                any(page < self.index for page in self.found)
            )
            self.btn_found_next.set_sensitive(
                any(page > self.index for page in self.found)
            )

    # -----------------------------------------------------------------
    # Zoom
    # -----------------------------------------------------------------
    def draw(self) -> None:
        """Draw the picture at the current zoom."""
        if self.pixbuf is None:
            return
        width, height = self.pixbuf.get_width(), self.pixbuf.get_height()
        if self.fit:
            room = self.scroll.get_allocation()
            self.zoom = min(
                1.0,
                max(room.width - 4, 50) / width,
                max(room.height - 4, 50) / height,
            )
            self._drawn = (room.width, room.height)
        self.picture.set_from_pixbuf(
            self.pixbuf.scale_simple(
                max(1, int(width * self.zoom)),
                max(1, int(height * self.zoom)),
                GdkPixbuf.InterpType.BILINEAR,
            )
        )

    def set_zoom(self, zoom: float) -> None:
        """Zoom, keeping the middle of the view where it is."""
        if self.pixbuf is None:
            return
        self.fit = False
        old = self.zoom
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        middles = [
            (adjustment, adjustment.get_value() + adjustment.get_page_size() / 2)
            for adjustment in (
                self.scroll.get_hadjustment(),
                self.scroll.get_vadjustment(),
            )
        ]
        self.draw()
        ratio = self.zoom / old

        def cb_recentre() -> bool:
            """Scroll once the larger picture has been laid out."""
            if not self.closed:
                for adjustment, middle in middles:
                    adjustment.set_value(
                        middle * ratio - adjustment.get_page_size() / 2
                    )
            return False

        GLib.idle_add(cb_recentre, priority=GLib.PRIORITY_LOW)

    def cb_zoom_in(self, _widget: Any = None) -> None:
        """Show the picture larger."""
        self.set_zoom(self.zoom * ZOOM_STEP)

    def cb_zoom_out(self, _widget: Any = None) -> None:
        """Show the picture smaller."""
        self.set_zoom(self.zoom / ZOOM_STEP)

    def cb_zoom_fit(self, _widget: Any = None) -> None:
        """Fit the picture in the window."""
        self.fit = True
        self.draw()

    def cb_resized(self, _widget: Any, room: Any) -> None:
        """Fit the picture again when the window's size changes."""
        if self.fit and self.pixbuf is not None:
            if self._drawn != (room.width, room.height):
                self._drawn = (room.width, room.height)
                GLib.idle_add(self.cb_refit)

    def cb_refit(self) -> bool:
        """Redraw after a resize."""
        if self.fit and not self.closed:
            self.draw()
        return False

    def cb_scroll(self, _widget: Any, event: Any) -> bool:
        """Zoom on Ctrl and the mouse wheel."""
        if not event.state & Gdk.ModifierType.CONTROL_MASK:
            return False
        if event.direction == Gdk.ScrollDirection.UP:
            self.cb_zoom_in()
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.cb_zoom_out()
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            _known, _across, down = event.get_scroll_deltas()
            if down:
                self.set_zoom(self.zoom * ZOOM_STEP ** (-down))
        return True

    # -----------------------------------------------------------------
    # Finding the name
    # -----------------------------------------------------------------
    def cb_find(self, _widget: Any = None) -> None:
        """Get the text of the pages in a worker thread, then search it."""
        load_texts = self.load_texts
        if load_texts is None:
            return
        self.btn_find.set_sensitive(False)
        self.found_message = _("Getting the text of the pages...")
        self._say(self._message)

        def work() -> None:
            """Get the text."""
            try:
                texts = load_texts()
            except Exception as err:
                LOG.warning("Could not get the text of the pages: %s", err)
                texts = None
            GLib.idle_add(self.cb_show_found, texts)

        threading.Thread(target=work, name="gwizard-preview-text", daemon=True).start()

    def cb_show_found(self, texts: list[str] | None) -> bool:
        """Go to the first page with the name."""
        if self.closed:
            return False
        if texts is None:
            self.found_message = _("The text of the pages could not be had.")
        elif not any(text.strip() for text in texts):
            self.texts = texts
            self.found_message = _("These pages have no machine-read text.")
        else:
            self.texts = texts
            pages, fit = find_name_pages(
                texts[: len(self.images)], self.given, self.surnames
            )
            self.found = pages
            self.found_message = found_text(len(pages), fit)
        if self.found and self.index != self.found[0]:
            self.show_index(self.found[0], delay=0)
        else:
            self._update_buttons()
            self.show_page_text()
            self._say(self._message)
        return False

    def cb_found_previous(self, _widget: Any = None) -> None:
        """Go to the page with the name before this one."""
        before = [page for page in self.found if page < self.index]
        if before:
            self.show_index(before[-1])

    def cb_found_next(self, _widget: Any = None) -> None:
        """Go to the next page with the name."""
        after = [page for page in self.found if page > self.index]
        if after:
            self.show_index(after[0])

    def show_page_text(self) -> None:
        """Show the page's text, with the name marked, once it is known."""
        if self.texts is None:
            return
        text = self.texts[self.index] if self.index < len(self.texts) else ""
        text = text.strip()
        buffer = self.text_view.get_buffer()
        buffer.set_text(text or _("This page has no machine-read text."))
        names = [name for name in [self.given, *self.surnames] if name]
        pattern = "|".join(_pattern(name) for name in names)
        first = None
        for match in re.finditer(rf"\b(?:{pattern})\b", text, re.IGNORECASE):
            start = buffer.get_iter_at_offset(match.start())
            buffer.apply_tag(
                self.text_tag, start, buffer.get_iter_at_offset(match.end())
            )
            if first is None and re.fullmatch(
                "|".join(_pattern(name) for name in self.surnames),
                match.group(),
                re.IGNORECASE,
            ):
                first = buffer.create_mark(None, start, True)
        self.text_scroll.show()
        if first is not None:
            self.text_view.scroll_to_mark(first, 0.0, True, 0.0, 0.3)

    # -----------------------------------------------------------------
    # Opening elsewhere, closing
    # -----------------------------------------------------------------
    def cb_response(self, _dialog: Any, response: int) -> None:
        """Open the image or web page without closing this window."""
        if response not in (RESPONSE_OPEN, RESPONSE_PAGE):
            return
        self.stop_emission_by_name("response")
        if response == RESPONSE_PAGE:
            from gramps.gui.display import display_url

            display_url(self.page_url)
        elif self.path:
            from gramps.gui.utils import open_file_with_default_application

            open_file_with_default_application(self.path, self.uistate)

    def cb_destroy(self, _widget: Any = None) -> None:
        """Stop what is still running."""
        self.closed = True
        self._cancel.set()
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def run_preview(self) -> int | None:
        """
        Show the window until it is closed. Return the index of the image
        chosen with the ``choose_label`` button, or None.
        """
        try:
            return self.index if self.run() == RESPONSE_CHOOSE else None
        finally:
            self.destroy()
