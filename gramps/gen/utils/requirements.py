#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2023       Nick Hall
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

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import re
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from importlib import import_module
from importlib.util import find_spec
from typing import TYPE_CHECKING, Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .file import search_for
from ..config import config
from ..const import GRAMPS_LOCALE as glocale
from ..constfunc import win

if TYPE_CHECKING:
    from ..plug._pluginreg import PluginData

_ = glocale.translation.sgettext


def tool_version(command: str, option: str) -> str:
    """Read an optional tool's full version even without a terminal attached."""
    try:
        result = subprocess.run(
            [command, option],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW if win() else 0,
        )
    except FileNotFoundError:
        return _("not found")
    except (OSError, subprocess.SubprocessError):
        return _("version unavailable")
    match = re.search(r"\b\d+(?:\.\d+)+\b", result.stdout)
    return match.group() if match else _("unknown version")


# -------------------------------------------------------------------------
#
# Requirements
#
# -------------------------------------------------------------------------
class Requirements:
    def __init__(self) -> None:
        """Cache only successful checks for this catalogue session."""
        self.mod_list: list[str] = []
        self.gi_list: list[Sequence[str]] = []
        self.exe_list: list[str] = []

    def check_mod(self, module: str) -> bool:
        """
        Check to see if a given module is available and importable.

        Uses find_spec first (fast path), then actually imports the module to
        catch compiled extensions whose native libraries are missing — a common
        failure mode in bundled apps where the installer can place the .so/.pyd
        file on sys.path but the dynamic linker cannot resolve its dependencies
        at load time.
        """
        if module in self.mod_list:
            return True
        try:
            if find_spec(module) is None:
                return False
            import_module(module)
        except (ImportError, OSError, ValueError):
            return False
        self.mod_list.append(module)
        return True

    def check_gi(self, module_spec: Sequence[str]) -> bool:
        """
        Check to see if a GObject introspection module is available.
        """
        if module_spec in self.gi_list:
            return True

        if len(module_spec) != 2 or isinstance(module_spec, str):
            return False
        if not all(isinstance(part, str) and part.strip() for part in module_spec):
            return False
        for version in module_spec[1].split(","):
            if self._test_gi(module_spec[0], version.strip()):
                self.gi_list.append(module_spec)
                return True
        return False

    def _test_gi(self, module: str, version: str) -> bool:
        """
        Test to see if a particular version of a module is available.
        """
        try:
            import gi

            gi.require_version(module, version)
            return True
        except (ImportError, ValueError):
            return False

    def check_exe(self, executable: str) -> bool:
        """
        Check to see if a given executable is available.
        """
        if executable in self.exe_list:
            return True
        if search_for(executable) or search_for(executable + ".exe"):
            self.exe_list.append(executable)
            return True
        else:
            return False

    def check(
        self,
        gi_list: Iterable[Sequence[str]],
        exe_list: Iterable[str],
        mod_list: Iterable[str],
        install: bool = False,
    ) -> bool:
        """
        Check lists of requirements.
        """
        for module_spec in gi_list:
            if not self.check_gi(module_spec):
                return False
        for executable in exe_list:
            if not self.check_exe(executable):
                return False
        if install and config.get("behavior.addons-allow-install"):
            return True
        for module in mod_list:
            if not self.check_mod(module):
                return False
        return True

    def check_addon(self, addon: Mapping[str, Any], install: bool = False) -> bool:
        """
        Check the requirements of a given addon.
        """
        return self.check(
            addon.get("rg", []), addon.get("re", []), addon.get("rm", []), install
        )

    def check_plugin(self, plugin: "PluginData") -> bool:
        """
        Check the requirements of a given plugin.
        """
        return self.check(plugin.requires_gi, plugin.requires_exe, plugin.requires_mod)

    def install(self, addon: Mapping[str, Any]) -> list[str]:
        """
        Return a list of modules required to be installed.
        """
        return [module for module in addon.get("rm", []) if not self.check_mod(module)]

    def info(self, addon: Mapping[str, Any]) -> list[str | list[list[str]]]:
        """
        Provide the requirements status of a given addon.

        Returns a flat sequence of alternating label / table entries -
        one pair per non-empty requires section. Sections whose addon
        list is present but empty (e.g. ``"re": []``) are omitted, so
        every label in the result is paired with a non-empty table.
        """
        info: list[str | list[list[str]]] = []
        if "rm" in addon:
            table = []
            for module in addon["rm"]:
                result = self.check_mod(module)
                table.append([module, tick_cross(result)])
            if table:
                info.append(_("Python modules"))
                info.append(table)
        if "rg" in addon:
            table = []
            for module_spec in addon["rg"]:
                result = self.check_gi(module_spec)
                table.append([" ".join(module_spec), tick_cross(result)])
            if table:
                info.append(_("GObject introspection modules"))
                info.append(table)
        if "re" in addon:
            table = []
            for executable in addon["re"]:
                result = self.check_exe(executable)
                table.append([executable, tick_cross(result)])
            if table:
                info.append(_("Executables"))
                info.append(table)
        return info


def tick_cross(value: bool) -> str:
    """
    Return a tick for True or a cross for False
    """
    return "\N{CHECK MARK}" if value else "\N{CROSS MARK}"
