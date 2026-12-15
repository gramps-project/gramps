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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Tree-manager summaries must never open a database just to display its metadata."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import unittest
import logging
import os
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, call, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gui import dbloader
from gramps.gui.activity import activity_for
from gramps.gui.dbman import (
    BACKEND_COL,
    DATE_COL,
    DSORT_COL,
    FILE_COL,
    ICON_COL,
    NAME_COL,
    OPEN_READ_ONLY,
    PATH_COL,
    DbManager,
    UNAVAILABLE,
    _RCS_FOUND,
    _check_in,
    check_out,
    find_revisions,
    _show_repair_result,
    _show_tree_deletion_result,
)
from gramps.gui.viewmanager import ViewManager
from gramps.gui.importresult import ImportResult, ImportResults, import_results_for
from gramps.gui.dbloader import (
    DbLoader,
    GrampsFormatWidget,
    GrampsImportFileDialog,
    GrampsLoginDialog,
    _append_csv_column_details,
    _append_import_assessment,
    _connect_import_analysis_cancellation,
    _run_import_analyser_with_progress,
    _group_import_findings,
    _run_import_analyser,
    import_file_identity,
    review_import_file,
    review_importer_file,
)
from gramps.gen.plug._importanalysis import (
    ImportAnalysis,
    ImportAnalysisCategory,
    ImportAnalysisStatus,
)
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.db.base import DbWriteBase
from gramps.gen.dbstate import DbState
from gramps.gen.db.exceptions import DbSupportedError, DbUpgradeRequiredError
from gramps.gen.lib import Note
from gramps.gen.user import User
from gramps.gen.db.utils import (
    TreeCheck,
    TreeRemoval,
    get_dbid_from_path,
    make_database,
)
from gramps.gen.plug._import import ImportPlugin
from gramps.plugins.export import exportxml
from gramps.plugins.importer import importxml


def writable_import_state() -> DbState:
    """Provide a writable, revisioned destination for isolated chooser tests."""
    state = DbState()
    state.db = Mock(
        spec=DbWriteBase,
        get_dbname=Mock(return_value="Fictional tree"),
        is_open=Mock(return_value=True),
        readonly=False,
        has_changed=0,
    )
    return state


def mock_method(
    case: unittest.TestCase, target: object, name: str, **options: Any
) -> Mock:
    """Replace an existing callback for one test and restore it on cleanup."""
    replacement = patch.object(target, name, **options)
    method = replacement.start()
    case.addCleanup(replacement.stop)
    return method


# -------------------------------------------------------------------------
# UpgradeReopenTest
# -------------------------------------------------------------------------
class UpgradeReopenTest(unittest.TestCase):
    """Check the desktop consent, backup and reopen sequence."""

    def setUp(self) -> None:
        """Keep all tree selection and progress calls local to this test."""
        self.state = Mock()
        self.state.is_open.return_value = False
        self.ui = Mock()
        self.loader = DbLoader(self.state, self.ui)
        self.backend = mock_method(self, dbloader, "get_dbid_from_path")
        self.backend.return_value = "bsddb"
        self.database = Mock()
        self.database.requires_login.return_value = False
        self.database.load.side_effect = [
            DbSupportedError("BSDDB"),
            DbUpgradeRequiredError(19, 23),
            None,
        ]

    def test_single_backup_and_consent_across_conversion(self) -> None:
        """The reopened SQLite tree must no longer need upgrade permission."""
        self.backend.side_effect = ["bsddb", "bsddb", "sqlite", "sqlite"]
        with (
            patch(
                "gramps.gui.dbloader.make_database", return_value=self.database
            ) as factory,
            patch("gramps.gui.dbloader.QuestionDialog2") as confirm,
            patch("gramps.gui.dbloader.make_zip_backup") as backup,
        ):
            confirm.return_value.run.return_value = True
            self.assertTrue(self.loader.read_file("fictional"))
        confirm.assert_called_once()
        backup.assert_called_once_with("fictional")
        self.assertEqual(
            factory.call_args_list, [call("bsddb"), call("bsddb"), call("sqlite")]
        )
        self.assertEqual(
            [entry.args[3] for entry in self.database.load.call_args_list],
            [False, True, False],
        )
        self.state.change_database.assert_called_once_with(self.database)
        self.ui.progress.hide.assert_called_once()

    def test_repeated_upgrade_request_without_backend_change_stops(self) -> None:
        """Do not loop or replace the backup when no progress was made."""
        with (
            patch("gramps.gui.dbloader.make_database", return_value=self.database),
            patch("gramps.gui.dbloader.QuestionDialog2") as confirm,
            patch("gramps.gui.dbloader.make_zip_backup") as backup,
            patch.object(self.loader, "_warn") as warn,
        ):
            confirm.return_value.run.return_value = True
            self.assertFalse(self.loader.read_file("fictional"))
        warn.assert_called_once()
        backup.assert_called_once()
        self.assertEqual(self.database.load.call_count, 2)
        self.state.change_database.assert_not_called()
        self.ui.progress.hide.assert_called_once()

    def test_failed_backup_prevents_writable_retry(self) -> None:
        """A storage failure must leave the original database unopened."""
        with (
            patch("gramps.gui.dbloader.make_database", return_value=self.database),
            patch("gramps.gui.dbloader.QuestionDialog2") as confirm,
            patch("gramps.gui.dbloader.make_zip_backup", side_effect=OSError),
            patch.object(self.loader, "_errordialog") as error,
        ):
            confirm.return_value.run.return_value = True
            self.assertFalse(self.loader.read_file("fictional"))
        error.assert_called_once()
        self.database.load.assert_called_once()
        self.state.change_database.assert_not_called()
        self.ui.progress.hide.assert_called_once()


# -------------------------------------------------------------------------
# RevisionArchiveTest
# -------------------------------------------------------------------------
class RevisionArchiveTest(unittest.TestCase):
    """Exercise the archive boundary with disposable files and fictional trees."""

    @unittest.skipUnless(_RCS_FOUND, "GNU RCS utilities are not installed")
    def test_two_gnu_revisions_restore_the_exact_selected_tree(self) -> None:
        """Use the native XML writer, RCS, and XML reader including compressed data."""
        with (
            TemporaryDirectory(prefix="Fictional archive ") as directory,
            TemporaryDirectory() as restored,
            patch("gramps.gui.dbman.Glade") as glade,
            patch("gramps.gui.dbman.GuiPluginManager.get_instance") as plugins,
            patch("gramps.gui.dbman.ErrorDialog") as errors,
        ):
            source = make_database("sqlite")
            destination = make_database("sqlite")
            source.load(directory)
            try:
                destination.load(restored)
                try:
                    plugin = Mock()
                    plugin.get_extension.return_value = "gramps"
                    plugin.get_export_function.return_value = exportxml.export_data
                    plugin.get_import_function.return_value = importxml.importData
                    plugins.return_value.get_export_plugins.return_value = [plugin]
                    plugins.return_value.get_import_plugins.return_value = [plugin]
                    glade.return_value.toplevel.run.return_value = Gtk.ResponseType.OK
                    glade.return_value.get_object.return_value.get_text.side_effect = [
                        "First",
                        "Second",
                    ]
                    original = Path(directory, "rev.gramps")
                    original.write_bytes(b"Existing unrelated XML")
                    user = User()
                    for text in ("Fictional $Id$ – résumé", "Later addition"):
                        with DbTxn("Seed fictional revision", source) as txn:
                            source.add_note(Note(text), txn)
                        _check_in(source, str(original), user)
                        errors.assert_not_called()
                    history = find_revisions(str(original) + ",v")
                    self.assertEqual(
                        [(number, label) for number, _, label in history],
                        [("1.2", "Second"), ("1.1", "First")],
                    )
                    check_out(destination, "1.1", directory, user)
                    self.assertEqual(
                        [note.get() for note in destination.iter_notes()],
                        ["Fictional $Id$ – résumé"],
                    )
                    self.assertEqual(original.read_bytes(), b"Existing unrelated XML")
                    missing = Mock()
                    check_out(destination, "1.9", directory, missing)
                    missing.notify_error.assert_called_once()
                    self.assertEqual(destination.get_number_of_notes(), 1)
                finally:
                    destination.close()
            finally:
                source.close()

    def test_large_history_and_invalid_dates(self) -> None:
        """Read past a pipe buffer and isolate malformed revisions."""
        listing = b"header\n" * 20000 + (
            b"revision 1.4\ndate: 2026-02-31 11:12:13+10;\ninvalid\n"
            b"revision 1.3\ndate: 2026-01-01 11:12:13+10:30;\nFictional\n"
        )
        with (
            patch("gramps.gui.dbman._RCS_FOUND", True),
            patch(
                "gramps.gui.dbman.subprocess.run",
                return_value=Mock(returncode=0, stdout=listing),
            ),
        ):
            rows = find_revisions(__file__)
        self.assertEqual(
            [(revision, label) for revision, _, label in rows], [("1.3", "Fictional")]
        )

    def test_failed_checkout_never_imports_a_previous_file(self) -> None:
        """A nonzero exit cannot consume stale XML or delete the original."""
        user = Mock()
        plugin = Mock()
        plugin.get_extension.return_value = "gramps"
        with (
            TemporaryDirectory() as directory,
            patch("gramps.gui.dbman.GuiPluginManager.get_instance") as plugins,
            patch(
                "gramps.gui.dbman.find_revisions",
                return_value=[("1.3", "", "Fictional")],
            ),
            patch(
                "gramps.gui.dbman.subprocess.run",
                return_value=Mock(returncode=1, stderr=b"failed \xff"),
            ),
        ):
            plugins.return_value.get_import_plugins.return_value = [plugin]
            original = Path(directory, "rev.gramps")
            original.write_bytes(b"older fictional copy")
            check_out(Mock(), "1.3", directory, user)
            self.assertEqual(original.read_bytes(), b"older fictional copy")
        plugin.get_import_function.return_value.assert_not_called()
        user.notify_error.assert_called_once()

    def test_cancel_and_failed_export_do_not_start_archive(self) -> None:
        """Never archive a previous export after cancellation or a failed save."""
        plugin = Mock()
        plugin.get_extension.return_value = "gramps"
        plugin.get_export_function.return_value.return_value = False
        with (
            TemporaryDirectory() as directory,
            patch("gramps.gui.dbman.Glade") as glade,
            patch("gramps.gui.dbman.GuiPluginManager.get_instance") as plugins,
            patch("gramps.gui.dbman.subprocess.run") as command,
            patch("gramps.gui.dbman.ErrorDialog") as errors,
        ):
            original = Path(directory, "rev.gramps")
            original.write_bytes(b"older fictional copy")
            plugins.return_value.get_export_plugins.return_value = [plugin]
            glade.return_value.toplevel.run.side_effect = [
                Gtk.ResponseType.DELETE_EVENT,
                Gtk.ResponseType.OK,
            ]
            _check_in(Mock(), str(original), Mock())
            plugins.assert_not_called()
            _check_in(Mock(), str(original), Mock())
            command.assert_not_called()
            errors.assert_called_once()
            self.assertEqual(original.read_bytes(), b"older fictional copy")


class ImportAnalysisCancellationTest(unittest.TestCase):
    """Keep analyzer cancellation consistent across every dismissal route."""

    def setUp(self) -> None:
        """Capture the real signal handlers on small fictional GTK doubles."""
        self.dialog = Mock()
        self.status = Mock()
        self.cancelled = Event()
        _connect_import_analysis_cancellation(self.dialog, self.cancelled, self.status)
        self.handlers = {
            item.args[0]: item.args[1] for item in self.dialog.connect.call_args_list
        }

    def assert_cancelled_once(self) -> None:
        """Repeated dismissal must not reset or repeat worker feedback."""
        self.assertTrue(self.cancelled.is_set())
        self.status.set_text.assert_called_once_with(
            "Cancellation requested; waiting for the analyzer…"
        )
        self.dialog.set_response_sensitive.assert_called_once_with(
            Gtk.ResponseType.CANCEL, False
        )

    def test_cancel_button_and_delete_response_request_cancellation(self) -> None:
        """Both explicit Cancel and GTK's close response signal the worker."""
        response = self.handlers["response"]
        response(self.dialog, Gtk.ResponseType.CANCEL)
        response(self.dialog, Gtk.ResponseType.DELETE_EVENT)
        response(self.dialog, Gtk.ResponseType.CANCEL)
        self.assert_cancelled_once()

    def test_window_close_stays_visible_while_worker_cancels(self) -> None:
        """The delete event is consumed after requesting cooperative stop."""
        self.assertTrue(self.handlers["delete-event"](self.dialog, Mock()))
        self.assert_cancelled_once()

    def test_escape_requests_cancel_and_other_keys_are_untouched(self) -> None:
        """Escape requests cancellation, while ordinary keys pass through."""
        key_press = self.handlers["key-press-event"]
        self.assertFalse(key_press(self.dialog, Mock(keyval=Gdk.KEY_a)))
        self.assertFalse(self.cancelled.is_set())
        self.assertTrue(key_press(self.dialog, Mock(keyval=Gdk.KEY_Escape)))
        self.assertTrue(key_press(self.dialog, Mock(keyval=Gdk.KEY_Escape)))
        self.assert_cancelled_once()


# -------------------------------------------------------------------------
# ImportFileValidationTest
# -------------------------------------------------------------------------
class ImportFileValidationTest(unittest.TestCase):
    """Import selection validation must never create, truncate or delete a file."""

    @unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_format_selector_retains_exact_plugin_identity(self) -> None:
        """Duplicate extensions remain distinguishable by their displayed name."""
        first, selected = Mock(), Mock()
        widget = GrampsFormatWidget()
        widget.set(
            [
                ("auto", "Automatically detected", None),
                ("ged", "Fictional first importer", first),
                ("ged", "Fictional selected importer", selected),
            ]
        )

        widget.set_active(2)

        self.assertEqual(widget.get_value(), "ged")
        self.assertIs(widget.get_plugin(), selected)
        widget.set_active(0)
        self.assertEqual(widget.get_value(), "auto")
        self.assertIsNone(widget.get_plugin())

    def test_native_xml_importer_binds_its_optional_analyzer(self) -> None:
        """The native XML importer carries its real analyzer into the review API."""
        importer = ImportPlugin(
            "Gramps XML",
            "Fictional native importer",
            importxml.importData,
            "gramps",
            importxml.analyse_import,
        )
        self.assertIs(importer.get_import_function(), importxml.importData)
        self.assertIs(importer.get_import_analyser(), importxml.analyse_import)

    def test_selected_importer_analyzer_is_forwarded_to_review(self) -> None:
        """Shared routing preserves the selected plugin's review capability."""
        plugin = Mock()
        plugin.get_name.return_value = "Fictional GEDCOM"
        analyzer = Mock()
        plugin.get_import_analyser.return_value = analyzer
        plugin.get_analysis_unavailable_reason.return_value = None
        parent = Mock()
        identity = Mock()
        with patch(
            "gramps.gui.dbloader.review_import_file", return_value=identity
        ) as review:
            result = review_importer_file(
                "fictional.ged", plugin, "Fictional tree", parent
            )
        self.assertIs(result, identity)
        review.assert_called_once_with(
            "fictional.ged",
            "Fictional GEDCOM",
            "Fictional tree",
            parent,
            analyzer,
            None,
        )

    def test_importer_without_report_does_not_crash_report_display(self) -> None:
        """Legacy add-on return values cannot be mistaken for report objects."""
        loader = DbLoader.__new__(DbLoader)
        for result in (None, False, True):
            loader.import_info = result
            self.assertEqual(loader.import_info_text(), "")
        loader.import_info = Mock()
        loader.import_info.info_text.return_value = "Fictional report"
        self.assertEqual(loader.import_info_text(), "Fictional report")

    def test_report_formatting_failure_keeps_import_and_syncs_undo_actions(
        self,
    ) -> None:
        """A report-only exception cannot skip post-import UI synchronization."""
        loader = DbLoader.__new__(DbLoader)
        loader.import_info = Mock()
        loader.import_info.info_text.side_effect = ValueError(
            "Fictional report formatter failure"
        )
        loader.import_report_error = None
        import_file = mock_method(self, loader, "import_file")
        manager = ViewManager.__new__(ViewManager)
        manager.dbstate = Mock(is_open=Mock(return_value=True))
        manager.db_loader = loader
        manager.window = Mock()
        post_load = mock_method(self, manager, "_ViewManager__post_load")

        history = ImportResults()
        manager.dbstate._native_import_results = history
        show_results = mock_method(self, manager, "cb_import_results")

        def import_fixture() -> None:
            """Retain the actual report result through the current native handoff."""
            result = ImportResult(
                manager.dbstate.db,
                "fictional.gramps",
                "Fixture importer",
                "Fictional tree",
            )
            result.returned(loader.import_info)
            history.add(result)

        import_file.side_effect = import_fixture
        manager.import_data()

        loader.import_info.info_text.assert_called_once_with()
        self.assertEqual(
            history.entries[-1].report_error, "Fictional report formatter failure"
        )
        self.assertIn(
            "report could not be formatted", history.entries[-1].outcome_text()
        )
        post_load.assert_called_once_with()
        show_results.assert_called_once_with()
        import_file.assert_called_once_with()

    def test_import_failure_is_visible_and_restores_controls(self) -> None:
        """Exceptions and explicit failure results cannot become success reports."""
        for outcome in (False, ValueError("Fictional import failure")):
            dialog: Any = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
            dialog.uistate = Mock()
            dialog.dbstate = writable_import_state()
            dialog._begin_progress = Mock()
            dialog._end_progress = Mock()
            importer = (
                Mock(side_effect=outcome)
                if isinstance(outcome, Exception)
                else Mock(return_value=outcome)
            )
            saved = config.get("paths.recent-import-dir")
            try:
                with patch("gramps.gui.dbloader.ErrorDialog") as error:
                    dialog.do_import(importer, "fictional.ged")
                    error.assert_called_once()
                self.assertIsNone(dialog.import_info)
                self.assertEqual(
                    [
                        call.args[0]
                        for call in dialog.uistate.set_sensitive.call_args_list
                    ],
                    [False, True],
                )
                dialog._end_progress.assert_called_once()
            finally:
                config.set("paths.recent-import-dir", saved)

    def test_unicode_import_failure_warns_about_partial_changes_before_retry(
        self,
    ) -> None:
        """Encoding diagnostics retain partial-change and retry guidance."""
        dialog: Any = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        dialog.uistate = Mock()
        dialog.dbstate = writable_import_state()
        dialog._begin_progress = Mock()
        dialog._end_progress = Mock()
        failure = UnicodeDecodeError(
            "utf-8", b"\xff", 0, 1, "Fictional invalid start byte"
        )
        importer = Mock(side_effect=failure)

        with patch("gramps.gui.dbloader.ErrorDialog") as error:
            dialog.do_import(importer, "fictional.ged")

        importer.assert_called_once()
        self.assertIsNone(dialog.import_info)
        error.assert_called_once()
        message = error.call_args.args[1]
        self.assertIn("encoding problem", message)
        self.assertIn("partial changes", message)
        self.assertIn("Inspect it before importing again", message)
        self.assertIn("Fictional invalid start byte", message)
        self.assertEqual(
            [call.args[0] for call in dialog.uistate.set_sensitive.call_args_list],
            [False, True],
        )
        dialog._begin_progress.assert_called_once()
        dialog._end_progress.assert_called_once()

    def test_non_person_tree_still_warns_about_lost_undo_history(self) -> None:
        """A tree containing only sources or DNA records still needs recovery advice."""
        for counts in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            loader = DbLoader.__new__(DbLoader)
            loader.dbstate = writable_import_state()
            loader.uistate = Mock()
            loader.dbstate.db.get_number_of_people.return_value = 0
            loader.dbstate.db.get_total.return_value = counts[0]
            loader.dbstate.db.get_number_of_dnatests.return_value = counts[1]
            loader.dbstate.db.get_number_of_dnamatches.return_value = counts[2]
            with (
                patch("gramps.gui.dbloader.QuestionDialog2") as question,
                patch("gramps.gui.dbloader.GrampsImportFileDialog") as chooser,
            ):
                question.return_value.run.return_value = False
                self.assertFalse(loader.import_file())
                question.assert_called_once()
                chooser.assert_not_called()

    def test_missing_input_is_rejected_without_filesystem_writes(self) -> None:
        """A missing path reports an input error without probing write permissions."""
        dialog = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        dialog.uistate = Mock()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing.ged"
            with (
                patch("gramps.gui.dbloader.ErrorDialog") as error,
                patch(
                    "builtins.open",
                    side_effect=AssertionError("Validation wrote a file"),
                ),
                patch(
                    "gramps.gui.dbloader.os.remove",
                    side_effect=AssertionError("Validation deleted a file"),
                ),
            ):
                self.assertTrue(dialog.check_errors(str(path)))
                error.assert_called_once()
                self.assertIn("does not exist", error.call_args.args[1])
            self.assertFalse(path.exists())

    def test_existing_input_requires_read_access_and_retains_bytes(self) -> None:
        """Readable files pass while directories and unreadable files are rejected."""
        dialog = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        dialog.uistate = Mock()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.ged"
            path.write_bytes(b"0 HEAD\n0 TRLR\n")
            with patch("gramps.gui.dbloader.ErrorDialog"):
                self.assertFalse(dialog.check_errors(str(path)))
                self.assertTrue(dialog.check_errors(directory))
                self.assertTrue(dialog.check_errors(None))
                with patch("gramps.gui.dbloader.os.access", return_value=False):
                    self.assertTrue(dialog.check_errors(str(path)))
            self.assertEqual(path.read_bytes(), b"0 HEAD\n0 TRLR\n")

    def test_import_cannot_follow_a_different_tree_after_undo_warning(self) -> None:
        """Consent to losing undo history belongs to only one open tree."""
        state = writable_import_state()
        loader = DbLoader.__new__(DbLoader)
        loader.dbstate = state
        loader.uistate = Mock()

        def cb_accept() -> bool:
            """Change the target while the confirmation is running."""
            state.db = writable_import_state().db
            return True

        with (
            patch("gramps.gui.dbloader.QuestionDialog2") as warning,
            patch("gramps.gui.dbloader.GrampsImportFileDialog") as chooser,
            patch("gramps.gui.dbloader.ErrorDialog") as error,
        ):
            warning.return_value.run.side_effect = cb_accept
            self.assertFalse(loader.import_file())
            chooser.assert_not_called()
            error.assert_called_once()

    def test_import_reentry_and_replacement_cannot_publish_a_report(self) -> None:
        """A nested command or retired destination must not update the new tree."""
        state = writable_import_state()
        manager = ViewManager.__new__(ViewManager)
        manager.dbstate = state
        loader = DbLoader.__new__(DbLoader)
        manager.db_loader = loader
        loader.dbstate = state
        loader.uistate = Mock()
        refresh = mock_method(self, manager, "_ViewManager__post_load")
        report = mock_method(self, manager, "cb_import_results")

        def cb_choose(*_args: object, **_kwargs: object) -> None:
            """Deliver another shortcut before closing the original session."""
            manager.import_data()
            state.db = writable_import_state().db
            state.signal_change()

        with (
            patch("gramps.gui.dbloader.QuestionDialog2") as question,
            patch(
                "gramps.gui.dbloader.GrampsImportFileDialog", side_effect=cb_choose
            ) as chooser,
        ):
            question.return_value.run.return_value = True
            manager.import_data()
            chooser.assert_called_once()
            question.assert_called_once()
            refresh.assert_not_called()
            report.assert_not_called()
            question.return_value.run.return_value = False
            self.assertFalse(loader.import_file())
            self.assertEqual(question.call_count, 2)

    def test_import_cancellation_preserves_undo_and_previous_result(self) -> None:
        """Closing the chooser without running a reader is not a batch edit."""
        manager = ViewManager.__new__(ViewManager)
        manager.dbstate = writable_import_state()
        manager.db_loader = DbLoader.__new__(DbLoader)
        manager.db_loader.dbstate = manager.dbstate
        manager.db_loader.uistate = Mock()
        history = import_results_for(manager.dbstate)
        previous = ImportResult(
            manager.dbstate.db, "earlier.ged", "GEDCOM", "Fictional"
        )
        history.add(previous)
        refresh = mock_method(self, manager, "_ViewManager__post_load")
        report = mock_method(self, manager, "cb_import_results")
        with (
            patch("gramps.gui.dbloader.QuestionDialog2") as warning,
            patch("gramps.gui.dbloader.GrampsImportFileDialog") as chooser,
        ):
            warning.return_value.run.return_value = True
            manager.import_data()
            chooser.assert_called_once()
        refresh.assert_not_called()
        report.assert_not_called()
        self.assertEqual(history.entries, [previous])

    def test_import_activity_cannot_start_a_second_batch(self) -> None:
        """An activity notification can neither nest a reader nor hide its report."""
        dialog = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        dialog.dbstate = writable_import_state()
        dialog.uistate = Mock()
        nested = Mock()
        importer = Mock(return_value=None)
        attempts: list[bool] = []
        activity = activity_for(dialog.dbstate)

        def cb_nested(_journal: object) -> None:
            """Simulate an add-on reacting to the native activity journal."""
            if not attempts:
                attempts.append(dialog.do_import(nested, "other.ged"))

        handler = activity.connect("changed", cb_nested)
        self.addCleanup(activity.disconnect, handler)
        with patch("gramps.gui.dbloader.config") as settings:
            self.assertTrue(dialog.do_import(importer, "fictional.ged"))
        self.assertEqual(attempts, [False])
        nested.assert_not_called()
        importer.assert_called_once()
        settings.set.assert_called_once()
        (result,) = import_results_for(dialog.dbstate).entries
        self.assertEqual(result.return_kind, "none")
        dialog.uistate.progress.hide.assert_called_once()

    def test_import_rechecks_destination_and_file_after_callbacks(self) -> None:
        """Review, chooser closure and progress must not redirect a batch import."""
        for change in (
            "chooser",
            "review",
            "closure",
            "progress",
            "file",
            "revision",
            "read-only",
            "closed",
            "reopened",
            "counts",
            "activity",
            "late file",
        ):
            with self.subTest(change=change), TemporaryDirectory() as directory:
                state = writable_import_state()
                original = cast(Mock, state.db)
                dialog = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
                dialog.dbstate = state
                dialog.uistate = Mock()
                source = Path(directory) / "Fictional.ged"
                source.write_bytes(b"0 HEAD\n0 TRLR\n")
                identity = import_file_identity(str(source))
                self.assertIsNotNone(identity)
                importer = Mock(return_value=None)
                plugin = ImportPlugin("GEDCOM", "Fictional import", importer, "ged")
                chooser = Mock()
                chooser.get_filename.return_value = str(source)
                selector = Mock()
                selector.get_value.return_value = "ged"
                selector.get_plugin.return_value = plugin
                completion = Mock()
                history = import_results_for(state)

                def cb_change(stage: str) -> None:
                    """Model a change made by a callback instead of by the importer."""
                    if change == stage:
                        state.db = writable_import_state().db
                    elif stage == "activity" and change == "late file":
                        source.write_bytes(b"file swapped on activity")
                    elif stage == "progress":
                        if change == "file":
                            source.write_bytes(b"changed after review")
                        elif change == "revision":
                            original.has_changed += 1
                        elif change == "read-only":
                            original.readonly = True
                        elif change == "closed":
                            original.is_open.return_value = False
                        elif change == "reopened":
                            state.signal_change()

                def cb_review(*_args: object) -> dbloader.ImportFileIdentity | None:
                    """Approve the original file while the review dialog owns focus."""
                    cb_change("review")
                    return identity

                def cb_choose() -> int:
                    """Select the file once and cancel any retry."""
                    if chooser.run.call_count > 1:
                        return Gtk.ResponseType.CANCEL
                    cb_change("chooser")
                    return Gtk.ResponseType.OK

                chooser.run.side_effect = cb_choose
                dialog.uistate.pulse_progressbar.side_effect = lambda _value: cb_change(
                    "progress"
                )
                original.get_number_of_people.side_effect = lambda: cb_change("counts")
                activity = activity_for(state)
                handler = activity.connect(
                    "changed", lambda _journal: cb_change("activity")
                )
                self.addCleanup(activity.disconnect, handler)
                with (
                    patch.object(
                        dialog, "close", side_effect=lambda: cb_change("closure")
                    ),
                    patch(
                        "gramps.gui.dbloader.review_importer_file",
                        side_effect=cb_review,
                    ),
                    patch("gramps.gui.dbloader.ErrorDialog") as error,
                    patch("gramps.gui.dbloader.config") as settings,
                ):
                    dialog.run_import_file_chooser(
                        chooser, Mock(), selector, completion
                    )
                importer.assert_not_called()
                completion.assert_not_called()
                settings.set.assert_not_called()
                error.assert_called_once()
                self.assertFalse(history.entries)
                if dialog.uistate.progress.show.called:
                    dialog.uistate.progress.hide.assert_called_once()
                    dialog.uistate.set_sensitive.assert_called_with(True)

    def test_destroyed_chooser_never_reopens_itself(self) -> None:
        """A GTK dialog destroyed during run returns NONE, not Cancel."""
        dialog = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        dialog.dbstate = writable_import_state()
        dialog.uistate = Mock()
        dialog.opened = False
        chooser = Mock()
        chooser.run.side_effect = [Gtk.ResponseType.NONE, Gtk.ResponseType.CANCEL]
        completion = Mock()
        with patch.object(dialog, "close") as close:
            dialog.run_import_file_chooser(chooser, Mock(), Mock(), completion)
        chooser.run.assert_called_once()
        chooser.get_filename.assert_not_called()
        completion.assert_not_called()
        close.assert_not_called()

    def test_database_login_reads_only_approved_fields(self) -> None:
        """Discard cancelled input, including when GTK has closed the modal."""
        for response in (
            Gtk.ResponseType.CANCEL,
            Gtk.ResponseType.DELETE_EVENT,
            Gtk.ResponseType.NONE,
            Gtk.ResponseType.OK,
        ):
            with self.subTest(response=response):
                login = GrampsLoginDialog.__new__(GrampsLoginDialog)
                login.window = Mock()
                login.window.run.return_value = response
                login.opened = response != Gtk.ResponseType.DELETE_EVENT
                login.username = Mock()
                login.password = Mock()
                login.username.get_text.return_value = "fictional"
                login.password.get_text.return_value = "example-only"
                with patch.object(login, "show"), patch.object(login, "close") as close:
                    result = login.run()
                if response == Gtk.ResponseType.OK:
                    self.assertEqual(result, ("fictional", "example-only"))
                else:
                    self.assertIsNone(result)
                    login.username.get_text.assert_not_called()
                    login.password.get_text.assert_not_called()
                login.password.set_text.assert_called_once_with("")
                self.assertEqual(close.call_count, int(login.opened))

    def test_review_identity_rejects_replaced_file_before_import(self) -> None:
        """A reviewed file replaced before execution never reaches the importer."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.ged"
            path.write_text("Fictional original")
            identity = import_file_identity(str(path))
            self.assertIsNotNone(identity)
            path.write_text("Fictional replacement data")
            dialog: Any = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
            dialog.uistate = Mock()
            dialog._begin_progress = Mock()
            importer = Mock()
            with patch("gramps.gui.dbloader.ErrorDialog") as error:
                dialog.do_import(importer, str(path), identity)
            importer.assert_not_called()
            dialog._begin_progress.assert_not_called()
            error.assert_called_once()

    def test_review_dialog_marks_unsupported_analysis_as_not_assessed(self) -> None:
        """An add-on without a safe analyzer is never presented as verified."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.custom"
            path.write_text("Fictional content")
            with patch("gramps.gui.dbloader.Gtk.MessageDialog") as dialog:
                dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
                self.assertIsNone(
                    review_import_file(
                        str(path), "Fictional add-on", "New tree", Mock()
                    )
                )
            detail = dialog.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("Fictional add-on", detail)
            self.assertIn("New tree", detail)
            scroller = dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                0
            ]
            text_view = scroller.get_child().get_child().get_children()[0]
            buffer = text_view.get_buffer()
            self.assertIn(
                "Not assessed",
                buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True),
            )
            dialog.return_value.destroy.assert_called_once()

    def test_importer_specific_unavailable_reason_precedes_scope_guidance(self) -> None:
        """Pro-Gen can retain uncertainty; GRDB explains its guidance-only route."""
        reasons = (
            (
                "Pro-Gen requires companion files and mapping chosen in the next step. "
                "The selected file alone cannot be assessed. Records and privacy "
                "cannot be confirmed.",
                "Records and privacy cannot be confirmed.",
            ),
            (
                "This version of Gramps cannot import GRDB files directly. Choose "
                "Import to view conversion guidance. No records will be imported.",
                "No records will be imported.",
            ),
        )
        for explanation, expected in reasons:
            with (
                self.subTest(explanation=explanation),
                TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "sample.import"
                path.write_text("Fictional content")
                with patch("gramps.gui.dbloader.Gtk.MessageDialog") as dialog:
                    dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
                    self.assertIsNone(
                        review_import_file(
                            str(path),
                            "Fictional importer",
                            "New tree",
                            Mock(),
                            analysis_unavailable_reason=explanation,
                        )
                    )
                scroller = dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                    0
                ]
                text_view = scroller.get_child().get_child().get_children()[0]
                buffer = text_view.get_buffer()
                rendered = buffer.get_text(
                    buffer.get_start_iter(), buffer.get_end_iter(), True
                )
                self.assertLess(
                    rendered.index("Not assessed"), rendered.index(explanation)
                )
                self.assertIn(expected, rendered)
                if "No records will be imported" in explanation:
                    self.assertNotIn("duplicate candidates", rendered)

    def test_importer_specific_unavailable_reason_is_bounded(self) -> None:
        """An optional add-on explanation cannot expand the review without limit."""
        assessment, sections = _run_import_analyser("unused", None, Mock(), "x" * 600)
        self.assertEqual(len(assessment.splitlines()[1]), 512)
        self.assertEqual(sections, {})

    def test_review_dialog_shows_scoped_analyzer_results(self) -> None:
        """Analyzer summaries reach the review without running an importer."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.gramps"
            path.write_bytes(b"fictional source bytes")
            analyzer = Mock()
            result = ImportAnalysis(
                "1.8.0",
                {
                    "records": ImportAnalysisCategory(
                        ImportAnalysisStatus.COMPLETE,
                        "People: 3; Families: 1",
                        scope="Primary record elements",
                    ),
                    "privacy": ImportAnalysisCategory(
                        ImportAnalysisStatus.NOT_ASSESSED,
                        "Privacy was not checked.",
                    ),
                },
            )
            with (
                patch("gramps.gui.dbloader.Gtk.MessageDialog") as dialog,
                patch(
                    "gramps.gui.dbloader._run_import_analyser_with_progress",
                    return_value=result,
                ) as run_analyzer,
            ):
                dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
                self.assertIsNone(
                    review_import_file(
                        str(path), "Fictional XML", "New tree", Mock(), analyzer
                    )
                )
            expected_identity = import_file_identity(str(path))
            if expected_identity is None:
                self.fail("The fixture import path must have a stable identity")
            self.assertEqual(
                run_analyzer.call_args.args[:2],
                (expected_identity.path, analyzer),
            )
            analyzer.assert_not_called()
            scroller = dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                0
            ]
            text_view = scroller.get_child().get_child().get_children()[0]
            buffer = text_view.get_buffer()
            body = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            self.assertIn("People: 3; Families: 1", body)
            self.assertIn("Privacy: Not assessed", body)

    def test_analysis_detail_limit_does_not_hide_later_categories(self) -> None:
        """Summaries and incomplete-scope guidance survive the detail cap."""
        first_fifty = ImportAnalysis(
            "1.8.0",
            {
                "records": ImportAnalysisCategory(
                    ImportAnalysisStatus.COMPLETE,
                    "Record checks complete.",
                    findings=tuple(f"Fictional finding {index}" for index in range(50)),
                ),
                "media_availability": ImportAnalysisCategory(
                    ImportAnalysisStatus.NOT_ASSESSED, "Media was not checked."
                ),
                "privacy": ImportAnalysisCategory(
                    ImportAnalysisStatus.NOT_ASSESSED, "Privacy was not checked."
                ),
            },
        )
        over_limit = ImportAnalysis(
            "1.8.0",
            {
                "records": ImportAnalysisCategory(
                    ImportAnalysisStatus.COMPLETE,
                    "Record checks complete.",
                    findings=tuple(f"Fictional finding {index}" for index in range(51)),
                ),
                "privacy": ImportAnalysisCategory(
                    ImportAnalysisStatus.INCOMPLETE,
                    "Privacy assessment incomplete.",
                    scope="Fictional supported record subset",
                    reason="Fictional unsupported record type.",
                ),
            },
        )
        for result in (first_fifty, over_limit):
            with self.subTest(findings=len(result.categories["records"].findings)):
                with patch(
                    "gramps.gui.dbloader._run_import_analyser_with_progress",
                    return_value=result,
                ):
                    body, sections = _run_import_analyser(
                        "fictional.ged", Mock(), Mock()
                    )
                self.assertEqual(sections, {})
                self.assertEqual(body.count("Finding:"), 50)
                if result is first_fifty:
                    self.assertIn("Media availability: Not assessed", body)
                    self.assertIn("Privacy: Not assessed", body)
                    self.assertNotIn("additional finding details were omitted", body)
                else:
                    self.assertIn("additional finding details were omitted", body)
                    self.assertIn("Privacy: Incomplete", body)
                    self.assertIn("Fictional unsupported record type", body)
                    self.assertIn("Fictional supported record subset", body)

    def test_review_groups_csv_findings_only_with_valid_section_metadata(self) -> None:
        """CSV details group by explicit metadata; malformed add-ons stay flat."""
        category = ImportAnalysisCategory(
            ImportAnalysisStatus.COMPLETE,
            "3 column headings assessed.",
            findings=("Surname", "Given name", "Date"),
            section_numbers=(1, 1, 2),
        )
        self.assertEqual(
            _group_import_findings(category),
            {1: ["Surname", "Given name"], 2: ["Date"]},
        )
        malformed = ImportAnalysisCategory(
            ImportAnalysisStatus.COMPLETE,
            "3 column headings assessed.",
            findings=("Surname", "Given name"),
            section_numbers=(1,),
        )
        self.assertIsNone(_group_import_findings(malformed))
        legacy_addon = ImportAnalysisCategory(
            ImportAnalysisStatus.COMPLETE,
            "Legacy finding.",
            findings=("Keep this in the flat review.",),
        )
        self.assertIsNone(_group_import_findings(legacy_addon))

    @unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_malformed_csv_assessment_keeps_review_and_cancel_available(self) -> None:
        """An invalid CSV result cannot prevent review or hide valid categories."""
        with TemporaryDirectory() as directory:
            filename = Path(directory, "fictional.other")
            filename.write_text("Fictional import data")
            plugin = Mock()
            plugin.get_extension.return_value = "ged"
            plugin.get_name.return_value = "Fictional GEDCOM importer"
            importer = plugin.get_import_function.return_value
            result = ImportAnalysis(
                "1.0",
                {
                    "column_mappings": cast(ImportAnalysisCategory, object()),
                    "privacy": ImportAnalysisCategory(
                        ImportAnalysisStatus.NOT_ASSESSED,
                        "Privacy was not checked.",
                    ),
                },
            )
            manager = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
            manager.dbstate = writable_import_state()
            manager.uistate = Mock(window=Gtk.Window())
            mock_method(self, manager, "check_errors", return_value=False)
            close = mock_method(self, manager, "close")
            chooser = Mock()
            chooser.run.side_effect = [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL]
            chooser.get_filename.return_value = str(filename)
            selector = Mock(
                get_value=Mock(return_value="ged"),
                get_plugin=Mock(return_value=plugin),
            )
            plugins = Mock()
            plugins.get_import_plugins.return_value = [plugin]

            try:
                with (
                    patch(
                        "gramps.gui.dbloader._run_import_analyser_with_progress",
                        return_value=result,
                    ),
                    patch("gramps.gui.dbloader.Gtk.MessageDialog") as dialog,
                    patch("gramps.gui.dbloader.ErrorDialog") as error,
                ):
                    dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
                    manager.run_import_file_chooser(chooser, plugins, selector, None)

                scroller = dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                    0
                ]
                text_view = scroller.get_child().get_child().get_children()[0]
                buffer = text_view.get_buffer()
                details = buffer.get_text(
                    buffer.get_start_iter(), buffer.get_end_iter(), True
                )
                self.assertIn("CSV columns: Not assessed", details)
                self.assertIn("Privacy: Not assessed", details)
                dialog.return_value.set_default_response.assert_called_once_with(
                    Gtk.ResponseType.CANCEL
                )
                self.assertEqual(chooser.run.call_count, 2)
                dialog.return_value.destroy.assert_called_once_with()
                importer.assert_not_called()
                error.assert_not_called()
                close.assert_called_once_with()
            finally:
                manager.uistate.window.destroy()

    def test_review_keeps_csv_summary_visible_and_moves_grouped_details(self) -> None:
        """CSV status stays in the summary while details go to the expander area."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.csv"
            path.write_bytes(b"Fictional CSV")
            result = ImportAnalysis(
                None,
                {
                    "column_mappings": ImportAnalysisCategory(
                        ImportAnalysisStatus.COMPLETE,
                        "3 column headings assessed.",
                        scope="Fictional review-time settings",
                        findings=("First", "Second", "Third"),
                        section_numbers=(1, 1, 2),
                    )
                },
            )
            with (
                patch("gramps.gui.dbloader.Gtk.MessageDialog") as dialog,
                patch(
                    "gramps.gui.dbloader._run_import_analyser_with_progress",
                    return_value=result,
                ),
                patch(
                    "gramps.gui.dbloader._append_csv_column_details"
                ) as append_details,
            ):
                dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
                self.assertIsNone(
                    review_import_file(
                        str(path), "Fictional CSV", "New tree", Mock(), Mock()
                    )
                )
            context = dialog.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("Format: Fictional CSV", context)
            scroller = dialog.return_value.get_message_area.return_value.pack_start.call_args.args[
                0
            ]
            text_view = scroller.get_child().get_child().get_children()[0]
            buffer = text_view.get_buffer()
            summary = buffer.get_text(
                buffer.get_start_iter(), buffer.get_end_iter(), True
            )
            self.assertIn("3 column headings assessed.", summary)
            self.assertIn("Fictional review-time settings", summary)
            self.assertNotIn("Finding: First", summary)
            self.assertEqual(
                append_details.call_args.args[:2],
                (dialog.return_value, {1: ["First", "Second"], 2: ["Third"]}),
            )
            self.assertIsInstance(append_details.call_args.args[2], Gtk.Box)

    def test_csv_expanders_are_collapsed_and_screen_reader_safe(self) -> None:
        """Each section uses plain selectable labels in keyboard-native expanders."""
        boxes = [Mock(), Mock(), Mock(), Mock(), Mock()]
        with (
            patch("gramps.gui.dbloader.Gtk.Box", side_effect=boxes),
            patch("gramps.gui.dbloader.Gtk.Expander") as expander,
            patch("gramps.gui.dbloader.Gtk.Label") as label,
            patch("gramps.gui.dbloader.Gtk.ScrolledWindow") as scroller,
        ):
            dialog = Mock()
            _append_csv_column_details(dialog, {1: ["<header>"], 2: ["Name"]})
        self.assertEqual(expander.call_count, 2)
        self.assertEqual(label.call_count, 2)
        self.assertEqual(
            label.call_args_list,
            [call(label="<header>"), call(label="Name")],
        )
        self.assertEqual(
            expander.return_value.set_expanded.call_args_list,
            [call(False), call(False)],
        )
        self.assertEqual(
            scroller.return_value.set_size_request.call_args.args, (-1, 180)
        )
        self.assertTrue(dialog.get_message_area().pack_start.called)

    @unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_long_assessment_is_copyable_scrollable_and_keeps_actions_visible(
        self,
    ) -> None:
        """Long Unicode findings scroll inside a bounded review area."""
        dialog = Gtk.MessageDialog(
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text="Review import",
        )
        cancel = dialog.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        import_button = dialog.add_button("_Import", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        body = "\n".join(
            [f"Finding {index}: fictional evidence 資料" for index in range(50)]
            + ["Privacy: Incomplete. Fictional scope remains visible 資料"]
        )

        scroller = _append_import_assessment(dialog, body, {1: ["Name 資料"]})
        dialog.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration()

        content = scroller.get_child().get_child()
        text_view, csv_details = content.get_children()
        buffer = text_view.get_buffer()
        rendered = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        adjustment = scroller.get_vadjustment()
        text_view.grab_focus()
        text_view.scroll_to_iter(buffer.get_end_iter(), 0.0, False, 0.0, 1.0)
        while Gtk.events_pending():
            Gtk.main_iteration()

        self.assertEqual(scroller.get_size_request()[1], 220)
        self.assertEqual(
            scroller.get_policy(),
            (Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC),
        )
        self.assertFalse(text_view.get_editable())
        self.assertTrue(text_view.get_can_focus())
        self.assertIn("Privacy: Incomplete", rendered)
        self.assertIn("資料", rendered)
        self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())
        self.assertTrue(cancel.get_visible())
        self.assertTrue(import_button.get_visible())
        self.assertTrue(cancel.get_receives_default())
        self.assertEqual(len(csv_details.get_children()), 1)
        dialog.destroy()


# -------------------------------------------------------------------------
# ImportAnalyzerDialogTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ImportAnalyzerDialogTest(unittest.TestCase):
    """Run the opt-in analysis worker without touching an importer or database."""

    def test_progress_dialog_returns_analysis_and_preserves_source(self) -> None:
        """A completed worker closes its progress dialog and leaves input bytes intact."""
        with TemporaryDirectory() as directory:
            filename = Path(directory) / "fixture.gramps"
            filename.write_bytes(b"Fictional analyzer input")
            parent = Gtk.Window()
            self.addCleanup(parent.destroy)
            expected = ImportAnalysis("1.8.0")

            def analyzer(source: Any, *, limits: Any, cancelled: Any) -> ImportAnalysis:
                """Read-only analyzer fixture with no Gramps destination."""
                self.assertEqual(source.read(), b"Fictional analyzer input")
                self.assertFalse(cancelled())
                return expected

            actual = _run_import_analyser_with_progress(str(filename), analyzer, parent)
            self.assertIs(actual, expected)
            self.assertEqual(filename.read_bytes(), b"Fictional analyzer input")


# -------------------------------------------------------------------------
# TreeSummaryTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class TreeSummaryTest(unittest.TestCase):
    """Use catalogue rows only; no filesystem scanning or tree opening is needed."""

    def setUp(self) -> None:
        """Construct only the summary surface with the original tree-model shape."""
        self.manager = DbManager.__new__(DbManager)
        self.manager.tree_summary = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.manager.tree_workspace_closed = False
        self.manager.tree_summary_model = None
        self.manager.tree_summary_signals = []
        self.manager.tree_summary_signal = 0
        self.manager.tree_copy_signal = 0
        self.manager.tree_import_results = ImportResults()
        self.manager.dbstate = SimpleNamespace(db=Mock(), is_open=lambda: False)
        self.model = Gtk.TreeStore(str, str, str, str, int, bool, str, str)
        self.manager.dblist = Gtk.TreeView(model=self.model)
        self.manager.selection = self.manager.dblist.get_selection()
        self.manager.selection.connect("changed", self.manager.cb_tree_summary)
        summary_patch = patch.object(
            self.manager,
            "get_dbdir_summary",
            side_effect=AssertionError("Unexpected database access"),
        )
        self.database_summary = summary_patch.start()
        self.addCleanup(summary_patch.stop)
        self.manager.cb_tree_model(self.manager.dblist)

    def tearDown(self) -> None:
        """Release model observers before destroying the native tree widget."""
        self.manager.cb_tree_workspace_destroy(self.manager.dblist)
        self.manager.dblist.destroy()
        self.manager.tree_summary.destroy()

    def summary_text(self) -> str:
        """Read literal native labels for state and escaping checks."""
        return "\n".join(
            child.get_text()
            for child in self.manager.tree_summary.get_children()
            if isinstance(child, Gtk.Label)
        )

    def append_revision(
        self,
        parent: Gtk.TreeIter,
        name: str,
        revision: str,
        archive_directory: str,
        archived_on: str,
    ) -> Gtk.TreeIter:
        """Append the existing archived-child row shape to the test model."""
        return self.model.append(
            parent,
            [name, revision, archive_directory, archived_on, 0, False, "", "SQLite"],
        )

    def select_row(self, model: Gtk.TreeStore, row: Gtk.TreeIter) -> None:
        """Expand an archived child before selecting it in the visible tree."""
        path = model.get_path(row)
        self.manager.dblist.expand_to_path(path)
        self.manager.selection.select_iter(row)

    def test_storage_actions_are_explicit_and_ignore_stale_results(self) -> None:
        """Never attach a completed check to another tree or a cancelled request."""
        first, second = [
            self.model.append(None, [name, name, "", "", 0, False, "", "SQLite"])
            for name in ("First", "Second")
        ]
        pending: Future[TreeCheck] = Future()
        worker = Mock()
        self.manager._tree_worker = worker
        worker.submit.return_value = pending
        self.select_row(self.model, first)
        worker.submit.assert_not_called()
        panel = next(
            item
            for item in self.manager.tree_summary.get_children()
            if isinstance(item, Gtk.Box)
        )
        _title, status, check, review = panel.get_children()
        self.assertTrue(check.get_use_underline())
        self.assertTrue(review.get_can_focus())
        self.manager.top = Mock()
        review.clicked()
        self.manager.top.response.assert_called_once_with(OPEN_READ_ONLY)
        check.clicked()
        cancel = worker.submit.call_args.args[-1]
        check.clicked()
        self.assertTrue(cancel.is_set())
        self.assertIn("cancelled", status.get_text())
        pending.set_result(TreeCheck.OK)
        self.assertNotIn("No storage errors", status.get_text())
        pending = Future()
        worker.submit.return_value = pending
        check.clicked()
        with patch("gramps.gui.dbman.GLib.idle_add") as idle:
            pending.set_result(TreeCheck.DAMAGED)
            callback, result = idle.call_args.args
        self.select_row(self.model, second)
        self.assertFalse(callback(result))
        self.assertIn("Second", self.summary_text())
        self.assertNotIn("storage error", self.summary_text())

    def test_storage_check_runs_in_worker_and_returns_to_gtk(self) -> None:
        """Exercise the real worker, SQLite and the GTK main loop on a new tree."""
        with TemporaryDirectory() as directory:
            (Path(directory) / "database.txt").write_text("sqlite", encoding="utf-8")
            tree = make_database("sqlite")
            tree.load(directory)
            tree.close()
            node = self.model.append(
                None, ["Storage", directory, "", "", 0, False, "", "SQLite"]
            )
            self.select_row(self.model, node)
            panel = next(
                item
                for item in self.manager.tree_summary.get_children()
                if isinstance(item, Gtk.Box)
            )
            _title, status, check, _review = panel.get_children()
            loop = GLib.MainLoop()
            check.clicked()
            status.connect("notify::label", lambda *_args: loop.quit())
            timeout = GLib.timeout_add_seconds(5, loop.quit)
            loop.run()
            if self.manager._tree_check_cancel is None:
                GLib.source_remove(timeout)
            self.assertIn("No storage errors", status.get_text())
            self.assertIn("backups were not checked", status.get_text())
            self.assertIsNone(self.manager._tree_check_cancel)

    def test_catalogue_reflows_and_preserves_manual_divider(self) -> None:
        """Reflow the same widgets without overriding an adjusted divider."""
        split = Gtk.Paned()
        self.addCleanup(split.destroy)
        allocation = Gdk.Rectangle()
        allocation.height = 600
        allocation.width = 500
        self.manager.cb_tree_layout(split, allocation)
        self.assertEqual(split.get_orientation(), Gtk.Orientation.VERTICAL)
        split.set_position(180)
        self.manager.cb_tree_layout(split, allocation)
        self.assertEqual(split.get_position(), 180)
        allocation.width = 2000
        self.manager.cb_tree_layout(split, allocation)
        self.assertEqual(split.get_orientation(), Gtk.Orientation.HORIZONTAL)

    def test_statuses_and_names_are_metadata_only(self) -> None:
        """Open/closed/unavailable/recovery trees display without being opened."""
        for icon, backend, expected in (
            ("document-open", "SQLite", "Open in this window"),
            ("", "SQLite", "Closed"),
            ("dialog-error", "SQLite", "Recovery required"),
            ("", UNAVAILABLE, "Database backend unavailable"),
        ):
            with self.subTest(icon=icon, backend=backend):
                self.model.clear()
                node = self.model.append(
                    None,
                    [
                        "<b>Literal name</b>",
                        "fictional/tree",
                        "",
                        "Yesterday",
                        0,
                        False,
                        icon,
                        backend,
                    ],
                )
                self.manager.selection.select_iter(node)
                self.manager.cb_tree_summary()
                text = self.summary_text()
                self.assertIn(expected, text)
                self.assertIn("<b>Literal name</b>", text)
                self.assertIn("fictional/tree", text)
        self.database_summary.assert_not_called()

    def test_empty_catalogue_guidance_is_distinct_from_loading_or_selection(
        self,
    ) -> None:
        """Only a loaded empty model gets setup guidance; the first tree restores selection prompt."""
        self.manager.cb_tree_summary()
        self.assertEqual(
            self.summary_text(),
            "No family trees are listed. Choose New tree to begin, Import tree "
            "to use a genealogy file, or Restore backup.",
        )
        self.database_summary.assert_not_called()

        with patch(
            "gramps.gui.dbman.find_revisions",
            side_effect=AssertionError("Empty-state guidance must not scan files"),
        ):
            self.model.append(
                None,
                [
                    "Fictional first tree",
                    "fictional/first-tree",
                    "",
                    "Today",
                    0,
                    False,
                    "",
                    "SQLite",
                ],
            )
            self.assertIn(
                "Select a family tree to see its location and status.",
                self.summary_text(),
            )
            self.assertNotIn("No family trees are listed", self.summary_text())

            self.model.clear()
            self.manager.cb_tree_summary()
            self.assertIn("No family trees are listed", self.summary_text())
            self.model.append(
                None,
                [
                    "Fictional first tree",
                    "fictional/first-tree",
                    "",
                    "Today",
                    0,
                    False,
                    "",
                    "SQLite",
                ],
            )
            self.assertIn(
                "Select a family tree to see its location and status.",
                self.summary_text(),
            )

        self.manager.dblist.set_model(None)
        self.manager.cb_tree_model(self.manager.dblist)
        self.assertIn(
            "Select a family tree to see its location and status.",
            self.summary_text(),
        )
        self.assertNotIn("No family trees are listed", self.summary_text())
        self.database_summary.assert_not_called()

    def test_model_replacement_disconnects_old_rename_notifications(self) -> None:
        """Conversion and new-tree lists cannot retain listeners on the old model."""
        old_signal = self.manager.tree_summary_signal
        new_model = Gtk.TreeStore(str, str, str, str, int, bool, str, str)
        self.manager.dblist.set_model(new_model)
        self.manager.cb_tree_model(self.manager.dblist)
        self.assertFalse(self.model.handler_is_connected(old_signal))
        node = new_model.append(
            None, ["New tree", "fictional/new", "", "Today", 0, False, "", "SQLite"]
        )
        self.manager.selection.select_iter(node)
        new_model.set_value(node, 0, "Renamed tree")
        self.assertIn("Renamed tree", self.summary_text())
        self.assertNotIn("New tree", self.summary_text())

    def test_backup_folder_is_config_only_not_tree_backup_verification(self) -> None:
        """Different trees show the configured path without probing backup files."""
        self.model.clear()
        nodes = [
            self.model.append(
                None,
                [
                    "Fictional tree one",
                    "fictional/tree-one",
                    "",
                    "Today",
                    0,
                    False,
                    "",
                    "SQLite",
                ],
            ),
            self.model.append(
                None,
                [
                    "Fictional tree two",
                    "fictional/tree-two",
                    "",
                    "Yesterday",
                    0,
                    False,
                    "",
                    "SQLite",
                ],
            ),
        ]
        with patch(
            "gramps.gui.dbman.config.get", return_value="fictional/shared-backups"
        ) as backup_setting:
            for node, expected_path in zip(
                nodes, ("fictional/tree-one", "fictional/tree-two")
            ):
                with self.subTest(path=expected_path):
                    self.manager.selection.unselect_all()
                    self.manager.selection.select_iter(node)
                    text = self.summary_text()
                    self.assertIn("Configured backup folder", text)
                    self.assertIn("fictional/shared-backups", text)
                    self.assertIn(
                        "Saved-copy history is available for the currently open tree in this "
                        "session. Use Restore backup to choose a copy of this tree.",
                        text,
                    )
                    self.assertIn(expected_path, text)
                    self.database_summary.assert_not_called()
        self.assertEqual(backup_setting.call_count, 2)
        backup_setting.assert_called_with("database.backup-path")

    def test_archived_revision_shows_revision_metadata_under_correct_labels(
        self,
    ) -> None:
        """Archive identifiers and timestamps are not presented as tree data."""
        parent = self.model.append(
            None,
            [
                "Fictional family tree",
                "fictional/tree",
                "",
                "Last live access",
                0,
                False,
                "",
                "SQLite",
            ],
        )
        revision = self.append_revision(
            parent,
            "Recovery point",
            "1.2",
            "fictional/tree",
            "Archive timestamp",
        )
        with (
            patch(
                "gramps.gui.dbman.config.get",
                side_effect=AssertionError("Archive summaries have no backup setting"),
            ),
            patch(
                "gramps.gui.dbman.find_revisions",
                side_effect=AssertionError("Summary must not invoke RCS"),
            ),
        ):
            self.select_row(self.model, revision)

        text = self.summary_text()
        self.assertIn("Archived revision", text)
        self.assertIn("Family tree\nFictional family tree", text)
        self.assertIn("Revision\n1.2", text)
        self.assertIn(
            "Archive location\n" + os.path.join("fictional/tree", "rev.gramps,v"),
            text,
        )
        self.assertIn("Archived on\nArchive timestamp", text)
        self.assertIn("Archived revision. Use Extract to create a separate copy.", text)
        self.assertNotIn("Last accessed", text)
        self.assertNotIn("Location", text)
        self.assertNotIn("Configured backup folder", text)
        self.database_summary.assert_not_called()

    def test_same_revision_names_remain_distinguishable_by_tree_and_archive(
        self,
    ) -> None:
        """Identical RCS comments keep the selected tree and storage path clear."""
        rows = []
        for tree_name, directory in (
            ("Fictional tree one", "fictional/one"),
            ("Fictional tree two", "fictional/two"),
        ):
            parent = self.model.append(
                None,
                [tree_name, directory, "", "Today", 0, False, "", "SQLite"],
            )
            rows.append(
                self.append_revision(
                    parent, "Imported backup", "1.2", directory, "Yesterday"
                )
            )

        for revision, tree_name, directory in zip(
            rows,
            ("Fictional tree one", "Fictional tree two"),
            ("fictional/one", "fictional/two"),
        ):
            with self.subTest(tree=tree_name):
                self.select_row(self.model, revision)
                text = self.summary_text()
                self.assertIn("Imported backup", text)
                self.assertIn("Family tree\n" + tree_name, text)
                self.assertIn("Revision\n1.2", text)
                self.assertIn(
                    "Archive location\n" + os.path.join(directory, "rev.gramps,v"),
                    text,
                )
                self.assertNotIn(
                    "Family tree\n"
                    + (
                        "Fictional tree two"
                        if tree_name == "Fictional tree one"
                        else "Fictional tree one"
                    ),
                    text,
                )
        self.database_summary.assert_not_called()

    def test_revision_and_parent_switch_and_model_replacement_refresh_context(
        self,
    ) -> None:
        """Parent renames and replacement models refresh metadata without RCS."""
        parent = self.model.append(
            None,
            [
                "Original tree",
                "fictional/original",
                "",
                "Today",
                0,
                False,
                "",
                "SQLite",
            ],
        )
        revision = self.append_revision(
            parent, "Recovery point", "1.2", "fictional/original", "Archived yesterday"
        )
        self.select_row(self.model, revision)
        self.assertIn("Family tree\nOriginal tree", self.summary_text())

        self.model.set_value(parent, 0, "Renamed tree")
        self.assertIn("Family tree\nRenamed tree", self.summary_text())
        self.assertNotIn("Family tree\nOriginal tree", self.summary_text())

        self.manager.selection.select_iter(parent)
        parent_text = self.summary_text()
        self.assertIn("Location\nfictional/original", parent_text)
        self.assertIn("Last opened\nNot recorded in recent history", parent_text)
        self.assertIn(
            "Saved-copy history is available for the currently open tree in this "
            "session. Use Restore backup to choose a copy of this tree.",
            parent_text,
        )
        self.assertNotIn("Revision\n", parent_text)

        replacement = Gtk.TreeStore(str, str, str, str, int, bool, str, str)
        new_parent = replacement.append(
            None,
            [
                "Replacement tree",
                "fictional/replacement",
                "",
                "Now",
                0,
                False,
                "",
                "SQLite",
            ],
        )
        new_revision = replacement.append(
            new_parent,
            [
                "Snapshot",
                "1.3",
                "fictional/replacement",
                "Archive time",
                0,
                False,
                "",
                "SQLite",
            ],
        )
        self.manager.dblist.set_model(replacement)
        self.manager.cb_tree_model(self.manager.dblist)
        self.select_row(replacement, new_revision)
        self.assertIn("Family tree\nReplacement tree", self.summary_text())
        self.assertIn("Revision\n1.3", self.summary_text())
        self.database_summary.assert_not_called()

    def test_destroyed_tree_does_not_read_invalid_selection(self) -> None:
        """GTK destruction cannot query a selection whose TreeView was released."""
        self.manager.cb_tree_workspace_destroy(self.manager.dblist)
        selection = Mock()
        self.manager.selection = selection
        self.manager.cb_tree_summary()
        self.manager.cb_tree_model(self.manager.dblist)
        selection.get_selected.assert_not_called()


# -------------------------------------------------------------------------
# DatabaseLockDisabledTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class DatabaseLockDisabledTest(unittest.TestCase):
    """Legacy database lock files never mark trees locked or block opening."""

    def setUp(self) -> None:
        """Create an isolated fictional tree containing a legacy lock file."""
        self.temporary = TemporaryDirectory()
        self.tree_path = Path(self.temporary.name, "fictional-tree")
        self.tree_path.mkdir()
        (self.tree_path / "name.txt").write_text(
            "José & North <Tree>\n", encoding="utf-8"
        )
        (self.tree_path / "lock").write_text("legacy-user@host", encoding="utf-8")

        self.manager = DbManager.__new__(DbManager)
        self.model = Gtk.TreeStore(str, str, str, str, int, bool, str, str)
        self.node = self.model.append(
            None,
            [
                "José & North <Tree>",
                str(self.tree_path),
                str(self.tree_path / "name.txt"),
                "Yesterday",
                0,
                False,
                "",
                "SQLite",
            ],
        )
        self.view = Gtk.TreeView(model=self.model)
        self.manager.selection = self.view.get_selection()
        self.manager.selection.select_iter(self.node)
        self.manager.name_renderer = Mock()
        self.manager.top = Mock()
        self.manager.top.run.return_value = Gtk.ResponseType.OK
        mock_method(self, self.manager, "show")
        mock_method(self, self.manager, "close")
        mock_method(self, self.manager, "_DbManager__update_buttons")

    def tearDown(self) -> None:
        """Release GTK widgets and temporary fictional tree files."""
        self.view.destroy()
        self.temporary.cleanup()

    def test_legacy_lock_file_is_ignored_by_manager_status(self) -> None:
        """Legacy lock files do not report the tree as locked or emit a lock icon."""
        self.assertFalse(self.manager.is_locked(str(self.tree_path)))
        self.assertEqual(
            self.manager.icon_values(str(self.tree_path), None, False),
            (False, None),
        )

    def test_run_opens_selected_tree_without_break_lock_prompt(self) -> None:
        """Selecting a tree with a legacy lock file opens directly with no prompt."""
        with patch("gramps.gui.dbman.QuestionDialog") as question_dialog:
            selected = self.manager.run()

        self.assertEqual(selected, (str(self.tree_path), "José & North <Tree>"))
        question_dialog.assert_not_called()

    def test_read_only_response_loads_existing_tree_without_upgrade(self) -> None:
        """Preserve the manager return shape and enforce read-only on the adapter."""
        self.manager.top.run.return_value = OPEN_READ_ONLY
        directory, name = self.manager.run()
        self.assertTrue(self.manager.open_read_only)
        self.assertEqual(name, "José & North <Tree>")
        (self.tree_path / "database.txt").write_text("sqlite", encoding="utf-8")
        loader = DbLoader(Mock(is_open=Mock(return_value=False)), Mock())
        with patch.object(loader, "_warn"):
            self.assertFalse(loader.read_file(directory, read_only=True))
        loader.dbstate.no_database.assert_not_called()
        tree = make_database("sqlite")
        tree.load(directory)
        tree.close()
        self.assertTrue(loader.read_file(directory, read_only=True))
        opened = loader.dbstate.change_database.call_args.args[0]
        try:
            self.assertTrue(opened.readonly)
            self.assertEqual(opened.get_number_of_people(), 0)
        finally:
            opened.close()
        loader.uistate.progress.hide.assert_called_once()


# -------------------------------------------------------------------------
# TreeRemovalRecoveryTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class TreeRemovalRecoveryTest(unittest.TestCase):
    """Retain a visible, confirmed recovery route after partial tree deletion."""

    def setUp(self) -> None:
        """Create an isolated fictional tree and a selected manager row."""
        self.temporary = TemporaryDirectory()
        self.addCleanup(config.set, "database.path", config.get("database.path"))
        config.set("database.path", self.temporary.name)
        self.tree_path = Path(self.temporary.name, "fictional-tree")
        self.tree_path.mkdir()
        self.name_file = self.tree_path / "name.txt"
        self.name_file.write_text("Fictional tree\n", encoding="utf-8")
        self.record_file = self.tree_path / "records.db"
        self.record_file.write_text("fictional records", encoding="utf-8")

        self.manager = DbManager.__new__(DbManager)
        self.manager.top = Gtk.Window()
        self.model = Gtk.TreeStore(str, str, str, str, int, bool, str, str)
        self.node = self.model.append(
            None,
            [
                "Fictional tree",
                str(self.tree_path),
                str(self.name_file),
                "Today",
                1,
                False,
                "",
                "SQLite",
            ],
        )
        self.view = Gtk.TreeView(model=self.model)
        self.manager.dblist = self.view
        self.manager.selection = self.view.get_selection()
        self.manager.selection.select_iter(self.node)
        self.manager.model = self.model
        self.manager.data_to_delete = list(self.model[self.model.get_path(self.node)])
        self.manager.active = "fictional-other-tree"
        self.manager.incomplete_tree_removals = {}
        self.manager.removal_identities = {}
        self.manager.current_names = [tuple(self.manager.data_to_delete)]
        self.manager.dbstate = Mock(is_open=Mock(return_value=False))
        mock_method(
            self, self.manager, "get_backend_name_from_dbid", return_value="SQLite"
        )
        mock_method(self, self.manager, "_DbManager__update_buttons")
        self.select_default = mock_method(self, self.manager, "_select_default")
        self.populate = mock_method(
            self, self.manager, "_DbManager__populate", side_effect=self.rebuild_model
        )
        self.target = TreeRemoval.capture(self.tree_path)
        self.manager.viewmanager = Mock()
        self.manager.viewmanager.confirm_tree_change.return_value = False
        self.manager.uistate = Mock()

    def tearDown(self) -> None:
        """Destroy GTK widgets and remove the fictional filesystem fixture."""
        self.manager.top.destroy()
        self.view.destroy()
        self.temporary.cleanup()

    def rebuild_model(self) -> None:
        """Rebuild from the surviving name file and append recovery status rows."""
        if self.name_file.is_file():
            self.manager.current_names = [
                (
                    "Fictional tree",
                    str(self.tree_path),
                    str(self.name_file),
                    "Today",
                    1,
                    False,
                    "",
                    "SQLite",
                )
            ]
        else:
            self.manager.current_names = []
        with patch("gramps.gui.dbman.find_revisions", return_value=[]):
            DbManager._populate_model(self.manager)

    def delete_db(self) -> None:
        """Confirm the original selection, not a re-read of the current row."""
        getattr(self.manager, "_DbManager__really_delete_db")(
            self.target, "Fictional tree"
        )

    def test_renamed_while_confirming_keeps_tree_and_recents(self) -> None:
        """The original confirmation cannot authorise removing a replacement."""
        with patch("gramps.gui.dbman.QuestionDialog") as question:
            getattr(self.manager, "_DbManager__remove_db")(Gtk.Button())
        self.name_file.write_text("Different tree", encoding="utf-8")
        with (
            patch("gramps.gui.dbman.ErrorDialog") as error,
            patch("gramps.gui.dbman.remove_filename") as remove_recent,
        ):
            question.call_args.args[3]()
        error.assert_called_once()
        remove_recent.assert_not_called()
        self.assertTrue(self.record_file.exists())
        self.assertFalse(self.manager.incomplete_tree_removals)

    def test_unidentified_directory_cannot_be_removed(self) -> None:
        """A missing catalogue marker is not permission to remove unrelated files."""
        self.name_file.unlink()
        unknown = TreeRemoval.capture(self.tree_path)
        with self.assertRaises(OSError):
            unknown.remove()
        self.assertTrue(self.record_file.exists())

    def test_replaced_archive_cannot_receive_confirmed_removal(self) -> None:
        """A changed revision file requires another explicit choice."""
        archive = self.tree_path / "rev.gramps,v"
        archive.write_bytes(b"fictional archive")
        child = self.model.append(
            self.node,
            ["First", "1.1", str(self.tree_path), "Today", 0, False, "", "SQLite"],
        )
        self.view.expand_all()
        self.manager.selection.select_iter(child)
        with (
            patch("gramps.gui.dbman.QuestionDialog") as question,
            patch(
                "gramps.gui.dbman.find_revisions",
                return_value=[("1.1", "Today", "First")],
            ),
            patch("gramps.gui.dbman.ErrorDialog") as error,
            patch("gramps.gui.dbman._run_rcs") as rcs,
        ):
            getattr(self.manager, "_DbManager__remove_db")(Gtk.Button())
            archive.write_bytes(b"changed fictional archive")
            question.call_args.args[3]()
        rcs.assert_not_called()
        error.assert_called_once()
        self.assertEqual(archive.read_bytes(), b"changed fictional archive")

    def test_first_unlink_failure_preserves_recent_entry_and_selection(self) -> None:
        """A failure before file changes remains visible and retry requires confirmation."""
        error = PermissionError("Access <denied> & locked")
        with (
            patch("gramps.gui.dbman.os.unlink", side_effect=error),
            patch("gramps.gui.dbman.remove_filename") as remove_recent,
            patch("gramps.gui.dbman._show_tree_deletion_result") as show_failure,
        ):
            self.delete_db()

        remove_recent.assert_not_called()
        self.assertEqual(len(self.manager.incomplete_tree_removals), 1)
        key = next(iter(self.manager.incomplete_tree_removals))
        self.assertEqual(
            self.manager.incomplete_tree_removals[key],
            ("Fictional tree", "Fictional tree", str(self.tree_path)),
        )
        failure_call = show_failure.call_args.args
        self.assertEqual(failure_call[0:2], ("Fictional tree", str(self.tree_path)))
        self.assertEqual(failure_call[3:], (error, self.manager.top))
        self.assertTrue(failure_call[2].startswith(str(self.tree_path)))
        selected = self.manager.selection.get_selected()[1]
        self.assertEqual(
            self.manager.model.get_value(selected, ICON_COL), "dialog-error"
        )
        self.assertEqual(
            Path(self.name_file).read_text(encoding="utf-8"), "Fictional tree\n"
        )

        with patch("gramps.gui.dbman.QuestionDialog") as question:
            getattr(self.manager, "_DbManager__remove_db")(Gtk.Button())
        self.assertIn("Continue removing files", question.call_args.args[0])
        self.assertIn("incomplete", question.call_args.args[1])
        self.assertEqual(question.call_args.args[2], "Retry removal")

    def test_missing_name_file_keeps_synthetic_removal_recovery_row(self) -> None:
        """A last-step failure can be resumed only on the same empty folder."""
        with (
            patch("gramps.gui.dbman.os.rmdir", side_effect=PermissionError("Locked")),
            patch("gramps.gui.dbman.remove_filename") as remove_recent,
            patch("gramps.gui.dbman._show_tree_deletion_result"),
        ):
            self.delete_db()

        self.assertFalse(self.name_file.exists())
        self.assertTrue(self.tree_path.is_dir())
        remove_recent.assert_not_called()
        node = self.manager.model.get_iter_first()
        self.assertEqual(self.manager.model.get_value(node, NAME_COL), "Fictional tree")
        self.assertEqual(
            self.manager.model.get_value(node, PATH_COL), str(self.tree_path)
        )
        self.assertEqual(self.manager.model.get_value(node, ICON_COL), "dialog-error")
        self.assertEqual(self.manager.model.get_value(node, BACKEND_COL), UNAVAILABLE)
        with (
            patch("gramps.gui.dbman.QuestionDialog") as question,
            patch("gramps.gui.dbman.remove_filename") as remove,
            patch("gramps.gui.dbman.check_if_recent", return_value=False),
        ):
            getattr(self.manager, "_DbManager__remove_db")(Gtk.Button())
            question.call_args.args[3]()
        remove.assert_called_once_with("Fictional tree")
        self.assertFalse(self.tree_path.exists())

    def test_nested_directories_are_deleted_before_recent_entry(self) -> None:
        """Confirmed removal cleans nested files without following symlinks."""
        nested = self.tree_path / "media" / "nested"
        nested.mkdir(parents=True)
        (nested / "fictional-media.bin").write_bytes(b"fictional")
        called_after_removal = []

        def remove_recent(name: str) -> None:
            called_after_removal.append(not self.tree_path.exists())
            self.assertEqual(name, "Fictional tree")

        with (
            patch(
                "gramps.gui.dbman.remove_filename", side_effect=remove_recent
            ) as remove,
            patch("gramps.gui.dbman.check_if_recent", return_value=False),
        ):
            self.delete_db()

        self.assertFalse(self.tree_path.exists())
        self.assertEqual(called_after_removal, [True])
        remove.assert_called_once_with("Fictional tree")
        self.select_default.assert_called_once_with()
        self.assertEqual(self.manager.incomplete_tree_removals, {})

    def test_tree_opened_during_confirmation_needs_close_consent(self) -> None:
        """Consult the live database even when the displayed selection is stale."""
        self.manager.dbstate.is_open.return_value = True
        self.manager.dbstate.db.get_save_path.return_value = str(self.tree_path)
        self.delete_db()
        self.manager.viewmanager.confirm_tree_change.assert_called_once_with(
            self.manager.top
        )
        self.assertTrue(self.record_file.exists())

    def test_cancelled_active_tree_close_does_not_start_removal(self) -> None:
        """Declining the existing close confirmation leaves tree and recents intact."""
        self.manager.active = str(self.tree_path)
        with patch("gramps.gui.dbman.remove_filename") as remove_recent:
            self.delete_db()

        self.manager.viewmanager.confirm_tree_change.assert_called_once_with(
            self.manager.top
        )
        self.manager.uistate.viewmanager.close_database.assert_not_called()
        self.populate.assert_not_called()
        remove_recent.assert_not_called()
        self.assertTrue(self.tree_path.exists())
        self.assertEqual(self.manager.incomplete_tree_removals, {})

    def test_recent_list_failure_after_tree_removal_is_reported_separately(
        self,
    ) -> None:
        """A stale recent entry is not described as an incomplete tree deletion."""
        with (
            patch("gramps.gui.dbman.remove_filename"),
            patch("gramps.gui.dbman.check_if_recent", return_value=True),
            patch("gramps.gui.dbman._show_tree_deletion_result") as show_result,
        ):
            self.delete_db()

        self.assertFalse(self.tree_path.exists())
        self.assertEqual(self.manager.incomplete_tree_removals, {})
        self.assertTrue(show_result.call_args.kwargs["tree_removed"])
        self.assertEqual(
            show_result.call_args.args[0:2], ("Fictional tree", str(self.tree_path))
        )

    def test_partial_removal_message_is_selectable_and_never_claims_rollback(
        self,
    ) -> None:
        """Failure details identify possible partial changes without false safety claims."""
        message = Mock()
        label = Mock()
        with (
            patch("gramps.gui.dbman.Gtk.MessageDialog", return_value=message),
            patch("gramps.gui.dbman.Gtk.Label", return_value=label) as gtk_label,
        ):
            _show_tree_deletion_result(
                "Fictional & <tree>",
                str(self.tree_path),
                str(self.record_file),
                PermissionError("Access denied & locked"),
                self.manager.top,
            )

        details = gtk_label.call_args.kwargs["label"]
        self.assertIn("Fictional & <tree>", details)
        self.assertIn(str(self.record_file), details)
        self.assertIn("Some files may already have been removed", details)
        self.assertIn("Remaining files have been left in place", details)
        self.assertNotIn("restored", details.lower())
        label.set_selectable.assert_called_once_with(True)
        message.run.assert_called_once_with()


# -------------------------------------------------------------------------
# SeparateTreeImportTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class SeparateTreeImportTest(unittest.TestCase):
    """A new-tree import must retain the current tree and clean up its own backend."""

    def setUp(self) -> None:
        """Provide an isolated catalogue and destination backend boundary."""
        self.directory = TemporaryDirectory()
        self.manager: Any = DbManager.__new__(DbManager)
        self.manager.top = Gtk.Window()
        self.manager.model = None
        self.manager.import_status = Gtk.Label()
        self.manager.tree_import_results = ImportResults()
        self.show_results = mock_method(self, self.manager, "cb_tree_import_results")
        self.manager.tree_import_active = False
        self.manager.uistate = Mock()
        self.manager.viewmanager = Mock()
        create_tree = patch.object(
            self.manager,
            "_create_new_db",
            return_value=(self.directory.name, "Restored copy"),
        )
        self.create_tree = create_tree.start()
        self.addCleanup(create_tree.stop)
        self.database = Mock()
        self.database.requires_login.return_value = False
        self.database.is_open.return_value = True
        self.database.readonly = False
        self.previous_import_path = config.get("paths.recent-import-dir")

    def tearDown(self) -> None:
        """Release fictional widgets and restore this process's import preference."""
        self.manager.top.destroy()
        self.manager.import_status.destroy()
        self.directory.cleanup()
        config.set("paths.recent-import-dir", self.previous_import_path)

    def test_separate_backend_retains_plugin_report_and_user_state(self) -> None:
        """Importer options receive the destination state, never the current tree."""
        report = Mock()
        report.info_text.return_value = "Fictional import report"
        importer = Mock(return_value=report)
        with (
            patch("gramps.gui.dbman.make_database", return_value=self.database),
            patch("gramps.gui.dbman.InfoDialog") as dialog,
        ):
            result = self.manager.import_tree_file("fictional.gramps", importer)
        self.assertEqual(result, self.directory.name)
        database, filename, user = importer.call_args.args
        self.assertIs(database, self.database)
        self.assertIs(user.dbstate.db, self.database)
        self.assertTrue(user.dbstate.open)
        self.database.set_prefixes.assert_called_once_with(
            *[
                config.get("preferences." + prefix)
                for prefix in (
                    "iprefix",
                    "oprefix",
                    "fprefix",
                    "sprefix",
                    "cprefix",
                    "pprefix",
                    "eprefix",
                    "rprefix",
                    "nprefix",
                    "tprefix",
                    "mprefix",
                )
            ]
        )
        self.assertEqual(filename, "fictional.gramps")
        dialog.assert_not_called()
        latest = self.manager.tree_import_results.entries[-1]
        self.assertEqual(latest.report, "Fictional import report")
        self.assertIs(latest.database, self.database)
        self.assertEqual(latest.destination_path, self.directory.name)
        self.show_results.assert_called_once_with()
        self.database.close.assert_called_once_with()
        self.manager.viewmanager.open_activate.assert_not_called()
        self.assertTrue(self.manager.top.get_sensitive())
        self.assertTrue(self.manager.top.get_deletable())

    def test_report_formatting_failure_retains_new_tree_as_report_error(self) -> None:
        """A failed report is not misreported as a failed import."""
        report = Mock()
        report.info_text.side_effect = ValueError("Fictional report formatting error")
        importer = Mock(return_value=report)
        with (
            patch("gramps.gui.dbman.make_database", return_value=self.database),
            patch("gramps.gui.dbman.ErrorDialog") as error,
            patch("gramps.gui.dbman.InfoDialog") as info,
        ):
            result = self.manager.import_tree_file("fictional.gramps", importer)

        self.assertEqual(result, self.directory.name)
        importer.assert_called_once()
        report.info_text.assert_called_once_with()
        self.assertIn(
            "report could not be formatted", self.manager.import_status.get_text()
        )
        self.assertNotIn("Import failed", self.manager.import_status.get_text())
        error.assert_called_once()
        self.assertEqual(error.call_args.args[0], "Import report unavailable")
        self.assertIn("Fictional report formatting error", error.call_args.args[1])
        latest = self.manager.tree_import_results.entries[-1]
        self.assertEqual(latest.report_error, "Fictional report formatting error")
        self.assertEqual(latest.destination_path, self.directory.name)
        info.assert_not_called()
        self.database.close.assert_called_once_with()
        self.assertTrue(self.manager.top.get_sensitive())

    def test_failure_closes_destination_and_retains_partial_tree(self) -> None:
        """Reported and raised failures never delete the separate import result."""
        partial = Path(self.directory.name, "partial.txt")
        partial.write_text("Fictional partial result")
        for reported in (False, True):
            self.database.close.reset_mock()

            def import_failure(database: Any, filename: str, user: Any) -> Any:
                """Exercise both importer failure contracts."""
                if reported:
                    user.notify_error(
                        "Fictional importer error", "Retain partial result"
                    )
                    return Mock(info_text=lambda: "Partial report")
                raise ValueError("Fictional import failure")

            with (
                patch("gramps.gui.dbman.make_database", return_value=self.database),
                patch("gramps.gui.dbman.ErrorDialog"),
                patch("gramps.gui.dbman.InfoDialog") as dialog,
            ):
                self.manager.import_tree_file("fixture.gramps", import_failure)
            self.database.close.assert_called_once_with()
            self.assertTrue(partial.is_file())
            self.assertTrue(self.manager.top.get_sensitive())
            self.assertIn("retained", self.manager.import_status.get_text())
            dialog.assert_not_called()

    def test_cancelled_login_creates_no_tree(self) -> None:
        """Cancellation before destination creation leaves the catalogue unchanged."""
        self.database.requires_login.return_value = True
        self.database.is_open.return_value = False
        importer = Mock()
        with (
            patch("gramps.gui.dbman.make_database", return_value=self.database),
            patch("gramps.gui.dbman.GrampsLoginDialog") as login,
        ):
            login.return_value.run.return_value = None
            self.assertIsNone(self.manager.import_tree_file("fixture.gramps", importer))
        self.create_tree.assert_not_called()
        importer.assert_not_called()

    def test_file_change_during_login_creates_no_tree(self) -> None:
        """The selected source is checked again immediately before destination creation."""
        filename = Path(self.directory.name, "fixture.gramps")
        filename.write_text("Fictional original")
        identity = import_file_identity(str(filename))

        def change_source_during_login() -> bool:
            """Replace the chosen source after the first identity check."""
            filename.write_text("Fictional replacement")
            return True

        self.database.requires_login.side_effect = change_source_during_login
        importer = Mock()
        with (
            patch("gramps.gui.dbman.make_database", return_value=self.database),
            patch("gramps.gui.dbman.GrampsLoginDialog") as login,
            patch("gramps.gui.dbman.ErrorDialog"),
        ):
            login.return_value.run.return_value = ("fictional", "secret")
            self.assertIsNone(
                self.manager.import_tree_file(
                    str(filename), importer, reviewed_file=identity
                )
            )
        self.create_tree.assert_not_called()
        importer.assert_not_called()

    def test_separate_import_stops_after_destination_setup_changes(self) -> None:
        """Do not import a substituted backup or write to an unavailable tree."""
        filename = Path(self.directory.name, "fictional.gramps")
        for change in ("load", "counts", "closed", "read-only"):
            with self.subTest(change=change):
                filename.write_bytes(b"reviewed backup")
                identity = import_file_identity(str(filename))
                self.assertIsNotNone(identity)
                self.database.reset_mock()
                self.database.readonly = False
                self.database.is_open.return_value = True
                importer = Mock(return_value=None)

                def cb_load(*_args: object) -> None:
                    """Change the file while loading the destination backend."""
                    if change == "load":
                        filename.write_bytes(b"replacement during load")

                def cb_count() -> int:
                    """Model a late callback as the before-counts are captured."""
                    if change == "counts":
                        filename.write_bytes(b"replacement during counts")
                    elif change == "closed":
                        self.database.is_open.return_value = False
                    elif change == "read-only":
                        self.database.readonly = True
                    return 0

                self.database.load.side_effect = cb_load
                self.database.get_number_of_people.side_effect = cb_count
                with (
                    patch("gramps.gui.dbman.make_database", return_value=self.database),
                    patch("gramps.gui.dbman.ErrorDialog") as error,
                ):
                    path = self.manager.import_tree_file(
                        str(filename), importer, reviewed_file=identity
                    )
                self.assertEqual(path, self.directory.name)
                importer.assert_not_called()
                error.assert_called_once()
                self.database.close.assert_called_once()
                self.assertFalse(self.manager.tree_import_active)
                self.assertTrue(self.manager.top.get_sensitive())
                self.assertTrue(self.manager.top.get_deletable())
                self.assertEqual(
                    config.get("paths.recent-import-dir"), self.previous_import_path
                )
                result = self.manager.tree_import_results.entries[-1]
                self.assertEqual(result.return_kind, "pending")
                self.assertIn("not started", result.copy_text())
                self.assertIn("retained", self.manager.import_status.get_text())

    def test_database_notifications_cannot_report_import_success(self) -> None:
        """Native database errors and repair advice override a returned report."""
        for method, dialog_name in (
            ("notify_db_error", "DBErrorDialog"),
            ("notify_db_repair", "RunDatabaseRepair"),
        ):
            with self.subTest(method=method):

                def import_problem(database: Any, filename: str, user: Any) -> Any:
                    """Return statistics after reporting a database problem."""
                    getattr(user, method)("Fictional database problem")
                    return Mock(info_text=lambda: "Partial statistics")

                with (
                    patch("gramps.gui.dbman.make_database", return_value=self.database),
                    patch("gramps.gui.user." + dialog_name) as native_dialog,
                    patch("gramps.gui.dbman.InfoDialog") as report,
                ):
                    self.manager.import_tree_file("fixture.gramps", import_problem)
                native_dialog.assert_called_once()
                report.assert_not_called()
                self.assertIn(
                    "reported a problem", self.manager.import_status.get_text()
                )

    def test_partial_load_attempts_cleanup_without_writing_metadata(self) -> None:
        """A backend can acquire resources before reporting an open database."""
        self.database.is_open.return_value = False
        self.database.load.side_effect = ValueError("Fictional incomplete schema")
        importer = Mock()
        with (
            patch("gramps.gui.dbman.make_database", return_value=self.database),
            patch("gramps.gui.dbman.ErrorDialog"),
        ):
            self.manager.import_tree_file("fixture.gramps", importer)
        self.database.close.assert_called_once_with(update=False)
        importer.assert_not_called()
        self.assertFalse(self.manager.tree_import_active)
        self.assertTrue(self.manager.top.get_sensitive())

    def test_chooser_cancel_and_explicit_format_preserve_native_options(self) -> None:
        """Cancelling creates nothing; an explicit importer overrides the suffix."""
        filename = Path(self.directory.name, "fixture.unknown")
        filename.write_text("Fictional import data")
        plugin = Mock()
        plugin.get_extension.return_value = "gramps"
        plugin.get_name.return_value = "Gramps XML"
        analyzer = Mock()
        plugin.get_import_analyser.return_value = analyzer
        self.manager.import_tree_file = Mock()
        with (
            patch("gramps.gui.dbman.Gtk.FileChooserDialog") as dialog,
            patch("gramps.gui.dbman.format_maker") as formats,
            patch("gramps.gui.dbman.GuiPluginManager.get_instance") as plugins,
            patch("gramps.gui.dbman.review_importer_file") as review,
        ):
            selected_plugin = Mock()
            selected_plugin.get_extension.return_value = "gramps"
            selected_plugin.get_name.return_value = "Fictional second importer"
            selected_plugin.get_import_analyser.return_value = Mock()
            selected_importer = selected_plugin.get_import_function.return_value
            plugins.return_value.get_import_plugins.return_value = [
                plugin,
                selected_plugin,
            ]
            formats.return_value = (
                Mock(),
                Mock(
                    get_value=lambda: "gramps",
                    get_plugin=lambda: selected_plugin,
                ),
            )
            dialog.return_value.run.return_value = Gtk.ResponseType.CANCEL
            self.manager.cb_import_tree(None, True)
            self.manager.import_tree_file.assert_not_called()
            dialog.return_value.run.return_value = Gtk.ResponseType.OK
            dialog.return_value.get_filename.return_value = str(filename)
            review.return_value = import_file_identity(str(filename))
            self.manager.cb_import_tree(None, True)
            self.manager.import_tree_file.assert_called_once_with(
                str(filename),
                selected_importer,
                reviewed_file=review.return_value,
                importer_name="Fictional second importer",
            )
            self.assertIs(review.call_args.args[1], selected_plugin)
            plugin.get_import_function.assert_not_called()

    def test_cancelled_import_review_returns_to_chooser_for_fresh_review(self) -> None:
        """A declined or invalidated review leaves the chooser ready to retry."""
        first = Path(self.directory.name, "first.unknown")
        second = Path(self.directory.name, "second.unknown")
        first.write_text("Fictional first file")
        second.write_text("Fictional replacement file")
        first_identity = import_file_identity(str(first))
        second_identity = import_file_identity(str(second))
        plugin = Mock()
        plugin.get_extension.return_value = "gramps"
        importer = plugin.get_import_function.return_value
        manager = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        manager.dbstate = writable_import_state()
        manager.uistate = Mock(window=self.manager.top)
        mock_method(self, manager, "check_errors", return_value=False)
        close = mock_method(self, manager, "close")
        do_import = mock_method(self, manager, "do_import")
        manager.opened = True
        manager.import_info = "Fictional completion report"
        chooser = Mock()
        chooser.run.side_effect = [Gtk.ResponseType.OK, Gtk.ResponseType.OK]
        chooser.get_filename.side_effect = [str(first), str(second)]
        selector = Mock(
            get_value=Mock(return_value="gramps"), get_plugin=Mock(return_value=None)
        )
        plugins = Mock()
        plugins.get_import_plugins.return_value = [plugin]
        callback = Mock()

        with (
            patch(
                "gramps.gui.dbloader.review_importer_file",
                side_effect=[None, second_identity],
            ) as review,
            patch("gramps.gui.dbloader.config") as preferences,
            patch("gramps.gui.dbloader.ErrorDialog") as error,
        ):
            manager.run_import_file_chooser(chooser, plugins, selector, callback)

        self.assertEqual(chooser.run.call_count, 2)
        self.assertEqual(
            [call.args[0] for call in review.call_args_list], [str(first), str(second)]
        )
        self.assertIs(review.call_args_list[0].args[1], plugin)
        self.assertEqual(
            do_import.call_args.args,
            (importer, str(second), second_identity),
        )
        close.assert_called_once_with()
        callback.assert_called_once_with(manager.import_info)
        preferences.set.assert_not_called()
        error.assert_not_called()
        self.assertIsNotNone(first_identity)

    def test_cancelled_review_does_not_try_another_matching_importer(self) -> None:
        """Declining one plugin's review returns to the chooser, not plugin scan."""
        filename = Path(self.directory.name, "shared.gramps")
        filename.write_text("Fictional import file")
        plugins = [Mock(), Mock()]
        for plugin in plugins:
            plugin.get_extension.return_value = "gramps"
        manager = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        manager.dbstate = writable_import_state()
        manager.uistate = Mock(window=self.manager.top)
        mock_method(self, manager, "check_errors", return_value=False)
        close = mock_method(self, manager, "close")
        do_import = mock_method(self, manager, "do_import")
        manager.opened = True
        chooser = Mock()
        chooser.run.side_effect = [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL]
        chooser.get_filename.return_value = str(filename)
        selector = Mock(
            get_value=Mock(return_value="gramps"), get_plugin=Mock(return_value=None)
        )
        plugin_manager = Mock()
        plugin_manager.get_import_plugins.return_value = plugins

        with (
            patch(
                "gramps.gui.dbloader.review_importer_file", return_value=None
            ) as review,
            patch("gramps.gui.dbloader.ErrorDialog") as error,
        ):
            manager.run_import_file_chooser(chooser, plugin_manager, selector, None)

        self.assertEqual(chooser.run.call_count, 2)
        review.assert_called_once()
        self.assertIs(review.call_args.args[1], plugins[0])
        do_import.assert_not_called()
        close.assert_called_once_with()
        error.assert_not_called()

    def test_explicitly_selected_importer_identity_wins_for_shared_extension(
        self,
    ) -> None:
        """The named plugin supplies both the review and import implementation."""
        filename = Path(self.directory.name, "selected.other")
        filename.write_text("Fictional import file")
        first, selected = Mock(), Mock()
        first.get_extension.return_value = selected.get_extension.return_value = "ged"
        first_importer = first.get_import_function.return_value
        selected_importer = selected.get_import_function.return_value
        selected.get_name.return_value = "Fictional selected importer"
        identity = import_file_identity(str(filename))
        manager = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        manager.dbstate = writable_import_state()
        manager.uistate = Mock(window=self.manager.top)
        mock_method(self, manager, "check_errors", return_value=False)
        mock_method(self, manager, "close")
        do_import = mock_method(self, manager, "do_import")
        manager.opened = True
        chooser = Mock()
        chooser.run.return_value = Gtk.ResponseType.OK
        chooser.get_filename.return_value = str(filename)
        selector = Mock(
            get_value=Mock(return_value="ged"),
            get_plugin=Mock(return_value=selected),
        )
        plugin_manager = Mock()
        plugin_manager.get_import_plugins.return_value = [first, selected]

        with patch(
            "gramps.gui.dbloader.review_importer_file", return_value=identity
        ) as review:
            manager.run_import_file_chooser(chooser, plugin_manager, selector, None)

        review.assert_called_once_with(
            str(filename), selected, "Fictional tree", manager.uistate.window
        )
        target = do_import.call_args.kwargs["target"]
        self.assertIs(target.database, manager.dbstate.db)
        do_import.assert_called_once_with(
            selected_importer,
            str(filename),
            identity,
            importer_name="Fictional selected importer",
            target=target,
        )
        first.get_import_function.assert_not_called()
        self.assertIsNot(first_importer, selected_importer)

    def test_cancel_import_review_then_cancel_chooser_closes_without_import(
        self,
    ) -> None:
        """Review dismissal returns to the chooser, whose Cancel closes normally."""
        filename = Path(self.directory.name, "cancelled.gramps")
        filename.write_text("Fictional import file")
        plugin = Mock()
        plugin.get_extension.return_value = "gramps"
        manager = GrampsImportFileDialog.__new__(GrampsImportFileDialog)
        manager.dbstate = writable_import_state()
        manager.uistate = Mock(window=self.manager.top)
        mock_method(self, manager, "check_errors", return_value=False)
        close = mock_method(self, manager, "close")
        do_import = mock_method(self, manager, "do_import")
        manager.opened = True
        chooser = Mock()
        chooser.run.side_effect = [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL]
        chooser.get_filename.return_value = str(filename)
        selector = Mock(
            get_value=Mock(return_value="gramps"), get_plugin=Mock(return_value=None)
        )
        plugins = Mock()
        plugins.get_import_plugins.return_value = [plugin]

        with patch(
            "gramps.gui.dbloader.review_importer_file", return_value=None
        ) as review:
            manager.run_import_file_chooser(chooser, plugins, selector, None)

        self.assertEqual(chooser.run.call_count, 2)
        review.assert_called_once()
        close.assert_called_once_with()
        do_import.assert_not_called()

    def test_no_importer_report_is_not_claimed_as_verified_success(self) -> None:
        """Legacy add-ons returning no statistics get a qualified result."""
        with patch("gramps.gui.dbman.make_database", return_value=self.database):
            self.manager.import_tree_file("fixture.custom", Mock(return_value=None))
        self.assertIn(
            "without a completion report", self.manager.import_status.get_text()
        )
        self.database.close.assert_called_once_with()

    def test_close_failure_restores_controls_without_success_claim(self) -> None:
        """A backend-close error leaves recovery information and usable controls."""
        self.database.close.side_effect = OSError("Fictional close error")
        with (
            patch("gramps.gui.dbman.make_database", return_value=self.database),
            patch("gramps.gui.dbman.ErrorDialog") as error,
        ):
            self.manager.import_tree_file("fixture.gramps", Mock(return_value=None))
        self.assertIn("recovery status", self.manager.import_status.get_text())
        self.assertFalse(self.manager.tree_import_active)
        self.assertTrue(self.manager.top.get_sensitive())
        error.assert_called_once()


class TreeRepairRecoveryTest(unittest.TestCase):
    """Repair never deletes tree files and reports every real outcome."""

    def setUp(self) -> None:
        """Create a fictional tree flagged dialog-error, with a usable backup."""
        self.temporary = TemporaryDirectory()
        self.tree_path = Path(self.temporary.name, "fictional-tree")
        self.tree_path.mkdir()
        self.name_file = self.tree_path / "name.txt"
        self.name_file.write_text("Fictional tree\n", encoding="utf-8")
        self.db_file = self.tree_path / "sqlite.db"
        self.db_file.write_text("fictional corrupted records", encoding="utf-8")
        self.backup_file = self.tree_path / "person.gbkp"
        self.backup_file.write_text("fictional backup", encoding="utf-8")
        self.rcs_file = self.tree_path / "rev.gramps,v"
        self.rcs_file.write_text("fictional rcs archive", encoding="utf-8")
        self.need_recover_file = self.tree_path / "need_recover"
        self.need_recover_file.write_text("", encoding="utf-8")

        self.manager = DbManager.__new__(DbManager)
        self.manager.top = Gtk.Window()
        self.model = Gtk.TreeStore(str, str, str, str, int, bool, str, str)
        self.node = self.model.append(
            None,
            [
                "Fictional tree",
                str(self.tree_path),
                str(self.name_file),
                "Today",
                1,
                False,
                "dialog-error",
                "SQLite",
            ],
        )
        self.view = Gtk.TreeView(model=self.model)
        self.manager.dblist = self.view
        self.manager.selection = self.view.get_selection()
        self.manager.selection.select_iter(self.node)
        self.manager.model = self.model
        self.manager.active = "fictional-other-tree"
        self.manager.incomplete_tree_removals = {}
        self.manager.current_names = [tuple(self.model[self.model.get_path(self.node)])]
        self.manager.dbstate = Mock(no_database=Mock())
        mock_method(
            self, self.manager, "get_backend_name_from_dbid", return_value="SQLite"
        )
        mock_method(self, self.manager, "_DbManager__update_buttons")
        self.populate = mock_method(
            self, self.manager, "_DbManager__populate", side_effect=self.rebuild_model
        )
        mock_method(self, self.manager, "_DbManager__start_cursor")
        mock_method(self, self.manager, "_DbManager__end_cursor")
        self.repair_db = getattr(self.manager, "_DbManager__repair_db")
        self.manager.user = Mock()
        self.manager.viewmanager = Mock()
        self.manager.viewmanager.confirm_tree_change.return_value = True
        self.manager.viewmanager.close_database.return_value = None
        for button_name in (
            "connect_btn",
            "rename_btn",
            "convert_btn",
            "info_btn",
            "rcs_btn",
            "repair_btn",
            "remove_btn",
            "new_btn",
        ):
            setattr(self.manager, button_name, Mock())

    def tearDown(self) -> None:
        """Destroy GTK widgets and remove the fictional filesystem fixture."""
        self.manager.top.destroy()
        self.view.destroy()
        self.temporary.cleanup()

    def rebuild_model(self) -> None:
        """Refresh the row from current disk state, as native __populate does."""
        icon = "dialog-error" if self.backup_file.is_file() else ""
        self.model.set_value(self.node, ICON_COL, icon)

    def tree_contents(self) -> set[str]:
        """Return every entry currently inside the tree folder, non-recursive."""
        return set(os.listdir(self.tree_path))

    def test_stop_at_warning_changes_nothing(self) -> None:
        """Declining the warning never touches a file or opens a backend."""
        before = self.tree_contents()
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database") as make_db,
        ):
            question.return_value.run.return_value = False
            self.repair_db(None)
        make_db.assert_called_once_with(get_dbid_from_path(str(self.tree_path)))
        self.manager.viewmanager.confirm_tree_change.assert_not_called()
        self.assertEqual(self.tree_contents(), before)

    def test_declined_tree_change_changes_nothing(self) -> None:
        """A declined tree-change confirmation stops before any file changes."""
        self.manager.active = str(self.tree_path)
        before = self.tree_contents()
        self.manager.viewmanager.confirm_tree_change.return_value = False
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database") as make_db,
        ):
            question.return_value.run.return_value = True
            self.repair_db(None)
        make_db.assert_called_once_with(get_dbid_from_path(str(self.tree_path)))
        self.manager.viewmanager.confirm_tree_change.assert_called_once_with(
            self.manager.top
        )
        self.manager.viewmanager.close_database.assert_not_called()
        self.assertEqual(self.tree_contents(), before)

    def test_stop_button_is_the_focused_default_response(self) -> None:
        """Enter at the warning cancels; Proceed is never the implicit default."""
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database"),
        ):
            dialog = question.return_value
            dialog.run.return_value = False
            self.repair_db(None)
        dialog.top.set_default_response.assert_called_once_with(-6)
        dialog.xml.get_object.assert_any_call("no")
        dialog.xml.get_object.return_value.grab_focus.assert_called_once_with()

    def test_backup_removed_after_warning_changes_nothing(self) -> None:
        """A precondition that changes during the dialogs cancels the repair."""
        self.manager.active = str(self.tree_path)
        before = self.tree_contents()

        def drop_backup(*_args: Any, **_kwargs: Any) -> bool:
            self.backup_file.unlink()
            return True

        self.manager.viewmanager.confirm_tree_change.side_effect = drop_backup
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database") as make_db,
        ):
            question.return_value.run.return_value = True
            self.repair_db(None)
        make_db.assert_called_once_with(get_dbid_from_path(str(self.tree_path)))
        self.assertEqual(self.tree_contents(), before - {"person.gbkp"})

    def test_unsupported_backend_leaves_every_file_untouched(self) -> None:
        """An unsupported backend is reported before any dialog or file change."""
        before = {
            name: (self.tree_path / name).read_bytes()
            for name in os.listdir(self.tree_path)
        }
        backend = Mock(spec=["load", "close"])
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database", return_value=backend) as make_db,
            patch("gramps.gui.dbman._show_repair_result") as show_result,
        ):
            self.repair_db(None)
        # The capability check runs before any destructive warning, unsaved-
        # changes prompt or close: none of them are ever reached.
        question.assert_not_called()
        self.manager.viewmanager.confirm_tree_change.assert_not_called()
        self.manager.viewmanager.close_database.assert_not_called()
        make_db.assert_called_once_with(get_dbid_from_path(str(self.tree_path)))
        backend.load.assert_not_called()
        after = {
            name: (self.tree_path / name).read_bytes()
            for name in os.listdir(self.tree_path)
        }
        self.assertEqual(after, before)
        show_result.assert_called_once()
        self.assertEqual(show_result.call_args.args[2], "unsupported")
        self.populate.assert_not_called()

    def test_successful_repair_quarantines_files_and_keeps_rcs_archive(self) -> None:
        """A capable backend moves replaced files instead of deleting them."""
        self.manager.active = str(self.tree_path)
        backend = Mock(spec=["load", "restore", "close"])
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database", return_value=backend) as make_db,
            patch("gramps.gui.dbman._show_repair_result") as show_result,
        ):
            question.return_value.run.return_value = True
            self.repair_db(None)
        self.manager.viewmanager.confirm_tree_change.assert_called_once_with(
            self.manager.top
        )
        self.manager.viewmanager.close_database.assert_called_once_with()
        self.assertEqual(make_db.call_count, 2)
        backend.load.assert_called_once_with(str(self.tree_path), None)
        backend.restore.assert_called_once_with()
        backend.close.assert_called_once_with(user=self.manager.user)
        self.assertFalse(self.db_file.exists())
        self.assertTrue(self.backup_file.exists())
        self.assertTrue(self.rcs_file.exists())
        self.assertFalse(self.need_recover_file.exists())
        quarantined = [
            entry
            for entry in self.tree_path.iterdir()
            if entry.is_dir() and entry.name.startswith("repair-quarantine-")
        ]
        self.assertEqual(len(quarantined), 1)
        self.assertEqual(
            (quarantined[0] / "sqlite.db").read_text(encoding="utf-8"),
            "fictional corrupted records",
        )
        self.assertEqual(show_result.call_args.args[2], "repaired")
        self.manager.dbstate.no_database.assert_called_once_with()

    def test_failed_restore_quarantines_and_reports_incomplete(self) -> None:
        """A raised restore() error is never silent and nothing is deleted."""
        backend = Mock(spec=["load", "restore", "close"])
        backend.restore.side_effect = RuntimeError("fictional rebuild failure")
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database", return_value=backend),
            patch("gramps.gui.dbman._show_repair_result") as show_result,
        ):
            question.return_value.run.return_value = True
            self.repair_db(None)
        backend.close.assert_called_once_with(user=self.manager.user)
        self.assertFalse(self.db_file.exists())
        self.assertTrue(self.need_recover_file.exists())
        quarantined = [
            entry
            for entry in self.tree_path.iterdir()
            if entry.is_dir() and entry.name.startswith("repair-quarantine-")
        ]
        self.assertEqual(len(quarantined), 1)
        show_result.assert_called_once()
        self.assertEqual(show_result.call_args.args[2], "incomplete")
        self.assertIsInstance(show_result.call_args.args[3], RuntimeError)
        self.assertEqual(show_result.call_args.kwargs["moved"], ["sqlite.db"])
        # The targeted tree was never the active one, so an unrelated open
        # tree's dbstate must not be touched.
        self.manager.dbstate.no_database.assert_not_called()

    def test_close_failure_after_successful_restore_is_logged_not_raised(self) -> None:
        """A backend.close() failure after a successful restore never crashes."""
        # Logged at WARNING, not ERROR: this failure is already reported to
        # the user via _show_repair_result, and the root logger's
        # GtkHandler would otherwise pop up its own bug-report dialog for
        # any ERROR-level record, duplicating the message with an
        # unrelated-looking crash prompt.
        backend = Mock(spec=["load", "restore", "close"])
        backend.close.side_effect = OSError("fictional close failure")
        with (
            patch("gramps.gui.dbman.QuestionDialog2") as question,
            patch("gramps.gui.dbman.make_database", return_value=backend),
            patch("gramps.gui.dbman._show_repair_result") as show_result,
            self.assertLogs(".DbManager", level="WARNING") as logs,
        ):
            question.return_value.run.return_value = True
            self.repair_db(None)
        self.assertTrue(
            any("could not close the rebuilt database" in m for m in logs.output)
        )
        self.assertTrue(all(record.levelno < logging.ERROR for record in logs.records))
        self.assertEqual(show_result.call_args.args[2], "repaired")
        self.assertFalse(self.need_recover_file.exists())
        self.manager.dbstate.no_database.assert_not_called()

    def test_ampersand_in_path_is_escaped_in_warning(self) -> None:
        """A tree path containing markup-special characters displays safely."""
        with TemporaryDirectory() as parent:
            tree_path = Path(parent, "Smith & Jones")
            tree_path.mkdir()
            (tree_path / "person.gbkp").write_text("fictional backup", encoding="utf-8")
            node = self.model.append(
                None,
                [
                    "Smith & Jones",
                    str(tree_path),
                    str(tree_path / "name.txt"),
                    "Today",
                    1,
                    False,
                    "dialog-error",
                    "SQLite",
                ],
            )
            self.manager.selection.select_iter(node)
            with (
                patch("gramps.gui.dbman.QuestionDialog2") as question,
                patch("gramps.gui.dbman.make_database"),
            ):
                question.return_value.run.return_value = False
                self.repair_db(None)
            message = question.call_args.args[1]
            self.assertIn("Smith &amp; Jones", message)
            self.assertNotIn("Smith & Jones", message)


if __name__ == "__main__":
    unittest.main()
