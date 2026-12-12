# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013 Vassilii Khachaturov <vassilii@tarunz.org>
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

"""Unittest for constfunc.py"""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from .. import constfunc, git_revision

from os import environ as env


class Test_has_display(unittest.TestCase):
    def test_installed_version_is_independent_of_working_directory(self) -> None:
        """Installed modules never take a version from an unrelated checkout."""
        with (
            TemporaryDirectory() as folder,
            patch("gramps.gen.git_revision.subprocess.run") as run,
        ):
            root = Path(folder)
            module = root / "app" / "gramps" / "gen" / "git_revision.py"
            with patch.object(git_revision, "__file__", str(module)):
                self.assertEqual(git_revision.get_git_revision(), "")
                with patch.dict(env, GRAMPS_PORTABLE_ROOT=str(root)):
                    info = root / "build-info.json"
                    info.write_text(
                        '{"product":"Gramps","git_commit":"0123456789ab"}',
                        encoding="utf-8",
                    )
                    self.assertEqual(git_revision.get_git_revision(), "-012345678")
                    for metadata in (
                        "broken",
                        "[]",
                        '{"product":"Gramps","git_commit":"not a revision"}',
                    ):
                        info.write_text(metadata, encoding="utf-8")
                        self.assertEqual(git_revision.get_git_revision(), "")
            run.assert_not_called()

    def test_missing_gtk_preserves_command_line(self) -> None:
        """A failed toolkit probe cannot discard import or export arguments."""
        arguments = ["gramps", "--version"]
        with patch.object(sys, "argv", arguments), patch.dict(sys.modules, gi=None):
            self.assertFalse(constfunc.has_display())
            self.assertIs(sys.argv, arguments)
            self.assertEqual(arguments, ["gramps", "--version"])

    def test_native_display_not_environment_hint(self) -> None:
        """A native or Wayland display can work without an X11 DISPLAY variable."""
        gi = Mock()
        for result, display, hint, expected in (
            ((True, []), object(), "", True),
            (True, object(), "", True),
            ((False, []), object(), ":1", False),
            ((True, []), None, ":1", False),
        ):
            gi.repository.Gtk.init_check.return_value = result
            gi.repository.Gdk.Display.get_default.return_value = display
            with (
                self.subTest(result=result, hint=hint),
                patch.dict(sys.modules, {"gi": gi, "gi.repository": gi.repository}),
                patch.dict(env, DISPLAY=hint),
            ):
                self.assertIs(constfunc.has_display(), expected)

    def test_actual_toolkit_display(self) -> None:
        """Compare the host probe against the real GTK display, including headless CI."""
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk, Gtk
        except (ImportError, ValueError):
            self.assertFalse(constfunc.has_display())
        else:
            result = Gtk.init_check([])
            ready = result[0] if isinstance(result, tuple) else result
            self.assertIs(
                constfunc.has_display(), bool(ready and Gdk.Display.get_default())
            )


if __name__ == "__main__":
    unittest.main()
