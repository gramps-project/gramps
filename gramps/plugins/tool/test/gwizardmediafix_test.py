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

"""Tests for GWizardMediaFix and its dialogs."""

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
from unittest.mock import MagicMock, patch

# -------------------------------------------------------------------------
#
# Gramps test modules: GTK test doubles, installed before any GWizard
# module is imported, so the dialog classes subclass the fakes.
#
# -------------------------------------------------------------------------
from gramps.plugins.tool.test import gwizard_gtk_fakes as fakes

Gtk = fakes.install()

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import USER_HOME
from gramps.gen.db.utils import make_database
from gramps.gen.db.generic import DbWriteBase
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError
from gramps.gen.lib import (
    Media,
    Person,
    Name,
    Surname,
    Event,
    EventType,
    EventRef,
    MediaRef,
    Date,
    Citation,
    Source,
    Family,
    NameType,
    Place,
    PlaceName,
)
from gramps.plugins.tool.gwizardmediafix import (
    GWizardMediaFix,
    FindMissingMediaDialog,
    ConsolidateMediaLocationDialog,
    FixMediaReferencesDialog,
    MediaFixReportDialog,
    AcceptAllHintsReportDialog,
    get_media_base_path,
    is_in_default_path,
    find_unreferenced_default_path_files,
    sanitize_standard_filename,
    generate_media_fix_report,
    resolve_media_reference_context,
    format_standard_filename,
    find_duplicate_media_references,
    FILENAME_PRESETS,
    check_path_permission,
    build_accept_all_plan,
)
from gramps.plugins.tool.gwizard_mediafix_common import (
    has_media_fixed_tag,
    add_media_fixed_tag,
)
from gramps.plugins.tool.gw_fixmediareferencesdialog import (
    find_duplicate_media_groups,
)


def setUpModule() -> None:
    """Install the GTK fakes for this module's tests."""
    fakes.install()


def tearDownModule() -> None:
    """Restore the real GTK classes for other test modules."""
    fakes.uninstall()


# ------------------------------------------------------------
#
# FakeDbState
#
# ------------------------------------------------------------
class FakeDbState:
    """Stand-in for DbState holding only a database."""

    def __init__(self, db: DbWriteBase) -> None:
        """Keep the database."""
        self.db = db


# ------------------------------------------------------------
#
# GWizardMediaFixTest
#
# ------------------------------------------------------------
class GWizardMediaFixTest(unittest.TestCase):
    """Test suite for GWizardMediaFix and its media inspection dialogs."""

    def setUp(self) -> None:
        """Open in-memory databases for each test."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)
        from gramps.gen.config import config
        from gramps.plugins.tool.gwizardmediafix import (
            CONFIG_TEMPLATE_KEY,
            DEFAULT_FILENAME_TEMPLATE,
        )

        config.set(CONFIG_TEMPLATE_KEY, DEFAULT_FILENAME_TEMPLATE)

    def tearDown(self) -> None:
        """Close the databases."""
        from gramps.gen.config import config
        from gramps.plugins.tool.gwizardmediafix import (
            CONFIG_TEMPLATE_KEY,
            DEFAULT_FILENAME_TEMPLATE,
        )

        config.set(CONFIG_TEMPLATE_KEY, DEFAULT_FILENAME_TEMPLATE)
        self.db.close()

    def test_sanitize_standard_filename(self) -> None:
        """Filenames should be sanitized with lowercase extensions and clean names."""
        res1 = sanitize_standard_filename("Photo of John Smith (1880).JPEG")
        self.assertEqual(res1, "Photo_of_John_Smith_1880.jpeg")

        res2 = sanitize_standard_filename(
            os.path.join("documents", "My Census Record#1.PNG")
        )
        self.assertEqual(res2, os.path.join("documents", "My_Census_Record_1.png"))

        # Separator with hyphen should not turn into '_-_'
        res3 = sanitize_standard_filename("Smith - John - 1920.jpg")
        self.assertEqual(res3, "Smith-John-1920.jpg")

        res4 = sanitize_standard_filename("1920 Census - Smith, John.jpg")
        self.assertEqual(res4, "1920_Census-Smith_John.jpg")

        res5 = sanitize_standard_filename("Photo_-_John.JPG")
        self.assertEqual(res5, "Photo-John.jpg")

    def test_find_missing_media_detection_and_apply(self) -> None:
        """FindMissingMediaDialog detects missing files and applies updated paths."""
        with DbTxn("Create media", self.db) as trans:
            m = Media()
            m.set_description("Missing photo")
            m.set_path("nonexistent_path/fake_image.jpg")
            m_handle = self.db.add_media(m, trans)

        dlg = FindMissingMediaDialog(dbstate=self.dbstate)
        self.assertEqual(len(dlg.rows), 1)
        row = dlg.rows[0]
        self.assertEqual(row["handle"], m_handle)
        self.assertIn("File not found", row["hint_text"])

        # Test apply
        mock_entry = MagicMock()
        mock_entry.get_text.return_value = "new_folder/found_image.jpg"
        dlg.row_targets = [{"entry": row, "path_entry": mock_entry}]

        with (
            patch(
                "gramps.plugins.tool.gwizardmediafix.os.path.exists", return_value=True
            ),
            patch("gramps.plugins.tool.gwizardmediafix.OkDialog"),
        ):
            dlg.cb_apply(MagicMock())

        updated = self.db.get_media_from_handle(m_handle)
        self.assertEqual(
            os.path.normpath(updated.get_path()),
            os.path.normpath("new_folder/found_image.jpg"),
        )

    def test_find_missing_media_base_path_selector(self) -> None:
        """FindMissingMediaDialog saves a chosen base media path at once."""
        self.db.set_mediapath(None)
        dlg = FindMissingMediaDialog(dbstate=self.dbstate)
        self.assertTrue(hasattr(dlg, "path_entry"))
        self.assertTrue(hasattr(dlg, "path_button"))

        chosen_folder = os.path.join(USER_HOME, "MissingMediaDestination")
        mock_chooser = MagicMock()
        mock_chooser.run.return_value = Gtk.ResponseType.OK
        mock_chooser.get_filename.return_value = chosen_folder

        with patch(
            "gramps.plugins.tool.gwizardmediafix.Gtk.FileChooserDialog",
            return_value=mock_chooser,
        ):
            dlg.cb_select_mediapath()

        self.assertEqual(dlg.path_entry.get_text(), chosen_folder)
        self.assertEqual(dlg.base_dir, os.path.normpath(os.path.abspath(chosen_folder)))
        # Saved without pressing Apply.
        self.assertEqual(self.db.get_mediapath(), chosen_folder)

        # Cancelling the chooser changes nothing.
        mock_chooser.run.return_value = Gtk.ResponseType.CANCEL
        mock_chooser.get_filename.return_value = os.path.join(USER_HOME, "Other")
        with patch(
            "gramps.plugins.tool.gwizardmediafix.Gtk.FileChooserDialog",
            return_value=mock_chooser,
        ):
            dlg.cb_select_mediapath()
        self.assertEqual(self.db.get_mediapath(), chosen_folder)

    def test_consolidate_media_location_apply(self) -> None:
        """ConsolidateMediaLocationDialog detects non-standard/absolute paths and applies."""
        with DbTxn("Create media", self.db) as trans:
            m = Media()
            # The description names someone: a record linked to no one and
            # naming no one keeps its file name.
            m.set_description("Smith, John - Scattered photo")
            m.set_path("subfolder\\backslashes.jpg")
            m_handle = self.db.add_media(m, trans)

        dlg = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
        self.assertEqual(len(dlg.rows), 1)
        row = dlg.rows[0]
        expected_sug = os.path.normpath(
            os.path.join(
                dlg.base_dir, f"{m.get_gramps_id()}_Smith_John-Scattered_photo.jpg"
            )
        )
        self.assertEqual(os.path.normpath(row["suggested_path"]), expected_sug)

        mock_entry = MagicMock()
        mock_entry.get_text.return_value = "subfolder/backslashes.jpg"
        dlg.row_targets = [{"entry": row, "path_entry": mock_entry}]

        with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
            dlg.cb_apply(MagicMock())

        # The source file does not exist, so the record must be left unchanged.
        # (Compare with "/" separators: normpath only converts "\\" on Windows.)
        updated = self.db.get_media_from_handle(m_handle)
        self.assertEqual(
            updated.get_path().replace("\\", "/"),
            "subfolder/backslashes.jpg",
        )

    def test_apply_filename_standards(self) -> None:
        """FixMediaReferencesDialog resolves duplicate references where a single media file is used for multiple references."""
        with DbTxn("Create duplicate media", self.db) as trans:
            m1 = Media()
            m1.set_description("Photo 1")
            m1.set_path("shared/file.jpg")
            m1_h = self.db.add_media(m1, trans)

            m2 = Media()
            m2.set_description("Photo 2")
            m2.set_path("shared/file.jpg")
            self.db.add_media(m2, trans)

            p1 = Person()
            mr1 = MediaRef()
            mr1.set_reference_handle(m1_h)
            p1.add_media_reference(mr1)
            self.db.add_person(p1, trans)

        dlg = FixMediaReferencesDialog(dbstate=self.dbstate)
        self.assertEqual(len(dlg.groups), 1)
        group = dlg.groups[0]
        self.assertEqual(group["keeper"]["handle"], m1_h)
        self.assertEqual(len(group["records"]), 2)

    def test_resolve_media_reference_context_person(self) -> None:
        """Resolve context for media referenced by a Person."""
        with DbTxn("Create person media", self.db) as trans:
            m = Media()
            m.set_description("Headstone")
            m.set_path("photos/raw_scan.JPG")
            m_handle = self.db.add_media(m, trans)

            p = Person()
            n = Name()
            s = Surname()
            s.set_surname("Doe")
            n.add_surname(s)
            n.set_first_name("Mary")
            p.set_primary_name(n)

            d = Date()
            d.set_year(1985)
            e = Event()
            e.set_type(EventType.DEATH)
            e.set_date_object(d)
            e_h = self.db.add_event(e, trans)
            eref = EventRef()
            eref.set_reference_handle(e_h)
            p.add_event_ref(eref)

            mref = MediaRef()
            mref.set_reference_handle(m_handle)
            p.add_media_reference(mref)
            self.db.add_person(p, trans)

        media = self.db.get_media_from_handle(m_handle)
        ctx = resolve_media_reference_context(self.db, media)
        self.assertEqual(ctx["surname"], "Doe")
        self.assertEqual(ctx["given"], "Mary")
        self.assertEqual(ctx["doc_type"], "Headstone")
        self.assertEqual(ctx["year"], "1985")

        std_path = sanitize_standard_filename(media.get_path(), db=self.db, media=media)
        self.assertEqual(
            std_path,
            os.path.join("photos", f"{ctx['ref_id']}_Doe_Mary-Headstone-1985.jpg"),
        )

    def test_unlinked_media_keeps_its_name(self) -> None:
        """A record linked to no one, whose description names no one, keeps
        its file name instead of getting one that starts with its own ID."""
        with DbTxn("Create unlinked media", self.db) as trans:
            m = Media()
            m.set_description("John Smith 1950 Census")
            m.set_path("scans/john_census.jpg")
            m_handle = self.db.add_media(m, trans)

        media = self.db.get_media_from_handle(m_handle)
        self.assertEqual(
            sanitize_standard_filename(media.get_path(), db=self.db, media=media),
            os.path.join("scans", "john_census.jpg"),
        )
        report = generate_media_fix_report(self.db)
        self.assertIn("Non-standard filenames:    0", report)
        self.assertIn("[%s] John Smith 1950 Census" % media.get_gramps_id(), report)

    def test_unlinked_media_named_in_description_is_renamed(self) -> None:
        """An unlinked record whose description starts "Surname, Given -"
        still gets a standard name."""
        with DbTxn("Create unlinked media", self.db) as trans:
            m = Media()
            m.set_description("Smith, John - Census 1950")
            m.set_path("scans/john_census.jpg")
            m_handle = self.db.add_media(m, trans)

        media = self.db.get_media_from_handle(m_handle)
        self.assertEqual(
            sanitize_standard_filename(media.get_path(), db=self.db, media=media),
            os.path.join(
                "scans", f"{media.get_gramps_id()}_Smith_John-Census-1950.jpg"
            ),
        )

    def test_person_name_in_description_not_repeated(self) -> None:
        """A description that repeats the person's name ("John Smith 1910
        Census" for John William Smith) does not repeat it in the file name."""
        with DbTxn("Create person media", self.db) as trans:
            m = Media()
            m.set_description("John Smith 1910 Census")
            m.set_path("scans/census.jpg")
            m_handle = self.db.add_media(m, trans)

            p = Person()
            n = Name()
            s = Surname()
            s.set_surname("Smith")
            n.add_surname(s)
            n.set_first_name("John William")
            p.set_primary_name(n)
            mref = MediaRef()
            mref.set_reference_handle(m_handle)
            p.add_media_reference(mref)
            self.db.add_person(p, trans)

        media = self.db.get_media_from_handle(m_handle)
        person = self.db.get_person_from_handle(p.get_handle())
        self.assertEqual(
            sanitize_standard_filename(media.get_path(), db=self.db, media=media),
            os.path.join(
                "scans",
                f"{person.get_gramps_id()}_Smith_John_William-Census-1910.jpg",
            ),
        )

    def test_description_of_only_the_name_is_a_photo(self) -> None:
        """A description that is only the person's name ("JohnSmith") gives
        the default document type, not the name again."""
        with DbTxn("Create person media", self.db) as trans:
            m = Media()
            m.set_description("JohnSmith")
            m.set_path("scans/portrait.jpg")
            m_handle = self.db.add_media(m, trans)

            p = Person()
            n = Name()
            s = Surname()
            s.set_surname("Smith")
            n.add_surname(s)
            n.set_first_name("John")
            p.set_primary_name(n)
            mref = MediaRef()
            mref.set_reference_handle(m_handle)
            p.add_media_reference(mref)
            self.db.add_person(p, trans)

        media = self.db.get_media_from_handle(m_handle)
        person = self.db.get_person_from_handle(p.get_handle())
        self.assertEqual(
            sanitize_standard_filename(media.get_path(), db=self.db, media=media),
            os.path.join("scans", f"{person.get_gramps_id()}_Smith_John-Photo.jpg"),
        )

    def _person(self, trans: DbTxn, surname: str, given: str) -> Person:
        """Add a person with one name and return them."""
        p = Person()
        n = Name()
        s = Surname()
        s.set_surname(surname)
        n.add_surname(s)
        n.set_first_name(given)
        p.set_primary_name(n)
        self.db.add_person(p, trans)
        return p

    def _media_of(self, trans: DbTxn, person: Person, desc: str) -> Media:
        """Add a media record of person, with a description."""
        m = Media()
        m.set_description(desc)
        m.set_path("scans/portrait.png")
        self.db.add_media(m, trans)
        mref = MediaRef()
        mref.set_reference_handle(m.get_handle())
        person.add_media_reference(mref)
        self.db.commit_person(person, trans)
        return m

    def _place_with_media(self, trans: DbTxn, desc: str) -> tuple[Place, Media]:
        """Add a place with a media record attached to it."""
        m = Media()
        m.set_description(desc)
        m.set_path("scans/sheet.jpg")
        self.db.add_media(m, trans)
        place = Place()
        pname = PlaceName()
        pname.set_value("12 Main Street")
        place.set_name(pname)
        mref = MediaRef()
        mref.set_reference_handle(m.get_handle())
        place.add_media_reference(mref)
        self.db.add_place(place, trans)
        return place, m

    def _event_at(self, trans: DbTxn, person: Person, place: Place) -> None:
        """Give a person an event at a place."""
        event = Event()
        event.set_type(EventType.RESIDENCE)
        event.set_place_handle(place.get_handle())
        self.db.add_event(event, trans)
        eref = EventRef()
        eref.set_reference_handle(event.get_handle())
        person.add_event_ref(eref)
        self.db.commit_person(person, trans)

    def _std_name(self, media: Media) -> str:
        """The standard file name for a media record."""
        media = self.db.get_media_from_handle(media.get_handle())
        return os.path.basename(
            sanitize_standard_filename(media.get_path(), db=self.db, media=media)
        )

    def test_place_media_named_after_person_there(self) -> None:
        """A picture attached to a place (a census sheet's address) is named
        after the person with an event there."""
        with DbTxn("Create place media", self.db) as trans:
            place, media = self._place_with_media(trans, "Census 1950")
            john = self._person(trans, "Smith", "John")
            self._event_at(trans, john, place)
        john = self.db.get_person_from_handle(john.get_handle())
        self.assertEqual(
            self._std_name(media), f"{john.get_gramps_id()}_Smith_John-Census-1950.jpg"
        )

    def test_place_media_shared_place(self) -> None:
        """At a place shared by several people, the one the description names
        is chosen; when it names no one, the file is named after the place."""
        with DbTxn("Create place media", self.db) as trans:
            place, named = self._place_with_media(trans, "Mary Jones 1950 Census")
            john = self._person(trans, "Smith", "John")
            mary = self._person(trans, "Jones", "Mary")
            self._event_at(trans, john, place)
            self._event_at(trans, mary, place)
            unnamed = Media()
            unnamed.set_description("House 1950")
            unnamed.set_path("scans/house.jpg")
            self.db.add_media(unnamed, trans)
            mref = MediaRef()
            mref.set_reference_handle(unnamed.get_handle())
            place = self.db.get_place_from_handle(place.get_handle())
            place.add_media_reference(mref)
            self.db.commit_place(place, trans)
        mary = self.db.get_person_from_handle(mary.get_handle())
        place = self.db.get_place_from_handle(place.get_handle())
        self.assertEqual(
            self._std_name(named), f"{mary.get_gramps_id()}_Jones_Mary-Census-1950.jpg"
        )
        self.assertEqual(
            self._std_name(unnamed), f"{place.get_gramps_id()}-House-1950.jpg"
        )

    def test_earlier_standard_name_as_description(self) -> None:
        """A description that is the file's earlier standard name
        ("I00012_Smith_John-portrait") does not repeat the name and ID."""
        with DbTxn("Create person media", self.db) as trans:
            john = self._person(trans, "Smith", "John")
            john = self.db.get_person_from_handle(john.get_handle())
            gid = john.get_gramps_id()
            media = self._media_of(trans, john, f"{gid}_Smith_John-portrait-1950")
        self.assertEqual(self._std_name(media), f"{gid}_Smith_John-portrait-1950.png")

    def test_married_name_in_description_not_repeated(self) -> None:
        """A wife's married name (her husband's surname, or an alternate
        name) is taken out of the document type like her own name."""
        with DbTxn("Create family", self.db) as trans:
            wife = self._person(trans, "Jones", "Mary Ann")
            husband = self._person(trans, "Smith", "John")
            fam = Family()
            fam.set_father_handle(husband.get_handle())
            fam.set_mother_handle(wife.get_handle())
            self.db.add_family(fam, trans)
            wife.add_family_handle(fam.get_handle())
            husband.add_family_handle(fam.get_handle())
            self.db.commit_person(husband, trans)
            from_husband = self._media_of(trans, wife, "MarySmith_portrait")

            other = self._person(trans, "Brown", "Jane")
            alt = Name()
            alt_s = Surname()
            alt_s.set_surname("Green")
            alt.add_surname(alt_s)
            alt.set_type(NameType.MARRIED)
            other.add_alternate_name(alt)
            from_alternate = self._media_of(trans, other, "Jane Green portrait")

        for media, person in ((from_husband, wife), (from_alternate, other)):
            media = self.db.get_media_from_handle(media.get_handle())
            person = self.db.get_person_from_handle(person.get_handle())
            name = person.get_primary_name()
            with self.subTest(media=media.get_description()):
                self.assertEqual(
                    sanitize_standard_filename(
                        media.get_path(), db=self.db, media=media
                    ),
                    os.path.join(
                        "scans",
                        "%s_%s_%s-portrait.png"
                        % (
                            person.get_gramps_id(),
                            name.get_surname(),
                            name.get_first_name().replace(" ", "_"),
                        ),
                    ),
                )

    def test_husband_keeps_his_name_only(self) -> None:
        """A husband's own name is stripped, not his wife's maiden name."""
        with DbTxn("Create family", self.db) as trans:
            wife = self._person(trans, "Jones", "Mary")
            husband = self._person(trans, "Smith", "John")
            fam = Family()
            fam.set_father_handle(husband.get_handle())
            fam.set_mother_handle(wife.get_handle())
            self.db.add_family(fam, trans)
            wife.add_family_handle(fam.get_handle())
            husband.add_family_handle(fam.get_handle())
            self.db.commit_person(wife, trans)
            media = self._media_of(trans, husband, "JohnJones letter")

        media = self.db.get_media_from_handle(media.get_handle())
        husband = self.db.get_person_from_handle(husband.get_handle())
        self.assertEqual(
            sanitize_standard_filename(media.get_path(), db=self.db, media=media),
            os.path.join(
                "scans", f"{husband.get_gramps_id()}_Smith_John-JohnJones_letter.png"
            ),
        )

    def test_resolve_media_reference_context_event(self) -> None:
        """Resolve context for media referenced by an Event with a Person participant."""
        with DbTxn("Create event media", self.db) as trans:
            m = Media()
            m.set_description("Birth Certificate")
            m.set_path("documents/cert_scan.PNG")
            m_handle = self.db.add_media(m, trans)

            d = Date()
            d.set_year(1920)
            e = Event()
            e.set_type(EventType.BIRTH)
            e.set_date_object(d)
            mref = MediaRef()
            mref.set_reference_handle(m_handle)
            e.add_media_reference(mref)
            e_handle = self.db.add_event(e, trans)

            p = Person()
            n = Name()
            s = Surname()
            s.set_surname("Smith")
            n.add_surname(s)
            n.set_first_name("John")
            p.set_primary_name(n)
            eref = EventRef()
            eref.set_reference_handle(e_handle)
            p.add_event_ref(eref)
            self.db.add_person(p, trans)

        media = self.db.get_media_from_handle(m_handle)
        ctx = resolve_media_reference_context(self.db, media)
        self.assertEqual(ctx["surname"], "Smith")
        self.assertEqual(ctx["given"], "John")
        self.assertEqual(ctx["year"], "1920")

        std_path = sanitize_standard_filename(media.get_path(), db=self.db, media=media)
        self.assertEqual(
            std_path,
            os.path.join(
                "documents",
                f"{ctx['ref_id']}_Smith_John-Birth_Certificate-1920.png",
            ),
        )

    def test_format_standard_filename_presets(self) -> None:
        """All filename presets produce platform-safe filenames without invalid characters."""
        context = {
            "ref_id": "I0042",
            "surname": "Smith",
            "given": "John",
            "doc_type": "Birth Certificate",
            "year": "1920",
            "id": "O0001",
            "orig": "scan#1 (original)",
            "ext": "JPEG",
        }
        for tmpl, _desc in FILENAME_PRESETS:
            formatted = format_standard_filename(tmpl, context)
            self.assertTrue(formatted.endswith(".jpeg"))
            self.assertNotIn(" ", formatted)
            self.assertNotIn(",", formatted)
            self.assertNotIn("_-_", formatted)
            self.assertNotIn("--", formatted)
            self.assertNotIn("__", formatted)
            self.assertLessEqual(len(formatted), 90)

    def test_format_standard_filename_without_extension(self) -> None:
        """A file with no extension gets none (no '.jpg' or trailing dot)."""
        context = {
            "ref_id": "I0042",
            "surname": "Smith",
            "given": "John",
            "doc_type": "Census",
            "year": "1920",
            "id": "O0001",
            "orig": "scan 1",
            "ext": "",
        }
        for tmpl, _desc in FILENAME_PRESETS:
            with self.subTest(template=tmpl):
                formatted = format_standard_filename(tmpl, context)
                self.assertNotIn(".", formatted)
        self.assertEqual(
            format_standard_filename(
                "{ref_id}_{surname}_{given}-{doc_type}-{year}.{ext}", context
            ),
            "I0042_Smith_John-Census-1920",
        )
        self.assertEqual(
            sanitize_standard_filename("/pics/scan 1", template="{orig}.{ext}"),
            os.path.join("/pics", "scan_1"),
        )

    def test_gwizard_media_fix_window_buttons(self) -> None:
        """GWizardMediaFix controller initializes with the required buttons."""
        mock_user = MagicMock()
        mock_user.uistate.window = MagicMock()

        tool_instance = GWizardMediaFix.__new__(GWizardMediaFix)
        tool_instance.dbstate = self.dbstate
        tool_instance.buttons = {}
        setattr(tool_instance, "close", MagicMock())
        setattr(tool_instance, "set_window", MagicMock())
        setattr(tool_instance, "setup_configs", MagicMock())

        tool_instance._build_window(mock_user.uistate)

        self.assertIn("generate", tool_instance.buttons)
        self.assertIn("find_missing", tool_instance.buttons)
        self.assertIn("fix_references", tool_instance.buttons)
        self.assertIn("consolidate_location", tool_instance.buttons)
        self.assertIn("auto_all", tool_instance.buttons)
        self.assertNotIn("apply_standards", tool_instance.buttons)
        self.assertNotIn("view", tool_instance.buttons)

        button_keys = list(tool_instance.buttons.keys())
        self.assertLess(
            button_keys.index("fix_references"),
            button_keys.index("consolidate_location"),
        )

    def test_generate_media_fix_report(self) -> None:
        """Report generation counts missing, found, absolute, and non-standard files."""
        with DbTxn("Create media for report", self.db) as trans:
            m1 = Media()
            m1.set_description("Test Missing")
            m1.set_path("some/missing/file.png")
            self.db.add_media(m1, trans)

        report = generate_media_fix_report(self.db)
        self.assertIn("GWIZARD MEDIA FIX REPORT", report)
        self.assertIn("Total media records:       1", report)
        self.assertIn("Files missing on disk:     1", report)
        self.assertIn("Test Missing", report)
        self.assertIn("Duplicate file references:", report)

    def test_citation_backlink_deep_traversal(self) -> None:
        """Citation backlinks traverse through Event to Person to extract surname and event type."""
        with DbTxn("Create citation hierarchy", self.db) as trans:
            s = Source()
            s.set_title("FamilySearch")
            s_h = self.db.add_source(s, trans)

            c = Citation()
            c.set_page("p. 42")
            c.set_reference_handle(s_h)
            c_h = self.db.add_citation(c, trans)

            m = Media()
            m.set_path("C:/gramps_dev/Barton, Walter James - 1910Census.jpg")
            m.set_description("1910 Census scan")
            m_h = self.db.add_media(m, trans)

            mref = MediaRef()
            mref.set_reference_handle(m_h)
            c.add_media_reference(mref)
            self.db.commit_citation(c, trans)

            e = Event()
            e.set_type(EventType.CENSUS)
            e.set_description("1910 Census")
            d = Date()
            d.set_year(1910)
            e.set_date_object(d)
            e.add_citation(c_h)
            e_h = self.db.add_event(e, trans)

            p = Person()
            n = Name()
            sur = Surname()
            sur.set_surname("Barton")
            n.add_surname(sur)
            n.set_first_name("Walter James")
            p.set_primary_name(n)
            eref = EventRef()
            eref.set_reference_handle(e_h)
            p.add_event_ref(eref)
            self.db.add_person(p, trans)

        media = self.db.get_media_from_handle(m_h)
        ctx = resolve_media_reference_context(self.db, media)
        self.assertEqual(ctx["surname"], "Barton")
        self.assertEqual(ctx["given"], "Walter James")
        self.assertEqual(ctx["doc_type"], "Census_scan")
        self.assertEqual(ctx["year"], "1910")
        self.assertIn("Citation:", ctx["assoc"])
        self.assertIn("Event: Census 1910", ctx["assoc"])
        self.assertIn("Barton, Walter James", ctx["assoc"])

        std = sanitize_standard_filename(media.get_path(), db=self.db, media=media)
        self.assertEqual(
            std,
            os.path.join(
                "C:/gramps_dev",
                f"{ctx['ref_id']}_Barton_Walter_James-Census_scan-1910.jpg",
            ),
        )

    def test_deduplicate_name_and_document_year(self) -> None:
        """Redundant names in descriptions are stripped and document year takes precedence over birth year."""
        with DbTxn("Create Carsen media", self.db) as trans:
            m = Media()
            m.set_description("Carsen, Helen - 1900Census")
            m.set_path("Media/Carsen, Helen - 1900Census.jpg")
            m_h = self.db.add_media(m, trans)

            p = Person()
            n = Name()
            s = Surname()
            s.set_surname("Carson")
            n.add_surname(s)
            n.set_first_name("Helen")
            p.set_primary_name(n)

            # Person's birth event is 1885
            d = Date()
            d.set_year(1885)
            e = Event()
            e.set_type(EventType.BIRTH)
            e.set_date_object(d)
            e_h = self.db.add_event(e, trans)
            eref = EventRef()
            eref.set_reference_handle(e_h)
            p.add_event_ref(eref)

            mref = MediaRef()
            mref.set_reference_handle(m_h)
            p.add_media_reference(mref)
            self.db.add_person(p, trans)

        media = self.db.get_media_from_handle(m_h)
        ctx = resolve_media_reference_context(self.db, media)
        self.assertEqual(ctx["surname"], "Carson")
        self.assertEqual(ctx["given"], "Helen")
        # Document year 1900 from description overrides birth year 1885
        self.assertEqual(ctx["year"], "1900")
        self.assertEqual(ctx["doc_type"], "Census")

        std = sanitize_standard_filename(media.get_path(), db=self.db, media=media)
        self.assertEqual(
            std,
            os.path.join(
                "Media",
                f"{ctx['ref_id']}_Carson_Helen-Census-1900.jpg",
            ),
        )

    def test_duplicate_media_references_detection_and_sync(self) -> None:
        """Duplicate media records pointing to the same file are detected and synchronized."""
        with DbTxn("Create duplicate media", self.db) as trans:
            for i in range(3):
                m = Media()
                m.set_description("Barton 1910 Census")
                m.set_path("C:/gramps_dev/Barton, Walter James - 1910Census.jpg")
                self.db.add_media(m, trans)

        dups = find_duplicate_media_references(self.db)
        self.assertEqual(len(dups), 1)
        records = list(dups.values())[0]
        self.assertEqual(len(records), 3)

        dlg = FixMediaReferencesDialog(dbstate=self.dbstate)
        self.assertEqual(len(dlg.groups), 1)
        self.assertEqual(len(dlg.groups[0]["records"]), 3)

        report = generate_media_fix_report(self.db)
        self.assertIn("DUPLICATE FILE REFERENCES", report)
        self.assertIn("Referenced by 3 media records", report)

    def test_get_media_base_path(self) -> None:
        """get_media_base_path resolves the base path exactly as Gramps does."""
        from gramps.gen.const import USER_PICTURES
        from gramps.gen.utils.file import media_path
        from gramps.plugins.tool.gwizard_mediafix_common import path_key

        # Unset: Gramps (and so the tool) uses the Pictures folder
        self.db.set_mediapath(None)
        self.assertEqual(
            get_media_base_path(self.db),
            os.path.normpath(os.path.abspath(USER_PICTURES)),
        )

        # No database at all: same fallback
        self.assertEqual(
            get_media_base_path(None), os.path.normpath(os.path.abspath(USER_PICTURES))
        )

        # Absolute, relative and blank settings all agree with media_path()
        for setting in (
            os.path.join(USER_HOME, "CustomFamilyMedia"),
            "relative/media",
            "   ",
        ):
            with self.subTest(setting=setting):
                self.db.set_mediapath(setting)
                self.assertEqual(
                    path_key(get_media_base_path(self.db)),
                    path_key(media_path(self.db)),
                )

        # Configured absolute path keeps its case
        custom_path = os.path.join(USER_HOME, "CustomFamilyMedia")
        self.db.set_mediapath(custom_path)
        self.assertEqual(
            get_media_base_path(self.db), os.path.normpath(os.path.abspath(custom_path))
        )

    def test_media_fix_report_dialog_displays_base_path(self) -> None:
        """MediaFixReportDialog displays the media base path near the top."""
        custom_path = os.path.join(USER_HOME, "TestReportMediaPath")
        self.db.set_mediapath(custom_path)
        dlg = MediaFixReportDialog(
            report_text="Sample report content",
            dbstate=self.dbstate,
        )
        self.assertEqual(dlg.base_dir, os.path.normpath(os.path.abspath(custom_path)))
        self.assertTrue(hasattr(dlg, "base_path_label"))
        self.assertIn(
            os.path.normpath(os.path.abspath(custom_path)),
            dlg.base_path_label.markup or dlg.base_path_label.text,
        )
        self.assertEqual(dlg.report_text, "Sample report content")

    def test_consolidate_media_location_base_path_display(self) -> None:
        """ConsolidateMediaLocationDialog uses the saved media base path and suggests relative paths."""
        custom_path = os.path.join(USER_HOME, "ConsolidateTestMedia")
        self.db.set_mediapath(custom_path)

        with DbTxn("Create media in custom path", self.db) as trans:
            m = Media()
            m.set_description("Smith, John - Absolute inside base")
            target_file = os.path.join(custom_path, "sub", "photo.jpg")
            m.set_path(target_file)
            self.db.add_media(m, trans)

        dlg = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
        self.assertEqual(dlg.base_dir, os.path.normpath(os.path.abspath(custom_path)))
        self.assertEqual(len(dlg.rows), 1)
        # Value in Hint should be base media path plus filename with naming standard
        std_fname = f"{m.get_gramps_id()}_Smith_John-Absolute_inside_base.jpg"
        expected_std = os.path.normpath(os.path.join(custom_path, std_fname))
        self.assertEqual(
            os.path.normpath(dlg.rows[0]["suggested_path"]),
            expected_std,
        )
        self.assertEqual(
            os.path.normpath(dlg.rows[0]["hint_text"]),
            expected_std,
        )

        # Switch to Keep original filename radio button
        dlg.radio_keep_original.set_active(True)
        dlg._recompute_hints()
        expected_orig = os.path.normpath(os.path.join(custom_path, "photo.jpg"))
        self.assertEqual(
            os.path.normpath(dlg.rows[0]["suggested_path"]),
            expected_orig,
        )
        self.assertEqual(
            os.path.normpath(dlg.rows[0]["hint_text"]),
            expected_orig,
        )

        # Accept hints copies to Consolidated Path textbox
        with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
            dlg.cb_accept_hints(MagicMock())
        self.assertEqual(
            os.path.normpath(dlg.row_targets[0]["path_entry"].get_text()),
            expected_orig,
        )

    def test_find_and_consolidate_quotes_and_spaces(self) -> None:
        """Find Media and Consolidate operations handle paths enclosed in quotes and containing spaces."""
        temp_dir = tempfile.mkdtemp()
        try:
            # File with spaces on disk
            real_file = os.path.join(temp_dir, "My Photo File 1920.jpg")
            with open(real_file, "w") as f:
                f.write("content")

            with DbTxn("Create media with missing path", self.db) as trans:
                m = Media()
                m.set_description("Smith, John - Photo with spaces")
                m.set_path("missing/old photo.jpg")
                m_h = self.db.add_media(m, trans)

            dlg_find = FindMissingMediaDialog(dbstate=self.dbstate)
            self.assertEqual(len(dlg_find.rows), 1)

            # User enters/pastes path enclosed in quotes (e.g. copied from Windows Explorer)
            quoted_input = f'"{real_file}"'
            mock_entry = MagicMock()
            mock_entry.get_text.return_value = quoted_input
            dlg_find.row_targets = [
                {"entry": dlg_find.rows[0], "path_entry": mock_entry}
            ]

            with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
                dlg_find.cb_apply(MagicMock())

            # Path stored in database must be stripped of quotes
            updated = self.db.get_media_from_handle(m_h)
            self.assertEqual(updated.get_path(), real_file)
            self.assertFalse(updated.get_path().startswith('"'))

            # Report should now find the file on disk instead of reporting it missing
            report = generate_media_fix_report(self.db)
            self.assertIn("Files found on disk:       1", report)
            self.assertIn("Files missing on disk:     0", report)

            # Consolidate media location with spaces and quotes in base path
            base_dir = os.path.join(temp_dir, "Consolidated Media Base")
            os.makedirs(base_dir, exist_ok=True)
            self.db.set_mediapath(f'"{base_dir}"')

            dlg_cons = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
            self.assertEqual(
                dlg_cons.base_dir, os.path.normpath(os.path.abspath(base_dir))
            )

            # User accepts hints or inputs path
            hint_sug = dlg_cons.rows[0]["suggested_path"]
            self.assertIn("Photo_with_spaces.jpg", hint_sug)
            self.assertIn("Consolidated Media Base", hint_sug)

            mock_cons_entry = MagicMock()
            mock_cons_entry.get_text.return_value = f'"{hint_sug}"'
            dlg_cons.row_targets[0]["path_entry"] = mock_cons_entry

            with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
                dlg_cons.cb_apply(MagicMock())

            # File should be moved to destination and updated in DB without quotes
            updated_cons = self.db.get_media_from_handle(m_h)
            from gramps.plugins.tool.gwizard_mediafix_common import to_db_path

            self.assertEqual(
                os.path.normpath(updated_cons.get_path()),
                os.path.normpath(to_db_path(hint_sug, base_dir)),
            )
            self.assertTrue(os.path.exists(hint_sug))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_consolidate_media_location_has_no_path_selector(self) -> None:
        """The base media path is set in Step 2, not in Consolidate.

        Consolidate only reads the saved setting and never changes it.
        """
        custom_path = os.path.join(USER_HOME, "SelectorTestMedia")
        self.db.set_mediapath(custom_path)

        dlg = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
        # (hasattr() cannot be used: the GTK fakes answer any attribute.)
        for name in ("path_entry", "path_button", "base_path_label"):
            self.assertNotIn(name, vars(dlg))
        for name in ("cb_set_mediapath", "cb_select_mediapath"):
            self.assertNotIn(name, vars(ConsolidateMediaLocationDialog))
        self.assertEqual(dlg.base_dir, os.path.normpath(os.path.abspath(custom_path)))

        with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
            dlg.cb_apply(MagicMock())
        self.assertEqual(self.db.get_mediapath(), custom_path)

    def test_consolidate_media_location_radio_buttons_move_vs_copy(self) -> None:
        """ConsolidateMediaLocationDialog provides radio buttons for move files vs make a copy."""
        dlg = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
        self.assertTrue(hasattr(dlg, "radio_move"))
        self.assertTrue(hasattr(dlg, "radio_copy"))
        self.assertTrue(dlg.radio_move.get_active())
        self.assertFalse(dlg.radio_copy.get_active())

        with tempfile.TemporaryDirectory() as temp_dir:
            test_file = os.path.join(temp_dir, "test.jpg")
            with open(test_file, "w") as f:
                f.write("content")

            with DbTxn("Create media for move", self.db) as trans:
                m = Media()
                m.set_description("Test Move")
                m.set_path(test_file)
                m_h = self.db.add_media(m, trans)

            mock_entry = MagicMock()
            mock_entry.get_text.return_value = os.path.join(
                temp_dir, "dest", "test.jpg"
            )
            dlg.row_targets = [
                {
                    "entry": {
                        "handle": m_h,
                        "raw_path": test_file,
                        "src_full": test_file,
                        "gramps_id": "O0001",
                    },
                    "path_entry": mock_entry,
                }
            ]

            with (
                patch(
                    "gramps.plugins.tool.gwizardmediafix.relocate_file",
                    return_value=(True, ""),
                ) as mock_relocate,
                patch("gramps.plugins.tool.gwizardmediafix.OkDialog"),
            ):
                dlg.cb_apply(MagicMock())
                mock_relocate.assert_called_once()
                self.assertFalse(mock_relocate.call_args[1].get("copy", False))

            dlg.radio_copy.set_active(True)
            with (
                patch(
                    "gramps.plugins.tool.gwizardmediafix.relocate_file",
                    return_value=(True, ""),
                ) as mock_relocate,
                patch("gramps.plugins.tool.gwizardmediafix.OkDialog"),
            ):
                dlg.cb_apply(MagicMock())
                mock_relocate.assert_called_once()
                self.assertTrue(mock_relocate.call_args[1].get("copy", False))

    def test_generate_media_fix_report_includes_base_path(self) -> None:
        """generate_media_fix_report includes the base media path in summary metrics."""
        custom_path = os.path.join(USER_HOME, "ReportMetricsMedia")
        self.db.set_mediapath(custom_path)
        report = generate_media_fix_report(self.db)
        self.assertIn("Base media path:", report)
        self.assertIn(os.path.normpath(os.path.abspath(custom_path)), report)

    def test_is_in_default_path(self) -> None:
        """is_in_default_path detects relative and absolute paths within base_dir."""
        base = os.path.join(USER_HOME, "MediaBase")
        self.assertTrue(is_in_default_path("photos/family.jpg", base))
        self.assertTrue(is_in_default_path("simple.png", base))
        self.assertTrue(
            is_in_default_path(os.path.join(base, "photos", "family.jpg"), base)
        )
        self.assertFalse(
            is_in_default_path(os.path.join(USER_HOME, "OtherDir", "pic.jpg"), base)
        )
        self.assertFalse(is_in_default_path("", base))
        self.assertFalse(is_in_default_path("photos/family.jpg", ""))

    def test_find_unreferenced_default_path_files(self) -> None:
        """find_unreferenced_default_path_files finds files on disk not connected to database media objects."""
        temp_dir = tempfile.mkdtemp()
        try:
            # Create two files on disk
            ref_file = os.path.join(temp_dir, "referenced.jpg")
            with open(ref_file, "w") as f:
                f.write("content")
            unref_file = os.path.join(temp_dir, "unreferenced.png")
            with open(unref_file, "w") as f:
                f.write("content")

            # Reference only ref_file in the database
            with DbTxn("Add referenced media", self.db) as trans:
                m = Media()
                m.set_path(ref_file)
                self.db.add_media(m, trans)

            unref_list = find_unreferenced_default_path_files(self.db, temp_dir)
            self.assertEqual(len(unref_list), 1)
            self.assertEqual(unref_list[0], "unreferenced.png")
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_media_multiple_and_zero_database_references(self) -> None:
        """generate_media_fix_report detects media records with multiple links and zero links."""
        with DbTxn("Create media with various references", self.db) as trans:
            # Media 1: referenced by 2 people (multiple references)
            m1 = Media()
            m1.set_description("Shared Photo")
            m1.set_path("shared.jpg")
            m1_handle = self.db.add_media(m1, trans)

            p1 = Person()
            mr1 = MediaRef()
            mr1.set_reference_handle(m1_handle)
            p1.add_media_reference(mr1)
            self.db.add_person(p1, trans)

            p2 = Person()
            mr2 = MediaRef()
            mr2.set_reference_handle(m1_handle)
            p2.add_media_reference(mr2)
            self.db.add_person(p2, trans)

            # Media 2: unreferenced (0 backlinks)
            m2 = Media()
            m2.set_description("Orphan Media")
            m2.set_path("orphan.jpg")
            self.db.add_media(m2, trans)

        report = generate_media_fix_report(self.db)
        self.assertIn("Shared media records:      1 (info)", report)
        self.assertIn("Unreferenced image tags:   1", report)
        self.assertIn("SHARED MEDIA RECORDS", report)
        self.assertIn("Shared Photo", report)
        self.assertIn("References: 2 (Person: 2)", report)
        self.assertIn("UNREFERENCED IMAGE TAGS / MEDIA RECORDS", report)
        self.assertIn("Orphan Media", report)

    def test_report_default_path_counts(self) -> None:
        """generate_media_fix_report accurately reports default path and outside default path counts."""
        temp_dir = tempfile.mkdtemp()
        try:
            self.db.set_mediapath(temp_dir)
            with DbTxn("Add inside and outside media", self.db) as trans:
                # Media inside default path (relative)
                m_rel = Media()
                m_rel.set_path("inside/photo.jpg")
                self.db.add_media(m_rel, trans)

                # Media outside default path (absolute to other folder)
                other_dir = tempfile.mkdtemp()
                try:
                    m_outside = Media()
                    m_outside.set_path(os.path.join(other_dir, "outside.jpg"))
                    self.db.add_media(m_outside, trans)

                    report = generate_media_fix_report(self.db)
                    self.assertIn("Files in default path:     1", report)
                    self.assertIn("Files outside default path:1", report)
                    self.assertIn("FILES OUTSIDE DEFAULT PATH", report)
                finally:
                    shutil.rmtree(other_dir, ignore_errors=True)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_find_duplicate_media_groups(self) -> None:
        """find_duplicate_media_groups detects duplicate media records pointing to the same file."""
        with DbTxn("Create duplicate media records", self.db) as trans:
            m1 = Media()
            m1.set_description("Photo 1")
            m1.set_path("shared/sample.jpg")
            m1_h = self.db.add_media(m1, trans)

            m2 = Media()
            m2.set_description("Photo 2")
            m2.set_path("shared/sample.jpg")
            self.db.add_media(m2, trans)

            # Person links to m1
            p = Person()
            mref = MediaRef()
            mref.set_reference_handle(m1_h)
            p.add_media_reference(mref)
            self.db.add_person(p, trans)

        groups = find_duplicate_media_groups(self.db)
        self.assertEqual(len(groups), 1)
        g = groups[0]
        self.assertEqual(len(g["records"]), 2)
        # Keeper should be m1 because it has a backlink from Person
        self.assertEqual(g["keeper"]["handle"], m1_h)

    def test_fix_media_references_dialog_merge(self) -> None:
        """FixMediaReferencesDialog merges duplicate records into keeper."""
        with DbTxn("Create duplicate media for merge", self.db) as trans:
            m1 = Media()
            m1.set_description("Primary Photo")
            m1.set_path("shared/test.jpg")
            m1_h = self.db.add_media(m1, trans)

            p1 = Person()
            mr1 = MediaRef()
            mr1.set_reference_handle(m1_h)
            p1.add_media_reference(mr1)
            self.db.add_person(p1, trans)

            m2 = Media()
            m2.set_description("Duplicate Photo")
            m2.set_path("shared/test.jpg")
            m2_h = self.db.add_media(m2, trans)

            p2 = Person()
            mref = MediaRef()
            mref.set_reference_handle(m2_h)
            p2.add_media_reference(mref)
            p2_h = self.db.add_person(p2, trans)

        dlg = FixMediaReferencesDialog(dbstate=self.dbstate)
        self.assertEqual(len(dlg.groups), 1)

        # Select option 0: merge into keeper
        mock_combo = MagicMock()
        mock_combo.get_active.return_value = 0
        dlg.row_targets = [
            {
                "group": dlg.groups[0],
                "action_combo": mock_combo,
            }
        ]

        with patch("gramps.plugins.tool.gw_fixmediareferencesdialog.OkDialog"):
            dlg.cb_apply(MagicMock())

        # m2 should be merged into m1 and removed
        self.assertIsNotNone(self.db.get_media_from_handle(m1_h))
        with self.assertRaises(HandleError):
            self.db.get_media_from_handle(m2_h)

        # Person p2's media reference should now point to m1
        person = self.db.get_person_from_handle(p2_h)
        self.assertEqual(person.get_media_list()[0].get_reference_handle(), m1_h)

    def test_fix_media_references_dialog_copy(self) -> None:
        """FixMediaReferencesDialog creates separate copies of files for duplicate records."""
        with tempfile.TemporaryDirectory() as temp_dir:
            shared_file = os.path.join(temp_dir, "picture.jpg")
            with open(shared_file, "w") as f:
                f.write("content")

            with DbTxn("Create duplicate media for copy", self.db) as trans:
                m1 = Media()
                m1.set_description("Photo A")
                m1.set_path(shared_file)
                self.db.add_media(m1, trans)

                m2 = Media()
                m2.set_description("Photo B")
                m2.set_path(shared_file)
                m2_h = self.db.add_media(m2, trans)

            dlg = FixMediaReferencesDialog(dbstate=self.dbstate)
            mock_combo = MagicMock()
            mock_combo.get_active.return_value = 1  # Create copies
            dlg.row_targets = [
                {
                    "group": dlg.groups[0],
                    "action_combo": mock_combo,
                }
            ]

            with (
                patch(
                    "gramps.plugins.tool.gw_fixmediareferencesdialog.relocate_file",
                    return_value=(True, ""),
                ) as mock_relocate,
                patch("gramps.plugins.tool.gw_fixmediareferencesdialog.OkDialog"),
            ):
                dlg.cb_apply(MagicMock())
                mock_relocate.assert_called_once()
                self.assertTrue(mock_relocate.call_args[1].get("copy", False))

            # m2 path should now be updated to a distinct file path
            updated_m2 = self.db.get_media_from_handle(m2_h)
            self.assertNotEqual(updated_m2.get_path(), shared_file)
            self.assertIn("picture", updated_m2.get_path())

    def test_report_zero_unreferenced_image_tags(self) -> None:
        """Report explicitly notes when zero unreferenced image tags are found."""
        with DbTxn("Create referenced media", self.db) as trans:
            m = Media()
            m.set_path("referenced/photo.jpg")
            m_h = self.db.add_media(m, trans)

            p = Person()
            mref = MediaRef()
            mref.set_reference_handle(m_h)
            p.add_media_reference(mref)
            self.db.add_person(p, trans)

        report = generate_media_fix_report(self.db)
        self.assertIn("Unreferenced image tags:   0", report)
        self.assertIn("0 unreferenced image tags found", report)

    def test_fix_media_references_dialog_delete_unreferenced(self) -> None:
        """FixMediaReferencesDialog detects and deletes unreferenced image tags."""
        with DbTxn("Create unreferenced media", self.db) as trans:
            m = Media()
            m.set_description("Orphan Image Tag")
            m.set_path("orphan/image.jpg")
            m_h = self.db.add_media(m, trans)

        dlg = FixMediaReferencesDialog(dbstate=self.dbstate)
        unref_groups = [g for g in dlg.groups if g.get("type") == "unreferenced"]
        self.assertEqual(len(unref_groups), 1)
        self.assertEqual(unref_groups[0]["keeper"]["handle"], m_h)

        # Apply deletion (choice 0)
        dlg.row_targets[0]["action_combo"].set_active(0)
        with patch("gramps.plugins.tool.gw_fixmediareferencesdialog.OkDialog"):
            dlg.cb_apply(MagicMock())

        # Media record should now be deleted from database
        with self.assertRaises(HandleError):
            self.db.get_media_from_handle(m_h)

    def test_check_path_permission_ancestors(self) -> None:
        """check_path_permission identifies the highest-level directory that cannot be read."""
        temp_dir = tempfile.mkdtemp()
        try:
            restricted_dir = os.path.join(temp_dir, "RestrictedDir")
            os.makedirs(restricted_dir)
            test_file = os.path.join(restricted_dir, "nested", "photo.jpg")

            orig_scandir = os.scandir

            def mock_scandir(p: Any) -> Any:
                """Deny access to the restricted folder; list others as usual."""
                if os.path.normcase(str(p)) == os.path.normcase(restricted_dir):
                    raise PermissionError(13, "Access is denied", restricted_dir)
                return orig_scandir(p)

            with patch(
                "gramps.plugins.tool.gwizardmediafix.os.scandir",
                side_effect=mock_scandir,
            ):
                has_issue, inaccess = check_path_permission(test_file)
                self.assertTrue(has_issue)
                self.assertEqual(
                    os.path.normcase(inaccess or ""),
                    os.path.normcase(restricted_dir),
                )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_report_permission_denied_file(self) -> None:
        """generate_media_fix_report lists permission-denied files with the highest inaccessible directory."""
        temp_dir = tempfile.mkdtemp()
        try:
            restricted_dir = os.path.join(temp_dir, "RestrictedVault")
            os.makedirs(restricted_dir)
            test_file = os.path.join(restricted_dir, "secret_photo.jpg")

            with DbTxn("Create media in restricted folder", self.db) as trans:
                m = Media()
                m.set_description("Vault Photo")
                m.set_path(test_file)
                self.db.add_media(m, trans)

            orig_scandir = os.scandir

            def mock_scandir(p: Any) -> Any:
                """Deny access to the restricted folder; list others as usual."""
                if os.path.normcase(str(p)) == os.path.normcase(restricted_dir):
                    raise PermissionError(13, "Access is denied", restricted_dir)
                return orig_scandir(p)

            with patch(
                "gramps.plugins.tool.gwizardmediafix.os.scandir",
                side_effect=mock_scandir,
            ):
                report = generate_media_fix_report(self.db)
                self.assertIn("Permission denied files:   1", report)
                self.assertIn("PERMISSION DENIED FILES (1 files inaccessible", report)
                self.assertIn("Inaccessible at:", report)
                self.assertIn("RestrictedVault", report)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_find_missing_media_hint_permission_denied(self) -> None:
        """FindMissingMediaDialog displays permission denial in Hint column."""
        temp_dir = tempfile.mkdtemp()
        try:
            no_access_dir = os.path.join(temp_dir, "NoAccessFolder")
            os.makedirs(no_access_dir)
            test_file = os.path.join(no_access_dir, "pic.jpg")

            with DbTxn("Create media in no-access folder", self.db) as trans:
                m = Media()
                m.set_description("No Access Pic")
                m.set_path(test_file)
                self.db.add_media(m, trans)

            orig_scandir = os.scandir

            def mock_scandir(p: Any) -> Any:
                """Deny access to the folder without access; list others as usual."""
                if os.path.normcase(str(p)) == os.path.normcase(no_access_dir):
                    raise PermissionError(13, "Access is denied", no_access_dir)
                return orig_scandir(p)

            with patch(
                "gramps.plugins.tool.gwizardmediafix.os.scandir",
                side_effect=mock_scandir,
            ):
                dlg = FindMissingMediaDialog(dbstate=self.dbstate)
                self.assertEqual(len(dlg.rows), 1)
                self.assertTrue(dlg.rows[0]["perm_denied"])
                self.assertIn("Permission denied", dlg.rows[0]["hint_text"])
                self.assertIn("NoAccessFolder", dlg.rows[0]["hint_text"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_consolidate_location_groups_duplicate_references(self) -> None:
        """Shared files no longer block Consolidate: they become one grouped row."""
        with DbTxn("Create duplicate media references", self.db) as trans:
            m1 = Media()
            m1.set_description("Census 1")
            m1.set_path(r"C:\photos\shared_census.jpg")
            h1 = self.db.add_media(m1, trans)

            m2 = Media()
            m2.set_description("Census 2")
            m2.set_path(r"C:\photos\shared_census.jpg")
            h2 = self.db.add_media(m2, trans)

        # 1. Main window button opens the dialog (no "resolve first" refusal)
        tool_instance = GWizardMediaFix.__new__(GWizardMediaFix)
        tool_instance.dbstate = self.dbstate
        tool_instance.window = MagicMock()

        with (
            patch("gramps.plugins.tool.gwizardmediafix.OkDialog") as mock_dialog,
            patch(
                "gramps.plugins.tool.gwizardmediafix.ConsolidateMediaLocationDialog"
            ) as mock_dlg_class,
        ):
            tool_instance.cb_button(MagicMock(), "consolidate_location")
            mock_dialog.assert_not_called()
            mock_dlg_class.assert_called_once()

        # 2. The dialog shows ONE row for the shared file, covering both records
        dlg = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
        self.assertEqual(len(dlg.rows), 1)
        self.assertEqual(set(dlg.rows[0]["handles"]), {h1, h2})
        self.assertEqual(dlg.shared_count, 1)
        self.assertTrue(dlg.apply_button.get_sensitive())
        self.assertTrue(dlg.accept_button.get_sensitive())

        # 3. Sanity check in cb_apply: duplicate source files in row_targets blocks move
        dlg.dup_files = []  # Bypass initial check to test batch conflict detection
        mock_entry1 = MagicMock()
        mock_entry1.get_text.return_value = "C:/dest/new1.jpg"
        mock_entry2 = MagicMock()
        mock_entry2.get_text.return_value = "C:/dest/new2.jpg"
        dlg.row_targets = [
            {
                "entry": {
                    "handle": "h1",
                    "raw_path": r"C:\photos\shared_census.jpg",
                    "gramps_id": "O1",
                },
                "path_entry": mock_entry1,
            },
            {
                "entry": {
                    "handle": "h2",
                    "raw_path": r"C:\photos\shared_census.jpg",
                    "gramps_id": "O2",
                },
                "path_entry": mock_entry2,
            },
        ]

        with (
            patch(
                "gramps.plugins.tool.gwizardmediafix.find_duplicate_media_groups",
                return_value=[],
            ),
            patch("gramps.plugins.tool.gwizardmediafix.OkDialog") as mock_dialog,
        ):
            dlg.cb_apply(MagicMock())
            mock_dialog.assert_called_once()
            self.assertIn(
                "Duplicate Source Files Detected",
                mock_dialog.call_args[0][0],
            )

    def test_auto_all_accept_all_hints(self) -> None:
        """Accept all hints executes automated fixes and reports items requiring human intervention."""
        temp_dir = tempfile.mkdtemp()
        try:
            base_dir = os.path.join(temp_dir, "MediaBase")
            os.makedirs(base_dir, exist_ok=True)
            self.db.set_mediapath(base_dir)

            # 1. Missing file that exists in base_dir
            found_file = os.path.join(base_dir, "found.jpg")
            with open(found_file, "w") as f:
                f.write("content")

            # 2. Source file for consolidation on disk
            consol_src = os.path.join(temp_dir, "scattered.png")
            with open(consol_src, "w") as f:
                f.write("content")

            with DbTxn("Create media records for auto_all", self.db) as trans:
                # Missing media that can be resolved
                m_found = Media()
                m_found.set_description("Found Media")
                m_found.set_path("lost/found.jpg")
                h_found = self.db.add_media(m_found, trans)

                p_found = Person()
                mref_f = MediaRef()
                mref_f.set_reference_handle(h_found)
                p_found.add_media_reference(mref_f)
                self.db.add_person(p_found, trans)

                # Trully missing media that requires human intervention
                m_unresolved = Media()
                m_unresolved.set_description("Unresolved Media")
                m_unresolved.set_path("truly/missing_forever.jpg")
                h_unres = self.db.add_media(m_unresolved, trans)

                p_unres = Person()
                mref_u = MediaRef()
                mref_u.set_reference_handle(h_unres)
                p_unres.add_media_reference(mref_u)
                self.db.add_person(p_unres, trans)

                # Unreferenced image tag (file exists on disk, but 0 data references)
                orphan_file = os.path.join(temp_dir, "orphan.jpg")
                with open(orphan_file, "w") as f:
                    f.write("content")
                m_orphan = Media()
                m_orphan.set_description("Orphan Media")
                m_orphan.set_path(orphan_file)
                h_orphan = self.db.add_media(m_orphan, trans)

                # Duplicate references to consol_src
                m_dup1 = Media()
                m_dup1.set_description("Shared Photo 1")
                m_dup1.set_path(consol_src)
                h_dup1 = self.db.add_media(m_dup1, trans)

                m_dup2 = Media()
                m_dup2.set_description("Shared Photo 2")
                m_dup2.set_path(consol_src)
                h_dup2 = self.db.add_media(m_dup2, trans)

                # Link person to dup1 so dup1 is chosen as keeper
                p = Person()
                mref = MediaRef()
                mref.set_reference_handle(h_dup1)
                p.add_media_reference(mref)
                self.db.add_person(p, trans)

            tool_instance = GWizardMediaFix.__new__(GWizardMediaFix)
            tool_instance.dbstate = self.dbstate
            tool_instance.window = MagicMock()

            # Test cancellation: confirm_plan returns False
            with patch(
                "gramps.plugins.tool.gwizardmediafix.confirm_plan",
                return_value=False,
            ):
                tool_instance.cb_auto_all()
                # Should do nothing
                self.assertIsNotNone(self.db.get_media_from_handle(h_orphan))

            # Test acceptance: confirm_plan returns True
            with (
                patch(
                    "gramps.plugins.tool.gwizardmediafix.confirm_plan",
                    return_value=True,
                ),
                patch(
                    "gramps.plugins.tool.gwizardmediafix.AcceptAllHintsReportDialog"
                ) as mock_report_cls,
            ):
                tool_instance.cb_auto_all()
                mock_report_cls.assert_called_once()
                kwargs = mock_report_cls.call_args[1]
                report_title = kwargs.get("title", "")
                report_body = kwargs.get("report_text", "")

                self.assertIn("Accept All Hints Complete", report_title)
                self.assertIn("AUTOMATED CHANGES PERFORMED:", report_body)
                self.assertIn("Find missing media: 1 missing path found", report_body)
                self.assertIn(
                    "Fix media references: duplicate records merged: 1; "
                    "unreferenced image tags deleted: 1; names corrected: 0; "
                    "leftover import notes deleted: 0.",
                    report_body,
                )
                self.assertIn("CHANGES REQUIRING HUMAN INTERVENTION:", report_body)
                self.assertIn("Missing files on disk (1)", report_body)
                self.assertIn("missing_forever.jpg", report_body)

                # Orphan was deleted
                with self.assertRaises(HandleError):
                    self.db.get_media_from_handle(h_orphan)

                # Duplicate was merged into keeper
                with self.assertRaises(HandleError):
                    self.db.get_media_from_handle(h_dup2)
                self.assertIsNotNone(self.db.get_media_from_handle(h_dup1))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_accept_all_hints_report_dialog_selectable_label(self) -> None:
        """AcceptAllHintsReportDialog uses SelectableLabel so text can be highlighted and copied."""
        from gramps.plugins.tool.gwizard_mediafix_common import SelectableLabel

        sample_report = (
            "AUTOMATED CHANGES PERFORMED:\n  • Find missing media: 1 path updated."
        )
        dlg = AcceptAllHintsReportDialog(report_text=sample_report)
        self.assertTrue(hasattr(dlg, "report_label"))
        self.assertIsInstance(dlg.report_label, SelectableLabel)
        self.assertTrue(dlg.report_label.selectable)
        self.assertEqual(dlg.report_label.text, sample_report)

    def test_find_missing_media_tagging(self) -> None:
        """FindMissingMediaDialog tags repaired media with GWizard: MediaFixed."""
        temp_dir = tempfile.mkdtemp()
        try:
            base_dir = os.path.join(temp_dir, "MediaBase")
            os.makedirs(base_dir, exist_ok=True)
            self.db.set_mediapath(base_dir)

            found_file = os.path.join(base_dir, "photo.jpg")
            with open(found_file, "w") as f:
                f.write("image data")

            with DbTxn("Create missing media", self.db) as trans:
                m_first = Media()
                m_first.set_description("First Missing")
                m_first.set_path("missing/photo.jpg")
                h_first = self.db.add_media(m_first, trans)

                m_second = Media()
                m_second.set_description("Second Missing")
                m_second.set_path("missing/photo.jpg")
                h_second = self.db.add_media(m_second, trans)

            dlg = FindMissingMediaDialog(dbstate=self.dbstate)
            self.assertEqual(len(dlg.rows), 2)
            for row in dlg.rows:
                self.assertNotIn("locked", row)
                self.assertEqual(row["suggested_path"], "photo.jpg")

            with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
                dlg.cb_accept_hints(MagicMock())
                for target_row in dlg.row_targets:
                    self.assertEqual(target_row["path_entry"].get_text(), "photo.jpg")
                dlg.cb_apply(MagicMock())

            for handle in (h_first, h_second):
                updated = self.db.get_media_from_handle(handle)
                self.assertEqual(updated.get_path(), "photo.jpg")
                self.assertTrue(has_media_fixed_tag(self.db, updated))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_consolidate_media_location_tagging(self) -> None:
        """ConsolidateMediaLocationDialog consolidates and tags every listed record."""
        temp_dir = tempfile.mkdtemp()
        try:
            base_dir = os.path.join(temp_dir, "MediaBase")
            os.makedirs(base_dir, exist_ok=True)
            self.db.set_mediapath(base_dir)

            src1 = os.path.join(temp_dir, "source1.jpg")
            with open(src1, "w") as f:
                f.write("data1")
            src2 = os.path.join(temp_dir, "source2.jpg")
            with open(src2, "w") as f:
                f.write("data2")

            with DbTxn("Create media for consolidation", self.db) as trans:
                m1 = Media()
                m1.set_description("First Consol")
                m1.set_path(src1)
                h1 = self.db.add_media(m1, trans)

                m2 = Media()
                m2.set_description("Second Consol")
                m2.set_path(src2)
                h2 = self.db.add_media(m2, trans)

            dlg = ConsolidateMediaLocationDialog(dbstate=self.dbstate)
            self.assertEqual(len(dlg.rows), 2)
            for row in dlg.rows:
                self.assertNotIn("locked", row)
                self.assertNotEqual(row["suggested_path"], "")

            with patch("gramps.plugins.tool.gwizardmediafix.OkDialog"):
                dlg.cb_accept_hints(MagicMock())
                for target_row in dlg.row_targets:
                    self.assertNotEqual(target_row["path_entry"].get_text(), "")
                dlg.cb_apply(MagicMock())

            for handle, src in ((h1, src1), (h2, src2)):
                updated = self.db.get_media_from_handle(handle)
                self.assertFalse(os.path.isabs(updated.get_path()))
                self.assertTrue(
                    os.path.exists(os.path.join(base_dir, updated.get_path()))
                )
                self.assertFalse(os.path.exists(src))
                self.assertTrue(has_media_fixed_tag(self.db, updated))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_auto_find_missing_tags_fixed(self) -> None:
        """_auto_find_missing repoints found media and tags it with GWizard: MediaFixed."""
        temp_dir = tempfile.mkdtemp()
        try:
            base_dir = os.path.join(temp_dir, "MediaBase")
            os.makedirs(base_dir, exist_ok=True)
            self.db.set_mediapath(base_dir)

            found_file = os.path.join(base_dir, "auto_found.jpg")
            with open(found_file, "w") as f:
                f.write("auto found")

            with DbTxn("Create missing media", self.db) as trans:
                m_missing = Media()
                m_missing.set_description("Auto Missing")
                m_missing.set_path("old/auto_found.jpg")
                h_missing = self.db.add_media(m_missing, trans)

            tool_instance = GWizardMediaFix.__new__(GWizardMediaFix)
            tool_instance.dbstate = self.dbstate

            resolved, unresolved, denied = tool_instance._auto_find_missing(self.db)
            self.assertEqual((resolved, unresolved, denied), (1, [], []))

            res = self.db.get_media_from_handle(h_missing)
            self.assertEqual(res.get_path(), "auto_found.jpg")
            self.assertTrue(has_media_fixed_tag(self.db, res))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_auto_consolidate_location_tags_fixed(self) -> None:
        """_auto_consolidate_location moves media into the base path and tags it."""
        temp_dir = tempfile.mkdtemp()
        try:
            base_dir = os.path.join(temp_dir, "MediaBase")
            os.makedirs(base_dir, exist_ok=True)
            self.db.set_mediapath(base_dir)

            src_file = os.path.join(temp_dir, "raw_photo.png")
            with open(src_file, "w") as f:
                f.write("png data")

            with DbTxn("Create media", self.db) as trans:
                m_raw = Media()
                m_raw.set_description("Raw Photo")
                m_raw.set_path(src_file)
                h_raw = self.db.add_media(m_raw, trans)

            tool_instance = GWizardMediaFix.__new__(GWizardMediaFix)
            tool_instance.dbstate = self.dbstate

            count, uncons = tool_instance._auto_consolidate_location(self.db)
            self.assertEqual((count, uncons), (1, []))

            res = self.db.get_media_from_handle(h_raw)
            self.assertFalse(os.path.isabs(res.get_path()))
            self.assertTrue(os.path.exists(os.path.join(base_dir, res.get_path())))
            self.assertTrue(has_media_fixed_tag(self.db, res))

            # A second run has nothing left to do
            self.assertEqual(tool_instance._auto_consolidate_location(self.db), (0, []))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_auto_fix_references_tags_merged(self) -> None:
        """_auto_fix_references merges duplicates and tags the keeper."""
        temp_dir = tempfile.mkdtemp()
        try:
            shared = os.path.join(temp_dir, "shared.jpg")
            with open(shared, "w") as f:
                f.write("shared")

            with DbTxn("Create duplicates", self.db) as trans:
                m1 = Media()
                m1.set_description("Keeper")
                m1.set_path(shared)
                h1 = self.db.add_media(m1, trans)

                m2 = Media()
                m2.set_description("Other")
                m2.set_path(shared)
                h2 = self.db.add_media(m2, trans)

                p = Person()
                mref = MediaRef()
                mref.set_reference_handle(h1)
                p.add_media_reference(mref)
                self.db.add_person(p, trans)

            tool_instance = GWizardMediaFix.__new__(GWizardMediaFix)
            tool_instance.dbstate = self.dbstate

            merged, deleted, errs = tool_instance._auto_fix_references(self.db)
            self.assertEqual((merged, deleted, errs), (1, 0, []))
            with self.assertRaises(HandleError):
                self.db.get_media_from_handle(h2)
            keeper_res = self.db.get_media_from_handle(h1)
            self.assertTrue(has_media_fixed_tag(self.db, keeper_res))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_build_accept_all_plan_includes_all_media(self) -> None:
        """build_accept_all_plan plans a find and a move for every eligible record."""
        temp_dir = tempfile.mkdtemp()
        try:
            base_dir = os.path.join(temp_dir, "MediaBase")
            os.makedirs(base_dir, exist_ok=True)

            f1 = os.path.join(base_dir, "found.jpg")
            with open(f1, "w") as f:
                f.write("content")

            f2 = os.path.join(temp_dir, "moveme.jpg")
            with open(f2, "w") as f:
                f.write("content")

            with DbTxn("Create records", self.db) as trans:
                m_missing = Media()
                m_missing.set_path("lost/found.jpg")
                h_missing = self.db.add_media(m_missing, trans)

                m_move = Media()
                m_move.set_path(f2)
                h_move = self.db.add_media(m_move, trans)

                # Referenced, so step 2 does not plan to delete them
                person = Person()
                for handle in (h_missing, h_move):
                    mref = MediaRef()
                    mref.set_reference_handle(handle)
                    person.add_media_reference(mref)
                self.db.add_person(person, trans)

            plan = build_accept_all_plan(self.db, base_dir, base_set=True)
            self.assertNotIn("held", plan)
            self.assertEqual(plan["delete"], [])
            find_gids = [x[0] for x in plan["find"]]
            move_gids = [x[0] for x in plan["moves"]]
            self.assertIn(m_missing.get_gramps_id(), find_gids)
            self.assertIn(m_move.get_gramps_id(), move_gids)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_report_fixed_metrics(self) -> None:
        """generate_media_fix_report counts fixed media and has no lock section."""
        with DbTxn("Create media", self.db) as trans:
            m_plain = Media()
            m_plain.set_description("Plain Photo")
            m_plain.set_path("plain.jpg")
            self.db.add_media(m_plain, trans)

            m_fix = Media()
            m_fix.set_description("Clean Photo")
            m_fix.set_path("clean.jpg")
            self.db.add_media(m_fix, trans)

        add_media_fixed_tag(self.db, m_fix, commit=True)

        report = generate_media_fix_report(self.db)
        self.assertIn("Fixed media records:       1", report)
        self.assertNotIn("Locked", report)
        self.assertNotIn("LOCKED", report)


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.
fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
