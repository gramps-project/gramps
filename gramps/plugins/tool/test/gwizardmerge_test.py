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

"""Unittests for the GWizard merge tool launcher."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest

try:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except (ImportError, ValueError):
    import html
    import sys
    import types
    from typing import Any
    from unittest.mock import MagicMock

    # ------------------------------------------------------------
    #
    # _DummyBase
    #
    # ------------------------------------------------------------
    class _DummyBase:
        """Stand-in base class for GTK classes."""

    # ------------------------------------------------------------
    #
    # _DummyClass
    #
    # ------------------------------------------------------------
    class _DummyClass:
        """Stand-in for any GTK class, constant or instance."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """Accept any arguments."""
            self._name = ""

        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            """Return the stand-in itself."""
            return self

        def __getattr__(self, name: str) -> Any:
            """Return the stand-in itself for any attribute."""
            return self

        def __int__(self) -> int:
            """Return 0."""
            return 0

        def __mro_entries__(self, bases: tuple[Any, ...]) -> tuple[type, ...]:
            """Let the stand-in be used as a base class."""
            return (type(f"_DummyBase_{id(self)}", (), {}),)

        def set_name(self, name: str) -> None:
            """Remember a widget name."""
            self._name = name

        def get_name(self) -> str:
            """Return the widget name."""
            return self._name

        def add_pattern(self, pattern: str) -> None:
            """Ignore a file-filter pattern."""

    # ------------------------------------------------------------
    #
    # _GtkModule
    #
    # ------------------------------------------------------------
    class _GtkModule(types.ModuleType):
        """Stand-in for the Gtk module."""

        def __getattr__(self, name: str) -> Any:
            """Return a stand-in for any Gtk name."""
            return _DummyClass()

    _gtk = _GtkModule("gi.repository.Gtk")
    _glib = MagicMock()
    _glib.MAJOR_VERSION = 2
    _glib.MINOR_VERSION = 80
    _glib.MICRO_VERSION = 0
    _glib.markup_escape_text = html.escape

    _repo = types.ModuleType("gi.repository")
    _repo_attrs = vars(_repo)
    _repo_attrs.update(
        {
            "Gtk": _gtk,
            "GLib": _glib,
            "Gio": MagicMock(),
            "Gdk": _DummyClass(),
            "Pango": MagicMock(),
            "PangoCairo": MagicMock(),
            "GObject": _DummyClass(),
            "GdkPixbuf": MagicMock(),
        }
    )

    _gi = types.ModuleType("gi")
    vars(_gi).update({"repository": _repo, "require_version": lambda *args: None})

    sys.modules["gi"] = _gi
    sys.modules["gi.repository"] = _repo
    sys.modules["gi.repository.Gtk"] = _gtk
    sys.modules["gi.repository.GLib"] = _glib
    sys.modules["gi.repository.Gio"] = _repo_attrs["Gio"]
    sys.modules["gi.repository.Gdk"] = _repo_attrs["Gdk"]
    sys.modules["gi.repository.Pango"] = _repo_attrs["Pango"]
    sys.modules["gi.repository.PangoCairo"] = _repo_attrs["PangoCairo"]
    sys.modules["gi.repository.GObject"] = _repo_attrs["GObject"]
    sys.modules["gi.repository.GdkPixbuf"] = _repo_attrs["GdkPixbuf"]

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gui.gwizard.gwizard_filemerge_launcher import _case_insensitive_pattern


# ------------------------------------------------------------------
#
# GWizardFileMergeHelperTest
#
# ------------------------------------------------------------------
class GWizardFileMergeHelperTest(unittest.TestCase):
    """Test the GTK-free helpers used by the GWizard merge flow."""

    def test_case_insensitive_pattern(self) -> None:
        """Extension patterns match upper and lower case."""
        self.assertEqual(_case_insensitive_pattern("ged"), "*.[gG][eE][dD]")
        self.assertEqual(
            _case_insensitive_pattern("gramps"), "*.[gG][rR][aA][mM][pP][sS]"
        )

    def test_build_source_file_filters_fallback(self) -> None:
        """Filters always include genealogy types and an All files entry."""
        from gramps.gui.gwizard.gwizard_filemerge_launcher import (
            build_source_file_filters,
        )

        filters = build_source_file_filters()
        names = [f.get_name() for f in filters]
        self.assertTrue(any("All files" in name for name in names))
        self.assertTrue(len(filters) >= 2)


if __name__ == "__main__":
    unittest.main()
