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
from datetime import datetime, timezone
import gettext
from hashlib import sha256
import importlib.metadata
import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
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
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return commit or "unknown", bool(status)
    except (OSError, subprocess.CalledProcessError):
        return "unknown", True


def _compile_missing_translations(locale_dir: Path) -> int:
    """Compile any missing po/*.po translations into locale_dir/*/LC_MESSAGES/gramps.mo."""
    po_dir = SOURCE / "po"
    if not po_dir.is_dir():
        return 0
    po_files = sorted(po_dir.glob("*.po"))
    missing = [
        po_path
        for po_path in po_files
        if not (locale_dir / po_path.stem / "LC_MESSAGES" / "gramps.mo").is_file()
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
        for relative in distribution.files or []:
            if (
                ".." in relative.parts
                or "__pycache__" in relative.parts
                or str(relative).endswith(".pyc")
            ):
                continue
            original = Path(str(distribution.locate_file(relative)))
            if original.is_file():
                destination = runtime / "lib" / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, destination)
    return included


def _populate_package(
    target: Path,
    installed: Path,
    resource_base: Path,
    credential_libraries: Path | None,
    package_name: str,
    include_uninstaller: bool = False,
    release_channel: str = "local",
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
    (target / "profile").mkdir()
    runtime = target / "runtime"
    runtime.mkdir()
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages")
    LOG.info(_("Copying existing native runtime into %s"), target)
    for part in ("lib", "etc"):
        shutil.copytree(runtime_source / part, runtime / part, ignore=ignore)
    for item in runtime_source.glob("*.dll"):
        shutil.copy2(item, runtime / item.name)
    shutil.copytree(
        Path(sysconfig.get_path("stdlib")), runtime / "stdlib", ignore=ignore
    )
    credentials = copy_credentials(runtime, credential_libraries)
    source_tree = SOURCE / "gramps"

    def source_ignore(directory: str, names: list[str]) -> set[str]:
        """Exclude scratch GEDCOM export companions from the shipped test folder."""
        excluded = set(ignore(directory, names))
        if Path(directory) == source_tree / "cli/test":
            excluded.update(name for name in names if name.startswith("gramps-gedcom-"))
        return excluded

    shutil.copytree(source_tree, target / "app/gramps", ignore=source_ignore)
    shutil.copy2(SOURCE / "Gramps.py", target / "app/Gramps.py")
    shutil.copytree(resource_base, target / "share")
    _compile_missing_translations(target / "share/locale")
    shutil.copytree(
        installed / "share/glib-2.0", target / "share/glib-2.0", dirs_exist_ok=True
    )
    shutil.copytree(
        installed / "share/icons", target / "share/icons", dirs_exist_ok=True
    )
    shutil.copytree(SOURCE / "data", target / "share/gramps", dirs_exist_ok=True)
    shutil.copytree(
        SOURCE / "images", target / "share/gramps/images", dirs_exist_ok=True
    )
    shutil.copy2(WINDOWS_ICON, target / "share/gramps/images/gramps.ico")
    shutil.copytree(
        SOURCE / "images/hicolor", target / "share/icons/hicolor", dirs_exist_ok=True
    )
    for filename in ("COPYING", "AUTHORS", "README.md", "NEWS"):
        shutil.copy2(SOURCE / filename, target / filename)
    shutil.copytree(
        SOURCE / "docs",
        target / "docs",
        ignore=shutil.ignore_patterns("ux", "project-separation-*.json"),
    )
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
            "/platform:x64",
            "/r:System.Windows.Forms.dll",
            "/r:System.Web.Extensions.dll",
            "/out:" + str(executable),
            str(target / "launcher.cs"),
        ],
        check=True,
    )
    # Hash while producing the delivery manifest; no application or check is run.
    files = {}
    for directory in (target / "app", target / "share"):
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                files[path.relative_to(target).as_posix()] = sha256(
                    path.read_bytes()
                ).hexdigest()
    root_files = ["launch.py", "launcher.cs", executable.name]
    if include_uninstaller:
        root_files.append("Gramps-Uninstall.exe")
    for filename in root_files:
        files[filename] = sha256((target / filename).read_bytes()).hexdigest()
    git_commit, git_dirty = _git_revision()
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
) -> Path:
    """Produce a fresh, separate portable package without replacing another."""
    target = _reserved_target(name)
    return _populate_package(
        target,
        installed,
        resource_base,
        credential_libraries,
        name,
        release_channel=release_channel,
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
) -> Path:
    """Build one setup executable offering update and separate installation."""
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
        )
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
        )
    else:
        build(
            options.name,
            options.runtime,
            options.resources,
            options.credential_libraries,
            release_channel=options.release_channel,
        )


if __name__ == "__main__":
    main()
