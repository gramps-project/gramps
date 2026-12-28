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

"""Tools/Family Tree Processing/GWizard File Merge."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
import os
import sys
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.types import PersonGrampsID
from gramps.gui.plug import tool

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)

# As an addon, the shared GWizard start-up module is bundled beside this file,
# and Gramps removes the addon folder from sys.path after loading it.
_ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
if _ADDON_DIR not in sys.path:
    sys.path.insert(0, _ADDON_DIR)
try:
    from gwizard_filemerge_toolutil import run_flow  # type: ignore[import-not-found]
except ImportError:
    from gramps.plugins.tool.gwizard_filemerge_toolutil import run_flow


# ------------------------------------------------------------
#
# GWizardFileMergeOptions
#
# ------------------------------------------------------------
class GWizardFileMergeOptions(tool.ToolOptions):
    """Defines options and provides handling interface."""

    def __init__(self, name: str, person_id: PersonGrampsID | None = None) -> None:
        """Initialize the options."""
        tool.ToolOptions.__init__(self, name, person_id)
        self.options_dict = {}
        self.options_help = {}


# ------------------------------------------------------------
#
# GWizardFileMerge
#
# ------------------------------------------------------------
class GWizardFileMerge(tool.Tool):
    """
    Launch the GWizard Data Merge flow.

    Thin wrapper around the shared launcher: ask for a source file,
    load it, and open the compare window (incoming people on the left, the
    similar people in the Family Tree on the right).
    """

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Initialize the tool and run the shared merge flow."""
        tool.Tool.__init__(self, dbstate, options_class, name)
        run_flow(
            getattr(user, "uistate", None),
            dbstate,
            addon_module="gwizard_filemerge_launcher",
            core_module="gramps.gui.gwizard.gwizard_filemerge_launcher",
            func_name="run_gwizard_merge_flow",
            title=_("GWizard File Merge"),
        )
