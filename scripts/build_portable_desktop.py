#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Produce a portable desktop, or a setup program for update/separate installs."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import argparse
import ast
from base64 import urlsafe_b64encode
from collections.abc import Callable, Iterable, Iterator
import csv
from datetime import datetime, timezone
from email.parser import BytesHeaderParser
import gettext
from hashlib import sha256
import importlib.metadata
import io
import json
import logging
import ntpath
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

# -------------------------------------------------------------------------
# Third-party modules
# -------------------------------------------------------------------------
from packaging.requirements import Requirement

_ = gettext.gettext
LOG = logging.getLogger(__name__)
SOURCE = Path(__file__).resolve().parent.parent
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
SETUP_SOURCE = SOURCE / "scripts/portable_setup.cs"
WINDOWS_ICON = SOURCE / "aio/gramps.ico"
UNINSTALL_SOURCE = SOURCE / "scripts/portable_uninstall.cs"
PAYLOAD_RESOURCE = "Gramps.Payload.zip"
RUNTIME_INPUTS = SOURCE / "build/portable-inputs"
RUNTIME_PACKAGES = {
    "berkeleydb": (
        "18.1.21",
        "berkeleydb-18.1.21-libdb-2026.10.7.1-ucrt64.zip",
        "9af8dd1a81a58327b67afeb3b313863312cbd739f26a59c6eff0ce7ad9d372a9",
    ),
    "certifi": (
        "2026.11.20",
        "certifi-2026.11.20-py3-none-any.whl",
        "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f",
    ),
    "urllib3": (
        "2.8.0",
        "urllib3-2.8.0-py3-none-any.whl",
        "0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3",
    ),
    "setuptools": (
        "84.2.1",
        "setuptools-84.2.1-py3-none-any.whl",
        "ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2",
    ),
    "pillow": (
        "13.0.0",
        "mingw-w64-ucrt-x86_64-python-pillow-13.0.0-1-any.pkg.tar.zst",
        "d973b13faff281e7362d1fcc54a91701bc897db10fb88c42b44960a68355c33d",
    ),
}
EXPAT_REVISION = "28488cf1dfbf09362a2870a7ad1f1babe658e29a"
EXPAT_DLL = f"expat-{EXPAT_REVISION}.dll"
EXPAT_LICENSE = f"expat-{EXPAT_REVISION}.LICENSE"
EXPAT_INPUTS = {
    EXPAT_DLL: "b15c6ff075b9135aeebf5140a4f635f6dc132f9bb2973ddee700503cb9667dfc",
    EXPAT_LICENSE: "431dd07ea1ffce7b9e525014bbf923006f129ee28ef5cdffc048f8e3eb39191c",
}
UCRT_PACKAGES = {
    "python-3.14.11-1": (
        "3c41029e2900ec9336025b83d4fbe6bdddf94e84079edb11bb04d4369711ca43",
        ("libpython3.14.dll", "libpython3.dll"),
    ),
    "openssl-3.6.5-1": (
        "773e021ebad83f14b5c103db467411e8ff064663e1c7e7f730e2be72f4117064",
        ("libcrypto-3-x64.dll", "libssl-3-x64.dll"),
    ),
    "openssl-4.1.1-2": (
        "13573870b96706a91d1670f641aaf9828d471105a272f14ef01eba9c9d66dfaf",
        ("libcrypto-4-x64.dll", "libssl-4-x64.dll"),
    ),
    "sqlite-3.55.0-1": (
        "ac1a654ae3960c515bde4d9c474422847436dd13f09710e521bffb39bae27423",
        ("libsqlite3-0.dll",),
    ),
    "zlib-1.4-3": (
        "6fdf77245cf360cb487e5494178092fc6108fdc6271f8c058af84cf679be9356",
        ("libz-1.dll", "zlib1.dll"),
    ),
}
UCRT_DLLS = frozenset(("libexpat-1.dll", "libexpat.dll", "libdb-6.2.dll")) | frozenset(
    name for digest, names in UCRT_PACKAGES.values() for name in names
)
RESTAGED_LICENCES = frozenset(
    name.casefold()
    for name in (EXPAT_LICENSE, *(package + ".LICENSE" for package in UCRT_PACKAGES))
)
PYTHON_PREFIX = PurePosixPath("ucrt64/lib/python3.14")
PYTHON_EXT = ".cp314-mingw_x86_64_ucrt_gnu.pyd"
CREDENTIAL_MODULES = {
    "keyring": "keyring",
    "jaraco-classes": "jaraco/classes",
    "jaraco-context": "jaraco/context",
    "jaraco-functools": "jaraco/functools",
    "more-itertools": "more_itertools",
    "pywin32-ctypes": "win32ctypes",
}
RETIRED_MODULES = frozenset(
    (
        *RUNTIME_PACKAGES,
        *(name.replace("-", "_") for name in CREDENTIAL_MODULES),
        *(path.partition("/")[0] for path in CREDENTIAL_MODULES.values()),
        "bsddb3",
        "_distutils_hack",
        "distutils-precedence",
        "orjson",
        "pil",
        "pip",
        "__init__pip",
        "__main__pip",
        "ensurepip",
    )
)


def _retired(name: str) -> bool:
    """Exclude replaced modules, metadata and licences restaged from pinned inputs."""
    root = name.partition("/")[0].casefold()
    if root in RESTAGED_LICENCES:
        return True
    if root.endswith((".dist-info", ".egg-info")):
        return root.partition("-")[0] in RETIRED_MODULES
    return root.partition(".")[0] in RETIRED_MODULES or root in UCRT_DLLS


def _ucrt_archive(package: str) -> str:
    """Use only MSYS2 packages built for the existing 64-bit UCRT ABI."""
    return f"mingw-w64-ucrt-x86_64-{package}-any.pkg.tar.zst"


def _member_path(name: str, seen: set[str]) -> PurePosixPath:
    """Reject ambiguous Windows destinations before reading an archive member."""
    path = PurePosixPath(name)
    identity = name.casefold()
    if (
        not path.parts
        or path.is_absolute()
        or path.as_posix() != name
        or ".." in path.parts
        or "\\" in name
        or ":" in name
        or ntpath.isreserved(name)
        or identity in seen
    ):
        raise ValueError(_("Unsafe or duplicate runtime path: %s") % name)
    seen.add(identity)
    return path


def _zip_files(archive: zipfile.ZipFile) -> Iterator[tuple[PurePosixPath, bytes]]:
    """Bound expanded data and refuse aliases in both wheels and library.zip."""
    seen: set[str] = set()
    remaining = 128 * 1024**2
    if len(archive.filelist) > 20000:
        raise ValueError(_("Runtime archive exceeds the packaging limit."))
    for member in archive.infolist():
        if member.orig_filename != member.filename or stat.S_ISLNK(
            member.external_attr >> 16
        ):
            raise ValueError(_("Invalid runtime archive entry: %s") % member.filename)
        path = _member_path(member.filename.removesuffix("/"), seen)
        if member.is_dir():
            continue
        remaining -= member.file_size
        if remaining < 0:
            raise ValueError(_("Runtime archive exceeds the packaging limit."))
        yield path, archive.read(member)


def _ucrt_files(
    content: bytes, selected: Iterable[PurePosixPath]
) -> Iterator[tuple[PurePosixPath, bytes]]:
    """Stream selected files only, never following archive links or unpacking paths."""
    seen: set[str] = set()
    remaining = 256 * 1024**2
    with tarfile.open(None, mode="r|zst", fileobj=io.BytesIO(content)) as archive:
        for count, member in enumerate(archive, 1):
            remaining -= member.size
            if remaining < 0 or count > 12000:
                raise ValueError(_("Runtime archive exceeds the packaging limit."))
            if member.isdir() or not any(
                PurePosixPath(member.name).is_relative_to(prefix) for prefix in selected
            ):
                continue
            path = _member_path(member.name, seen)
            if not member.isfile():
                raise ValueError(_("Unexpected native runtime entry: %s") % path)
            if "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError(_("Unreadable native runtime entry: %s") % path)
            with stream:
                yield path, stream.read()


def _verified_input(path: Path, digest: str) -> bytes:
    """Read the same bytes that will be unpacked, without using the network."""
    if path.is_symlink() or not path.is_file() or path.resolve() != path.absolute():
        raise ValueError(_("Missing or redirected runtime input: %s") % path)
    with path.open("rb") as source:
        content = source.read(40 * 1024**2 + 1)
    if len(content) > 40 * 1024**2 or sha256(content).hexdigest() != digest:
        raise ValueError(_("Runtime input failed SHA-256 verification: %s") % path)
    return content


def _stage_native(runtime: Path, inputs: Path, extensions: set[str]) -> None:
    """Use one CPython build for the interpreter, standard library and extensions."""
    for name, digest in EXPAT_INPUTS.items():
        destination = (
            runtime / "lib" / ("libexpat-1.dll" if name == EXPAT_DLL else name)
        )
        with destination.open("xb") as output:
            output.write(_verified_input(inputs / name, digest))
    for package, (digest, names) in UCRT_PACKAGES.items():
        content = _verified_input(inputs / _ucrt_archive(package), digest)
        python = package.startswith("python-")
        licence = "python3.14" if python else package.partition("-")[0]
        destinations = {
            PurePosixPath("ucrt64/bin", name): runtime
            / ("" if python else "lib")
            / name
            for name in names
        }
        destinations[PurePosixPath("ucrt64/share/licenses", licence, "LICENSE")] = (
            runtime / "lib" / (package + ".LICENSE")
        )
        roots = list(destinations)
        if python:
            roots.append(PYTHON_PREFIX)
        for path, data in _ucrt_files(content, roots):
            if path in destinations:
                destination = destinations.pop(path)
            elif python and path.is_relative_to(PYTHON_PREFIX):
                relative = path.relative_to(PYTHON_PREFIX)
                if relative.parts[0] == "lib-dynload" and path.name in extensions:
                    extensions.remove(path.name)
                    destination = runtime / "lib" / path.name
                elif (
                    relative.parts[0]
                    in {
                        "Tools",
                        "config-3.14",
                        "ensurepip",
                        "idlelib",
                        "lib-dynload",
                        "site-packages",
                        "test",
                        "tkinter",
                        "turtledemo",
                    }
                    or "test" in relative.parts
                    or "tests" in relative.parts
                    or relative.suffix not in {".py", ".txt", ".json"}
                ):
                    continue
                else:
                    destination = runtime / "stdlib" / relative
            else:
                raise ValueError(_("Unexpected native runtime entry: %s") % path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output:
                output.write(data)
        if destinations or (python and extensions):
            raise ValueError(_("Incomplete native runtime package: %s") % package)
    for required in (
        "encodings/__init__.py",
        "json/__init__.py",
        "sqlite3/__init__.py",
        "ssl.py",
    ):
        if not (runtime / "stdlib" / required).is_file():
            raise ValueError(_("Missing Python runtime file: %s") % required)


def _stage_dependencies(runtime: Path, inputs: Path) -> None:
    """Install the pinned replacement modules into a newly created runtime."""
    library = runtime / "lib"
    for package, (version, filename, digest) in RUNTIME_PACKAGES.items():
        content = _verified_input(inputs / filename, digest)
        if package == "pillow":
            prefix = PYTHON_PREFIX / "site-packages"
            files = {
                path.relative_to(prefix): data
                for path, data in _ucrt_files(content, [prefix])
            }
        else:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                files = dict(_zip_files(archive))
        metadata = f"{package}-{version}.dist-info"
        module = "PIL" if package == "pillow" else package
        roots = {module, metadata}
        if package == "setuptools":
            roots.update(("_distutils_hack", "distutils-precedence.pth"))
        required = {PurePosixPath(module, "__init__.py")}
        if package == "berkeleydb":
            required.update(
                (
                    PurePosixPath(module, "db.py"),
                    PurePosixPath(module, "_berkeleydb" + PYTHON_EXT),
                    PurePosixPath(metadata, "licenses/libdb/LICENSE"),
                    PurePosixPath(metadata, "SOURCE.txt"),
                )
            )
        headers = BytesHeaderParser().parsebytes(
            files.get(PurePosixPath(metadata, "METADATA"), b"")
        )
        if (
            headers.get("Name", "").casefold() != package
            or headers["Version"] != version
            or any(not files.get(path) for path in required)
            or any(path.parts[0] not in roots for path in files)
        ):
            raise ValueError(_("Unexpected contents of runtime package: %s") % filename)
        for path, data in files.items():
            destination = library / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output:
                output.write(data)
    shutil.copyfile(library / "certifi/cacert.pem", runtime / "etc/ssl/cert.pem")


def _copy_runtime(source: Path, runtime: Path, inputs: Path) -> None:
    """Refresh the frozen import archive and its unpacked packages together."""
    library = source / "lib"
    for asset in (
        "libexiv2-28.dll",
        "libgexiv2-2.dll",
        "girepository-1.0/GExiv2-0.10.typelib",
    ):
        dependency = library / asset
        if not dependency.is_file() or not dependency.stat().st_size:
            raise ValueError(
                _("Windows build withheld: missing photo metadata component: %s")
                % asset
            )
    for required in (library, library / "library.zip", source / "etc"):
        if required.resolve(strict=True) != required.absolute():
            raise ValueError(_("Redirected runtime path: %s") % required)
    excluded = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "site-packages", "ensurepip"
    )
    extensions = {
        path.name
        for path in library.glob("*" + PYTHON_EXT)
        if path.name.removesuffix(PYTHON_EXT) in sys.stdlib_module_names
    }
    extensions.update(
        name + PYTHON_EXT
        for name in (
            "_sqlite3",
            "_ssl",
            "_hashlib",
            "_json",
            "pyexpat",
            "_elementtree",
            "zlib",
            "cmath",
            "winsound",
        )
    )

    def omit(directory: str, names: list[str]) -> set[str]:
        """Only filter module roots, never unrelated nested vendor libraries."""
        ignored = excluded(directory, names)
        if Path(directory) == library:
            ignored.update(
                name for name in names if _retired(name) or name == "library.zip"
            )
            ignored.update(extensions)
        for name in names:
            path = Path(directory) / name
            if name not in ignored and (path.is_symlink() or path.is_junction()):
                raise ValueError(_("Redirected runtime path: %s") % path)
        return ignored

    for part in ("lib", "etc"):
        shutil.copytree(source / part, runtime / part, ignore=omit)
    for item in source.glob("*.dll"):
        if item.name.lower() in UCRT_DLLS:
            continue
        if item.is_symlink():
            raise ValueError(_("Redirected runtime path: %s") % item)
        shutil.copy2(item, runtime / item.name)
    with (
        zipfile.ZipFile(library / "library.zip") as archive,
        zipfile.ZipFile(
            runtime / "lib/library.zip", "x", zipfile.ZIP_DEFLATED
        ) as output,
    ):
        for path, data in _zip_files(archive):
            if (
                not _retired(path.as_posix())
                and path.parts[0].partition(".")[0] not in sys.stdlib_module_names
            ):
                output.writestr(path.as_posix(), data)
    _stage_native(runtime, inputs, extensions)
    _check_xml_runtime(runtime / "lib")
    _stage_dependencies(runtime, inputs)


def _require_xml_package(inputs: Path) -> None:
    """Allow only the reproducible build of the signed post-release source."""
    if any(
        name.casefold().startswith("libexpat")
        for _, names in UCRT_PACKAGES.values()
        for name in names
    ):
        raise ValueError(_("Windows build withheld: conflicting Expat package."))
    for name, digest in EXPAT_INPUTS.items():
        _verified_input(inputs / name, digest)


def _check_xml_runtime(library: Path) -> None:
    """Probe the pinned DLL in a child so it cannot lock the installation stage."""
    symbols = (
        "XML_GetCurrentByteIndex64",
        "XML_GetCurrentColumnNumber64",
        "XML_GetCurrentLineNumber64",
        "XML_GetInputContext64",
    )
    probe = (
        "import ctypes,sys; "
        "parser=ctypes.WinDLL(sys.argv[1],winmode=0x900); "
        "parser.XML_ExpatVersion.restype=ctypes.c_char_p; "
        "sys.stdout.buffer.write(parser.XML_ExpatVersion()); "
        "sys.exit(next((index for index,name in enumerate(sys.argv[2:],1) if not hasattr(parser,name)),0))"
    )
    parser = library / "libexpat-1.dll"
    _verified_input(parser, EXPAT_INPUTS[EXPAT_DLL])
    if parser.resolve(strict=True) != parser.absolute():
        raise ValueError(_("Redirection of the staged XML library is not allowed."))
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe, str(parser.absolute()), *symbols],
        capture_output=True,
        timeout=15,
        check=False,
    )
    if result.stdout and 1 <= result.returncode <= len(symbols):
        raise ValueError(
            _("The bundled XML parser is missing %s.") % symbols[result.returncode - 1]
        )
    version = result.stdout.removeprefix(b"expat_").decode("ascii")
    if result.returncode or version != "2.11.0":
        raise ValueError(_("The bundled XML parser does not match the pinned release."))


def _product_version() -> str:
    """Read the static Gramps version literals without importing the package."""
    tree = ast.parse((SOURCE / "gramps/version.py").read_text(encoding="utf-8"))
    values: dict[str, object] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name):
            try:
                values[target.id] = ast.literal_eval(node.value)
            except (SyntaxError, ValueError):
                pass
    version_tuple = values.get("VERSION_TUPLE", ())
    qualifier = values.get("VERSION_QUALIFIER", "")
    if isinstance(version_tuple, tuple) and version_tuple:
        return ".".join(str(part) for part in version_tuple) + str(qualifier)
    return "unknown"


def _git_revision() -> tuple[str, bool]:
    """Return (short commit hash, dirty flag) for the source checkout."""
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(SOURCE), "rev-parse", "--short=12", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.check_output(
            [
                "git",
                "-C",
                str(SOURCE),
                "status",
                "--porcelain",
                "--",
                "gramps",
                "scripts",
                "Gramps.py",
                "aio/gramps.ico",
                "data",
                "images",
                "po",
                "docs",
                ":(exclude)docs/ux/**",
                ":(exclude)docs/project-separation-*.json",
                "pyproject.toml",
                "README.md",
                "NEWS",
                "COPYING",
                "AUTHORS",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return commit or "unknown", bool(status)
    except (OSError, subprocess.CalledProcessError):
        return "unknown", True


def _source_filter(release: bool) -> Callable[[str, list[str]], set[str]]:
    """Restrict published source trees to committed inputs, including directories."""
    allowed: set[Path] = set()
    if release:
        listing = subprocess.check_output(
            [
                "git",
                "-C",
                str(SOURCE),
                "ls-tree",
                "-rz",
                "--name-only",
                "HEAD",
                "--",
                "gramps",
                "data",
                "images",
                "docs",
                "po",
            ]
        )
        for name in listing.decode("utf-8").split("\0"):
            if name:
                relative = Path(name)
                allowed.add(relative)
                allowed.update(relative.parents)
        if Path("gramps/__init__.py") not in allowed:
            raise ValueError(_("Cannot identify the committed Gramps source tree."))

    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages")
    scratch = shutil.ignore_patterns(
        "gramps-gedcom-*", "min1r.ged", "test_out.ged", "copy.gramps"
    )

    def excluded(directory: str, names: list[str]) -> set[str]:
        """Never ship working files or traverse redirected release inputs."""
        folder = Path(directory)
        relative = folder.relative_to(SOURCE)
        skipped = set(ignore(directory, names))
        if relative == Path("docs"):
            skipped.update(
                shutil.ignore_patterns("ux", "project-separation-*.json")(
                    directory, names
                )
            )
        if relative == Path("gramps/cli/test"):
            skipped.update(scratch(directory, names))
        if release:
            for name in names:
                if name in skipped or relative / name not in allowed:
                    skipped.add(name)
                elif (folder / name).resolve(strict=True) != folder / name:
                    raise ValueError(
                        _("Redirected source path: %s") % (relative / name)
                    )
        return skipped

    return excluded


def _compile_missing_translations(
    locale_dir: Path, source_ignore: Callable[[str, list[str]], set[str]]
) -> int:
    """Compile any missing po/*.po translations into locale_dir/*/LC_MESSAGES/gramps.mo."""
    po_dir = SOURCE / "po"
    if not po_dir.is_dir():
        return 0
    po_files = sorted(po_dir.glob("*.po"))
    excluded = source_ignore(str(po_dir), [path.name for path in po_files])
    missing = [
        po_path
        for po_path in po_files
        if po_path.name not in excluded
        and not (locale_dir / po_path.stem / "LC_MESSAGES" / "gramps.mo").is_file()
    ]
    if not missing:
        return 0
    msgfmt_exe = shutil.which("msgfmt")
    msgfmt_py: Path | None = None
    if not msgfmt_exe:
        for base in (Path(sys.executable).resolve().parent, Path(sys.base_prefix)):
            candidate = base / "Tools/i18n/msgfmt.py"
            if candidate.is_file():
                msgfmt_py = candidate
                break
    if not msgfmt_exe and msgfmt_py is None:
        LOG.warning(
            _("msgfmt unavailable; %d translation(s) not compiled"), len(missing)
        )
        return 0
    compiled = 0
    for po_path in missing:
        mo_path = locale_dir / po_path.stem / "LC_MESSAGES" / "gramps.mo"
        mo_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = (
            [msgfmt_exe, "--check-format", "-o", str(mo_path), str(po_path)]
            if msgfmt_exe
            else [sys.executable, str(msgfmt_py), "-o", str(mo_path), str(po_path)]
        )
        subprocess.run(cmd, check=True)
        compiled += 1
    LOG.info(_("Compiled %d translation catalogue(s) into %s"), compiled, locale_dir)
    return compiled


def _copy_distribution(
    distribution: importlib.metadata.Distribution, name: str, library: Path
) -> None:
    """Copy reviewed module roots and rebuild RECORD without host-specific paths."""
    module = PurePosixPath(CREDENTIAL_MODULES[name])
    metadata = PurePosixPath(
        f"{name.replace('-', '_')}-{distribution.version}.dist-info"
    )
    seen: set[str] = set()
    rows = []
    for entry in distribution.files or ():
        if (
            ".." in entry.parts
            or "__pycache__" in entry.parts
            or entry.suffix == ".pyc"
        ):
            continue
        path = _member_path(entry.as_posix(), seen)
        if path.parent == metadata and path.name in {
            "RECORD",
            "INSTALLER",
            "REQUESTED",
            "direct_url.json",
            "uv_cache.json",
        }:
            continue
        if not path.is_relative_to(module) and not path.is_relative_to(metadata):
            raise ValueError(_("Unexpected dependency file: %s") % path)
        original = Path(str(distribution.locate_file(entry)))
        if (
            original.resolve(strict=True) != original.absolute()
            or not original.is_file()
        ):
            raise ValueError(_("Redirected dependency file: %s") % path)
        data = original.read_bytes()
        digest = urlsafe_b64encode(sha256(data).digest()).rstrip(b"=").decode("ascii")
        if (
            not entry.hash
            or entry.hash.mode != "sha256"
            or entry.hash.value != digest
            or entry.size != len(data)
        ):
            raise ValueError(_("Dependency file failed verification: %s") % path)
        destination = library / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output:
            output.write(data)
        rows.append((path.as_posix(), "sha256=" + digest, len(data)))
    if (
        not (library / module / "__init__.py").is_file()
        or not (library / metadata / "METADATA").is_file()
    ):
        raise ValueError(_("Incomplete credential library: %s") % name)
    record = metadata / "RECORD"
    with (library / record).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerows(rows)
        writer.writerow((record.as_posix(), "", ""))


def copy_credentials(runtime: Path, library_directory: Path | None) -> dict[str, str]:
    """Bundle existing secret-store libraries without accessing any credentials."""
    pending, included = ["keyring"], {}
    available = (
        {
            re.sub(r"[-_.]+", "-", distribution.metadata["Name"]).lower(): distribution
            for distribution in importlib.metadata.distributions(
                path=[str(library_directory)]
            )
        }
        if library_directory is not None
        else None
    )
    while pending:
        name = re.sub(r"[-_.]+", "-", pending.pop()).lower()
        if name in included:
            continue
        if name not in CREDENTIAL_MODULES:
            raise ValueError(_("Unreviewed credential library: %s") % name)
        distribution = (
            available[name]
            if available is not None
            else importlib.metadata.distribution(name)
        )
        included[name] = distribution.version
        for requirement_text in distribution.requires or []:
            requirement = Requirement(requirement_text)
            if requirement.marker is None or requirement.marker.evaluate():
                pending.append(requirement.name)
        _copy_distribution(distribution, name, runtime / "lib")
    return included


def _populate_package(
    target: Path,
    installed: Path,
    resource_base: Path,
    credential_libraries: Path | None,
    package_name: str,
    include_uninstaller: bool = False,
    release_channel: str = "local",
    runtime_inputs: Path = RUNTIME_INPUTS,
) -> Path:
    """Copy current source/resources into an already reserved package folder."""
    # Reuse a portable runtime without copying its user-owned profile.
    if (installed / "build-info.json").is_file() and (
        installed / "runtime/lib"
    ).is_dir():
        runtime_source = installed / "runtime"
        runtime_licence = installed / "runtime-licence.txt"
    else:
        runtime_source = installed
        runtime_licence = installed / "frozen_application_license.txt"
    if sys.version_info[:2] != (3, 14):
        raise RuntimeError(
            _("This existing native runtime requires Python 3.14 standard libraries.")
        )
    release = release_channel == "github-release"
    initial_commit, initial_dirty = _git_revision()
    if release and initial_dirty:
        raise ValueError(_("A published build requires clean programme sources."))
    source_ignore = _source_filter(release)
    (target / "profile").mkdir()
    runtime = target / "runtime"
    runtime.mkdir()
    LOG.info(_("Copying existing native runtime into %s"), target)
    _copy_runtime(runtime_source, runtime, runtime_inputs)
    credentials = copy_credentials(runtime, credential_libraries)
    shutil.copytree(SOURCE / "gramps", target / "app/gramps", ignore=source_ignore)
    shutil.copy2(SOURCE / "Gramps.py", target / "app/Gramps.py")
    shutil.copytree(resource_base, target / "share")
    _compile_missing_translations(target / "share/locale", source_ignore)
    shutil.copytree(
        installed / "share/glib-2.0", target / "share/glib-2.0", dirs_exist_ok=True
    )
    shutil.copytree(
        installed / "share/icons", target / "share/icons", dirs_exist_ok=True
    )
    shutil.copytree(
        SOURCE / "data",
        target / "share/gramps",
        dirs_exist_ok=True,
        ignore=source_ignore,
    )
    shutil.copytree(
        SOURCE / "images",
        target / "share/gramps/images",
        dirs_exist_ok=True,
        ignore=source_ignore,
    )
    shutil.copy2(WINDOWS_ICON, target / "share/gramps/images/gramps.ico")
    shutil.copytree(
        SOURCE / "images/hicolor",
        target / "share/icons/hicolor",
        dirs_exist_ok=True,
        ignore=source_ignore,
    )
    for filename in ("COPYING", "AUTHORS", "README.md", "NEWS"):
        shutil.copy2(SOURCE / filename, target / filename)
    shutil.copytree(SOURCE / "docs", target / "docs", ignore=source_ignore)
    shutil.copy2(runtime_licence, target / "runtime-licence.txt")
    shutil.copy2(SOURCE / "scripts/portable_desktop.py", target / "launch.py")
    shutil.copy2(SOURCE / "scripts/portable_desktop.cs", target / "launcher.cs")
    if include_uninstaller:
        LOG.info(_("Creating the portable native uninstaller"))
        subprocess.run(
            [
                str(CSC),
                "/nologo",
                "/target:winexe",
                "/win32icon:" + str(WINDOWS_ICON),
                "/platform:x64",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                "/out:" + str(target / "Gramps-Uninstall.exe"),
                str(UNINSTALL_SOURCE),
            ],
            check=True,
        )
    executable = target / "Gramps.exe"
    LOG.info(_("Creating the portable native launcher"))
    subprocess.run(
        [
            str(CSC),
            "/nologo",
            "/target:winexe",
            "/win32icon:" + str(WINDOWS_ICON),
            "/win32manifest:" + str(SOURCE / "scripts/portable_desktop.manifest"),
            "/platform:x64",
            "/r:System.Windows.Forms.dll",
            "/r:System.Web.Extensions.dll",
            "/out:" + str(executable),
            str(target / "launcher.cs"),
        ],
        check=True,
    )
    # Hash while producing the delivery manifest; no application or check is run.
    files = {
        path.relative_to(target).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in sorted(target.rglob("*"))
        if path.is_file()
    }
    git_commit, git_dirty = _git_revision()
    if release and (git_dirty or git_commit != initial_commit):
        raise ValueError(_("Programme sources changed while building the release."))
    locale_count = len(list((target / "share/locale").glob("*/LC_MESSAGES/gramps.mo")))
    delivery_desc = (
        "Published unsigned Windows portable desktop release"
        if release_channel == "github-release"
        else "Local portable desktop; no installation, publication or official release"
    )
    metadata = {
        "product": "Gramps",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit,
        "source_state": (
            "Working tree with uncommitted changes"
            if git_dirty
            else f"Committed git revision {git_commit}"
        ),
        "entry": executable.name,
        "product_version": _product_version(),
        "package_name": package_name,
        "locales_bundled": locale_count,
        "profile": "Empty isolated profile; created on first launch",
        "runtime": "Gramps AIO Python 3.14 / GTK3 runtime bundled locally",
        "expat_source_revision": EXPAT_REVISION,
        "runtime_inputs": EXPAT_INPUTS
        | {filename: digest for version, filename, digest in RUNTIME_PACKAGES.values()}
        | {
            _ucrt_archive(package): digest
            for package, (digest, names) in UCRT_PACKAGES.items()
        },
        "credential_libraries": credentials,
        "delivery": delivery_desc,
        "files": files,
    }
    (target / "build-info.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    LOG.info(_("Created %s"), executable)
    return executable


def _payload_package_name(name: str) -> str:
    """Name the installed programme payload separately from its Setup output."""
    if name.startswith("Gramps-Setup-"):
        return "Gramps-Desktop-" + name[len("Gramps-Setup-") :]
    if name.endswith("-Setup"):
        return name[: -len("-Setup")]
    return name


def _reserved_target(name: str) -> Path:
    """Reserve a fresh direct child of dist for a portable/setup delivery."""
    target = (SOURCE / "dist" / name).resolve()
    if target.parent != (SOURCE / "dist").resolve():
        raise ValueError(_("The portable destination must be directly inside dist."))
    target.mkdir(parents=True, exist_ok=False)
    return target


def build(
    name: str,
    installed: Path,
    resource_base: Path,
    credential_libraries: Path | None,
    release_channel: str = "local",
    runtime_inputs: Path = RUNTIME_INPUTS,
) -> Path:
    """Produce a fresh, separate portable package without replacing another."""
    _require_xml_package(runtime_inputs)
    target = _reserved_target(name)
    return _populate_package(
        target,
        installed,
        resource_base,
        credential_libraries,
        name,
        release_channel=release_channel,
        runtime_inputs=runtime_inputs,
    )


def _zip_payload(payload: Path, archive: Path) -> tuple[int, int]:
    """Write the complete portable package payload and report entries/bytes."""
    entries = 0
    total_bytes = 0
    with zipfile.ZipFile(
        archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as output:
        for path in sorted(payload.rglob("*")):
            relative = path.relative_to(payload).as_posix()
            if path.is_dir():
                output.writestr(relative.rstrip("/") + "/", b"")
            elif path.is_file():
                output.write(path, relative)
                entries += 1
                total_bytes += path.stat().st_size
    return entries, total_bytes


def build_setup(
    name: str,
    installed: Path,
    resource_base: Path,
    credential_libraries: Path | None,
    release_channel: str = "local",
    runtime_inputs: Path = RUNTIME_INPUTS,
) -> Path:
    """Build one setup executable offering update and separate installation."""
    _require_xml_package(runtime_inputs)
    if not CSC.is_file():
        raise RuntimeError(
            _("The .NET Framework C# compiler is required to build Setup.")
        )
    if not SETUP_SOURCE.is_file() or not UNINSTALL_SOURCE.is_file():
        raise RuntimeError(_("The portable Setup or uninstaller source is missing."))
    target = _reserved_target(name)
    with tempfile.TemporaryDirectory(prefix=".setup-build-", dir=target.parent) as temp:
        stage = Path(temp)
        payload = stage / "payload"
        payload.mkdir()
        _populate_package(
            payload,
            installed,
            resource_base,
            credential_libraries,
            _payload_package_name(name),
            True,
            release_channel=release_channel,
            runtime_inputs=runtime_inputs,
        )
        payload_revision = json.loads((payload / "build-info.json").read_bytes())[
            "git_commit"
        ]
        locale_count = len(
            list((payload / "share/locale").glob("*/LC_MESSAGES/gramps.mo"))
        )
        archive = stage / "payload.zip"
        entries, total_bytes = _zip_payload(payload, archive)
        setup = target / "Gramps-Setup.exe"
        LOG.info(_("Creating the portable setup program"))
        subprocess.run(
            [
                str(CSC),
                "/nologo",
                "/target:winexe",
                "/win32icon:" + str(WINDOWS_ICON),
                "/platform:x64",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                "/r:System.IO.Compression.dll",
                "/r:System.IO.Compression.FileSystem.dll",
                "/r:Microsoft.CSharp.dll",
                "/resource:" + str(archive) + "," + PAYLOAD_RESOURCE,
                "/out:" + str(setup),
                str(SETUP_SOURCE),
            ],
            check=True,
        )
    shutil.copy2(SETUP_SOURCE, target / "setup-source.cs")
    shutil.copy2(UNINSTALL_SOURCE, target / "uninstall-source.cs")
    git_commit, git_dirty = _git_revision()
    if release_channel == "github-release" and (
        git_dirty or git_commit != payload_revision
    ):
        raise ValueError(_("Programme sources changed while compiling Setup."))
    setup_info = {
        "product": "Gramps",
        "product_version": _product_version(),
        "package_name": name,
        "git_commit": git_commit,
        "git_dirty": git_dirty,
        "locales_bundled": locale_count,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "setup": setup.name,
        "setup_sha256": sha256(setup.read_bytes()).hexdigest(),
        "payload_files": entries,
        "payload_bytes": total_bytes,
        "modes": ["update existing installation", "install as separate program"],
        "profile_policy": "Update preserves the existing profile; separate uses a new empty profile.",
        "delivery": (
            "Published unsigned Windows setup for Gramps desktop release"
            if release_channel == "github-release"
            else "Local unsigned setup for testing; no publication or official release"
        ),
    }
    (target / "setup-info.json").write_text(
        json.dumps(setup_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (target / "SETUP-README.txt").write_text(
        "Run Gramps-Setup.exe. Choose Upgrade/update to replace the "
        "programme files in an existing Gramps folder while keeping "
        "its profile, family trees and settings. Choose Separate program to "
        "install into a new folder with a new empty profile.\n\n"
        "Silent examples:\n"
        'Gramps-Setup.exe --quiet --mode separate --target "C:\\Path\\To\\New program"\n'
        'Gramps-Setup.exe --quiet --mode update --target "C:\\Path\\To\\Existing program"\n',
        encoding="utf-8",
    )
    LOG.info(_("Created %s"), setup)
    return setup


def main() -> None:
    """Resolve local inputs and produce a fresh delivery without launching it."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument(
        "--runtime", type=Path, default=Path(r"C:\Program Files\GrampsAIO64-6.1.0")
    )
    parser.add_argument(
        "--resources", type=Path, default=SOURCE / "build/native-preview/share"
    )
    parser.add_argument("--credential-libraries", type=Path)
    parser.add_argument("--runtime-inputs", type=Path, default=RUNTIME_INPUTS)
    parser.add_argument(
        "--setup",
        action="store_true",
        help="build a setup program offering update and separate installation",
    )
    parser.add_argument(
        "--release-channel",
        choices=("local", "github-release"),
        default="local",
        help="metadata label for local test builds vs published GitHub releases",
    )
    options = parser.parse_args()
    if options.setup:
        build_setup(
            options.name,
            options.runtime,
            options.resources,
            options.credential_libraries,
            release_channel=options.release_channel,
            runtime_inputs=options.runtime_inputs,
        )
    else:
        build(
            options.name,
            options.runtime,
            options.resources,
            options.credential_libraries,
            release_channel=options.release_channel,
            runtime_inputs=options.runtime_inputs,
        )


if __name__ == "__main__":
    main()
