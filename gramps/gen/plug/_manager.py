#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2005  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2009       Benny Malengier
# Copyright (C) 2012       Paul Franklin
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
# Python modules
#
# -------------------------------------------------------------------------
import importlib
import logging
import os
import sys
from heapq import heappop, heappush
from threading import RLock
from types import ModuleType, TracebackType
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..config import config
from ..const import GRAMPS_LOCALE as glocale
from . import PluginData, PluginRegister, ImportPlugin, ExportPlugin, DocGenPlugin

LOG = logging.getLogger("._manager")
LOG.propagate = True

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
_UNAVAILABLE = _("No description was provided")
PluginFailure = tuple[
    str, tuple[type[BaseException], BaseException, TracebackType | None], PluginData
]
LoadedPlugin = tuple[str, ModuleType, PluginData]


# -------------------------------------------------------------------------
#
# BasePluginManager
#
# -------------------------------------------------------------------------
class BasePluginManager:
    """unique singleton storage class for a :class:`.PluginManager`."""

    __instance: "BasePluginManager | int | None" = None
    __lock = RLock()

    @staticmethod
    def get_instance() -> "BasePluginManager":
        """
        Use this function to get the instance of the :class:`.PluginManager`
        """
        with BasePluginManager.__lock:
            if BasePluginManager.__instance is None:
                BasePluginManager.__instance = 1
                try:
                    BasePluginManager.__instance = BasePluginManager()
                except BaseException:
                    BasePluginManager.__instance = None
                    raise
            if isinstance(BasePluginManager.__instance, int):
                raise RuntimeError("Recursive plug-in manager initialisation")
            return BasePluginManager.__instance

    def __init__(self) -> None:
        """This function should only be run once by get_instance()"""
        if BasePluginManager.__instance != 1:
            raise Exception("This class is a singleton. Use the get_instance() method")

        self.__import_plugins: list[ImportPlugin] = []
        self.__export_plugins: list[ExportPlugin] = []
        self.__docgen_plugins: list[DocGenPlugin] = []
        self.__docgen_names: list[str] = []
        self.__failmsg_list: list[PluginFailure] = []
        self.__success_list: list[LoadedPlugin] = []
        self.__external_opt_dict: dict[type[object], type[object]] = {}
        self.__mod2text: dict[str, str] = {}
        self.__restart_required: set[str] = set()
        self.__pgr = PluginRegister.get_instance()
        self.__loaded_plugins: dict[str, ModuleType] = {}
        self.__load_lock = RLock()
        self.__scanned_dirs: set[str] = set()

    def _startup_order(self, load_ids: set[str] | None) -> list[PluginData]:
        """Resolve once per dependency, retaining registry order within each pass."""
        hidden = set(config.get("plugin.hiddenplugins"))
        entries = [
            plugin
            for plugin in self.__pgr.filter_load_on_reg()
            if (load_ids is None or plugin.id in load_ids) and plugin.id not in hidden
        ]
        waiting: dict[str, list[int]] = {}
        remaining: list[int] = []
        ready: list[tuple[int, int]] = []
        for index, plugin in enumerate(entries):
            dependencies = {
                name
                for name in plugin.depends_on
                if load_ids is None or name in load_ids or not self.is_loaded(name)
            }
            remaining.append(len(dependencies))
            for name in dependencies:
                waiting.setdefault(name, []).append(index)
            if not dependencies:
                heappush(ready, (0, index))

        ordered: list[PluginData] = []
        while ready:
            current_pass, index = heappop(ready)
            plugin = entries[index]
            ordered.append(plugin)
            for dependent in waiting.pop(plugin.id, []):
                remaining[dependent] -= 1
                if not remaining[dependent]:
                    next_pass = current_pass + (dependent < index)
                    heappush(ready, (next_pass, dependent))

        if len(ordered) != len(entries):
            blocked = [plugin for plugin, count in zip(entries, remaining) if count]
            message = _("Cannot activate unresolved add-on dependencies: ") + ", ".join(
                plugin.id for plugin in blocked
            )
            if load_ids is not None:
                raise ImportError(message)
            LOG.warning("%s", message)
        return ordered

    def reg_plugin_dir(
        self,
        direct: str,
        dbstate: Any = None,
        uistate: Any = None,
        load_on_reg: bool = False,
        rescan: bool = False,
        load_ids: set[str] | None = None,
    ) -> None:
        """
        Register plugins in a given directory.
        """
        self.__scanned_dirs.discard(direct)
        self.reg_plugins(direct, dbstate, uistate, load_on_reg, rescan, load_ids)

    def reg_plugins(
        self,
        direct: str,
        dbstate: Any = None,
        uistate: Any = None,
        load_on_reg: bool = False,
        rescan: bool = False,
        load_ids: set[str] | None = None,
    ) -> None:
        """
        Searches the specified directory, and registers python plugin that
        are being defined in gpr.py files.

        If a relationship calculator for env var LANG is present, it is
        immediately loaded so it is available for all.

        An explicit load_ids limits startup hooks and rule integration to those
        IDs; failures in that scoped activation propagate to its caller.
        """
        if rescan:
            self.empty_managed_plugins()
            self.__scanned_dirs.clear()
            self.__pgr.clear_registrations()

        if os.path.isdir(direct):
            # Follow symlinks so users can organize plugins by symlinking
            # directories into their plugin path.  Track resolved paths to
            # avoid infinite recursion on symlink loops.
            visited_realpaths: set[str] = set()
            for dirpath, dirnames, filenames in os.walk(
                direct, topdown=True, followlinks=True
            ):
                real = os.path.realpath(dirpath)
                if real in visited_realpaths:
                    dirnames[:] = []
                    continue
                visited_realpaths.add(real)
                for dirname in dirnames[:]:
                    # Skip hidden and system directories:
                    if dirname.startswith(".") or dirname in [
                        "po",
                        "locale",
                        "__pycache__",
                    ]:
                        dirnames.remove(dirname)
                # LOG.warning("Plugin dir scanned: %s", dirpath)
                if dirpath not in self.__scanned_dirs:
                    self.__pgr.scan_dir(dirpath, filenames, uistate=uistate)
                    self.__scanned_dirs.add(dirpath)

        if load_on_reg:
            for plugin in self._startup_order(load_ids):
                # next line shouldn't be necessary, but this gets called a lot
                # of times during Travis test; so avoid multiple copies
                plugin.data = []
                mod = self.load_plugin(plugin)
                if mod is None:
                    if load_ids is not None:
                        raise ImportError(_("Could not load add-on: %s") % plugin.id)
                    continue
                if hasattr(mod, "load_on_reg"):
                    # LOG.warning("\nRun %s at registration", plugin.id)
                    try:
                        results = mod.load_on_reg(dbstate, uistate, plugin)
                    except Exception:
                        if load_ids is not None:
                            raise
                        LOG.exception(_("Could not load add-on: %s"), plugin.name)
                        continue
                    try:
                        iter(results)
                        plugin.data += results
                    except TypeError:
                        plugin.data = results
        # Get the addon rules and import them and make them findable
        for plugin in self.__pgr.rule_plugins():
            if load_ids is not None and plugin.id not in load_ids:
                continue
            mod = self.load_plugin(plugin)  # load the addon rule
            if mod is None:
                if load_ids is not None:
                    raise ImportError(_("Could not load add-on rule: %s") % plugin.id)
                continue
            # get place in rule heirarchy to put the new rule
            obj_rules = importlib.import_module(
                "gramps.gen.filters.rules." + plugin.namespace.lower()
            )
            # get the new rule class object
            r_class = getattr(mod, plugin.ruleclass)
            # make the new rule findable via import statements
            setattr(obj_rules, plugin.ruleclass, r_class)
            # and add it to the correct fiter editor list
            if r_class not in obj_rules.editor_rule_list:
                obj_rules.editor_rule_list.append(r_class)

    def is_loaded(self, pdata_id: str) -> bool:
        """Return whether this registration has an active implementation."""
        return pdata_id in self.__loaded_plugins

    def mark_restart_required(self, plugin_id: str) -> None:
        """Retain update or native-view restart requirements for this process."""
        self.__restart_required.add(plugin_id)

    def get_restart_required_ids(self) -> frozenset[str]:
        """Return detached pending restart identities without changing loaded code."""
        return frozenset(self.__restart_required)

    def load_plugin(self, pdata: PluginData) -> ModuleType | None:
        """Load once per ID and replace any previous failure for that ID."""
        with self.__load_lock:
            if pdata.id in self.__loaded_plugins:
                return self.__loaded_plugins[pdata.id]
            if self.__failmsg_list:
                self.__failmsg_list[:] = [
                    entry for entry in self.__failmsg_list if entry[2].id != pdata.id
                ]
            return self._load_registrations([pdata])

    def _load_registrations(
        self, registrations: list[PluginData], previous: ModuleType | None = None
    ) -> ModuleType | None:
        """Publish the same module or failure for every ID sharing its file."""
        first = registrations[0]
        try:
            module = (
                self.reload(previous, first)
                if previous is not None
                else self.import_plugin(first)
            )
            if module is None:
                raise ImportError(_("Could not load add-on: %s") % first.id)
        except (Exception, SystemExit) as error:
            LOG.warning("Could not load plug-in %s: %s", first.id, type(error).__name__)
            for plugin in registrations:
                self.__failmsg_list.append(
                    (plugin.fname, (type(error), error, error.__traceback__), plugin)
                )
            return None
        for plugin in registrations:
            self.__success_list.append((plugin.fname, module, plugin))
            self.__loaded_plugins[plugin.id] = module
            description = plugin.description or _UNAVAILABLE
            name = module.__name__
            if name in self.__mod2text:
                self.__mod2text[name] += " - " + description
            else:
                self.__mod2text[name] = description
        return module

    def import_plugin(self, pdata: PluginData | str) -> ModuleType | None:
        """Import once, without changing the process directory or leaking search paths."""
        plugin = self.get_plugin(pdata) if isinstance(pdata, str) else pdata
        if plugin is None or not plugin.mod_name:
            return None
        directory = plugin.fpath
        if directory in sys.path:
            return __import__(plugin.mod_name)
        sys.path.insert(0, directory)
        try:
            return __import__(plugin.mod_name)
        except (ImportError, ValueError) as error:
            LOG.warning("Plugin error (from '%s'): %s", plugin.mod_name, error)
            return None
        finally:
            for index, entry in enumerate(sys.path):
                if entry is directory:
                    del sys.path[index]
                    break

    def empty_managed_plugins(self) -> None:
        """For some plugins, managed Plugin are used. These are only
        reobtained from the registry if this method is called
        """
        self.__import_plugins = []
        self.__export_plugins = []
        self.__docgen_plugins = []
        self.__docgen_names = []

    def reload_plugins(self) -> None:
        """Rebuild managed lists from one import attempt per registered file."""
        with self.__load_lock:
            groups: dict[tuple[str, str], list[PluginData]] = {}
            previous: dict[tuple[str, str], ModuleType] = {}
            for filename, module, plugin in self.__success_list:
                key = (plugin.fpath, filename)
                previous[key] = module
                groups.setdefault(key, []).append(plugin)
            for filename, _, plugin in self.__failmsg_list:
                groups.setdefault((plugin.fpath, filename), []).append(plugin)
            self.empty_managed_plugins()
            self.__loaded_plugins.clear()
            self.__success_list.clear()
            self.__failmsg_list.clear()
            self.__mod2text.clear()
            importlib.invalidate_caches()
            for key, registrations in groups.items():
                self._load_registrations(registrations, previous.get(key))

    def reload(self, module: ModuleType, pdata: PluginData) -> ModuleType | None:
        """Import a fresh module without removing an unrelated cache entry."""
        if not pdata.mod_name or sys.modules.get(pdata.mod_name) is not module:
            raise ImportError(
                _("The loaded add-on has changed. Restart Gramps to reload it.")
            )
        del sys.modules[pdata.mod_name]
        return self.import_plugin(pdata)

    def get_fail_list(self) -> list[PluginFailure]:
        """Return the list of failed plugins."""
        return self.__failmsg_list

    def get_success_list(self) -> list[LoadedPlugin]:
        """Return the list of succeeded plugins."""
        return self.__success_list

    def get_plugin(self, plugin_id: str) -> PluginData | None:
        """
        Returns a plugin object from :class:`.PluginRegister` by id.
        """
        return self.__pgr.get_plugin(plugin_id)

    def get_reg_reports(self, gui: bool = True) -> list[PluginData]:
        """Return list of registered reports
        :param gui: bool indicating if GUI reports or CLI reports must be
        returned
        """
        return self.__pgr.report_plugins(gui)

    def get_reg_tools(self, gui: bool = True) -> list[PluginData]:
        """Return list of registered tools
        :aram gui: bool indicating if GUI reports or CLI reports must be
        returned
        """
        return self.__pgr.tool_plugins(gui)

    def get_reg_quick_reports(self) -> list[PluginData]:
        """Return list of registered quick reports"""
        return self.__pgr.quickreport_plugins()

    def get_reg_views(self) -> list[PluginData]:
        """Return list of registered views"""
        return self.__pgr.view_plugins()

    def get_reg_mapservices(self) -> list[PluginData]:
        """Return list of registered mapservices"""
        return self.__pgr.mapservice_plugins()

    def get_reg_bookitems(self) -> list[PluginData]:
        """Return list of reports registered as bookitem"""
        return self.__pgr.bookitem_plugins()

    def get_reg_gramplets(self) -> list[PluginData]:
        """Return list of non hidden gramplets."""
        return self.__pgr.gramplet_plugins()

    def get_reg_sidebars(self) -> list[PluginData]:
        """Return list of registered sidebars."""
        return self.__pgr.sidebar_plugins()

    def get_reg_databases(self) -> list[PluginData]:
        """Return list of registered database backends"""
        return self.__pgr.database_plugins()

    def get_reg_thumbnailers(self) -> list[PluginData]:
        """Return list of registered thumbnailers."""
        return self.__pgr.thumbnailer_plugins()

    def get_reg_cite(self) -> list[PluginData]:
        """Return list of registered cite plugins."""
        return self.__pgr.cite_plugins()

    def get_external_opt_dict(self) -> dict[type[object], type[object]]:
        """Return the dictionary of external options."""
        return self.__external_opt_dict

    def get_module_description(self, module: str) -> str:
        """Given a module name, return the module description."""
        return self.__mod2text.get(module, "")

    def get_reg_importers(self) -> list[PluginData]:
        """Return list of registered importers"""
        return self.__pgr.import_plugins()

    def get_reg_exporters(self) -> list[PluginData]:
        """Return list of registered exporters"""
        return self.__pgr.export_plugins()

    def get_reg_docgens(self) -> list[PluginData]:
        """Return list of registered docgen"""
        return self.__pgr.docgen_plugins()

    def get_reg_general(self, category: str | None = None) -> list[PluginData]:
        """Return list of registered general libs"""
        return self.__pgr.general_plugins(category)

    def load_plugin_category(self, category: str) -> None:
        """
        Make sure all plugins of a type are loaded.
        """
        for plugin in self.__pgr.general_plugins(category):
            if not self.is_loaded(plugin.id):
                self.load_plugin(plugin)

    def get_plugin_data(self, category: str) -> list[object]:
        """
        Gets all of the data from general plugins of type category.
        plugin.data may be a single item, an iterable, or a callable.

        >>> PLUGMAN.get_plugin_data('CSS')
        <a list of raw data items>
        """
        retval: list[object] = []
        for plugin in self.__pgr.general_plugins(category):
            data = plugin.data
            try:
                items = iter(data)
            except TypeError:
                retval.append(data)
            else:
                retval.extend(items)
        return retval

    def process_plugin_data(self, category: str) -> object:
        """
        Gathers all of the data from general plugins of type category,
        and pass it to a single process function from one of those
        plugins.

        >>> PLUGMAN.process_plugin_data('CSS')
        <a list of processed data items>
        """
        retval: list[object] = []
        process = None
        for plugin in self.__pgr.general_plugins(category):
            if plugin.process is not None:
                mod = self.load_plugin(plugin)
                if mod is not None and hasattr(mod, plugin.process):
                    process = getattr(mod, plugin.process)
            data = plugin.data
            if data:
                try:
                    items = iter(data)
                except TypeError:
                    retval.append(data)
                else:
                    retval.extend(items)
        if process:
            return process(retval)
        return retval

    def get_import_plugins(self) -> list[ImportPlugin]:
        """
        Get the list of import plugins.

        :return: :class:`.ImportPlugin` (a list of ImportPlugin instances)
        """
        if not self.__import_plugins:
            # The module still needs to be imported
            hidden = set(config.get("plugin.hiddenplugins"))
            for pdata in self.get_reg_importers():
                if pdata.id in hidden:
                    continue
                mod = self.load_plugin(pdata)
                if mod:
                    imp = ImportPlugin(
                        name=pdata.name,
                        description=pdata.description,
                        import_function=getattr(mod, pdata.import_function),
                        extension=pdata.extension,
                        import_analyser=(
                            getattr(mod, pdata.import_analyser, None)
                            if pdata.import_analyser
                            else None
                        ),
                        analysis_unavailable_reason=(
                            pdata.import_analysis_unavailable_reason
                        ),
                    )
                    self.__import_plugins.append(imp)

        return self.__import_plugins

    def get_export_plugins(self) -> list[ExportPlugin]:
        """
        Get the list of export plugins.

        :return: :class:`.ExportPlugin` (a list of ExportPlugin instances)
        """
        if not self.__export_plugins:
            # The modules still need to be imported
            hidden = set(config.get("plugin.hiddenplugins"))
            for pdata in self.get_reg_exporters():
                if pdata.id in hidden:
                    continue
                mod = self.load_plugin(pdata)
                if mod:
                    options = None
                    if pdata.export_options and hasattr(mod, pdata.export_options):
                        options = getattr(mod, pdata.export_options)
                    exp = ExportPlugin(
                        name=pdata.name_accell,
                        description=pdata.description,
                        export_function=getattr(mod, pdata.export_function),
                        extension=pdata.extension,
                        config=(pdata.export_options_title, options),
                    )
                    self.__export_plugins.append(exp)

        return self.__export_plugins

    def get_docgen_plugins(self) -> list[DocGenPlugin]:
        """
        Get the list of docgen plugins.

        :return: :class:`.DocGenPlugin` (a list of DocGenPlugin instances)
        """
        if not self.__docgen_plugins:
            # The modules still need to be imported
            hiddenplugins = set(config.get("plugin.hiddenplugins"))
            for pdata in self.get_reg_docgens():
                if pdata.id in hiddenplugins:
                    continue
                mod = self.load_plugin(pdata)
                if mod:
                    oclass = None
                    if pdata.optionclass:
                        oclass = getattr(mod, pdata.optionclass)
                    dgp = DocGenPlugin(
                        name=pdata.name,
                        description=pdata.description,
                        basedoc=getattr(mod, pdata.docclass),
                        paper=pdata.paper,
                        style=pdata.style,
                        extension=pdata.extension,
                        docoptclass=oclass,
                        basedocname=pdata.docclass,
                    )
                    self.__docgen_plugins.append(dgp)

        return self.__docgen_plugins

    def get_docgen_names(self) -> list[str]:
        """
        Get the list of docgen plugin names.

        :return: a list of :class:`.DocGenPlugin` names
        """
        if not self.__docgen_names:
            hiddenplugins = set(config.get("plugin.hiddenplugins"))
            for pdata in self.get_reg_docgens():
                if pdata.id not in hiddenplugins:
                    self.__docgen_names.append(pdata.docclass)
        return self.__docgen_names

    def register_option(self, option: type[object], guioption: type[object]) -> None:
        """
        Register an external option.

        Register a mapping from option to guioption for an option
        that is not native to Gramps but provided by the plugin writer.
        This should typically be called during initialisation of a
        :class:`.ReportOptions` class.

        :param option:      the option class
        :type option:       class that inherits from gen.plug.menu.Option
        :param guioption:   the gui-option class
        :type guioption:    class that inherits from Gtk.Widget.
        """
        self.__external_opt_dict[option] = guioption
