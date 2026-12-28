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
Unit tests for staging, duplicates and attaching of found images
(gwizard_filemerge_imagefetch) and the Citation Scan reports
(gwizard_filemerge_citereport).
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import io
import os
import tempfile
import unittest
from unittest import mock

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.gwizard.gwizard_filemerge_citationscan import build_citation_items
from gramps.gen.gwizard.gwizard_filemerge_citeids import GAP_BARE, GAP_DANGLING
from gramps.gen.gwizard.gwizard_filemerge_citereport import (
    BaselineStore,
    progress_lines,
    snapshot,
    wanted_files,
    wanted_text,
    write_wanted_list,
)
from gramps.gen.gwizard.gwizard_filemerge_imagefetch import (
    ATTR_IMAGE_URL,
    ATTR_RECORD,
    ATTR_SOURCE,
    KIND_LINK,
    STAGED_ACCEPTED,
    STAGED_PENDING,
    STAGED_REJECTED,
    DownloadError,
    MediaHashIndex,
    StagedImage,
    StagingIndex,
    attach_image,
    attached_by_source,
    download,
    hash_distance,
    link_record,
    move_stranded_images,
    picture_hash,
    provenance_of,
    stranded_images,
    use_existing_image,
)
from gramps.gen.lib import Citation, Media, MediaRef, Name, Person, Source, Surname
from gramps.gen.types import CitationHandle

try:
    from PIL import Image, ImageDraw

    HAVE_PIL = True
except ImportError:  # pragma: no cover
    HAVE_PIL = False


def _picture(path: str, shade: int = 0) -> None:
    """Draw a simple picture (a dark bar on light), slightly varied by shade."""
    image = Image.new("RGB", (120, 90), (230, 230, 230))
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 20, 70, 60), fill=(40 + shade, 40, 40))
    draw.ellipse((80, 10, 110, 40), fill=(90, 90 + shade, 90))
    image.save(path)


# ------------------------------------------------------------
#
# _Response
#
# ------------------------------------------------------------
class _Response:
    """A stand-in for an HTTP response."""

    def __init__(self, body: bytes, content_type: str) -> None:
        """Serve ``body``."""
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}
        self._body = io.BytesIO(body)

    def read(self, size: int = -1) -> bytes:
        """Read the body."""
        return self._body.read(size)

    def close(self) -> None:
        """Nothing to close."""


# ------------------------------------------------------------
#
# _Tree
#
# ------------------------------------------------------------
class _Tree(unittest.TestCase):
    """A tree with a base media folder, a person and a citation."""

    def setUp(self) -> None:
        """Build the tree."""
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "media")
        os.makedirs(self.base)
        self.stage = os.path.join(self.tmp.name, "stage")
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        self.db.set_mediapath(self.base)
        with DbTxn("test", self.db) as trans:
            person = Person()
            name = Name()
            name.set_first_name("John")
            surname = Surname()
            surname.set_surname("Smith")
            name.add_surname(surname)
            person.set_primary_name(name)
            self.db.add_person(person, trans)
            source = Source()
            source.set_title("1880 Census")
            self.db.add_source(source, trans)
            self.missing = Media()
            self.missing.set_path(
                r"\Users\someone\Tree Media\John Smith Census 1880.jpg"
            )
            self.missing.set_description("John Smith Census 1880")
            self.db.add_media(self.missing, trans)
            citation = Citation()
            citation.set_reference_handle(source.get_handle())
            ref = MediaRef()
            ref.set_reference_handle(self.missing.get_handle())
            citation.add_media_reference(ref)
            self.db.add_citation(citation, trans)
            person.add_citation(citation.get_handle())
            self.db.commit_person(person, trans)
            bare = Citation()
            bare.set_reference_handle(source.get_handle())
            self.db.add_citation(bare, trans)
            person.add_citation(bare.get_handle())
            self.db.commit_person(person, trans)
        self.person = person
        self.citation = CitationHandle(citation.get_handle())
        self.bare = bare.get_handle()

    def tearDown(self) -> None:
        """Close the tree."""
        self.db.close()
        self.tmp.cleanup()

    def staged(
        self, citation: CitationHandle, path: str = "", kind: str = "file"
    ) -> StagedImage:
        """Return a staged image for a citation."""
        return StagedImage(
            "s1",
            citation,
            "nara",
            "NARA",
            "12345",
            "Census of 1880",
            url="https://catalog.archives.gov/id/12345",
            image_url="https://example.org/1.jpg",
            path=path,
            kind=kind,
            confidence=92.0,
            retrieved_at=1_800_000_000.0,
            person=self.person.get_handle(),
        )


# ------------------------------------------------------------
#
# DownloadTest
#
# ------------------------------------------------------------
class DownloadTest(unittest.TestCase):
    """download."""

    def test_image_and_refusals(self) -> None:
        """Saves images; refuses HTML and oversize files."""
        with tempfile.TemporaryDirectory() as folder:
            path = download(
                "https://example.org/a/scan",
                folder,
                "one",
                opener=lambda req, timeout: _Response(b"\x89PNG....", "image/png"),
            )
            self.assertTrue(path.endswith("one.png"))
            with self.assertRaises(DownloadError):
                download(
                    "https://example.org/page",
                    folder,
                    "two",
                    opener=lambda req, timeout: _Response(b"<html>", "text/html"),
                )
            with self.assertRaises(DownloadError):
                download(
                    "https://example.org/big.jpg",
                    folder,
                    "three",
                    opener=lambda req, timeout: _Response(b"x" * 100, "image/jpeg"),
                    max_bytes=10,
                )
            self.assertEqual(sorted(os.listdir(folder)), ["one.png"])

    def test_download_other_types_and_progress(self) -> None:
        """
        An image served without its type is taken when asked for, keeps the
        address's extension, and reports its progress.
        """
        steps: list[tuple[int, int]] = []
        with tempfile.TemporaryDirectory() as folder:
            path = download(
                "https://example.org/page_00001.jpg",
                folder,
                "one",
                opener=lambda req, timeout: _Response(
                    b"x" * 70000, "application/octet-stream"
                ),
                accepted=("application/octet-stream",),
                progress=lambda done, total: steps.append((done, total)),
            )
            self.assertEqual(os.path.basename(path), "one.jpg")
        self.assertEqual(steps, [(65536, 70000), (70000, 70000)])


# ------------------------------------------------------------
#
# StagingTest
#
# ------------------------------------------------------------
class StagingTest(unittest.TestCase):
    """StagingIndex."""

    def test_round_trip_and_reject(self) -> None:
        """Saved and reloaded; a rejected file is removed."""
        with tempfile.TemporaryDirectory() as folder:
            index = StagingIndex(folder)
            path = os.path.join(folder, "a.jpg")
            with open(path, "wb") as handle:
                handle.write(b"x")
            index.add(
                StagedImage(
                    "a",
                    CitationHandle("c1"),
                    "nara",
                    "NARA",
                    "1",
                    "A",
                    path=path,
                    confidence=50,
                )
            )
            index.add(
                StagedImage(
                    "b",
                    CitationHandle("c2"),
                    "loc",
                    "LoC",
                    "2",
                    "B",
                    kind=KIND_LINK,
                    confidence=80,
                )
            )
            index.save()
            again = StagingIndex(folder)
            self.assertEqual([i.staged_id for i in again.pending()], ["b", "a"])
            again.set_status("a", STAGED_REJECTED)
            self.assertFalse(os.path.exists(path))
            self.assertEqual(again.items["b"].status, STAGED_PENDING)


# ------------------------------------------------------------
#
# DuplicateTest
#
# ------------------------------------------------------------
@unittest.skipUnless(HAVE_PIL, "needs Pillow")
class DuplicateTest(_Tree):
    """picture_hash and MediaHashIndex."""

    def test_same_picture(self) -> None:
        """An exact copy and a near copy are found; a different picture is not."""
        first = os.path.join(self.base, "first.png")
        _picture(first)
        with DbTxn("test", self.db) as trans:
            media = Media()
            media.set_path("first.png")
            self.db.add_media(media, trans)
        index = MediaHashIndex()
        index.collect(self.db)
        index.compute()
        copy = os.path.join(self.tmp.name, "copy.png")
        with open(first, "rb") as src, open(copy, "wb") as dst:
            dst.write(src.read())
        exact = index.find(copy)
        assert exact is not None
        self.assertTrue(exact.exact())
        near = os.path.join(self.tmp.name, "near.jpg")
        _picture(near, shade=6)
        found = index.find(near)
        assert found is not None
        self.assertFalse(found.exact())
        other = os.path.join(self.tmp.name, "other.png")
        image = Image.new("RGB", (120, 90), (20, 20, 20))
        ImageDraw.Draw(image).rectangle((60, 0, 120, 90), fill=(250, 250, 250))
        image.save(other)
        self.assertIsNone(index.find(other))
        first_hash = picture_hash(first)
        other_hash = picture_hash(other)
        assert first_hash is not None and other_hash is not None
        self.assertGreater(hash_distance(first_hash, other_hash), 6)


# ------------------------------------------------------------
#
# AttachTest
#
# ------------------------------------------------------------
class AttachTest(_Tree):
    """attach_image, use_existing_image and link_record."""

    def test_fill_missing_file(self) -> None:
        """The missing file's media object gets the file and the provenance."""
        path = os.path.join(self.stage, "found.png")
        os.makedirs(self.stage)
        with open(path, "wb") as out:
            out.write(b"\x89PNG1234")
        staged = self.staged(self.citation, path)
        handle = attach_image(self.db, staged, self.missing.get_handle())
        self.assertEqual(handle, self.missing.get_handle())
        media = self.db.get_media_from_handle(handle)
        self.assertFalse(os.path.isabs(media.get_path()))
        self.assertTrue(os.path.isfile(os.path.join(self.base, media.get_path())))
        self.assertEqual(media.get_description(), "John Smith Census 1880")
        self.assertEqual(provenance_of(media)[ATTR_RECORD], "12345")
        self.assertFalse(os.path.exists(path))
        items = build_citation_items(self.db)
        gaps = {item.handle: item.gap for item in items}
        self.assertNotEqual(gaps[self.citation], GAP_DANGLING)
        self.assertEqual(attached_by_source(self.db), {"NARA": 1})

    def test_new_image_and_link(self) -> None:
        """A bare citation gets a new image; a link is recorded on the citation."""
        os.makedirs(self.stage)
        path = os.path.join(self.stage, "found.jpg")
        with open(path, "wb") as handle:
            handle.write(b"jpeg")
        attach_image(self.db, self.staged(self.bare, path))
        citation = self.db.get_citation_from_handle(self.bare)
        self.assertEqual(len(citation.get_media_list()), 1)
        link_record(self.db, self.staged(self.citation, kind=KIND_LINK))
        citation = self.db.get_citation_from_handle(self.citation)
        found = provenance_of(citation)
        self.assertEqual(found[ATTR_IMAGE_URL], "https://example.org/1.jpg")
        self.assertEqual(found[ATTR_SOURCE], "NARA")
        self.assertEqual(attached_by_source(self.db), {"NARA": 2})

    def test_stranded_image_is_moved(self) -> None:
        """An image attached but left in staging gets its place and name."""
        os.makedirs(self.stage)
        path = os.path.join(self.stage, "abc.png")
        with open(path, "wb") as out:
            out.write(b"picture")
        staging = StagingIndex(self.stage)
        item = self.staged(self.citation, path)
        # As older versions did when the move to another drive was refused.
        with mock.patch(
            "gramps.gen.gwizard.gwizard_filemerge_medianaming._move",
            side_effect=OSError("cross-device"),
        ):
            handle = attach_image(self.db, item, self.missing.get_handle())
            staging.add(item)
            staging.set_status(item.staged_id, STAGED_ACCEPTED)
            # media_path() lower-cases the base media folder on Windows, so the
            # same file can come back as "d:/..." instead of "D:/...".
            stranded = stranded_images(self.db, self.stage)
            self.assertEqual(list(stranded), [handle])
            self.assertEqual(os.path.normcase(stranded[handle]), os.path.normcase(path))
            # Still refused: nothing changes.
            self.assertEqual(move_stranded_images(self.db, staging), (0, 1))
            self.assertTrue(os.path.isfile(path))
        self.assertEqual(move_stranded_images(self.db, staging), (1, 0))
        self.assertFalse(os.path.exists(path))
        media = self.db.get_media_from_handle(handle)
        self.assertEqual(os.path.dirname(media.get_path()), "")
        self.assertIn("Smith_John", media.get_path())
        full = os.path.join(self.base, media.get_path())
        self.assertTrue(os.path.isfile(full))
        self.assertEqual(provenance_of(media)[ATTR_SOURCE], "NARA")
        self.assertEqual(stranded_images(self.db, self.stage), {})
        moved = StagingIndex(self.stage).items[item.staged_id].path
        self.assertEqual(os.path.normcase(moved), os.path.normcase(full))

    def test_other_images_are_not_stranded(self) -> None:
        """Files elsewhere, and images waiting for review, are left alone."""
        os.makedirs(self.stage)
        waiting = os.path.join(self.stage, "waiting.png")
        with open(waiting, "wb") as out:
            out.write(b"picture")
        staging = StagingIndex(self.stage)
        staging.add(self.staged(self.citation, waiting))
        self.assertEqual(move_stranded_images(self.db, staging), (0, 0))
        self.assertTrue(os.path.isfile(waiting))

    def test_use_existing(self) -> None:
        """An image the tree has is attached once."""
        with DbTxn("test", self.db) as trans:
            media = Media()
            media.set_path("old.jpg")
            self.db.add_media(media, trans)
        staged = self.staged(self.bare)
        self.assertTrue(use_existing_image(self.db, staged, media.get_handle()))
        self.assertFalse(use_existing_image(self.db, staged, media.get_handle()))


# ------------------------------------------------------------
#
# ReportTest
#
# ------------------------------------------------------------
class ReportTest(_Tree):
    """wanted_files, write_wanted_list, snapshot and progress_lines."""

    def test_wanted_list(self) -> None:
        """Missing files by folder, with their people; text and CSV."""
        files = wanted_files(self.db)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, "John Smith Census 1880.jpg")
        # Media.set_path() normalises the path for the system the tests run
        # on (MSYS2's Python writes "/"), so compare without the separators.
        folder = files[0].folder
        self.assertEqual(folder.replace("/", "\\"), r"\Users\someone\Tree Media")
        self.assertEqual(files[0].people, ["Smith, John"])
        text = wanted_text(files)
        self.assertIn("Folder: " + folder, text)
        csv_path = os.path.join(self.tmp.name, "wanted.csv")
        self.assertEqual(write_wanted_list(csv_path, files), 1)
        with open(csv_path, encoding="utf-8") as handle:
            self.assertIn("John Smith Census 1880.jpg", handle.read())

    def test_progress(self) -> None:
        """Snapshot, baseline and the comparison."""
        items = build_citation_items(self.db)
        before = snapshot(items)
        self.assertEqual(before["gaps"][GAP_DANGLING], 1)
        self.assertEqual(before["gaps"][GAP_BARE], 1)
        store = BaselineStore(os.path.join(self.tmp.name, "b.json"))
        store.set(before)
        baseline = BaselineStore(store.path).baseline
        assert baseline is not None
        self.assertEqual(baseline["citations"], 2)
        now = dict(before, missing_files=0, attached={"NARA": 1})
        lines = progress_lines(baseline, now)
        text = "\n".join(lines)
        self.assertIn("Missing image files: 1 → 0 (-1 ✓)", text)
        self.assertIn("NARA: 0 → 1 (+1 ✓)", text)
        self.assertIn("No baseline", progress_lines(None, now)[0])


if __name__ == "__main__":
    unittest.main()
