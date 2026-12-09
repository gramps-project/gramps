#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps Development Team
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Check import confinement, bounded parsing and state recovery."""

# -------------------------------------------------------------------------
# Python modules
# -------------------------------------------------------------------------
import gzip
import io
import ntpath
import os
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, mock_open, patch
from xml.parsers.expat import ExpatError

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.plugins.importer import (
    importcsv,
    importgedcom,
    importgpkg,
    importvcard,
    importxml,
)
from gramps.plugins.export import exportpkg
from gramps.plugins.importer.importvcard import VCardParser
from gramps.plugins.lib import libprogen
from gramps.cli.user import User
from gramps.gen.db import DbTxn
from gramps.gen.lib import DNAMatch, DNATest, Media
from gramps.gen.plug._importanalysis import (
    ImportAnalysisLimits,
    ImportAnalysisStatus,
)
from gramps.gen.proxy import PrivateProxyDb
from gramps.gen.utils.file import media_path_full
from gramps.plugins.db.dbapi.sqlite import SQLite


# -------------------------------------------------------------------------
# PackageSafetyTest
# -------------------------------------------------------------------------
class PackageSafetyTest(unittest.TestCase):
    """Use disposable media roots, without reading a real family tree."""

    def setUp(self) -> None:
        """Prepare an empty media root and a mocked XML importer."""
        self.temporary = tempfile.TemporaryDirectory(prefix="gramps-import-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.package = self.root / "family.gpkg"
        self.destination = self.media / "family.gpkg.media"
        self.database = Mock()
        self.database.get_mediapath.return_value = str(self.media)
        self.user = Mock()

    def write_package(self, members: list[tarfile.TarInfo]) -> None:
        """Create a synthetic package containing fixed, non-private content.

        :param members: Additional member metadata for the test.
        """
        with tarfile.open(self.package, "w:gz") as archive:
            xml = tarfile.TarInfo("data.gramps")
            xml.size = len(b"<database/>")
            archive.addfile(xml, io.BytesIO(b"<database/>"))
            for member in members:
                content = io.BytesIO(b"media") if member.isfile() else None
                if member.isfile():
                    member.size = 5
                archive.addfile(member, content)

    def import_package(self) -> Mock:
        """Run the production package entry point with XML parsing isolated.

        :returns: The XML import mock, for checking whether it was reached.
        """
        with patch.object(importgpkg, "importData", return_value=True) as importer:
            importgpkg.impData(self.database, str(self.package), self.user)
        return importer

    def write_reviewable_package(
        self, extra_member: tarfile.TarInfo | None = None
    ) -> None:
        """Write a valid fictional XML package and optional archive entry."""
        xml_data = (
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'>"
            b"<people><person handle='_P1' change='0'/></people></database>"
        )
        with tarfile.open(self.package, "w:gz") as archive:
            xml_member = tarfile.TarInfo("data.gramps")
            xml_member.size = len(xml_data)
            archive.addfile(xml_member, io.BytesIO(xml_data))
            media_member = tarfile.TarInfo("media/photo.jpg")
            media_member.size = 5
            archive.addfile(media_member, io.BytesIO(b"photo"))
            if extra_member is not None:
                archive.addfile(extra_member)

    def analyse_package(
        self, limits: ImportAnalysisLimits | None = None, cancelled: bool = False
    ):
        """Analyze a fictional package without calling its extracting importer."""
        with self.package.open("rb") as source:
            return importgpkg.analyse_import(
                source,
                limits=limits or ImportAnalysisLimits(),
                cancelled=lambda: cancelled,
            )

    def test_package_analysis_counts_embedded_xml_without_extracting(self) -> None:
        """Embedded XML and package members are inspected in memory only."""
        self.write_reviewable_package()
        before = self.package.read_bytes()
        analysis = self.analyse_package()
        records = analysis.categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE)
        self.assertIn("People: 1", records.summary)
        self.assertIn("1 additional package files", records.summary)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.package.read_bytes(), before)

    def test_package_analysis_rejects_unsafe_paths_before_any_extraction(self) -> None:
        """A traversal member yields an incomplete review and writes nothing."""
        marker = self.root / "sentinel.txt"
        marker.write_text("unchanged", encoding="utf-8")
        traversal = tarfile.TarInfo("../sentinel.txt")
        traversal.type = tarfile.DIRTYPE
        self.write_reviewable_package(traversal)
        analysis = self.analyse_package()
        records = analysis.categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.INCOMPLETE)
        self.assertIn("Unsafe path", records.reason)
        self.assertEqual(marker.read_text(encoding="utf-8"), "unchanged")
        self.assertFalse(self.destination.exists())

    def test_package_analysis_limits_and_cancellation_remain_incomplete(self) -> None:
        """Outer compressed/decompressed limits bound the package scan."""
        self.write_reviewable_package()
        for limits, cancelled in (
            (ImportAnalysisLimits(source_bytes=1), False),
            (ImportAnalysisLimits(decompressed_bytes=1), False),
            (ImportAnalysisLimits(max_elements=1), False),
            (ImportAnalysisLimits(), True),
        ):
            with self.subTest(limits=limits, cancelled=cancelled):
                analysis = self.analyse_package(limits=limits, cancelled=cancelled)
                self.assertIs(
                    analysis.categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )

    def test_nested_media_and_legacy_hardlinks(self) -> None:
        """Valid packages keep media and safely copy older hard-link entries."""
        media = tarfile.TarInfo("pictures/photo.jpg")
        duplicate = tarfile.TarInfo("pictures/copy.jpg")
        duplicate.type = tarfile.LNKTYPE
        duplicate.linkname = media.name
        self.write_package([media, duplicate])
        importer = self.import_package()
        importer.assert_called_once()
        self.user.notify_error.assert_not_called()
        self.assertEqual((self.destination / media.name).read_bytes(), b"media")
        self.assertEqual((self.destination / duplicate.name).read_bytes(), b"media")
        self.assertFalse((self.destination / "data.gramps").exists())

    def test_unsafe_paths_fail_before_import(self) -> None:
        """Traversal, absolute paths and Windows alternate streams are rejected."""
        marker = self.root / "sentinel.txt"
        marker.write_text("unchanged", encoding="utf-8")
        for name in (
            "../sentinel.txt",
            "../../sentinel.txt",
            "..\\sentinel.txt",
            str(marker),
            "/absolute.txt",
            "C:/outside.txt",
            "C:relative.txt",
            "//server/share/file",
            "photo.jpg:stream",
            "NUL.txt",
            "pictures/COM1",
            "pictures/LPT\u00b2.txt",
            "pictures/alias. ",
        ):
            with self.subTest(name=name):
                self.write_package([tarfile.TarInfo(name)])
                self.import_package().assert_not_called()
                self.assertFalse(self.destination.exists())
                self.assertEqual(marker.read_text(encoding="utf-8"), "unchanged")

    def test_symlinks_special_files_and_escaping_hardlinks(self) -> None:
        """Package metadata never creates OS links, devices or named pipes."""
        for kind in (
            tarfile.SYMTYPE,
            tarfile.FIFOTYPE,
            tarfile.CHRTYPE,
            tarfile.LNKTYPE,
        ):
            with self.subTest(kind=kind):
                member = tarfile.TarInfo("pictures/unsafe")
                member.type = kind
                member.linkname = "../../outside"
                self.write_package([member])
                self.import_package().assert_not_called()
                self.assertFalse(self.destination.exists())

    def test_existing_media_directory_is_preserved(self) -> None:
        """An existing destination is never removed or overwritten."""
        self.destination.mkdir()
        original = self.destination / "original.txt"
        original.write_bytes(b"original")
        self.write_package([])
        self.import_package().assert_not_called()
        self.assertEqual(original.read_bytes(), b"original")

    def test_truncated_archive_can_be_retried(self) -> None:
        """A failed extraction leaves no owned directory blocking a retry."""
        self.package.write_bytes(b"not a tar archive")
        self.import_package().assert_not_called()
        self.assertFalse(self.destination.exists())
        self.write_package([])
        self.import_package().assert_called_once()

    def test_native_export_stores_regular_media_contents(self) -> None:
        """Repeated source files are packaged as data, not filesystem links."""
        photo = self.media / "photo.jpg"
        photo.write_bytes(b"media")
        self.database.get_media_handles.return_value = ["M1", "M2"]
        self.database.get_media_from_handle.return_value.get_path.return_value = (
            "photo.jpg"
        )
        with patch.object(exportpkg, "XmlWriter") as writer:
            writer.return_value.write_handle.side_effect = lambda stream: stream.write(
                b"<database/>"
            )
            self.assertTrue(
                exportpkg.PackageWriter(
                    self.database, str(self.package), self.user
                ).export()
            )
        with tarfile.open(self.package) as archive:
            media = [member for member in archive if member.name.startswith("media/")]
            self.assertEqual(len(media), 2)
            self.assertTrue(all(member.isfile() for member in media))
        self.import_package().assert_called_once()
        self.assertEqual((self.destination / "media/000001.jpg").read_bytes(), b"media")

    def test_truncated_gzip_archive_is_cleaned_up(self) -> None:
        """A truncated compressed stream is reported and its directory removed."""
        self.package.write_bytes(gzip.compress(b"\0" * 10240)[:12])
        self.import_package().assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_native_export_preserves_privacy_filter(self) -> None:
        """Path rewriting does not reintroduce excluded records or media bytes."""
        database = SQLite()
        database.load(":memory:")
        self.addCleanup(database.close)
        database.set_mediapath(str(self.media))
        with DbTxn("Filtered synthetic media", database) as transaction:
            for private in (False, True):
                name = "private.jpg" if private else "public.jpg"
                (self.media / name).write_bytes(name.encode("ascii"))
                media = Media()
                media.set_path(name)
                media.set_description(name)
                media.set_privacy(private)
                database.add_media(media, transaction)
        options = Mock()
        options.get_filtered_database.return_value = PrivateProxyDb(database)
        self.assertTrue(
            exportpkg.writeData(database, str(self.package), self.user, options)
        )
        options.parse_options.assert_called_once()
        with tarfile.open(self.package) as archive:
            members = [member for member in archive if member.name.startswith("media/")]
            self.assertEqual(len(members), 1)
            content = archive.extractfile(members[0])
            assert content is not None
            with content:
                self.assertEqual(content.read(), b"public.jpg")
            content = archive.extractfile("data.gramps")
            assert content is not None
            with content:
                xml = gzip.decompress(content.read())
                self.assertIn(b"public.jpg", xml)
                self.assertNotIn(b"private.jpg", xml)

    def test_native_package_preserves_master_dna_records(self) -> None:
        """Unfiltered native packaging retains master's additional record types."""
        database = SQLite()
        database.load(":memory:")
        self.addCleanup(database.close)
        test = DNATest()
        test.set_kit_id("SYNTHETIC-KIT")
        match = DNAMatch()
        match.set_shared_cm(123.5)
        with DbTxn("Synthetic DNA", database) as transaction:
            handle = database.add_dnatest(test, transaction)
            match.set_subject_test_handle(handle)
            match_handle = database.add_dnamatch(match, transaction)
        user = User(callback=lambda *args, **kwargs: None, quiet=True)
        user._fileout = io.StringIO()
        self.assertTrue(
            exportpkg.PackageWriter(database, str(self.package), user).export()
        )
        restored = SQLite()
        restored.load(":memory:")
        self.addCleanup(restored.close)
        restored.set_mediapath(str(self.media))
        self.assertIsNotNone(importgpkg.impData(restored, str(self.package), user))
        self.assertEqual(restored.get_number_of_dnatests(), 1)
        self.assertEqual(restored.get_number_of_dnamatches(), 1)
        self.assertEqual(
            restored.get_dnatest_from_handle(handle).get_kit_id(), "SYNTHETIC-KIT"
        )
        self.assertEqual(
            restored.get_dnamatch_from_handle(match_handle).get_shared_cm(), 123.5
        )

    def test_filtered_dna_preserves_existing_package(self) -> None:
        """Unsupported DNA filtering is rejected before opening the archive."""
        database = SQLite()
        database.load(":memory:")
        self.addCleanup(database.close)
        filtered = PrivateProxyDb(database)
        self.package.write_bytes(b"previous native package")
        for count in (1, None):
            with (
                self.subTest(count=count),
                patch.object(database, "get_number_of_dnatests", return_value=count),
                patch.object(database, "get_dnatest_handles") as handles,
            ):
                self.assertFalse(
                    exportpkg.PackageWriter(
                        filtered, str(self.package), self.user
                    ).export()
                )
                handles.assert_not_called()
                self.assertEqual(self.package.read_bytes(), b"previous native package")

    def test_native_package_roundtrip_with_media_outside_base(self) -> None:
        """Parent-relative media keeps its bytes and links after relocation."""
        database = SQLite()
        database.load(":memory:")
        self.addCleanup(database.close)
        database.set_mediapath(str(self.media))
        original = self.root / "outside.jpg"
        original.write_bytes(b"outside media")
        media = Media()
        media.set_path("../outside.jpg")
        media.set_mime_type("image/jpeg")
        with DbTxn("Synthetic media", database) as transaction:
            handle = database.add_media(media, transaction)
        original_path = database.get_media_from_handle(handle).get_path()
        user = User(callback=lambda *args, **kwargs: None, quiet=True)
        user._fileout = io.StringIO()
        self.assertTrue(
            exportpkg.PackageWriter(database, str(self.package), user).export()
        )
        self.assertEqual(
            database.get_media_from_handle(handle).get_path(), original_path
        )
        self.assertEqual(original.read_bytes(), b"outside media")
        # Remove only this test's original, proving that recovery uses the copy.
        original.unlink()
        for index, base in enumerate((str(self.media), None, "")):
            with self.subTest(base=base):
                package = self.root / ("restore-%d.gpkg" % index)
                package.write_bytes(self.package.read_bytes())
                restored = SQLite()
                restored.load(":memory:")
                self.addCleanup(restored.close)
                restored.set_mediapath(base)
                existing = Media()
                existing.set_path("existing.jpg")
                with DbTxn("Existing media", restored) as transaction:
                    existing_handle = restored.add_media(existing, transaction)
                with patch.object(
                    importgpkg, "media_path", return_value=str(self.media)
                ):
                    self.assertIsNotNone(
                        importgpkg.impData(restored, str(package), user)
                    )
                self.assertEqual(restored.get_mediapath(), base)
                self.assertEqual(
                    restored.get_media_from_handle(existing_handle).get_path(),
                    "existing.jpg",
                )
                recovered = restored.get_media_from_handle(handle)
                self.assertEqual(
                    Path(media_path_full(restored, recovered.get_path())).read_bytes(),
                    b"outside media",
                )


# -------------------------------------------------------------------------
# ParserSafetyTest
# -------------------------------------------------------------------------
class ParserSafetyTest(unittest.TestCase):
    """Check finite parsing and state restoration on malformed inputs."""

    def test_package_paths_resolve_only_extracted_media(self) -> None:
        """Legacy absolute paths and portable names find only packaged copies."""
        parser = object.__new__(importxml.GrampsParser)
        key = os.path.normcase(os.path.normpath("photos/medal.jpg"))
        extracted = str(
            Path(tempfile.gettempdir()) / "package" / "photos" / "medal.jpg"
        )
        parser.package_media_paths = {key: extracted}
        for source in ("photos/medal.jpg", "/photos/medal.jpg", r"C:\photos\medal.jpg"):
            with self.subTest(source=source):
                self.assertEqual(parser._resolve_media_path(source), extracted)
        for source in ("missing.jpg", "https://example.invalid/medal.jpg"):
            self.assertEqual(parser._resolve_media_path(source), source)
        parser.package_media_paths = None
        self.assertEqual(
            parser._resolve_media_path("photos/medal.jpg"), "photos/medal.jpg"
        )

    def test_progen_failure_restores_signals_and_progress(self) -> None:
        """A failed import transaction restores database and GUI state."""
        parser = object.__new__(libprogen.ProgenParser)
        parser.option = {"prim_person": True, "prim_family": False, "prim_child": False}
        parser.fname = "tree.def"
        parser.bname = "tree"
        parser.dbase = Mock()
        parser.uistate = True
        parser.progress = Mock()
        with (
            patch.object(
                libprogen, "_get_defname", return_value=("tree.def", "tree.def")
            ),
            patch.object(libprogen, "PG30Def") as definition,
            patch.object(libprogen, "_read_mem", return_value=[]),
            patch.object(libprogen, "_read_recs", return_value=[]),
            patch.object(libprogen, "DbTxn"),
            patch.object(parser, "_ProgenParser__display_message"),
            patch.object(
                parser, "create_tags", side_effect=ValueError("invalid record")
            ),
        ):
            definition.return_value.tables = {
                "Genealogical": SimpleNamespace(
                    parms={"field_father": "father", "field_mother": "mother"}
                )
            }
            with self.assertRaises(ValueError):
                parser.parse_progen_file()
        parser.dbase.disable_signals.assert_called_once()
        parser.dbase.enable_signals.assert_called_once()
        parser.dbase.request_rebuild.assert_called_once()
        parser.progress.close.assert_called_once()

    def test_vcard_unterminated_parameters(self) -> None:
        """Malformed quoted properties return without restarting the search."""
        for value in ('FN;TYPE="home:bad', 'FN;TYPE="home:bad"', ":bad", "FN"):
            with self.subTest(value=value):
                self.assertEqual(VCardParser.name_value_split(value), ())

    def test_vcard_valid_quoted_colons_and_groups(self) -> None:
        """Quoted parameter colons do not change the property delimiter."""
        self.assertEqual(
            VCardParser.name_value_split('item1.FN;TYPE="home:work":A:B'),
            ('FN;TYPE="home:work"', "A:B"),
        )

    def test_xml_counts_plain_and_compressed_input(self) -> None:
        """Ordinary progress and person counts are retained for both formats."""
        content = '<database>\n  <person id="I1"/>\n</database>'
        with tempfile.TemporaryDirectory(prefix="gramps-xml-") as temporary:
            filename = Path(temporary) / "tree.gramps"
            for compressed in (False, True):
                with self.subTest(compressed=compressed):
                    data = content.encode("utf-8")
                    filename.write_bytes(gzip.compress(data) if compressed else data)
                    counter = importxml.LineParser(str(filename))
                    self.assertEqual(counter.get_count(), 3)
                    self.assertEqual(counter.get_person_count(), 1)

    def test_xml_long_compressed_line_abandons_progress_estimate(self) -> None:
        """A compressed long line need not be fully allocated for progress."""
        with tempfile.TemporaryDirectory(prefix="gramps-xml-") as temporary:
            filename = Path(temporary) / "tree.gramps"
            filename.write_bytes(gzip.compress(b"x" * (1024 * 1024)))
            counter = importxml.LineParser(str(filename))
            self.assertEqual(counter.get_count(), 0)

    def test_xml_progress_scan_has_a_total_budget(self) -> None:
        """Many short compressed lines also stop the optional counting pass."""
        with tempfile.TemporaryDirectory(prefix="gramps-xml-") as temporary:
            filename = Path(temporary) / "tree.gramps"
            filename.write_bytes(gzip.compress(b"x\n" * 100))
            with patch.object(importxml.LineParser, "MAX_SCAN_LENGTH", 32):
                self.assertEqual(importxml.LineParser(str(filename)).get_count(), 0)

    def test_xml_unreadable_counter_does_not_mask_error(self) -> None:
        """An unopened file does not cause an UnboundLocalError during cleanup."""
        with (
            patch.object(importxml, "open", side_effect=OSError("unreadable")),
            patch.object(importxml, "GZIP_OK", False),
        ):
            self.assertEqual(importxml.LineParser("absent.gramps").get_count(), 0)

    def test_xml_truncated_gzip_is_reported(self) -> None:
        """A truncated gzip header or payload produces a handled import error."""
        with tempfile.TemporaryDirectory(prefix="gramps-xml-") as temporary:
            filename = Path(temporary) / "truncated.gramps"
            data = gzip.compress(b"<database>\n</database>\n")
            for damaged in (data[:12], data[:-6]):
                with self.subTest(size=len(damaged)):
                    filename.write_bytes(damaged)
                    self.assertEqual(importxml.LineParser(str(filename)).get_count(), 0)
                    database = SQLite()
                    database.load(":memory:")
                    self.addCleanup(database.close)
                    user = Mock()
                    self.assertIsNone(
                        importxml.importData(database, str(filename), user)
                    )
                    user.notify_error.assert_called_once()

    def test_xml_parse_failure_restores_readonly(self) -> None:
        """The import entry point restores the caller's read-only state."""
        database = Mock(readonly=True)
        with (
            patch.object(importxml, "ImportOpenFileContextManager") as context,
            patch.object(importxml, "GrampsParser") as parser,
        ):
            context.return_value.__enter__.return_value = io.BytesIO(b"invalid")
            parser.return_value.parse.side_effect = ExpatError("invalid XML")
            importxml.importData(database, "-", Mock())
        self.assertTrue(database.readonly)

    def test_xml_parse_failure_restores_signals(self) -> None:
        """Failed XML parsing cannot leave database notifications disabled."""
        parser = object.__new__(importxml.GrampsParser)
        parser.db = Mock()
        with patch.object(parser, "_parse", side_effect=ExpatError("invalid XML")):
            with self.assertRaises(ExpatError):
                parser.parse(io.BytesIO(b"invalid"))
        parser.db.enable_signals.assert_called_once()
        parser.db.request_rebuild.assert_called_once()

    def test_xml_date_without_parent_reports_parse_error(self) -> None:
        """Misplaced dates produce a handled parser error instead of a crash."""
        parser = object.__new__(importxml.GrampsParser)
        for owner in (
            "citation",
            "ord",
            "object",
            "address",
            "name",
            "event",
            "placeref",
            "place_name",
            "dnatest",
            "dnamatch",
        ):
            setattr(parser, owner, None)
        for callback, args in (
            (parser.start_compound_date, ({"start": "1900", "stop": "1901"}, 4)),
            (parser.start_dateval, ({"val": "1900"},)),
            (parser.start_datestr, ({"val": "unknown"},)),
        ):
            with (
                self.subTest(callback=callback.__name__),
                self.assertRaises(ExpatError),
            ):
                callback(*args)

    def test_progen_missing_definition_stops_at_windows_roots(self) -> None:
        """Drive and UNC roots terminate even when the referenced DEF is absent."""
        for filename in (r"C:\data\tree.def", r"\\server\share\data\tree.def"):
            with (
                self.subTest(filename=filename),
                patch.object(
                    libprogen, "open", mock_open(read_data="\\0\nmissing.def\n")
                ),
                patch.object(libprogen, "os", SimpleNamespace(path=ntpath, sep="\\")),
                patch.object(ntpath, "exists", return_value=False),
            ):
                self.assertEqual(
                    libprogen._get_defname(filename), (None, "missing.def")
                )

    def test_progen_empty_definition_is_rejected(self) -> None:
        """An empty pointer file is invalid instead of raising IndexError."""
        with patch.object(libprogen, "open", mock_open(read_data="")):
            self.assertEqual(libprogen._get_defname("empty.def"), (None, "empty.def"))

    def test_progen_valid_memo_chain(self) -> None:
        """Acyclic memo text retains its decoding and control-character cleanup."""
        table = object.__new__(libprogen.PG30DefTable)
        self.assertEqual(
            table.get_mem_text([[2, b"Hello\x1b\r"], [0, b"world\x00"]], 1),
            "Hello\nworld",
        )
        self.assertEqual(table.get_mem_text([], 0), "")

    def test_progen_cyclic_and_out_of_range_memos(self) -> None:
        """Memo pointers cannot loop or index outside the supplied records."""
        table = object.__new__(libprogen.PG30DefTable)
        for memos, first in (
            ([[1, b"x"]], 1),
            ([[2, b"x"], [1, b"y"]], 1),
            ([[4, b"x"]], 1),
            ([], 1),
        ):
            with self.subTest(memos=memos), self.assertRaises(libprogen.ProgenError):
                table.get_mem_text(memos, first)


# -------------------------------------------------------------------------
# GrampsXmlAnalysisTest
# -------------------------------------------------------------------------
class CsvAnalysisTest(unittest.TestCase):
    """Review CSV sections with the same dialect configured by its importer."""

    def analyse(
        self,
        content: bytes,
        *,
        dialect: str = "excel",
        delimiter: str = ",",
        limits: ImportAnalysisLimits | None = None,
        cancelled: bool = False,
    ):
        """Analyze an in-memory CSV fixture without database or importer setup."""
        source = io.BytesIO(content)
        with patch.object(
            importcsv.config,
            "get",
            side_effect=lambda key: {
                "csv.dialect": dialect,
                "csv.delimiter": delimiter,
            }[key],
        ):
            analysis = importcsv.analyse_import(
                source,
                limits=limits or ImportAnalysisLimits(),
                cancelled=lambda: cancelled,
            )
        self.assertFalse(source.closed)
        return analysis

    def test_counts_sections_and_multiline_data_rows_using_configured_dialect(
        self,
    ) -> None:
        """Rows follow the configured CSV dialect, not an inferred mapping."""
        content = (
            b'Surname;First Name\r\nDoe;Jane\r\n"Example\nPerson";Alex\r\n'
            b"  \r\nFamily;Husband;Wife\r\nSmith;Doe;Jane\r\n"
        )
        records = self.analyse(content, dialect="Custom", delimiter=";").categories[
            "records"
        ]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(records.summary, "2 table sections; 3 data rows.")
        analysis = self.analyse(content, dialect="Custom", delimiter=";")
        columns = analysis.categories["column_mappings"]
        self.assertIs(columns.status, ImportAnalysisStatus.COMPLETE)
        self.assertIn("delimiter ';'", columns.scope)
        self.assertEqual(columns.section_numbers, (1, 1, 2, 2, 2))
        self.assertTrue(
            any('"Surname": recognised as surname' in item for item in columns.findings)
        )

    def test_reports_duplicate_alias_precedence_and_unmapped_headings(self) -> None:
        """Review matches importer aliases and identifies its later-column rule."""
        analysis = self.analyse(b"surname,last_name,unmapped\nDoe,Smith,value\n")
        columns = analysis.categories["column_mappings"]
        self.assertIs(columns.status, ImportAnalysisStatus.COMPLETE)
        self.assertIn("Duplicate mapping", columns.findings[1])
        self.assertIn("later column takes precedence", columns.findings[1])
        self.assertIn('"unmapped": import use not assessed', columns.findings[2])
        self.assertEqual(columns.section_numbers, (1, 1, 1))
        self.assertIs(
            analysis.categories["unsupported_content"].status,
            ImportAnalysisStatus.NOT_ASSESSED,
        )

    def test_header_limits_keep_details_bounded_and_incomplete(self) -> None:
        """Finding caps bound review output and partial header scans stay explicit."""
        limited = self.analyse(
            b"surname,firstname,gender\nDoe,Jane,F\n",
            limits=ImportAnalysisLimits(max_findings=1),
        ).categories["column_mappings"]
        self.assertIs(limited.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(len(limited.findings), 1)
        self.assertIn("first 1 findings shown", limited.summary)
        cancelled = self.analyse(
            b"surname,firstname\nDoe,Jane\n", cancelled=True
        ).categories["column_mappings"]
        self.assertIs(cancelled.status, ImportAnalysisStatus.INCOMPLETE)

    def test_bom_and_empty_file_are_handled_without_closing_the_source(self) -> None:
        """The review honors the CSV importer's UTF-8 BOM handling."""
        content = b"\xef\xbb\xbfSurname,First Name\nDoe,Jane\n"
        records = self.analyse(content).categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(records.summary, "1 table sections; 1 data rows.")
        empty = self.analyse(b"").categories["records"]
        self.assertIs(empty.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(empty.summary, "0 table sections; 0 data rows.")

    def test_limits_and_cancellation_keep_partial_rows_incomplete(self) -> None:
        """Byte, row and cancellation limits never appear as complete analysis."""
        content = b"Surname,First Name\nDoe,Jane\nSmith,Alex\n"
        for limits, cancelled in (
            (ImportAnalysisLimits(source_bytes=1), False),
            (ImportAnalysisLimits(max_records=1), False),
            (ImportAnalysisLimits(max_elements=1), False),
            (ImportAnalysisLimits(), True),
        ):
            with self.subTest(limits=limits, cancelled=cancelled):
                records = self.analyse(
                    content, limits=limits, cancelled=cancelled
                ).categories["records"]
                self.assertIs(records.status, ImportAnalysisStatus.INCOMPLETE)


class VCardAnalysisTest(unittest.TestCase):
    """Review vCard component structure without importing contacts."""

    def analyse(self, content: bytes, limits: ImportAnalysisLimits | None = None):
        """Analyze a fictional vCard source in memory."""
        source = io.BytesIO(content)
        analysis = importvcard.analyse_import(
            source,
            limits=limits or ImportAnalysisLimits(),
            cancelled=lambda: False,
        )
        self.assertFalse(source.closed)
        return analysis

    def test_counts_supported_vcard_components_without_predicting_people(self) -> None:
        """Only balanced vCard 3.0 component starts are counted."""
        content = (
            b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Example One\r\nEND:VCARD\r\n"
            b"BEGIN:VCARD\nVERSION:3.0\nN:Person;Example;;;\nEND:VCARD\n"
        )
        analysis = self.analyse(content)
        records = analysis.categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(records.summary, "2 vCard components.")
        self.assertIn("not a prediction", records.scope)
        self.assertIs(
            analysis.categories["duplicate_candidates"].status,
            ImportAnalysisStatus.NOT_ASSESSED,
        )

    def test_folded_property_content_is_not_mistaken_for_a_component(self) -> None:
        """RFC-style continuation lines cannot introduce fake BEGIN markers."""
        content = b"BEGIN:VCARD\nVERSION:3.0\nFN:Example\n" b" BEGIN:VCARD\nEND:VCARD\n"
        records = self.analyse(content).categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(records.summary, "1 vCard components.")

    def test_unbalanced_or_unsupported_components_are_incomplete(self) -> None:
        """Open, unmatched, nested and unsupported-version input stays incomplete."""
        samples = (
            b"BEGIN:VCARD\nVERSION:3.0\n",
            b"END:VCARD\n",
            b"BEGIN:VCARD\nBEGIN:VCARD\nEND:VCARD\n",
            b"BEGIN:VCARD\nVERSION:2.1\nEND:VCARD\n",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertIs(
                    self.analyse(sample).categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )

    def test_bounds_and_cancellation_keep_partial_counts_incomplete(self) -> None:
        """Line, component and cancellation limits cannot appear clean."""
        content = (
            b"BEGIN:VCARD\nVERSION:3.0\nFN:Example\nEND:VCARD\n"
            b"BEGIN:VCARD\nVERSION:3.0\nN:Person;Example;;;\nEND:VCARD\n"
        )
        for limits, cancelled in (
            (ImportAnalysisLimits(source_bytes=1), False),
            (ImportAnalysisLimits(decompressed_bytes=8, chunk_bytes=1), False),
            (ImportAnalysisLimits(max_records=1), False),
            (ImportAnalysisLimits(max_elements=1), False),
            (ImportAnalysisLimits(), True),
        ):
            with self.subTest(limits=limits, cancelled=cancelled):
                source = io.BytesIO(content)
                analysis = importvcard.analyse_import(
                    source,
                    limits=limits,
                    cancelled=lambda: cancelled,
                )
                self.assertIs(
                    analysis.categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )


class GrampsXmlAnalysisTest(unittest.TestCase):
    """Count schema records without a database or importer invocation."""

    def setUp(self) -> None:
        """Create one disposable source path for plain and compressed fixtures."""
        self.temporary = tempfile.TemporaryDirectory(prefix="gramps-analysis-")
        self.addCleanup(self.temporary.cleanup)
        self.filename = Path(self.temporary.name) / "fixture.gramps"

    def analyse(self, content: bytes, limits: ImportAnalysisLimits | None = None):
        """Analyze the fixture through the optional importer capability."""
        self.filename.write_bytes(content)
        with self.filename.open("rb") as source:
            return importxml.analyse_import(
                source,
                limits=limits or ImportAnalysisLimits(),
                cancelled=lambda: False,
            )

    def test_counts_all_primary_record_types_from_parent_containers(self) -> None:
        """The twelve current primary record containers receive exact counts."""
        records = {
            "people": "person",
            "families": "family",
            "events": "event",
            "places": "place",
            "sources": "source",
            "citations": "citation",
            "repositories": "repository",
            "objects": "object",
            "notes": "note",
            "tags": "tag",
            "dnatests": "dnatest",
            "dnamatches": "dnamatch",
        }
        body = "".join(
            "<%s><%s handle='h' change='0'/></%s>" % (container, tag, container)
            for container, tag in records.items()
        )
        xml = (
            "<database xmlns='http://gramps-project.org/xml/1.8.0/'>%s</database>"
            % body
        ).encode()
        analysis = self.analyse(xml)
        category = analysis.categories["records"]
        self.assertIs(category.status, ImportAnalysisStatus.COMPLETE)
        self.assertIn("People: 1", category.summary)
        self.assertIn("DNA tests: 1", category.summary)
        self.assertIn("DNA matches: 1", category.summary)
        for name in ("unsupported_content", "media_availability", "privacy"):
            self.assertIs(
                analysis.categories[name].status, ImportAnalysisStatus.NOT_ASSESSED
            )
        self.assertIs(
            analysis.categories["duplicate_candidates"].status,
            ImportAnalysisStatus.COMPLETE,
        )

    def test_plain_gzip_and_empty_documents_complete_only_at_eof(self) -> None:
        """Zero records are complete only for a well-formed supported document."""
        xml = b"<database xmlns='http://gramps-project.org/xml/1.8.0/'/>"
        for source in (xml, gzip.compress(xml)):
            with self.subTest(compressed=source != xml):
                category = self.analyse(source).categories["records"]
                self.assertIs(category.status, ImportAnalysisStatus.COMPLETE)
                self.assertIn("People: 0", category.summary)
        self.assertIs(
            self.analyse(xml[:-1]).categories["records"].status,
            ImportAnalysisStatus.INCOMPLETE,
        )

    def test_duplicate_primary_handles_are_reported_within_the_file_only(self) -> None:
        """Repeated primary handles are distinct from destination matching."""
        xml = (
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'>"
            b"<people><person handle='_same'/></people>"
            b"<families><family handle='_same'/></families>"
            b"</database>"
        )
        category = self.analyse(xml).categories["duplicate_candidates"]
        self.assertIs(category.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(category.findings, ("_same",))
        self.assertIn("this file only", category.scope)
        self.assertIn("destination records were not compared", category.scope)

    def test_missing_primary_handle_keeps_duplicate_assessment_incomplete(self) -> None:
        """A full XML parse cannot claim a complete handle check if IDs are absent."""
        xml = (
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'>"
            b"<people><person handle='_same'/><person/></people></database>"
        )
        analysis = self.analyse(xml)
        self.assertIs(
            analysis.categories["records"].status, ImportAnalysisStatus.COMPLETE
        )
        duplicates = analysis.categories["duplicate_candidates"]
        self.assertIs(duplicates.status, ImportAnalysisStatus.INCOMPLETE)
        self.assertIn("no handle", duplicates.reason)

    def test_scan_limit_keeps_partial_handle_assessment_incomplete(self) -> None:
        """An early stop never presents a partial duplicate scan as complete."""
        xml = (
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'>"
            b"<people><person handle='_same'/><person handle='_same'/></people>"
            b"</database>"
        )
        analysis = self.analyse(xml, ImportAnalysisLimits(max_records=1))
        category = analysis.categories["duplicate_candidates"]
        self.assertIs(category.status, ImportAnalysisStatus.INCOMPLETE)
        self.assertEqual(category.findings, ("_same",))

    def test_external_dtd_is_ignored_and_internal_entities_are_not_expanded(
        self,
    ) -> None:
        """The standard external declaration is accepted without network access."""
        external = (
            b"<!DOCTYPE database PUBLIC '-//GRAMPS//DTD GRAMPS XML V1.8.0//EN' "
            b"'https://example.invalid/grampsxml.dtd'>"
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'/>"
        )
        self.assertIs(
            self.analyse(external).categories["records"].status,
            ImportAnalysisStatus.COMPLETE,
        )
        internal = (
            b"<!DOCTYPE database [<!ENTITY secret 'private'>]>"
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'/>"
        )
        self.assertIs(
            self.analyse(internal).categories["records"].status,
            ImportAnalysisStatus.INCOMPLETE,
        )

    def test_corrupt_gzip_malformed_xml_and_foreign_schema_are_incomplete(self) -> None:
        """Invalid inputs never expose partial element counts as complete."""
        samples = (
            gzip.compress(b"<database xmlns='http://gramps-project.org/xml/1.8.0'/>")[
                :-2
            ],
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'>",
            b"<database xmlns='urn:foreign'/>",
        )
        for sample in samples:
            with self.subTest(sample=sample[:20]):
                self.assertIs(
                    self.analyse(sample).categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )

    def test_limits_and_cancellation_leave_record_counts_incomplete(self) -> None:
        """Every work limit and cancellation leaves counts explicitly incomplete."""
        xml = (
            b"<database xmlns='http://gramps-project.org/xml/1.8.0/'>"
            b"<people><person handle='1'/><person handle='2'/></people></database>"
        )
        for limits in (
            ImportAnalysisLimits(source_bytes=1),
            ImportAnalysisLimits(decompressed_bytes=1),
            ImportAnalysisLimits(max_depth=1),
            ImportAnalysisLimits(max_elements=1),
            ImportAnalysisLimits(max_records=1),
            ImportAnalysisLimits(deadline_seconds=0),
        ):
            with self.subTest(limits=limits):
                self.assertIs(
                    self.analyse(xml, limits).categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )
        self.filename.write_bytes(xml)
        with self.filename.open("rb") as source:
            cancelled = importxml.analyse_import(
                source, limits=ImportAnalysisLimits(), cancelled=lambda: True
            )
        self.assertIs(
            cancelled.categories["records"].status, ImportAnalysisStatus.INCOMPLETE
        )


# -------------------------------------------------------------------------
# GedcomAnalysisTest
# -------------------------------------------------------------------------
class GedcomAnalysisTest(unittest.TestCase):
    """Count GEDCOM top-level record types without a database or import."""

    def analyse(self, content: bytes, limits: ImportAnalysisLimits | None = None):
        """Analyze a fictional in-memory GEDCOM source."""
        source = io.BytesIO(content)
        analysis = importgedcom.analyse_import(
            source,
            limits=limits or ImportAnalysisLimits(),
            cancelled=lambda: False,
        )
        self.assertFalse(source.closed)
        return analysis

    def test_counts_known_top_level_records_and_reads_version(self) -> None:
        """Common GEDCOM record types are counted after a complete scan."""
        content = (
            b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            b"0 @I1@ INDI\n0 @F1@ FAM\n0 @S1@ SOUR\n"
            b"0 @O1@ OBJE\n0 @N1@ NOTE A note\n0 TRLR\n"
        )
        analysis = self.analyse(content)
        self.assertEqual(analysis.format_version, "5.5.1")
        records = analysis.categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE, records.reason)
        self.assertIn("People: 1", records.summary)
        self.assertIn("Families: 1", records.summary)
        self.assertIn("Sources: 1", records.summary)
        self.assertIn("Media records: 1", records.summary)
        self.assertIs(
            analysis.categories["privacy"].status,
            ImportAnalysisStatus.NOT_ASSESSED,
        )
        duplicates = analysis.categories["duplicate_candidates"]
        self.assertIs(duplicates.status, ImportAnalysisStatus.COMPLETE)
        self.assertIn("No repeated record identifiers", duplicates.summary)

    def test_repeated_record_identifiers_are_reported_with_narrow_scope(self) -> None:
        """Repeated xrefs inside the input are distinct from tree duplicate matching."""
        analysis = self.analyse(b"0 HEAD\n0 @I1@ INDI\n0 @I1@ FAM\n0 TRLR\n")
        duplicates = analysis.categories["duplicate_candidates"]
        self.assertIs(duplicates.status, ImportAnalysisStatus.COMPLETE)
        self.assertEqual(duplicates.findings, ("@I1@",))
        self.assertIn("within this file only", duplicates.scope)
        self.assertIn("were not compared", duplicates.scope)

    def test_incomplete_input_does_not_claim_duplicate_assessment_complete(
        self,
    ) -> None:
        """An unfinished scan cannot present a partial duplicate scan as clear."""
        analysis = self.analyse(b"0 HEAD\n0 @I1@ INDI\n0 @I1@ FAM\n")
        duplicates = analysis.categories["duplicate_candidates"]
        self.assertIs(duplicates.status, ImportAnalysisStatus.INCOMPLETE)
        self.assertEqual(duplicates.findings, ("@I1@",))

    def test_utf16_and_blank_lines_are_supported(self) -> None:
        """The review follows the GEDCOM importer's BOM-based UTF-16 decoding."""
        content = ("\n0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n0 TRLR\n").encode(
            "utf-16"
        )
        records = self.analyse(content).categories["records"]
        self.assertIs(records.status, ImportAnalysisStatus.COMPLETE, records.reason)
        self.assertIn("People: 1", records.summary)

    def test_unknown_root_records_are_reported_without_overstating_counts(
        self,
    ) -> None:
        """Unknown top-level extensions are surfaced while known counts complete."""
        analysis = self.analyse(b"0 HEAD\n0 @I1@ INDI\n0 @X1@ _VENDOR extra\n0 TRLR\n")
        self.assertIs(
            analysis.categories["records"].status, ImportAnalysisStatus.COMPLETE
        )
        unsupported = analysis.categories["unsupported_content"]
        self.assertIs(unsupported.status, ImportAnalysisStatus.INCOMPLETE)
        self.assertEqual(unsupported.findings, ("_VENDOR",))

    def test_incomplete_structure_limits_and_cancellation_are_not_clean(self) -> None:
        """A missing trailer, size limit or cancellation cannot return complete."""
        content = (
            b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n" b"0 @I1@ INDI\n0 @I2@ INDI\n0 TRLR\n"
        )
        for sample, limits, cancelled in (
            (b"0 HEAD\n0 @I1@ INDI\n", ImportAnalysisLimits(), False),
            (
                b"0 HEAD\n0 INDI\n0 TRLR\n",
                ImportAnalysisLimits(),
                False,
            ),
            (
                b"0 HEAD\n2 VERS 5.5.1\n0 TRLR\n",
                ImportAnalysisLimits(),
                False,
            ),
            (content, ImportAnalysisLimits(source_bytes=1), False),
            (content, ImportAnalysisLimits(chunk_bytes=4), False),
            (content, ImportAnalysisLimits(max_records=1), False),
            (content, ImportAnalysisLimits(max_elements=1), False),
            (content, ImportAnalysisLimits(), True),
        ):
            with self.subTest(limits=limits, cancelled=cancelled):
                source = io.BytesIO(sample)
                result = importgedcom.analyse_import(
                    source,
                    limits=limits,
                    cancelled=lambda: cancelled,
                )
                self.assertIs(
                    result.categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )
