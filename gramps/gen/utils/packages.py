#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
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

"""Read and publish local add-on archives and bundled Python dependencies."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import tarfile
import tempfile
from typing import IO, TypeVar
import zipfile

LOG = logging.getLogger(__name__)
StageFiles = Callable[[dict[Path, bytes]], None]
Member = TypeVar("Member")
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]) *($|\.)", re.I)


def member_path(name: str) -> Path:
    """Require a relative file name usable without rewriting on Windows or Unix."""
    path = Path(name)
    if (
        not path.parts
        or path.anchor
        or PureWindowsPath(name).anchor
        or ".." in path.parts
        or "\\" in name
        or ":" in name
        or "\x00" in name
        or any(part.endswith((".", " ")) or _DEVICE.match(part) for part in path.parts)
    ):
        raise ValueError
    return path


def _read_members(
    archive: tarfile.TarFile | zipfile.ZipFile,
    reader: Callable[[IO[bytes], int], Member],
    *,
    limit: int = 256 * 1024 * 1024,
    max_entries: int = 10000,
) -> dict[Path, Member]:
    """Check the same bounds and paths for preview and installation."""
    files: dict[Path, Member] = {}
    directories: set[Path] = set()
    remaining = limit
    entries = archive.infolist() if isinstance(archive, zipfile.ZipFile) else archive
    for index, entry in enumerate(entries):
        if index >= max_entries:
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
        path = member_path(name)
        if path in files or path in directories or not 0 <= size <= remaining:
            raise ValueError
        for parent in path.parents:
            if parent in files:
                raise ValueError
            if parent in directories:
                break
            directories.add(parent)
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
            files[path] = reader(stream, size)
        remaining -= size
    return files


def archive_files(
    archive: tarfile.TarFile | zipfile.ZipFile,
    *,
    limit: int = 256 * 1024 * 1024,
    max_entries: int = 10000,
) -> dict[Path, bytes]:
    """Retain verified regular files for a staged installation."""

    def read_file(stream: IO[bytes], size: int) -> bytes:
        """Reject incomplete or oversized members."""
        data = stream.read(size + 1)
        if len(data) != size:
            raise ValueError
        return data

    return _read_members(archive, read_file, limit=limit, max_entries=max_entries)


def archive_sizes(archive: tarfile.TarFile | zipfile.ZipFile) -> dict[Path, int]:
    """Verify the entire payload but keep only names and sizes for preview."""

    def measure(stream: IO[bytes], size: int) -> int:
        """Read through the final checksum without retaining expanded data."""
        remaining = size
        while remaining:
            chunk = stream.read(min(remaining, 128 * 1024))
            if not chunk:
                raise ValueError
            remaining -= len(chunk)
        if stream.read(1):
            raise ValueError
        return size

    return _read_members(archive, measure)


def _check_target(path: Path, directory: bool) -> bool:
    """Reject links, reparse points and file/directory collisions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    required = stat.S_ISDIR if directory else stat.S_ISREG
    if not required(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError
    return True


def _publish(root: Path, pending: dict[Path, Path]) -> None:
    """Keep original files until the last staged replacement succeeds."""
    directories: list[Path] = []
    published: dict[Path, Path | None] = {}
    backups: set[Path] = set()
    try:
        for relative, staged in pending.items():
            for parent in reversed(relative.parents):
                folder = root / parent
                if not _check_target(folder, directory=True):
                    folder.mkdir()
                    directories.append(folder)
            target = root / relative
            backup = None
            if _check_target(target, directory=False):
                with tempfile.NamedTemporaryFile(
                    dir=target.parent, delete=False
                ) as saved:
                    backup = Path(saved.name)
                    backups.add(backup)
                shutil.copy2(target, backup)
            staged.replace(target)
            published[target] = backup
    except BaseException:
        for target, backup in reversed(published.items()):
            try:
                if backup is None:
                    target.unlink(missing_ok=True)
                else:
                    backups.discard(backup)
                    backup.replace(target)
            except OSError:
                LOG.exception(
                    "Could not restore %s; saved original: %s", target, backup
                )
        for folder in reversed(directories):
            try:
                folder.rmdir()
            except OSError:
                LOG.warning("Could not remove new package directory %s", folder)
        raise
    finally:
        for saved_path in backups:
            try:
                saved_path.unlink(missing_ok=True)
            except OSError:
                LOG.warning("Could not remove saved package file %s", saved_path)


@contextmanager
def package_install(root: Path) -> Iterator[StageFiles]:
    """Commit a complete set of packages only after every member has been read."""
    root.mkdir(parents=True, exist_ok=True)
    _check_target(root, directory=True)
    pending: dict[Path, Path] = {}
    with tempfile.TemporaryDirectory(dir=root, prefix=".gramps-install-") as folder:
        staging = Path(folder)

        def stage(files: dict[Path, bytes]) -> None:
            """Spool each wheel to the destination volume before reading the next."""
            for relative, data in files.items():
                member_path(relative.as_posix())
                if relative in pending:
                    if pending[relative].read_bytes() != data:
                        raise ValueError
                    continue
                staged = staging / str(len(pending))
                staged.write_bytes(data)
                pending[relative] = staged

        yield stage
        for relative in pending:
            for parent in reversed(relative.parents):
                if parent in pending or root / parent == staging:
                    raise ValueError
                _check_target(root / parent, directory=True)
            _check_target(root / relative, directory=False)
        _publish(root, pending)
