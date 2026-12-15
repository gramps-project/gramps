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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Verify export review, plugin routing and input checks in isolated trees."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
import io
import tarfile
from unittest.mock import Mock, patch
from weakref import ref

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import ConfigManager, config
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.lib import Date, Event, EventRef, EventType, Media, MediaRef, Person
from gramps.cli.user import User
from gramps.gen.plug._export import ExportPlugin
from gramps.gui.plug.export._exportassistant import ExportAssistant
from gramps.gui.plug.export._exportoptions import (
    WriterOptionBox,
    WriterOptionBoxWithCompression,
)
from gramps.gui.plug.export._exportreview import (
    CompanionFileCheck,
    ExportReview,
    format_guidance,
    media_availability,
    result_information,
)
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.export.exportcsv import CSVWriterOptionBox
from gramps.plugins.export.exportgedcom import GedcomOptionBox
from gramps.plugins.export.exportgedcom import export_data as export_gedcom
from gramps.plugins.export.exportxml import export_data as export_xml


# -------------------------------------------------------------------------
# ExportReviewTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ExportReviewTest(unittest.TestCase):
    """Use real GTK controls while isolating database, options and exporters."""

    def setUp(self) -> None:
        """Create disposable data and a native managed-window registry stub."""
        self.directory = TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.database.set_mediapath(self.directory.name)
        self.state = DbState()
        self.state.db = self.database
        self.ui = Mock()
        self.ui.get_active.return_value = None
        self.ui.window = Gtk.Window()
        self.ui.gwm.get_item_from_id.return_value = None
        self.ui.gwm.add_item.return_value = []
        self.ui.gwm.find_modal_window.return_value = None
        self.modern = config.get("interface.modern-workspace")
        config.set("interface.modern-workspace", True)
        self.widgets: list[Gtk.Widget] = []

    def tearDown(self) -> None:
        """Release all test windows and media without touching real profiles."""
        for widget in self.widgets:
            widget.destroy()
        self.ui.window.destroy()
        self.database.close()
        self.directory.cleanup()
        config.set("interface.modern-workspace", self.modern)

    def options(self, cls: type = WriterOptionBox) -> Any:
        """Build controls with isolated processing order and literal labels."""
        options = cls(None, self.state, self.ui)
        settings = ConfigManager(str(self.root / "export.ini"))
        settings.register(
            "export.proxy-order", deepcopy(config.get("export.proxy-order"))
        )
        options.set_config(settings)
        for name in (
            "filter_obj",
            "filter_note",
            "restrict_option",
            "reference_filter",
        ):
            model = Gtk.ListStore(str, object)
            model.append(["All <records> & names_with_underscores", None])
            if name in ("restrict_option", "reference_filter"):
                model[0][1] = 0
            combo = Gtk.ComboBox.new_with_model(model)
            combo.set_active(0)
            setattr(options, name, combo)
            self.widgets.append(combo)
        options.private_check = Gtk.CheckButton()
        self.widgets.append(options.private_check)
        return options

    def review(self, options: Any, module: str = "exportgedcom") -> ExportReview:
        """Create a production panel with a controlled exporter catalogue."""
        plugin = Mock()
        plugin.get_name.return_value = "GEDCOM"
        plugin.get_description.return_value = "Exchange <description>"
        plugin.get_module_name.return_value = module
        assistant = Mock()
        assistant.dbstate = self.state
        assistant.map_exporters = {0: plugin}
        assistant.get_selected_format_index.return_value = 0
        assistant.option_box_instance = options
        panel = ExportReview(assistant)
        self.widgets.append(panel)
        panel.refresh()
        return panel

    def test_summary_reads_live_controls_without_applying(self) -> None:
        """Stale cached values, custom names and proxy order cannot distort review."""
        options = self.options()
        options.private = False
        options.private_check.set_active(True)
        order = options.config.get("export.proxy-order")
        order.reverse()
        before = deepcopy(order)
        with (
            patch.object(options, "parse_options") as parse,
            patch.object(options, "get_filtered_database") as filtered,
        ):
            rows = options.get_review_summary()
            self.assertIn(("Private records", "Excluded"), rows)
            self.assertTrue(
                any("<records> & names_with_underscores" in value for _, value in rows)
            )
            self.review(options)
            parse.assert_not_called()
            filtered.assert_not_called()
        self.assertEqual(before, options.config.get("export.proxy-order"))
        self.assertEqual(len(rows), 5)
        options.filter_note.set_active(-1)
        self.assertIn(("Notes", "No selection"), options.get_review_summary())

    def test_compression_and_every_csv_switch(self) -> None:
        """Review covers format extras, including unavailable compression."""
        options = self.options(WriterOptionBoxWithCompression)
        options.use_compression_check = Gtk.CheckButton()
        self.widgets.append(options.use_compression_check)
        options.use_compression_check.set_active(True)
        with patch("gramps.gui.plug.export._exportoptions._gzip_ok", 0):
            self.assertEqual(
                options.get_review_summary()[-1], ("Compression", "Unavailable")
            )
        csv = self.options(CSVWriterOptionBox)
        for name in (
            "include_individuals",
            "include_marriages",
            "include_children",
            "include_places",
            "translate_headers",
        ):
            widget = Gtk.CheckButton(label=name)
            self.widgets.append(widget)
            setattr(csv, name + "_check", widget)
            widget.set_active(False)
        self.assertEqual(len(csv.get_review_summary()), 10)
        self.assertTrue(
            all(value == "No" for _, value in csv.get_review_summary()[-5:])
        )
        self.assertTrue(csv.include_individuals)

    def test_media_check_uses_selected_scope_and_never_fetches_urls(self) -> None:
        """Private media are filtered and local, missing and remote files differ."""
        (self.root / "readable.txt").write_text("fictional", encoding="utf-8")
        with DbTxn("Fictional media", self.database) as txn:
            for path, private in (
                ("readable.txt", False),
                ("missing.txt", False),
                ("https://example.invalid/image.jpg", False),
                ("private.txt", True),
            ):
                media = Media()
                media.set_path(path)
                media.set_privacy(private)
                self.database.add_media(media, txn)
        options = self.options()
        options.private_check.set_active(True)
        panel = self.review(options)
        panel.cb_check(panel.check_button)
        for _index in range(100):
            if not panel.source_id:
                break
            GLib.MainContext.default().iteration(False)
        self.assertFalse(panel.source_id)
        self.assertEqual(panel.counts, {"readable": 1, "unavailable": 1, "remote": 1})
        self.assertNotIn("private.txt", panel.detail_text.get_text())
        self.assertIn("Missing or unreadable", panel.detail_text.get_text())
        self.assertIn("not a verification", panel.check_result.get_text())
        self.assertEqual(self.database.get_number_of_media(), 4)

    def test_media_check_shows_bounded_progress_until_completion(self) -> None:
        """Progress uses completed media counts and is replaced by final status."""
        with DbTxn("Fictional large export", self.database) as txn:
            for index in range(17):
                media = Media()
                media.set_path(f"https://example.invalid/media-{index}.jpg")
                self.database.add_media(media, txn)
        panel = self.review(self.options())
        panel.cb_check(panel.check_button)
        if panel.source_id:
            GLib.source_remove(panel.source_id)
            panel.source_id = 0

        self.assertTrue(panel.cb_check_batch())
        self.assertIn(
            "Processed 16 media records; check still running.",
            panel.check_result.get_text(),
        )
        self.assertEqual(sum(panel.counts.values()), 16)
        self.assertTrue(panel.check_button.get_sensitive())
        self.assertEqual(panel.check_button.get_label(), "Stop check")
        self.assertFalse(panel.cb_check_batch())
        self.assertIn("Remote, not fetched: 17", panel.check_result.get_text())
        self.assertNotIn("check still running", panel.check_result.get_text())

        panel.check_database = Mock()
        panel.check_database.get_media_from_handle.side_effect = RuntimeError(
            "fictional failure"
        )
        panel.handles = iter(["fictional-media"])
        panel.check_result.set_text("Processed 17 media records; check still running.")
        self.assertFalse(panel.cb_check_batch())
        self.assertIn("stopped before completion", panel.check_result.get_text())
        self.assertNotIn("check still running", panel.check_result.get_text())

        panel.cb_check(panel.check_button)
        self.assertEqual(panel.counts, {"readable": 0, "remote": 0, "unavailable": 0})
        self.assertIn("Checking selected records", panel.check_result.get_text())
        self.assertNotIn("Processed 17", panel.check_result.get_text())
        self.assertEqual(self.database.get_number_of_media(), 17)

    def test_stop_media_check_discards_partial_results_and_can_restart(self) -> None:
        """Stopping after a batch prevents further reads and never shows completion."""
        options = self.options()
        filtered = Mock()
        filtered.iter_media_handles.side_effect = lambda: iter(range(40))
        media = Mock()
        media.get_path.return_value = "https://example.invalid/fictional.jpg"
        media.get_gramps_id.return_value = "M0001"
        filtered.get_media_from_handle.return_value = media
        for kind in (
            "people",
            "families",
            "events",
            "places",
            "sources",
            "citations",
            "repositories",
            "media",
            "notes",
            "tags",
            "dnatests",
            "dnamatches",
        ):
            getattr(filtered, "get_number_of_" + kind).return_value = 40
        panel = self.review(options)
        with (
            patch.object(options, "parse_options"),
            patch.object(options, "get_filtered_database", return_value=filtered),
            patch.object(GLib, "idle_add", return_value=4321),
            patch.object(GLib, "source_remove") as remove_source,
            patch(
                "gramps.gui.plug.export._exportreview.media_availability",
                return_value="remote",
            ),
        ):
            panel.cb_check(panel.check_button)
            self.assertFalse(panel.assistant.set_page_complete.call_args.args[1])
            self.assertEqual(panel.check_button.get_label(), "Stop check")
            self.assertTrue(panel.check_button.get_sensitive())
            self.assertTrue(panel.cb_check_batch())
            self.assertEqual(filtered.get_media_from_handle.call_count, 16)
            self.assertIn("Processed 16 media records", panel.check_result.get_text())

            panel.cb_stop_check(panel.check_button)
            stopped = "Check stopped. No complete media result is available."
            self.assertEqual(panel.check_result.get_text(), stopped)
            self.assertEqual(
                panel.counts, {"readable": 0, "remote": 0, "unavailable": 0}
            )
            self.assertIsNone(panel.check_database)
            self.assertEqual(filtered.get_media_from_handle.call_count, 16)
            self.assertTrue(panel.assistant.set_page_complete.call_args.args[1])
            self.assertTrue(panel.check_button.get_sensitive())
            self.assertEqual(
                panel.check_button.get_label(), "Check selected records and media"
            )
            remove_source.assert_called_once_with(4321)

            panel.cb_stop_check(panel.check_button)
            self.assertEqual(panel.check_result.get_text(), stopped)
            remove_source.assert_called_once_with(4321)

            panel.cb_check(panel.check_button)
            self.assertEqual(
                panel.counts, {"readable": 0, "remote": 0, "unavailable": 0}
            )
            self.assertIn("Checking selected records", panel.check_result.get_text())
            self.assertEqual(panel.check_button.get_label(), "Stop check")
            panel.cb_stop_check(panel.check_button)
            self.assertEqual(filtered.get_media_from_handle.call_count, 16)

    def test_cancel_refresh_and_unknown_addon(self) -> None:
        """Outstanding scans stop; unknown plugins retain their own preview."""
        panel = self.review(self.options())
        panel.cb_check(panel.check_button)
        self.assertTrue(panel.source_id)
        panel.refresh()
        self.assertFalse(panel.source_id)
        self.assertIsNone(panel.check_database)
        custom = self.review(object(), "third_party_export")
        self.assertFalse(custom.check_button.get_sensitive())
        self.assertIn(
            "Selected records and media have not been checked here",
            custom.check_result.get_text(),
        )
        self.assertIn(
            "Review any options or preview the exporter provides",
            custom.check_result.get_text(),
        )
        self.assertIsNotNone(custom.assistant.map_exporters)
        self.assertIsNone(custom.check_database)
        self.assertEqual(custom.counts, {})

    def test_failed_filter_and_media_scan(self) -> None:
        """Failures leave navigation available and never report complete coverage."""
        options = self.options()
        panel = self.review(options)
        with patch.object(
            options, "get_filtered_database", side_effect=ValueError("failure")
        ):
            panel.cb_check(panel.check_button)
        self.assertTrue(panel.check_button.get_sensitive())
        self.assertIn("could not be checked", panel.check_result.get_text())
        panel.handles = iter(["missing"])
        panel.check_database = self.database
        panel.cb_check_batch()
        self.assertIn("stopped before completion", panel.check_result.get_text())

    def test_result_explains_companion_media_and_recovery(self) -> None:
        """Describe portable output without claiming a verified restore."""
        output = self.root / "copy & export.ged"
        output.write_text("0 HEAD", encoding="utf-8")
        text = result_information(str(output), True, "exportgedcom")
        self.assertIn("6 bytes", text)
        self.assertIn(str(output), text)
        self.assertIn("verified media copies", text)
        self.assertIn("restore.gpkg", text)
        self.assertIn(
            "partial output", result_information(str(output), False, "exportpkg")
        )
        self.assertIn(
            "No further error details were provided",
            result_information(str(output), False, "exportpkg"),
        )
        self.assertIn(
            "café & <family>",
            result_information(str(output), False, "exportpkg", "café & <family>"),
        )
        self.assertIn(
            "could not be verified",
            result_information(str(self.root / "absent"), True, "exportxml"),
        )
        self.assertIn("own output", result_information("", True, "custom"))
        self.assertEqual(media_availability("https://example.invalid/a"), "remote")
        self.assertIn("Missing or unreadable", format_guidance("exportpkg")[1])

    def test_companion_check_is_selectable_cancellable_and_retryable(self) -> None:
        """The result action cancels safely and reports integrity, not restore."""
        gedcom = self.root / "tree & family.ged"
        gedcom.write_text("0 HEAD\n0 TRLR\n", encoding="utf-8")
        companion = self.root / "companion"
        companion.mkdir()
        (companion / "manifest.json").write_text("[]", encoding="utf-8")
        with tarfile.open(companion / "restore.gpkg", "w:gz") as archive:
            info = tarfile.TarInfo("data.gramps")
            info.size = 4
            archive.addfile(info, fileobj=io.BytesIO(b"data"))

        check = CompanionFileCheck()
        self.widgets.append(check)
        check.configure({"gedcom": str(gedcom), "companion": str(companion)}, True)
        self.assertTrue(check.get_visible())
        self.assertTrue(check.status.get_selectable())
        check.button.clicked()
        self.assertTrue(check.source_id)
        check.button.clicked()
        self.assertIn("cancelled", check.status.get_text().lower())
        self.assertNotIn("integrity checked", check.status.get_text())

        check.button.clicked()
        context = GLib.MainContext.default()
        for _index in range(500):
            if not check.source_id:
                break
            context.iteration(False)
        self.assertFalse(check.source_id)
        self.assertIn("File integrity checked", check.status.get_text())
        self.assertIn("restore was not tested", check.status.get_text())
        self.assertIn(str(companion / "restore.gpkg"), check.status.get_text())
        check.configure({}, False)
        self.assertFalse(check.get_visible())

    def exchange_options(self, cls: type) -> Any:
        """Exercise the actual processing-order controls without writing preferences."""
        options = cls(None, self.state, self.ui)
        options.prepare_exchange()
        with patch("gramps.gen.filters.CustomFilters") as filters:
            filters.get_filters.return_value = []
            widget = options.get_option_box()
        self.widgets.append(widget)
        return options

    def test_service_copy_is_local_filtered_and_non_replacing(self) -> None:
        """Send neither researcher details nor hidden records to either file."""
        original = deepcopy(config.get("export.proxy-order"))
        owner = self.database.get_researcher()
        owner.set_name("Fictional Submitter")
        owner.set_address("Imaginary Street")
        owner.set_email("fictional@example.invalid")
        owner.set_street("Untouched Street")
        before = owner.serialize()
        with DbTxn("Test service scope", self.database) as transaction:
            for name in ("Visible", "Private", "Living"):
                person = Person()
                person.get_primary_name().set_first_name("Fictional" + name)
                person.set_privacy(name == "Private")
                if name != "Living":
                    event = Event()
                    event.set_type(EventType(EventType.DEATH))
                    date = Date()
                    date.set_yr_mon_day(1879, 7, 23)
                    event.set_date_object(date)
                    self.database.add_event(event, transaction)
                    link = EventRef()
                    link.set_reference_handle(event.handle)
                    person.set_death_ref(link)
                self.database.add_person(person, transaction)
        user = User(callback=lambda *args, **kwargs: None, quiet=True)
        for cls, exporter, extension in (
            (GedcomOptionBox, export_gedcom, "ged"),
            (WriterOptionBoxWithCompression, export_xml, "gramps"),
        ):
            with self.subTest(extension=extension):
                options = self.exchange_options(cls)
                self.assertTrue(options.private_check.get_active())
                self.assertFalse(options.private_check.get_sensitive())
                self.assertEqual(options.restrict_option.get_active(), 3)
                self.assertEqual(options.reference_filter.get_active(), 1)
                if extension == "ged":
                    self.assertFalse(options.includes_media())
                output = self.root / ("local-only." + extension)
                self.assertTrue(exporter(self.database, str(output), user, options))
                if extension == "ged":
                    companion = Path(options.export_outputs["companion"])
                    self.assertIn("private", companion.name)
                    guidance = (companion / "README.txt").read_text(encoding="utf-8")
                    self.assertIn("Do not upload or share this folder", guidance)
                    self.assertNotIn("sharing the export", guidance)
                data = output.read_bytes()
                text = (
                    gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data
                ).decode("utf-8")
                self.assertIn("FictionalVisible", text)
                for excluded in (
                    "FictionalPrivate",
                    "FictionalLiving",
                    "Fictional Submitter",
                    "Imaginary Street",
                    "fictional@example.invalid",
                    "local-only.",
                    "restore.gpkg",
                    str(self.root),
                ):
                    self.assertNotIn(excluded, text)
                output.write_bytes(b"do not replace")
                with patch.object(user, "notify_error"):
                    self.assertFalse(
                        exporter(self.database, str(output), user, options)
                    )
                self.assertEqual(output.read_bytes(), b"do not replace")
                self.assertFalse(Path(str(output) + ".bak").exists())
                options.private_check.set_active(False)
                with self.assertRaises(OSError):
                    options.parse_options()
                    options.get_filtered_database(self.database)
        self.assertEqual(config.get("export.proxy-order"), original)
        self.assertEqual(owner.serialize(), before)

    def test_exchange_stale_and_absolute_media_refused(self) -> None:
        """Reject stale or unsafe output before publishing even an empty file."""
        options = self.exchange_options(WriterOptionBoxWithCompression)
        with DbTxn("New media", self.database) as transaction:
            media = Media()
            media.set_path(str(self.root / "fictional.jpg"))
            self.database.add_media(media, transaction)
            reference = MediaRef()
            reference.set_reference_handle(media.handle)
            person = Person()
            person.add_media_reference(reference)
            death = Event()
            death.set_type(EventType(EventType.DEATH))
            date = Date()
            date.set_yr_mon_day(1879, 7, 23)
            death.set_date_object(date)
            self.database.add_event(death, transaction)
            link = EventRef()
            link.set_reference_handle(death.handle)
            person.set_death_ref(link)
            self.database.add_person(person, transaction)
        with self.assertRaises(OSError):
            options.require_exchange_current()
        current = self.exchange_options(WriterOptionBoxWithCompression)
        destination = self.root / "unsafe.gramps"
        user = Mock()
        self.assertFalse(export_xml(self.database, str(destination), user, current))
        self.assertIn("relative media", user.notify_error.call_args.args[1])
        self.assertFalse(destination.exists())

    def test_gedcom_export_exposes_structured_companion_paths(self) -> None:
        """The result UI receives paths directly instead of parsing a message."""
        options = self.options(GedcomOptionBox)
        output = self.root / "structured.ged"
        user = User(callback=lambda *args, **kwargs: None, quiet=True)
        self.assertTrue(export_gedcom(self.database, str(output), user, options))
        self.assertEqual(options.export_outputs["gedcom"], str(output))
        companion = Path(options.export_outputs["companion"])
        self.assertTrue(companion.is_dir())
        self.assertIn(
            "sharing the export", (companion / "README.txt").read_text(encoding="utf-8")
        )
        self.assertEqual(
            options.export_outputs["manifest"], str(companion / "manifest.json")
        )
        self.assertEqual(
            options.export_outputs["recovery"], str(companion / "restore.gpkg")
        )

    def test_filter_order_invalidates_preview_and_stays_locked_for_service(
        self,
    ) -> None:
        """Keep the standard arrow controls distinct from the locked service order."""
        for exchange in (False, True):
            with self.subTest(exchange=exchange):
                options = WriterOptionBox(None, self.state, self.ui)
                options.prepare_exchange()
                options.exchange = exchange
                with patch("gramps.gen.filters.CustomFilters", None):
                    self.widgets.append(options.get_option_box())
                original = options.get_proxy_names()
                options.advanced_button.clicked()
                options.preview_dbase = self.database
                options.down_n[0].clicked()
                if exchange:
                    self.assertEqual(options.get_proxy_names(), original)
                else:
                    self.assertEqual(options.get_proxy_names()[:2], original[:2][::-1])
                    self.assertIsNone(options.preview_dbase)
                    options.up_n[1].clicked()
                    self.assertEqual(options.get_proxy_names(), original)
                    self.assertEqual(
                        options.up_n[1].get_accessible().get_name(), "Move filter up"
                    )
                    options.advanced_button.clicked()
                    self.assertFalse(options.up_n[1].get_visible())

    def test_export_never_writes_another_trees_preview(self) -> None:
        """Keep a calculated preview for display only, never as a writer's source."""
        with DbTxn("Fictional first tree", self.database) as transaction:
            self.database.add_person(Person(), transaction)
        options = self.options()
        options.parse_options()
        options.preview_button = Mock()
        options.preview_proxy_button = {
            name: Mock() for name in options.get_proxy_names()
        }
        with patch("gramps.gui.plug.export._exportoptions.Progress") as progress:
            progress.return_value.progress_cnt = 0
            options.preview(options.preview_button)
        self.assertEqual(options.preview_dbase.get_number_of_people(), 1)
        with TemporaryDirectory() as directory:
            other = SQLite()
            other.load(directory)
            try:
                self.state.db = other
                selected = options.get_filtered_database(other)
                self.assertEqual(selected.get_number_of_people(), 0)
                with patch("gramps.gui.plug.quick.run_quick_report_by_name") as show:
                    options.show_preview_data(Mock(proxy_name="person"))
                    show.assert_not_called()
                self.assertFalse(options.proxy_dbase)
            finally:
                self.state.db = self.database
                other.close()

    def test_export_rejects_an_equally_named_filter_change(self) -> None:
        """Renaming is not required for a change of selected filter to matter."""
        assistant = self.assistant(None)
        options = self.options()
        assistant.option_box_instance = options
        model = options.filter_obj.get_model()
        model.append([model[0][0], object()])
        with patch.object(
            assistant.chooser,
            "get_filename",
            return_value=str(self.root / "filtered.test"),
        ):
            assistant.set_current_page(assistant.pages["confirm"])
            self.assertIn("filtered.test", assistant.confirm.get_text())
            options.filter_obj.set_active(1)
            self.assertFalse(assistant.save())
            self.mock_exporter(assistant).assert_not_called()

    def test_changed_export_destination_requires_new_confirmation(self) -> None:
        """A chooser callback during the progress redraw cannot redirect a write."""
        for modern in (True, False):
            with self.subTest(modern=modern):
                assistant = self.assistant(None, modern)
                exporter = self.mock_exporter(assistant)
                original = str(self.root / "reviewed.test")
                replacement = str(self.root / "unreviewed.test")
                with (
                    patch.object(
                        assistant.chooser,
                        "get_current_folder",
                        return_value=str(self.root),
                    ),
                    patch.object(
                        assistant.chooser, "get_filename", return_value=original
                    ) as chooser,
                    patch.object(config, "set") as preference,
                ):
                    assistant.set_current_page(assistant.pages["confirm"])
                    assert assistant.confirm is not None
                    self.assertIn("reviewed.test", assistant.confirm.get_text())

                    def cb_selection_changed() -> bool:
                        """Deliver the delayed destination change on GTK's main thread."""
                        chooser.return_value = replacement
                        return GLib.SOURCE_REMOVE

                    GLib.idle_add(cb_selection_changed)
                    assistant.set_current_page(assistant.pages["summary"])
                    self.assertEqual(chooser.return_value, replacement)
                    exporter.assert_not_called()
                    preference.assert_not_called()
                    self.assertIn("changed", " ".join(assistant.export_diagnostics))
                    self.assertIn("before writing", assistant.labelsum.get_text())
                    self.assertTrue(assistant.review_again.get_visible())
                    self.assertTrue(assistant.review_again.get_can_focus())
                    assistant.review_again.clicked()
                    self.assertEqual(
                        assistant.get_current_page(), assistant.pages["confirm"]
                    )
                    self.assertIn("unreviewed.test", assistant.confirm.get_text())
                    self.assertTrue(assistant.save())
                    self.assertEqual(exporter.call_args.args[1], replacement)
                    self.assertFalse(assistant.save())
                    exporter.assert_called_once()

    def test_export_rechecks_tree_format_and_options(self) -> None:
        """Bind the file approval to this tree, revision, writer and option box."""
        for change in (
            "tree",
            "closed",
            "revision",
            "format",
            "options",
            "missing",
            "back",
        ):
            with self.subTest(change=change):
                assistant = self.assistant(None, second_exporter=True)
                original = str(self.root / "reviewed.test")
                with (
                    patch.object(
                        assistant.chooser,
                        "get_current_folder",
                        return_value=str(self.root),
                    ),
                    patch.object(
                        assistant.chooser, "get_filename", return_value=original
                    ),
                    patch.object(config, "set") as preference,
                ):
                    if change != "missing":
                        assistant.set_current_page(assistant.pages["confirm"])
                        assert assistant.confirm is not None
                        self.assertIn("reviewed.test", assistant.confirm.get_text())
                    if change == "tree":
                        assistant.dbstate = DbState()
                        with TemporaryDirectory() as directory:
                            replacement = SQLite()
                            replacement.load(directory)
                            try:
                                assistant.dbstate.db = replacement
                                self.assertFalse(assistant.save())
                            finally:
                                replacement.close()
                    elif change == "closed":
                        with patch.object(self.database, "is_open", return_value=False):
                            self.assertFalse(assistant.save())
                    elif change == "back":
                        assistant.set_current_page(assistant.pages["fileselect"])
                    elif change == "revision":
                        with DbTxn("Fictional revision", self.database) as transaction:
                            self.database.add_person(Person(), transaction)
                    elif change == "format":
                        other = 1 - assistant.get_selected_format_index()
                        assistant.format_buttons[other].set_active(True)
                    elif change == "options":
                        assistant.option_box_instance = object()
                    self.assertFalse(assistant.save())
                    preference.assert_not_called()
                    for plugin in assistant.map_exporters.values():
                        writer = plugin.get_export_function()
                        assert isinstance(writer, Mock)
                        writer.assert_not_called()

    def test_export_requires_a_valid_unchanged_file(self) -> None:
        """Check actual parents, missing filenames and newly occupied destinations."""
        assistant = self.assistant(None)
        writer = self.mock_exporter(assistant)
        destination = self.root / "Fictional & local.test"
        with (
            patch.object(assistant.chooser, "get_current_folder", return_value=None),
            patch.object(assistant.chooser, "get_filename") as chooser,
            patch.object(config, "set") as preference,
        ):
            for invalid in (
                None,
                "",
                "relative.test",
                str(self.root),
                str(self.root / "absent" / "file.test"),
            ):
                with self.subTest(invalid=invalid):
                    chooser.return_value = invalid
                    assistant.set_current_page(assistant.pages["confirm"])
                    self.assertFalse(assistant.save())
                    assistant.set_current_page(assistant.pages["fileselect"])
            chooser.return_value = str(destination)
            assistant.check_fileselect(assistant.chooser)
            self.assertTrue(assistant.get_page_complete(assistant.chooser))
            assistant.set_current_page(assistant.pages["confirm"])
            self.assertIn(destination.name, assistant.confirm.get_text())
            destination.write_bytes(b"new arrival")
            self.assertFalse(assistant.save())
            assistant.set_current_page(assistant.pages["fileselect"])
            assistant.set_current_page(assistant.pages["confirm"])
            self.assertIn("already exists", assistant.confirm.get_text())
            destination.write_bytes(b"changed since confirmation")
            self.assertFalse(assistant.save())
            self.assertEqual(destination.read_bytes(), b"changed since confirmation")
            writer.assert_not_called()
            preference.assert_not_called()

    def test_export_reports_only_the_invoked_destination(self) -> None:
        """A writer callback cannot redirect recovery, the result or a second save."""
        for modern in (True, False):
            with self.subTest(modern=modern):
                assistant = self.assistant(None, modern, second_exporter=True)
                assistant.format_buttons[0].set_active(True)
                writer = self.mock_exporter(assistant)
                destination = self.root / f"Fictional-{modern}.test"
                with (
                    patch.object(
                        assistant.chooser, "get_filename", return_value=str(destination)
                    ) as chooser,
                    patch.object(config, "set"),
                    patch(
                        "gramps.gui.plug.export._exportassistant.saved_copies_for"
                    ) as copies,
                ):
                    copies.return_value.remember.return_value = None, ""

                    def cb_write(
                        database: object, filename: str, user: object, options: object
                    ) -> bool:
                        """Simulate the event loop inside a third-party writer."""
                        self.assertIs(database, self.database)
                        self.assertEqual(filename, str(destination))
                        self.assertFalse(assistant.save())
                        Path(filename).write_bytes(b"fictional output")
                        chooser.return_value = str(self.root / "unreviewed.test")
                        assistant.format_buttons[1].set_active(True)
                        assistant.option_box_instance = Mock(
                            export_message="unreviewed"
                        )
                        return True

                    writer.side_effect = cb_write
                    assistant.set_current_page(assistant.pages["confirm"])
                    assistant.set_current_page(assistant.pages["summary"])
                    writer.assert_called_once()
                    label = assistant.result_details if modern else assistant.labelsum
                    self.assertIn(str(destination), label.get_text())
                    self.assertNotIn("unreviewed", label.get_text())
                    receipt = copies.return_value.remember.call_args.args
                    self.assertEqual(receipt[:2], (str(destination), "test_exporter"))
                    self.assertIsNone(receipt[-1])

    def test_service_export_rechecks_destination_and_privacy(self) -> None:
        """Neither a new path nor altered filter controls can reuse Apply."""
        for extension, box, module in (
            ("ged", GedcomOptionBox, "exportgedcom"),
            ("gramps", WriterOptionBoxWithCompression, "exportxml"),
        ):
            with self.subTest(extension=extension):
                writer = Mock(__module__=module, return_value=True)
                plugin = ExportPlugin(
                    "Service", "Local", writer, extension, ("Options", box)
                )
                with patch(
                    "gramps.gui.plug.export._exportassistant.GuiPluginManager.get_instance"
                ) as manager:
                    manager.return_value.get_export_plugins.return_value = [plugin]
                    assistant = ExportAssistant(self.state, self.ui)
                self.widgets.append(assistant)
                self.assertTrue(assistant.select_exchange_format(extension))
                options = self.exchange_options(box)
                assistant.option_box_instance = options
                with (
                    patch.object(
                        assistant.chooser,
                        "get_filename",
                        return_value=str(self.root / ("first." + extension)),
                    ) as chooser,
                    patch.object(config, "set") as preference,
                ):
                    assistant.set_current_page(assistant.pages["confirm"])
                    chooser.return_value = str(self.root / ("second." + extension))
                    assistant.set_current_page(assistant.pages["summary"])
                    self.assertIn("changed", assistant.result_details.get_text())
                    assistant.set_current_page(assistant.pages["confirm"])
                    options.private_check.set_active(False)
                    self.assertFalse(assistant.save())
                    writer.assert_not_called()
                    preference.assert_not_called()

    def choose_file(self, assistant: ExportAssistant, name: str) -> None:
        """Wait for GTK to load the test folder before advancing to confirmation."""
        expected = str(self.root / name)
        with patch.object(
            assistant, "suggest_filename", return_value=(str(self.root), name)
        ):
            assistant.set_current_page(assistant.pages["fileselect"])
        context = GLib.MainContext.default()
        deadline = GLib.get_monotonic_time() + 3 * GLib.USEC_PER_SEC
        while (
            assistant.chooser.get_filename() != expected
            and GLib.get_monotonic_time() < deadline
        ):
            if not context.iteration(False):
                GLib.usleep(1000)
        self.assertEqual(assistant.chooser.get_filename(), expected)
        assistant.check_fileselect(assistant.chooser)
        self.assertTrue(assistant.get_page_complete(assistant.chooser))

    def test_result_page_retains_exception_text_as_selectable_plain_text(self) -> None:
        """An unexpected exporter exception is visible without markup parsing."""
        assistant = self.assistant(None)
        self.choose_file(assistant, "cannot-write.ged")
        exporter = self.mock_exporter(assistant)
        diagnostic = "Cannot write family & <draft>.ged"
        exporter.side_effect = OSError(diagnostic)

        with patch.object(config, "set"):
            assistant.set_current_page(assistant.pages["confirm"])
            assistant.set_current_page(assistant.pages["summary"])

        self.assertIn(diagnostic, assistant.result_details.get_text())
        self.assertIn("partial output", assistant.result_details.get_text())
        self.assertTrue(assistant.result_details.get_selectable())
        self.assertFalse(assistant.result_details.get_use_markup())
        self.assertEqual(assistant.export_diagnostics, [diagnostic])

    def test_error_callback_is_preserved_and_each_retry_clears_old_details(
        self,
    ) -> None:
        """Callback dialogs remain native while result text belongs to this attempt."""
        assistant = self.assistant(None)
        self.choose_file(assistant, "callback-export.ged")
        exporter = self.mock_exporter(assistant)
        diagnostic = "Cannot write source & <evidence>.ged"

        def report_error(
            _database: Any, _filename: str, user: Any, _options: Any
        ) -> bool:
            """Use the existing exporter callback before returning failure."""
            user.notify_error("Exporter reported failure", diagnostic)
            return False

        exporter.side_effect = report_error
        with (
            patch.object(config, "set"),
            patch("gramps.gui.plug.export._exportassistant.ErrorDialog") as dialog,
        ):
            assistant.set_current_page(assistant.pages["confirm"])
            assistant.set_current_page(assistant.pages["summary"])

        self.assertEqual(
            dialog.call_args.args[:2], ("Exporter reported failure", diagnostic)
        )
        self.assertIn("Exporter reported failure", assistant.result_details.get_text())
        self.assertIn(diagnostic, assistant.result_details.get_text())

        exporter.side_effect = None
        exporter.return_value = False
        with patch.object(config, "set"):
            assistant.review_again.clicked()
            assistant.set_current_page(assistant.pages["summary"])
        failed_silently = assistant.result_details.get_text()
        self.assertIn("No further error details were provided", failed_silently)
        self.assertNotIn(diagnostic, failed_silently)

        exporter.return_value = True
        with patch.object(config, "set"):
            assistant.review_again.clicked()
            assistant.set_current_page(assistant.pages["summary"])
        self.assertFalse(assistant.review_again.get_visible())
        self.assertEqual(exporter.call_count, 3)
        successful = assistant.result_details.get_text()
        self.assertNotIn(diagnostic, successful)
        self.assertNotIn("No further error details were provided", successful)

    def mock_exporter(self, assistant: ExportAssistant) -> Mock:
        """Reject a real plug-in before simulating failures on the fixture."""
        exporter = assistant.map_exporters[0].get_export_function()
        if not isinstance(exporter, Mock):
            self.fail("Expected a test exporter")
        return exporter

    def assistant(
        self,
        options: type | None,
        modern: bool = True,
        second_exporter: bool = False,
    ) -> ExportAssistant:
        """Open the actual assistant using one harmless exporter."""
        config.set("interface.modern-workspace", modern)
        exporter = Mock(__module__="test_exporter", return_value=True)
        plugin = ExportPlugin(
            "Test export",
            "Test description",
            exporter,
            "test",
            ("Options", options) if options else None,
        )
        plugins = [plugin]
        if second_exporter:
            alternate = Mock(__module__="test_exporter", return_value=True)
            plugins.append(
                ExportPlugin(
                    "Alternate export",
                    "Alternate description",
                    alternate,
                    "alternate",
                    None,
                )
            )
        with patch(
            "gramps.gui.plug.export._exportassistant.GuiPluginManager.get_instance"
        ) as manager:
            manager.return_value.get_export_plugins.return_value = plugins
            assistant = ExportAssistant(self.state, self.ui)
        self.widgets.append(assistant)
        return assistant

    def test_exchange_selects_native_gedcom_not_zip_or_an_addon(self) -> None:
        """Select the intended exporter, retaining the normal privacy pages."""
        plugins = [
            ExportPlugin(name, name, Mock(__module__=module), extension)
            for name, module, extension in (
                ("Alternate", "addon.exportgedcom", "ged"),
                ("Bundle", "exportgedcom", "zip"),
                ("GEDCOM", "gramps.plugins.export.exportgedcom", "ged"),
                ("XML", "exportxml", "gramps"),
            )
        ]
        with patch(
            "gramps.gui.plug.export._exportassistant.GuiPluginManager.get_instance"
        ) as manager:
            manager.return_value.get_export_plugins.return_value = plugins
            assistant = ExportAssistant(self.state, self.ui)
        self.widgets.append(assistant)
        for extension, index in (("ged", 2), ("gramps", 3)):
            self.assertTrue(assistant.select_exchange_format(extension))
            self.assertEqual(assistant.get_selected_format_index(), index)
            self.assertEqual(assistant.get_current_page(), 0)
        self.assertFalse(assistant.select_exchange_format("zip"))
        self.assertEqual(assistant.get_selected_format_index(), 3)

    def test_exchange_assistant_builds_native_privacy_controls(self) -> None:
        """Keep the selected exporter and its disposable filter policy together."""
        plugins = [
            ExportPlugin(
                "GEDCOM", "Exchange", export_gedcom, "ged", ("Options", GedcomOptionBox)
            ),
            ExportPlugin(
                "XML",
                "Native",
                export_xml,
                "gramps",
                ("Options", WriterOptionBoxWithCompression),
            ),
        ]
        with (
            patch(
                "gramps.gui.plug.export._exportassistant.GuiPluginManager.get_instance"
            ) as manager,
            patch("gramps.gen.filters.CustomFilters") as filters,
        ):
            filters.get_filters.return_value = []
            manager.return_value.get_export_plugins.return_value = plugins
            assistant = ExportAssistant(self.state, self.ui)
            self.widgets.append(assistant)
            for extension, index in (("ged", 0), ("gramps", 1)):
                self.assertTrue(assistant.select_exchange_format(extension))
                assistant.create_options()
                options = assistant.option_box_instance
                self.assertTrue(options.exchange)
                self.assertFalse(assistant.format_buttons[1 - index].get_sensitive())
                self.assertEqual(options.restrict_option.get_active(), 3)
                self.assertFalse(options.private_check.get_sensitive())
                assistant.review.refresh()
                message = format_guidance(plugins[index].get_module_name(), True)[1]
                self.assertIn("not a backup", message)
                self.assertIn(".ged" if index == 0 else "relative media", message)

    def test_native_page_flow_and_classic_compatibility(self) -> None:
        """Modern review precedes destination; the original six-page path remains."""
        for modern in (True, False):
            assistant = self.assistant(None, modern)
            self.assertEqual(assistant.get_n_pages(), 7 if modern else 6)
            self.assertEqual(assistant.forward_func(1, None), 3)
            if modern:
                assistant.set_current_page(3)
                self.assertEqual(
                    assistant.forward_func(3, None), assistant.pages["fileselect"]
                )
            with patch.object(config, "save"):
                assistant.do_cancel()
            self.ui.set_export_mode.assert_called_with(False)

    def test_destination_draft_is_retained_when_revisiting_options(self) -> None:
        """Returning to the same exporter retains its exact folder and name."""
        assistant = self.assistant(None)
        folder = str(self.root / "chosen destination")
        Path(folder).mkdir()
        chooser_page = assistant.pages["fileselect"]
        assistant.set_current_page(chooser_page)
        assistant.chooser.set_current_folder(folder)
        assistant.chooser.set_current_name("chosen & copy.ged")
        for _index in range(100):
            if not GLib.MainContext.default().pending():
                break
            GLib.MainContext.default().iteration(False)
        assistant.check_fileselect(assistant.chooser)
        assistant.set_current_page(assistant.pages["options"])
        assistant.set_current_page(chooser_page)
        for _index in range(100):
            if not GLib.MainContext.default().pending():
                break
            GLib.MainContext.default().iteration(False)

        self.assertEqual(assistant.chooser.get_current_folder(), folder)
        self.assertEqual(assistant.chooser.get_current_name(), "chosen & copy.ged")
        self.assertTrue(assistant.get_page_complete(assistant.chooser))

    def test_cleared_destination_name_stays_empty_and_incomplete(self) -> None:
        """A deliberate filename clear is not replaced by a new suggestion."""
        assistant = self.assistant(None)
        chooser_page = assistant.pages["fileselect"]
        assistant.set_current_page(chooser_page)
        assistant.chooser.set_current_name("")
        assistant.check_fileselect(assistant.chooser)
        self.assertFalse(assistant.get_page_complete(assistant.chooser))
        assistant.set_current_page(assistant.pages["options"])
        assistant.set_current_page(chooser_page)

        self.assertEqual(assistant.chooser.get_current_name(), "")
        self.assertFalse(assistant.get_page_complete(assistant.chooser))

    def test_closing_during_a_filename_change_releases_the_chooser(self) -> None:
        """Pending file operations need a live, detached chooser without callbacks."""
        assistant = self.assistant(None)
        assistant.set_current_page(assistant.pages["fileselect"])
        assistant.chooser.set_current_name("fictional.test")
        chooser = assistant.chooser
        reference = ref(chooser)
        loop = GLib.MainLoop()
        chooser.connect("destroy", lambda _widget: loop.quit())
        assistant.destroy()
        self.assertIsNone(chooser.get_parent())
        self.assertTrue(chooser.get_children())
        with patch.object(assistant, "set_page_complete") as complete:
            chooser.emit("selection-changed")
            complete.assert_not_called()
        del chooser
        timeout = GLib.timeout_source_new(2000)

        def cb_timeout(*_args: object) -> bool:
            """Stop waiting if GTK fails to release the chooser."""
            loop.quit()
            return GLib.SOURCE_REMOVE

        timeout.set_callback(cb_timeout)
        timeout.attach()
        try:
            loop.run()
        finally:
            timeout.destroy()
        self.assertIsNone(reference())

    def test_exporter_change_requests_a_new_destination_suggestion(self) -> None:
        """Changing format refreshes the suggested filename and extension."""
        assistant = self.assistant(None, second_exporter=True)
        first_index = assistant.get_selected_format_index()
        second_index = 1 - first_index
        chooser_page = assistant.pages["fileselect"]
        with patch.object(
            assistant,
            "suggest_filename",
            side_effect=[(str(self.root), "first.ged"), (str(self.root), "second.xml")],
        ) as suggest:
            assistant.set_current_page(chooser_page)
            assistant.format_buttons[second_index].set_active(True)
            assistant.set_current_page(assistant.pages["options"])
            assistant.set_current_page(chooser_page)

        self.assertEqual(suggest.call_count, 2)
        self.assertEqual(assistant.chooser.get_current_name(), "second.xml")
        self.assertIs(
            assistant.destination_exporter, assistant.map_exporters[second_index]
        )

    def test_gedcom_companion_message_visible_in_both_native_modes(self) -> None:
        """Modern and Classic summaries retain the exporter's literal recovery path."""
        message = "Keep C:/exports/<family> & media beside the GEDCOM; restore.gpkg"

        class CompanionOptions:
            """Exercise the existing exporter-message contract without file writes."""

            no_fileselect = True
            export_message = message

            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                """Accept the native plugin constructor."""

            def get_option_box(self) -> Gtk.Box:
                """Supply the original options surface."""
                return Gtk.Box()

        for modern in (True, False):
            with self.subTest(modern=modern):
                assistant = self.assistant(CompanionOptions, modern)
                assistant.set_current_page(assistant.pages["options"])
                with patch.object(config, "set"):
                    assistant.set_current_page(assistant.pages["confirm"])
                    assistant.set_current_page(assistant.pages["summary"])
                label = assistant.result_details if modern else assistant.labelsum
                self.assertIn(message, label.get_text())
                self.assertFalse(label.get_use_markup())
        panel = self.review(self.options(GedcomOptionBox))
        self.assertTrue(panel.check_button.get_sensitive())

    def test_plugin_destination_and_markup_contract(self) -> None:
        """No-file plugins keep their confirmation and original export arguments."""

        class CustomOptions:
            """Minimal third-party exporter options."""

            no_fileselect = True
            confirm_text = "<b>Custom &amp; confirmation</b>"

            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                """Accept the established plugin constructor."""

            def get_option_box(self) -> Gtk.Box:
                """Return the original plugin controls."""
                return Gtk.Box()

        assistant = self.assistant(CustomOptions)
        assistant.set_current_page(assistant.pages["options"])
        assistant.set_current_page(assistant.pages["review"])
        self.assertEqual(
            assistant.forward_func(assistant.pages["review"], None),
            assistant.pages["confirm"],
        )
        assistant.set_current_page(assistant.pages["confirm"])
        if assistant.confirm is None:
            self.fail("Missing export confirmation")
        self.assertEqual(assistant.confirm.get_text(), "Custom & confirmation")
        self.assertTrue(assistant.confirm.get_use_markup())
        exporter = self.mock_exporter(assistant)
        exporter.assert_not_called()
        with patch.object(config, "set"):
            self.assertTrue(assistant.save())
        self.assertEqual(exporter.call_args.args[1], "")
        self.assertIs(exporter.call_args.args[3], assistant.option_box_instance)
