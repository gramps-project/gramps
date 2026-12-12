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
"""Exercise shared native media models and preserve linked originals."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GdkPixbuf, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.errors import ValidationError
from gramps.gen.lib import Family, Media, MediaRef, Person
from gramps.gen.types import MediaHandle
from gramps.gen.utils import thumbnails
from gramps.gui.ddtargets import DdTargets
from gramps.gui.medialibrary import MediaCrop, MediaLibrary, MediaRelink
from gramps.gen.utils.file import create_checksum, media_path_full
from gramps.gui.views.treemodels import MediaModel
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.thumbnailer.imagethumb import ImageThumb


# -------------------------------------------------------------------------
# MediaLibraryTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class MediaLibraryTest(unittest.TestCase):
    """Test the real GTK model with an isolated tree and synthetic local image."""

    def setUp(self) -> None:
        """Build three records without using an installed profile or family data."""
        self.directory = TemporaryDirectory()
        self.database = SQLite()
        self.database.load(self.directory.name)
        self.state = DbState()
        self.state.change_database(self.database)
        self.original = Path(self.directory.name) / "original.png"
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 360, 240)
        pixels.fill(0x116677FF)
        pixels.savev(str(self.original), "png", [], [])
        self.original_bytes = self.original.read_bytes()
        self.handles: list[MediaHandle] = []
        with DbTxn("Fictional media", self.database) as transaction:
            for title, path, mime in (
                ("A local image", str(self.original), "image/png"),
                (
                    "B missing document",
                    str(self.original.with_suffix(".pdf")),
                    "application/pdf",
                ),
                ("C external record", "https://example.invalid/record", "text/html"),
            ):
                media = Media()
                media.set_description(title)
                media.set_path(path)
                media.set_mime_type(mime)
                self.handles.append(self.database.add_media(media, transaction))
        self.window = Gtk.Window()
        self.window.set_default_size(800, 500)
        self.model = MediaModel(self.database, SimpleNamespace(window=self.window))
        tree = Gtk.TreeView(model=self.model)
        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(scroll, True, True, 0)
        self.view = SimpleNamespace(
            dbstate=self.state,
            model=self.model,
            list=tree,
            selection=selection,
            task_scroll=scroll,
            vbox=box,
            _config=Mock(),
            drag_info=lambda: DdTargets.MEDIAOBJ,
            drag_list_info=lambda: DdTargets.LINK_LIST,
            drag_dest_info=lambda: DdTargets.URI_LIST,
            drag_data_get=Mock(),
            drag_data_received=Mock(),
            selected_handles=self.selected_handles,
            row_changed=Mock(),
            edit=Mock(),
        )
        self.view._config.get.return_value = True
        self.previous_modern = config.get("interface.modern-workspace")
        config.set("interface.modern-workspace", True)
        self.gallery = MediaLibrary(self.view)
        box.pack_start(self.gallery, True, True, 0)
        self.window.add(box)
        self.window.show_all()

    def tearDown(self) -> None:
        """Destroy listeners before closing the tree and restore appearance."""
        self.window.destroy()
        self.model.destroy()
        self.database.close()
        config.set("interface.modern-workspace", self.previous_modern)
        self.directory.cleanup()

    def selected_handles(self) -> list[MediaHandle]:
        """Read handles through the same native selection used by editors."""
        model, paths = self.view.selection.get_selected_rows()
        return [model.get_handle_from_iter(model.get_iter(path)) for path in paths]

    def load_tile(self, handle: MediaHandle) -> tuple[Any, str]:
        """Run one queued thumbnail without relying on timing or remote services."""
        self.gallery.cancel_loading()
        self.gallery.pending[handle] = None
        self.gallery.cb_load()
        return self.gallery.cache[handle]

    def create_preview(
        self, handle: MediaHandle
    ) -> tuple[Gtk.Widget, Gtk.Button, Gtk.Label]:
        """Open a fictional tree-local preview and return its action controls."""
        tasks = Mock()
        self.view.uistate = SimpleNamespace(
            viewmanager=SimpleNamespace(workspace_tasks=tasks)
        )
        self.view.selection.unselect_all()
        self.view.selection.select_iter(self.model.get_iter_from_handle(handle))
        self.gallery.cb_preview(self.gallery.preview)
        panel = tasks.open_panel.call_args.args[1]

        def find_named(widget: Gtk.Widget, name: str) -> Gtk.Widget | None:
            """Locate an action within the native panel's widget tree."""
            if widget.get_name() == name:
                return widget
            if not isinstance(widget, Gtk.Container):
                return None
            for child in widget.get_children():
                match = find_named(child, name)
                if match is not None:
                    return match
            return None

        button = find_named(panel, "gramps-media-preview-open")
        status = find_named(panel, "gramps-media-preview-availability")
        self.assertIsNotNone(button)
        self.assertIsNotNone(status)
        return panel, button, status

    def test_flat_root_children_contract(self) -> None:
        """IconView and add-ons can enumerate the real top-level model."""
        self.assertEqual(self.model.iter_n_children(None), 3)
        first = self.model.iter_children(None)
        self.assertEqual(self.model.get_handle_from_iter(first), self.handles[0])
        self.assertFalse(self.model.iter_has_child(first))
        self.assertEqual(self.model.iter_n_children(first), 0)
        self.assertIsNone(self.model.iter_children(first))
        self.assertIsNone(self.model.iter_nth_child(None, 3))
        self.assertEqual(self.model.do_iter_nth_child(None, -1), (False, None))
        self.assertIsNone(self.model.iter_nth_child(first, 0))

    def test_grid_and_list_share_multiple_selection_and_drag_types(self) -> None:
        """Selections in either direction retain typed native drag contracts."""
        self.gallery.grid.select_path(Gtk.TreePath.new_from_indices([0]))
        self.assertEqual(self.selected_handles(), self.handles[:1])
        target = self.gallery.grid.drag_source_get_target_list()
        self.assertTrue(target.find(DdTargets.MEDIAOBJ.atom_drag_type)[0])
        self.gallery.grid.select_all()
        self.assertEqual(set(self.selected_handles()), set(self.handles))
        target = self.gallery.grid.drag_source_get_target_list()
        self.assertTrue(target.find(DdTargets.LINK_LIST.atom_drag_type)[0])
        self.view.selection.unselect_all()
        self.view.selection.select_path(Gtk.TreePath.new_from_indices([2]))
        self.assertEqual(
            [path.to_string() for path in self.gallery.grid.get_selected_items()], ["2"]
        )
        self.gallery.grid_toggle.set_active(False)
        self.assertEqual(self.selected_handles(), self.handles[2:])
        self.assertEqual(self.gallery.stack.get_visible_child_name(), "list")

    def test_media_tooltips_follow_keyboard_cursor_without_changing_selection(
        self,
    ) -> None:
        """Keyboard metadata follows focus while pointer metadata follows hover."""
        grid = self.gallery.grid
        grid.select_path(Gtk.TreePath.new_from_indices([0]))
        grid.select_path(Gtk.TreePath.new_from_indices([2]))
        original_selection = set(self.selected_handles())
        media_before = [
            self.database.get_media_from_handle(handle).serialize()
            for handle in self.handles
        ]

        for index in (1, 0, 2):
            grid.set_cursor(Gtk.TreePath.new_from_indices([index]), None, False)
            tooltip_grid = Mock(wraps=grid)
            tooltip_grid.set_tooltip_item = Mock()
            tooltip = Mock()
            self.assertTrue(self.gallery.cb_tooltip(tooltip_grid, 0, 0, True, tooltip))
            media = self.database.get_media_from_handle(self.handles[index])
            tooltip.set_text.assert_called_with(
                "%s\n%s" % (media.get_description(), media.get_path())
            )
            self.assertEqual(set(self.selected_handles()), original_selection)

        pointer_grid = Mock()
        pointer_grid.convert_widget_to_bin_window_coords.return_value = (12, 24)
        pointer_grid.get_path_at_pos.return_value = Gtk.TreePath.new_from_indices([1])
        pointer_grid.get_model.return_value = self.model
        pointer_grid.set_tooltip_item = Mock()
        pointer_tooltip = Mock()
        self.assertTrue(
            self.gallery.cb_tooltip(pointer_grid, 12, 24, False, pointer_tooltip)
        )
        hovered = self.database.get_media_from_handle(self.handles[1])
        pointer_tooltip.set_text.assert_called_once_with(
            "%s\n%s" % (hovered.get_description(), hovered.get_path())
        )
        self.assertEqual(set(self.selected_handles()), original_selection)
        self.assertEqual(
            [
                self.database.get_media_from_handle(handle).serialize()
                for handle in self.handles
            ],
            media_before,
        )
        self.assertEqual(self.original.read_bytes(), self.original_bytes)

    def test_media_tooltip_suppresses_missing_cursor_and_closed_tree(self) -> None:
        """Invalid focus targets never fall back to an unrelated selected item."""
        grid = Mock()
        grid.get_model.return_value = self.model
        grid.set_tooltip_item = Mock()
        tooltip = Mock()
        grid.get_cursor.return_value = (False, None, None)
        self.assertFalse(self.gallery.cb_tooltip(grid, 0, 0, True, tooltip))
        tooltip.set_text.assert_not_called()

        grid.get_cursor.return_value = (
            True,
            Gtk.TreePath.new_from_indices([99]),
            None,
        )
        self.assertFalse(self.gallery.cb_tooltip(grid, 0, 0, True, tooltip))
        tooltip.set_text.assert_not_called()

        grid.get_cursor.return_value = (
            True,
            Gtk.TreePath.new_from_indices([0]),
            None,
        )
        original_database = self.state.db
        closed_database = Mock()
        closed_database.is_open.return_value = False
        self.state.db = closed_database
        try:
            self.assertFalse(self.gallery.cb_tooltip(grid, 0, 0, True, tooltip))
            tooltip.set_text.assert_not_called()
        finally:
            self.state.db = original_database

    def test_readonly_activation_preserves_native_inspection(self) -> None:
        """Read-only trees still open native details but cannot accept file drops."""
        self.database.readonly = True
        try:
            self.gallery.cb_activated(
                self.gallery.grid, Gtk.TreePath.new_from_indices([0])
            )
            self.view.edit.assert_called_once_with(self.gallery.grid)
            self.gallery.cb_drop(self.gallery.grid, None, 0, 0, None, 0, 0)
            self.view.drag_data_received.assert_not_called()
        finally:
            self.database.readonly = False
        self.gallery.cb_drop(self.gallery.grid, None, 0, 0, None, 0, 0)
        self.view.drag_data_received.assert_called_once()

    def test_fresh_thumbnail_cache_and_parallel_reader(self) -> None:
        """Publish a usable preview only after its renderer reports success."""
        cache = Path(self.directory.name, "Fictional Ω", "large")
        with (
            patch.object(thumbnails, "THUMB_LARGE", str(cache)),
            patch.object(thumbnails, "get_thumbnailers", return_value=[ImageThumb()]),
        ):
            original = str(self.original)
            preview = Path(
                thumbnails.get_thumbnail_path(
                    original, "image/png", size=thumbnails.SIZE_LARGE
                )
            )
            self.assertEqual(preview.parent, cache)
            self.assertGreater(
                GdkPixbuf.Pixbuf.new_from_file(str(preview)).get_width(), 0
            )
            before = preview.read_bytes()
            os.utime(preview, (1, 1))

            def fail_partial(
                mime: str, source: str, target: str, size: int, rectangle: object
            ) -> bool:
                """A concurrent reader should still see the old complete preview."""
                Path(target).write_bytes(b"partial")
                self.assertEqual(preview.read_bytes(), before)
                return False

            with patch.object(
                thumbnails, "run_thumbnailer", side_effect=fail_partial
            ) as render:
                fallback = thumbnails.get_thumbnail_path(
                    original, "image/png", size=thumbnails.SIZE_LARGE
                )
                render.assert_called_once()
                self.assertEqual(Path(fallback).name, "document.png")
            self.assertEqual(preview.read_bytes(), before)
            self.assertEqual(list(cache.iterdir()), [preview])
            self.assertEqual(self.original.read_bytes(), self.original_bytes)

    def test_narrow_preview_keeps_one_pixel(self) -> None:
        """An unusually long scan still has a valid short dimension."""
        image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 1, 2048)
        image.fill(0x116677FF)
        source = Path(self.directory.name, "strip.png")
        target = Path(self.directory.name, "preview.png")
        image.savev(str(source), "png", [], [])
        self.assertTrue(
            ImageThumb().run(
                "image/png", str(source), str(target), thumbnails.SIZE_NORMAL, None
            )
        )
        self.assertEqual(GdkPixbuf.Pixbuf.new_from_file(str(target)).get_width(), 1)

    def test_preview_cache_refuses_storage_and_empty_output(self) -> None:
        """Do not replace an unrelated file or cache a false success."""
        cache = Path(self.directory.name, "cache")
        cache.write_bytes(b"existing content")
        with (
            patch.object(thumbnails, "THUMB_NORMAL", str(cache)),
            patch.object(thumbnails, "run_thumbnailer", return_value=True) as render,
        ):
            fallback = thumbnails.get_thumbnail_path(str(self.original), "image/png")
            self.assertEqual(Path(fallback).name, "document.png")
            render.assert_not_called()
            self.assertEqual(cache.read_bytes(), b"existing content")
            cache.unlink()
            fallback = thumbnails.get_thumbnail_path(str(self.original), "image/png")
            self.assertEqual(Path(fallback).name, "document.png")
            render.assert_called_once()
            self.assertFalse(list(cache.iterdir()))

    def test_thumbnail_status_does_not_change_originals(self) -> None:
        """Local previews, missing files and external links remain distinct."""
        pixels, text = self.load_tile(self.handles[0])
        self.assertLessEqual(pixels.get_width(), 160)
        self.assertLessEqual(pixels.get_height(), 120)
        self.assertIn("Available", text)
        self.assertIn("0 linked records", text)
        with patch("gramps.gui.medialibrary.get_thumbnail_image") as loader:
            self.assertIn("File missing", self.load_tile(self.handles[1])[1])
            self.assertIn("External link", self.load_tile(self.handles[2])[1])
            loader.assert_not_called()
        self.assertEqual(self.original.read_bytes(), self.original_bytes)

    def test_failed_thumbnail_is_cached_and_does_not_strand_queue(self) -> None:
        """One broken preview leaves later tiles loadable and invalidates normally."""
        with DbTxn("Fictional local media", self.database) as transaction:
            for handle in self.handles:
                media = self.database.get_media_from_handle(handle)
                media.set_path(str(self.original))
                self.database.commit_media(media, transaction)
        before = [
            self.database.get_media_from_handle(handle).serialize()
            for handle in self.handles
        ]
        pixels = GdkPixbuf.Pixbuf.new_from_file(str(self.original))
        self.gallery.cancel_loading()
        self.gallery.cache.clear()
        self.gallery.pending.update((handle, None) for handle in self.handles)

        with patch(
            "gramps.gui.medialibrary.get_thumbnail_image",
            side_effect=[pixels, RuntimeError("fictional decode failure"), pixels],
        ) as loader:
            with self.assertLogs("gramps.gui.medialibrary", level="ERROR"):
                while self.gallery.cb_load():
                    pass
            self.assertFalse(self.gallery.pending)
            self.assertEqual(self.gallery.load_source, 0)
            failed_label = self.gallery.cache[self.handles[1]][1]
            self.assertIn("B missing document", failed_label)
            self.assertIn(
                self.database.get_media_from_handle(self.handles[1]).gramps_id,
                failed_label,
            )
            self.assertIn("Preview unavailable", failed_label)
            self.assertIsNone(self.gallery.cache[self.handles[1]][0])
            self.assertIsNotNone(self.gallery.cache[self.handles[2]][0])

            self.gallery.tile(
                self.model, self.model.get_iter_from_handle(self.handles[1])
            )
            self.assertEqual(loader.call_count, 3)

        self.gallery.cb_changed()
        self.gallery.pending[self.handles[1]] = None
        with patch(
            "gramps.gui.medialibrary.get_thumbnail_image", return_value=pixels
        ) as retry:
            while self.gallery.cb_load():
                pass
        retry.assert_called_once()
        self.assertIn("Available", self.gallery.cache[self.handles[1]][1])
        self.assertEqual(
            [
                self.database.get_media_from_handle(handle).serialize()
                for handle in self.handles
            ],
            before,
        )
        self.assertEqual(self.original.read_bytes(), self.original_bytes)

    def test_failed_backlink_count_is_unavailable_until_invalidation(self) -> None:
        """Failed backlink reads never report a fabricated zero count."""
        handle = self.handles[0]
        with patch.object(
            self.database,
            "find_backlink_handles",
            side_effect=RuntimeError("fictional backlink failure"),
        ) as backlinks:
            with self.assertLogs("gramps.gui.medialibrary", level="ERROR"):
                _pixels, text = self.load_tile(handle)
            self.assertIn("Linked-record count unavailable", text)
            self.assertNotIn("0 linked records", text)
            self.gallery.tile(self.model, self.model.get_iter_from_handle(handle))
            self.assertEqual(backlinks.call_count, 1)

        self.gallery.cb_changed()
        with patch.object(
            self.database, "find_backlink_handles", return_value=[]
        ) as retry:
            _pixels, text = self.load_tile(handle)
        self.assertIn("0 linked records", text)
        retry.assert_called_once()

    def test_edit_undo_redo_invalidate_tiles(self) -> None:
        """Undo and redo refresh labels even without changing the commit counter."""
        handle = self.handles[0]
        self.load_tile(handle)
        record = self.database.get_media_from_handle(handle)
        with DbTxn("Edit media title", self.database) as transaction:
            record.set_description("Changed title")
            self.database.commit_media(record, transaction)
        self.assertNotIn(handle, self.gallery.cache)
        self.assertIn("Changed title", self.load_tile(handle)[1])
        self.database.undo()
        self.assertNotIn(handle, self.gallery.cache)
        self.assertIn("A local image", self.load_tile(handle)[1])
        self.database.redo()
        self.assertNotIn(handle, self.gallery.cache)
        self.assertIn("Changed title", self.load_tile(handle)[1])

    def test_relink_shared_missing_media_preserves_records_files_and_undo(self) -> None:
        """One relink updates shared file metadata while preserving owner crops."""
        handle = self.handles[1]
        self.database.set_mediapath(self.directory.name)
        owners = []
        with DbTxn("Shared fictional media", self.database) as txn:
            media = self.database.get_media_from_handle(handle)
            media.set_privacy(True)
            media.set_checksum("old checksum")
            self.database.commit_media(media, txn)
            for number, crop in enumerate(((0, 0, 50, 50), (25, 30, 80, 90))):
                owner = Person()
                owner.get_primary_name().set_first_name("Fictional owner %d" % number)
                reference = MediaRef()
                reference.ref = handle
                reference.set_rectangle(crop)
                reference.set_privacy(bool(number))
                owner.add_media_reference(reference)
                self.database.add_person(owner, txn)
                owners.append((owner.handle, owner.serialize()))
        original = self.database.get_media_from_handle(handle).serialize()
        self.load_tile(handle)
        review = MediaRelink(self.state, handle, self.window)
        try:
            with (
                patch.object(
                    config, "set", side_effect=AssertionError("No preference writes")
                ),
                patch.object(
                    config, "save", side_effect=AssertionError("No settings save")
                ),
            ):
                review.choose_replacement(str(self.original))
                review.relative.set_active(True)
                self.assertEqual(len(review.owners), 2)
                self.assertEqual(
                    self.database.get_media_from_handle(handle).serialize(), original
                )
                review.apply_relink()
            changed = self.database.get_media_from_handle(handle)
            expected = Media()
            expected.unserialize(original)
            expected.set_path("original.png")
            expected.set_mime_type("image/png")
            expected.set_checksum(create_checksum(str(self.original)))
            expected.change = changed.change
            self.assertEqual(changed.serialize(), expected.serialize())
            self.assertEqual(
                Path(media_path_full(self.database, changed.get_path())), self.original
            )
            self.assertIn("Available", self.load_tile(handle)[1])
            for owner_handle, saved in owners:
                self.assertEqual(
                    self.database.get_person_from_handle(owner_handle).serialize(),
                    saved,
                )
            self.database.undo()
            self.assertEqual(
                self.database.get_media_from_handle(handle).serialize(), original
            )
            self.assertIn("File missing", self.load_tile(handle)[1])
            self.database.redo()
            self.assertEqual(
                self.database.get_media_from_handle(handle).serialize(),
                changed.serialize(),
            )
            self.assertEqual(self.original.read_bytes(), self.original_bytes)
        finally:
            review.destroy()

    def test_relink_cancel_and_non_image_replacement(self) -> None:
        """Staging and cancelling are inert, and document files remain supported."""
        handle = self.handles[0]
        before = self.database.get_media_from_handle(handle).serialize()
        replacement = Path(self.directory.name) / "fictional.txt"
        replacement.write_text("Fictional media document", encoding="utf-8")
        review = MediaRelink(self.state, handle, self.window)
        review.choose_replacement(str(replacement))
        review.response(Gtk.ResponseType.CANCEL)
        self.assertEqual(
            self.database.get_media_from_handle(handle).serialize(), before
        )
        self.assertEqual(self.original.read_bytes(), self.original_bytes)
        self.assertEqual(
            replacement.read_text(encoding="utf-8"), "Fictional media document"
        )
        review = MediaRelink(self.state, handle, self.window)
        try:
            review.choose_replacement(str(replacement))
            review.apply_relink()
            self.assertEqual(
                self.database.get_media_from_handle(handle).get_mime_type(),
                "text/plain",
            )
        finally:
            review.destroy()

    def test_relink_rejects_file_record_owner_and_tree_changes(self) -> None:
        """A stale review cannot overwrite edits or follow an old-tree handle."""
        handle = self.handles[1]
        before = self.database.get_media_from_handle(handle).serialize()
        replacement = Path(self.directory.name) / "replacement.txt"
        replacement.write_text("Before", encoding="utf-8")
        for change in ("file", "record", "owner", "readonly", "tree", "closed"):
            with self.subTest(change=change):
                review = MediaRelink(self.state, handle, self.window)
                review.choose_replacement(str(replacement))
                try:
                    if change == "file":
                        replacement.write_text(
                            "After changed content", encoding="utf-8"
                        )
                    elif change == "record":
                        with DbTxn("Concurrent fictional edit", self.database) as txn:
                            record = self.database.get_media_from_handle(handle)
                            record.set_description("Concurrent change")
                            self.database.commit_media(record, txn)
                    elif change == "owner":
                        with DbTxn(
                            "Concurrent fictional reference", self.database
                        ) as txn:
                            person = Person()
                            ref = MediaRef()
                            ref.ref = handle
                            person.add_media_reference(ref)
                            self.database.add_person(person, txn)
                    elif change == "readonly":
                        self.database.readonly = True
                    elif change == "tree":
                        self.state.db = DbState().db
                    else:
                        review.cb_invalidated()
                    with self.assertRaises(ValidationError):
                        review.apply_relink()
                finally:
                    self.state.db = self.database
                    self.database.readonly = False
                    if change in ("record", "owner"):
                        self.database.undo()
                    review.destroy()
                self.assertEqual(
                    self.database.get_media_from_handle(handle).serialize(), before
                )

    def test_relink_action_tracks_single_selection_in_both_modes(self) -> None:
        """Both library representations expose the same guarded relink review."""
        self.view.selection.unselect_all()
        self.assertFalse(self.gallery.relink.get_sensitive())
        self.view.selection.select_path(Gtk.TreePath.new_from_indices([1]))
        self.assertTrue(self.gallery.relink.get_sensitive())
        for grid in (True, False):
            self.gallery.grid_toggle.set_active(grid)
            with patch("gramps.gui.medialibrary.MediaRelink") as constructor:
                self.gallery.cb_relink(self.gallery.relink)
                constructor.assert_called_once_with(
                    self.state, self.handles[1], self.window
                )
        self.database.readonly = True
        with patch("gramps.gui.medialibrary.MediaRelink") as constructor:
            self.gallery.cb_relink(self.gallery.relink)
            constructor.assert_not_called()
        self.database.readonly = False
        self.view.selection.select_all()
        self.assertFalse(self.gallery.relink.get_sensitive())

    def test_action_guidance_tracks_selection_tree_and_classic_mode(self) -> None:
        """Guidance follows selection and access without opening or changing media."""
        before = [
            self.database.get_media_from_handle(handle).serialize()
            for handle in self.handles
        ]
        original_bytes = self.original.read_bytes()
        self.assertIn("Select a media record", self.gallery.guidance.get_text())
        self.assertIn("Link file adds a media record", self.gallery.guidance.get_text())

        with (
            patch("gramps.gui.medialibrary.MediaRelink") as relink,
            patch("gramps.gui.medialibrary.MediaCrop") as crop,
        ):
            self.view.selection.select_path(Gtk.TreePath.new_from_indices([0]))
            self.assertIn(
                "update the shared media record", self.gallery.guidance.get_text()
            )
            self.assertIn(
                "local image and a linked reference", self.gallery.guidance.get_text()
            )
            for grid in (True, False):
                self.gallery.grid_toggle.set_active(grid)
                self.assertEqual(self.view.selected_handles(), self.handles[:1])
                self.assertIn(
                    "update the shared media record", self.gallery.guidance.get_text()
                )

            self.view.selection.select_all()
            self.assertIn("3 media records selected", self.gallery.guidance.get_text())
            self.assertTrue(self.gallery.link.get_sensitive())
            self.assertFalse(self.gallery.relink.get_sensitive())
            self.assertFalse(self.gallery.copy.get_sensitive())
            self.assertFalse(self.gallery.crop.get_sensitive())

            self.database.readonly = True
            self.gallery.update_relink()
            self.assertIn("This tree is read-only", self.gallery.guidance.get_text())
            self.assertTrue(self.gallery.preview.get_sensitive())
            self.assertFalse(self.gallery.link.get_sensitive())
            self.assertFalse(self.gallery.relink.get_sensitive())
            self.database.readonly = False

            config.set("interface.modern-workspace", False)
            self.assertFalse(self.gallery.guidance.get_visible())
            config.set("interface.modern-workspace", True)
            self.assertTrue(self.gallery.guidance.get_visible())

            original_database = self.state.db
            try:
                self.state.db = Mock()
                self.state.db.is_open.return_value = False
                self.gallery.cb_closed()
                self.assertIn("Open a family tree", self.gallery.guidance.get_text())
                self.assertFalse(self.gallery.preview.get_sensitive())
                self.assertFalse(self.gallery.link.get_sensitive())
            finally:
                self.state.db = original_database

            relink.assert_not_called()
            crop.assert_not_called()

        self.assertEqual(
            [
                self.database.get_media_from_handle(handle).serialize()
                for handle in self.handles
            ],
            before,
        )
        self.assertEqual(self.original.read_bytes(), original_bytes)

    def test_preview_opens_its_bound_local_file_after_selection_changes(self) -> None:
        """A read-only panel opens its own available file, not the new selection."""
        document = self.database.get_media_from_handle(self.handles[1])
        with DbTxn("Fictional available document", self.database) as transaction:
            document.set_path(str(self.original))
            document.set_mime_type("application/pdf")
            self.database.commit_media(document, transaction)

        _panel, button, status = self.create_preview(self.handles[1])
        self.assertEqual(button.get_label(), "Open original file")
        self.assertTrue(button.get_sensitive())
        self.assertIn("Available local file", status.get_text())
        self.view.selection.unselect_all()
        self.view.selection.select_iter(
            self.model.get_iter_from_handle(self.handles[0])
        )
        self.database.readonly = True
        try:
            with (
                patch(
                    "gramps.gui.medialibrary.open_file_with_default_application"
                ) as open_file,
                patch("gramps.gui.medialibrary.display_url") as display,
            ):
                button.clicked()
            open_file.assert_called_once_with(str(self.original), self.view.uistate)
            display.assert_not_called()
        finally:
            self.database.readonly = False

    def test_preview_opens_http_only_on_explicit_action_and_disables_unsupported(
        self,
    ) -> None:
        """Valid websites wait for activation; missing and unsupported targets stay disabled."""
        url = "https://example.invalid/record"
        with patch("gramps.gui.medialibrary.display_url") as display:
            _panel, button, status = self.create_preview(self.handles[2])
            self.assertEqual(button.get_label(), "Open external website")
            self.assertTrue(button.get_sensitive())
            self.assertIn("opens only when you choose", status.get_text())
            display.assert_not_called()
            button.clicked()
            display.assert_called_once_with(url)

        _panel, missing_button, missing_status = self.create_preview(self.handles[1])
        self.assertFalse(missing_button.get_sensitive())
        self.assertIn("unavailable", missing_status.get_text())

        for link in ("ftp://example.invalid/record", "https://[broken"):
            with self.subTest(link=link):
                media = self.database.get_media_from_handle(self.handles[2])
                with DbTxn("Fictional unsupported media link", self.database) as txn:
                    if link == "https://[broken":
                        media.path = link
                    else:
                        media.set_path(link)
                    self.database.commit_media(media, txn)
                _panel, disabled_button, disabled_status = self.create_preview(
                    self.handles[2]
                )
                self.assertFalse(disabled_button.get_sensitive())
                self.assertIn("Unsupported link", disabled_status.get_text())
                with patch("gramps.gui.medialibrary.display_url") as display:
                    disabled_button.clicked()
                display.assert_not_called()
                self.database.undo()

    def test_preview_rejects_stale_file_record_and_tree_before_opening(self) -> None:
        """A stale panel target is disabled and never dispatched to the desktop."""
        for change in ("file", "record", "tree"):
            with self.subTest(change=change):
                _panel, button, status = self.create_preview(self.handles[0])
                try:
                    if change == "file":
                        self.original.unlink()
                    elif change == "record":
                        media = self.database.get_media_from_handle(self.handles[0])
                        with DbTxn(
                            "Fictional changed media preview", self.database
                        ) as txn:
                            media.set_description("Changed after preview")
                            self.database.commit_media(media, txn)
                    else:
                        self.state.db = DbState().db
                    with patch(
                        "gramps.gui.medialibrary.open_file_with_default_application"
                    ) as open_file:
                        button.clicked()
                    open_file.assert_not_called()
                    self.assertFalse(button.get_sensitive())
                    self.assertTrue(status.get_text())
                finally:
                    self.state.db = self.database
                    self.original.write_bytes(self.original_bytes)
                    if change == "record":
                        self.database.undo()

    def test_backlinks_refresh_after_owner_undo(self) -> None:
        """Changing an owner invalidates counts even when the media is unchanged."""
        handle = self.handles[0]
        self.load_tile(handle)
        with DbTxn("Link media to a fictional person", self.database) as transaction:
            person = Person()
            reference = MediaRef()
            reference.ref = handle
            person.add_media_reference(reference)
            self.database.add_person(person, transaction)
        self.assertNotIn(handle, self.gallery.cache)
        self.assertIn("1 linked record", self.load_tile(handle)[1])
        self.database.undo()
        self.assertNotIn(handle, self.gallery.cache)
        self.assertIn("0 linked records", self.load_tile(handle)[1])

    def add_crop_owners(self) -> list[tuple[str, Any, Any]]:
        """Create independent and duplicate references with separate crop/privacy."""
        owners = []
        with DbTxn("Fictional crop owners", self.database) as transaction:
            for kind, record in (("Person", Person()), ("Family", Family())):
                for crop in ((5, 10, 60, 70), (20, 30, 90, 100)):
                    reference = MediaRef()
                    reference.ref = self.handles[0]
                    reference.set_rectangle(crop)
                    reference.set_privacy(True)
                    record.add_media_reference(reference)
                self.database.method("add_%s", kind)(record, transaction)
                owners.append((kind, record.handle, record.serialize()))
        return owners

    def test_link_file_cancel_apply_and_undo_preserve_original(self) -> None:
        """Link creates one record only on Apply; Undo leaves the file untouched."""
        before = self.database.get_number_of_media()
        for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.APPLY):
            review = MediaRelink(self.state, None, self.window, operation="link")
            with patch.object(
                config, "set", side_effect=AssertionError("No preference writes")
            ):
                review.choose_replacement(str(self.original))
                review.description.set_text("New linked original")
                self.assertEqual(self.database.get_number_of_media(), before)
                review.response(response)
            self.assertEqual(self.original.read_bytes(), self.original_bytes)
        added = set(self.database.get_media_handles()) - set(self.handles)
        self.assertEqual(len(added), 1)
        record = self.database.get_media_from_handle(added.pop())
        self.assertEqual(record.get_description(), "New linked original")
        self.assertEqual(record.get_checksum(), create_checksum(str(self.original)))
        self.database.undo()
        self.assertEqual(self.database.get_number_of_media(), before)
        self.database.redo()
        self.assertEqual(self.database.get_number_of_media(), before + 1)
        self.assertEqual(self.original.read_bytes(), self.original_bytes)

    def test_copy_preserves_owners_original_and_undo_redo(self) -> None:
        """A verified copy changes only shared path fields and survives Undo."""
        owners = self.add_crop_owners()
        self.database.set_mediapath(self.directory.name)
        saved = self.database.get_media_from_handle(self.handles[0]).serialize()
        destination = Path(self.directory.name) / "copy.png"
        for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.APPLY):
            review = MediaRelink(
                self.state, self.handles[0], self.window, operation="copy"
            )
            with patch.object(
                config, "set", side_effect=AssertionError("No preference writes")
            ):
                review.choose_replacement(str(destination))
                review.relative.set_active(True)
                self.assertFalse(destination.exists())
                review.response(response)
        changed = self.database.get_media_from_handle(self.handles[0]).serialize()
        self.assertEqual(
            self.database.get_media_from_handle(self.handles[0]).get_path(), "copy.png"
        )
        self.assertEqual(destination.read_bytes(), self.original_bytes)
        for kind, handle, serial in owners:
            self.assertEqual(
                self.database.method("get_%s_from_handle", kind)(handle).serialize(),
                serial,
            )
        self.database.undo()
        self.assertEqual(
            self.database.get_media_from_handle(self.handles[0]).serialize(), saved
        )
        self.assertEqual(destination.read_bytes(), self.original_bytes)
        self.database.redo()
        self.assertEqual(
            self.database.get_media_from_handle(self.handles[0]).serialize(), changed
        )
        self.assertEqual(self.original.read_bytes(), self.original_bytes)

    def test_copy_rejects_overwrite_and_changed_source(self) -> None:
        """Late destination creation and changed source cannot overwrite any file."""
        destination = Path(self.directory.name) / "copy.png"
        review = MediaRelink(self.state, self.handles[0], self.window, operation="copy")
        try:
            with self.assertRaises(ValidationError):
                review.choose_replacement(str(self.original))
            review.choose_replacement(str(destination))
            destination.write_bytes(b"Other file")
            with self.assertRaises(FileExistsError):
                review.apply_relink()
            self.assertEqual(destination.read_bytes(), b"Other file")
            destination.unlink()
            self.original.write_bytes(b"Changed image")
            with self.assertRaises(ValidationError):
                review.apply_relink()
            self.assertFalse(destination.exists())
        finally:
            review.destroy()

    def test_copy_survives_failed_post_commit_refresh(self) -> None:
        """A confirmed database write must not lose the file it now references."""
        destination = Path(self.directory.name) / "committed.png"
        review = MediaRelink(self.state, self.handles[0], self.window, operation="copy")
        self.addCleanup(review.destroy)
        review.choose_replacement(str(destination))
        with patch.object(self.database, "_emit_changes", side_effect=RuntimeError):
            with self.assertRaisesRegex(ValidationError, "copy was saved"):
                review.apply_relink()
        self.assertTrue(review.invalidated)
        self.assertEqual(destination.read_bytes(), self.original_bytes)
        stored = self.database.get_media_from_handle(self.handles[0])
        self.assertEqual(Path(stored.get_path()).name, destination.name)

    def test_failed_copy_commit_removes_only_unchanged_owned_copy(self) -> None:
        """Database failure cleans its own copy; intervening file edits survive."""
        saved = self.database.get_media_from_handle(self.handles[0]).serialize()
        destination = Path(self.directory.name) / "copy.png"
        for changed in (False, True):
            review = MediaRelink(
                self.state, self.handles[0], self.window, operation="copy"
            )
            review.choose_replacement(str(destination))

            def fail_commit(*args: Any) -> None:
                """Simulate a failed database write after an optional external edit."""
                if changed:
                    destination.write_bytes(b"Changed outside review")
                raise ValidationError("Fictional write failure")

            try:
                with patch.object(
                    self.database, "commit_media", side_effect=fail_commit
                ):
                    with self.assertRaises(ValidationError):
                        review.apply_relink()
                self.assertEqual(destination.exists(), changed)
                if changed:
                    self.assertEqual(
                        destination.read_bytes(), b"Changed outside review"
                    )
                self.assertEqual(
                    self.database.get_media_from_handle(self.handles[0]).serialize(),
                    saved,
                )
                self.assertEqual(self.original.read_bytes(), self.original_bytes)
            finally:
                review.destroy()

    def test_crop_changes_one_duplicate_reference_and_undo(self) -> None:
        """Crop belongs to exactly one owner/list position, including non-persons."""
        owners = self.add_crop_owners()
        media = self.database.get_media_from_handle(self.handles[0]).serialize()
        for kind, handle, serial in owners:
            review = MediaCrop(self.state, self.handles[0], self.window)
            try:
                self.assertEqual(len(review.references), 4)
                review.owner.set_active(review.references.index((kind, handle, 1)))
                review.set_rectangle((10, 20, 70, 90))
                self.assertEqual(review.preview.get_pixbuf().get_height(), 124)
                review.apply_crop()
                changed = self.database.method("get_%s_from_handle", kind)(handle)
                expected = type(changed)()
                expected.unserialize(serial)
                expected.get_media_list()[1].set_rectangle((10, 20, 70, 90))
                expected.change = changed.change
                self.assertEqual(changed.serialize(), expected.serialize())
                self.assertEqual(
                    self.database.get_media_from_handle(self.handles[0]).serialize(),
                    media,
                )
                self.assertEqual(self.original.read_bytes(), self.original_bytes)
                self.database.undo()
                self.assertEqual(
                    self.database.method("get_%s_from_handle", kind)(
                        handle
                    ).serialize(),
                    serial,
                )
                self.database.redo()
                self.assertEqual(
                    self.database.method("get_%s_from_handle", kind)(
                        handle
                    ).serialize(),
                    changed.serialize(),
                )
                self.database.undo()
            finally:
                review.destroy()

    def test_crop_switch_keep_editing_restores_selection_and_preview(self) -> None:
        """Keeping a draft restores its exact owner, coordinates and selection."""
        owners = self.add_crop_owners()
        review = MediaCrop(self.state, self.handles[0], self.window)
        try:
            draft = (10, 20, 75, 85)
            review.set_rectangle(draft)
            selected_region = review.selection.get_selection()
            preview_pixels = review.preview.get_pixbuf().get_pixels()
            destination = review.references.index(("Person", owners[0][1], 1))

            with patch.object(review, "confirm_discard_crop", return_value=False):
                review.owner.set_active(destination)

            self.assertEqual(review.owner.get_active(), review.current_reference)
            self.assertEqual(review.current_reference, 0)
            self.assertEqual(review.rectangle, draft)
            self.assertEqual(review.selection.get_selection(), selected_region)
            self.assertEqual(review.preview.get_pixbuf().get_pixels(), preview_pixels)
            for kind, handle, serial in owners:
                self.assertEqual(
                    self.database.method("get_%s_from_handle", kind)(
                        handle
                    ).serialize(),
                    serial,
                )
        finally:
            review.destroy()

    def test_crop_switch_discards_draft_only_after_confirmation(self) -> None:
        """Confirming a switch loads that exact duplicate or family reference."""
        owners = self.add_crop_owners()
        media = self.database.get_media_from_handle(self.handles[0]).serialize()
        review = MediaCrop(self.state, self.handles[0], self.window)
        try:
            review.set_rectangle((10, 20, 75, 85))
            destination = review.references.index(("Family", owners[1][1], 1))
            with patch.object(review, "confirm_discard_crop", return_value=True):
                review.owner.set_active(destination)

            self.assertEqual(review.current_reference, destination)
            self.assertEqual(review.rectangle, (20, 30, 90, 100))
            self.assertTrue(review.apply_button.get_sensitive())
            self.assertEqual(
                self.database.get_media_from_handle(self.handles[0]).serialize(),
                media,
            )
            for kind, handle, serial in owners:
                self.assertEqual(
                    self.database.method("get_%s_from_handle", kind)(
                        handle
                    ).serialize(),
                    serial,
                )
        finally:
            review.destroy()

    def test_crop_switch_without_unsaved_changes_needs_no_confirmation(self) -> None:
        """Saved values and None/full-image values compare without false prompts."""
        owners = self.add_crop_owners()
        with DbTxn("Fictional full-image crop", self.database) as transaction:
            person = self.database.get_person_from_handle(owners[0][1])
            person.get_media_list()[0].set_rectangle(None)
            self.database.commit_person(person, transaction)

        review = MediaCrop(self.state, self.handles[0], self.window)
        try:
            initial_reference = review.references.index(("Person", owners[0][1], 0))
            review.owner.set_active(initial_reference)
            self.assertEqual(review.saved_rectangle, (0, 0, 100, 100))
            review.set_rectangle((0, 0, 100, 100))
            destination = review.references.index(("Person", owners[0][1], 1))
            with patch.object(review, "confirm_discard_crop") as confirm:
                review.owner.set_active(destination)
            confirm.assert_not_called()
            self.assertEqual(review.current_reference, destination)
            self.assertEqual(review.rectangle, (20, 30, 90, 100))

            saved = review.saved_rectangle
            review.set_rectangle((10, 10, 80, 80))
            review.set_rectangle(saved)
            destination = review.references.index(("Family", owners[1][1], 0))
            with patch.object(review, "confirm_discard_crop") as confirm:
                review.owner.set_active(destination)
            confirm.assert_not_called()
        finally:
            review.destroy()

    def test_crop_switch_confirmation_uses_keep_default_and_close_cancels(self) -> None:
        """Dialog close is cancellation, and Keep editing is the default action."""
        review = MediaCrop(self.state, self.handles[0], self.window)
        try:
            for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT):
                dialog = Mock()
                dialog.run.return_value = response
                with patch(
                    "gramps.gui.medialibrary.Gtk.MessageDialog", return_value=dialog
                ) as message_dialog:
                    self.assertFalse(review.confirm_discard_crop())
                message_dialog.assert_called_once()
                dialog.add_button.assert_any_call(
                    "Keep editing", Gtk.ResponseType.CANCEL
                )
                dialog.add_button.assert_any_call(
                    "Discard and switch", Gtk.ResponseType.ACCEPT
                )
                dialog.set_default_response.assert_called_once_with(
                    Gtk.ResponseType.CANCEL
                )
                dialog.destroy.assert_called_once()

            dialog = Mock()
            dialog.run.return_value = Gtk.ResponseType.ACCEPT
            with patch(
                "gramps.gui.medialibrary.Gtk.MessageDialog", return_value=dialog
            ):
                self.assertTrue(review.confirm_discard_crop())
        finally:
            review.destroy()

    def test_crop_switch_revalidates_tree_and_owner_after_confirmation(self) -> None:
        """A tree or reference change during confirmation invalidates Apply."""
        owners = self.add_crop_owners()
        for change in ("tree", "owner"):
            with self.subTest(change=change):
                review = MediaCrop(self.state, self.handles[0], self.window)
                review.set_rectangle((10, 20, 75, 85))
                destination = review.references.index(("Person", owners[0][1], 1))

                def change_during_confirmation() -> bool:
                    """Change the bound review while its modal prompt is open."""
                    if change == "tree":
                        self.state.db = DbState().db
                    else:
                        person = self.database.get_person_from_handle(owners[0][1])
                        person.set_media_list(list(reversed(person.get_media_list())))
                        with DbTxn(
                            "Concurrent crop reference change", self.database
                        ) as transaction:
                            self.database.commit_person(person, transaction)
                    return True

                try:
                    with patch.object(
                        review,
                        "confirm_discard_crop",
                        side_effect=change_during_confirmation,
                    ):
                        review.owner.set_active(destination)

                    self.assertTrue(review.invalidated)
                    self.assertFalse(review.apply_button.get_sensitive())
                finally:
                    self.state.db = self.database
                    if change == "owner":
                        self.database.undo()
                    review.destroy()

    def test_crop_cancel_reset_and_invalid_coordinates(self) -> None:
        """Cancel is inert; full-image crops normalise to None; invalid edges reject."""
        owners = self.add_crop_owners()
        review = MediaCrop(self.state, self.handles[0], self.window)
        review.set_rectangle((30, 30, 80, 80))
        review.response(Gtk.ResponseType.CANCEL)
        for kind, handle, serial in owners:
            self.assertEqual(
                self.database.method("get_%s_from_handle", kind)(handle).serialize(),
                serial,
            )
        review = MediaCrop(self.state, self.handles[0], self.window)
        try:
            review.set_rectangle((70, 20, 50, 90))
            self.assertFalse(review.apply_button.get_sensitive())
            with self.assertRaises(ValidationError):
                review.apply_crop()
            review.cb_reset(None)
            kind, handle, index = review.references[review.owner.get_active()]
            review.apply_crop()
            self.assertIsNone(
                self.database.method("get_%s_from_handle", kind)(handle)
                .get_media_list()[index]
                .get_rectangle()
            )
        finally:
            review.destroy()

    def test_crop_rejects_owner_image_and_tree_changes(self) -> None:
        """Reordered references, changed originals and expired trees invalidate review."""
        owners = self.add_crop_owners()
        for change in ("owner", "image", "readonly", "tree", "closed"):
            with self.subTest(change=change):
                review = MediaCrop(self.state, self.handles[0], self.window)
                review.set_rectangle((10, 10, 80, 80))
                try:
                    if change == "owner":
                        person = self.database.get_person_from_handle(owners[0][1])
                        person.set_media_list(list(reversed(person.get_media_list())))
                        with DbTxn(
                            "Concurrent reference reorder", self.database
                        ) as transaction:
                            self.database.commit_person(person, transaction)
                    elif change == "image":
                        self.original.write_bytes(b"Changed image")
                    elif change == "readonly":
                        self.database.readonly = True
                    elif change == "tree":
                        self.state.db = DbState().db
                    else:
                        review.cb_invalidated()
                    with self.assertRaises(ValidationError):
                        review.apply_crop()
                finally:
                    self.state.db = self.database
                    self.database.readonly = False
                    self.original.write_bytes(self.original_bytes)
                    if change == "owner":
                        self.database.undo()
                    review.destroy()

    def test_crop_unlinked_and_non_image_media(self) -> None:
        """An unlinked image has an explanation; missing and remote files reject."""
        review = MediaCrop(self.state, self.handles[0], self.window)
        try:
            self.assertFalse(review.apply_button.get_sensitive())
            with self.assertRaises(ValidationError):
                review.apply_crop()
        finally:
            review.destroy()
        for handle in self.handles[1:]:
            with self.assertRaises(ValidationError):
                MediaCrop(self.state, handle, self.window)

    def test_model_replacement_cancels_pending_reads(self) -> None:
        """Filtering and tree closure never leave work pointing at the old model."""
        self.load_tile(self.handles[0])
        self.gallery.pending[self.handles[1]] = None
        self.view.list.set_model(None)
        self.assertIsNone(self.gallery.grid.get_model())
        self.assertFalse(self.gallery.cache)
        self.assertFalse(self.gallery.pending)
        self.view.list.set_model(self.model)
        self.assertIs(self.gallery.grid.get_model(), self.model)
        self.gallery.pending[self.handles[0]] = None
        self.state.emit("no-database", ())
        self.assertFalse(self.gallery.pending)
        self.assertFalse(self.gallery.database_connections)

    def test_unallocated_grid_does_not_queue_reads(self) -> None:
        """GTK may ask for cell sizes before a visible range exists."""
        self.gallery.cancel_loading()
        self.gallery.cache.clear()
        with patch.object(self.gallery.grid, "get_visible_range", return_value=None):
            self.gallery.tile(self.model, self.model.get_iter_first())
        self.assertFalse(self.gallery.pending)

    def test_classic_mode_retains_original_list(self) -> None:
        """Appearance changes hide only the new presentation controls."""
        config.set("interface.modern-workspace", False)
        self.assertEqual(self.gallery.stack.get_visible_child_name(), "list")
        self.assertFalse(self.gallery.toolbar_host.get_visible())
        config.set("interface.modern-workspace", True)
        self.assertEqual(self.gallery.stack.get_visible_child_name(), "grid")
        self.assertIs(self.gallery.grid.get_model(), self.view.list.get_model())


if __name__ == "__main__":
    unittest.main()
