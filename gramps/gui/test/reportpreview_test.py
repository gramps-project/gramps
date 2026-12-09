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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Native report previews with fictional records and owned temporary files."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from pathlib import Path
import pickle
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import cairo
from gi.repository import Gtk, GLib

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import REPORT_OPTIONS, GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import LANG_TO_DISPLAY, dlocale
from gramps.gen.config import config
from gramps.gen.display import name as name_display
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.errors import ReportError, ValidationError
from gramps.gen.filters import GenericFilter
from gramps.gen.lib import (
    Person,
    Family,
    Place,
    Note,
    StyledText,
    StyledTextTag,
    StyledTextTagType,
    ChildRef,
    ChildRefType,
    Date,
    Event,
    EventRef,
    EventType,
    Tag,
)
from gramps.gen.plug.docgen import StyleSheet, IndexMark, INDEX_TYPE_ALP, INDEX_TYPE_TOC
from gramps.gen.plug.report._options import OptionHandler
from gramps.gen.proxy import LivingProxyDb
from gramps.gui.plug.report._papermenu import PaperFrame
from gramps.gui.plug.report._presets import capture_report
from gramps.gui.plug.report._preview import (
    PreviewDocument,
    PreviewUser,
    ReportPreview,
    record_preview,
    supported_report,
    validate_family_group_preview,
    validate_descendant_preview,
    validate_detailed_descendant_preview,
    validate_detailed_ancestor_preview,
    validate_kinship_preview,
)
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.docgen.cairodoc import PdfDoc, PsDoc, DPI
from gramps.plugins.drawreport.fanchart import FanChart, FanChartOptions
from gramps.plugins.textreport.summary import SummaryReport, SummaryOptions
from gramps.plugins.textreport.numberofancestorsreport import (
    NumberOfAncestorsReport,
    NumberOfAncestorsOptions,
)
from gramps.plugins.textreport.ancestorreport import AncestorReport, AncestorOptions
from gramps.plugins.textreport.descendreport import DescendantReport, DescendantOptions
from gramps.plugins.textreport.detdescendantreport import (
    DetDescendantReport,
    DetDescendantOptions,
)
from gramps.plugins.textreport.detancestralreport import (
    DetAncestorReport,
    DetAncestorOptions,
)
from gramps.plugins.textreport.endoflinereport import (
    EndOfLineReport,
    EndOfLineOptions,
)
from gramps.plugins.textreport.birthdayreport import BirthdayReport, BirthdayOptions
from gramps.plugins.textreport.placereport import PlaceReport, PlaceOptions
from gramps.plugins.textreport.kinshipreport import KinshipReport, KinshipOptions
from gramps.plugins.textreport.notelinkreport import NoteLinkReport, NoteLinkOptions
from gramps.plugins.textreport.tagreport import TagReport, TagOptions
from gramps.plugins.textreport.familygroup import (
    FamilyGroup,
    FamilyGroupOptions,
)
from gramps.plugins.textreport.tableofcontents import TableOfContentsOptions
from gramps.plugins.textreport.alphabeticalindex import AlphabeticalIndexOptions


# -------------------------------------------------------------------------
# ReportPreviewTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ReportPreviewTest(unittest.TestCase):
    """Prove preview isolation, renderer parity and native pane lifecycle."""

    def setUp(self) -> None:
        """Keep every writable fixture inside a disposable directory."""
        self.directory = TemporaryDirectory()
        self.root = Path(self.directory.name)
        (self.root / "tree").mkdir()
        self.database: Any = SQLite()
        self.database.load(str(self.root / "tree"))
        setattr(self.database, "db_name", "Fictional preview tree")
        self.state = DbState()
        self.state.db = self.database
        self.person = Person()
        self.person.get_primary_name().set_first_name("Fictional preview person")
        self.person.set_privacy(True)
        with DbTxn("Fictional report fixture", self.database) as txn:
            self.database.add_person(self.person, txn)
        self.window = Gtk.Window()
        self.widgets: list[Gtk.Widget] = []
        self.destination = self.root / "existing.pdf"
        self.destination.write_bytes(b"Existing destination must remain intact")

    def tearDown(self) -> None:
        """Disconnect preview observers before releasing the fictional tree."""
        for widget in reversed(self.widgets):
            widget.destroy()
        self.window.destroy()
        self.database.close()
        self.directory.cleanup()

    def dialog(self, ident: str = "summary", renderer: Any = PdfDoc) -> Any:
        """Use real report options, style and paper controls with a small host."""
        option_class = {
            "summary": SummaryOptions,
            "fan_chart": FanChartOptions,
            "notelinkreport": NoteLinkOptions,
            "tag_report": TagOptions,
            "number_of_ancestors": NumberOfAncestorsOptions,
            "ancestor_report": AncestorOptions,
            "family_group": FamilyGroupOptions,
            "descend_report": DescendantOptions,
            "det_descendant_report": DetDescendantOptions,
            "det_ancestor_report": DetAncestorOptions,
            "endofline_report": EndOfLineOptions,
            "birthday_report": BirthdayOptions,
            "place_report": PlaceOptions,
            "kinship_report": KinshipOptions,
        }[ident]
        options = option_class(ident, self.database)
        options.handler = OptionHandler(options.name, options.options_dict)
        person = options.menu.get_option_by_name("pid")
        if person:
            person.set_value(self.person.gramps_id)
        style = StyleSheet()
        options.make_default_style(style)
        plugin = SimpleNamespace(
            get_basedoc=lambda: renderer,
            get_basedocname=lambda: renderer.__name__,
            get_extension=lambda: renderer.EXT,
            get_doc_option_class=lambda: None,
        )
        combo = Gtk.ComboBoxText()
        combo.append_text(renderer.__name__)
        combo.set_active(0)
        combo.get_active_plugin = lambda: plugin
        combo.get_plugins = lambda: (plugin,)
        paper = PaperFrame(True, "A4", 0)
        notebook = Gtk.Notebook()
        notebook.append_page(paper, Gtk.Label(label="Paper"))
        grid = Gtk.Grid()
        grid.add(combo)
        self.widgets.extend([notebook, grid])
        return SimpleNamespace(
            db=self.database,
            dbstate=self.state,
            raw_name=ident,
            category=2 if ident == "fan_chart" else 1,
            options=options,
            doc_options=None,
            format_menu=combo,
            paper_frame=paper,
            style_menu=SimpleNamespace(get_value=lambda: ("default", style)),
            target_fileentry=SimpleNamespace(
                get_full_path=lambda index: str(self.destination)
            ),
            window=self.window,
            notebook=notebook,
            grid=grid,
        )

    def finish(self, pane: ReportPreview) -> None:
        """Drain bounded idle work without running an unbounded GTK loop."""
        for _ in range(2000):
            if not pane.job:
                break
            GLib.MainContext.default().iteration(False)
        self.assertEqual(pane.job, 0, "Preview did not finish within fixture bounds")

    def test_native_text_and_drawing_preserve_destinations_and_defaults(self) -> None:
        """Both audited reports record pages without writing user output/defaults."""
        previous_defaults = (
            Path(REPORT_OPTIONS).read_bytes() if Path(REPORT_OPTIONS).exists() else None
        )
        record = self.person.serialize()
        for ident, report_class in (
            ("summary", SummaryReport),
            ("fan_chart", FanChart),
            ("notelinkreport", NoteLinkReport),
            ("number_of_ancestors", NumberOfAncestorsReport),
            ("ancestor_report", AncestorReport),
        ):
            for renderer in (PdfDoc, PsDoc):
                with self.subTest(report=ident, renderer=renderer.__name__):
                    dialog = self.dialog(ident, renderer)
                    before = capture_report(dialog)
                    style_before = pickle.dumps(dialog.style_menu.get_value()[1])
                    with patch.object(
                        OptionHandler,
                        "save_options",
                        side_effect=AssertionError("No default writes"),
                    ):
                        document, captured = record_preview(dialog, report_class)
                    layout = document.layout()
                    self.assertIs(document.layout(), layout)
                    document.prepare_pages(layout, *document.dimensions())
                    self.assertGreater(document.page_count(), 0)
                    self.assertEqual(captured, before)
                    self.assertEqual(capture_report(dialog), before)
                    self.assertEqual(
                        pickle.dumps(dialog.style_menu.get_value()[1]), style_before
                    )
                    self.assertEqual(
                        self.destination.read_bytes(),
                        b"Existing destination must remain intact",
                    )
                    self.assertEqual(
                        self.database.get_person_from_handle(
                            self.person.handle
                        ).serialize(),
                        record,
                    )
        self.assertEqual(
            (
                Path(REPORT_OPTIONS).read_bytes()
                if Path(REPORT_OPTIONS).exists()
                else None
            ),
            previous_defaults,
        )

    def test_preview_matches_regular_pdf_page_commands(self) -> None:
        """Detached native output and preview paint identical pages at 72 DPI."""
        self.assert_pdf_parity(self.dialog(), SummaryReport)

    def test_summary_preview_refuses_expansion_before_writing_pages(self) -> None:
        """Large summary scans fail before rendering without changing the report."""
        dialog = self.dialog()
        before = capture_report(dialog)
        with (
            patch("gramps.gui.plug.report._preview.MAX_SUMMARY_PREVIEW_WORK", 0),
            patch.object(SummaryReport, "write_report") as write_report,
            self.assertRaisesRegex(ValidationError, "No partial preview"),
        ):
            record_preview(dialog, SummaryReport)
        write_report.assert_not_called()
        self.assertEqual(capture_report(dialog), before)
        self.assertEqual(
            self.destination.read_bytes(), b"Existing destination must remain intact"
        )

    def test_repeated_previews_do_not_write_preferences_or_add_listeners(self) -> None:
        """Locale setup must not persist defaults, listeners or global name state."""
        previous = config.get("preferences.name-format")
        listeners = config.callbacks["preferences"]["patronimic-surname"]
        original_listeners = list(listeners)
        try:
            config.set("preferences.name-format", 0)
            for ident, report_class in (
                ("summary", SummaryReport),
                ("fan_chart", FanChart),
                ("notelinkreport", NoteLinkReport),
                ("number_of_ancestors", NumberOfAncestorsReport),
                ("ancestor_report", AncestorReport),
            ):
                dialog = self.dialog(ident)
                with (
                    self.subTest(report=ident),
                    patch.object(config, "set", wraps=config.set) as writes,
                    patch.object(
                        config, "connect", wraps=config.connect
                    ) as connections,
                    patch.object(
                        name_display,
                        "PAT_AS_SURN",
                        not config.get("preferences.patronimic-surname"),
                    ),
                ):
                    patronymic = name_display.PAT_AS_SURN
                    for _ in range(2):
                        record_preview(dialog, report_class)
                    with patch.object(
                        report_class,
                        "write_report",
                        side_effect=RuntimeError("Fictional failure"),
                    ):
                        with self.assertRaisesRegex(RuntimeError, "Fictional failure"):
                            record_preview(dialog, report_class)
                    writes.assert_not_called()
                    connections.assert_not_called()
                    self.assertEqual(name_display.PAT_AS_SURN, patronymic)
                    self.assertEqual(listeners, original_listeners)
        finally:
            listeners[:] = original_listeners
            config.set("preferences.name-format", previous)

    def test_ordinary_name_display_retains_preference_initialisation(self) -> None:
        """Normal callers keep their original default repair and subscription."""
        previous = config.get("preferences.name-format")
        callbacks = config.callbacks["preferences"]["patronimic-surname"]
        before = list(callbacks)
        try:
            config.set("preferences.name-format", 0)
            with patch.object(config, "connect", wraps=config.connect) as connect:
                display = name_display.NameDisplay()
            self.assertEqual(
                config.get("preferences.name-format"), display.get_default_format()
            )
            connect.assert_called_once_with(
                "preferences.patronimic-surname", display.change_pa_sur
            )
            self.assertEqual(len(callbacks), len(before) + 1)
        finally:
            callbacks[:] = before
            config.set("preferences.name-format", previous)

    def assert_pdf_parity(self, dialog: Any, report_class: type) -> int:
        """Compare actual native PDF/PostScript and detached preview page pixels."""
        preview, _snapshot = record_preview(dialog, report_class)
        layout = preview.layout()
        width, height = preview.dimensions()
        preview.prepare_pages(layout, width, height)
        renderer = dialog.format_menu.get_active_plugin().get_basedoc()
        normal = renderer(dialog.style_menu.get_value()[1], preview.paper)
        dialog.options.parse_user_options()
        dialog.options.set_document(normal)
        target = self.root / ("actual." + renderer.EXT)
        dialog.options.set_output(str(target))
        report = report_class(self.database, dialog.options, PreviewUser())
        normal.init()
        report.begin_report()
        report.write_report()
        report.end_report()
        self.assertTrue(
            target.read_bytes().startswith(b"%PDF" if renderer is PdfDoc else b"%!PS")
        )
        self.assertEqual(len(normal._pages), preview.page_count())
        for number in range(preview.page_count()):
            surfaces = []
            for document in (normal, preview):
                surface = cairo.ImageSurface(
                    cairo.FORMAT_ARGB32, int(width), int(height)
                )
                document.draw_page(
                    number, cairo.Context(surface), layout, width, height, DPI, DPI
                )
                surface.flush()
                surfaces.append(bytes(surface.get_data()))
            self.assertEqual(*surfaces)
        return preview.page_count()

    def add_ancestor(self, label: str) -> Person:
        """Add one public fictional person to the disposable tree."""
        person = Person()
        person.get_primary_name().set_first_name(label)
        with DbTxn("Fictional ancestor", self.database) as txn:
            self.database.add_person(person, txn)
        return person

    def add_parents(
        self,
        child: Person,
        father: Person,
        mother: Person | None = None,
        birth: bool = True,
        private: bool = False,
    ) -> Family:
        """Connect native parent and child references with an explicit relation."""
        family = Family()
        family.set_privacy(private)
        family.set_father_handle(father.handle)
        if mother is not None:
            family.set_mother_handle(mother.handle)
        ref = ChildRef()
        ref.ref = child.handle
        ref.set_father_relation(ChildRefType.BIRTH if birth else ChildRefType.ADOPTED)
        ref.set_mother_relation(ChildRefType.BIRTH if birth else ChildRefType.ADOPTED)
        family.add_child_ref(ref)
        with DbTxn("Fictional parents", self.database) as txn:
            self.database.add_family(family, txn)
            child.add_parent_family_handle(family.handle)
            self.database.commit_person(child, txn)
        return family

    def add_kinship_family(
        self, father: Person, mother: Person, children: list[Person]
    ) -> Family:
        """Connect fictional child and spouse indexes used by Kinship Report."""
        family = Family()
        family.set_father_handle(father.handle)
        family.set_mother_handle(mother.handle)
        for child in children:
            reference = ChildRef()
            reference.ref = child.handle
            family.add_child_ref(reference)
        with DbTxn("Fictional kinship family", self.database) as txn:
            self.database.add_family(family, txn)
            for parent in (father, mother):
                parent.add_family_handle(family.handle)
                self.database.commit_person(parent, txn)
            for child in children:
                child.add_parent_family_handle(family.handle)
                self.database.commit_person(child, txn)
        return family

    def test_ancestor_adapters_preserve_native_pedigree_collapse_and_formats(
        self,
    ) -> None:
        """Shared ancestors remain legitimate under both native traversal rules."""
        father, mother, shared = (
            self.add_ancestor(label)
            for label in ("Father", "Mother", "Shared ancestor")
        )
        self.add_parents(self.person, father, mother)
        self.add_parents(father, shared)
        self.add_parents(mother, shared)
        event = Event()
        event.set_type(EventType.BIRTH)
        date = Date()
        date.set_yr_mon_day(1856, 7, 14)
        event.set_date_object(date)
        with DbTxn("Fictional birth", self.database) as txn:
            self.database.add_event(event, txn)
            ref = EventRef()
            ref.ref = event.handle
            self.person.add_event_ref(ref)
            self.person.set_birth_ref(ref)
            self.database.commit_person(self.person, txn)
        for ident, report_class in (
            ("number_of_ancestors", NumberOfAncestorsReport),
            ("ancestor_report", AncestorReport),
        ):
            for renderer in (PdfDoc, PsDoc):
                dialog = self.dialog(ident, renderer)
                dialog.options.menu.get_option_by_name("name_format").set_value(4)
                if ident == "ancestor_report":
                    dialog.options.menu.get_option_by_name("date_format").set_value(1)
                    dialog.options.menu.get_option_by_name("pagebbg").set_value(True)
                    dialog.options.menu.get_option_by_name("inc_id").set_value(1)
                with self.subTest(report=ident, format=renderer.EXT):
                    self.assertGreater(self.assert_pdf_parity(dialog, report_class), 0)

    def test_ancestry_cycles_and_work_limits_reject_without_truncation(self) -> None:
        """Cycles and multiplicative work fail before native report traversal."""
        father = self.add_ancestor("Fictional father")
        self.add_parents(self.person, father)
        self.add_parents(father, self.person)
        for ident, report_class in (
            ("number_of_ancestors", NumberOfAncestorsReport),
            ("ancestor_report", AncestorReport),
        ):
            dialog = self.dialog(ident)
            with (
                self.subTest(report=ident),
                patch.object(report_class, "write_report") as write,
            ):
                with self.assertRaisesRegex(ValidationError, "cycle"):
                    record_preview(dialog, report_class)
                write.assert_not_called()
        # A compact DAG can expand into thousands of legitimate Ahnentafel
        # positions. Count occurrences, not just its small set of people.
        people = [self.add_ancestor("Collapse %d" % number) for number in range(4)]
        for child, parent in zip(people, people[1:]):
            self.add_parents(child, parent, parent)
        dialog = self.dialog("ancestor_report")
        dialog.options.menu.get_option_by_name("pid").set_value(people[0].gramps_id)
        with patch("gramps.gui.plug.report._preview.MAX_ANCESTOR_PREVIEW_VISITS", 10):
            with self.assertRaisesRegex(ValidationError, "preview limit"):
                record_preview(dialog, AncestorReport)
        count = self.dialog("number_of_ancestors")
        count.options.menu.get_option_by_name("pid").set_value(people[0].gramps_id)
        with patch("gramps.gui.plug.report._preview.MAX_ANCESTOR_PREVIEW_DEPTH", 3):
            with self.assertRaisesRegex(ValidationError, "preview limit"):
                record_preview(count, NumberOfAncestorsReport)

    def test_ancestry_validation_uses_report_privacy_and_birth_relations(self) -> None:
        """Excluded private families and adoptive-only loops stay outside output."""
        self.person.set_privacy(False)
        with DbTxn("Public fictional subject", self.database) as txn:
            self.database.commit_person(self.person, txn)
        self.add_parents(self.person, self.person, birth=False, private=True)
        dialog = self.dialog("number_of_ancestors")
        dialog.options.menu.get_option_by_name("incl_private").set_value(False)
        self.assertGreater(self.assert_pdf_parity(dialog, NumberOfAncestorsReport), 0)
        dialog = self.dialog("ancestor_report")
        self.assertGreater(self.assert_pdf_parity(dialog, AncestorReport), 0)
        # The centre is living, so native exclusion retains its native failure.
        dialog.options.menu.get_option_by_name("living_people").set_value(
            LivingProxyDb.MODE_EXCLUDE_ALL
        )
        with self.assertRaisesRegex(ReportError, "not in the Database"):
            record_preview(dialog, AncestorReport)

    def test_date_displayers_restore_on_success_and_recording_failure(self) -> None:
        """Restore cached and uncached locales after translated options and Narrator."""
        dialog = self.dialog("ancestor_report")
        dialog.options.menu.get_option_by_name("trans").set_value("en_GB")
        dialog.options.menu.get_option_by_name("date_format").set_value(1)
        locales = {
            glocale,
            dlocale,
            *(
                getattr(cls, "_locale")
                for cls in LANG_TO_DISPLAY.values()
                if hasattr(cls, "_locale")
            ),
        }
        saved = [
            (locale, locale._dd, locale._dd.format if locale._dd else None)
            for locale in locales
        ]
        try:
            # Exercise restoration of a newly created cached displayer too.
            glocale._dd = None
            translated = getattr(LANG_TO_DISPLAY["en_GB"], "_locale")
            translated.date_displayer.set_format(2)
            expected = [
                (locale, locale._dd, locale._dd.format if locale._dd else None)
                for locale in locales
            ]
            for failing in (False, True):
                with self.subTest(failing=failing):
                    if failing:
                        with patch.object(
                            AncestorReport,
                            "write_report",
                            side_effect=RuntimeError("Fictional recording failure"),
                        ):
                            with self.assertRaisesRegex(
                                RuntimeError, "Fictional recording"
                            ):
                                record_preview(dialog, AncestorReport)
                    else:
                        record_preview(dialog, AncestorReport)
                    for locale, displayer, value in expected:
                        self.assertIs(locale._dd, displayer)
                        if displayer is not None:
                            self.assertEqual(displayer.format, value)
            with patch.object(
                AncestorOptions,
                "parse_user_options",
                side_effect=RuntimeError("Fictional options failure"),
            ):
                with self.assertRaisesRegex(RuntimeError, "Fictional options"):
                    record_preview(dialog, AncestorReport)
            for locale, displayer, value in expected:
                self.assertIs(locale._dd, displayer)
                if displayer is not None:
                    self.assertEqual(displayer.format, value)
        finally:
            for locale, displayer, value in saved:
                locale._dd = displayer
                if displayer is not None:
                    displayer.set_format(value)

    def add_link_note(self, links: list[str]) -> Note:
        """Create a private fictional note with explicit native styled links."""
        note = Note()
        note.set_privacy(True)
        note.set_styledtext(
            StyledText(
                "Fictional links",
                [
                    StyledTextTag(StyledTextTagType.LINK, link, [(0, 9)])
                    for link in links
                ],
            )
        )
        with DbTxn("Fictional note links", self.database) as txn:
            self.database.add_note(note, txn)
        return note

    def test_note_links_multipage_native_parity_without_network_or_mutation(
        self,
    ) -> None:
        """Private internal/external links use the native table and never fetch URLs."""
        family, place = Family(), Place()
        family.set_father_handle(self.person.handle)
        place.set_title("Fictional place")
        with DbTxn("Fictional linked records", self.database) as txn:
            self.database.add_family(family, txn)
            self.database.add_place(place, txn)
        links = [
            "gramps://Person/handle/" + self.person.handle,
            "gramps://Person/gramps_id/" + self.person.gramps_id,
            "gramps://Family/handle/" + family.handle,
            "gramps://Place/handle/" + place.handle,
            "https://example.invalid/fictional-reference",
        ]
        notes = [self.add_link_note(links) for _ in range(15)]
        before = [note.serialize() for note in self.database.iter_notes()]
        settings = [
            config.get("preferences." + name + "-format")
            for name in ("name", "date", "place")
        ]
        with patch("socket.socket.connect", side_effect=AssertionError("No network")):
            pages = self.assert_pdf_parity(
                self.dialog("notelinkreport"), NoteLinkReport
            )
        self.assertGreater(pages, 1)
        self.assertEqual(
            [note.serialize() for note in self.database.iter_notes()], before
        )
        self.assertEqual(len(notes), len(before))
        self.assertEqual(
            settings,
            [
                config.get("preferences." + name + "-format")
                for name in ("name", "date", "place")
            ],
        )
        self.assertEqual(
            self.destination.read_bytes(), b"Existing destination must remain intact"
        )

    def test_note_links_malformed_link_fails_without_changing_records(self) -> None:
        """Invalid native links produce a preview error, preserving original data."""
        note = self.add_link_note(["https://example.invalid/fictional-reference"])
        original = note.serialize()
        # Normal commits reject malformed backlinks. Supply a broken read result
        # to exercise recovery from legacy/corrupt input without corrupting a tree.
        note.set_styledtext(
            StyledText(
                "Fictional links",
                [StyledTextTag(StyledTextTagType.LINK, "gramps://invalid", [(0, 9)])],
            )
        )
        dialog = self.dialog("notelinkreport")
        before = capture_report(dialog)
        pane = ReportPreview(dialog, NoteLinkReport)
        self.widgets.append(pane)
        with patch.object(
            self.database, "iter_notes", side_effect=lambda: iter([note])
        ):
            pane.cb_generate(Gtk.Button())
            self.finish(pane)
        self.assertIsNone(pane.document)
        self.assertIn("could not be created", pane.status.get_text())
        self.assertEqual(capture_report(dialog), before)
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).serialize(), original
        )
        self.assertEqual(
            self.destination.read_bytes(), b"Existing destination must remain intact"
        )

    def test_note_links_missing_record_retains_native_failure_status(self) -> None:
        """A dangling link is reported by the native report without data repair."""
        note = self.add_link_note(["gramps://Person/gramps_id/NO-SUCH-PERSON"])
        original = note.serialize()
        self.assert_pdf_parity(self.dialog("notelinkreport"), NoteLinkReport)
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).serialize(), original
        )

    def test_note_link_preview_refuses_excessive_rows_before_rendering(self) -> None:
        """A large link table is refused without partial output or state changes."""
        note = self.add_link_note(
            [
                "gramps://Person/handle/fictional-person",
                "https://example.invalid/fictional-link",
            ]
        )
        original = note.serialize()
        dialog = self.dialog("notelinkreport")
        before = capture_report(dialog)
        with (
            patch("gramps.gui.plug.report._preview.MAX_NOTE_LINK_PREVIEW_WORK", 1),
            patch.object(Note, "get_links") as get_links,
            patch.object(NoteLinkReport, "write_report") as write_report,
            self.assertRaisesRegex(ValidationError, "No partial preview"),
        ):
            record_preview(dialog, NoteLinkReport)
        get_links.assert_not_called()
        write_report.assert_not_called()
        self.assertEqual(capture_report(dialog), before)
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).serialize(), original
        )
        self.assertEqual(
            self.destination.read_bytes(), b"Existing destination must remain intact"
        )

    def add_tagged_person(self) -> Tag:
        """Attach one fictional reusable tag to the preview person."""
        tag = Tag()
        tag.set_name("Fictional preview tag")
        with DbTxn("Fictional preview tag", self.database) as transaction:
            self.database.add_tag(tag, transaction)
            self.person.add_tag(tag.handle)
            self.database.commit_person(self.person, transaction)
        return tag

    def test_tag_report_preview_matches_native_pdf(self) -> None:
        """Tag preview retains report output and does not alter tagged records."""
        self.add_tagged_person()
        self.person.set_privacy(False)
        with DbTxn("Public fictional preview person", self.database) as transaction:
            self.database.commit_person(self.person, transaction)
        before = self.database.get_person_from_handle(self.person.handle).serialize()
        for renderer in (PdfDoc, PsDoc):
            with self.subTest(renderer=renderer.__name__):
                self.assert_pdf_parity(self.dialog("tag_report", renderer), TagReport)
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).serialize(), before
        )

    def test_tag_report_preview_refuses_large_scan_before_rendering(self) -> None:
        """An oversized tag scan is rejected before report pages are written."""
        self.add_tagged_person()
        dialog = self.dialog("tag_report")
        before = capture_report(dialog)
        with (
            patch("gramps.gui.plug.report._preview.MAX_TAG_PREVIEW_WORK", 0),
            patch.object(TagReport, "write_report") as write_report,
            self.assertRaisesRegex(ValidationError, "No partial preview"),
        ):
            record_preview(dialog, TagReport)
        write_report.assert_not_called()
        self.assertEqual(capture_report(dialog), before)
        self.assertEqual(
            self.destination.read_bytes(), b"Existing destination must remain intact"
        )

    def test_tag_report_preview_bounds_note_text_by_tag_identity(self) -> None:
        """Stored tag handles bound note output even when the name differs."""
        tag = self.add_tagged_person()
        note = Note()
        note.set("Fictional tagged note " * 20)
        note.add_tag(tag.handle)
        with DbTxn("Fictional tagged note", self.database) as transaction:
            self.database.add_note(note, transaction)
        dialog = self.dialog("tag_report")
        dialog.options.menu.get_option_by_name("incl_private").set_value(True)
        before = capture_report(dialog)
        original = note.serialize()
        with (
            patch("gramps.gui.plug.report._preview.MAX_TAG_PREVIEW_WORK", 100),
            patch.object(TagReport, "write_report") as write_report,
            self.assertRaisesRegex(ValidationError, "No partial preview"),
        ):
            record_preview(dialog, TagReport)
        write_report.assert_not_called()
        self.assertEqual(capture_report(dialog), before)
        self.assertEqual(
            self.database.get_note_from_handle(note.handle).serialize(), original
        )

    def test_pane_refresh_navigation_and_invalidation(self) -> None:
        """Current controls drive preview; edits remove stale pages immediately."""
        dialog = self.dialog()
        pane = ReportPreview(dialog, SummaryReport)
        self.widgets.append(pane)
        pane.cb_generate(Gtk.Button())
        self.finish(pane)
        self.assertIsNotNone(pane.document, pane.status.get_text())
        pane.cb_page(Gtk.Button(), 1)
        self.assertGreaterEqual(pane.page, 0)
        pane.zoom.set_active_id("1.5")
        self.assertEqual(pane.scale(), 1.5)
        dialog.options.menu.get_option_by_name("incl_private").set_value(False)
        self.assertIsNone(pane.document)
        self.assertEqual(
            pane.status.get_text(),
            "Options or tree data changed. Generate a new preview.",
        )
        pane.cb_generate(Gtk.Button())
        self.finish(pane)
        self.assertIsNotNone(pane.document, pane.status.get_text())
        with DbTxn("Fictional preview update", self.database) as txn:
            self.person.get_primary_name().set_first_name("Changed fictional name")
            self.database.commit_person(self.person, txn)
        self.assertIsNone(pane.document)
        pane.cb_generate(Gtk.Button())
        self.finish(pane)
        self.assertIsNotNone(pane.document, pane.status.get_text())
        with (
            patch.object(
                dialog.format_menu.get_active_plugin(), "get_basedoc", return_value=str
            ),
            patch("gramps.gui.plug.report._preview.record_preview") as record,
        ):
            pane.cb_changed()
            self.assertIsNone(pane.document)
            self.assertFalse(pane.generate.get_sensitive())
            self.assertEqual(
                pane.status.get_text(),
                "Preview is unavailable for this report or format. Original "
                "report options and output remain available.",
            )
            record.assert_not_called()
        pane.cb_changed()
        self.assertTrue(pane.generate.get_sensitive())
        self.assertIsNone(pane.document)
        self.assertIn("Generate pages here", pane.status.get_text())

    def test_page_navigation_resets_scroll_without_changing_zoom(self) -> None:
        """Changed pages start at the top; boundary no-ops preserve scroll."""
        dialog = self.dialog()
        pane = ReportPreview(dialog, SummaryReport)
        self.widgets.append(pane)
        self.window.set_default_size(420, 320)
        self.window.add(pane)
        self.window.show_all()
        paper_size = SimpleNamespace(
            get_width=lambda: 50,
            get_height=lambda: 70,
        )
        document: Any = SimpleNamespace(
            paper=SimpleNamespace(
                get_size=lambda: paper_size,
                get_left_margin=lambda: 2,
                get_top_margin=lambda: 2,
            ),
            page_count=lambda: 3,
            dimensions=lambda: (100, 200),
            layout=lambda: None,
            draw_page=lambda *args: None,
        )
        pane.document = document
        pane.page = 0
        pane.zoom.set_active_id("1.5")
        pane.update_page()
        for _ in range(100):
            if not GLib.MainContext.default().pending():
                break
            GLib.MainContext.default().iteration(False)

        horizontal = pane.scroller.get_hadjustment()
        vertical = pane.scroller.get_vadjustment()
        for adjustment in (horizontal, vertical):
            self.assertGreater(adjustment.get_upper() - adjustment.get_page_size(), 0)
            adjustment.set_value(adjustment.get_lower() + 50)
        pane.cb_page(Gtk.Button(), 1)
        self.assertEqual(pane.page, 1)
        self.assertIs(pane.document, document)
        self.assertEqual(pane.zoom.get_active_id(), "1.5")
        self.assertEqual(horizontal.get_value(), horizontal.get_lower())
        self.assertEqual(vertical.get_value(), vertical.get_lower())

        horizontal.set_value(horizontal.get_lower() + 60)
        vertical.set_value(vertical.get_lower() + 90)
        pane.cb_page(Gtk.Button(), -1)
        self.assertEqual(pane.page, 0)
        self.assertEqual(horizontal.get_value(), horizontal.get_lower())
        self.assertEqual(vertical.get_value(), vertical.get_lower())

        horizontal.set_value(horizontal.get_lower() + 45)
        vertical.set_value(vertical.get_lower() + 65)
        before = horizontal.get_value(), vertical.get_value()
        pane.cb_page(Gtk.Button(), -1)
        self.assertEqual((horizontal.get_value(), vertical.get_value()), before)
        self.assertEqual(pane.zoom.get_active_id(), "1.5")
        self.assertIs(pane.document, document)
        self.assertEqual(pane.job, 0)

    def test_fit_width_resize_preserves_and_clamps_reader_position(self) -> None:
        """Passive allocations retain scroll; deliberate page changes start at top."""
        dialog = self.dialog()
        pane = ReportPreview(dialog, SummaryReport)
        self.widgets.append(pane)
        self.window.add(pane)
        self.window.show_all()
        paper_size = SimpleNamespace(get_width=lambda: 50, get_height=lambda: 70)
        document: Any = SimpleNamespace(
            paper=SimpleNamespace(
                get_size=lambda: paper_size,
                get_left_margin=lambda: 2,
                get_top_margin=lambda: 2,
            ),
            page_count=lambda: 3,
            dimensions=lambda: (100, 200),
            layout=lambda: None,
            draw_page=lambda *args: None,
        )
        pane.document = document
        pane.zoom.set_active_id("fit")

        def settle_allocations() -> None:
            for _ in range(100):
                if not GLib.MainContext.default().pending():
                    break
                GLib.MainContext.default().iteration(False)

        settle_allocations()
        vertical = pane.scroller.get_vadjustment()
        lower = vertical.get_lower()
        vertical.configure(lower + 70, lower, lower + 400, 1, 40, 100)
        horizontal = pane.scroller.get_hadjustment()
        horizontal.configure(
            horizontal.get_lower() + 35,
            horizontal.get_lower(),
            horizontal.get_lower() + 500,
            1,
            40,
            100,
        )
        position = vertical.get_value()
        vertical.set_value(position)
        horizontal_position = horizontal.get_value()
        options = capture_report(dialog)
        destination = dialog.target_fileentry.get_full_path(0)
        destination_exists = Path(destination).exists()

        with patch("gramps.gui.plug.report._preview.record_preview") as record:
            pane.cb_resize_page()
            pane.cb_resize_page()
            pane.cb_drawing_allocate(pane.drawing, None)
            settle_allocations()
            self.assertAlmostEqual(vertical.get_value(), position, delta=2)
            self.assertAlmostEqual(horizontal.get_value(), horizontal_position, delta=2)
            self.assertIs(pane.document, document)
            self.assertEqual(pane.page, 0)
            self.assertEqual(pane.job, 0)

            vertical.configure(
                position,
                vertical.get_lower(),
                vertical.get_lower() + 400,
                1,
                40,
                390,
            )
            pane.cb_resize_page()
            pane.cb_drawing_allocate(pane.drawing, None)
            maximum = max(
                vertical.get_lower(), vertical.get_upper() - vertical.get_page_size()
            )
            self.assertLess(maximum, position)
            self.assertAlmostEqual(vertical.get_value(), maximum, delta=2)
            self.assertIs(pane.document, document)
            self.assertEqual(pane.page, 0)
            self.assertEqual(pane.job, 0)

            pane.cb_page(Gtk.Button(), 1)
            settle_allocations()
            self.assertEqual(pane.page, 1)
            self.assertEqual(vertical.get_value(), vertical.get_lower())
            record.assert_not_called()

        self.assertEqual(capture_report(dialog), options)
        self.assertEqual(dialog.target_fileentry.get_full_path(0), destination)
        self.assertEqual(Path(destination).exists(), destination_exists)

    def test_contents_and_index_match_normal_output(self) -> None:
        """Multi-page contents and index use the same native pagination."""
        dialog = self.dialog()
        preview, _snapshot = record_preview(dialog, SummaryReport)
        style = dialog.style_menu.get_value()[1]
        TableOfContentsOptions("toc", self.database).make_default_style(style)
        AlphabeticalIndexOptions("index", self.database).make_default_style(style)
        documents: list[Any] = [
            PdfDoc(style, preview.paper),
            PreviewDocument(style, preview.paper),
        ]
        layout = preview.layout()
        width, height = preview.dimensions()
        for index, document in enumerate(documents):
            document.open(str(self.root / ("contents-%d.pdf" % index)))
            document.init()
            document.toc_title = "Fictional contents"
            document.index_title = "Fictional index"
            document.insert_toc()
            document.page_break()
            for number in range(75):
                document.start_paragraph("SR-Normal")
                document.write_text(
                    "Fictional section %02d" % number,
                    IndexMark("Section %02d" % number, INDEX_TYPE_TOC, 1),
                )
                document.write_text(
                    " Fictional entry", IndexMark("Entry %02d" % number, INDEX_TYPE_ALP)
                )
                document.end_paragraph()
            document.page_break()
            document.insert_index()
            document.close()
            if isinstance(document, PreviewDocument):
                while not document.paginate(layout, width, height, DPI, DPI):
                    pass
                document.prepare_pages(layout, width, height, body_paginated=True)
        normal, result = documents
        self.assertGreater(len(normal._pages), 4)
        self.assertEqual(len(normal._pages), len(result._pages))
        self.assertFalse((self.root / "contents-1.pdf").exists())
        for number in range(len(normal._pages)):
            pixels = []
            for document in documents:
                surface = cairo.ImageSurface(
                    cairo.FORMAT_ARGB32, int(width), int(height)
                )
                document.draw_page(
                    number, cairo.Context(surface), layout, width, height, DPI, DPI
                )
                surface.flush()
                pixels.append(bytes(surface.get_data()))
            self.assertEqual(*pixels)

    def test_close_tree_switch_and_failure_discard_queued_work(self) -> None:
        """No queued callback publishes into a closed or stale report dialog."""
        dialog = self.dialog()
        pane = ReportPreview(dialog, SummaryReport)
        self.widgets.append(pane)
        pane.cb_generate(Gtk.Button())
        pane.cb_destroy()
        self.assertEqual(pane.job, 0)
        self.assertTrue(pane.closed)
        other = ReportPreview(dialog, SummaryReport)
        self.widgets.append(other)
        with patch(
            "gramps.gui.plug.report._preview.record_preview",
            side_effect=ValueError("Fictional failure"),
        ):
            other.cb_generate(Gtk.Button())
            self.finish(other)
        self.assertIn("Fictional failure", other.status.get_text())
        self.assertTrue(other.generate.get_sensitive())
        other.cb_generate(Gtk.Button())
        with patch.object(self.state, "db", object()):
            other.cb_changed()
            self.assertEqual(other.job, 0)
            self.assertIsNone(other.document)
            self.assertFalse(other.generate.get_sensitive())
            self.assertEqual(
                other.status.get_text(),
                "The family tree changed or closed. Open the intended tree "
                "and reopen the report to preview it.",
            )

    def test_unreviewed_format_report_and_invalid_margins_reject(self) -> None:
        """No unsupported adapter can silently produce a different format."""
        dialog = self.dialog()
        with self.assertRaises(ValidationError):
            record_preview(dialog, Mock)
        self.assertFalse(supported_report(dialog, Mock))
        pane = ReportPreview(dialog, Mock)
        self.widgets.append(pane)
        self.assertFalse(pane.generate.get_sensitive())
        with patch.object(
            dialog.format_menu.get_active_plugin(), "get_basedoc", return_value=str
        ):
            with self.assertRaises(ValidationError):
                record_preview(dialog, SummaryReport)
        dialog.paper_frame.lmargin.set_text("30")
        with self.assertRaises(ValidationError):
            record_preview(dialog, SummaryReport)

    def test_family_group_preview_rejects_recursive_cycle(self) -> None:
        """A cyclic descendant graph fails before recursive output begins."""
        families = {
            "family-a": ["child-a"],
            "family-b": ["child-b"],
        }
        children = {
            "child-a": ["family-b"],
            "child-b": ["family-a"],
        }
        database = SimpleNamespace(
            get_family_from_handle=lambda handle: SimpleNamespace(
                get_child_ref_list=lambda: [
                    SimpleNamespace(ref=child) for child in families[handle]
                ]
            ),
            get_person_from_handle=lambda handle: SimpleNamespace(
                get_family_handle_list=lambda: children[handle]
            ),
        )
        report = SimpleNamespace(
            recursive=True,
            db=database,
            selected_family_handles=lambda: ["family-a"],
        )
        with self.assertRaisesRegex(ValidationError, "cycle"):
            validate_family_group_preview(report)
        self.assertEqual(report._preview_family_handles, ["family-a"])

    def test_family_group_report_stops_path_cycle_before_output(self) -> None:
        """Normal recursive output reports a repeated family path explicitly."""
        report = object.__new__(FamilyGroup)
        with self.assertRaises(ReportError):
            report.dump_family("family-a", 2, ("family-a",))

    def test_family_group_adapter_preserves_native_pdf_and_postscript_output(
        self,
    ) -> None:
        """Both detached renderers match the report without touching its target."""
        family = Family()
        family.set_father_handle(self.person.handle)
        with DbTxn("Fictional family preview", self.database) as txn:
            self.database.add_family(family, txn)
        original = family.serialize()
        with patch(
            "gramps.gen.filters.CustomFilters",
            SimpleNamespace(filter_namespaces={}, get_filters=lambda _category: []),
        ):
            for renderer in (PdfDoc, PsDoc):
                dialog = self.dialog("family_group", renderer)
                dialog.options.menu.get_option_by_name("family_id").set_value(
                    family.gramps_id
                )
                options_before = capture_report(dialog)
                record_preview(dialog, FamilyGroup)
                self.assertEqual(capture_report(dialog), options_before)
                self.assertEqual(
                    self.destination.read_bytes(),
                    b"Existing destination must remain intact",
                )
                self.assertGreater(self.assert_pdf_parity(dialog, FamilyGroup), 0)
                self.assertEqual(
                    self.database.get_family_from_handle(family.handle).serialize(),
                    original,
                )

    def test_family_group_preview_bounds_repeated_descendant_expansion(self) -> None:
        """Repeated branches count toward work without being mistaken for cycles."""
        families = {
            "root-family": ["root"],
            "left-family": ["left"],
            "right-family": ["right"],
            "shared-family": ["shared"],
        }
        children = {
            "root": ["left-family", "right-family"],
            "left": ["shared-family"],
            "right": ["shared-family"],
            "shared": [],
        }
        database = SimpleNamespace(
            get_family_from_handle=lambda handle: SimpleNamespace(
                get_child_ref_list=lambda: [
                    SimpleNamespace(ref=child) for child in families[handle]
                ]
            ),
            get_person_from_handle=lambda handle: SimpleNamespace(
                get_family_handle_list=lambda: children[handle]
            ),
        )
        report = SimpleNamespace(
            recursive=True,
            db=database,
            selected_family_handles=lambda: ["root-family"],
        )
        with self.assertRaisesRegex(ValidationError, "exceeds the preview limit"):
            with patch("gramps.gui.plug.report._preview.MAX_FAMILY_PREVIEW_VISITS", 3):
                validate_family_group_preview(report)

    def descendant_report_fixture(self, cycle: bool = False) -> Any:
        """Build a fictional report graph with native person/family methods."""
        child_handles = ["root"] if cycle else ["child"]
        families = {
            "family-a": SimpleNamespace(
                spouse="spouse-a",
                get_child_ref_list=lambda: [
                    SimpleNamespace(ref=handle) for handle in child_handles
                ],
            ),
            "family-b": SimpleNamespace(
                spouse="spouse-b",
                get_child_ref_list=lambda: [SimpleNamespace(ref="child")],
            ),
        }
        person_families = {
            "root": ["family-a", "family-b"],
            "child": [],
        }
        root = SimpleNamespace(get_handle=lambda: "root")
        people = {
            handle: SimpleNamespace(
                get_handle=lambda handle=handle: handle,
                get_family_handle_list=lambda handle=handle: person_families.get(
                    handle, []
                ),
            )
            for handle in set(person_families) | {"spouse-a", "spouse-b"}
        }
        database = SimpleNamespace(
            get_person_from_handle=lambda handle: people.get(handle),
            get_family_from_handle=lambda handle: families.get(handle),
        )
        return SimpleNamespace(
            center_person=root,
            database=database,
            max_generations=3,
            _showdups=True,
        )

    def test_descendant_preflight_rejects_only_traversed_cycles(self) -> None:
        """Repeated people remain valid; a cycle on an expanded path is refused."""
        repeated = self.descendant_report_fixture()
        with patch("gramps.gui.plug.report._preview.report_utils.find_spouse") as find:
            find.side_effect = lambda _person, family: family.spouse
            validate_descendant_preview(repeated)

        cyclic = self.descendant_report_fixture(cycle=True)
        with patch("gramps.gui.plug.report._preview.report_utils.find_spouse") as find:
            find.side_effect = lambda _person, family: family.spouse
            with self.assertRaisesRegex(ValidationError, "cycle"):
                validate_descendant_preview(cyclic)

    def test_descendant_preflight_refuses_excess_work_without_truncation(self) -> None:
        """The entire preview is refused when its traversal exceeds the budget."""
        report = self.descendant_report_fixture()
        with (
            patch("gramps.gui.plug.report._preview.report_utils.find_spouse") as find,
            patch("gramps.gui.plug.report._preview.MAX_DESCENDANT_PREVIEW_WORK", 1),
        ):
            find.side_effect = lambda _person, family: family.spouse
            with self.assertRaisesRegex(ValidationError, "No partial preview"):
                validate_descendant_preview(report)

    def test_descendant_adapter_renders_native_pdf_and_postscript(self) -> None:
        """The actual report works in both detached renderers without writes."""
        for renderer in (PdfDoc, PsDoc):
            dialog = self.dialog("descend_report", renderer)
            dialog.options.menu.get_option_by_name("gen").set_value(1)
            options_before = capture_report(dialog)
            record_preview(dialog, DescendantReport)
            self.assertEqual(capture_report(dialog), options_before)
            self.assertEqual(
                self.destination.read_bytes(),
                b"Existing destination must remain intact",
            )
            self.assertGreater(self.assert_pdf_parity(dialog, DescendantReport), 0)
            self.assertEqual(
                self.database.get_person_from_handle(self.person.handle).serialize(),
                self.person.serialize(),
            )

    def test_detailed_descendant_adapter_renders_both_native_formats(self) -> None:
        """The detailed report keeps its selected numbering and option values."""
        for renderer in (PdfDoc, PsDoc):
            dialog = self.dialog("det_descendant_report", renderer)
            dialog.options.menu.get_option_by_name("gen").set_value(1)
            dialog.options.menu.get_option_by_name("inc_id").set_value(True)
            dialog.options.menu.get_option_by_name("incpaths").set_value(True)
            before = capture_report(dialog)
            self.assertGreater(self.assert_pdf_parity(dialog, DetDescendantReport), 0)
            self.assertEqual(capture_report(dialog), before)
            self.assertEqual(
                self.destination.read_bytes(),
                b"Existing destination must remain intact",
            )

    def test_detailed_descendant_preflight_refuses_henry_overflow(self) -> None:
        """Henry's fixed child alphabet fails before any partial report output."""
        family = Family()
        family.set_father_handle(self.person.handle)
        for index in range(36):
            child = self.add_ancestor("Fictional child %d" % index)
            ref = ChildRef()
            ref.ref = child.handle
            family.add_child_ref(ref)
        with DbTxn("Fictional descendant family", self.database) as txn:
            self.database.add_family(family, txn)
        self.person.add_family_handle(family.handle)
        with DbTxn("Fictional descendant family owner", self.database) as txn:
            self.database.commit_person(self.person, txn)

        dialog = self.dialog("det_descendant_report")
        with patch.object(DetDescendantReport, "write_report") as write:
            with self.assertRaisesRegex(ValidationError, "Henry numbering"):
                record_preview(dialog, DetDescendantReport)
        write.assert_not_called()

    def test_detailed_descendant_preflight_bounds_path_and_map_work(self) -> None:
        """Optional ancestry paths and quadratic numbering scans are bounded."""
        report = SimpleNamespace(
            max_generations=1,
            center_person=SimpleNamespace(get_handle=lambda: "root"),
            numbering="Henry",
            inc_sources=False,
            _db=SimpleNamespace(
                get_person_from_handle=lambda handle: SimpleNamespace(
                    get_family_handle_list=lambda: ["family"],
                    get_main_parents_family_handle=lambda: None,
                ),
                get_family_from_handle=lambda _handle: SimpleNamespace(
                    get_child_ref_list=lambda: [SimpleNamespace(ref="child")],
                    get_mother_handle=lambda: None,
                    get_father_handle=lambda: None,
                ),
            ),
            inc_paths=False,
            inc_mates=False,
            listchildren=False,
            inc_notes=False,
            inc_events=False,
            inc_attrs=False,
            addimages=False,
            inc_names=False,
            inc_addr=False,
        )
        with patch(
            "gramps.gui.plug.report._preview.MAX_DETAILED_DESCENDANT_MAP_SCANS", 0
        ):
            with self.assertRaisesRegex(ValidationError, "work limit"):
                validate_detailed_descendant_preview(report)

        report._db.get_family_from_handle = lambda _handle: SimpleNamespace(
            get_child_ref_list=lambda: [SimpleNamespace(ref=None)]
        )
        validate_detailed_descendant_preview(report)
        report.inc_paths = True
        family = SimpleNamespace(
            get_child_ref_list=lambda: [],
            get_mother_handle=lambda: "root",
            get_father_handle=lambda: None,
        )
        report._db.get_person_from_handle = lambda handle: SimpleNamespace(
            get_family_handle_list=lambda: ["family"],
            get_main_parents_family_handle=lambda: "family",
        )
        report._db.get_family_from_handle = lambda _handle: family
        with self.assertRaisesRegex(ValidationError, "cycle"):
            validate_detailed_descendant_preview(report)

    def test_detailed_ancestor_adapter_renders_both_native_formats(self) -> None:
        """Sosa numbering and collapsed ancestry match PDF and PostScript."""
        father, mother, shared = (
            self.add_ancestor(label)
            for label in ("Fictional father", "Fictional mother", "Shared ancestor")
        )
        self.add_parents(self.person, father, mother)
        self.add_parents(father, shared)
        self.add_parents(mother, shared)

        for renderer in (PdfDoc, PsDoc):
            dialog = self.dialog("det_ancestor_report", renderer)
            dialog.options.menu.get_option_by_name("gen").set_value(3)
            dialog.options.menu.get_option_by_name("inc_id").set_value(True)
            before = capture_report(dialog)
            self.assertGreater(self.assert_pdf_parity(dialog, DetAncestorReport), 0)
            self.assertEqual(capture_report(dialog), before)
            self.assertEqual(
                self.destination.read_bytes(),
                b"Existing destination must remain intact",
            )

    def test_detailed_ancestor_preflight_refuses_cycles_before_output(self) -> None:
        """A path-local ancestry cycle refuses the complete detached report."""
        father = self.add_ancestor("Fictional father")
        self.add_parents(self.person, father)
        self.add_parents(father, self.person)
        dialog = self.dialog("det_ancestor_report")
        dialog.options.menu.get_option_by_name("gen").set_value(3)
        with patch.object(DetAncestorReport, "write_report") as write:
            with self.assertRaisesRegex(ValidationError, "cycle"):
                record_preview(dialog, DetAncestorReport)
        write.assert_not_called()

    def test_detailed_ancestor_preflight_bounds_expansion_and_map_scans(self) -> None:
        """Repeated ancestry and duplicate scans fail before report recording."""
        ancestors = [
            self.add_ancestor("Fictional collapse %d" % number) for number in range(4)
        ]
        for child, parent in zip(ancestors, ancestors[1:]):
            self.add_parents(child, parent, parent)
        dialog = self.dialog("det_ancestor_report")
        dialog.options.menu.get_option_by_name("pid").set_value(ancestors[0].gramps_id)
        dialog.options.menu.get_option_by_name("gen").set_value(5)
        with patch(
            "gramps.gui.plug.report._preview.MAX_DETAILED_ANCESTRAL_PREVIEW_WORK", 4
        ):
            with self.assertRaisesRegex(ValidationError, "preview limit"):
                validate_detailed_ancestor_preview(
                    DetAncestorReport(self.database, dialog.options, PreviewUser())
                )

        dialog.options.menu.get_option_by_name("gen").set_value(3)
        with patch(
            "gramps.gui.plug.report._preview.MAX_DETAILED_ANCESTRAL_MAP_SCANS", 0
        ):
            with self.assertRaisesRegex(ValidationError, "numbering"):
                record_preview(dialog, DetAncestorReport)

    def test_detailed_ancestor_preflight_bounds_child_membership_scan(self) -> None:
        """The old report's map-membership scan is charged only when used."""
        spouse = self.add_ancestor("Fictional spouse")
        family = Family()
        family.set_father_handle(spouse.handle)
        family.set_mother_handle(self.person.handle)
        with DbTxn("Fictional report spouse family", self.database) as txn:
            self.database.add_family(family, txn)
            self.person.add_family_handle(family.handle)
            self.database.commit_person(self.person, txn)

        dialog = self.dialog("det_ancestor_report")
        dialog.options.menu.get_option_by_name("gen").set_value(1)
        dialog.options.menu.get_option_by_name("omitda").set_value(False)
        with patch(
            "gramps.gui.plug.report._preview.MAX_DETAILED_ANCESTRAL_MAP_SCANS", 0
        ):
            with self.assertRaisesRegex(ValidationError, "numbering"):
                record_preview(dialog, DetAncestorReport)

    def test_kinship_adapter_matches_native_output_and_restores_calculator(
        self,
    ) -> None:
        """The preview preserves kin grouping and shared calculator selection."""
        father, mother, sibling = (
            self.add_ancestor(label)
            for label in ("Fictional parent one", "Fictional parent two", "Sibling")
        )
        self.add_kinship_family(father, mother, [self.person, sibling])
        dialog = self.dialog("kinship_report")
        dialog.options.menu.get_option_by_name("maxdescend").set_value(2)
        dialog.options.menu.get_option_by_name("maxascend").set_value(2)
        before = capture_report(dialog)

        import gramps.gen.relationship as relationship

        previous_calculator = getattr(relationship, "__RELCALC_CLASS")
        marker = object()
        setattr(relationship, "__RELCALC_CLASS", marker)
        try:
            record_preview(dialog, KinshipReport)
            self.assertIs(getattr(relationship, "__RELCALC_CLASS"), marker)
            self.assertEqual(capture_report(dialog), before)
            self.assertGreater(self.assert_pdf_parity(dialog, KinshipReport), 0)
        finally:
            setattr(relationship, "__RELCALC_CLASS", previous_calculator)

    def test_end_of_line_adapter_preserves_native_output_and_cycles(self) -> None:
        """End-of-line cycle endpoints and PDF/PostScript pages stay native."""
        father = self.add_ancestor("Fictional end-of-line parent")
        self.add_parents(self.person, father)
        self.add_parents(father, self.person)
        for renderer in (PdfDoc, PsDoc):
            dialog = self.dialog("endofline_report", renderer)
            before = capture_report(dialog)
            self.assertGreater(self.assert_pdf_parity(dialog, EndOfLineReport), 0)
            self.assertEqual(capture_report(dialog), before)
            self.assertEqual(
                self.destination.read_bytes(),
                b"Existing destination must remain intact",
            )

    def test_end_of_line_preview_refuses_expansion_before_page_output(self) -> None:
        """Detached preview refuses excess traversal before recording pages."""
        parent = self.add_ancestor("Fictional end-of-line parent")
        self.add_parents(self.person, parent)
        dialog = self.dialog("endofline_report")
        with patch(
            "gramps.plugins.textreport.endoflinereport.MAX_END_OF_LINE_PREVIEW_WORK",
            1,
        ):
            with patch.object(EndOfLineReport, "write_report") as write:
                with self.assertRaisesRegex(ValidationError, "too large"):
                    record_preview(dialog, EndOfLineReport)
        write.assert_not_called()

    def test_birthday_preview_preserves_output_and_calculator_state(self) -> None:
        """Birthday pages match native output and restore shared state."""
        event = Event()
        event.set_type(EventType.BIRTH)
        date = Date()
        date.set_yr_mon_day(1980, 4, 5)
        event.set_date_object(date)
        with DbTxn("Fictional birthday event", self.database) as txn:
            self.database.add_event(event, txn)
            reference = EventRef()
            reference.ref = event.handle
            self.person.add_event_ref(reference)
            self.person.set_birth_ref(reference)
            self.database.commit_person(self.person, txn)

        import gramps.gen.relationship as relationship

        previous_calculator = getattr(relationship, "__RELCALC_CLASS")
        marker = object()
        try:
            with patch(
                "gramps.gen.plug.report.utils.get_person_filters",
                return_value=[GenericFilter()],
            ):
                for renderer in (PdfDoc, PsDoc):
                    dialog = self.dialog("birthday_report", renderer)
                    before = capture_report(dialog)
                    setattr(relationship, "__RELCALC_CLASS", marker)
                    record_preview(dialog, BirthdayReport)
                    self.assertIs(getattr(relationship, "__RELCALC_CLASS"), marker)
                    self.assertEqual(capture_report(dialog), before)
                    self.assertGreater(
                        self.assert_pdf_parity(dialog, BirthdayReport), 0
                    )
                    self.assertEqual(
                        self.destination.read_bytes(),
                        b"Existing destination must remain intact",
                    )
        finally:
            setattr(relationship, "__RELCALC_CLASS", previous_calculator)

    def test_birthday_preview_refuses_excess_people_before_output(self) -> None:
        """An excessive filtered birthday set is refused without report pages."""
        self.add_ancestor("Fictional second birthday person")
        with patch(
            "gramps.gen.plug.report.utils.get_person_filters",
            return_value=[GenericFilter()],
        ):
            dialog = self.dialog("birthday_report")
            with patch(
                "gramps.plugins.textreport.birthdayreport.MAX_BIRTHDAY_PREVIEW_WORK",
                1,
            ):
                with patch.object(BirthdayReport, "print_page") as print_page:
                    with self.assertRaisesRegex(
                        ValidationError, "birthday details exceed"
                    ):
                        record_preview(dialog, BirthdayReport)
        print_page.assert_not_called()

    def test_place_report_preview_preserves_both_centre_modes(self) -> None:
        """Event/person Place Report pages preserve selected-place semantics."""
        place = Place()
        place.set_title("Fictional preview place")
        event = Event()
        event.set_type(EventType.BIRTH)
        event.set_place_handle(place.handle)
        date = Date()
        date.set_yr_mon_day(1890, 3, 8)
        event.set_date_object(date)
        with DbTxn("Fictional place report data", self.database) as txn:
            self.database.add_place(place, txn)
            self.database.add_event(event, txn)
            reference = EventRef()
            reference.ref = event.handle
            self.person.add_event_ref(reference)
            self.person.set_birth_ref(reference)
            self.database.commit_person(self.person, txn)

        custom_filters = SimpleNamespace(
            filter_namespaces={}, get_filters=lambda _category: []
        )
        with patch("gramps.gen.filters.CustomFilters", custom_filters):
            for center in ("Event", "Person"):
                for renderer in (PdfDoc, PsDoc):
                    dialog = self.dialog("place_report", renderer)
                    dialog.options.menu.get_option_by_name("places").set_value(
                        place.gramps_id
                    )
                    dialog.options.menu.get_option_by_name("center").set_value(center)
                    before = capture_report(dialog)
                    self.assertGreater(self.assert_pdf_parity(dialog, PlaceReport), 0)
                    self.assertEqual(capture_report(dialog), before)
                    self.assertEqual(
                        self.destination.read_bytes(),
                        b"Existing destination must remain intact",
                    )

    def test_place_report_preview_refuses_large_output_before_recording(self) -> None:
        """Excess linked records are refused before a Place Report page exists."""
        place = Place()
        place.set_title("Fictional preview place")
        with DbTxn("Fictional place report data", self.database) as txn:
            self.database.add_place(place, txn)
        with patch(
            "gramps.gen.filters.CustomFilters",
            SimpleNamespace(filter_namespaces={}, get_filters=lambda _category: []),
        ):
            dialog = self.dialog("place_report")
            dialog.options.menu.get_option_by_name("places").set_value(place.gramps_id)
            with patch("gramps.gui.plug.report._preview.MAX_PLACE_PREVIEW_WORK", 1):
                with patch.object(PlaceReport, "write_report") as write:
                    with self.assertRaisesRegex(ValidationError, "exceed the preview"):
                        record_preview(dialog, PlaceReport)
        write.assert_not_called()

    def test_kinship_preflight_refuses_cycle_and_excess_work(self) -> None:
        """Directional graph cycles and over-budget expansion stop before output."""
        root = "root"
        child = "child"
        families = {
            "down": SimpleNamespace(
                get_child_ref_list=lambda: [
                    SimpleNamespace(get_reference_handle=lambda: child)
                ],
                get_father_handle=lambda: None,
                get_mother_handle=lambda: None,
            ),
            "cycle": SimpleNamespace(
                get_child_ref_list=lambda: [
                    SimpleNamespace(get_reference_handle=lambda: root)
                ],
                get_father_handle=lambda: None,
                get_mother_handle=lambda: None,
            ),
        }
        people = {
            root: SimpleNamespace(
                get_family_handle_list=lambda: ["down"],
                get_main_parents_family_handle=lambda: None,
            ),
            child: SimpleNamespace(
                get_family_handle_list=lambda: ["cycle"],
                get_main_parents_family_handle=lambda: None,
            ),
        }
        report = SimpleNamespace(
            person=SimpleNamespace(get_handle=lambda: root),
            database=SimpleNamespace(
                get_person_from_handle=lambda handle: people.get(handle),
                get_family_from_handle=lambda handle: families.get(handle),
            ),
            max_descend=4,
            max_ascend=1,
            inc_spouses=False,
            inc_aunts=True,
            inc_cousins=True,
        )
        with self.assertRaisesRegex(ValidationError, "cycle"):
            validate_kinship_preview(report)
        with patch("gramps.gui.plug.report._preview.MAX_KINSHIP_PREVIEW_WORK", 1):
            with self.assertRaisesRegex(ValidationError, "preview limit"):
                validate_kinship_preview(report)

    def test_legacy_addon_options_and_explicit_cancel(self) -> None:
        """Legacy custom controls survive without a menu-based preview adapter."""
        dialog = self.dialog()
        dialog.raw_name = "fictional-addon"
        dialog.options = object()
        pane = ReportPreview(dialog, Mock)
        self.widgets.append(pane)
        self.assertFalse(pane.generate.get_sensitive())
        self.assertIn("original report options", pane.status.get_text().casefold())
        self.assertEqual(dialog.notebook.get_n_pages(), 1)
        native = ReportPreview(self.dialog(), SummaryReport)
        self.widgets.append(native)
        native.cb_generate(Gtk.Button())
        self.assertNotEqual(native.job, 0)
        native.cb_generate(Gtk.Button())
        self.assertEqual(native.job, 0)
        self.assertIsNone(native.document)
        self.assertIn("cancelled", native.status.get_text())


if __name__ == "__main__":
    unittest.main()
