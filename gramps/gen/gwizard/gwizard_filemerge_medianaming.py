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
Media file naming shared by the GWizard tools.

GWizard Media Fix names media files from a template of tokens
(``{ref_id}_{surname}_{given}-{doc_type}-{year}.{ext}`` by default), and
the record-source tools (NARA, WikiTree, ...) name the images they download
the same way, so a file they save is already where and what Media Fix would
make it. This module is that one naming: the template setting, the token
cleaning, the year and document type read from a description, the person
year used when a file has no date of its own, and moving a downloaded file
to its name without replacing a different file already there.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import hashlib
import logging
import os
import re
import shutil
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.types import MediaGrampsID
from gramps.gen.utils.db import get_birth_or_fallback, get_death_or_fallback
from gramps.gen.utils.file import create_checksum

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# The filename template
#
# -------------------------------------------------------------------------
# Media Fix's Preferences setting. Registering it here as well as in Media
# Fix is harmless (a second register only sets the same default again), and
# lets a record-source tool read it when Media Fix is not loaded.
FILENAME_TEMPLATE_KEY = "preferences.gwizardmediafix-filename-template"
DEFAULT_FILENAME_TEMPLATE = "{ref_id}_{surname}_{given}-{doc_type}-{year}.{ext}"
config.register(FILENAME_TEMPLATE_KEY, DEFAULT_FILENAME_TEMPLATE)

# Longest file name (without the extension) a template may produce.
MAX_STEM_LEN = 85


def filename_template() -> str:
    """Return the filename template set in Media Fix's Preferences."""
    try:
        return str(config.get(FILENAME_TEMPLATE_KEY) or DEFAULT_FILENAME_TEMPLATE)
    except Exception:
        return DEFAULT_FILENAME_TEMPLATE


# -------------------------------------------------------------------------
#
# Tokens
#
# -------------------------------------------------------------------------
def clean_token(val: Any) -> str:
    """Sanitize an individual token value to contain only alphanumeric characters, underscores, and hyphens."""
    if not val:
        return ""
    s = re.sub(r"[\s_]*-+[\s_]*", "-", str(val))
    clean = re.sub(r"[^\w\-]+", "_", s)
    clean = re.sub(r"_+", "_", clean)
    clean = re.sub(r"[-_]*-[_\s-]*", "-", clean)
    clean = re.sub(r"-+", "-", clean)
    return clean.strip("_-")


def _person_name_patterns(surname: str, given: str) -> list[str]:
    """
    Return the patterns that strip a person's name from a document type.

    The name is already in the file name ({surname}_{given}), so a
    description that repeats it ("Gilbert Weaver 1910 Census" for Gilbert
    Warner Weaver) should not repeat it again. A description often gives
    only the first given name, or adds middle names or initials, so
    "Gilbert Weaver", "Gilbert Warner Weaver" and "Gilbert W. Weaver" all
    match, and so do names run together in CamelCase ("GilbertWeaver",
    "JohnWeaver"), and so does a file's earlier standard name used as
    its description ("I00012_Smith_John-portrait" loses
    "I00012_Smith_John-"). A name only matches as whole words ("Weaver" does
    not match "Weaverton", "Rose Wood" does not match "Rosewood").

    :param surname: The person's surname.
    :param given: The person's given names (may be empty).
    :returns: Regular expressions, applied in order.
    """
    sur = re.escape(surname)
    end = r"(?![^\W_])"  # the name ends at a word boundary ("_" counts as one)
    sep = r"\s*[-_:]*\s*"
    # An earlier standard name: an optional Gramps ID, then the name with
    # underscores ("I00012_Smith_John").
    std_id = r"(?:[A-Za-z]{0,3}\d+_)?"
    if not given:
        return [rf"(?i)^\s*{std_id}{sur}{end}{sep}"]
    giv = re.escape(given)
    giv_std = r"[_\s]+".join(re.escape(word) for word in given.split())
    first = re.escape(given.split()[0])
    # Up to two middle names or initials between the first given name and
    # the surname ("Warner", "W.").
    middle = r"(?:\s+[^\W\d_][\w'.\-]*){0,2}?"
    # Between the given names and the surname: a space, or nothing when the
    # surname starts with a capital ("JohnWeaver").
    join = r"(?:\s+|(?-i:(?=[A-Z\u00c0-\u00d6\u00d8-\u00de])))"
    return [
        rf"(?i)^\s*{std_id}{sur}_{giv_std}{end}{sep}",
        rf"(?i)^\s*{sur}\s*,\s*{giv}{end}{sep}",
        rf"(?i)^\s*{sur}\s*,\s*{first}{end}{sep}",
        rf"(?i)^\s*{first}{middle}{join}{sur}{end}{sep}",
        rf"(?i)^\s*{sur}{end}{sep}",
        rf"(?i)[-_:]*\s*(?<![^\W_]){sur}\s*,\s*{giv}\s*$",
        rf"(?i)[-_:]*\s*(?<![^\W_]){sur}\s*,\s*{first}\s*$",
        rf"(?i)[-_:]*\s*(?<![^\W_]){first}{middle}{join}{sur}\s*$",
        rf"(?i)[-_:]*\s*(?<![^\W_]){sur}\s*$",
    ]


def person_other_names(db: Any, person: Any) -> list[tuple[str, str]]:
    """
    Return the other names a person's files may be described by.

    These are the person's alternate names (a married name, "also known
    as", ...) and, for a wife, her husband's surname with her own given
    names, since a married name is often not entered as an alternate name
    ("MaryWeaver_portrait" for Mary Ann Jones, wife of Gilbert Weaver).

    :param db: The database, for the person's families; may be None.
    :param person: The person; may be None.
    :returns: (surname, given names) pairs, without the primary name and
        without repeats.
    """
    if person is None:
        return []
    primary = person.get_primary_name()
    own_given = str(primary.get_first_name() or "")
    seen = {(str(primary.get_surname() or "").lower(), own_given.lower())}
    names: list[tuple[str, str]] = []

    def add(surname: str, given: str) -> None:
        """Add a name not seen yet."""
        key = (surname.lower(), given.lower())
        if surname and key not in seen:
            seen.add(key)
            names.append((surname, given))

    # getattr: callers may pass a stand-in with only a primary name.
    for alt in getattr(person, "get_alternate_names", list)():
        add(str(alt.get_surname() or ""), str(alt.get_first_name() or "") or own_given)
    if db is not None:
        person_handle = person.get_handle()
        for family_handle in getattr(person, "get_family_handle_list", list)():
            try:
                family = db.get_family_from_handle(family_handle)
            except Exception:
                continue
            if family is None or family.get_mother_handle() != person_handle:
                continue
            father_handle = family.get_father_handle()
            try:
                husband = (
                    db.get_person_from_handle(father_handle) if father_handle else None
                )
            except Exception:
                husband = None
            if husband is not None:
                add(str(husband.get_primary_name().get_surname() or ""), own_given)
    return names


def extract_year_and_clean_doctype(
    doc_type: str,
    surname: str = "",
    given: str = "",
    other_names: list[tuple[str, str]] | None = None,
) -> tuple[str, str]:
    """Extract 4-digit document year and strip redundant person names from doc_type.

    :param other_names: More (surname, given) names of the same person to
        strip, e.g. from :func:`person_other_names`.
    """
    if not doc_type:
        return "", ""

    year = ""
    y_match = re.search(r"(?:^|[^\d])(1[5-9]\d{2}|20\d{2})(?:[^\d]|$)", doc_type)
    if y_match:
        year = y_match.group(1)
        doc_type = doc_type[: y_match.start(1)] + " " + doc_type[y_match.end(1) :]

    # Strip any leading 'Surname, Given -' pattern from doc_type
    sur_giv_m = re.match(
        r"^\s*(?:[^\W\d_]|[\s'\-])+?,\s*(?:[^\W\d_]|[\s'\-])+?\s*[-_:]+\s*(.+)$",
        doc_type,
    )
    if sur_giv_m:
        doc_type = sur_giv_m.group(1)

    for name_sur, name_giv in [(surname, given)] + list(other_names or []):
        if not name_sur:
            continue
        for pat in _person_name_patterns(name_sur, name_giv):
            doc_type = re.sub(pat, "", doc_type)

    clean = re.sub(r"[^\w\-]+", "_", doc_type)
    clean = re.sub(r"[\s_]*-+[\s_]*", "-", clean)
    clean = re.sub(r"[-_]*-[_\s-]*", "-", clean)
    clean = re.sub(r"_+", "_", clean).strip("_-")
    return clean, year


def format_standard_filename(
    template: str, context: dict[str, str], max_stem_len: int = MAX_STEM_LEN
) -> str:
    """
    Format and sanitize a filename using template tokens and context.

    The extension is ``context["ext"]``, or jpg when the context has none;
    an empty ``ext`` (a file without an extension) gives a name without one.
    """
    ext = clean_token(context.get("ext", "jpg")).lower()

    safe_context = {k: clean_token(v) for k, v in context.items() if k != "ext"}
    safe_context["ext"] = ext

    try:
        rendered = template.format(**safe_context)
    except (KeyError, ValueError, IndexError):
        rendered = f"{safe_context.get('ref_id', '')}_{safe_context.get('orig', 'media')}.{ext}"

    if "." in rendered:
        base, _ext = rendered.rsplit(".", 1)
    else:
        base = rendered

    base = re.sub(r"[\s_]*-+[\s_]*", "-", base)
    base = re.sub(r"[^\w\-]+", "_", base)
    base = re.sub(r"_+", "_", base)
    base = re.sub(r"[-_]*-[_\s-]*", "-", base)
    base = re.sub(r"-+", "-", base)
    base = base.strip("_-")

    if not base:
        base = safe_context.get("orig") or safe_context.get("id") or "media"
        base = clean_token(base) or "media"

    if len(base) > max_stem_len:
        base = base[:max_stem_len].rstrip("_-")

    return f"{base}.{ext}" if ext else base


def file_content_hash(path: str, length: int = 6) -> str:
    """Short, stable content hash of a file ("" if it cannot be read)."""
    try:
        digest = hashlib.sha1()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()[:length]
    except OSError:
        return ""


# -------------------------------------------------------------------------
#
# Naming a person's media
#
# -------------------------------------------------------------------------
def person_year(db: Any, person: Any) -> str:
    """
    Return the year used for a person's media without a date of its own:
    the birth (or its fallback), else the death (or its fallback), else the
    first dated event. '' when there is none.
    """
    if not person or not db:
        return ""
    try:
        for event in (
            get_birth_or_fallback(db, person),
            get_death_or_fallback(db, person),
        ):
            if (
                event
                and event.get_date_object()
                and event.get_date_object().get_year() > 0
            ):
                return str(event.get_date_object().get_year())
    except Exception:
        pass
    if hasattr(person, "get_event_ref_list"):
        for eref in person.get_event_ref_list():
            if getattr(eref, "ref", None):
                try:
                    evt = db.get_event_from_handle(eref.ref)
                    if (
                        evt
                        and evt.get_date_object()
                        and evt.get_date_object().get_year() > 0
                    ):
                        return str(evt.get_date_object().get_year())
                except Exception:
                    continue
    return ""


def person_media_filename(
    db: Any,
    person: Any,
    description: str,
    ext: str,
    year: int | str = "",
    media_id: MediaGrampsID = MediaGrampsID(""),
    orig: str = "",
    file_path: str = "",
    template: str | None = None,
) -> str:
    """
    Return the file name Media Fix gives a media object of ``person`` (its
    person-backlink naming).

    :param db: The database holding the person, for the person's year; may
        be None.
    :param person: The person the media is of; may be None (the name then
        starts with ``media_id``).
    :param description: The media description, e.g. "Smith, John - Census
        1920"; a year in it is the file's year.
    :param ext: The file extension, with or without the dot.
    :param year: The media's own date's year, used when the description
        names none; without either, the person's year (see person_year).
    :param media_id: The media object's Gramps ID ({id}).
    :param orig: The file's original name without the extension ({orig}).
    :param file_path: The file, for a template that uses {hash}.
    :param template: The template; Media Fix's setting when None.
    """
    tmpl = template or filename_template()
    surname = given = ref_id = ""
    if person is not None:
        name = person.get_primary_name()
        surname = str(name.get_surname() or "")
        given = str(name.get_first_name() or "")
        ref_id = str(person.get_gramps_id() or "")
    doc_type, found_year = extract_year_and_clean_doctype(
        description or "Photo", surname, given, person_other_names(db, person)
    )
    the_year = found_year or (str(year) if year and str(year) != "0" else "")
    if not the_year:
        the_year = person_year(db, person)
    context = {
        "id": media_id,
        "desc": description,
        "orig": orig,
        "ext": (ext or "").lstrip(".").lower(),
        "ref_id": ref_id or media_id,
        "surname": surname,
        "given": given,
        "doc_type": doc_type or ("Photo" if surname else "Media"),
        "year": the_year,
        "assoc": "",
        "hash": file_content_hash(file_path) if file_path and "{hash}" in tmpl else "",
    }
    return format_standard_filename(tmpl, context)


# -------------------------------------------------------------------------
#
# Numbered names
#
# -------------------------------------------------------------------------
# When a file's name is already taken by a different file, the file gets
# the next free numbered name: "Smith_John-Census-1920_2.jpg", "_3", ...
# Media Fix and the record-source tools use the same form, so Media Fix
# recognises a numbered name as standard instead of renaming it.
_NUMBERED_RE = re.compile(r"^(?P<stem>.+)_(?P<number>[0-9]+)$")


def numbered_name(path: str, number: int) -> str:
    """Return ``path`` with "_<number>" added to its file name's stem."""
    stem, ext = os.path.splitext(path)
    return "%s_%d%s" % (stem, number, ext)


def numbered_variant(name: str, standard: str) -> int:
    """
    Return N when the file name ``name`` is ``standard`` numbered "_N"
    (N of 2 or more), otherwise 0. Only file names are compared, without
    regard to letter case.
    """
    stem, ext = os.path.splitext(os.path.basename(name))
    std_stem, std_ext = os.path.splitext(os.path.basename(standard))
    if ext.casefold() != std_ext.casefold():
        return 0
    match = _NUMBERED_RE.match(stem)
    if not match or match.group("stem").casefold() != std_stem.casefold():
        return 0
    number = int(match.group("number"))
    return number if number >= 2 else 0


# -------------------------------------------------------------------------
#
# Putting a downloaded file in place
#
# -------------------------------------------------------------------------
def _move(source: str, target: str) -> None:
    """
    Move a file, also to another drive, where a plain rename is refused.
    The copy gets its final name only once it is complete.
    """
    try:
        os.replace(source, target)
        return
    except OSError:
        if not os.path.isfile(source):
            raise
    part = target + ".part"
    try:
        shutil.copy2(source, part)
        os.replace(part, target)
    except OSError:
        if os.path.exists(part):
            os.remove(part)
        raise
    try:
        os.remove(source)
    except OSError as err:
        LOG.warning("Could not remove %s after copying it: %s", source, err)


def place_file(cache_path: str, wanted_path: str, cache_levels: int = 1) -> str:
    """
    Move a downloaded file from its download cache to ``wanted_path`` and
    return where it ended up.

    A different file already at ``wanted_path`` is never replaced: the file
    gets the next free numbered name ("_2", "_3", ...; see numbered_name). An identical file already there
    is reused (the download is removed). If the move fails the file stays in
    the cache, which is still a valid media path.

    :param cache_levels: How many empty cache folders above the file to
        remove afterwards (e.g. 2 for ``NARA/<NAID>/``), never going up into
        the folder the file was moved to.
    """
    if not wanted_path or os.path.normcase(
        os.path.abspath(cache_path)
    ) == os.path.normcase(os.path.abspath(wanted_path)):
        return cache_path
    candidate = wanted_path
    number = 1
    try:
        new_sum = create_checksum(cache_path)
        while os.path.exists(candidate):
            if new_sum and create_checksum(candidate) == new_sum:
                os.remove(cache_path)
                remove_empty_dirs(cache_path, wanted_path, cache_levels)
                return candidate
            number += 1
            candidate = numbered_name(wanted_path, number)
        os.makedirs(os.path.dirname(candidate) or ".", exist_ok=True)
        _move(cache_path, candidate)
    except OSError as err:
        LOG.warning("Downloaded file %s could not be moved: %s", cache_path, err)
        return cache_path
    remove_empty_dirs(cache_path, wanted_path, cache_levels)
    return candidate


def remove_empty_dirs(cache_path: str, wanted_path: str, levels: int = 1) -> None:
    """
    Remove up to ``levels`` empty folders above ``cache_path``, stopping at
    the folder ``wanted_path`` is in.
    """
    base = os.path.normcase(os.path.dirname(os.path.abspath(wanted_path)))
    folder = os.path.dirname(os.path.abspath(cache_path))
    for _level in range(levels):
        if os.path.normcase(folder) == base:
            return
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)
