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


"""Unit tests for the GWizard Multi-Archive Citation Scan tool."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.plugins.tool import gwizard_filemerge_citescan as citescan

_TOOL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DIALOG = "gramps.gui.dialog"
_SCAN_WINDOW = "gramps.gui.gwizard.gwizard_filemerge_citationscandialog"


# ------------------------------------------------------------
#
# GWizardCitationScanTest
#
# ------------------------------------------------------------
class GWizardCitationScanTest(unittest.TestCase):
    """What running the tool does, with stand-ins for the windows it opens."""

    def setUp(self) -> None:
        """Replace the windows, and keep the tool's changes to sys.path."""
        self.error_dialog = MagicMock()
        self.scan_window = MagicMock()
        dialog = types.ModuleType(_DIALOG)
        vars(dialog)["ErrorDialog"] = self.error_dialog
        window = types.ModuleType(_SCAN_WINDOW)
        vars(window)["run_gwizard_citation_scan"] = self.scan_window
        ask = patch.object(citescan, "ask_for_base_media_path")
        self.ask_media_path = ask.start()
        self.addCleanup(ask.stop)
        for patcher in (
            patch.dict(sys.modules, {_DIALOG: dialog, _SCAN_WINDOW: window}),
            patch.object(sys, "path", list(sys.path)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.dbstate = MagicMock()
        self.uistate = MagicMock(window="WINDOW")

    def _run(self, uistate: MagicMock | None) -> None:
        """Run the tool as the Tools menu does."""
        citescan.GWizardCitationScan(
            self.dbstate,
            MagicMock(uistate=uistate),
            citescan.GWizardCitationScanOptions,
            "gwizardcitescan",
        )

    def test_opens_the_scan_window(self) -> None:
        """With a tree open, the media path is checked and the window opens."""
        self._run(self.uistate)
        self.ask_media_path.assert_called_once()
        self.scan_window.assert_called_once_with(
            self.uistate, self.dbstate, parent="WINDOW"
        )
        self.error_dialog.assert_not_called()

    def test_no_tree_open(self) -> None:
        """Without a tree, the user is told to open one."""
        self.dbstate.is_open.return_value = False
        self._run(self.uistate)
        self.error_dialog.assert_called_once()
        self.assertEqual(self.error_dialog.call_args.kwargs["parent"], "WINDOW")
        self.ask_media_path.assert_not_called()
        self.scan_window.assert_not_called()

    def test_without_the_gui(self) -> None:
        """From the command line, the tool only logs that it needs the GUI."""
        with self.assertLogs(citescan.LOG, "ERROR"):
            self._run(None)
        self.error_dialog.assert_not_called()
        self.scan_window.assert_not_called()

    def test_tool_folder_is_importable(self) -> None:
        """The tool's folder is on sys.path again, listed only once."""
        sys.path[:] = [path for path in sys.path if path != _TOOL_DIR]
        self._run(self.uistate)
        self._run(self.uistate)
        self.assertEqual(sys.path.count(_TOOL_DIR), 1)


# ------------------------------------------------------------
#
# GWizardCitationScanRegistrationTest
#
# ------------------------------------------------------------
class GWizardCitationScanRegistrationTest(unittest.TestCase):
    """The tool's entry in tools.gpr.py."""

    def test_tools_gpr_registration(self) -> None:
        """
        tools.gpr.py registers the Citation Scan correctly, where it does.

        The tool code lives in gwizard_filemerge, but only the record-source
        branches (WikiTree, NARA, FamilySearch) register its menu entry, so
        in gwizard_filemerge itself there is nothing to check.
        """
        path = os.path.join(_TOOL_DIR, "tools.gpr.py")
        if not os.path.isfile(path):
            self.skipTest("no tools.gpr.py next to the tool (addon layout)")
        with open(path, encoding="utf-8") as handle:
            content = handle.read()
        if 'id="gwizardcitescan"' not in content:
            self.skipTest("registered by the record-source branches")
        self.assertIn('fname="gwizard_filemerge_citescan.py"', content)
        self.assertIn('toolclass="GWizardCitationScan"', content)
        self.assertIn('optionclass="GWizardCitationScanOptions"', content)


if __name__ == "__main__":
    unittest.main()
