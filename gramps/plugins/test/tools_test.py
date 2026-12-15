#! /usr/bin/env python3
"""
Gramps - a GTK+/GNOME based genealogy program

Copyright (c) 2016 Gramps Development Team

This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 2 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; if not, write to the Free Software
Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301  USA
"""

import os
import pickle
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import codecs
import unittest
import random
from unittest.mock import Mock, patch

from gramps.test.test_util import Gramps
from gramps.gen.const import GRAMPS_LOCALE as glocale, TEST_DIR, TEST_RANDOM
from gramps.gen.constfunc import win
from gramps.gen.user import User
from gramps.gen.utils.id import set_det_id
from gramps.gen import const
from gramps.gen.utils.config import config

TREE_NAME = "Test_tooltest"


def call(*args):
    """Call Gramps to perform the action with out and err captured"""
    # if __debug__:
    # print ("call: %s", args)
    gramps = Gramps(user=User())
    out, err = gramps.run(*args)
    # print("out:", out, "err:", err)
    return out, err


def check_res(out, err, expected, do_out=True):
    """
    compare the output with the expected
    """
    # return all([(line in out) for line in expect])
    retval = True
    for line in expected:
        if line in (out if do_out else err):
            continue
        else:
            print("*** Expected: '%s', not found" % line)
            retval = False
    if not retval:
        if do_out:
            print(
                "*** The following was the actual stdout:\n%s"
                "*** The following was the stderr:\n%s"
                "*** End of stderr" % (out, err)
            )
        else:
            print(
                "*** The following was the actual stderr:\n%s"
                "*** The following was the stdout:\n%s"
                "*** End of stdout" % (err, out)
            )
    return retval


# -------------------------------------------------------------------------
# VerificationMarkTest
# -------------------------------------------------------------------------
class VerificationMarkTest(unittest.TestCase):
    """Exercise the original mark file contract without opening a GUI or tree."""

    def test_verification_lookups_are_tree_specific(self) -> None:
        """Concurrent verification windows must not exchange same-handle people."""
        from gramps.gen.lib import Person
        from gramps.gen.types import PersonHandle
        from gramps.plugins.tool.verify import clear_cache, find_person

        clear_cache()
        self.addCleanup(clear_cache)
        first, second = Mock(), Mock()
        handle = PersonHandle("fictional")
        for database, name in ((first, "Rowan"), (second, "Morgan")):
            person = Person()
            person.set_handle(handle)
            person.get_primary_name().set_first_name(name)
            database.get_person_from_handle.return_value = person
        self.assertIn("Rowan", find_person(first, handle).name)
        self.assertIn("Morgan", find_person(second, handle).name)
        self.assertIn("Rowan", find_person(first, handle).name)
        first.get_person_from_handle.assert_called_once()

    def test_stale_windows_and_repeated_saves(self) -> None:
        """Only the editor that loaded the current bytes may replace them."""
        from gramps.plugins.tool.verify import VerifyResults

        with TemporaryDirectory() as folder:
            filename = Path(folder) / "fictional.vfm"
            first = VerifyResults.__new__(VerifyResults)
            second = VerifyResults.__new__(VerifyResults)
            for window in (first, second):
                window.ignores_filename = str(filename)
                window.load_ignored("fictional")
            original = {"person": {(1, (False, 2))}}
            updated = {"person": {(2, ())}}
            self.assertTrue(first.save_ignored(original))
            self.assertFalse(second.save_ignored({}))
            second.load_ignored("fictional")
            self.assertEqual(second.ignores, original)
            self.assertTrue(first.save_ignored(updated))
            self.assertFalse(second.save_ignored(original))
            second.load_ignored("fictional")
            self.assertEqual(second.ignores, updated)
            self.assertEqual(list(Path(folder).iterdir()), [filename])

    def test_unreadable_mark_files_are_protected(self) -> None:
        """Refuse partial data, unknown classes and invalid mark collections."""
        from gramps.plugins.tool.verify import VerifyResults

        with TemporaryDirectory() as folder:
            filename = Path(folder) / "fictional.vfm"
            window = VerifyResults.__new__(VerifyResults)
            window.ignores_filename = str(filename)
            for payload in (
                b"invalid",
                pickle.dumps(filename),
                pickle.dumps({"person": 1}),
            ):
                filename.write_bytes(payload)
                window.load_ignored("fictional")
                self.assertEqual(window.ignores, {})
                self.assertFalse(window.save_ignored({}))
                self.assertEqual(filename.read_bytes(), payload)


class SourceMediaRepairTest(unittest.TestCase):
    def test_unavailable_media_is_not_offered_for_removal(self) -> None:
        """Distinguish permission failures from a missing file in the report."""
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        database = transaction.db
        database.get_media_handles.return_value = ["media"]
        repair = CheckIntegrity(Mock(), Mock(), transaction, Mock())
        with (
            patch(
                "gramps.plugins.tool.check.media_path_full",
                return_value="fictional.png",
            ),
            patch("gramps.plugins.tool.check.MissingMediaDialog") as dialog,
            patch("gramps.plugins.tool.check.os.stat", side_effect=PermissionError),
            self.assertLogs(level="WARNING"),
        ):
            repair.cleanup_missing_photos()
        dialog.assert_not_called()
        database.remove_media.assert_not_called()
        self.assertEqual(repair.build_report(announce_success=False), 1)
        self.assertIn("could not be checked", repair.text.getvalue())
        self.assertFalse(repair.bad_photo)

    def test_missing_media_is_rechecked_before_removal(self) -> None:
        """A reappearing file cannot be removed by a stale repair dialog."""
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        database = transaction.db
        database.get_media_handles.return_value = ["media"]
        repair = CheckIntegrity(Mock(), Mock(), transaction, Mock())
        with (
            TemporaryDirectory() as directory,
            patch("gramps.plugins.tool.check.MissingMediaDialog") as dialog,
            self.assertLogs(level="WARNING"),
        ):
            path = Path(directory) / "Fictional & restored.png"
            database.get_media_from_handle.return_value.get_path.return_value = str(
                path
            )
            repair.cleanup_missing_photos()
            self.assertIn("Fictional &amp; restored.png", dialog.call_args.args[1])
            path.touch()
            dialog.call_args.args[2]()
        database.remove_media.assert_not_called()
        database.get_person_handles.assert_not_called()
        self.assertFalse(repair.removed_photo)

    def test_missing_media_requires_readable_owners(self) -> None:
        """An inaccessible citation must stop removal in the repair transaction."""
        from gramps.gen.errors import HandleError
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        database = transaction.db
        database.get_media_handles.return_value = ["media"]
        database.get_person_handles.return_value = []
        database.get_family_handles.return_value = []
        database.get_event_handles.return_value = []
        database.get_source_handles.return_value = []
        database.get_citation_handles.return_value = ["unavailable"]
        database.get_citation_from_handle.return_value = None
        repair = CheckIntegrity(Mock(), Mock(), transaction, Mock())
        with (
            TemporaryDirectory() as directory,
            patch("gramps.plugins.tool.check.MissingMediaDialog") as dialog,
            self.assertLogs(level="WARNING"),
        ):
            path = Path(directory) / "Fictional.png"
            database.get_media_from_handle.return_value.get_path.return_value = str(
                path
            )
            repair.cleanup_missing_photos()
            with self.assertRaises(HandleError):
                dialog.call_args.args[2]()
        database.remove_media.assert_not_called()
        database.commit_citation.assert_not_called()
        self.assertFalse(repair.removed_photo)

    def test_duplicate_relationship_count(self) -> None:
        """Count actual duplicate links without reordering distinct families."""
        from gramps.gen.lib import Person
        from gramps.gen.types import FamilyHandle
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        database = transaction.db
        database.get_person_handles.return_value = ["person"]
        person = Person()
        database.get_person_from_handle.return_value = person
        person.set_family_handle_list(
            [FamilyHandle(name) for name in ("second", "first", "first", "third")]
        )
        repair = CheckIntegrity(Mock(), None, transaction, Mock())
        repair.cleanup_duplicate_spouses()
        repair.cleanup_duplicate_spouses()
        self.assertEqual(person.get_family_handle_list(), ["second", "first", "third"])
        self.assertEqual(repair.duplicate_links, [("person", "first")])
        database.commit_person.assert_called_once_with(person, transaction)
        person.get_primary_name().set_first_name("Fictional Rowan")
        database.get_family_from_handle.return_value = None
        self.assertEqual(repair.build_report(announce_success=False), 1)
        database.get_family_from_handle.assert_called_once_with("first")
        self.assertIn("Fictional Rowan", repair.text.getvalue())
        self.assertNotIn("was restored", repair.text.getvalue())

    def test_filtered_person_prevents_partial_repair(self) -> None:
        """Stop before rewriting a relationship list that cannot be read."""
        from gramps.gen.errors import HandleError
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        transaction.db.get_person_handles.return_value = ["hidden"]
        transaction.db.get_person_from_handle.return_value = None
        repair = CheckIntegrity(Mock(), None, transaction, Mock())
        with self.assertRaises(HandleError):
            repair.cleanup_duplicate_spouses()
        transaction.db.commit_person.assert_not_called()
        self.assertEqual(repair.duplicate_links, [])

    def test_media_check_rejects_incomplete_source_before_conversion(self) -> None:
        """A hidden source or malformed link must not yield a partial conversion."""
        from gramps.gen.errors import HandleError
        from gramps.gen.lib import Citation, Date, MediaRef, Source
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        database = transaction.db
        database.get_source_handles.return_value = ["fictional"]
        repair = CheckIntegrity(Mock(), None, transaction, Mock())
        database.get_source_from_handle.return_value = None
        with self.assertRaises(HandleError):
            repair.check_media_sourceref()
        source = Source()
        database.get_source_from_handle.return_value = source
        notes: list[str] = []
        legacy = (
            Date(1900).serialize(),
            True,
            notes,
            Citation.CONF_HIGH,
            "source",
            "12",
        )
        for link in (legacy, ("incomplete",)):
            media = MediaRef()
            media.unserialize((False, [link], [], [], None, None))
            source.add_media_reference(media)
        before = source.serialize()
        with self.assertRaises(HandleError):
            repair.check_media_sourceref()
        database.add_citation.assert_not_called()
        database.commit_source.assert_not_called()
        self.assertEqual(source.serialize(), before)
        self.assertFalse(repair.replaced_sourceref)

    def test_mixed_legacy_and_converted_references(self) -> None:
        """Repair legacy media references once and preserve short citation handles."""
        from gramps.gen.lib import Citation, Date, MediaRef, Source
        from gramps.plugins.tool.check import CheckIntegrity

        transaction = Mock()
        database = transaction.db
        database.get_source_handles.return_value = ["source"]
        source = Source()
        database.get_source_from_handle.return_value = source
        media = MediaRef()
        source.add_media_reference(media)
        original = Date(1902, 5, 7)
        legacy = (original.serialize(), True, ["note"], Citation.CONF_HIGH, "src", "17")
        media.unserialize((False, ["ABC123", legacy], [], [], None, None))
        repair = CheckIntegrity(Mock(), None, transaction, Mock())
        with self.assertLogs(level="WARNING"):
            repair.check_media_sourceref()
        repair.check_media_sourceref()
        self.assertEqual(repair.build_report(announce_success=False), 1)
        database.add_citation.assert_called_once()
        citation, owner = database.add_citation.call_args.args
        self.assertIs(owner, transaction)
        self.assertEqual(media.get_citation_list(), ["ABC123", citation.handle])
        self.assertEqual(citation.get_date_object().serialize(), original.serialize())
        self.assertTrue(citation.get_privacy())
        self.assertEqual(citation.get_note_list(), ["note"])
        self.assertEqual(citation.get_confidence_level(), Citation.CONF_HIGH)
        self.assertEqual(citation.get_reference_handle(), "src")
        self.assertEqual(citation.get_page(), "17")
        database.commit_source.assert_called_once_with(source, transaction)


class ToolControl(unittest.TestCase):
    """
    These tests run some of the tools used to maintain Gramps db
    """

    def setUp(self):
        self.db_backend = config.get("database.backend")
        call("--config=database.backend:sqlite", "-y", "-q", "--remove", TREE_NAME)

    def tearDown(self):
        config.set("database.backend", self.db_backend)
        call("-y", "-q", "--remove", TREE_NAME)

    @unittest.skipUnless(
        (glocale.lang == "en_US") or (win() and (glocale.lang == "en")),
        "skipping tcg_and_check_and_repair test. en_US locale is required.",
    )
    def test_tcg_and_check_and_repair(self):
        """
        Run a 'Test Case Generator' and 'Check & Repair Database' test.
        Note that the 'Test Case Generator" uses a lot of random numbers to
        generate its test cases.  This makes it less than ideal for a
        predictable unit test.  Still it contains good code for testing the
        'Check and Repair' tool.  So I force the random functions to be
        predictable by seeding it with a fixed number.  I also used the
        'Deterministic ID' function to make the usual db handle generation
        stop using random numbers and potentially reduce Gramps version to
        version issues.
        """
        # the TCG creates bad strings with illegal characters, so we need to
        # ignore them when we print the results
        try:
            sys.stderr = codecs.getwriter(sys.getdefaultencoding())(
                sys.stderr.buffer, "replace"
            )
            sys.stdout = codecs.getwriter(sys.getdefaultencoding())(
                sys.stdout.buffer, "replace"
            )
        except:
            pass
        tst_file = os.path.join(TEST_DIR, "data.gramps")
        set_det_id(True)
        TEST_RANDOM.seed(1234, version=1)
        # print(TEST_RANDOM.random())
        #         out, err = call("-s")
        #         expect = ["bsddb"]
        #         check_res(out, err, expect, do_out=True)
        out, err = call("-C", TREE_NAME, "-q", "--import", tst_file)
        expect = ["Opened successfully!", "data.gramps, format gramps.", "Cleaning up."]
        self.assertTrue(check_res(out, err, expect, do_out=False))
        self.assertEqual(out, "")
        out, err = call(
            "-O",
            TREE_NAME,
            "-y",
            "-q",
            "-a",
            "tool",
            "-p",
            "name=testcasegenerator,bugs=1,persons=1,"
            "add_linebreak=1,add_serial=1,"
            "long_names=1,lowlevel=0,person_count=50,"
            "specialchars=1",
        )
        expect = [
            "Opened successfully!",
            "Performing action: tool.",
            "Using options string: name=testcasegenerator,bugs=1",
            "Cleaning up.",
        ]
        self.assertTrue(check_res(out, err, expect, do_out=False))
        expect = ["person count 41"]
        self.assertTrue(check_res(out, err, expect, do_out=True))
        out, err = call("-O", TREE_NAME, "-y", "-a", "tool", "-p", "name=check")
        expect = [
            "1 place alternate name fixed",
            "9 media objects were referenced, but not found",
            "References to 9 missing media objects were kept",
            "3 events were referenced, but not found",
            "1 invalid birth event name was fixed",
            "1 invalid death event name was fixed",
            "2 places were referenced, but not found",
            "7 citations were referenced, but not found",
            "10 sources were referenced, but not found",
            "9 Duplicated Record IDs fixed",
            "9 empty objects removed:",
            "1 person objects",
            "1 family objects",
            "1 event objects",
            "1 source objects",
            "1 media objects",
            "1 place objects",
            "1 repository objects",
            "1 note objects",
        ]
        self.assertTrue(check_res(out, err, expect, do_out=True))
        expect = [
            "Opened successfully!",
            "Performing action: tool.",
            "Using options string: name=check",
            "Cleaning up.",
        ]
        self.assertTrue(check_res(out, err, expect, do_out=False))


if __name__ == "__main__":
    unittest.main()
