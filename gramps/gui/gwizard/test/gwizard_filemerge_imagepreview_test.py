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
Unit tests for the archive merges' image preview window. The window tests
need a display and are skipped without one.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import tempfile
import threading
import time
import unittest
from typing import Any, Callable
from unittest.mock import patch

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
import gi

gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf
from gi.repository import GLib
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.gwizard.gwizard_filemerge_imagefetch import DownloadError
from gramps.gui.gwizard import gwizard_filemerge_imagepreview as preview
from gramps.gui.gwizard.gwizard_filemerge_imagepreview import (
    FOUND_NAME,
    FOUND_SURNAME,
    FOUND_WORDS,
    RESPONSE_CHOOSE,
    RESPONSE_OPEN,
    ImagePreviewDialog,
    PreviewCache,
    PreviewImage,
    find_name_pages,
)

_HAS_DISPLAY = bool(Gtk.init_check([])[0])


def _write_picture(path: str, width: int = 400, height: int = 300) -> None:
    """Save a plain picture."""
    picture = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
    picture.fill(0x3366AAFF)
    picture.savev(path, "png", [], [])


# ------------------------------------------------------------
#
# FakeDownload
#
# ------------------------------------------------------------
class FakeDownload:
    """Stands in for the shared downloader; addresses with "bad" fail."""

    def __init__(self) -> None:
        """Start with nothing downloaded."""
        self.urls: list[str] = []

    def __call__(self, url: str, folder: str, stem: str, **_kwargs: Any) -> str:
        """Write a picture, or a PDF for a .pdf address."""
        self.urls.append(url)
        if "bad" in url:
            raise DownloadError("HTTP 404")
        path = os.path.join(folder, stem + os.path.splitext(url)[1])
        if url.endswith(".pdf"):
            with open(path, "wb") as handle:
                handle.write(b"%PDF-1.4")
        else:
            _write_picture(path)
        return path


# ------------------------------------------------------------
#
# TestFindNamePages
#
# ------------------------------------------------------------
class TestFindNamePages(unittest.TestCase):
    """Test finding a name in page text."""

    def test_full_name_in_either_order(self) -> None:
        """Pages with the whole name win over pages with its words."""
        texts = [
            "Mary Jones and Peter Smith",
            "SMITH, Mary 24 f",
            "",
            "Mary A. Smith, widow",
            "Mary\nSmith",
        ]
        self.assertEqual(
            find_name_pages(texts, "Mary", ["Smith"]), ([1, 3, 4], FOUND_NAME)
        )

    def test_words_then_surname(self) -> None:
        """Without the whole name, its words count, then the surname."""
        texts = ["Mary Jones and Peter Smith", "Smithson, Mary", "John Smith"]
        self.assertEqual(find_name_pages(texts, "Mary", ["Smith"]), ([0], FOUND_WORDS))
        self.assertEqual(
            find_name_pages(texts, "Agnes", ["Smith"]), ([0, 2], FOUND_SURNAME)
        )
        self.assertEqual(find_name_pages(texts, "", ["Smith"]), ([0, 2], FOUND_SURNAME))

    def test_any_surname_and_none(self) -> None:
        """Birth and married names both count; names can hold any characters."""
        texts = ["Mary Kreizer", "Smith Mary", "O'Brien (Mary)"]
        self.assertEqual(
            find_name_pages(texts, "Mary", ["Kreizer", "Smith"]), ([0, 1], FOUND_NAME)
        )
        self.assertEqual(
            find_name_pages(texts, "Mary", ["O'Brien"]), ([2], FOUND_WORDS)
        )
        self.assertEqual(find_name_pages(texts, "Mary", ["Doe"]), ([], ""))
        self.assertEqual(find_name_pages(texts, "Mary", [""]), ([], ""))


# ------------------------------------------------------------
#
# TestPreviewCache
#
# ------------------------------------------------------------
class TestPreviewCache(unittest.TestCase):
    """Test the temporary downloads."""

    def test_downloads_once_and_clears(self) -> None:
        """An image is downloaded once, and clearing removes the folder."""
        cache = PreviewCache()
        fake = FakeDownload()
        with patch.object(preview, "download", fake):
            path = cache.fetch("https://example.org/a.png")
            self.assertEqual(cache.fetch("https://example.org/a.png"), path)
        self.assertEqual(len(fake.urls), 1)
        self.assertTrue(cache.folder.startswith(tempfile.gettempdir()))
        cache.clear()
        self.assertFalse(os.path.exists(path))
        self.assertEqual(cache.get("https://example.org/a.png"), "")

    def test_oldest_removed_over_the_limit(self) -> None:
        """The newest image is kept, however large."""
        cache = PreviewCache(max_bytes=1)
        self.addCleanup(cache.clear)
        with patch.object(preview, "download", FakeDownload()):
            first = cache.fetch("https://example.org/a.png")
            second = cache.fetch("https://example.org/b.png")
        self.assertFalse(os.path.exists(first))
        self.assertTrue(os.path.exists(second))


# ------------------------------------------------------------
#
# TestImagePreviewDialog
#
# ------------------------------------------------------------
@unittest.skipUnless(_HAS_DISPLAY, "needs a display")
class TestImagePreviewDialog(unittest.TestCase):
    """Test the window."""

    def setUp(self) -> None:
        """Replace the downloader."""
        self.fake = FakeDownload()
        patcher = patch.object(preview, "download", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cache = PreviewCache()
        self.addCleanup(self.cache.clear)

    def _dialog(self, *names: str, **kwargs: Any) -> ImagePreviewDialog:
        """Open a window on images with these file names."""
        images = [PreviewImage(f"https://example.org/{name}", name) for name in names]
        dialog = ImagePreviewDialog(images, title="A", cache=self.cache, **kwargs)
        self.addCleanup(dialog.destroy)
        return dialog

    def _wait(self, done: Callable[[], bool]) -> None:
        """Run the main loop until something is so."""
        end = time.monotonic() + 10
        while not done():
            self.assertLess(time.monotonic(), end, "timed out")
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)

    def test_shows_only_the_page_looked_at(self) -> None:
        """Opening gets the first image; Next gets the second."""
        dialog = self._dialog("a.png", "b.png", "c.png")
        self._wait(lambda: dialog.pixbuf is not None)
        self.assertEqual(self.fake.urls, ["https://example.org/a.png"])
        self.assertFalse(dialog.btn_previous.get_sensitive())
        self.assertIsNone(dialog.btn_find)
        dialog.btn_next.clicked()
        self._wait(lambda: dialog.pixbuf is not None)
        self.assertEqual(dialog.page_spin.get_value_as_int(), 2)
        self.assertEqual(len(self.fake.urls), 2)

    def test_stepping_past_pages_does_not_get_them(self) -> None:
        """Only the page the user stops at is downloaded."""
        dialog = self._dialog("a.png", "b.png", "c.png")
        self._wait(lambda: dialog.pixbuf is not None)
        dialog.btn_next.clicked()
        dialog.btn_next.clicked()
        self._wait(lambda: dialog.pixbuf is not None)
        self.assertNotIn("https://example.org/b.png", self.fake.urls)
        self.assertFalse(dialog.btn_next.get_sensitive())

    def test_failures_are_explained(self) -> None:
        """A failed download and a file GTK cannot show say so."""
        dialog = self._dialog("bad.png", "b.pdf")
        self._wait(lambda: "HTTP 404" in dialog.status.get_text())
        self.assertFalse(dialog.btn_open.get_sensitive())
        dialog.btn_next.clicked()
        self._wait(lambda: "Open in Viewer" in dialog.status.get_text())
        self.assertTrue(dialog.btn_open.get_sensitive())
        with patch("gramps.gui.utils.open_file_with_default_application") as viewer:
            dialog.response(RESPONSE_OPEN)
        self.assertEqual(viewer.call_args.args[0], dialog.path)

    def test_zoom(self) -> None:
        """Zooming scales the picture, and a new page fits again."""
        dialog = self._dialog("a.png", "b.png")
        self._wait(lambda: dialog.pixbuf is not None)
        dialog.set_zoom(2.0)
        self.assertEqual(dialog.picture.get_pixbuf().get_width(), 800)
        dialog.btn_next.clicked()
        self._wait(lambda: dialog.pixbuf is not None)
        self.assertLessEqual(dialog.zoom, 1.0)

    def test_find_name(self) -> None:
        """Find Name reads the text once and steps through the matches."""
        calls: list[int] = []
        texts = ["cover", "Smith Mary 24", "", "Mary Smith"]

        def load_texts() -> list[str]:
            """Return the pages' text."""
            calls.append(1)
            return texts

        dialog = self._dialog(
            "a.png",
            "b.png",
            "c.png",
            "d.png",
            load_texts=load_texts,
            given="Mary",
            surnames=["Smith"],
        )
        self.assertEqual(calls, [])
        dialog.btn_find.clicked()
        self._wait(lambda: dialog.index == 1 and dialog.pixbuf is not None)
        self.assertIn("full name: 2", dialog.status.get_text())
        self.assertFalse(dialog.btn_find.get_sensitive())
        self.assertFalse(dialog.btn_found_previous.get_sensitive())
        dialog.btn_found_next.clicked()
        self.assertEqual(dialog.index, 3)
        self.assertEqual(calls, [1])
        dialog.btn_found_previous.clicked()
        self.assertEqual(dialog.index, 1)

    def test_find_name_failure_can_be_retried(self) -> None:
        """When the text cannot be had, Find Name stays available."""
        dialog = self._dialog("a.png", load_texts=lambda: None, surnames=["Smith"])
        dialog.btn_find.clicked()
        self._wait(lambda: "could not be had" in dialog.status.get_text())
        self.assertTrue(dialog.btn_find.get_sensitive())

    def test_opens_at_a_page_known_already(self) -> None:
        """With the pages given, it opens at the first and steps through them."""
        dialog = self._dialog(
            "a.png",
            "b.png",
            "c.png",
            texts=["", "Smith, Mary", "Mary Smith"],
            found=[1, 2],
            found_message="Pages with the name: 2.",
            surnames=["Smith"],
        )
        self._wait(lambda: dialog.pixbuf is not None)
        self.assertEqual(self.fake.urls, ["https://example.org/b.png"])
        self.assertIn("name: 2", dialog.status.get_text())
        self.assertIsNone(dialog.btn_find)
        self.assertFalse(dialog.btn_found_previous.get_sensitive())
        dialog.btn_found_next.clicked()
        self.assertEqual(dialog.index, 2)

    def test_choosing_an_image(self) -> None:
        """The choose button returns the image shown; closing returns None."""
        for response, expected in (
            (RESPONSE_CHOOSE, 1),
            (Gtk.ResponseType.CLOSE, None),
        ):
            with self.subTest(response=response):
                dialog = self._dialog("a.png", "b.png", choose_label="_Use This Page")
                self.assertFalse(dialog.btn_choose.get_sensitive())
                dialog.show_index(1, delay=0)
                self._wait(lambda: dialog.btn_choose.get_sensitive())
                GLib.idle_add(dialog.response, response)
                self.assertEqual(dialog.run_preview(), expected)
        self.assertIsNone(self._dialog("a.png").btn_choose)

    def test_closing_during_a_download(self) -> None:
        """A download that ends after closing changes nothing."""
        release = threading.Event()
        finished = threading.Event()

        def slow(url: str, folder: str, stem: str, **kwargs: Any) -> str:
            """Wait, then fail as a cancelled download does."""
            release.wait(5)
            finished.set()
            raise DownloadError("Cancelled.")

        with patch.object(preview, "download", slow):
            dialog = self._dialog("a.png")
            dialog.destroy()
            release.set()
            self._wait(finished.is_set)
            self._wait(lambda: not Gtk.events_pending())
        self.assertTrue(dialog.closed)

    def test_no_images(self) -> None:
        """A record without images says so."""
        dialog = self._dialog()
        self.assertIn("no images", dialog.status.get_text())


if __name__ == "__main__":
    unittest.main()
