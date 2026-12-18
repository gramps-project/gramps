#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#

"""Tests for shared GWizard UI widgets and utilities."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import tempfile
import unittest
from unittest.mock import patch

# -------------------------------------------------------------------------
#
# Gramps test modules: GTK test doubles, installed before any GWizard
# module is imported, so the dialog classes subclass the fakes.
#
# -------------------------------------------------------------------------
from gramps.plugins.tool.test import gwizard_gtk_fakes as fakes

Gtk = fakes.install()

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.lib import Media, Tag
from gramps.plugins.tool.gwizard_mediafix_common import (
    SelectableLabel,
    TableLabel,
    HeaderLabel,
    create_table_grid,
    reports_apply_errors,
    clean_path,
    is_absolute_path,
    path_key,
    to_db_path,
    unique_destination,
    consolidation_destination,
    same_content,
    relocate_file,
    build_basename_index,
    TAG_MEDIA_FIXED,
    TAG_MEDIA_FIXED_COLOR,
    create_gwizard_tag,
    ensure_gwizard_tags,
    has_media_fixed_tag,
    add_media_fixed_tag,
)


def setUpModule() -> None:
    """Install the GTK fakes for this module's tests."""
    fakes.install()


def tearDownModule() -> None:
    """Restore the real GTK classes for other test modules."""
    fakes.uninstall()


# ------------------------------------------------------------
#
# GWizardCommonTest
#
# ------------------------------------------------------------
class GWizardCommonTest(unittest.TestCase):
    """Test suite for GWizard common UI widgets and path utilities."""

    def test_selectable_label_defaults(self) -> None:
        """SelectableLabel initializes with selectable=True, left alignment, and wrapping."""
        lbl = SelectableLabel("Test copyable text")
        self.assertTrue(lbl.selectable)
        self.assertFalse(lbl.can_focus)
        self.assertTrue(lbl.line_wrap)
        self.assertEqual(lbl.text, "Test copyable text")

    def test_table_label(self) -> None:
        """TableLabel inherits from SelectableLabel and sets constraints."""
        tbl_lbl = TableLabel(
            "Cell text", width_chars=30, width_request=240, markup=False
        )
        self.assertIsInstance(tbl_lbl, SelectableLabel)
        self.assertTrue(tbl_lbl.selectable)
        self.assertEqual(tbl_lbl.text, "Cell text")
        self.assertEqual(tbl_lbl.max_width_chars, 30)
        self.assertEqual(tbl_lbl.size_request, (240, -1))

    def test_header_label(self) -> None:
        """HeaderLabel inherits from SelectableLabel and displays bold markup."""
        hdr = HeaderLabel("Column Title")
        self.assertIsInstance(hdr, SelectableLabel)
        self.assertTrue(hdr.selectable)
        self.assertEqual(hdr.markup, "<b>Column Title</b>")

    def test_create_table_grid(self) -> None:
        """create_table_grid sets spacing and expansion defaults."""
        grid = create_table_grid(col_spacing=8, row_spacing=4)
        self.assertEqual(grid.col_spacing, 8)
        self.assertEqual(grid.row_spacing, 4)
        self.assertTrue(grid.hexpand)
        self.assertTrue(grid.vexpand)

    def test_clean_path(self) -> None:
        """clean_path strips whitespace and matching quotes, retaining legitimate apostrophes."""
        self.assertEqual(clean_path(None), "")
        self.assertEqual(clean_path(""), "")
        self.assertEqual(clean_path("   "), "")
        self.assertEqual(clean_path('  "C:/path/file.jpg"  '), "C:/path/file.jpg")
        self.assertEqual(clean_path("  'C:/path/file.jpg'  "), "C:/path/file.jpg")
        self.assertEqual(clean_path('""nested""'), "nested")
        # Unmatched double quotes stripped
        self.assertEqual(clean_path('"file.jpg'), "file.jpg")
        self.assertEqual(clean_path('file.jpg"'), "file.jpg")
        # Legitimate trailing apostrophe retained
        self.assertEqual(clean_path("Grandma's"), "Grandma's")

    def test_is_absolute_path(self) -> None:
        """is_absolute_path identifies drive letters, posix roots, and rooted driveless paths."""
        self.assertFalse(is_absolute_path(None))
        self.assertFalse(is_absolute_path(""))
        self.assertFalse(is_absolute_path("relative/photo.jpg"))
        self.assertTrue(is_absolute_path(r"C:\photos\photo.jpg"))
        self.assertTrue(is_absolute_path("/home/user/photo.jpg"))
        self.assertTrue(is_absolute_path(r"\Users\name\photo.jpg"))

    def test_path_key(self) -> None:
        """path_key returns normalized, case-folded path for consistent mapping."""
        key1 = path_key(r"C:\Photos\Family\Pic.JPG")
        key2 = path_key(' "c:/photos/family/pic.jpg" ')
        self.assertEqual(key1, key2)

    def test_to_db_path(self) -> None:
        """to_db_path relativizes paths inside base_dir with forward slashes and preserves outside."""
        base = os.path.abspath(r"C:\Tree\Media")
        inside = os.path.join(base, "Sub", "Photo.jpg")
        outside = os.path.abspath(r"C:\Other\Photo.jpg")

        self.assertEqual(to_db_path(inside, base), "Sub/Photo.jpg")
        self.assertEqual(to_db_path(outside, base), outside)
        self.assertEqual(to_db_path("", base), "")
        self.assertEqual(to_db_path(inside, ""), inside)

    def test_consolidation_destination_reuses_identical_file(self) -> None:
        """An identical file at the destination is reused; a different one is not."""
        with tempfile.TemporaryDirectory() as tmp:

            def write(name: str, text: str) -> str:
                """Write a text file in the temporary folder and return its path."""
                path = os.path.join(tmp, name)
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)
                return path

            src = write("src.jpg", "photo")
            same = write("same.jpg", "photo")
            other = write("other.jpg", "another photo")
            self.assertTrue(same_content(src, same))
            self.assertFalse(same_content(src, other))
            self.assertFalse(same_content(src, os.path.join(tmp, "none.jpg")))

            claimed: set[str] = set()
            self.assertEqual(
                consolidation_destination(same, claimed, src), (same, "reuse")
            )
            # Once claimed in this batch it is not handed out again.
            dest, how = consolidation_destination(same, claimed, src)
            self.assertEqual(how, "renamed")
            self.assertNotEqual(dest, same)

            dest, how = consolidation_destination(other, set(), src)
            self.assertEqual(how, "renamed")
            self.assertTrue(dest.endswith("other_2.jpg"))

            free = os.path.join(tmp, "free.jpg")
            self.assertEqual(consolidation_destination(free, set(), src), (free, ""))

    def test_unique_destination(self) -> None:
        """unique_destination appends numerical suffixes to avoid collisions on disk and in batch."""
        with tempfile.TemporaryDirectory() as temp_dir:
            f1 = os.path.join(temp_dir, "pic.jpg")
            with open(f1, "w") as f:
                f.write("content")

            claimed: set[str] = set()
            # Same file as src is allowed unchanged
            cand1 = unique_destination(f1, claimed, src=f1)
            self.assertEqual(cand1, f1)

            # Different src colliding with existing file gets _2
            claimed.clear()
            cand2 = unique_destination(f1, claimed, src=None)
            self.assertEqual(cand2, os.path.join(temp_dir, "pic_2.jpg"))
            self.assertIn(path_key(cand2), claimed)

            # Next request gets _3
            cand3 = unique_destination(f1, claimed, src=None)
            self.assertEqual(cand3, os.path.join(temp_dir, "pic_3.jpg"))

    def test_relocate_file_move_and_copy(self) -> None:
        """relocate_file safely moves or copies files and creates destination directories."""
        with tempfile.TemporaryDirectory() as temp_dir:
            src = os.path.join(temp_dir, "source.jpg")
            with open(src, "w") as f:
                f.write("test content")

            # Copy to new subfolder
            copy_dest = os.path.join(temp_dir, "sub", "copied.jpg")
            ok, err = relocate_file(src, copy_dest, copy=True)
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertTrue(os.path.exists(src))
            self.assertTrue(os.path.exists(copy_dest))

            # Move to another subfolder
            move_dest = os.path.join(temp_dir, "other", "moved.jpg")
            ok, err = relocate_file(src, move_dest, copy=False)
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertFalse(os.path.exists(src))
            self.assertTrue(os.path.exists(move_dest))

    def test_relocate_file_overwrite_protection(self) -> None:
        """relocate_file rejects overwriting an existing destination with different content."""
        with tempfile.TemporaryDirectory() as temp_dir:
            f1 = os.path.join(temp_dir, "file1.jpg")
            f2 = os.path.join(temp_dir, "file2.jpg")
            with open(f1, "w") as f:
                f.write("content 1")
            with open(f2, "w") as f:
                f.write("content 2")

            ok, err = relocate_file(f1, f2, copy=False)
            self.assertFalse(ok)
            self.assertIn("already exists", err)

    def test_build_basename_index(self) -> None:
        """build_basename_index indexes filenames recursively, ignoring hidden files."""
        with tempfile.TemporaryDirectory() as temp_dir:
            sub = os.path.join(temp_dir, "nested")
            os.makedirs(sub)
            with open(os.path.join(temp_dir, "Photo.JPG"), "w") as f:
                f.write("1")
            with open(os.path.join(sub, "Doc.PDF"), "w") as f:
                f.write("2")
            with open(os.path.join(temp_dir, ".hidden"), "w") as f:
                f.write("3")

            idx = build_basename_index(temp_dir)
            self.assertIn("photo.jpg", idx)
            self.assertIn("doc.pdf", idx)
            self.assertNotIn(".hidden", idx)
            self.assertEqual(len(idx["photo.jpg"]), 1)

    def test_gwizard_tags_constants(self) -> None:
        """Standard tag names and colors match specifications."""
        self.assertEqual(TAG_MEDIA_FIXED, "GWizard: MediaFixed")
        self.assertEqual(TAG_MEDIA_FIXED_COLOR, "#2E8B57")

    def test_create_gwizard_tag(self) -> None:
        """create_gwizard_tag creates a Tag object with name and color."""
        tag = create_gwizard_tag("TestTag", "#123456")
        self.assertIsInstance(tag, Tag)
        self.assertEqual(tag.get_name(), "TestTag")
        self.assertEqual(tag.get_color(), "#123456")

    def test_ensure_tag_and_ensure_gwizard_tags(self) -> None:
        """ensure_tag and ensure_gwizard_tags create tags in DB and are idempotent."""
        db = make_database("sqlite")
        db.load(":memory:")
        try:
            t_fixed = ensure_gwizard_tags(db)
            assert t_fixed is not None
            self.assertEqual(t_fixed.get_name(), TAG_MEDIA_FIXED)
            self.assertEqual(t_fixed.get_color(), TAG_MEDIA_FIXED_COLOR)

            # Calling again returns existing tag without duplicating
            t_fixed2 = ensure_gwizard_tags(db)
            assert t_fixed2 is not None
            self.assertEqual(t_fixed.get_handle(), t_fixed2.get_handle())
        finally:
            db.close()

    def test_add_media_fixed_tag_and_has_media_fixed_tag(self) -> None:
        """add_media_fixed_tag adds GWizard: MediaFixed tag and is idempotent."""
        db = make_database("sqlite")
        db.load(":memory:")
        try:
            with DbTxn("Create media", db) as trans:
                media = Media()
                media.set_path("test.jpg")
                db.add_media(media, trans)

            self.assertFalse(has_media_fixed_tag(db, media))

            # Add fixed tag
            added = add_media_fixed_tag(db, media, commit=True)
            self.assertTrue(added)
            self.assertTrue(has_media_fixed_tag(db, media))

            # Verify tag in db
            tag = db.get_tag_from_name(TAG_MEDIA_FIXED)
            self.assertIsNotNone(tag)
            self.assertEqual(tag.get_color(), TAG_MEDIA_FIXED_COLOR)
            self.assertIn(tag.get_handle(), media.get_tag_list())

            # Second call is a no-op
            self.assertFalse(add_media_fixed_tag(db, media, commit=True))
        finally:
            db.close()


# ------------------------------------------------------------
#
# ReportsApplyErrorsTest
#
# ------------------------------------------------------------
class ReportsApplyErrorsTest(unittest.TestCase):
    """A failed Apply is shown to the user instead of being lost."""

    def test_error_is_shown_and_not_raised(self) -> None:
        """The decorator logs the error and shows an error dialog."""

        # ------------------------------------------------------------
        #
        # _Dialog
        #
        # ------------------------------------------------------------
        class _Dialog:
            """A dialog whose apply handlers use reports_apply_errors."""

            @reports_apply_errors
            def cb_apply(self, _button: object) -> str:
                """Fail as a full disk would."""
                raise RuntimeError("disk full")

            @reports_apply_errors
            def cb_ok(self, _button: object) -> str:
                """Succeed."""
                return "done"

        dialog = _Dialog()
        with patch("gramps.gui.dialog.ErrorDialog") as error_dialog:
            with self.assertLogs(
                "gramps.plugins.tool.gwizard_mediafix_common", "ERROR"
            ):
                self.assertIsNone(dialog.cb_apply(None))
            self.assertEqual(dialog.cb_ok(None), "done")
        error_dialog.assert_called_once()
        self.assertIn("nothing was changed", error_dialog.call_args.args[1])
        self.assertIn("disk full", error_dialog.call_args.args[1])


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.


# ------------------------------------------------------------
#
# SharedLabelsTest
#
# ------------------------------------------------------------
class SharedLabelsTest(unittest.TestCase):
    """Media Fix dialog text uses the shared labels, so it can be copied."""

    def test_no_plain_gtk_labels(self) -> None:
        """SelectableLabel, TableLabel and HeaderLabel make text selectable."""
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in (
            "gwizardmediafix.py",
            "gw_fixmediareferencesdialog.py",
            "gw_mediapreview.py",
        ):
            with self.subTest(module=name):
                with open(os.path.join(here, name), encoding="utf-8") as handle:
                    self.assertNotIn("Gtk.Label(", handle.read())


fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
