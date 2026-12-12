#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps Developers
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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#

"""Preserve family FACT event details alongside custom family attributes."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from io import BytesIO, StringIO
from base64 import b64decode
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.cli.user import User
from gramps.gen.lib import EventRoleType, NoteType
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.lib import libgedcom

HEADER = """0 HEAD
1 SOUR Fictional compatibility fixture
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR {charset}
0 @I1@ INDI
1 NAME Fictional /Parent/
1 FAMS @F1@
0 @I2@ INDI
1 NAME Fictional /Witness/
0 @S1@ SOUR
1 TITL Fictional register
0 @N1@ NOTE Referenced evidence
0 @F1@ FAM
1 HUSB @I1@
"""


# -------------------------------------------------------------------------
# FamilyFactImportTest
# -------------------------------------------------------------------------
class FamilyFactImportTest(unittest.TestCase):
    """Exercise actual imports into an isolated in-memory database."""

    def import_fact(self, fact: str, charset: str = "UTF-8") -> tuple:
        """Import a fictional family and retain its database until cleanup."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        media_path = Path(directory.name) / "fictional.png"
        media_path.write_bytes(
            b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX1kAAAAASUVORK5CYII="
            )
        )
        encoding = {"UTF-8": "utf-8", "UNICODE": "utf-16", "ANSEL": "ascii"}[charset]
        fixture = (
            HEADER.format(charset=charset)
            + fact.replace("fictional.png", media_path.as_posix())
            + "0 TRLR\n"
        ).encode(encoding)
        database = SQLite()
        database.load(":memory:")
        self.addCleanup(database.close)
        output = StringIO()
        user = User(error=output, callback=lambda *args: None)
        user._fileout = output
        stream = BytesIO(fixture)
        stage = libgedcom.GedcomStageOne(stream)
        stage.parse()
        stream.seek(0)
        parser = libgedcom.GedcomParser(
            database, stream, "fictional-family-facts.ged", user, stage, False, None
        )
        parser.parse_gedcom_file(False)
        family = database.get_family_from_handle(next(database.iter_family_handles()))
        self.assertEqual(parser.number_of_errors, 0, parser.errors)
        return database, family, parser

    def test_simple_attribute_keeps_literal_type_evidence_and_citation_date(
        self,
    ) -> None:
        """Citation DATE and inline-note subtrees belong to attribute evidence."""
        database, family, parser = self.import_fact("""1 FACT blue
2 TYPE BIRT
2 NOTE Attribute evidence
3 CONT Second line
2 SOUR @S1@
3 DATA
4 DATE 5 MAY 1902
3 PAGE Page 7
2 NOTE @N1@
""")
        self.assertEqual(parser.number_of_errors, 0)
        self.assertEqual(database.get_number_of_events(), 0)
        (attribute,) = family.get_attribute_list()
        self.assertEqual(str(attribute.get_type()), "BIRT")
        self.assertEqual(attribute.get_value(), "blue")
        notes = [
            database.get_note_from_handle(handle)
            for handle in attribute.get_note_list()
        ]
        self.assertEqual(
            [note.get() for note in notes],
            ["Attribute evidence\nSecond line", "Referenced evidence"],
        )
        citation = database.get_citation_from_handle(attribute.get_citation_list()[0])
        self.assertEqual(citation.get_date_object().get_ymd(), (1902, 5, 5))
        self.assertEqual(citation.get_page(), "Page 7")

    def test_event_keeps_date_place_media_privacy_notes_and_witness(self) -> None:
        """Event callbacks receive a real event handle and preserve all details."""
        database, family, parser = self.import_fact("""1 FACT Moved together
2 TYPE Residence
2 DATE 3 MAR 1900
2 PLAC Fictional Town
2 NOTE Event evidence
2 SOUR @S1@
3 PAGE Page 8
2 _PRIV 1
2 OBJE
3 FILE fictional.png
3 FORM png
3 TITL Fictional image
2 _WITN @I2@
3 TYPE WITNESS_OF_MARRIAGE
""")
        self.assertEqual(parser.number_of_errors, 0)
        self.assertEqual(family.get_attribute_list(), [])
        (reference,) = family.get_event_ref_list()
        self.assertEqual(int(reference.get_role()), EventRoleType.FAMILY)
        event = database.get_event_from_handle(reference.ref)
        self.assertEqual(event.get_date_object().get_ymd(), (1900, 3, 3))
        self.assertEqual(event.get_description(), "Moved together")
        self.assertTrue(event.get_privacy())
        self.assertEqual(
            database.get_place_from_handle(event.get_place_handle()).get_title(),
            "Fictional Town",
        )
        self.assertEqual(len(event.get_media_list()), 1)
        media = database.get_media_from_handle(event.get_media_list()[0].ref)
        self.assertEqual(Path(media.get_path()).name, "fictional.png")
        self.assertTrue(Path(media.get_path()).is_file())
        self.assertEqual(len(event.get_citation_list()), 1)
        note = database.get_note_from_handle(event.get_note_list()[0])
        self.assertEqual(note.get(), "Event evidence")
        self.assertEqual(int(note.get_type()), NoteType.EVENT)
        witness = next(
            database.get_person_from_handle(handle)
            for handle in database.iter_person_handles()
            if database.get_person_from_handle(handle).get_primary_name().get_surname()
            == "Witness"
        )
        (witness_ref,) = witness.get_event_ref_list()
        self.assertEqual(witness_ref.ref, event.handle)
        self.assertEqual(int(witness_ref.get_role()), EventRoleType.WITNESS)

    def test_sibling_fact_boundaries_and_supported_encodings(self) -> None:
        """An event in the next FACT cannot change a simple attribute's route."""
        for charset in ("UTF-8", "UNICODE", "ANSEL"):
            with self.subTest(charset=charset):
                database, family, parser = self.import_fact(
                    """1 FACT first
2 TYPE Custom first
2 NOTE Long evidence
3 CONT More evidence
2 SOUR @S1@
3 PAGE 1
1 FACT moved
2 TYPE Residence
2 DATE 3 MAR 1900
2 PLAC Fictional Town
1 FACT last
2 TYPE Custom last
""",
                    charset,
                )
                self.assertEqual(parser.number_of_errors, 0)
                self.assertEqual(
                    [attr.get_value() for attr in family.get_attribute_list()],
                    ["first", "last"],
                )
                self.assertEqual(database.get_number_of_events(), 1)
                self.assertEqual(database.get_number_of_places(), 1)

    def test_missing_empty_or_duplicate_type_retains_event_route(self) -> None:
        """Ambiguous TYPE cannot silently turn into an Identification Number."""
        for fields in ("", "2 TYPE\n", "2 TYPE First\n2 TYPE Second\n"):
            with self.subTest(fields=fields):
                database, family, _parser = self.import_fact("1 FACT value\n" + fields)
                self.assertEqual(family.get_attribute_list(), [])
                self.assertEqual(database.get_number_of_events(), 1)
                event = database.get_event_from_handle(
                    family.get_event_ref_list()[0].ref
                )
                self.assertEqual(event.get_description(), "value")

    def test_malformed_descendants_keep_existing_event_semantics(self) -> None:
        """Legacy parsing exposes descendants of TYPE and referenced NOTE."""
        for owner in (
            "2 TYPE Status\n",
            "2 TYPE Status\n2 NOTE @N1@\n",
            "2 TYPE Status\n2 NOTE @N\n3 CONC 1@\n",
        ):
            with self.subTest(owner=owner):
                database, family, parser = self.import_fact(
                    "1 FACT value\n" + owner + "3 DATE 1900\n3 PLAC Fictional Town\n"
                )
                self.assertEqual(parser.number_of_errors, 0)
                self.assertEqual(family.get_attribute_list(), [])
                event = database.get_event_from_handle(
                    family.get_event_ref_list()[0].ref
                )
                self.assertEqual(event.get_date_object().get_year(), 1900)
                self.assertEqual(database.get_number_of_places(), 1)

    def test_unbuffered_reference_continuation_keeps_event_semantics(self) -> None:
        """A newest buffered NOTE can still receive unread continuations."""
        database, family, parser = self.import_fact("""1 FACT value
2 TYPE Status
2 SOUR @S1@
3 PAGE 1
3 QUAY 2
2 NOTE @N
3 CONC 1@
3 DATE 1900
""")
        self.assertEqual(parser.number_of_errors, 0)
        self.assertEqual(family.get_attribute_list(), [])
        event = database.get_event_from_handle(family.get_event_ref_list()[0].ref)
        self.assertEqual(event.get_date_object().get_year(), 1900)

    def test_place_only_fact_uses_event_route(self) -> None:
        """An undated place is still structured event information."""
        database, family, parser = self.import_fact(
            "1 FACT value\n2 TYPE Residence\n2 PLAC Fictional Town\n"
        )
        self.assertEqual(parser.number_of_errors, 0)
        self.assertEqual(family.get_attribute_list(), [])
        self.assertEqual(database.get_number_of_places(), 1)

    def test_long_attribute_stops_at_next_xref_record(self) -> None:
        """A raw cross-reference boundary must retain literal attribute types."""
        database, family, _parser = self.import_fact("""1 FACT value
2 TYPE BIRT
2 SOUR @S1@
3 PAGE 1
3 DATA
4 DATE 1900
4 TEXT Fictional evidence
0 @F2@ FAM
""")
        (attribute,) = family.get_attribute_list()
        self.assertEqual(str(attribute.get_type()), "BIRT")
        self.assertEqual(database.get_number_of_events(), 0)
        self.assertEqual(database.get_number_of_families(), 2)

    def test_malformed_fact_level_retains_legacy_event_date(self) -> None:
        """Classification must use the same subtree boundary as its parser."""
        database, family, _parser = self.import_fact(
            "2 FACT value\n3 TYPE Status\n2 DATE 1900\n"
        )
        self.assertEqual(family.get_attribute_list(), [])
        event = database.get_event_from_handle(family.get_event_ref_list()[0].ref)
        self.assertEqual(event.get_date_object().get_year(), 1900)

    def test_description_note_keeps_event_description_and_exposed_date(self) -> None:
        """Legacy Description notes do not consume subordinate event details."""
        for note in ("Description: text", "Descript\n3 CONC ion: text"):
            with self.subTest(note=note):
                database, family, _parser = self.import_fact(
                    "1 FACT value\n2 TYPE Status\n2 SOUR @S1@\n3 PAGE 1\n"
                    "3 QUAY 2\n2 NOTE " + note + "\n3 DATE 1900\n"
                )
                self.assertEqual(family.get_attribute_list(), [])
                event = database.get_event_from_handle(
                    family.get_event_ref_list()[0].ref
                )
                self.assertEqual(event.get_description(), "text")
                self.assertEqual(event.get_date_object().get_year(), 1900)

    def test_lookahead_preserves_decoder_lexer_state_and_diagnostics(self) -> None:
        """Peeking must leave exact subsequent input and diagnostic counts intact."""
        content = """1 FACT value
2 TYPE Status
2 SOUR @S1@
3 PAGE 1
3 QUAY 2
2 NOTE Evidence{special}
3 SOUR @S1@
4 PAGE 2
1 FACT next
2 TYPE Next
0 TRLR
"""
        variants = (
            (
                libgedcom.UTF8Reader,
                ("UTF-8",),
                content.format(special=" é").encode("utf-8"),
            ),
            (
                libgedcom.UTF8Reader,
                ("UTF_8_SIG",),
                content.format(special=" é").encode("utf-8-sig"),
            ),
            (libgedcom.UTF16Reader, (), content.format(special=" é").encode("utf-16")),
            (libgedcom.AnsiReader, (), content.format(special="\x7f").encode("latin1")),
            (libgedcom.CP1252Reader, (), content.format(special=" é").encode("cp1252")),
            (libgedcom.AnselReader, (), content.format(special="\x01").encode("ascii")),
            (
                libgedcom.AnselReader,
                (),
                content.format(special=" \xe2e").encode("latin1"),
            ),
        )
        for reader_type, args, fixture in variants:
            with self.subTest(reader=reader_type.__name__):
                outcomes = []
                for peek in (False, True):
                    messages: list[str] = []
                    reader = reader_type(BytesIO(fixture), messages.append, *args)
                    lexer = libgedcom.Lexer(reader, messages.append)
                    fact = lexer.readline()
                    if peek:
                        before = (
                            list(lexer.current_list),
                            lexer.index,
                            lexer.cnt,
                            lexer.eof,
                            reader.ifile.tell(),
                            list(messages),
                        )
                        self.assertTrue(lexer.is_attribute_fact(fact.level))
                        after = (
                            list(lexer.current_list),
                            lexer.index,
                            lexer.cnt,
                            lexer.eof,
                            reader.ifile.tell(),
                            list(messages),
                        )
                        self.assertEqual(after, before)
                    lines = []
                    while line := lexer.readline():
                        lines.append(
                            (line.level, line.token, str(line.data), line.line)
                        )
                    outcomes.append((lines, messages))
                self.assertEqual(outcomes[0], outcomes[1])
