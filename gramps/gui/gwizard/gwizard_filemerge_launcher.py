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

"""Shared launcher for the GWizard Data Merge flow."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
import os
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.const import USER_HOME

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


# ------------------------------------------------------------
#
# GWizard launcher helpers
#
# ------------------------------------------------------------
def truncate_display_name(
    value: str, max_length: int = 30, preserve_extension: bool = False
) -> str:
    """Shorten a displayed filename or tree name to a preferred length."""
    if len(value) <= max_length:
        return value

    if preserve_extension:
        name, extension = os.path.splitext(value)
        keep = max_length - len(extension) - 3
        if keep <= 0:
            return f"...{extension}"
        return f"{name[:keep]}...{extension}"

    return f"{value[:max_length - 3]}..."


def _case_insensitive_pattern(extension: str) -> str:
    """
    Build a case-insensitive glob pattern for a file extension.
    """
    body = "".join(
        "[%s%s]" % (char.lower(), char.upper()) if char.isalpha() else char
        for char in extension
    )
    return "*.%s" % body


def build_source_file_filters() -> list[Gtk.FileFilter]:
    """
    Build file filters covering every registered Gramps importer.
    """
    filters: list[Gtk.FileFilter] = []
    try:
        from gramps.gui.pluginmanager import GuiPluginManager

        plugins = GuiPluginManager.get_instance().get_import_plugins()
    except Exception:
        plugins = []
    supported = Gtk.FileFilter()
    supported.set_name(_("All supported files"))
    seen: set[str] = set()
    for plugin in plugins:
        extension = str(getattr(plugin, "extension", "") or "").lower()
        if not extension or extension in seen:
            continue
        seen.add(extension)
        pattern = _case_insensitive_pattern(extension)
        supported.add_pattern(pattern)
        single = Gtk.FileFilter()
        single.set_name("%s (.%s)" % (plugin.name, extension))
        single.add_pattern(pattern)
        filters.append(single)
    if seen:
        filters.insert(0, supported)
    else:
        fallback = Gtk.FileFilter()
        fallback.set_name(_("Genealogy files"))
        for pattern in ("*.ged", "*.gramps", "*.xml", "*.gpkg", "*.csv"):
            fallback.add_pattern(pattern)
        filters.append(fallback)
    any_filter = Gtk.FileFilter()
    any_filter.set_name(_("All files"))
    any_filter.add_pattern("*")
    filters.append(any_filter)
    return filters


def ask_source_file(parent: Any, title: str | None = None) -> str | None:
    """
    Ask the user for a source genealogy file.
    """
    dialog = Gtk.FileChooserDialog(
        title=title or str(_("Select File to Compare")),
        transient_for=parent,
        action=Gtk.FileChooserAction.OPEN,
    )
    dialog.add_buttons(
        _("_Cancel"),
        Gtk.ResponseType.CANCEL,
        _("_OK"),
        Gtk.ResponseType.OK,
    )
    for file_filter in build_source_file_filters():
        dialog.add_filter(file_filter)
    # Start in the folder the Import dialog last used (comparing a file is a
    # form of import), then the last export folder, then the home folder.
    start_dir = config.get("paths.recent-import-dir")
    if not (start_dir and os.path.isdir(start_dir)):
        start_dir = config.get("paths.recent-export-dir")
    if not (start_dir and os.path.isdir(start_dir)):
        start_dir = USER_HOME
    dialog.set_current_folder(start_dir)
    response = dialog.run()
    path = dialog.get_filename()
    dialog.destroy()
    if response != Gtk.ResponseType.OK or not path:
        return None
    config.set("paths.recent-import-dir", os.path.dirname(path))
    return str(path)


def load_source_gwizard(db: Any, path: str) -> Any:
    """
    Connect and load a source file into a GWizard session.
    """
    import os

    from gramps.gen.gwizard.gwizardgedcom import GedGWizard

    if not path or not os.path.isfile(path):
        raise ValueError(str(_("The selected file is missing.")))
    gwizard = GedGWizard(db)
    if not gwizard.run_step("connect", gedcom_path=path):
        raise ValueError(str(_("Could not read the selected file.")))
    try:
        gwizard.run_step("load")
    except Exception as error:
        LOG.error("Failed to load source file for comparison: %s", error)
        raise RuntimeError(str(error)) from error
    return gwizard


def open_compare_window(
    uistate: Any,
    dbstate: Any,
    gwizard: Any,
    parent: Any = None,
) -> Any:
    """
    Open the comparison window for a loaded session.

    Its left panel lists everyone in the incoming file; its right panel
    lists only the tree people similar to the selected incoming person.
    """
    from gramps.gui.gwizard.gwizard_filemerge_compare import (
        GWizardFileMergeCompareWindow as window_class,
    )

    window = window_class(uistate, dbstate, gwizard, parent=parent)
    window.show()
    return window


def run_gwizard_merge_flow(uistate: Any, dbstate: Any, parent: Any = None) -> bool:
    """
    Run the full flow: ask for a file, load it, open compare.

    Shared by the Tools plugin entries.
    """
    from gramps.gen.errors import WindowActiveError
    from gramps.gui.dialog import ErrorDialog
    from gramps.gui.gwizard.gwizard_filemerge_compare import (
        GWizardFileMergeCompareWindow,
    )
    from gramps.gui.utils import ProgressMeter

    # The compare window is registered under GWizardFileMergeCompareWindow (see
    # open_compare_window). If it is already open, bring it to the front
    # instead of asking for and loading another file first.
    existing = uistate.gwm.get_item_from_id(GWizardFileMergeCompareWindow)
    if existing is not None:
        existing.window.present()
        return False

    if parent is None:
        try:
            parent = uistate.window
        except Exception:
            parent = None
    path = ask_source_file(parent)
    if not path:
        return False
    meter = ProgressMeter(
        str(_("Loading Data Merge")),
        str(_("Reading the selected file...")),
        parent=parent,
    )
    meter.set_pass(
        str(_("Reading the selected file...")),
        mode=ProgressMeter.MODE_ACTIVITY,
    )
    meter.step()
    try:
        gwizard = load_source_gwizard(dbstate.db, path)
    except (ValueError, RuntimeError) as error:
        meter.close()
        ErrorDialog(_("Load Failed"), str(error), parent=parent)
        return False
    meter.set_header(str(_("Building the comparison window...")))
    meter.step()
    try:
        open_compare_window(uistate, dbstate, gwizard, parent=parent)
    except WindowActiveError:
        # A compare window opened while the file was loading;
        # ManagedWindow has already brought it to the front.
        return False
    finally:
        meter.close()
    return True
