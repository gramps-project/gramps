#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2005  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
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

"""
The core of the Gramps plugin system. This module provides capability to load
plugins from specified directories and provide information about the loaded
plugins.

Plugins are divided into several categories. These are: reports, tools,
importers, exporters, quick reports, and document generators.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import os
from threading import RLock
from types import ModuleType
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.utils.callback import Callback
from gramps.gen.plug import BasePluginManager, PluginData
from gramps.gen.config import config


# -------------------------------------------------------------------------
#
# GuiPluginManager
#
# -------------------------------------------------------------------------
class GuiPluginManager(Callback):
    """PluginManager is a Singleton which manages plugins.
    It is the gui implementation using a unique BasePluginmanager.
    This class adds the possibility to hide plugins in the GUI via a config
    setting
    """

    __instance: "GuiPluginManager | int | None" = None
    __lock = RLock()
    __signals__ = {"plugins-reloaded": None}

    @staticmethod
    def get_instance() -> "GuiPluginManager":
        """Use this function to get the instance of the PluginManager"""
        with GuiPluginManager.__lock:
            if GuiPluginManager.__instance is None:
                GuiPluginManager.__instance = 1
                try:
                    GuiPluginManager.__instance = GuiPluginManager()
                except BaseException:
                    GuiPluginManager.__instance = None
                    raise
            if isinstance(GuiPluginManager.__instance, int):
                raise RuntimeError("Recursive GUI plug-in manager initialisation")
            return GuiPluginManager.__instance

    def __init__(self) -> None:
        """This function should only be run once by get_instance()"""
        if GuiPluginManager.__instance != 1:
            raise Exception(
                "This class is a singleton. " "Use the get_instance() method"
            )

        Callback.__init__(self)
        self.basemgr = BasePluginManager.get_instance()
        self.__hidden_plugins: set[str] = set(config.get("plugin.hiddenplugins"))

    def load_plugin(self, pdata: PluginData) -> ModuleType | None:
        """Make plug-in icons available before loading the implementation."""
        if not self.basemgr.is_loaded(pdata.id):
            # load stock icons before import, only gui needs this
            if pdata.icons:
                if pdata.icondir and os.path.isdir(pdata.icondir):
                    dir = pdata.icondir
                else:
                    # use the plugin directory
                    dir = pdata.directory
                # Append icon directory to the theme search path
                theme = Gtk.IconTheme.get_default()
                theme.append_search_path(dir)
        return self.basemgr.load_plugin(pdata)

    def reload_plugins(self) -> None:
        """Notify views only after the refreshed registrations are available."""
        self.basemgr.reload_plugins()
        self.emit("plugins-reloaded")

    def __getattr__(self, name):
        return getattr(self.basemgr, name)

    def __hidden_changed(self, *args: object) -> None:
        """Rebuild managed choices and refresh subscribers after a visibility change."""
        # if hidden changed, stored data must be emptied as it could contain
        # something that now must be hidden
        self.basemgr.empty_managed_plugins()
        # objects that need to know if the plugins available changed, are
        # listening to this signal to update themselves. If a plugin becomes
        # (un)hidden, this should happen, so we emit.
        self.emit("plugins-reloaded")

    def get_hidden_plugin_ids(self) -> set[str]:
        """
        Returns copy of the set hidden plugin ids
        """
        return self.__hidden_plugins.copy()

    def hide_plugin(self, id: str) -> None:
        """Hide plugin with given id. This will hide the plugin so queries do
        not return it anymore, and write this change to the config.
        Note that config will then emit a signal
        """
        self.__hidden_plugins.add(id)
        config.set("plugin.hiddenplugins", list(self.__hidden_plugins))
        config.save()
        self.__hidden_changed()

    def unhide_plugin(self, id: str) -> None:
        """Unhide plugin with given id. This will unhide the plugin so queries
        return it again, and write this change to the config
        """
        self.__hidden_plugins.discard(id)
        config.set("plugin.hiddenplugins", list(self.__hidden_plugins))
        config.save()
        self.__hidden_changed()

    def _visible(self, registrations: list[PluginData]) -> list[PluginData]:
        """Keep registry order while applying the current desktop visibility set."""
        return [item for item in registrations if item.id not in self.__hidden_plugins]

    def get_reg_reports(self, gui: bool = True) -> list[PluginData]:
        """Return visible reports."""
        return self._visible(self.basemgr.get_reg_reports(gui))

    def get_reg_tools(self, gui: bool = True) -> list[PluginData]:
        """Return visible tools."""
        return self._visible(self.basemgr.get_reg_tools(gui))

    def get_reg_views(self) -> list[PluginData]:
        """Return visible views."""
        return self._visible(self.basemgr.get_reg_views())

    def get_reg_quick_reports(self) -> list[PluginData]:
        """Return visible quick reports."""
        return self._visible(self.basemgr.get_reg_quick_reports())

    def get_reg_mapservices(self) -> list[PluginData]:
        """Return visible map services."""
        return self._visible(self.basemgr.get_reg_mapservices())

    def get_reg_bookitems(self) -> list[PluginData]:
        """Return visible book items."""
        return self._visible(self.basemgr.get_reg_bookitems())

    def get_reg_gramplets(self) -> list[PluginData]:
        """Return visible research widgets."""
        return self._visible(self.basemgr.get_reg_gramplets())

    def get_reg_sidebars(self) -> list[PluginData]:
        """Return visible sidebars."""
        return self._visible(self.basemgr.get_reg_sidebars())

    def get_reg_importers(self) -> list[PluginData]:
        """Return visible importers."""
        return self._visible(self.basemgr.get_reg_importers())

    def get_reg_exporters(self) -> list[PluginData]:
        """Return visible exporters."""
        return self._visible(self.basemgr.get_reg_exporters())

    def get_reg_docgens(self) -> list[PluginData]:
        """Return visible document generators."""
        return self._visible(self.basemgr.get_reg_docgens())

    def get_reg_databases(self) -> list[PluginData]:
        """Return visible databases."""
        return self._visible(self.basemgr.get_reg_databases())

    def get_reg_general(self, category: str | None = None) -> list[PluginData]:
        """Return visible general plug-ins in the requested category."""
        return self._visible(self.basemgr.get_reg_general(category))
