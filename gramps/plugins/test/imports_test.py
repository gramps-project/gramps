#! /usr/bin/env python3
"""Test program for import modules"""

#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (c) 2016 Gramps Development Team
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
# **********************************************
# This module is used to compare dbs from imported (i.e. GEDCOM) or old versions
# of the Gramps db directories with correct gramps XML files.
# This will highlight changes to the db caused by changes in the code.
# **********************************************

from importlib.util import find_spec
import unittest
import os
import pickle
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import re
from time import localtime, strftime, strptime, struct_time
from unittest import SkipTest
from unittest.mock import patch
import zipfile

# import logging

from gramps.gen.utils.config import config

config.set("preferences.date-format", 0)
from gramps.gen.const import GRAMPS_LOCALE as glocale, TEST_DIR, TEST_RANDOM
from gramps.gen.constfunc import win
from gramps.gen.db.utils import import_as_dict
from gramps.gen.db import DbTxn
from gramps.gen.db.generic import DbGeneric
from gramps.gen.lib import Date, DNAMatch, DNATest, Event
from gramps.gen.merge.diff import diff_db_to_file, diff_dbs, diff_items
from gramps.gen.types import DNAMatchHandle, DNATestHandle, EventHandle
from gramps.gen.lib.json_utils import object_to_dict
from gramps.gen.simple import SimpleAccess
from gramps.gen.utils.id import set_det_id
from gramps.gen.user import User
from gramps.gen.const import USER_DATA, TEST_DIR
from gramps.test.test_util import capture
from gramps.plugins.export.exportxml import XmlWriter
from gramps.gen.db.dbconst import DBBACKEND
from gramps.gen.db.upgrade import make_zip_backup
from gramps.gen.db.utils import make_database, get_dbid_from_path
from gramps.gen.lib.serialize import read_legacy_value
from gramps.plugins.db.bsddb.bsddb import DbBsddb, _source_state
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.gen.errors import DbError
from gramps.gen.db.exceptions import (
    DbException,
    DbUpgradeRequiredError,
    DbVersionError,
    DbPythonError,
    DbSupportedError,
    DbConnectionError,
)

# logger = logging.getLogger(__name__)

# the following defines where to find test error diffs and import result XML files
TEMP_DIR = os.path.join(USER_DATA, "temp")
if not os.path.isdir(TEMP_DIR):
    os.makedirs(TEMP_DIR)

# ------------------------------------------------------------------
#  Local Functions
# ------------------------------------------------------------------


def mock_time(*args):
    """
    Mock up a dummy to replace the varying 'time string results'
    """
    return 946101600.0


def mock_localtime(*args):
    """
    Mock up a dummy to replace the varying 'time string results'
    """
    return strptime("25 Dec 1999", "%d %b %Y")


def fixture_timestamp(pattern: str, stamp: struct_time) -> str:
    """Use the sample's US date format independently of the host locale."""
    if pattern == "%x %X":
        meridiem = " AM" if stamp.tm_hour < 12 else " PM"
        return strftime("%m/%d/%Y %I:%M:%S", stamp) + meridiem
    return strftime(pattern, stamp)


class TestImports(unittest.TestCase):
    """The test class cases will be dynamically created at import time from
    files to be tested.  The following defs are used by the test cases
    """

    def prepare_result(self, diffs, added, missing):
        """Looks through the diffs, added, and missing items and begins
        reporting process.  Returns True if there were significant errors.
        """
        # pylint: disable=E1101
        # pylint does not like dynamically created methods
        deltas = False
        if diffs:
            for diff in diffs:
                obj_type, item1, item2 = diff
                msg = self._report_diff(
                    obj_type, object_to_dict(item1), object_to_dict(item2)
                )
                if msg != "":
                    if hasattr(item1, "gramps_id"):
                        self.msg += "%s: %s  handle=%s\n" % (
                            obj_type,
                            item1.gramps_id,
                            getattr(item1, "handle"),
                        )
                    else:
                        self.msg += "%s: %s\n" % (obj_type, item1.get_name())
                    self.msg += msg
                    deltas = True
        if missing:
            deltas = True
            sac = SimpleAccess(self.database1)
            for pair in missing:
                obj_type, item = pair
                self.msg += "Missing %s: %s\n" % (obj_type, sac.describe(item))
        if added:
            deltas = True
            sac = SimpleAccess(self.database2)
            for pair in added:
                obj_type, item = pair
                self.msg += "Added %s: %s\n" % (obj_type, sac.describe(item))
        return deltas

    def _report_diff(self, path, struct1, struct2):
        """
        Compare two struct objects and report differences.
        """
        msg = ""
        if struct1 == struct2:
            return ""
        elif isinstance(struct1, (list, tuple)) or isinstance(struct2, (list, tuple)):
            len1 = len(struct1) if isinstance(struct1, (list, tuple)) else 0
            len2 = len(struct2) if isinstance(struct2, (list, tuple)) else 0
            for pos in range(max(len1, len2)):
                value1 = struct1[pos] if pos < len1 else None
                value2 = struct2[pos] if pos < len2 else None
                msg += self._report_diff(path + ("[%d]" % pos), value1, value2)
        elif isinstance(struct1, dict) or isinstance(struct2, dict):
            first = struct1 if isinstance(struct1, dict) else {}
            second = struct2 if isinstance(struct2, dict) else {}
            for key in dict.fromkeys((*first, *second)):
                value1 = first.get(key)
                value2 = second.get(key)
                if key == "dict":  # a raw dict, not a struct
                    msg += _report_details(path, value1, value2)
                else:
                    msg += self._report_diff(path + "." + key, value1, value2)
        else:
            msg += _report_details(path, struct1, struct2)
        return msg


def _report_details(path, diff1, diff2):
    """Checks if a detail is significant, needs adjusting for xml filter
    effects, and returns a string describing the specific difference.
    """
    if isinstance(diff1, bool):
        desc1 = repr(diff1)
    else:
        desc1 = str(diff1) if diff1 else ""
    if isinstance(diff2, bool):
        desc2 = repr(diff2)
    else:
        desc2 = str(diff2) if diff2 else ""
    d1t = type(diff1)
    d2t = type(diff2)
    # the xml exporter edits the data base by stripping spaces, so
    # we have to ignore these differences
    if d1t == str:
        diff1 = diff1.strip()
    if d2t == str:
        diff2 = diff2.strip()
    d1l = len(diff1) if d1t == str else ""
    d2l = len(diff2) if d2t == str else ""
    # 'change' date is not significant for comparison
    if path.endswith(".change"):
        return ""
    # the xml exporter edits the data base by converting media path
    # to unix '/' conventions, so we have to ignore these differences
    if path == "Media.path" and isinstance(diff1, str):
        diff1 = diff1.replace("\\", "/")
    if diff1 != diff2:
        msg = "  Diff on: %s\n    %s%s: %s\n    %s%s: %s\n" % (
            _format_struct_path(path),
            d1t,
            d1l,
            desc1,
            d2t,
            d2l,
            desc2,
        )
        return msg
    return ""


class TreeDifferenceTest(unittest.TestCase):
    """Compare only disposable databases and fictional record values."""

    def setUp(self) -> None:
        """Keep the caller's database open across each comparison."""
        self.old = SQLite()
        self.old.load(":memory:")
        self.addCleanup(self.old.close)
        self.user = User()

    def test_changed_fields_are_symmetric(self) -> None:
        """An added or missing key matters even if its value is null."""
        first = {"links": [{"change": 42}]}
        second = {"links": [{"private": None}]}
        self.assertTrue(diff_items("Event", first, second))
        self.assertTrue(diff_items("Event", second, first))
        self.assertFalse(diff_items("Event", first, {"links": [{}]}))
        self.assertFalse(diff_items("Event", {"links": [{}]}, first))
        self.assertTrue(diff_items("Event", {"date": {}}, {"date": {"year": 4}}))

    def test_date_comparison_preserves_meaning(self) -> None:
        """Do not hide changed years or free text behind an equal display value."""
        first = object_to_dict(Date(1901))
        second = object_to_dict(Date(1902))
        self.assertTrue(diff_items("Event", {"date": first}, {"date": second}))
        self.assertFalse(
            diff_items("Event", {"date": first}, {"date": dict(first, text="1901")})
        )
        self.assertTrue(
            diff_items("Event", {"date": first}, {"date": dict(first, newyear=1)})
        )
        empty = object_to_dict(Date())
        self.assertTrue(
            diff_items(
                "Event",
                {"date": dict(empty, text="spring")},
                {"date": dict(empty, text="summer")},
            )
        )

    def test_file_comparison_closes_only_its_import(self) -> None:
        """Return detached results in handle order after closing the file copy."""
        imported = SQLite()
        imported.load(":memory:")
        self.addCleanup(imported.close)
        for database, handles, year in (
            (self.old, ("E4", "E2", "E3"), 1900),
            (imported, ("E5", "E2", "E1"), 1901),
        ):
            with DbTxn("Fictional dates", database) as transaction:
                for handle in handles:
                    event = Event()
                    event.handle = EventHandle(handle)
                    event.set_date_object(Date(year))
                    database.add_event(event, transaction)
        with patch(
            "gramps.gen.merge.diff.import_as_dict", return_value=imported
        ) as load:
            result = diff_db_to_file(self.old, "fictional.gramps", self.user)
            load.assert_called_once_with("fictional.gramps", self.user)
        self.assertTrue(self.old.is_open())
        self.assertFalse(imported.is_open())
        assert result is not None
        changed, added, removed = result
        self.assertEqual(
            [(kind, record.handle) for kind, _, record in changed], [("Event", "E2")]
        )
        self.assertEqual([record.handle for _, record in added], ["E1", "E5"])
        self.assertEqual([record.handle for _, record in removed], ["E3", "E4"])

    def test_file_comparison_error_and_rejection(self) -> None:
        """A rejected import is not an empty tree and comparison errors propagate."""
        with patch("gramps.gen.merge.diff.import_as_dict") as load:
            load.return_value = None
            self.assertIsNone(diff_db_to_file(self.old, "missing.gramps", self.user))
            imported = SQLite()
            imported.load(":memory:")
            self.addCleanup(imported.close)
            load.return_value = imported
            with patch("gramps.gen.merge.diff.diff_dbs", side_effect=OSError):
                with self.assertRaises(OSError):
                    diff_db_to_file(self.old, "fictional.gramps", self.user)
            self.assertFalse(imported.is_open())
            self.assertTrue(self.old.is_open())

    def test_dna_is_explicit(self) -> None:
        """Preserve the ten-class default and compare both DNA tables on request."""
        new = SQLite()
        new.load(":memory:")
        self.addCleanup(new.close)
        with DbTxn("Fictional records", new) as transaction:
            kit = DNATest()
            kit.handle = DNATestHandle("kit")
            new.add_dnatest(kit, transaction)
            match = DNAMatch()
            match.handle = DNAMatchHandle("match")
            new.add_dnamatch(match, transaction)
        self.assertEqual(diff_dbs(self.old, new, self.user), ([], [], []))
        with patch.object(self.user, "step_progress") as step:
            _, added, _ = diff_dbs(self.old, new, self.user, include_dna=True)
            self.assertEqual(step.call_count, 12)
        self.assertEqual([kind for kind, _ in added], ["DNATest", "DNAMatch"])


def _format_struct_path(path):
    """prepares a 'path' string for the report out of the structure."""
    retval = ""
    parts = path.split(".")
    for part in parts:
        if retval:
            retval += ", "
        if "[" in part and "]" in part:
            part, index = re.match(r"(.*)\[(\d*)\]", part).groups()
            retval += "%s #%s" % (part.replace("_", " "), int(index) + 1)
        else:
            retval += part
    return retval


# -------------------------------------------------------------------------
# LegacyConversionTest
# -------------------------------------------------------------------------
class LegacyConversionTest(unittest.TestCase):
    """Exercise publication and recovery without a host Berkeley DB library."""

    def setUp(self) -> None:
        """Use a standalone tree with unrelated files and a previous backup."""
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "standalone" / "fictional"
        self.folder.mkdir(parents=True)
        self.originals = {
            "name.txt": b"Fictional tree\n",
            "person.db": b"original persons",
            "meta_data.db": b"original settings",
            "previous.zip": b"previous archive",
            "unrelated.txt": b"keep",
        }
        for name, content in self.originals.items():
            (self.folder / name).write_bytes(content)
        self.database = DbBsddb()

    def assert_preserved(self) -> None:
        """Verify original bytes and cleanup of private staging directories."""
        for name, content in self.originals.items():
            self.assertEqual((self.folder / name).read_bytes(), content)
        self.assertFalse(list(self.folder.glob(".gramps-upgrade-*")))
        self.assertFalse(self.database.is_open())

    def copy_records(self, *_args: object) -> int:
        """Populate a real version 19 SQLite stage with legacy name formats."""
        with self.database._atomic_write():
            self.database._copy_setting(
                "name_formats", [(1, "Given", "%f"), (2, "Family", "%l", False)]
            )
            self.database._copy_setting("gender_stats", {"Fictional": (1, 0, 2)})
            self.database._set_metadata("version", 19, use_txn=False)
        return 19

    def test_conversion_upgrades_before_reopen(self) -> None:
        """Publish only a current schema, preserving old and current display flags."""
        with patch.object(self.database, "_copy_tree", self.copy_records):
            with self.assertRaises(DbUpgradeRequiredError):
                self.database.load(str(self.folder), force_schema_upgrade=True)
        self.assert_preserved()
        self.assertEqual(get_dbid_from_path(str(self.folder)), "sqlite")
        current = SQLite()
        current.load(str(self.folder))
        try:
            self.assertEqual(current.get_schema_version(), current.VERSION[0])
            self.assertEqual(
                [tuple(entry) for entry in current.name_formats],
                [(1, "Given", "%f", True), (2, "Family", "%l", False)],
            )
            self.assertEqual(tuple(current.get_gender_stats()["Fictional"]), (1, 0, 2))
        finally:
            current.close()
        self.assert_preserved()

    def test_interrupted_marker_replacement_rolls_back_only_new_file(self) -> None:
        """A failed backend switch keeps a reopenable original tree."""
        marker = self.folder / DBBACKEND
        marker.write_bytes(b"bsddb\n")
        with (
            patch.object(self.database, "_copy_tree", self.copy_records),
            patch(
                "gramps.plugins.db.bsddb.bsddb.os.replace",
                side_effect=OSError("interrupted"),
            ) as replace,
        ):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.database.load(str(self.folder), force_schema_upgrade=True)
        replace.assert_called_once()
        self.assertEqual(marker.read_bytes(), b"bsddb\n")
        self.assertFalse((self.folder / "sqlite.db").exists())
        self.assert_preserved()

    def test_closed_or_changed_tree_required(self) -> None:
        """Never overwrite another database, journal or active legacy tree."""
        for name in (
            "sqlite.db",
            "sqlite.db-shm",
            "sqlite.db-wal",
            "sqlite.db-journal",
            "lock",
        ):
            with self.subTest(name=name):
                other = self.folder / name
                other.write_bytes(b"keep")
                with self.assertRaises(DbException):
                    _source_state(self.folder)
                self.assertEqual(other.read_bytes(), b"keep")
                other.unlink()
        self.assert_preserved()

    def test_concurrent_input_change_aborts_publication(self) -> None:
        """Do not publish a database built from out-of-date inputs."""

        def change_tree(*args: object) -> int:
            """Simulate a newer legacy writer between read and publication."""
            self.originals["person.db"] = b"newer version"
            (self.folder / "person.db").write_bytes(self.originals["person.db"])
            return self.copy_records(*args)

        with patch.object(self.database, "_copy_tree", change_tree):
            with self.assertRaises(DbException):
                self.database.load(str(self.folder), force_schema_upgrade=True)
        self.assert_preserved()
        self.assertFalse((self.folder / DBBACKEND).exists())
        self.assertFalse((self.folder / "sqlite.db").exists())

    def test_upgrade_cancellation_and_read_only(self) -> None:
        """Check consent and read-only boundaries before opening any tables."""
        with self.assertRaises(DbSupportedError):
            self.database.load(str(self.folder))
        with self.assertRaises(DbException):
            self.database.load(str(self.folder), mode="r", force_schema_upgrade=True)
        with self.assertRaises(DbException):
            self.database.load(
                str(self.folder), update=False, force_schema_upgrade=True
            )
        with self.assertRaises(DbException):
            self.database.load(str(self.folder), None, "w", True, False)
        with self.assertRaises(DbException):
            self.database.load(
                dirname=str(self.folder), update=False, force_schema_upgrade=True
            )
        with patch.object(self.database, "_copy_tree", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.database.load(str(self.folder), force_schema_upgrade=True)
        self.assert_preserved()
        self.assertEqual(
            set(self.originals), {path.name for path in self.folder.iterdir()}
        )

    def test_backup_collision_and_failed_verification(self) -> None:
        """Preserve same-second backups and never publish a failed CRC check."""
        with patch("gramps.gen.db.upgrade.time.strftime", return_value="_same_"):
            first = make_zip_backup(str(self.folder))
            second = make_zip_backup(str(self.folder))
        self.assertNotEqual(first, second)
        for path in (first, second):
            with zipfile.ZipFile(path) as archive:
                for name, content in self.originals.items():
                    self.assertEqual(archive.read(f"fictional/{name}"), content)
        with patch.object(zipfile.ZipFile, "testzip", return_value="person.db"):
            with self.assertRaises(OSError):
                make_zip_backup(str(self.folder))
        self.assertEqual(set(first.parent.glob("*.zip")), {first, second})
        self.assertFalse(list(first.parent.glob("*.part")))
        self.assert_preserved()

    def test_legacy_values_do_not_import_arbitrary_classes(self) -> None:
        """Accept historical value encodings but not embedded class references."""
        sample = ("Fictional", {"one", "two"}, b"abc\xff", [0, False, None])
        for protocol in (2, 3, 4, 5):
            self.assertEqual(read_legacy_value(pickle.dumps(sample, protocol)), sample)
        with self.assertRaises(pickle.UnpicklingError):
            read_legacy_value(pickle.dumps(Path("fictional")))


def db_load(zipfn: str, self: TestImports) -> DbGeneric:
    """load a legacy db (typically bsddb, but sqlite allowed)
    Note: zipfn is a location for zip of the the db directory.
    To make this code easier, the db dir must be named with same root name as the
    zip file.  For example the "imp_413.zip" must contain a single "imp_413" dir
    (not the usual 8 hex character name).
    """
    workspace = TemporaryDirectory(dir=TEMP_DIR)
    self.addCleanup(workspace.cleanup)
    tstfile = os.path.join(workspace.name, Path(zipfn).stem)
    with zipfile.ZipFile(zipfn, "r") as myzip:
        myzip.extractall(path=workspace.name)
    force_schema_upgrade = True
    attempted = set()
    try:
        while True:
            dbid_path = os.path.join(tstfile, DBBACKEND)
            if os.path.isfile(dbid_path):
                with open(dbid_path) as fp:
                    dbid = fp.read().strip()
            else:
                dbid = "bsddb"

            if (
                dbid == "bsddb"
                and win()
                and not any(find_spec(name) for name in ("berkeleydb", "bsddb3"))
            ):
                self.skipTest("No Berkeley DB bindings installed")

            if dbid in attempted:
                self.fail(f"Upgrade requested another reopen of {dbid}")
            attempted.add(dbid)
            db = make_database(dbid)
            db.disable_signals()

            try:
                db.load(
                    tstfile,
                    callback=None,
                    mode="w",
                    force_schema_upgrade=force_schema_upgrade,
                )
                break
            except (DbSupportedError, DbUpgradeRequiredError):
                if dbid == "bsddb":
                    self.assertEqual(get_dbid_from_path(tstfile), "sqlite")
                    with zipfile.ZipFile(zipfn) as original:
                        for member in original.infolist():
                            if (
                                member.is_dir()
                                or Path(member.filename).name == DBBACKEND
                            ):
                                continue
                            self.assertEqual(
                                (Path(workspace.name) / member.filename).read_bytes(),
                                original.read(member),
                            )
                    force_schema_upgrade = False
                continue
        return db
    # Get here is there is an exception the while loop does not handle
    except SkipTest:
        # SkipTest, so raise upwards for test framework to handle
        raise
    except (
        DbVersionError,
        DbPythonError,
        DbConnectionError,
        OSError,
        DbError,
        Exception,
    ) as msg:
        self.fail(f"Cannot open database {tstfile} {msg}")


def make_tst_function(tstfile, file_name):
    """This is here to support the dynamic function creation.  This creates
    the test function (a method, to be precise).
    """

    @patch("gramps.gen.utils.unknown.strftime", fixture_timestamp)
    @patch("gramps.plugins.db.dbapi.dbapi.time")
    @patch("gramps.gen.utils.unknown.localtime")
    @patch("gramps.gen.utils.unknown.time")
    @patch("time.localtime")
    # Some tests assume a US date and time format.
    @unittest.skipUnless(
        (glocale.lang == "en_US")
        or (win() and (glocale.lang == "en"))
        or not (
            tstfile in ["imp_MediaTest.ged", "imp_notetest_dfs.ged", "imp_sample.ged"]
        ),
        "skipping TestImports test case %s. en_US.utf-8 locale is required."
        % (tstfile),
    )
    def tst(self, mockptime, mocktime, mockltime, mockdtime):
        """This compares the import file with the expected result '.gramps'
        file.
        """
        mockptime.side_effect = mock_localtime
        mocktime.side_effect = mock_time
        mockltime.side_effect = mock_localtime
        mockdtime.side_effect = mock_time
        fn1 = os.path.join(TEST_DIR, tstfile)
        fn2 = os.path.join(TEST_DIR, (file_name + ".gramps"))
        fres = os.path.join(TEMP_DIR, (file_name + ".difs"))
        fout = os.path.join(TEMP_DIR, (file_name + ".gramps"))
        if "_dfs" in tstfile:
            config.set("preferences.default-source", True)
            config.set("preferences.tag-on-import-format", "Imported")
            config.set("preferences.tag-on-import", True)
            skp_imp_adds = False
        else:
            skp_imp_adds = True
            config.set("preferences.default-source", False)
            config.set("preferences.tag-on-import", False)
        try:
            os.remove(fres)
            os.remove(fout)
        except OSError:
            pass
        # logger.info("\n**** %s ****", tstfile)
        set_det_id(True)
        with capture(None) as output:
            self.user = User()
            if ".zip" in fn1:  # must be a db, not an importable file
                self.database1 = db_load(fn1, self)
            else:
                self.database1 = import_as_dict(
                    fn1,
                    self.user,
                    skp_imp_adds=skp_imp_adds,
                    # the test results depend on specific grampsIds, so we need to use the same prefixes as the example database
                    person_prefix="I%04d",
                    media_prefix="O%04d",
                    family_prefix="F%04d",
                    source_prefix="S%04d",
                    citation_prefix="C%04d",
                    place_prefix="P%04d",
                    event_prefix="E%04d",
                    repository_prefix="R%04d",
                    note_prefix="N%04d",
                )
            if self.database1 is not None:
                self.addCleanup(self.database1.close, update=False)
            set_det_id(True)
            self.database2 = import_as_dict(
                fn2,
                self.user,
                # the test results depend on specific grampsIds, so we need to use the same prefixes as the example database
                person_prefix="I%04d",
                media_prefix="O%04d",
                family_prefix="F%04d",
                source_prefix="S%04d",
                citation_prefix="C%04d",
                place_prefix="P%04d",
                event_prefix="E%04d",
                repository_prefix="R%04d",
                note_prefix="N%04d",
            )
            if self.database2 is not None:
                self.addCleanup(self.database2.close, update=False)
            msg = (
                "\n****Captured Output****\n"
                + str(output[0])
                + "\n****Captured Err****\n"
                + str(output[1])
                + "\n****End Capture Err****\n"
            )
        self.assertIsNotNone(self.database1, f"Unable to import file: {fn1} {msg}")
        self.assertIsNotNone(
            self.database2, f"Unable to import expected result file: {fn2} {msg}"
        )
        if self.database2 is None or self.database1 is None:
            return
        diffs, added, missing = diff_dbs(self.database1, self.database2, self.user)
        self.msg = "Mismatch on file: %s\n" % tstfile
        deltas = self.prepare_result(diffs, added, missing)
        # We save a copy of any issues in the users Gramps TEMP_DIR in a file
        # with a '.difs' extension, as well as usual unittest report
        # Also we save the .gramps file from the import so user can perform
        # Diff himself for better context.
        if deltas:
            writer = XmlWriter(self.database1, self.user, strip_photos=0, compress=0)
            writer.write(fout)
            hres = open(fres, mode="w", encoding="utf-8", errors="replace")
            hres.write(self.msg)
            hres.close()
            # let's see if we have any allowed exception file
            fdif = os.path.join(TEST_DIR, (file_name + ".difs"))
            try:
                hdif = open(fdif)
                msg = hdif.read()
                hdif.close()
            except (FileNotFoundError, IOError):
                msg = ""
            # if exception file matches exactly, we are done.
            if self.msg != msg:
                self.msg = (
                    "\n****Captured Output****\n"
                    + output[0]
                    + "\n****Captured Err****\n"
                    + output[1]
                    + "\n****End Capture Err****\n"
                    + self.msg
                )
                self.fail(self.msg)

    return tst


# let's see if we have a single file to run, example;
#    "python test_import.py -i sample.ged"
# This only works for files in normal test directory, so don't add a path
# pylint: disable=invalid-name
_tstfile = ""
if __name__ == "__main__":
    for i, option in enumerate(sys.argv):
        if option == "-i":
            _tstfile = sys.argv[i + 1]
            del sys.argv[i]
            del sys.argv[i]
# The following code dynamically creates the methods for each test file.
# The methods are inserted at load time into the 'TestImports' class
# via the modules' globals, taking advantage that they are a dict.
if _tstfile:  # single file mode
    fname, ext = os.path.splitext(os.path.basename(_tstfile))
    test_func = make_tst_function(_tstfile, fname)
    tname = "test_" + _tstfile.replace("-", "_").replace(".", "_")
    test_func.__name__ = tname
    test_func.__doc__ = tname
    setattr(TestImports, tname, test_func)
else:
    for _tstfile in os.listdir(TEST_DIR):
        fname, ext = os.path.splitext(os.path.basename(_tstfile))
        if _tstfile != "SAMPLE.DEF" and (
            ext in (".gramps", ".difs", ".bak") or not fname.startswith("imp_")
        ):
            continue
        test_func = make_tst_function(_tstfile, fname)
        tname = "test_" + _tstfile.replace("-", "_").replace(".", "_")
        test_func.__name__ = tname
        test_func.__doc__ = tname
        setattr(TestImports, tname, test_func)
    test_func = None  # keep nosetest from finding last one again

if __name__ == "__main__":
    unittest.main()
