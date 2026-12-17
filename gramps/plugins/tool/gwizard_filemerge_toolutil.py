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
Shared start-up for the GWizard tool wrappers.

Each GWizard tool registered in tools.gpr.py is a thin wrapper that calls
run_flow: it checks that a Family Tree is open, optionally offers to set the
base media path (GWizard Media Fix), finds the tool's launcher (in the addon
folder when installed as an addon, else in the Gramps source tree), runs it,
and shows any failure in an error dialog whose text can be copied.

The archive addons bundle this module next to their wrapper (see each
addon_package_*.toml), so the wrapper can import it before anything else.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import importlib
import logging
import os
import sys
from typing import Any, Callable

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


def _import_first(*names: str) -> Any:
    """
    Import and return the first of the given modules that exists. Only a
    missing module itself moves on to the next name: an import error inside
    the module (a missing ``requests``, say) is raised as is, so the real
    cause is shown.
    """
    for index, name in enumerate(names):
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as err:
            if err.name != name or index == len(names) - 1:
                raise
    raise ModuleNotFoundError(names[-1])


def show_error(title: str, message: str, parent: Any = None) -> None:
    """
    Show an error dialog whose details can be copied; log it when there is
    no GUI.
    """
    try:
        widgets = _import_first(
            "gramps.gui.gwizard.gwizard_filemerge_widgets", "gwizard_filemerge_widgets"
        )
        widgets.show_copyable_error(title, message, parent=parent)
    except Exception:
        LOG.error("%s: %s", title, message)


def resolve_launcher(
    addon_module: str, core_module: str, func_name: str
) -> Callable[..., Any]:
    """
    Return the launcher function from the addon module or, when that module
    is not installed, from the Gramps source tree.

    :param addon_module: Module name inside the addon folder.
    :param core_module: Dotted module name in the Gramps source tree.
    :param func_name: Name of the launcher function in either module.
    """
    return getattr(_import_first(addon_module, core_module), func_name)


def ask_for_base_media_path(uistate: Any, dbstate: Any, tool_name: str) -> None:
    """
    Offer to set the Family Tree's base media path when none is set (GWizard
    Media Fix's question). The tool opens whatever the answer; without
    GWizard Media Fix nothing is asked.
    """
    # As an addon, Media Fix's modules are in the sibling MediaFix folder,
    # which Gramps removes from sys.path after loading it.
    media_fix_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "MediaFix"
    )
    if os.path.isdir(media_fix_dir) and media_fix_dir not in sys.path:
        sys.path.insert(0, media_fix_dir)
    try:
        basepath = _import_first(
            "gramps.plugins.tool.gwizard_mediafix_basepath", "gwizard_mediafix_basepath"
        )
    except ImportError:
        LOG.info("GWizard Media Fix not found; the base media path is not checked")
        return
    basepath.ensure_base_media_path_for(uistate, dbstate, tool_name)


def run_flow(
    uistate: Any,
    dbstate: Any,
    *,
    addon_module: str,
    core_module: str,
    func_name: str,
    title: str,
    check_media_path: bool = False,
) -> None:
    """
    Run a GWizard tool's launcher with its preconditions checked and its
    errors shown to the user.

    :param uistate: Gramps UI state (None when run without the GUI).
    :param dbstate: Gramps database state.
    :param addon_module: Launcher module name inside the addon folder.
    :param core_module: Launcher module's dotted name in the Gramps tree.
    :param func_name: Launcher function, called (uistate, dbstate, parent=).
    :param title: Tool name, for dialogs and the log.
    :param check_media_path: Offer to set the base media path first.
    """
    if uistate is None:
        LOG.error("%s needs the Gramps GUI; it cannot run from the command line", title)
        return
    parent = getattr(uistate, "window", None)
    if not dbstate.is_open():
        show_error(title, _("Open a Family Tree before running this tool."), parent)
        return
    try:
        if check_media_path:
            ask_for_base_media_path(uistate, dbstate, title)
        launcher = resolve_launcher(addon_module, core_module, func_name)
        launcher(uistate, dbstate, parent=parent)
    except Exception as err:
        LOG.exception("%s failed", title)
        show_error(title, _("The tool could not finish: %s") % err, parent)
