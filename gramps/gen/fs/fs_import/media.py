#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps developers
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
"""Preserve explicitly reviewed local files alongside an atomic record import."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass
import hashlib
import logging
from pathlib import Path
import shutil
import stat
import tempfile
from types import TracebackType

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbWriteBase, DbTxn
from gramps.gen.errors import ValidationError
from gramps.gen.lib import Attribute, Citation, Media, MediaRef
from gramps.gen.mime import get_type
from gramps.gen.types import MediaHandle
from gramps.gen.utils.file import media_path, media_path_full, relative_path

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
FINGERPRINT_ATTRIBUTE = "_GRAMPS_IMPORTED_FILE_SHA256"


def file_identity(path: Path) -> tuple[int, int, int, int]:
    """Reject non-files and capture replacement, length and modification state."""
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValidationError(_("Choose a regular local file for the attachment."))
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def file_hashes(path: Path) -> tuple[str, str]:
    """Stream review SHA-256 and the native Media MD5 checksum together."""
    sha256, md5 = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha256.update(chunk)
            md5.update(chunk)
    return sha256.hexdigest(), md5.hexdigest()


# -------------------------------------------------------------------------
# ReviewedFile
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class ReviewedFile:
    """Immutable file identity and content displayed in the acceptance review."""

    path: Path
    identity: tuple[int, int, int, int]
    digest: str
    checksum: str
    mime_type: str

    @classmethod
    def capture(cls, filename: str) -> "ReviewedFile":
        """Read the selected original without changing or copying it."""
        try:
            path = Path(filename).absolute()
            identity = file_identity(path)
            digest, checksum = file_hashes(path)
            if file_identity(path) != identity:
                raise ValidationError(_("The selected file changed while reading it."))
            return cls(path, identity, digest, checksum, get_type(str(path)))
        except OSError as error:
            raise ValidationError(_("The selected file cannot be read.")) from error

    def validate(self) -> None:
        """Reject removed, replaced or edited originals, including same-size edits."""
        try:
            if (
                file_identity(self.path) != self.identity
                or file_hashes(self.path) != (self.digest, self.checksum)
                or file_identity(self.path) != self.identity
            ):
                raise ValidationError(
                    _("An attachment changed. Select the file again.")
                )
        except OSError as error:
            raise ValidationError(
                _("An attachment is unavailable. Select the file again.")
            ) from error


# -------------------------------------------------------------------------
# MediaBatch
# -------------------------------------------------------------------------
class MediaBatch:
    """Own new files until the enclosing database transaction has committed."""

    def __init__(self, database: DbWriteBase, files: list[ReviewedFile]) -> None:
        """Capture the target tree without changing its configured media base."""
        self.database = database
        self.files = files
        self.base = Path(media_path(database)).absolute()
        self.directory: Path | None = None
        self.paths: dict[str, Path] = {}
        self.handles: dict[str, MediaHandle] = {}
        self.owned: dict[Path, tuple[str, str]] = {}

    def __enter__(self) -> "MediaBatch":
        """Prepare verified durable copies before any native record is changed."""
        try:
            for item in self.files:
                item.validate()
            if not self.files:
                return self
            wanted = {item.digest: item for item in self.files}
            for handle in self.database.get_media_handles():
                record = self.database.get_media_from_handle(handle)
                if record is None:
                    continue
                fingerprints = {
                    attr.get_value()
                    for attr in record.get_attribute_list()
                    if attr.get_type() == FINGERPRINT_ATTRIBUTE
                }
                for digest in fingerprints & wanted.keys() - self.paths.keys():
                    item = wanted[digest]
                    path = Path(media_path_full(self.database, record.get_path()))
                    try:
                        same_content = file_hashes(path) == (digest, item.checksum)
                    except OSError:
                        same_content = False
                    if same_content and record.get_checksum() == item.checksum:
                        self.paths[digest], self.handles[digest] = path, handle
            for digest, item in wanted.items():
                if digest in self.paths:
                    continue
                if self.directory is None:
                    self.base.mkdir(parents=True, exist_ok=True)
                    self.directory = Path(
                        tempfile.mkdtemp(prefix="gramps-import-", dir=self.base)
                    )
                suffix = item.path.suffix
                if len(suffix) > 16 or not suffix.removeprefix(".").isalnum():
                    suffix = ""
                path = self.directory / (digest + suffix.lower())
                with path.open("xb") as destination:
                    try:
                        with item.path.open("rb") as source:
                            shutil.copyfileobj(source, destination, 1024 * 1024)
                    finally:
                        destination.flush()
                        # Even a partial copy belongs to this review, never the user.
                        self.owned[path] = file_hashes(path)
                item.validate()
                if self.owned[path] != (digest, item.checksum):
                    raise ValidationError(
                        _("The attachment copy could not be verified.")
                    )
                self.paths[digest] = path
            return self
        except Exception:
            self.cleanup()
            raise

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Keep committed files through Undo so native Redo can restore their links."""
        if error_type is not None:
            self.cleanup()

    def cleanup(self) -> None:
        """Remove only unchanged files created by this failed review."""
        for path, fingerprint in self.owned.items():
            try:
                if path.parent == self.directory and file_hashes(path) == fingerprint:
                    path.unlink()
            except OSError:
                LOG.warning("Could not remove an uncommitted attachment copy")
        if self.directory is not None:
            try:
                self.directory.rmdir()
            except OSError:
                LOG.warning("Retained an import directory containing changed files")

    def attach(
        self, citation: Citation, files: list[ReviewedFile], transaction: DbTxn
    ) -> list[MediaHandle]:
        """Share verified native Media records without rewriting existing metadata."""
        if Path(media_path(self.database)).absolute() != self.base:
            raise ValidationError(_("The media folder changed. Reopen the review."))
        result = []
        for item in files:
            path = self.paths.get(item.digest)
            if path is None or file_hashes(path) != (item.digest, item.checksum):
                raise ValidationError(_("The reviewed attachment copy changed."))
            handle = self.handles.get(item.digest)
            if handle is None:
                record = Media()
                record.set_path(relative_path(str(path), str(self.base)))
                if Path(media_path_full(self.database, record.get_path())) != path:
                    raise ValidationError(
                        _("The attachment path could not be preserved.")
                    )
                record.set_mime_type(item.mime_type)
                record.set_checksum(item.checksum)
                record.set_description(item.path.name)
                attribute = Attribute()
                attribute.set_type(FINGERPRINT_ATTRIBUTE)
                attribute.set_value(item.digest)
                record.add_attribute(attribute)
                self.database.add_media(record, transaction)
                handle = record.handle
                self.handles[item.digest] = handle
            if handle not in {ref.ref for ref in citation.get_media_list()}:
                reference = MediaRef()
                reference.ref = handle
                citation.add_media_reference(reference)
            if handle not in result:
                result.append(handle)
        return result
