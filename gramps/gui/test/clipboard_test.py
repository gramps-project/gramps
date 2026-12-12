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
"""Keep clipboard cleanup separate from records in the family tree."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from pathlib import Path
import pickle
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from typing import Any, cast

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.lib import (
    Address,
    Citation,
    DNATest,
    EventRef,
    Name,
    Note,
    Person,
    Source,
)
from gramps.gen.lib.serialize import read_legacy_value, read_native_value
from gramps.gui.ddtargets import DdTargets, native_drop_handle, native_drop_rows
from gramps.gui import clipboard as clipboard_module
from gramps.gui.clipboard import (
    ClipCitation,
    ClipDNATest,
    ClipNote,
    ClipObjWrapper,
    ClipWrapper,
    ClipboardListView,
    ClipboardListModel,
    ClipboardMultiTreeView,
    ClipboardWindow,
)
from gramps.plugins.db.dbapi.sqlite import SQLite


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class ClipboardClearTest(unittest.TestCase):
    """Clear fictional clipboard rows without changing their source records."""

    def setUp(self) -> None:
        """Create one disposable tree and two independent clipboard items."""
        self.directory = TemporaryDirectory()
        Path(self.directory.name, "name.txt").write_text(
            "Fictional clipboard test", encoding="utf-8"
        )
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.person = Person()
        self.note = Note()
        self.note.set("Fictional clipboard note")
        with DbTxn("Seed fictional clipboard records", self.database) as txn:
            self.database.add_person(self.person, txn)
            self.database.add_note(self.note, txn)
        self.person_before = self.person.serialize()
        self.note_before = self.note.serialize()
        clipdb_patcher = patch.object(clipboard_module, "clipdb", self.database)
        clipdb_patcher.start()
        self.addCleanup(clipdb_patcher.stop)
        self.model = ClipboardListModel()
        self.model.append(
            (
                "Person",
                self.person,
                None,
                "Person",
                self.person.gramps_id,
                self.database.get_dbid(),
                "Fictional tree",
            )
        )
        self.model.append(
            (
                "Note",
                self.note,
                None,
                "Note",
                "Fictional clipboard note",
                self.database.get_dbid(),
                "Fictional tree",
            )
        )

    def tearDown(self) -> None:
        """Close only the disposable tree and local files."""
        self.database.close()
        self.directory.cleanup()

    def test_selected_and_all_clear_only_clipboard_items(self) -> None:
        """Selected removal and clearing all preserve both stored records."""
        tree = Gtk.TreeView(model=self.model)
        selection = tree.get_selection()
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        window = cast(
            ClipboardWindow,
            SimpleNamespace(
                object_list=SimpleNamespace(get_selection=lambda: selection)
            ),
        )
        ClipboardWindow.on_clear_clicked(window, Gtk.Button())

        self.assertEqual(len(self.model), 1)
        self.assertIs(self.model[0][1], self.note)
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).serialize(),
            self.person_before,
        )
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).serialize(),
            self.note_before,
        )

        self.model.clear()
        self.assertEqual(len(self.model), 0)
        self.assertEqual(
            self.database.get_person_from_handle(self.person.handle).serialize(),
            self.person_before,
        )
        self.assertEqual(
            self.database.get_note_from_handle(self.note.handle).serialize(),
            self.note_before,
        )
        tree.destroy()

    def test_only_plain_text_and_file_protocols_cross_applications(self) -> None:
        """Keep every native object target local, including less common editor types."""
        external = {*DdTargets.all_text(), DdTargets.URI_LIST, DdTargets.APP_ROOT}
        for entry in DdTargets._type_map.values():
            with self.subTest(target=entry.drag_type):
                self.assertEqual(
                    entry.target().flags,
                    0 if entry in external else Gtk.TargetFlags.SAME_APP,
                )
                self.assertEqual(entry.target_data_atom()[1], entry.target().flags)

    def test_native_drop_requires_matching_source_and_complete_rows(self) -> None:
        """Validate the whole batch before handing anything to the receiving editor."""
        target = DdTargets.PERSON_LINK
        selection = Mock()
        selection.get_target.return_value = target.atom_drag_type
        person = (target.drag_type, 34, self.person.handle, 0)
        selection.get_data.return_value = pickle.dumps(person)
        with (
            patch.object(Gtk, "drag_get_source_widget", return_value=None),
            patch("gramps.gui.ddtargets.read_native_value") as decode,
        ):
            self.assertIsNone(native_drop_handle(Mock(), selection, target))
            decode.assert_not_called()
        with patch.object(Gtk, "drag_get_source_widget", return_value=Mock()):
            self.assertEqual(
                native_drop_handle(Mock(), selection, target), self.person.handle
            )
            self.assertIsNone(
                native_drop_handle(Mock(), selection, DdTargets.NOTE_LINK)
            )
            grouped = (target.drag_type, 42, self.person.handle, (0, 1))
            selection.get_data.return_value = pickle.dumps(
                [pickle.dumps(person), pickle.dumps(grouped)]
            )
            self.assertEqual(
                native_drop_rows(Mock(), selection, target), [person, grouped]
            )
            self.assertIsNone(native_drop_handle(Mock(), selection, target))
            for broken in (
                b"",
                b"wrong format",
                pickle.dumps(("unrelated", 4, "id", 0)),
                pickle.dumps([pickle.dumps(person), b""]),
                pickle.dumps((target.drag_type, True, self.person.handle, 0)),
                pickle.dumps(person) + b"trailing",
                pickle.dumps((target.drag_type, 2, Path("other"), 0)),
            ):
                selection.get_data.return_value = broken
                self.assertEqual(native_drop_rows(Mock(), selection, target), [])

    def test_object_drags_are_distinct_from_database_values(self) -> None:
        """Allow native record snapshots without widening the storage decoder."""
        self.assertIs(DdTargets.get_dd_type_from_app_id(0), DdTargets.TEXT_MIME)
        self.assertIs(type(DdTargets)().PERSON_LINK, DdTargets.PERSON_LINK)
        for target, value in (
            (DdTargets.NAME, Name()),
            (DdTargets.ADDRESS, Address()),
            (DdTargets.EVENTREF, EventRef()),
            (DdTargets.DNATEST_LINK, DNATest()),
        ):
            with self.subTest(target=target.drag_type):
                payload = pickle.dumps((target.drag_type, 2, value, -1))
                decoded = read_native_value(payload)
                self.assertIs(type(decoded[2]), type(value))
                self.assertEqual(decoded[2].serialize(), value.serialize())
                with self.assertRaises(pickle.UnpicklingError):
                    read_legacy_value(payload)
        with self.assertRaises(pickle.UnpicklingError):
            read_native_value(pickle.dumps(SimpleNamespace()))

    def test_reorder_token_expires_after_each_drag(self) -> None:
        """Only the current local drag can move the selected retained row."""
        first = clipboard_module.ClipText("First fictional row")
        second = clipboard_module.ClipText("Second fictional row")
        model = ClipboardListModel()
        for item in (first, second):
            model.append(("TEXT", item, None, "Text", item.get_value(), None, None))
        widget = Mock()
        widget.get_model.return_value = model
        widget.get_selection.return_value.get_selected_rows.return_value = (
            model,
            [Gtk.TreePath.new_from_indices([0])],
        )
        widget.get_dest_row_at_pos.return_value = None
        view = ClipboardListView.__new__(ClipboardListView)
        view._widget = widget
        view._disposed = False
        view._database = self.database
        selection = Mock()
        selection.get_target.return_value.name.return_value = view.LOCAL_DRAG_TYPE
        context = Mock()
        tokens = []
        for stamp in (12, 13):
            view.object_drag_begin(widget, context)
            view.object_drag_data_get(widget, context, selection, 0, stamp)
            tokens.append(selection.set.call_args.args[2])
            if stamp == 12:
                view.object_drag_end(widget, context)
        self.assertNotEqual(*tokens)
        with patch.object(pickle, "loads") as decode:
            for value in (tokens[0], b"truncated", None):
                selection.get_data.return_value = value
                self.assertFalse(
                    view.cb_reorder_capture(widget, context, 0, 0, selection, 13)
                )
                self.assertIs(model[0][1], first)
            selection.get_data.return_value = tokens[1]
            self.assertEqual(
                view.cb_reorder_capture(widget, context, 0, 0, selection, 13), [first]
            )
            self.assertIs(model[0][1], second)
            view.object_drag_end(widget, context)
            self.assertFalse(
                view.cb_reorder_capture(widget, context, 0, 0, selection, 14)
            )
            decode.assert_not_called()

    def _context_event(self, x: float, y: float) -> Gdk.Event:
        """Create a fictional right-click event for the disposable tree view."""
        event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        event.button = 3
        event.x = x
        event.y = y
        return event

    def _wrapped_row(
        self,
        objclass: str,
        record: Any,
        title: str,
        dbid: str | None = None,
        origin: Any = None,
    ) -> tuple:
        """Create the reference wrapper shape used by real clipboard rows."""
        origin_db = origin if origin is not None else self.database
        wrapper = SimpleNamespace(
            _objclass=objclass,
            _handle=record.handle,
            _dbid=dbid or origin_db.get_dbid(),
            _origin_db=origin_db,
            _available=True,
            _status="Available",
            _snapshot=None,
            _deleted_refs=set(),
        )
        wrapper.is_valid = lambda: wrapper._origin_db is clipboard_module.clipdb
        wrapper.has_current_origin = lambda: (
            wrapper._origin_db is clipboard_module.clipdb
            and wrapper._origin_db is not None
            and wrapper._origin_db.is_open()
            and wrapper._dbid == wrapper._origin_db.get_dbid()
        )
        return (
            objclass,
            wrapper,
            None,
            objclass,
            title,
            wrapper._dbid,
            "Fictional tree",
        )

    def _foreign_tree_with_matching_person_handle(self) -> tuple:
        """Create a second disposable tree containing the same record handle."""
        directory = TemporaryDirectory()
        database = SQLite()
        database.load(directory.name)
        person = Person()
        person.set_handle(self.person.handle)
        with DbTxn("Seed second fictional tree with colliding handle", database) as txn:
            database.add_person(person, txn)
        self.assertNotEqual(database.get_dbid(), self.database.get_dbid())
        self.assertEqual(person.handle, self.person.handle)
        return directory, database, person

    def _list_view_for_model(self, model: ClipboardListModel) -> Any:
        """Bind clipboard maintenance handlers to a fictional model and tree."""
        view = Mock(
            spec=ClipboardListView,
            _widget=SimpleNamespace(get_model=lambda: model, queue_draw=lambda: None),
            dbstate=SimpleNamespace(db=self.database),
            _disposed=False,
            _database=self.database,
            _target_type_to_wrapper_class_map={"person-link": ClipWrapper},
        )
        view._is_current_tree_item = lambda item: (
            ClipboardListView._is_current_tree_item(view, item)
        )
        return view

    def _signal_wired_clipboard(self, model: ClipboardListModel) -> tuple:
        """Connect a real ClipboardListView to the fictional database signals."""
        widget = Gtk.TreeView(model=model)
        dbstate = SimpleNamespace(db=self.database, connect=Mock())
        view = ClipboardListView(dbstate, widget)
        view.set_model(model)
        return view, widget

    def _add_evidence_and_dna_records(self) -> tuple:
        """Add fictional note, citation and DNA records for signal tests."""
        source = Source()
        citation = Citation()
        citation.set_reference_handle(source.handle)
        citation.set_page("Before page edit")
        note = Note("Before note edit")
        dna_test = DNATest()
        dna_test.set_account_name("Fictional kit")
        dna_test.set_provider("AncestryDNA")
        with DbTxn("Seed fictional clipboard evidence and DNA", self.database) as txn:
            self.database.add_source(source, txn)
            self.database.add_citation(citation, txn)
            self.database.add_note(note, txn)
            self.database.add_dnatest(dna_test, txn)
        return source, citation, note, dna_test

    def _append_record_wrapper(
        self, model: ClipboardListModel, wrapper: Any, link_type: str
    ) -> None:
        """Add a wrapper to its typed clipboard row."""
        model.append(
            (
                link_type,
                wrapper,
                None,
                wrapper._type,
                wrapper.get_value(),
                wrapper._dbid,
                "Fictional tree",
            )
        )

    def _sort_wrapper(self, title: str, dbid: str) -> Any:
        """Make a fictional clipboard record whose title can be refreshed."""

        class SortableWrapper(SimpleNamespace):
            DROP_TARGETS: list[str] = []

        origin = (
            self.database
            if dbid == self.database.get_dbid()
            else SimpleNamespace(get_dbid=lambda: dbid, is_open=lambda: True)
        )
        item = SortableWrapper(
            _dbid=dbid,
            _type="Person",
            _title=title,
            _origin_db=origin,
            _available=True,
            _deleted_refs=set(),
            is_valid=Mock(return_value=True),
            refresh=Mock(),
        )
        item.get_title = lambda: item._title
        item.get_type = lambda: item._type
        item.get_value = lambda: "Value for " + item._title
        item.refresh_reading = Mock(
            side_effect=lambda: (
                item.refresh() if item._origin_db is self.database else None
            )
        )
        item.has_current_origin = lambda: item._origin_db is clipboard_module.clipdb
        item._status = "Available"
        item._snapshot = None
        return item

    def _maintenance_wrapper(
        self,
        database: Any,
        handle: str,
        *,
        valid: bool = True,
        value: str = "Refreshed value",
        retained: str | None = None,
        reference_handle: str | None = None,
        wrapper_class: type = ClipWrapper,
    ) -> Any:
        """Create a minimal wrapper for refresh and delete notifications."""
        reference = SimpleNamespace(
            get_reference_handle=lambda: reference_handle or handle,
            get_referenced_handles_recursively=lambda: [
                ("Person", reference_handle or handle)
            ],
        )
        item: Any = object.__new__(wrapper_class)
        item._dbid = database.get_dbid()
        item._handle = handle
        item._objclass = "Person"
        item._origin_db = database
        item._available = True
        item._status = "Available"
        item._deleted_refs = set()
        item._snapshot = None
        item._obj = pickle.dumps(("Person", 0, handle, 0))
        item._value = retained if retained is not None else value
        item.is_valid = Mock(return_value=valid)
        item.refresh = Mock()
        item.get_value = Mock(side_effect=lambda: item._value)
        item.get_type = Mock(return_value="Person")
        item.reference = reference

        def refresh_reading() -> None:
            """Keep the retained reading unless this exact tree can refresh it."""
            if item._origin_db is self.database:
                if valid:
                    item._value = value
                    item.refresh()
                else:
                    item._available = False

        item.refresh_reading = Mock(side_effect=refresh_reading)
        item.has_current_origin = lambda: (
            item._origin_db is clipboard_module.clipdb
            and item._origin_db is not None
            and item._origin_db.is_open()
            and item._dbid == item._origin_db.get_dbid()
        )
        return item

    def _context_menu(
        self,
        selection: Gtk.TreeSelection,
        clicked: Gtk.TreePath | None,
        *,
        keyboard: bool = False,
        expected_handled: bool = True,
    ) -> tuple[
        list[Gtk.MenuItem],
        tuple[list[tuple[str, str]], list[tuple[str, str]]],
        list[Any],
        Any,
    ]:
        """Open the real context handler while capturing menu actions locally."""
        menu_items: list[Gtk.MenuItem] = []
        menu = Mock()
        menu.append.side_effect = menu_items.append
        menu.get_children.side_effect = lambda: menu_items
        active: list[tuple[str, str]] = []
        edited: list[tuple[str, str]] = []
        foreign_messages: list[str] = []
        menu_callbacks: list[tuple[Any, ...]] = []
        focus_targets: list[str] = []
        popup_rect = Mock()
        popup_window = Mock()
        focus_column = Mock()
        popup_column = Mock()
        dbstate = SimpleNamespace(db=self.database)
        view = Mock(
            spec=ClipboardMultiTreeView,
            get_path_at_pos=lambda x, y: (
                (clicked, None, 0, 0) if clicked is not None else None
            ),
            get_selection=lambda: selection,
            dbstate=dbstate,
            uistate=SimpleNamespace(
                set_active=lambda handle, kind: active.append((kind, handle))
            ),
            title="Fictional clipboard",
            edit_obj=lambda kind, handle, item=None: edited.append((kind, handle)),
            _show_foreign_tree_message=lambda: foreign_messages.append(
                "This item belongs to another family tree"
            ),
            get_cursor=lambda: (clicked, focus_column),
            get_column=lambda index: popup_column,
            get_cell_area=lambda path, column: popup_rect,
            get_bin_window=lambda: popup_window,
            grab_focus=lambda: focus_targets.append("clipboard"),
            _disposed=False,
            _database=self.database,
            _menu_generation=0,
            newmenu=None,
            get_model=lambda: selection.get_tree_view().get_model(),
            menu_callbacks=menu_callbacks,
            focus_targets=focus_targets,
            popup_rect=popup_rect,
            popup_window=popup_window,
            focus_column=focus_column,
            popup_column=popup_column,
        )
        view.retire_menu = lambda: ClipboardMultiTreeView.retire_menu(view)
        view.item_present = lambda item: ClipboardMultiTreeView.item_present(view, item)
        view._show_context_menu = lambda selection, event, path, *args: (
            ClipboardMultiTreeView._show_context_menu(
                view, selection, event, path, *args
            )
        )
        view._restore_keyboard_focus = lambda menu: focus_targets.append("clipboard")
        view._is_current_tree_item = lambda item, kind: (
            ClipboardMultiTreeView._is_current_tree_item(view, item, kind)
        )
        view._make_item_active = lambda kind, item: (
            ClipboardMultiTreeView._make_item_active(view, kind, item)
        )
        view._show_item_details = lambda kind, handle, item: (
            ClipboardMultiTreeView._show_item_details(view, kind, handle, item)
        )
        view._get_current_tree_gramps_ids = lambda kind, selected: (
            ClipboardMultiTreeView._get_current_tree_gramps_ids(view, kind, selected)
        )
        view._make_current_tree_filter = lambda kind, selected: (
            ClipboardMultiTreeView._make_current_tree_filter(view, kind, selected)
        )
        with (
            patch("gramps.gui.clipboard.Gtk.Menu", return_value=menu),
            patch("gramps.gui.clipboard.is_right_click", return_value=True),
        ):
            if keyboard:
                menu.connect.side_effect = lambda *args: menu_callbacks.append(args)
                handled = ClipboardMultiTreeView.on_popup_menu(view, None)
            else:
                handled = ClipboardMultiTreeView.on_button_press(
                    view,
                    SimpleNamespace(get_selection=lambda: selection),
                    self._context_event(1, 1),
                )
        self.assertEqual(handled, expected_handled)
        if clicked is None:
            self.assertIsNone(view.newmenu)
        else:
            self.assertEqual(view.newmenu, menu)
        return (
            menu_items,
            (active, edited),
            (
                menu.popup_at_rect.call_args_list
                if keyboard
                else menu.popup_at_pointer.call_args_list
            ),
            (view, dbstate, foreign_messages),
        )

    def test_context_menu_targets_unselected_clicked_row(self) -> None:
        """Right-clicking outside selection selects and acts on that exact row."""
        model = ClipboardListModel()
        model.append(self._wrapped_row("Person", self.person, self.person.gramps_id))
        model.append(self._wrapped_row("Note", self.note, "Fictional clipboard note"))
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        clicked = Gtk.TreePath.new_from_indices([1])
        records_before = (self.person.serialize(), self.note.serialize())

        items, (active, edited), _, _ = self._context_menu(selection, clicked)

        self.assertEqual(
            [path.to_string() for path in selection.get_selected_rows()[1]], ["1"]
        )
        self.assertIn("note", items[0].get_label().casefold())
        self.assertIn("details", items[0].get_label().casefold())
        self.assertIn("note", items[1].get_label().casefold())
        self.assertIn("active", items[1].get_label().casefold())
        items[0].activate()
        items[1].activate()
        self.assertEqual(edited, [("Note", self.note.handle)])
        self.assertEqual(active, [("Note", self.note.handle)])
        self.assertEqual(
            (self.person.serialize(), self.note.serialize()), records_before
        )
        tree.destroy()

    def test_context_menu_uses_nonfirst_selected_row_and_same_type_filter(self) -> None:
        """A selected row is the target even after mixed-type multi-selection."""
        person_b = Person()
        with DbTxn("Seed second fictional clipboard person", self.database) as txn:
            self.database.add_person(person_b, txn)
        person_b_before = person_b.serialize()
        model = ClipboardListModel()
        model.append(self._wrapped_row("Person", self.person, self.person.gramps_id))
        model.append(self._wrapped_row("Note", self.note, "Fictional clipboard note"))
        model.append(self._wrapped_row("Person", person_b, person_b.gramps_id))
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        selection.select_path(Gtk.TreePath.new_from_indices([1]))
        selection.select_path(Gtk.TreePath.new_from_indices([2]))
        clicked = Gtk.TreePath.new_from_indices([2])
        records_before = (
            self.person.serialize(),
            self.note.serialize(),
            person_b.serialize(),
        )

        with patch("gramps.gui.clipboard.make_filter") as make_filter:
            items, (active, edited), _, _ = self._context_menu(selection, clicked)
            self.assertEqual(
                [path.to_string() for path in selection.get_selected_rows()[1]],
                ["0", "1", "2"],
            )
            self.assertIn("person", items[0].get_label().casefold())
            self.assertIn("details", items[0].get_label().casefold())
            self.assertIn("person", items[1].get_label().casefold())
            self.assertIn("active", items[1].get_label().casefold())
            self.assertIn("person", items[2].get_label().casefold())
            self.assertIn("selected", items[2].get_label().casefold())
            items[0].activate()
            items[1].activate()
            items[2].activate()

        self.assertEqual(edited, [("Person", person_b.handle)])
        self.assertEqual(active, [("Person", person_b.handle)])
        make_filter.assert_called_once()
        self.assertEqual(make_filter.call_args.args[2], "Person")
        self.assertEqual(
            make_filter.call_args.args[3], {self.person.gramps_id, person_b.gramps_id}
        )
        self.assertEqual(
            (self.person.serialize(), self.note.serialize(), person_b.serialize()),
            records_before,
        )
        tree.destroy()

    def test_context_click_on_blank_space_opens_no_menu(self) -> None:
        """Blank-space clicks do not expose actions for an unrelated selection."""
        model = ClipboardListModel()
        model.append(self._wrapped_row("Person", self.person, self.person.gramps_id))
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        items, _, popups, _ = self._context_menu(selection, None)

        self.assertEqual(items, [])
        self.assertEqual(popups, [])
        self.assertEqual(
            [path.to_string() for path in selection.get_selected_rows()[1]], ["0"]
        )
        tree.destroy()

    def test_foreign_tree_item_with_matching_handle_has_no_record_actions(self) -> None:
        """A foreign row cannot target a coincidentally matching open-tree handle."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        model = ClipboardListModel()
        model.append(
            self._wrapped_row(
                "Person",
                foreign_person,
                foreign_person.gramps_id,
                origin=foreign_database,
            )
        )
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.select_path(Gtk.TreePath.new_from_indices([0]))

        items, (active, edited), _, (_, _, messages) = self._context_menu(
            selection, Gtk.TreePath.new_from_indices([0])
        )

        self.assertEqual(len(items), 1)
        self.assertEqual(
            items[0].get_label(), "This item belongs to another family tree"
        )
        self.assertFalse(items[0].get_sensitive())
        self.assertEqual(active, [])
        self.assertEqual(edited, [])
        self.assertEqual(messages, [])
        tree.destroy()
        foreign_database.close()
        foreign_directory.cleanup()

    def test_keyboard_context_menu_uses_focused_nonfirst_selected_row(self) -> None:
        """Keyboard actions target focus and retain valid mixed selection."""
        person_b = Person()
        with DbTxn("Seed fictional keyboard clipboard person", self.database) as txn:
            self.database.add_person(person_b, txn)
        model = ClipboardListModel()
        model.append(self._wrapped_row("Person", self.person, self.person.gramps_id))
        model.append(self._wrapped_row("Note", self.note, "Fictional clipboard note"))
        model.append(self._wrapped_row("Person", person_b, person_b.gramps_id))
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        for index in (0, 1, 2):
            selection.select_path(Gtk.TreePath.new_from_indices([index]))
        focused_path = Gtk.TreePath.new_from_indices([2])

        with patch("gramps.gui.clipboard.make_filter") as make_filter:
            items, (active, edited), popup_calls, (view, _, _) = self._context_menu(
                selection, focused_path, keyboard=True
            )
            self.assertEqual(
                [path.to_string() for path in selection.get_selected_rows()[1]],
                ["0", "1", "2"],
            )
            self.assertEqual(len(items), 3)
            items[0].activate()
            items[1].activate()
            items[2].activate()

        self.assertEqual(edited, [("Person", person_b.handle)])
        self.assertEqual(active, [("Person", person_b.handle)])
        make_filter.assert_called_once()
        self.assertEqual(
            make_filter.call_args.args[3], {self.person.gramps_id, person_b.gramps_id}
        )
        self.assertEqual(popup_calls[0].args[0], view.popup_window)
        self.assertEqual(popup_calls[0].args[1], view.popup_rect)
        self.assertEqual(
            view.popup_rect, view.get_cell_area(focused_path, view.focus_column)
        )
        self.assertEqual(view.popup_column, view.get_column(0))
        self.assertEqual(view.menu_callbacks[0][0], "deactivate")
        view.menu_callbacks[0][1](None)
        self.assertEqual(view.focus_targets, ["clipboard"])
        tree.destroy()

    def test_keyboard_context_menu_explains_foreign_tree_item(self) -> None:
        """Keyboard users get the same unavailable explanation as mouse users."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        model = ClipboardListModel()
        model.append(
            self._wrapped_row(
                "Person",
                foreign_person,
                foreign_person.gramps_id,
                origin=foreign_database,
            )
        )
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.select_path(Gtk.TreePath.new_from_indices([0]))

        items, (active, edited), _, _ = self._context_menu(
            selection, Gtk.TreePath.new_from_indices([0]), keyboard=True
        )

        self.assertEqual(len(items), 1)
        self.assertEqual(
            items[0].get_label(), "This item belongs to another family tree"
        )
        self.assertFalse(items[0].get_sensitive())
        self.assertEqual(active, [])
        self.assertEqual(edited, [])
        tree.destroy()
        foreign_database.close()
        foreign_directory.cleanup()

    def test_keyboard_context_menu_does_nothing_without_focused_row(self) -> None:
        """An empty clipboard does not open an action menu or move selection."""
        model = ClipboardListModel()
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()

        items, _, popups, (view, _, _) = self._context_menu(
            selection, None, keyboard=True, expected_handled=False
        )

        self.assertEqual(items, [])
        self.assertEqual(popups, [])
        self.assertIsNone(view.newmenu)
        self.assertEqual(selection.get_selected_rows()[1], [])
        tree.destroy()

    def test_filter_excludes_foreign_tree_rows_with_matching_handles(self) -> None:
        """A mixed selection contributes only records from the open tree."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        person_b = Person()
        with DbTxn("Seed fictional clipboard filter person", self.database) as txn:
            self.database.add_person(person_b, txn)
        model = ClipboardListModel()
        model.append(
            self._wrapped_row(
                "Person",
                foreign_person,
                foreign_person.gramps_id,
                origin=foreign_database,
            )
        )
        model.append(self._wrapped_row("Person", person_b, person_b.gramps_id))
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        selection.select_path(Gtk.TreePath.new_from_indices([1]))

        with patch("gramps.gui.clipboard.make_filter") as make_filter:
            items, _, _, _ = self._context_menu(
                selection, Gtk.TreePath.new_from_indices([1])
            )
            filter_item = next(
                item for item in items if "filter" in item.get_label().casefold()
            )
            filter_item.activate()

        self.assertEqual(make_filter.call_args.args[3], {person_b.gramps_id})
        tree.destroy()
        foreign_database.close()
        foreign_directory.cleanup()

    def test_context_action_revalidates_after_open_tree_changes(self) -> None:
        """A stale menu cannot act on a matching handle in the newly open tree."""
        model = ClipboardListModel()
        model.append(self._wrapped_row("Person", self.person, self.person.gramps_id))
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        items, (active, edited), _, (view, dbstate, messages) = self._context_menu(
            selection, Gtk.TreePath.new_from_indices([0])
        )
        dbstate.db = SimpleNamespace(
            get_dbid=lambda: "replacement-tree",
            method=lambda name, objclass: lambda handle: True,
        )

        items[0].activate()
        items[1].activate()
        with patch("gramps.gui.clipboard.make_filter") as make_filter:
            items[2].activate()

        self.assertEqual(active, [])
        self.assertEqual(edited, [])
        make_filter.assert_not_called()
        self.assertEqual(messages, [])
        tree.destroy()

    def test_double_click_does_not_edit_foreign_tree_item(self) -> None:
        """Double-click editing checks tree identity even when handles collide."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        model = ClipboardListModel()
        model.append(
            self._wrapped_row(
                "Person",
                foreign_person,
                foreign_person.gramps_id,
                origin=foreign_database,
            )
        )
        tree = Gtk.TreeView(model=model)
        selection = tree.get_selection()
        selection.select_path(Gtk.TreePath.new_from_indices([0]))
        model.append(self._wrapped_row("Person", self.person, self.person.gramps_id))
        view: Mock = Mock(
            spec=ClipboardMultiTreeView,
            get_path_at_pos=lambda x, y: None,
            get_selection=lambda: selection,
            _disposed=False,
            get_model=lambda: model,
            dbstate=SimpleNamespace(db=self.database),
            edit_obj=Mock(),
            _show_foreign_tree_message=Mock(),
            _is_current_tree_item=lambda item, kind: ClipboardMultiTreeView._is_current_tree_item(
                view, item, kind
            ),
            item_present=lambda item: ClipboardMultiTreeView.item_present(view, item),
        )
        event = SimpleNamespace(
            type=Gdk.EventType.DOUBLE_BUTTON_PRESS, button=1, x=0, y=0
        )

        with patch("gramps.gui.clipboard.is_right_click", return_value=False):
            ClipboardMultiTreeView.on_button_press(view, tree, event)

        view.edit_obj.assert_not_called()
        view._show_foreign_tree_message.assert_called_once()
        selection.select_path(Gtk.TreePath.new_from_indices([1]))
        with patch("gramps.gui.clipboard.is_right_click", return_value=False):
            ClipboardMultiTreeView.on_button_press(view, tree, event)
        view.edit_obj.assert_called_once_with("Person", self.person.handle, model[1][1])
        tree.destroy()
        foreign_database.close()
        foreign_directory.cleanup()

    def test_refresh_preserves_foreign_items_and_updates_local_items(self) -> None:
        """Refresh never removes or rewrites foreign rows, even on handle collision."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        empty_directory = TemporaryDirectory()
        empty_database = SQLite()
        empty_database.load(empty_directory.name)
        local_item = self._maintenance_wrapper(self.database, self.person.handle)
        collision_item = self._maintenance_wrapper(
            foreign_database,
            foreign_person.handle,
            value="Wrong title",
            retained="Foreign saved title",
        )
        missing_item = self._maintenance_wrapper(
            empty_database,
            "missing-in-current-tree",
            valid=False,
            retained="Foreign missing title",
        )
        model = ClipboardListModel()
        for item, title in (
            (local_item, "Before refresh"),
            (collision_item, "Foreign saved title"),
            (missing_item, "Foreign missing title"),
        ):
            model.append(("Person", item, None, "Person", title, item._dbid, "Tree"))
        view = self._list_view_for_model(model)

        ClipboardListView.refresh_objects(view)

        self.assertEqual(len(model), 3)
        self.assertEqual(model[0][4], "Refreshed value")
        self.assertEqual(model[1][4], "Foreign saved title")
        self.assertEqual(model[2][4], "Foreign missing title")
        local_item.refresh.assert_called_once()
        collision_item.refresh.assert_not_called()
        collision_item.is_valid.assert_not_called()
        missing_item.refresh.assert_not_called()
        missing_item.is_valid.assert_not_called()
        ClipboardListView.refresh_objects(view, source_origin=foreign_database)
        local_item.refresh.assert_called_once()
        foreign_database.close()
        foreign_directory.cleanup()
        empty_database.close()
        empty_directory.cleanup()

    def test_refresh_retains_deleted_same_tree_records_as_unavailable(self) -> None:
        """Invalid records from the current tree stay as unavailable readings."""
        live_item = self._maintenance_wrapper(
            self.database, self.person.handle, valid=True
        )
        deleted_item = self._maintenance_wrapper(
            self.database, "deleted-local-handle", valid=False
        )
        model = ClipboardListModel()
        model.append(
            (
                "Person",
                live_item,
                None,
                "Person",
                "Live",
                self.database.get_dbid(),
                "Tree",
            )
        )
        model.append(
            (
                "Person",
                deleted_item,
                None,
                "Person",
                "Deleted",
                self.database.get_dbid(),
                "Tree",
            )
        )

        ClipboardListView.refresh_objects(self._list_view_for_model(model))

        self.assertEqual(len(model), 2)
        self.assertIs(model[0][1], live_item)
        self.assertIs(model[1][1], deleted_item)
        self.assertTrue(live_item._available)
        self.assertFalse(deleted_item._available)

    def test_record_deletion_marks_only_current_tree_items(self) -> None:
        """A local delete signal cannot mark a foreign row with the same handle."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        local_item = self._maintenance_wrapper(self.database, self.person.handle)
        foreign_item = self._maintenance_wrapper(
            foreign_database, foreign_person.handle
        )
        model = ClipboardListModel()
        model.append(
            (
                "person-link",
                local_item,
                None,
                "Person",
                "Local",
                self.database.get_dbid(),
                "Local",
            )
        )
        model.append(
            (
                "person-link",
                foreign_item,
                None,
                "Person",
                "Foreign",
                foreign_database.get_dbid(),
                "Foreign",
            )
        )

        view = self._list_view_for_model(model)
        ClipboardListView.delete_object(
            view,
            [self.person.handle],
            "person-link",
            source_origin=foreign_database,
        )
        self.assertEqual(len(model), 2)
        ClipboardListView.delete_object(
            view,
            [self.person.handle],
            "person-link",
            source_dbid=self.database.get_dbid(),
        )

        self.assertEqual(len(model), 2)
        self.assertIs(model[0][1], local_item)
        self.assertIs(model[1][1], foreign_item)
        self.assertFalse(local_item._available)
        self.assertIn(("Person", self.person.handle), local_item._deleted_refs)
        self.assertTrue(foreign_item._available)
        self.assertEqual(foreign_item._deleted_refs, set())
        foreign_database.close()
        foreign_directory.cleanup()

    def test_reference_deletion_marks_only_current_tree_items(self) -> None:
        """A local reference-delete signal preserves colliding foreign references."""
        foreign_directory, foreign_database, foreign_person = (
            self._foreign_tree_with_matching_person_handle()
        )
        local_item = self._maintenance_wrapper(
            self.database, self.person.handle, wrapper_class=ClipObjWrapper
        )
        foreign_item = self._maintenance_wrapper(
            foreign_database, foreign_person.handle, wrapper_class=ClipObjWrapper
        )
        local_item._obj = local_item.reference
        foreign_item._obj = foreign_item.reference
        model = ClipboardListModel()
        model.append(
            (
                "personref",
                local_item,
                None,
                "Person",
                "Local",
                self.database.get_dbid(),
                "Local",
            )
        )
        model.append(
            (
                "personref",
                foreign_item,
                None,
                "Person",
                "Foreign",
                foreign_database.get_dbid(),
                "Foreign",
            )
        )

        view = self._list_view_for_model(model)
        ClipboardListView.delete_object_ref(
            view,
            [self.person.handle],
            "personref",
            source_origin=foreign_database,
        )
        self.assertEqual(len(model), 2)
        ClipboardListView.delete_object_ref(
            view,
            [self.person.handle],
            "personref",
            source_dbid=self.database.get_dbid(),
        )

        self.assertEqual(len(model), 2)
        self.assertIs(model[0][1], local_item)
        self.assertIs(model[1][1], foreign_item)
        self.assertFalse(local_item._available)
        self.assertIn(("Person", self.person.handle), local_item._deleted_refs)
        self.assertTrue(foreign_item._available)
        self.assertEqual(foreign_item._deleted_refs, set())
        foreign_database.close()
        foreign_directory.cleanup()

    def test_note_citation_and_dna_update_signals_refresh_previews(self) -> None:
        """Edits update typed clipboard previews through the database signals."""
        _, citation, note, dna_test = self._add_evidence_and_dna_records()
        model = ClipboardListModel()
        _, widget = self._signal_wired_clipboard(model)
        note_wrapper = ClipNote(
            pickle.dumps((DdTargets.NOTE_LINK.drag_type, 1, note.handle, 0))
        )
        citation_wrapper = ClipCitation(
            pickle.dumps((DdTargets.CITATION_LINK.drag_type, 2, citation.handle, 0))
        )
        dna_wrapper = ClipDNATest(
            pickle.dumps((DdTargets.DNATEST_LINK.drag_type, 3, dna_test.handle, 0))
        )
        self._append_record_wrapper(model, note_wrapper, "note-link")
        self._append_record_wrapper(model, citation_wrapper, "citation-link")
        self._append_record_wrapper(model, dna_wrapper, "dnatest-link")

        updated_note = self.database.get_note_from_handle(note.handle)
        updated_note.set("Edited note preview")
        updated_citation = self.database.get_citation_from_handle(citation.handle)
        updated_citation.set_page("Edited page")
        updated_dna_test = self.database.get_dnatest_from_handle(dna_test.handle)
        updated_dna_test.set_provider("23andMe")
        with DbTxn("Edit fictional clipboard records", self.database) as txn:
            self.database.commit_note(updated_note, txn)
            self.database.commit_citation(updated_citation, txn)
            self.database.commit_dnatest(updated_dna_test, txn)

        self.assertIn("Edited note preview", model[0][4])
        self.assertIn("Edited page", model[1][4])
        self.assertIn("23andMe", model[2][4])
        widget.destroy()

    def test_rebuild_signals_refresh_current_wrappers_only(self) -> None:
        """Rebuild notifications refresh note, citation and DNA rows in place."""
        _, citation, note, dna_test = self._add_evidence_and_dna_records()
        model = ClipboardListModel()
        _, widget = self._signal_wired_clipboard(model)
        wrappers = [
            (
                ClipNote(
                    pickle.dumps((DdTargets.NOTE_LINK.drag_type, 1, note.handle, 0))
                ),
                "note-link",
            ),
            (
                ClipCitation(
                    pickle.dumps(
                        (DdTargets.CITATION_LINK.drag_type, 2, citation.handle, 0)
                    )
                ),
                "citation-link",
            ),
            (
                ClipDNATest(
                    pickle.dumps(
                        (DdTargets.DNATEST_LINK.drag_type, 3, dna_test.handle, 0)
                    )
                ),
                "dnatest-link",
            ),
        ]
        for wrapper, link_type in wrappers:
            self._append_record_wrapper(model, wrapper, link_type)

        foreign_item = SimpleNamespace(
            _dbid="another-fictional-tree",
            _type="Note",
            _objclass="Note",
            _origin_db=None,
            _available=True,
            _deleted_refs=set(),
            is_valid=Mock(return_value=True),
            refresh=Mock(),
            refresh_reading=Mock(),
            get_type=Mock(return_value="Note"),
            get_value=Mock(return_value="Saved foreign preview"),
        )
        model.append(
            (
                "note-link",
                foreign_item,
                None,
                "Note",
                "Saved foreign preview",
                foreign_item._dbid,
                "Another tree",
            )
        )
        for index, (wrapper, _) in enumerate(wrappers):
            wrapper._value = "Stale preview"
            model[index][4] = "Stale preview"

        self.database.emit("note-rebuild")
        self.database.emit("citation-rebuild")
        self.database.emit("dnatest-rebuild")

        self.assertNotEqual(model[0][4], "Stale preview")
        self.assertNotEqual(model[1][4], "Stale preview")
        self.assertNotEqual(model[2][4], "Stale preview")
        self.assertEqual(model[3][4], "Saved foreign preview")
        foreign_item.refresh.assert_not_called()
        widget.destroy()

    def test_citation_and_dna_delete_signals_mark_local_rows_only(self) -> None:
        """Deletion notifications mark same-tree citation and DNA entries only."""
        _, citation, _, dna_test = self._add_evidence_and_dna_records()
        model = ClipboardListModel()
        _, widget = self._signal_wired_clipboard(model)
        citation_wrapper = ClipCitation(
            pickle.dumps((DdTargets.CITATION_LINK.drag_type, 2, citation.handle, 0))
        )
        dna_wrapper = ClipDNATest(
            pickle.dumps((DdTargets.DNATEST_LINK.drag_type, 3, dna_test.handle, 0))
        )
        self._append_record_wrapper(model, citation_wrapper, "citation-link")
        self._append_record_wrapper(model, dna_wrapper, "dnatest-link")
        foreign_citation = SimpleNamespace(
            _dbid="another-fictional-tree",
            _origin_db=None,
            _available=True,
            _deleted_refs=set(),
            _obj=pickle.dumps(
                (DdTargets.CITATION_LINK.drag_type, 2, citation.handle, 0)
            ),
        )
        foreign_dna = SimpleNamespace(
            _dbid="another-fictional-tree",
            _origin_db=None,
            _available=True,
            _deleted_refs=set(),
            _obj=pickle.dumps(
                (DdTargets.DNATEST_LINK.drag_type, 3, dna_test.handle, 0)
            ),
        )
        model.append(
            (
                "citation-link",
                foreign_citation,
                None,
                "Citation",
                "Foreign",
                foreign_citation._dbid,
                "Another tree",
            )
        )
        model.append(
            (
                "dnatest-link",
                foreign_dna,
                None,
                "DNA Test",
                "Foreign",
                foreign_dna._dbid,
                "Another tree",
            )
        )

        with DbTxn("Delete fictional citation and DNA test", self.database) as txn:
            self.database.remove_citation(citation.handle, txn)
            self.database.remove_dnatest(dna_test.handle, txn)

        self.assertEqual(len(model), 4)
        self.assertIs(model[0][1], citation_wrapper)
        self.assertIs(model[1][1], dna_wrapper)
        self.assertFalse(citation_wrapper._available)
        self.assertFalse(dna_wrapper._available)
        self.assertIs(model[2][1], foreign_citation)
        self.assertIs(model[3][1], foreign_dna)
        self.assertTrue(foreign_citation._available)
        self.assertTrue(foreign_dna._available)
        widget.destroy()

    def test_title_sort_uses_visible_titles_and_keeps_selection_on_refresh(
        self,
    ) -> None:
        """Title sort follows rendered values in both directions and after edits."""
        model = ClipboardListModel()
        view, widget = self._signal_wired_clipboard(model)
        alpha = self._sort_wrapper("Alpha", self.database.get_dbid())
        beta = self._sort_wrapper("Beta", self.database.get_dbid())
        charlie = self._sort_wrapper("Charlie", self.database.get_dbid())
        foreign = self._sort_wrapper("Bravo", "another-fictional-tree")
        for item in (charlie, beta, foreign, alpha):
            model.append(
                (
                    "person-link",
                    item,
                    None,
                    "Person",
                    item.get_value(),
                    item._dbid,
                    "Fictional tree",
                )
            )

        model.set_sort_column_id(3, Gtk.SortType.ASCENDING)
        self.assertEqual(
            [row[1].get_title() for row in model],
            ["Alpha", "Beta", "Bravo", "Charlie"],
        )
        model.set_sort_column_id(3, Gtk.SortType.DESCENDING)
        self.assertEqual(
            [row[1].get_title() for row in model],
            ["Charlie", "Bravo", "Beta", "Alpha"],
        )
        model.set_sort_column_id(3, Gtk.SortType.ASCENDING)
        beta_path = next(
            Gtk.TreePath.new_from_indices([index])
            for index, row in enumerate(model)
            if row[1] is beta
        )
        selection = widget.get_selection()
        selection.select_path(beta_path)
        beta.refresh.side_effect = lambda: setattr(beta, "_title", "Zulu")

        ClipboardListView.refresh_objects(view)

        self.assertEqual(
            [row[1].get_title() for row in model],
            ["Alpha", "Bravo", "Charlie", "Zulu"],
        )
        selected_model, selected_paths = selection.get_selected_rows()
        self.assertEqual(len(selected_paths), 1)
        selected_iter = selected_model.get_iter(selected_paths[0])
        self.assertIs(selected_model.get_value(selected_iter, 1), beta)
        alpha.refresh.assert_called_once()
        beta.refresh.assert_called_once()
        charlie.refresh.assert_called_once()
        foreign.is_valid.assert_not_called()
        foreign.refresh.assert_not_called()
        widget.destroy()

    def test_keyboard_search_matches_visible_unicode_text_without_mutation(
        self,
    ) -> None:
        """Keyboard lookup searches visible title/value text using Unicode casefold."""

        class SearchableWrapper(SimpleNamespace):
            DROP_TARGETS: list[str] = []

            def get_title(self) -> str:
                return self._title

            def get_value(self) -> str:
                return self._value

            def get_type(self) -> str:
                return "Person"

            def has_current_origin(self) -> bool:
                return self._origin_db is clipboard_module.clipdb

            def refresh_reading(self) -> None:
                if self._origin_db is clipboard_module.clipdb:
                    self.refresh()

        model = ClipboardListModel()
        view, widget = self._signal_wired_clipboard(model)
        records = [
            SearchableWrapper(
                _dbid=self.database.get_dbid(),
                _origin_db=self.database,
                _available=True,
                _deleted_refs=set(),
                _title="I0042",
                _value="Ada Lovelace",
                is_valid=Mock(return_value=True),
                refresh=Mock(),
            ),
            SearchableWrapper(
                _dbid=self.database.get_dbid(),
                _origin_db=self.database,
                _available=True,
                _deleted_refs=set(),
                _title="I0043",
                _value="Émilie du Châtelet",
                is_valid=Mock(return_value=True),
                refresh=Mock(),
            ),
            SearchableWrapper(
                _dbid="another-fictional-tree",
                _origin_db=None,
                _available=True,
                _deleted_refs=set(),
                _title="I0044",
                _value="Zoë",
                is_valid=Mock(return_value=True),
                refresh=Mock(),
            ),
        ]
        for record in records:
            model.append(
                (
                    "person-link",
                    record,
                    None,
                    "Person",
                    record._value,
                    record._dbid,
                    "Fictional tree",
                )
            )
        before = [
            (row[0], row[3], row[4], row[5], row[6], row[1]._title, row[1]._value)
            for row in model
        ]
        self.assertEqual(widget.get_search_column(), 3)

        def matches(record: Any, key: str) -> bool:
            """Apply the same row callback GTK uses for keyboard search."""
            tree_iter = next(row.iter for row in model if row[1] is record)
            return not view.search_by_visible_text(model, 3, key, tree_iter)

        self.assertTrue(matches(records[0], "I0042"))
        self.assertTrue(matches(records[0], "ada lovelace"))
        self.assertTrue(matches(records[1], "ÉMILIE"))
        self.assertTrue(matches(records[1], "E\u0301milie"))
        self.assertTrue(matches(records[2], "i0044"))
        self.assertTrue(matches(records[2], "ZOË"))
        self.assertFalse(matches(records[2], "not present"))
        after = [
            (row[0], row[3], row[4], row[5], row[6], row[1]._title, row[1]._value)
            for row in model
        ]
        self.assertEqual(after, before)
        self.assertEqual(len(model), 3)
        for record in records:
            record.is_valid.assert_not_called()
            record.refresh.assert_not_called()
        widget.destroy()

    def test_type_sort_uses_visible_translated_labels(self) -> None:
        """Type sorting follows rendered labels in both directions and keeps selection."""

        class TypeSortableWrapper(SimpleNamespace):
            DROP_TARGETS: list[str] = []

            def get_type(self) -> str:
                return self._type

            def has_current_origin(self) -> bool:
                return self._origin_db is clipboard_module.clipdb

            def refresh_reading(self) -> None:
                if self._origin_db is clipboard_module.clipdb:
                    self.refresh()

        model = ClipboardListModel()
        _, widget = self._signal_wired_clipboard(model)
        records = [
            ("person-link", "Zulu label", self.database.get_dbid()),
            ("note-link", "Alpha label", self.database.get_dbid()),
            ("citation-link", "Mango label", self.database.get_dbid()),
            ("dnatest-link", "Bravo label", "another-fictional-tree"),
        ]
        wrappers = []
        for drag_type, visible_type, dbid in records:
            wrapper = TypeSortableWrapper(
                _dbid=dbid,
                _type=visible_type,
                _origin_db=self.database if dbid == self.database.get_dbid() else None,
                _available=True,
                _deleted_refs=set(),
                is_valid=Mock(return_value=True),
                refresh=Mock(),
            )
            wrappers.append(wrapper)
            model.append(
                (drag_type, wrapper, None, visible_type, "", dbid, "Fictional tree")
            )

        model.set_sort_column_id(0, Gtk.SortType.ASCENDING)
        self.assertEqual(
            [row[1].get_type() for row in model],
            ["Alpha label", "Bravo label", "Mango label", "Zulu label"],
        )
        zulu_path = next(
            Gtk.TreePath.new_from_indices([index])
            for index, row in enumerate(model)
            if row[1] is wrappers[0]
        )
        selection = widget.get_selection()
        selection.select_path(zulu_path)
        model.set_sort_column_id(0, Gtk.SortType.DESCENDING)
        self.assertEqual(
            [row[1].get_type() for row in model],
            ["Zulu label", "Mango label", "Bravo label", "Alpha label"],
        )
        selected_model, selected_paths = selection.get_selected_rows()
        self.assertEqual(len(selected_paths), 1)
        selected_iter = selected_model.get_iter(selected_paths[0])
        self.assertIs(selected_model.get_value(selected_iter, 1), wrappers[0])
        wrappers[3].is_valid.assert_not_called()
        wrappers[3].refresh.assert_not_called()
        self.assertEqual(
            [row[0] for row in model],
            ["person-link", "citation-link", "dnatest-link", "note-link"],
        )
        widget.destroy()


if __name__ == "__main__":
    unittest.main()
