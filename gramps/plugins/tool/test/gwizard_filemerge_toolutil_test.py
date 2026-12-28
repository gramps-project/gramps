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

"""Unittests for the shared GWizard tool start-up (gwizard_filemerge_toolutil)."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.plugins.tool import gwizard_filemerge_toolutil as toolutil


def _module(name: str, **attrs: object) -> types.ModuleType:
    """Return a throwaway module with the given attributes."""
    module = types.ModuleType(name)
    vars(module).update(attrs)
    return module


# ------------------------------------------------------------
#
# ResolveLauncherTest
#
# ------------------------------------------------------------
class ResolveLauncherTest(unittest.TestCase):
    """Finding the launcher in the addon folder or the Gramps tree."""

    def test_addon_module_wins(self) -> None:
        """The addon's launcher is used when installed."""
        addon = _module("gw_test_addon_launcher", run=lambda: "addon")
        core = _module("gw_test_core_launcher", run=lambda: "core")
        with patch.dict(sys.modules, {addon.__name__: addon, core.__name__: core}):
            func = toolutil.resolve_launcher(addon.__name__, core.__name__, "run")
        self.assertEqual(func(), "addon")

    def test_core_module_when_addon_missing(self) -> None:
        """Without the addon module, the Gramps tree's launcher is used."""
        core = _module("gw_test_core_launcher", run=lambda: "core")
        with patch.dict(sys.modules, {core.__name__: core}):
            func = toolutil.resolve_launcher(
                "gw_test_missing_launcher", core.__name__, "run"
            )
        self.assertEqual(func(), "core")

    def test_broken_addon_import_is_not_hidden(self) -> None:
        """An import error inside the addon module is raised, not skipped."""
        err = ModuleNotFoundError("No module named 'requests'", name="requests")
        with patch.object(toolutil.importlib, "import_module", side_effect=err):
            with self.assertRaises(ModuleNotFoundError):
                toolutil.resolve_launcher("gw_addon", "gw_core", "run")


# ------------------------------------------------------------
#
# RunFlowTest
#
# ------------------------------------------------------------
class RunFlowTest(unittest.TestCase):
    """Preconditions and error handling around a tool's launcher."""

    def _run(self, dbstate: MagicMock, check_media_path: bool = False) -> None:
        """Run the flow with mocked GUI state."""
        toolutil.run_flow(
            MagicMock(window="WINDOW"),
            dbstate,
            addon_module="gw_addon",
            core_module="gw_core",
            func_name="run",
            title="GWizard Test",
            check_media_path=check_media_path,
        )

    def test_runs_launcher_with_parent(self) -> None:
        """The launcher gets the UI, the database and the main window."""
        launcher = MagicMock()
        dbstate = MagicMock()
        with patch.object(toolutil, "resolve_launcher", return_value=launcher):
            self._run(dbstate)
        launcher.assert_called_once()
        self.assertEqual(launcher.call_args.kwargs["parent"], "WINDOW")

    def test_no_tree_open(self) -> None:
        """Without an open Family Tree, an error is shown and nothing runs."""
        dbstate = MagicMock()
        dbstate.is_open.return_value = False
        with (
            patch.object(toolutil, "resolve_launcher") as resolve,
            patch.object(toolutil, "show_error") as show,
        ):
            self._run(dbstate)
        resolve.assert_not_called()
        self.assertIn("Open a Family Tree", show.call_args.args[1])

    def test_failure_shown_to_user(self) -> None:
        """A launcher failure is shown in an error dialog, not raised."""
        launcher = MagicMock(side_effect=RuntimeError("boom"))
        with (
            patch.object(toolutil, "resolve_launcher", return_value=launcher),
            patch.object(toolutil, "show_error") as show,
        ):
            self._run(MagicMock())
        self.assertIn("boom", show.call_args.args[1])

    def test_media_path_asked_only_when_requested(self) -> None:
        """The base media path question comes before the tool when asked for."""
        with (
            patch.object(toolutil, "resolve_launcher", return_value=MagicMock()),
            patch.object(toolutil, "ask_for_base_media_path") as ask,
        ):
            self._run(MagicMock())
            ask.assert_not_called()
            self._run(MagicMock(), check_media_path=True)
            ask.assert_called_once()

    def test_no_gui(self) -> None:
        """Without the GUI nothing runs."""
        with patch.object(toolutil, "resolve_launcher") as resolve:
            toolutil.run_flow(
                None,
                MagicMock(),
                addon_module="a",
                core_module="b",
                func_name="run",
                title="t",
            )
        resolve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
