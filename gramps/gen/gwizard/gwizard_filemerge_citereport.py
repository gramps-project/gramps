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
Reports of the GWizard Multi-Archive Citation Scan.

Wanted list
-----------
``wanted_files`` lists every image in the Family Tree whose file is
missing (people's, events', families' and sources' images too, not only
citations'), with the folder it was in, its description and the people it
is for. ``write_wanted_list`` saves it as text grouped by that folder (to
send to whoever shared the tree, who may still have the files) or as CSV.

Progress
--------
``snapshot`` counts the state of the citations (gaps, work, images, record
identifiers, images the scan attached by source). One snapshot is kept as
the baseline (``BaselineStore``); ``progress_lines`` compares the baseline
with now.

No GTK.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import csv
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale, USER_DATA
from gramps.gen.gwizard.gwizard_filemerge_citationscan import (
    CitationItem,
    citation_people,
    media_file_missing,
    work_band,
)
from gramps.gen.gwizard.gwizard_filemerge_citeids import (
    GAP_BARE,
    GAP_DANGLING,
    GAP_NONE,
    GAP_THIN,
    file_folder,
    file_name,
    gap_text,
)
from gramps.gen.types import CitationHandle, MediaHandle, PrimaryObjectHandle
from gramps.gen.utils.file import media_path

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


# ------------------------------------------------------------
#
# Wanted list
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# WantedFile
#
# ------------------------------------------------------------
@dataclass
class WantedFile:
    """An image whose file is missing, and what it is for."""

    handle: MediaHandle
    gramps_id: str
    path: str
    description: str = ""
    people: list[str] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)

    @property
    def folder(self) -> str:
        """The folder the file was in, as written."""
        return file_folder(self.path)

    @property
    def name(self) -> str:
        """The file's name."""
        return file_name(self.path)


def _display(person: Any) -> str:
    """Return a person's display name."""
    try:
        from gramps.gen.display.name import displayer as name_displayer

        return name_displayer.display(person) or str(person.get_gramps_id())
    except Exception:
        return str(person.get_gramps_id() or "")


def _people_of(db: Any, obj_class: str, handle: PrimaryObjectHandle) -> list[str]:
    """Return the people an object (person, event, family, citation) is about."""
    if obj_class == "Person":
        person = db.get_person_from_handle(handle)
        return [_display(person)] if person else []
    if obj_class == "Family":
        family = db.get_family_from_handle(handle)
        if family is None:
            return []
        names = []
        for parent in (family.get_father_handle(), family.get_mother_handle()):
            person = db.get_person_from_handle(parent) if parent else None
            if person is not None:
                names.append(_display(person))
        return names
    if obj_class == "Event":
        names = []
        for cls, ref in db.find_backlink_handles(
            handle, include_classes=["Person", "Family"]
        ):
            names.extend(_people_of(db, cls, ref))
        return names
    if obj_class == "Citation":
        return [name for _h, name in citation_people(db, CitationHandle(handle))]
    return []


def wanted_files(db: Any) -> list[WantedFile]:
    """
    Return every image whose file is missing on disk (web links are not
    missing), with who it is for, by folder and name.
    """
    base = media_path(db)
    found: list[WantedFile] = []
    for media in db.iter_media():
        path = str(media.get_path() or "").strip()
        if not path or not media_file_missing(path, base):
            continue
        wanted = WantedFile(
            MediaHandle(media.get_handle()),
            str(media.get_gramps_id() or ""),
            path,
            str(media.get_description() or ""),
        )
        try:
            backlinks = list(db.find_backlink_handles(media.get_handle()))
        except Exception:
            backlinks = []
        for obj_class, handle in backlinks:
            for name in _people_of(db, obj_class, handle):
                if name not in wanted.people:
                    wanted.people.append(name)
            if obj_class == "Citation":
                citation = db.get_citation_from_handle(handle)
                if citation is not None:
                    wanted.citations.append(str(citation.get_gramps_id() or ""))
        found.append(wanted)
    found.sort(key=lambda w: (w.folder.casefold(), w.name.casefold()))
    return found


def wanted_text(files: Iterable[WantedFile]) -> str:
    """Return the wanted list as text, grouped by the folder files were in."""
    files = list(files)
    lines = [
        _("Missing image files: %d") % len(files),
        _(
            "These files are named in the family tree but are not on this "
            "computer. Grouped by the folder they were in."
        ),
        "",
    ]
    folder = None
    for wanted in files:
        if wanted.folder != folder:
            folder = wanted.folder
            lines.append(_("Folder: %s") % (folder or _("(no folder)")))
        line = f"  {wanted.name}"
        if (
            wanted.description
            and wanted.description != os.path.splitext(wanted.name)[0]
        ):
            line += f"  ({wanted.description})"
        lines.append(line)
        if wanted.people:
            lines.append("      " + _("for: %s") % ", ".join(wanted.people[:6]))
    return "\n".join(lines) + "\n"


def write_wanted_list(path: str, files: Iterable[WantedFile]) -> int:
    """
    Save the wanted list: CSV when ``path`` ends in .csv, else text. Return
    how many files are listed.
    """
    files = list(files)
    if path.lower().endswith(".csv"):
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    _("Folder"),
                    _("File"),
                    _("Description"),
                    _("People"),
                    _("Media ID"),
                    _("Citations"),
                ]
            )
            for wanted in files:
                writer.writerow(
                    [
                        wanted.folder,
                        wanted.name,
                        wanted.description,
                        "; ".join(wanted.people),
                        wanted.gramps_id,
                        "; ".join(wanted.citations),
                    ]
                )
    else:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(wanted_text(files))
    return len(files)


# ------------------------------------------------------------
#
# Progress
#
# ------------------------------------------------------------
def snapshot(
    items: Iterable[CitationItem], attached: dict[str, int] | None = None
) -> dict[str, Any]:
    """
    Return the state of the citations: how many, by gap and by work band,
    their average quality, how many have an image, how many images are
    missing, how many name a record, and the images (and links) the scan
    attached by source.
    """
    items = list(items)
    gaps = {gap: 0 for gap in (GAP_DANGLING, GAP_BARE, GAP_THIN, GAP_NONE)}
    bands = {"high": 0, "medium": 0, "low": 0, "none": 0}
    for item in items:
        gaps[item.gap] = gaps.get(item.gap, 0) + 1
        bands[work_band(item.work)] += 1
    count = len(items)
    return {
        "taken_at": time.time(),
        "citations": count,
        "gaps": gaps,
        "bands": bands,
        "quality": round(sum(i.quality for i in items) / count, 1) if count else 0.0,
        "with_images": sum(1 for i in items if i.media_count),
        "missing_files": sum(len(i.missing_media) for i in items),
        "with_ids": sum(1 for i in items if i.ids),
        "attached": dict(attached or {}),
    }


def baseline_path(db: Any) -> str:
    """Return the baseline file of a Family Tree."""
    try:
        dbid = str(db.get_dbid() or "")
    except Exception:
        dbid = ""
    safe = "".join(c for c in dbid if c.isalnum() or c in "-_") or "default"
    return os.path.join(USER_DATA, "gwizard", "citescan", f"{safe}_baseline.json")


# ------------------------------------------------------------
#
# BaselineStore
#
# ------------------------------------------------------------
class BaselineStore:
    """The baseline snapshot of a Family Tree."""

    def __init__(self, path: str | None) -> None:
        """Use the file at ``path`` (None keeps it in memory only)."""
        self.path = path
        self.baseline: dict[str, Any] | None = None
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    self.baseline = dict(json.load(handle))
            except (OSError, ValueError, TypeError) as err:
                LOG.warning("Ignoring unreadable baseline %s: %s", path, err)

    def set(self, snap: dict[str, Any]) -> None:
        """Make a snapshot the baseline, and save it."""
        self.baseline = dict(snap)
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as handle:
                json.dump(self.baseline, handle, indent=1)
        except OSError as err:
            LOG.warning("Could not save the baseline %s: %s", self.path, err)


def _change(before: float, after: float, better_down: bool = False) -> str:
    """Return "before → after (+n)" for one count."""
    diff = after - before
    if isinstance(before, float) or isinstance(after, float):
        text = f"{before:g} → {after:g}"
        sign = f"{diff:+.1f}" if diff else ""
    else:
        text = f"{before} → {after}"
        sign = f"{diff:+d}" if diff else ""
    if not sign:
        return text
    good = (diff < 0) if better_down else (diff > 0)
    return f"{text} ({sign}{' ✓' if good else ''})"


def progress_lines(before: dict[str, Any] | None, now: dict[str, Any]) -> list[str]:
    """Return the progress since the baseline, one line per measure."""
    if not before:
        return [_("No baseline yet: set one to measure progress from.")]
    when = time.strftime(
        "%Y-%m-%d %H:%M", time.localtime(float(before.get("taken_at") or 0))
    )
    lines = [_("Since the baseline of %s:") % when]

    def get(snap: dict[str, Any], *keys: str) -> Any:
        """Return a nested value of a snapshot, or 0."""
        value: Any = snap
        for key in keys:
            value = (value or {}).get(key, 0)
        return value or 0

    lines.append(
        _("Citations: %s") % _change(get(before, "citations"), get(now, "citations"))
    )
    lines.append(
        _("Average quality: %s")
        % _change(float(get(before, "quality")), float(get(now, "quality")))
    )
    lines.append(
        _("Citations with an image: %s")
        % _change(get(before, "with_images"), get(now, "with_images"))
    )
    lines.append(
        _("Missing image files: %s")
        % _change(get(before, "missing_files"), get(now, "missing_files"), True)
    )
    for gap in (GAP_DANGLING, GAP_BARE, GAP_THIN):
        lines.append(
            "%s: %s"
            % (
                gap_text(gap),
                _change(get(before, "gaps", gap), get(now, "gaps", gap), True),
            )
        )
    lines.append(
        _("High work (60+): %s")
        % _change(get(before, "bands", "high"), get(now, "bands", "high"), True)
    )
    lines.append(
        _("Citations naming a record: %s")
        % _change(get(before, "with_ids"), get(now, "with_ids"))
    )
    sources = sorted(set(before.get("attached") or {}) | set(now.get("attached") or {}))
    if sources:
        lines.append(_("Images and links attached by the scan, by archive:"))
        for source in sources:
            lines.append(
                f"  {source}: "
                + _change(get(before, "attached", source), get(now, "attached", source))
            )
    return lines
