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
Unit tests for looking for images in the Multi-Archive Citation Scan
window: gaps, record types, routing, citation searches, the Image column,
fetching, reviewing and progress. Need a display; skipped without one.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import shutil
import tempfile
import unittest
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.gwizard.gwizard_base import RecordCandidate, RecordQuery
from gramps.gen.gwizard.gwizard_filemerge_citationscan import CitationSource
from gramps.gen.gwizard.gwizard_filemerge_citeids import GAP_BARE, GAP_DANGLING
from gramps.gen.gwizard.gwizard_filemerge_citereport import BaselineStore
from gramps.gen.gwizard.gwizard_filemerge_citesearch import (
    DOWNLOAD_LINK,
    CitationCache,
    ImagePolicy,
)
from gramps.gen.gwizard.gwizard_filemerge_imagefetch import (
    KIND_LINK,
    StagingIndex,
)
from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
    RecordSource,
    ScanCache,
    SourceMatch,
)
from gramps.gen.lib import Citation, Media, MediaRef, Name, Person, Source, Surname
from .gwizard_filemerge_citationscandialog_test import (
    _HAS_GTK_DISPLAY,
    FakeMeter,
)


def _record(key: str, image: bool) -> SourceMatch:
    """A John Smith record, with or without an image."""
    data: dict[str, Any] = {"image": image}
    if image:
        data["image_url"] = f"https://example.org/{key}.png"
    return SourceMatch(
        key=key,
        label=f"Newspaper page {key}",
        candidate=RecordCandidate(given="John", surnames=["Smith"]),
        url=f"https://example.org/record/{key}",
        data=data,
    )


# ------------------------------------------------------------
#
# NewsSource
#
# ------------------------------------------------------------
class NewsSource(RecordSource):
    """A newspaper archive: person searches find a page with an image."""

    source_id = "loc"
    title = "Papers"
    min_interval = 0.0

    def __init__(self) -> None:
        """Count the searches."""
        self.searched: list[str] = []

    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """One page for Smith."""
        surname = query.surnames[0] if query.surnames else ""
        self.searched.append(surname)
        return [_record("P1", True)] if surname == "Smith" else []


# ------------------------------------------------------------
#
# TreeSource
#
# ------------------------------------------------------------
class TreeSource(RecordSource):
    """An online tree: should not be searched for newspaper citations."""

    source_id = "wikitree"
    title = "Trees"
    min_interval = 0.0

    def __init__(self) -> None:
        """Count the searches."""
        self.searched: list[str] = []

    def search(self, query: RecordQuery) -> list[SourceMatch]:
        """Nothing."""
        self.searched.append(query.surnames[0] if query.surnames else "")
        return []


# ------------------------------------------------------------
#
# NewsAdapter
#
# ------------------------------------------------------------
class NewsAdapter(CitationSource):
    """The newspaper archive's citation search."""

    source_id = "loc"

    def __init__(self) -> None:
        """Count the searches."""
        self.queries: list[Any] = []

    def search_citation(self, source: RecordSource, query: Any) -> list[SourceMatch]:
        """A second page, found from the citation itself."""
        self.queries.append(query)
        return [_record("P2", False)]


# ------------------------------------------------------------
#
# CitationScanImagesTest
#
# ------------------------------------------------------------
@unittest.skipUnless(_HAS_GTK_DISPLAY, "needs a Gtk display")
class CitationScanImagesTest(unittest.TestCase):
    """The window looking for images."""

    def setUp(self) -> None:
        """John Smith's obituary citation lost its file; Mary Jones has none."""
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "media")
        os.makedirs(self.base)
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        self.db.set_mediapath(self.base)
        self.cites: dict[str, str] = {}
        with DbTxn("tree", self.db) as trans:
            news = Source()
            news.set_title("The Daily Herald")
            self.db.add_source(news, trans)
            for given, surname, path in (
                ("John", "Smith", r"\Users\cousin\Media\John Smith Obituary 1898.jpg"),
                ("Mary", "Jones", ""),
            ):
                citation = Citation()
                citation.set_reference_handle(news.get_handle())
                if path:
                    media = Media()
                    media.set_path(path)
                    media.set_description("John Smith Obituary 1898")
                    self.db.add_media(media, trans)
                    ref = MediaRef()
                    ref.set_reference_handle(media.get_handle())
                    citation.add_media_reference(ref)
                self.db.add_citation(citation, trans)
                person = Person()
                name = Name()
                name.set_first_name(given)
                surn = Surname()
                surn.set_surname(surname)
                name.add_surname(surn)
                person.set_primary_name(name)
                person.add_citation(citation.get_handle())
                self.db.add_person(person, trans)
                self.cites[surname] = citation.get_handle()

        # ------------------------------------------------------------
        #
        # DbState
        #
        # ------------------------------------------------------------
        class DbState:
            """Minimal dbstate."""

            db = self.db

        self.dbstate = DbState()
        self.news = NewsSource()
        self.trees = TreeSource()
        self.adapter = NewsAdapter()
        self.staging = StagingIndex(os.path.join(self.tmp.name, "stage"))
        self.baseline = BaselineStore(None)

    def tearDown(self) -> None:
        """Close everything."""
        self.db.close()
        self.tmp.cleanup()

    def _dialog(self) -> Any:
        """Open the window on both archives."""
        from gramps.gui.gwizard.gwizard_filemerge_citationscandialog import (
            CitationScanDialog,
        )

        dialog = CitationScanDialog(
            self.dbstate,
            sources=[self.news, self.trees],
            adapters={"loc": self.adapter},
            cache=ScanCache(None),
            citation_cache=CitationCache(None),
            policy=ImagePolicy(None),
            staging=self.staging,
            baseline=self.baseline,
        )
        self.addCleanup(dialog.destroy)
        dialog.work_spin.set_value(0)
        return dialog

    def _scan(self, dialog: Any) -> None:
        """Scan both archives, as Scan All does."""
        from unittest import mock

        with mock.patch.object(dialog, "run_scan", wraps=dialog.run_scan) as run:
            run.side_effect = lambda *a, **k: type(dialog).run_scan(
                dialog, *a, **dict(k, meter_factory=FakeMeter)
            )
            dialog.cb_scan(None, None)

    def test_gaps_types_and_filters(self) -> None:
        """Gap and type columns, and the gap filter."""
        from gramps.gui.gwizard.gwizard_filemerge_citationscandialog import (
            COL_GAP,
            COL_TYPE,
            GAP_IMAGES,
        )

        dialog = self._dialog()
        smith = dialog.items[self.cites["Smith"]]
        jones = dialog.items[self.cites["Jones"]]
        self.assertEqual(smith.gap, GAP_DANGLING)
        self.assertEqual(jones.gap, GAP_BARE)
        row = dialog.store[dialog.rows[smith.handle]]
        self.assertEqual(row[COL_GAP], "Missing file")
        self.assertEqual(row[COL_TYPE], "Newspaper")
        dialog.gap_combo.set_active_id(GAP_DANGLING)
        self.assertEqual(len(dialog.sort_model), 1)
        dialog.gap_combo.set_active_id(GAP_IMAGES)
        self.assertEqual(len(dialog.sort_model), 2)
        self.assertIn(
            "1 with a missing file, 1 with no image", dialog.summary_label.get_text()
        )

    def test_routing_and_citation_search(self) -> None:
        """Newspapers are not searched on the tree site; citation searches run."""
        dialog = self._dialog()
        self._scan(dialog)
        self.assertEqual(sorted(self.news.searched), ["Jones", "Smith"])
        self.assertEqual(self.trees.searched, [])
        self.assertEqual(len(self.adapter.queries), 2)
        group = dialog.columns[1]
        self.assertEqual(
            dialog.store.get_value(dialog.rows[self.cites["Smith"]], group.text), "·"
        )
        # The citation search's record joins the person scan's for Smith,
        # and is not offered for Jones (it is not her).
        judged = dialog.judged[("loc", self.cites["Smith"])]
        self.assertEqual(sorted(m.match.key for m in judged), ["P1", "P2"])
        self.assertEqual(dialog.judged.get(("loc", self.cites["Jones"]), []), [])
        # Scanning again asks nothing new.
        self._scan(dialog)
        self.assertEqual(len(self.adapter.queries), 2)
        dialog.routed_check.set_active(False)
        self._scan(dialog)
        self.assertEqual(sorted(self.trees.searched), ["Jones", "Smith"])

    def test_empty_archives_hidden_and_routing(self) -> None:
        """Empty archive columns hide; unlikely archives show a dot."""
        dialog = self._dialog()
        trees = dialog.columns[1]
        tree_columns = dialog.source_view_columns["wikitree"]
        # Nothing found anywhere yet: every archive is shown.
        self.assertTrue(all(c.get_visible() for c in tree_columns))
        self._scan(dialog)
        self.assertFalse(any(c.get_visible() for c in tree_columns))
        dialog.hide_empty_check.set_active(False)
        self.assertTrue(all(c.get_visible() for c in tree_columns))
        # Searched with routing off, then on again: newspaper citations show
        # the tree archive as unlikely, whatever it found for the person.
        dialog.routed_check.set_active(False)
        self._scan(dialog)
        dialog.routed_check.set_active(True)
        row = dialog.rows[self.cites["Smith"]]
        self.assertEqual(dialog.store.get_value(row, trees.text), "·")
        self.assertEqual(dialog.judged.get(("wikitree", self.cites["Smith"]), []), [])

    def test_help_and_csv_key(self) -> None:
        """The Help text explains the cells; the export carries a key."""
        from gramps.gui.gwizard.gwizard_filemerge_citationscandialog import (
            help_text,
        )

        text = help_text()
        for words in ("Gap:", "Missing file", "  ·  ", "Person match", "Fetch Images"):
            self.assertIn(words, text)
        dialog = self._dialog()
        self.assertTrue(
            dialog.btn_help.get_visible() or dialog.btn_help.get_sensitive()
        )
        dialog.threshold_spin.set_value(40)
        self._scan(dialog)
        path = os.path.join(self.tmp.name, "scan.csv")
        dialog.export_csv(path)
        import csv

        with open(path, encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertIn("Papers Person match", rows[0])
        self.assertIn("Papers Why lower", rows[0])
        self.assertNotIn("Trees Confidence", rows[0])
        self.assertIn(["HOW TO READ THE LIST"], rows)

    def test_image_column_fetch_and_review(self) -> None:
        """Image column, fetching to staging, reviewing into the tree."""
        dialog = self._dialog()
        dialog.threshold_spin.set_value(40)
        self._scan(dialog)
        group = dialog.columns[0]
        self.assertEqual(
            dialog.store.get_value(dialog.rows[self.cites["Smith"]], group.image),
            "file",
        )
        # Only with an image found: the citations Fetch Images would get.
        with_image = {i.handle for i in dialog.items.values() if dialog.image_found(i)}
        self.assertIn(self.cites["Smith"], with_image)
        dialog.image_only_check.set_active(True)
        self.assertEqual(len(dialog.filter_model), len(with_image))
        self.assertLess(len(with_image), len(dialog.items))
        dialog.image_only_check.set_active(False)
        picture = os.path.join(self.tmp.name, "page.png")
        try:
            from PIL import Image

            Image.new("RGB", (40, 30), (200, 10, 10)).save(picture)
        except ImportError:
            with open(picture, "wb") as handle:
                handle.write(b"png")

        def fake_download(url: str, folder: str, stem: str, cancel: Any = None) -> str:
            """Copy the picture instead of downloading."""
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, stem + ".png")
            shutil.copy(picture, path)
            return path

        files, links, failed = dialog.fetch_images(FakeMeter, fake_download)
        self.assertEqual((files, links, failed), (1, 0, 0))
        self.assertIsNotNone(self.baseline.baseline)
        self.assertIn("(1)", dialog.btn_review.get_label())
        # Fetching again finds nothing new.
        self.assertEqual(dialog.fetch_images(FakeMeter, fake_download), (0, 0, 0))

        from gramps.gui.gwizard.gwizard_filemerge_imagereview import (
            RESPONSE_ATTACH,
            ImageReviewDialog,
        )

        review = ImageReviewDialog(self.db, self.staging, dialog.items, parent=dialog)
        self.addCleanup(review.destroy)
        staged = self.staging.pending()[0]
        review.show_item(staged, 1, 1)
        smith = dialog.items[self.cites["Smith"]]
        self.assertEqual(
            review.target_combo.get_active_id(), smith.missing_media[0].handle
        )
        self.assertTrue(review.act(RESPONSE_ATTACH))
        self.assertEqual(review.changed, {self.cites["Smith"]})
        dialog.refresh_citation(self.cites["Smith"])
        self.assertNotEqual(dialog.items[self.cites["Smith"]].gap, GAP_DANGLING)
        media = self.db.get_media_from_handle(smith.missing_media[0].handle)
        self.assertTrue(os.path.isfile(os.path.join(self.base, media.get_path())))
        self.assertIn("Missing image files: 1 → 0", dialog.progress_text())
        self.assertIn("Papers: 0 → 1", dialog.progress_text())

    def test_images_left_in_staging_can_be_moved(self) -> None:
        """The button shows only while attached images are in staging."""
        dialog = self._dialog()
        self.assertFalse(dialog.btn_stranded.get_visible())
        assert self.staging.folder
        os.makedirs(self.staging.folder, exist_ok=True)
        path = os.path.join(self.staging.folder, "abc.png")
        with open(path, "wb") as handle:
            handle.write(b"png")
        with DbTxn("stranded", self.db) as trans:
            media = Media()
            media.set_path(path)
            media.set_description("Portrait")
            self.db.add_media(media, trans)
        dialog._refresh_review_button()
        self.assertTrue(dialog.btn_stranded.get_visible())
        self.assertIn("(1)", dialog.btn_stranded.get_label())
        dialog.cb_move_stranded(None)
        self.assertFalse(dialog.btn_stranded.get_visible())
        self.assertIn("Moved 1", dialog.status_label.get_text())
        moved = self.db.get_media_from_handle(media.get_handle())
        self.assertTrue(os.path.isfile(os.path.join(self.base, moved.get_path())))

    def test_link_only(self) -> None:
        """A link-only archive stages a link, recorded on the citation."""
        dialog = self._dialog()
        dialog.threshold_spin.set_value(40)
        dialog.policy.set_mode("loc", DOWNLOAD_LINK)
        self._scan(dialog)
        self.assertEqual(
            dialog.store.get_value(
                dialog.rows[self.cites["Smith"]], dialog.columns[0].image
            ),
            "link",
        )
        files, links, _failed = dialog.fetch_images(FakeMeter, None)
        self.assertEqual((files, links), (0, 1))
        staged = self.staging.pending()[0]
        self.assertEqual(staged.kind, KIND_LINK)
        from gramps.gui.gwizard.gwizard_filemerge_imagereview import (
            RESPONSE_ATTACH,
            ImageReviewDialog,
        )

        review = ImageReviewDialog(self.db, self.staging, dialog.items, parent=dialog)
        self.addCleanup(review.destroy)
        review.show_item(staged, 1, 1)
        self.assertTrue(review.act(RESPONSE_ATTACH))
        citation = self.db.get_citation_from_handle(self.cites["Smith"])
        values = {
            str(a.get_type()): a.get_value() for a in citation.get_attribute_list()
        }
        self.assertEqual(values["GWizard Image URL"], "https://example.org/P1.png")


if __name__ == "__main__":
    unittest.main()
