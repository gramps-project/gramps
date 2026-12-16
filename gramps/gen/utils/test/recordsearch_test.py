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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Fictional provider contracts and private citation transactions."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import Any
import unittest
from unittest.mock import DEFAULT, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.lib import (
    ChildRef,
    ChildRefType,
    Date,
    Event as LifeEvent,
    EventRef,
    EventType,
    Family,
    Person,
)
from gramps.gen.utils.familyecho import EchoPreview, request_view
from gramps.gen.utils.gedbas import (
    GedbasFile,
    GedbasPreview,
    GedbasUpload,
    account_id,
    gedbas_files,
    publish_gedbas,
)
from gramps.gen.types import CitationHandle, PersonHandle
from gramps.gen.utils import recordsearch
from gramps.gen.utils.hints import (
    HintFact,
    HintHistory,
    HintRecord,
    HintSettings,
    assess_hint,
)
from gramps.gen.utils.recordsearch import (
    ArchiveDirectory,
    CatalogueKey,
    FreeBMDIndex,
    GedcomBranch,
    GedcomSearch,
    SearchQuery,
    TranscriptionBrowse,
    TranscriptionLevel,
    WikiRelatives,
    load_participants,
    parse_page,
    parse_participants,
    search_records,
)
from gramps.gen.utils.research import SearchReview


def gedbas_record() -> dict[str, Any]:
    """Return a fictional owned publication with a complete revision."""
    return {
        "id": 42,
        "title": "Fictional names",
        "description": "Fictional branch",
        "last_updated": "2025-03-14T10:20:30+10:30",
        "number_of_persons": 3,
        "number_of_families": 1,
        "views": 500,
        "status": "ONLINE",
    }


def gedbas_key(digit: str = "0") -> str:
    """Use a synthetic UUID with no account or external authority."""
    return "-".join(digit * length for length in (8, 4, 4, 4, 12))


def gedcom_clue_file() -> str:
    """Keep decisive and excluded fictional clues beyond the first review page."""
    people = "".join(
        f"0 @I{number}@ INDI\n1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1800\n"
        for number in range(50)
    )
    return (
        "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
        + people
        + "0 @Y@ INDI\n1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1810\n"
        "0 @R@ INDI\n1 NAME Local-only /Fictionalzz/\n1 DEAT\n2 DATE 1800\n1 FAMC @F@\n"
        "0 @A@ INDI\n1 NAME Local-only /Fictionalzz/\n1 NAME Recorded /Aliaszz/\n1 DEAT\n2 DATE 1800\n"
        "0 @B@ INDI\n1 NAME Local-only /Fictionalzz/\n1 NAME Recorded /Aliaszz/\n1 DEAT\n2 DATE 1810\n1 FAMC @F@\n"
        "0 @O@ INDI\n1 NAME Other /Spellingzz/\n1 DEAT\n2 DATE 1810\n1 FAMC @F@\n"
        "0 @Z@ INDI\n1 NAME Restricted /Fictionalzz/\n1 DEAT\n2 DATE 1810\n1 FAMC @F@\n1 RESN privacy\n"
        "0 @D@ INDI\n1 NAME Disputed /Fictionalzz/\n1 DEAT\n2 DATE 1810\n1 FAMC @F@\n2 STAT DISPROVEN\n"
        "0 @P@ INDI\n1 NAME Maë /Examplezz/\n1 FAMS @F@\n1 DEAT\n2 DATE 1780\n"
        "0 @F@ FAM\n1 WIFE @P@\n1 CHIL @R@\n1 CHIL @B@\n1 CHIL @O@\n1 CHIL @Z@\n1 CHIL @D@\n0 TRLR\n"
    )


def transcription_document() -> dict[str, Any]:
    """Return a fictional page with text, mixed line endings and unrelated URLs."""
    return {
        "id": "NL-Test_1.23_04",
        "uri": "https://www.openarchieven.nl/transcripties/toon/NL-Test_1.23_04",
        "source_archive": {"archive_code": "zz", "name": "Fictional archive"},
        "archive_number": {"nr": "1.23", "title": "Imaginary register"},
        "inventory_number": {"nr": "005", "title": "Imaginary inventory"},
        "page": "4",
        "project": "Fictional project",
        "source_url": "https://example.invalid/scan",
        "thumb_url": "https://example.invalid/image",
        "transcript": "Fictionalzz <b>words</b>\r\nSecond line\t& words\nŁódź",
    }


def profile() -> dict[str, Any]:
    """Return independent copies of an entirely fictional catalogue entry."""
    return {
        "Id": 900001,
        "Name": "Fictionalzz-91",
        "Privacy": 60,
        "IsLiving": 0,
        "IsRedirect": 0,
        "FirstName": "Quintus",
        "LastNameAtBirth": "Fictionalzz",
        "BirthDate": "1818-00-00",
        "DeathDate": "1892-10-01",
        "BirthLocation": "Imaginary Vale",
        "DataStatus": {"BirthDate": "before", "DeathDate": "certain"},
    }


def wiki(*records: dict[str, Any]) -> list[dict[str, Any]]:
    """Wrap fictional records in the public search response envelope."""
    return [{"matches": list(records), "status": 0, "start": 0, "total": len(records)}]


def relatives(group: str, members: object) -> list[dict[str, Any]]:
    """Wrap a single fictional profile in the nested getRelatives envelope."""
    person = profile()
    person[group] = members
    item = {
        "key": person["Name"],
        "user_name": person["Name"],
        "user_id": person["Id"],
        "person": person,
    }
    return [{"items": [item], "status": 0}]


def gallica_page(count: int = 1, offset: int = 0, total: int = 1) -> bytes:
    """Return an SRU response with fictional titles and document IDs."""
    records = "".join(f"""<srw:record><srw:recordPacking>xml</srw:recordPacking>
        <srw:recordData><oai:dc>
        <dc:title>École &amp; registre {index}</dc:title>
        <dc:creator>Fictionalzz</dc:creator><dc:date>1873</dc:date>
        <dc:identifier>http://gallica.bnf.fr/ark:/12148/zz{index:05}</dc:identifier>
        </oai:dc></srw:recordData>
        <srw:recordPosition>{index}</srw:recordPosition>
        <srw:extraRecordData><link>https://invalid.example/</link></srw:extraRecordData>
        </srw:record>""" for index in range(offset + 1, offset + count + 1))
    return f"""<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/"
        xmlns:oai="http://www.openarchives.org/OAI/2.0/oai_dc/"
        xmlns:dc="http://purl.org/dc/elements/1.1/">
        <srw:version>1.2</srw:version><srw:numberOfRecords>{total}</srw:numberOfRecords>
        <srw:records>{records}</srw:records>
        <srw:nextRecordPosition>{offset + count + 1}</srw:nextRecordPosition>
        </srw:searchRetrieveResponse>""".encode()


def portal_page(method: str, offset: int = 0) -> dict[str, Any]:
    """Build a fictional v5 authority or archival description page."""
    common = {"id": "zz-101", "repository": "Fictionalzz Archive"}
    if method == "ape_names":
        key = "eacSearchResults"
        row = {
            **common,
            "nameEntries": ["Zoë Fictionalzz", "Z. Fictionalzz", "Zoë Fictionalzz"],
            "entityType": "person",
            "recordId": "AUTH-7",
            "existDates": "1890–1950",
            "nameEntriesWithHighlighting": ["<em>ignored</em>"],
        }
    else:
        key = "eadSearchResults"
        row = {
            **common,
            "unitTitle": "Fictionalzz family registers",
            "unitDate": "1850–1910",
            "unitId": "BOX-82",
            "docType": "Descriptive Unit",
            "scopeContent": "Not part of this citation",
        }
    return {
        "totalResults": offset + 1,
        "totalPages": 1 + offset // 10,
        "startIndex": offset,
        key: [row],
        "facetFields": {},
        "facetDateFields": {},
    }


def dpla_page() -> dict[str, Any]:
    """Build a fictional projected DPLA item, not a personal assertion."""
    row = {
        "id": "0123456789abcdef" * 2,
        "sourceResource.title": ["Fictionalzz · School register"],
        "dataProvider": {"name": "Imaginary Library"},
    }
    return {"count": 1, "start": 1, "limit": 10, "docs": [row]}


def newspaper_page(count: int = 1) -> dict[str, Any]:
    """Return a fictional issue with a misleading next URL that must be ignored."""
    rows = [
        {
            "id": str(700 + index),
            "heading": "Imaginary wedding announcement",
            "date": "1891-05-08",
            "title": {"title": "The Fictional Gazette"},
        }
        for index in range(count)
    ]
    records = {
        "total": count,
        "s": "*",
        "next": "https://invalid.example/never-follow",
        "article": rows,
    }
    return {"category": [{"code": "newspaper", "records": records}]}


def archive_document() -> dict[str, Any]:
    """Provide a fictional witness and subject in reversed relationship order."""
    return {
        "Source": {
            "RecordGUID": "{EXAMPLE-1}",
            "SourceReference": {"InstitutionName": "Fictional Register"},
            "SourceDigitalOriginal": "https://not-an-approved-host.invalid/",
        },
        "Event": {
            "@eid": "Event1",
            "EventType": "Birth",
            "EventDate": {"LiteralDate": "5 August 1860"},
            "EventPlace": {"Place": "Fictional Crossing"},
        },
        "Person": [
            {
                "@pid": "Person2",
                "PersonName": {"PersonNameFirstName": "Witness"},
                "BirthPlace": {"Place": "Elsewhere"},
                "Profession": "Printer",
            },
            {
                "@pid": "Person1",
                "PersonName": {
                    "PersonNameFirstName": "Quintus",
                    "PersonNameLastName": "Fictionalzz",
                },
            },
            {"@pid": "Person3"},
        ],
        "RelationEP": [
            {
                "PersonKeyRef": "Person1",
                "EventKeyRef": "Event1",
                "RelationType": "Child",
            },
            {
                "PersonKeyRef": "Person2",
                "EventKeyRef": "Event1",
                "RelationType": "Witness",
            },
        ],
    }


# -------------------------------------------------------------------------
# RecordContractTest
# -------------------------------------------------------------------------
class RecordContractTest(unittest.TestCase):
    """Ensure catalogue responses cannot invent facts or disclose local metadata."""

    def test_gedcom_clues_require_the_same_record_across_pages(self) -> None:
        """Find a later lead without joining separate namesakes or trusting aliases twice."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            path.write_text(gedcom_clue_file(), encoding="utf-8-sig")
            local = HintRecord(
                "Gramps",
                "fictional",
                names=("Local-only Fictionalzz", "Recorded Aliaszz"),
                facts=(HintFact("death:date", "1810", (1810, 1810)),),
                relatives=(("father", "MAE\u0308 Examplezz"),),
            )
            clues = recordsearch.GedcomClues.capture(
                local, HintSettings(mode="standard")
            )
            query = GedcomSearch(path, "", local.names, clues)
            page = query.load(Event())
            self.assertEqual(page.total, 54)
            self.assertEqual(len(page.hits), 50)
            index = page.gedcom
            assert index is not None
            group = recordsearch.GedcomGroup
            self.assertNotIn("Fictionalzz", repr(index))
            self.assertNotIn("Examplezz", repr(clues))
            for scope, titles in (
                (group.YEAR, ["@Y@", "@B@"]),
                (group.FAMILY, ["@R@", "@B@"]),
                (group.BOTH, ["@B@"]),
                (group.OTHER, ["@O@"]),
            ):
                section = index.select(scope).load(0, Event())
                self.assertEqual([item.title for item in section.hits], titles)
                assert section.gedcom is not None
                self.assertEqual(section.gedcom.select(group.NAMES), index)
            other = index.select(group.OTHER).load(0, Event()).hits[0]
            self.assertEqual(
                assess_hint(local, other.record, HintSettings(mode="standard"))[
                    "outcome"
                ],
                "possible",
            )
            self.assertEqual(
                index.select(group.BOTH).load(0, Event()).hits[0].record,
                index.load(50, Event()).hits[-1].record,
            )
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                index.select(group.OTHER).load(0, cancelled)
            path.write_text(
                gedcom_clue_file().replace("@Y@", "@Changed@"), encoding="utf-8"
            )
            with self.assertRaises(ValidationError):
                index.select(group.BOTH).load(0, Event())

    def test_chart_discovery_reuses_screened_offsets(self) -> None:
        """Match the file picker without reparsing the tree or forwarding local names."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            path.write_text(gedcom_clue_file(), encoding="utf-8-sig")
            branch = GedcomBranch.load(path, Event())
            local = HintRecord(
                "Gramps",
                "fictional",
                names=("Local-only Fictionalzz", "Recorded Aliaszz"),
                facts=(HintFact("death:date", "1810", (1810, 1810)),),
                relatives=(("father", "Maë Examplezz"),),
            )
            settings = HintSettings(mode="standard")
            for names, options in (
                (local.names, settings),
                (("Other namezz",), settings),
                (local.names, replace(settings, dates=False)),
                (local.names, replace(settings, relatives=False)),
                (("Other namezz",), replace(settings, relatives=False)),
            ):
                clues = recordsearch.GedcomClues.capture(local, options)
                assert clues is not None
                expected = GedcomSearch(path, "", names, clues).load(Event())
                query = branch.shortlist(names, clues)
                self.assertNotIn("Fictionalzz", repr(query))
                self.assertNotIn("Examplezz", repr(query))
                with patch.object(GedcomSearch, "_people", side_effect=AssertionError):
                    page = query.load(Event())
                self.assertEqual(replace(page, hits=()), replace(expected, hits=()))
                for hit, original in zip(page.hits, expected.hits, strict=True):
                    self.assertEqual(
                        replace(hit, retrieved=original.retrieved), original
                    )
                self.assertEqual(page.gedcom, expected.gedcom)
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                query.load(cancelled)
            with self.assertRaises(ValidationError):
                branch.shortlist(("  ",), query.clues)
            path.write_text(
                gedcom_clue_file().replace("1810", "1808"), encoding="utf-8"
            )
            with self.assertRaises(ValidationError):
                query.load(Event())

    def test_gedcom_clues_do_not_widen_typed_or_disabled_searches(self) -> None:
        """Roles, year ambiguity and explicit search terms constrain whole-file leads."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            path.write_text(gedcom_clue_file(), encoding="utf-8")
            death = HintFact("death:date", "1810", (1810, 1810))
            local = HintRecord(
                "Gramps",
                "fictional",
                names=("No such name",),
                facts=(death,),
                relatives=(("parent", "Maë Examplezz"),),
            )
            settings = HintSettings(mode="standard")
            clues = recordsearch.GedcomClues.capture(local, settings)
            page = GedcomSearch(path, "", local.names, clues).load(Event())
            self.assertEqual(page.total, 0)
            self.assertFalse(page.hits)
            assert page.gedcom is not None
            group = recordsearch.GedcomGroup
            variants = page.gedcom.select(group.OTHER)
            self.assertEqual(
                [item.title for item in variants.load(0, Event()).hits], ["@B@", "@O@"]
            )
            self.assertEqual(variants.select(group.NAMES).load(0, Event()).total, 0)
            with self.assertRaises(ValidationError):
                page.gedcom.select(group.YEAR)
            typed = GedcomSearch(path, "no such", local.names, clues).load(Event())
            self.assertIsNone(typed.gedcom)
            self.assertFalse(typed.hits)
            for policy, reference in (
                (HintSettings(mode="off"), local),
                (HintSettings(mode="basic"), local),
                (HintSettings(mode="standard", dates=False), local),
                (HintSettings(mode="standard", relatives=False), local),
                (settings, replace(local, relatives=(("child", "Maë Examplezz"),))),
                (settings, replace(local, facts=(death, HintFact("death:date", "?")))),
                (
                    settings,
                    replace(
                        local, facts=(HintFact("birth:date", "1810", (1810, 1810)),)
                    ),
                ),
            ):
                query = GedcomSearch(
                    path,
                    "",
                    reference.names,
                    recordsearch.GedcomClues.capture(reference, policy),
                )
                self.assertIsNone(query.load(Event()).gedcom)

    def test_gedcom_family_context_across_pages_and_branch(self) -> None:
        """Compare only reciprocal links between screened people in the same file."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            people = "".join(
                f"0 @I{number}@ INDI\n1 NAME River /Example/\n1 DEAT\n2 DATE 1901\n"
                for number in range(50)
            )
            data = (
                (
                    "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
                    "0 @F1@ FAM\n1 HUSB @P@\n1 CHIL @I@\n"
                    "0 @P@ INDI\n1 NAME Maë /Example/\n1 FAMS @F1@\n1 DEAT\n2 DATE 1880\n"
                    + people
                    + "0 @I@ INDI\n1 NAME River /Example/\n1 FAMC @F1@\n1 FAMS @F2@\n1 DEAT\n2 DATE 1910\n"
                    "0 @F2@ FAM\n1 WIFE @I@\n1 HUSB @S@\n1 CHIL @C@\n"
                    "0 @C@ INDI\n1 NAME Sky /Example/\n1 FAMC @F2@\n1 DEAT\n2 DATE 1942\n"
                    "0 @S@ INDI\n1 NAME Ash /Example/\n1 FAMS @F2@\n1 DEAT\n2 DATE 1912\n0 TRLR\n"
                )
                .replace("\n", "\r\n")
                .encode("utf-8-sig")
            )
            path.write_bytes(data)
            names = ("River Example",)
            page = GedcomSearch(path, "", names).load(Event())
            self.assertEqual(page.total, 51)
            self.assertTrue(all(not hit.record.relatives for hit in page.hits))
            assert page.gedcom is not None
            self.assertNotIn("Maë", repr(page.gedcom))
            (last,) = page.gedcom.load(50, Event()).hits
            self.assertCountEqual(
                last.record.relatives,
                (
                    ("parent", "Maë Example"),
                    ("partner", "Ash Example"),
                    ("child", "Sky Example"),
                ),
            )
            branch = GedcomBranch.load(path, Event())
            self.assertNotIn("Maë", repr(branch))
            family = (("mother", "MAE\u0308 Example"), ("spouse", "Ash Example"))
            related = branch.review(names, shared_relative=family)
            self.assertEqual(related.positions, page.gedcom.positions[-1:])
            self.assertEqual(related.load(0, Event()).hits[0].record, last.record)
            for wrong_role in (
                (),
                (("father", "Sky Example"),),
                (("child", "Maë Example"),),
            ):
                with self.assertRaises(ValidationError):
                    branch.review(names, shared_relative=wrong_role)
            with self.assertRaises(ValidationError):
                branch.review(
                    names,
                    shared_relative=family,
                    shared_year=(HintFact("death:date", "1901", (1901, 1901)),),
                )
            self.assertEqual(
                branch.review(names).load(50, Event()).hits[0].record, last.record
            )
            (child,) = branch.review(("Sky Example",)).load(0, Event()).hits
            self.assertCountEqual(
                child.record.relatives,
                (("parent", "River Example"), ("parent", "Ash Example")),
            )
            (partner,) = GedcomSearch.project(
                data, ["ash"], set(), Event(), publication="903"
            ).hits
            self.assertCountEqual(
                partner.record.relatives,
                (("partner", "River Example"), ("child", "Sky Example")),
            )
            downloaded = GedcomSearch.project(
                data, ["river"], set(), Event(), publication="903"
            )
            assert downloaded.publication is not None
            (final,) = downloaded.publication.load(50, Event()).hits
            self.assertEqual(final.record.relatives, last.record.relatives)
            self.assertNotEqual(final.record.identifier, last.record.identifier)
            path.write_bytes(data.replace(b"Sky", b"Elm"))
            with self.assertRaises(ValidationError):
                branch.review(names).load(50, Event())

    def test_gedcom_family_context_withholds_unsafe_links(self) -> None:
        """Keep a valid person's independent evidence when a family is unusable."""
        data = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
            "0 @I@ INDI\n1 NAME River /Example/\n1 DEAT\n2 DATE 1920\n1 FAMC @F@\n"
            "0 @P@ INDI\n1 NAME Withhold /Example/\n1 DEAT\n2 DATE 1890\n1 FAMS @F@\n"
            "0 @F@ FAM\n1 HUSB @P@\n1 CHIL @I@\n0 TRLR\n"
        )
        for old, new in (
            ("1 FAMS @F@", "1 FAMS @Other@"),
            ("1 FAMS @F@", "1 FAMC @F@"),
            ("1 FAMC @F@", "1 FAMC @F@\n2 STAT DISPROVEN"),
            ("1 FAMC @F@", "1 FAMC @F@\n2 STAT CHALLENGED"),
            ("1 FAMC @F@", "1 FAMC @F@\n1 FAMS @F@"),
            ("1 FAMS @F@", "1 FAMS @F@\n1 RESN privacy"),
            ("1 FAMS @F@", "1 FAMS @F@\n1 _LIVING Y"),
            ("2 DATE 1890", "2 DATE ABT 1890"),
            ("2 DATE 1890", "2 DATE 2999"),
            ("1 HUSB @P@", "1 HUSB @P@\n1 RESN confidential"),
            ("1 HUSB @P@", "1 HUSB @P@\n2 _PRIV Y"),
            ("1 HUSB @P@", "1 HUSB @P@\n1 HUSB @X@"),
            ("1 HUSB @P@", "1 HUSB @P@\n1 WIFE @P@"),
            ("1 CHIL @I@", "1 CHIL @I@\n1 CHIL @P@"),
            ("1 CHIL @I@", "1 CHIL @I@\n1 CHIL @I@"),
        ):
            with self.subTest(replacement=new):
                (hit,) = GedcomSearch.project(
                    data.replace(old, new).encode(),
                    ["river"],
                    set(),
                    Event(),
                    publication="903",
                ).hits
                self.assertFalse(hit.record.relatives)
                self.assertNotIn("Withhold", repr(hit))

    def test_gedcom_branch_respects_file_order_aliases_and_privacy(self) -> None:
        """Compare names locally without multiplying aliases or exposing skipped rows."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "private-filename.ged")
            header = "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            first = (
                "0 @I1@ INDI\n1 NAME Maë /Fictionalzz/\n1 NAME Other /Name/\n"
                "1 DEAT\n2 DATE 1910\n"
            )
            extra = (
                "0 @I2@ INDI\n1 NAME Other /Name/\n1 DEAT\n2 DATE 1870\n"
                "0 @I3@ INDI\n1 NAME Living /Example/\n"
                "0 @I4@ INDI\n1 NAME Hidden /Sample/\n1 RESN privacy\n1 DEAT\n2 DATE 1900\n"
            )
            path.write_text(header + first + extra + "0 TRLR\n", encoding="utf-8-sig")
            branch = GedcomBranch.load(path, Event())
            names = ("OTHER    name", "Mae\u0308 Fictionalzz", "other name")
            self.assertTrue(branch.matches(names))
            self.assertFalse(branch.matches(("Maë", "Living Example", "Hidden Sample")))
            self.assertNotIn("private-filename", repr(branch))
            self.assertNotIn("Fictionalzz", repr(branch.offsets))
            with self.assertRaises(ValidationError):
                branch.review(("Other",))
            index = branch.review(names)
            page = index.load(0, Event())
            self.assertEqual(
                [item.record for item in page.hits],
                [
                    item.record
                    for item in GedcomSearch(path, "", names).load(Event()).hits
                ],
            )
            self.assertEqual(page.total, 2)
            path.write_text(header + first + first + "0 TRLR\n", encoding="utf-8")
            with self.assertRaises(ValidationError):
                index.load(0, Event())
            with self.assertRaises(ValidationError):
                GedcomBranch.load(path, Event())
            path.write_text(header + first, encoding="utf-8")
            with self.assertRaises(ValidationError):
                GedcomBranch.load(path, Event())

    def test_gedcom_shared_year_requires_same_name_and_event(self) -> None:
        """Never combine a year from a different individual or a restricted entry."""
        names = ("River Example", "Sky Alias")
        birth = HintFact("birth:date", "1881", (1881, 1881))
        death = HintFact("death:date", "1940", (1940, 1940))
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            path.write_text(
                "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
                "0 @I1@ INDI\n1 NAME River /Example/\n1 DEAT\n2 DATE 1881\n"
                "0 @I2@ INDI\n1 NAME Other /Name/\n1 DEAT\n2 DATE 1940\n"
                "0 @I3@ INDI\n1 NAME Sky /Alias/\n1 RESN privacy\n1 DEAT\n2 DATE 1940\n"
                "0 @I4@ INDI\n1 NAME River /Example/\n1 NAME Sky /Alias/\n"
                "1 BIRT\n2 DATE 21 MAR 1881\n1 DEAT\n2 DATE 1940\n"
                "0 @I5@ INDI\n1 NAME Sky /Alias/\n1 BIRT\n2 DATE ABT 1881\n1 DEAT\n2 DATE 1919\n"
                "0 TRLR\n",
                encoding="utf-8",
            )
            branch = GedcomBranch.load(path, Event())
            self.assertEqual(len(branch.review(names).positions), 3)
            self.assertTrue(branch.shares_year(names, (birth, death)))
            self.assertFalse(branch.shares_year(("Other Name",), (birth,)))
            for facts in (
                (),
                (replace(birth, years=None),),
                (replace(birth, years=(1881, 1882)),),
                (replace(birth, years=(1940, 1940)),),
                (birth, replace(birth, years=(1882, 1882))),
            ):
                self.assertFalse(branch.shares_year(names, facts))
                with self.assertRaises(ValidationError):
                    branch.review(names, shared_year=facts)
            selected = branch.review(names, shared_year=(birth, death))
            page = selected.load(0, Event())
            self.assertEqual(page.total, 1)
            self.assertEqual(
                page.hits[0].record,
                branch.review(names).load(0, Event()).hits[1].record,
            )
            path.write_text("0 TRLR\n", encoding="utf-8")
            with self.assertRaises(ValidationError):
                selected.load(0, Event())

    def test_gedcom_local_projection(self) -> None:
        """Compare names and explicit dates, never inferring restricted facts."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "Not a source title.ged")
            header = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
            eligible = (
                "0 @I1@ INDI\n1 NAME Maë /Fictionalzz/\n1 NAME Alternative /Tester/\n"
                "1 BIRT\n2 DATE ABT 1740\n2 PLAC Example\n1 DEAT Y\n2 DATE 29 FEB 1804\n"
                "1 OBJE\n2 FILE https://example.invalid/not-followed\n1 NOTE not copied\n"
            )
            others = "".join(
                f"0 @X{index}@ INDI\n1 NAME Maë /Fictionalzz/\n{fields}"
                for index, fields in enumerate(
                    (
                        "1 DEAT\n2 DATE 1899\n1 RESN privacy\n",
                        "1 DEAT\n2 DATE 1899\n1 _LIVING Y\n",
                        "1 DEAT\n2 DATE 1899\n2 DATE 1900\n",
                        "1 DEAT\n2 DATE 29 FEB 1900\n",
                        "1 DEAT\n2 DATE 2035\n",
                        "1 DEAT\n2 DATE AFT 1750\n",
                        "1 DEAT\n2 DATE 1800\n1 BIRT\n2 DATE 1820\n",
                        "1 DEAT Y\n",
                        "1 BIRT\n2 DATE 1899\n",
                    )
                )
            )
            path.write_text(
                header + eligible + others + "0 TRLR\n", encoding="utf-8-sig"
            )
            query = GedcomSearch(path, "", ("MAE\u0308 Fictionalzz",))
            page = query.load(Event())
            self.assertEqual(page.total, 1)
            (hit,) = page.hits
            self.assertTrue(hit.local_index)
            self.assertEqual(
                hit.record.names, ("Maë Fictionalzz", "Alternative Tester")
            )
            self.assertEqual(hit.record.facts[0].value, "ABT 1740")
            self.assertIsNone(hit.record.facts[0].years)
            self.assertEqual(hit.record.facts[2].years, (1804, 1804))
            self.assertNotIn(str(path), repr(query))
            self.assertNotIn(path.name, repr(hit))
            self.assertNotIn("https:", repr(hit))
            self.assertNotIn("not copied", repr(hit))
            self.assertTrue(hit.locator.endswith("@I1@"))
            self.assertEqual(replace(query, terms="tester alt").load(Event()).total, 1)
            self.assertEqual(replace(query, terms="tester maë").load(Event()).total, 0)
            path.write_text(header + eligible + "0 TRLR\n", encoding="utf-8")
            self.assertNotEqual(query.load(Event()).hits[0].locator, hit.locator)

    def test_gedcom_pages_recheck_the_original_snapshot(self) -> None:
        """Page only through eligible matches, including after hidden records."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "Not for publication.ged")
            people = "".join(
                f"0 @I{number}@ INDI\n1 NAME Maë /Tester/\n1 DEAT\n2 DATE 1871\n"
                + ("1 RESN privacy\n" if number % 2 else "")
                + "0 @N%d@ NOTE unrelated\n" % number
                for number in range(205)
            )
            text = "0 HEAD\n1 GEDC\n2 VERS 7.0\n" + people + "0 TRLR\n"
            data = text.replace("\n", "\r\n").encode("utf-8-sig")
            path.write_bytes(data)
            first = GedcomSearch(path, "maë", ()).load(Event())
            self.assertEqual((first.total, first.next_offset), (103, 50))
            index = first.gedcom
            assert index is not None
            self.assertNotIn(path.name, repr(index))
            self.assertNotIn("Tester", repr(index))
            with patch.object(
                recordsearch, "_gedcom_person", wraps=recordsearch._gedcom_person
            ) as read:
                middle = index.load(50, Event())
                self.assertEqual(read.call_count, 50)
            last = index.load(100, Event())
            self.assertEqual(middle.next_offset, 100)
            self.assertIsNone(last.next_offset)
            self.assertEqual(
                [hit.title for page in (first, middle, last) for hit in page.hits],
                [f"@I{number}@" for number in range(0, 205, 2)],
            )
            self.assertEqual(
                index.load(0, Event()).hits[0].record, first.hits[0].record
            )
            for offset in (-50, 1, 101, 150):
                with self.assertRaises(ValidationError):
                    index.load(offset, Event())
            cancelled = Event()
            cancelled.set()
            with patch.object(recordsearch, "_local_snapshot") as read_file:
                with self.assertRaises(ValidationError):
                    index.load(50, cancelled)
                read_file.assert_not_called()
            path.write_bytes(data.replace(b"1871", b"1872", 1))
            with self.assertRaises(ValidationError):
                index.load(100, Event())

    def test_gedcom_rejects_partial_or_ambiguous_files(self) -> None:
        """Invalidate the whole preview for unsafe snapshots, even beyond row 50."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "fictional.ged")
            query = GedcomSearch(path, "tester", ())
            header = b"0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            people = b"".join(
                f"0 @I{number}@ INDI\n1 NAME /Tester/\n1 DEAT\n2 DATE 1801\n".encode()
                for number in range(55)
            )
            complete = header + people + b"0 TRLR\n"
            path.write_bytes(complete)
            page = query.load(Event())
            self.assertEqual((page.total, len(page.hits)), (55, 50))
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                query.load(cancelled)
            with self.assertRaises(ValidationError):
                replace(query, terms="").load(Event())
            for data in (
                header + people,
                header + people + b"0 @I1@ INDI\n0 TRLR\n",
                complete + b"0 TRLR\n",
                header + b"1 CHAR ANSEL\n0 TRLR\n",
                header + b"1 NOTE \xff\n0 TRLR\n",
                header + b"0 @A@ INDI\n2 NAME Unattached\n0 TRLR\n",
                b"0 HEAD\n0 TRLR\n",
                b"PK\x03\x04",
            ):
                path.write_bytes(data)
                with self.assertRaises(ValidationError):
                    query.load(Event())

    def test_index_downloads_only_compare_mapped_names(self) -> None:
        """Keep registration periods and district names out of personal claims."""
        csv_data = (
            "Surname,Given,Period,District,Page\r\n"
            'Fictionalzz,"Eléanor, May",Jun 1872,"Imaginary, Vale",0024\r\n'
            'Fictionalzz,"Eléanor, May",Jun 1872,"Imaginary, Vale",0024\r\n'
            "Fictionalzz,,Sep 1872,Elsewhere,0025\r\n"
        ).encode("utf-8-sig")
        table = FreeBMDIndex.parse(csv_data)
        self.assertNotIn("Fictionalzz", repr(table))
        page = table.compare(0, 1)
        self.assertEqual((page.total, len(page.hits), page.omitted), (3, 2, 1))
        self.assertIsNone(page.next_offset)
        first, second = page.hits
        self.assertTrue(first.local_index)
        self.assertFalse(first.archive_key)
        self.assertEqual(first.record.names, ("Eléanor, May Fictionalzz",))
        self.assertEqual(second.record.names, ("Fictionalzz",))
        self.assertFalse(first.record.facts)
        self.assertIn('District: "Imaginary, Vale"', first.locator)
        self.assertIn('Page: "0024"', first.locator)
        self.assertNotEqual(first.record.identifier, second.record.identifier)
        self.assertNotEqual(
            first.record.version, table.compare(0).hits[0].record.version
        )
        with self.assertRaises(ValidationError):
            SearchQuery("freebmd", "Do not send").parameters()

    def test_index_versions_follow_column_meaning_not_column_position(self) -> None:
        """Keep a stable reference while expiring decisions on reinterpretation."""
        table = FreeBMDIndex.parse(b"Name,Other,Page\nSame,Same, 0024 ")
        reordered = FreeBMDIndex.parse(b"Page\tOther\tName\n 0024 \tSame\tSame")
        first, second = table.compare(0).hits[0], table.compare(1).hits[0]
        self.assertEqual(first.record.identifier, second.record.identifier)
        self.assertNotEqual(first.record.version, second.record.version)
        self.assertEqual(first.record, reordered.compare(2).hits[0].record)
        self.assertIn('Page: " 0024 "', first.locator)

    def test_index_file_limits_and_ambiguous_rows(self) -> None:
        """Refuse a malformed file rather than silently presenting a partial index."""
        header = b"Name\tPage\n"
        rows = b"".join(f"Fictionalzz\t{number}\n".encode() for number in range(50))
        self.assertEqual(len(FreeBMDIndex.parse(header + rows).compare(0).hits), 50)
        for data in (
            b"",
            header,
            header + rows + b"Extra\t50\n",
            header + rows + b"Too few columns\n",
            b"Name,name\nPrivate,1",
            b",Page\nPrivate,1",
            b"Name,Page\n,",
            b'Name,Page\n"Unclosed,1',
            b"Name,Page\nPrivate,1,2",
            b"Name,Page\nPrivate,\xff",
            b"Name,Page\nPrivate,\x00",
            "Name,Page\nPrivate,\u202e0".encode(),
            header + b"Private\t" + b"1" * 257,
            b"1" * (recordsearch.MAX_INDEX_BYTES + 1),
        ):
            with (
                self.subTest(length=len(data)),
                self.assertRaises(ValidationError) as failure,
            ):
                FreeBMDIndex.parse(data)
            self.assertNotIn("Private", str(failure.exception))
        table = FreeBMDIndex.parse(b"Name,Page,Other\nFictionalzz,1,")
        for name, given in ((0, 0), (2, None), (-1, None), (0, 3), (True, 0)):
            with self.assertRaises(ValidationError):
                table.compare(name, given)

    def test_index_snapshot_never_reopens_or_retains_the_path(self) -> None:
        """Replacing a local download cannot change the row being reviewed."""
        with TemporaryDirectory() as folder:
            path = Path(folder, "Private Δ.tsv")
            path.write_bytes(b"Name\tPage\nFictionalzz\t017")
            table = FreeBMDIndex.load(path)
            path.write_bytes(b"1" * (recordsearch.MAX_INDEX_BYTES + 1))
            hit = table.compare(0).hits[0]
            self.assertIn("017", hit.locator)
            self.assertNotIn(str(path), repr(hit))
            for invalid in (path, path.parent, path.with_suffix(".missing")):
                with self.assertRaises(ValidationError) as failure:
                    FreeBMDIndex.load(invalid)
                self.assertNotIn("Private", str(failure.exception))

    def test_publication_list_has_no_terms_or_follow_up(self) -> None:
        """An explicit list request must not search, download or expose the key."""
        rows = [
            {"id": 912, "title": "Examplezz", "url": "https://example.invalid"},
            {"id": 421, "title": "Examplezz"},
        ]
        body = [dict(page=1, count=2, total_pages=2, total_count=3, publications=rows)]
        for method in ("publication_people", "genealogy_online"):
            access = CatalogueKey(method, "fictional-access-token")
            with (
                self.subTest(method=method),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                transport = builder.return_value.open
                response = transport.return_value.__enter__.return_value
                response.status = 200
                response.getheader.return_value = "identity"
                response.read1.side_effect = [json.dumps(body).encode(), b""]
                options = recordsearch.load_publications(access, Event())
                transport.assert_called_once()
                request = transport.call_args.args[0]
                self.assertEqual(request.get_method(), "GET")
                self.assertEqual(
                    request.full_url, "https://api.genealogieonline.nl/v1/publications"
                )
                self.assertEqual(
                    request.unredirected_hdrs,
                    {"Authorization": "Bearer " + access.value},
                )
                self.assertEqual(options.total, 3)
                self.assertEqual(
                    options.choices, (("912", "Examplezz"), ("421", "Examplezz"))
                )
                self.assertNotIn("Examplezz", repr(options))
                self.assertNotIn(access.value, repr(options))

    def test_publication_list_rejects_ambiguous_or_unapproved_choices(self) -> None:
        """Never offer a repeated or unsafe ID, a reflected key or a partial reply."""
        access = CatalogueKey("publication_people", "fictional-access-token")
        row = {"id": 912, "title": "Examplezz"}
        body = dict(page=1, count=1, total_pages=1, total_count=1, publications=[row])
        with patch.object(recordsearch, "_request_body") as request:
            for invalid in (
                [],
                [body, body],
                [dict(body, error="refused")],
                [dict(body, count=2)],
                [dict(body, page=2)],
                [dict(body, publications=[row, row], count=2, total_count=2)],
                *(
                    [dict(body, publications=[dict(row, id=value)])]
                    for value in (True, 0, -1, 2**31, "912", "../people")
                ),
                *(
                    [dict(body, publications=[dict(row, title=value)])]
                    for value in (None, "  ", "a\nb", access.value, "b" * 513)
                ),
            ):
                request.return_value = json.dumps(invalid).encode()
                with self.assertRaises(ValidationError) as failure:
                    recordsearch.load_publications(access, Event())
                self.assertNotIn(access.value, str(failure.exception))
            request.return_value = json.dumps(
                [dict(body, count=0, total_count=0, publications=[])]
            ).encode()
            self.assertEqual(
                recordsearch.load_publications(access, Event()).choices, ()
            )
        endpoint = "https://api.genealogieonline.nl/v1/publications"
        foreign = CatalogueKey("geni", "fictional-second-token")
        with patch.object(recordsearch, "build_opener") as builder:
            with self.assertRaises(ValidationError):
                recordsearch.load_publications(foreign, Event())
            with self.assertRaises(ValidationError):
                recordsearch._request_body(endpoint, [], Event())
            with self.assertRaises(ValidationError):
                recordsearch._request_body(
                    endpoint, [("name", "Examplezz")], Event(), access=access
                )
            builder.assert_not_called()

    def test_publication_name_search_sends_only_the_approved_page(self) -> None:
        """Use the basic scope route instead of sending a token to the file route."""
        query = SearchQuery("publication_people", "Fictionalzz", publication="903")
        access = CatalogueKey(query.method, "fictional-access-token")
        person = {
            "id": "I0001",
            "gedcom_name": "First /Fictionalzz/",
            "birth_date": "ABT 1789",
            "death_date": "09 APR 1843",
            "url": "https://www.genealogieonline.nl/examplezz/I0001.php",
        }
        rows = [
            person,
            dict(person, id="I0002"),
            dict(
                person,
                id="I0003",
                death_date="",
                url="https://www.genealogieonline.nl/examplezz/I0003.php",
            ),
            dict(person, id="I0004", url="https://example.invalid/I0004.php"),
            dict(
                person,
                id="I0005",
                url="https://www.genealogieonline.nl/examplezz/I0005.php?secret",
            ),
            dict(
                person,
                id="I0006",
                url="https://www.genealogieonline.nl/examplezz/I0006.php",
                private=True,
            ),
        ]
        body = {
            "page": 2,
            "count": len(rows),
            "total_pages": 3,
            "total_count": 15,
            "individuals": rows,
        }
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            transport = builder.return_value.open
            response = transport.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [json.dumps([body]).encode(), b""]
            page = search_records(query, 10, Event(), access=access)
            transport.assert_called_once()
            request = transport.call_args.args[0]
            self.assertEqual(
                request.full_url,
                "https://api.genealogieonline.nl/v1/publications/903/individuals?page=2&gedcom_name=Fictionalzz",
            )
            self.assertEqual(
                request.unredirected_hdrs, {"Authorization": "Bearer " + access.value}
            )
        self.assertEqual((page.total, page.omitted, page.next_offset), (15, 5, 20))
        (hit,) = page.hits
        self.assertTrue(hit.has_public_link)
        self.assertEqual(hit.record.names, ("First Fictionalzz",))
        self.assertEqual(hit.record.identifier, "903:I0001")
        self.assertEqual(hit.locator, person["url"])
        with patch.object(recordsearch, "_request_json") as request_json:
            for wrong in (
                dict(body, page=1),
                dict(body, count=7),
                dict(body, error="private"),
                dict(body, total_pages=1),
            ):
                request_json.return_value = [wrong]
                with self.assertRaises(ValidationError):
                    search_records(query, 10, Event(), access=access)
            request_json.return_value = [
                dict(body, individuals=[person, person], count=2)
            ]
            self.assertFalse(search_records(query, 10, Event(), access=access).hits)
        with patch.object(recordsearch, "build_opener") as builder:
            with self.assertRaises(ValidationError):
                search_records(
                    replace(query, method="genealogy_online"), 0, Event(), access=access
                )
            with self.assertRaises(ValidationError):
                recordsearch._request_body(
                    "https://api.genealogieonline.nl/v1/publications/903/gedcom",
                    [("gzip", "0")],
                    Event(),
                    access=access,
                )
            builder.assert_not_called()

    def test_publication_download_keeps_search_terms_local(self) -> None:
        """Only request this publication; never import its records or follow media."""
        query = SearchQuery("genealogy_online", "Fictionalzz", publication="903")
        access = CatalogueKey(query.method, "fictional-publication-token")
        data = (
            b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
            b"0 @I1@ INDI\n1 NAME First /Fictionalzz/\n1 DEAT\n2 DATE 1840\n"
            b"1 OBJE\n2 FILE https://example.invalid/private\n"
            b"0 @I2@ INDI\n1 NAME Living /Fictionalzz/\n"
            b"0 @I3@ INDI\n1 NAME Hidden /Fictionalzz/\n1 RESN privacy\n1 DEAT\n2 DATE 1840\n"
            b"0 @I4@ INDI\n1 NAME Other /Person/\n1 DEAT\n2 DATE 1840\n0 TRLR\n"
        )
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
            patch.object(recordsearch, "_local_snapshot") as local,
        ):
            transport = builder.return_value.open
            response = transport.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [data, b""]
            page = search_records(query, 0, Event(), access=access)
            local.assert_not_called()
            transport.assert_called_once()
            request = transport.call_args.args[0]
            self.assertEqual(
                request.full_url,
                "https://api.genealogieonline.nl/v1/publications/903/gedcom?gzip=0",
            )
            self.assertEqual(request.get_header("Accept"), "text/plain")
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(
                request.unredirected_hdrs, {"Authorization": "Bearer " + access.value}
            )
            self.assertNotIn(query.terms, str(request.header_items()))
            self.assertIsNone(request.data)
        self.assertEqual(page.total, 1)
        self.assertIsNone(page.gedcom)
        self.assertIsNone(page.next_offset)
        (hit,) = page.hits
        self.assertEqual(hit.record.names, ("First Fictionalzz",))
        self.assertTrue(hit.gedcom_snapshot)
        self.assertFalse(hit.local_index or hit.has_public_link)
        self.assertIn("Genealogy Online 903 · GEDCOM SHA-256", hit.locator)
        self.assertTrue(hit.locator.endswith("@I1@"))
        for text in (access.value, "Living", "Hidden", "example.invalid"):
            self.assertNotIn(text, repr(page))

    def test_publication_pages_only_keep_screened_matches(self) -> None:
        """Review every eligible row without another download or a local file."""
        query = SearchQuery("genealogy_online", "Fictionalzz", publication="903")
        access = CatalogueKey(query.method, "fictional-publication-token")
        body = (
            "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
            + "".join(
                f"0 @I{number}@ INDI\n1 NAME Test{number} /Fictionalzz/\n"
                "1 DEAT\n2 DATE 1880\n1 NOTE Not for review\n"
                for number in range(101)
            )
            + "0 @L@ INDI\n1 NAME Living /Fictionalzz/\n"
            "0 @H@ INDI\n1 NAME Hidden /Fictionalzz/\n1 RESN privacy\n1 DEAT\n2 DATE 1860\n"
            "0 @U@ INDI\n1 NAME Unrelated /Other/\n1 DEAT\n2 DATE 1860\n0 TRLR\n"
        ).encode()
        with (
            patch.object(recordsearch, "_request_body", return_value=body) as request,
            patch.object(recordsearch, "_local_snapshot") as local,
        ):
            first = search_records(query, 0, Event(), access=access)
            self.assertEqual((first.total, first.next_offset), (101, 50))
            self.assertIsNone(first.gedcom)
            index = first.publication
            assert index is not None
            self.assertNotIn("Fictionalzz", repr(index))
            for excluded in ("Living", "Hidden", "Unrelated", "Not for review"):
                self.assertNotIn(excluded, repr(index.rows))
            middle = index.load(50, Event())
            self.assertEqual((len(middle.hits), middle.next_offset), (50, 100))
            final = index.load(100, Event())
            self.assertIs(final.publication, index)
            self.assertIsNone(final.next_offset)
            (last,) = final.hits
            self.assertTrue(last.locator.endswith("@I100@"))
            self.assertEqual(last.retrieved, first.hits[0].retrieved)
            self.assertEqual(index.load(0, Event()).hits, first.hits)
            for offset in (-50, 1, 150, False):
                with self.assertRaises(ValidationError):
                    index.load(offset, Event())
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                index.load(50, cancelled)
            request.assert_called_once()
            local.assert_not_called()
        with self.assertRaises(ValidationError):
            GedcomSearch.project(
                body.replace(b"@U@", b"@I0@"),
                ["fictionalzz"],
                set(),
                Event(),
                publication="903",
            )

    def test_publication_rejects_unscoped_or_unsafe_downloads(self) -> None:
        """Abort before contact on bad inputs and discard incomplete or reflected data."""
        query = SearchQuery("genealogy_online", "Fictionalzz", publication="903")
        access = CatalogueKey(query.method, "fictional-token")
        with patch.object(recordsearch, "_request_body") as transport:
            for invalid in (
                "",
                "0",
                "../903",
                "903?name=Test",
                "903/",
                "９０３",
                "2147483648",
            ):
                with self.assertRaises(ValidationError):
                    search_records(
                        replace(query, publication=invalid), 0, Event(), access=access
                    )
            with self.assertRaises(ValidationError):
                search_records(
                    query, 0, Event(), access=CatalogueKey("geni", access.value)
                )
            with self.assertRaises(ValidationError):
                search_records(query, 0, Event())
            with self.assertRaises(ValidationError):
                search_records(query, 10, Event(), access=access)
            with self.assertRaises(ValidationError):
                replace(query, method="archives").parameters()
            transport.assert_not_called()
            for body in (
                b"<html>private</html>",
                b"0 HEAD\n1 GEDC\n2 VERS 7.0\n",
                b"0 HEAD\n1 GEDC\n2 VERS 7.0\n1 NOTE fictional-token\n0 TRLR\n",
            ):
                transport.return_value = body
                with self.assertRaises(ValidationError) as error:
                    search_records(query, 0, Event(), access=access)
                self.assertNotIn(access.value, str(error.exception))
        with patch.object(recordsearch, "build_opener") as builder:
            for status in (302, 401, 403, 404):
                response = builder.return_value.open.return_value.__enter__.return_value
                response.status = status
                with (
                    patch.dict(recordsearch._NEXT, {}, clear=True),
                    self.assertRaises(ValidationError),
                ):
                    search_records(query, 0, Event(), access=access)
                response.read1.assert_not_called()

    def test_geni_name_search_is_bounded_and_withholds_ambiguous_people(self) -> None:
        """Review only unique public deceased profiles and never follow response URLs."""
        query = SearchQuery("geni_search", "Example Fictionalzz")
        access = CatalogueKey(query.method, "fictional-token")
        person = {
            "id": "profile-123",
            "name": "Example Fictionalzz",
            "public": True,
            "is_alive": False,
            "profile_url": "https://www.geni.com/people/Example/123",
        }
        duplicate = dict(
            person,
            id="profile-456",
            profile_url="https://www.geni.com/people/Example/456",
        )
        body = {
            "results": [
                person,
                duplicate,
                dict(duplicate, public=False),
                dict(person, id="profile-6", is_alive=True),
                dict(person, id="profile-7", profile_url="https://example.org/7"),
                None,
            ],
            "next_page": "https://example.org/do-not-follow",
        }
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            transport = builder.return_value.open
            response = transport.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [json.dumps(body).encode(), b""]
            page = search_records(query, 0, Event(), access=access)
            transport.assert_called_once()
            request = transport.call_args.args[0]
            address = urlsplit(request.full_url)
            self.assertEqual(
                (address.scheme, address.netloc, address.path),
                ("https", "www.geni.com", "/api/profile/search"),
            )
            self.assertEqual(parse_qs(address.query)["names"], [query.terms])
            self.assertEqual(
                request.unredirected_hdrs, {"Authorization": "Bearer fictional-token"}
            )
            self.assertNotIn(access.value, request.full_url + repr(page))
            self.assertIsNone(page.next_offset)
            self.assertEqual((page.total, page.omitted), (6, 5))
            self.assertEqual(
                [hit.record.identifier for hit in page.hits], ["profile-123"]
            )
        with self.assertRaises(ValidationError):
            query.parameters(10)
        with self.assertRaises(ValidationError):
            search_records(query, 0, Event(), access=CatalogueKey("geni", access.value))
        for payload in (
            {"error": "access refused", "results": []},
            {"results": [person] * 11},
            {"results": [access.value]},
            {"results": None},
            {"results": [person], "page": 2},
            {"results": [], "page": True},
        ):
            with (
                patch.object(
                    recordsearch,
                    "_request_body",
                    return_value=json.dumps(payload).encode(),
                ),
                self.assertRaises(ValidationError),
            ):
                search_records(query, 0, Event(), access=access)

    def test_geni_refusal_never_displays_provider_response(self) -> None:
        """A Geni token refusal can be a 400, not only a 401 or 403."""
        query = SearchQuery("geni_search", "Example Fictionalzz")
        access = CatalogueKey(query.method, "fictional-token")
        for status in (400, 401, 403):
            with (
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                response = builder.return_value.open.return_value.__enter__.return_value
                response.status = status
                with self.assertRaisesRegex(ValidationError, "access token") as error:
                    search_records(query, 0, Event(), access=access)
                self.assertNotIn(access.value, str(error.exception))
                response.read1.assert_not_called()

    def test_geni_event_precision_and_revision(self) -> None:
        """Compare only eligible events; avoid inventing dates from ranges."""
        query = SearchQuery("geni", "123")
        access = CatalogueKey("geni", "fictional-token")
        profile_data = {
            "id": "profile-123",
            "name": "Fictionalzz Example",
            "public": True,
            "is_alive": False,
            "profile_url": "https://www.geni.com/people/Example/123",
            "birth": {
                "date": {"year": 1840, "month": 2, "day": 29},
                "location": {
                    "city": "Fictionalzz",
                    "county": "Fictionalzz",
                    "country": "Example",
                },
            },
            "death": {"date": {"year": 1910, "circa": True}},
        }
        with patch.object(
            recordsearch, "_request_json", return_value=profile_data
        ) as send:
            result = search_records(query, 0, Event(), access=access).hits[0].record
            fields = dict(send.call_args.args[1])["fields"].split(",")
            self.assertIn("birth", fields)
            self.assertIn("death", fields)
            self.assertEqual(
                [(fact.claim, fact.value, fact.years) for fact in result.facts],
                [
                    ("birth:place", "Fictionalzz, Example", None),
                    ("birth:date", "1840-02-29", (1840, 1840)),
                    ("death:date", "About 1910", None),
                ],
            )
            profile_data["death"] = {"date": {"range": "before", "year": 1910}}
            changed = search_records(query, 0, Event(), access=access).hits[0].record
            self.assertNotEqual(result.version, changed.version)
            self.assertEqual(changed.facts, result.facts[:2])
            for invalid in (
                {"date": {"year": True}},
                {"date": {"year": 1900, "month": 2, "day": 29}},
                {"date": {"year": 1810, "day": 12}},
                {"date": {"year": 1850, "circa": "false"}},
                {"location": {"city": "Fictionalzz\x00"}},
            ):
                profile_data["birth"] = invalid
                with self.assertRaises(ValidationError):
                    search_records(query, 0, Event(), access=access)

    def test_geni_profile_scope_and_privacy(self) -> None:
        """Reject unexpected identities, private profiles and uncertain life status."""
        query = SearchQuery("geni", "123456789")
        access = CatalogueKey("geni", "fictional-token")
        profile_data = {
            "id": "profile-123456789",
            "name": "Fictionalzz Example",
            "public": True,
            "is_alive": False,
            "profile_url": "https://www.geni.com/people/Fictionalzz/123456789",
        }
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            transport = builder.return_value.open
            response = transport.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [json.dumps(profile_data).encode(), b""]
            page = search_records(query, 0, Event(), access=access)
            request = transport.call_args.args[0]
            self.assertEqual(
                request.unredirected_hdrs, {"Authorization": "Bearer fictional-token"}
            )
            self.assertEqual(urlsplit(request.full_url).path, "/api/profile-123456789")
            self.assertNotIn(access.value, request.full_url + repr(page))
            self.assertEqual(page.hits[0].locator, profile_data["profile_url"])
        linked = dict(
            profile_data,
            guid="6000000000000000001",
            profile_url="https://www.geni.com/people/Fictionalzz/6000000000000000001",
        )
        with patch.object(recordsearch, "_request_json", return_value=linked):
            hit = search_records(query, 0, Event(), access=access).hits[0]
            self.assertEqual(hit.record.identifier, profile_data["id"])
            self.assertEqual(hit.locator, linked["profile_url"])
        for change in (
            {"id": "profile-2"},
            {"guid": "222", "profile_url": "https://www.geni.com/people/Test/333"},
            {"profile_url": "https://www.geni.com/people/%2e%2E/123456789"},
            {"public": False},
            {"public": 1},
            {"is_alive": True},
            {"is_alive": None},
            {"profile_url": "https://example.org/people/Test/123456789"},
            {"name": access.value},
        ):
            with (
                patch.object(
                    recordsearch,
                    "_request_body",
                    return_value=json.dumps({**profile_data, **change}).encode(),
                ),
                self.assertRaises(ValidationError),
            ):
                search_records(query, 0, Event(), access=access)
        with self.assertRaises(ValidationError):
            SearchQuery("geni", "123/relatives").parameters()
        with self.assertRaises(ValidationError):
            query.parameters(10)

    def test_catalogue_key_is_scoped_to_one_unredirected_header(self) -> None:
        """A provider key cannot appear in the URL, query, result or error message."""
        value = "fictional-key-00" * 2
        for method, host, body in (
            ("dpla", "api.dp.la", dpla_page()),
            ("trove", "api.trove.nla.gov.au", newspaper_page()),
            (
                "europeana",
                "api.europeana.eu",
                {"success": True, "apikey": value, "itemsCount": 0, "totalResults": 0},
            ),
            (
                "nara",
                "catalog.archives.gov",
                {"body": {"hits": {"total": {"value": 0}, "hits": []}}},
            ),
        ):
            with (
                self.subTest(method=method),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                transport = builder.return_value.open
                response = transport.return_value.__enter__.return_value
                response.status = 200
                response.getheader.return_value = "identity"
                response.read1.side_effect = [json.dumps(body).encode(), b""]
                query = SearchQuery(method, "Fictional keywords")
                access = CatalogueKey(method, value)
                page = search_records(query, 0, Event(), access=access)
                request = transport.call_args.args[0]
                self.assertEqual(urlsplit(request.full_url).hostname, host)
                header = "Authorization" if method == "dpla" else "X-api-key"
                self.assertEqual(request.unredirected_hdrs, {header: value})
                self.assertNotIn(value, request.headers.values())
                if method == "dpla":
                    self.assertEqual(urlsplit(request.full_url).path, "/v2/items")
                    self.assertEqual(
                        parse_qs(urlsplit(request.full_url).query),
                        {
                            "q": [query.terms],
                            "page": ["1"],
                            "page_size": ["10"],
                            "fields": ["id,sourceResource.title,dataProvider"],
                        },
                    )
                self.assertNotIn(value, request.full_url)
                self.assertNotIn(value, repr((page, query, access)))
                self.assertNotIn("never-follow", repr(page))
                transport.assert_called_once()

    def test_restricted_queries_never_reuse_access(self) -> None:
        """Check consent boundaries before opening any connection."""
        with patch.object(recordsearch, "build_opener") as builder:
            access = CatalogueKey("trove", "fictional-key")
            for method, key in (
                ("trove", None),
                ("dpla", None),
                ("dpla", access),
                ("nara", CatalogueKey("dpla", "f" * 32)),
                ("europeana", access),
                ("archive", access),
            ):
                with self.assertRaises(ValidationError):
                    search_records(SearchQuery(method, "test"), 0, Event(), access=key)
            for value in ("", "key with spaces", "field\r\nName", "x" * 257):
                with self.assertRaises(ValidationError):
                    CatalogueKey("trove", value)
            for invalid in ("a" * 31, "a" * 33, "a" * 31 + "/", "x" * 31 + "\n"):
                with self.assertRaises(ValidationError):
                    CatalogueKey("dpla", invalid)
            with self.assertRaises(ValidationError):
                CatalogueKey("archives", "fictional-key")
            with self.assertRaises(ValidationError):
                search_records(
                    SearchQuery("trove", access.value), 0, Event(), access=access
                )
            builder.assert_not_called()

    def test_key_rejection_and_echo_are_redacted(self) -> None:
        """Never retain returned secrets, even when embedded in listing text."""
        trove = CatalogueKey("trove", "fictional-key")
        newspaper = newspaper_page()
        newspaper["category"][0]["records"]["article"][0]["heading"] = trove.value
        dpla = CatalogueKey("dpla", "fictional-key-00" * 2)
        library = dpla_page()
        library["docs"][0]["dataProvider"]["name"] = dpla.value
        for access, payload in ((trove, newspaper), (dpla, library)):
            with self.subTest(method=access.method):
                self.check_refusal(access, payload)

    def check_refusal(self, access: CatalogueKey, payload: dict[str, Any]) -> None:
        """Reject echoed data and unauthorised or redirected responses."""
        for status in (200, 301, 401, 403, 429):
            with (
                self.subTest(status=status),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                response = builder.return_value.open.return_value.__enter__.return_value
                response.status = status
                response.getheader.return_value = "identity"
                response.read1.side_effect = [json.dumps(payload).encode(), b""]
                with self.assertRaises(ValidationError) as failure:
                    search_records(
                        SearchQuery(access.method, "Gazette"), 0, Event(), access=access
                    )
                self.assertNotIn(access.value, str(failure.exception))
                builder.return_value.open.assert_called_once()

    def test_portal_sends_only_approved_v5_fields(self) -> None:
        """Keep the key outside URLs and POST bodies, with a fixed destination."""
        media = "application/vnd.ape-v5+json"
        for method, endpoint in (("ape_names", "eac-cpf"), ("ape_records", "ead")):
            with (
                self.subTest(method=method),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                transport = builder.return_value.open
                reply = transport.return_value.__enter__.return_value
                reply.status = 200
                reply.getheader.side_effect = {
                    "Content-Type": media + "; charset=UTF-8"
                }.get
                body = portal_page(method, 10)
                reply.read1.side_effect = [json.dumps(body).encode(), b""]
                access = CatalogueKey(method, "fictional-key")
                query = SearchQuery(method, "Fictionalzz & Zoë")
                result = search_records(query, 10, Event(), access=access)
                transport.assert_called_once()
                request = transport.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(
                    request.full_url,
                    "https://api.archivesportaleurope.net/ApeApi/services/search/"
                    + endpoint,
                )
                self.assertEqual(request.get_header("Accept"), media)
                self.assertEqual(request.get_header("Content-type"), media)
                self.assertEqual(request.unredirected_hdrs, {"Apikey": access.value})
                self.assertNotIn(access.value, request.headers.values())
                self.assertEqual(
                    json.loads(request.data),
                    {"query": query.terms, "count": 10, "startIndex": 10},
                )
                self.assertNotIn(access.value, repr((access, query, result)))
                self.assertEqual(result.total, 11)
                self.assertIsNone(result.next_offset)
                self.assertEqual(len(result.hits), 1)

    def test_portal_identifiers_and_attribution(self) -> None:
        """Keep people, families, organisations and document dates distinct."""
        names = portal_page("ape_names")
        entry = names["eacSearchResults"][0]
        authority = parse_page("ape_names", names).hits[0]
        self.assertEqual(authority.locator, "APE EAC-CPF:zz-101")
        self.assertEqual(authority.record.names, ("Zoë Fictionalzz", "Z. Fictionalzz"))
        self.assertIn("AUTH-7", authority.title)
        self.assertNotIn("ignored", repr(authority))
        self.assertFalse(authority.record.facts)
        for entity in ("family", "company", None):
            entry["entityType"] = entity
            self.assertFalse(parse_page("ape_names", names).hits[0].record.names)
        records = portal_page("ape_records")
        document = parse_page("ape_records", records).hits[0]
        self.assertEqual(document.locator, "APE EAD:zz-101")
        self.assertFalse(authority.cites(document.locator))
        self.assertTrue(document.portal_reference)
        self.assertIn("BOX-82", document.title)
        self.assertIn("Fictionalzz Archive", document.title)
        self.assertNotIn("Not part", document.title)
        self.assertFalse(document.record.names or document.record.facts)
        self.assertFalse(document.local_index or document.archive_key)

    def test_portal_pages_and_omissions(self) -> None:
        """Reject wrong offsets, crossed schemas and malformed references."""
        body = portal_page("ape_names")
        row = body["eacSearchResults"][0]
        body["eacSearchResults"].extend(
            [
                row,
                {**row, "id": "https://invalid.example"},
                {**row, "id": "2", "repository": ""},
                {**row, "id": "3", "nameEntries": "untyped"},
                {**row, "id": "4", "nameEntries": ["\u202e"]},
                {**row, "id": "5", "nameEntries": []},
            ]
        )
        body.update(totalResults=11, totalPages=2)
        page = parse_page("ape_names", body)
        self.assertEqual((len(page.hits), page.omitted, page.next_offset), (1, 6, 10))
        invalid_pages: tuple[dict[str, object], ...] = (
            {"startIndex": 10},
            {"totalPages": False},
            {"totalResults": 5},
            {"eadSearchResults": []},
            {"eacSearchResults": []},
            {"eacSearchResults": [row] * 11},
            {"error": "Access refused"},
        )
        for changes in invalid_pages:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                parse_page("ape_names", {**body, **changes})
        with self.assertRaises(ValidationError):
            parse_page("ape_records", body)
        body.update(totalResults=0, totalPages=0, eacSearchResults=[])
        self.assertFalse(parse_page("ape_names", body).hits)

    def test_portal_key_isolation_and_rate_limit(self) -> None:
        """Never reuse a key across scopes or bypass a host-wide rate limit."""
        key = CatalogueKey("ape_names", "fictional-key")
        other = CatalogueKey("ape_records", key.value)
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
            patch.object(recordsearch, "monotonic", return_value=100.0),
        ):
            query = SearchQuery("ape_names", "Fictionalzz")
            for value, access in (
                (query, None),
                (query, other),
                (replace(query, terms=key.value), key),
                (replace(query, birth="1890"), key),
                (replace(query, index="dc.title"), key),
            ):
                with self.assertRaises(ValidationError):
                    search_records(value, 0, Event(), access=access)
            builder.assert_not_called()
            transport = builder.return_value.open
            reply = transport.return_value.__enter__.return_value
            reply.status = 429
            reply.getheader.side_effect = {"Retry-After": "180"}.get
            for credential in (key, other):
                with self.assertRaises(ValidationError):
                    search_records(
                        replace(query, method=credential.method),
                        0,
                        Event(),
                        access=credential,
                    )
            self.assertEqual(recordsearch._NEXT["api.archivesportaleurope.net"], 280.0)
            transport.assert_called_once()
            reply.read1.assert_not_called()

    def test_portal_refuses_unsafe_responses(self) -> None:
        """Fail closed on redirects, denial, key echoes or a changed API version."""
        key = CatalogueKey("ape_names", "fictional-key")
        media = "application/vnd.ape-v5+json"
        for status, content in (
            (302, media),
            (403, media),
            (200, media),
            (200, "text/html"),
        ):
            with (
                self.subTest(status=status, content=content),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                reply = builder.return_value.open.return_value.__enter__.return_value
                reply.status = status
                reply.getheader.side_effect = {"Content-Type": content}.get
                payload = {**portal_page(key.method), "reflected": key.value}
                reply.read1.side_effect = [json.dumps(payload).encode(), b""]
                with self.assertRaises(ValidationError) as failure:
                    search_records(
                        SearchQuery(key.method, "Example"), 0, Event(), access=key
                    )
                self.assertNotIn(key.value, str(failure.exception))
                if status != 200 or content != media:
                    reply.read1.assert_not_called()

    def test_gallica_uses_one_public_sru_request(self) -> None:
        """Inspect the fixed gateway, index, quota and document projection."""
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "monotonic", return_value=100.0),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            transport = builder.return_value.open
            reply = transport.return_value.__enter__.return_value
            reply.status = 200
            reply.getheader.side_effect = {
                "Content-Type": "application/xml; charset=UTF-8"
            }.get
            reply.read1.side_effect = [gallica_page(10, 10, 21), b""]
            query = SearchQuery("gallica", "Fictionalzz & Cie", index="dc.creator")
            page = search_records(query, 10, Event())
            request = transport.call_args.args[0]
            address = urlsplit(request.full_url)
            self.assertEqual(address.netloc, "openapi.bnf.fr")
            self.assertEqual(address.path, "/recherche/sru/gallica/1.0.0/sru")
            self.assertEqual(request.get_header("Accept"), "application/xml")
            self.assertFalse(request.has_header("Authorization"))
            self.assertEqual(
                parse_qs(address.query),
                {
                    "version": ["1.2"],
                    "operation": ["searchRetrieve"],
                    "query": ['dc.creator all "Fictionalzz & Cie"'],
                    "startRecord": ["11"],
                    "maximumRecords": ["10"],
                },
            )
            self.assertEqual((page.total, page.omitted, page.next_offset), (21, 0, 20))
            hit = page.hits[0]
            self.assertEqual(hit.title, "École & registre 11")
            self.assertEqual(hit.locator, "https://gallica.bnf.fr/ark:/12148/zz00011")
            self.assertFalse(hit.record.names or hit.record.facts)
            self.assertNotIn("invalid.example", repr(hit))
            with self.assertRaises(ValidationError):
                search_records(query, 20, Event())
            transport.assert_called_once()
            self.assertGreater(recordsearch._NEXT[address.netloc], 106.0)

    def test_gallica_filters_ambiguous_and_duplicate_links(self) -> None:
        """Never infer a destination from an unrelated link or a book title."""
        data = gallica_page(5, 0, 5)
        data = data.replace(b"zz00002", b"zz00001").replace(b"zz00003", b"zz00003?p=1")
        data = data.replace(b"gallica.bnf.fr/ark:/12148/zz00004", b"invalid.example")
        data = data.replace(
            b"zz00005", b"zz00005</dc:identifier><dc:identifier>ark:/12148/zz00006"
        )
        page = parse_page("gallica", data)
        self.assertEqual((len(page.hits), page.omitted), (1, 4))
        self.assertIsNone(page.next_offset)
        self.assertEqual(parse_page("gallica", gallica_page(0, 0, 0)).total, 0)

    def test_gallica_envelope_and_privacy_boundaries(self) -> None:
        """Reject inconsistent, unsafe and diagnostic responses without leaking text."""
        valid = gallica_page()
        for data in (
            valid[:100],
            b"<!DOCTYPE invalid>" + valid,
            valid.replace(b"1.2</srw:version", b"2.0</srw:version"),
            valid.replace(b"<srw:records>", b"<srw:diagnostics/><srw:records>"),
            valid.replace(b"<srw:records>", b"<srw:records/><srw:records>"),
            valid.replace(b"1</srw:recordPosition>", b"2</srw:recordPosition>"),
            gallica_page(10, 0, 12).replace(b"11</srw:next", b"3</srw:next"),
            gallica_page(11, 0, 11),
            gallica_page(0, 0, 1),
            b" " * recordsearch.MAX_RESPONSE + valid,
        ):
            with self.assertRaises(ValidationError) as failure:
                parse_page("gallica", data)
            self.assertNotIn("Fictionalzz", str(failure.exception))
        with patch.object(recordsearch, "build_opener") as builder:
            for query in (
                SearchQuery("gallica", 'Example" or "other'),
                SearchQuery("gallica", "Example", index="other"),
                SearchQuery("archives", "Example", index="dc.title"),
            ):
                with self.assertRaises(ValidationError):
                    search_records(query, 0, Event())
            with patch.object(recordsearch, "etree", None):
                with self.assertRaises(ValidationError):
                    search_records(SearchQuery("gallica", "Example"), 0, Event())
            builder.assert_not_called()

    def test_gallica_windows_parser_guard(self) -> None:
        """Reject an older bundled runtime both before transmission and on replay."""
        with (
            patch.object(recordsearch, "platform", "win32"),
            patch.object(recordsearch, "etree") as parser,
            patch.object(recordsearch, "build_opener") as builder,
        ):
            parser.LIBXML_VERSION = (2, 11, 9)
            with self.assertRaises(ValidationError):
                search_records(SearchQuery("gallica", "Fictionalzz"), 0, Event())
            with self.assertRaises(ValidationError):
                parse_page("gallica", gallica_page())
            builder.assert_not_called()
            parser.fromstring.assert_not_called()
            parser.LIBXML_VERSION = (2, 15, 4)
            self.assertFalse(recordsearch.gallica_unavailable())

    def test_gallica_observes_retry_after(self) -> None:
        """Keep a quota response distinct from no records and never auto-retry."""
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
            patch.object(recordsearch, "monotonic", return_value=100.0),
        ):
            transport = builder.return_value.open
            reply = transport.return_value.__enter__.return_value
            reply.status = 429
            reply.getheader.side_effect = {"Retry-After": "120"}.get
            for _attempt in range(2):
                with self.assertRaises(ValidationError):
                    search_records(SearchQuery("gallica", "Fictionalzz"), 0, Event())
            self.assertEqual(recordsearch._NEXT["openapi.bnf.fr"], 220.0)
            transport.assert_called_once()
            reply.read1.assert_not_called()

    def test_dpla_attribution_and_paging(self) -> None:
        """Use only projected catalogue fields and the verified DPLA item host."""
        payload = dpla_page()
        row = payload["docs"][0]
        row["isShownAt"] = "https://example.invalid/never-follow"
        page = parse_page("dpla", payload)
        (hit,) = page.hits
        self.assertEqual(hit.locator, "https://dp.la/item/" + row["id"])
        self.assertEqual(hit.title, "Imaginary Library · Fictionalzz · School register")
        self.assertFalse(hit.record.names or hit.record.facts)
        self.assertNotIn("never-follow", repr(page))
        self.assertEqual(SearchQuery("dpla", "Gazette").parameters(990)["page"], "100")
        payload.update(start=11, count=23)
        payload["docs"] = [
            {
                "id": f"{index:032x}",
                "sourceResource.title": "Roll",
                "dataProvider": "Library",
            }
            for index in range(10)
        ]
        page = parse_page("dpla", payload, 10)
        self.assertEqual((len(page.hits), page.next_offset), (10, 20))
        for change in (
            {"start": 10},
            {"limit": 11},
            {"count": True},
            {"error": "refused"},
        ):
            with self.assertRaises(ValidationError):
                parse_page("dpla", {**payload, **change}, 10)

    def test_dpla_skips_unattributed_or_unusable_rows(self) -> None:
        """Keep omitted records distinct from an empty catalogue response."""
        payload = dpla_page()
        row = payload["docs"][0]
        rows = [
            dict(row, id="../" + row["id"]),
            dict(row, id="z" * 32),
            dict(row, dataProvider={}),
            dict(row, dataProvider={"name": "\u202e"}),
            {**row, "sourceResource.title": []},
            {**row, "sourceResource.title": {"title": "Unknown"}},
        ]
        payload.update(count=len(rows), docs=rows)
        result = parse_page("dpla", payload)
        self.assertEqual((result.hits, result.omitted), ((), len(rows)))
        payload.update(count=0, docs=[])
        self.assertEqual(parse_page("dpla", payload).omitted, 0)

    def test_trove_paging_and_issue_context(self) -> None:
        """Request only a returned cursor, never the returned next URL."""
        payload = newspaper_page(10)
        records = payload["category"][0]["records"]
        records.update(total=30, nextStart="token+/=")
        page = parse_page("trove", payload)
        self.assertEqual((page.next_offset, page.next_cursor), (10, "token+/="))
        article = page.hits[0]
        self.assertIn("The Fictional Gazette", article.title)
        self.assertIn("1891-05-08", article.title)
        self.assertFalse(article.record.names or article.record.facts)
        self.assertEqual(article.locator, "https://nla.gov.au/nla.news-article700")
        query = SearchQuery("trove", "Gazette", cursor=page.next_cursor)
        self.assertEqual(query.parameters(10)["s"], "token+/=")
        records["s"] = page.next_cursor
        self.assertIsNone(
            parse_page("trove", payload, 10, cursor=page.next_cursor).next_offset
        )
        with self.assertRaises(ValidationError):
            parse_page("trove", payload)
        for cursor in ("", "https://invalid.example/", "one\ntwo", "y" * 513):
            with self.assertRaises(ValidationError):
                replace(query, cursor=cursor).parameters(10)
        with self.assertRaises(ValidationError):
            replace(query, method="wiki", surname="Test").parameters(10)

    def test_trove_unavailable_articles_are_not_evidence(self) -> None:
        """Require consistent article IDs, visible status and source attribution."""
        data = newspaper_page(4)
        rows = data["category"][0]["records"]["article"]
        rows[0]["status"] = "withdrawn"
        rows[1]["identifier"] = "https://invalid.example/"
        rows[2]["title"] = {}
        rows[3]["id"] = "../path"
        self.assertEqual(parse_page("trove", data).omitted, 4)

    def test_archival_identifiers_and_europeana_credit(self) -> None:
        """Use one supported institutional link, without downloading objects."""
        items = [
            {"id": name, "title": ["Register"], "dataProvider": ["Fictional Museum"]}
            for name in ("/123/fictional_17", "/123/..", "/123/%2f", "/123/")
        ]
        items.append(dict(items[0], title=[]))
        payload = {"success": True, "itemsCount": 5, "totalResults": 5, "items": items}
        result = parse_page("europeana", payload)
        self.assertEqual(result.omitted, 4)
        self.assertIn("Fictional Museum", result.hits[0].title)
        self.assertEqual(
            result.hits[0].locator, "https://www.europeana.eu/item/123/fictional_17"
        )
        self.assertEqual(
            SearchQuery("europeana", "imaginary").parameters(10)["start"], "11"
        )
        for field in ({"success": False}, {"itemsCount": True}, {"error": "invalid"}):
            with self.assertRaises(ValidationError):
                parse_page("europeana", {**payload, **field})

        hits: list[dict[str, Any]] = [
            {
                "_id": str(number),
                "_source": {"record": {"naId": number, "title": "Imaginary item"}},
                "sort": [str(number)],
            }
            for number in range(1, 11)
        ]
        hits[1]["_id"] = "99"
        data = {"body": {"hits": {"total": {"value": 11}, "hits": hits}}}
        result = parse_page("nara", data)
        self.assertEqual((result.omitted, result.next_cursor), (1, "10"))
        self.assertEqual(result.hits[0].locator, "https://catalog.archives.gov/id/1")
        query = SearchQuery("nara", "imaginary", cursor=result.next_cursor)
        self.assertEqual(query.parameters(10)["searchAfter"], "10")
        hits[-1]["sort"] = [2.15, "10"]
        self.assertIsNone(parse_page("nara", data).next_offset)

    def test_incomplete_and_untrusted_profiles(self) -> None:
        """Do not reconstruct withheld data or interpret pre-date as exact."""
        page = parse_page(
            "wiki",
            wiki(
                {"Id": 9},
                profile(),
                profile(),
                dict(profile(), Name="../../redirect-9"),
                dict(profile(), Id=4, FirstName="fake\u202erecord"),
            ),
        )
        self.assertEqual((len(page.hits), page.omitted, page.total), (1, 4, 5))
        entry = page.hits[0]
        self.assertEqual(entry.record.names, ("Quintus Fictionalzz",))
        self.assertIsNone(entry.record.facts[0].years)
        self.assertIn("before", entry.record.facts[0].value)
        self.assertEqual(entry.record.facts[-1].years, (1892, 1892))
        self.assertEqual(entry.locator, "https://www.wikitree.com/wiki/Fictionalzz-91")

    def test_wiki_visibility_is_not_inferred_from_a_name(self) -> None:
        """Withhold restricted, redirected and living profiles, even with names."""
        for field, value in (
            ("Privacy", 40),
            ("Privacy", 70),
            ("Privacy", None),
            ("IsLiving", 1),
            ("IsLiving", False),
            ("IsLiving", None),
            ("IsRedirect", 1),
            ("do_not_display", "1"),
        ):
            row = profile()
            if value is None:
                del row[field]
            else:
                row[field] = value
            with self.subTest(field=field, value=value):
                page = parse_page("wiki", wiki(row))
                self.assertEqual((page.hits, page.omitted), ((), 1))
        fields = SearchQuery("wiki", "Example", "Fictionalzz").parameters()["fields"]
        self.assertTrue({"Privacy", "IsLiving", "IsRedirect"} <= set(fields.split(",")))

    def test_wiki_id_disallows_redirects_and_hidden_fields(self) -> None:
        """An exact lookup is not a URL, a list, a name search or a merged ID."""
        query = SearchQuery("wiki_id", "Fictionalzz-91")
        row = profile()
        result = {"page_name": query.terms, "profile": row, "status": 0}
        with patch.object(recordsearch, "_request_json") as request:
            for invalid in (
                replace(query, terms="Fictionalzz-91,Secondzz-1"),
                replace(query, terms="https://example.invalid/Example-1"),
                replace(query, terms="Example-0"),
                replace(query, terms="Example-1\n"),
                replace(query, terms="Space:Example-1"),
                replace(query, surname="Secret"),
                replace(query, birth="1890-01-01"),
            ):
                with self.assertRaises(ValidationError):
                    search_records(invalid, 0, Event())
            with self.assertRaises(ValidationError):
                search_records(query, 10, Event())
            request.assert_not_called()
            request.return_value = [result]
            hit = search_records(query, 0, Event()).hits[0]
            self.assertEqual(hit.record, parse_page("wiki", wiki(row)).hits[0].record)
            endpoint, pairs, _token = request.call_args.args
            self.assertEqual(endpoint, "https://api.wikitree.com/api.php")
            self.assertEqual(set(dict(pairs)), {"key", "action", "appId", "fields"})
            self.assertEqual(dict(pairs)["key"], query.terms)
            self.assertEqual(dict(pairs)["action"], "getProfile")
            malformed: object
            for malformed in (
                [dict(result, page_name="Otherzz-1")],
                [dict(result, profile=dict(row, Name="Otherzz-1"))],
                [dict(result, profile=dict(row, IsLiving=1))],
                [dict(result, status="private record")],
                [dict(result, profile=None)],
                [result, result],
                {},
            ):
                request.return_value = malformed
                with self.assertRaises(ValidationError) as error:
                    search_records(query, 0, Event())
                self.assertNotIn("private record", str(error.exception))

    def test_wiki_relative_request_and_privacy(self) -> None:
        """One explicit relationship, not biography, marriage or further links."""
        member = dict(profile(), Id=42, Privacy=50, Name="Otherzz-2")
        rows = {
            "42": dict(member, marriage_date="1801-02-03", do_not_display="0"),
            "43": dict(member, Id=43, Name="Hiddenzz-3", Privacy=20),
            "44": dict(member, Id=44, Name="Livingzz-4", IsLiving="1"),
            "45": dict(member, Id=45, Name="Secretzz-5", do_not_display="1"),
            "46": dict(member, Id=99, Name="Wrongzz-6"),
            "47": None,
            "900001": profile(),
        }
        for group in ("Parents", "Children", "Siblings", "Spouses"):
            query = WikiRelatives("Fictionalzz-91", "900001", group)
            with patch.object(recordsearch, "_request_json") as request:
                request.return_value = relatives(group, rows)
                page = query.load(Event())
                request.assert_called_once()
                endpoint, pairs, _token = request.call_args.args
                self.assertEqual(endpoint, "https://api.wikitree.com/api.php")
                params = dict(pairs)
                self.assertEqual(params["action"], "getRelatives")
                self.assertEqual(params["keys"], query.key)
                self.assertEqual(params["get" + group], "1")
                self.assertEqual(len(params), 5)
                self.assertNotIn(query.identifier, str(params))
                self.assertNotIn("bio", params["fields"].lower())
                self.assertEqual(
                    (page.total, page.omitted, page.next_offset), (7, 6, None)
                )
                expected = parse_page("wiki", wiki(member)).hits[0]
                self.assertEqual(page.hits[0].record, expected.record)
                self.assertEqual(query.parse(relatives(group, [])).hits, ())
                self.assertEqual(query.parse(relatives(group, {})).hits, ())

    def test_wiki_branches_stop_at_withheld_profiles(self) -> None:
        """Bound both directions, reject disconnected rows and never bridge a hidden parent."""
        people = {
            "900001": dict(profile(), Father=42, Mother=43),
            "42": dict(profile(), Id=42, Name="Examplezz-42", Father=44),
            "43": dict(profile(), Id=43, Name="Examplezz-43", Privacy=20, Mother=45),
            "44": dict(profile(), Id=44, Name="Examplezz-44"),
            "45": dict(profile(), Id=45, Name="Examplezz-45"),
            "46": dict(profile(), Id=46, Name="Examplezz-46", Father=900001),
            "47": dict(profile(), Id=47, Name="Examplezz-47", Mother=46),
            "48": dict(profile(), Id=48, Name="Examplezz-48", Father=47),
            "49": dict(
                profile(), Id=49, Name="Examplezz-49", Mother=900001, IsLiving=1
            ),
        }
        key = {"Id": 900001}
        payload = [
            {"status": "", "resultByKey": {"Fictionalzz-91": key}, "people": people}
        ]
        for group, depth, expected in (
            ("Ancestors", "4", ["42", "44"]),
            ("Descendants", "2", ["46", "47"]),
        ):
            query = WikiRelatives("Fictionalzz-91", "900001", group)
            with patch.object(
                recordsearch, "_request_json", return_value=payload
            ) as request:
                page = query.load(Event())
                request.assert_called_once()
                params = dict(request.call_args.args[1])
                self.assertEqual(params["action"], "getPeople")
                self.assertEqual(params["keys"], query.key)
                self.assertEqual(params[group.lower()], depth)
                self.assertEqual(params["limit"], "100")
                self.assertNotIn("bio", params["fields"].lower())
            self.assertEqual([hit.record.identifier for hit in page.hits], expected)
            self.assertEqual((page.total, page.omitted), (8, 6))
            for wrong in (
                dict(key, Id=42),
                dict(key, status="redirected"),
                dict(key, Name="Otherzz-1"),
            ):
                with self.assertRaises(ValidationError):
                    query.parse(
                        [
                            {
                                "status": "",
                                "resultByKey": {query.key: wrong},
                                "people": people,
                            }
                        ]
                    )
            for status in (0, False, "Maximum number of profiles reached"):
                with self.assertRaises(ValidationError):
                    query.parse([dict(payload[0], status=status)])
            with (
                patch.dict(people, {"900001": dict(profile(), Privacy=40)}),
                self.assertRaises(ValidationError),
            ):
                query.parse(payload)

    def test_refused_branch_does_not_disclose_the_provider_message(self) -> None:
        """An unavailable key is distinct from a successful branch with no matches."""
        query = WikiRelatives("Fictionalzz-91", "900001", "Ancestors")
        refusal = {"status": "private response", "Id": None}
        payload = [{"status": "", "resultByKey": {query.key: refusal}, "people": []}]
        with self.assertRaisesRegex(ValidationError, "WikiTree") as failure:
            query.parse(payload)
        self.assertNotIn("private response", str(failure.exception))

    def test_wiki_relatives_require_the_same_public_anchor(self) -> None:
        """A parallel, renamed, malformed or newly hidden anchor retires the result."""
        query = WikiRelatives("Fictionalzz-91", "900001", "Parents")
        with patch.object(recordsearch, "_request_json") as request:
            for invalid in (
                replace(query, key="../Fictionalzz-91"),
                replace(query, identifier="42&key=1"),
                replace(query, group="Biography"),
            ):
                with self.assertRaises(ValidationError):
                    invalid.load(Event())
            request.assert_not_called()
        item = relatives("Parents", {})[0]["items"][0]
        for invalid_item in (
            dict(item, user_id=5),
            dict(item, key="Otherzz-1"),
            dict(item, user_name="Otherzz-1"),
            dict(item, person=dict(item["person"], Id=44)),
            dict(item, person=dict(item["person"], IsLiving=1)),
            dict(item, person=dict(item["person"], Privacy=40)),
            dict(item, person=dict(item["person"], Name="Otherzz-1")),
            dict(item, person=profile()),
        ):
            with self.assertRaises(ValidationError):
                query.parse([{"items": [invalid_item], "status": 0}])
        for malformed in (
            [{"status": 0, "items": [item, item]}],
            [{"items": [item], "status": False}],
            relatives("Parents", [profile()]),
            relatives("Parents", {str(index): {} for index in range(51)}),
            [],
        ):
            with self.assertRaises(ValidationError):
                query.parse(malformed)

    def test_match_event_dates_describe_documents_not_people(self) -> None:
        """Show returned event dates without assigning a child's year to a witness."""
        dates = ["1812-02-29", "1812-02", "1812", "1811-02-29", "1812-00-03", True]
        rows = [
            {
                "uri": f"https://www.openarchieven.nl/zz:example-{index}",
                "eventtype": "Birth",
                "eventdate": value,
            }
            for index, value in enumerate(dates)
        ]
        query = SearchQuery("match", "Examplezz", birth="1785")
        payload: dict[str, object] = {
            "query": {"name": "Examplezz", "birthyear": 1785},
            "response": {"number_found": len(rows), "docs": rows},
        }
        with patch.object(recordsearch, "_request_json", return_value=payload):
            result = search_records(query, 0, Event())
            self.assertEqual(result.omitted, 3)
            self.assertEqual(
                [item.title for item in result.hits],
                ["Birth · 1812-02-29", "Birth · 1812-02", "Birth · 1812"],
            )
            for item in result.hits:
                self.assertFalse(item.record.names or item.record.facts)
                self.assertNotIn("1785", item.title)
            for echo in (
                {"name": "Otherzz"},
                {"birthyear": 1786},
                {"birthyear": 1785.0},
                {"birthyear": True},
                {"name": ["Examplezz"]},
            ):
                payload["query"] = echo
                with self.assertRaises(ValidationError):
                    search_records(query, 0, Event())

    def test_match_does_not_copy_submitted_fields(self) -> None:
        """Only returned claims can contribute to comparison."""
        row = {
            "uri": "https://www.openarchieven.nl/abc:fictional-1",
            "eventtype": "Birth",
            "eventplace": "Nowhere",
            "archive": "Fictional Register",
        }
        rows = [row] + [
            dict(row, uri=url)
            for url in (
                "https://www.openarchieven.nl.evil.invalid/a:b",
                "https://www.openarchieven.nl@evil.invalid/a:b",
                "file:///example",
                "https://www.openarchieven.nl/a:b?token=secret",
            )
        ]
        page = parse_page(
            "match",
            {
                "query": {"name": "Never put this in evidence", "birthyear": 1818},
                "response": {"docs": rows, "number_found": 5},
            },
        )
        self.assertEqual(page.omitted, 4)
        self.assertNotIn("Never put this", repr(page.hits))
        self.assertEqual(page.hits[0].record.names, ())
        self.assertEqual(page.hits[0].record.facts, ())
        self.assertIn("Nowhere", page.hits[0].title)

    def test_archive_events_use_distinct_names_and_preserve_record_context(
        self,
    ) -> None:
        """Keep different endpoint contracts and do not infer a personal event."""
        row = {
            "archive_code": "zz",
            "identifier": "test-1",
            "url": "https://www.openarchieven.nl/zz:test-1/en",
            "personname": "Returned Fictionalzz",
            "relationtype": "Witness",
            "eventplace": ["Imaginary", "Second place", "Imaginary"],
            "eventdate": {"year": 1812, "month": 4, "day": 2},
        }
        payload = {
            "query": {"start": 10},
            "response": {"number_found": 11, "docs": [row]},
        }
        for method, endpoint, options, fields in (
            (
                "archive_births",
                "getBirths",
                {"event_province": "Province"},
                {"name": "First", "eventprovince": "Province"},
            ),
            (
                "archive_marriages",
                "getMarriages",
                {"second_name": "Second"},
                {"name1": "First", "name2": "Second"},
            ),
            ("archive_deaths", "getDeaths", {}, {"name": "First"}),
        ):
            with (
                self.subTest(method=method),
                patch.object(
                    recordsearch, "_request_json", return_value=payload
                ) as request,
            ):
                query = SearchQuery(
                    method,
                    "First",
                    event_year="1812",
                    event_place="Imaginary",
                    event_province=options.get("event_province", ""),
                    second_name=options.get("second_name", ""),
                )
                page = search_records(query, 10, Event())
                self.assertEqual(
                    request.call_args.args[0],
                    f"https://api.openarchieven.nl/1.1/records/{endpoint}.json",
                )
                self.assertEqual(
                    dict(request.call_args.args[1]),
                    {
                        **fields,
                        "eventyear": "1812",
                        "eventplace": "Imaginary",
                        "number_show": "10",
                        "start": "10",
                    },
                )
                (hit,) = page.hits
                self.assertEqual(hit.archive_key, "zz:test-1")
                self.assertEqual(hit.record.names, ("Returned Fictionalzz",))
                self.assertFalse(hit.record.facts or hit.record.relatives)
                self.assertIn("1812-04-02", hit.title)
                self.assertIn("Imaginary · Second place", hit.title)
                self.assertEqual(hit.title.count("Imaginary"), 1)
        with patch.object(recordsearch, "_request_json") as request:
            for invalid in (
                SearchQuery("archive_marriages", "First"),
                SearchQuery("archive_marriages", "First", second_name="  "),
                SearchQuery("archive_deaths", "First", second_name="Second"),
                SearchQuery("archive_deaths", "First", event_province="Private"),
                SearchQuery("archive_births", "First", event_year="181x"),
                SearchQuery("archive_births", "First", archive_code="zz"),
                SearchQuery("archives", "First", event_year="1812"),
                SearchQuery("archives", "First", exclude_archive=True),
                SearchQuery("archives", "First", country_code="AUS"),
                SearchQuery("transcriptions", "First", country_code="NL"),
                SearchQuery("wiki_id", "Fictionalzz-1", event_place="Private"),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                    search_records(invalid, 0, Event())
            request.assert_not_called()

    def test_archive_scope_and_match_place_arrays(self) -> None:
        """Handle legacy and array places and withhold mixed or conflicting IDs."""
        match = {
            "archive_code": "zz",
            "uri": "https://www.openarchieven.nl/zz:example",
            "eventplace": ["Two", "Places"],
        }
        rows = [
            match,
            dict(match, archive_code="other"),
            dict(match, identifier="other"),
            dict(match, eventplace=[42]),
            dict(match, eventplace=["x"] * 33),
        ]
        page = parse_page(
            "match", {"response": {"number_found": len(rows), "docs": rows}}
        )
        self.assertEqual(page.omitted, 4)
        self.assertEqual(page.hits[0].title, "Two · Places")
        self.assertFalse(page.hits[0].record.facts)
        payload = {
            "response": {
                "number_found": 2,
                "docs": [
                    {"url": f"https://www.openarchieven.nl/{code}:example"}
                    for code in ("zz", "yy")
                ],
            }
        }
        with patch.object(
            recordsearch, "_request_json", return_value=payload
        ) as request:
            for exclude, expected in ((False, "zz:example"), (True, "yy:example")):
                query = SearchQuery(
                    "archives",
                    "First",
                    archive_code="zz",
                    exclude_archive=exclude,
                    country_code="NL",
                    archive_sort="-4",
                )
                result = search_records(query, 0, Event())
                self.assertEqual(result.hits[0].archive_key, expected)
                self.assertEqual(result.omitted, 1)
                parameters = dict(request.call_args.args[1])
                self.assertEqual(
                    parameters.get("not_archive"), "1" if exclude else None
                )
                self.assertEqual(
                    (parameters["country_code"], parameters["sort"]), ("nl", "-4")
                )

    def test_archive_participants_and_empty_results(self) -> None:
        """Retain different roles in one document and tolerate omitted empty docs."""
        self.assertEqual(
            parse_page("archives", {"response": {"number_found": 0}}).hits, ()
        )
        rows = [
            {
                "pid": str(index),
                "url": "https://www.openarchieven.nl/zz:abc/en",
                "relationtype": "Witness",
                "personname": "Test Person",
                "eventdate": {"year": 1850, "month": 1, "day": 6},
            }
            for index in range(10)
        ]
        page = parse_page("archives", {"response": {"docs": rows, "number_found": 12}})
        self.assertEqual(len(page.hits), 10)
        self.assertEqual(page.next_offset, 10)
        self.assertIn("1850-01-06", page.hits[0].title)
        self.assertFalse(page.hits[0].record.facts)

    def test_participant_evidence_never_inherits_record_event(self) -> None:
        """Keep roles linked by ID even if person and relation ordering differs."""
        page = parse_participants("zz:example-1", archive_document())
        self.assertEqual((page.total, page.omitted), (3, 1))
        witness, child = page.hits
        self.assertIn("Witness", witness.title)
        self.assertIn("5 August 1860", witness.title)
        self.assertNotIn("Child", witness.title)
        self.assertIn("Child", child.title)
        self.assertEqual(child.record.names, ("Quintus Fictionalzz",))
        self.assertEqual(
            [fact.value for fact in witness.record.facts], ["Elsewhere", "Printer"]
        )
        self.assertFalse(child.record.facts)
        self.assertNotIn("not-an-approved-host", repr(page))
        self.assertNotEqual(witness.record.identifier, child.record.identifier)
        self.assertTrue(child.cites(witness.locator + "/en"))

    def test_ambiguous_participant_references_fail_closed(self) -> None:
        """Reject a different record, ambiguous IDs, broken roles or excessive rows."""
        document = archive_document()
        for payload in (
            {"error_code": 1},
            dict(document, Source={"RecordGUID": "other"}),
            dict(document, Source={}),
            dict(document, Person=document["Person"] * 2),
            dict(document, Event=[document["Event"]] * 2),
            dict(
                document, RelationEP={"PersonKeyRef": "other", "EventKeyRef": "Event1"}
            ),
            dict(document, RelationEP=[document["RelationEP"][0]] * 257),
        ):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                parse_participants("zz:example-1", payload)

    def test_direct_archive_record_only_sends_validated_identifiers(self) -> None:
        """Never visit a pasted URL or forward any fragments, queries or accounts."""
        key = "zz:example-1"
        link = "https://www.openarchieven.nl/" + key
        with patch.object(
            recordsearch, "_request_json", return_value=archive_document()
        ) as send:
            for item in (
                link + "?data=hidden",
                link + "#part",
                "https://example.org/" + key,
                "zz:%2F",
                "zz:abc/def",
            ):
                with self.assertRaises(ValidationError):
                    search_records(SearchQuery("archive_record", item), 0, Event())
            with self.assertRaises(ValidationError):
                search_records(SearchQuery("archive_record", key), 10, Event())
            send.assert_not_called()
            for item in (key, link, link + "/en"):
                result = search_records(SearchQuery("archive_record", item), 0, Event())
                self.assertEqual(len(result.hits), 2)
                self.assertEqual(
                    send.call_args.args[:2],
                    (
                        "https://api.openarchieven.nl/1.1/records/show.json",
                        [
                            ("archive", "zz"),
                            ("identifier", "example-1"),
                            ("lang", "en"),
                        ],
                    ),
                )
                self.assertEqual(result.hits[0].locator, link)
            with self.assertRaises(ValidationError):
                search_records(
                    SearchQuery("archive_record", "zz:different"), 0, Event()
                )

    def test_single_record_transport_discloses_only_key(self) -> None:
        """Never use a response URL or additional search fields for a detail call."""
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            for key in (
                "https://example.invalid",
                "zz:record&extra=1",
                "zz:../file",
                "zz:",
            ):
                with self.assertRaises(ValidationError):
                    load_participants(key, Event())
            builder.assert_not_called()
            response = builder.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [json.dumps(archive_document()).encode(), b""]
            self.assertEqual(load_participants("zz:example-1", Event()).total, 3)
            request = builder.return_value.open.call_args.args[0]
            self.assertEqual(
                request.full_url,
                "https://api.openarchieven.nl/1.1/records/show.json?archive=zz&identifier=example-1&lang=en",
            )
            builder.return_value.open.assert_called_once()

    def test_transcriptions_remain_excerpts_not_identity_claims(self) -> None:
        """Require the page's own link, omit markup highlights and reject controls."""
        query = SearchQuery("transcriptions", '"Fictional words"')
        self.assertEqual(
            query.parameters(10),
            {"q": query.terms, "start": "10", "number_show": "10", "lang": "en"},
        )
        row = {
            "id": "NL-Test_1.23_04",
            "uri": "https://www.openarchieven.nl/transcripties/toon/NL-Test_1.23_04",
            "source_archive": {"name": "Fictional archive"},
            "snippets": ["Marked <em>words</em> and <b>plain text</b>"],
        }
        rows = [
            row,
            dict(row, id="other"),
            dict(row, snippets=["a\u202eb"]),
            dict(row, snippets=["x"] * 6),
        ]
        page = parse_page(
            "transcriptions", {"response": {"docs": rows, "number_found": len(rows)}}
        )
        self.assertEqual(page.omitted, 3)
        hit = page.hits[0]
        self.assertEqual(hit.excerpts, ("Marked words and <b>plain text</b>",))
        self.assertFalse(hit.archive_key or hit.record.names or hit.record.facts)
        self.assertNotIn("words", hit.title)

    def test_transcription_directory_requires_consistent_parents(self) -> None:
        """Follow only selected IDs, never directory links or a guessed level."""
        for browse, level, row, code in (
            (
                TranscriptionBrowse(),
                TranscriptionLevel.ARCHIVES,
                {"archive_code": "zz", "name": "Test"},
                "zz",
            ),
            (
                TranscriptionBrowse("zz"),
                TranscriptionLevel.COLLECTIONS,
                {"nr": "1.23", "title": "Example"},
                "1.23",
            ),
            (
                TranscriptionBrowse("zz", "1.23"),
                TranscriptionLevel.INVENTORIES,
                {"nr": "005", "title": "Volume"},
                "005",
            ),
        ):
            parents = {
                "archive_code": browse.archive_code or None,
                "archive_number": browse.archive_number or None,
            }
            entry = dict(row, count=5, url="https://example.invalid/")
            data = {"level": level.value, "docs": [entry]}
            payload = {"filters": parents, "response": data}
            with (
                self.subTest(level=level),
                patch.object(
                    recordsearch, "_request_json", return_value=payload
                ) as send,
            ):
                options = browse.load(Event())
                self.assertEqual(options.directory, level)
                self.assertEqual(options.choices[0][0], code)
                self.assertNotIn("example.invalid", options.choices[0][1])
                self.assertEqual(
                    send.call_args.args[:2],
                    (
                        "https://api.openarchieven.nl/1.1/transcriptions/browse.json",
                        [(key, value) for key, value in parents.items() if value]
                        + [("lang", "en")],
                    ),
                )
                for bad in (
                    dict(payload, filters=dict(parents, archive_code="other")),
                    dict(payload, response=dict(data, level=True)),
                    dict(payload, response=dict(data, docs=[entry, entry])),
                    dict(payload, response=dict(data, docs=[dict(entry, count=-1)])),
                    dict(payload, response=dict(data, docs=[entry] * 2001)),
                    dict(payload, error_code=1),
                    None,
                ):
                    send.return_value = bad
                    with self.assertRaises(ValidationError):
                        browse.load(Event())

    def test_transcription_scope_preserves_identifiers_and_years(self) -> None:
        """Do not broaden a scoped search or send filters to another operation."""
        query = SearchQuery(
            "transcriptions",
            "Fictionalzz",
            archive_code="zz",
            archive_number="1.23",
            inventory_number="005",
            year_start="1750",
            year_end="1850",
        )
        expected = {
            "q": "Fictionalzz",
            "start": "10",
            "number_show": "10",
            "lang": "en",
            "archive_code": "zz",
            "archive_number": "1.23",
            "inventory_number": "005",
            "year_start": "1750",
            "year_end": "1850",
        }
        self.assertEqual(query.parameters(10), expected)
        echo = dict(expected, year_start=1750, year_end=1850, start=10, number_show=10)
        with patch.object(recordsearch, "_request_json") as send:
            for invalid in (
                replace(query, method="archives"),
                replace(query, method="wiki_id"),
                replace(query, archive_code=""),
                replace(query, archive_number=""),
                replace(query, inventory_number="005\n"),
                replace(query, archive_number=" 01"),
                replace(query, year_start="1901"),
                replace(query, year_end="0000"),
                replace(query, year_start="188x"),
                replace(query, birth_place="Not for this operation"),
                replace(query, archive_sort="1"),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                    search_records(invalid, 0, Event())
            with self.assertRaises(ValidationError):
                TranscriptionBrowse("", "005").load(Event())
            send.assert_not_called()
            send.return_value = {
                "query": echo,
                "response": {"number_found": 10, "docs": []},
            }
            self.assertFalse(search_records(query, 10, Event()).hits)
            for changed in (
                dict(echo, inventory_number="5"),
                dict(echo, year_end=None),
                {},
                None,
            ):
                send.return_value["query"] = changed
                with self.assertRaises(ValidationError):
                    search_records(query, 10, Event())

    def test_transcription_read_keeps_text_out_of_identity_and_evidence(self) -> None:
        """Transmit one ID, bind the reply, and retain prose only in memory."""
        data = transcription_document()
        with patch.object(recordsearch, "_request_json", return_value=data) as send:
            for value in (data["id"], data["uri"]):
                query = SearchQuery("transcription_page", value)
                page = search_records(query, 0, Event())
                self.assertEqual(
                    send.call_args.args[:2],
                    (
                        "https://api.openarchieven.nl/1.1/transcriptions/show.json",
                        [("id", data["id"]), ("lang", "en")],
                    ),
                )
                self.assertIsNone(page.next_offset)
                (hit,) = page.hits
                self.assertEqual(
                    hit.transcript, data["transcript"].replace("\r\n", "\n")
                )
                self.assertEqual(hit.transcription_id, data["id"])
                self.assertFalse(hit.record.names or hit.record.facts or hit.excerpts)
                self.assertNotIn("Second line", repr(hit))
                source, citation = SearchReview._evidence(hit)
                self.assertEqual(citation.get_page(), data["uri"])
                self.assertNotIn("Second line", source.get_title())
                self.assertTrue(source.get_privacy() and citation.get_privacy())
            self.assertEqual(send.call_count, 2)
            send.return_value = dict(data, transcript="Changed reading")
            revised = search_records(query, 0, Event()).hits[0]
            self.assertNotEqual(revised.record.version, hit.record.version)
            self.assertTrue(hit.cites(revised.locator))

    def test_transcription_read_rejects_untrusted_or_incomplete_pages(self) -> None:
        """Never follow another host, accept changed keys or display invalid text."""
        data = transcription_document()
        query = SearchQuery("transcription_page", data["id"])
        with patch.object(recordsearch, "_request_json") as send:
            for value in (
                data["uri"] + "?private=1",
                "zz_../fake",
                "zz_01#id",
                "https://example.invalid/zz_1",
                "zz_%2f",
            ):
                with self.assertRaises(ValidationError):
                    search_records(replace(query, terms=value), 0, Event())
            with self.assertRaises(ValidationError):
                search_records(query, 10, Event())
            send.assert_not_called()
            for invalid in (
                dict(
                    data,
                    id="zz_1",
                    uri="https://www.openarchieven.nl/transcripties/toon/zz_1",
                ),
                dict(data, uri=data["source_url"]),
                dict(data, error_code=2),
                [],
                *(
                    dict(data, transcript=value)
                    for value in (False, None, "  ", "\x00", "\u202e", "x" * 131073)
                ),
            ):
                send.return_value = invalid
                with self.assertRaises(ValidationError):
                    search_records(query, 0, Event())

    def test_library_metadata_is_not_a_name(self) -> None:
        """Retain the catalogue title only for supported item addresses."""
        rows = [
            {
                "title": "A fictional register",
                "url": "https://www.loc.gov/item/fictional/",
            },
            {"title": "Other site", "url": "https://else.invalid/item/fictional/"},
        ]
        page = parse_page("library", {"results": rows, "pagination": {"total": 2}})
        self.assertEqual(page.omitted, 1)
        self.assertFalse(page.hits[0].record.names)
        self.assertEqual(SearchQuery("library", "test").parameters(10)["sp"], "2")

    def test_open_archives_filters_are_scoped_and_paged(self) -> None:
        """Never pass place or role fields to another service or search mode."""
        query = SearchQuery(
            "archives",
            "Fictionalzz",
            event_place=" East Fictionalzz ",
            birth_place="West Fictionalzz",
            record_role="Bride",
            archive_code="zz-1",
            source_type="Imaginary register",
            archive_sort="5",
        )
        self.assertEqual(
            query.parameters(10),
            {
                "name": "Fictionalzz",
                "eventplace": "East Fictionalzz",
                "birthplace": "West Fictionalzz",
                "relationtype": "Bride",
                "archive_code": "zz-1",
                "sourcetype": "Imaginary register",
                "sort": "5",
                "start": "10",
                "lang": "en",
                "number_show": "10",
            },
        )
        for method in ("transcriptions", "discovery", "library"):
            with self.assertRaises(ValidationError):
                SearchQuery(method, "Fictionalzz", event_place="Private").parameters()
        with self.assertRaises(ValidationError):
            SearchQuery("archives", "Fictionalzz", record_role="Bride\n").parameters()
        for invalid in (
            replace(query, archive_sort="7"),
            replace(query, archive_code="zz&sort=1"),
            replace(query, source_type="test\ruser"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                invalid.parameters()
        for name in ("archive_sort", "archive_code", "source_type"):
            with self.subTest(field=name), self.assertRaises(ValidationError):
                SearchQuery(
                    "wiki_id", "Fictionalzz-1", **{name: getattr(query, name)}
                ).parameters()

    def test_archive_directory_transport_and_identity(self) -> None:
        """Directory traffic carries no query, secret, profile or provider link."""
        for directory, path, row, expected in (
            (
                ArchiveDirectory.ARCHIVES,
                "archives",
                {
                    "archive_code": "zz",
                    "name": "Test",
                    "search": "https://example.invalid/",
                },
                ("zz", "Test · zz"),
            ),
            (
                ArchiveDirectory.SOURCES,
                "sources",
                {"sourcetype": "Testcode", "sourcetypeenglish": "Fictional book"},
                ("Testcode", "Fictional book · Testcode"),
            ),
        ):
            with (
                self.subTest(directory=directory),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                response = builder.return_value.open.return_value.__enter__.return_value
                response.status = 200
                response.getheader.return_value = "identity"
                response.read1.side_effect = [json.dumps([row]).encode(), b""]
                options = directory.load(Event())
                self.assertEqual(options.directory, directory)
                self.assertEqual(options.choices, (expected,))
                builder.return_value.open.assert_called_once()
                request = builder.return_value.open.call_args.args[0]
                self.assertEqual(
                    request.full_url,
                    f"https://api.openarchieven.nl/1.1/stats/{path}.json",
                )
                self.assertIsNone(request.data)
                self.assertFalse(request.has_header("Authorization"))

    def test_archive_directory_rejects_ambiguous_options(self) -> None:
        """An error, duplicated code or bad row is not an empty or partial list."""
        good = {"archive_code": "zz", "name": "Example"}
        for data in (
            {"error_code": 401},
            [good, "string"],
            [good, dict(good, name="Different")],
            [dict(good, archive_code="zz/other")],
            [dict(good, name="a\nname")],
            [good] * 2001,
        ):
            with (
                patch.object(recordsearch, "_request_json", return_value=data),
                self.assertRaises(ValidationError),
            ):
                ArchiveDirectory.ARCHIVES.load(Event())
        with patch.object(recordsearch, "_request_json", return_value=[]):
            self.assertEqual(ArchiveDirectory.SOURCES.load(Event()).choices, ())

    def test_archives_filter_metadata_without_inventing_personal_facts(self) -> None:
        """Respect collection filters, partner credit and immutable host boundaries."""
        row = {
            "id": 19,
            "title": "Imaginary Times",
            "collection": ["Papers Past"],
            "content_partner": ["Fictional Library"],
            "source_url": "https://evil.invalid",
        }
        data = {
            "search": {
                "page": 1,
                "result_count": 2,
                "results": [row, dict(row, id=20, collection=[])],
            }
        }
        papers = parse_page("paperspast", data)
        self.assertEqual(len(papers.hits), 1)
        self.assertEqual(papers.hits[0].locator, "https://digitalnz.org/records/19")
        self.assertIn("Fictional Library", papers.hits[0].title)
        self.assertEqual(len(parse_page("digitalnz", data).hits), 2)
        self.assertEqual(
            SearchQuery("paperspast", "test").parameters()["and[collection][]"],
            "Papers Past",
        )
        for method, response, target in (
            (
                "discovery",
                {
                    "records": [
                        {
                            "id": "ZZ123",
                            "reference": "ZZ 1/2",
                            "title": "Fictional archive",
                        }
                    ],
                    "count": 1,
                },
                "https://discovery.nationalarchives.gov.uk/details/r/ZZ123",
            ),
            (
                "archive",
                {
                    "responseHeader": {"status": 0},
                    "response": {
                        "numFound": 1,
                        "start": 0,
                        "docs": [
                            {"identifier": "zz-fictional", "title": "Fictional archive"}
                        ],
                    },
                },
                "https://archive.org/details/zz-fictional",
            ),
        ):
            hit = parse_page(method, response).hits[0]
            self.assertEqual(hit.locator, target)
            self.assertFalse(hit.record.names or hit.record.facts)

    def test_riksarkivet_birth_and_baptism_are_not_interchangeable(self) -> None:
        """Keep uncertain dates and parents separate from the named child."""
        row = {
            "id": "fake123",
            "objectType": "Register",
            "type": "BirthRecord",
            "caption": "Imaginary register",
            "metadata": {
                "childsName": "Quintus Fictionalzz",
                "fathersName": "Other Fictionalzz",
                "date": "1818, birth or baptism",
                "parish": "Imaginary Parish",
            },
            "_links": {"html": "https://sok.riksarkivet.se/register/fake123"},
        }
        payload = {
            "totalHits": 13,
            "offset": 10,
            "hits": 3,
            "items": [
                row,
                dict(row, id="fake124", type="MarriageRecord"),
                dict(row, _links={"html": "https://sok.riksarkivet.se.invalid/"}),
            ],
        }
        query = SearchQuery("riksarkivet", "Quintus Fictionalzz")
        self.assertEqual(query.parameters(10)["offset"], "10")
        page = parse_page("riksarkivet", payload, 10)
        self.assertEqual(page.omitted, 1)
        birth, marriage = page.hits
        self.assertEqual(birth.record.names, ("Quintus Fictionalzz",))
        self.assertFalse(birth.record.facts or marriage.record.names)
        self.assertIn("birth or baptism", birth.title)
        self.assertNotIn("Other Fictionalzz", repr(page))
        with self.assertRaises(ValidationError):
            parse_page("riksarkivet", payload)
        with self.assertRaises(ValidationError):
            parse_page("riksarkivet", dict(payload, hits=4), 10)

    def test_finna_credits_and_request_fields(self) -> None:
        """Only request public title, ID and institution metadata on each page."""
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            response = builder.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [
                b'{"status":"OK","resultCount":12,"records":['
                b'{"id":"fictional.123","title":"Imaginary book",'
                b'"institutions":[{"translated":"Test Library"}]},'
                b'{"id":"fictional../redirect","title":"Bad link"}]}',
                b"",
            ]
            page = search_records(SearchQuery("finna", "fictional"), 10, Event())
            address = urlsplit(builder.return_value.open.call_args.args[0].full_url)
            self.assertEqual(address.hostname, "api.finna.fi")
            fields = parse_qs(address.query)
            self.assertEqual(fields["field[]"], ["id", "title", "institutions"])
            self.assertEqual(fields["page"], ["2"])
        self.assertEqual(page.omitted, 1)
        self.assertEqual(
            page.hits[0].locator, "https://www.finna.fi/Record/fictional.123"
        )
        self.assertIn("Test Library", page.hits[0].title)
        self.assertFalse(page.hits[0].record.names)
        with self.assertRaises(ValidationError):
            parse_page("finna", {"status": "ERROR", "resultCount": 0, "records": []})

    def test_invalid_event_dates_and_wrong_pages(self) -> None:
        """A day without a month cannot become a month or a January date."""
        rows = [
            {"url": "https://www.openarchieven.nl/zz:abc/en", "eventdate": event}
            for event in ({"year": 1850, "day": 3}, {"year": 1850, "month": 14})
        ]
        data = {"query": {"start": 0}, "response": {"docs": rows, "number_found": 12}}
        self.assertEqual(parse_page("archives", data).omitted, 2)
        with self.assertRaises(ValidationError):
            parse_page("archives", data, 10)
        with self.assertRaises(ValidationError):
            parse_page(
                "library", {"pagination": {"current": 2, "total": 0}, "results": []}
            )
        self.assertEqual(
            parse_page("wiki", wiki(dict(profile(), BirthDate="1818-00-12"))).omitted, 1
        )

    def test_gedbas_listing_is_key_only_and_rejects_ambiguous_files(self) -> None:
        """Require the complete ownership envelope before offering any replacement."""
        key = gedbas_key()
        row = gedbas_record()
        with patch("gramps.gen.utils.gedbas.build_opener") as builder:
            transport = builder.return_value.open
            reply = transport.return_value.__enter__.return_value
            reply.status = 200
            reply.getheader.side_effect = lambda name, default: default
            reply.read1.side_effect = [json.dumps([row]).encode(), b""]
            files = gedbas_files(key, Event())
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].number, 42)
            self.assertNotIn(key, repr(files))
            self.assertNotIn(row["title"], repr(files))
            request = transport.call_args.args[0]
            self.assertEqual(
                request.full_url, "https://gedbas.genealogy.net/database/myFiles"
            )
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.data.count(b"Content-Disposition"), 1)
            self.assertIn(b'name="apiKey"', request.data)
            self.assertNotIn(key, str(request.header_items()))
            self.assertIsInstance(builder.call_args.args[0], recordsearch._NoRedirects)
            for invalid in (
                [row, row],
                [dict(row, id=True)],
                [dict(row, last_updated="2025-03-14")],
                [dict(row, status="PRIVATE")],
                [dict(row, title=key)],
                [dict(row, number_of_persons=-1)],
                [dict(row, description="bad\nheader")],
                [row] * 1001,
                {"error": key},
            ):
                reply.read1.side_effect = [json.dumps(invalid).encode(), b""]
                with self.assertRaises(ValidationError) as caught:
                    gedbas_files(key, Event())
                self.assertNotIn(key, str(caught.exception))
            for invalid_body in (
                b'{"rows":[],"rows":[]}',
                b"[",
                b"x" * (512 * 1024 + 1),
            ):
                reply.read1.side_effect = [invalid_body, b""]
                with self.assertRaises(ValidationError):
                    gedbas_files(key, Event())
            transport.reset_mock()
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                gedbas_files(key, cancelled)
            with self.assertRaises(ValidationError):
                gedbas_files("not a key", Event())
            transport.assert_not_called()

    def test_gedbas_multipart_creation_and_replacement_receipts(self) -> None:
        """Never expose a local path, redirect, send a stale ID or retry a write."""
        key = gedbas_key()
        target = GedbasFile.parse(gedbas_record(), account_id(key))
        text = "0 HEAD\n0 @I1@ INDI\n1 NAME Fictional /Fíle/\n0 TRLR\n"
        new = GedbasUpload("Fictional", "Fictional branch", False, None, text)
        update = replace(new, target=target, downloadable=True)
        self.assertNotIn(text, repr(new))
        with patch("gramps.gen.utils.gedbas.build_opener") as builder:
            transport = builder.return_value.open
            reply = transport.return_value.__enter__.return_value
            reply.getheader.side_effect = lambda name, default: default
            for upload, status, body, number in (
                (new, 204, b"", None),
                (new, 200, b"73\n", 73),
                (update, 200, b"42", 42),
                (update, 200, b"", 42),
            ):
                transport.reset_mock()
                reply.status = status
                reply.read1.side_effect = [body, b""]
                self.assertEqual(publish_gedbas(key, upload, Event()), number)
                transport.assert_called_once()
                request = transport.call_args.args[0]
                self.assertEqual(
                    request.full_url,
                    "https://gedbas.genealogy.net/database/saveWithApiKey",
                )
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(transport.call_args.kwargs["timeout"], 15)
                self.assertIsInstance(
                    builder.call_args.args[0], recordsearch._NoRedirects
                )
                self.assertNotIn(key, str(request.header_items()))
                boundary = request.get_header("Content-type").split("boundary=")[1]
                self.assertTrue(request.data.endswith(f"--{boundary}--\r\n".encode()))
                self.assertIn(b'name="file"; filename="branch.ged"', request.data)
                self.assertIn(text.encode("utf-8") + b"\r\n--", request.data)
                self.assertEqual(request.data.count(key.encode()), 1)
                self.assertEqual(
                    b'name="id"\r\n\r\n42\r\n' in request.data, bool(upload.target)
                )
                self.assertIn(
                    b'name="downloadAllowed"\r\n\r\n'
                    + (b"true" if upload.downloadable else b"false"),
                    request.data,
                )
            for status, body in (
                (200, b"99"),
                (200, b"true"),
                (200, b"1" * 65),
                (200, b"<html>login</html>"),
                (204, b""),
                (307, b""),
                (400, b""),
                (401, b""),
                (403, b""),
                (500, key.encode()),
            ):
                transport.reset_mock()
                reply.status = status
                reply.read1.side_effect = [body, b""]
                with self.assertRaises(ValidationError) as caught:
                    publish_gedbas(key, update, Event())
                transport.assert_called_once()
                self.assertNotIn(key, str(caught.exception))
            transport.reset_mock()
            with self.assertRaises(ValidationError):
                publish_gedbas(gedbas_key("1"), update, Event())
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                publish_gedbas(key, new, cancelled)
            transport.assert_not_called()
            reply.status = 200
            reply.getheader.side_effect = lambda name, default: (
                "2" if name == "Content-Length" else default
            )
            reply.read1.side_effect = [b""]
            with self.assertRaisesRegex(ValidationError, "may have received"):
                publish_gedbas(key, update, Event())
            transport.reset_mock()
            transport.side_effect = TimeoutError(key)
            with self.assertRaisesRegex(ValidationError, "may have received") as caught:
                publish_gedbas(key, new, Event())
            self.assertNotIn(key, str(caught.exception))
            transport.assert_called_once()

    def test_temporary_view_is_one_post_with_no_redirect_or_credentials(self) -> None:
        """Check only fictional payloads; never call the service from tests."""
        text = "0 HEAD\n0 @I1@ INDI\n1 NAME Ánne /Fictional/\n0 TRLR\n"
        with patch("gramps.gen.utils.familyecho.build_opener") as builder:
            transport = builder.return_value.open
            reply = transport.return_value.__enter__.return_value
            reply.status = 200
            reply.getheader.return_value = "identity"
            reply.read1.side_effect = [
                b'{"url":"https://www.familyecho.com/?f=fictional"}',
                b"",
            ]
            self.assertEqual(
                request_view(text, Event()), "https://www.familyecho.com/?f=fictional"
            )
            transport.assert_called_once()
            request = transport.call_args.args[0]
            self.assertEqual(request.full_url, "https://www.familyecho.com/api/")
            self.assertEqual(request.get_method(), "POST")
            self.assertFalse(
                request.has_header("Authorization") or request.has_header("Cookie")
            )
            self.assertEqual(
                parse_qs(request.data.decode()),
                {
                    "format": ["json"],
                    "operation": ["temp_view"],
                    "family": [text],
                    "focus": ["@I1@"],
                },
            )
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                request_view(text, cancelled)
            transport.assert_called_once()
            for status, body in (
                (302, b""),
                (403, b""),
                (429, b""),
                (200, b'{"error":"private text"}'),
                (200, b'{"url":"https://www.familyecho.com@invalid.example/?f=x"}'),
                (200, b'{"url":"http://familyecho.com/?f=x"}'),
                (
                    200,
                    b'{"url":"https://www.familyecho.com/?f=x","error":"private text"}',
                ),
                (200, b'{"url":"https://www.familyecho.com/api/?f=x"}'),
            ):
                transport.reset_mock()
                reply.status = status
                reply.read1.side_effect = [body, b""]
                with self.assertRaises(ValidationError) as failure:
                    request_view(text, Event())
                self.assertNotIn("private text", str(failure.exception))
                transport.assert_called_once()

    def test_errors_are_not_empty_searches(self) -> None:
        """Reject bad statuses, counts, pagination and unknown operations."""
        for method, data in (
            ("wiki", []),
            ("wiki", [dict(wiki()[0], status=False)]),
            ("wiki", [dict(wiki()[0], start=5)]),
            ("wiki", wiki(*[profile()] * 11)),
            ("archives", {"response": {"number_found": 2}}),
            ("match", {"error_code": 21}),
            ("other", {}),
            ("library", None),
        ):
            with self.subTest(method=method), self.assertRaises(ValidationError):
                parse_page(method, data)

    def test_only_allowed_search_terms_leave_grampstree(self) -> None:
        """Inspect the actual request and verify cancellation before transport."""
        query = SearchQuery("wiki", "Imaginary & Co", "O'Example", "1804-02-29")
        with (
            patch.dict(recordsearch._NEXT, {}, clear=True),
            patch.object(recordsearch, "build_opener") as builder,
        ):
            response = builder.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.getheader.return_value = "identity"
            response.read1.side_effect = [
                b'[{"status":0,"matches":[],"total":0,"start":0}]',
                b"",
            ]
            self.assertEqual(search_records(query, 0, Event()).total, 0)
            request = builder.return_value.open.call_args.args[0]
            address = urlsplit(request.full_url)
            self.assertEqual(address.hostname, "api.wikitree.com")
            self.assertEqual(parse_qs(address.query)["FirstName"], [query.terms])
            self.assertFalse(request.has_header("Cookie"))
            self.assertFalse(request.has_header("Authorization"))
            cancelled = Event()
            cancelled.set()
            with self.assertRaises(ValidationError):
                search_records(SearchQuery("archives", "test"), 0, cancelled)
            builder.return_value.open.assert_called_once()

    def test_bad_fields_never_issue_requests(self) -> None:
        """Hidden fields, invalid dates and caller-supplied endpoints fail closed."""
        with patch.object(recordsearch, "build_opener") as builder:
            for query in (
                SearchQuery("wiki", "One", "Two", "1818-02-29"),
                SearchQuery("match", "One", birth="18x8"),
                SearchQuery("archives", "Test", death="1900-01-01"),
                SearchQuery("library", "Invalid\nname"),
                SearchQuery("https://example.invalid/", "Test"),
            ):
                with self.assertRaises(ValidationError):
                    search_records(query, 0, Event())
            builder.assert_not_called()

    def test_response_boundaries_and_error_redaction(self) -> None:
        """Do not follow redirections or surface search terms from transport errors."""
        for status, body in (
            (302, b""),
            (429, b""),
            (200, b"X" * (1024 * 1024 + 1)),
            (200, b'{"response":{},"response":{"number_found":0}}'),
            (200, b"\xff"),
            (200, TimeoutError("secret")),
        ):
            with (
                self.subTest(status=status),
                patch.dict(recordsearch._NEXT, {}, clear=True),
                patch.object(recordsearch, "build_opener") as builder,
            ):
                response = builder.return_value.open.return_value.__enter__.return_value
                response.status = status
                response.getheader.return_value = "identity"
                response.read1.side_effect = [body, b""]
                with self.assertRaises(ValidationError) as failure:
                    search_records(SearchQuery("archives", "secret"), 0, Event())
                self.assertNotIn("secret", str(failure.exception))
                if status != 200:
                    response.read1.assert_not_called()
        response = MagicMock(status=302)
        self.assertIs(
            recordsearch._NoRedirects().https_response(MagicMock(), response), response
        )


# -------------------------------------------------------------------------
# SearchReviewTest
# -------------------------------------------------------------------------
class SearchReviewTest(unittest.TestCase):
    """Use the real SQLite undo journal, without a live tree or provider."""

    def setUp(self) -> None:
        """Bind an anonymous catalogue entry to a fictional local person."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.database = make_database("sqlite")
        self.database.load(folder.name)
        self.addCleanup(self.database.close)
        self.person = Person()
        self.person.get_primary_name().set_first_name("Quintus Fictionalzz")
        self.other = Person()
        with DbTxn("Fictional record review", self.database) as txn:
            self.database.add_person(self.person, txn)
            self.database.add_person(self.other, txn)
        self.active = self.person.handle
        self.hit = parse_page("wiki", wiki(profile())).hits[0]
        self.review = replace(
            SearchReview.capture(self.database, self.active),
            history=HintHistory("fictional", self.directory / "decisions"),
        )

    def test_family_context_respects_local_privacy_in_both_directions(self) -> None:
        """A private family or participation must not surface through a name match."""
        family = Family()
        self.other.get_primary_name().set_first_name("Aster Fictionalzz")
        family.set_mother_handle(self.other.handle)
        link = ChildRef()
        link.ref = self.person.handle
        family.add_child_ref(link)
        with DbTxn("Fictional household", self.database) as txn:
            self.database.add_family(family, txn)
            self.person.add_parent_family_handle(family.handle)
            self.other.add_family_handle(family.handle)
            self.database.commit_person(self.person, txn)
            self.database.commit_person(self.other, txn)
        for person in (self.person, self.other):
            current = SearchReview.capture(self.database, person.handle)
            self.assertEqual(len(current.local.relatives), 1)
        for hidden in (link, family, self.other, self.other.get_primary_name()):
            with DbTxn("Withhold one part of the link", self.database) as txn:
                hidden.set_privacy(True)
                self.database.commit_family(family, txn)
                self.database.commit_person(self.other, txn)
            self.assertFalse(
                SearchReview.capture(self.database, self.active).local.relatives
            )
            if hidden is family or hidden is link:
                self.assertFalse(
                    SearchReview.capture(
                        self.database, self.other.handle
                    ).local.relatives
                )
            hidden.set_privacy(False)

    def test_ambiguous_child_link_is_not_a_public_match(self) -> None:
        """An extra public link must not expose a duplicate private child reference."""
        self.other.get_primary_name().set_first_name("Aster Fictionalzz")
        family = Family()
        family.set_mother_handle(self.other.handle)
        for private in (True, False):
            link = ChildRef()
            link.ref = self.person.handle
            link.set_privacy(private)
            family.add_child_ref(link)
        with DbTxn("Duplicate fictional child", self.database) as transaction:
            self.database.add_family(family, transaction)
            self.person.add_parent_family_handle(family.handle)
            self.other.add_family_handle(family.handle)
            self.database.commit_person(self.person, transaction)
            self.database.commit_person(self.other, transaction)
        for person in (self.person, self.other):
            self.assertFalse(
                SearchReview.capture(self.database, person.handle).local.relatives
            )

    def test_index_citation_is_private_exact_and_undoable(self) -> None:
        """Reopening the same reference cannot attach a duplicate or replace facts."""
        table = FreeBMDIndex.parse(b"Name,Volume,Page\nQuintus Fictionalzz,03,0012")
        hit = table.compare(0).hits[0]
        handle = self.review.cite(self.database, self.active, hit)
        citation = self.database.get_citation_from_handle(handle)
        source = self.database.get_source_from_handle(
            citation.require_reference_handle()
        )
        self.assertEqual(citation.get_page(), hit.locator)
        self.assertIn('Volume: "03"', citation.get_page())
        self.assertTrue(citation.get_privacy() and source.get_privacy())
        self.assertNotIn("Quintus", source.get_title())
        self.assertIn("not verified", source.get_publication_info())
        person = self.database.get_person_from_handle(self.active)
        self.assertFalse(person.get_event_ref_list())
        second = FreeBMDIndex.parse(
            b"Volume\tPage\tName\n03\t0012\tQuintus Fictionalzz"
        )
        again = second.compare(2).hits[0]
        self.assertEqual(again.record.identifier, hit.record.identifier)
        with self.assertRaises(ValidationError):
            SearchReview.capture(self.database, self.active).cite(
                self.database, self.active, again
            )
        self.database.undo()
        self.assertEqual(self.database.get_number_of_sources(), 0)
        self.assertEqual(self.database.get_number_of_citations(), 0)
        self.database.redo()
        self.assertEqual(self.database.get_number_of_citations(), 1)

    def test_dpla_credit_and_private_citation(self) -> None:
        """Retain DPLA provenance without copying the catalogue into a person."""
        hit = parse_page("dpla", dpla_page()).hits[0]
        handle = self.review.cite(self.database, self.active, hit)
        citation = self.database.get_citation_from_handle(handle)
        source = self.database.get_source_from_handle(
            citation.require_reference_handle()
        )
        self.assertEqual(source.get_title(), "DPLA · " + hit.title)
        self.assertTrue(citation.get_privacy() and source.get_privacy())
        self.assertEqual(citation.get_page(), hit.locator)
        self.database.undo()
        self.assertEqual(self.database.get_number_of_sources(), 0)
        self.database.redo()
        self.assertEqual(self.database.get_number_of_citations(), 1)

    def test_trove_citation_keeps_locator_without_caching_heading(self) -> None:
        """Link the issue without persisting Trove catalogue text in the source."""
        article = parse_page("trove", newspaper_page()).hits[0]
        handle = self.review.cite(self.database, self.active, article)
        citation = self.database.get_citation_from_handle(handle)
        source = self.database.get_source_from_handle(
            citation.require_reference_handle()
        )
        self.assertEqual(citation.get_page(), article.locator)
        self.assertTrue(citation.get_privacy() and source.get_privacy())
        self.assertNotIn("Gazette", source.get_title())
        self.assertNotIn("wedding", source.get_title())
        self.database.undo()
        self.assertEqual(self.database.get_number_of_citations(), 0)

    def test_participant_and_listing_share_one_citation(self) -> None:
        """Keep independent decisions but do not duplicate the same document."""
        witness, child = parse_participants("zz:example-1", archive_document()).hits
        self.review.decide(self.database, self.active, witness, "rejected")
        self.assertFalse(self.review.decision(child))
        self.review.cite(self.database, self.active, child)
        listing = parse_page(
            "archives",
            {"response": {"number_found": 1, "docs": [{"url": child.locator + "/en"}]}},
        ).hits[0]
        fresh = SearchReview.capture(self.database, self.active)
        with patch.object(
            self.database,
            "get_citation_from_handle",
            wraps=self.database.get_citation_from_handle,
        ) as lookup:
            self.assertEqual(
                fresh.cited_ids(
                    self.database, self.active, (witness, child, listing, self.hit)
                ),
                {item.record.identifier for item in (witness, child, listing)},
            )
            lookup.assert_called_once()
        with self.assertRaises(ValidationError):
            fresh.cite(self.database, self.active, listing)
        self.assertEqual(self.database.get_number_of_citations(), 1)
        self.database.undo()
        self.assertEqual(self.database.get_number_of_citations(), 0)

    def test_late_citation_read_cannot_overwrite_a_newer_edit(self) -> None:
        """An edit during duplicate detection invalidates the entire group."""
        database = self.database
        self.review.cite(database, self.active, self.hit)
        fresh = SearchReview.capture(database, self.active)
        hits = FreeBMDIndex.parse(b"Name,Page\nOne,1\nTwo,2").compare(0).hits

        def cb_changed(_handle: CitationHandle) -> object:
            """Commit a separate edit after the reviewed person has been read."""
            person = database.get_person_from_handle(self.active)
            person.get_primary_name().set_first_name("Later fictional edit")
            with DbTxn("Later edit", database) as transaction:
                database.commit_person(person, transaction)
            return DEFAULT

        with (
            patch.object(
                database,
                "get_citation_from_handle",
                wraps=database.get_citation_from_handle,
                side_effect=cb_changed,
            ),
            patch.object(database, "add_source", wraps=database.add_source) as add,
        ):
            with self.assertRaises(ValidationError):
                fresh.cite_many(database, self.active, hits)
            add.assert_not_called()
        self.assertEqual(database.get_number_of_citations(), 1)
        self.assertEqual(database.get_number_of_sources(), 1)
        self.assertEqual(
            database.get_person_from_handle(self.active)
            .get_primary_name()
            .get_first_name(),
            "Later fictional edit",
        )

    def test_missing_existing_citation_does_not_permit_a_second_copy(self) -> None:
        """An unreadable reference is not evidence that the record is new."""
        database = self.database
        self.review.cite(database, self.active, self.hit)
        fresh = SearchReview.capture(database, self.active)
        with patch.object(database, "get_citation_from_handle", return_value=None):
            with self.assertRaises(HandleError):
                fresh.cite(database, self.active, self.hit)
        self.assertEqual(database.get_number_of_citations(), 1)
        self.assertEqual(database.get_number_of_sources(), 1)

    def test_diagram_requires_public_deaths_and_birth_relationships(self) -> None:
        """Keep IDs, evidence, private data and other relationships out of the preview."""
        with self.assertRaises(ValidationError):
            EchoPreview.capture(self.database, self.active)
        with DbTxn("Fictional public branch", self.database) as transaction:
            mother = Person()
            self.database.add_person(mother, transaction)
            for person, name in (
                (self.person, "Child"),
                (self.other, "Parent"),
                (mother, "Adoptive"),
            ):
                person.get_primary_name().set_first_name(name)
                death = LifeEvent()
                death.set_type(EventType(EventType.DEATH))
                death.set_description("Never send this")
                recorded = Date()
                recorded.set_yr_mon_day(1897, 1, 2)
                death.set_date_object(recorded)
                self.database.add_event(death, transaction)
                event_ref = EventRef()
                event_ref.set_reference_handle(death.handle)
                person.set_death_ref(event_ref)
                self.database.commit_person(person, transaction)
            family = Family()
            family.set_father_handle(self.other.handle)
            family.set_mother_handle(mother.handle)
            child = ChildRef()
            child.set_reference_handle(self.active)
            child.set_mother_relation(ChildRefType.ADOPTED)
            family.add_child_ref(child)
            self.database.add_family(family, transaction)
            self.person.add_parent_family_handle(family.handle)
            self.database.commit_person(self.person, transaction)
        preview = EchoPreview.capture(self.database, self.active)
        key = gedbas_key()
        target = GedbasFile.parse(gedbas_record(), account_id(key))

        def capture(depth: int = 2) -> GedbasPreview:
            """Build the matching permanent publication using the same fictional branch."""
            return GedbasPreview.capture(
                self.database, self.active, depth, "Test", "Test only", False, target
            )

        with self.assertRaises(ValidationError):
            capture(7)
        publication = capture()
        self.assertIn("1 NAME Parent", publication.upload.text)
        self.assertEqual(publication.upload.text.count("2 DATE 1897"), 2)
        self.assertNotIn("Parent", capture(0).upload.text)
        for excluded in (
            "Adoptive",
            "Never send this",
            self.active,
            family.handle,
            key,
        ):
            self.assertNotIn(excluded, publication.upload.text)
        self.assertEqual(
            publication.approve(capture(), key, "42", (target,)), publication.upload
        )
        for current, supplied, number, files in (
            (capture(1), key, "42", (target,)),
            (capture(), gedbas_key("2"), "42", (target,)),
            (capture(), key, "042", (target,)),
            (capture(), key, "42", ()),
            (capture(), key, "42", (replace(target, people=9),)),
            (capture(), key, "42", (replace(target, updated="2025-04-15T00:00:00Z"),)),
        ):
            with self.assertRaises(ValidationError):
                publication.approve(current, supplied, number, files)
        self.assertIn("1 NAME Parent", preview.text)
        self.assertIn("1 CHIL @I1@", preview.text)
        self.assertEqual(preview.text.count(" INDI"), 2)
        for excluded in (
            "Adoptive",
            "1897",
            "Never send this",
            self.active,
            family.handle,
        ):
            self.assertNotIn(excluded, preview.text)
        with self.assertRaises(ValidationError):
            preview.reviewed_text(self.database, self.other.handle)
        with DbTxn("Privacy change", self.database) as transaction:
            self.other.get_primary_name().set_privacy(True)
            self.database.commit_person(self.other, transaction)
        with self.assertRaises(ValidationError):
            preview.reviewed_text(self.database, self.active)
        self.assertNotIn("Parent", EchoPreview.capture(self.database, self.active).text)
        self.assertNotIn("Parent", capture().upload.text)
        with self.assertRaises(ValidationError):
            publication.approve(capture(), key, "42", (target,))
        with DbTxn("Private event", self.database) as transaction:
            reference = self.person.get_death_ref()
            if reference is None:
                self.fail("Missing fixture death reference")
            reference.set_privacy(True)
            self.database.commit_person(self.person, transaction)
        with self.assertRaises(ValidationError):
            EchoPreview.capture(self.database, self.active)

    def test_review_snapshot_cannot_cross_an_edit_during_lookup(self) -> None:
        """Reject both mixed snapshots and decisions about an out-of-date lead."""
        database = self.database
        read = database.get_person_from_handle

        def cb_read(handle: PersonHandle) -> Person | None:
            """Edit another record after the database returned the selected person."""
            found = read(handle)
            if handle == self.active:
                self.other.set_privacy(not self.other.get_privacy())
                with DbTxn("Fictional change during read", database) as transaction:
                    database.commit_person(self.other, transaction)
            return found

        with patch.object(database, "get_person_from_handle", side_effect=cb_read):
            with self.subTest(operation="decide"), self.assertRaises(ValidationError):
                self.review.decide(database, self.active, self.hit, "rejected")
            with self.subTest(operation="capture"), self.assertRaises(ValidationError):
                SearchReview.capture(database, self.active)
        self.assertFalse(self.review.decision(self.hit))

    def test_ephemeral_databases_do_not_share_a_review_journal(self) -> None:
        """The SQLite memory sentinel is not an identity for local feedback."""
        with patch.object(self.database, "get_save_path", return_value=":memory:"):
            review = SearchReview.capture(self.database, self.active)
            self.assertIsNone(review.history)
            with self.assertRaises(ValidationError):
                review.decide(self.database, self.active, self.hit, "ignored")

    def test_decisions_do_not_copy_provider_or_tree_information(self) -> None:
        """Remember the version without making review outcomes into evidence."""
        review = self.review
        self.assertTrue(
            assess_hint(review.local, self.hit.record, HintSettings())["matches"]
        )
        for action in ("deferred", "ignored", "rejected", "reopened"):
            review.decide(self.database, self.active, self.hit, action)
            self.assertEqual(review.decision(self.hit), action)
            if action in ("ignored", "rejected"):
                with self.assertRaises(ValidationError):
                    review.cite(self.database, self.active, self.hit)
        changed = parse_page("wiki", wiki(dict(profile(), BirthLocation="Other"))).hits[
            0
        ]
        self.assertEqual(review.decision(changed), "")
        files = list((self.directory / "decisions").rglob("*.json"))
        self.assertTrue(files)
        for path in files:
            value = path.read_text(encoding="utf-8")
            self.assertNotIn("Fictionalzz", value)
            self.assertNotIn(self.active, value)
            self.assertNotIn("Imaginary Vale", value)
        self.assertEqual(self.database.get_number_of_sources(), 0)

    def test_private_evidence_is_a_single_undo_step(self) -> None:
        """Keep facts untouched, prevent duplicates and restore the full record."""
        database = self.database
        before = database.get_person_from_handle(self.active).serialize()
        handle = self.review.cite(database, self.active, self.hit)
        person = database.get_person_from_handle(self.active)
        self.assertEqual(person.get_citation_list(), [handle])
        self.assertFalse(person.get_event_ref_list())
        citation = database.get_citation_from_handle(handle)
        source = database.get_source_from_handle(citation.require_reference_handle())
        self.assertTrue(source.get_privacy() and citation.get_privacy())
        self.assertIn("WikiTree", source.get_title())
        self.assertIn(self.hit.retrieved, source.get_publication_info())
        self.assertEqual(citation.get_page(), self.hit.locator)
        with self.assertRaises(ValidationError):
            SearchReview.capture(database, self.active).cite(
                database, self.active, self.hit
            )
        database.undo()
        self.assertEqual(
            database.get_person_from_handle(self.active).serialize(), before
        )
        self.assertEqual(database.get_number_of_sources(), 0)
        self.assertEqual(database.get_number_of_citations(), 0)
        database.redo()
        self.assertEqual(
            database.get_person_from_handle(self.active).get_citation_list(), [handle]
        )

    def test_reviewed_group_is_one_private_undo_step(self) -> None:
        """Retain each source and its locator, never a new person or event."""
        database = self.database
        before = database.get_person_from_handle(self.active).serialize()
        rows = FreeBMDIndex.parse(b"Name,Page\nFictionalzz,09\nFictionalzz,11")
        hits = rows.compare(0).hits
        handles = self.review.cite_many(database, self.active, hits)
        self.assertEqual(len(handles), 2)
        person = database.get_person_from_handle(self.active)
        self.assertEqual(person.get_citation_list(), list(handles))
        for handle, hit in zip(handles, hits):
            citation = database.get_citation_from_handle(handle)
            self.assertTrue(citation.get_privacy())
            self.assertEqual(citation.get_page(), hit.locator)
            source = database.get_source_from_handle(
                citation.require_reference_handle()
            )
            self.assertTrue(source.get_privacy())
        self.assertFalse(person.get_event_ref_list())
        database.undo()
        self.assertEqual(
            database.get_person_from_handle(self.active).serialize(), before
        )
        self.assertEqual(database.get_number_of_sources(), 0)
        self.assertEqual(database.get_number_of_citations(), 0)
        database.redo()
        self.assertEqual(
            database.get_person_from_handle(self.active).get_citation_list(),
            list(handles),
        )

    def test_group_rechecks_every_destination_before_writing(self) -> None:
        """Repeated, rejected and stale items must not partially save the group."""
        database = self.database
        rows = FreeBMDIndex.parse(b"Name,Page\nOne,1\nTwo,2\nThree,3\nFour,4")
        hits = rows.compare(0).hits
        archive = parse_page(
            "match",
            {
                "response": {
                    "number_found": 1,
                    "docs": [
                        {
                            "uri": "https://www.openarchieven.nl/zz:test",
                            "archive": "Fictional",
                        }
                    ],
                }
            },
        ).hits[0]
        translated = replace(
            archive,
            record=replace(
                archive.record,
                sources=(
                    replace(
                        archive.record.sources[0],
                        locator=archive.locator.removesuffix("/en") + "/en",
                    ),
                ),
            ),
        )
        self.review.decide(database, self.active, hits[1], "rejected")
        with patch.object(database, "add_source", wraps=database.add_source) as add:
            for group in (
                (),
                hits,
                (hits[0], hits[0]),
                hits[:2],
                (archive, translated),
            ):
                with self.assertRaises(ValidationError):
                    self.review.cite_many(database, self.active, group)
            add.assert_not_called()
        self.review.cite(database, self.active, hits[2])
        current = SearchReview.capture(database, self.active)
        with self.assertRaises(ValidationError):
            current.cite_many(database, self.active, (hits[0], hits[2]))
        self.assertEqual(database.get_number_of_sources(), 1)
        self.assertEqual(database.get_number_of_citations(), 1)

    def test_group_failure_rolls_back_earlier_sources(self) -> None:
        """An unavailable second write must leave no links or orphaned evidence."""
        database = self.database
        add = database.add_citation
        hits = (self.hit, parse_page("dpla", dpla_page()).hits[0])
        with patch.object(database, "add_citation", wraps=add) as save:
            save.side_effect = [DEFAULT, OSError("Fictional write failure")]
            with self.assertRaises(OSError):
                self.review.cite_many(database, self.active, hits)
            self.assertEqual(save.call_count, 2)
        self.assertEqual(database.get_number_of_sources(), 0)
        self.assertEqual(database.get_number_of_citations(), 0)
        self.assertFalse(
            database.get_person_from_handle(self.active).get_citation_list()
        )

    def test_stale_or_readonly_target_cannot_change_tree(self) -> None:
        """Reject changed selections, revisions, database instances and permissions."""
        database = self.database
        for target, active in (
            (database, self.other.handle),
            (MagicMock(), self.active),
        ):
            with self.assertRaises(ValidationError):
                self.review.cite(target, active, self.hit)
        with (
            patch.object(database, "readonly", True),
            self.assertRaises(ValidationError),
        ):
            self.review.cite(database, self.active, self.hit)
        with DbTxn("Fictional revision", database) as txn:
            database.add_person(Person(), txn)
        with self.assertRaises(ValidationError):
            self.review.cite(database, self.active, self.hit)
        self.assertEqual(database.get_number_of_sources(), 0)

    def test_failed_owner_commit_leaves_no_orphans(self) -> None:
        """Roll back source and citation together if the owner commit fails."""
        with (
            patch.object(self.database, "commit_person", side_effect=OSError()),
            self.assertRaises(OSError),
        ):
            self.review.cite(self.database, self.active, self.hit)
        self.assertEqual(self.database.get_number_of_sources(), 0)
        self.assertEqual(self.database.get_number_of_citations(), 0)
        self.assertFalse(
            self.database.get_person_from_handle(self.active).get_citation_list()
        )
