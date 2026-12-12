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
"""Book catalogue presentation around the original native composition actions."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from types import SimpleNamespace
from typing import Any
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.plug.report import Book, BookList
from gramps.gui.glade import Glade
from gramps.gui.listmodel import ListModel
from gramps.gui.plug.report._bookdialog import BookListDisplay, BookSelector
from gramps.gui.plug.report._bookworkspace import BookWorkspace


# -------------------------------------------------------------------------
# BookWorkspaceTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class BookWorkspaceTest(unittest.TestCase):
    """Keep report identity, section order and explicit native actions unchanged."""

    def setUp(self) -> None:
        """Use real widgets and model callbacks without opening saved books."""
        self.selector: Any = object.__new__(BookSelector)
        selector = self.selector
        selector.xml = Glade("book.glade", toplevel="top")
        selector.window = selector.xml.toplevel
        selector.name_entry = selector.xml.get_object("name_entry")
        selector.avail_tree = selector.xml.get_object("avail_tree")
        selector.book_tree = selector.xml.get_object("book_tree")
        selector.avail_model = ListModel(
            selector.avail_tree, [("Name", 0, 200), ("Type", 1, 80), ("", -1, 0)]
        )
        selector.book_model = ListModel(
            selector.book_tree,
            [("Name", -1, 200), ("Type", -1, 80), ("", -1, 0), ("Subject", -1, 50)],
        )
        selector.avail_nr_cols = 3
        selector.book_nr_cols = 4
        selector._db = Mock()
        selector.dbstate = Mock()
        selector.uistate = Mock()
        selector.track = []
        selector.book = Book()
        selector.book_list = Mock()
        selector.book_list.get_load_error.return_value = None
        selector._book_write_error = None
        selector.book_read_status = Gtk.Label()
        selector.book_read_retry = Gtk.Button()
        selector.available_reports = [
            (("Alpha", "Text", "alpha-id"), "alpha text alpha-id birth evidence"),
            (("Björk", "Drawing", "drawing-id"), "björk drawing drawing-id genealogy"),
            (
                ("Unsupported", "Unsupported", "addon-id"),
                "unsupported addon-id third party",
            ),
        ]
        for data, _metadata in selector.available_reports:
            selector.avail_model.add(list(data))
        for ident, method in (
            ("button52", selector.on_add_clicked),
            ("button53", selector.on_remove_clicked),
            ("button54", selector.on_up_clicked),
            ("button55", selector.on_down_clicked),
            ("button56", selector.on_setup_clicked),
            ("button61", selector.on_clear_clicked),
        ):
            selector.xml.get_object(ident).connect("clicked", method)
        self.workspace = BookWorkspace(selector)
        self.option_init = patch(
            "gramps.gui.plug.report._bookdialog._initialize_options"
        )
        self.option_init.start()
        self.addCleanup(self.option_init.stop)

    def tearDown(self) -> None:
        """Destroy native controls and cancel pending search/layout work."""
        self.selector.window.destroy()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)

    def search(self, text: str) -> None:
        """Apply a query synchronously instead of waiting for the entry debounce."""
        self.workspace.search.set_text(text)
        self.workspace.cb_search(self.workspace.search)

    def add_section(self, ident: str, subject: str) -> Any:
        """Invoke native Add using an independently configured fictional item."""
        self.search(ident)
        item = Mock()
        item.option_class = SimpleNamespace(
            get_subject=lambda: subject,
            handler=SimpleNamespace(
                options_dict={}, set_default_stylesheet_name=Mock()
            ),
        )
        with patch(
            "gramps.gui.plug.report._bookdialog.BookItem", return_value=item
        ) as factory:
            self.workspace.buttons["button52"].clicked()
        factory.assert_called_once_with(self.selector._db, ident)
        return item

    def make_saved_book(self, name: str, sections: list[tuple[str, dict]]) -> Book:
        """Build a saved book with fictional report sections and options."""
        book = Book()
        book.set_name(name)
        book.set_dbname(self.selector._db.get_save_path())
        for report_id, options in sections:
            item = Mock()
            item.get_name.return_value = report_id
            item.get_style_name.return_value = "fictional-style"
            item.option_class.handler.options_dict = options
            book.append_item(item)
        return book

    @staticmethod
    def make_loaded_item(report_id: str, subject: str, options: dict) -> Mock:
        """Build a loaded fictional report section with native option state."""
        item = Mock()
        item.get_name.return_value = report_id
        item.get_translated_name.return_value = f"Fictional {report_id}"
        item.get_category.return_value = "Fictional category"
        item.option_class.get_subject.return_value = subject
        item.option_class.handler.options_dict = options
        item.option_class.menu.get_option_by_name.return_value = None
        return item

    def prepare_managed_close(self) -> None:
        """Replace window-manager side effects while exercising its close guard."""
        self.selector.opened = True
        self.selector.parent_window = Mock()
        self.selector.other_modal_window = False
        self.selector._save_position = Mock()
        self.selector._save_size = Mock()
        self.selector.clean_up = Mock()
        self.selector.uistate.gwm.close_track = Mock()

    def make_persistable_book(self, name: str, report_id: str, value: str) -> Book:
        """Create one serializable fictional saved-report item."""
        book = Book()
        book.set_name(name)
        book.set_dbname("fictional-tree")
        item = Mock()
        item.get_name.return_value = report_id
        item.get_translated_name.return_value = f"Fictional {report_id}"
        item.get_style_name.return_value = "fictional-style"
        item.option_class.handler.options_dict = {"fictional_option": value}
        book.append_item(item)
        return book

    def make_saved_book_list(self, path: Path, names: list[str]) -> BookList:
        """Create an isolated saved-book list with fictional report content."""
        book_list = BookList.__new__(BookList)
        book_list._load_error = None
        book_list._file_signature = None
        book_list.dbase = self.selector._db
        book_list.file = path
        book_list._file_signature = book_list._read_file_signature()
        book_list.bookmap = {
            name: self.make_persistable_book(name, f"id-{index}", f"option-{index}")
            for index, name in enumerate(names)
        }
        book_list._needs_saving = False
        return book_list

    def make_book_list_dialog(self, book_list: BookList) -> BookListDisplay:
        """Build the real GTK saved-book dialog without entering its modal loop."""
        with patch.object(BookListDisplay, "run_dialog", return_value=None):
            return BookListDisplay(book_list, dosave=True)

    def run_book_list_dialog(
        self, display: BookListDisplay, actions: list[Any]
    ) -> None:
        """Drive native dialog response buttons from the GTK main context."""
        for action in actions:
            GLib.idle_add(action)
        display.run_dialog()

    def reload_book_list(self, book_list: BookList) -> BookList:
        """Parse an isolated saved book file with fictional report items."""
        reloaded = BookList.__new__(BookList)
        reloaded._load_error = None
        reloaded._file_signature = None
        reloaded.dbase = book_list.dbase
        reloaded.file = book_list.file
        reloaded.bookmap = {}
        reloaded._needs_saving = False
        items = [
            self.make_loaded_item(f"loaded-{index}", "Fictional", {})
            for index, _name in enumerate(book_list.get_book_names())
        ]
        with patch("gramps.gen.plug.report._book.BookItem", side_effect=items):
            reloaded.parse()
        return reloaded

    def test_metadata_search_adds_correct_native_id_without_loading(self) -> None:
        """Filtering rebuilds base rows so native selection iterators stay valid."""
        with patch("gramps.gui.plug.report._bookdialog.BookItem") as factory:
            self.search("B JÖRK".replace(" ", ""))
            self.assertEqual(len(self.selector.avail_model.model), 1)
            self.search("birth evidence")
            self.assertEqual(len(self.selector.avail_model.model), 1)
            self.search("third party")
            self.assertEqual(len(self.selector.avail_model.model), 1)
            self.search("nothing matches")
            self.assertTrue(self.workspace.empty.get_visible())
            self.assertFalse(self.workspace.buttons["button52"].get_sensitive())
            factory.assert_not_called()
        self.selector.book_list.assert_not_called()
        self.assertEqual(self.selector.book.get_item_list(), [])
        self.add_section("drawing-id", "Selected person")
        self.assertEqual(len(self.selector.book.get_item_list()), 1)

    def test_enter_filters_latest_query_without_adding_and_handles_no_match(
        self,
    ) -> None:
        """Enter applies immediate text, with Add section remaining explicit."""
        self.selector.window.show_all()
        self.selector.window.present()
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        focus_available = self.selector.window.is_active()
        self.workspace.search.grab_focus()
        self.workspace.search.set_text("Björk")
        with (
            patch("gramps.gui.plug.report._bookdialog.BookItem") as factory,
            patch("gramps.gui.plug.report._bookdialog.BookItemDialog") as options,
        ):
            self.workspace.cb_focus_catalogue(self.workspace.search)
            model, selected = self.selector.avail_model.get_selected()
            self.assertIsNotNone(selected)
            self.assertEqual(model.get_value(selected, 2), "drawing-id")
            if focus_available:
                self.assertTrue(self.selector.avail_tree.has_focus())
            self.assertEqual(self.selector.book.get_item_list(), [])
            factory.assert_not_called()
            options.assert_not_called()
            self.selector.book_list.assert_not_called()

            self.workspace.search.grab_focus()
            self.workspace.search.set_text("no matching report")
            self.workspace.cb_focus_catalogue(self.workspace.search)
            self.assertEqual(len(self.selector.avail_model.model), 0)
            self.assertTrue(self.workspace.search.has_focus())
            self.assertTrue(self.workspace.empty.get_visible())
            factory.assert_not_called()
            options.assert_not_called()
            self.selector.book_list.assert_not_called()

        self.workspace.closed = True
        self.workspace.search.set_text("alpha")
        self.workspace.cb_focus_catalogue(self.workspace.search)
        self.assertEqual(len(self.selector.avail_model.model), 0)

    def test_duplicate_sections_keep_exact_instances_and_options_on_reorder(
        self,
    ) -> None:
        """Repeated report types are independent sections, never keyed by plugin ID."""
        first = self.add_section("alpha-id", "First subject")
        second = self.add_section("alpha-id", "Second subject")
        self.selector.book_model.select_row(1)
        self.workspace.buttons["button54"].clicked()
        self.assertIs(self.selector.book.get_item(0), second)
        self.assertIs(self.selector.book.get_item(1), first)
        self.assertFalse(self.workspace.buttons["button54"].get_sensitive())
        self.assertTrue(self.workspace.buttons["button55"].get_sensitive())
        self.workspace.buttons["button55"].clicked()
        self.assertIs(self.selector.book.get_item(0), first)
        self.assertIs(self.selector.book.get_item(1), second)
        self.assertFalse(self.workspace.buttons["button55"].get_sensitive())
        renderer = Gtk.CellRendererText()
        row = self.selector.book_model.model.get_iter_first()
        self.workspace.cb_section_number(
            None, renderer, self.selector.book_model.model, row
        )
        self.assertEqual(renderer.get_property("text"), "1")
        self.workspace.buttons["button53"].clicked()
        self.assertEqual(self.selector.book.get_item_list(), [first])
        self.assertEqual(self.workspace.section_count.get_text(), "1 section")

    def test_search_retains_composition_order_and_selection_identity(self) -> None:
        """Catalogue queries cannot change section values or book settings."""
        first = self.add_section("alpha-id", "First")
        second = self.add_section("drawing-id", "Second")
        self.selector.book.set_margins([1, 2, 3, 4])
        self.selector.book_model.select_row(1)
        self.search("drawing")
        self.search("")
        model, selected = self.selector.avail_model.get_selected()
        self.assertEqual(model.get_value(selected, 2), "drawing-id")
        self.assertEqual(self.selector.book.get_item_list(), [first, second])
        self.assertEqual(self.selector.book_model.get_selected_row(), 1)
        self.assertEqual(self.selector.book.get_margins(), [1, 2, 3, 4])
        self.assertEqual(self.selector.book_list.mock_calls, [])

    def test_section_options_route_to_selected_duplicate(self) -> None:
        """The full native options dialog receives the selected instance."""
        self.add_section("alpha-id", "First")
        selected = self.add_section("alpha-id", "Second")
        self.selector.book_model.select_row(1)
        selected.option_class.menu = Mock()
        dialog = Mock()
        dialog.window.run.return_value = Gtk.ResponseType.CANCEL
        with patch(
            "gramps.gui.plug.report._bookdialog.BookItemDialog", return_value=dialog
        ) as factory:
            self.workspace.buttons["button56"].clicked()
        factory.assert_called_once_with(
            self.selector.dbstate, self.selector.uistate, selected, []
        )
        dialog.close.assert_called_once()

    def test_native_clear_and_empty_selection_remain_available(self) -> None:
        """Controls distinguish an empty book and selection without hidden commands."""
        if self.workspace.section_guidance is None:
            self.fail("Missing section guidance")
        self.assertFalse(self.workspace.buttons["button53"].get_sensitive())
        self.assertFalse(self.selector.xml.get_object("button13").get_sensitive())
        self.assertEqual(
            self.workspace.section_guidance.get_text(),
            "Choose an available report and select Add section to start this book.",
        )
        self.assertEqual(self.selector.book_list.mock_calls, [])
        self.add_section("alpha-id", "First")
        self.assertTrue(self.selector.xml.get_object("button13").get_sensitive())
        self.assertEqual(
            self.workspace.section_guidance.get_text(),
            "Sections appear in this order. Select a section to configure it.",
        )
        self.selector.book_model.select_row(0)
        self.workspace.buttons["button53"].clicked()
        self.assertFalse(self.selector.xml.get_object("button13").get_sensitive())
        self.assertEqual(
            self.workspace.section_guidance.get_text(),
            "Choose an available report and select Add section to start this book.",
        )
        self.add_section("alpha-id", "Second")
        with patch(
            "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
        ) as confirmation:
            confirmation.return_value.run.return_value = Gtk.ResponseType.OK
            self.workspace.buttons["button61"].clicked()
            confirmation.return_value.set_default_response.assert_called_with(
                Gtk.ResponseType.CANCEL
            )
        self.assertEqual(
            confirmation.call_args.kwargs["text"],
            "Clear all sections from this book?",
        )
        self.assertIn(
            "Saved books remain unchanged",
            confirmation.return_value.format_secondary_text.call_args.args[0],
        )
        self.assertEqual(self.selector.book.get_item_list(), [])
        self.assertEqual(self.workspace.section_count.get_text(), "0 sections")
        self.assertEqual(
            self.workspace.section_guidance.get_text(),
            "Choose an available report and select Add section to start this book.",
        )
        self.assertFalse(self.selector.xml.get_object("button13").get_sensitive())
        self.selector.book_list.assert_not_called()
        for ident in ("button63", "button64"):
            self.assertTrue(self.workspace.buttons[ident].get_sensitive())

    def test_clear_book_cancel_preserves_toolbar_and_context_menu_state(self) -> None:
        """Either entry point can cancel without losing section state or options."""
        first = self.add_section("alpha-id", "First")
        second = self.add_section("alpha-id", "Second")
        first_option = object()
        second_option = object()
        first.option_class.options_dict = {"fictional": first_option}
        second.option_class.options_dict = {"fictional": second_option}
        self.selector.book_model.select_row(1)
        items = self.selector.book.get_item_list()
        before = list(items)

        with patch(
            "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
        ) as confirmation:
            confirmation.return_value.run.return_value = Gtk.ResponseType.CANCEL
            self.workspace.buttons["button61"].clicked()
        confirmation.return_value.set_default_response.assert_called_with(
            Gtk.ResponseType.CANCEL
        )
        self.assertEqual(self.selector.book.get_item_list(), before)
        self.assertIs(self.selector.book.get_item_list()[0], first)
        self.assertIs(self.selector.book.get_item_list()[1], second)
        self.assertEqual(self.selector.book_model.get_selected_row(), 1)
        self.assertIs(first.option_class.options_dict["fictional"], first_option)
        self.assertIs(second.option_class.options_dict["fictional"], second_option)

        with (
            patch(
                "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
            ) as confirmation,
            patch("gramps.gui.plug.report._bookdialog.Gtk.Menu.popup_at_pointer"),
        ):
            confirmation.return_value.run.return_value = Gtk.ResponseType.CANCEL
            self.selector.build_book_context_menu(None)
            clear = next(
                item
                for item in self.selector.menu1.get_children()
                if item.get_label() == "Clear the book"
            )
            clear.activate()
        self.assertEqual(self.selector.book.get_item_list(), before)
        self.assertEqual(self.selector.book_model.get_selected_row(), 1)
        self.assertIs(first.option_class.options_dict["fictional"], first_option)
        self.assertIs(second.option_class.options_dict["fictional"], second_option)

    def test_failed_saved_book_load_retains_composition_after_later_section_fails(
        self,
    ) -> None:
        """A second section failing cannot replace current book data or settings."""
        current = self.add_section("alpha-id", "Current section")
        self.selector.book.set_name("Current composition")
        self.selector.book.set_margins([1, 2, 3, 4])
        self.selector.book_model.select_row(0)
        saved = self.make_saved_book(
            "Fictional saved book",
            [("first-id", {"known": "value"}), ("second-id", {"known": "value"})],
        )
        first_loaded = self.make_loaded_item("first-id", "First", {"known": "value"})

        with (
            patch(
                "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
            ) as confirmation,
            patch(
                "gramps.gui.plug.report._bookdialog.BookItem",
                side_effect=[first_loaded, RuntimeError("missing fictional add-on")],
            ) as factory,
            patch("gramps.gui.plug.report._bookdialog.WarningDialog") as warning,
        ):
            confirmation.return_value.run.return_value = Gtk.ResponseType.OK
            self.assertFalse(self.selector.open_book(saved))

        self.assertEqual(factory.call_count, 2)
        self.assertEqual(self.selector.book.get_item_list(), [current])
        self.assertIs(self.selector.book.get_item(0), current)
        self.assertEqual(self.selector.book.get_name(), "Current composition")
        self.assertEqual(self.selector.book.get_margins(), [1, 2, 3, 4])
        self.assertEqual(self.selector.book_model.get_selected_row(), 0)
        self.assertEqual(warning.call_args.args[0], "Unable to open saved book")
        self.assertIn("composition has been retained", warning.call_args.args[1])
        self.selector.book_list.assert_not_called()

    def test_unknown_saved_option_is_retained_and_book_opens(self) -> None:
        """An option missing from a newly loaded add-on is kept, not fatal."""
        self.add_section("alpha-id", "Current section")
        self.selector.book.set_name("Current composition")
        self.selector.book_model.select_row(0)
        saved = self.make_saved_book(
            "Fictional saved book", [("new-id", {"removed": 7})]
        )
        loaded = self.make_loaded_item("new-id", "New subject", {"renamed": 9})

        with (
            patch(
                "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
            ) as confirmation,
            patch("gramps.gui.plug.report._bookdialog.BookItem", return_value=loaded),
            patch("gramps.gui.plug.report._bookdialog.WarningDialog") as warning,
        ):
            confirmation.return_value.run.return_value = Gtk.ResponseType.OK
            self.assertTrue(self.selector.open_book(saved))

        loaded.set_option_values.assert_called_once_with({"removed": 7})
        self.assertIs(self.selector.book.get_item(0), loaded)
        self.assertEqual(self.selector.book.get_name(), "Fictional saved book")
        warning.assert_not_called()
        self.selector.book_list.assert_not_called()

    def test_open_and_manage_saved_book_failures_keep_current_name_and_sections(
        self,
    ) -> None:
        """Both saved-book entry points retain the current composition on failure."""
        for handler_name in ("on_open_clicked", "on_edit_clicked"):
            with self.subTest(handler=handler_name):
                self.selector.book.clear()
                self.selector.book_model.clear()
                current = self.add_section("alpha-id", "Current section")
                self.selector.book_model.select_row(0)
                self.selector.book.set_name("Current composition")
                self.selector.name_entry.set_text("Current composition")
                saved = self.make_saved_book(
                    "Fictional saved book", [("missing-id", {"known": 1})]
                )
                display = Mock(selection=saved)
                with (
                    patch(
                        "gramps.gui.plug.report._bookdialog.BookListDisplay",
                        return_value=display,
                    ),
                    patch(
                        "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
                    ) as confirmation,
                    patch(
                        "gramps.gui.plug.report._bookdialog.BookItem",
                        side_effect=RuntimeError("fictional add-on unavailable"),
                    ),
                    patch("gramps.gui.plug.report._bookdialog.WarningDialog"),
                ):
                    confirmation.return_value.run.return_value = Gtk.ResponseType.OK
                    getattr(self.selector, handler_name)(Gtk.Button())

                self.assertIs(self.selector.book.get_item(0), current)
                self.assertEqual(self.selector.book.get_name(), "Current composition")
                self.assertEqual(
                    self.selector.name_entry.get_text(), "Current composition"
                )
                self.assertEqual(self.selector.book_model.get_selected_row(), 0)

    def test_successful_saved_book_load_replaces_composition_once(self) -> None:
        """Successful load applies ordered sections, settings and saved identity."""
        current = self.add_section("alpha-id", "Current section")
        self.selector.book.set_name("Current composition")
        self.selector.book.set_margins([1, 2, 3, 4])
        original_book = self.selector.book
        saved = self.make_saved_book(
            "Fictional saved book",
            [("first-id", {"known": "first"}), ("second-id", {"known": "second"})],
        )
        saved.set_paper_name("Fictional paper")
        saved.set_orientation(0)
        saved.set_margins([5, 6, 7, 8])
        first = self.make_loaded_item("first-id", "First subject", {"known": None})
        second = self.make_loaded_item("second-id", "Second subject", {"known": None})

        with (
            patch(
                "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
            ) as confirmation,
            patch(
                "gramps.gui.plug.report._bookdialog.BookItem",
                side_effect=[first, second],
            ) as factory,
        ):
            confirmation.return_value.run.return_value = Gtk.ResponseType.OK
            self.assertTrue(self.selector.open_book(saved))

        self.assertIs(self.selector.book, original_book)
        self.assertEqual(self.selector.book.get_name(), "Fictional saved book")
        self.assertEqual(self.selector.book.get_item_list(), [first, second])
        self.assertIs(self.selector.book.get_item(0), first)
        self.assertIs(self.selector.book.get_item(1), second)
        self.assertEqual(self.selector.book.get_paper_name(), "Fictional paper")
        self.assertEqual(self.selector.book.get_orientation(), 0)
        self.assertEqual(self.selector.book.get_margins(), [5, 6, 7, 8])
        self.assertEqual(len(self.selector.book_model.model), 2)
        self.assertEqual(
            self.selector.book_model.model.get_value(
                self.selector.book_model.model.get_iter_first(), 2
            ),
            "First subject",
        )
        self.assertEqual(factory.call_count, 2)
        self.selector.book_list.assert_not_called()
        self.assertNotIn(current, self.selector.book.get_item_list())

    def test_cancel_or_close_keeps_current_book_before_loading_saved_sections(
        self,
    ) -> None:
        """Keep current is the default and Escape/window close cancel replacement."""
        first = self.add_section("alpha-id", "First current section")
        second = self.add_section("alpha-id", "Second current section")
        first_option = object()
        second_option = object()
        first.option_class.options_dict = {"fictional": first_option}
        second.option_class.options_dict = {"fictional": second_option}
        self.selector.book_model.select_row(1)
        self.selector.book.set_name("Current composition")
        self.selector.book.set_paper_name("Current paper")
        self.selector.book.set_margins([1, 2, 3, 4])
        self.selector.book.set_output("current-output")
        self.selector.name_entry.set_text("Current composition")
        saved = self.make_saved_book("Fictional saved book", [("new-id", {"known": 1})])

        for handler_name, response in (
            ("on_open_clicked", Gtk.ResponseType.CANCEL),
            ("on_edit_clicked", Gtk.ResponseType.DELETE_EVENT),
        ):
            with self.subTest(handler=handler_name, response=response):
                display = Mock(selection=saved)
                with (
                    patch(
                        "gramps.gui.plug.report._bookdialog.BookListDisplay",
                        return_value=display,
                    ),
                    patch(
                        "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
                    ) as confirmation,
                    patch("gramps.gui.plug.report._bookdialog.BookItem") as factory,
                ):
                    confirmation.return_value.run.return_value = response
                    getattr(self.selector, handler_name)(Gtk.Button())

                confirmation.assert_called_once()
                self.assertIn(
                    "Open ‘Fictional saved book’ and replace the current composition?",
                    confirmation.call_args.kwargs["text"],
                )
                self.assertIn(
                    "Unsaved changes to the current sections and settings will be lost.",
                    confirmation.return_value.format_secondary_text.call_args.args[0],
                )
                confirmation.return_value.add_button.assert_any_call(
                    "Keep current book", Gtk.ResponseType.CANCEL
                )
                confirmation.return_value.add_button.assert_any_call(
                    "Open saved book", Gtk.ResponseType.OK
                )
                confirmation.return_value.set_default_response.assert_called_once_with(
                    Gtk.ResponseType.CANCEL
                )
                confirmation.return_value.destroy.assert_called_once()
                factory.assert_not_called()
                self.assertEqual(self.selector.book.get_item_list(), [first, second])
                self.assertIs(self.selector.book.get_item(0), first)
                self.assertIs(self.selector.book.get_item(1), second)
                self.assertIs(
                    first.option_class.options_dict["fictional"], first_option
                )
                self.assertIs(
                    second.option_class.options_dict["fictional"], second_option
                )
                self.assertEqual(self.selector.book_model.get_selected_row(), 1)
                self.assertEqual(self.selector.book.get_name(), "Current composition")
                self.assertEqual(self.selector.book.get_paper_name(), "Current paper")
                self.assertEqual(self.selector.book.get_margins(), [1, 2, 3, 4])
                self.assertEqual(self.selector.book.get_output(), "current-output")
                self.assertEqual(
                    self.selector.name_entry.get_text(), "Current composition"
                )
                self.selector.book_list.assert_not_called()

    def test_empty_composition_opens_saved_book_without_confirmation(self) -> None:
        """An empty current book needs no replacement warning or add-on load."""
        saved = self.make_saved_book("Empty fictional saved book", [])
        with (
            patch("gramps.gui.plug.report._bookdialog.Gtk.MessageDialog") as confirm,
            patch("gramps.gui.plug.report._bookdialog.BookItem") as factory,
        ):
            self.assertTrue(self.selector.open_book(saved))
        confirm.assert_not_called()
        factory.assert_not_called()
        self.assertEqual(self.selector.book.get_name(), "Empty fictional saved book")
        self.assertEqual(self.selector.book.get_item_list(), [])
        self.selector.book_list.assert_not_called()

    def test_close_routes_persist_explicit_saves_once_and_reload_them(self) -> None:
        """Title-bar and Close button flush staged saves without duplicate writes."""
        with TemporaryDirectory() as directory:
            book_list = BookList.__new__(BookList)
            book_list._load_error = None
            book_list._file_signature = None
            book_list.dbase = self.selector._db
            book_list.file = Path(directory) / "fictional-books.xml"
            book_list._file_signature = book_list._read_file_signature()
            book_list.bookmap = {
                "Fictional first book": self.make_persistable_book(
                    "Fictional first book", "fictional-first", "first value"
                )
            }
            book_list._needs_saving = True
            self.selector.book_list = book_list
            self.prepare_managed_close()

            with patch.object(book_list, "save", wraps=book_list.save) as save:
                # This is the handler installed for ManagedWindow's delete-event.
                self.selector.close(self.selector.window, object())
                self.assertEqual(save.call_count, 1)
                self.assertFalse(book_list.get_needs_saving())

                book_list.set_book(
                    "Fictional second book",
                    self.make_persistable_book(
                        "Fictional second book", "fictional-second", "second value"
                    ),
                )
                book_list.set_needs_saving(True)
                self.selector.opened = True
                self.selector.on_close_clicked(None)
                self.assertEqual(save.call_count, 2)
                self.assertFalse(book_list.get_needs_saving())

                # A clean close has no write, and repeated close events are harmless.
                self.selector.opened = True
                self.selector.close(self.selector.window, object())
                self.assertEqual(save.call_count, 2)
                cleanup_count = self.selector.clean_up.call_count
                self.selector.close(self.selector.window, object())
                self.assertEqual(self.selector.clean_up.call_count, cleanup_count)

            reloaded = BookList.__new__(BookList)
            reloaded._load_error = None
            reloaded._file_signature = None
            reloaded.dbase = self.selector._db
            reloaded.file = book_list.file
            reloaded.bookmap = {}
            reloaded._needs_saving = False
            first = self.make_loaded_item(
                "fictional-first", "First", {"fictional_option": None}
            )
            second = self.make_loaded_item(
                "fictional-second", "Second", {"fictional_option": None}
            )
            with patch(
                "gramps.gen.plug.report._book.BookItem", side_effect=[first, second]
            ):
                reloaded.parse()

            self.assertEqual(
                reloaded.get_book_names(),
                ["Fictional first book", "Fictional second book"],
            )
            self.assertEqual(
                reloaded.get_book("Fictional first book")
                .get_item(0)
                .option_class.handler.options_dict["fictional_option"],
                "first value",
            )
            self.assertEqual(
                reloaded.get_book("Fictional second book")
                .get_item(0)
                .option_class.handler.options_dict["fictional_option"],
                "second value",
            )

    def test_saved_book_removal_discard_preserves_clean_and_dirty_lists(self) -> None:
        """Close discards only staged removals and retains earlier pending saves."""
        for already_dirty in (False, True):
            with (
                self.subTest(already_dirty=already_dirty),
                TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "fictional-books.xml"
                book_list = self.make_saved_book_list(
                    path, ["Fictional alpha", "Fictional beta"]
                )
                book_list.save()
                book_list.set_needs_saving(already_dirty)
                original_books = dict(book_list.bookmap)
                display = self.make_book_list_dialog(book_list)

                with patch(
                    "gramps.gui.plug.report._bookdialog.QuestionDialog2"
                ) as confirmation:
                    confirmation.return_value.run.return_value = True
                    self.run_book_list_dialog(
                        display,
                        [
                            lambda: display.xml.get_object("delete_button").clicked(),
                            lambda: display.xml.get_object("close_button").clicked(),
                        ],
                    )

                confirmation.assert_called_once()
                self.assertEqual(book_list.bookmap, original_books)
                for name, book in original_books.items():
                    self.assertIs(book_list.get_book(name), book)
                self.assertEqual(book_list.get_needs_saving(), already_dirty)
                if already_dirty:
                    book_list.save()
                reloaded = self.reload_book_list(book_list)
                self.assertEqual(reloaded.get_book_names(), sorted(original_books))
                display.top.destroy()

    def test_escape_and_window_close_use_the_discard_response_path(self) -> None:
        """Escape and title-bar dismissal discard staged rows without mutation."""
        for close_dialog in (
            lambda display: display.top.response(Gtk.ResponseType.CANCEL),
            lambda display: display.top.close(),
        ):
            with (
                self.subTest(close_route=close_dialog),
                TemporaryDirectory() as directory,
            ):
                book_list = self.make_saved_book_list(
                    Path(directory) / "fictional-books.xml",
                    ["Fictional alpha", "Fictional beta"],
                )
                original = dict(book_list.bookmap)
                display = self.make_book_list_dialog(book_list)

                def dismiss():
                    close_dialog(display)
                    return False

                with patch(
                    "gramps.gui.plug.report._bookdialog.QuestionDialog2"
                ) as confirmation:
                    confirmation.return_value.run.return_value = True
                    self.run_book_list_dialog(
                        display,
                        [
                            lambda: display.xml.get_object("delete_button").clicked(),
                            dismiss,
                        ],
                    )

                confirmation.assert_called_once()
                for name, book in original.items():
                    self.assertIs(book_list.get_book(name), book)
                self.assertFalse(book_list.get_needs_saving())
                display.top.destroy()

    def test_declining_discard_keeps_dialog_open_for_ok_response(self) -> None:
        """Keep Editing resumes the same dialog and an explicit OK can proceed."""
        with TemporaryDirectory() as directory:
            book_list = self.make_saved_book_list(
                Path(directory) / "fictional-books.xml",
                ["Fictional alpha", "Fictional beta"],
            )
            original = dict(book_list.bookmap)
            display = self.make_book_list_dialog(book_list)
            visible_on_resume = []

            def accept_after_declining():
                visible_on_resume.append(display.top.get_visible())
                display.xml.get_object("ok_button").clicked()
                return False

            with patch(
                "gramps.gui.plug.report._bookdialog.QuestionDialog2"
            ) as confirmation:

                def decline_then_schedule_accept():
                    GLib.idle_add(accept_after_declining)
                    return False

                confirmation.return_value.run.side_effect = decline_then_schedule_accept
                self.run_book_list_dialog(
                    display,
                    [
                        lambda: display.xml.get_object("delete_button").clicked(),
                        lambda: display.xml.get_object("close_button").clicked(),
                    ],
                )

            confirmation.assert_called_once()
            self.assertEqual(visible_on_resume, [True])
            self.assertEqual(book_list.get_book_names(), ["Fictional alpha"])
            self.assertTrue(book_list.get_needs_saving())
            self.assertIs(display.selection, original["Fictional alpha"])
            display.top.destroy()

    def test_ok_applies_each_saved_book_deletion_once_without_touching_composition(
        self,
    ) -> None:
        """OK applies staged deletion once and preserves current section objects."""
        with TemporaryDirectory() as directory:
            book_list = self.make_saved_book_list(
                Path(directory) / "fictional-books.xml",
                ["Fictional alpha", "Fictional beta"],
            )
            selector_item = self.add_section("alpha-id", "Current composition")
            selector_item.option_class.options_dict = {"exact": object()}
            selector_options = selector_item.option_class.options_dict
            self.selector.book.set_name("Current composition")
            display = self.make_book_list_dialog(book_list)

            with patch.object(
                book_list, "delete_book", wraps=book_list.delete_book
            ) as delete:
                self.run_book_list_dialog(
                    display,
                    [
                        lambda: display.xml.get_object("delete_button").clicked(),
                        lambda: display.xml.get_object("ok_button").clicked(),
                    ],
                )

            delete.assert_called_once_with("Fictional beta")
            self.assertEqual(book_list.get_book_names(), ["Fictional alpha"])
            self.assertTrue(book_list.get_needs_saving())
            self.assertIs(display.selection, book_list.get_book("Fictional alpha"))
            self.assertEqual(self.selector.book.get_item_list(), [selector_item])
            self.assertIs(
                self.selector.book.get_item(0).option_class.options_dict,
                selector_options,
            )
            book_list.save()
            self.assertEqual(
                self.reload_book_list(book_list).get_book_names(), ["Fictional alpha"]
            )
            display.top.destroy()

    def test_stale_replacement_blocks_all_removals_and_reports_literal_names(
        self,
    ) -> None:
        """A replaced Book makes the whole staged deletion stale and unapplied."""
        with TemporaryDirectory() as directory:
            special_name = 'Fictional "A&B" <Family> 树'
            book_list = self.make_saved_book_list(
                Path(directory) / "fictional-books.xml",
                [special_name, "Fictional beta"],
            )
            original_first = book_list.get_book(special_name)
            replacement = self.make_persistable_book(
                "Fictional beta", "replacement", "replacement option"
            )
            display = self.make_book_list_dialog(book_list)

            with patch(
                "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
            ) as message:
                diagnostic_label = Gtk.Label()
                message.return_value.get_message_area.return_value.get_children.return_value = [
                    diagnostic_label
                ]
                message.return_value.run.return_value = Gtk.ResponseType.CLOSE
                display.on_booklist_delete_clicked(None)
                display.on_booklist_delete_clicked(None)
                book_list.set_book("Fictional beta", replacement)
                self.assertFalse(display._apply_pending_deletions())

            self.assertIs(book_list.get_book(special_name), original_first)
            self.assertIs(book_list.get_book("Fictional beta"), replacement)
            self.assertFalse(book_list.get_needs_saving())
            message.assert_called_once()
            details = message.return_value.format_secondary_text.call_args.args[0]
            self.assertIn("Fictional beta", details)
            self.assertIn("No removals were applied", details)
            self.assertTrue(diagnostic_label.get_selectable())
            display.top.destroy()

    def test_last_saved_book_can_be_removed_and_pending_status_is_clear(self) -> None:
        """The last displayed row can be staged then explicitly removed by OK."""
        with TemporaryDirectory() as directory:
            book_list = self.make_saved_book_list(
                Path(directory) / "fictional-books.xml", ["Fictional only book"]
            )
            display = self.make_book_list_dialog(book_list)
            observed_status = []

            def verify_status_and_accept():
                observed_status.append(display.removal_status.get_text())
                display.xml.get_object("ok_button").clicked()
                return False

            self.run_book_list_dialog(
                display,
                [
                    lambda: display.xml.get_object("delete_button").clicked(),
                    verify_status_and_accept,
                ],
            )
            self.assertEqual(book_list.get_book_names(), [])
            self.assertEqual(len(observed_status), 1)
            self.assertIn("1 book marked for removal", observed_status[0])
            display.top.destroy()

    def test_book_list_serialization_failure_preserves_saved_bytes(self) -> None:
        """A partial serialization failure leaves the last saved file intact."""
        with TemporaryDirectory() as directory:
            book_list = BookList.__new__(BookList)
            book_list._load_error = None
            book_list._file_signature = None
            book_list.dbase = self.selector._db
            book_list.file = Path(directory) / "fictional-books.xml"
            book_list._file_signature = book_list._read_file_signature()
            book_list.bookmap = {
                "Existing fictional book": self.make_persistable_book(
                    "Existing fictional book", "existing-id", "existing value"
                )
            }
            book_list.save()
            previous_bytes = book_list.file.read_bytes()
            book_list.bookmap = {
                "Replacement fictional book": self.make_persistable_book(
                    "Replacement fictional book", "replacement-id", "new value"
                )
            }

            with patch(
                "gramps.gen.plug.report._book.type_name",
                side_effect=RuntimeError("fictional option serialization failure"),
            ):
                with self.assertRaisesRegex(RuntimeError, "fictional option"):
                    book_list.save()

            self.assertEqual(book_list.file.read_bytes(), previous_bytes)
            self.assertEqual(list(Path(directory).glob(".gramps-booklist-*.tmp")), [])

            unencodable_name = "Replacement " + chr(0xD800)
            book_list.bookmap = {
                unencodable_name: self.make_persistable_book(
                    unencodable_name, "unencodable-id", "new value"
                )
            }
            with self.assertRaises(ValueError):
                book_list.save()

            self.assertEqual(book_list.file.read_bytes(), previous_bytes)
            self.assertEqual(list(Path(directory).glob(".gramps-booklist-*.tmp")), [])

    def test_book_list_replace_failure_preserves_bytes_and_retry_reloads(self) -> None:
        """A failed replace preserves saved books and a later save reloads fully."""
        with TemporaryDirectory() as directory:
            book_list = BookList.__new__(BookList)
            book_list._load_error = None
            book_list._file_signature = None
            book_list.dbase = self.selector._db
            book_list.file = Path(directory) / "fictional-books.xml"
            book_list._file_signature = book_list._read_file_signature()
            book_list.bookmap = {
                "Existing fictional book": self.make_persistable_book(
                    "Existing fictional book", "existing-id", "existing value"
                )
            }
            book_list.save()
            previous_bytes = book_list.file.read_bytes()
            book_list.bookmap = {
                "Fictional first book": self.make_persistable_book(
                    "Fictional first book", "fictional-first", "first value"
                ),
                "Fictional second book": self.make_persistable_book(
                    "Fictional second book", "fictional-second", "second value"
                ),
            }

            with patch(
                "gramps.gen.plug.report._book.replace_config_file",
                side_effect=OSError("fictional replacement failure"),
            ):
                with self.assertRaisesRegex(OSError, "fictional replacement"):
                    book_list.save()

            self.assertEqual(book_list.file.read_bytes(), previous_bytes)
            self.assertEqual(list(Path(directory).glob(".gramps-booklist-*.tmp")), [])

            book_list.save()
            reloaded = BookList.__new__(BookList)
            reloaded._load_error = None
            reloaded._file_signature = None
            reloaded.dbase = self.selector._db
            reloaded.file = book_list.file
            reloaded.bookmap = {}
            reloaded._needs_saving = False
            first = self.make_loaded_item(
                "fictional-first", "First", {"fictional_option": None}
            )
            second = self.make_loaded_item(
                "fictional-second", "Second", {"fictional_option": None}
            )
            with patch(
                "gramps.gen.plug.report._book.BookItem", side_effect=[first, second]
            ):
                reloaded.parse()

            self.assertEqual(
                reloaded.get_book_names(),
                ["Fictional first book", "Fictional second book"],
            )
            self.assertEqual(
                reloaded.get_book("Fictional first book")
                .get_item(0)
                .option_class.handler.options_dict["fictional_option"],
                "first value",
            )
            self.assertEqual(
                reloaded.get_book("Fictional second book")
                .get_item(0)
                .option_class.handler.options_dict["fictional_option"],
                "second value",
            )

    def test_book_list_xml_attributes_round_trip_special_text(self) -> None:
        """Saved names and multiline options round-trip through valid XML."""
        book_name = 'Fictional "Family & <Friends> — 树'
        database_name = 'tree "A&B" <fictional>'
        report_id = 'report "ID" & <family>'
        translated_name = 'Résumé "History" & <家族>'
        style_name = 'Style "Print" & <雪>'
        option_name = 'Option "Title" & <引用>'
        list_option_name = 'Option "List" & <選択>'
        option_value = 'Line one & <two> "quoted"\nLine two\tTabbed\rReturned'
        list_option_values = ['First "choice" & <one>', "Second\n雪"]
        book = self.make_persistable_book(book_name, report_id, option_value)
        book.set_dbname(database_name)
        book.set_paper_name('Paper "A" & <B>')
        book.set_format_name('Format "wide" & <print>')
        book.set_output('output "one" & <draft>.pdf')
        item = book.get_item(0)
        item.get_translated_name.return_value = translated_name
        item.get_style_name.return_value = style_name
        item.option_class.handler.options_dict = {
            option_name: option_value,
            list_option_name: list_option_values,
        }

        with TemporaryDirectory() as directory:
            book_list = BookList.__new__(BookList)
            book_list._load_error = None
            book_list._file_signature = None
            book_list.dbase = self.selector._db
            book_list.file = Path(directory) / "fictional-books.xml"
            book_list._file_signature = book_list._read_file_signature()
            book_list.bookmap = {book_name: book}
            book_list.save()

            root = ElementTree.parse(book_list.file).getroot()
            saved_book = root.find("book")
            if saved_book is None:
                self.fail("Missing saved book")
            self.assertEqual(saved_book.get("name"), book_name)
            self.assertEqual(saved_book.get("database"), database_name)
            saved_item = saved_book.find("item")
            if saved_item is None:
                self.fail("Missing report section")
            self.assertEqual(saved_item.get("name"), report_id)
            self.assertEqual(saved_item.get("trans_name"), translated_name)
            self.assertEqual(saved_item.findall("style")[0].get("name"), style_name)
            saved_options = {
                option.get("name"): option for option in saved_item.findall("option")
            }
            saved_option = saved_options[option_name]
            self.assertEqual(saved_option.get("name"), option_name)
            self.assertEqual(saved_option.get("value"), option_value)
            saved_list_option = saved_options[list_option_name]
            self.assertEqual(
                [entry.get("value") for entry in saved_list_option.findall("listitem")],
                list_option_values,
            )
            self.assertEqual(
                saved_book.findall("paper")[0].get("name"), 'Paper "A" & <B>'
            )
            self.assertEqual(
                saved_book.findall("format")[0].get("name"), 'Format "wide" & <print>'
            )
            self.assertEqual(
                saved_book.findall("output")[0].get("name"),
                'output "one" & <draft>.pdf',
            )

            reloaded = BookList.__new__(BookList)
            reloaded._load_error = None
            reloaded._file_signature = None
            reloaded.dbase = self.selector._db
            reloaded.file = book_list.file
            reloaded.bookmap = {}
            reloaded._needs_saving = False
            loaded_item = self.make_loaded_item(
                report_id,
                "Fictional report",
                {option_name: None, list_option_name: None},
            )
            with patch(
                "gramps.gen.plug.report._book.BookItem", return_value=loaded_item
            ):
                reloaded.parse()

            self.assertEqual(reloaded.get_book_names(), [book_name])
            loaded_book = reloaded.get_book(book_name)
            self.assertEqual(loaded_book.get_dbname(), database_name)
            self.assertEqual(loaded_book.get_paper_name(), 'Paper "A" & <B>')
            self.assertEqual(loaded_book.get_format_name(), 'Format "wide" & <print>')
            self.assertEqual(loaded_book.get_output(), 'output "one" & <draft>.pdf')
            self.assertEqual(
                loaded_book.get_item(0).option_class.handler.options_dict[option_name],
                option_value,
            )
            self.assertEqual(
                loaded_book.get_item(0).option_class.handler.options_dict[
                    list_option_name
                ],
                list_option_values,
            )

    def test_close_save_failure_keeps_window_open_and_pending_save(self) -> None:
        """Either close route keeps staged state and permits a later retry."""
        self.selector.book_list = Mock()
        self.selector.book_list.get_load_error.return_value = None
        self.selector.book_list.get_needs_saving.return_value = True
        self.selector.book_list.save.side_effect = OSError("fictional file failure")
        self.prepare_managed_close()
        with (
            patch("gramps.gui.plug.report._bookdialog.WarningDialog") as warning,
            patch("gramps.gui.plug.report._bookdialog.ManagedWindow.close") as close,
        ):
            self.assertTrue(self.selector.close(self.selector.window, object()))
            self.assertTrue(self.selector.opened)
            self.assertTrue(self.selector.book_list.get_needs_saving())
            self.selector.on_close_clicked(None)
            self.assertTrue(self.selector.opened)
            self.assertTrue(self.selector.book_list.get_needs_saving())
        self.assertEqual(self.selector.book_list.save.call_count, 2)
        self.assertEqual(warning.call_count, 2)
        close.assert_not_called()

    def test_clear_empty_book_is_a_noop(self) -> None:
        """An empty composition does not open a confirmation or touch storage."""
        with patch(
            "gramps.gui.plug.report._bookdialog.Gtk.MessageDialog"
        ) as confirmation:
            self.selector.on_clear_clicked(Gtk.Button())
        confirmation.assert_not_called()
        self.assertEqual(self.selector.book.get_item_list(), [])
        self.selector.book_list.assert_not_called()

    def test_close_cancels_queued_layout(self) -> None:
        """Resizing never changes orientation during GTK allocation or after close."""
        self.workspace.cb_size_allocate(
            self.workspace.columns, SimpleNamespace(width=700)
        )
        self.assertTrue(self.workspace.layout_source)
        self.selector.window.destroy()
        self.assertEqual(self.workspace.layout_source, 0)
        self.assertEqual(self.workspace.connections, [])
