#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2005-2007  Donald N. Allingham
# Copyright (C) 2008-2009  Gary Burton
# Copyright (C) 2009       Doug Blank <doug.blank@gmail.com>
# Copyright (C) 2023       Christopher Horn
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
This package implements access to Gramps configuration.
"""

# ---------------------------------------------------------------
#
# Python modules
#
# ---------------------------------------------------------------
from __future__ import annotations
import ast
import configparser
import copy
import errno
import logging
import os
import stat
import sys
import tempfile
import time
from io import StringIO
from typing import Any, Callable, Literal, TextIO, overload

# ---------------------------------------------------------------
#
# Gramps modules
#
# ---------------------------------------------------------------
from ..const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
ConfigCallback = Callable[["ConfigManager", int, str, None], object]


def clean_up(parser: configparser.RawConfigParser) -> None:
    """Release loaded sections without mutating private parser internals."""
    parser.clear()


def safe_eval(exp: str) -> object:
    """Decode a stored Python literal without executing configuration text."""
    return ast.literal_eval(exp)


def _stored_switch(value: object) -> bool | None:
    """Read explicit switch values, including legacy integer and string forms."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        return {"true": True, "false": False, "1": True, "0": False}.get(
            value.casefold()
        )
    return None


def _addon_projects(rows: list[object]) -> list[list[str | bool]]:
    """Keep editable add-on sources without activating ambiguous entries."""
    projects: list[list[str | bool]] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            logging.warning("Ignoring an incomplete add-on project")
            continue
        name, address, active = row
        if (
            not isinstance(name, str)
            or not isinstance(address, str)
            or not address.strip()
        ):
            logging.warning("Ignoring an invalid add-on project")
            continue
        projects.append([name, address, _stored_switch(active) is True])
    return projects


# ---------------------------------------------------------------
#
# ConfigManager
#
# ---------------------------------------------------------------
class ConfigManager:
    """
    Class to construct the singleton CONFIGMAN where all
    settings are stored.
    """

    PLUGINS: dict[str, ConfigManager] = {}

    def __init__(
        self, filename: str | os.PathLike[str] | None = None, plugins: str | None = None
    ) -> None:
        """
        Configure manager constructor takes an optional filename, and
        plugin path.

        The data dictionary stores the settings::

           self.data[section][setting] = value

        The value has a type that matches the default. It is an error
        to attempt to set the setting to a different type. To change
        the type, you must re-register the setting, and re-set the
        value. Values can be any simple type in Python (except,
        currently longs, which are saved as ints to avoid type
        errors). This includes: str, int, list, tuple, dict, float,
        etc. Of course, composite types must themselves be composed of
        simple types.

        The default values are given in Python code and stored here
        on start-up::

           self.default[section][setting] = default_value

        Callbacks are stored as callables here::

           self.callbacks[section][setting] = (id, func)

        The default filename (usually the one you are reading from)
        is stored as self.filename. However, you can save to another
        filename using self.save(otherfilename).

        :param filename: (if given) is a fullpath.
        :param plugins: (if given) is a relative path to filename.

        """
        self._cb_id = 0  # callback id counter
        self._callback_keys: dict[int, tuple[str, str]] = {}
        self.config_path = (
            os.path.dirname(os.path.abspath(filename)) if filename else os.getcwd()
        )
        self.filename = filename  # fullpath and filename, or None
        self.plugins = plugins  # relative directory name, or None
        self.callbacks: dict[str, dict[str, list[tuple[int, ConfigCallback]]]] = {}
        self.default: dict[str, dict[str, object]] = {}
        self.data: dict[str, dict[str, object]] = {}
        self.reset()

    def register_manager(
        self,
        name: str,
        override: str | ConfigManager = "",
        use_plugins_path: bool = True,
        use_config_path: bool = False,
    ) -> ConfigManager:
        """
        Register a plugin manager.

        :param name: is used as the key of the config manager singleton. It is
                     also be used as the base filename (unless an override is
                     given, or use_config_path or use_plugins_path is True).
        :param override: is used to override the default location of the .ini
                         file.
        :param use_config_path: if True, use this ConfigManager's path as the
                                new manager's path, ignoring any path given in
                                override.

        Override is either:

        - a full path+filename ending in .ini
        - a filename ending in .ini
        - a dir path to put ini file into
        - a full path+filename to get dir to put ini file into
        - a ConfigManager instance

        Examples::

          >>> config.register_manager("Simple", use_plugins_path=False)
          # will use the calling programs directory, and "Simple.ini"
          >>> config.register_manager("Simple", __file__,
                                      use_plugins_path=False)
          # will use the __file__'s directory, and "Simple.ini"
          >>> config.register_manager("Simple", "c:\\temp",
                                      use_plugins_path=False)
          # will use the given directory, "c:\\temp\\Simple.ini"
          >>> config.register_manager("Simple", use_config_path=True)
          # will use config's path: ~/.gramps/gramps32/Simple.ini
          >>> config.register_manager("Simple", "Other.ini")
          # will use config + plugins path: ~/.gramps/gramps32/plugins/Other.ini
          >>> config.register_manager("Simple", "/tmp/Other.ini",
                                      use_plugins_path=False)
          # will use /tmp/Other.ini
        """
        if isinstance(override, str):  # directory or filename
            if override:
                path, ininame = os.path.split(os.path.abspath(override))
            else:
                path, ininame = os.path.split(sys._getframe(1).f_code.co_filename)
            if not ininame.endswith(".ini"):
                ininame = f"{name}.ini"
            if use_config_path:
                path = self.config_path
            elif use_plugins_path:
                if self.plugins is None:
                    raise TypeError(_("No plug-in settings directory is configured."))
                path = os.path.join(self.config_path, self.plugins)
            filename = os.path.join(path, ininame)
            plugin = ConfigManager(filename)
        elif isinstance(override, ConfigManager):
            plugin = override
        else:
            raise AttributeError("plugin needs to be a file or ConfigManager")
        ConfigManager.PLUGINS[name] = plugin
        return ConfigManager.PLUGINS[name]

    def get_manager(self, name: str) -> ConfigManager:
        """
        Return manager for a plugin.
        """
        if name in ConfigManager.PLUGINS:
            return ConfigManager.PLUGINS[name]
        raise AttributeError(f"config '{name}': does not exist")

    def has_manager(self, name: str) -> bool:
        """
        Check if have manager for a plugin.
        """
        return name in ConfigManager.PLUGINS

    def init(self) -> None:
        """
        Either loads from an existing ini file, or saves to it.
        """
        if self.filename:
            if os.path.exists(self.filename):
                self.load()
            else:
                self.save()

    def __getitem__(self, item: str) -> Any:
        """
        For item access, such as config["interface.dont-ask"]
        """
        return self.get(item)

    def __setitem__(self, item: str, value: object) -> None:
        """
        For item assignment, such as config["interface.dont-ask"] = True
        """
        self.set(item, value)

    def reset(self, key: str | None = None) -> None:
        """
        Resets one, a section, or all settings values to their defaults.
        This does not disconnect callbacks.
        """
        if key is None:
            section = None
            setting = None
        elif "." in key:
            section, setting = key.split(".", 1)
        else:  # key is not None and doesn't have a "."
            section = key
            setting = None

        # Now, do the reset on the right parts:
        if section is None:
            self.data = {}
            for section in self.default:
                self.data[section] = {}
                for setting in self.default[section]:
                    self.data[section][setting] = copy.deepcopy(
                        self.default[section][setting]
                    )
        elif setting is None:
            self.data[section] = {}
            for setting in self.default[section]:
                self.data[section][setting] = copy.deepcopy(
                    self.default[section][setting]
                )
        else:
            self.data[section][setting] = copy.deepcopy(self.default[section][setting])
        # Callbacks are still connected

    def get_sections(self) -> list[str]:
        """
        Return all section names.
        """
        return list(self.data.keys())

    def get_section_settings(self, section: str) -> list[str]:
        """
        Return all section setting names.
        """
        return list(self.data[section].keys())

    def load(
        self, filename: str | os.PathLike[str] | None = None, oldstyle: bool = False
    ) -> None:
        """
        Loads an .ini into self.data.
        """
        if filename is None:
            filename = self.filename
        if filename and os.path.exists(filename):
            parser = configparser.RawConfigParser()
            try:  # see bugs 5356, 5490, 5591, 5651, 5718, etc.
                parser.read(filename, encoding="utf8")
            except (
                configparser.DuplicateOptionError,
                configparser.DuplicateSectionError,
            ) as err:
                logging.warning(
                    "WARNING: duplicate entry in %s (%s) -- recovering settings",
                    filename,
                    str(err),
                )
                parser = configparser.RawConfigParser(strict=False)
                try:
                    parser.read(filename, encoding="utf8")
                except Exception as retry_err:
                    msg1 = _(
                        "WARNING: could not parse file:\n%(file)s\n"
                        "because %(error)s -- recreating it\n"
                    ) % {"file": filename, "error": str(retry_err)}
                    logging.warning(msg1)
                    return
            except Exception as err:
                msg1 = _(
                    "WARNING: could not parse file:\n%(file)s\n"
                    "because %(error)s -- recreating it\n"
                ) % {"file": filename, "error": str(err)}
                logging.warning(msg1)
                return

            if oldstyle:
                loader = self._load_oldstyle_section
            else:
                loader = self._load_section

            for section in parser.sections():
                name = section.lower()
                if name not in self.data:
                    self.data[name] = {}
                loader(section, parser)

            clean_up(parser)

    def _load_section(self, section: str, parser: configparser.RawConfigParser) -> None:
        """
        Load a section of an .ini file into self.data
        """
        name = section.lower()
        for option in parser.options(section):
            raw_value = get_raw_value(parser, section, option)
            setting = option.lower()

            try:
                value = safe_eval(raw_value)
            except (ValueError, SyntaxError, TypeError, RecursionError, OverflowError):
                logging.warning("Ignoring a malformed setting in the configuration")
                continue

            self._load_setting(name, setting, value)

    def _load_oldstyle_section(
        self, section: str, parser: configparser.RawConfigParser
    ) -> None:
        """
        Load a section of an .ini file into self.data
        """
        name = section.lower()
        for option in parser.options(section):
            raw_value = get_raw_value(parser, section, option)
            setting = option.lower()

            ####################### Upgrade from oldstyle < 3.2
            # Oldstyle didn't mark setting type, but had it
            # set in preferences. New style gets it from evaling
            # the setting's value
            #######################
            # if we know this setting, convert type
            key = f"{name}.{setting}"
            if self.has_default(key):
                vtype = type(self.get_default(key))
                if vtype == bool:
                    value = raw_value in ["1", "True"]
                elif vtype == list:
                    logging.warning("WARNING: ignoring old key '%s'", key)
                    continue  # there were no lists in oldstyle
                else:
                    try:
                        value = vtype(raw_value)
                    except (ValueError, TypeError, OverflowError):
                        logging.warning("Ignoring an invalid legacy setting: %s", key)
                        continue
            else:
                # else, ignore it
                logging.warning("WARNING: ignoring old key '%s'", key)
                continue  # with next setting
            ####################### End upgrade code
            self._load_setting(name, setting, value)

    def _load_setting(self, name: str, setting: str, value: object) -> None:
        """Apply one registered value or retain an extension's literal setting."""
        if name in self.default and setting in self.default[name]:
            if isinstance(self.default[name][setting], bool):
                value = _stored_switch(value)
                if value is None:
                    logging.warning("Ignoring an invalid switch: %s.%s", name, setting)
                    self.data[name][setting] = self.default[name][setting]
                    return
            elif (
                name == "behavior"
                and setting == "addons-projects"
                and isinstance(value, list)
            ):
                value = _addon_projects(value)
            if self.check_type(self.default[name][setting], value):
                self.data[name][setting] = value
            else:
                logging.warning(
                    "WARNING: ignoring key with wrong type "
                    "'%s.%s' %s needed instead of %s",
                    name,
                    setting,
                    type(self.data[name][setting]),
                    type(value),
                )
        else:
            # this could be a third-party setting; add it:
            self.data[name][setting] = value

    def save(
        self, filename: str | os.PathLike[str] | None = None, comments: object = None
    ) -> None:
        """
        Saves the current section/settings to an .ini file. Optional filename
        will override the default filename to save to, if given.
        """
        self._save(filename, comments)

    def save_with_result(
        self, filename: str | os.PathLike[str] | None = None, comments: object = None
    ) -> bool:
        """Save settings and report whether they were written successfully."""
        try:
            return self._save(filename, comments)
        except OSError as err:
            target = self.filename if filename is None else filename
            logging.warning("Failed to save %s because %s", target, str(err))
            return False

    def _save(
        self, filename: str | os.PathLike[str] | None = None, comments: object = None
    ) -> bool:
        """Stage complete native settings and preserve the previous file on failure."""
        if filename is None:
            filename = self.filename
        if not filename:
            return False
        temporary = None
        try:
            # Resolve an existing symlink so saving does not replace the link.
            target = os.path.realpath(os.path.abspath(filename))
            directory = os.path.dirname(target)
            values = copy.deepcopy(self.data)
            defaults = copy.deepcopy(self.default)
            output = StringIO()
            output.write(";; Gramps key file\n")
            output.write(
                ";; Automatically created at "
                f"{time.strftime('%Y/%m/%d %H:%M:%S')}\n\n"
            )
            write_comments(output, comments)
            for section in sorted(values):
                output.write(f"[{section}]\n")
                section_defaults = defaults.get(section, {})
                deduped: dict[str, tuple[str, object, bool]] = {}
                for key in sorted(values[section]):
                    value = values[section][key]
                    is_default = (
                        key in section_defaults and value == section_defaults[key]
                    )
                    lower = key.lower()
                    existing = deduped.get(lower)
                    if (
                        existing is None
                        or (existing[2] and not is_default)
                        or (existing[2] == is_default and key == lower)
                    ):
                        deduped[lower] = (lower, value, is_default)
                for lower_key in sorted(deduped):
                    _key, value, is_default = deduped[lower_key]
                    prefix = ";;" if is_default else ""
                    # Preserve the native integer representation, including bools.
                    if isinstance(value, int):
                        value = int(value)
                    output.write(f"{prefix}{lower_key}={repr(value)}\n")
                output.write("\n")
            os.makedirs(directory, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(
                prefix=".gramps-config-",
                suffix=".tmp",
                dir=directory,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as staged:
                preserve_config_permissions(temporary, target)
                staged.write(output.getvalue())
                staged.flush()
                os.fsync(staged.fileno())
            replace_config_file(temporary, target)
            temporary = None
            return True
        except (AttributeError, TypeError):
            # Invalid caller-supplied comments or values are programming
            # errors, not save failures; preserve the historical contract.
            raise
        except Exception as error:
            # Configuration may contain credentials; do not log serialised values
            # or exception messages containing a failed value's representation.
            logging.warning("Failed to save %s (%s)", filename, type(error).__name__)
            return False
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    logging.warning(
                        "Could not remove staged configuration %s", temporary
                    )

    @overload
    def get(self, key: Literal["interface.toolbar-style"]) -> int:
        """Return the selected native toolbar style."""
        ...

    @overload
    def get(
        self,
        key: Literal[
            "behavior.addons-allow-install",
            "familysearch.website-writes",
            "interface.modern-workspace",
        ],
    ) -> bool:
        """Return a desktop preference switch."""
        ...

    @overload
    def get(self, key: str) -> Any:
        """Use the type registered at runtime for arbitrary extension keys."""
        ...

    def get(self, key: str) -> Any:
        """
        Get the setting's value. raise an error if an invalid section.setting.
        Key is a string in the "section.setting" format.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError as error:
            raise AttributeError(
                f"Invalid config section.setting name: '{key}'"
            ) from error

        self._validate_section_and_setting(section, setting)
        return self.data[section][setting]

    def _validate_section_and_setting(self, section: str, setting: str) -> None:
        """
        Validate section and setting present in the loaded data.
        """
        if section not in self.data:
            raise AttributeError(f"No such config section name: '{section}'")
        if setting not in self.data[section]:
            raise AttributeError(f"No such config setting name: '{section}.{setting}'")

    def is_set(self, key: str) -> bool:
        """
        Does the setting exist? Returns True if does, False otherwise.
        Key is a string in the "section.setting" format.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError:
            return False

        if section not in self.data:
            return False
        if setting not in self.data[section]:
            return False
        return True

    def has_default(self, key: str) -> bool:
        """
        Does the setting have a default value? Returns True if it does,
        False otherwise. Key is a string in the "section.setting" format.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError:
            return False

        if section not in self.default:
            return False
        if setting not in self.default[section]:
            return False
        return True

    def get_default(self, key: str) -> Any:
        """
        Get the setting's default value. Raises an error if invalid key is
        give. Key is a string in the "section.setting" format.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError as error:
            raise AttributeError(
                f"Invalid config section.setting name: '{key}'"
            ) from error

        if section not in self.default:
            raise AttributeError(f"No such config section name: '{section}'")
        if setting not in self.default[section]:
            raise AttributeError(f"No such config setting name: '{section}.{setting}'")
        return self.default[section][setting]

    def register(self, key: str, default: object) -> None:
        """
        Register a section.setting, and set the default.
        Will overwrite any previously set default, and set setting if not one.
        The default value deterimines the type of the setting.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError as error:
            raise AttributeError(
                f"Invalid config section.setting name: '{key}'"
            ) from error

        if section not in self.data:
            self.data[section] = {}
        if section not in self.default:
            self.default[section] = {}
        if section not in self.callbacks:
            self.callbacks[section] = {}
        if setting not in self.callbacks[section]:
            self.callbacks[section][setting] = []
        # Add the default value to settings, if not exist:
        if setting not in self.data[section]:
            self.data[section][setting] = default
        # Set the default, regardless:
        self.default[section][setting] = copy.deepcopy(default)

    def connect(self, key: str, func: ConfigCallback) -> int:
        """
        Connect a callback func that gets called when key is changed.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError as error:
            raise AttributeError(
                f"Invalid config section.setting name: '{key}'"
            ) from error

        self._validate_section_and_setting(section, setting)
        self._cb_id += 1
        self.callbacks[section][setting].append((self._cb_id, func))
        self._callback_keys[self._cb_id] = (section, setting)
        return self._cb_id

    def disconnect(self, callback_id: int) -> None:
        """
        Removes a callback given its callback ID. The ID is generated and
        returned when the function is connected to the key (section.setting).
        """
        key = self._callback_keys.pop(callback_id, None)
        if key is not None:
            section, setting = key
            callbacks = self.callbacks[section][setting]
            for index, (identifier, _) in enumerate(callbacks):
                if callback_id == identifier:
                    del callbacks[index]
                    return

    def emit(self, key: str) -> None:
        """
        Emits the signal "key" which will call the callbacks associated
        with that setting.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError as error:
            raise AttributeError(
                f"Invalid config section.setting name: '{key}'"
            ) from error

        if section not in self.callbacks:
            raise AttributeError(f"No such config section name: '{section}'")
        if setting not in self.callbacks[section]:
            raise AttributeError(f"No such config setting name: '{section}.{setting}'")
        callbacks = self.callbacks[section][setting]
        for identifier, func in tuple(callbacks):
            if identifier in self._callback_keys:
                func(self, 0, str(self.data[section][setting]), None)

    def set(self, key: str, value: object) -> None:
        """
        Set the setting's value. There are only two ways to get into
        the data dictionary: via the :meth:`load` method that reads a file,
        or from this method.
        """
        try:
            section, setting = key.split(".", 1)
        except ValueError as error:
            raise AttributeError(
                f"Invalid config section.setting name: '{key}'"
            ) from error

        self._validate_section_and_setting(section, setting)

        # Check value to see if right type:
        if self.has_default(key):
            if not self.check_type(self.get_default(key), value):
                raise AttributeError(
                    f"attempting to set '{key}' to wrong type "
                    f"'{type(value)}'; should be "
                    f"'{type(self.get_default(key))}'"
                )
        if setting in self.data[section] and self.data[section][setting] == value:
            # Do nothing if existed and is the same
            pass
        else:
            # Set the value:
            self.data[section][setting] = value
            # Only call callback if the value changed!
            if section in self.callbacks and setting in self.callbacks[section]:
                self.emit(key)

    def check_type(self, value1: object, value2: object) -> bool:
        """
        Check if value1 and value2 are different types.
        """
        type1 = type(value1)
        type2 = type(value2)
        if type1 == type2:
            return True
        if isinstance(value1, str) and isinstance(value2, str):
            return True
        if type1 in [int, float] and type2 in [int, float]:
            return True
        return False


def destination_state(path: str) -> tuple[int, ...] | None:
    """Reject redirects and remember the regular file reviewed for replacement."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not os.access(path, os.W_OK)
    ):
        raise OSError(_("Select a writable regular file: %s") % path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def preserve_config_permissions(staged: str, target: str) -> None:
    """Protect staged settings before writing using the existing file's permissions."""
    if not os.path.exists(target):
        return
    if os.name != "nt":
        os.chmod(staged, stat.S_IMODE(os.stat(target).st_mode))
        return
    import ctypes
    from ctypes import wintypes

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    read_security = security.GetFileSecurityW
    read_security.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    read_security.restype = wintypes.BOOL
    write_security = security.SetFileSecurityW
    write_security.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID)
    write_security.restype = wintypes.BOOL
    dacl_information = 0x00000004
    protected_dacl_information = 0x80000000
    size = wintypes.DWORD()
    if not read_security(target, dacl_information, None, 0, ctypes.byref(size)):
        if ctypes.get_last_error() != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise ctypes.WinError(ctypes.get_last_error())
    descriptor = ctypes.create_string_buffer(size.value)
    if not read_security(
        target,
        dacl_information,
        descriptor,
        size.value,
        ctypes.byref(size),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    # Stop a broader inherited directory ACL from widening the staged file.
    # The destination's original security metadata is retained by ReplaceFileW.
    if not write_security(
        staged,
        dacl_information | protected_dacl_information,
        descriptor,
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def _windows_replace(staged: str, target: str, backup: str) -> None:
    """Ask Windows to preserve the replaced file until publication succeeds."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    replace = kernel.ReplaceFileW
    replace.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
    )
    replace.restype = wintypes.BOOL
    if not replace(target, staged, backup, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _replace_with_recovery(staged: str, target: str) -> None:
    """Restore a displaced original without overwriting a concurrent Windows save."""
    previous = os.lstat(target)
    parent = os.path.dirname(os.path.abspath(target))
    folder = tempfile.mkdtemp(prefix=".gramps-previous-", dir=parent)
    backup = os.path.join(folder, "original")
    try:
        try:
            _windows_replace(staged, target, backup)
        except OSError:
            if not os.path.lexists(target) and os.path.lexists(backup):
                if os.path.samestat(previous, os.lstat(backup)):
                    os.rename(backup, target)
            raise
        try:
            if os.path.samestat(previous, os.lstat(backup)):
                os.unlink(backup)
        except FileNotFoundError:
            return
        except OSError:
            LOG.warning(_("The previous file could not be removed after saving."))
    finally:
        try:
            os.rmdir(folder)
        except OSError:
            LOG.warning(
                _("Check the recovery folder beside the destination: %s"),
                os.path.basename(folder),
            )


def replace_config_file(staged: str, target: str) -> None:
    """Replace a complete file while retaining an existing Windows file's ACL."""
    if os.name != "nt":
        os.replace(staged, target)
    elif os.path.lexists(target):
        _replace_with_recovery(staged, target)
    else:
        os.rename(staged, target)


def get_raw_value(
    parser: configparser.RawConfigParser, section: str, option: str
) -> str:
    """
    Prepare and return raw value.
    """
    raw_value = parser.get(section, option).strip()
    if raw_value[:2] == "u'":
        raw_value = raw_value[1:]
    elif raw_value.startswith("["):
        raw_value = raw_value.replace(", u'", ", '")
        raw_value = raw_value.replace("[u'", "['")
    return raw_value


def write_comments(output_file: TextIO, comments: object) -> None:
    """
    Sanity check and write comments out to a .ini file.
    """
    if comments:
        if not isinstance(comments, list):
            raise AttributeError("Comments should be a list")

        output_file.write("\n")
        for comment in comments:
            if not isinstance(comment, str):
                raise AttributeError("Comment should be a string")
            clean_comment = comment.strip("; \n")
            output_file.write(f";; {clean_comment}\n")
