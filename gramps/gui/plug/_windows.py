#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2011       Paul Franklin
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
import traceback
import os
from html import escape
import subprocess
import threading
import sys
import importlib
from typing import TYPE_CHECKING, Any
import weakref
from copy import deepcopy
from dataclasses import dataclass

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

LOG = logging.getLogger(".gui.plug")

# -------------------------------------------------------------------------
#
# GTK modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import Gdk
from gi.repository import GLib
from gi.repository import Pango
from gi.repository import GObject

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext  # else "nearby" comments are ignored
from ..managedwindow import ManagedWindow
from ..workspace import SectionNotebook
from ..taskstate import TaskDraftContext
from gramps.gen.errors import UnavailableError, WindowActiveError
from gramps.gen.plug import (
    PluginRegister,
    PTYPE_STR,
    load_addon_file,
    AUDIENCETEXT,
    STATUSTEXT,
)
from gramps.gen.plug._pluginreg import VIEW
from ..utils import open_file_with_default_application
from ..pluginmanager import GuiPluginManager
from ..plugindiagnostic import PluginDiagnostic, plugin_identity
from . import tool
from ._guioptions import add_gui_options
from ..dialog import InfoDialog, OkDialog, QuestionDialog2
from ..editors import EditPerson
from ..glade import Glade
from ..listmodel import ListModel, NOSORT, TOGGLE
from gramps.gen.const import (
    URL_WIKISTRING,
    URL_MANUAL_PAGE,
    USER_HOME,
    WIKI_EXTRAPLUGINS_RAWDATA,
    COLON,
)
from gramps.gen.config import config
from ..widgets.progressdialog import LongOpStatus, ProgressMonitor, GtkProgressDialog

from gramps.gen.plug.utils import (
    get_all_addons,
    available_updates,
    version_str_to_tup,
)
from ..display import display_help, display_url
from gramps.gui.widgets import BasicLabel, SimpleButton
from gramps.gen.utils.requirements import Requirements
from gramps.gen.utils.pypi import (
    _pip_available,
    install_package,
    is_frozen,
    resolve_pypi_name,
)
from gramps.gen.const import USER_PLUGINS, LIB_PATH
from gramps.gen.constfunc import win
from gramps.version import major_version

if TYPE_CHECKING:
    from gramps.gen.dbstate import DbState
    from ..displaystate import DisplayState


def _addon_has_newer_version(addon: dict[str, Any]) -> bool:
    """Return whether the catalogue version is newer than the installed one."""
    return "_v" in addon and version_str_to_tup(addon["v"], 3) > version_str_to_tup(
        addon["_v"], 3
    )


def _addon_source_identity(addon: dict[str, Any]) -> tuple[str | None, str]:
    """Identify an add-on within its catalogue origin."""
    return addon.get("_u"), addon["i"]


def _addon_release_identity(addon: dict[str, Any]) -> tuple[Any, ...]:
    """Freeze an offered release without conflating origins or archive versions."""
    return addon.get("_u"), addon["i"], addon.get("v"), addon.get("z")


# -------------------------------------------------------------------------
# AddonPreparationNode
# -------------------------------------------------------------------------
@dataclass(frozen=True, eq=False)
class AddonPreparationNode:
    """A selected archive or exact existing dependency in native execution order."""

    addon: dict[str, Any]
    plugin: Any = None
    signature: tuple[Any, ...] = ()


# -------------------------------------------------------------------------
# AddonActivation
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class AddonActivation:
    """Keep accepted files, registration and current-session activation distinct."""

    registered: bool
    active: bool
    restart: bool
    details: str


def _create_addon_error_dialog(
    parent: Gtk.Window | None, title: str, primary: str, details: str
) -> Gtk.MessageDialog:
    """Build an add-on failure dialog with selectable details."""
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
    )
    dialog.set_markup(escape(primary))
    dialog.format_secondary_text(details)
    dialog.set_title(title)
    for child in dialog.get_message_area().get_children():
        if isinstance(child, Gtk.Label):
            child.set_selectable(True)
    return dialog


def display_message(message):
    """
    A default callback for displaying messages.
    """
    print(message)


RELOAD = 777  # A custom Gtk response_type for the Reload button


# -------------------------------------------------------------------------
#
# GetAddons
#
# -------------------------------------------------------------------------
class GetAddons(threading.Thread):
    """
    A class for retrieving a list of addons as a background task.
    """

    def __init__(self, callback):
        threading.Thread.__init__(self)
        self.callback = callback
        self.addon_list = []
        self.error: Exception | None = None
        self.__pmgr = GuiPluginManager.get_instance()

    def emit_signal(self):
        # Logged here, not in run(): this callback is always dispatched
        # through GLib.idle_add, so it runs on the main thread. Logging
        # (and anything that could reach the root logger's GtkHandler,
        # which shows a GTK window) from the background thread itself
        # would touch GTK off the main thread, which is unsafe. The
        # error is already shown to the user by the addon window's own
        # callback, so this is WARNING, not exception/error, to avoid
        # duplicating that message with the GtkHandler's bug-report
        # dialog.
        if self.error is not None:
            LOG.warning("Unable to retrieve the add-on catalogue", exc_info=self.error)
        self.callback(self.addon_list, self.error)

    def run(self):
        try:
            self.addon_list = self.__get_addon_list()
        except Exception as error:
            self.error = error
        GLib.idle_add(self.emit_signal)

    def __get_addon_list(self):
        return get_all_addons()


# -------------------------------------------------------------------------
#
# ProjectRow
#
# -------------------------------------------------------------------------
class ProjectRow(Gtk.ListBoxRow):
    """
    A class to display an external addons repository.
    """

    def __init__(self, manager, project):
        Gtk.ListBoxRow.__init__(self)
        self.manager = manager
        self.project = project

        hbox = Gtk.Box()
        hbox.set_spacing(12)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.set_spacing(6)

        self.check = Gtk.CheckButton()

        hbox.pack_start(self.check, False, False, 0)
        hbox.pack_start(vbox, True, True, 0)

        self.name = Gtk.Label()
        self.name.set_use_markup(True)
        self.name.set_halign(Gtk.Align.START)
        self.url = Gtk.Label()
        self.url.set_halign(Gtk.Align.START)
        vbox.pack_start(self.name, False, False, 0)
        vbox.pack_start(self.url, False, False, 0)

        self.add(hbox)
        self.show_all()

        self.update()
        self.check.connect("toggled", self.__check_toggled)

    def __check_toggled(self, check):
        self.project[2] = check.get_active()
        projects = [row.project for row in self.manager.project_list]
        config.set("behavior.addons-projects", projects)
        self.manager.refresh()

    def update(self):
        """
        Update the row when the project data has been updated.
        """
        text = self.project[0]
        self.name.set_markup('<span weight="bold">%s</span>' % text)
        self.url.set_text(self.project[1])
        self.check.set_active(self.project[2])


# -------------------------------------------------------------------------
# AddonPreparation
# -------------------------------------------------------------------------
class AddonPreparation:
    """Share native preparation between catalogue rows and retained update batches."""

    dbstate: "DbState"
    uistate: "DisplayState"
    req: Requirements
    _addon_preg: PluginRegister
    _addon_pmgr: GuiPluginManager
    _addon_window_open: bool
    _addon_operation: object | None
    _addon_completed: dict[tuple[str | None, str], tuple[Any, ...]]

    def _current_operation(self, token: object) -> None:
        """Stop further side effects when the native operation owner retires."""
        if not self._addon_window_open or self._addon_operation is not token:
            raise ValueError(_("The Add-on Manager operation has closed."))
        checkpoint = getattr(self, "_addon_checkpoint", None)
        if checkpoint is not None:
            checkpoint()
        if not self._addon_window_open or self._addon_operation is not token:
            raise ValueError(_("The add-on operation owner has closed."))

    def _current_archive(self, addon: dict[str, Any]) -> None:
        """Require the exact still-enabled catalogue reading before acquisition."""
        origin = addon.get("_u")
        enabled = {
            url
            for name, url, active in config.get("behavior.addons-projects")
            if active
        }
        matches = [
            candidate
            for candidate in getattr(self, "_addon_list", [])
            if _addon_source_identity(candidate) == _addon_source_identity(addon)
        ]
        expected = {key: value for key, value in addon.items() if key != "_v"}
        if (
            origin not in enabled
            or len(matches) != 1
            or {key: value for key, value in matches[0].items() if key != "_v"}
            != expected
        ):
            raise ValueError(
                _(
                    "The selected catalogue entry changed or its project is disabled. "
                    "Choose Refresh, review the current entry and use Install or Update."
                )
            )

    def _resolve_addon_plan(
        self, addon: dict[str, Any]
    ) -> tuple[AddonPreparationNode, ...]:
        """Resolve all native ID dependencies without downloading or changing files."""
        ordered: list[AddonPreparationNode] = []
        nodes = {addon["i"]: AddonPreparationNode(deepcopy(addon))}
        complete: set[str] = set()
        path: list[str] = []
        stack = [(addon["i"], False)]
        while stack:
            addon_id, finish = stack.pop()
            if finish:
                path.pop()
                complete.add(addon_id)
                ordered.append(nodes[addon_id])
                continue
            if addon_id in complete:
                continue
            if addon_id in path:
                raise ValueError(
                    _("Add-on dependency cycle: %s")
                    % " → ".join(path[path.index(addon_id) :] + [addon_id])
                )
            node = nodes[addon_id]
            dependencies = node.addon.get("do", [])
            if not isinstance(dependencies, list) or any(
                not isinstance(dependency, str) or not dependency
                for dependency in dependencies
            ):
                raise ValueError(_("Invalid dependency list for '%s'.") % addon_id)
            path.append(addon_id)
            stack.append((addon_id, True))
            for dependency in reversed(dependencies):
                if dependency not in nodes:
                    selected = getattr(self, "_addon_selected_catalogue", {}).get(
                        dependency
                    )
                    plugin = self._addon_preg.get_plugin(dependency)
                    if selected is not None:
                        nodes[dependency] = AddonPreparationNode(deepcopy(selected))
                    elif plugin is not None:
                        metadata = deepcopy(
                            {
                                "i": plugin.id,
                                "n": plugin.name,
                                "v": plugin.version,
                                "t": plugin.ptype,
                                "do": plugin.depends_on,
                                "rm": plugin.requires_mod,
                                "rg": plugin.requires_gi,
                                "re": plugin.requires_exe,
                            }
                        )
                        nodes[dependency] = AddonPreparationNode(
                            metadata, plugin, plugin_identity(plugin)
                        )
                    else:
                        candidate = self.find_addon(dependency, node.addon)
                        if candidate is None:
                            raise ValueError(
                                _(
                                    "Required add-on '%(dependency)s' for '%(addon)s' "
                                    "was not found in enabled catalogues. Review "
                                    "Projects, choose Refresh and explicitly retry."
                                )
                                % {"dependency": dependency, "addon": addon_id}
                            )
                        nodes[dependency] = AddonPreparationNode(deepcopy(candidate))
                stack.append((dependency, False))
        return tuple(ordered)

    def _unmet_requirements(
        self, addon: dict[str, Any], allow_modules: bool
    ) -> list[str]:
        """Describe missing external requirements and disallowed Python installs."""
        missing = []
        for module in addon.get("rg", []):
            if not self.req.check_gi(module):
                missing.append(_("GObject introspection module: %s") % " ".join(module))
        for executable in addon.get("re", []):
            if not self.req.check_exe(executable):
                missing.append(_("External program: %s") % executable)
        if not allow_modules:
            for module in self.req.install(addon):
                missing.append(_("Python module: %s") % module)
        return missing

    def _prepare_python_modules(
        self, addon: dict[str, Any], token: object, report: list[str]
    ) -> None:
        """Prepare missing modules only while the owner and preference allow it."""
        for package in self.req.install(addon):
            self._current_operation(token)
            if not config.get("behavior.addons-allow-install"):
                raise ValueError(
                    _(
                        "Installing required Python modules is disabled in Settings. "
                        "The missing module is '%s'."
                    )
                    % package
                )
            pypi_name = resolve_pypi_name(package)
            report.append(
                _("Installing Python module %(module)s for %(addon)s.")
                % {
                    "module": pypi_name,
                    "addon": addon["n"],
                }
            )
            if is_frozen() or not _pip_available():
                install_package(pypi_name, LIB_PATH)
            else:
                subprocess.check_output(
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "--target",
                        LIB_PATH,
                        pypi_name,
                    ],
                    stderr=subprocess.STDOUT,
                )
            importlib.invalidate_caches()
            self._current_operation(token)
            if not self.req.check_mod(package):
                raise ValueError(
                    _(
                        "Python module '%s' is still unavailable after installation. "
                        "Review its external-library requirements before retrying."
                    )
                    % package
                )
            report.append(_("Python module available: %s") % package)

    def _cached_addon(self, plugin: Any, loaded: tuple[Any, ...]) -> bool:
        """Recognise the native manager's ID, filename and Python module caches."""
        return (
            self._addon_pmgr.is_loaded(plugin.id)
            or any(filename == plugin.fname for filename, module, previous in loaded)
            or plugin.mod_name in sys.modules
        )

    def _addon_load_diagnostics(self, addon_id: str) -> str:
        """Freeze all local failures belonging to this requested native ID."""
        return "\n\n".join(
            PluginDiagnostic.capture(
                "load-failure",
                filename,
                plugin,
                failure=failure,
                occurrence=entry,
            ).details
            for entry in self._addon_pmgr.get_fail_list()
            for filename, failure, plugin in (entry,)
            if plugin.id == addon_id
        )

    def register_installed_addon(
        self,
        addon: dict[str, Any],
        directories: tuple[str, ...],
        loaded: tuple[Any, ...],
        dependency_restart: bool = False,
    ) -> AddonActivation:
        """Rescan only extracted directories, verify metadata and activate fresh code."""
        issues_start = len(self._addon_preg.get_registration_issues())
        for directory in directories:
            self._addon_pmgr.reg_plugin_dir(
                directory, self.dbstate, self.uistate, load_ids=set()
            )
        plugin = self._addon_preg.get_plugin(addon["i"])
        issues = self._addon_preg.get_registration_issues()[issues_start:]
        decisions = "\n\n".join(
            PluginDiagnostic.registration(issue).details
            for issue in issues
            if issue.plugin is None or issue.plugin.id == addon["i"]
        )
        if (
            plugin is None
            or plugin.directory not in directories
            or ("v" in addon and plugin.version != addon["v"])
            or ("t" in addon and plugin.ptype != addon["t"])
        ):
            return AddonActivation(
                False,
                False,
                False,
                _(
                    "Files were extracted, but the selected add-on ID, type and version "
                    "were not accepted from those directories. Review Plugin status "
                    "registration decisions and the project's target version."
                )
                + ("\n\n" + decisions if decisions else ""),
            )
        # Archive requirements may differ from catalogue metadata. Refuse to
        # activate an unprepared dependency rather than silently importing it.
        declared = set(addon.get("do", []))
        if not set(plugin.depends_on).issubset(declared):
            return AddonActivation(
                True,
                False,
                False,
                _(
                    "The archive declares dependencies missing from its catalogue "
                    "entry. Refresh the catalogue and review its requirements "
                    "before explicitly retrying."
                ),
            )
        if dependency_restart or self._cached_addon(plugin, loaded):
            self._addon_pmgr.mark_restart_required(plugin.id)
            return AddonActivation(
                True,
                False,
                True,
                _(
                    "Files installed and registration accepted. Restart Trace My "
                    "Family Tree before using this version; current-session code "
                    "or one of its dependencies is already cached."
                ),
            )
        try:
            self._addon_pmgr.reg_plugins(
                directories[0],
                self.dbstate,
                self.uistate,
                load_on_reg=True,
                load_ids={plugin.id},
            )
            module = self._addon_pmgr.load_plugin(plugin)
        except Exception as error:
            if self._addon_pmgr.is_loaded(plugin.id):
                self._addon_pmgr.mark_restart_required(plugin.id)
            diagnostics = self._addon_load_diagnostics(plugin.id)
            return AddonActivation(
                True,
                False,
                False,
                _("Registration accepted; activation failed: %s") % str(error)
                + ("\n\n" + diagnostics if diagnostics else ""),
            )
        if module is None:
            diagnostics = self._addon_load_diagnostics(plugin.id)
            return AddonActivation(
                True,
                False,
                False,
                _("Registration accepted, but the add-on module did not load.")
                + ("\n\n" + diagnostics if diagnostics else ""),
            )
        if plugin.ptype == VIEW:
            self._addon_pmgr.mark_restart_required(plugin.id)
            return AddonActivation(
                True,
                True,
                True,
                _(
                    "Files installed, registration accepted and module loaded. "
                    "Restart Gramps to make this View available."
                ),
            )
        return AddonActivation(
            True,
            True,
            False,
            _(
                "Files installed, registration accepted and module loaded in this session."
            ),
        )

    def find_addon(
        self,
        addon_id: str,
        requester: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Prefer one same-origin dependency and refuse ambiguous native IDs."""
        matches = [
            addon
            for addon in getattr(self, "_addon_list", [])
            if addon["i"] == addon_id
        ]
        if requester is not None and requester.get("_u") is not None:
            same_origin = [
                addon for addon in matches if addon.get("_u") == requester["_u"]
            ]
            if same_origin:
                matches = same_origin
        if len(matches) > 1:
            raise ValueError(
                _(
                    "Required add-on '%s' has ambiguous catalogue entries. Review "
                    "enabled Projects, choose Refresh and explicitly retry."
                )
                % addon_id
                + "\n\n"
                + "\n".join(
                    str(addon.get("_p", "")) + ": " + str(addon.get("_u", ""))
                    for addon in matches
                )
            )
        return matches[0] if matches else None

    def execute_addon(
        self, addon: dict[str, Any], token: object, report: list[str]
    ) -> None:
        """Run the shared full dependency pipeline for one exact selected entry."""
        self._addon_stage = _("Resolving dependencies")
        self._addon_files_attempted = False
        self._addon_current_id = addon["i"]
        restart_ids = set(self._addon_pmgr.get_restart_required_ids())
        self._current_archive(addon)
        plan = self._resolve_addon_plan(addon)
        report.append(
            _("Dependency order: %s") % " → ".join(node.addon["i"] for node in plan)
        )
        self._addon_stage = _("Checking requirements")
        for node in plan:
            self._current_operation(token)
            self._addon_current_id = node.addon["i"]
            if node.plugin is None:
                self._current_archive(node.addon)
            missing = self._unmet_requirements(
                node.addon, bool(config.get("behavior.addons-allow-install"))
            )
            if missing:
                raise ValueError(
                    _("Unmet requirements for '%s':") % node.addon["n"]
                    + "\n"
                    + "\n".join(missing)
                    + "\n\n"
                    + _(
                        "External programs and GObject libraries require separate "
                        "system preparation. Python-module installation follows "
                        "the setting in Add-on Manager. Resolve these requirements "
                        "before explicitly retrying."
                    )
                )
        for node in plan:
            self._current_operation(token)
            current = node.addon
            self._addon_current_id = current["i"]
            completed = (
                getattr(self, "_addon_completed", {}).get(
                    _addon_source_identity(current)
                )
                if node.plugin is None
                else None
            )
            if (
                completed is not None
                and all(
                    completed[0].get(field) == current.get(field)
                    for field in ("v", "z")
                )
                and (
                    self._addon_preg.get_plugin(current["i"]) is completed[3]
                    and plugin_identity(completed[3]) == completed[4]
                )
            ):
                report.append(
                    _("Completed dependency step retained: %s") % current["n"]
                )
                if completed[1].restart:
                    restart_ids.add(current["i"])
                continue
            node_start = len(report)
            self._addon_stage = _("Preparing requirements for %s") % current["n"]
            self._prepare_python_modules(current, token, report)
            if self._unmet_requirements(current, allow_modules=False):
                raise ValueError(
                    _("Requirements remain unavailable for '%s'.") % current["n"]
                )
            dependency_restart = any(
                dependency in restart_ids for dependency in current.get("do", [])
            )
            if node.plugin is not None:
                plugin = self._addon_preg.get_plugin(current["i"])
                if (
                    plugin is not node.plugin
                    or plugin_identity(plugin) != node.signature
                ):
                    raise ValueError(
                        _("The registered dependency '%s' changed.") % current["i"]
                    )
                self._addon_stage = _("Loading registered dependency %s") % current["n"]
                loaded = tuple(self._addon_pmgr.get_success_list())
                stale_loaded = any(
                    previous.id == plugin.id and previous is not plugin
                    for filename, module, previous in loaded
                )
                if dependency_restart or stale_loaded or plugin.id in restart_ids:
                    self._addon_pmgr.mark_restart_required(plugin.id)
                    restart_ids.add(plugin.id)
                    report.append(
                        _("Registered dependency requires restart: %s") % current["n"]
                    )
                elif self._addon_pmgr.load_plugin(plugin) is None:
                    raise ValueError(
                        _("Registered dependency did not load: %s") % current["n"]
                        + "\n\n"
                        + self._addon_load_diagnostics(plugin.id)
                    )
                else:
                    report.append(
                        _("Registered dependency available: %s") % current["n"]
                    )
                continue
            self._current_archive(current)
            self._addon_stage = _("Downloading and extracting %s") % current["n"]
            loaded = tuple(self._addon_pmgr.get_success_list())
            directories: list[str] = []
            self._addon_files_attempted = True
            path = current["_u"] + "/download/" + current["z"]
            if not load_addon_file(
                path, callback=report.append, installed_directories=directories
            ):
                raise ValueError(_("The add-on archive could not be installed."))
            report.append(_("Files extracted for %s.") % current["n"])
            self._current_operation(token)
            self._addon_stage = _("Registering and activating %s") % current["n"]
            outcome = self.register_installed_addon(
                current, tuple(directories), loaded, dependency_restart
            )
            report.append(current["n"] + ": " + outcome.details)
            if not outcome.registered or not (outcome.active or outcome.restart):
                raise ValueError(_("This add-on has not become available."))
            if outcome.restart:
                restart_ids.add(current["i"])
            self._addon_completed[_addon_source_identity(current)] = (
                deepcopy(current),
                outcome,
                "\n\n".join(report[node_start:]),
                self._addon_preg.get_plugin(current["i"]),
                plugin_identity(self._addon_preg.get_plugin(current["i"])),
            )
        report.append(
            _("Operation finished; restart required.")
            if addon["i"] in restart_ids
            else _("Operation finished; selected module loaded.")
        )


# -------------------------------------------------------------------------
#
# AddonRow
#
# -------------------------------------------------------------------------
class AddonRow(Gtk.ListBoxRow):
    """
    A class representing an addon in the Addon Manager.
    """

    def __init__(self, manager, addon, req, window):
        Gtk.ListBoxRow.__init__(self)
        self.manager = manager
        self.addon = addon
        self.req = req
        self.window = window

        context = self.get_style_context()
        context.add_class("addon-row")

        self.vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.vbox.set_spacing(6)
        self.__build_gui(self.vbox, self.addon, self.req)
        self.add(self.vbox)
        self.show_all()

    def __build_gui(self, vbox, addon, req):
        """
        Build the GUI for this addon row.
        """
        for child in vbox.get_children():
            vbox.remove(child)

        text = escape(addon["n"])
        title = Gtk.Label()
        title.set_text('<span size="larger" weight="bold">%s</span>' % text)
        title.set_use_markup(True)
        title.set_halign(Gtk.Align.CENTER)
        vbox.pack_start(title, False, False, 0)

        hbox = Gtk.Box()
        hbox.set_spacing(6)
        lozenge = self.__create_lozenge(_("Project"), addon["_p"])
        hbox.pack_start(lozenge, False, False, 0)
        lozenge = self.__create_lozenge(_("Type"), PTYPE_STR[addon["t"]])
        hbox.pack_start(lozenge, False, False, 0)
        lozenge = self.__create_lozenge(_("Audience"), AUDIENCETEXT[addon["a"]])
        hbox.pack_start(lozenge, False, False, 0)
        lozenge = self.__create_lozenge(_("Status"), STATUSTEXT[addon["s"]])
        hbox.pack_start(lozenge, False, False, 0)
        lozenge = self.__create_lozenge(_("Version"), addon["v"])
        hbox.pack_start(lozenge, False, False, 0)
        if "_v" in addon:
            lozenge = self.__create_lozenge(_("Installed version"), addon["_v"])
            hbox.pack_end(lozenge, False, False, 0)

        vbox.pack_start(hbox, False, False, 0)

        text = addon["d"]
        descr = Gtk.Label()
        descr.set_text(text)
        descr.set_halign(Gtk.Align.START)
        descr.set_hexpand(False)
        descr.set_line_wrap(True)
        descr.set_line_wrap_mode(Pango.WrapMode.WORD)
        vbox.pack_start(descr, False, False, 0)

        bb = Gtk.Box()
        bb.set_spacing(6)

        if "_v" not in addon and req.check_addon(addon, install=True):
            b1 = Gtk.Button(label=_("Install"))
            b1.set_label(_("Install"))
            b1.connect("clicked", self.cb_install, addon)
            bb.pack_end(b1, False, False, 0)

        if addon["h"]:
            b2 = Gtk.Button(label=_("Wiki"))
            b2.connect("clicked", self.__on_wiki_clicked, addon["h"])
            bb.pack_start(b2, False, False, 0)

        if not req.check_addon(addon) or addon.get("rm"):
            b3 = Gtk.Button(label=_("Requires"))
            b3.connect("clicked", self.__on_requires_clicked, addon)
            bb.pack_start(b3, False, False, 0)

        if _addon_has_newer_version(addon):
            b4 = Gtk.Button(label=_("Update"))
            b4.connect("clicked", self.cb_update, addon)
            bb.pack_end(b4, False, False, 0)

        self.retry = Gtk.Button(label=_("Retry"))
        self.retry.set_no_show_all(True)
        self.retry.connect("clicked", self.cb_retry, addon)
        bb.pack_end(self.retry, False, False, 0)
        self.update_recovery()

        vbox.pack_start(bb, False, False, 0)
        vbox.show_all()

    def cb_install(self, button: Gtk.Button, addon: dict[str, Any]) -> None:
        """Run the shared explicit preparation and installation workflow."""
        self.manager.run_addon_operation(addon, update=False)

    def cb_retry(self, button: Gtk.Button, addon: dict[str, Any]) -> None:
        """Retry this exact catalogue operation only after a new user action."""
        attempt = self.manager._addon_recovery.get(_addon_source_identity(addon))
        if attempt is not None:
            captured, update = attempt
            self.manager.run_addon_operation(captured, update)

    def update_recovery(self) -> None:
        """Keep an explicit Retry action available after a partial registration."""
        self.retry.set_visible(
            _addon_source_identity(self.addon) in self.manager._addon_recovery
        )

    def __on_wiki_clicked(self, button, url):
        """
        Display the wiki page for the addon.
        """
        if url.startswith(("http://", "https://")):
            display_url(url)
        else:
            display_help(url)

    def __on_requires_clicked(self, button, addon):
        """
        Display the requirements for the addon.
        """
        InfoDialog(_("Requirements"), self.req.info(addon), parent=self.window)

    def cb_update(self, button: Gtk.Button, addon: dict[str, Any]) -> None:
        """Prepare all requirements before the selected update's archive changes."""
        self.manager.run_addon_operation(addon, update=True)

    def __create_lozenge(self, description, text):
        """
        Create a lozenge shaped label to display addon information.
        """
        label = Gtk.Label()
        label.set_tooltip_text(description)
        context = label.get_style_context()
        context.add_class("lozenge")
        label.set_text(text)
        label.set_margin_start(6)
        return label


# -------------------------------------------------------------------------
#
# AddonManager
#
# -------------------------------------------------------------------------
class AddonManager(ManagedWindow, AddonPreparation):
    """
    A class to allow the user to easily select addons to install.
    """

    def _create_search_control(self) -> Gtk.Box:
        """Build the visibly labelled, mnemonic add-on search control."""
        self.search = Gtk.Entry()
        self.search.set_icon_from_icon_name(
            Gtk.EntryIconPosition.SECONDARY, "system-search"
        )
        self.search.connect("changed", self.__combo_changed)
        self.search_label = Gtk.Label(label=_("_Search add-ons:"))
        self.search_label.set_use_underline(True)
        self.search_label.set_mnemonic_widget(self.search)
        self.search.get_accessible().set_name(_("Search add-ons"))
        row = Gtk.Box(spacing=6)
        row.pack_start(self.search_label, False, False, 0)
        row.pack_start(self.search, True, True, 0)
        return row

    def _set_filter_accessible_names(self) -> None:
        """Give each add-on filter a stable purpose beyond its current value."""
        for widget, name in (
            (self.addon_combo, _("Installation state")),
            (self.project_combo, _("Project")),
            (self.type_combo, _("Add-on type")),
            (self.audience_combo, _("Audience")),
            (self.status_combo, _("Development status")),
        ):
            widget.get_accessible().set_name(name)

    def __init__(self, dbstate, uistate, track):
        self.dbstate = dbstate
        self.title = _("Addon Manager")
        ManagedWindow.__init__(self, uistate, [], self)

        self.__pmgr = GuiPluginManager.get_instance()
        self.__preg = PluginRegister.get_instance()
        self._addon_pmgr = self.__pmgr
        self._addon_preg = self.__preg
        dialog = Gtk.Dialog(
            title="", transient_for=uistate.window, destroy_with_parent=True
        )
        dialog.add_button(_("Refresh"), RELOAD)
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        dialog.add_button(_("_Help"), Gtk.ResponseType.HELP)
        self.set_window(dialog, None, self.title)
        self._addon_window_open = True
        self._addon_refresh_request = None
        self._addon_list: list[dict[str, Any]] = []
        self._addon_operation: object | None = None
        self._addon_completed: dict[tuple[str | None, str], tuple[Any, ...]] = {}
        self._addon_recovery: dict[
            tuple[str | None, str], tuple[dict[str, Any], bool]
        ] = {}
        self._addon_attempt: tuple[dict[str, Any], bool] | None = None

        self.req = Requirements()

        self.setup_configs("interface.addonmanager", 750, 400)
        self.window.connect("response", self.__on_dialog_button)
        self.window.connect("destroy", self.__on_window_destroyed)

        book = Gtk.Notebook()
        SectionNotebook(book)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.set_spacing(6)
        vbox.set_margin_start(6)
        vbox.set_margin_end(6)
        vbox.set_margin_top(6)
        vbox.set_margin_bottom(6)

        vbox.pack_start(self._create_search_control(), False, False, 0)
        self.catalogue_status = Gtk.Label()
        self.catalogue_status.set_halign(Gtk.Align.START)
        self.catalogue_status.set_selectable(True)
        self.catalogue_status.set_line_wrap(True)
        vbox.pack_start(self.catalogue_status, False, False, 0)

        hbox = Gtk.Box()
        hbox.set_spacing(6)
        self.lb = Gtk.ListBox()
        self.lb.set_activate_on_single_click(False)

        label = Gtk.Label(label=_("Filters") + COLON)
        label.set_margin_end(12)
        hbox.pack_start(label, False, False, 0)

        self.addon_combo = Gtk.ComboBoxText()
        self.addon_combo.set_entry_text_column(0)
        self.addon_combo.append_text(_("All addons"))
        self.addon_combo.append_text(_("Not installed"))
        self.addon_combo.append_text(_("Installed"))
        self.addon_combo.append_text(_("Updates"))
        self.addon_combo.set_active(0)
        self.addon_combo.connect("changed", self.__combo_changed)
        hbox.pack_start(self.addon_combo, False, False, 0)

        self.projects = config.get("behavior.addons-projects")
        self.project_combo = Gtk.ComboBoxText()
        self.project_combo.set_entry_text_column(0)
        self.project_combo.connect("changed", self.__combo_changed)
        hbox.pack_start(self.project_combo, False, False, 0)

        type_store = Gtk.ListStore(int, str)
        type_store.append([-1, _("All types")])
        entries = list(PTYPE_STR.items())
        for entry in sorted(entries, key=lambda item: item[1]):
            type_store.append(entry)
        self.type_combo = self.__create_filter_combo(type_store, 0)
        hbox.pack_start(self.type_combo, False, False, 0)

        audience_store = Gtk.ListStore(int, str)
        audience_store.append([-1, _("All audiences")])
        for key, value in AUDIENCETEXT.items():
            audience_store.append([key, value])
        self.audience_combo = self.__create_filter_combo(audience_store, 1)
        hbox.pack_start(self.audience_combo, False, False, 0)

        status_store = Gtk.ListStore(int, str)
        status_store.append([-1, _("All statuses")])
        entries = list(STATUSTEXT.items())
        for entry in sorted(entries, reverse=True):
            status_store.append(entry)
        self.status_combo = self.__create_filter_combo(status_store, 1)
        hbox.pack_start(self.status_combo, False, False, 0)
        self._set_filter_accessible_names()

        clear = Gtk.Button.new_from_icon_name("edit-clear", Gtk.IconSize.BUTTON)
        clear.set_tooltip_text(_("Reset addon filters to defaults"))
        clear.connect("clicked", self.__clear_filters)
        hbox.pack_start(clear, False, False, 0)

        vbox.pack_start(hbox, False, False, 0)

        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(self.lb)
        vbox.pack_start(sw, True, True, 0)
        self.scroller = sw

        self.operation_details = Gtk.TextView()
        self.operation_details.set_editable(False)
        self.operation_details.set_cursor_visible(True)
        self.operation_details.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.operation_details.get_accessible().set_name(_("Add-on operation details"))
        details_scroll = Gtk.ScrolledWindow()
        details_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        details_scroll.set_min_content_height(120)
        details_scroll.add(self.operation_details)
        self.operation_expander = Gtk.Expander(label=_("Last installation or update"))
        details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        details_box.pack_start(details_scroll, True, True, 0)
        self.operation_retry = Gtk.Button(label=_("Retry last operation"))
        self.operation_retry.set_sensitive(False)
        self.operation_retry.connect("clicked", self.cb_retry_operation)
        details_box.pack_start(self.operation_retry, False, False, 0)
        self.operation_expander.add(details_box)
        vbox.pack_start(self.operation_expander, False, False, 0)

        book.append_page(vbox, Gtk.Label(label=_("Addons")))

        grid = self.create_settings_panel()
        book.append_page(grid, Gtk.Label(label=_("Settings")))

        grid = self.create_projects_panel()
        book.append_page(grid, Gtk.Label(label=_("Projects")))

        for project in self.projects:
            self.project_list.add(ProjectRow(self, project))
        self.update_project_list()

        self.window.get_content_area().pack_start(book, True, True, 0)

        self.lb.set_sort_func(self.__sort_func)
        self.lb.set_filter_func(self.cb_filter_addon)

        self.show()

        self.refresh()

    def help(self):
        """
        Display the Addon Manager help page.
        """
        display_help(
            URL_MANUAL_PAGE + "_-_Navigation",
            "Using_the_Addon_Manager...",
        )

    def __create_filter_combo(self, store, default):
        """
        Create a ComboBox for filters.
        """
        combo = Gtk.ComboBox()
        combo.set_model(store)
        combo.set_entry_text_column(1)
        combo.connect("changed", self.__combo_changed)
        combo.set_active(default)
        renderer_text = Gtk.CellRendererText()
        combo.pack_start(renderer_text, True)
        combo.add_attribute(renderer_text, "text", 1)
        return combo

    def update_project_list(self):
        """
        Update the project list after it has been changed.
        """
        self.projects = [row.project for row in self.project_list]
        config.set("behavior.addons-projects", self.projects)

        self.project_combo.remove_all()
        self.project_combo.append_text(_("All projects"))
        for project in self.projects:
            self.project_combo.append_text(project[0])
        self.project_combo.set_active(0)

    def refresh(self):
        """
        Refresh the addons list.
        """
        if self._addon_operation is not None or not self._addon_window_open:
            return
        request_id = object()
        self._addon_refresh_request = request_id
        self.catalogue_status.set_text(
            _("Loading catalogue… The previous complete reading remains available.")
        )

        def load_current_request(addon_list, error):
            if self._addon_window_open and request_id is self._addon_refresh_request:
                self._addon_refresh_request = None
                view_state = self.__capture_addon_view_state()
                if self.load_addons(addon_list, error):
                    self.__restore_addon_view_state(view_state)

        thread = GetAddons(load_current_request)
        thread.start()

    def __capture_addon_view_state(self):
        """Capture transient selection and scroll position before refresh."""
        selected_row = self.lb.get_selected_row()
        selected_identity = (
            _addon_source_identity(selected_row.addon) if selected_row else None
        )
        adjustment = self.scroller.get_vadjustment()
        return selected_identity, adjustment.get_value()

    def __restore_addon_view_state(self, view_state):
        """Restore a unique visible add-on selection without changing focus."""
        selected_identity, scroll_value = view_state
        if selected_identity is not None:
            matching_rows = [
                row
                for row in self.lb.get_children()
                if _addon_source_identity(row.addon) == selected_identity
                and row.get_child_visible()
            ]
            if len(matching_rows) == 1:
                self.lb.select_row(matching_rows[0])
        adjustment = self.scroller.get_vadjustment()
        lower = adjustment.get_lower()
        upper = adjustment.get_upper() - adjustment.get_page_size()
        adjustment.set_value(min(max(scroll_value, lower), max(upper, lower)))

    def __on_window_destroyed(self, window):
        """Ignore catalogue results after the manager window closes."""
        self._addon_window_open = False
        self._addon_refresh_request = None
        self._addon_operation = None
        self._addon_attempt = None
        self._addon_recovery.clear()
        self._addon_completed.clear()
        self.operation_details.get_buffer().set_text("")

    def cb_retry_operation(self, button: Gtk.Button) -> None:
        """Repeat the retained failed selection after an explicit user request."""
        if self._addon_attempt is not None:
            addon, update = self._addon_attempt
            self.run_addon_operation(addon, update)

    def run_addon_operation(self, addon: dict[str, Any], update: bool) -> None:
        """Prepare the full graph and retain each completed or failed native stage."""
        if self._addon_operation is not None or not self._addon_window_open:
            return
        token = object()
        self._addon_operation = token
        self._addon_refresh_request = None
        captured = deepcopy(addon)
        identity = _addon_source_identity(captured)
        if identity not in self._addon_recovery:
            self._addon_completed.clear()
        self._addon_attempt = (captured, update)
        action = _("Update") if update else _("Install")
        report = [
            _("%(action)s: %(name)s (%(id)s), version %(version)s")
            % {
                "action": action,
                "name": captured["n"],
                "id": captured["i"],
                "version": captured["v"],
            }
        ]
        self._addon_stage = _("Resolving dependencies")
        failed = False
        self._addon_files_attempted = False
        self.lb.set_sensitive(False)
        self.operation_retry.set_sensitive(False)
        try:
            self.execute_addon(captured, token, report)
            self._addon_recovery.pop(identity, None)
            self._addon_attempt = None
        except Exception as error:
            failed = True
            self._addon_recovery[identity] = (captured, update)
            report.extend(("", _("Stopped at: %s") % self._addon_stage, str(error)))
            if isinstance(error, subprocess.CalledProcessError) and error.output:
                output = error.output
                report.append(
                    output.decode(errors="replace")
                    if isinstance(output, bytes)
                    else str(output)
                )
            report.append(
                _(
                    "Completed dependency and module steps are retained. Some files "
                    "may already have changed; this operation does not roll them back. "
                    "Review the details, resolve the cause and explicitly choose Retry."
                )
            )
        finally:
            if self._addon_window_open and self._addon_operation is token:
                self._addon_operation = None
                self.lb.set_sensitive(True)
                self.operation_details.get_buffer().set_text("\n\n".join(report))
                self.operation_expander.set_expanded(True)
                self.operation_retry.set_sensitive(failed)
                # Preserve recovery controls even if the freshly accepted version
                # removes the catalogue's ordinary Update button.
                for row in self.lb.get_children():
                    row.update_recovery()
        if not self._addon_window_open:
            return
        if self._addon_files_attempted:
            try:
                self.__pmgr.emit("plugins-reloaded")
            except Exception as error:
                report.append(
                    _("Files changed; interface notification failed: %s") % str(error)
                )
                self.operation_details.get_buffer().set_text("\n\n".join(report))
            self.refresh()
        if failed:
            dialog = _create_addon_error_dialog(
                self.window,
                _("Add-on operation stopped"),
                _("Could not complete %(action)s for '%(addon)s'.")
                % {
                    "action": action,
                    "addon": captured["n"],
                },
                _("Stopped at: %s") % self._addon_stage
                + "\n\n"
                + _(
                    "Complete local details, completed dependency steps and "
                    "recovery instructions remain in Last installation or update."
                ),
            )
            dialog.run()
            dialog.destroy()
            if self._addon_window_open:
                self.operation_retry.grab_focus()

    def update_addon(self, addon_id: str) -> bool:
        """Retain the legacy registration route without claiming cached updates active."""
        pdata = self.__preg.get_plugin(addon_id)
        if pdata is None:
            return False
        loaded = tuple(self.__pmgr.get_success_list())
        self.__pmgr.reg_plugin_dir(
            pdata.directory, self.dbstate, self.uistate, load_ids=set()
        )
        pdata = self.__preg.get_plugin(addon_id)
        if pdata is None:
            return False
        if self._cached_addon(pdata, loaded):
            self.__pmgr.mark_restart_required(pdata.id)
            return False
        self.__pmgr.reg_plugins(
            pdata.directory,
            self.dbstate,
            self.uistate,
            load_on_reg=True,
            load_ids={addon_id},
        )
        return self.__pmgr.load_plugin(pdata) is not None

    def install_addon(self, addon_id: str) -> bool:
        """
        Register and load the given addon, returning whether it succeeded.
        """
        self.__pmgr.reg_plugins(
            USER_PLUGINS, self.dbstate, self.uistate, load_on_reg=True
        )
        pdata = self.__preg.get_plugin(addon_id)
        if pdata is None:
            # Mantis 13736: the bare "addon will be unavailable" message
            # gave the user no actionable signal. The most common cause
            # (especially on a 5.x -> 6.x upgrade that carried addons-
            # projects over via gramps.ini [behavior]) is a target-version
            # mismatch: the addon was built against an older Gramps and
            # the registry's valid_plugin_version check rejected it.
            # Name the addon and point at the Projects panel so the user
            # has somewhere to look.
            OkDialog(
                _("Addon Registration Failed"),
                _(
                    "The addon '%(addon_id)s' could not be registered and "
                    "will be unavailable in your current configuration.\n\n"
                    "This commonly happens when the addon's project (under "
                    "Edit → Preferences → Addon Manager → "
                    "Projects) targets a different Gramps version. Check "
                    "that the project URL matches Gramps %(major_version)s."
                )
                % {"addon_id": addon_id, "major_version": major_version},
                parent=self.window,
            )
            return False
        if self.__pmgr.load_plugin(pdata) is None:
            return False
        self.__pmgr.emit("plugins-reloaded")
        return True

    def build_menu_names(self, obj):
        return (self.title, self.title)

    def __placeholder(self, text):
        """
        A placeholder label if no addons are listed.
        """
        label = Gtk.Label(label='<span size="larger" weight="bold">%s</span>' % text)
        label.set_use_markup(True)
        label.show()
        self._placeholder = label
        self.lb.set_placeholder(label)

    def load_addons(
        self,
        addon_list: list[dict[str, Any]],
        error: Exception | None = None,
    ) -> bool:
        """Stage a complete catalogue and preserve the previous reading on failure."""
        if error is None:
            try:
                staged = [
                    AddonRow(self, addon, self.req, self.window) for addon in addon_list
                ]
            except Exception as failure:
                error = failure
        if error is not None:
            diagnostic = str(error).strip()
            if not diagnostic:
                diagnostic = _("No additional details were provided.")
            message = (
                _("Could not load add-on catalogue.")
                + "\n\n"
                + _("Details: %s") % diagnostic
                + "\n\n"
                + _("Choose Refresh to try again.")
            )
            self.catalogue_status.set_text(
                message
                + "\n\n"
                + _("The previous complete catalogue and selection remain available.")
            )
            return False
        for row in self.lb.get_children():
            self.lb.remove(row)
        self._addon_list = addon_list
        for row in staged:
            self.lb.add(row)
        self.catalogue_status.set_text(_("Catalogue reading updated."))
        self.__placeholder(_("No matching addons found."))
        return True

    def __clear_filters(self, combo):
        """
        Reset the filters back to their defaults.
        """
        self.search.set_text("")
        self.type_combo.set_active(0)
        self.addon_combo.set_active(0)
        self.project_combo.set_active(0)
        self.audience_combo.set_active(1)
        self.status_combo.set_active(1)

    def __combo_changed(self, combo):
        """
        Called when a filter is changed.
        """
        self.lb.invalidate_filter()

    def __sort_func(self, row1, row2):
        """
        Sort the addons by name.
        """
        value1 = row1.addon["n"]
        value2 = row2.addon["n"]
        if value1 > value2:
            return 1
        elif value1 < value2:
            return -1
        else:
            return 0

    def cb_filter_addon(self, row: Gtk.ListBoxRow) -> bool:
        """
        Filter the addons list according to the user selection.
        """
        search_text = self.search.get_text()
        addon_text = self.addon_combo.get_active_text()
        project_text = self.project_combo.get_active_text()
        type_iter = self.type_combo.get_active_iter()
        audience_iter = self.audience_combo.get_active_iter()
        status_iter = self.status_combo.get_active_iter()

        if addon_text == _("Not installed"):
            if "_v" in row.addon:
                return False
        if addon_text == _("Installed"):
            if "_v" not in row.addon:
                return False
        if addon_text == _("Updates"):
            if not _addon_has_newer_version(row.addon):
                return False
        if project_text != _("All projects"):
            if row.addon["_p"] != project_text:
                return False
        model = self.type_combo.get_model()
        value = model.get_value(type_iter, 0)
        if value != -1 and row.addon["t"] != value:
            return False
        model = self.audience_combo.get_model()
        value = model.get_value(audience_iter, 0)
        if value != -1 and row.addon["a"] != value:
            return False
        model = self.status_combo.get_model()
        value = model.get_value(status_iter, 0)
        if value != -1 and row.addon["s"] != value:
            return False
        if search_text:
            search_text = search_text.lower()
            if (
                search_text not in row.addon["n"].lower()
                and search_text not in row.addon["d"].lower()
                and search_text not in row.addon["i"].lower()
            ):
                return False
        return True

    def __on_dialog_button(self, dialog, response_id):
        """
        Handle a main dialog button click.
        """
        if response_id == Gtk.ResponseType.CLOSE:
            self.close(dialog)
        elif response_id == RELOAD:
            self.refresh()
        elif response_id == Gtk.ResponseType.HELP:
            self.help()

    def create_projects_panel(self):
        """
        Configuration tab with addons projects.
        """
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.set_spacing(6)
        vbox.set_margin_start(6)
        vbox.set_margin_end(6)
        vbox.set_margin_top(6)
        vbox.set_margin_bottom(6)

        self.project_list = Gtk.ListBox()
        self.project_list.set_activate_on_single_click(False)
        self.project_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.project_list.connect("row-activated", self.__edit_project)
        self.project_list.connect("row-selected", self.__project_selected)

        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(self.project_list)
        vbox.pack_start(sw, True, True, 0)

        hbox = Gtk.Box()
        add_btn = SimpleButton("list-add", self.__add_project)
        add_btn.set_tooltip_text(_("Insert a project"))
        del_btn = SimpleButton("list-remove", self.__remove_project)
        del_btn.set_tooltip_text(_("Remove the selected project"))
        up_btn = SimpleButton("go-up", self.__move_up)
        up_btn.set_tooltip_text(_("Move project upwards in the list"))
        down_btn = SimpleButton("go-down", self.__move_down)
        down_btn.set_tooltip_text(_("Move project downwards in the list"))
        restore_btn = SimpleButton("document-revert", self.__restore_defaults)
        restore_btn.set_tooltip_text(_("Revert to the project defaults"))
        self.buttons = [add_btn, del_btn, up_btn, down_btn, restore_btn]
        for button in self.buttons:
            hbox.pack_start(button, False, False, 0)
        self.buttons[1].set_sensitive(False)
        self.buttons[2].set_sensitive(False)
        self.buttons[3].set_sensitive(False)
        vbox.pack_start(hbox, False, False, 0)

        return vbox

    def create_settings_panel(self):
        """
        Configuration tab with addons settings.
        """
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.set_spacing(6)
        vbox.set_margin_start(6)
        vbox.set_margin_end(6)
        vbox.set_margin_top(6)
        vbox.set_margin_bottom(6)

        heading1 = Gtk.Label()
        text = _("General")
        heading1.set_text('<span weight="bold">%s</span>' % text)
        heading1.set_use_markup(True)
        heading1.set_halign(Gtk.Align.START)
        vbox.pack_start(heading1, False, False, 0)

        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_margin_start(6)
        grid.set_margin_bottom(12)
        vbox.pack_start(grid, False, False, 0)

        row = 1
        install = Gtk.CheckButton()
        install.set_label(_("Allow Gramps to install required Python modules"))
        install.set_tooltip_text(
            _("Where possible, try to install any missing prerequisite Python modules")
        )
        active = config.get("behavior.addons-allow-install")
        install.set_active(active)
        install.connect("toggled", self.cb_install_changed)
        grid.attach(install, 1, row, 1, 1)

        heading2 = Gtk.Label()
        text = _("Scheduled update checks")
        heading2.set_text('<span weight="bold">%s</span>' % text)
        heading2.set_use_markup(True)
        heading2.set_halign(Gtk.Align.START)
        vbox.pack_start(heading2, False, False, 0)

        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_margin_start(6)
        vbox.pack_start(grid, False, False, 0)

        # Check for addon updates:
        row = 1
        obox = Gtk.ComboBoxText()
        formats = [
            _("Never"),
            _("Once a month"),
            _("Once a week"),
            _("Once a day"),
            _("Always"),
        ]
        list(map(obox.append_text, formats))
        active = config.get("behavior.check-for-addon-updates")
        obox.set_active(active)
        obox.connect("changed", self.check_for_updates_changed)
        lwidget = BasicLabel(_("%s: ") % _("Check for addon updates"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(obox, 2, row, 1, 1)

        row += 1
        self.whattype_box = Gtk.ComboBoxText()
        formats = [
            _("Updated addons only"),
            _("New addons only"),
            _("New and updated addons"),
        ]
        list(map(self.whattype_box.append_text, formats))
        whattype = config.get("behavior.check-for-addon-update-types")
        if "new" in whattype and "update" in whattype:
            self.whattype_box.set_active(2)
        elif "new" in whattype:
            self.whattype_box.set_active(1)
        elif "update" in whattype:
            self.whattype_box.set_active(0)
        self.whattype_box.connect("changed", self.check_for_type_changed)
        lwidget = BasicLabel(_("%s: ") % _("What to check"))
        grid.attach(lwidget, 1, row, 1, 1)
        grid.attach(self.whattype_box, 2, row, 1, 1)

        row += 1
        previous = Gtk.CheckButton()
        previous.set_label(_("Do not ask about previously notified addons"))
        active = config.get("behavior.do-not-show-previously-seen-addon-updates")
        previous.set_active(active)
        previous.connect("toggled", self.previous_changed)
        grid.attach(previous, 1, row, 1, 1)

        row += 1
        button = Gtk.Button(label=_("Check for updated addons now"))
        button.connect("clicked", self.check_for_updates)
        button.set_hexpand(False)
        button.set_halign(Gtk.Align.CENTER)
        grid.attach(button, 1, row, 2, 1)

        return vbox

    def edit_project(self, row):
        """
        Add or edit a project
        """
        if row.project[0] == "":
            title = _("New Project")
        else:
            title = _("Edit Project")
        dialog = Gtk.Dialog(title=title, transient_for=self.window, default_width=600)
        dialog.set_border_width(6)
        dialog.vbox.set_spacing(6)

        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(6)
        label = Gtk.Label(label=_("%s: ") % _("Project name"))
        label.set_halign(Gtk.Align.END)
        grid.attach(label, 0, 0, 1, 1)
        name = Gtk.Entry()
        name.set_hexpand(True)
        name.set_text(row.project[0])
        name.set_activates_default(True)
        grid.attach(name, 1, 0, 1, 1)
        label = Gtk.Label(label=_("%s: ") % _("URL"))
        label.set_halign(Gtk.Align.END)
        grid.attach(label, 0, 1, 1, 1)
        url = Gtk.Entry()
        url.set_hexpand(True)
        url.set_text(row.project[1])
        grid.attach(url, 1, 1, 1, 1)
        dialog.vbox.pack_start(grid, True, True, 0)

        dialog.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_OK"), Gtk.ResponseType.OK
        )
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.vbox.show_all()

        if dialog.run() == Gtk.ResponseType.OK:
            if row.project[0] == "":
                self.project_list.add(row)
            row.project[0] = name.get_text().strip()
            row.project[1] = url.get_text().strip()
            row.update()
            self.update_project_list()
            self.refresh()
        dialog.destroy()

    def __add_project(self, button):
        """
        Add a project
        """
        self.edit_project(ProjectRow(self, ["", "", False]))

    def __remove_project(self, button):
        """
        Remove a project
        """
        row = self.project_list.get_selected_row()
        if row:
            self.project_list.remove(row)
            self.update_project_list()
            self.refresh()

    def __move_up(self, button):
        row = self.project_list.get_selected_row()
        index = row.get_index()
        if index > 1:
            self.project_list.unselect_row(row)
            self.project_list.remove(row)
            self.project_list.insert(row, index - 1)
            self.project_list.select_row(row)
            self.update_project_list()

    def __move_down(self, button):
        row = self.project_list.get_selected_row()
        index = row.get_index()
        if index > 0 and index < len(self.project_list) - 1:
            self.project_list.unselect_row(row)
            self.project_list.remove(row)
            self.project_list.insert(row, index + 1)
            self.project_list.select_row(row)
            self.update_project_list()

    def __project_selected(self, listbox, row):
        if row:
            index = row.get_index()
            if index == 0:
                self.buttons[1].set_sensitive(False)
                self.buttons[2].set_sensitive(False)
                self.buttons[3].set_sensitive(False)
            elif index == 1:
                self.buttons[1].set_sensitive(True)
                self.buttons[2].set_sensitive(False)
                self.buttons[3].set_sensitive(True)
            elif index < len(self.project_list) - 1:
                self.buttons[1].set_sensitive(True)
                self.buttons[2].set_sensitive(True)
                self.buttons[3].set_sensitive(True)
            else:
                self.buttons[1].set_sensitive(True)
                self.buttons[2].set_sensitive(True)
                self.buttons[3].set_sensitive(False)
        else:
            self.buttons[1].set_sensitive(False)
            self.buttons[2].set_sensitive(False)
            self.buttons[3].set_sensitive(False)

    def __restore_defaults(self, button):
        """
        Restore project defaults.
        """
        dlg = QuestionDialog2(
            _("Restore project defaults"),
            _("Are you sure?"),
            _("Yes"),
            _("No"),
            parent=self.window,
        )
        if dlg.run():
            for row in self.project_list.get_children():
                self.project_list.remove(row)
            projects = [["Gramps", config.get("behavior.addons-url"), True]]
            self.project_list.add(ProjectRow(self, projects[0]))
            self.update_project_list()
            self.refresh()

    def __edit_project(self, listbox, row):
        """
        Edit a project
        """
        self.edit_project(row)

    def check_for_updates(self, button):
        try:
            addon_update_list = available_updates()
        except:
            OkDialog(
                _("Checking Addons Failed"),
                _(
                    "The addon repository appears to be unavailable. "
                    "Please try again later."
                ),
                parent=self.window,
            )
            return

        if len(addon_update_list) > 0:
            updates = UpdateAddons(
                self.uistate, self.track, addon_update_list, self.dbstate
            )
            if updates.rescan and not updates.registration_handled:
                self.uistate.viewmanager.do_reg_plugins(
                    self.dbstate, self.uistate, rescan=True
                )
        else:
            check_types = config.get("behavior.check-for-addon-update-types")
            OkDialog(
                _("There are no available addons of this type"),
                _("Checked for '%s'") % _("' and '").join([_(t) for t in check_types]),
                parent=self.window,
            )

        # List of translated strings used here
        # Dead code for l10n
        _("new"), _("update")

    def check_for_type_changed(self, obj):
        active = obj.get_active()
        if active == 0:  # update
            config.set("behavior.check-for-addon-update-types", ["update"])
        elif active == 1:  # update
            config.set("behavior.check-for-addon-update-types", ["new"])
        elif active == 2:  # update
            config.set("behavior.check-for-addon-update-types", ["update", "new"])

    def check_for_updates_changed(self, obj):
        """
        Save "Check for addon updates" option.
        """
        active = obj.get_active()
        config.set("behavior.check-for-addon-updates", active)

    def previous_changed(self, obj):
        active = obj.get_active()
        config.set("behavior.do-not-show-previously-seen-addon-updates", active)

    def cb_install_changed(self, obj: Gtk.CheckButton) -> None:
        """Apply module-install policy and refresh retained catalogue actions locally."""
        active = obj.get_active()
        config.set("behavior.addons-allow-install", active)
        if self._addon_window_open and self._addon_operation is None:
            view_state = self.__capture_addon_view_state()
            if self.load_addons(list(self._addon_list)):
                self.__restore_addon_view_state(view_state)


# -------------------------------------------------------------------------
#
# PluginStatus: overview of all plugins
#
# -------------------------------------------------------------------------
class PluginStatus(ManagedWindow):
    """Displays a dialog showing the status of loaded plugins"""

    HIDDEN = '<span color="red">%s</span>' % _("Hidden")
    AVAILABLE = '<span weight="bold" color="blue">%s</span>' % _("Visible")

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[int] | None = None,
        diagnostic: PluginDiagnostic | None = None,
    ) -> None:
        """Read native registration/load metadata without importing extension code."""
        self.dbstate = dbstate
        self.__uistate = uistate
        self.title = _("Plugin Manager")
        ManagedWindow.__init__(self, uistate, track or [], self.__class__)

        self.__pmgr = GuiPluginManager.get_instance()
        self.__preg = PluginRegister.get_instance()
        self._diagnostic_readers: list[PluginTrace] = []
        self._metadata_connections = []
        dialog = Gtk.Dialog(
            title="", transient_for=uistate.window, destroy_with_parent=True
        )
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.set_window(dialog, None, self.title)

        self.setup_configs("interface.pluginstatus", 750, 400)
        self.window.connect("response", self.__on_dialog_button)

        notebook = Gtk.Notebook()
        self.notebook = notebook
        SectionNotebook(notebook)

        # first page with all registered plugins
        vbox_reg = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scrolled_window_reg = Gtk.ScrolledWindow()
        self.list_reg = Gtk.TreeView()
        #  model: plugintype, hidden, pluginname, plugindescr, pluginid
        self.model_reg = Gtk.ListStore(
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            object,
        )
        self.selection_reg = self.list_reg.get_selection()
        self.list_reg.set_model(self.model_reg)
        self.list_reg.connect("row-activated", self.cb_registered_activated)
        col0_reg = Gtk.TreeViewColumn(_("Type"), Gtk.CellRendererText(), text=0)
        col0_reg.set_sort_column_id(0)
        col0_reg.set_resizable(True)
        self.list_reg.append_column(col0_reg)
        col = Gtk.TreeViewColumn(_("Status"), Gtk.CellRendererText(), markup=1)
        col.set_sort_column_id(1)
        self.list_reg.append_column(col)
        col2_reg = Gtk.TreeViewColumn(_("Name"), Gtk.CellRendererText(), text=2)
        col2_reg.set_sort_column_id(2)
        col2_reg.set_resizable(True)
        self.list_reg.append_column(col2_reg)
        col = Gtk.TreeViewColumn(_("Description"), Gtk.CellRendererText(), text=3)
        col.set_sort_column_id(3)
        col.set_resizable(True)
        self.list_reg.append_column(col)
        self.list_reg.set_search_column(2)

        scrolled_window_reg.add(self.list_reg)
        vbox_reg.pack_start(scrolled_window_reg, True, True, 0)
        hbutbox = Gtk.ButtonBox()
        hbutbox.set_layout(Gtk.ButtonBoxStyle.SPREAD)
        self.__info_btn = Gtk.Button(label=_("Info"))
        hbutbox.add(self.__info_btn)
        self.__info_btn.connect("clicked", self.__info, self.list_reg, 4)  # id_col
        read = Gtk.Button(label=_("Read diagnostic"))
        read.connect("clicked", self.cb_read_diagnostic, self.list_reg, 5)
        hbutbox.add(read)
        self.__hide_btn = Gtk.Button(label=_("Hide/Unhide"))
        hbutbox.add(self.__hide_btn)
        self.__hide_btn.connect(
            "clicked", self.__hide, self.list_reg, 4, 1
        )  # list, id_col, hide_col
        if __debug__:
            self.__edit_btn = Gtk.Button(label=_("Edit"))
            hbutbox.add(self.__edit_btn)
            self.__edit_btn.connect("clicked", self.__edit, self.list_reg, 4)  # id_col
            self.__load_btn = Gtk.Button(label=_("Load"))
            hbutbox.add(self.__load_btn)
            self.__load_btn.connect("clicked", self.__load, self.list_reg, 4)  # id_col
        vbox_reg.pack_start(hbutbox, False, False, 0)

        notebook.append_page(
            vbox_reg, tab_label=Gtk.Label(label=_("Registered Plugins"))
        )

        # second page with loaded plugins
        vbox_loaded = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scrolled_window = Gtk.ScrolledWindow()
        self.list = Gtk.TreeView()
        self.model = Gtk.ListStore(
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            object,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            object,
        )
        self.selection = self.list.get_selection()
        self.list.set_model(self.model)
        self.list.connect("row-activated", self.cb_loaded_activated)
        self.list.connect("cursor-changed", self.cursor_changed)
        col = Gtk.TreeViewColumn(_("Loaded"), Gtk.CellRendererText(), markup=0)
        col.set_sort_column_id(0)
        col.set_resizable(True)
        self.list.append_column(col)
        col1 = Gtk.TreeViewColumn(_("File"), Gtk.CellRendererText(), text=1)
        col1.set_sort_column_id(1)
        col1.set_resizable(True)
        self.list.append_column(col1)
        col = Gtk.TreeViewColumn(_("Status"), Gtk.CellRendererText(), markup=5)
        col.set_sort_column_id(5)
        self.list.append_column(col)
        col2 = Gtk.TreeViewColumn(_("Message"), Gtk.CellRendererText(), text=2)
        col2.set_sort_column_id(2)
        col2.set_resizable(True)
        self.list.append_column(col2)
        self.list.set_search_column(1)

        scrolled_window.add(self.list)
        vbox_loaded.pack_start(scrolled_window, True, True, 0)
        hbutbox = Gtk.ButtonBox()
        hbutbox.set_layout(Gtk.ButtonBoxStyle.SPREAD)
        self.__info_btn = Gtk.Button(label=_("Info"))
        hbutbox.add(self.__info_btn)
        self.__info_btn.connect("clicked", self.__info, self.list, 4)  # id_col
        read = Gtk.Button(label=_("Read diagnostic"))
        read.connect("clicked", self.cb_read_diagnostic, self.list, 6)
        hbutbox.add(read)
        self.__hide_btn = Gtk.Button(label=_("Hide/Unhide"))
        hbutbox.add(self.__hide_btn)
        self.__hide_btn.connect(
            "clicked", self.__hide, self.list, 4, 5
        )  # list, id_col, hide_col

        if __debug__:
            self.__edit_btn = Gtk.Button(label=_("Edit"))
            hbutbox.add(self.__edit_btn)
            self.__edit_btn.connect("clicked", self.__edit, self.list, 4)  # id_col
            self.__load_btn = Gtk.Button(label=_("Load"))
            self.__load_btn.set_sensitive(False)
            hbutbox.add(self.__load_btn)
            self.__load_btn.connect("clicked", self.__load, self.list, 4)  # id_col
        vbox_loaded.pack_start(hbutbox, False, False, 5)
        notebook.append_page(
            vbox_loaded, tab_label=Gtk.Label(label=_("Loaded Plugins"))
        )

        issues = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.issue_list = Gtk.TreeView()
        self.issue_model = Gtk.ListStore(str, str, str, object)
        self.issue_list.set_model(self.issue_model)
        self.issue_list.set_search_column(1)
        self.issue_list.connect("row-activated", self.cb_issue_activated)
        for index, title in enumerate(
            (_("Registration decision"), _("File"), _("Message"))
        ):
            column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index)
            column.set_sort_column_id(index)
            column.set_resizable(True)
            self.issue_list.append_column(column)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.issue_list)
        issues.pack_start(scroll, True, True, 0)
        read = Gtk.Button(label=_("Read diagnostic"))
        read.connect("clicked", self.cb_read_diagnostic, self.issue_list, 3)
        issues.pack_start(read, False, False, 0)
        notebook.append_page(
            issues, tab_label=Gtk.Label(label=_("Registration decisions"))
        )

        # third page with method to install plugin
        install_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scrolled_window = Gtk.ScrolledWindow()
        self.addon_list = Gtk.TreeView()
        # model: help_name, name, ptype, image, desc, use, rating, contact, download, url
        self.addon_model = Gtk.ListStore(
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,
        )
        self.addon_list.set_model(self.addon_model)
        # self.addon_list.connect('button-press-event', self.button_press)
        col = Gtk.TreeViewColumn(_("Addon Name"), Gtk.CellRendererText(), text=1)
        col.set_sort_column_id(1)
        self.addon_list.append_column(col)
        col = Gtk.TreeViewColumn(_("Type"), Gtk.CellRendererText(), text=2)
        col.set_sort_column_id(2)
        self.addon_list.append_column(col)
        col = Gtk.TreeViewColumn(_("Description"), Gtk.CellRendererText(), text=4)
        col.set_sort_column_id(4)
        self.addon_list.append_column(col)
        self.addon_list.connect("cursor-changed", self.button_press_addon)

        install_row = Gtk.Box()
        install_row.pack_start(Gtk.Label(label=_("Path to Addon:")), False, True, 0)
        self.install_addon_path = Gtk.Entry()

        button = Gtk.Button()
        img = Gtk.Image()
        img.set_from_icon_name("document-open", Gtk.IconSize.BUTTON)
        button.add(img)
        button.connect("clicked", self.__select_file)
        install_row.pack_start(self.install_addon_path, True, True, 0)
        install_row.pack_start(button, False, False, 0)

        scrolled_window.add(self.addon_list)
        install_page.pack_start(scrolled_window, True, True, 0)
        # add some spce under the scrollbar
        install_page.pack_start(Gtk.Label(label=""), False, False, 0)
        # path to addon path line
        install_page.pack_start(install_row, False, False, 0)

        hbutbox = Gtk.ButtonBox()
        hbutbox.set_layout(Gtk.ButtonBoxStyle.SPREAD)
        self.__add_btn = Gtk.Button(label=_("Install Addon"))
        hbutbox.add(self.__add_btn)
        self.__add_btn.connect("clicked", self.__get_addon_top)
        self.__add_all_btn = Gtk.Button(label=_("Install All Addons"))
        hbutbox.add(self.__add_all_btn)
        self.__add_all_btn.connect("clicked", self.__get_all_addons)
        self.__refresh_btn = Gtk.Button(label=_("Refresh Addon List"))
        hbutbox.add(self.__refresh_btn)
        self.__refresh_btn.connect("clicked", self.__refresh_addon_list)
        install_page.pack_start(hbutbox, False, True, 5)
        # notebook.append_page(install_page,
        #                      tab_label=Gtk.Label(label=_('Install Addons')))

        # add the notebook to the window
        self.window.get_content_area().pack_start(notebook, True, True, 0)
        metadata_row = Gtk.Box(spacing=8)
        refresh = Gtk.Button(label=_("Refresh status reading"))
        refresh.connect("clicked", self.cb_refresh_metadata)
        metadata_row.pack_start(refresh, False, False, 0)
        self._metadata_status = Gtk.Label(label="", xalign=0)
        self._metadata_status.set_line_wrap(True)
        self._metadata_status.set_selectable(True)
        metadata_row.pack_start(self._metadata_status, True, True, 0)
        self.window.get_content_area().pack_start(metadata_row, False, False, 6)

        if __debug__:
            # Only show the "Reload" button when in debug mode
            # (without -O on the command line)
            self.window.add_button(_("Reload"), RELOAD)

        # obtain hidden plugins from the pluginmanager
        self.hidden = set(self.__pmgr.get_hidden_plugin_ids())

        self.opened = True
        self.window.show_all()
        self.cb_refresh_metadata()
        self.__populate_addon_list()
        self._metadata_connections.append(
            (
                self.__pmgr,
                self.__pmgr.connect("plugins-reloaded", self.cb_refresh_metadata),
            )
        )
        self._metadata_connections.append(
            (self.window, self.window.connect("destroy", self.cb_destroy_status))
        )
        self.list_reg.columns_autosize()
        if diagnostic is not None:
            self.focus_diagnostic(diagnostic)

    def __on_dialog_button(self, dialog, response_id):
        if response_id in (
            Gtk.ResponseType.CLOSE,
            Gtk.ResponseType.CANCEL,
            Gtk.ResponseType.DELETE_EVENT,
        ):
            self.close(dialog)
        elif response_id == RELOAD:
            self.__reload(dialog)

    def cb_refresh_metadata(self, *args: Any) -> bool:
        """Stage complete status readings without rescanning or importing add-on code."""
        if not getattr(self, "opened", False) or getattr(
            self, "_status_retired", False
        ):
            return False
        views = ((self.list_reg, 5), (self.list, 6), (self.issue_list, 3))
        selections = []
        models = []
        for view, column in views:
            old = view.get_model()
            _model, node = view.get_selection().get_selected()
            selections.append(old[node][column].key if node is not None else None)
            models.append(
                Gtk.ListStore(
                    *(
                        old.get_column_type(index)
                        for index in range(old.get_n_columns())
                    )
                )
            )
        try:
            self.hidden = set(self.__pmgr.get_hidden_plugin_ids())
            self.__populate_reg_list(models[0])
            self.__populate_load_list(models[1])
            self.__populate_issue_list(models[2])
        except Exception as error:
            self._metadata_status.set_text(
                _("Status reading failed (%s). The previous complete reading remains.")
                % type(error).__name__
            )
            return False
        for (view, column), model, key in zip(views, models, selections):
            old = view.get_model()
            sort_column, order = old.get_sort_column_id()
            if sort_column is not None and sort_column >= 0:
                model.set_sort_column_id(sort_column, order)
            view.set_model(model)
            if key is not None:
                for row in model:
                    if row[column].key == key:
                        view.get_selection().select_path(row.path)
                        break
        self.model_reg, self.model, self.issue_model = models
        self._metadata_status.set_text(
            _("Status reading refreshed without loading or reloading additional code.")
        )
        return True

    def __populate_issue_list(self, model: Gtk.ListStore) -> None:
        """Include each retained scanner decision without treating it as registered code."""
        for issue in tuple(self.__preg.get_registration_issues()):
            reading = PluginDiagnostic.registration(issue)
            model.append([issue.code, issue.path, issue.message, reading])

    def cb_read_diagnostic(self, button: Any, view: Gtk.TreeView, column: int) -> None:
        """Open the selected complete retained reading without live registry lookup."""
        model, node = view.get_selection().get_selected()
        if node is not None:
            self.read_diagnostic(model[node][column])

    def read_diagnostic(self, diagnostic: PluginDiagnostic) -> None:
        """Own an exact retained reader beneath this native status window."""
        if not self.opened or getattr(self, "_status_retired", False):
            return
        self._diagnostic_readers = [
            reader for reader in self._diagnostic_readers if reader.opened
        ]
        reader = PluginTrace(self.uistate, self.track, diagnostic, diagnostic.name)
        self._diagnostic_readers.append(reader)

    def focus_diagnostic(self, diagnostic: PluginDiagnostic) -> None:
        """Select the exact current occurrence or retain its prior diagnostic reading."""
        for page, view, column in (
            (0, self.list_reg, 5),
            (1, self.list, 6),
            (2, self.issue_list, 3),
        ):
            for row in view.get_model():
                if row[column].key == diagnostic.key:
                    self.notebook.set_current_page(page)
                    view.get_selection().select_path(row.path)
                    view.scroll_to_cell(row.path)
                    self.read_diagnostic(row[column])
                    return
        self._metadata_status.set_text(
            _(
                "This is a retained earlier diagnostic. Current registrations remain separate."
            )
        )
        self.read_diagnostic(diagnostic)

    def cb_registered_activated(
        self, view: Gtk.TreeView, path: Any, column: Any
    ) -> None:
        """Preserve registered Info activation from both keyboard and mouse."""
        view.get_selection().select_path(path)
        self.__info(view, view, 4)

    def cb_loaded_activated(self, view: Gtk.TreeView, path: Any, column: Any) -> None:
        """Read any exact load outcome from keyboard or mouse activation."""
        view.get_selection().select_path(path)
        self.cb_read_diagnostic(view, view, 6)

    def cb_issue_activated(self, view: Gtk.TreeView, path: Any, column: Any) -> None:
        """Read a rejected registration without offering code actions."""
        view.get_selection().select_path(path)
        self.cb_read_diagnostic(view, view, 3)

    def _selected_diagnostic(self, view: Gtk.TreeView) -> PluginDiagnostic | None:
        """Resolve only this window's captured registered or loaded row."""
        if not self.opened or getattr(self, "_status_retired", False):
            return None
        model, node = view.get_selection().get_selected()
        if node is None:
            return None
        return model[node][5 if view is self.list_reg else 6]

    def _expert_plugin(self, view: Gtk.TreeView) -> Any:
        """Reject replaced registrations before native code or visibility actions."""
        diagnostic = self._selected_diagnostic(view)
        plugin = (
            diagnostic.current_plugin(self.__preg) if diagnostic is not None else None
        )
        if diagnostic is not None and plugin is None:
            self._metadata_status.set_text(
                _(
                    "This registration changed or is unavailable. Refresh the reading "
                    "before choosing an expert action. Its retained diagnostic remains readable."
                )
            )
        return plugin

    def _retire_status(self) -> None:
        """Release native observers and complete private readers exactly once."""
        if getattr(self, "_status_retired", False):
            return
        self._status_retired = True
        for source, key in self._metadata_connections:
            source.disconnect(key)
        self._metadata_connections = []
        for reader in self._diagnostic_readers:
            if reader.opened:
                reader.close()
        self._diagnostic_readers = []
        for model in (self.model_reg, self.model, self.issue_model):
            model.clear()

    def cb_destroy_status(self, window: Gtk.Window) -> None:
        """Release retained diagnostics on direct GTK parent destruction as well."""
        self._retire_status()
        self.opened = False

    def close(self, *args: Any) -> None:
        """Retire captured status state before native managed closure."""
        if getattr(self, "_status_retired", False):
            return
        self._retire_status()
        ManagedWindow.close(self, *args)

    def __refresh_addon_list(self, obj):
        """
        Reloads the addons from the wiki into the list.
        """
        from urllib.request import urlopen
        from ..utils import ProgressMeter

        URL = "%s%s" % (URL_WIKISTRING, WIKI_EXTRAPLUGINS_RAWDATA)
        try:
            fp = urlopen(URL)
        except:
            print("Error: cannot open %s" % URL)
            return
        pm = ProgressMeter(_("Refreshing Addon List"), parent=self.uistate.window)
        pm.set_pass(header=_("Reading gramps-project.org..."))
        state = "read"
        rows = []
        row = []
        lines = fp.readlines()
        pm.set_pass(total=len(lines), header=_("Reading gramps-project.org..."))
        for line in lines:
            pm.step()
            if line.startswith(("|-", "|}")):
                if row != []:
                    rows.append(row)
                state = "row"
                row = []
            elif state == "row":
                if line.startswith("|"):
                    row.append(line[1:].strip())
            else:
                state = "read"
        fp.close()
        rows.sort(key=lambda row: (row[1], row[0]))
        self.addon_model.clear()
        # clear the config list:
        config.get("plugin.addonplugins")[:] = []
        pm.set_pass(total=len(rows), header=_("Checking addon..."))
        for row in rows:
            pm.step()
            try:
                # from wiki:
                help_name, ptype, image, desc, use, rating, contact, download = row
            except:
                continue
            help_url = _("Unknown Help URL")
            if help_name.startswith("[[") and help_name.endswith("]]"):
                name = help_name[2:-2]
                if "|" in name:
                    help_url, name = name.split("|", 1)
            elif help_name.startswith("[") and help_name.endswith("]"):
                name = help_name[1:-1]
                if " " in name:
                    help_url, name = name.split(" ", 1)
            else:
                name = help_name
            url = _("Unknown URL")
            if download.startswith("[[") and download.endswith("]]"):
                # Not directly possible to get the URL:
                url = download[2:-2]
                if "|" in url:
                    url, text = url.split("|", 1)
                # need to get a page that says where it is:
                fp = urlopen(
                    "%s%s%s"
                    % (URL_WIKISTRING, url, "&action=edit&externaledit=true&mode=file")
                )
                for line in fp:
                    if line.startswith("URL="):
                        junk, url = line.split("=", 1)
                        break
                fp.close()
            elif download.startswith("[") and download.endswith("]"):
                url = download[1:-1]
                if " " in url:
                    url, text = url.split(" ", 1)
            if url.endswith((".zip", ".ZIP", ".tar.gz", ".tgz")):
                # Then this is ok:
                self.addon_model.append(
                    row=[
                        help_name,
                        name,
                        ptype,
                        image,
                        desc,
                        use,
                        rating,
                        contact,
                        download,
                        url,
                    ]
                )
                config.get("plugin.addonplugins").append(
                    [
                        help_name,
                        name,
                        ptype,
                        image,
                        desc,
                        use,
                        rating,
                        contact,
                        download,
                        url,
                    ]
                )
        pm.close()
        config.save()

    def __get_all_addons(self, obj):
        """
        Get all addons from the wiki and install them.
        """
        from ..utils import ProgressMeter

        pm = ProgressMeter(
            _("Install all Addons"),
            _("Installing..."),
            message_area=True,
            parent=self.uistate.window,
        )
        pm.set_pass(total=len(self.addon_model))
        errors = []
        for row in self.addon_model:
            pm.step()
            (
                help_name,
                name,
                ptype,
                image,
                desc,
                use,
                rating,
                contact,
                download,
                url,
            ) = row
            load_addon_file(url, callback=pm.append_message)
        self.uistate.viewmanager.do_reg_plugins(self.dbstate, self.uistate)
        pm.message_area_ok.set_sensitive(True)
        self.cb_refresh_metadata()

    def __get_addon_top(self, obj):
        """
        Toplevel method to get an addon.
        """
        from ..utils import ProgressMeter

        pm = ProgressMeter(
            _("Installing Addon"), message_area=True, parent=self.uistate.window
        )
        pm.set_pass(total=2, header=_("Reading gramps-project.org..."))
        pm.step()
        self.__get_addon(obj, callback=pm.append_message)
        pm.step()
        pm.message_area_ok.set_sensitive(True)

    def __get_addon(self, obj, callback=display_message):
        """
        Get an addon from the wiki or file system and install it.
        """
        path = self.install_addon_path.get_text()
        load_addon_file(path, callback)
        self.uistate.viewmanager.do_reg_plugins(self.dbstate, self.uistate)
        self.cb_refresh_metadata()

    def __select_file(self, obj):
        """
        Select a file from the file system.
        """
        fcd = Gtk.FileChooserDialog(
            title=_("Load Addon"), transient_for=self.__uistate.window
        )
        fcd.add_buttons(
            _("_Cancel"), Gtk.ResponseType.CANCEL, _("_Open"), Gtk.ResponseType.OK
        )
        name = self.install_addon_path.get_text()
        dir = os.path.dirname(name)
        if not os.path.isdir(dir):
            dir = USER_HOME
            name = ""
        elif not os.path.isfile(name):
            name = ""
        fcd.set_current_folder(dir)
        if name:
            fcd.set_filename(name)

        status = fcd.run()
        if status == Gtk.ResponseType.OK:
            path = fcd.get_filename()
            if path:
                self.install_addon_path.set_text(path)
        fcd.destroy()

    def __populate_lists(self):
        """Build the lists of plugins"""
        self.cb_refresh_metadata()
        self.__populate_addon_list()

    def __populate_addon_list(self):
        """
        Build the list of addons from the config setting.
        """
        self.addon_model.clear()
        for row in config.get("plugin.addonplugins"):
            try:
                (
                    help_name,
                    name,
                    ptype,
                    image,
                    desc,
                    use,
                    rating,
                    contact,
                    download,
                    url,
                ) = row
            except:
                continue
            self.addon_model.append(
                row=[
                    help_name,
                    name,
                    ptype,
                    image,
                    desc,
                    use,
                    rating,
                    contact,
                    download,
                    url,
                ]
            )

    def __populate_load_list(self, target: Gtk.ListStore | None = None) -> None:
        """Build list of loaded plugins"""
        model = self.model if target is None else target
        fail_list = tuple(self.__pmgr.get_fail_list())

        for ordinal, i in enumerate(fail_list):
            # i = (filename, (exception-type, exception, traceback), pdata)
            err = i[1][0]
            pdata = i[2]
            plugin_id = pdata.id if pdata is not None else ""
            hidden = plugin_id in self.hidden
            if hidden:
                hiddenstr = self.HIDDEN
            else:
                hiddenstr = self.AVAILABLE
            reading = PluginDiagnostic.capture(
                "load", i[0], pdata, str(i[1][1]), i[1], i, ordinal
            )
            if err == UnavailableError:
                model.append(
                    row=[
                        '<span color="blue">%s</span>' % _("Unavailable"),
                        i[0],
                        str(i[1][1]),
                        None,
                        plugin_id,
                        hiddenstr,
                        reading,
                    ]
                )
            else:
                model.append(
                    row=[
                        '<span weight="bold" color="red">%s</span>' % _("Fail"),
                        i[0],
                        str(i[1][1]),
                        i[1],
                        plugin_id,
                        hiddenstr,
                        reading,
                    ]
                )

        success_list = sorted(
            tuple(self.__pmgr.get_success_list()), key=lambda x: (x[0], x[2].name)
        )
        for ordinal, i in enumerate(success_list):
            # i = (filename, module, pdata)
            pdata = i[2]
            modname = i[1].__name__
            hidden = pdata.id in self.hidden
            if hidden:
                hiddenstr = self.HIDDEN
            else:
                hiddenstr = self.AVAILABLE
            reading = PluginDiagnostic.capture(
                "loaded", i[0], pdata, pdata.description, occurrence=i, ordinal=ordinal
            )
            model.append(
                row=[
                    '<span weight="bold" color="#267726">%s</span>' % _("OK"),
                    i[0],
                    pdata.description,
                    None,
                    pdata.id,
                    hiddenstr,
                    reading,
                ]
            )

    def __populate_reg_list(self, target: Gtk.ListStore | None = None) -> None:
        """Build list of registered plugins"""
        model = self.model_reg if target is None else target
        for type, typestr in PTYPE_STR.items():
            registered_plugins = []
            for pdata in tuple(self.__preg.type_plugins(type)):
                #  model: plugintype, hidden, pluginname, plugindescr, pluginid
                hidden = pdata.id in self.hidden
                if hidden:
                    hiddenstr = self.HIDDEN
                else:
                    hiddenstr = self.AVAILABLE
                registered_plugins.append(
                    [
                        typestr,
                        hiddenstr,
                        pdata.name,
                        pdata.description,
                        pdata.id,
                        PluginDiagnostic.capture(
                            "registered", pdata.fname or "", pdata
                        ),
                    ]
                )
            for row in sorted(
                registered_plugins, key=lambda item: (item[0], item[2], item[4])
            ):
                model.append(row)

    def __rebuild_load_list(self):
        self.cb_refresh_metadata()

    def __rebuild_reg_list(self):
        self.cb_refresh_metadata()

    def cursor_changed(self, obj):
        if __debug__:
            selection = obj.get_selection()
            if selection:
                model, node = selection.get_selected()
                if node:
                    data = model.get_value(node, 3)
                    self.__load_btn.set_sensitive(data is not None)

    def button_press(self, obj, event):
        """Callback function from the user clicking on a line"""
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            model, node = self.selection.get_selected()
            data = model.get_value(node, 3)
            name = model.get_value(node, 1)
            if data:
                PluginTrace(self.uistate, [], data, name)

    def button_press_reg(self, obj, event):
        """Callback function from the user clicking on a line in reg plugin"""
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            self.__info(obj, self.list_reg, 4)

    def button_press_addon(self, obj):
        """Callback function from the user clicking on a line in reg plugin"""
        selection = self.addon_list.get_selection()
        if selection:
            model, node = selection.get_selected()
            if node:
                url = model.get_value(node, 9)
                self.install_addon_path.set_text(url)

    def build_menu_names(self, obj):
        return (self.title, "")

    def __reload(self, obj: Any) -> None:
        """Callback function from the "Reload" button"""
        try:
            self.__pmgr.reload_plugins()
        except Exception as error:
            self.cb_refresh_metadata()
            self._metadata_status.set_text(
                _(
                    "Reload reported an error (%s). Read current status before "
                    "choosing another code action."
                )
                % type(error).__name__
            )

    def __info(self, obj: Any, list_obj: Gtk.TreeView, id_col: int) -> None:
        """Read complete copied metadata even when that registration has retired."""
        diagnostic = self._selected_diagnostic(list_obj)
        if diagnostic is not None:
            InfoDialog(
                _("Detailed Info"),
                "\n".join(label + ": " + value for label, value in diagnostic.fields),
                parent=self.window,
            )

    def __hide(
        self, obj: Any, list_obj: Gtk.TreeView, id_col: int, hide_col: int
    ) -> None:
        """Callback function from the "Hide" button"""
        plugin = self._expert_plugin(list_obj)
        if plugin is None:
            return
        hidden = set(self.__pmgr.get_hidden_plugin_ids())
        try:
            if plugin.id in hidden:
                self.__pmgr.unhide_plugin(plugin.id)
            else:
                self.__pmgr.hide_plugin(plugin.id)
        except Exception as error:
            self.cb_refresh_metadata()
            self._metadata_status.set_text(
                _(
                    "Visibility change reported an error (%s). Read current status "
                    "before choosing another action."
                )
                % type(error).__name__
            )

    def __load(self, obj: Any, list_obj: Gtk.TreeView, id_col: int) -> None:
        """Callback function from the "Load" button"""
        pdata = self._expert_plugin(list_obj)
        if pdata is None:
            return
        try:
            self.__pmgr.load_plugin(pdata)
        except Exception as error:
            self.cb_refresh_metadata()
            self._metadata_status.set_text(
                _(
                    "The load action reported an error (%s). Read the captured outcome "
                    "before choosing another action."
                )
                % type(error).__name__
            )
        else:
            self.cb_refresh_metadata()

    def __edit(self, obj: Any, list_obj: Gtk.TreeView, id_col: int) -> None:
        """Callback function from the "Load" button"""
        pdata = self._expert_plugin(list_obj)
        if pdata is None:
            return
        if pdata.fpath and pdata.fname:
            open_file_with_default_application(
                os.path.join(pdata.fpath, pdata.fname), self.uistate
            )


# -------------------------------------------------------------------------
#
# Details for an individual plugin that failed
#
# -------------------------------------------------------------------------
class PluginTrace(ManagedWindow):
    """Displays a dialog showing the status of loaded plugins"""

    def __init__(self, uistate: Any, track: list[int], data: Any, name: str) -> None:
        """Read a complete retained diagnostic and offer a separate safe report draft."""
        self.diagnostic: PluginDiagnostic | None = (
            data
            if isinstance(data, PluginDiagnostic)
            else PluginDiagnostic.capture("load", name, None, failure=data)
        )
        self.name = name
        title = _("%(str1)s: %(str2)s") % {"str1": _("Plugin Error"), "str2": name}
        ManagedWindow.__init__(self, uistate, track, self)

        dlg = Gtk.Dialog(
            title="", transient_for=uistate.window, destroy_with_parent=True
        )
        dlg.add_button(_("_Close"), Gtk.ResponseType.CLOSE),
        self.set_window(dlg, None, title)
        self.setup_configs("interface.plugintrace", 600, 400)
        self.window.connect("response", self.cb_response)
        self.window.add_button(_("Create report draft"), Gtk.ResponseType.APPLY)
        self.window.connect("destroy", self.cb_destroy_reader)

        scrolled_window = Gtk.ScrolledWindow()
        scrolled_window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.text = Gtk.TextView(editable=False, cursor_visible=True)
        self.text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text.get_accessible().set_name(
            _("Complete retained local add-on diagnostic")
        )
        scrolled_window.add(self.text)
        self.text.get_buffer().set_text(self.diagnostic.details)

        self.window.get_content_area().add(scrolled_window)
        self.show()

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Keep report creation explicit and retain the local reader's original text."""
        if self.diagnostic is None:
            return
        if response == Gtk.ResponseType.APPLY:
            from ..logger._errorreportassistant import ErrorReportAssistant

            report = ErrorReportAssistant(self.diagnostic, None, parent=self.window)
            report.set_transient_for(self.window)
            report.set_destroy_with_parent(True)
        elif response in (
            Gtk.ResponseType.CLOSE,
            Gtk.ResponseType.CANCEL,
            Gtk.ResponseType.DELETE_EVENT,
        ):
            self.close()

    def cb_destroy_reader(self, window: Gtk.Window) -> None:
        """Erase retained buffers when the native owner destroys this reader."""
        self.text.get_buffer().set_text("")
        self.diagnostic = None
        self.opened = False

    def close(self, *args: Any) -> None:
        """Release the frozen diagnostic before native managed closure."""
        if not self.opened:
            return
        self.text.get_buffer().set_text("")
        self.diagnostic = None
        ManagedWindow.close(self, *args)

    def build_menu_names(self, obj):
        return (self.name, None)


# -------------------------------------------------------------------------
#
# Classes for tools
#
# -------------------------------------------------------------------------
class LinkTag(Gtk.TextTag):
    def __init__(self, link, buffer):
        Gtk.TextTag.__init__(self, name=link)
        tag_table = buffer.get_tag_table()
        self.set_property("foreground", "#0000ff")
        self.set_property("underline", Pango.Underline.SINGLE)
        try:
            tag_table.add(self)
        except ValueError:
            pass  # already in table


class ToolManagedWindowBase(ManagedWindow):
    """
    Copied from src/ReportBase/_BareReportDialog.py BareReportDialog
    """

    border_pad = 6
    HELP_TOPIC = None

    def register_task_state(
        self,
        component: str,
        version: int,
        *,
        capture: str = "capture_task_draft",
        restore: str = "restore_task_draft",
    ) -> object | None:
        """Opt this live tool window into its originating research task only."""
        manager = self.uistate.viewmanager
        strip = getattr(manager, "workspace_tasks", None)
        if strip is None or strip.current is None or strip.current.panel is not None:
            return None
        page = manager.active_page
        self._task_draft_context = strip.draft_context(strip.current)
        token = page.register_task_state(
            self,
            component,
            version,
            capture=capture,
            restore=restore,
            task_token=strip.current.draft_token,
        )
        self.window.connect(
            "destroy", self.cb_discard_task_state, weakref.ref(page.task_drafts), token
        )
        return token

    def cb_discard_task_state(
        self, widget: Gtk.Widget, reference: Any, token: object
    ) -> None:
        """Erase a tool draft when its native window closes."""
        registry = reference()
        if registry is not None:
            registry.unregister(token)

    def task_draft_is_current(
        self, owner: Any, page: Any, context: TaskDraftContext
    ) -> bool:
        """Keep tool drafts within the original live task and open-tree lifetime."""
        return (
            owner is self
            and self.opened
            and context == self._task_draft_context
            and self.uistate.viewmanager.active_page is page
        )

    def __init__(self, dbstate, uistate, option_class, name, callback=None):
        self.name = name
        ManagedWindow.__init__(self, uistate, [], self)

        self.extra_menu = None
        self.widgets = []
        self.frame_names = []
        self.frames = {}
        self.format_menu = None
        self.style_button = None

        window = Gtk.Dialog(title="Tool")
        self.set_window(window, None, self.get_title())

        # self.window.connect('response', self.close)
        self.cancel = self.window.add_button(_("_Close"), Gtk.ResponseType.CANCEL)
        self.cancel.connect("clicked", self.close)

        self.ok = self.window.add_button(_("_Execute"), Gtk.ResponseType.OK)
        self.ok.connect("clicked", self.on_ok_clicked)

        self.window.set_default_size(600, -1)

        # Set up and run the dialog.  These calls are not in top down
        # order when looking at the dialog box as there is some
        # interaction between the various frames.

        self.setup_title()
        self.setup_header()

        # Build the list of widgets that are used to extend the Options
        # frame and to create other frames
        self.add_user_options()

        self.notebook = Gtk.Notebook()
        SectionNotebook(self.notebook)
        self.notebook.set_border_width(6)
        self.window.get_content_area().pack_start(self.notebook, True, True, 0)

        self.results_text = Gtk.TextView()
        self.results_text.connect("button-press-event", self.on_button_press)
        self.results_text.connect("motion-notify-event", self.on_motion)
        self.tags = []
        self.link_cursor = Gdk.Cursor.new_for_display(
            Gdk.Display.get_default(), Gdk.CursorType.LEFT_PTR
        )
        self.standard_cursor = Gdk.Cursor.new_for_display(
            Gdk.Display.get_default(), Gdk.CursorType.XTERM
        )

        self.setup_other_frames()
        self.set_current_frame(self.initial_frame())
        self.show()

    # ------------------------------------------------------------------------
    #
    # Callback functions from the dialog
    #
    # ------------------------------------------------------------------------
    def on_cancel(self, *obj):
        pass  # cancel just closes

    def on_ok_clicked(self, obj):
        """
        The user is satisfied with the dialog choices. Parse all options
        and run the tool.
        """
        # Save options
        self.options.parse_user_options()
        self.options.handler.save_options()
        self.pre_run()
        self.run()  # activate results tab
        self.post_run()

    def initial_frame(self):
        return None

    def on_motion(self, view, event):
        buffer_location = view.window_to_buffer_coords(
            Gtk.TextWindowType.TEXT, int(event.x), int(event.y)
        )
        _iter = view.get_iter_at_location(*buffer_location)
        if isinstance(_iter, tuple):  # Gtk changed api in recent versions
            _iter = _iter[1]

        for tag, person_handle in self.tags:
            if _iter.has_tag(tag):
                _window = view.get_window(Gtk.TextWindowType.TEXT)
                _window.set_cursor(self.link_cursor)
                return False  # handle event further, if necessary
        view.get_window(Gtk.TextWindowType.TEXT).set_cursor(self.standard_cursor)
        return False  # handle event further, if necessary

    def on_button_press(self, view, event):
        buffer_location = view.window_to_buffer_coords(
            Gtk.TextWindowType.TEXT, int(event.x), int(event.y)
        )
        _iter = view.get_iter_at_location(*buffer_location)
        if isinstance(_iter, tuple):  # Gtk changed api in recent versions
            _iter = _iter[1]
        for tag, person_handle in self.tags:
            if _iter.has_tag(tag):
                person = self.db.get_person_from_handle(person_handle)
                if event.button == 1:
                    if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
                        try:
                            EditPerson(self.dbstate, self.uistate, [], person)
                        except WindowActiveError:
                            pass
                    else:
                        self.uistate.set_active(person_handle, "Person")
                    return True  # handled event
        return False  # did not handle event

    def results_write_link(self, text, person, person_handle):
        self.results_write("   ")
        buffer = self.results_text.get_buffer()
        iter = buffer.get_end_iter()
        offset = buffer.get_char_count()
        self.results_write(text)
        start = buffer.get_iter_at_offset(offset)
        end = buffer.get_end_iter()
        self.tags.append((LinkTag(person_handle, buffer), person_handle))
        buffer.apply_tag(self.tags[-1][0], start, end)

    def results_write(self, text):
        buffer = self.results_text.get_buffer()
        mark = buffer.create_mark("end", buffer.get_end_iter())
        self.results_text.scroll_to_mark(mark, 0.0, True, 0, 0)
        buffer.insert_at_cursor(text)
        buffer.delete_mark_by_name("end")

    def write_to_page(self, page, text):
        buffer = page.get_buffer()
        mark = buffer.create_mark("end", buffer.get_end_iter())
        page.scroll_to_mark(mark, 0.0, True, 0, 0)
        buffer.insert_at_cursor(text)
        buffer.delete_mark_by_name("end")

    def clear(self, text):
        # Remove all tags and clear text
        buffer = text.get_buffer()
        tag_table = buffer.get_tag_table()
        start = buffer.get_start_iter()
        end = buffer.get_end_iter()
        for tag, handle in self.tags:
            buffer.remove_tag(tag, start, end)
            tag_table.remove(tag)
        self.tags = []
        buffer.set_text("")

    def results_clear(self):
        # Remove all tags and clear text
        buffer = self.results_text.get_buffer()
        tag_table = buffer.get_tag_table()
        start = buffer.get_start_iter()
        end = buffer.get_end_iter()
        for tag, handle in self.tags:
            buffer.remove_tag(tag, start, end)
            tag_table.remove(tag)
        self.tags = []
        buffer.set_text("")

    def pre_run(self):
        from ..utils import ProgressMeter

        self.progress = ProgressMeter(self.get_title(), parent=self.window)

    def run(self):
        raise NotImplementedError("tool needs to define a run() method")

    def post_run(self):
        self.progress.close()

    # ------------------------------------------------------------------------
    #
    # Functions related to setting up the dialog window.
    #
    # ------------------------------------------------------------------------
    def get_title(self):
        """The window title for this dialog"""
        return "Tool"  # self.title

    def get_header(self, name):
        """The header line to put at the top of the contents of the
        dialog box.  By default this will just be the name of the
        selected person.  Most subclasses will customize this to give
        some indication of what the report will be, i.e. 'Descendant
        Report for %s'."""
        return self.get_title()

    def setup_title(self):
        """Set up the title bar of the dialog.  This function relies
        on the get_title() customization function for what the title
        should be."""
        self.window.set_title(self.get_title())

    def setup_header(self):
        """Set up the header line bar of the dialog.  This function
        relies on the get_header() customization function for what the
        header line should read.  If no customization function is
        supplied by the subclass, the default is to use the full name
        of the currently selected person."""

        title = self.get_header(self.get_title())
        label = Gtk.Label(label='<span size="larger" weight="bold">%s</span>' % title)
        label.set_use_markup(True)
        self.window.get_content_area().pack_start(label, False, False, self.border_pad)

    def add_frame_option(self, frame_name, label_text, widget):
        """Similar to add_option this method takes a frame_name, a
        text string and a Gtk Widget. When the interface is built,
        all widgets with the same frame_name are grouped into a
        GtkFrame. This allows the subclass to create its own sections,
        filling them with its own widgets. The subclass is reponsible for
        all managing of the widgets, including extracting the final value
        before the report executes. This task should only be called in
        the add_user_options task."""

        if frame_name in self.frames:
            self.frames[frame_name].append((label_text, widget))
        else:
            self.frames[frame_name] = [(label_text, widget)]
            self.frame_names.append(frame_name)

    def set_current_frame(self, name):
        if name is None:
            self.notebook.set_current_page(0)
        else:
            for frame_name in self.frame_names:
                if name == frame_name:
                    if len(self.frames[frame_name]) > 0:
                        fname, child = self.frames[frame_name][0]
                        page = self.notebook.page_num(child)
                        self.notebook.set_current_page(page)
                        return

    def add_results_frame(self, frame_name="Results"):
        if frame_name not in self.frames:
            window = Gtk.ScrolledWindow()
            window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            window.add(self.results_text)
            window.set_shadow_type(Gtk.ShadowType.IN)
            self.frames[frame_name] = [[frame_name, window]]
            self.frame_names.append(frame_name)
            l = Gtk.Label(label="<b>%s</b>" % _(frame_name))
            l.set_use_markup(True)
            self.notebook.append_page(window, l)
            self.notebook.show_all()
        else:
            self.results_clear()
        return self.results_text

    def add_page(self, frame_name="Help"):
        if frame_name not in self.frames:
            text = Gtk.TextView()
            text.set_wrap_mode(Gtk.WrapMode.WORD)
            window = Gtk.ScrolledWindow()
            window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            window.add(text)
            window.set_shadow_type(Gtk.ShadowType.IN)
            self.frames[frame_name] = [[frame_name, window]]
            self.frame_names.append(frame_name)
            l = Gtk.Label(label="<b>%s</b>" % _(frame_name))
            l.set_use_markup(True)
            self.notebook.append_page(window, l)
            self.notebook.show_all()
        else:
            # FIXME: get text
            #
            text = self.frames[frame_name][0][1].something
        return text

    def setup_other_frames(self):
        """Similar to add_option this method takes a frame_name, a
        text string and a Gtk Widget. When the interface is built,
        all widgets with the same frame_name are grouped into a
        GtkFrame. This allows the subclass to create its own sections,
        filling them with its own widgets. The subclass is reponsible for
        all managing of the widgets, including extracting the final value
        before the report executes. This task should only be called in
        the add_user_options task."""
        for key in self.frame_names:
            flist = self.frames[key]
            grid = Gtk.Grid()
            grid.set_column_spacing(12)
            grid.set_row_spacing(6)
            grid.set_border_width(6)
            l = Gtk.Label(label="<b>%s</b>" % key)
            l.set_use_markup(True)
            self.notebook.append_page(grid, l)
            row = 0
            for text, widget in flist:
                widget.set_hexpand(True)
                if text:
                    text_widget = Gtk.Label(label="%s:" % text)
                    text_widget.set_halign(Gtk.Align.START)
                    grid.attach(text_widget, 1, row, 1, 1)
                    grid.attach(widget, 2, row, 1, 1)
                else:
                    grid.attach(widget, 2, row, 1, 1)
                row += 1
        self.notebook.show_all()

    # ------------------------------------------------------------------------
    #
    # Functions related to extending the options
    #
    # ------------------------------------------------------------------------
    def add_user_options(self):
        """Called to allow subclasses add widgets to the dialog form.
        It is called immediately before the window is displayed. All
        calls to add_option or add_frame_option should be called in
        this task."""
        add_gui_options(self)

    def build_menu_names(self, obj):
        return (_("Main window"), self.get_title())


class ToolManagedWindowBatch(tool.BatchTool, ToolManagedWindowBase):
    def __init__(self, dbstate, user, options_class, name, callback=None):
        uistate = user.uistate
        # This constructor will ask a question, set self.fail:
        self.dbstate = dbstate
        self.uistate = uistate
        tool.BatchTool.__init__(self, dbstate, user, options_class, name)
        if not self.fail:
            ToolManagedWindowBase.__init__(
                self, dbstate, uistate, options_class, name, callback
            )


class ToolManagedWindow(tool.Tool, ToolManagedWindowBase):
    def __init__(self, dbstate, uistate, options_class, name, callback=None):
        self.dbstate = dbstate
        self.uistate = uistate
        tool.Tool.__init__(self, dbstate, options_class, name)
        ToolManagedWindowBase.__init__(
            self, dbstate, uistate, options_class, name, callback
        )


# -------------------------------------------------------------------------
#
# UpdateAddons
#
# -------------------------------------------------------------------------
class UpdateAddons(ManagedWindow, AddonPreparation):
    """Retain exact user-selected update entries, dependency results and retries."""

    def __init__(
        self,
        uistate: Any,
        track: list[int],
        addon_update_list: list[Any],
        dbstate: Any = None,
    ) -> None:
        """Show original update groups beside catalogue identity and retained outcomes."""
        self.title = _("Available Gramps Updates for Addons")
        ManagedWindow.__init__(self, uistate, track, self, modal=True)
        self.dbstate = dbstate if dbstate is not None else uistate.viewmanager.dbstate
        self.req = Requirements()
        self._addon_pmgr = GuiPluginManager.get_instance()
        self._addon_preg = PluginRegister.get_instance()
        self._addon_window_open = True
        self._addon_operation: object | None = None
        self._catalogue_request: object | None = None
        self._addon_list: list[dict[str, Any]] = []
        self._addon_completed: dict[tuple[str | None, str], tuple[Any, ...]] = {}
        self._addon_selected_catalogue: dict[str, dict[str, Any]] = {}
        self._addon_progress: Any = None
        self._addon_longop: Any = None
        self._addon_files_attempted = False
        self._addon_stage = _("Waiting for selection")
        self._entries: list[dict[str, Any]] = []
        self.rescan = False
        self.registration_handled = True
        glade = Glade("updateaddons.glade")
        self.set_window(glade.toplevel, None, self.title)
        self.window.set_title(self.title)
        self.setup_configs("interface.updateaddons", 750, 400)
        self.window.connect("destroy", self.cb_destroy_updates)
        glade.get_object("label1").set_text(
            _(
                "I can select add-ons from the enabled project catalogues. Install "
                "Selected prepares their dependencies and retains each result here. "
                "Failures and cancellation keep my selection for explicit retry."
            )
        )
        self.apply_button = glade.get_object("apply")
        self.apply_button.set_sensitive(False)
        self.apply_button.connect("clicked", self.cb_install_selected)
        glade.get_object("cancel").connect("clicked", self.close)
        self.select_all = glade.get_object("select_all")
        self.select_none = glade.get_object("select_none")
        self.select_all.connect("clicked", self.cb_select_all)
        self.select_none.connect("clicked", self.cb_select_none)
        self.list = ListModel(
            glade.get_object("list"),
            [
                {
                    "name": _("Select"),
                    "width": 60,
                    "type": TOGGLE,
                    "visible_col": 6,
                    "editable": True,
                },
                (_("Type"), 1, 180),
                (_("Name"), 2, 200),
                (_("Description"), 3, 200),
                {"name": "", "width": 1},
                {"name": "", "width": 1},
                {"name": "", "type": TOGGLE},
                (_("Project"), 7, 160),
                (_("Outcome"), 8, 190),
            ],
            list_mode="tree",
            select_func=self.cb_read_selected,
        )
        node = None
        first = None
        previous_category = None
        for status, url, metadata in sorted(
            addon_update_list, key=lambda item: (item[0], item[2]["t"])
        ):
            addon = deepcopy(metadata)
            category = _("%(str1)s: %(str2)s") % {
                "str1": status,
                "str2": PTYPE_STR[addon["t"]],
            }
            if category != previous_category:
                node = self.list.add([False, category, "", "", "", "", False, "", ""])
                previous_category = category
            entry = {
                "addon": addon,
                "url": url,
                "key": _addon_release_identity(addon),
                "state": "pending",
                "details": "",
            }
            iterator = self.list.add(
                [
                    False,
                    category,
                    "%s (%s)" % (addon["n"], addon["v"]),
                    addon["d"],
                    url,
                    addon["i"],
                    True,
                    addon.get("_p", ""),
                    _("Pending"),
                ],
                info=entry,
                node=node,
            )
            entry["row"] = Gtk.TreeRowReference.new(
                self.list.model, self.list.model.get_path(iterator)
            )
            self._entries.append(entry)
            if first is None:
                first = iterator
        self.summary = Gtk.Label(label=_("Loading dependency catalogue…"))
        self.summary.set_line_wrap(True)
        self.summary.set_selectable(True)
        self.details = Gtk.TextView()
        self.details.set_editable(False)
        self.details.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.details.get_accessible().set_name(_("Selected add-on operation details"))
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(120)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.details)
        self.expander = Gtk.Expander(label=_("Selected add-on details"))
        self.expander.add(scroll)
        actions = Gtk.Box(spacing=6)
        self.retry_button = Gtk.Button(label=_("Retry Selected"))
        self.retry_button.set_sensitive(False)
        self.retry_button.connect("clicked", self.cb_install_selected)
        refresh = Gtk.Button(label=_("Refresh catalogue"))
        refresh.connect("clicked", self.cb_refresh_catalogue)
        manager = Gtk.Button(label=_("Open Add-on Manager"))
        manager.connect("clicked", self.cb_open_manager)
        for button in (self.retry_button, refresh, manager):
            actions.pack_start(button, False, False, 0)
        content = self.window.get_content_area()
        content.pack_start(self.summary, False, False, 6)
        content.pack_start(self.expander, False, False, 6)
        content.pack_start(actions, False, False, 6)
        if first is not None:
            self.list.selection.select_iter(first)
        self.show()
        self.cb_refresh_catalogue()
        self.window.run()

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Return the original native managed-window menu identity."""
        return self.title, " "

    def _entry_iter(self, entry: dict[str, Any]) -> Any:
        """Resolve the retained row after sorting without keeping stale iterators."""
        path = entry["row"].get_path()
        return self.list.model.get_iter(path) if path is not None else None

    def _set_entry(self, entry: dict[str, Any], state: str, details: str) -> None:
        """Publish one retained outcome without discarding its selected metadata."""
        entry.update(state=state, details=details)
        iterator = self._entry_iter(entry)
        if iterator is None or not self._addon_window_open:
            return
        labels = {
            "pending": _("Pending"),
            "failed": _("Failed — retry available"),
            "completed": _("Module loaded"),
            "restart": _("Restart required"),
        }
        self.list.model.set_value(iterator, 8, labels[state])
        if state in ("completed", "restart"):
            self.list.model.set_value(iterator, 0, False)
            self.list.model.set_value(iterator, 6, False)

    def cb_read_selected(self, selection: Gtk.TreeSelection) -> None:
        """Read the exact selected entry, including its catalogue and complete journal."""
        if not hasattr(self, "details") or not self._addon_window_open:
            return
        model, iterator = selection.get_selected()
        entry = model.get_value(iterator, self.list.data_index) if iterator else None
        if not entry:
            self.details.get_buffer().set_text("")
            return
        addon = entry["addon"]
        text = _("%(name)s (%(id)s), version %(version)s") % {
            "name": addon["n"],
            "id": addon["i"],
            "version": addon["v"],
        }
        text += "\n\n" + _("Project: %s") % addon.get("_p", "")
        text += "\n" + _("Catalogue: %s") % addon.get("_u", "")
        text += "\n" + _("Archive: %s") % entry["url"]
        text += "\n\n" + entry["details"]
        self.details.get_buffer().set_text(text)

    def cb_select_all(self, button: Gtk.Button) -> None:
        """Select every unfinished entry, keeping completed steps unselected."""
        if self._addon_operation is not None:
            return
        for entry in self._entries:
            iterator = self._entry_iter(entry)
            if iterator is not None and entry["state"] not in ("completed", "restart"):
                self.list.model.set_value(iterator, 0, True)
        self.list.tree.expand_all()

    def cb_select_none(self, button: Gtk.Button) -> None:
        """Clear choices without changing any completed or retained outcome."""
        if self._addon_operation is not None:
            return
        self.list.model.foreach(update_rows, False)
        self.list.tree.expand_all()

    def cb_refresh_catalogue(self, button: Gtk.Button | None = None) -> None:
        """Read the complete dependency catalogue without losing notification choices."""
        if self._addon_operation is not None or not self._addon_window_open:
            return
        request = object()
        self._catalogue_request = request
        self.summary.set_text(_("Loading dependency catalogue…"))
        self.apply_button.set_sensitive(False)
        self.retry_button.set_sensitive(False)

        def cb_catalogue(addons: list[dict[str, Any]], error: Exception | None) -> None:
            """Publish only the current owner's catalogue read."""
            if not self._addon_window_open or self._catalogue_request is not request:
                return
            self._catalogue_request = None
            if error is not None:
                self.summary.set_text(_("Catalogue refresh failed: %s") % str(error))
            else:
                self._addon_list = deepcopy(addons)
                self.summary.set_text(
                    _(
                        "Select entries to install. Completed outcomes remain available; "
                        "changed catalogue entries require a fresh Add-on Manager selection."
                    )
                )
            usable = bool(self._addon_list)
            self.apply_button.set_sensitive(usable)
            self.retry_button.set_sensitive(
                usable and any(entry["state"] == "failed" for entry in self._entries)
            )

        GetAddons(cb_catalogue).start()

    def cb_open_manager(self, button: Gtk.Button) -> None:
        """Offer the original catalogue workflow for deliberately reviewed new entries."""
        if self._addon_operation is None and self._addon_window_open:
            try:
                AddonManager(self.dbstate, self.uistate, self.track)
            except WindowActiveError:
                pass

    def _addon_checkpoint(self) -> None:
        """Service cancellation only between native synchronous preparation steps."""
        if self._addon_longop is not None and self._addon_longop.should_cancel():
            raise InterruptedError(_("Installation was cancelled between steps."))
        if self._addon_progress is not None:
            self._addon_progress._get_dlg()._process_events()
        if self._addon_longop is not None and self._addon_longop.should_cancel():
            raise InterruptedError(_("Installation was cancelled between steps."))

    def _publish_completed(self) -> None:
        """Retain selected dependencies already completed as part of another entry."""
        for entry in self._entries:
            completed = self._addon_completed.get(
                _addon_source_identity(entry["addon"])
            )
            if (
                completed is not None
                and all(
                    completed[0].get(field) == entry["addon"].get(field)
                    for field in ("v", "z")
                )
                and (
                    self._addon_preg.get_plugin(entry["addon"]["i"]) is completed[3]
                    and plugin_identity(completed[3]) == completed[4]
                )
            ):
                self._set_entry(
                    entry,
                    "restart" if completed[1].restart else "completed",
                    completed[2],
                )

    def cb_install_selected(self, button: Gtk.Button) -> None:
        """Freeze choices, reject conflicting IDs and retain every partial batch result."""
        if self._addon_operation is not None or not self._addon_window_open:
            return
        selected = [
            entry
            for entry in self._entries
            if entry["state"] not in ("completed", "restart")
            and self.list.model.get_value(self._entry_iter(entry), 0)
        ]
        if not selected:
            self.summary.set_text(_("No unfinished add-ons are selected."))
            return
        by_id: dict[str, dict[str, Any]] = {}
        for entry in selected:
            addon = entry["addon"]
            previous = by_id.get(addon["i"])
            if (
                previous is not None
                and _addon_release_identity(previous) != entry["key"]
            ):
                self.summary.set_text(
                    _(
                        "Select one catalogue entry for each native plug-in ID. "
                        "Conflicting selection: %s"
                    )
                    % addon["i"]
                )
                return
            by_id[addon["i"]] = deepcopy(addon)
        token = object()
        self._addon_operation = token
        self._addon_selected_catalogue = by_id
        self._addon_longop = LongOpStatus(
            _("Preparing selected add-ons…"), len(selected), 1, can_cancel=True
        )
        self._addon_progress = ProgressMonitor(
            GtkProgressDialog, (self.title, self.window, Gtk.DialogFlags.MODAL)
        )
        self._addon_progress.add_op(self._addon_longop)
        facade = self._addon_progress._status_stack[-1]
        progress_dialog = self._addon_progress._get_dlg()
        facade.active = True
        facade.pbar_idx = progress_dialog.add(self._addon_longop)
        progress_dialog.show()
        self.list.tree.set_sensitive(False)
        self.apply_button.set_sensitive(False)
        self.retry_button.set_sensitive(False)
        self.select_all.set_sensitive(False)
        self.select_none.set_sensitive(False)
        failed_ids: set[str] = set()
        cancelled = False
        try:
            # Resolve every selected graph before this batch changes any files.
            for entry in selected:
                self._current_operation(token)
                self._current_archive(entry["addon"])
                if (
                    entry["url"]
                    != entry["addon"]["_u"] + "/download/" + entry["addon"]["z"]
                ):
                    raise ValueError(
                        _("The offered archive differs from its catalogue entry.")
                    )
                self._resolve_addon_plan(entry["addon"])
            if not config.get("behavior.do-not-show-previously-seen-addon-updates"):
                config.get("behavior.previously-seen-addon-updates")[:] = []
            for entry in self._entries:
                iterator = self._entry_iter(entry)
                if (
                    entry not in selected
                    and iterator is not None
                    and entry["state"] == "pending"
                ):
                    addon_id = entry["addon"]["i"]
                    seen = config.get("behavior.previously-seen-addon-updates")
                    if addon_id not in seen:
                        seen.append(addon_id)
            for entry in selected:
                self._current_operation(token)
                if entry["state"] in ("completed", "restart"):
                    self._addon_longop.heartbeat()
                    continue
                report: list[str] = []
                self._addon_files_attempted = False
                self._addon_stage = _("Resolving dependencies")
                self._addon_current_id = entry["addon"]["i"]
                try:
                    plan = self._resolve_addon_plan(entry["addon"])
                    if any(node.addon["i"] in failed_ids for node in plan):
                        self._set_entry(
                            entry,
                            "pending",
                            _(
                                "A required dependency failed earlier in this batch. "
                                "This entry has not been retried automatically."
                            ),
                        )
                        self._addon_longop.heartbeat()
                        continue
                    self.execute_addon(entry["addon"], token, report)
                except InterruptedError:
                    cancelled = True
                    report.append(_("Cancelled at: %s") % self._addon_stage)
                    self._set_entry(entry, "pending", "\n\n".join(report))
                    break
                except Exception as error:
                    failed_ids.add(self._addon_current_id)
                    report.extend((_("Stopped at: %s") % self._addon_stage, str(error)))
                    if (
                        isinstance(error, subprocess.CalledProcessError)
                        and error.output
                    ):
                        report.append(
                            error.output.decode(errors="replace")
                            if isinstance(error.output, bytes)
                            else str(error.output)
                        )
                    report.append(
                        _(
                            "Completed steps remain. Files may already have changed; "
                            "review these details before explicitly retrying."
                        )
                    )
                    self._set_entry(entry, "failed", "\n\n".join(report))
                finally:
                    self.rescan = self.rescan or self._addon_files_attempted
                    if self._addon_window_open:
                        self._publish_completed()
                self._addon_longop.heartbeat()
        except InterruptedError:
            cancelled = True
        except Exception as error:
            for entry in selected:
                if entry["state"] not in ("completed", "restart"):
                    self._set_entry(entry, "failed", str(error))
        finally:
            if not self._addon_longop.was_cancelled():
                self._addon_longop.end()
            self._addon_longop = None
            self._addon_progress = None
            self._addon_operation = None
            self._addon_selected_catalogue.clear()
            if self._addon_window_open:
                self.list.tree.set_sensitive(True)
                self.select_all.set_sensitive(True)
                self.select_none.set_sensitive(True)
                self.apply_button.set_sensitive(bool(self._addon_list))
                self.retry_button.set_sensitive(
                    any(entry["state"] in ("pending", "failed") for entry in selected)
                )
                self.summary.set_text(
                    _(
                        "Batch cancelled. Completed steps remain; untouched selected "
                        "entries are still pending."
                    )
                    if cancelled
                    else _(
                        "Batch finished. Review individual outcomes and explicitly "
                        "retry unfinished selected entries."
                    )
                )
                self.expander.set_expanded(True)
                self.cb_read_selected(self.list.selection)
                self.retry_button.grab_focus()
        if self._addon_window_open and self.rescan:
            try:
                self._addon_pmgr.emit("plugins-reloaded")
            except Exception as error:
                self.summary.set_text(
                    _("Files changed; interface notification failed: %s") % str(error)
                )

    def cb_destroy_updates(self, window: Gtk.Window) -> None:
        """Retire catalogue callbacks, private results and further batch operations."""
        self._addon_window_open = False
        self._catalogue_request = None
        self._addon_operation = None
        if self._addon_longop is not None:
            self._addon_longop.cancel()
        self._addon_completed.clear()
        self._addon_selected_catalogue.clear()
        self._entries.clear()
        self._addon_list.clear()
        self.details.get_buffer().set_text("")


# -------------------------------------------------------------------------
#
# Local Functions
#
# -------------------------------------------------------------------------
def update_rows(model, path, iter, user_data):
    """
    Update the rows of a model.
    """
    # path: (8,)   iter: <GtkTreeIter at 0xbfa89fa0>
    # path: (8, 0) iter: <GtkTreeIter at 0xbfa89f60>
    if len(path.get_indices()) == 2:
        row = model[path]
        row[0] = user_data
        model.row_changed(path, iter)


def get_count(addon_update_list, category):
    """
    Get the count of matching category items.
    """
    count = 0
    for status, plugin_url, plugin_dict in addon_update_list:
        if plugin_dict["t"] == category and plugin_url:
            count += 1
    return count
