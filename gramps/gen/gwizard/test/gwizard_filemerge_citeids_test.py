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
Unit tests for the Multi-Archive Citation Scan's gaps, record identifiers,
record types and routing (gwizard_filemerge_citeids), and how the scan
engine fills them in (gwizard_filemerge_citationscan.read_citation).
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.txn import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.types import CitationHandle
from gramps.gen.gwizard.gwizard_filemerge_citationscan import (
    MEDIA_MISSING,
    NO_MEDIA,
    RECORD_NO_MEDIA,
    CitationItem,
    CitationSource,
    read_citation,
)
from gramps.gen.gwizard.gwizard_filemerge_citeids import (
    GAP_BARE,
    GAP_DANGLING,
    GAP_NONE,
    GAP_THIN,
    ID_ANCESTRY,
    ID_BILLIONGRAVES,
    ID_DPLA,
    ID_EUROPEANA,
    ID_FINDAGRAVE,
    ID_FS_IMAGE,
    ID_FS_PERSON,
    ID_FS_RECORD,
    ID_GENI,
    ID_IA,
    ID_LOC_PAGE,
    ID_LOC_TITLE,
    ID_NARA,
    ID_WIKITREE,
    ROUTE_MAYBE,
    ROUTE_NO,
    ROUTE_YES,
    TYPE_BOOK,
    TYPE_CEMETERY,
    TYPE_CENSUS,
    TYPE_LAND,
    TYPE_MILITARY,
    TYPE_NEWSPAPER,
    TYPE_OTHER,
    TYPE_VITAL,
    TYPE_TREE,
    citation_record_type,
    cited_keys,
    extract_ids,
    file_folder,
    file_name,
    gap_kind,
    name_date,
    record_type,
    route,
    text_date,
)
from gramps.gen.lib import Attribute, Citation, Media, MediaRef, Note, Source


def _kinds(text: str) -> dict[str, str]:
    """Return {kind: key} of the identifiers in a text."""
    return {rid.kind: rid.key for rid in extract_ids(text)}


# ------------------------------------------------------------
#
# GapTest
#
# ------------------------------------------------------------
class GapTest(unittest.TestCase):
    """gap_kind."""

    def test_gaps(self) -> None:
        """Missing file, no image, thin, none."""
        self.assertEqual(gap_kind(["media_missing", "no_page"], 1), GAP_DANGLING)
        self.assertEqual(gap_kind(["no_media", "no_page"], 0), GAP_BARE)
        self.assertEqual(gap_kind(["record_no_media"], 0), GAP_BARE)
        self.assertEqual(gap_kind(["no_date"], 1), GAP_THIN)
        self.assertEqual(gap_kind(["no_note", "source_no_repo"], 1), GAP_NONE)
        # No image, but "no image" was waived (an online tree profile).
        self.assertEqual(gap_kind(["no_page"], 0), GAP_THIN)


# ------------------------------------------------------------
#
# ExtractIdsTest
#
# ------------------------------------------------------------
class ExtractIdsTest(unittest.TestCase):
    """extract_ids."""

    def test_familysearch(self) -> None:
        """Record, image and tree person ARKs and tree URLs."""
        kinds = _kinds(
            "https://www.familysearch.org/ark:/61903/1:1:MZ8V-Y3K and "
            "ark:/61903/3:1:33SQ-GYB3-9Q2 and "
            "https://www.familysearch.org/tree/person/details/KWCB-1PQ"
        )
        self.assertEqual(kinds[ID_FS_RECORD], "ark:/61903/1:1:MZ8V-Y3K")
        self.assertEqual(kinds[ID_FS_IMAGE], "ark:/61903/3:1:33SQ-GYB3-9Q2")
        self.assertEqual(kinds[ID_FS_PERSON], "KWCB-1PQ")

    def test_familysearch_tree_citation(self) -> None:
        """FamilySearch's own tree citations name the person in words."""
        page = "entry for John Smith, person ID KWQS-BBZ."
        self.assertEqual(_kinds(page)[ID_FS_PERSON], "KWQS-BBZ")
        self.assertNotIn(ID_FS_PERSON, _kinds("Ancestry person ID 123456789"))

    def test_nara(self) -> None:
        """Catalog URLs and NAID mentions."""
        self.assertEqual(_kinds("catalog.archives.gov/id/300392")[ID_NARA], "300392")
        self.assertEqual(_kinds("NAID: 4713898, page 3")[ID_NARA], "4713898")
        self.assertNotIn(ID_NARA, _kinds("page 300392"))

    def test_chronicling_america(self) -> None:
        """A page URL is a page; a bare LCCN is a title."""
        found = extract_ids(
            "https://chroniclingamerica.loc.gov/lccn/sn84026749/1898-03-12/ed-1/seq-4/"
        )
        self.assertEqual([r.kind for r in found], [ID_LOC_PAGE])
        self.assertIn("seq-4", found[0].key)
        self.assertEqual(_kinds("LCCN sn 84026749")[ID_LOC_TITLE], "sn84026749")
        found = extract_ids(
            "https://www.loc.gov/resource/sn84026749/1898-03-12/ed-1/?sp=4"
        )
        self.assertEqual(found[0].kind, ID_LOC_PAGE)

    def test_other_sites(self) -> None:
        """IA, DPLA, Europeana, WikiTree, Geni, Find a Grave, BillionGraves, Ancestry."""
        kinds = _kinds(
            "https://archive.org/details/historyofsmithfa00smit "
            "https://dp.la/item/0123456789abcdef0123456789abcdef "
            "https://www.europeana.eu/en/item/2021672/resource_document_123 "
            "https://www.wikitree.com/wiki/Smith-1234 "
            "https://www.geni.com/people/John-Smith/6000000012345678 "
            "https://www.findagrave.com/memorial/12345678/john-smith "
            "https://billiongraves.com/grave/John-Smith/87654321 "
            "https://search.ancestry.com/cgi-bin/sse.dll?dbid=2442&h=12345"
        )
        self.assertEqual(kinds[ID_IA], "historyofsmithfa00smit")
        self.assertEqual(kinds[ID_DPLA], "0123456789abcdef0123456789abcdef")
        self.assertEqual(kinds[ID_EUROPEANA], "/2021672/resource_document_123")
        self.assertEqual(kinds[ID_WIKITREE], "Smith-1234")
        self.assertEqual(kinds[ID_GENI], "6000000012345678")
        self.assertEqual(kinds[ID_FINDAGRAVE], "12345678")
        self.assertEqual(kinds[ID_BILLIONGRAVES], "87654321")
        self.assertEqual(kinds[ID_ANCESTRY], "2442:12345")

    def test_cemetery_sources_and_routing(self) -> None:
        """Find a Grave and BillionGraves route to FamilySearch and cemetery type."""
        bg_urls = (
            "https://billiongraves.com/grave/Jane-Doe/11223344",
            "https://billiongraves.com/record/556677",
            "https://billiongraves.com/cemetery-record/9988",
            "BillionGraves record # 445566",
        )
        for text in bg_urls:
            found = extract_ids(text)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].kind, ID_BILLIONGRAVES)
            self.assertEqual(found[0].source_id, "familysearch")
            self.assertEqual(record_type(text, found), TYPE_CEMETERY)

        fg_found = extract_ids("https://www.findagrave.com/memorial/12345678")
        self.assertEqual(fg_found[0].source_id, "familysearch")
        self.assertEqual(record_type("", fg_found), TYPE_CEMETERY)
        self.assertEqual(route(TYPE_CEMETERY, "familysearch", fg_found), ROUTE_YES)
        self.assertEqual(route(TYPE_CEMETERY, "familysearch", found), ROUTE_YES)

    def test_ancestry_apid(self) -> None:
        """A GEDCOM _APID gives collection and record."""
        self.assertEqual(_kinds("_APID 1,7884::1234567")[ID_ANCESTRY], "7884:1234567")

    def test_no_repeats(self) -> None:
        """The same record twice is listed once."""
        found = extract_ids("NAID 123456; catalog.archives.gov/id/123456")
        self.assertEqual(len(found), 1)

    def test_cited_keys(self) -> None:
        """Only kinds a source's adapter treats as cited, per source."""
        keys = cited_keys(
            extract_ids("NAID 123456 ark:/61903/1:1:MZ8V-Y3K wikitree.com/wiki/Smith-1")
        )
        self.assertEqual(keys, {"nara": ["123456"], "wikitree": ["Smith-1"]})


# ------------------------------------------------------------
#
# FileNameTest
#
# ------------------------------------------------------------
class FileNameTest(unittest.TestCase):
    """file_name, file_folder, name_date."""

    def test_windows_paths(self) -> None:
        """A path from another computer."""
        path = r"\Users\someone\Documents\Tree Media\Sun_1843-05-01_2 (1).pdf"
        self.assertEqual(file_name(path), "Sun_1843-05-01_2 (1).pdf")
        self.assertEqual(file_folder(path), r"\Users\someone\Documents\Tree Media")
        self.assertEqual(name_date(path), "1843-05-01")
        self.assertEqual(name_date("Obituary 1898.jpg"), "")
        self.assertEqual(name_date("1898-13-45"), "")


# ------------------------------------------------------------
#
# RecordTypeTest
#
# ------------------------------------------------------------
class RecordTypeTest(unittest.TestCase):
    """record_type and route."""

    def test_types(self) -> None:
        """Typical titles and file names."""
        self.assertEqual(record_type("1910 United States Federal Census"), TYPE_CENSUS)
        self.assertEqual(
            record_type(
                "Index to Compiled Service Records of Volunteer Union Soldiers"
            ),
            TYPE_MILITARY,
        )
        self.assertEqual(record_type("John Smith Obituary 1898"), TYPE_NEWSPAPER)
        self.assertEqual(record_type("Sun_1843-05-01_2.pdf"), TYPE_NEWSPAPER)
        self.assertEqual(
            record_type("Marriage Certificate John Smith & Mary Jones"), TYPE_VITAL
        )
        self.assertEqual(record_type("John Smith Death Certificate 1898"), TYPE_VITAL)
        self.assertEqual(record_type("Family Stories of the Smiths"), TYPE_BOOK)
        self.assertEqual(record_type("Probate file of John Smith"), TYPE_LAND)
        self.assertEqual(record_type("Some letter"), TYPE_OTHER)
        self.assertEqual(record_type("", extract_ids("dbid=2442&h=99")), TYPE_CENSUS)

    def test_route(self) -> None:
        """Routing table, unknown types and named records."""
        self.assertEqual(route(TYPE_NEWSPAPER, "loc"), ROUTE_YES)
        self.assertEqual(route(TYPE_NEWSPAPER, "wikitree"), ROUTE_NO)
        self.assertEqual(route(TYPE_OTHER, "wikitree"), ROUTE_MAYBE)
        ids = extract_ids("NAID 123456")
        self.assertEqual(route(TYPE_NEWSPAPER, "nara", ids), ROUTE_YES)


# ------------------------------------------------------------
#
# TextDateTest
#
# ------------------------------------------------------------
class TextDateTest(unittest.TestCase):
    """text_date and citation_record_type."""

    def test_dates_in_text(self) -> None:
        """Labelled years, written dates and census titles; not ranges."""
        self.assertEqual(
            text_date("Publication Date: 26/ Apr/ 1898; Place: X"), "1898-04-26"
        )
        self.assertEqual(
            text_date("Place: Santa Clara; Date: 31 Jul 1994"), "1994-07-31"
        )
        self.assertEqual(text_date("Year: 1870; Census Place: Springfield"), "1870")
        self.assertEqual(text_date("", "1880 United States Federal Census"), "1880")
        self.assertEqual(
            text_date("", "Pennsylvania, U.S., Death Certificates, 1906-1967"), ""
        )
        self.assertEqual(text_date("", "U.S., Obituary Collection, 1930-Current"), "")
        self.assertEqual(text_date("Records, 1773 - 2007; Ca. 1949-Ca. 1949"), "")
        self.assertEqual(text_date("Draft Cards, 10/16/1940-03/31/1947; Box: 277"), "")
        # The page wins over the source title.
        self.assertEqual(
            text_date("Year: 1871", "1870 United States Federal Census"), "1871"
        )

    def test_type_ignores_folders(self) -> None:
        """A shared tree's folder name does not make every record a tree."""
        paths = [r"\Users\x\Smith Family Tree\Media\census_1880.jpg"]
        self.assertEqual(
            citation_record_type("1880 United States Federal Census", "", paths),
            TYPE_CENSUS,
        )
        self.assertEqual(citation_record_type("Papers", "", paths), TYPE_CENSUS)
        self.assertEqual(
            citation_record_type("FamilySearch Family Tree", "", []), TYPE_TREE
        )


# ------------------------------------------------------------
#
# _NaraLike
#
# ------------------------------------------------------------
class _NaraLike(CitationSource):
    """An adapter whose own keys are NAID attributes."""

    source_id = "nara"

    def record_keys(self, db: Any, citation: Citation) -> list[str]:
        """The NAID attributes."""
        return [
            str(a.get_value())
            for a in citation.get_attribute_list()
            if str(a.get_type()) == "NAID"
        ]


# ------------------------------------------------------------
#
# ReadCitationTest
#
# ------------------------------------------------------------
class ReadCitationTest(unittest.TestCase):
    """read_citation fills in the gap, identifiers and type."""

    def setUp(self) -> None:
        """A tree with a base media folder."""
        self.tmp = tempfile.TemporaryDirectory()
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        self.db.set_mediapath(self.tmp.name)

    def tearDown(self) -> None:
        """Close the tree."""
        self.db.close()
        self.tmp.cleanup()

    def _citation(
        self, page: str, title: str = "Records", media: Sequence[str] = ()
    ) -> CitationHandle:
        """Add a citation with a source and images at ``media`` paths."""
        with DbTxn("test", self.db) as trans:
            source = Source()
            source.set_title(title)
            self.db.add_source(source, trans)
            citation = Citation()
            citation.set_reference_handle(source.get_handle())
            citation.set_page(page)
            for path in media:
                obj = Media()
                obj.set_path(path)
                obj.set_description(os.path.splitext(os.path.basename(path))[0])
                self.db.add_media(obj, trans)
                ref = MediaRef()
                ref.set_reference_handle(obj.get_handle())
                citation.add_media_reference(ref)
            self.db.add_citation(citation, trans)
        return CitationHandle(citation.get_handle())

    def _read(
        self,
        handle: CitationHandle,
        adapters: Mapping[str, CitationSource] | None = None,
    ) -> CitationItem:
        """Read a citation that is in the tree."""
        item = read_citation(self.db, handle, adapters)
        assert item is not None
        return item

    def test_dangling(self) -> None:
        """A missing file from another computer is listed, with its type."""
        handle = self._citation(
            "", "Family papers", [r"\Users\x\Media\John Smith Obituary 1898.jpg"]
        )
        item = self._read(handle)
        self.assertEqual(item.gap, GAP_DANGLING)
        self.assertEqual(len(item.missing_media), 1)
        self.assertIn("Obituary", item.missing_media[0].description)
        self.assertEqual(item.record_type, TYPE_NEWSPAPER)
        self.assertIn(MEDIA_MISSING, [i.code for i in item.issues])

    def test_text_date_used(self) -> None:
        """An empty date is read from the page, shown in brackets."""
        handle = self._citation(
            "The Daily Herald; Publication Date: 26/ Apr/ 1898; URL", "Obituary Index"
        )
        item = read_citation(self.db, handle)
        assert item is not None
        self.assertEqual(item.year, 1898)
        self.assertEqual(item.text_date, "1898-04-26")
        self.assertEqual(item.date_text, "(1898-04-26)")
        self.assertIn("1898-04-26", " ".join(i.text for i in item.issues))

    def test_shared_tree_folder(self) -> None:
        """Missing files in a "Family Tree" folder keep their record type."""
        handle = self._citation(
            "",
            "1880 United States Federal Census",
            [r"\Users\x\Smith Family Tree\a.jpg"],
        )
        item = read_citation(self.db, handle)
        assert item is not None
        self.assertEqual(item.record_type, TYPE_CENSUS)

    def test_present_file(self) -> None:
        """An image whose file is there is not a gap."""
        path = os.path.join(self.tmp.name, "census.png")
        with open(path, "wb") as out:
            out.write(b"x")
        handle = self._citation("Sheet 4, line 12", "1910 Census", ["census.png"])
        item = self._read(handle)
        self.assertEqual(item.missing_media, [])
        self.assertNotEqual(item.gap, GAP_DANGLING)

    def test_ids_join_adapter_keys(self) -> None:
        """A NAID in the page counts as cited for the NARA adapter."""
        handle = self._citation("NAID 7654321, frame 3")
        citation = self.db.get_citation_from_handle(handle)
        attribute = Attribute()
        attribute.set_type("NAID")
        attribute.set_value("111")
        citation.add_attribute(attribute)
        with DbTxn("test", self.db) as trans:
            self.db.commit_citation(citation, trans)
        item = self._read(handle, {"nara": _NaraLike()})
        self.assertEqual(item.record_keys["nara"], ["111", "7654321"])
        self.assertEqual(item.gap, GAP_BARE)

    def test_named_record_without_source(self) -> None:
        """An Ancestry record in a note: "record has an image" replaces "no image"."""
        handle = self._citation("Sheet 3")
        citation = self.db.get_citation_from_handle(handle)
        with DbTxn("test", self.db) as trans:
            note = Note()
            note.set("https://search.ancestry.com/cgi-bin/sse.dll?dbid=7884&h=5555")
            self.db.add_note(note, trans)
            citation.add_note(note.get_handle())
            self.db.commit_citation(citation, trans)
        item = self._read(handle)
        codes = [i.code for i in item.issues]
        self.assertIn(RECORD_NO_MEDIA, codes)
        self.assertNotIn(NO_MEDIA, codes)
        self.assertEqual(item.record_type, TYPE_CENSUS)
        self.assertEqual([r.kind for r in item.ids], [ID_ANCESTRY])

    def test_tree_profile_is_not_a_record(self) -> None:
        """A WikiTree profile alone does not claim the record has an image."""
        handle = self._citation("https://www.wikitree.com/wiki/Smith-12")
        item = self._read(handle)
        self.assertNotIn(RECORD_NO_MEDIA, [i.code for i in item.issues])


if __name__ == "__main__":
    unittest.main()
