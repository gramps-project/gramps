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
"""Exercise bookmark organiser close routes with fictional GTK records."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gui.views.bookmarks import BookmarksDialog
from gramps.gui.listmodel import ListModel


class FakeBookmarks(list[str]):
    """Provide the minimal native bookmark collection API for fictional rows."""

    def get(self) -> list[str]:
        """Return the live ordered bookmark handles."""
        return self

    def set(self, handles: list[str]) -> None:
        """Replace the ordered handles while preserving this collection object."""
        self[:] = handles


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class BookmarksDialogCloseTest(unittest.TestCase):
    """Check finalization and safe record preservation on dialog close."""

    def make_dialog(self, handles: list[str]) -> BookmarksDialog:
        """Build the dialog controller with a real GTK dialog and fake rows."""
        dialog = object.__new__(BookmarksDialog)
        dialog.bm_class = Mock()
        dialog.bookmarks = FakeBookmarks(handles)
        dialog.bm_class.bookmarks = dialog.bookmarks
        dialog.bm_class.is_current.return_value = True
        dialog.database = dialog.bm_class._database
        dialog._retired = False
        dialog._connections = []
        dialog.make_label = lambda handle: (handle, Mock(get_gramps_id=lambda: handle))
        dialog.namemodel = Mock()
        dialog.namelist = Mock()
        dialog.top = Gtk.Dialog()
        dialog.modified = False
        dialog.finalized = False
        dialog.opened = True
        close = patch.object(
            dialog, "close", side_effect=lambda: setattr(dialog, "opened", False)
        )
        self.close_dialog = close.start()
        self.addCleanup(close.stop)
        help_clicked = patch.object(dialog, "help_clicked")
        help_clicked.start()
        self.addCleanup(help_clicked.stop)
        dialog.namemodel.get_selected.return_value = (None, object())
        dialog.namemodel.get_selected_row.return_value = 0
        dialog.namemodel.move_up.return_value = True
        dialog.namemodel.move_down.return_value = True
        dialog.namemodel.row_handles = list(handles or ["person-handle"])
        row_handle = patch.object(
            dialog,
            "get_row_handle",
            side_effect=lambda row: dialog.namemodel.row_handles[row],
        )
        row_handle.start()
        self.addCleanup(row_handle.stop)

        def cb_managed_delete(_top: Gtk.Dialog, response_id: int) -> None:
            """Model ManagedWindow closing on a title-bar delete response."""
            if response_id == Gtk.ResponseType.DELETE_EVENT:
                dialog.opened = False

        dialog.top.connect("response", cb_managed_delete)
        return dialog

    def run_close_route(
        self,
        response_id: int,
        edit: str | None = None,
        handles: list[str] | None = None,
    ) -> BookmarksDialog:
        """Send an optional edit and response through Gtk.Dialog.run()."""
        dialog = self.make_dialog(handles or ["person-handle"])

        def cb_respond() -> bool:
            """Apply the requested fictional edit, then close the GTK dialog."""
            if edit == "remove":
                dialog.delete_clicked(None)
            elif edit == "move-up":
                dialog.namemodel.get_selected_row.return_value = 1
                dialog.up_clicked(None)
            dialog.top.response(response_id)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(cb_respond)
        dialog.edit()
        dialog.top.destroy()
        return dialog

    def test_remove_then_button_escape_and_titlebar_keep_menu_in_sync(self) -> None:
        """Each close route finalizes a removal once without deleting the record."""
        routes = (
            Gtk.ResponseType.CLOSE,
            Gtk.ResponseType.CANCEL,
            Gtk.ResponseType.DELETE_EVENT,
        )
        for response_id in routes:
            with self.subTest(response_id=response_id):
                dialog = self.run_close_route(response_id, "remove")
                self.assertEqual(dialog.bookmarks, [])
                dialog.bm_class.redraw_and_report_change.assert_called_once_with()
                self.assertEqual(dialog.namemodel.remove.call_count, 1)
                if response_id == Gtk.ResponseType.DELETE_EVENT:
                    self.close_dialog.assert_not_called()
                else:
                    self.close_dialog.assert_called_once_with()

    def test_reorder_is_reported_and_no_edit_is_silent(self) -> None:
        """Reordering refreshes the menu; an unchanged list emits no report."""
        reordered = self.run_close_route(
            Gtk.ResponseType.CLOSE,
            "move-up",
            ["person-a", "person-b"],
        )
        self.assertEqual(reordered.bookmarks, ["person-b", "person-a"])
        reordered.bm_class.redraw_and_report_change.assert_called_once_with()

        unchanged = self.run_close_route(Gtk.ResponseType.CANCEL)
        unchanged.bm_class.redraw_and_report_change.assert_not_called()

    def test_repeated_finalization_does_not_report_twice(self) -> None:
        """A repeated close/finalization callback remains harmless."""
        dialog = self.run_close_route(Gtk.ResponseType.CLOSE, "remove")
        dialog.finalize_changes()
        dialog.finalize_changes()
        dialog.bm_class.redraw_and_report_change.assert_called_once_with()


@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class BookmarksDialogModelTest(unittest.TestCase):
    """Exercise row actions against the real GTK list model and saved handles."""

    def make_dialog(self, handles: list[str]) -> BookmarksDialog:
        """Build a dialog with unresolved handles omitted from its visible rows."""
        dialog = object.__new__(BookmarksDialog)
        dialog.bm_class = Mock()
        dialog.bookmarks = FakeBookmarks(handles)
        dialog.bm_class.bookmarks = dialog.bookmarks
        dialog.bm_class.is_current.return_value = True
        dialog.database = dialog.bm_class._database
        dialog._retired = False
        dialog._connections = []
        dialog.make_label = lambda handle: (
            (handle, Mock(get_gramps_id=lambda: handle))
            if handle != "unresolved"
            else (handle, None)
        )
        dialog.namelist = Gtk.TreeView()
        dialog.namemodel = ListModel(
            dialog.namelist, [("Name", -1, 100), ("ID", -1, 50), ("", -1, 0)]
        )
        for handle in dialog.bookmarks.get():
            name, obj = dialog.make_label(handle)
            if obj:
                dialog.namemodel.add([name, obj.get_gramps_id(), handle])
        dialog.modified = False
        dialog.finalized = False
        return dialog

    def test_remove_targets_selected_handle_after_unresolved_saved_row(self) -> None:
        """Removing the first visible row leaves the hidden saved row intact."""
        dialog = self.make_dialog(["unresolved", "alex", "morgan"])
        dialog.namemodel.select_row(0)

        dialog.delete_clicked(None)

        self.assertEqual(dialog.bookmarks, ["unresolved", "morgan"])
        self.assertEqual(dialog.namemodel.count, 1)
        node = dialog.namemodel.model.get_iter((0,))
        self.assertEqual(dialog.namemodel.model.get_value(node, 2), "morgan")

    def test_move_swaps_visible_handles_without_moving_unresolved_entry(self) -> None:
        """Reordering uses the two displayed handles and preserves hidden slots."""
        dialog = self.make_dialog(["unresolved", "alex", "morgan"])
        dialog.namemodel.select_row(1)

        dialog.up_clicked(None)

        self.assertEqual(dialog.bookmarks, ["unresolved", "morgan", "alex"])
        self.assertEqual(
            [
                dialog.namemodel.model.get_value(
                    dialog.namemodel.model.get_iter((row,)), 2
                )
                for row in range(dialog.namemodel.count)
            ],
            ["morgan", "alex"],
        )

    def test_move_down_swaps_displayed_entries_around_unresolved_bookmark(self) -> None:
        """Moving down preserves an unresolved handle's saved position too."""
        dialog = self.make_dialog(["unresolved", "alex", "morgan"])
        dialog.namemodel.select_row(0)

        dialog.down_clicked(None)

        self.assertEqual(dialog.bookmarks, ["unresolved", "morgan", "alex"])
        self.assertEqual(
            [
                dialog.namemodel.model.get_value(
                    dialog.namemodel.model.get_iter((row,)), 2
                )
                for row in range(dialog.namemodel.count)
            ],
            ["morgan", "alex"],
        )

    def test_stale_selected_handle_refreshes_without_mutating_bookmarks(self) -> None:
        """A concurrently removed row cannot cause deletion of another bookmark."""
        dialog = self.make_dialog(["unresolved", "alex", "morgan"])
        dialog.namemodel.select_row(0)
        dialog.bookmarks.remove("alex")

        dialog.delete_clicked(None)

        self.assertEqual(dialog.bookmarks, ["unresolved", "morgan"])
        self.assertFalse(dialog.modified)
        self.assertEqual(dialog.namemodel.count, 2)
        self.assertEqual(
            dialog.namemodel.model.get_value(dialog.namemodel.model.get_iter((0,)), 2),
            "unresolved",
        )
        self.assertEqual(
            dialog.namemodel.model.get_value(dialog.namemodel.model.get_iter((1,)), 2),
            "morgan",
        )


if __name__ == "__main__":
    unittest.main()
