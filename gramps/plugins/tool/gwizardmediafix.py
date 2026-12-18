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

"""GWizard Media Fix tool: Find missing media, consolidate media locations, and apply filename standards."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import difflib
import logging
import functools
import os
import re
import sys
from typing import Any

# -------------------------------------------------------------------------
#
# GTK modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk, Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.mime import get_type, is_valid_type
from gramps.gen.const import GRAMPS_LOCALE as glocale, USER_HOME, USER_PICTURES
from gramps.gen.db import DbReadBase, DbTxn, DbWriteBase
from gramps.gen.errors import HandleError
from gramps.gen.types import (
    AnyGrampsID,
    AnyHandle,
    CitationHandle,
    EventHandle,
    MediaGrampsID,
    MediaHandle,
    NoteGrampsID,
    NoteHandle,
    PersonHandle,
)
from gramps.gen.utils.file import expand_path, media_path, media_path_full
from gramps.gui.dialog import OkDialog, QuestionDialog2
from gramps.gui.display import display_url
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.plug import tool

# -------------------------------------------------------------------------
#
# GWizard modules
#
# -------------------------------------------------------------------------
try:
    from .gwizard_mediafix_common import (
        SelectableLabel,
        TableLabel,
        HeaderLabel,
        create_table_grid,
        clean_path,
        is_absolute_path,
        path_key,
        to_db_path,
        unique_destination,
        consolidation_destination,
        keeps_numbered_name,
        same_content,
        relocate_file,
        build_basename_index,
        MoveLog,
        MOVE_LOG_NAME,
        undo_logged_run,
        last_logged_run,
        read_move_log,
        escape_markup,
        full_media_path,
        is_bare_media,
        has_media_fixed_tag,
        add_media_fixed_tag,
        file_checksum,
        refresh_checksum,
        build_checksum_index,
        hash_candidates,
        pick_content_match,
        extension_key,
        media_checksum,
        IMPORT_NOTE_PREFIX,
        gramps_id_key,
        remove_media_with_import_notes,
    )
except (ImportError, ValueError):
    from gwizard_mediafix_common import (  # type: ignore[import-not-found,no-redef]
        SelectableLabel,
        TableLabel,
        HeaderLabel,
        create_table_grid,
        clean_path,
        is_absolute_path,
        path_key,
        to_db_path,
        unique_destination,
        consolidation_destination,
        keeps_numbered_name,
        same_content,
        relocate_file,
        build_basename_index,
        MoveLog,
        MOVE_LOG_NAME,
        undo_logged_run,
        last_logged_run,
        read_move_log,
        escape_markup,
        full_media_path,
        is_bare_media,
        has_media_fixed_tag,
        add_media_fixed_tag,
        file_checksum,
        refresh_checksum,
        build_checksum_index,
        hash_candidates,
        pick_content_match,
        extension_key,
        media_checksum,
        IMPORT_NOTE_PREFIX,
        gramps_id_key,
        remove_media_with_import_notes,
    )

try:
    from .gw_mediapreview import PreviewRowsMixin, number_regions
except (ImportError, ValueError):
    from gw_mediapreview import (  # type: ignore[import-not-found,no-redef]
        PreviewRowsMixin,
        number_regions,
    )

try:
    from .gw_fixmediareferencesdialog import (
        FixMediaReferencesDialog,
        apply_name_fix,
        delete_unreferenced,
        merge_into_keeper,
        find_duplicate_media_groups,
        find_name_fix_groups,
        fill_merged_checksum,
    )
except (ImportError, ValueError):
    from gw_fixmediareferencesdialog import (  # type: ignore[import-not-found,no-redef]
        FixMediaReferencesDialog,
        apply_name_fix,
        delete_unreferenced,
        merge_into_keeper,
        find_duplicate_media_groups,
        find_name_fix_groups,
        fill_merged_checksum,
    )

# Addon translations (the package's locale/ folder) fall back to Gramps' own;
# as a built-in tool there is no locale/ folder and Gramps' are used.
# Media file naming, shared with the GWizard record-source tools (NARA,
# WikiTree, ...) so the files they download are named as Media Fix names
# them. The names stay importable from this module.
from gramps.gen.gwizard.gwizard_filemerge_medianaming import (  # noqa: F401
    DEFAULT_FILENAME_TEMPLATE,
    FILENAME_TEMPLATE_KEY,
    clean_token,
    extract_year_and_clean_doctype,
    file_content_hash,
    format_standard_filename,
    person_year as get_person_year,
    person_other_names,
)

try:
    _trans = glocale.get_addon_translator(__file__)
except ValueError:
    _trans = glocale.translation
_ = _trans.sgettext
ngettext = _trans.ngettext
LOG = logging.getLogger(__name__)

# A stale import note: media handle, media ID, note handle, note ID.
StaleNote = tuple[MediaHandle, MediaGrampsID, NoteHandle, NoteGrampsID]

# The filename template setting (registered by the shared naming module).
CONFIG_TEMPLATE_KEY = FILENAME_TEMPLATE_KEY

# A media record without a path: Gramps stores an empty one as "." (which
# would otherwise mean the base media folder itself).
NO_PATH = ("", ".")

# Most media files the report's search for unreferenced files reads before it
# stops (0 = no limit).  When the limit is hit, Generate report offers to scan
# everything, once or from then on.
CONFIG_SCAN_LIMIT_KEY = "preferences.gwizardmediafix-scan-limit"
DEFAULT_SCAN_LIMIT = 5000
config.register(CONFIG_SCAN_LIMIT_KEY, DEFAULT_SCAN_LIMIT)

# Whether Generate report reads every file to compare it with its stored
# checksum (slower; set with the check box in the report's Save dialog).
CONFIG_CHECK_CONTENT_KEY = "preferences.gwizardmediafix-report-check-content"
config.register(CONFIG_CHECK_CONTENT_KEY, False)

FILENAME_PRESETS: list[tuple[str, str]] = [
    (
        "{ref_id}_{surname}_{given}-{doc_type}-{year}.{ext}",
        _(
            "Reference ID + Community Standard ({ref_id}_{surname}_{given}-{doc_type}-{year})"
        ),
    ),
    (
        "{surname}_{given}-{doc_type}-{year}.{ext}",
        _("Community Standard ({surname}_{given}-{doc_type}-{year})"),
    ),
    (
        "{ref_id}_{doc_type}-{year}.{ext}",
        _("Reference ID + Document Type ({ref_id}_{doc_type}-{year})"),
    ),
    (
        "{id}_{doc_type}-{year}.{ext}",
        _("Media ID + Document Type ({id}_{doc_type}-{year})"),
    ),
    (
        "{id}_{orig}.{ext}",
        _("Media ID + Original Name ({id}_{orig})"),
    ),
    (
        "{orig}.{ext}",
        _("Sanitized Original Name ({orig})"),
    ),
    (
        "{ref_id}_{surname}_{given}-{doc_type}-{year}-{hash}.{ext}",
        _("Community Standard + content hash (never clashes for different files)"),
    ),
]


# ------------------------------------------------------------
#
# Helper utilities for media analysis
#
# ------------------------------------------------------------
def get_path_ancestors(path: str) -> list[str]:
    """Return all ancestors of a path from root down to the target path."""
    clean_p = clean_path(path)
    if not clean_p:
        return []
    norm = os.path.normpath(os.path.abspath(clean_p))
    parts: list[str] = []
    curr = norm
    while True:
        parts.append(curr)
        parent = os.path.dirname(curr)
        if parent == curr:
            break
        curr = parent
    parts.reverse()
    return parts


def check_path_permission(path: str) -> tuple[bool, str | None]:
    """Check if a path or any of its parent directories has permission denied.

    Walks from the root directory downwards to identify the highest-level directory
    which cannot be read.

    :returns: ``(has_permission_issue, highest_inaccessible_dir_or_file)``
    """
    clean_p = clean_path(path)
    if not clean_p:
        return False, None

    ancestors = get_path_ancestors(clean_p)
    for comp in ancestors:
        try:
            try:
                st = os.stat(comp)
            except PermissionError:
                return True, comp
            except FileNotFoundError:
                continue
            except OSError as err:
                if getattr(err, "winerror", None) == 5 or err.errno in (13, 1):
                    return True, comp
                continue

            # Stat succeeded, so comp exists on disk. Now verify read access:
            if not os.access(comp, os.R_OK):
                return True, comp

            import stat as _stat

            if _stat.S_ISDIR(st.st_mode):
                try:
                    with os.scandir(comp):
                        pass
                except PermissionError:
                    return True, comp
                except OSError as err:
                    if getattr(err, "winerror", None) == 5 or err.errno in (13, 1):
                        return True, comp
            else:
                try:
                    with open(comp, "rb") as f:
                        f.read(1)
                except PermissionError:
                    return True, comp
                except OSError as err:
                    if getattr(err, "winerror", None) == 5 or err.errno in (13, 1):
                        return True, comp
        except PermissionError:
            return True, comp
        except (OSError, ValueError):
            pass

    return False, None


def expand_base_path(mpath: str | None, db: DbReadBase | None = None) -> str:
    """
    Resolve a base media path string exactly the way Gramps does.

    This mirrors ``gramps.gen.utils.file.expand_media_path`` so the folder the
    tool shows, searches and moves files into is the folder Gramps will use
    to open relative media paths:

    - not set (``None``): the user's Pictures folder (``USER_PICTURES``);
    - ``{VAR}`` placeholders are expanded (Gramps' ``expand_path``); ``~`` and
      ``$VAR`` are *not*, because Gramps does not expand them either;
    - a relative path is relative to the family tree's own folder.

    The one difference: surrounding quotes are stripped, as the tool already
    strips them when it saves a base path.  Unlike Gramps the result keeps its
    letter case (compare paths with :func:`path_key`).

    :param mpath: The base media path setting (``db.get_mediapath()``).
    :param db: The database, for the family tree's folder.
    :returns: An absolute, normalised directory path.
    """
    if mpath is None:
        return os.path.normpath(os.path.abspath(USER_PICTURES))
    path = clean_path(mpath)
    try:
        path = expand_path(path, False)
    except Exception:  # a stray "{" in the path; Gramps would fail too
        pass
    if not os.path.isabs(path):
        basepath = None
        if db is not None and hasattr(db, "get_save_path"):
            try:
                basepath = db.get_save_path()
            except Exception:
                basepath = None
        path = os.path.join(os.path.abspath(basepath or USER_HOME), path)
    return os.path.normpath(os.path.abspath(path))


def get_media_base_path(db: DbReadBase | None) -> str:
    """
    Return the folder Gramps resolves relative media paths against.

    See :func:`expand_base_path`.  (This used to fall back to the home folder
    while Gramps falls back to Pictures, so the tool could store a relative
    path that Gramps could not open.)

    :param db: The database (or ``None``).
    :returns: The base media directory.
    """
    mpath: str | None = None
    if db is not None and hasattr(db, "get_mediapath"):
        try:
            mpath = db.get_mediapath()
        except Exception:
            mpath = None
    return expand_base_path(mpath, db)


def is_in_default_path(raw_path: str, base_dir: str) -> bool:
    """Check if a raw path is located within the base/default media directory."""
    clean_raw = clean_path(raw_path)
    clean_base = clean_path(base_dir)
    if not clean_raw or not clean_base:
        return False
    if not is_absolute_path(clean_raw):
        # Relative paths resolve against base_dir, unless they climb out of it.
        return ".." not in re.split(r"[\\/]+", clean_raw)
    try:
        norm_raw = os.path.normcase(os.path.normpath(os.path.abspath(clean_raw)))
        norm_base = os.path.normcase(os.path.normpath(os.path.abspath(clean_base)))
        return os.path.commonpath([norm_raw, norm_base]) == norm_base
    except Exception:
        return False


# Document types kept with media (the MIME check covers images, audio, video).
_MEDIA_DOCUMENT_TYPES = frozenset(
    {
        "application/pdf",
        "application/rtf",
        "text/rtf",
        "text/plain",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.oasis.opendocument.text",
    }
)

# Media extensions recognised even when the system knows no MIME type for
# them (on Windows, MIME types come from the registry and depend on what is
# installed), or knows a misleading one (".mts" video can map to "model/").
_KNOWN_MEDIA_EXTENSIONS = frozenset(
    {
        # images
        ".jpg",
        ".jpeg",
        ".jpe",
        ".jfif",
        ".png",
        ".gif",
        ".bmp",
        ".tif",
        ".tiff",
        ".webp",
        ".svg",
        ".ico",
        ".heic",
        ".heif",
        ".avif",
        ".jxl",
        ".jp2",
        ".j2k",
        ".djvu",
        ".djv",
        ".dng",
        # audio
        ".mp3",
        ".wav",
        ".ogg",
        ".oga",
        ".opus",
        ".flac",
        ".m4a",
        ".aac",
        ".wma",
        ".aif",
        ".aiff",
        # video
        ".mp4",
        ".m4v",
        ".avi",
        ".mov",
        ".wmv",
        ".mkv",
        ".webm",
        ".mpg",
        ".mpeg",
        ".ogv",
        ".3gp",
        ".3g2",
        ".mts",
        ".m2ts",
        # documents
        ".pdf",
        ".txt",
        ".rtf",
        ".doc",
        ".docx",
        ".odt",
    }
)


@functools.lru_cache(maxsize=512)
def _extension_mime(ext: str) -> str:
    """Return the MIME type the system gives an extension (cached)."""
    try:
        return str(get_type("file" + ext) or "")
    except Exception:  # a broken registry entry must not stop a scan
        return ""


def is_media_file(name: str) -> bool:
    """
    Tell whether a file is a kind of file Gramps media records hold.

    Images, audio, video and common document types count, by MIME type,
    plus a list of known media extensions for systems that do not know
    their MIME type.

    :param name: A file name or path.
    :returns: True for a media file.
    """
    ext = os.path.splitext(name)[1].lower()
    if not ext:
        return False
    if ext in _KNOWN_MEDIA_EXTENSIONS:
        return True
    mime = _extension_mime(ext)
    if not mime or not is_valid_type(mime):
        return False
    return mime.split("/")[0] in ("image", "audio", "video") or (
        mime in _MEDIA_DOCUMENT_TYPES
    )


def scan_limit() -> int:
    """
    Return the saved limit for the unreferenced-file search (0 = none).

    :returns: The limit; a broken setting falls back to the default.
    """
    try:
        return max(0, int(config.get(CONFIG_SCAN_LIMIT_KEY)))
    except (TypeError, ValueError):
        return DEFAULT_SCAN_LIMIT


def find_unreferenced_default_path_files(
    db: DbReadBase,
    base_dir: str,
    max_scan_files: int | None = None,
    stats: dict[str, Any] | None = None,
) -> list[str]:
    """
    Scan base_dir for media files that no media record points at.

    :param db: The database.
    :param base_dir: The base media directory.
    :param max_scan_files: Most media files to read before stopping
        (0 = no limit; ``None`` = the saved setting, see :func:`scan_limit`).
    :param stats: Filled with ``scanned`` (media files read), ``limit``
        (the limit used) and ``truncated`` (True when the limit stopped the
        scan before every folder was read).
    :returns: Sorted paths relative to base_dir.
    """
    limit = scan_limit() if max_scan_files is None else max(0, max_scan_files)
    if stats is not None:
        stats.update({"scanned": 0, "limit": limit, "truncated": False})
    if not base_dir or not os.path.isdir(base_dir) or not db:
        return []

    # Collect all normalized file paths referenced in the database
    db_media_paths: set[str] = set()
    for media in db.iter_media():
        raw_paths: list[str] = [str(media.get_path() or "")]

        for raw_path in raw_paths:
            raw_path = raw_path.strip()
            if not raw_path:
                continue
            try:
                full_path = media_path_full(db, raw_path)
                db_media_paths.add(
                    os.path.normcase(os.path.normpath(os.path.abspath(full_path)))
                )
            except Exception:
                pass
            if not is_absolute_path(raw_path) and base_dir:
                try:
                    db_media_paths.add(
                        os.path.normcase(
                            os.path.normpath(
                                os.path.abspath(os.path.join(base_dir, raw_path))
                            )
                        )
                    )
                except Exception:
                    pass

    skip_dirs = {
        ".git",
        ".svn",
        ".hg",
        ".cache",
        "node_modules",
        "venv",
        ".venv",
        "appdata",
        "application data",
        "local settings",
        "windows",
        "program files",
        "program files (x86)",
        "system volume information",
        "$recycle.bin",
        ".local",
        ".config",
        ".thumbnails",
    }

    norm_base = os.path.normcase(os.path.normpath(os.path.abspath(base_dir)))
    norm_user_home = os.path.normcase(os.path.normpath(os.path.abspath(USER_HOME)))
    is_user_home = norm_base == norm_user_home
    if is_user_home:
        skip_dirs.update(
            {
                "downloads",
                "desktop",
                "documents",
                "music",
                "videos",
                "onedrive",
                "contacts",
                "searches",
                "saved games",
                "3d objects",
            }
        )

    unreferenced: list[str] = []
    scanned_count = 0
    truncated = False

    for root, dirs, files in os.walk(base_dir):
        rel_to_base = os.path.relpath(root, base_dir)
        depth = (
            0 if rel_to_base == "." else len(rel_to_base.replace("\\", "/").split("/"))
        )
        if is_user_home and depth > 1:
            dirs.clear()
            continue

        dirs[:] = [
            d for d in dirs if not d.startswith(".") and d.lower() not in skip_dirs
        ]

        for fname in files:
            if fname.startswith("."):
                continue
            if not is_media_file(fname):
                continue
            if limit and scanned_count >= limit:
                # A media file beyond the limit: the scan really stopped early.
                truncated = True
                break

            full_file = os.path.join(root, fname)
            norm_file = os.path.normcase(os.path.normpath(os.path.abspath(full_file)))
            if norm_file not in db_media_paths:
                try:
                    rel_path = os.path.relpath(full_file, base_dir).replace("\\", "/")
                except Exception:
                    rel_path = full_file
                unreferenced.append(rel_path)

            scanned_count += 1
        if truncated:
            break

    if stats is not None:
        stats["scanned"] = scanned_count
        stats["truncated"] = truncated
    unreferenced.sort()
    return unreferenced


def find_in_media_dir(
    base_dir: str, basename: str, index: dict[str, list[str]] | None
) -> str:
    """Return a DB-style path for basename found in base_dir, or "".

    With an index (recursive search) the match must be unique; otherwise only
    the top level of base_dir is checked.
    """
    if not base_dir or not basename:
        return ""
    if index is not None:
        hits = index.get(basename.lower(), [])
        return to_db_path(hits[0], base_dir) if len(hits) == 1 else ""
    flat = os.path.join(base_dir, basename)
    return basename if os.path.isfile(flat) else ""


def ambiguous_matches(
    candidates: list[tuple[MediaHandle, str, str]],
) -> set[MediaHandle]:
    """Return the handles whose suggested file is also wanted by another record.

    Matching a missing file by name alone is only safe when every record that
    is pointed at the found file had the same original path.  Two different
    records ("C:/Smith/scan1.jpg" and "D:/Jones/scan1.jpg") that both match
    one "scan1.jpg" would otherwise be repointed at the same file and then
    merged as duplicates, so neither is changed automatically.

    :param candidates: (handle, original_raw_path, suggested_path) triples.
    :returns: The handles that must not be repointed automatically.
    """
    origins: dict[str, set[str]] = {}
    for _handle, raw, found in candidates:
        origins.setdefault(path_key(found), set()).add(path_key(raw))
    return {
        handle
        for handle, _raw, found in candidates
        if len(origins[path_key(found)]) > 1
    }


def files_in_use(db: DbReadBase) -> set[str]:
    """
    Return the files that media records point at now.

    A file found by name alone must not be one of these: the record looking
    for it may be for a different file of the same name, and the two records
    would then be merged as duplicates.

    :param db: The database.
    :returns: The :func:`path_key` of each existing file a record points at.
    """
    used: set[str] = set()
    for media in db.iter_media():
        full = full_media_path(db, str(media.get_path() or ""))
        if full and os.path.isfile(full):
            used.add(path_key(full))
    return used


def media_dir_index(db: DbReadBase, base_dir: str) -> dict[str, list[str]] | None:
    """Recursive file index of base_dir, only when the user configured a media
    base path (never walk the whole home folder by accident)."""
    try:
        configured = bool((db.get_mediapath() or "").strip())
    except Exception:
        configured = False
    if configured and base_dir and os.path.isdir(base_dir):
        return build_basename_index(base_dir)
    return None


def missing_content_index(
    files: list[str],
    records: list[tuple[str, str]],
    parent: Any = None,
) -> dict[str, list[str]]:
    """
    Hash the candidate files that could be one of the missing records' files.

    Only records with a stored checksum can be matched by content, and only
    files with the same kind of extension as one of them are read.

    :param files: Candidate files (full paths), e.g. every file in the base
        media directory.
    :param records: ``(stored path, checksum)`` of each missing record.
    :param parent: Parent window for the progress meter.
    :returns: Checksum -> full paths, for the records' checksums only.
    """
    wanted = {checksum for _raw, checksum in records if checksum}
    if not wanted or not files:
        return {}
    keys = {extension_key(raw) for raw, checksum in records if checksum}
    todo = hash_candidates(files, None if "" in keys else keys)
    if not todo:
        return {}
    prog = _Progress(str(_("Comparing file contents")), len(todo), parent)
    try:
        return build_checksum_index(todo, wanted, step=prog.step)
    finally:
        prog.close()


def suggest_missing_matches(
    rows: list[tuple[MediaHandle, str, str]],
    base_dir: str,
    name_index: dict[str, list[str]] | None,
    content_index: dict[str, list[str]] | None,
    in_use: set[str] | None = None,
) -> dict[MediaHandle, dict[str, str]]:
    """
    Suggest a file for each missing record: by content first, then by name.

    - A record with a stored checksum is matched to the file with the same
      content, wherever it is in the media directory and whatever it is now
      called.  Several identical copies are only resolved by the record's
      file name; otherwise the user chooses.
    - Otherwise a unique file with the record's file name is suggested,
      unless the record's checksum shows that file has different content.
    - A file found by name alone is held back when another record already
      uses it (*in_use*).
    - The :func:`ambiguous_matches` rule then holds back any file that would
      be given to several different records.

    :param rows: ``(handle, stored path, checksum)`` of each missing record.
    :param base_dir: The base media directory.
    :param name_index: Result of :func:`media_dir_index` (``None``: top level
        of *base_dir* only).
    :param content_index: Result of :func:`missing_content_index`, or
        ``None``.
    :param in_use: Result of :func:`files_in_use`, or ``None``.
    :returns: handle -> dict with ``path`` (the suggestion, or ``""``),
        ``how`` (``"content"``, ``"name"``, ``"ambiguous"`` when it was held
        back because other records match or use the file, or ``""``), ``file``
        (the file that was found, if any) and ``hint`` (text for the user,
        ``""`` when nothing was found).
    """
    result: dict[MediaHandle, dict[str, str]] = {}
    for handle, raw, checksum in rows:
        name = missing_file_name(raw)
        hits = content_index.get(checksum, []) if checksum and content_index else []
        if hits:
            chosen = pick_content_match(hits, name)
            if chosen:
                sug = to_db_path(chosen, base_dir)
                result[handle] = {
                    "path": sug,
                    "how": "content",
                    "file": sug,
                    "hint": _("Same content found in media directory: suggest '%s'")
                    % sug,
                }
            else:
                result[handle] = {
                    "path": "",
                    "how": "",
                    "file": "",
                    "hint": _("Same content in %d files: choose the file manually")
                    % len(hits),
                }
            continue
        rel = find_in_media_dir(base_dir, name, name_index)
        if not rel:
            result[handle] = {"path": "", "how": "", "file": "", "hint": ""}
            continue
        found_full = rel if is_absolute_path(rel) else os.path.join(base_dir, rel)
        digest = ""
        if checksum:
            digest = file_checksum(found_full)
            if digest and digest != checksum:
                result[handle] = {
                    "path": "",
                    "how": "",
                    "file": rel,
                    "hint": _(
                        "'%s' has this file name but different content: "
                        "check it and choose it manually"
                    )
                    % rel,
                }
                continue
        if not digest and in_use and path_key(found_full) in in_use:
            result[handle] = {
                "path": "",
                "how": "ambiguous",
                "file": rel,
                "hint": _(
                    "'%s' is already used by another media record: choose the path "
                    "manually if it is the same file"
                )
                % rel,
            }
            continue
        result[handle] = {
            "path": rel,
            "how": "name",
            "file": rel,
            "hint": _("Found in media directory: suggest '%s'") % rel,
        }

    # A file found for several different records is not a safe hint:
    # offering it to all of them would make them duplicates.
    unsafe = ambiguous_matches(
        [
            (MediaHandle(handle), raw, result[handle]["path"])
            for handle, raw, _c in rows
            if result[handle]["path"]
        ]
    )
    for handle in unsafe:
        found = result[handle]["path"]
        result[handle] = {
            "path": "",
            "how": "ambiguous",
            "file": found,
            "hint": _(
                "'%s' also matches other missing records: choose the path manually"
            )
            % found,
        }
    return result


def match_missing_media(
    db: DbReadBase, base_dir: str, parent: Any = None
) -> list[tuple[Any, str, dict[str, str]]]:
    """
    Find every missing media file and work out its suggested file.

    Shared by the Accept-all preview and the Accept-all run, so the preview
    cannot promise a match the run will not make.

    :param db: The database.
    :param base_dir: The base media directory.
    :param parent: Parent window for the progress meter.
    :returns: ``(media, stored path, match)`` for each record whose file is
        missing; *match* is the :func:`suggest_missing_matches` result.
    """
    missing: list[tuple[Any, str]] = []
    for media in list(db.iter_media()):
        raw = clean_path(str(media.get_path() or ""))
        if not raw:
            continue
        try:
            full = media_path_full(db, raw)
        except Exception:
            full = raw
        if os.path.exists(full) or (is_absolute_path(raw) and os.path.exists(raw)):
            continue
        missing.append((media, raw))
    if not missing:
        return []
    name_index = media_dir_index(db, base_dir)
    rows = [
        (MediaHandle(media.get_handle() or ""), raw, media_checksum(media))
        for media, raw in missing
    ]
    content_index = (
        missing_content_index(
            [p for paths in name_index.values() for p in paths],
            [(raw, checksum) for _h, raw, checksum in rows],
            parent,
        )
        if name_index
        else None
    )
    matches = suggest_missing_matches(
        rows, base_dir, name_index, content_index, files_in_use(db)
    )
    return [
        (media, raw, matches[MediaHandle(media.get_handle() or "")])
        for media, raw in missing
    ]


def store_media_checksums(
    db: DbWriteBase, only_missing: bool = True, parent: Any = None
) -> tuple[int, int, int]:
    """
    Store the MD5 checksum of every media record's file, as Media Verify does.

    A checksum is never cleared: a record whose file cannot be read keeps the
    one it has, because that is what lets 'Find missing media' recognize the
    file after it has been renamed or moved.

    :param db: The database.
    :param only_missing: Only fill in empty checksums; otherwise also update
        checksums whose file content has changed.
    :param parent: Parent window for the progress meter.
    :returns: ``(added, updated, unreadable)`` record counts.
    """
    added = updated = unreadable = 0
    media_list = [
        m for m in db.iter_media() if not (only_missing and media_checksum(m))
    ]
    if not media_list:
        return 0, 0, 0
    prog = _Progress(str(_("Storing media checksums")), len(media_list), parent)
    try:
        with DbTxn(_("Store media checksums"), db) as trans:
            for media in media_list:
                prog.step()
                raw = clean_path(str(media.get_path() or ""))
                had = bool(media_checksum(media))
                full = full_media_path(db, raw) if raw else ""
                if not full or not file_checksum(full):
                    unreadable += 1
                    continue
                if refresh_checksum(media, full, only_if_missing=only_missing):
                    db.commit_media(media, trans)
                    if had:
                        updated += 1
                    else:
                        added += 1
    finally:
        prog.close()
    return added, updated, unreadable


def repoint_media(db: DbWriteBase, media: Any, new_path: str, trans: Any) -> bool:
    """
    Point a media record at a found file (Find missing media's fix).

    Shared by the Find missing media dialog and 'Accept all hints'.  A record
    is never pointed at a file that does not exist; a relative path is
    checked against the base media path only.  The record may now point at
    another file, so its checksum is stored again.

    :param db: The database.
    :param media: The record.
    :param new_path: The path to store (relative to the base path, or absolute).
    :param trans: The open transaction.
    :returns: Whether the record was repointed.
    """
    new_full = full_media_path(db, new_path)
    if not os.path.exists(new_full) or os.path.isdir(new_full):
        return False
    media.set_path(new_path)
    refresh_checksum(media, new_full)
    add_media_fixed_tag(db, media, txn=trans)
    db.commit_media(media, trans)
    return True


def relocate_media_records(
    db: DbWriteBase,
    records: list[Any],
    src_full: str,
    dest_full: str,
    base_dir: str,
    move_log: MoveLog,
    trans: Any,
    copy: bool = False,
) -> tuple[bool, str]:
    """
    Move (or copy) one file and repoint every record that uses it.

    Consolidate's fix, shared by its dialog and 'Accept all hints'.  The
    records are repointed only once the file is safely in place, and every
    change is logged so 'Undo last file moves' can reverse it.

    :param db: The database.
    :param records: The media records that use the file.
    :param src_full: The file's current full path.
    :param dest_full: Where it goes (already made unique by the caller).
    :param base_dir: The base media directory (paths are stored relative to it).
    :param move_log: The run's move log.
    :param trans: The open transaction.
    :param copy: Copy the file instead of moving it.
    :returns: ``(ok, error)``; nothing is changed when *ok* is ``False``.
        When *dest_full* already holds a file with the same content, that
        file is used and nothing is moved or copied.
    """
    if not os.path.isfile(src_full):
        return False, str(_("not a file"))  # never move a whole folder
    reuse = path_key(src_full) != path_key(dest_full) and (
        os.path.isfile(dest_full) and same_content(src_full, dest_full)
    )
    if not reuse:
        ok, err = relocate_file(src_full, dest_full, copy=copy)
        if not ok:
            LOG.warning("Failed to relocate '%s': %s", src_full, err)
            return False, err
    new_rel = to_db_path(dest_full, base_dir)
    if reuse or path_key(src_full) == path_key(dest_full):
        # An identical file is already there: use it and leave the original
        # where it is (Undo then only repoints the records back to it).
        action = "repoint"
    else:
        action = "copy" if copy else "move"
    for media in records:
        move_log.record(
            action,
            media,
            clean_path(str(media.get_path() or "")),
            new_rel,
            src_full,
            dest_full,
        )
        media.set_path(new_rel)
        # Moving or copying cannot change the content, so only a missing
        # checksum is filled in.
        refresh_checksum(media, dest_full, only_if_missing=True)
        add_media_fixed_tag(db, media, txn=trans)
        db.commit_media(media, trans)
    return True, ""


def set_base_media_path(db: DbWriteBase, path: str) -> int:
    """
    Save a new base media path, keeping other records pointing at their files.

    Shared by Find missing media's folder button and the prompt in 'Accept
    all hints'.  A relative path is resolved against the base media path, so
    changing it would silently re-root every relative record; those whose
    file exists now are repointed so they still find it.

    :param db: The database.
    :param path: The new setting ("" clears it).
    :returns: Number of records repointed.
    """
    snapshot = snapshot_resolved_paths(db)
    with DbTxn(_("Set Base Media Path"), db) as trans:
        db.set_mediapath(path or None)
        return keep_records_pointing_at_files(db, snapshot, trans, set())


def fill_missing_checksums(db: DbWriteBase, parent: Any = None) -> int:
    """
    Quietly give every readable media file without a checksum one.

    Run at the end of each step's Apply, so no separate step is needed.  A
    checksum that no longer matches its file is never touched here: that
    difference is how an edited or replaced file is noticed (the report lists
    those and offers to update them).

    :param db: The database.
    :param parent: Parent window for the progress meter (shown while hashing).
    :returns: Number of records given a checksum.
    """
    added, _updated, _unreadable = store_media_checksums(
        db, only_missing=True, parent=parent
    )
    return added


def checksums_added_note(added: int) -> str:
    """
    One line for a step's result saying checksums were filled in.

    :param added: Result of :func:`fill_missing_checksums`.
    :returns: The line ("" when there is nothing to say).
    """
    if not added:
        return ""
    return (
        ngettext(
            "Stored a checksum for %d media record that had none.",
            "Stored checksums for %d media records that had none.",
            added,
        )
        % added
    )


def update_changed_checksums(
    db: DbWriteBase, handles: list[MediaHandle], parent: Any = None
) -> int:
    """
    Store the current checksum for records whose file content has changed.

    :param db: The database.
    :param handles: Media handles, as listed by the report's content check.
    :param parent: Parent window for the progress meter.
    :returns: Number of checksums updated.
    """
    updated = 0
    prog = _Progress(str(_("Updating media checksums")), len(handles), parent)
    try:
        with DbTxn(_("Update changed media checksums"), db) as trans:
            for handle in handles:
                prog.step()
                try:
                    media = db.get_media_from_handle(handle)
                except Exception:
                    media = None
                if media is None:
                    continue
                raw = clean_path(str(media.get_path() or ""))
                full = full_media_path(db, raw) if raw else ""
                if full and refresh_checksum(media, full):
                    db.commit_media(media, trans)
                    updated += 1
    finally:
        prog.close()
    return updated


def scan_unreadable_media(
    db: DbReadBase,
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str, str]]]:
    """Classify every media record whose file cannot be opened *right now*.

    Returns (missing, permission_denied).  Run it after all fix steps so that
    records merged away earlier are not reported and each file is reported once,
    under the correct reason.
    """
    missing: list[tuple[str, str, str]] = []
    denied: list[tuple[str, str, str, str]] = []
    for media in list(db.iter_media()):
        raw = str(media.get_path() or "")
        clean_raw = clean_path(raw)
        if not clean_raw:
            continue
        gid = str(media.get_gramps_id() or "")
        desc = str(media.get_description() or "")
        try:
            full = media_path_full(db, clean_raw)
        except Exception:
            full = clean_raw
        if os.path.exists(full) or (
            is_absolute_path(clean_raw) and os.path.exists(clean_raw)
        ):
            continue
        perm, where = check_path_permission(full)
        if not perm and is_absolute_path(clean_raw):
            perm, where = check_path_permission(clean_raw)
        if perm and where:
            denied.append((gid, desc, raw, where))
        else:
            missing.append((gid, desc, raw))
    return missing, denied


# What missing_media_evidence() calls each detail, and how the report shows it.
# The report looks details up by the English label, so only the text shown is
# translated.
EVIDENCE_LABELS = {
    "Citation": _("Citation"),
    "Citation date": _("Citation date"),
    "Citation note": _("Citation note"),
    "Event": _("Event"),
    "Event date": _("Event date"),
    "Individual": _("Individual"),
    "Page/detail": _("Page/detail"),
    "Repository": _("Repository"),
    "Source": _("Source"),
}


def evidence_text(detail: str) -> str:
    """Return a detail from missing_media_evidence() with its label translated."""
    label, _sep, value = detail.partition(": ")
    return "%s: %s" % (EVIDENCE_LABELS.get(label, label), value)


def missing_media_evidence(db: DbReadBase, media: Any) -> list[str]:
    """Return searchable citation and person details for a missing media record."""
    details: list[str] = []
    seen: set[tuple[str, str]] = set()

    def add(label: str, value: Any) -> None:
        """Add a "label: value" line when the value is not empty."""
        text = str(value or "").strip()
        if text:
            details.append(f"{label}: {text}")

    def note_text(handle: NoteHandle) -> list[str]:
        """Return the text lines of a note, or an empty list when it is missing."""
        note = db.get_note_from_handle(handle)
        if note is None:
            return []
        text_value = note.get() if hasattr(note, "get") else ""
        if not text_value and hasattr(note, "get_styledtext"):
            text_value = note.get_styledtext()
        text = str(text_value or "").strip()
        return [text] if text else []

    def person_label(person: Any) -> str:
        """Return "first surname [ID]" for a person."""
        name = person.get_primary_name()
        return "%s %s [%s]" % (
            str(name.get_first_name() or "").strip(),
            str(name.get_surname() or "").strip(),
            str(person.get_gramps_id() or "").strip(),
        )

    def add_citation(handle: CitationHandle) -> None:
        """Add the details of a citation once, with its source and notes."""
        key = ("Citation", handle)
        if key in seen:
            return
        seen.add(key)
        citation = db.get_citation_from_handle(handle)
        if citation is None:
            return
        source = db.get_source_from_handle(citation.get_reference_handle())
        add("Citation", citation.get_gramps_id())
        if source is not None:
            add("Source", "%s [%s]" % (source.get_title(), source.get_gramps_id()))
            for repo_ref in source.get_reporef_list():
                repo = db.get_repository_from_handle(repo_ref.get_reference_handle())
                if repo is not None:
                    add(
                        "Repository",
                        "%s [%s]" % (repo.get_name(), repo.get_gramps_id()),
                    )
        add("Page/detail", citation.get_page())
        citation_date = citation.get_date_object()
        if citation_date and not citation_date.is_empty():
            add("Citation date", citation_date)
        for note_handle in citation.get_note_list():
            for text in note_text(note_handle):
                add("Citation note", text)

        # Media attached to a Citation usually reaches the person through
        # the event or person that owns the Citation.  Walk that backlink
        # here so a missing census image identifies the individual as well.
        for backlink_class, backlink_handle in db.find_backlink_handles(handle):
            if backlink_class == "Person":
                person = db.get_person_from_handle(backlink_handle)
                if person is not None:
                    add("Individual", person_label(person))
            elif backlink_class == "Event":
                event = db.get_event_from_handle(backlink_handle)
                if event is None:
                    continue
                add("Event", "%s [%s]" % (event.get_type(), event.get_gramps_id()))
                event_date = event.get_date_object()
                if event_date and not event_date.is_empty():
                    add("Event date", event_date)
                for event_class, event_handle in db.find_backlink_handles(
                    backlink_handle
                ):
                    if event_class != "Person":
                        continue
                    person = db.get_person_from_handle(event_handle)
                    if person is not None:
                        add("Individual", person_label(person))

    if not media or not media.get_handle():
        return details
    for class_name, handle in db.find_backlink_handles(media.get_handle()):
        if class_name == "Citation":
            add_citation(handle)
        elif class_name == "Person":
            person = db.get_person_from_handle(handle)
            if person is not None:
                add("Individual", person_label(person))
        elif class_name == "Event":
            event = db.get_event_from_handle(handle)
            if event is not None:
                add("Event", "%s [%s]" % (event.get_type(), event.get_gramps_id()))
                add("Event date", event.get_date_object())
                for citation_handle in event.get_citation_list():
                    add_citation(citation_handle)
                for person_class, person_handle in db.find_backlink_handles(handle):
                    if person_class == "Person":
                        person = db.get_person_from_handle(person_handle)
                        if person is not None:
                            add("Individual", person_label(person))
    return details


def parse_name_from_text(text: str) -> tuple[str, str, str]:
    """Parse 'Surname, Given - Rest' or 'Surname, Given_Rest' from text."""
    if not text:
        return "", "", ""
    m = re.match(
        r"^\s*((?:[^\W\d_]|[\s'\-])+?)\s*,\s*((?:[^\W\d_]|[\s'\-])+?)\s*[-_:]+\s*(.+)$",
        text,
    )
    if m:
        return m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
    return "", "", text


def _norm_name(text: Any) -> str:
    """
    Normalise a name for comparison: letters and digits only, case-folded.

    :param text: Any name text.
    :returns: The comparison key.
    """
    return re.sub(r"\W+", "", str(text or "")).casefold()


def _db_get(db: DbReadBase, cname: str, handle: AnyHandle) -> Any:
    """
    Fetch a primary object by class name and handle, or ``None``.

    :param db: The database.
    :param cname: Class name as used in backlinks, e.g. ``"Person"``.
    :param handle: The object's handle.
    :returns: The object, or ``None`` if it cannot be fetched.
    """
    getter = getattr(db, "get_%s_from_handle" % cname.lower(), None)
    try:
        return getter(handle) if getter else None
    except Exception:
        return None


def _place_title(place: Any) -> str:
    """Return a place's name for a report line ("183 Beverly, Winter Park")."""
    try:
        return str(place.get_name().get_value() or place.get_title() or "")
    except Exception:
        return ""


def _place_person_handles(
    db: DbReadBase, place_handle: AnyHandle
) -> list[PersonHandle]:
    """
    Return the people with an event at a place, without repeats.

    :param db: The database.
    :param place_handle: The place's handle.
    :returns: Person handles in the order found (possibly empty).
    """
    try:
        events = [
            h
            for c, h in db.find_backlink_handles(
                place_handle, include_classes=["Event"]
            )
            if c == "Event"
        ]
    except Exception:
        events = []
    found: list[PersonHandle] = []
    for event_handle in events:
        for person_handle in _event_person_handles(db, event_handle):
            if person_handle not in found:
                found.append(person_handle)
    return found


def _named_in_text(db: DbReadBase, person: Any, text: str) -> bool:
    """
    Whether a description names a person ("Gilbert White 1950 Census"),
    by their own or another of their names.

    :param db: The database.
    :param person: The person.
    :param text: The media description (or original file name).
    :returns: True when the name is at the start or end of the text.
    """
    pname = person.get_primary_name()
    if not text or not pname:
        return False
    plain = extract_year_and_clean_doctype(text)
    stripped = extract_year_and_clean_doctype(
        text,
        str(pname.get_surname() or ""),
        str(pname.get_first_name() or ""),
        person_other_names(db, person),
    )
    return stripped != plain


def _place_person(db: DbReadBase, place_handle: AnyHandle, text: str) -> Any:
    """
    Choose the person a picture attached to a place is of.

    A place can be shared by many people (a town), so a person is chosen
    only when the description names them ("Surname, Given - ...", or
    "Given Surname" at its start or end), or when only one person has an
    event there.

    :param db: The database.
    :param place_handle: The place's handle.
    :param text: The media description (or original file name).
    :returns: The person, or None.
    """
    handles = _place_person_handles(db, place_handle)
    people = [p for p in (_db_get(db, "Person", h) for h in handles) if p is not None]
    if not people:
        return None
    people.sort(key=lambda p: gramps_id_key(_gid_of(p)))
    sur, giv, _rest = parse_name_from_text(text or "")
    if sur:
        best = max(people, key=lambda p: _name_score(p, sur, giv))
        if _name_score(best, sur, giv) > 0:
            return best
    named = [p for p in people if _named_in_text(db, p, text)]
    if len(named) == 1:
        return named[0]
    if len(people) == 1:
        return people[0]
    return None


def _persons_of(
    db: DbReadBase, cname: str, handle: AnyHandle, _depth: int = 0
) -> list[Any]:
    """People reachable from a backlink: the person itself, the participants of
    an event or family, whoever a citation is attached to, or the people with
    an event at a place."""
    obj = _db_get(db, cname, handle)
    if obj is None or _depth > 3:
        return []
    if cname == "Person":
        return [obj]
    found: list[Any] = []
    if cname == "Family":
        for h in (obj.get_father_handle(), obj.get_mother_handle()):
            p = _db_get(db, "Person", h) if h else None
            if p is not None:
                found.append(p)
    elif cname in ("Event", "Citation"):
        try:
            owners = list(db.find_backlink_handles(handle))
        except Exception:
            owners = []
        for c2, h2 in owners:
            if c2 in ("Person", "Family", "Event"):
                found.extend(_persons_of(db, c2, h2, _depth + 1))
    elif cname == "Place":
        for h2 in _place_person_handles(db, handle):
            p = _db_get(db, "Person", h2)
            if p is not None:
                found.append(p)
    return found


def _person_names(person: Any) -> list[Any]:
    """
    Return a person's primary name followed by their alternate names.

    An alternate name is how a record such as a census spelled the person
    ("Smyth" for "Smith"), so it counts as a match too.

    :param person: The person.
    :returns: Name objects, primary first (empty names left out).
    """
    names = [person.get_primary_name()]
    try:
        names.extend(person.get_alternate_names() or [])
    except Exception:
        pass
    return [n for n in names if n]


def _name_matches(name: Any, surname: str, given: str) -> bool:
    """
    Return True if one name object matches a surname and given name.

    Given names match when one starts with the other ("Walter" / "Walter James").

    :param name: A Gramps Name.
    :param surname: Surname to match.
    :param given: Given name to match (may be empty).
    :returns: Whether the names match.
    """
    if _norm_name(name.get_surname()) != _norm_name(surname):
        return False
    pg, dg = _norm_name(name.get_first_name()), _norm_name(given)
    return not dg or pg.startswith(dg) or dg.startswith(pg)


def _person_matches(person: Any, surname: str, given: str) -> bool:
    """
    Return True if any of a person's names matches a surname and given name.

    The primary name and every alternate name are checked.

    :param person: The person.
    :param surname: Surname to match.
    :param given: Given name to match (may be empty).
    :returns: Whether the names match.
    """
    if not surname:
        return False
    return any(_name_matches(n, surname, given) for n in _person_names(person))


def _gid_of(obj: Any) -> AnyGrampsID:
    """
    Return an object's Gramps ID, for stable sorting.

    :param obj: Any Gramps primary object.
    :returns: The Gramps ID, or ``""``.
    """
    gramps_id: AnyGrampsID = obj.get_gramps_id() or MediaGrampsID("")
    return gramps_id


def _name_score(person: Any, surname: str, given: str) -> float:
    """
    Score how well a person matches the name written in a description.

    An exact (normalised) match scores 2.0; a close surname spelling variant
    ("Carsen" for "Carson") with a compatible given name scores the surname
    similarity (0.75 - 1.0); anything else scores 0.0.

    :param person: The candidate person.
    :param surname: Surname parsed from the description.
    :param given: Given name parsed from the description.
    :returns: The match score.
    """
    if _person_matches(person, surname, given):
        return 2.0
    if not surname:
        return 0.0
    best = 0.0
    dg = _norm_name(given)
    for pname in _person_names(person):
        ratio = difflib.SequenceMatcher(
            None, _norm_name(surname), _norm_name(pname.get_surname())
        ).ratio()
        pg = _norm_name(pname.get_first_name())
        if ratio >= 0.75 and (not dg or pg.startswith(dg) or dg.startswith(pg)):
            best = max(best, ratio)
    return best


def _best_person(db: DbReadBase, handles: list[PersonHandle], text: str) -> Any:
    """
    Choose the person a media file is *of* from several candidates.

    A census event is usually shared by a whole household, so "the first
    participant" depends on database order and is often the wrong person.
    The person named in the description ("Surname, Given - ...") wins, then
    the closest spelling variant; otherwise the lowest Gramps ID, so the
    choice is the same on every run.

    :param db: The database.
    :param handles: Candidate person handles.
    :param text: The media description (or original file name).
    :returns: The chosen person, or ``None`` if no handle resolves.
    """
    people = [p for p in (_db_get(db, "Person", h) for h in handles) if p is not None]
    if not people:
        return None
    people.sort(key=lambda p: gramps_id_key(_gid_of(p)))
    sur, giv, _rest = parse_name_from_text(text or "")
    if sur:
        # max() keeps the first of equal scores, i.e. the lowest Gramps ID
        best = max(people, key=lambda p: _name_score(p, sur, giv))
        if _name_score(best, sur, giv) > 0:
            return best
    return people[0]


def _event_person_handles(
    db: DbReadBase, event_handle: EventHandle
) -> list[PersonHandle]:
    """
    Return the handles of people who reference an event.

    :param db: The database.
    :param event_handle: The event's handle.
    :returns: Person handles (possibly empty).
    """
    try:
        links = list(db.find_backlink_handles(event_handle, include_classes=["Person"]))
    except Exception:
        return []
    return [h for cname, h in links if cname == "Person"]


def _order_backlinks(
    db: DbReadBase, backlinks: list[tuple[str, AnyHandle]], text: str
) -> list[tuple[str, AnyHandle]]:
    """Return backlinks in a stable order.  When the description names a person
    ("Surname, Given - ..."), only backlinks leading to that person are kept, so
    a file shared by several people is named after the one it is *of*."""

    def gid(b: tuple[str, AnyHandle]) -> AnyGrampsID:
        """Return the Gramps ID of a backlinked object, for sorting."""
        obj = _db_get(db, b[0], b[1])
        return _gid_of(obj) if obj is not None else MediaGrampsID("")

    ordered = sorted(backlinks, key=lambda b: (b[0], gramps_id_key(gid(b)), b[1]))
    sur, giv, _rest = parse_name_from_text(text or "")
    if sur:
        matched = [
            b
            for b in ordered
            if any(_person_matches(p, sur, giv) for p in _persons_of(db, b[0], b[1]))
        ]
        if matched:
            return matched
    return ordered


def replace_name_in_text(text: str, surname: str, given: str) -> str:
    """
    Replace the leading "Surname, Given" of a description with another name.

    The rest of the text, including its separator ("Smyth, Anna -
    1900Census" or "Smyth, Anna_1900Census"), is kept as it is.

    :param text: The description.
    :param surname: The new surname.
    :param given: The new given name.
    :returns: The new description (unchanged when it names nobody).
    """
    m = re.match(
        r"^\s*((?:[^\W\d_]|[\s'\-])+?)\s*,\s*((?:[^\W\d_]|[\s'\-])+?)\s*[-_:]+\s*(.+)$",
        text or "",
    )
    if not m:
        return text
    return (
        text[: m.start(1)]
        + surname
        + text[m.end(1) : m.start(2)]
        + given
        + text[m.end(2) :]
    )


def find_name_mismatch_records(db: DbReadBase) -> list[dict[str, Any]]:
    """Media whose description names someone ("Surname, Given - ...") who is not
    among the people it is attached to, e.g. 'Carsen' vs 'Carson'.

    A person's alternate names count: if "Smyth, Anna" is an alternate name
    of Anna Smith, the record is not a mismatch.

    Each result holds ``handle``, ``gramps_id``, ``desc``, ``in_desc`` (the name
    in the description), ``linked`` (the closest linked person's primary name),
    ``kind`` ("probable spelling variant" or "different person") and
    ``new_desc`` (the description with that primary name put in).
    """
    out: list[dict[str, Any]] = []
    for media in db.iter_media():
        desc = str(media.get_description() or "")
        sur, giv, _rest = parse_name_from_text(desc)
        if not sur:
            continue
        try:
            backlinks = list(db.find_backlink_handles(media.get_handle()))
        except Exception:
            continue
        people: list[Any] = []
        for cname, handle in backlinks:
            people.extend(_persons_of(db, cname, handle))
        if not people or any(_person_matches(p, sur, giv) for p in people):
            continue
        best_person, best_ratio = people[0], 0.0
        for p in people:
            for name in _person_names(p):
                ratio = difflib.SequenceMatcher(
                    None, _norm_name(sur), _norm_name(name.get_surname())
                ).ratio()
                if ratio >= best_ratio:
                    best_ratio = ratio
                    best_person = p
        pn = best_person.get_primary_name()
        out.append(
            {
                "handle": media.get_handle(),
                "gramps_id": str(media.get_gramps_id() or ""),
                "desc": desc,
                "in_desc": "%s, %s" % (sur, giv),
                "linked": "%s, %s" % (pn.get_surname(), pn.get_first_name()),
                "kind": (
                    "probable spelling variant"
                    if best_ratio >= 0.75
                    else "different person"
                ),
                "new_desc": replace_name_in_text(
                    desc, pn.get_surname(), pn.get_first_name()
                ),
            }
        )
    return out


def find_name_mismatches(
    db: DbReadBase,
) -> list[tuple[str, str, str, str, str]]:
    """Name mismatches for the report (see :func:`find_name_mismatch_records`).

    Returns (media_id, description, name_in_description, linked_name, kind).
    """
    return [
        (r["gramps_id"], r["desc"], r["in_desc"], r["linked"], r["kind"])
        for r in find_name_mismatch_records(db)
    ]


def find_duplicate_media_references(
    db: DbReadBase | None, cache: dict[str, dict[str, str]] | None = None
) -> dict[str, list[tuple[str, str, str, str]]]:
    """Find media records pointing to the same file path on disk.

    Returns a dict mapping normalized path to list of (gramps_id, description, raw_path, assoc).
    """
    if not db:
        return {}
    path_map: dict[str, list[tuple[str, str, str, str]]] = {}
    for media in db.iter_media():
        m_gid = str(media.get_gramps_id() or "")
        desc = str(media.get_description() or "")
        raw_path = clean_path(str(media.get_path() or ""))
        if not raw_path:
            continue
        # Same key as find_duplicate_media_groups(), so the report and the
        # Fix media references dialog always agree on what is a duplicate.
        key = path_key(full_media_path(db, raw_path))

        ctx = resolve_media_reference_context(db, media, cache)
        assoc_str = ctx.get("assoc", "")

        if key not in path_map:
            path_map[key] = []
        path_map[key].append((m_gid, desc, raw_path, assoc_str))

    return {k: v for k, v in path_map.items() if len(v) > 1}


def _resolve_media_reference_context_uncached(
    db: DbReadBase | None, media: Any
) -> dict[str, str]:
    """Resolve context tokens (surname, given, doc_type, year, ref_id, assoc) for a media object."""
    context: dict[str, str] = {
        "id": str(media.get_gramps_id() or "") if media else "",
        "desc": str(media.get_description() or "") if media else "",
        "orig": "",
        "ext": "",
        "ref_id": str(media.get_gramps_id() or "") if media else "",
        "surname": "",
        "given": "",
        "doc_type": "",
        "year": "",
        "assoc": "",
        "hash": "",
    }

    if media:
        raw_path = str(media.get_path() or "")
        if raw_path:
            _dir, basename = os.path.split(raw_path)
            name, ext = os.path.splitext(basename)
            context["orig"] = name
            context["ext"] = ext.lstrip(".").lower()

        if hasattr(media, "get_date_object"):
            d_obj = media.get_date_object()
            if d_obj and hasattr(d_obj, "get_year") and d_obj.get_year() > 0:
                context["year"] = str(d_obj.get_year())

    if not db or not media or not hasattr(db, "find_backlink_handles"):
        sur, giv, rest = parse_name_from_text(context["desc"] or context["orig"])
        if sur:
            context["surname"] = sur
            context["given"] = giv
            context["doc_type"] = rest
        clean_dt, extracted_year = extract_year_and_clean_doctype(
            context["doc_type"] or context["desc"] or "Photo",
            context["surname"],
            context["given"],
        )
        if extracted_year:
            context["year"] = extracted_year
        context["doc_type"] = clean_dt
        if not context["doc_type"]:
            context["doc_type"] = "Photo" if context["surname"] else "Media"
        context["assoc"] = _("Top-Level / Global (Unreferenced)")
        return context

    media_handle = media.get_handle()
    if not media_handle:
        context["doc_type"] = context["desc"] or "media"
        context["assoc"] = _("Top-Level / Global (Unreferenced)")
        context["unlinked"] = "1"
        return context

    backlinks = _order_backlinks(
        db,
        list(db.find_backlink_handles(media_handle)),
        context["desc"] or context["orig"],
    )

    # Text that may name the person the file is of ("Surname, Given - ...")
    name_text = context["desc"] or context["orig"]
    # The person the file is of, once found (for their other names).
    chosen: Any = None

    # Priority 1: Person backlink
    for cname, handle in backlinks:
        if cname == "Person":
            person = db.get_person_from_handle(handle)
            if person:
                chosen = person
                context["ref_id"] = str(person.get_gramps_id() or context["ref_id"])
                pname = person.get_primary_name()
                if pname:
                    context["surname"] = str(pname.get_surname() or "")
                    context["given"] = str(pname.get_first_name() or "")
                context["doc_type"] = context["desc"] or "Photo"
                if not context["year"]:
                    context["year"] = get_person_year(db, person)
                context["assoc"] = (
                    f"Person: {context['surname']}, {context['given']} [{context['ref_id']}]"
                )
                break

    # Priority 2: Event backlink
    if not context["assoc"]:
        for cname, handle in backlinks:
            if cname == "Event":
                event = db.get_event_from_handle(handle)
                if event:
                    event_gid = str(event.get_gramps_id() or "")
                    e_type = str(event.get_type() or "Event")
                    context["doc_type"] = context["desc"] or e_type
                    e_date = event.get_date_object()
                    if e_date and hasattr(e_date, "get_year") and e_date.get_year() > 0:
                        context["year"] = str(e_date.get_year())

                    # Find the participant the file is *of* (a shared census
                    # event has several), not merely the first one returned.
                    e_backlinks = list(
                        db.find_backlink_handles(
                            handle, include_classes=["Person", "Family"]
                        )
                    )
                    p_name_str = ""
                    person = _best_person(
                        db,
                        [h for c, h in e_backlinks if c == "Person"],
                        name_text,
                    )
                    families = sorted(
                        (
                            f
                            for f in (
                                _db_get(db, "Family", h)
                                for c, h in e_backlinks
                                if c == "Family"
                            )
                            if f is not None
                        ),
                        key=_gid_of,
                    )
                    if person is not None:
                        chosen = person
                        context["ref_id"] = str(person.get_gramps_id() or event_gid)
                        pname = person.get_primary_name()
                        if pname:
                            context["surname"] = str(pname.get_surname() or "")
                            context["given"] = str(pname.get_first_name() or "")
                            p_name_str = f"{context['surname']}, {context['given']} [{context['ref_id']}]"
                    elif families and not context["surname"]:
                        family = families[0]
                        if family:
                            context["ref_id"] = str(family.get_gramps_id() or event_gid)
                            f_handle = (
                                family.get_father_handle()
                                if hasattr(family, "get_father_handle")
                                else None
                            )
                            father = (
                                db.get_person_from_handle(f_handle)
                                if f_handle
                                else None
                            )
                            if father and father.get_primary_name():
                                context["surname"] = str(
                                    father.get_primary_name().get_surname() or ""
                                )
                                p_name_str = f"Family: {context['surname']} [{context['ref_id']}]"
                    if not context["ref_id"] or context["ref_id"] == context["id"]:
                        context["ref_id"] = event_gid
                    context["assoc"] = (
                        f"Event: {e_type}"
                        + (f" {context['year']}" if context["year"] else "")
                        + (f" [{p_name_str}]" if p_name_str else "")
                    )
                    break

    # Priority 3: Family backlink
    if not context["assoc"]:
        for cname, handle in backlinks:
            if cname == "Family":
                family = db.get_family_from_handle(handle)
                if family:
                    context["ref_id"] = str(family.get_gramps_id() or context["ref_id"])
                    context["doc_type"] = context["desc"] or "Family"
                    f_handle = (
                        family.get_father_handle()
                        if hasattr(family, "get_father_handle")
                        else None
                    )
                    father = db.get_person_from_handle(f_handle) if f_handle else None
                    if father and father.get_primary_name():
                        context["surname"] = str(
                            father.get_primary_name().get_surname() or ""
                        )
                    context["assoc"] = (
                        f"Family: {context['surname']} [{context['ref_id']}]"
                    )
                    break

    # Priority 4: Citation backlink (with deep traversal to Event, Person, Family)
    if not context["assoc"]:
        for cname, handle in backlinks:
            if cname == "Citation":
                cit = db.get_citation_from_handle(handle)
                if cit:
                    cit_gid = str(cit.get_gramps_id() or "")
                    s_handle = (
                        cit.get_reference_handle()
                        if hasattr(cit, "get_reference_handle")
                        else None
                    )
                    src = db.get_source_from_handle(s_handle) if s_handle else None
                    src_title = str(src.get_title() or "") if src else ""
                    page = str(cit.get_page() or "")

                    # Deep traverse: check what references this Citation.
                    # Events are taken in Gramps-ID order; one with the
                    # described person among its participants wins.
                    c_backlinks = list(db.find_backlink_handles(handle))
                    events = sorted(
                        (
                            e
                            for e in (
                                _db_get(db, "Event", h)
                                for c, h in c_backlinks
                                if c == "Event"
                            )
                            if e is not None
                        ),
                        key=_gid_of,
                    )
                    found_event = None
                    event_person = None
                    d_sur, d_giv, _d_rest = parse_name_from_text(name_text)
                    if d_sur:
                        for ev in events:
                            cand = _best_person(
                                db,
                                _event_person_handles(db, ev.get_handle()),
                                name_text,
                            )
                            if cand is not None and _name_score(cand, d_sur, d_giv) > 0:
                                found_event, event_person = ev, cand
                                break
                    if found_event is None and events:
                        found_event = events[0]
                        event_person = _best_person(
                            db,
                            _event_person_handles(db, found_event.get_handle()),
                            name_text,
                        )

                    if found_event:
                        event_gid = str(found_event.get_gramps_id() or "")
                        e_type = str(found_event.get_type() or "Event")
                        e_date = found_event.get_date_object()
                        if (
                            e_date
                            and hasattr(e_date, "get_year")
                            and e_date.get_year() > 0
                        ):
                            context["year"] = str(e_date.get_year())
                        context["doc_type"] = context["desc"] or e_type

                        p_name_str = ""
                        p = event_person
                        if p is not None:
                            chosen = p
                            context["ref_id"] = str(p.get_gramps_id() or event_gid)
                            pname = p.get_primary_name()
                            if pname:
                                context["surname"] = str(pname.get_surname() or "")
                                context["given"] = str(pname.get_first_name() or "")
                                p_name_str = f"{context['surname']}, {context['given']} [{context['ref_id']}]"
                        context["ref_id"] = context["ref_id"] or event_gid or cit_gid
                        context["assoc"] = (
                            f"Citation: {cit_gid} ({src_title or 'Source'}) -> Event: {e_type}"
                            + (f" {context['year']}" if context["year"] else "")
                            + (f" [{p_name_str}]" if p_name_str else "")
                        )
                        break

                    found_person = _best_person(
                        db,
                        [h for c, h in c_backlinks if c == "Person"],
                        name_text,
                    )

                    if found_person:
                        chosen = found_person
                        context["ref_id"] = str(found_person.get_gramps_id() or cit_gid)
                        pname = found_person.get_primary_name()
                        if pname:
                            context["surname"] = str(pname.get_surname() or "")
                            context["given"] = str(pname.get_first_name() or "")
                        context["doc_type"] = (
                            context["desc"] or page or src_title or "Citation"
                        )
                        if not context["year"]:
                            context["year"] = get_person_year(db, found_person)
                        context["assoc"] = (
                            f"Citation: {cit_gid} ({src_title or 'Source'}) -> Person: {context['surname']}, {context['given']} [{context['ref_id']}]"
                        )
                        break

                    context["ref_id"] = cit_gid
                    context["doc_type"] = (
                        context["desc"] or page or src_title or "Citation"
                    )
                    context["assoc"] = f"Citation: {cit_gid} ({src_title or 'Source'})"
                    break

    # Priority 5: Source backlink
    if not context["assoc"]:
        for cname, handle in backlinks:
            if cname == "Source":
                src = db.get_source_from_handle(handle)
                if src:
                    context["ref_id"] = str(src.get_gramps_id() or context["ref_id"])
                    context["doc_type"] = context["desc"] or str(
                        src.get_title() or "Source"
                    )
                    context["assoc"] = (
                        f"Source: {src.get_title()} [{context['ref_id']}]"
                    )
                    break

    # Priority 6: Place backlink (a picture of a house, a grave, the address
    # on a census sheet): the person is one with an event at the place.
    if not context["assoc"]:
        for cname, handle in backlinks:
            if cname == "Place":
                place = _db_get(db, "Place", handle)
                if place is None:
                    continue
                place_gid = str(place.get_gramps_id() or "")
                place_title = _place_title(place)
                context["doc_type"] = context["desc"] or place_title or "Place"
                person = _place_person(db, handle, name_text)
                if person is not None:
                    chosen = person
                    context["ref_id"] = str(person.get_gramps_id() or place_gid)
                    pname = person.get_primary_name()
                    if pname:
                        context["surname"] = str(pname.get_surname() or "")
                        context["given"] = str(pname.get_first_name() or "")
                    if not context["year"]:
                        context["year"] = get_person_year(db, person)
                    context["assoc"] = (
                        f"Place: {place_title} [{place_gid}] -> Person: "
                        f"{context['surname']}, {context['given']} [{context['ref_id']}]"
                    )
                else:
                    context["ref_id"] = place_gid or context["ref_id"]
                    context["assoc"] = f"Place: {place_title} [{place_gid}]"
                break

    # Fallback to text parsing if surname is missing
    if not context["surname"]:
        text_to_parse = context["desc"] or context["orig"]
        sur, giv, rest = parse_name_from_text(text_to_parse)
        if sur:
            context["surname"] = sur
            context["given"] = giv
            if rest and (
                not context["doc_type"]
                or context["doc_type"] in ("media", "Photo", "Citation")
            ):
                context["doc_type"] = rest

    # Clean doc_type and extract document year
    clean_dt, extracted_year = extract_year_and_clean_doctype(
        context["doc_type"] or context["desc"] or context["orig"] or "Photo",
        context["surname"],
        context["given"],
        person_other_names(db, chosen),
    )
    if extracted_year:
        context["year"] = extracted_year
    # Empty when the description is only the person's name ("JohnSmith"):
    # the default document type below is used then.
    context["doc_type"] = clean_dt

    if not context["assoc"]:
        context["assoc"] = _("Top-Level / Global (Unreferenced)")
        # Nothing links the file to anyone and its description names no
        # one, so the standard name could only start with the media's own
        # ID ("O00060-Census-1950"): keep the name it has instead.
        if not context["surname"] and not context["given"]:
            context["unlinked"] = "1"

    if not context["doc_type"]:
        context["doc_type"] = "Photo" if context["surname"] else "Media"

    return context


def resolve_media_reference_context(
    db: DbReadBase, media: Any, cache: dict[str, dict[str, str]] | None = None
) -> dict[str, str]:
    """Resolve naming context for a media object (optionally memoised per media
    handle in *cache*, which avoids repeating the backlink traversal)."""
    key = str(media.get_handle() or "") if (cache is not None and media) else ""
    if key and key in cache:  # type: ignore[operator]
        return dict(cache[key])  # type: ignore[index]
    ctx = _resolve_media_reference_context_uncached(db, media)
    if key:
        cache[key] = dict(ctx)  # type: ignore[index]
    return ctx


def sanitize_standard_filename(
    path: str,
    db: DbReadBase | None = None,
    media: Any = None,
    template: str | None = None,
    cache: dict[str, dict[str, str]] | None = None,
) -> str:
    """Return a sanitized standard filename adhering to platform-safe naming templates.

    A media record that is linked to no one and whose description names no
    one keeps its file name: the standard name could only start with the
    media's own ID. The report lists it under the unreferenced media records.
    """
    dirname, basename = os.path.split(path)
    name, ext = os.path.splitext(basename)
    ext_clean = ext.lstrip(".").lower()

    if db is not None and media is not None:
        tmpl = template or config.get(CONFIG_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE
        ctx = resolve_media_reference_context(db, media, cache)
        if ctx.get("unlinked"):
            # The file's own name; a Windows path read on another system
            # still splits at its backslashes.
            own_name = re.split(r"[\\/]", basename)[-1]
            return os.path.join(dirname, own_name) if dirname else own_name
        ctx["orig"] = name
        ctx["ext"] = ext_clean
        if "{hash}" in tmpl:
            try:
                ctx["hash"] = file_content_hash(media_path_full(db, path))
            except Exception:
                ctx["hash"] = ""
        standard_basename = format_standard_filename(tmpl, ctx)
    else:
        tmpl = template or "{orig}.{ext}"
        ctx = {"orig": name, "ext": ext_clean, "id": "media", "ref_id": "media"}
        standard_basename = format_standard_filename(tmpl, ctx)

    return os.path.join(dirname, standard_basename) if dirname else standard_basename


# ------------------------------------------------------------
#
# Progress meter (no-op if Gramps' ProgressMeter is unavailable)
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# _Progress
#
# ------------------------------------------------------------
class _Progress:
    """A Gramps progress meter that does nothing when one cannot be opened."""

    def __init__(self, title: str, total: int, parent: Any = None) -> None:
        """
        Open a Gramps progress meter, if one can be created.

        :param title: Title and pass label.
        :param total: Number of steps.
        :param parent: Parent window.
        """
        self.meter: Any = None
        try:
            from gramps.gui.utils import ProgressMeter

            self.meter = ProgressMeter(title, can_cancel=False, parent=parent)
            self.meter.set_pass(title, max(int(total), 1), ProgressMeter.MODE_FRACTION)
        except Exception:
            self.meter = None

    def step(self) -> None:
        """Advance the meter by one step."""
        if self.meter is not None:
            try:
                self.meter.step()
            except Exception:
                pass

    def close(self) -> None:
        """Close the meter."""
        if self.meter is not None:
            try:
                self.meter.close()
            except Exception:
                pass
            self.meter = None


# ------------------------------------------------------------
#
# Stale "Records not imported into OBJE" notes left by the Legacy import
#
# ------------------------------------------------------------
# IMPORT_NOTE_PREFIX now lives in gwizard_mediafix_common (shared with is_bare_media).


def find_stale_import_notes(
    db: DbReadBase, only_resolved: bool = True
) -> list[StaleNote]:
    """Import-failure notes attached to media.  With only_resolved, only those
    whose file is now readable (so the note's complaint is out of date).

    Returns (media_handle, media_id, note_handle, note_id).
    """
    items: list[StaleNote] = []
    for media in list(db.iter_media()):
        notes = list(media.get_note_list() or [])
        if not notes:
            continue
        if only_resolved:
            raw = clean_path(str(media.get_path() or ""))
            try:
                full = media_path_full(db, raw)
            except Exception:
                full = raw
            if not raw or not (
                os.path.exists(full) or (is_absolute_path(raw) and os.path.exists(raw))
            ):
                continue
        for nh in notes:
            note = db.get_note_from_handle(nh)
            text = str(note.get() or "") if note is not None else ""
            if text.lstrip().startswith(IMPORT_NOTE_PREFIX):
                items.append(
                    (
                        MediaHandle(str(media.get_handle() or "")),
                        MediaGrampsID(str(media.get_gramps_id() or "")),
                        nh,
                        NoteGrampsID(str(note.get_gramps_id() or "")),
                    )
                )
    return items


def remove_import_notes(db: DbWriteBase, items: list[StaleNote]) -> int:
    """
    Detach the notes from their media and delete notes nothing else uses.

    The media record may be gone by now (Fix media references can merge or
    delete it in the same Apply).  A merged-away record's notes moved to the
    record it was merged into, so the note is removed from there; a deleted
    record took its import notes with it, so there is nothing left to do.

    :param db: The database.
    :param items: Result of :func:`find_stale_import_notes`.
    :returns: Number of notes removed from media.
        A note still used elsewhere is detached but not deleted; it is
        counted, since the user asked for it to be removed from the media.
    """

    def get(getter: Any, handle: AnyHandle) -> Any:
        """Look an object up; ``None`` when it no longer exists."""
        try:
            return getter(handle)
        except HandleError:
            return None

    removed = 0
    done: set[tuple[str, str]] = set()
    with DbTxn(_("Remove stale import notes"), db) as trans:
        for mh, _mgid, nh, _ngid in items:
            if get(db.get_note_from_handle, nh) is None:
                continue  # already deleted (with its media, or earlier here)
            media = get(db.get_media_from_handle, mh)
            if media is not None:
                holders = [media]
            else:  # merged away: the note is on the surviving record now
                holders = [
                    m
                    for cname, h in db.find_backlink_handles(nh)
                    if cname == "Media"
                    for m in [get(db.get_media_from_handle, h)]
                    if m is not None
                ]
            detached: set[str] = set()
            for holder in holders:
                key = (holder.get_handle(), nh)
                if key in done or nh not in holder.get_note_list():
                    continue
                done.add(key)
                holder.remove_note(nh)
                db.commit_media(holder, trans)
                detached.add(holder.get_handle())
                removed += 1
            # Delete the note when nothing else uses it.  (The links just
            # removed are excluded by hand, in case the reference map lags.)
            others = [
                b
                for b in db.find_backlink_handles(nh)
                if not (b[0] == "Media" and b[1] in detached)
            ]
            if not others:
                db.remove_note(nh, trans)
    return removed


# ------------------------------------------------------------
#
# Keeping records valid when the base media path changes
#
# ------------------------------------------------------------
def snapshot_resolved_paths(db: DbReadBase) -> dict[MediaHandle, str]:
    """
    Record where every relative media record's file is *now*.

    Call this before changing the base media path.  Only records whose file
    exists are included: a record that is missing under the old base path may
    well be found under the new one, so it is left to resolve normally.

    :param db: The database.
    :returns: Mapping of media handle to the file's current full path.
    """
    snapshot: dict[MediaHandle, str] = {}
    for media in db.iter_media():
        raw = clean_path(str(media.get_path() or ""))
        if not raw or is_absolute_path(raw):
            continue
        # Resolve against the tool's own base path, not Gramps' media_path_full:
        # Gramps lower-cases the base on Windows (os.path.normcase), and this
        # path is written back to the record by keep_records_pointing_at_files,
        # so "MediaBase/a.jpg" would be stored as "mediabase/a.jpg".
        full = os.path.normpath(os.path.join(get_media_base_path(db), raw))
        if os.path.exists(full):
            snapshot[media.get_handle()] = full
    return snapshot


def keep_records_pointing_at_files(
    db: DbWriteBase,
    snapshot: dict[MediaHandle, str],
    trans: Any,
    skip: set[MediaHandle],
) -> int:
    """
    Repoint records that a base-path change would otherwise break.

    A relative path is resolved against the base media path, so changing the
    base silently re-roots every relative record that was not part of the
    batch.  For each record in *snapshot* whose path no longer resolves to the
    same file, store a path to that file again: relative to the new base when
    the file is inside it, otherwise absolute.

    :param db: The database (base path already changed).
    :param snapshot: Result of :func:`snapshot_resolved_paths` taken before
        the change.
    :param trans: The open transaction.
    :param skip: Handles already repointed in this batch.
    :returns: Number of records repointed.
    """
    new_base = media_path(db)
    fixed = 0
    for handle, old_full in snapshot.items():
        if handle in skip:
            continue
        try:
            media = db.get_media_from_handle(handle)
        except Exception:
            media = None
        if media is None:
            continue
        raw = clean_path(str(media.get_path() or ""))
        if path_key(full_media_path(db, raw)) == path_key(old_full):
            continue  # still finds its file (e.g. the base did not really move)
        media.set_path(to_db_path(old_full, new_base))
        refresh_checksum(media, old_full, only_if_missing=True)
        add_media_fixed_tag(db, media, txn=trans)
        db.commit_media(media, trans)
        fixed += 1
    return fixed


def move_log_summary(move_log: MoveLog) -> str:
    """
    Write a run's move log and describe where it went.

    :param move_log: The run's log (nothing is written when it is empty).
    :returns: Text to append to a result message ("" when nothing was logged).
    """
    if not len(move_log):
        return ""
    err = move_log.write()
    if err:
        return (
            "\n\n"
            + str(
                _(
                    "WARNING: the file-move log could not be written (%s), so "
                    "'Undo last file moves' cannot reverse this run."
                )
            )
            % err
        )
    return (
        "\n\n"
        + str(
            _(
                "File operations were logged in %s. Use 'Undo last file moves' to "
                "reverse them (Edit > Undo would only revert the database)."
            )
        )
        % move_log.path
    )


def base_change_summary(fixed: int) -> str:
    """
    Describe what a base-path change did to records outside the batch.

    :param fixed: Records repointed by :func:`keep_records_pointing_at_files`.
    :returns: Text for the result dialog ("" when there is nothing to say).
    """
    parts: list[str] = []
    if fixed:
        parts.append(
            ngettext(
                "The base media path changed: %d other record was updated so "
                "it still points at its file.",
                "The base media path changed: %d other records were updated so "
                "they still point at their files.",
                fixed,
            )
            % fixed
        )
        parts.append(
            str(
                _(
                    "Edit > Undo would restore the records but not the base media "
                    "path. If you undo this change, also set the old path again in "
                    "Edit > Preferences > Family Tree."
                )
            )
        )
    return "\n\n".join(parts)


# ------------------------------------------------------------
#
# Consolidation planner (shared by the preview and the real run)
#
# ------------------------------------------------------------
def namer_rank(db: DbReadBase, media: Any) -> tuple[int, tuple[str, int, str]]:
    """
    Sort key choosing which of several records sharing a file names it.

    The record with the most references comes first, then the lowest Gramps
    ID (by number, so M7 comes before M17), so the choice is stable.

    :param db: The database.
    :param media: A media record.
    :returns: A sort key (lower sorts first).
    """
    try:
        n_refs = len(list(db.find_backlink_handles(media.get_handle())))
    except Exception:
        n_refs = 0
    return (-n_refs, gramps_id_key(_gid_of(media)))


def plan_consolidation_moves(
    db: DbReadBase,
    base_dir: str,
    template: str,
    effective: dict[MediaHandle, str] | None = None,
    gone: set[MediaHandle] | None = None,
    found_handles: set[MediaHandle] | None = None,
    cache: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """
    Work out which files consolidation would move, without changing anything.

    Records that point at the same file are planned *together*: the file is
    moved once and every record is repointed, so a shared file no longer
    blocks consolidation.  The Accept-all preview and the real run both call this
    function, so the preview cannot promise moves the run will not make.

    :param db: The database.
    :param base_dir: The media base directory files are moved into.
    :param template: Filename template for standard names.
    :param effective: Paths to use instead of the stored ones (handle -> path),
        e.g. the result of a planned "find missing" step.
    :param gone: Handles to ignore (records that will be merged or deleted).
    :param found_handles: Handles whose effective path is relative to
        ``base_dir`` because it was found there.
    :param cache: Reference-context cache shared with other planning steps.
    :returns: The moves.  Each is a dict with ``media`` (list), ``gids``,
        ``raw``, ``src_full``, ``dest_full``, ``renamed`` (the standard name was
        taken by a different file), ``reuse`` (an identical file is already
        at the standard name) and ``standard_full``.
    """
    effective = effective or {}
    gone = gone or set()
    found_handles = found_handles or set()

    groups: dict[str, list[tuple[Any, str, str]]] = {}
    for media in list(db.iter_media()):
        handle = MediaHandle(media.get_handle() or "")
        if handle in gone:
            continue
        raw = effective.get(handle) or clean_path(str(media.get_path() or ""))
        if not raw:
            continue
        if handle in found_handles:
            src_full = os.path.join(base_dir, raw)
        else:
            src_full = full_media_path(db, raw)
        groups.setdefault(path_key(src_full), []).append((media, raw, src_full))

    moves: list[dict[str, Any]] = []
    claimed: set[str] = set()
    for members in groups.values():
        members.sort(key=lambda item: namer_rank(db, item[0]))
        namer, namer_raw, src_full = members[0]
        gids = ", ".join(_gid_of(m) for m, _r, _s in members)

        std = sanitize_standard_filename(
            namer_raw, db=db, media=namer, template=template, cache=cache
        )
        dest_full = os.path.join(base_dir, os.path.basename(std))
        target_rel = to_db_path(dest_full, base_dir)
        if path_key(src_full) == path_key(dest_full) and all(
            raw == target_rel for _m, raw, _s in members
        ):
            claimed.add(path_key(dest_full))  # already consolidated
            continue
        # Already consolidated under a numbered name ("..._2.jpg") because a
        # different file has the standard name: renaming it would only
        # number it again.
        if keeps_numbered_name(src_full, dest_full) and all(
            raw == to_db_path(src_full, base_dir) for _m, raw, _s in members
        ):
            claimed.add(path_key(src_full))
            continue
        if not os.path.isfile(src_full):
            # Missing or unreadable: reported once, with the right reason,
            # by scan_unreadable_media().  A folder is never moved; see
            # media_on_folders().
            continue
        final, how = consolidation_destination(dest_full, claimed, src_full)
        moves.append(
            {
                "media": [m for m, _r, _s in members],
                "gids": gids,
                "raw": namer_raw,
                "src_full": src_full,
                "dest_full": final,
                "renamed": how == "renamed",
                "reuse": how == "reuse",
                "standard_full": dest_full,
            }
        )
    return moves


def media_on_folders(db: DbReadBase) -> list[tuple[str, str, str]]:
    """
    List media records that point at a folder instead of a file.

    :param db: The database.
    :returns: ``(gramps_id, description, stored path)`` of each record.
    """
    found: list[tuple[str, str, str]] = []
    for media in db.iter_media():
        raw = clean_path(str(media.get_path() or ""))
        if raw and os.path.isdir(full_media_path(db, raw)):
            found.append((_gid_of(media), str(media.get_description() or ""), raw))
    return found


def moves_failed_message(error: Exception, problems: list[str]) -> str:
    """
    Describe a consolidation that stopped part way and was reversed.

    :param error: What went wrong.
    :param problems: Result of ``MoveLog.roll_back()``.
    :returns: Text for the user.
    """
    if not problems:
        return str(
            _(
                "Something went wrong, so nothing was changed: the files were put "
                "back where they were. The details are in the Gramps log.\n\n%s"
            )
        ) % (error,)
    return (
        str(
            _(
                "Something went wrong and the database was not changed, but these "
                "files could not be put back. Try 'Undo last file moves' to put "
                "them back.\n\n%s"
            )
        )
        % (error,)
        + "\n\n"
        + "\n".join(problems[:10])
    )


# ------------------------------------------------------------
#
# Accept-all preview (dry run)
#
# ------------------------------------------------------------
NO_BASE_PATH_REASON = _(
    "No base media path is set for this family tree, so there is no folder to "
    "move files into. Set one with the folder button in 'Find missing media' "
    "or in Edit > Preferences > Family Tree > Base media path, then run "
    "'Accept all hints' again. The other fixes listed here are not affected."
)


def build_accept_all_plan(
    db: DbReadBase, base_dir: str, base_set: bool, parent: Any = None
) -> dict[str, Any]:
    """
    Work out, WITHOUT changing anything, what 'Accept all hints' would do.

    :param db: The database.
    :param base_dir: The base media directory.
    :param base_set: Whether a base media path is configured.
    :param parent: Parent window for progress meters.
    :returns: The plan (see :func:`format_plan`).
    """
    plan: dict[str, Any] = {
        "base_dir": base_dir,
        "base_set": base_set,
        "find": [],
        "find_by_content": set(),
        "checksums": [],
        "ambiguous": [],
        "merges": [],
        "delete": [],
        "keep_unref": [],
        "names": [],
        "notes": [],
        "moves": [],
        "halted": "",
        "missing": [],
        "denied": [],
    }
    template = config.get(CONFIG_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE
    cache: dict[str, dict[str, str]] = {}

    # Step 1: find missing (by content first, then by file name)
    effective: dict[MediaHandle, str] = {}
    found_handles: set[MediaHandle] = set()
    for media in list(db.iter_media()):
        raw = clean_path(str(media.get_path() or ""))
        if raw:
            effective[MediaHandle(media.get_handle() or "")] = raw
    for media, raw, match in match_missing_media(db, base_dir, parent):
        handle = MediaHandle(media.get_handle() or "")
        gid = str(media.get_gramps_id() or "")
        if match["how"] == "ambiguous":
            plan["ambiguous"].append((gid, raw, match["file"]))
            continue
        if not match["path"]:
            continue
        plan["find"].append((gid, raw, match["path"]))
        if match["how"] == "content":
            plan["find_by_content"].add(gid)
        effective[handle] = match["path"]
        found_handles.add(handle)

    # Step 2: references
    gone: set[MediaHandle] = set()
    merged_gids: set[str] = set()
    # Judge duplicates by where step 1 will point each record, as the run does.
    planned = {
        handle: os.path.join(base_dir, effective[handle]) for handle in found_handles
    }
    for group in find_duplicate_media_groups(db, cache, planned):
        keeper = group["keeper"]
        if group.get("type", "duplicate") == "duplicate":
            others = [r for r in group["records"] if r["handle"] != keeper["handle"]]
            if not others:
                continue
            gone |= {r["handle"] for r in others}
            merged_gids |= {r["gramps_id"] for r in others}
            plan["merges"].append(
                (
                    keeper["gramps_id"],
                    [r["gramps_id"] for r in others],
                    group["raw_path"],
                )
            )
        else:
            if is_bare_media(keeper["media"], db):
                plan["delete"].append((keeper["gramps_id"], group["raw_path"]))
                gone.add(keeper["handle"])
            else:
                plan["keep_unref"].append((keeper["gramps_id"], group["raw_path"]))

    # Step 2b: misspelled names (as Fix media references corrects them)
    for group in find_name_fix_groups(db):
        if group["keeper"]["handle"] not in gone:
            plan["names"].append(
                (
                    group["keeper"]["gramps_id"],
                    group["keeper"]["desc"],
                    group["new_desc"],
                )
            )

    # Step 2c: leftover import notes on files that are (or will be) readable.
    # A merged-away record's notes move to its keeper; a deleted record takes
    # its notes with it.
    keeper_of = {o: k for k, others, _p in plan["merges"] for o in others}
    deleted = {g for g, _p in plan["delete"]}
    readable: dict[str, bool] = {}
    note_counts: dict[str, int] = {}
    for mh, gid, _nh, _ngid in find_stale_import_notes(db, only_resolved=False):
        if gid in deleted:
            continue
        if mh not in readable:
            raw = effective.get(mh, "")
            full = (
                os.path.join(base_dir, raw)
                if mh in found_handles
                else (full_media_path(db, raw) if raw else "")
            )
            readable[mh] = bool(full) and os.path.isfile(full)
        if readable[mh]:
            owner = keeper_of.get(gid, gid)
            note_counts[owner] = note_counts.get(owner, 0) + 1
    plan["notes"] = sorted(note_counts.items(), key=lambda kv: gramps_id_key(kv[0]))

    # Step 3: consolidate
    if not base_set:
        plan["halted"] = NO_BASE_PATH_REASON
    else:
        moves = plan_consolidation_moves(
            db, base_dir, template, effective, gone, found_handles, cache
        )
        plan["moves"] = [
            (
                mv["gids"],
                mv["raw"],
                to_db_path(mv["dest_full"], base_dir),
                "renamed" if mv["renamed"] else ("reuse" if mv["reuse"] else ""),
            )
            for mv in moves
        ]

    # Step 4: checksums for records whose file can be read but has none yet
    for media in list(db.iter_media()):
        handle = MediaHandle(media.get_handle() or "")
        if handle in gone or media_checksum(media):
            continue
        raw = effective.get(handle, "")
        if not raw:
            continue
        full = (
            os.path.join(base_dir, raw)
            if handle in found_handles
            else full_media_path(db, raw)
        )
        if os.path.isfile(full) and os.access(full, os.R_OK):
            plan["checksums"].append((str(media.get_gramps_id() or ""), raw))

    missing, denied = scan_unreadable_media(db)
    fixed = {g for g, _o, _n in plan["find"]}
    plan["missing"] = [
        x for x in missing if x[0] not in fixed and x[0] not in merged_gids
    ]
    plan["denied"] = [
        x for x in denied if x[0] not in fixed and x[0] not in merged_gids
    ]
    return plan


def plan_has_changes(plan: dict[str, Any]) -> bool:
    """
    Return True if an Accept-all plan would change anything.

    :param plan: Result of :func:`build_accept_all_plan`.
    :returns: Whether there is anything to apply.
    """
    return any(
        plan.get(k)
        for k in ("find", "merges", "delete", "names", "notes", "moves", "checksums")
    )


def format_plan(plan: dict[str, Any], limit: int = 6) -> str:
    """Human-readable preview text."""
    lines: list[str] = [str(_("PREVIEW - nothing has been changed yet.")), ""]

    def section(title: str, rows: list[str]) -> None:
        """Add a titled section, listing at most *limit* rows."""
        lines.append(title)
        lines.extend("    " + r for r in rows[:limit])
        if len(rows) > limit:
            lines.append("    " + str(_("... and %d more")) % (len(rows) - limit))
        lines.append("")

    if plan["find"]:
        section(
            ngettext(
                "Find missing media: repoint %d record:",
                "Find missing media: repoint %d records:",
                len(plan["find"]),
            )
            % len(plan["find"]),
            [
                "[%s] %s  ->  %s%s"
                % (
                    g,
                    o,
                    n,
                    (
                        "  " + str(_("(same content)"))
                        if g in plan.get("find_by_content", ())
                        else ""
                    ),
                )
                for g, o, n in plan["find"]
            ],
        )
    if plan.get("ambiguous"):
        section(
            str(
                _(
                    "Find missing media: NOT repointed, other records match "
                    "or already use the same file (%d):"
                )
            )
            % len(plan["ambiguous"]),
            ["[%s] %s  ?  %s" % r for r in plan["ambiguous"]],
        )
    if plan["merges"]:
        section(
            ngettext(
                "Fix media references: merge duplicate records sharing %d file:",
                "Fix media references: merge duplicate records sharing %d files:",
                len(plan["merges"]),
            )
            % len(plan["merges"]),
            [
                "[%s] absorbs %s  (%s)" % (k, ", ".join(o), p)
                for k, o, p in plan["merges"]
            ],
        )
    if plan["delete"]:
        section(
            str(_("Fix media references: delete empty unreferenced records (%d):"))
            % len(plan["delete"]),
            ["[%s] %s" % r for r in plan["delete"]],
        )
    if plan["keep_unref"]:
        section(
            str(
                _(
                    "Fix media references: unreferenced but has notes, tags or "
                    "attributes, so KEPT (%d):"
                )
            )
            % len(plan["keep_unref"]),
            ["[%s] %s" % r for r in plan["keep_unref"]],
        )
    if plan.get("names"):
        section(
            str(_("Fix media references: use the linked person's name (%d):"))
            % len(plan["names"]),
            ["[%s] %s  ->  %s" % r for r in plan["names"]],
        )
    if plan.get("notes"):
        section(
            str(_("Fix media references: delete leftover import notes (%d records):"))
            % len(plan["notes"]),
            [
                ngettext("[%(gid)s] %(count)d note", "[%(gid)s] %(count)d notes", n)
                % {"gid": g, "count": n}
                for g, n in plan["notes"]
            ],
        )
    if plan["halted"]:
        lines += [
            str(_("Consolidate media location: SKIPPED.")),
            "    " + str(plan["halted"]),
            "",
        ]
    elif plan["moves"]:
        section(
            _(
                "Consolidate media location: move/rename files into '%(folder)s' (%(count)d):"
            )
            % {"folder": plan["base_dir"], "count": len(plan["moves"])},
            [
                "[%s] %s  ->  %s%s"
                % (
                    g,
                    o,
                    n,
                    {
                        "renamed": "  "
                        + str(_("(renamed: name taken by another file)")),
                        "reuse": "  " + str(_("(already there with the same content)")),
                    }.get(c, ""),
                )
                for g, o, n, c in plan["moves"]
            ],
        )
    if plan.get("checksums"):
        section(
            ngettext(
                "Checksums: %d record has none yet:",
                "Checksums: %d records have none yet:",
                len(plan["checksums"]),
            )
            % len(plan["checksums"]),
            ["[%s] %s" % r for r in plan["checksums"]],
        )
    if plan["missing"] or plan["denied"]:
        lines.append(str(_("NEEDS YOUR ATTENTION (cannot be fixed automatically):")))
        if plan["missing"]:
            lines.append(
                "    "
                + ngettext(
                    "%d file not found on disk",
                    "%d files not found on disk",
                    len(plan["missing"]),
                )
                % len(plan["missing"])
            )
        if plan["denied"]:
            lines.append(
                "    "
                + ngettext(
                    "%d file exists but cannot be read (permission denied)",
                    "%d files exist but cannot be read (permission denied)",
                    len(plan["denied"]),
                )
                % len(plan["denied"])
            )
        lines.append("")
    if plan["moves"]:
        lines.append(
            str(
                _(
                    "Notes: new file names are worked out again after merging, so "
                    "shared files may be named slightly differently. File moves "
                    "are logged: use 'Undo last file moves' to reverse them. "
                    "Edit > Undo alone would revert the database but leave the "
                    "files moved."
                )
            )
        )
    return "\n".join(lines)


def ask_full_scan(parent: Any, limit: int) -> str:
    """
    Ask whether to scan every file after the report's scan hit its limit.

    :param parent: Parent window.
    :param limit: The limit that was reached.
    :returns: ``"once"`` (scan all files for this report), ``"always"``
        (also from now on) or ``""`` (keep the report as it is).
    """
    dlg = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.QUESTION,
        text=str(_("Scan all files?")),
    )
    dlg.format_secondary_text(
        str(
            _(
                "The search for media files that no record uses stopped after "
                "%d files, so the report's list of unreferenced files may be "
                "incomplete. Scanning everything can take a while on a large "
                "folder."
            )
        )
        % limit
    )
    dlg.add_button(str(_("_Keep this report")), Gtk.ResponseType.CANCEL)
    dlg.add_button(str(_("Scan all files this _time")), 1)
    dlg.add_button(str(_("_Always scan all files")), 2)
    dlg.set_default_response(1)
    response = dlg.run()
    dlg.destroy()
    return {1: "once", 2: "always"}.get(response, "")


def confirm_plan(parent: Any, text: str) -> bool:
    """Scrollable preview with Cancel / Accept all; True if accepted."""
    return confirm_text(
        parent, str(_("Accept all hints - preview")), text, str(_("_Accept all"))
    )


def confirm_text(parent: Any, title: str, text: str, accept_label: str) -> bool:
    """
    Show a scrollable preview with Cancel and an accept button.

    :param parent: Parent window.
    :param title: Window title.
    :param text: The preview text.
    :param accept_label: Label of the accept button.
    :returns: True if accepted.
    """
    dlg = Gtk.Dialog(
        title=title,
        transient_for=parent,
        modal=True,
        destroy_with_parent=True,
    )
    dlg.set_default_size(800, 540)
    dlg.add_button(str(_("_Cancel")), Gtk.ResponseType.CANCEL)
    dlg.add_button(accept_label, Gtk.ResponseType.OK)
    content = dlg.get_content_area()
    content.set_border_width(12)
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_hexpand(True)
    scrolled.set_vexpand(True)
    scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scrolled.add(
        SelectableLabel(label=text, selectable=True, wrap=True, can_focus=True)
    )
    content.pack_start(scrolled, True, True, 0)
    dlg.show_all()
    resp = dlg.run()
    dlg.destroy()
    return resp == Gtk.ResponseType.OK


def missing_file_name(raw_path: str) -> str:
    """Return the file name of a stored media path (either slash style)."""
    return os.path.basename(clean_path(raw_path).replace("\\", "/"))


def missing_file_dir(raw_path: str) -> str:
    """Return a comparable key for the folder part of a stored media path."""
    return path_key(os.path.dirname(clean_path(raw_path).replace("\\", "/")))


def _folder_segments(raw_path: str) -> tuple[str, list[str]]:
    """
    Split a stored path's folder into a root and its folder names.

    :param raw_path: A stored media path (either slash style).
    :returns: ``(root, names)``: *root* is a drive (``"D:"``), ``"/"``,
        ``"//"`` (network share) or ``""`` (relative path).
    """
    path = clean_path(raw_path).replace("\\", "/")
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    root = ""
    if folder.startswith("//"):
        root = "//"
    elif folder.startswith("/"):
        root = "/"
    names = [part for part in folder.split("/") if part]
    if names and len(names[0]) == 2 and names[0][1] == ":":
        root = names.pop(0)
    return root, names


def _join_old_folder(root: str, names: list[str]) -> str:
    """Rebuild an old folder for display (``"D:/OldPC/Pictures"``)."""
    if root in ("/", "//"):
        return root + "/".join(names)
    return "/".join([root] + names if root else names) or "."


def find_in_chosen_folder(
    rows: list[tuple[MediaHandle, str, str]],
    folder: str,
    name_index: dict[str, list[str]],
    content_index: dict[str, list[str]] | None = None,
    in_use: set[str] | None = None,
) -> dict[MediaHandle, dict[str, str]]:
    """
    Find missing files in a folder the user chose (searched recursively).

    Each record is tried in this order:

    1. **Same folder layout**: the record's old folder maps onto the chosen
       folder, e.g. ``D:/OldPC/Pictures/1910/a.jpg`` is found as
       ``<folder>/1910/a.jpg``.  When a record could map several ways, the
       old folder that explains the most records wins; a tie is not used.
    2. **Same content**: a file with the record's stored checksum.
    3. **Same file name**: a unique file with the record's file name.

    A record with a checksum is never given a file whose content differs, a
    file found by name alone is not used when another record already uses it,
    and the :func:`ambiguous_matches` rule holds back any file found for
    several different records.

    :param rows: ``(handle, stored path, checksum)`` of each missing record.
    :param folder: The chosen folder.
    :param name_index: :func:`build_basename_index` of *folder*.
    :param content_index: :func:`missing_content_index` of *folder*'s files,
        or ``None``.
    :param in_use: Result of :func:`files_in_use`, or ``None``.
    :returns: handle -> dict with ``file`` (full path, or ``""``), ``how``
        (``"folder"``, ``"content"``, ``"name"`` or ``""``), ``old_folder``
        (the record's old folder, for grouping) and, for a folder-layout
        match, ``mapped_from`` (the old folder that maps onto *folder*);
        ``note`` says why a found file was not used.
    """
    folder_names = [
        n.casefold() for n in clean_path(folder).replace("\\", "/").split("/") if n
    ]
    # Pass 1: every folder-layout candidate of every record.
    layout: dict[str, list[tuple[str, str]]] = {}  # handle -> (prefix key, file)
    prefix_label: dict[str, str] = {}
    for handle, raw, _checksum in rows:
        root, names = _folder_segments(raw)
        old_folded = [n.casefold() for n in names]
        found: list[tuple[str, str]] = []
        for hit in name_index.get(missing_file_name(raw).lower(), []):
            hit_names = [
                n.casefold()
                for n in os.path.dirname(hit).replace("\\", "/").split("/")
                if n
            ]
            sub = hit_names[len(folder_names) :]  # folders below the chosen one
            if len(sub) > len(old_folded) or (
                sub and old_folded[len(old_folded) - len(sub) :] != sub
            ):
                continue
            kept = names[: len(names) - len(sub)]
            key = (root + "/" + "/".join(kept)).casefold()
            prefix_label[key] = _join_old_folder(root, kept)
            found.append((key, hit))
        layout[handle] = found
    support: dict[str, int] = {}
    for found in layout.values():
        for key in {k for k, _f in found}:
            support[key] = support.get(key, 0) + 1

    result: dict[MediaHandle, dict[str, str]] = {}
    for handle, raw, checksum in rows:
        root, names = _folder_segments(raw)
        entry = {
            "file": "",
            "how": "",
            "old_folder": _join_old_folder(root, names),
            "mapped_from": "",
            "note": "",
        }
        result[handle] = entry
        found = layout.get(handle, [])
        if found:
            best = max(support[k] for k, _f in found)
            top = {f for k, f in found if support[k] == best}
            if len(top) == 1:
                hit = top.pop()
                key = next(k for k, f in found if f == hit and support[k] == best)
                entry.update(file=hit, how="folder", mapped_from=prefix_label[key])
        if not entry["how"] and checksum and content_index:
            hits = content_index.get(checksum, [])
            chosen = pick_content_match(hits, missing_file_name(raw)) if hits else ""
            if chosen:
                entry.update(file=chosen, how="content")
            elif hits:
                entry["note"] = str(_("same content in %d files")) % len(hits)
        if not entry["how"] and not entry["note"]:
            hits = name_index.get(missing_file_name(raw).lower(), [])
            if len(hits) == 1:
                entry.update(file=hits[0], how="name")
            elif len(hits) > 1:
                entry["note"] = str(_("%d files with this name")) % len(hits)
        # A checksum proves a file is the record's file -- or that it is not.
        digest = ""
        if entry["how"] in ("folder", "name") and checksum:
            digest = file_checksum(entry["file"])
            if digest and digest != checksum:
                entry.update(
                    file="",
                    how="",
                    mapped_from="",
                    note=str(_("a file with this name has different content")),
                )
        if (
            entry["how"] == "name"
            and not digest
            and in_use
            and path_key(entry["file"]) in in_use
        ):
            entry.update(
                file="",
                how="",
                note=str(_("another media record already uses the file")),
            )

    unsafe = ambiguous_matches(
        [
            (MediaHandle(handle), raw, result[handle]["file"])
            for handle, raw, _c in rows
            if result[handle]["file"]
        ]
    )
    for handle in unsafe:
        result[handle].update(
            file="",
            how="",
            mapped_from="",
            note=str(_("the same file was found for other records")),
        )
    return result


def format_folder_search(
    results: dict[MediaHandle, dict[str, str]],
    folder: str,
    labels: dict[MediaHandle, str],
    limit: int = 6,
) -> tuple[str, int]:
    """
    Describe what 'Look in folder' found, grouped by the records' old folders.

    :param results: Result of :func:`find_in_chosen_folder`.
    :param folder: The chosen folder.
    :param labels: handle -> "[O0001] description", for listing records.
    :param limit: Most rows listed per section.
    :returns: ``(text, number of records that will be filled in)``.
    """
    lines = [str(_("Looked in: %s")) % folder, ""]
    found = [h for h, r in results.items() if r["file"]]

    mapped: dict[str, int] = {}
    for handle in found:
        if results[handle]["how"] == "folder":
            old = results[handle]["mapped_from"]
            mapped[old] = mapped.get(old, 0) + 1
    if mapped:
        lines.append(str(_("Found with the same folder layout:")))
        for old, count in sorted(mapped.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(
                "    "
                + ngettext(
                    "%(old)s  ->  %(new)s: %(count)d record",
                    "%(old)s  ->  %(new)s: %(count)d records",
                    count,
                )
                % {"old": old, "new": folder, "count": count}
            )
        lines.append("")
    for how, title in (
        ("content", _("Found by content (renamed or moved files): %d")),
        ("name", _("Found by file name: %d")),
    ):
        count = sum(1 for h in found if results[h]["how"] == how)
        if count:
            lines += [str(title) % count, ""]

    held = [h for h, r in results.items() if not r["file"] and r["note"]]
    if held:
        lines.append(str(_("Found but NOT used (%d):")) % len(held))
        for handle in held[:limit]:
            lines.append(
                "    %s: %s" % (labels.get(handle, handle), results[handle]["note"])
            )
        if len(held) > limit:
            lines.append("    " + str(_("... and %d more")) % (len(held) - limit))
        lines.append("")

    missing: dict[str, int] = {}
    for handle, res in results.items():
        if not res["file"] and not res["note"]:
            missing[res["old_folder"]] = missing.get(res["old_folder"], 0) + 1
    if missing:
        lines.append(
            str(_("Not found in this folder (%d), by old folder:"))
            % sum(missing.values())
        )
        groups = sorted(missing.items(), key=lambda kv: (-kv[1], kv[0]))
        for old, count in groups[:limit]:
            lines.append("    %s: %d" % (old, count))
        if len(groups) > limit:
            lines.append(
                "    " + str(_("... and %d more folders")) % (len(groups) - limit)
            )
        lines.append("")

    if found:
        lines.append(
            str(
                _(
                    "The files are used where they are (not copied). Nothing is "
                    "saved until you press 'Apply'."
                )
            )
        )
    return "\n".join(lines).rstrip(), len(found)


# ------------------------------------------------------------
#
# FindMissingMediaDialog
#
# ------------------------------------------------------------
class FindMissingMediaDialog(PreviewRowsMixin, Gtk.Dialog):
    """Review media records where the file is missing from disk."""

    def __init__(
        self,
        title: str | None = None,
        dbstate: Any = None,
        transient_for: Gtk.Window | None = None,
        uistate: Any = None,
    ) -> None:
        """
        Scan for media records whose file is missing and build the review table.

        :param title: Window title (defaults to "Find Missing Media").
        :param dbstate: The Gramps database state.
        :param transient_for: Parent window.
        :param uistate: Gramps' UI state (for opening a previewed file).
        """
        dialog_title = title or str(_("Find Missing Media"))
        super().__init__(
            title=dialog_title,
            transient_for=transient_for,
            modal=True,
            destroy_with_parent=True,
        )
        self.dbstate = dbstate
        self.rows: list[dict[str, Any]] = []
        self.row_targets: list[dict[str, Any]] = []
        self._last_pick_dir = ""
        self.set_default_size(1360, 720)
        self.init_preview(uistate)
        curr_mpath = (
            self.dbstate.db.get_mediapath()
            if self.dbstate
            and self.dbstate.db
            and hasattr(self.dbstate.db, "get_mediapath")
            else ""
        )
        self._orig_mediapath = (curr_mpath or "").strip()
        self._mediapath_text = self._orig_mediapath

        # Scan database for missing media files
        base_dir = (
            get_media_base_path(dbstate.db)
            if dbstate and dbstate.db
            else get_media_base_path(None)
        )
        self.base_dir = base_dir
        for media in dbstate.db.iter_media():
            m_handle = str(media.get_handle() or "")
            m_gid = str(media.get_gramps_id() or "")
            desc = str(media.get_description() or "")
            raw_path = str(media.get_path() or "")
            clean_raw = clean_path(raw_path)

            try:
                full_path = media_path_full(dbstate.db, clean_raw)
            except Exception:
                full_path = clean_raw

            exists = os.path.exists(full_path) or (
                is_absolute_path(clean_raw) and os.path.exists(clean_raw)
            )

            if not exists:
                hint = _("File not found on disk")
                # Check for permission denied along the directory path
                perm_issue, inaccess_dir = check_path_permission(full_path)
                if not perm_issue and is_absolute_path(clean_raw):
                    perm_issue, inaccess_dir = check_path_permission(clean_raw)
                if perm_issue and inaccess_dir:
                    hint = _("Permission denied: cannot read '%s'") % inaccess_dir

                self.rows.append(
                    {
                        "handle": m_handle,
                        "gramps_id": m_gid,
                        "desc": desc,
                        "raw_path": raw_path,
                        "full_path": full_path,
                        "checksum": media_checksum(media),
                        "suggested_path": "",
                        "match": "",
                        "hint_text": hint,
                        "perm_denied": bool(perm_issue and inaccess_dir),
                        "inaccess_dir": inaccess_dir,
                    }
                )

        for row in self.rows:
            row["reason"] = row["hint_text"]  # why it is missing, without a match
        self._hints_stale = False
        self._find_suggestions(media_dir_index(dbstate.db, base_dir), transient_for)

        n_hints = sum(1 for r in self.rows if r.get("suggested_path"))
        self.accept_button = Gtk.Button(label=str(_("Accept hints (%d)")) % n_hints)
        self.accept_button.set_sensitive(n_hints > 0)
        self.accept_button.connect("clicked", self.cb_accept_hints)
        self.add_action_widget(self.accept_button, Gtk.ResponseType.NONE)

        self.look_button = Gtk.Button(label=str(_("Look in folder...")))
        self.look_button.set_tooltip_text(
            str(
                _(
                    "Search a folder (and its subfolders) for the missing files "
                    "and use them where they are: by the old folder layout, by "
                    "content, or by file name."
                )
            )
        )
        self.look_button.set_sensitive(len(self.rows) > 0)
        self.look_button.connect("clicked", self.cb_look_in_folder)
        self.add_action_widget(self.look_button, Gtk.ResponseType.NONE)

        self.apply_button = Gtk.Button(label=str(_("Apply")))
        self.apply_button.set_sensitive(len(self.rows) > 0)
        self.apply_button.connect("clicked", self.cb_apply)
        self.add_action_widget(self.apply_button, Gtk.ResponseType.NONE)

        self.add_button(str(_("_Close")), Gtk.ResponseType.CLOSE)

        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(6)

        info = SelectableLabel(
            label=str(
                _(
                    "Review media records whose files are missing on disk. "
                    "Type the updated path, choose the file with the folder button next to it, "
                    "or click 'Accept hints' if found in the media directory, then press 'Apply'. "
                    "Choosing a file also fills in other records missing a file of the same name. "
                    "'Look in folder...' finds many files at once, for example after "
                    "moving a whole folder."
                )
            )
        )
        content.add(info)

        path_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        path_label = HeaderLabel(str(_("Base media path:")))
        path_box.pack_start(path_label, False, False, 0)

        self.path_entry = Gtk.Entry()
        if curr_mpath:
            self.path_entry.set_text(curr_mpath)
        self.path_entry.connect("changed", self.cb_set_mediapath)
        self.path_entry.set_hexpand(True)
        path_box.pack_start(self.path_entry, True, True, 0)

        self.path_button = Gtk.Button()
        self.path_button.connect("clicked", self.cb_select_mediapath)
        image = Gtk.Image()
        image.set_from_icon_name("document-open", Gtk.IconSize.BUTTON)
        image.show()
        self.path_button.add(image)
        path_box.pack_start(self.path_button, False, False, 0)
        content.add(path_box)

        self.base_path_label = SelectableLabel(
            label="<b>%s</b> %s"
            % (escape_markup(_("Base media path:")), escape_markup(self.base_dir)),
            markup=True,
        )
        content.add(self.base_path_label)

        if not self.rows:
            done = SelectableLabel(
                label=str(_("No missing media files found.")), wrap=False
            )
            content.add(done)
            return

        count_label = SelectableLabel(
            label=str(_("Total missing media records found: %d") % len(self.rows)),
            wrap=False,
        )
        content.add(count_label)

        # Header grid
        header_grid = create_table_grid(col_spacing=6, row_spacing=0)
        header_grid.set_vexpand(False)

        media_head = HeaderLabel(str(_("Media")))
        path_head = HeaderLabel(str(_("Current Path")))
        new_path_head = HeaderLabel(str(_("New Path")))
        new_path_head.set_hexpand(True)
        hint_head = HeaderLabel(str(_("Hint")))

        header_grid.attach(media_head, 0, 0, 1, 1)
        header_grid.attach(path_head, 1, 0, 1, 1)
        header_grid.attach(new_path_head, 2, 0, 1, 1)
        header_grid.attach(hint_head, 3, 0, 1, 1)
        content.add(header_grid)

        self.column_sizegroups = [
            Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(4)
        ]
        self.column_sizegroups[0].add_widget(media_head)
        self.column_sizegroups[1].add_widget(path_head)
        self.column_sizegroups[2].add_widget(new_path_head)
        self.column_sizegroups[3].add_widget(hint_head)

        content.pack_start(
            self.preview_layout(self.build_rows(self.rows)), True, True, 0
        )
        if self.row_targets:
            self.show_row_preview(self.row_targets[0])

    def _find_suggestions(
        self, name_index: dict[str, list[str]] | None, parent: Any
    ) -> None:
        """
        Look for each readable-but-missing file in the media directory.

        Files are searched for recursively when there is an index: by content
        when the record has a checksum, then by file name.

        :param name_index: The files of :attr:`base_dir`, or ``None`` to look
            in its top level only.
        :param parent: Parent window for the progress meter.
        """
        searchable = [r for r in self.rows if not r["perm_denied"]]
        content_index = (
            missing_content_index(
                [p for paths in name_index.values() for p in paths],
                [(r["raw_path"], r["checksum"]) for r in searchable],
                parent,
            )
            if name_index
            else None
        )
        matches = suggest_missing_matches(
            [(r["handle"], r["raw_path"], r["checksum"]) for r in searchable],
            self.base_dir,
            name_index,
            content_index,
            files_in_use(self.dbstate.db) if searchable else None,
        )
        for r in searchable:
            found = matches[r["handle"]]
            r["suggested_path"] = found["path"]
            r["match"] = found["how"]
            r["hint_text"] = found["hint"] or r["reason"]

    def _show_hints(self) -> None:
        """Show each row's current hint and how many there are to accept."""
        for target in self.row_targets:
            if not target["path_entry"].get_text():
                target["hint_label"].set_text(target["entry"].get("hint_text", ""))
            self.refresh_preview(target)
        if self._hints_stale:
            self.accept_button.set_label(str(_("Accept hints")))
            self.accept_button.set_sensitive(bool(self.rows))
            return
        n_hints = sum(1 for r in self.rows if r.get("suggested_path"))
        self.accept_button.set_label(str(_("Accept hints (%d)")) % n_hints)
        self.accept_button.set_sensitive(n_hints > 0)

    def _drop_hints(self) -> None:
        """
        Forget the hints: they were found in another base folder.

        The new folder is searched when 'Accept hints' is pressed (or at once
        when it was chosen with the folder button), not at every key typed.
        """
        self._hints_stale = True
        for row in self.rows:
            if row["perm_denied"]:
                continue
            row["suggested_path"] = row["match"] = ""
            row["hint_text"] = str(
                _(
                    "The base media path changed: press 'Accept hints' to look "
                    "in the new folder"
                )
            )
        self._show_hints()

    def refresh_hints(self) -> None:
        """Search the current base folder again and show what was found."""
        if not self.rows:
            return
        self._find_suggestions(
            (
                build_basename_index(self.base_dir)
                if self._mediapath_text and os.path.isdir(self.base_dir)
                else None
            ),
            self,
        )
        self._hints_stale = False
        self._show_hints()

    def build_rows(self, entries: list[dict[str, Any]]) -> Gtk.ScrolledWindow:
        """
        Build one table row (media, current path, new path, hint) per record.

        :param entries: The missing-media rows.
        :returns: A scrolled window holding the table.
        """
        grid = create_table_grid()

        row_index = 0
        for entry in entries:
            # Column 0: Media description & ID (20% wider)
            m_text = "%s (%s)" % (
                entry.get("desc") or _("(unnamed)"),
                entry.get("gramps_id", ""),
            )
            media_label = TableLabel(m_text, width_chars=31, width_request=240)
            grid.attach(media_label, 0, row_index, 1, 1)

            # Column 1: Current Path (50% wider)
            curr_label = TableLabel(
                entry.get("raw_path", ""), width_chars=48, width_request=360
            )
            grid.attach(curr_label, 1, row_index, 1, 1)

            # Column 2: New Path entry (2.5x wider) with a file picker button
            path_entry = Gtk.Entry()
            path_entry.set_width_chars(70)
            path_entry.set_hexpand(True)
            path_entry.set_text("")
            browse_button = Gtk.Button()
            browse_button.set_tooltip_text(
                str(_("Choose the file for this media record"))
            )
            browse_image = Gtk.Image()
            browse_image.set_from_icon_name("document-open", Gtk.IconSize.BUTTON)
            browse_button.add(browse_image)
            path_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            path_box.pack_start(path_entry, True, True, 0)
            path_box.pack_start(browse_button, False, False, 0)
            grid.attach(path_box, 2, row_index, 1, 1)

            # Column 3: Hint label
            hint_label = TableLabel(
                entry.get("hint_text", ""), width_chars=28, width_request=220
            )
            grid.attach(hint_label, 3, row_index, 1, 1)

            if row_index == 0 and hasattr(self, "column_sizegroups"):
                self.column_sizegroups[0].add_widget(media_label)
                self.column_sizegroups[1].add_widget(curr_label)
                self.column_sizegroups[2].add_widget(path_box)
                self.column_sizegroups[3].add_widget(hint_label)

            target = {
                "entry": entry,
                "path_entry": path_entry,
                "hint_label": hint_label,
            }
            browse_button.connect("clicked", self.cb_pick_file, target)
            # Typing, accepting a hint, choosing or queueing a file all change
            # the entry; the preview follows when this row is shown.
            path_entry.connect(
                "changed", lambda *_args, row=target: self.refresh_preview(row)
            )
            self.watch_row(
                grid, [media_label, curr_label, path_box, hint_label], target
            )
            self.row_targets.append(target)
            row_index += 1

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(280)
        scrolled.set_min_content_width(1320)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.add(grid)
        return scrolled

    def preview_source(self, target: dict[str, Any]) -> tuple[str, str]:
        """
        Work out which file a row would use, and how to describe it.

        The entered path wins, then the hint's suggestion.

        :param target: The row.
        :returns: ``(full path or "", caption)``.
        """
        entry = target["entry"]
        who = "[%s] %s" % (
            entry.get("gramps_id", ""),
            entry.get("desc") or _("(unnamed)"),
        )
        text = clean_path(target["path_entry"].get_text().strip())
        if text:
            if target.get("picked") and target.get("picked_text") == text:
                full = target["picked"]
            elif is_absolute_path(text):
                full = text
            else:
                full = os.path.join(self.base_dir, text)
            if not os.path.isfile(full):
                return full, str(_("%(who)s: new path '%(path)s' is not a file")) % {
                    "who": who,
                    "path": text,
                }
            return full, str(_("%s: new path")) % who
        suggestion = entry.get("suggested_path", "")
        if suggestion:
            full = (
                suggestion
                if is_absolute_path(suggestion)
                else os.path.join(self.base_dir, suggestion)
            )
            if entry.get("match") == "content":
                return full, str(_("%s: suggested (same content)")) % who
            return full, str(_("%s: suggested (same file name)")) % who
        return "", str(_("%s: no file chosen yet")) % who

    def update_preview(self, target: dict[str, Any]) -> None:
        """
        Show the row's file with the record's reference regions outlined.

        :param target: The row.
        """
        full, caption = self.preview_source(target)
        regions = number_regions(self.regions_for(target["entry"].get("handle", "")))
        self.preview.show_file(full, caption, regions)

    def cb_accept_hints(self, _button: Gtk.Button) -> None:
        """
        Copy each suggested path into its empty "New Path" entry.

        :param _button: The button that was clicked.
        """
        if self._hints_stale:
            self.refresh_hints()
        count = 0
        for target in self.row_targets:
            sug = target["entry"].get("suggested_path", "")
            if sug and not target["path_entry"].get_text():
                # Remember the file itself, as for a chosen file: the base
                # path may still be changed before Apply.
                target["picked"] = (
                    sug if is_absolute_path(sug) else os.path.join(self.base_dir, sug)
                )
                target["picked_text"] = clean_path(sug)
                target["path_entry"].set_text(sug)
                count += 1
        OkDialog(
            str(_("Hints accepted")),
            str(
                _("Populated paths for %d media records. Review and press Apply.")
                % count
            ),
            parent=self,
        )

    def cb_pick_file(self, _button: Gtk.Button, target: dict[str, Any]) -> None:
        """
        Choose the file for one record, then fill in the other records that
        are missing a file with the same name.

        :param _button: The row's folder button.
        :param target: The row the button belongs to.
        """
        entry = target["entry"]
        missing_name = missing_file_name(entry.get("raw_path", ""))
        chooser = Gtk.FileChooserDialog(
            title=str(_("Select the file for %s"))
            % (entry.get("gramps_id") or missing_name),
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
            buttons=(
                str(_("_Cancel")),
                Gtk.ResponseType.CANCEL,
                str(_("_Open")),
                Gtk.ResponseType.OK,
            ),
        )
        chooser.set_default_size(800, 500)
        start_dir = self._last_pick_dir or self.base_dir
        if start_dir and os.path.isdir(start_dir):
            chooser.set_current_folder(start_dir)
        picked = (
            chooser.get_filename() if chooser.run() == Gtk.ResponseType.OK else None
        )
        chooser.destroy()
        if not picked:
            return
        self._last_pick_dir = os.path.dirname(picked)
        chosen = str(_("Chosen: %s")) % picked
        stored = entry.get("checksum", "")
        digest = file_checksum(picked) if stored else ""
        if digest and digest != stored:
            chosen += " " + str(
                _("(its content differs from the file this record had)")
            )
        self.set_picked_file(target, picked, chosen)
        filled = self.fill_same_name(target, picked)
        if filled:
            target["hint_label"].set_text(
                chosen
                + " "
                + ngettext(
                    "Also filled %d other record missing a file of this name.",
                    "Also filled %d other records missing a file of this name.",
                    filled,
                )
                % filled
            )

    def set_picked_file(self, target: dict[str, Any], picked: str, hint: str) -> None:
        """
        Put a chosen file into a row's New Path entry.

        A file inside the media base path is shown relative to it, as Gramps
        stores it.

        :param target: The row to fill.
        :param picked: Full path of the chosen file.
        :param hint: Text for the row's hint column.
        """
        text = to_db_path(picked, self.base_dir)
        target["picked"] = picked
        target["picked_text"] = text
        target["path_entry"].set_text(text)
        target["hint_label"].set_text(hint)

    def fill_same_name(self, source: dict[str, Any], picked: str) -> int:
        """
        Fill every other empty row missing a file of the same name.

        "The same name" is the name the source row was missing or the name of
        the chosen file: the file may have been renamed since (e.g. by
        Consolidate), and the other records still miss it under the old name.

        :param source: The row the file was chosen for.
        :param picked: Full path of the chosen file.
        :returns: How many rows were filled.
        """
        wanted = {
            os.path.normcase(os.path.basename(picked)),
            os.path.normcase(missing_file_name(source["entry"].get("raw_path", ""))),
        }
        wanted.discard("")
        source_dir = missing_file_dir(source["entry"].get("raw_path", ""))
        source_id = source["entry"].get("gramps_id") or picked
        picked_sum: str | None = None  # read only if a row has a checksum
        filled = 0
        for target in self.row_targets:
            if target is source:
                continue
            if target["path_entry"].get_text().strip():
                continue  # never overwrite a path already entered
            raw = target["entry"].get("raw_path", "")
            if os.path.normcase(missing_file_name(raw)) not in wanted:
                continue
            stored = target["entry"].get("checksum", "")
            if stored:
                if picked_sum is None:
                    picked_sum = file_checksum(picked)
                if picked_sum and picked_sum != stored:
                    # Same name, but its checksum says it is another file.
                    target["hint_label"].set_text(
                        str(
                            _(
                                "Not filled: %s has this file name but different "
                                "content"
                            )
                        )
                        % os.path.basename(picked)
                    )
                    continue
                if picked_sum:
                    self.set_picked_file(
                        target, picked, str(_("Same content as %s")) % source_id
                    )
                    filled += 1
                    continue
            if missing_file_dir(raw) == source_dir:
                hint = str(_("Same file as %s")) % source_id
            else:
                hint = (
                    str(
                        _(
                            "Same file name as %s, but it was in a different "
                            "folder: check it is the same file"
                        )
                    )
                    % source_id
                )
            self.set_picked_file(target, picked, hint)
            filled += 1
        return filled

    def cb_set_mediapath(self, *_args: Any) -> None:
        """Track a typed base path; it is saved when changes are applied.

        A folder chosen with the folder button is saved at once instead (see
        :meth:`save_mediapath`).
        """
        text = clean_path(self.path_entry.get_text())
        self._mediapath_text = text
        # Saved as None when emptied; resolved exactly as Gramps will.
        old_base = self.base_dir
        self.base_dir = expand_base_path(text or None, self.dbstate.db)
        if path_key(self.base_dir) != path_key(old_base):
            self._drop_hints()
        self.base_path_label.set_markup(
            "<b>%s</b> %s"
            % (escape_markup(_("Base media path:")), escape_markup(self.base_dir))
        )

    def cb_select_mediapath(self, *_args: Any) -> None:
        """Open a folder chooser for the base media path."""
        chooser = Gtk.FileChooserDialog(
            title=str(_("Select media directory")),
            transient_for=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            buttons=(
                str(_("_Cancel")),
                Gtk.ResponseType.CANCEL,
                str(_("_Apply")),
                Gtk.ResponseType.OK,
            ),
        )
        if hasattr(chooser, "set_default_size"):
            chooser.set_default_size(600, 400)
        current_path = self._mediapath_text or self.base_dir
        if current_path and os.path.exists(current_path):
            chooser.set_current_folder(
                current_path
                if os.path.isdir(current_path)
                else os.path.dirname(current_path)
            )
        status = chooser.run()
        selected_path = chooser.get_filename() if status == Gtk.ResponseType.OK else ""
        chooser.destroy()
        if selected_path:
            self.path_entry.set_text(selected_path)
            # The "changed" signal normally does this; call it so the label
            # and base folder are current before saving.
            self.cb_set_mediapath()
            self.save_mediapath()
            if self._hints_stale:
                self.refresh_hints()

    def save_mediapath(self) -> int:
        """
        Save the base media path now, without waiting for Apply.

        Records outside this dialog are kept pointing at their files, exactly
        as Apply does.  Nothing happens when the path did not change.

        :returns: Number of other records repointed.
        """
        if not self.dbstate or not self.dbstate.db:
            return 0
        if self._mediapath_text == self._orig_mediapath:
            return 0
        rebased = set_base_media_path(self.dbstate.db, self._mediapath_text)
        self._orig_mediapath = self._mediapath_text
        extra = base_change_summary(rebased)
        if extra:
            OkDialog(str(_("Base media path saved")), extra, parent=self)
        return rebased

    def cb_look_in_folder(self, _button: Gtk.Button) -> None:
        """
        Search a chosen folder for the missing files and fill in the rows.

        Only rows without a new path are filled, each with a file that
        exists (and, for a record with a checksum, has the same content).
        A preview says what was found and how before anything is filled in;
        nothing is saved until Apply is pressed.
        """
        open_rows = [t for t in self.row_targets if not t["path_entry"].get_text()]
        if not open_rows:
            OkDialog(
                str(_("Nothing to look for")),
                str(_("Every row already has a new path.")),
                parent=self,
            )
            return
        chooser = Gtk.FileChooserDialog(
            title=str(_("Select the folder to search for the missing files")),
            transient_for=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            buttons=(
                str(_("_Cancel")),
                Gtk.ResponseType.CANCEL,
                str(_("_Select")),
                Gtk.ResponseType.OK,
            ),
        )
        if self._last_pick_dir and os.path.isdir(self._last_pick_dir):
            chooser.set_current_folder(self._last_pick_dir)
        folder = (
            chooser.get_filename() if chooser.run() == Gtk.ResponseType.OK else None
        )
        chooser.destroy()
        if not folder:
            return
        perm, where = check_path_permission(folder)
        if perm:
            OkDialog(
                str(_("Folder not readable")),
                str(_("Cannot read '%s'.")) % (where or folder),
                parent=self,
            )
            return
        self._last_pick_dir = folder

        index = build_basename_index(folder)
        rows = [
            (
                t["entry"].get("handle", ""),
                t["entry"].get("raw_path", ""),
                t["entry"].get("checksum", ""),
            )
            for t in open_rows
        ]
        content_index = missing_content_index(
            [p for paths in index.values() for p in paths],
            [(raw, checksum) for _h, raw, checksum in rows],
            self,
        )
        results = find_in_chosen_folder(
            rows, folder, index, content_index, files_in_use(self.dbstate.db)
        )
        labels = {
            t["entry"].get("handle", ""): "[%s] %s"
            % (
                t["entry"].get("gramps_id", ""),
                t["entry"].get("desc") or _("(unnamed)"),
            )
            for t in open_rows
        }
        text, count = format_folder_search(results, folder, labels)
        if not count:
            OkDialog(str(_("No missing files found")), text, parent=self)
            return
        accept = ngettext("_Use %d file", "_Use %d files", count) % count
        if not confirm_text(self, str(_("Look in folder - preview")), text, accept):
            return
        hints = {
            "folder": _("Found in chosen folder (same folder layout)"),
            "content": _("Found in chosen folder (same content)"),
            "name": _("Found in chosen folder (same file name)"),
        }
        for target in open_rows:
            found = results.get(target["entry"].get("handle", ""), {})
            if found.get("file"):
                self.set_picked_file(target, found["file"], str(hints[found["how"]]))

    def cb_apply(self, _button: Gtk.Button) -> None:
        """
        Repoint records to the entered paths.

        A record is never pointed at a file that does not exist. If the base
        media path changed, other relative records are kept pointing at their
        files.

        :param _button: The button that was clicked.
        """
        applied = 0
        skipped: list[str] = []
        repointed: set[MediaHandle] = set()
        base = self.base_dir
        # Note where every relative record's file is before a base-path
        # change, so records outside this batch keep pointing at their files.
        base_changed = self._mediapath_text != self._orig_mediapath
        snapshot = snapshot_resolved_paths(self.dbstate.db) if base_changed else {}
        rebased = 0
        with DbTxn(_("Update Missing Media Paths"), self.dbstate.db) as trans:
            if base_changed:
                self.dbstate.db.set_mediapath(self._mediapath_text or None)
                self._orig_mediapath = self._mediapath_text
            for target in self.row_targets:
                new_path = clean_path(target["path_entry"].get_text())
                if not new_path:
                    continue
                if target.get("picked") and new_path == target.get("picked_text"):
                    # A chosen file: store it relative to the base path in
                    # force now, in case the base path was changed afterwards.
                    new_path = to_db_path(target["picked"], base)
                try:
                    media = self.dbstate.db.get_media_from_handle(
                        target["entry"].get("handle")
                    )
                except Exception:
                    media = None
                if media is None:
                    continue
                if not repoint_media(self.dbstate.db, media, new_path, trans):
                    skipped.append(new_path)  # never point at a missing file
                    continue
                repointed.add(media.get_handle())
                applied += 1

            if snapshot:
                rebased = keep_records_pointing_at_files(
                    self.dbstate.db, snapshot, trans, repointed
                )

        extra = base_change_summary(rebased)
        if applied == 0 and not skipped and not extra:
            OkDialog(
                str(_("Nothing to apply")),
                str(_("No paths entered. Press 'Accept hints' or enter paths first.")),
                parent=self,
            )
            return

        msg = str(_("Updated %d media file paths in the database.")) % applied
        if skipped:
            msg += "\n\n" + _("Skipped %(count)d (file not found):\n%(paths)s") % {
                "count": len(skipped),
                "paths": "\n".join(skipped[:10]),
            }
        if extra:
            msg += "\n\n" + extra
        note = checksums_added_note(fill_missing_checksums(self.dbstate.db, self))
        if note:
            msg += "\n\n" + note
        OkDialog(str(_("Media Paths Updated")), msg, parent=self)

    def show_dialog(self) -> None:
        """Show the dialog and run it until it is closed."""
        self.show_all()
        while True:
            resp = self.run()
            if resp in (
                Gtk.ResponseType.CLOSE,
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
            ):
                break
        self.destroy()


# ------------------------------------------------------------
#
# ConsolidateMediaLocationDialog
#
# ------------------------------------------------------------
class ConsolidateMediaLocationDialog(Gtk.Dialog):
    """Review and consolidate absolute/scattered media paths into relative media directory paths."""

    def __init__(
        self,
        title: str | None = None,
        dbstate: Any = None,
        transient_for: Gtk.Window | None = None,
    ) -> None:
        """
        Build the consolidation table; records sharing a file share one row.

        :param title: Window title (defaults to "Consolidate Media Location").
        :param dbstate: The Gramps database state.
        :param transient_for: Parent window.
        """
        dialog_title = title or str(_("Consolidate Media Location"))
        super().__init__(
            title=dialog_title,
            transient_for=transient_for,
            modal=True,
            destroy_with_parent=True,
        )
        self.dbstate = dbstate
        self.rows: list[dict[str, Any]] = []
        self.row_targets: list[dict[str, Any]] = []
        # Reference contexts do not depend on the template, so one cache serves
        # every hint recompute (template edits used to redo every backlink
        # traversal on each keystroke).
        self._ctx_cache: dict[str, dict[str, str]] = {}
        self.set_default_size(1360, 560)

        self.base_dir = (
            get_media_base_path(dbstate.db)
            if dbstate and dbstate.db
            else get_media_base_path(None)
        )

        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(6)

        info = SelectableLabel(
            label=str(
                _(
                    "Review media records with hardcoded absolute or non-standard paths. "
                    "Press 'Accept hints' to convert them to relative paths within your media directory, then press 'Apply'."
                )
            )
        )
        content.add(info)

        # Naming Template selection row
        tmpl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tmpl_label = HeaderLabel(str(_("Naming Template:")))
        tmpl_box.pack_start(tmpl_label, False, False, 0)

        self.tmpl_combo = Gtk.ComboBoxText.new_with_entry()
        self.tmpl_combo.set_hexpand(True)
        for tmpl_str, tmpl_desc in FILENAME_PRESETS:
            self.tmpl_combo.append_text(tmpl_desc)

        curr_tmpl = config.get(CONFIG_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE
        entry = self.tmpl_combo.get_child()
        if hasattr(entry, "set_text"):
            entry.set_text(curr_tmpl)
            if hasattr(entry, "connect"):
                entry.connect("activate", self.cb_template_entry_activated)

        self.tmpl_combo.connect("changed", self.cb_template_changed)
        tmpl_box.pack_start(self.tmpl_combo, True, True, 0)
        content.add(tmpl_box)

        # Naming style: Use naming standard vs Keep original filename
        naming_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        naming_label = HeaderLabel(str(_("Naming style:")))
        naming_box.pack_start(naming_label, False, False, 0)
        self.radio_use_standard = Gtk.RadioButton.new_with_label_from_widget(
            None, str(_("Use naming standard"))
        )
        self.radio_keep_original = Gtk.RadioButton.new_with_label_from_widget(
            self.radio_use_standard, str(_("Keep original filename"))
        )
        self.radio_use_standard.set_active(True)
        self.radio_use_standard.connect("toggled", self.cb_naming_style_toggled)
        self.radio_keep_original.connect("toggled", self.cb_naming_style_toggled)
        naming_box.pack_start(self.radio_use_standard, False, False, 0)
        naming_box.pack_start(self.radio_keep_original, False, False, 0)
        content.add(naming_box)

        # File operation: Move files vs Make a copy
        op_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        op_label = HeaderLabel(str(_("File operation:")))
        op_box.pack_start(op_label, False, False, 0)
        self.radio_move = Gtk.RadioButton.new_with_label_from_widget(
            None, str(_("Move files"))
        )
        self.radio_copy = Gtk.RadioButton.new_with_label_from_widget(
            self.radio_move, str(_("Make a copy"))
        )
        self.radio_move.set_active(True)
        op_box.pack_start(self.radio_move, False, False, 0)
        op_box.pack_start(self.radio_copy, False, False, 0)
        content.add(op_box)

        # Records that point at the same file become ONE row: the file is
        # moved once and every record is repointed.  (Shared files used to
        # block this dialog entirely.)
        shared_groups: dict[str, list[Any]] = {}
        for media in dbstate.db.iter_media():
            raw_path = clean_path(str(media.get_path() or ""))
            if not raw_path:
                continue
            key = path_key(full_media_path(dbstate.db, raw_path))
            shared_groups.setdefault(key, []).append(media)

        self.shared_count = 0
        for members in shared_groups.values():
            members.sort(key=lambda m: namer_rank(dbstate.db, m))
            media = members[0]  # names the file
            raw_path = str(media.get_path() or "")
            hint_val = self._compute_hint(raw_path, media)
            if not any(
                self._needs_consolidation(str(m.get_path() or ""), hint_val)
                for m in members
            ):
                continue
            desc = str(media.get_description() or "")
            if len(members) > 1:
                self.shared_count += 1
                desc = _("%(desc)s (file shared by %(count)d records)") % {
                    "desc": desc or _("(unnamed)"),
                    "count": len(members),
                }
            self.rows.append(
                {
                    "handle": str(media.get_handle() or ""),
                    "handles": [str(m.get_handle() or "") for m in members],
                    "gramps_id": ", ".join(_gid_of(m) for m in members),
                    "desc": desc,
                    "raw_path": raw_path,
                    "src_full": full_media_path(dbstate.db, raw_path),
                    "suggested_path": hint_val,
                    "hint_text": hint_val,
                    "media": media,
                }
            )

        # Kept for callers/tests that look at it; no longer blocks anything.
        self.dup_files: list[dict[str, Any]] = []
        if self.shared_count:
            info_label = SelectableLabel(
                label=ngettext(
                    "%d file is used by several media records. It is moved once "
                    "and all of its records are updated.",
                    "%d files are used by several media records. Each is moved "
                    "once and all of its records are updated.",
                    self.shared_count,
                )
                % self.shared_count,
            )
            content.add(info_label)

        n_hints = sum(1 for r in self.rows if r.get("suggested_path"))
        self.accept_button = Gtk.Button(label=str(_("Accept hints (%d)")) % n_hints)
        self.accept_button.set_sensitive(n_hints > 0)
        self.accept_button.connect("clicked", self.cb_accept_hints)
        self.add_action_widget(self.accept_button, Gtk.ResponseType.NONE)

        self.apply_button = Gtk.Button(label=str(_("Apply")))
        self.apply_button.set_sensitive(len(self.rows) > 0)
        self.apply_button.connect("clicked", self.cb_apply)
        self.add_action_widget(self.apply_button, Gtk.ResponseType.NONE)

        self.add_button(str(_("_Close")), Gtk.ResponseType.CLOSE)

        if not self.rows:
            done = SelectableLabel(
                label=str(_("All media paths are already consolidated.")), wrap=False
            )
            content.add(done)
            return

        count_label = SelectableLabel(
            label=str(_("Total unconsolidated media paths: %d") % len(self.rows)),
            wrap=False,
        )
        content.add(count_label)

        header_grid = create_table_grid(col_spacing=6, row_spacing=0)
        header_grid.set_vexpand(False)

        media_head = HeaderLabel(str(_("Media")))
        path_head = HeaderLabel(str(_("Current Path")))
        new_path_head = HeaderLabel(str(_("Consolidated Path")))
        new_path_head.set_hexpand(True)
        hint_head = HeaderLabel(str(_("Hint")))

        header_grid.attach(media_head, 0, 0, 1, 1)
        header_grid.attach(path_head, 1, 0, 1, 1)
        header_grid.attach(new_path_head, 2, 0, 1, 1)
        header_grid.attach(hint_head, 3, 0, 1, 1)
        content.add(header_grid)

        self.column_sizegroups = [
            Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(4)
        ]
        self.column_sizegroups[0].add_widget(media_head)
        self.column_sizegroups[1].add_widget(path_head)
        self.column_sizegroups[2].add_widget(new_path_head)
        self.column_sizegroups[3].add_widget(hint_head)

        content.pack_start(self.build_rows(self.rows), True, True, 0)

    def build_rows(self, entries: list[dict[str, Any]]) -> Gtk.ScrolledWindow:
        """
        Build one table row (media, current path, new path, hint) per file.

        :param entries: The consolidation rows.
        :returns: A scrolled window holding the table.
        """
        grid = create_table_grid()

        row_index = 0
        for entry in entries:
            # Column 0: Media description & ID (25% wider)
            m_text = "%s (%s)" % (
                entry.get("desc") or _("(unnamed)"),
                entry.get("gramps_id", ""),
            )
            media_label = TableLabel(m_text, width_chars=33, width_request=250)
            grid.attach(media_label, 0, row_index, 1, 1)

            # Column 1: Current Path (50% wider)
            curr_label = TableLabel(
                entry.get("raw_path", ""), width_chars=48, width_request=360
            )
            grid.attach(curr_label, 1, row_index, 1, 1)

            # Column 2: Consolidated Path entry
            path_entry = Gtk.Entry()
            path_entry.set_width_chars(50)
            path_entry.set_hexpand(True)
            path_entry.set_text("")
            grid.attach(path_entry, 2, row_index, 1, 1)

            # Column 3: Hint label
            hint_label = TableLabel(
                entry.get("hint_text", ""), width_chars=48, width_request=360
            )
            hint_label.set_hexpand(True)
            grid.attach(hint_label, 3, row_index, 1, 1)

            if row_index == 0 and hasattr(self, "column_sizegroups"):
                self.column_sizegroups[0].add_widget(media_label)
                self.column_sizegroups[1].add_widget(curr_label)
                self.column_sizegroups[2].add_widget(path_entry)
                self.column_sizegroups[3].add_widget(hint_label)

            self.row_targets.append(
                {
                    "entry": entry,
                    "path_entry": path_entry,
                    "hint_label": hint_label,
                }
            )
            row_index += 1

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(280)
        scrolled.set_min_content_width(1280)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.add(grid)
        return scrolled

    def _needs_consolidation(self, raw_path: str, hint_val: str) -> bool:
        """
        Return True when a record is not yet at its consolidated location.

        The hint is an absolute path inside the base directory, while an
        already-consolidated record stores the matching *relative* path, so the
        two are compared in database form.  (Comparing the stored path with the
        absolute hint directly listed every record, every time.)

        :param raw_path: The path stored on the media record.
        :param hint_val: The suggested absolute path from :meth:`_compute_hint`.
        :returns: ``True`` if the record should be listed.
        """
        clean_raw = clean_path(raw_path)
        if not clean_raw:
            return False
        if is_absolute_path(clean_raw):
            return True
        target = to_db_path(hint_val, self.base_dir).replace("\\", "/")
        return clean_raw.replace("\\", "/") != target

    def _get_current_template(self) -> str:
        """
        Return the naming template chosen in the combo box (or the saved one).

        :returns: The filename template.
        """
        if hasattr(self, "tmpl_combo"):
            idx = self.tmpl_combo.get_active()
            if isinstance(idx, int) and 0 <= idx < len(FILENAME_PRESETS):
                return FILENAME_PRESETS[idx][0]
            entry = self.tmpl_combo.get_child()
            if hasattr(entry, "get_text"):
                val = entry.get_text()
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return config.get(CONFIG_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE

    def _compute_hint(self, raw_path: str, media: Any = None) -> str:
        """Compute hint path: base media path plus filename (using naming standard or original filename)."""
        if hasattr(self, "radio_keep_original") and bool(
            self.radio_keep_original.get_active()
        ):
            use_std = False
        elif hasattr(self, "radio_use_standard") and bool(
            self.radio_use_standard.get_active()
        ):
            use_std = True
        else:
            use_std = True
        curr_tmpl = self._get_current_template()
        if use_std:
            std = sanitize_standard_filename(
                raw_path,
                db=self.dbstate.db if self.dbstate else None,
                media=media,
                template=curr_tmpl,
                cache=getattr(self, "_ctx_cache", None),
            )
            fname = os.path.basename(std)
        else:
            fname = os.path.basename(raw_path)

        if hasattr(self, "base_dir") and self.base_dir:
            return os.path.join(self.base_dir, fname).replace("\\", "/")
        return fname.replace("\\", "/")

    def cb_template_changed(self, combo: Gtk.ComboBoxText) -> None:
        """
        Use a preset or typed template and recompute the hints.

        :param combo: The template combo box.
        """
        idx = combo.get_active()
        if isinstance(idx, int) and 0 <= idx < len(FILENAME_PRESETS):
            tmpl_str = FILENAME_PRESETS[idx][0]
            entry = combo.get_child()
            if hasattr(entry, "set_text"):
                entry.set_text(tmpl_str)
            self.apply_template(tmpl_str)
        else:
            entry = combo.get_child()
            if hasattr(entry, "get_text"):
                val = entry.get_text()
                if isinstance(val, str) and val.strip():
                    self.apply_template(val.strip())

    def cb_template_entry_activated(self, entry: Gtk.Entry) -> None:
        """
        Apply a typed template when Enter is pressed.

        :param entry: The combo box's text entry.
        """
        tmpl_str = entry.get_text().strip()
        if tmpl_str:
            self.apply_template(tmpl_str)

    def apply_template(self, tmpl_str: str) -> None:
        """
        Save the template and recompute every row's hint.

        :param tmpl_str: The filename template.
        """
        config.set(CONFIG_TEMPLATE_KEY, tmpl_str)
        self._recompute_hints()

    def cb_naming_style_toggled(self, _button: Gtk.RadioButton) -> None:
        """
        Recompute the hints when the naming style changes.

        :param _button: The radio button that was toggled.
        """
        self._recompute_hints()

    def _recompute_hints(self) -> None:
        """Recompute suggested paths when base directory, template, or naming style changes."""
        for target in self.row_targets:
            entry = target["entry"]
            raw_path = entry.get("raw_path", "")
            media = entry.get("media")
            hint_val = self._compute_hint(raw_path, media)
            entry["suggested_path"] = hint_val
            entry["hint_text"] = hint_val
            if "hint_label" in target:
                target["hint_label"].set_text(hint_val)

        n_hints = sum(
            1 for target in self.row_targets if target["entry"].get("suggested_path")
        )
        if hasattr(self, "accept_button"):
            self.accept_button.set_label(str(_("Accept hints (%d)")) % n_hints)
            self.accept_button.set_sensitive(n_hints > 0)

    def cb_accept_hints(self, _button: Gtk.Button) -> None:
        """
        Copy each row's suggested path into its "Consolidated Path" entry.

        :param _button: The button that was clicked.
        """
        count = 0
        for target in self.row_targets:
            sug = target["entry"].get("suggested_path", "")
            if sug:
                target["path_entry"].set_text(sug)
                count += 1
        OkDialog(
            str(_("Hints accepted")),
            str(
                _(
                    "Populated consolidated paths for %d media records. Review and press Apply."
                )
                % count
            ),
            parent=self,
        )

    def cb_apply(self, _button: Gtk.Button) -> None:
        """
        Move (or copy) each row's file once and repoint all of its records.

        Rows are grouped by source file, so a shared file is handled once for
        every record that uses it.  The base media path is set in Step 2
        (Fix missing media) or in Gramps Preferences, not here.
        """
        # Safety net: rows are grouped by source file, so two rows can only
        # share one if row_targets was built by hand.
        seen_srcs: dict[str, str] = {}
        for target in self.row_targets:
            new_p = clean_path(target["path_entry"].get_text())
            if not new_p:
                continue
            src_f = path_key(target["entry"].get("src_full", ""))
            if src_f in seen_srcs:
                OkDialog(
                    str(_("Duplicate Source Files Detected")),
                    str(
                        _(
                            "Multiple records in this consolidation list share the source file:\n'%s'\n\n"
                            "Moving this file would cause subsequent moves to fail and leave dangling references.\n\n"
                            "Please use 'Fix media references' first."
                        )
                        % target["entry"].get("raw_path", "")
                    ),
                    parent=self,
                )
                return
            seen_srcs[src_f] = target["entry"].get("gramps_id", "")

        db = self.dbstate.db
        applied = 0
        files_moved = 0
        files_copied = 0
        files_reused = 0
        renamed: list[str] = []
        failures: list[str] = []
        claimed: set[str] = set()
        is_copy = hasattr(self, "radio_copy") and bool(self.radio_copy.get_active())
        base = self.base_dir

        move_log = MoveLog(base, "Consolidate")
        try:
            with DbTxn(_("Consolidate Media Locations"), db) as trans:
                for target in self.row_targets:
                    new_path = clean_path(target["path_entry"].get_text())
                    if not new_path:
                        continue
                    entry = target["entry"]
                    gid = entry.get("gramps_id", "")
                    records = []
                    for handle in entry.get("handles") or [entry.get("handle")]:
                        try:
                            found = db.get_media_from_handle(handle)
                        except Exception:
                            found = None
                        if found is not None:
                            records.append(found)
                    if not records:
                        continue

                    src_full = entry.get("src_full", "")
                    dest_full = (
                        new_path
                        if is_absolute_path(new_path)
                        else os.path.join(base, new_path)
                    )
                    if not src_full or not os.path.exists(src_full):
                        failures.append(
                            "[%s] %s: %s"
                            % (
                                gid,
                                entry.get("raw_path", ""),
                                _("source file not found"),
                            )
                        )
                        continue

                    standard_full = dest_full
                    dest_full, how = consolidation_destination(
                        dest_full, claimed, src_full
                    )
                    ok, err = relocate_media_records(
                        db, records, src_full, dest_full, base, move_log, trans, is_copy
                    )
                    if not ok:
                        failures.append(
                            "[%s] %s: %s" % (gid, entry.get("raw_path", ""), err)
                        )
                        continue
                    if how == "reuse":
                        files_reused += 1
                    elif path_key(src_full) != path_key(dest_full):
                        if is_copy:
                            files_copied += 1
                        else:
                            files_moved += 1
                    if how == "renamed":
                        renamed.append(
                            "[%s] %s -> %s"
                            % (
                                gid,
                                os.path.basename(standard_full),
                                os.path.basename(dest_full),
                            )
                        )
                    applied += len(records)
        except Exception as error:
            # The database is rolled back; put the files back to match it.
            LOG.exception("Consolidate failed: %s", error)
            OkDialog(
                str(_("Media locations not consolidated")),
                moves_failed_message(error, move_log.roll_back()),
                parent=self,
            )
            return

        if applied == 0 and not failures:
            OkDialog(
                str(_("Nothing to apply")),
                str(_("No paths entered. Press 'Accept hints' or enter paths first.")),
                parent=self,
            )
            return

        summary = str(_("Consolidated %d media file paths in the database.")) % applied
        if is_copy and files_copied > 0:
            summary += " " + str(_("Copied %d files to new locations.") % files_copied)
        elif not is_copy and files_moved > 0:
            summary += " " + str(_("Moved %d files to new locations.") % files_moved)
        if files_reused:
            summary += (
                "\n\n"
                + ngettext(
                    "%d file was already in the media folder with the same content: "
                    "its records now use that file, and the original was left in place.",
                    "%d files were already in the media folder with the same content: "
                    "their records now use those files, and the originals were left "
                    "in place.",
                    files_reused,
                )
                % files_reused
            )
        if renamed:
            summary += (
                "\n\n"
                + str(
                    _(
                        "Renamed because a different file already has the standard "
                        "name (%d) - check whether the other file is still needed:"
                    )
                )
                % len(renamed)
                + "\n"
                + "\n".join(renamed[:10])
            )
        summary += move_log_summary(move_log)

        if failures:
            summary += "\n\n" + str(_("Not changed (%d):")) % len(failures) + "\n"
            summary += "\n".join(failures[:10])
        note = checksums_added_note(fill_missing_checksums(db, self))
        if note:
            summary += "\n\n" + note
        OkDialog(
            str(_("Media Locations Consolidated")),
            summary,
            parent=self,
        )

    def show_dialog(self) -> None:
        """Show the dialog and run it until it is closed."""
        self.show_all()
        while True:
            resp = self.run()
            if resp in (
                Gtk.ResponseType.CLOSE,
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
            ):
                break
        self.destroy()


# ------------------------------------------------------------
#
# MediaFixReportDialog
#
# ------------------------------------------------------------
class MediaFixReportDialog(Gtk.Dialog):
    """Viewer dialog for the GWizard Media Fix report."""

    def __init__(
        self,
        report_text: str = "",
        dbstate: Any = None,
        title: str | None = None,
        transient_for: Gtk.Window | None = None,
    ) -> None:
        """Initialize the report viewer dialog."""
        dialog_title = title or str(_("GWizard Media Fix Report"))
        super().__init__(
            title=dialog_title,
            transient_for=transient_for,
            modal=True,
            destroy_with_parent=True,
        )
        self.dbstate = dbstate
        self.report_text = report_text
        self.set_default_size(800, 500)
        self.add_button(str(_("_Close")), Gtk.ResponseType.CLOSE)
        # Destroyed by the caller after run(); a response handler that also
        # destroyed it caused a second destroy on an already-destroyed dialog.

        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(6)

        self.base_dir = (
            get_media_base_path(dbstate.db)
            if dbstate and dbstate.db
            else get_media_base_path(None)
        )
        self.base_path_label = SelectableLabel(
            label="<b>%s</b> %s"
            % (escape_markup(_("Base media path:")), escape_markup(self.base_dir)),
            markup=True,
        )
        content.pack_start(self.base_path_label, False, False, 0)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)

        self.textview = Gtk.TextView()
        self.textview.set_editable(False)
        self.textview.set_monospace(True)
        self.textview.set_wrap_mode(Gtk.WrapMode.WORD)
        self._link_spans: list[tuple[int, int, str]] = []
        self._set_report_text_with_links()
        self.textview.connect("button-press-event", self.cb_report_link_clicked)
        scrolled.add(self.textview)

        content.pack_start(scrolled, True, True, 0)

    def _set_report_text_with_links(self) -> None:
        """Insert the report and style URLs as clickable blue links."""
        buffer = self.textview.get_buffer()
        buffer.set_text(self.report_text)
        tag = buffer.create_tag(
            "report-link",
            foreground="#0645ad",
            underline=Pango.Underline.SINGLE,
        )
        for match in re.finditer(r"https?://[^\s<>]+", self.report_text):
            start, end = match.span()
            url = match.group(0).rstrip(".,;)]")
            end = start + len(url)
            start_iter = buffer.get_iter_at_offset(start)
            end_iter = buffer.get_iter_at_offset(end)
            buffer.apply_tag(tag, start_iter, end_iter)
            self._link_spans.append((start, end, url))

    def cb_report_link_clicked(self, _widget: Gtk.TextView, event: Any) -> bool:
        """Open a report URL when the user clicks a styled link."""
        if event.button != 1:
            return False
        bx, by = self.textview.window_to_buffer_coords(
            Gtk.TextWindowType.TEXT, int(event.x), int(event.y)
        )
        iter_at_location = self.textview.get_iter_at_location(bx, by)
        if isinstance(iter_at_location, tuple):
            if not iter_at_location[0]:
                return False
            iter_at_location = iter_at_location[1]
        offset = iter_at_location.get_offset()
        for start, end, url in self._link_spans:
            if start <= offset < end:
                display_url(url, self.dbstate)
                return True
        return False


# ------------------------------------------------------------
#
# AcceptAllHintsReportDialog
#
# ------------------------------------------------------------
class AcceptAllHintsReportDialog(Gtk.Dialog):
    """Report dialog for Accept all hints using SelectableLabel for copyable text."""

    def __init__(
        self,
        report_text: str = "",
        title: str | None = None,
        transient_for: Gtk.Window | None = None,
    ) -> None:
        """
        Build the result dialog with selectable, copyable text.

        :param report_text: The report to show.
        :param title: Window title.
        :param transient_for: Parent window.
        """
        dialog_title = title or str(_("Accept All Hints Complete"))
        super().__init__(
            title=dialog_title,
            transient_for=transient_for,
            modal=True,
            destroy_with_parent=True,
        )
        self.report_text = report_text
        self.set_default_size(720, 480)
        self.add_button(str(_("_Close")), Gtk.ResponseType.CLOSE)

        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(6)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        self.report_label = SelectableLabel(
            label=report_text,
            selectable=True,
            wrap=True,
            can_focus=True,
        )
        scrolled.add(self.report_label)
        content.pack_start(scrolled, True, True, 0)

    def show_dialog(self) -> None:
        """Show the dialog and run it until it is closed."""
        self.show_all()
        while True:
            resp = self.run()
            if resp in (
                Gtk.ResponseType.CLOSE,
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
            ):
                break
        self.destroy()


def generate_media_fix_report(
    db: DbReadBase,
    progress_parent: Any = None,
    scan_limit: int | None = None,
    scan_stats: dict[str, Any] | None = None,
    check_content: bool | None = None,
) -> str:
    """
    Check every media record and its file, and return the report text.

    :param db: The database.
    :param progress_parent: Parent window for the progress meter.
    :param scan_limit: Most media files the search for unreferenced files
        reads (0 = no limit; ``None`` = the saved setting).
    :param scan_stats: Filled with that search's ``scanned``, ``limit`` and
        ``truncated`` values, so the caller can offer a full scan, and with
        ``changed_handles``: records whose file content no longer matches
        their checksum (only when *check_content*).
    :param check_content: Read every file that has a stored checksum and
        list those whose content no longer matches (``None`` = the saved
        setting).
    :returns: The report.
    """
    base_dir = get_media_base_path(db) if db else get_media_base_path(None)
    curr_tmpl = config.get(CONFIG_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE
    total = 0
    found = 0
    missing = 0
    permission_denied = 0
    absolute_paths = 0
    non_standard = 0
    in_default_path = 0
    outside_default_path = 0
    with_checksum = 0
    missing_with_checksum = 0
    if check_content is None:
        check_content = bool(config.get(CONFIG_CHECK_CONTENT_KEY))
    changed_list: list[tuple[str, str, str]] = []
    changed_handles: list[str] = []

    missing_list: list[tuple[str, str, str]] = []
    missing_evidence: dict[str, list[str]] = {}
    missing_lookup: list[tuple[str, str, str, list[str]]] = []
    perm_denied_list: list[tuple[str, str, str, str]] = []
    no_file_list: list[tuple[str, str, str]] = []
    abs_list: list[tuple[str, str, str]] = []
    non_std_list: list[tuple[str, str, str, str, str]] = []
    outside_default_list: list[tuple[str, str, str]] = []
    multi_ref_media: list[tuple[str, str, str, int, list[tuple[str, str]]]] = []
    zero_ref_media: list[tuple[str, str, str]] = []
    fixed_media: list[tuple[str, str, str]] = []

    # Detect duplicate media records pointing to the same file
    ctx_cache: dict[str, dict[str, str]] = {}
    dup_files = find_duplicate_media_references(db, ctx_cache)
    dup_media_count = sum(len(records) for records in dup_files.values())

    # Keep suggested names synchronized for duplicate file paths
    file_to_std_basename: dict[str, str] = {}

    n_media = db.get_number_of_media() if hasattr(db, "get_number_of_media") else 0
    prog = _Progress(str(_("Scanning media")), n_media, progress_parent)
    for media in db.iter_media():
        total += 1
        prog.step()
        has_checksum = bool(media_checksum(media))
        with_checksum += int(has_checksum)
        m_handle = str(media.get_handle() or "")
        m_gid = str(media.get_gramps_id() or "")
        desc = str(media.get_description() or "")

        # Inspect backlinks from database elements
        backlinks: list[tuple[str, str]] = []
        if db and hasattr(db, "find_backlink_handles") and m_handle:
            try:
                backlinks = list(db.find_backlink_handles(m_handle))
            except Exception:
                backlinks = []

        # Inspect file path(s) using media.get_path() or media.get_file_list() if available
        raw_paths = [str(media.get_path() or "")]
        ctx = resolve_media_reference_context(db, media, ctx_cache)

        first_raw = raw_paths[0] if raw_paths else ""
        if has_media_fixed_tag(db, media):
            fixed_media.append((m_gid, desc, first_raw))

        if len(backlinks) > 1:
            multi_ref_media.append((m_gid, desc, first_raw, len(backlinks), backlinks))
        elif len(backlinks) == 0:
            zero_ref_media.append((m_gid, desc, first_raw))

        for raw_path in raw_paths:
            clean_raw = clean_path(raw_path)
            # No path, or a folder instead of a file: there is no file to
            # find, rename or move, so the other checks do not apply.
            if not clean_raw or os.path.isdir(full_media_path(db, clean_raw)):
                no_file_list.append((m_gid, desc, raw_path))
                continue
            # Check default path location
            if is_in_default_path(clean_raw, base_dir):
                in_default_path += 1
            else:
                outside_default_path += 1
                outside_default_list.append((m_gid, desc, raw_path))

            # Check existence on filesystem
            try:
                full_path = media_path_full(db, clean_raw)
                norm_key = os.path.normcase(os.path.normpath(full_path))
            except Exception:
                full_path = clean_raw
                norm_key = os.path.normcase(os.path.normpath(clean_raw))

            on_disk = ""
            if os.path.exists(full_path):
                on_disk = full_path
            elif is_absolute_path(clean_raw) and os.path.exists(clean_raw):
                on_disk = clean_raw
            alt_path = (
                os.path.join(base_dir, clean_raw)
                if base_dir and not is_absolute_path(clean_raw)
                else None
            )
            if not on_disk and alt_path and os.path.exists(alt_path):
                on_disk = alt_path
            if on_disk:
                found += 1
                # An edited or replaced file no longer has its stored
                # checksum (a file that cannot be read is not reported).
                if check_content and has_checksum:
                    digest = file_checksum(on_disk)
                    if digest and digest != media_checksum(media):
                        changed_list.append((m_gid, desc, raw_path))
                        changed_handles.append(str(media.get_handle() or ""))
            else:
                perm_issue, inaccess_dir = check_path_permission(full_path)
                if not perm_issue and alt_path:
                    perm_issue, inaccess_dir = check_path_permission(alt_path)

                if perm_issue and inaccess_dir:
                    permission_denied += 1
                    perm_denied_list.append((m_gid, desc, raw_path, inaccess_dir))
                else:
                    missing += 1
                    missing_with_checksum += int(has_checksum)
                    missing_list.append((m_gid, desc, raw_path))
                    if m_gid not in missing_evidence:
                        missing_evidence[m_gid] = missing_media_evidence(db, media)
                    missing_lookup.append(
                        (m_gid, desc, raw_path, missing_evidence[m_gid])
                    )

            # Check absolute path
            if is_absolute_path(clean_raw):
                absolute_paths += 1
                abs_list.append((m_gid, desc, raw_path))

            # Check filename standards
            if raw_path:
                assoc_str = ctx.get("assoc", "")
                dirname, _base = os.path.split(raw_path)

                if norm_key in file_to_std_basename:
                    std_basename = file_to_std_basename[norm_key]
                    std_path = (
                        os.path.join(dirname, std_basename) if dirname else std_basename
                    )
                else:
                    std_path = sanitize_standard_filename(
                        raw_path,
                        db=db,
                        media=media,
                        template=curr_tmpl,
                        cache=ctx_cache,
                    )
                    file_to_std_basename[norm_key] = os.path.basename(std_path)

                # A numbered name ("..._2.jpg") is standard when the
                # standard name belongs to a different file.
                disk_path = on_disk or full_path
                if path_key(std_path) != path_key(raw_path) and not (
                    keeps_numbered_name(
                        disk_path,
                        os.path.join(
                            os.path.dirname(disk_path), os.path.basename(std_path)
                        ),
                    )
                ):
                    non_standard += 1
                    non_std_list.append((m_gid, desc, raw_path, std_path, assoc_str))

    prog.close()
    name_mismatches = find_name_mismatches(db)

    # Scan default path for unreferenced multimedia files
    # (skipped when no media base path is configured: the fallback is the user's
    # home folder, and every stray PDF/TXT there would be reported as "unreferenced")
    if scan_stats is None:
        scan_stats = {}
    base_configured = bool((db.get_mediapath() or "").strip()) if db else False
    unref_disk_files = (
        find_unreferenced_default_path_files(
            db, base_dir, max_scan_files=scan_limit, stats=scan_stats
        )
        if base_configured
        else []
    )
    scan_stopped = (
        _(
            "Scan stopped at %(limit)d media files: the media folder holds more, "
            "so this list may be incomplete. Run 'Generate report' again and "
            "choose to scan all files."
        )
        % {"limit": scan_stats.get("limit", 0)}
        if scan_stats.get("truncated")
        else ""
    )

    rule = "-" * 72
    unnamed = _("(unnamed)")

    def metric(label: str, value: Any) -> str:
        """Format one summary line, values aligned in column 29."""
        return "  %s%s" % (label.ljust(27), value)

    def heading(text: str) -> None:
        """Start a report section."""
        lines.extend([rule, text, rule])

    def field(label: str, value: Any, width: int = 0) -> str:
        """Format an indented "Label: value" line."""
        return (
            "    %s %s" % (label.ljust(width), value)
            if width
            else ("    %s %s" % (label, value))
        )

    if base_configured:
        unref_value = str(len(unref_disk_files))
    else:
        unref_value = _("n/a (no media base path set)")
    if scan_stats.get("truncated"):
        unref_value += " " + _("(scan stopped at %d files)") % scan_stats["limit"]

    lines: list[str] = [
        "=" * 72,
        _("GWIZARD MEDIA FIX REPORT"),
        "=" * 72,
        "",
        _("SUMMARY METRICS:"),
        metric(_("Total media records:"), total),
        metric(_("Files in default path:"), in_default_path),
        metric(_("Files outside default path:"), outside_default_path),
        metric(_("Files found on disk:"), found),
        metric(_("Files missing on disk:"), missing),
        metric(_("Permission denied files:"), permission_denied),
        metric(_("Records without a file:"), len(no_file_list)),
        metric(_("Absolute file paths:"), absolute_paths),
        metric(_("Non-standard filenames:"), non_standard),
        metric(_("Unreferenced path files:"), unref_value),
        metric(_("Unreferenced image tags:"), len(zero_ref_media)),
        metric(
            _("Shared media records:"),
            _("%d (info)") % len(multi_ref_media),
        ),
        metric(_("Fixed media records:"), len(fixed_media)),
        metric(_("Name mismatches:"), len(name_mismatches)),
        metric(
            _("Duplicate file references:"),
            _("%(files)d files (%(records)d media records)")
            % {"files": len(dup_files), "records": dup_media_count},
        ),
        metric(
            _("Records with checksum:"),
            _("%(with)d of %(total)d") % {"with": with_checksum, "total": total},
        ),
        metric(
            _("Content changed:"),
            (
                str(len(changed_list))
                if check_content
                else _("not checked (option in the report's Save dialog)")
            ),
        ),
        metric(
            _("Missing with checksum:"),
            _("%(with)d of %(missing)d (can be found by content)")
            % {"with": missing_with_checksum, "missing": missing},
        ),
        metric(_("Naming template:"), curr_tmpl),
        metric(_("Base media path:"), base_dir),
        "",
    ]

    if dup_files:
        heading(
            _("DUPLICATE FILE REFERENCES (%d files shared by multiple records):")
            % len(dup_files)
        )
        for records in dup_files.values():
            lines.append("  %s %s" % (_("File:"), records[0][2]))
            lines.append("    " + _("Referenced by %d media records:") % len(records))
            for gid, desc, _p, assoc_str in records:
                assoc_part = f" ({assoc_str})" if assoc_str else ""
                lines.append(f"      - [{gid}] {desc}{assoc_part}")
        lines.append("")

    if unref_disk_files or scan_stopped:
        heading(
            _(
                "UNREFERENCED FILES IN DEFAULT PATH (%d files with no database "
                "connection):"
            )
            % len(unref_disk_files)
        )
        if scan_stopped:
            lines.append("  " + scan_stopped)
            lines.append("")
        for rel_f in unref_disk_files[:100]:
            lines.append(f"  {rel_f}")
        if len(unref_disk_files) > 100:
            lines.append(
                "  " + _("... and %d more files.") % (len(unref_disk_files) - 100)
            )
        lines.append("")

    if multi_ref_media:
        heading(
            _(
                "SHARED MEDIA RECORDS - one file used from several places "
                "(%d items, informational):"
            )
            % len(multi_ref_media)
        )
        for gid, desc, path, r_count, blinks in multi_ref_media:
            type_counts: dict[str, int] = {}
            for cname, _h in blinks:
                type_counts[cname] = type_counts.get(cname, 0) + 1
            t_str = ", ".join(f"{k}: {v}" for k, v in sorted(type_counts.items()))
            lines.append(f"  [{gid}] {desc}")
            lines.append(field(_("Path:"), path, 11))
            lines.append(field(_("References:"), f"{r_count} ({t_str})", 11))
        lines.append("")

    if name_mismatches:
        heading(
            _("NAME MISMATCHES - description vs linked person (%d items):")
            % len(name_mismatches)
        )
        lines.append(
            "  "
            + str(
                _(
                    "'Fix media references' corrects probable spelling variants. "
                    "To keep a record's spelling instead, add it to the person as "
                    "an alternate name."
                )
            )
        )
        for gid, desc, in_desc, linked, kind in name_mismatches:
            lines.append(f"  [{gid}] {desc}")
            lines.append(field(_("Description says:"), in_desc, 17))
            lines.append(field(_("Linked person:"), f"{linked}  ({kind})", 17))
        lines.append("")

    heading(
        _(
            "UNREFERENCED IMAGE TAGS / MEDIA RECORDS (%d items with no data "
            "references):"
        )
        % len(zero_ref_media)
    )
    if zero_ref_media:
        lines.append(
            "  "
            + _(
                "Files of records not linked to anyone keep their names "
                '(unless the description starts "Surname, Given - ..."): '
                "link a record to a person, event or citation to give its "
                "file a standard name."
            )
        )
        lines.append("")
        for gid, desc, path in zero_ref_media:
            lines.append(f"  [{gid}] {desc or unnamed}")
            lines.append(field(_("Path:"), path))
    else:
        lines.append(
            "  "
            + _(
                "0 unreferenced image tags found. All media records have data "
                "references."
            )
        )
    lines.append("")

    if outside_default_list:
        heading(_("FILES OUTSIDE DEFAULT PATH (%d items):") % len(outside_default_list))
        for gid, desc, path in outside_default_list:
            lines.append(f"  [{gid}] {desc}")
            lines.append(field(_("Path:"), path))
        lines.append("")

    heading(
        _(
            "PERMISSION DENIED FILES (%d files inaccessible due to directory "
            "permissions):"
        )
        % len(perm_denied_list)
    )
    if perm_denied_list:
        for gid, desc, path, inaccess in perm_denied_list:
            lines.append(f"  [{gid}] {desc or unnamed}")
            lines.append(field(_("Path:"), path, 16))
            lines.append(field(_("Inaccessible at:"), inaccess, 16))
    else:
        lines.append(
            "  "
            + _(
                "0 permission errors encountered. All inspected directories are "
                "readable."
            )
        )
    lines.append("")

    if no_file_list:
        heading(_("RECORDS WITHOUT A FILE (%d items):") % len(no_file_list))
        lines.append(
            "  "
            + _(
                "These records have no file path, or the path is a folder. Edit "
                "the media record in Gramps to choose its file."
            )
        )
        lines.append("")
        for gid, desc, path in no_file_list:
            lines.append(f"  [{gid}] {desc or unnamed}")
            lines.append(
                field(
                    _("Path:"),
                    (
                        _("(none)")
                        if clean_path(path) in NO_PATH
                        else "%s (%s)" % (path, _("a folder"))
                    ),
                )
            )
        lines.append("")

    if missing_list:
        heading(_("MISSING FILES (%d items):") % len(missing_list))
        for gid, desc, path in missing_list:
            lines.append(f"  [{gid}] {desc}")
            lines.append(field(_("Path:"), path))
            for detail in missing_evidence.get(gid, []):
                lines.append(field(_("Search detail:"), evidence_text(detail)))
        lines.append("")

        # A compact, search-oriented view follows the diagnostic view.  Keep
        # the full report above for Gramps troubleshooting, but make online
        # lookup practical by grouping repeated people and shortening paths.
        lookup_people: dict[str, list[tuple[str, str, list[str]]]] = {}
        for gid, desc, path, details in missing_lookup:
            people = sorted(
                {
                    detail.split(": ", 1)[1]
                    for detail in details
                    if detail.startswith("Individual: ")
                }
            ) or [_("Unidentified individual")]
            for person in people:
                entry = (os.path.basename(path), desc or unnamed, details)
                if entry not in lookup_people.setdefault(person, []):
                    lookup_people[person].append(entry)

        heading(
            _("MISSING MEDIA LOOKUP SHEET (%d items, grouped by individual):")
            % len(missing_lookup)
        )
        for person, entries in sorted(lookup_people.items()):
            lines.append("  %s %s" % (_("INDIVIDUAL:"), person))
            for index, (filename, description, details) in enumerate(entries, 1):
                source = next(
                    (
                        detail.split(": ", 1)[1]
                        for detail in details
                        if detail.startswith("Source: ")
                    ),
                    description,
                )
                page = next(
                    (
                        detail.split(": ", 1)[1]
                        for detail in details
                        if detail.startswith("Page/detail: ")
                    ),
                    "",
                )
                note = next(
                    (
                        detail.split(": ", 1)[1]
                        for detail in details
                        if detail.startswith("Citation note: ")
                    ),
                    "",
                )
                event_date = next(
                    (
                        detail.split(": ", 1)[1]
                        for detail in details
                        if detail.startswith("Event date: ")
                    ),
                    "",
                )
                search_terms = " ".join(
                    re.sub(r"\s*\[[A-Z]+\d+\]", "", part)
                    for part in (person, source, event_date, page)
                    if part
                )
                lines.append(f"    {index}. {source}")
                lines.append(field(_("File:"), filename, 15))
                lines.append(field(_("Search terms:"), search_terms, 15))
                if page:
                    lines.append(field(_("Lookup keys:"), page, 15))
                if note:
                    lines.append(field(_("Citation note:"), note, 15))
            lines.append("")

    if changed_list:
        heading(
            _("CONTENT CHANGED SINCE CHECKSUM (%d items, informational):")
            % len(changed_list)
        )
        lines.append(
            "  "
            + _(
                "These files no longer match the checksum stored on their record: "
                "they were edited (e.g. rotated or re-saved) or replaced. If the "
                "change was intended, you are offered to store the new checksums "
                "after closing this report."
            )
        )
        lines.append("")
        for gid, desc, path in changed_list:
            lines.append(f"  [{gid}] {desc}")
            lines.append(field(_("Path:"), path))
        lines.append("")

    if abs_list:
        heading(_("ABSOLUTE PATHS (%d items):") % len(abs_list))
        for gid, desc, path in abs_list:
            lines.append(f"  [{gid}] {desc}")
            lines.append(field(_("Path:"), path))
        lines.append("")

    if non_std_list:
        heading(_("NON-STANDARD FILENAMES (%d items):") % len(non_std_list))
        for gid, desc, path, std_p, assoc_str in non_std_list:
            lines.append(f"  [{gid}] {desc}")
            if assoc_str:
                lines.append(field(_("Association:"), assoc_str, 12))
            lines.append(field(_("Current:"), path, 12))
            lines.append(field(_("Standard:"), std_p, 12))
        lines.append("")

    scan_stats["changed_handles"] = changed_handles
    return "\n".join(lines)


# ------------------------------------------------------------
#
# GWizardMediaFix Window Controller
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# GWizardMediaFixOptions
#
# ------------------------------------------------------------
class GWizardMediaFixOptions(tool.ToolOptions):
    """Tool options for GWizard Media Fix."""

    def __init__(self, name: str, person_id: str | None = None) -> None:
        """
        Set up the tool options.

        :param name: The tool's name.
        :param person_id: The active person's Gramps ID, if any.
        """
        super().__init__(name, person_id)


def _basepath_module() -> Any:
    """
    Return gwizard_mediafix_basepath (imported when first needed: it
    imports this module).
    """
    try:
        from . import gwizard_mediafix_basepath
    except (ImportError, ValueError):
        # Loaded as a top-level module (Gramps' plugin loader): it adds the
        # tool folder to sys.path only while importing, and removes it again
        # afterwards, so a plain import of the sibling module now fails.
        # Put the folder back just long enough to import it.
        _tool_dir = os.path.dirname(os.path.abspath(__file__))
        _inserted = _tool_dir not in sys.path
        if _inserted:
            sys.path.insert(0, _tool_dir)
        try:
            import gwizard_mediafix_basepath  # type: ignore[import-not-found,no-redef]
        finally:
            if _inserted:
                sys.path.remove(_tool_dir)
    return gwizard_mediafix_basepath


# ------------------------------------------------------------
#
# GWizardMediaFix
#
# ------------------------------------------------------------
class GWizardMediaFix(tool.Tool, ManagedWindow):
    """Top-level GWizard Media Fix tool window."""

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """
        Open the GWizard Media Fix window.

        :param dbstate: The Gramps database state.
        :param user: The Gramps user object (gives the UI state).
        :param options_class: The tool's options class.
        :param name: The tool's name.
        :param callback: Unused; part of the Gramps tool interface.
        """
        uistate = user.uistate
        tool.Tool.__init__(self, dbstate, options_class, name)
        ManagedWindow.__init__(self, uistate, [], self.__class__, modal=True)
        self.dbstate = dbstate
        self.report_path: str | None = None
        # Without a base media path there is no folder to fix files into;
        # offer to set one first (the tool opens either way).
        _basepath_module().ensure_base_media_path_for(
            uistate, dbstate, str(_("GWizard Media Fix"))
        )
        # GWizard tags are created when first applied; opening the tool no
        # longer writes to the tree (it used to add an undo entry).
        self._build_window(uistate)
        self.show()

    def _build_window(self, uistate: Any) -> None:
        """
        Build the main window with one button per step.

        :param uistate: The Gramps UI state.
        """
        dialog = Gtk.Dialog(
            title=str(_("GWizard Media Fix")),
            transient_for=uistate.window,
            modal=True,
            destroy_with_parent=True,
        )
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)

        desc = SelectableLabel(
            label=str(
                _(
                    "Comprehensive utility to inspect media files across your database, find missing files, "
                    "consolidate storage locations into relative paths, and enforce standardized filename formats."
                )
            )
        )
        content.add(desc)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.pack_start(vbox, True, True, 0)

        specs = [
            ("generate", str(_("Generate report"))),
            ("find_missing", str(_("Find missing media"))),
            ("fix_references", str(_("Fix media references"))),
            ("consolidate_location", str(_("Consolidate media location"))),
            ("undo_moves", str(_("Undo last file moves"))),
        ]

        self.buttons: dict[str, Gtk.Button] = {}
        for key, label in specs:
            button = Gtk.Button(label=label)
            button.set_hexpand(True)
            button.connect("clicked", self.cb_button, key)
            vbox.pack_start(button, False, False, 0)
            self.buttons[key] = button

        # Action area buttons (Accept all hints placed to the left of Close)
        auto_all_btn = Gtk.Button(label=str(_("Accept all hints")))
        auto_all_btn.connect("clicked", self.cb_button, "auto_all")
        dialog.add_action_widget(auto_all_btn, Gtk.ResponseType.NONE)
        self.buttons["auto_all"] = auto_all_btn

        dialog.add_button(str(_("_Close")), Gtk.ResponseType.CLOSE)
        dialog.connect("response", self.cb_close)

        self.set_window(dialog, None, str(_("GWizard Media Fix")))
        self.setup_configs("interface.gwizardmediafix", 440, 330)
        dialog.show_all()

    def cb_close(self, dialog: Gtk.Dialog, response: int) -> None:
        """
        Close the tool window when Close (or the window's X / Escape) is used.

        GTK also emits a response for the "Accept all hints" button, because
        it sits in the action area; that response must not close the tool.

        :param dialog: The dialog.
        :param response: The response id.
        """
        if response in (Gtk.ResponseType.CLOSE, Gtk.ResponseType.DELETE_EVENT):
            self.close()

    def cb_generate_report(self) -> None:
        """Prompt file chooser for GWizardMediaFixReport.txt and write generated report."""
        chooser = Gtk.FileChooserDialog(
            title=str(_("Save Media Fix Report")),
            transient_for=self.window,
            action=Gtk.FileChooserAction.SAVE,
        )
        chooser.set_default_size(600, 400)
        chooser.add_buttons(
            str(_("_Cancel")),
            Gtk.ResponseType.CANCEL,
            str(_("_Save")),
            Gtk.ResponseType.OK,
        )
        chooser.set_current_name("GWizardMediaFixReport.txt")
        chooser.set_do_overwrite_confirmation(True)
        content_box = Gtk.CheckButton(
            label=str(_("Check file contents against stored checksums (slower)"))
        )
        content_box.set_tooltip_text(
            str(
                _(
                    "Reads every media file that has a checksum and lists the "
                    "ones that were edited or replaced since, then offers to "
                    "store their new checksums."
                )
            )
        )
        content_box.set_active(bool(config.get(CONFIG_CHECK_CONTENT_KEY)))
        chooser.set_extra_widget(content_box)

        # Start in the same folder the Export assistant uses (the last
        # folder exported to or saved a report in), so the report lands
        # beside the .ged exports and the choice persists across sessions.
        base_dir = config.get("paths.recent-export-dir")
        if not (base_dir and os.path.isdir(base_dir)) and self.report_path:
            base_dir = os.path.dirname(self.report_path)
        if not (base_dir and os.path.isdir(base_dir)):
            base_dir = (
                get_media_base_path(self.dbstate.db)
                if self.dbstate and self.dbstate.db
                else get_media_base_path(None)
            )
        if not (base_dir and os.path.isdir(base_dir)):
            base_dir = USER_HOME
        chooser.set_current_folder(base_dir)

        status = chooser.run()
        target_path = chooser.get_filename() if status == Gtk.ResponseType.OK else None
        chooser.destroy()

        if not target_path:
            return

        config.set("paths.recent-export-dir", os.path.dirname(target_path))
        check_content = bool(content_box.get_active())
        config.set(CONFIG_CHECK_CONTENT_KEY, check_content)

        stats: dict[str, Any] = {}
        report_text = generate_media_fix_report(
            self.dbstate.db, self.window, scan_stats=stats, check_content=check_content
        )
        if stats.get("truncated"):
            choice = ask_full_scan(self.window, stats["limit"])
            if choice == "always":
                config.set(CONFIG_SCAN_LIMIT_KEY, 0)
            if choice:
                stats = {}
                report_text = generate_media_fix_report(
                    self.dbstate.db,
                    self.window,
                    scan_limit=0,
                    scan_stats=stats,
                    check_content=check_content,
                )
        try:
            with open(target_path, "w", encoding="utf-8") as handle:
                handle.write(report_text)
            self.report_path = target_path
            self.cb_view_report()
        except OSError as err:
            LOG.error("Failed to write report: %s", err)
            OkDialog(
                str(_("Report Not Written")),
                str(_("Could not write %(path)s: %(err)s"))
                % {"path": target_path, "err": err},
                parent=self.window,
            )
        else:
            self.offer_checksum_update(stats.get("changed_handles") or [])

    def offer_checksum_update(self, handles: list[MediaHandle]) -> int:
        """
        Offer to store the new checksums of files whose content changed.

        Asked after the report has been read, since it lists those files.

        :param handles: Media handles from the report's content check.
        :returns: Number of checksums updated.
        """
        if not handles:
            return 0
        confirm = QuestionDialog2(
            str(_("Update changed checksums")),
            ngettext(
                "%d media file no longer matches its stored checksum (see "
                "'Content changed since checksum' in the report).",
                "%d media files no longer match their stored checksums (see "
                "'Content changed since checksum' in the report).",
                len(handles),
            )
            % len(handles)
            + "\n\n"
            + _(
                "If the files were edited on purpose (e.g. rotated or re-saved), "
                "store their new checksums. If a file was replaced by mistake, "
                "keep the old checksum so the original can still be found. This "
                "can be undone with Edit > Undo."
            ),
            str(_("_Update checksums")),
            str(_("_Keep old checksums")),
            parent=self.window,
        )
        if not confirm.run():
            return 0
        updated = update_changed_checksums(self.dbstate.db, handles, self.window)
        OkDialog(
            str(_("Checksums updated")),
            ngettext(
                "Updated the checksum of %d media record.",
                "Updated the checksums of %d media records.",
                updated,
            )
            % updated,
            parent=self.window,
        )
        return updated

    def cb_view_report(self) -> None:
        """Open generated report in viewer dialog."""
        if not self.report_path or not os.path.exists(self.report_path):
            return

        try:
            with open(self.report_path, "r", encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            return

        dialog = MediaFixReportDialog(
            report_text=text,
            dbstate=self.dbstate,
            transient_for=self.window,
        )
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def cb_button(self, button: Gtk.Button, key: str) -> None:
        """
        Run the step behind a main-window button.

        :param button: The button that was clicked.
        :param key: The step's key, e.g. ``"find_missing"``.
        """
        if key == "generate":
            self.cb_generate_report()
        elif key == "find_missing":
            dlg = FindMissingMediaDialog(
                title=str(_("Find Missing Media")),
                dbstate=self.dbstate,
                transient_for=self.window,
                uistate=getattr(self, "uistate", None),
            )
            dlg.show_dialog()
        elif key == "fix_references":
            dlg = FixMediaReferencesDialog(
                title=str(_("Fix Media References")),
                dbstate=self.dbstate,
                transient_for=self.window,
                uistate=getattr(self, "uistate", None),
            )
            dlg.show_dialog()
        elif key == "consolidate_location":
            # Shared files are moved as a group inside the dialog, so they no
            # longer block it.
            dlg = ConsolidateMediaLocationDialog(
                title=str(_("Consolidate Media Location")),
                dbstate=self.dbstate,
                transient_for=self.window,
            )
            dlg.show_dialog()
        elif key == "auto_all":
            self.cb_auto_all()
        elif key == "undo_moves":
            self.cb_undo_moves()

    def _auto_find_missing(
        self, db: DbWriteBase
    ) -> tuple[int, list[tuple[str, str, str]], list[tuple[str, str, str, str]]]:
        """Auto find missing media files in the default media base path.

        :returns: (resolved_count, unresolved_missing_list, perm_denied_list)
        """
        base_dir = get_media_base_path(db) if db else ""
        resolved_count = 0
        unresolved: list[tuple[str, str, str]] = []
        perm_denied: list[tuple[str, str, str, str]] = []

        # Pass 1: work out every match without changing anything (the same
        # matching as the preview), so that a file wanted by several
        # different records is held back.
        matches: list[tuple[Any, str, str, str, str]] = []  # media,gid,desc,raw,rel
        for media, clean_raw, match in match_missing_media(
            db, base_dir, getattr(self, "window", None)
        ):
            m_gid = str(media.get_gramps_id() or "")
            desc = str(media.get_description() or "")
            raw_path = str(media.get_path() or "")
            if match["path"]:
                matches.append((media, m_gid, desc, raw_path, match["path"]))
                continue
            try:
                full_path = media_path_full(db, clean_raw)
            except Exception:
                full_path = clean_raw
            perm_issue, inaccess_dir = check_path_permission(full_path)
            if not perm_issue and is_absolute_path(clean_raw):
                perm_issue, inaccess_dir = check_path_permission(clean_raw)
            if perm_issue and inaccess_dir:
                perm_denied.append((m_gid, desc, raw_path, inaccess_dir))
            else:
                unresolved.append((m_gid, desc, raw_path))

        # Pass 2: repoint the matches and store each file's checksum.
        with DbTxn(_("Auto Find Missing Media"), db) as trans:
            for media, m_gid, desc, raw_path, found_rel in matches:
                if repoint_media(db, media, found_rel, trans):
                    resolved_count += 1
                else:
                    unresolved.append((m_gid, desc, raw_path))

        return resolved_count, unresolved, perm_denied

    def _auto_store_checksums(self, db: DbWriteBase) -> int:
        """
        Store a checksum on every record whose file is readable but has none.

        :returns: Number of records given a checksum.
        """
        # The same pass the steps run after their Apply.
        return fill_missing_checksums(db, getattr(self, "window", None))

    def _auto_fix_references(self, db: DbWriteBase) -> tuple[int, int, list[str]]:
        """Merge duplicate records and delete empty unreferenced ones.

        Uses the same functions as Fix media references, with its suggested
        actions: merge every duplicate group, delete an unreferenced record
        only when it carries nothing worth keeping.

        :returns: (merged_count, deleted_count, errors)
        """
        merged_count = 0
        deleted_count = 0
        errors: list[str] = []
        for group in find_duplicate_media_groups(db):
            if group.get("type", "duplicate") == "unreferenced":
                keeper = group["keeper"]
                if not is_bare_media(keeper["media"], db):
                    errors.append(
                        "[%s] %s"
                        % (
                            keeper.get("gramps_id", ""),
                            _(
                                "unreferenced, but has notes, attributes, tags or "
                                "a date - kept; review manually"
                            ),
                        )
                    )
                    continue
                try:
                    deleted_count += int(delete_unreferenced(db, keeper["handle"]))
                except Exception as err:
                    LOG.exception("Auto remove unreferenced media failed: %s", err)
                    errors.append(str(err))
            else:
                merged, merge_errors = merge_into_keeper(self.dbstate, group)
                merged_count += merged
                errors.extend(merge_errors)
        return merged_count, deleted_count, errors

    def _auto_consolidate_location(
        self, db: DbWriteBase
    ) -> tuple[int, list[tuple[str, str, str]]]:
        """Auto consolidate media file locations and apply standard filenames.

        Uses :func:`plan_consolidation_moves`, the same planner as the
        preview: a shared file is moved once and all of its records are
        repointed.

        :returns: (files_moved_or_renamed, not_consolidated)
        """
        base_dir = get_media_base_path(db) if db else ""
        if not base_dir:
            return 0, []
        if not (db.get_mediapath() or "").strip():
            # Without an explicit base path the fallback is the user's home
            # folder; never dump every media file there unattended.  The
            # summary explains why this step was skipped.
            return 0, []

        curr_tmpl = config.get(CONFIG_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE
        consolidated_count = 0
        unconsolidated: list[tuple[str, str, str]] = []

        # Shared files are moved once with all their records.  Same planner
        # as the preview.
        moves = plan_consolidation_moves(db, base_dir, curr_tmpl)

        move_log = MoveLog(base_dir, "Accept all hints")
        try:
            with DbTxn(_("Auto Consolidate Media Locations"), db) as trans:
                for move in moves:
                    ok, err = relocate_media_records(
                        db,
                        move["media"],
                        move["src_full"],
                        move["dest_full"],
                        base_dir,
                        move_log,
                        trans,
                    )
                    if not ok:
                        unconsolidated.append(
                            (move["gids"], "", "%s (%s)" % (move["raw"], err))
                        )
                        continue
                    consolidated_count += 1
        except Exception as error:
            # The database is rolled back; put the files back to match it.
            LOG.exception("Auto consolidate failed: %s", error)
            self.last_consolidate_error = moves_failed_message(
                error, move_log.roll_back()
            )
            return 0, []

        unconsolidated += [
            (
                gid,
                desc,
                (
                    _("(no file path)")
                    if raw in NO_PATH
                    else "%s (%s)" % (raw, _("a folder, not a file"))
                ),
            )
            for gid, desc, raw in media_on_folders(db)
        ]
        self.last_move_log_note = move_log_summary(move_log)
        self.last_consolidate_reused = sum(1 for m in moves if m["reuse"])
        self.last_consolidate_renamed = [
            "[%s] %s -> %s"
            % (
                m["gids"],
                os.path.basename(m["standard_full"]),
                os.path.basename(m["dest_full"]),
            )
            for m in moves
            if m["renamed"]
        ]
        return consolidated_count, unconsolidated

    def cb_undo_moves(self) -> None:
        """
        Reverse the most recent logged run of file moves, after confirmation.

        Files are moved back and records repointed; anything changed since the
        run is left alone and listed.
        """
        db = self.dbstate.db
        log_path = os.path.join(get_media_base_path(db), MOVE_LOG_NAME)
        run = last_logged_run(read_move_log(log_path), db)
        if not run:
            OkDialog(
                str(_("No file moves to undo")),
                str(_("No logged file moves of this family tree were found in %s."))
                % log_path,
                parent=self.window,
            )
            return
        n_files = len(
            {r["new_full"] for r in run if r.get("action") in ("move", "copy")}
        )
        confirm = QuestionDialog2(
            str(_("Undo last file moves")),
            _(
                "Reverse the file operations from %(time)s?\n\n"
                "Files moved: %(files)d (moved back; copies are kept)\n"
                "Media records: %(records)d (repointed)\n\n"
                "Records changed since then are left alone."
            )
            % {"time": run[0].get("time", ""), "files": n_files, "records": len(run)},
            str(_("_Undo moves")),
            str(_("_Cancel")),
            parent=self.window,
        )
        if not confirm.run():
            return
        try:
            files_back, records_back, problems = undo_logged_run(db, log_path)
        except Exception as error:
            LOG.exception("Undo of file moves failed: %s", error)
            OkDialog(
                str(_("File moves not undone")),
                str(_("Something went wrong, so the run was not undone: %s"))
                % (error,),
                parent=self.window,
            )
            return
        msg = _("Files moved back: %(files)d\nMedia records repointed: %(records)d") % {
            "files": files_back,
            "records": records_back,
        }
        if problems:
            msg += "\n\n" + str(_("Needs review (%d):")) % len(problems)
            msg += "\n" + "\n".join(problems[:15])
        OkDialog(str(_("File moves undone")), msg, parent=self.window)

    def ask_for_base_path(self, db: DbWriteBase) -> bool:
        """
        Offer to set the base media path when none is set.

        Without one, Consolidate has no folder to move files into (a fresh
        import starts with none).  Choosing a folder saves it to the tree
        exactly as Find missing media's folder button does.

        :param db: The database.
        :returns: Whether a base media path was set.
        """
        return bool(
            _basepath_module().ask_for_base_path(
                db,
                self.window,
                str(
                    _(
                        "No base media path is set for this family tree, so "
                        "'Consolidate media location' has no folder to move and "
                        "rename the files into.\n\n"
                        "Choose the folder now? It is saved to this family tree "
                        "(the same setting as Edit > Preferences > Family Tree > "
                        "Base media path). If you continue without one, every "
                        "other fix still runs and consolidation is skipped."
                    )
                ),
            )
        )

    def cb_auto_all(self) -> None:
        """Preview, then run, the default fixes across all media fix layers."""
        db = self.dbstate.db
        if not (db.get_mediapath() or "").strip() and db.get_number_of_media():
            self.ask_for_base_path(db)
        base_dir = get_media_base_path(db) if db else ""
        base_set = bool((db.get_mediapath() or "").strip())

        plan_progress = _Progress(str(_("Planning fixes")), 1, self.window)
        try:
            plan = build_accept_all_plan(db, base_dir, base_set, self.window)
        finally:
            plan_progress.close()

        if not plan_has_changes(plan):
            OkDialog(
                str(_("Nothing to change automatically")),
                format_plan(plan),
                parent=self.window,
            )
            return
        if not confirm_plan(self.window, format_plan(plan)):
            return

        missing_count = merged_count = deleted_count = renamed_count = 0
        consolidated_count = checksum_count = notes_count = 0
        ref_errors: list[str] = []
        unconsolidated: list[tuple[str, str, str]] = []
        self.last_move_log_note = ""
        self.last_consolidate_reused = 0
        self.last_consolidate_renamed = []
        self.last_consolidate_error = ""
        stopped = ""
        step = ""
        prog = _Progress(str(_("Applying fixes")), 6, self.window)
        try:
            step = str(_("Find missing media"))
            missing_count, _unused_missing, _unused_denied = self._auto_find_missing(db)
            prog.step()

            # Must run before consolidation.
            step = str(_("Fix media references"))
            merged_count, deleted_count, ref_errors = self._auto_fix_references(db)
            prog.step()

            # Misspelled names, before consolidation names the files.
            # Uses the same code as Fix media references.
            for group in find_name_fix_groups(db):
                try:
                    renamed_count += int(apply_name_fix(db, group))
                except Exception as err:
                    LOG.exception("Auto name fix failed: %s", err)
                    ref_errors.append("[%s] %s" % (group["keeper"]["gramps_id"], err))
            prog.step()

            step = str(_("Consolidate media location"))
            consolidated_count, unconsolidated = self._auto_consolidate_location(db)
            prog.step()

            # So files renamed later can still be found.
            step = str(_("Store checksums"))
            checksum_count = self._auto_store_checksums(db)
            prog.step()

            # Leftover import notes, now that files are found and moved
            try:
                notes_count = remove_import_notes(db, find_stale_import_notes(db))
            except Exception as err:
                LOG.exception("Auto import-note cleanup failed: %s", err)
                ref_errors.append(str(err))
            prog.step()
        except Exception as err:
            # Each step saves its own changes, so the earlier ones stand.
            LOG.exception("Accept all hints stopped at '%s': %s", step, err)
            stopped = str(
                _(
                    "  • Stopped at '%(step)s': %(error)s. The steps after it "
                    "were not run; what was done before is listed above. The "
                    "details are in the Gramps log."
                )
            ) % {"step": step, "error": err}
        finally:
            prog.close()

        # Final rescan: current state only, each file listed once with its real reason
        unresolved_missing, perm_denied = scan_unreadable_media(db)

        if base_set:
            # Files that were already there count separately: nothing moved.
            moved = consolidated_count - self.last_consolidate_reused
            consolidate_line = ngettext(
                "  • Consolidate media location: %(count)d file moved or renamed "
                "in '%(folder)s'.",
                "  • Consolidate media location: %(count)d files moved or renamed "
                "in '%(folder)s'.",
                moved,
            ) % {"count": moved, "folder": base_dir}
            if self.last_consolidate_reused:
                consolidate_line += (
                    " "
                    + ngettext(
                        "%d more was already there with the same content, so its "
                        "records now use that file; the original was left in place.",
                        "%d more were already there with the same content, so their "
                        "records now use those files; the originals were left in "
                        "place.",
                        self.last_consolidate_reused,
                    )
                    % self.last_consolidate_reused
                )
        else:
            consolidate_line = (
                str(_("  • Consolidate media location: skipped."))
                + "\n    "
                + str(NO_BASE_PATH_REASON)
            )

        lines = [
            str(_("AUTOMATED CHANGES PERFORMED:")),
            ngettext(
                "  • Find missing media: %d missing path found in media directory "
                "and updated.",
                "  • Find missing media: %d missing paths found in media directory "
                "and updated.",
                missing_count,
            )
            % missing_count,
            _(
                "  • Fix media references: duplicate records merged: %(merged)d; "
                "unreferenced image tags deleted: %(deleted)d; names corrected: "
                "%(names)d; leftover import notes deleted: %(notes)d."
            )
            % {
                "merged": merged_count,
                "deleted": deleted_count,
                "names": renamed_count,
                "notes": notes_count,
            },
            consolidate_line,
            ngettext(
                "  • Checksums: %d record given a checksum.",
                "  • Checksums: %d records given a checksum.",
                checksum_count,
            )
            % checksum_count,
            "",
        ]
        if self.last_move_log_note:
            lines += [self.last_move_log_note.strip(), ""]

        manual_items: list[str] = [stopped] if stopped else []
        if unresolved_missing:
            manual_items.append(
                _(
                    "  • Missing files on disk (%(count)d): not found on disk. Locate "
                    "them with 'Find missing media' (searches '%(folder)s'):"
                )
                % {"count": len(unresolved_missing), "folder": base_dir}
            )
            for gid, desc, path in unresolved_missing[:5]:
                manual_items.append(f"      - [{gid}] {desc or _('(unnamed)')}: {path}")
            if len(unresolved_missing) > 5:
                manual_items.append(
                    ngettext(
                        "      - ... and %d more missing file",
                        "      - ... and %d more missing files",
                        len(unresolved_missing) - 5,
                    )
                    % (len(unresolved_missing) - 5)
                )

        if perm_denied:
            manual_items.append(
                str(
                    _(
                        "  • Permission denied files (%d): exist but cannot be read (often another Windows user profile). Copy them into a folder you own, set it as the base media path, then run this again:"
                    )
                )
                % len(perm_denied)
            )
            for gid, desc, path, inaccess in perm_denied[:5]:
                manual_items.append(
                    "      - [%s] %s (%s)" % (gid, path, _("blocked at: %s") % inaccess)
                )
            if len(perm_denied) > 5:
                manual_items.append(
                    ngettext(
                        "      - ... and %d more inaccessible file",
                        "      - ... and %d more inaccessible files",
                        len(perm_denied) - 5,
                    )
                    % (len(perm_denied) - 5)
                )

        if ref_errors:
            manual_items.append(
                str(_("  • Reference items needing review (%d):") % len(ref_errors))
            )
            for ref_error in ref_errors[:5]:
                manual_items.append(f"      - {ref_error}")

        if self.last_consolidate_error:
            manual_items.append(
                "  • "
                + str(_("Consolidate media location stopped."))
                + " "
                + self.last_consolidate_error
            )

        if unconsolidated:
            manual_items.append(
                str(_("  • Unconsolidated paths (%d): could not be relocated:"))
                % len(unconsolidated)
            )
            for gid, desc, path in unconsolidated[:5]:
                manual_items.append(f"      - [{gid}] {path}")
            if len(unconsolidated) > 5:
                manual_items.append(
                    ngettext(
                        "      - ... and %d more unconsolidated path",
                        "      - ... and %d more unconsolidated paths",
                        len(unconsolidated) - 5,
                    )
                    % (len(unconsolidated) - 5)
                )

        if self.last_consolidate_renamed:
            manual_items.append(
                str(
                    _(
                        "  • Renamed because a different file already has the "
                        "standard name (%d) - check whether the other file is still "
                        "needed:"
                    )
                )
                % len(self.last_consolidate_renamed)
            )
            for line in self.last_consolidate_renamed[:5]:
                manual_items.append("      - " + line)

        if not base_set and db.get_number_of_media():
            # Nothing was moved or renamed, so the media are not "fully
            # resolved" even when every other fix succeeded.
            manual_items.append(
                str(
                    _(
                        "  • Consolidate media location was skipped: set a base "
                        "media path (see above), then run 'Accept all hints' again "
                        "to move and rename the files."
                    )
                )
            )

        if manual_items:
            lines.append(str(_("CHANGES REQUIRING HUMAN INTERVENTION:")))
            lines.extend(manual_items)
        else:
            lines.append(
                str(
                    _(
                        "No human intervention required. All media files and references are fully resolved."
                    )
                )
            )

        stale_notes = find_stale_import_notes(db)
        if stale_notes:
            lines.append("")
            lines.append(
                ngettext(
                    "OPTIONAL CLEANUP: %d stale import note can be removed with "
                    "'Fix media references'.",
                    "OPTIONAL CLEANUP: %d stale import notes can be removed with "
                    "'Fix media references'.",
                    len(stale_notes),
                )
                % len(stale_notes)
            )

        dlg = AcceptAllHintsReportDialog(
            report_text="\n".join(lines),
            title=str(_("Accept All Hints Complete")),
            transient_for=self.window,
        )
        dlg.show_dialog()
