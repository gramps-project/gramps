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
from dataclasses import dataclass
import hashlib
import json
import logging
import os
import re
import sys
import tarfile
import zipfile
import zlib
from contextlib import closing, contextmanager
from collections.abc import Iterable, Iterator
from http.client import HTTPException, HTTPResponse
from io import BytesIO
from pathlib import Path
from types import TracebackType
from typing import (
    IO,
    TYPE_CHECKING,
    Any,
    Callable,
    Literal,
    Protocol,
    TextIO,
    runtime_checkable,
)
from urllib.parse import urlsplit
from urllib.response import addinfourl

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..config import config
from ..const import GRAMPS_LOCALE as glocale
from ..const import USER_PLUGINS
from ..utils.file import open_resource, read_limited
from ..utils.packages import archive_files, archive_sizes, member_path, package_install
from . import BasePluginManager
from ._pluginreg import AUDIENCE, PTYPE, STATUS, make_environment, valid_plugin_version

if TYPE_CHECKING:
    from ..db.base import DbReadBase
    from ..utils.grampslocale import GrampsLocale
    from .report import Bibliography

LOG = logging.getLogger(".gen.plug")

_ = glocale.translation.sgettext


# -------------------------------------------------------------------------
#
# Local utility functions for gen.plug
#
# -------------------------------------------------------------------------
def version_str_to_tup(sversion: str, positions: int) -> tuple[int, ...]:
    """
    Given a string version and positions count, returns a tuple of
    integers.

    >>> version_str_to_tup("1.02.9", 2)
    (1, 2)
    """
    try:
        tup = tuple(map(int, sversion.split(".")))
        tup += (0,) * (positions - len(tup))
    except (AttributeError, TypeError, ValueError):
        tup = (0,) * positions
    return tup[:positions]


class FakeRegistrar:
    """
    Fakes ``register`` and ``newplugin``.
    """

    def __init__(self) -> None:
        """Collect metadata separately for every registration."""
        self.results: list[dict[str, object]] = []

    @property
    def newplugin(self) -> type[object]:
        """Support legacy attribute assignment in addition to register()."""

        class _newplugin:
            """
            Fake newplugin.
            """

            def __init__(inner_self) -> None:
                """Retain this instance's attributes even after another is created."""
                values: dict[str, object] = {}
                object.__setattr__(inner_self, "_values", values)
                self.results.append(values)

            def __setattr__(inner_self, attr: str, value: object) -> None:
                """Capture an attribute without mutating the active registry."""
                object.__getattribute__(inner_self, "_values")[attr] = value

        return _newplugin

    def register(self, ptype: int, **kwargs: object) -> None:
        """
        Fake registration. Side-effect sets results to kwargs.
        """
        retval: dict[str, object] = {"ptype": ptype}
        retval.update(kwargs)
        # Get the results back to calling function
        self.results.append(retval)


class Zipfile:
    """
    Class to duplicate the methods of tarfile.TarFile, for Python 2.5.
    """

    def __init__(self, buffer: IO[bytes] | str | Path) -> None:
        """Open a local package for the historical ZIP adapter."""
        self.buffer = buffer
        self.zip_obj = zipfile.ZipFile(buffer)

    def extractall(self, path: str, members: list[str] | None = None) -> None:
        """Keep the legacy adapter on the same guarded installation path."""
        files = archive_files(self.zip_obj)
        if members is not None:
            files = {Path(name): files[Path(name)] for name in members}
        with package_install(Path(path)) as stage:
            stage(files)

    def extractfile(self, name: str) -> BytesIO:
        """Return a detached, bounded stream for one file."""
        with self.zip_obj.open(name) as source:
            return BytesIO(read_limited(source, 256 * 1024 * 1024))

    def close(self) -> None:
        """
        Close the zip object.
        """
        self.zip_obj.close()

    def getnames(self) -> list[str]:
        """
        Get the files and directories of the zipfile.
        """
        return self.zip_obj.namelist()

    def get_paths(self, items: Iterable[str]) -> Iterator[str]:
        """
        Get the directories from the items.
        """
        return (name for name in items if self.is_path(name) and not self.is_file(name))

    def get_files(self, items: Iterable[str]) -> Iterator[str]:
        """
        Get the files from the items.
        """
        return (name for name in items if self.is_file(name))

    def is_path(self, name: str) -> str:
        """
        Is the name a path?
        """
        return os.path.split(name)[0]

    def is_file(self, name: str) -> str:
        """
        Is the name a directory?
        """
        return os.path.split(name)[1]


def urlopen_maybe_no_check_cert(url: str) -> HTTPResponse | addinfourl:
    """Keep the legacy entry point, using default TLS verification everywhere."""
    return open_resource(url, timeout=10)


def _catalogue(project: str, url: str) -> bytes:
    """Fetch a single complete listing, trying each localised name at most once."""
    languages: dict[str, None] = {}
    for language in (*glocale.get_language_list(), "en"):
        if re.fullmatch(r"[a-zA-Z][\w.@-]*", language):
            languages[language] = None
            languages[re.split(r"[_@.-]", language, maxsplit=1)[0]] = None
    for language in languages:
        address = f"{url}/listings/addons-{language}.json"
        try:
            with closing(urlopen_maybe_no_check_cert(address)) as response:
                return read_limited(response, 16 * 1024 * 1024)
        except (OSError, HTTPException):
            continue
    raise OSError(_("Could not read the add-on catalogue for %s.") % project)


def _validate_entry(entry: object) -> dict[str, Any]:
    """Separate catalogue fields from installation state owned by this profile."""
    if not isinstance(entry, dict):
        raise ValueError
    row = {key: value for key, value in entry.items() if not key.startswith("_")}
    row.setdefault("a", 0)
    row.setdefault("s", 0)
    row.setdefault("h", "")
    row.setdefault("d", "")
    for key in ("i", "n", "d", "v", "z", "h"):
        if not isinstance(row.get(key), str) or "\x00" in row[key]:
            raise ValueError
    for key, choices in (("t", PTYPE), ("a", AUDIENCE), ("s", STATUS)):
        if type(row.get(key)) is not int or row[key] not in choices:
            raise ValueError
    for key in ("do", "rm", "re", "rg"):
        requirements = row.get(key, [])
        if not isinstance(requirements, list):
            raise ValueError
        for requirement in requirements:
            if key == "rg":
                if not isinstance(requirement, list) or len(requirement) != 2:
                    raise ValueError
                parts = requirement
            else:
                parts = [requirement]
            if not all(
                isinstance(part, str) and part.strip() and "\x00" not in part
                for part in parts
            ):
                raise ValueError
            if key == "rm" and not all(
                part.isidentifier() for part in requirement.split(".")
            ):
                raise ValueError
    archive = row["z"]
    if (
        not all(row[key].strip() for key in ("i", "n", "v"))
        or member_path(archive).name != archive
        or not archive.lower().endswith((".zip", ".tar.gz", ".tgz"))
        or any(character in archive for character in "%?#\r\n\t")
    ):
        raise ValueError
    return row


def get_addons(project: str, url: str) -> list[dict[str, Any]]:
    """Return a complete catalogue or fail without publishing a partial reading."""
    if urlsplit(url).scheme not in ("http", "https", "file"):
        raise ValueError(_("Unsupported add-on catalogue for %s.") % project)
    try:
        entries = json.loads(_catalogue(project, url.rstrip("/")))
        if not isinstance(entries, list) or len(entries) > 10000:
            raise ValueError
        rows = [_validate_entry(entry) for entry in entries]
        if len({row["i"] for row in rows}) != len(rows):
            raise ValueError
    except (ValueError, RecursionError) as error:
        raise ValueError(_("Invalid add-on catalogue for %s.") % project) from error
    manager = BasePluginManager.get_instance()
    for row in rows:
        row["_p"] = project
        row["_u"] = url
        plugin = manager.get_plugin(row["i"])
        if plugin:
            row["_v"] = plugin.version
    return rows


def get_all_addons() -> list[dict[str, Any]]:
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


def available_updates() -> list[tuple[str, str, dict[str, Any]]]:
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


# -------------------------------------------------------------------------
# AddonArchiveReview
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class AddonArchiveReview:
    """Read-only inventory with no executable code, paths to install or trust flag."""

    filename: str
    sha256: str
    size: int
    registrations: tuple[str, ...]
    members: tuple[str, ...]


@contextmanager
def _open_addon(
    path: str, content: bytes
) -> Iterator[zipfile.ZipFile | tarfile.TarFile]:
    """Open one recognised package type for inspection or installation."""
    with BytesIO(content) as buffer:
        filename = urlsplit(path).path if "://" in path else path
        if filename.lower().endswith(".zip"):
            with zipfile.ZipFile(buffer) as zipped:
                yield zipped
        elif filename.lower().endswith((".tar.gz", ".tgz")):
            with tarfile.open(fileobj=buffer, mode="r:gz") as tarred:
                yield tarred
        else:
            raise ValueError


def inspect_addon_archive(path: Path) -> AddonArchiveReview:
    """Inventory a selected local file without importing or executing registrations."""
    try:
        if not path.is_file():
            raise ValueError
        with path.open("rb") as source:
            content = read_limited(source, 64 * 1024 * 1024)
        with _open_addon(path.name, content) as archive:
            files = archive_sizes(archive)
    except (
        OSError,
        EOFError,
        RuntimeError,
        ValueError,
        tarfile.TarError,
        zipfile.BadZipFile,
        zlib.error,
    ) as error:
        raise ValueError(
            _("Cannot read the add-on archive or its contents are unsafe.")
        ) from error
    members = tuple(sorted(member.as_posix() for member in files))
    return AddonArchiveReview(
        path.name,
        hashlib.sha256(content).hexdigest(),
        sum(files.values()),
        tuple(name for name in members if name.endswith(".gpr.py")),
        members,
    )


def load_addon_file(
    path: str,
    callback: Callable[[str], Any] | None = None,
    installed_directories: list[str] | None = None,
) -> bool:
    """
    Load an addon from a URL or file, optionally retaining extracted directories.
    """
    stream: HTTPResponse | addinfourl | IO[bytes]
    try:
        if path.startswith(("http://", "https://", "ftp://", "file://")):
            stream = urlopen_maybe_no_check_cert(path)
        else:
            stream = open(path, "rb")
        with closing(stream):
            content = read_limited(stream, 64 * 1024 * 1024)
        with _open_addon(path, content) as archive:
            files = archive_files(archive)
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
        with package_install(Path(USER_PLUGINS)) as stage:
            stage(files)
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

    def __init__(
        self,
        filename: str | Path,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> None:
        """Store text output settings until the context opens."""
        self.filename = filename
        self.filehandle: TextIO | None = None
        self.encoding = encoding
        self.errors = errors
        self.newline = newline

    def __enter__(self) -> TextIO:
        """Take ownership of named files, never of standard output."""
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

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        """Close the file and propagate any exception."""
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

    def __init__(
        self, filename: str | Path, add_mode: str = "", encoding: str | None = None
    ) -> None:
        """Store the selected input mode without opening the file yet."""
        self.filename = filename
        self.mode = f"r{add_mode}"
        self.filehandle: IO[str] | IO[bytes] | None = None
        self.encoding = encoding

    def __enter__(self) -> IO[str] | IO[bytes]:
        """Open the selected stream for reading."""
        if self.filename == "-":
            self.filehandle = sys.stdin
        elif self.encoding:
            self.filehandle = open(self.filename, self.mode, encoding=self.encoding)
        else:
            self.filehandle = open(self.filename, self.mode)
        return self.filehandle

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        """Close only streams created by this context."""
        if self.filehandle is not None and self.filename != "-":
            self.filehandle.close()
        return False


# -------------------------------------------------------------------------
#
# get_cite function
#
# -------------------------------------------------------------------------
@runtime_checkable
class CitationFormatter(Protocol):
    """A citation plug-in supplies source text and its labelled references."""

    def format(
        self, bibliography: "Bibliography", db: "DbReadBase", elocale: "GrampsLocale", /
    ) -> Iterable[tuple[tuple[object, str], Iterable[tuple[object, str, str]]]]:
        """Return one source and its references per bibliography entry."""
        ...


def get_cite() -> CitationFormatter | None:
    """Return a usable configured citation formatter without silently substituting one."""
    plugman = BasePluginManager.get_instance()
    selected = config.get("preferences.cite-plugin")
    for pdata in plugman.get_reg_cite():
        if pdata.id != selected:
            continue
        module = plugman.load_plugin(pdata)
        try:
            factory = getattr(module, "Formatter", None)
            formatter: object = factory() if callable(factory) else None
            if isinstance(formatter, CitationFormatter) and callable(formatter.format):
                return formatter
        except Exception as error:
            LOG.warning(
                "Cannot initialise citation formatter: %s", type(error).__name__
            )
            return None
        LOG.warning("The selected plug-in does not provide a citation formatter")
        return None
    return None
