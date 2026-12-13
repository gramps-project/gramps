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
"""Exercise portable GEDCOM exports with disposable trees and media."""

# ------------------------
# Python modules
# ------------------------
import gzip
import hashlib
import io
import json
import shutil
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

# ------------------------
# GTK/Gnome modules
# ------------------------
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

# ------------------------
# Gramps modules
# ------------------------
from gramps.cli.user import User
from gramps.gen.db import DbTxn
from gramps.gen.db.exceptions import DbException
from gramps.gen.const import TEST_DIR
from gramps.gen.lib import (
    Attribute,
    DNAAttribute,
    DNAMatch,
    DNATest,
    Date,
    Event,
    EventRef,
    EventRoleType,
    EventType,
    Media,
    MediaRef,
    Note,
    Person,
    Place,
    StyledText,
    StyledTextTag,
    StyledTextTagType,
    Surname,
    Tag,
)
from gramps.gen.proxy import FilterProxyDb, LivingProxyDb, PrivateProxyDb
from gramps.gen.types import MediaHandle
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.importer.importgedcom import importData as import_gedcom
from gramps.plugins.importer.importgpkg import impData as import_package
from gramps.plugins.importer.importxml import importData as import_xml
from gramps.plugins.export.exportxml import XmlWriter

# ------------------------
# Gramps specific
# ------------------------
from .. import exportgedcom, exportpkg, exportxml


# ------------------------------------------------------------
# PortableGedcomTest
# ------------------------------------------------------------
class PortableGedcomTest(unittest.TestCase):
    """Check export completeness, relocation, filtering and failure safety."""

    def setUp(self) -> None:
        """Create an in-memory tree and isolated source/export directories."""
        self.temporary = tempfile.TemporaryDirectory(prefix="gramps-gedcom-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "originals"
        self.source.mkdir()
        self.destination = self.root / "export"
        self.destination.mkdir()
        self.filename = self.destination / "tree.ged"
        self.database = SQLite()
        self.database.load(":memory:")
        self.addCleanup(self.database.close)
        self.database.set_mediapath(str(self.source))
        self.messages = io.StringIO()
        self.user = User(callback=lambda *args, **kwargs: None, quiet=True)
        self.user._fileout = self.messages

    def add_media(self, path: str, content: bytes = b"medal image") -> MediaHandle:
        """Add a media record and optional file without touching a live tree.

        :param path: Relative, absolute or remote media path.
        :param content: Content for a local fixture file.
        :returns: Handle of the new record.
        """
        if not path.startswith(("http://", "https://")):
            source = self.source / path
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(content)
        media = Media()
        media.set_path(path)
        media.set_mime_type("image/jpeg")
        media.set_description("Synthetic medal")
        with DbTxn("Test fixture", self.database) as transaction:
            return self.database.add_media(media, transaction)

    def export(self, options: Mock | None = None) -> Path:
        """Export through the registered plugin entry point.

        :param options: Optional GUI-style export filters.
        :returns: Companion directory of a successful export.
        """
        before = set(self.destination.iterdir())
        self.assertTrue(
            exportgedcom.export_data(
                self.database, str(self.filename), self.user, options
            ),
            self.messages.getvalue(),
        )
        created = set(self.destination.iterdir()) - before - {self.filename}
        self.assertEqual(len(created), 1)
        return created.pop()

    def export_bundle(self) -> Path:
        """Export the fixture as one portable GEDCOM ZIP."""
        destination = self.destination / "tree.zip"
        self.assertTrue(
            exportgedcom.export_bundle_data(self.database, str(destination), self.user),
            self.messages.getvalue(),
        )
        return destination

    def test_nested_exports_link_adoptions_per_person(self) -> None:
        """A nested writer must not consume another person's adoption links."""
        person = Person()
        with DbTxn("Fictional adoptions", self.database) as transaction:
            for role in (
                EventRoleType.WITNESS,
                EventRoleType.PRIMARY,
                EventRoleType.PRIMARY,
            ):
                event = Event()
                event.set_type(EventType.ADOPT)
                reference = EventRef()
                reference.set_reference_handle(
                    self.database.add_event(event, transaction)
                )
                reference.set_role(role)
                person.add_event_ref(reference)
        writer = exportgedcom.GedcomWriter(self.database, self.user)
        nested = exportgedcom.GedcomWriter(self.database, self.user)
        output = io.StringIO()
        writer.gedcom_file = output
        nested.gedcom_file = io.StringIO()
        with (
            patch.object(
                writer,
                "_dump_event_stats",
                side_effect=lambda *_args: nested._remaining_events(person),
            ),
            patch.object(writer, "_adoption_records") as links,
        ):
            writer._remaining_events(person)
            links.assert_called_once_with(person, True)
            self.assertEqual(output.getvalue().count("1 ADOP"), 2)
            links.reset_mock()
            no_events = Person()
            writer._remaining_events(no_events)
            links.assert_called_once_with(no_events, False)

    def test_gedcom_options_include_media_by_default(self) -> None:
        """Show the media option checked until the user deliberately clears it."""
        options = object.__new__(exportgedcom.GedcomOptionBox)
        with patch.object(
            exportgedcom.WriterOptionBox, "get_option_box", return_value=Gtk.Box()
        ):
            widget = options.get_option_box()
        self.addCleanup(widget.destroy)
        self.assertTrue(options.includes_media())
        assert options.media_check is not None
        options.media_check.set_active(False)
        self.assertFalse(options.includes_media())

    def package_xml(self, companion: Path) -> ET.Element:
        """Read native data from the recovery package.

        :param companion: Completed export companion directory.
        :returns: Parsed native XML root.
        """
        with tarfile.open(companion / "restore.gpkg") as archive:
            stream = archive.extractfile("data.gramps")
            assert stream is not None
            with stream:
                return ET.fromstring(gzip.decompress(stream.read()))

    def test_media_copies_and_links_survive_relocation(self) -> None:
        """Move the export and import GEDCOM after removing original files."""
        handle = self.add_media("medals/ribbon @ ü.jpg")
        before = self.database.get_media_from_handle(handle).serialize()
        companion = self.export()
        manifest = json.loads((companion / "manifest.json").read_text("utf-8"))
        copied = companion / manifest[0]["path"]
        self.assertEqual(copied.read_bytes(), b"medal image")
        self.assertEqual(
            manifest[0]["sha256"], hashlib.sha256(b"medal image").hexdigest()
        )
        self.assertEqual(
            self.database.get_media_from_handle(handle).serialize(), before
        )
        self.assertEqual(
            (self.source / "medals/ribbon @ ü.jpg").read_bytes(), b"medal image"
        )
        moved = self.root / "moved"
        shutil.move(str(self.destination), moved)
        shutil.rmtree(self.source)
        restored = SQLite()
        restored.load(":memory:")
        self.addCleanup(restored.close)
        import_gedcom(restored, str(moved / "tree.ged"), self.user)
        self.assertEqual(restored.get_number_of_media(), 1)
        imported = restored.get_media_from_handle(restored.get_media_handles()[0])
        self.assertEqual(Path(imported.get_path()).read_bytes(), b"medal image")

    def test_single_zip_contains_gedcom_media_and_native_recovery(self) -> None:
        """Package a portable GEDCOM, linked media and native restore together."""
        self.add_media("medals/ribbon.jpg", b"portable medal photo")
        destination = self.export_bundle()
        with zipfile.ZipFile(destination) as archive:
            members = set(archive.namelist())
            gedcom_name = "tree.ged"
            self.assertIn(gedcom_name, members)
            manifest_name = next(
                name for name in members if name.endswith("/manifest.json")
            )
            companion = manifest_name.rsplit("/", 1)[0]
            manifest = json.loads(archive.read(manifest_name).decode("utf-8"))
            self.assertEqual(len(manifest), 1)
            media_name = companion + "/" + manifest[0]["path"]
            self.assertIn(media_name, members)
            self.assertEqual(archive.read(media_name), b"portable medal photo")
            self.assertIn(companion + "/restore.gpkg", members)
            gedcom = archive.read(gedcom_name).decode("utf-8")
            self.assertIn("1 FILE %s" % media_name, gedcom)
            self.assertIn("README.txt", members)
            readme = archive.read("README.txt").decode("utf-8")
            self.assertIn("Extract this ZIP", readme)
            self.assertIn("cannot read", readme)

    def test_zip_failure_preserves_previous_export(self) -> None:
        """A failed archive build never replaces a previous ZIP export."""
        destination = self.destination / "tree.zip"
        destination.write_bytes(b"previous export")
        self.add_media("medal.jpg")
        with patch.object(
            exportgedcom.shutil, "copyfile", side_effect=OSError("disk full")
        ):
            self.assertFalse(
                exportgedcom.export_bundle_data(
                    self.database, str(destination), self.user
                )
            )
        self.assertEqual(destination.read_bytes(), b"previous export")
        self.assertEqual(list(self.destination.iterdir()), [destination])

    def test_zip_destination_cannot_overwrite_source_media(self) -> None:
        """Protect source bytes when the selected ZIP name is an attached file."""
        destination = self.destination / "tree.zip"
        self.add_media(str(destination), b"original media bytes")
        self.assertFalse(
            exportgedcom.export_bundle_data(self.database, str(destination), self.user)
        )
        self.assertEqual(destination.read_bytes(), b"original media bytes")

    def test_zip_can_omit_media_when_the_export_option_is_cleared(self) -> None:
        """An unchecked media option leaves no media references or copied files."""

        class NoMediaOptions(exportgedcom.GedcomOptionBox):
            """Avoid the live widget while selecting the negative fixture case."""

            def parse_options(self) -> None:
                """Keep the fixture database unfiltered."""

            def get_filtered_database(
                self, dbase: SQLite, progress: object = None, preview: bool = False
            ) -> SQLite:
                """Return the fixture database unchanged."""
                return dbase

            def includes_media(self) -> bool:
                """Simulate clearing Include copies of all local media files."""
                return False

        self.add_media("medals/ribbon.jpg", b"not copied")
        options = object.__new__(NoMediaOptions)
        destination = self.destination / "tree.zip"
        self.assertTrue(
            exportgedcom.export_bundle_data(
                self.database, str(destination), self.user, options
            )
        )
        with zipfile.ZipFile(destination) as archive:
            gedcom = archive.read("tree.ged").decode("utf-8")
            self.assertNotIn("OBJE", gedcom)
            manifest_name = next(
                name for name in archive.namelist() if name.endswith("/manifest.json")
            )
            self.assertEqual(json.loads(archive.read(manifest_name)), [])

    def test_native_data_and_media_reference_are_preserved(self) -> None:
        """Restore Gramps tags, custom attributes, notes and crop rectangles."""
        handle = self.add_media("ribbon.jpg")
        media = self.database.get_media_from_handle(handle)
        attribute = Attribute()
        attribute.set_type("Medal provenance")
        attribute.set_value("Original award certificate")
        media.add_attribute(attribute)
        note = Note()
        note.set("Native research note")
        tag = Tag()
        tag.set_name("Verified award")
        person = Person()
        person.get_primary_name().set_first_name("Synthetic")
        reference = MediaRef()
        reference.set_reference_handle(handle)
        reference.set_rectangle((10, 20, 80, 90))
        person.add_media_reference(reference)
        with DbTxn("Native data fixture", self.database) as transaction:
            note_handle = self.database.add_note(note, transaction)
            tag_handle = self.database.add_tag(tag, transaction)
            media.add_note(note_handle)
            media.add_tag(tag_handle)
            self.database.commit_media(media, transaction)
            self.database.add_person(person, transaction)
        companion = self.export()
        xml = self.package_xml(companion)
        namespace = {"g": xml.tag.partition("}")[0][1:]}
        attribute_element = xml.find(".//g:attribute", namespace)
        assert attribute_element is not None
        self.assertEqual(attribute_element.attrib["value"], attribute.get_value())
        recovered = SQLite()
        recovered.load(":memory:")
        self.addCleanup(recovered.close)
        recovered.set_mediapath(str(self.root))
        recovered.set_feature("skip-import-additions", True)
        import_package(recovered, str(companion / "restore.gpkg"), self.user)
        recovered_media = recovered.get_media_from_handle(
            recovered.get_media_handles()[0]
        )
        self.assertEqual(
            recovered_media.get_attribute_list()[0].get_value(), attribute.get_value()
        )
        self.assertEqual(recovered.get_number_of_tags(), 1)
        self.assertEqual(recovered.get_number_of_notes(), 1)
        recovered_person = recovered.get_person_from_handle(
            recovered.get_person_handles()[0]
        )
        self.assertEqual(
            recovered_person.get_media_list()[0].get_rectangle(), (10, 20, 80, 90)
        )
        extracted = self.root / "restore.gpkg.media" / recovered_media.get_path()
        self.assertEqual(extracted.read_bytes(), b"medal image")

    def test_duplicate_basenames_do_not_collide(self) -> None:
        """Retain different files with identical names in separate directories."""
        self.add_media("one/medal.jpg", b"first")
        self.add_media("two/medal.jpg", b"second")
        companion = self.export()
        manifest = json.loads((companion / "manifest.json").read_text("utf-8"))
        self.assertEqual(
            {(companion / entry["path"]).read_bytes() for entry in manifest},
            {b"first", b"second"},
        )

    def test_filters_apply_to_media_and_recovery_data(self) -> None:
        """Excluded private data must not appear in either exported format."""
        self.add_media("public.jpg")
        hidden_handle = self.add_media("private.jpg")
        hidden = self.database.get_media_from_handle(hidden_handle)
        hidden.set_privacy(True)
        hidden.set_description("Private award details")
        private_person = Person()
        private_person.get_primary_name().set_first_name("Excluded private person")
        private_person.set_privacy(True)
        private_note = Note()
        private_note.set("Excluded private research")
        private_note.set_privacy(True)
        public = self.database.get_media_from_handle(
            self.database.get_media_handles()[0]
        )
        if public.get_handle() == hidden_handle:
            public = self.database.get_media_from_handle(
                self.database.get_media_handles()[1]
            )
        with DbTxn("Private fixture", self.database) as transaction:
            self.database.commit_media(hidden, transaction)
            self.database.add_person(private_person, transaction)
            private_note_handle = self.database.add_note(private_note, transaction)
            public.add_note(private_note_handle)
            self.database.commit_media(public, transaction)
        (self.source / "private.jpg").unlink()
        options = Mock()
        options.get_filtered_database.return_value = PrivateProxyDb(self.database)
        companion = self.export(options)
        options.parse_options.assert_called_once()
        self.assertNotIn("Private award details", self.filename.read_text("utf-8"))
        self.assertNotIn(
            b"Private award details", ET.tostring(self.package_xml(companion))
        )
        for secret in ("Excluded private person", "Excluded private research"):
            self.assertNotIn(secret, self.filename.read_text("utf-8"))
            self.assertNotIn(secret.encode(), ET.tostring(self.package_xml(companion)))
        self.assertEqual(
            len(json.loads((companion / "manifest.json").read_text("utf-8"))), 1
        )

    def test_failure_preserves_existing_export(self) -> None:
        """Missing media must fail without truncating an existing GEDCOM."""
        self.add_media("missing.jpg")
        (self.source / "missing.jpg").unlink()
        self.filename.write_text("previous successful export", encoding="utf-8")
        self.assertFalse(
            exportgedcom.export_data(self.database, str(self.filename), self.user)
        )
        self.assertEqual(self.filename.read_text("utf-8"), "previous successful export")
        self.assertEqual(list(self.destination.iterdir()), [self.filename])

    def test_remote_media_requires_local_storage(self) -> None:
        """Remote links must not masquerade as included media files."""
        self.add_media("https://example.invalid/medal.jpg")
        self.assertFalse(
            exportgedcom.export_data(self.database, str(self.filename), self.user)
        )
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertIn("local", self.messages.getvalue())

    def test_destination_cannot_overwrite_original_media(self) -> None:
        """Protect original bytes if a media file is selected as destination."""
        self.add_media(str(self.filename), b"original media")
        self.assertFalse(
            exportgedcom.export_data(self.database, str(self.filename), self.user)
        )
        self.assertEqual(self.filename.read_bytes(), b"original media")

    def test_copy_failure_does_not_publish_partial_export(self) -> None:
        """Disk/copy failures leave no successful-looking GEDCOM or companion."""
        self.add_media("medal.jpg")
        with patch.object(
            exportgedcom.shutil, "copyfile", side_effect=OSError("disk full")
        ):
            self.assertFalse(
                exportgedcom.export_data(self.database, str(self.filename), self.user)
            )
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_recovery_failure_preserves_previous_export(self) -> None:
        """Native serialization must finish before replacing the GEDCOM."""
        self.add_media("medal.jpg")
        self.filename.write_text("previous export", encoding="utf-8")
        with patch.object(
            exportgedcom.XmlWriter, "write_handle", side_effect=OSError("disk full")
        ):
            self.assertFalse(
                exportgedcom.export_data(self.database, str(self.filename), self.user)
            )
        self.assertEqual(self.filename.read_text("utf-8"), "previous export")
        self.assertEqual(list(self.destination.iterdir()), [self.filename])

    def test_empty_tree_still_has_native_recovery(self) -> None:
        """A tree without media still receives a complete native companion."""
        companion = self.export()
        self.assertTrue((companion / "restore.gpkg").is_file())
        self.assertTrue(self.filename.read_text("utf-8").endswith("0 TRLR\n"))
        self.assertEqual(
            json.loads((companion / "manifest.json").read_text("utf-8")), []
        )

    def test_companion_integrity_check_reads_all_files_without_extracting(self) -> None:
        """Verify both selected media entries and recovery members by streaming."""
        self.add_media("medals/one.jpg", b"first medal")
        self.add_media("medals/two.png", b"second medal")
        companion = self.export()
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                result = finished.value
                break
        self.assertTrue(result["complete"], result["errors"])
        self.assertEqual(len(result["checked"]), 5)
        self.assertEqual(result["errors"], [])
        self.assertFalse((companion / "data.gramps").exists())

    def test_companion_integrity_check_reports_missing_and_changed_media(self) -> None:
        """A failed copy is named literally and cannot produce a pass result."""
        self.add_media("medals/one & two.jpg", b"original")
        companion = self.export()
        entry = json.loads((companion / "manifest.json").read_text("utf-8"))[0]
        copied = companion / entry["path"]
        copied.write_bytes(b"altered!")
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                result = finished.value
                break
        self.assertFalse(result["complete"])
        self.assertTrue(any(str(copied) in error for error in result["errors"]))
        self.assertTrue(any("SHA-256" in error for error in result["errors"]))

        copied.unlink()
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                result = finished.value
                break
        self.assertFalse(result["complete"])
        self.assertTrue(any(str(copied) in error for error in result["errors"]))

    def test_companion_integrity_check_rejects_bad_manifest_and_archive(self) -> None:
        """Malformed metadata and damaged recovery data name their exact paths."""
        companion = self.export()
        manifest = companion / "manifest.json"
        manifest.write_text("not JSON", encoding="utf-8")
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                result = finished.value
                break
        self.assertFalse(result["complete"])
        self.assertTrue(any(str(manifest) in error for error in result["errors"]))

        manifest.write_text("[]", encoding="utf-8")
        recovery = companion / "restore.gpkg"
        recovery.write_bytes(b"damaged archive")
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                result = finished.value
                break
        self.assertFalse(result["complete"])
        self.assertTrue(any(str(recovery) in error for error in result["errors"]))

    def test_companion_integrity_check_rejects_archive_links(self) -> None:
        """Recovery validation reads regular members and does not follow links."""
        companion = self.export()
        recovery = companion / "restore.gpkg"
        with tarfile.open(recovery, "w:gz") as archive:
            member = tarfile.TarInfo("data.gramps")
            member.type = tarfile.SYMTYPE
            member.linkname = "../../outside.gramps"
            archive.addfile(member)
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                result = finished.value
                break
        self.assertFalse(result["complete"])
        self.assertTrue(any(str(recovery) in error for error in result["errors"]))
        self.assertTrue(
            any("non-regular archive member" in error for error in result["errors"])
        )

    def test_empty_media_companion_passes_and_missing_gedcom_is_reported(self) -> None:
        """Zero media is valid; an unreadable GEDCOM blocks a complete pass."""
        companion = self.export()
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                self.assertTrue(finished.value["complete"], finished.value["errors"])
                break
        self.filename.unlink()
        checker = exportgedcom.verify_companion_files(
            str(self.filename), str(companion)
        )
        while True:
            try:
                next(checker)
            except StopIteration as finished:
                self.assertFalse(finished.value["complete"])
                self.assertTrue(
                    any(
                        str(self.filename) in error
                        for error in finished.value["errors"]
                    )
                )
                break

    def test_master_dna_records_survive_native_recovery(self) -> None:
        """Native DNA records, attributes and bookmarks survive the wrapper."""
        test = DNATest()
        test.set_account_name("Synthetic DNA account")
        test.set_kit_id("SYNTHETIC-KIT")
        attribute = DNAAttribute()
        attribute.set_type("Synthetic provenance")
        attribute.set_value("Preserved DNA attribute")
        test.add_attribute(attribute)
        match = DNAMatch()
        match.set_shared_cm(123.5)
        with DbTxn("Synthetic DNA", self.database) as transaction:
            handle = self.database.add_dnatest(test, transaction)
            match.set_subject_test_handle(handle)
            match_handle = self.database.add_dnamatch(match, transaction)
        self.database.dnatest_bookmarks.append(handle)
        self.database.dnamatch_bookmarks.append(match_handle)
        companion = self.export()
        xml = self.package_xml(companion)
        namespace = {"g": xml.tag.partition("}")[0][1:]}
        self.assertEqual(len(xml.findall("g:dnatests/g:dnatest", namespace)), 1)
        self.assertEqual(len(xml.findall("g:dnamatches/g:dnamatch", namespace)), 1)
        self.assertIn(b"Preserved DNA attribute", ET.tostring(xml))
        restored = SQLite()
        restored.load(":memory:")
        self.addCleanup(restored.close)
        restored.set_mediapath(str(self.root))
        self.assertIsNotNone(
            import_package(restored, str(companion / "restore.gpkg"), self.user)
        )
        self.assertEqual(restored.get_number_of_dnatests(), 1)
        self.assertEqual(restored.get_number_of_dnamatches(), 1)
        self.assertEqual(
            restored.get_dnatest_from_handle(handle).get_kit_id(), "SYNTHETIC-KIT"
        )
        self.assertEqual(
            restored.get_dnatest_from_handle(handle)
            .get_attribute_list()[0]
            .get_value(),
            "Preserved DNA attribute",
        )
        self.assertEqual(
            restored.get_dnamatch_from_handle(match_handle).get_shared_cm(), 123.5
        )
        self.assertEqual(restored.dnatest_bookmarks.get(), [handle])
        self.assertEqual(restored.dnamatch_bookmarks.get(), [match_handle])

    def test_filtered_dna_fails_without_replacing_previous_export(self) -> None:
        """Unsupported master DNA filtering cannot leak data or replace output."""
        self.filename.write_bytes(b"previous export")
        options = Mock()
        options.get_filtered_database.return_value = PrivateProxyDb(self.database)
        for test_count, match_count in ((1, 0), (0, 1)):
            with (
                self.subTest(tests=test_count, matches=match_count),
                patch.object(
                    self.database, "get_number_of_dnatests", return_value=test_count
                ),
                patch.object(
                    self.database, "get_number_of_dnamatches", return_value=match_count
                ),
                patch.object(self.database, "get_dnatest_handles") as tests,
                patch.object(self.database, "get_dnamatch_handles") as matches,
            ):
                self.assertFalse(
                    exportgedcom.export_data(
                        self.database, str(self.filename), self.user, options
                    )
                )
                tests.assert_not_called()
                matches.assert_not_called()
                self.assertEqual(self.filename.read_bytes(), b"previous export")
                self.assertEqual(list(self.destination.iterdir()), [self.filename])
        self.assertIn("DNA", self.messages.getvalue())

    def test_filtered_export_requires_an_attached_database(self) -> None:
        """A detached projection cannot establish whether the full tree holds DNA."""
        self.filename.write_bytes(b"previous export")
        options = Mock()
        projection = PrivateProxyDb(self.database)
        projection.basedb = None
        options.get_filtered_database.return_value = projection
        self.assertFalse(
            exportgedcom.export_data(
                self.database, str(self.filename), self.user, options
            )
        )
        self.assertEqual(self.filename.read_bytes(), b"previous export")

    def test_filtered_non_dna_bookmarks_still_export(self) -> None:
        """The companion keeps public bookmarks without exposing private targets."""
        person = Person()
        private = Person()
        private.set_privacy(True)
        note = Note()
        with DbTxn("Synthetic bookmark", self.database) as transaction:
            handle = self.database.add_person(person, transaction)
            hidden = self.database.add_person(private, transaction)
            tag = StyledTextTag(
                StyledTextTagType.LINK, "gramps://Person/handle/" + hidden, [(0, 4)]
            )
            note.set_styledtext(StyledText("Test reference", [tag]))
            self.database.add_note(note, transaction)
            person.add_note(note.handle)
            self.database.commit_person(person, transaction)
        self.database.bookmarks.append(handle)
        options = Mock()
        options.get_filtered_database.return_value = PrivateProxyDb(self.database)
        self.database.bookmarks.append(hidden)
        xml = self.package_xml(self.export(options))
        self.assertEqual(
            [node.get("hlink") for node in xml.findall(".//{*}bookmark")],
            ["_" + handle],
        )
        self.assertNotIn(hidden, ET.tostring(xml, encoding="unicode"))
        self.assertNotIn(hidden, self.filename.read_text(encoding="utf-8"))
        self.assertEqual(self.database.bookmarks.get(), [handle, hidden])

    def test_filtered_xml_keeps_media_and_visible_bookmarks(self) -> None:
        """Ordinary XML retains its native media root, paths and public bookmarks."""
        self.add_media("portraits/Exemple.jpg")
        hidden = Person()
        hidden.set_privacy(True)
        with DbTxn("Fictional XML selection", self.database) as transaction:
            visible = self.database.add_person(Person(), transaction)
            private = self.database.add_person(hidden, transaction)
        self.database.bookmarks.append_list([visible, private])
        self.database.dnatest_bookmarks.append("stale-dna")
        view = PrivateProxyDb(PrivateProxyDb(self.database))
        options = Mock(exchange=False)
        options.get_filtered_database.return_value = view
        target = self.destination / "tree.gramps"
        backup = self.destination / "tree.gramps.bak"
        target.write_bytes(b"previous")
        backup.write_bytes(b"older")
        for compress in (False, True):
            with self.subTest(compress=compress):
                previous = target.read_bytes()
                options.get_use_compression.return_value = compress
                self.assertTrue(
                    exportxml.export_data(
                        self.database, str(target), self.user, options
                    )
                )
                self.assertEqual(backup.read_bytes(), previous)
                data = target.read_bytes()
                if compress:
                    data = gzip.decompress(data)
                xml = ET.fromstring(data)
                self.assertEqual(xml.findtext(".//{*}mediapath"), str(self.source))
                self.assertEqual(
                    [item.get("src") for item in xml.findall(".//{*}file")],
                    ["portraits/Exemple.jpg"],
                )
                self.assertEqual(
                    [node.get("hlink") for node in xml.findall(".//{*}bookmark")],
                    ["_" + visible],
                )
                self.assertNotIn(private.encode(), data)
                self.assertNotIn(b"stale-dna", data)
        self.assertEqual(self.database.bookmarks.get(), [visible, private])
        self.assertEqual(self.database.dnatest_bookmarks.get(), ["stale-dna"])

    def test_filtered_native_metadata_across_recovery_formats(self) -> None:
        """Omitted people cannot survive as bookmarks or surname preferences."""
        surnames = ("Visiblezz", "Omittedzz", "Privatezz", "Anotherzz")
        handles = []
        with DbTxn("Fictional surname groups", self.database) as transaction:
            for surname in surnames:
                person = Person()
                person.set_privacy(surname == "Privatezz")
                family_name = Surname()
                family_name.set_surname(surname)
                person.get_primary_name().add_surname(family_name)
                handles.append(self.database.add_person(person, transaction))
        for surname in surnames:
            self.database.set_name_group_mapping(surname, "Group-" + surname)
        self.database.set_name_group_mapping("Unusedzz", "Orphanzz")
        self.database.bookmarks.append_list(handles[::-1])
        private = PrivateProxyDb(self.database)
        selection = Mock()
        selection.apply.return_value = [handles[0], handles[3]]
        view = FilterProxyDb(private, person_filter=selection)
        options = Mock(exchange=False)
        options.get_filtered_database.return_value = view
        options.get_use_compression.return_value = False
        target = self.destination / "selected.gramps"
        self.assertTrue(
            exportxml.export_data(self.database, str(target), self.user, options)
        )
        plain = ET.parse(target).getroot()
        direct = self.destination / "restore.gpkg"
        self.assertTrue(
            exportpkg.writeData(self.database, str(direct), self.user, options)
        )
        package = self.package_xml(self.destination)
        companion = self.package_xml(self.export(options))
        bundle = self.destination / "selected.zip"
        self.assertTrue(
            exportgedcom.export_bundle_data(
                self.database, str(bundle), self.user, options
            )
        )
        with zipfile.ZipFile(bundle) as archive:
            recovery = next(
                name for name in archive.namelist() if name.endswith("/restore.gpkg")
            )
            with tarfile.open(fileobj=io.BytesIO(archive.read(recovery))) as nested:
                stream = nested.extractfile("data.gramps")
                assert stream is not None
                with stream:
                    zipped = ET.fromstring(gzip.decompress(stream.read()))
        for xml in (plain, package, companion, zipped):
            self.assertEqual(
                [item.get("hlink") for item in xml.findall(".//{*}bookmark")],
                ["_" + handles[3], "_" + handles[0]],
            )
            self.assertEqual(
                {
                    item.get("key"): item.get("value")
                    for item in xml.findall(".//{*}map")
                },
                {"Visiblezz": "Group-Visiblezz", "Anotherzz": "Group-Anotherzz"},
            )
            text = ET.tostring(xml, encoding="unicode")
            for omitted in (*handles[1:3], *surnames[1:3], "Unusedzz", "Orphanzz"):
                self.assertNotIn(omitted, text)
        for database, expected in (
            (private, {"Visiblezz", "Omittedzz", "Anotherzz"}),
            (self.database, {*surnames, "Unusedzz"}),
        ):
            with io.BytesIO() as output:
                XmlWriter(database, self.user, 0, compress=0).write_handle(output)
                xml = ET.fromstring(output.getvalue())
            self.assertEqual(
                {item.get("key") for item in xml.findall(".//{*}map")}, expected
            )
        self.assertEqual(self.database.bookmarks.get(), handles[::-1])
        self.assertEqual(
            self.database.get_name_group_mapping("Privatezz"), "Group-Privatezz"
        )

    def test_living_selection_keeps_only_written_bookmark_targets(self) -> None:
        """Match bookmark type as well as handle for living and nested views."""
        people = []
        with DbTxn("Fictional birth events", self.database) as transaction:
            for year in (1720, 2000):
                event = Event()
                event.set_type(EventType.BIRTH)
                birth = Date()
                birth.set_year(year)
                event.set_date_object(birth)
                reference = EventRef()
                reference.set_reference_handle(
                    self.database.add_event(event, transaction)
                )
                person = Person()
                person.set_birth_ref(reference)
                people.append(self.database.add_person(person, transaction))
            place = self.database.add_place(Place(), transaction)
        media = self.add_media("fictional.jpg")
        self.database.bookmarks.append_list(people)
        self.database.media_bookmarks.append(media)
        self.database.place_bookmarks.append(place)
        self.database.note_bookmarks.append(people[0])
        for source in (self.database, PrivateProxyDb(self.database)):
            view = LivingProxyDb(
                source, LivingProxyDb.MODE_EXCLUDE_ALL, current_year=2026
            )
            with io.BytesIO() as output:
                XmlWriter(view, self.user, 0, compress=0).write_handle(output)
                document = ET.fromstring(output.getvalue())
            destination = self.destination / "restore.gpkg"
            self.assertTrue(
                exportpkg.PackageWriter(view, str(destination), self.user).export()
            )
            for xml in (document, self.package_xml(self.destination)):
                self.assertEqual(
                    [item.get("handle") for item in xml.findall(".//{*}person")],
                    ["_" + people[0]],
                )
                self.assertEqual(
                    [
                        (item.get("target"), item.get("hlink"))
                        for item in xml.findall(".//{*}bookmark")
                    ],
                    [
                        ("person", "_" + people[0]),
                        ("place", "_" + place),
                        ("media", "_" + media),
                    ],
                )
        self.assertEqual(self.database.bookmarks.get(), people)
        self.assertEqual(self.database.note_bookmarks.get(), [people[0]])

    def test_filtered_xml_refuses_unsafe_views_and_late_dna(self) -> None:
        """Invalid counts, detached views and mid-write changes leave no output."""
        target = self.destination / "tree.gramps"
        backup = self.destination / "tree.gramps.bak"
        target.write_bytes(b"previous")
        backup.write_bytes(b"older")
        for counts in (
            [1],
            [None],
            [False],
            [-1],
            [NotImplementedError()],
            [DbException("Invalid count")],
            [0, DbException("Invalid count")],
            [0, 1],
        ):
            with self.subTest(counts=counts):
                view = PrivateProxyDb(self.database)
                writer = XmlWriter(view, self.user, 0)
                output = io.BytesIO()
                with (
                    patch.object(self.database, "get_dnamatch_handles") as handles,
                    patch.object(
                        self.database, "get_number_of_dnamatches", side_effect=counts
                    ) as counter,
                ):
                    self.assertFalse(writer.write(str(target), backup=True))
                    counter.side_effect = counts
                    with self.assertRaises(OSError):
                        writer.write_handle(output)
                    handles.assert_not_called()
                self.assertEqual(output.getvalue(), b"")
                self.assertEqual(target.read_bytes(), b"previous")
                self.assertEqual(backup.read_bytes(), b"older")
        view = PrivateProxyDb(self.database)
        view.basedb = None
        options = Mock(exchange=False)
        options.get_filtered_database.return_value = view
        for exporter in (exportxml.export_data, exportpkg.writeData):
            self.assertFalse(exporter(self.database, str(target), self.user, options))
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertEqual(backup.read_bytes(), b"older")
        self.assertEqual(set(self.destination.iterdir()), {target, backup})

    def test_native_failure_keeps_export_and_previous_backup(self) -> None:
        """An interrupted write, backup or final replacement cannot rotate history."""
        target = self.destination / "tree.gramps"
        backup = self.destination / "tree.gramps.bak"
        target.write_bytes(b"original")
        backup.write_bytes(b"previous")
        for exporter in (exportxml.export_data, exportpkg.writeData):
            for step in (
                "XmlWriter.write_metadata",
                "shutil.copy2",
                "replace_config_file",
            ):
                with (
                    self.subTest(exporter=exporter.__name__, step=step),
                    patch(f"{exportxml.__name__}.{step}", side_effect=OSError("full")),
                ):
                    self.assertFalse(exporter(self.database, str(target), self.user))
                    self.assertEqual(target.read_bytes(), b"original")
                    self.assertEqual(backup.read_bytes(), b"previous")
                    self.assertEqual(set(self.destination.iterdir()), {target, backup})

    def test_xml_standard_output_and_borrowed_handles(self) -> None:
        """Stdout stays plain and never changes compression for subsequent writes."""
        view = PrivateProxyDb(self.database)
        for compress in (False, True):
            writer = XmlWriter(view, self.user, 0, compress=compress)
            with patch("sys.stdout", new_callable=io.StringIO) as stream:
                self.assertTrue(writer.write("-"))
                text = stream.getvalue()
                self.assertTrue(text.startswith("<?xml"))
            with io.BytesIO() as output:
                self.assertTrue(writer.write_handle(output))
                data = output.getvalue()
                self.assertEqual(
                    gzip.decompress(data) if compress else data, text.encode()
                )

    def test_repeated_exports_preserve_previous_media(self) -> None:
        """Re-exporting uses a new companion and keeps previous copies intact."""
        self.add_media("medal.jpg", b"old version")
        old = self.export()
        (self.source / "medal.jpg").write_bytes(b"updated version")
        new = self.export()
        self.assertNotEqual(old, new)
        self.assertEqual(next((old / "media").iterdir()).read_bytes(), b"old version")
        self.assertEqual(
            next((new / "media").iterdir()).read_bytes(), b"updated version"
        )

    def test_sample_preserves_all_native_record_types(self) -> None:
        """Compare the companion's native data to a full native sample export."""
        self.database.set_mediapath("")
        import_xml(self.database, str(Path(TEST_DIR) / "exp_sample.gramps"), self.user)
        companion = self.export()
        actual = self.package_xml(companion)
        with io.BytesIO() as output:
            XmlWriter(self.database, self.user, 0).write_handle(output)
            expected = ET.fromstring(gzip.decompress(output.getvalue()))
        namespace = {"g": actual.tag.partition("}")[0][1:]}
        header = expected.find("g:header", namespace)
        media_base = expected.find("g:header/g:mediapath", namespace)
        assert header is not None and media_base is not None
        header.remove(media_base)
        for element in (expected, actual):
            for child in element.iter():
                if child.tail and not child.tail.strip():
                    child.tail = None
        # Only media locations change; all other native content remains equal.
        for original, portable in zip(
            expected.findall("g:objects/g:object/g:file", namespace),
            actual.findall("g:objects/g:object/g:file", namespace),
        ):
            original.set("src", portable.attrib["src"])
        self.assertEqual(ET.tostring(actual), ET.tostring(expected))
        self.assertGreater(len(actual.findall("g:people/g:person", namespace)), 1)
        self.assertGreater(len(actual.findall("g:events/g:event", namespace)), 1)
        self.assertGreater(len(actual.findall("g:citations/g:citation", namespace)), 1)

    def test_corrupt_copy_is_rejected(self) -> None:
        """Detect a copy whose bytes do not match the original media."""
        self.add_media("medal.jpg")
        with patch.object(
            exportgedcom.shutil,
            "copyfile",
            side_effect=lambda source, target: Path(target).write_bytes(b"corrupt"),
        ):
            self.assertFalse(
                exportgedcom.export_data(self.database, str(self.filename), self.user)
            )
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_publication_failure_preserves_existing_export(self) -> None:
        """A locked destination must not lose its previous contents."""
        self.add_media("medal.jpg")
        self.filename.write_text("previous export", encoding="utf-8")
        with patch.object(
            exportgedcom.os, "replace", side_effect=PermissionError("locked")
        ):
            self.assertFalse(
                exportgedcom.export_data(self.database, str(self.filename), self.user)
            )
        self.assertEqual(self.filename.read_text("utf-8"), "previous export")
        self.assertEqual(list(self.destination.iterdir()), [self.filename])

    def test_media_change_during_copy_is_rejected(self) -> None:
        """Abort rather than exporting stale bytes when a source file changes."""
        self.add_media("medal.jpg")
        original_copy = exportgedcom.shutil.copyfile

        def cb_changing_copy(source: str, target: str) -> None:
            """Copy the fixture and simulate its replacement during export.

            :param source: Original fixture path.
            :param target: Staged media destination.
            """
            original_copy(source, target)
            Path(source).write_bytes(b"changed source")

        with patch.object(
            exportgedcom.shutil, "copyfile", side_effect=cb_changing_copy
        ):
            self.assertFalse(
                exportgedcom.export_data(self.database, str(self.filename), self.user)
            )
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_gui_summary_names_companion_directory(self) -> None:
        """The GUI completion message tells the user which folder to keep."""
        options = Mock(spec=exportgedcom.GedcomOptionBox)
        options.get_filtered_database.return_value = self.database
        companion = self.export(options)
        self.assertIn(str(companion), options.export_message)
        self.assertIn("restore.gpkg", options.export_message)


if __name__ == "__main__":
    unittest.main()
