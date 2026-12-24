#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
Images found by the GWizard Multi-Archive Citation Scan: staged, reviewed,
then attached.

Staging
-------
A found image is first downloaded to a staging folder outside the Family
Tree (``staging_dir``), listed in ``StagingIndex``; nothing in the tree
changes until it is accepted in the review window. A record whose images may
only be linked (see citesearch.ImagePolicy) is staged as a link, without a
file.

Duplicates
----------
``MediaHashIndex`` recognises an image the tree already has, under another
name or as a different scan of the same picture: an exact copy by checksum,
a near copy by a perceptual hash (a 64-bit difference hash, compared by how
many bits differ; needs Pillow, otherwise only exact copies are found).

Attaching
---------
``attach_image`` moves the accepted file into the base media folder, named
the way GWizard Media Fix names files, and

* fills in the citation's image whose file is missing (keeping that media
  object, its description and everything that already refers to it), or
* adds a new image to the citation.

Either way the media object gets provenance attributes (``GWizard Source``,
``GWizard Record``, ``GWizard URL``, ``GWizard Retrieved``, ``GWizard
Confidence``). ``link_record`` records a link-only image on the citation
instead, and ``use_existing_image`` attaches an image the tree already has.

An attached image whose file could not be moved (older versions could not
move files to another drive) is still in the staging folder;
``stranded_images`` finds those and ``move_stranded_images`` moves them.

No GTK.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import hashlib
import json
import logging
import mimetypes
import os
import shutil
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale, USER_DATA, VERSION
from gramps.gen.db import DbTxn
from gramps.gen.gwizard.gwizard_filemerge_medianaming import (
    person_media_filename,
    place_file,
)
from gramps.gen.lib import Attribute, Media, MediaRef, SrcAttribute
from gramps.gen.types import CitationHandle, MediaGrampsID, MediaHandle, PersonHandle
from gramps.gen.utils.file import create_checksum, media_path, relative_path

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)

# Provenance attributes on an attached image (and on a citation, for links).
ATTR_SOURCE = "GWizard Source"
ATTR_RECORD = "GWizard Record"
ATTR_URL = "GWizard URL"
ATTR_RETRIEVED = "GWizard Retrieved"
ATTR_CONFIDENCE = "GWizard Confidence"
ATTR_IMAGE_URL = "GWizard Image URL"
PROVENANCE = (ATTR_SOURCE, ATTR_RECORD, ATTR_URL, ATTR_RETRIEVED, ATTR_CONFIDENCE)

# Largest file downloaded.
MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024
DOWNLOAD_TIMEOUT = 60.0
ACCEPTED_TYPES = ("image/", "application/pdf")
# Perceptual hashes this many bits apart (of 64) or fewer are the same picture.
NEAR_DISTANCE = 6

STAGED_PENDING = "pending"
STAGED_ACCEPTED = "accepted"
STAGED_REJECTED = "rejected"

KIND_FILE = "file"
KIND_LINK = "link"


# ------------------------------------------------------------
#
# StagedImage
#
# ------------------------------------------------------------
@dataclass
class StagedImage:
    """
    An image found for a citation, waiting for review.

    ``path`` is the downloaded file (empty for a link); ``url`` the record's
    page, ``image_url`` the image itself.
    """

    staged_id: str
    citation: CitationHandle
    source_id: str
    source_title: str
    record_key: str
    label: str
    url: str = ""
    image_url: str = ""
    path: str = ""
    kind: str = KIND_FILE
    confidence: float = 0.0
    retrieved_at: float = 0.0
    status: str = STAGED_PENDING
    person: PersonHandle = PersonHandle("")
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable form."""
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> StagedImage:
        """Return a staged image from its to_dict() form."""
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in raw.items() if k in known})


def staging_dir(db: Any) -> str:
    """Return the staging folder of a Family Tree (outside the tree)."""
    try:
        dbid = str(db.get_dbid() or "")
    except Exception:
        dbid = ""
    safe = "".join(c for c in dbid if c.isalnum() or c in "-_") or "default"
    return os.path.join(USER_DATA, "gwizard", "citescan", "staging", safe)


def staged_id(source_id: str, citation: str, key: str, image_url: str) -> str:
    """Return the id of a staged image (the same image is staged once)."""
    text = "\x1f".join((source_id, citation, key, image_url))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------
#
# StagingIndex
#
# ------------------------------------------------------------
class StagingIndex:
    """The staged images of a Family Tree, kept in index.json in its folder."""

    def __init__(self, folder: str | None) -> None:
        """Load the index in ``folder`` (None keeps it in memory only)."""
        self.folder = folder
        self.items: dict[str, StagedImage] = {}
        self.dirty = False
        self._lock = threading.Lock()
        path = self.index_path
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    raw = json.load(handle)
                for entry in raw.get("images") or []:
                    item = StagedImage.from_dict(entry)
                    self.items[item.staged_id] = item
            except (OSError, ValueError, TypeError) as err:
                LOG.warning("Ignoring unreadable staging index %s: %s", path, err)

    @property
    def index_path(self) -> str:
        """The index file ('' when in memory only)."""
        return os.path.join(self.folder, "index.json") if self.folder else ""

    def has(self, staged: str) -> bool:
        """Whether an image was staged already (whatever became of it)."""
        with self._lock:
            return staged in self.items

    def add(self, item: StagedImage) -> None:
        """Add (or replace) a staged image."""
        with self._lock:
            self.items[item.staged_id] = item
            self.dirty = True

    def pending(self) -> list[StagedImage]:
        """Return the images waiting for review, best first."""
        with self._lock:
            waiting = [i for i in self.items.values() if i.status == STAGED_PENDING]
        return sorted(waiting, key=lambda i: (-i.confidence, i.retrieved_at))

    def set_status(self, staged: str, status: str) -> None:
        """Mark a staged image accepted or rejected (a rejected file is removed)."""
        with self._lock:
            item = self.items.get(staged)
            if item is None:
                return
            item.status = status
            self.dirty = True
            if status == STAGED_REJECTED and item.path and os.path.isfile(item.path):
                try:
                    os.remove(item.path)
                except OSError:
                    LOG.warning("Could not remove %s", item.path)
                item.path = ""

    def save(self) -> None:
        """Write the index, if anything changed."""
        if not self.folder or not self.dirty:
            return
        with self._lock:
            data = {"images": [i.to_dict() for i in self.items.values()]}
            self.dirty = False
        try:
            os.makedirs(self.folder, exist_ok=True)
            tmp = self.index_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=1)
            os.replace(tmp, self.index_path)
        except OSError as err:
            LOG.warning("Could not save the staging index: %s", err)


# ------------------------------------------------------------
#
# Downloading
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# DownloadError
#
# ------------------------------------------------------------
class DownloadError(RuntimeError):
    """A download that failed or was not an image."""


def _extension(url: str, content_type: str) -> str:
    """Return a file extension for a download, with the dot."""
    ext = mimetypes.guess_extension((content_type or "").split(";")[0].strip()) or ""
    if ext in ("", ".bin", ".jpe", ".jfif"):
        url_ext = os.path.splitext(urlparse(url).path)[1].lower()
        ext = url_ext if 1 < len(url_ext) <= 5 else (ext or ".jpg")
    return ".jpg" if ext in (".jpe", ".jfif", ".jpeg") else ext


def download(
    url: str,
    folder: str,
    stem: str,
    opener: Callable[..., Any] | None = None,
    timeout: float = DOWNLOAD_TIMEOUT,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    cancel: threading.Event | None = None,
    accepted: tuple[str, ...] = ACCEPTED_TYPES,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """
    Download an image (or PDF) to ``folder``/``stem``.<ext> and return the
    file. Raises DownloadError for anything that is not an image or PDF,
    or is too large. Worker thread.

    :param accepted: Starts of the content types taken as an image or PDF.
    :param progress: Called with the bytes read so far and the file's size
        (0 when the server does not give it).
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": f"Gramps/{VERSION} (GWizard Citation Scan)"}
    )
    open_url = opener or urllib.request.urlopen
    tmp = ""
    try:
        response = open_url(request, timeout=timeout)
    except Exception as err:
        raise DownloadError(str(err)) from err
    try:
        content_type = str(response.headers.get("Content-Type") or "")
        if content_type and not content_type.lower().startswith(accepted):
            raise DownloadError(_("Not an image: %s") % content_type)
        length = response.headers.get("Content-Length")
        if length and int(length) > max_bytes:
            raise DownloadError(_("The file is too large (%s bytes).") % length)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, stem + _extension(url, content_type))
        tmp = path + ".part"
        size = 0
        with open(tmp, "wb") as handle:
            while True:
                if cancel is not None and cancel.is_set():
                    raise DownloadError(_("Cancelled."))
                chunk = response.read(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise DownloadError(_("The file is too large."))
                handle.write(chunk)
                if progress is not None:
                    progress(size, int(length or 0))
        if not size:
            raise DownloadError(_("The download was empty."))
        os.replace(tmp, path)
        return path
    except DownloadError:
        _remove_quietly(tmp)
        raise
    except Exception as err:
        _remove_quietly(tmp)
        raise DownloadError(str(err)) from err
    finally:
        try:
            response.close()
        except Exception:
            pass


def _remove_quietly(path: str) -> None:
    """Remove a file if it is there."""
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


# ------------------------------------------------------------
#
# Duplicates
#
# ------------------------------------------------------------
def picture_hash(path: str) -> int | None:
    """
    Return a 64-bit difference hash of a picture (resized to 9x8 grey
    pixels, one bit per neighbour comparison), or None when it is not a
    picture Pillow can read (or Pillow is missing).
    """
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as picture:
            grey = picture.convert("L").resize((9, 8))
            pixels = list(grey.tobytes())
    except Exception:
        return None
    value = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            value = (value << 1) | (1 if left > right else 0)
    return value


def hash_distance(first: int, second: int) -> int:
    """Return how many bits two picture hashes differ in."""
    return bin(first ^ second).count("1")


# ------------------------------------------------------------
#
# Duplicate
#
# ------------------------------------------------------------
@dataclass
class Duplicate:
    """An image the tree already has that is the same as a found one."""

    handle: MediaHandle
    gramps_id: str
    path: str
    distance: int  # 0 for an exact copy

    def exact(self) -> bool:
        """Whether it is the same file."""
        return self.distance == 0


# ------------------------------------------------------------
#
# MediaHashIndex
#
# ------------------------------------------------------------
@dataclass
class MediaHashIndex:
    """
    Checksums and picture hashes of the tree's images, to recognise a found
    image the tree already has. ``collect`` reads the media objects (main
    thread); ``compute`` hashes the files (any thread), reusing hashes kept
    in ``cache_path`` for files unchanged since.
    """

    cache_path: str | None = None
    # (handle, Gramps ID, full path, checksum Gramps recorded)
    files: list[tuple[MediaHandle, str, str, str]] = field(default_factory=list)
    hashes: dict[MediaHandle, int] = field(default_factory=dict)
    checksums: dict[MediaHandle, str] = field(default_factory=dict)
    ready: bool = False

    def collect(self, db: Any) -> None:
        """Read the tree's images that exist on disk (main thread)."""
        base = media_path(db)
        self.files = []
        for media in db.iter_media():
            path = str(media.get_path() or "")
            if not path or path.lower().startswith(("http://", "https://")):
                continue
            full = path if os.path.isabs(path) else os.path.join(base, path)
            if os.path.isfile(full):
                self.files.append(
                    (
                        MediaHandle(media.get_handle()),
                        str(media.get_gramps_id() or ""),
                        full,
                        str(media.get_checksum() or ""),
                    )
                )

    def _load_cache(self) -> dict[str, Any]:
        """Return kept hashes by file (path|size|mtime)."""
        if not self.cache_path or not os.path.isfile(self.cache_path):
            return {}
        try:
            with open(self.cache_path, encoding="utf-8") as handle:
                return dict(json.load(handle) or {})
        except (OSError, ValueError, TypeError):
            return {}

    def compute(self, cancel: threading.Event | None = None) -> None:
        """Hash every collected file (worker thread)."""
        kept = self._load_cache()
        fresh: dict[str, Any] = {}
        for handle, _gid, full, checksum in self.files:
            if cancel is not None and cancel.is_set():
                return
            try:
                stat = os.stat(full)
            except OSError:
                continue
            key = f"{full}|{stat.st_size}|{int(stat.st_mtime)}"
            entry = kept.get(key)
            if entry is None:
                entry = {
                    "md5": checksum or create_checksum(full),
                    "dhash": picture_hash(full),
                }
            fresh[key] = entry
            self.checksums[handle] = str(entry.get("md5") or "")
            if entry.get("dhash") is not None:
                self.hashes[handle] = int(entry["dhash"])
        self.ready = True
        if self.cache_path:
            try:
                os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
                with open(self.cache_path, "w", encoding="utf-8") as out:
                    json.dump(fresh, out)
            except OSError as err:
                LOG.warning("Could not save media hashes: %s", err)

    def find(self, path: str, max_distance: int = NEAR_DISTANCE) -> Duplicate | None:
        """Return the tree image that is the same as ``path``, if any."""
        info = {h: (gid, full) for h, gid, full, _c in self.files}
        checksum = create_checksum(path)
        for handle, digest in self.checksums.items():
            if checksum and digest == checksum:
                gid, full = info.get(handle, ("", ""))
                return Duplicate(handle, gid, full, 0)
        found = picture_hash(path)
        if found is None:
            return None
        best: Duplicate | None = None
        for handle, dhash in self.hashes.items():
            distance = hash_distance(found, dhash)
            if distance <= max_distance and (best is None or distance < best.distance):
                gid, full = info.get(handle, ("", ""))
                best = Duplicate(handle, gid, full, max(distance, 1))
        return best


# ------------------------------------------------------------
#
# Attaching
#
# ------------------------------------------------------------
def _set_attribute(obj: Any, attr_class: type, name: str, value: str) -> None:
    """Set (replace) one attribute of a media object or citation."""
    if not value:
        return
    for attr in obj.get_attribute_list():
        if str(attr.get_type()) == name:
            attr.set_value(value)
            return
    attr = attr_class()
    attr.set_type(name)
    attr.set_value(value)
    obj.add_attribute(attr)


def _provenance(obj: Any, attr_class: type, staged: StagedImage) -> None:
    """Record where a found image came from."""
    when = time.strftime("%Y-%m-%d", time.localtime(staged.retrieved_at or time.time()))
    _set_attribute(
        obj, attr_class, ATTR_SOURCE, staged.source_title or staged.source_id
    )
    _set_attribute(obj, attr_class, ATTR_RECORD, staged.record_key)
    _set_attribute(obj, attr_class, ATTR_URL, staged.url)
    _set_attribute(obj, attr_class, ATTR_RETRIEVED, when)
    if staged.confidence:
        _set_attribute(obj, attr_class, ATTR_CONFIDENCE, f"{staged.confidence:.0f}%")


def provenance_of(obj: Any) -> dict[str, str]:
    """Return the provenance attributes of a media object or citation."""
    return {
        str(attr.get_type()): str(attr.get_value() or "")
        for attr in obj.get_attribute_list()
        if str(attr.get_type()) in PROVENANCE + (ATTR_IMAGE_URL,)
    }


def _citation_year(citation: Any) -> int | str:
    """Return a citation's year, or ''."""
    try:
        date = citation.get_date_object()
        return date.get_year() if not date.is_empty() else ""
    except Exception:
        return ""


def _mime_type(path: str) -> str:
    """Return a file's mime type."""
    try:
        from gramps.gen.mime import get_type

        return str(get_type(path) or "")
    except Exception:
        return mimetypes.guess_type(path)[0] or ""


def place_in_tree(
    db: Any,
    staged: StagedImage,
    description: str,
    person: Any = None,
    year: int | str = "",
    media_id: MediaGrampsID = MediaGrampsID(""),
) -> tuple[str, str]:
    """
    Move a staged file into the base media folder under its Media Fix name.
    Return (the full path, the path to record: relative to the base media
    folder when it is under it).
    """
    base = media_path(db)
    ext = os.path.splitext(staged.path)[1]
    name = person_media_filename(
        db, person, description, ext, year, media_id=media_id, file_path=staged.path
    )
    folder = base if base and os.path.isdir(base) else os.path.dirname(staged.path)
    full = place_file(staged.path, os.path.join(folder, name), cache_levels=0)
    recorded = relative_path(full, base) if base and os.path.isdir(base) else full
    return full, recorded


def attach_image(
    db: Any,
    staged: StagedImage,
    fill_media: MediaHandle | None = None,
    description: str = "",
) -> MediaHandle:
    """
    Attach an accepted staged file to its citation and return the media
    object it is now in: ``fill_media`` (an image of the citation whose file
    is missing) gets the file, else a new image is added to the citation.
    Nothing already in the tree is removed or overwritten but the missing
    file's path.
    """
    citation = db.get_citation_from_handle(staged.citation)
    if citation is None:
        raise ValueError(_("The citation is no longer in the Family Tree."))
    if not staged.path or not os.path.isfile(staged.path):
        raise ValueError(_("The downloaded file is gone; fetch it again."))
    person = db.get_person_from_handle(staged.person) if staged.person else None
    target = db.get_media_from_handle(fill_media) if fill_media else None
    desc = (
        description
        or (str(target.get_description() or "") if target is not None else "")
        or staged.label
    )
    full, recorded = place_in_tree(
        db,
        staged,
        desc,
        person,
        _citation_year(citation),
        MediaGrampsID(str(target.get_gramps_id() or "") if target is not None else ""),
    )
    with DbTxn(_("GWizard Citation Scan: attach image"), db) as trans:
        if target is not None:
            media = target
        else:
            media = Media()
            media.set_description(desc)
        media.set_path(recorded)
        media.set_mime_type(_mime_type(full))
        media.set_checksum(create_checksum(full))
        _provenance(media, Attribute, staged)
        if target is not None:
            db.commit_media(media, trans)
        else:
            db.add_media(media, trans)
            ref = MediaRef()
            ref.set_reference_handle(media.get_handle())
            citation.add_media_reference(ref)
            db.commit_citation(citation, trans)
    staged.path = full
    return MediaHandle(media.get_handle())


def stranded_images(db: Any, folder: str | None) -> dict[MediaHandle, str]:
    """
    Return the tree's images whose file is still in the staging ``folder``,
    as {media handle: full path}.
    """
    if not folder:
        return {}
    base = media_path(db)
    inside = os.path.normcase(os.path.abspath(folder)) + os.sep
    found: dict[MediaHandle, str] = {}
    for media in db.iter_media():
        path = str(media.get_path() or "")
        if not path or path.lower().startswith(("http://", "https://")):
            continue
        # An absolute path replaces the base in the join.
        full = os.path.abspath(os.path.join(base, path))
        if os.path.normcase(full).startswith(inside) and os.path.isfile(full):
            found[MediaHandle(media.get_handle())] = full
    return found


def move_stranded_images(db: Any, staging: StagingIndex) -> tuple[int, int]:
    """
    Move attached images still in the staging folder into the base media
    folder, under their Media Fix names, and point the tree at them. Return
    how many were moved and how many could not be.
    """
    attached = {
        os.path.normcase(os.path.abspath(item.path)): item
        for item in staging.items.values()
        if item.path and item.status == STAGED_ACCEPTED
    }
    by_file: dict[str, list[MediaHandle]] = {}
    for handle, full in stranded_images(db, staging.folder).items():
        by_file.setdefault(full, []).append(handle)
    moved = failed = 0
    for full, handles in by_file.items():
        item = attached.get(os.path.normcase(full))
        media = db.get_media_from_handle(handles[0])
        person = year = None
        if item is not None:
            if item.person and db.has_person_handle(item.person):
                person = db.get_person_from_handle(item.person)
            if db.has_citation_handle(item.citation):
                year = _citation_year(db.get_citation_from_handle(item.citation))
        placed, recorded = place_in_tree(
            db,
            StagedImage("", CitationHandle(""), "", "", "", "", path=full),
            str(media.get_description() or ""),
            person,
            year or "",
            MediaGrampsID(str(media.get_gramps_id() or "")),
        )
        if os.path.normcase(placed) == os.path.normcase(full):
            failed += len(handles)
            continue
        try:
            with DbTxn(_("GWizard Citation Scan: move images"), db) as trans:
                for handle in handles:
                    media = db.get_media_from_handle(handle)
                    media.set_path(recorded)
                    db.commit_media(media, trans)
        except Exception:
            # The tree still names the staging file, so put it back.
            shutil.copy2(placed, full)
            raise
        if item is not None:
            item.path = placed
            staging.dirty = True
        moved += len(handles)
    staging.save()
    return moved, failed


def use_existing_image(db: Any, staged: StagedImage, existing: MediaHandle) -> bool:
    """
    Attach an image the tree already has (a duplicate of the found one) to
    the citation, if it is not attached yet. Return True when it was added.
    """
    citation = db.get_citation_from_handle(staged.citation)
    if citation is None:
        return False
    if any(ref.ref == existing for ref in citation.get_media_list()):
        return False
    with DbTxn(_("GWizard Citation Scan: attach existing image"), db) as trans:
        ref = MediaRef()
        ref.set_reference_handle(existing)
        citation.add_media_reference(ref)
        db.commit_citation(citation, trans)
    return True


def link_record(db: Any, staged: StagedImage) -> None:
    """
    Record a link-only image on the citation: its image (or record) web
    address and where it came from, as citation attributes.
    """
    citation = db.get_citation_from_handle(staged.citation)
    if citation is None:
        raise ValueError(_("The citation is no longer in the Family Tree."))
    with DbTxn(_("GWizard Citation Scan: link image"), db) as trans:
        _set_attribute(
            citation, SrcAttribute, ATTR_IMAGE_URL, staged.image_url or staged.url
        )
        _provenance(citation, SrcAttribute, staged)
        db.commit_citation(citation, trans)


def attached_by_source(
    db: Any, citations: Iterable[CitationHandle] | None = None
) -> dict[str, int]:
    """
    Return how many images (and links) the scan attached, by the source's
    title, from the provenance attributes.
    """
    counts: dict[str, int] = {}
    for media in db.iter_media():
        source = provenance_of(media).get(ATTR_SOURCE)
        if source:
            counts[source] = counts.get(source, 0) + 1
    handles = db.iter_citation_handles() if citations is None else citations
    for handle in handles:
        citation = db.get_citation_from_handle(handle)
        if citation is None:
            continue
        found = provenance_of(citation)
        if found.get(ATTR_IMAGE_URL) and found.get(ATTR_SOURCE):
            source = found[ATTR_SOURCE]
            counts[source] = counts.get(source, 0) + 1
    return counts
