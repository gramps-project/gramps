#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009 B. Malengier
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
General utility functions useful for the generic plugin system
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import datetime
import json
import logging
import os
import stat
import sys
import tarfile
import zipfile
import zlib
from contextlib import closing
from http.client import HTTPException
from io import BytesIO
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from typing import IO, Any, Callable

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..config import config
from ..const import GRAMPS_LOCALE as glocale
from ..const import USER_PLUGINS
from . import BasePluginManager
from ._pluginreg import make_environment, valid_plugin_version

LOG = logging.getLogger(".gen.plug")

_ = glocale.translation.sgettext


# -------------------------------------------------------------------------
#
# Local utility functions for gen.plug
#
# -------------------------------------------------------------------------
def version_str_to_tup(sversion, positions):
    """
    Given a string version and positions count, returns a tuple of
    integers.

    >>> version_str_to_tup("1.02.9", 2)
    (1, 2)
    """
    try:
        tup = tuple(map(int, sversion.split(".")))
        tup += (0,) * (positions - len(tup))
    except:
        tup = (0,) * positions
    return tup[:positions]


class FakeRegistrar:
    """
    Fakes ``register`` and ``newplugin``.
    """

    def __init__(self):
        self.results = []

    @property
    def newplugin(self):
        class _newplugin:
            """
            Fake newplugin.
            """

            def __init__(inner_self):
                self.results.append({})

            def __setattr__(inner_self, attr, value):
                self.results[-1][attr] = value

        return _newplugin

    def register(self, ptype, **kwargs):
        """
        Fake registration. Side-effect sets results to kwargs.
        """
        retval = {"ptype": ptype}
        retval.update(kwargs)
        # Get the results back to calling function
        self.results.append(retval)


class Zipfile:
    """
    Class to duplicate the methods of tarfile.TarFile, for Python 2.5.
    """

    def __init__(self, buffer):
        import zipfile

        self.buffer = buffer
        self.zip_obj = zipfile.ZipFile(buffer)

    def extractall(self, path: str, members: list[str] | None = None) -> None:
        """Keep the legacy adapter on the same guarded installation path."""
        files = _addon_files(self.zip_obj)
        if members is not None:
            files = {Path(name): files[Path(name)] for name in members}
        _install_files(Path(path), files)

    def extractfile(self, name):
        """
        Extract a name from the zip file.

        >>> Zipfile(buffer).extractfile("Dir/dile.py").read()
        <Contents>
        """

        class ExtractFile:
            """
            Simple class to extract a file
            """

            def __init__(self, zip_obj, name):
                self.zip_obj = zip_obj
                self.name = name

            def read(self):
                data = self.zip_obj.read(self.name)
                del self.zip_obj
                return data

        return ExtractFile(self.zip_obj, name)

    def close(self):
        """
        Close the zip object.
        """
        self.zip_obj.close()

    def getnames(self):
        """
        Get the files and directories of the zipfile.
        """
        return self.zip_obj.namelist()

    def get_paths(self, items):
        """
        Get the directories from the items.
        """
        return (name for name in items if self.is_path(name) and not self.is_file(name))

    def get_files(self, items):
        """
        Get the files from the items.
        """
        return (name for name in items if self.is_file(name))

    def is_path(self, name):
        """
        Is the name a path?
        """
        return os.path.split(name)[0]

    def is_file(self, name):
        """
        Is the name a directory?
        """
        return os.path.split(name)[1]


def urlopen_maybe_no_check_cert(url: str) -> Any:
    """Keep the legacy entry point, using default TLS verification everywhere."""
    from urllib.request import urlopen

    return urlopen(url, timeout=10)


def get_addons(project, url):
    """
    Get addons
    """
    LOG.debug("Checking for updated addons...")
    if not url.startswith(("http://", "https://", "file://")):
        return []
    langs = glocale.get_language_list()
    langs.append("en")
    # now we have a list of languages to try:
    fptr = None
    for lang in langs:
        addon_url = f"{url}/listings/addons-{lang}.json"
        LOG.debug("   trying: %s", addon_url)
        try:
            fptr = urlopen_maybe_no_check_cert(addon_url)
        except:
            try:
                addon_url = f"{url}/listings/addons-{lang[:2]}.json"
                fptr = urlopen_maybe_no_check_cert(addon_url)
            except Exception as err:  # some error
                LOG.warning(
                    "Failed to open addon metadata for %s %s: %s", lang, addon_url, err
                )
                fptr = None
        if fptr and (fptr.getcode() == 200 or fptr.file):
            break

    addon_list = []
    if fptr and (fptr.getcode() == 200 or fptr.file):
        with closing(fptr):
            addon_list = json.load(fptr)
        for plugin_dict in addon_list:
            if "a" not in plugin_dict:
                plugin_dict["a"] = 0
            if "s" not in plugin_dict:
                plugin_dict["s"] = 0
            if "h" not in plugin_dict:
                plugin_dict["h"] = ""
            plugin_dict["_p"] = project
            plugin_dict["_u"] = url
            pmgr = BasePluginManager.get_instance()
            plugin = pmgr.get_plugin(plugin_dict["i"])
            if plugin:
                plugin_dict["_v"] = plugin.version
    else:
        LOG.debug("Checking Addons Failed")
    LOG.debug("Done checking!")

    return addon_list


def get_all_addons():
    """
    Get addons for all projects
    """
    projects = config.get("behavior.addons-projects")
    all_addons = []
    for project, url, enabled in projects:
        if enabled:
            addons_list = get_addons(project, url)
            all_addons.extend(addons_list)
    return all_addons


def available_updates():
    """
    Check for available updates
    """
    whattypes = config.get("behavior.check-for-addon-update-types")
    addon_update_list = []
    for plugin_dict in get_all_addons():
        if "_v" in plugin_dict:
            LOG.debug(
                "Comparing %s > %s",
                version_str_to_tup(plugin_dict["v"], 3),
                version_str_to_tup(plugin_dict["_v"], 3),
            )
            if version_str_to_tup(plugin_dict["v"], 3) > version_str_to_tup(
                plugin_dict["_v"], 3
            ):
                LOG.debug("   Downloading '%s'...", plugin_dict["z"])
                if "update" in whattypes:
                    if not config.get(
                        "behavior.do-not-show-previously-seen-addon-updates"
                    ) or plugin_dict["i"] not in config.get(
                        "behavior.previously-seen-addon-updates"
                    ):
                        addon_update_list.append(
                            (
                                _("Updated"),
                                "%s/download/%s"
                                % (plugin_dict["_u"], plugin_dict["z"]),
                                plugin_dict,
                            )
                        )
            else:
                LOG.debug("   '%s' is ok", plugin_dict["n"])
        else:
            LOG.debug("   '%s' is not installed", plugin_dict["n"])
            if "new" in whattypes:
                if not config.get(
                    "behavior.do-not-show-previously-seen-addon-updates"
                ) or plugin_dict["i"] not in config.get(
                    "behavior.previously-seen-addon-updates"
                ):
                    addon_update_list.append(
                        (
                            _("New", "updates"),
                            "%s/download/%s" % (plugin_dict["_u"], plugin_dict["z"]),
                            plugin_dict,
                        )
                    )
    config.set(
        "behavior.last-check-for-addon-updates",
        datetime.date.today().strftime("%Y/%m/%d"),
    )

    return addon_update_list


def _addon_files(archive: tarfile.TarFile | zipfile.ZipFile) -> dict[Path, bytes]:
    """Preflight regular members and read a bounded payload before installation."""
    files: dict[Path, bytes] = {}
    remaining = 256 * 1024 * 1024
    entries = archive.infolist() if isinstance(archive, zipfile.ZipFile) else archive
    for index, entry in enumerate(entries):
        if index >= 10000:
            raise ValueError
        if isinstance(entry, zipfile.ZipInfo):
            if entry.is_dir():
                continue
            if stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG):
                raise ValueError
            name, size = entry.filename, entry.file_size
        elif isinstance(entry, tarfile.TarInfo):
            if entry.isdir():
                continue
            if not entry.isfile():
                raise ValueError
            name, size = entry.name, entry.size
        else:
            raise ValueError
        path = Path(name)
        if (
            not path.parts
            or path.anchor
            or PureWindowsPath(name).anchor
            or ".." in path.parts
            or "\\" in name
            or ":" in name
            or any(part.endswith((".", " ")) for part in path.parts)
            or path in files
            or not 0 <= size <= remaining
        ):
            raise ValueError
        stream: IO[bytes] | None
        if isinstance(archive, zipfile.ZipFile) and isinstance(entry, zipfile.ZipInfo):
            stream = archive.open(entry)
        elif isinstance(archive, tarfile.TarFile) and isinstance(
            entry, tarfile.TarInfo
        ):
            stream = archive.extractfile(entry)
        else:
            raise ValueError
        if stream is None:
            raise ValueError
        with stream:
            files[path] = stream.read(size + 1)
        if len(files[path]) != size:
            raise ValueError
        remaining -= size
    return files


def _install_files(root: Path, files: dict[Path, bytes]) -> None:
    """Check all destinations before replacing any file in the add-on directory."""
    root = root.resolve()
    for path in files:
        for part in (path, *path.parents):
            target = root / part
            if part != path and part in files:
                raise ValueError
            if not os.path.lexists(target):
                continue
            info = target.lstat()
            required = stat.S_ISREG if part == path else stat.S_ISDIR
            if not required(info.st_mode) or (
                getattr(info, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise ValueError
    for path, data in files.items():
        target = root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        temporary = NamedTemporaryFile(dir=target.parent, delete=False)
        staged = Path(temporary.name)
        try:
            with temporary:
                temporary.write(data)
            staged.replace(target)
        except BaseException:
            staged.unlink(missing_ok=True)
            raise


def load_addon_file(
    path: str,
    callback: Callable[[str], Any] | None = None,
    installed_directories: list[str] | None = None,
) -> bool:
    """
    Load an addon from a URL or file, optionally retaining extracted directories.
    """
    try:
        if path.startswith(("http://", "https://", "ftp://", "file://")):
            stream = urlopen_maybe_no_check_cert(path)
        else:
            stream = open(path, "rb")
        limit = 64 * 1024 * 1024
        with closing(stream):
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError
        with BytesIO(content) as buffer:
            if path.lower().endswith(".zip"):
                with zipfile.ZipFile(buffer) as zipped:
                    files = _addon_files(zipped)
            elif path.lower().endswith((".tar.gz", ".tgz")):
                with tarfile.open(fileobj=buffer) as tarred:
                    files = _addon_files(tarred)
            else:
                raise ValueError
    except (
        OSError,
        EOFError,
        HTTPException,
        RuntimeError,
        ValueError,
        tarfile.TarError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        if callback:
            callback(_("Cannot read the add-on archive or its contents are unsafe."))
        return False

    directories: set[str] = set()
    for member, data in files.items():
        if not member.name.endswith(".gpr.py"):
            continue
        if callback:
            callback(_("Examining '%s'...") % member)
        registrar = FakeRegistrar()
        env = make_environment(
            register=registrar.register,
            newplugin=registrar.newplugin,
            _=lambda text: text,
        )
        try:
            exec(data, env)
        except Exception:
            if callback:
                callback(_("Error in '%s' file: cannot load.") % member)
            return False
        if not registrar.results or not all(
            valid_plugin_version(item.get("gramps_target_version"))
            for item in registrar.results
        ):
            if callback:
                callback(_("Missing or incompatible Gramps version in '%s'.") % member)
            return False
        directories.add(str(Path(USER_PLUGINS) / member.parent))
    if not directories:
        if callback:
            callback(_("No add-on registration was found."))
        return False
    try:
        _install_files(Path(USER_PLUGINS), files)
    except (OSError, ValueError):
        if callback:
            callback(_("The add-on installation did not complete. Check its files."))
        return False
    if installed_directories is not None:
        installed_directories.extend(sorted(directories))
    if callback:
        for directory in sorted(directories):
            callback(_("Installed files in '%s'.") % directory)
    return True


# -------------------------------------------------------------------------
#
# OpenFileOrStdout class
#
# -------------------------------------------------------------------------
class OpenFileOrStdout:
    """Context manager to open a file or stdout for writing."""

    def __init__(self, filename, encoding=None, errors=None, newline=None):
        self.filename = filename
        self.filehandle = None
        self.encoding = encoding
        self.errors = errors
        self.newline = newline

    def __enter__(self):
        if self.filename == "-":
            self.filehandle = sys.stdout
        else:
            self.filehandle = open(
                self.filename,
                "w",
                encoding=self.encoding,
                errors=self.errors,
                newline=self.newline,
            )
        return self.filehandle

    def __exit__(self, exc_type, exc_value, traceback):
        if self.filehandle and self.filename != "-":
            self.filehandle.close()
        return False


# -------------------------------------------------------------------------
#
# OpenFileOrStdin class
#
# -------------------------------------------------------------------------
class OpenFileOrStdin:
    """Context manager to open a file or stdin for reading."""

    def __init__(self, filename, add_mode="", encoding=None):
        self.filename = filename
        self.mode = f"r{add_mode}"
        self.filehandle = None
        self.encoding = encoding

    def __enter__(self):
        if self.filename == "-":
            self.filehandle = sys.stdin
        elif self.encoding:
            self.filehandle = open(self.filename, self.mode, encoding=self.encoding)
        else:
            self.filehandle = open(self.filename, self.mode)
        return self.filehandle

    def __exit__(self, exc_type, exc_value, traceback):
        if self.filename != "-":
            self.filehandle.close()
        return False


# -------------------------------------------------------------------------
#
# get_cite function
#
# -------------------------------------------------------------------------
def get_cite():
    """
    Function that returns the active cite plugin.
    """
    plugman = BasePluginManager.get_instance()
    for pdata in plugman.get_reg_cite():
        if pdata.id != config.get("preferences.cite-plugin"):
            continue
        module = plugman.load_plugin(pdata)
        if not module:
            print(f"Error loading formatter '{pdata.name}': skipping content")
            continue
        cite = getattr(module, "Formatter")()
        return cite
