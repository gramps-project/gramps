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

"""
Unit tests for the GWizard compare styling functions.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import os
import sys
import unittest
from typing import cast
from unittest.mock import Mock, patch


def _has_gtk_display() -> bool:
    """
    Return True only if a real Gtk display is available.

    Building a widget without one crashes, so those tests must be skipped.
    An X11 backend needs DISPLAY set and cannot run with the CI value of
    GDK_BACKEND; the Windows and macOS backends need neither.
    """
    if sys.platform not in ("win32", "darwin"):
        if not os.environ.get("DISPLAY") or os.environ.get("GDK_BACKEND") == "-":
            return False
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check([])[0])
    except Exception:
        return False


_HAS_GTK_DISPLAY = _has_gtk_display()

try:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except (ImportError, ValueError):
    import html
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

        FILL = 0
        START = 0
        END = 0
        CENTER = 0

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """Accept any arguments."""
            self._name = ""

        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            """Return the stand-in itself."""
            return self

        def __getattr__(self, name: str) -> Any:
            """Return a stand-in, or a getter of None for ``get_default``."""
            if name == "get_default":
                return lambda: None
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


# ------------------------------------------------------------
#
# TestTreeHeaderNameFormatting
#
# ------------------------------------------------------------
class TestTreeHeaderNameFormatting(unittest.TestCase):
    """Tests for shortening compare and merge dialog header names."""

    def test_filename_is_shortened_without_losing_extension(self) -> None:
        """Filename is shortened without losing extension."""
        from gramps.gui.gwizard.gwizard_filemerge_launcher import truncate_display_name

        filename = "ancestor_export_with_a_long_name.gramps"
        result = truncate_display_name(filename, max_length=20, preserve_extension=True)

        self.assertEqual(len(result), 20)
        self.assertTrue(result.endswith(".gramps"))

    def test_extension_is_kept_when_it_exceeds_the_limit(self) -> None:
        """Extension is kept when it exceeds the limit."""
        from gramps.gui.gwizard.gwizard_filemerge_launcher import truncate_display_name

        result = truncate_display_name(
            "tree.verylongextension", max_length=10, preserve_extension=True
        )

        self.assertTrue(result.endswith(".verylongextension"))

    def test_tree_name_is_shortened(self) -> None:
        """Tree name is shortened."""
        from gramps.gui.gwizard.gwizard_filemerge_launcher import truncate_display_name

        result = truncate_display_name("A very long family tree name", max_length=12)

        self.assertEqual(result, "A very lo...")


# ------------------------------------------------------------
#
# TestGWizardStyling
#
# ------------------------------------------------------------
class TestGWizardStyling(unittest.TestCase):
    """Test cases for Pango markup rendering in gwizard compare/merge dialogs."""

    def test_equal_merge_value_escapes_markup(self) -> None:
        """Escape labels and values when an unchanged row is rendered as markup."""
        from gramps.gui.gwizard.gwizardmergedialog import GWizardMergeDialog

        result = GWizardMergeDialog._format_diff_line(
            "Place <name>",
            "A & B <Town>",
            "A & B <Town>",
            show_label=True,
            is_left=True,
        )

        self.assertEqual(result, "Place &lt;name&gt;: A &amp; B &lt;Town&gt;")

    def test_compare_bold_only_content_not_punct(self) -> None:
        """Test that in compare window, only word content is bold, not punct."""
        from gramps.gui.gwizard.gwizardcompare import (
            GWizardCompareWindow,
        )

        # "b. 1234," vs "b. 5678," - only numbers differ, comma should NOT be bold
        result = GWizardCompareWindow._italicize_with_bold_diffs(
            "b. 1234,", "b. 1234,", "b. 5678,"
        )
        # "b." should be italic but not bold
        self.assertIn("<i>b.</i>", result)
        # "1234" should be bold
        self.assertIn("<b>1234</b>", result)
        # Verify comma is NOT inside bold tags
        import re

        bold_content = re.findall(r"<b>(.*?)</b>", result)
        self.assertNotIn(",", bold_content)

    def test_compare_matching_words_not_bold(self) -> None:
        """Test that matching words are not bold."""
        from gramps.gui.gwizard.gwizardcompare import (
            GWizardCompareWindow,
        )

        # "John Smith" vs "John Doe" - only "Smith" differs
        result = GWizardCompareWindow._italicize_with_bold_diffs(
            "John Smith", "John Smith", "John Doe"
        )
        # "John" should be italic but NOT bold
        self.assertIn("<i>John</i>", result)
        self.assertNotIn("<b>John</b>", result)
        # "Smith" should be bold
        self.assertIn("<b>Smith</b>", result)

    def test_compare_punctuation_not_bold(self) -> None:
        """Test various punctuation types are handled correctly."""
        from gramps.gui.gwizard.gwizardcompare import (
            GWizardCompareWindow,
        )

        # Test with comma
        result = GWizardCompareWindow._italicize_with_bold_diffs(
            "hello,", "hello,", "world,"
        )
        import re

        bold_content = re.findall(r"<b>(.*?)</b>", result)
        self.assertIn("hello", bold_content)
        self.assertNotIn(",", bold_content)  # comma should NOT be in bold

        # Test with period
        result = GWizardCompareWindow._italicize_with_bold_diffs(
            "test.", "test.", "demo."
        )
        bold_content = re.findall(r"<b>(.*?)</b>", result)
        self.assertIn("test", bold_content)
        self.assertNotIn(".", bold_content)  # period should NOT be in bold

    def test_merge_bold_only_content_not_punct(self) -> None:
        """Test that in merge dialog, only word content is bold, not punct."""
        from gramps.gui.gwizard.gwizardmergedialog import (
            GWizardMergeDialog,
        )

        # Test without label - this tests the core logic
        result = GWizardMergeDialog._format_diff_line(
            "ignored", "Boston,", "New York,", show_label=False, is_left=True
        )
        # "Boston" should be bold
        self.assertIn("<b>Boston</b>", result)
        # Comma should NOT be bold
        import re

        bold_content = re.findall(r"<b>(.*?)</b>", result)
        self.assertNotIn(",", bold_content)

    def test_merge_location_comma_not_bold(self) -> None:
        """Test that comma in location is not bold."""
        from gramps.gui.gwizard.gwizardmergedialog import (
            GWizardMergeDialog,
        )

        # "Boston, MA" vs "New York, NY" - compare word by word
        result = GWizardMergeDialog._format_diff_line(
            "ignored", "Boston, MA", "New York, NY", show_label=False, is_left=True
        )
        # "Boston" should be bold
        self.assertIn("<b>Boston</b>", result)
        # "MA" should be bold
        self.assertIn("<b>MA</b>", result)
        # Commas should NOT be bold
        import re

        bold_content = re.findall(r"<b>(.*?)</b>", result)
        self.assertNotIn(",", bold_content)


# ------------------------------------------------------------
#
# TestGWizardCompareDiffStatus
#
# ------------------------------------------------------------
class TestGWizardCompareDiffStatus(unittest.TestCase):
    """Test matched-pair and Add as New button behavior."""

    def test_dict_diff_entry_does_not_break_matched_pair_buttons(self) -> None:
        """Dict diff entry does not break matched pair buttons."""
        from types import SimpleNamespace

        from gramps.gui.gwizard.gwizardcompare import GWizardCompareWindow

        window = SimpleNamespace(
            current_category="person",
            diff_list=[{"source_handle": "source", "target_handle": "target"}],
            diff_index=0,
            _get_selected_pair=lambda: ("source", "target"),
            btn_prev=Mock(),
            btn_next=Mock(),
            btn_merge_dialog=Mock(),
            btn_add_new=Mock(),
            diff_label=Mock(),
        )

        GWizardCompareWindow._update_diff_status(cast(GWizardCompareWindow, window))

        window.btn_merge_dialog.set_sensitive.assert_called_once_with(True)
        window.btn_add_new.set_label.assert_called_once_with("Not a Match")
        window.btn_add_new.set_sensitive.assert_called_once_with(True)

    def test_unmatched_pair_shows_add_as_new(self) -> None:
        """Unmatched pair shows add as new."""
        from types import SimpleNamespace

        from gramps.gui.gwizard.gwizardcompare import GWizardCompareWindow

        window = SimpleNamespace(
            current_category="person",
            diff_list=[{"source_handle": "source", "target_handle": None}],
            diff_index=0,
            _get_selected_pair=lambda: ("source", None),
            btn_prev=Mock(),
            btn_next=Mock(),
            btn_merge_dialog=Mock(),
            btn_add_new=Mock(),
            diff_label=Mock(),
        )

        GWizardCompareWindow._update_diff_status(cast(GWizardCompareWindow, window))

        window.btn_merge_dialog.set_sensitive.assert_called_once_with(False)
        window.btn_add_new.set_label.assert_called_once_with("Add as New...")
        window.btn_add_new.set_sensitive.assert_called_once_with(True)

    def test_reject_pair_updates_maps_and_keeps_diff_dict(self) -> None:
        """Reject pair updates maps and keeps diff dict."""
        from types import SimpleNamespace

        from gramps.gen.types import PersonHandle
        from gramps.gui.gwizard.gwizardcompare import GWizardCompareWindow

        window = SimpleNamespace(
            _rejected={},
            _pair_map={"source": "target"},
            _pair_map_rev={"target": "source"},
            diff_list=[{"source_handle": "source", "target_handle": "target"}],
            diff_index=0,
            source_db=SimpleNamespace(get_person_from_handle=Mock(return_value=None)),
            left_panel={"store": Mock()},
            right_panel={"store": Mock(), "tree": Mock()},
            _syncing=False,
            _mark_row=Mock(),
            _update_diff_status=Mock(),
        )

        GWizardCompareWindow._reject_pair(
            cast(GWizardCompareWindow, window),
            PersonHandle("source"),
            PersonHandle("target"),
        )

        self.assertEqual(window._rejected, {"source": {"target"}})
        self.assertIsNone(window._pair_map["source"])
        self.assertNotIn("target", window._pair_map_rev)
        self.assertIsNone(window.diff_list[0]["target_handle"])
        window._update_diff_status.assert_called_once_with()

        window._match_key = lambda _person: ("surname", "i")
        window._target_index = {("surname", "i"): ["target"]}
        window._best_match_with_score = lambda matcher, source: (None, 0.0)
        self.assertIsNone(
            GWizardCompareWindow._best_match(
                cast(GWizardCompareWindow, window),
                Mock(),
                SimpleNamespace(handle="source"),
            )
        )


# ------------------------------------------------------------
#
# TestGWizardDiffHighlight
#
# ------------------------------------------------------------
class TestGWizardDiffHighlight(unittest.TestCase):
    """Test cases for the diff-line row highlight used by the merge dialog."""

    def test_diff_line_rule_defines_background(self) -> None:
        """The dialog stylesheet must style .diff-line with a background."""
        from gramps.gui.gwizard.gwizardmergedialog import (
            DIFF_CSS_DATA,
            DIFF_STYLE_CLASS,
        )

        css_text = DIFF_CSS_DATA.decode("utf-8")
        self.assertIn(".%s" % DIFF_STYLE_CLASS, css_text)
        rule_start = css_text.index(".%s" % DIFF_STYLE_CLASS)
        rule = css_text[rule_start:]
        self.assertIn("background-color", rule[: rule.find("}")])

    @unittest.skipUnless(
        _HAS_GTK_DISPLAY, "CSS provider parsing requires a real Gtk display"
    )
    def test_diff_css_parses(self) -> None:
        """The dialog stylesheet data must parse without GLib error."""
        from gi.repository import Gtk

        from gramps.gui.gwizard.gwizardmergedialog import DIFF_CSS_DATA

        provider = Gtk.CssProvider()
        provider.load_from_data(DIFF_CSS_DATA)

    def test_ensure_diff_styles_installed_without_screen(self) -> None:
        """Installing the stylesheet must be safe in a headless run."""
        from gramps.gui.gwizard import gwizardmergedialog

        saved = gwizardmergedialog._DIFF_CSS_INSTALLED
        try:
            gwizardmergedialog._DIFF_CSS_INSTALLED = False
            with (
                patch.object(gwizardmergedialog, "has_display", return_value=False),
                patch.object(gwizardmergedialog.Gtk, "CssProvider") as provider,
            ):
                result = gwizardmergedialog.ensure_diff_styles_installed()
        finally:
            gwizardmergedialog._DIFF_CSS_INSTALLED = saved

        self.assertFalse(result)
        provider.assert_not_called()

    @unittest.skipUnless(
        _HAS_GTK_DISPLAY,
        "needs a real Gtk display; building a widget without one crashes",
    )
    def test_diff_highlight_class_applied_to_differing_cells(self) -> None:
        """Only the cells of a differing row may carry the diff-line class."""
        from gramps.gui.gwizard.gwizardmergedialog import (
            DIFF_STYLE_CLASS,
            create_diff_cell,
            field_values_differ,
        )

        differs = field_values_differ("Hansdotter", "Hansdotter Smith")
        marked = create_diff_cell("<i>Surname: </i>Hansdotter", differs, 0.0)
        self.assertTrue(marked.get_style_context().has_class(DIFF_STYLE_CLASS))
        self.assertEqual(marked.get_text(), "Surname: Hansdotter")
        self.assertEqual(marked.get_xalign(), 0.0)

        matches = field_values_differ("Anna", "Anna")
        plain = create_diff_cell("<i>Given Name: </i>Anna", matches, 0.0)
        self.assertFalse(plain.get_style_context().has_class(DIFF_STYLE_CLASS))
        self.assertEqual(plain.get_xalign(), 0.0)


if __name__ == "__main__":
    unittest.main()
