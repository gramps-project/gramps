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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Quick Backup and autobackup must never report a false success."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import logging
import os
import unittest
import unittest.mock
from tempfile import TemporaryDirectory

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gui.viewmanager import _write_backup_atomically


class WriteBackupAtomicallyTest(unittest.TestCase):
    """
    _write_backup_atomically() must only replace the target file when the
    writer genuinely succeeded, and must never destroy a prior backup on
    failure.
    """

    def setUp(self):
        self.tmpdir = TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.target = os.path.join(self.tmpdir.name, "backup.gramps")

    def _temp_files(self):
        return [
            name
            for name in os.listdir(self.tmpdir.name)
            if name.startswith(".gramps-backup-")
        ]

    def test_successful_write_replaces_target(self):
        def write_to(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("data")
            return True

        success, error = _write_backup_atomically(self.target, write_to)

        self.assertTrue(success)
        self.assertIsNone(error)
        with open(self.target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "data")
        self.assertEqual(self._temp_files(), [])

    def test_falsy_writer_result_is_a_failure(self):
        def write_to(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("partial")
            return 0  # writers return 0 after reporting their own error

        success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertIsNone(error)
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self._temp_files(), [])

    def test_empty_output_file_is_a_failure(self):
        def write_to(path):
            # Writer "succeeds" but produces nothing usable.
            open(path, "w", encoding="utf-8").close()
            return True

        success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertIsNone(error)
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self._temp_files(), [])

    def test_raising_writer_is_reported_and_cleaned_up(self):
        def write_to(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("partial")
            raise OSError("disk full")

        success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertEqual(error, "disk full")
        self.assertFalse(os.path.exists(self.target))
        self.assertEqual(self._temp_files(), [])

    def test_failed_overwrite_preserves_previous_backup_bytes(self):
        with open(self.target, "w", encoding="utf-8") as handle:
            handle.write("previous-good-backup")

        def write_to(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("corrupt-partial-write")
            raise OSError("USB drive removed")

        success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertEqual(error, "USB drive removed")
        with open(self.target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "previous-good-backup")
        self.assertEqual(self._temp_files(), [])

    def test_failures_log_at_warning_not_error(self):
        """A handled failure must not also trigger the GtkHandler bug-report popup.

        The root logger's GtkHandler pops up its own bug-report dialog for
        any ERROR-level (or higher) log record. A backup failure is
        already reported to the user through the caller's own dialog, so
        it must log at WARNING, not ERROR, or the user would see two
        unrelated-looking dialogs for one handled failure.
        """

        def write_to(path):
            raise OSError("disk full")

        with self.assertLogs(".", level="WARNING") as logs:
            success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertEqual(error, "disk full")
        self.assertTrue(all(record.levelno < logging.ERROR for record in logs.records))

    def test_temp_file_creation_failure_is_reported_not_raised(self):
        def write_to(path):  # pragma: no cover - never reached
            raise AssertionError("writer must not run if the temp file failed")

        with unittest.mock.patch(
            "tempfile.mkstemp", side_effect=OSError("no space left on device")
        ):
            success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertEqual(error, "no space left on device")
        self.assertFalse(os.path.exists(self.target))

    def test_final_replace_failure_preserves_previous_backup(self):
        with open(self.target, "w", encoding="utf-8") as handle:
            handle.write("previous-good-backup")

        def write_to(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("new-backup")
            return True

        with unittest.mock.patch(
            "os.replace", side_effect=PermissionError("target is locked")
        ):
            success, error = _write_backup_atomically(self.target, write_to)

        self.assertFalse(success)
        self.assertEqual(error, "target is locked")
        with open(self.target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "previous-good-backup")
        self.assertEqual(self._temp_files(), [])

    def test_temp_file_name_keeps_target_basename_as_prefix(self):
        """Gzip embeds the open()ed path in its header; keep it recognisable."""
        captured_path = {}

        def write_to(path):
            captured_path["path"] = path
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("data")
            return True

        success, _error = _write_backup_atomically(self.target, write_to)

        self.assertTrue(success)
        self.assertTrue(
            os.path.basename(captured_path["path"]).startswith("backup.gramps.")
        )

    def test_successful_overwrite_replaces_previous_backup(self):
        with open(self.target, "w", encoding="utf-8") as handle:
            handle.write("old-backup")

        def write_to(path):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("new-backup")
            return True

        success, error = _write_backup_atomically(self.target, write_to)

        self.assertTrue(success)
        self.assertIsNone(error)
        with open(self.target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "new-backup")


if __name__ == "__main__":
    unittest.main()
