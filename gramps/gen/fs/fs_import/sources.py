# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2024-2026  Gabriel Rios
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
source/citation import helpers for FamilySearch data.
turns FS source descriptions into Gramps repositories, sources, citations, and notes.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Iterable, Iterator
from urllib.parse import urljoin, urlparse, urlunparse

from gramps.gen.db import DbTxn
from gramps.gen.db.base import DbReadBase, DbWriteBase
from gramps.gen.types import CitationHandle
from gramps.gen.lib import (
    Citation,
    Note,
    NoteType,
    StyledTextTag,
    StyledTextTagType,
    RepoRef,
    Repository,
    RepositoryType,
    Source,
    SourceMediaType,
    SrcAttribute,
    Url,
    UrlType,
    Person,
    Family,
)

from gramps.gen.fs import tree
from gramps.gen.fs import utils as fs_utilities
from gramps.gen.fs.fs_import import deserializer as deserialize
from gramps.gen.fs.utils import fs_date_to_gramps_date

from . import _

LOG = logging.getLogger(__name__)

_URL_RE = re.compile(r"https?://[^\s)\]\">]+")


def _yield_handles(db, kind: str) -> Iterator[str]:
    fn = getattr(db, f"iter_{kind}_handles", None)
    if callable(fn):
        try:
            for h in fn():
                if h:
                    yield h
            return
        except Exception:
            LOG.debug("iter_%s_handles failed", kind, exc_info=True)

    fn = getattr(db, f"get_{kind}_handles", None)
    if callable(fn):
        try:
            for h in fn():
                if h:
                    yield h
            return
        except Exception:
            LOG.debug("get_%s_handles failed", kind, exc_info=True)


def _db_cache_get(db, attr: str) -> dict:
    """get a dict cache off the db, or create one if needed."""
    try:
        d = getattr(db, attr, None)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    d = {}
    try:
        setattr(db, attr, d)
    except Exception:
        pass
    return d


def _find_repository_handle_by_name(db, name: str) -> str | None:
    name = (name or "").strip()
    if not name:
        return None

    cache = _db_cache_get(db, "_grampsfs_repo_by_name_cache")
    if name in cache:
        return cache[name]

    for h in _yield_handles(db, "repository"):
        try:
            r = db.get_repository_from_handle(h)
        except Exception:
            r = None
        if r and getattr(r, "name", None) == name:
            cache[name] = h
            return h

    cache[name] = None
    return None


def _find_source_handle_by_title(db, title: str) -> str | None:
    title = (title or "").strip()
    if not title:
        return None

    cache = _db_cache_get(db, "_grampsfs_source_by_title_cache")
    if title in cache:
        return cache[title]

    for h in _yield_handles(db, "source"):
        try:
            s = db.get_source_from_handle(h)
        except Exception:
            s = None
        if s and getattr(s, "title", None) == title:
            cache[title] = h
            return h

    cache[title] = None
    return None


def _canon_fs_web(url: str) -> str:
    """
    convert any FamilySearch host to www.familysearch.org.
    kept simple because record pages/images should always point at the web host.
    """
    if not url:
        return ""
    u = str(url).strip()
    if not u.startswith(("http://", "https://")):
        return u
    try:
        p = urlparse(u)
        host = (p.netloc or "").lower()
        if host.endswith("familysearch.org"):
            return urlunparse(
                (
                    p.scheme or "https",
                    "www.familysearch.org",
                    p.path or "",
                    p.params or "",
                    p.query or "",
                    p.fragment or "",
                )
            )
    except Exception:
        # ignore parse errors and return original
        LOG.debug("Failed to canonicalize FamilySearch URL: %s", url, exc_info=True)
    return u


def normalize_source_url(url: str | None) -> str:
    """
    Return a stable URL value for source import/compare checks.
    """
    normalized = _canon_fs_web(url or "")
    if not normalized:
        return ""
    try:
        parsed = urlparse(normalized)
        host = (parsed.netloc or "").lower()
        scheme = parsed.scheme or "https"
        path = parsed.path or ""
        if host.endswith("familysearch.org"):
            host = "www.familysearch.org"
            scheme = "https"
        if path != "/":
            path = path.rstrip("/")
        return urlunparse(
            (
                scheme,
                host,
                path,
                parsed.params or "",
                parsed.query or "",
                parsed.fragment or "",
            )
        )
    except Exception:
        LOG.debug("Failed to normalize source URL: %s", url, exc_info=True)
    return normalized.strip()


def normalize_source_date(date_value: Any) -> str:
    """
    Return a stable date value for source import/compare checks.
    """
    if not date_value:
        return ""
    text = str(date_value).strip()
    if text == "None":
        return ""
    return text


def normalize_source_text(text_value: Any) -> str:
    """
    Return a stable text value for source import/compare checks.
    """
    return str(text_value or "").strip()


def source_values_match(
    gramps_date: Any,
    gramps_title: Any,
    gramps_url: str | None,
    gramps_note: Any,
    fs_date: Any,
    fs_title: Any,
    fs_url: str | None,
    fs_note: Any,
) -> bool:
    """
    Return True when Gramps and FamilySearch source values are equivalent.
    """
    return (
        normalize_source_date(gramps_date) == normalize_source_date(fs_date)
        and normalize_source_text(gramps_title) == normalize_source_text(fs_title)
        and normalize_source_url(gramps_url) == normalize_source_url(fs_url)
        and normalize_source_text(gramps_note) == normalize_source_text(fs_note)
    )


def _looks_like_record_page(u: str) -> bool:
    if not u:
        return False
    try:
        p = urlparse(u)
        if not (p.netloc or "").lower().endswith("familysearch.org"):
            return False
        path = p.path or ""
        if "/ark:/" in path or "/ark:" in path:
            return True
    except Exception:
        return False
    return False


def _extract_fs_record_url(sd) -> str:
    """
    try to pull a usable record/source page URL from a SourceDescription.
    identifiers first, then citation URLs, then sd.about.
    """
    if not sd:
        return ""

    candidates: list[str] = []

    # identifiers
    ids = getattr(sd, "identifiers", None)
    if isinstance(ids, dict):
        preferred_keys = (
            "http://gedcomx.org/Persistent",
            "http://gedcomx.org/Primary",
            "https://gedcomx.org/Persistent",
            "https://gedcomx.org/Primary",
        )
        for k in preferred_keys:
            vals = ids.get(k)
            if isinstance(vals, (list, tuple)):
                for v in vals:
                    if isinstance(v, str) and v.startswith(("http://", "https://")):
                        candidates.append(v)
            elif isinstance(vals, str) and vals.startswith(("http://", "https://")):
                candidates.append(vals)

        for vals in ids.values():
            if isinstance(vals, (list, tuple)):
                for v in vals:
                    if isinstance(v, str) and v.startswith(("http://", "https://")):
                        candidates.append(v)
            elif isinstance(vals, str) and vals.startswith(("http://", "https://")):
                candidates.append(vals)

    citations = getattr(sd, "citations", None) or []
    for c in citations:
        txt = getattr(c, "value", "") or ""
        for m in _URL_RE.finditer(txt):
            u = m.group(0)
            if "familysearch.org" in u:
                candidates.append(u)

    about = getattr(sd, "about", "") or ""
    if about and "familysearch.org" in about:
        candidates.append(about)

    best = ""
    for u in candidates:
        uu = _canon_fs_web(u)
        if _looks_like_record_page(uu):
            return uu
        if not best and "familysearch.org" in uu:
            best = uu

    return best


def _safe_json(resp):
    """json() wrapper that just returns None on bad responses."""
    try:
        return resp.json()
    except (AttributeError, TypeError, ValueError):
        return None


def _get_fs_web_base() -> str:
    """Return the current FS web base, defaulting to prod web."""
    s = getattr(tree, "_fs_session", None)
    base = getattr(s, "fs_url", "") if s else ""
    base = (base or "").strip()
    if base.startswith("http"):
        return base.rstrip("/") + "/"
    return "https://www.familysearch.org/"


def _hydrate_source_description(fs_tree, sdid: str) -> None:
    """Best-effort API hydration for one source description."""
    if not sdid:
        return
    sess = getattr(tree, "_fs_session", None)
    if not sess:
        return

    try:
        r = sess.get_url(
            f"/platform/sources/descriptions/{sdid}",
            headers={"Accept": "application/x-gedcomx-v1+json"},
        )
    except TypeError:
        r = sess.get_url(
            f"/platform/sources/descriptions/{sdid}",
            {"Accept": "application/x-gedcomx-v1+json"},
        )
    except Exception:
        LOG.debug(
            "Failed to fetch SourceDescription hydration for %s", sdid, exc_info=True
        )
        return

    if not r or getattr(r, "status_code", None) != 200:
        return

    data = _safe_json(r)
    if not isinstance(data, dict):
        return

    try:
        deserialize.deserialize_json(fs_tree, data)
    except Exception:
        LOG.debug(
            "Failed to deserialize hydrated SourceDescription %s", sdid, exc_info=True
        )
        return


def fetch_source_dates(
    fs_tree,
    source_ids: Iterable[str] | None = None,
    progress_callback: Callable[[str], None] | None = None,
):
    """
    Populate source descriptions with extra FS date/collection/url data.
    """
    sess = getattr(tree, "_fs_session", None)
    if not sess:
        return

    web_base = _get_fs_web_base()
    wanted_ids = {sdid for sdid in (source_ids or []) if sdid}
    source_descriptions = list(getattr(fs_tree, "sourceDescriptions", []) or [])
    if wanted_ids:
        source_descriptions = [
            sd for sd in source_descriptions if getattr(sd, "id", "") in wanted_ids
        ]
    source_descriptions = [
        sd
        for sd in source_descriptions
        if getattr(sd, "id", "") and not str(getattr(sd, "id", "")).startswith("SD")
    ]
    total = len(source_descriptions)

    for index, sd in enumerate(source_descriptions, start=1):
        if progress_callback:
            progress_callback(
                _("Loading FamilySearch source %(current)d/%(total)d")
                % {"current": index, "total": total}
            )

        if not hasattr(sd, "_date"):
            sd._date = None
        if not hasattr(sd, "_collectionUri"):
            sd._collectionUri = None
        if not hasattr(sd, "_collection"):
            sd._collection = None

        if not hasattr(sd, "_fs_links_fetched"):
            sd._fs_links_fetched = False
        if not hasattr(sd, "_fs_api_hydrated"):
            sd._fs_api_hydrated = False

        # try the web links endpoint once. it usually has the nice extra bits.
        r = None
        if not sd._fs_links_fetched:
            try:
                links_url = urljoin(web_base, f"service/tree/links/source/{sd.id}")
                r = sess.get_url(links_url, headers={"Accept": "application/json"})
            except TypeError:
                r = sess.get_url(links_url, {"Accept": "application/json"})
            except Exception:
                r = None
                LOG.debug(
                    "Failed to fetch /service/tree/links/source/%s",
                    sd.id,
                    exc_info=True,
                )
            finally:
                sd._fs_links_fetched = True

        if r and getattr(r, "status_code", None) == 200:
            data = _safe_json(r)
            if isinstance(data, dict):
                e = data.get("event")
                if isinstance(e, dict):
                    str_formal = e.get("eventDate")
                    if str_formal:
                        try:
                            d = deserialize.Date()
                            d.original = str_formal
                            d.formal = deserialize.DateFormal(str_formal)
                            sd._date = d
                        except Exception:
                            LOG.debug(
                                "Failed to parse eventDate for %s", sd.id, exc_info=True
                            )

                sd._collectionUri = data.get("fsCollectionUri")
                if sd._collectionUri and isinstance(sd._collectionUri, str):
                    prefix = (
                        "https://www.familysearch.org/platform/records/collections/"
                    )
                    try:
                        # Py3.9+ has removeprefix
                        sd._collection = sd._collectionUri.removeprefix(prefix)
                    except AttributeError:
                        sd._collection = (
                            sd._collectionUri[len(prefix) :]
                            if sd._collectionUri.startswith(prefix)
                            else None
                        )
                    except Exception:
                        sd._collection = None

                t = data.get("title")
                if t and isinstance(t, str):
                    try:
                        if len(sd.titles):
                            next(iter(sd.titles)).value = t
                        else:
                            tv = deserialize.TextValue()
                            tv.value = t
                            sd.titles.add(tv)
                    except Exception:
                        LOG.debug("Failed to set title for %s", sd.id, exc_info=True)

                uri_val = (
                    data.get("uri")
                    or data.get("recordUri")
                    or data.get("recordUrl")
                    or data.get("url")
                )
                cand = ""
                if isinstance(uri_val, dict):
                    cand = (
                        uri_val.get("uri")
                        or uri_val.get("url")
                        or uri_val.get("href")
                        or ""
                    )
                elif isinstance(uri_val, str):
                    cand = uri_val

                cand = _canon_fs_web(cand)
                if cand:
                    try:
                        sd.about = cand
                    except Exception:
                        LOG.debug("Failed to set sd.about for %s", sd.id, exc_info=True)

                n = data.get("notes")
                note_txt = ""
                if isinstance(n, list):
                    note_txt = "\n".join([str(x) for x in n if x])
                elif isinstance(n, str):
                    note_txt = n
                if note_txt:
                    try:
                        if len(sd.notes):
                            next(iter(sd.notes)).text = note_txt
                        else:
                            fn = deserialize.Note()
                            fn.text = note_txt
                            sd.notes.add(fn)
                    except Exception:
                        LOG.debug("Failed to set notes for %s", sd.id, exc_info=True)

        # if we still do not have a usable about url, from api.
        if (not getattr(sd, "about", "")) and (not sd._fs_api_hydrated):
            _hydrate_source_description(fs_tree, sd.id)
            sd._fs_api_hydrated = True

        try:
            sd_full = deserialize.SourceDescription._index.get(sd.id) or sd
        except Exception:
            sd_full = sd

        best_url = _extract_fs_record_url(sd_full)
        if best_url:
            try:
                if not getattr(sd_full, "about", ""):
                    sd_full.about = best_url
                if not getattr(sd, "about", ""):
                    sd.about = best_url
            except Exception:
                LOG.debug("Failed to set best_url for %s", sd.id, exc_info=True)


class IntermediateSource:
    """Small  bridge for FS source data to Gramps source/citation objects."""

    id: str | None = None
    repository_name: str | None = None
    source_title: str | None = None
    citation_title: str | None = None
    page_or_position: str | None = None
    confidence_label: str | None = None
    url: str | None = None
    date: Any = None
    note_text: str | None = None
    collection: str | None = None
    collection_url: str | None = None

    def from_fs(
        self,
        fs_sd: deserialize.SourceDescription,
        fs_sr: deserialize.SourceReference | None,
    ) -> None:
        """Fill this object from a FamilySearch source description.

        :param fs_sd: The source description to import.
        :param fs_sr: The associated source reference, if available.
        """
        self.id = fs_sd.id
        self.repository_name = "FamilySearch"
        self.source_title = None
        self.citation_title = None
        self.page_or_position = None
        self.confidence_label = None

        extracted = _extract_fs_record_url(fs_sd)
        self.url = extracted or _canon_fs_web(getattr(fs_sd, "about", "") or "") or None

        self.date = None
        self.note_text = "\n"
        self.collection = getattr(fs_sd, "_collection", None)
        self.collection_url = (
            "https://www.familysearch.org/search/collection/" + self.collection
            if self.collection
            else None
        )

        if len(fs_sd.titles):
            self.citation_title = next(iter(fs_sd.titles)).value
        fs_citation_value = None
        if len(fs_sd.citations):
            fs_citation_value = next(iter(fs_sd.citations)).value

        if fs_sd.resourceType not in (
            "FSREADONLY",
            "LEGACY",
            "DEFAULT",
            "IGI",
            "USER_UPLOADED",
        ):
            LOG.warning(
                "Unknown FS SourceDescription resourceType: %s", str(fs_sd.resourceType)
            )
        if fs_sd.resourceType == "LEGACY":
            self.source_title = "Legacy NFS Sources"

        if fs_sd.resourceType != "DEFAULT":
            self.repository_name = "FamilySearch"
            if fs_citation_value:
                parts = fs_citation_value.split('"')
                if len(parts) >= 3:
                    self.source_title = parts[1]
                    self.note_text = self.note_text + "\n".join(parts[2:])

        if len(fs_sd.notes):
            self.note_text = next(iter(fs_sd.notes)).text or ""

        if fs_citation_value and fs_sd.resourceType == "DEFAULT":
            lines = fs_citation_value.split("\n")
            for line in lines:
                if line.startswith(_("Repository")):
                    try:
                        self.repository_name = line.removeprefix(
                            _("Repository") + " :"
                        ).strip()
                    except AttributeError:
                        prefix = _("Repository") + " :"
                        self.repository_name = (
                            line[len(prefix) :].strip()
                            if line.startswith(prefix)
                            else line.strip()
                        )
                elif line.startswith(_("Source:")):
                    try:
                        self.source_title = line.removeprefix(_("Source:")).strip()
                    except AttributeError:
                        prefix = _("Source:")
                        self.source_title = (
                            line[len(prefix) :].strip()
                            if line.startswith(prefix)
                            else line.strip()
                        )
                elif line.startswith(_("Volume/Page:")):
                    try:
                        self.page_or_position = line.removeprefix(
                            _("Volume/Page:")
                        ).strip()
                    except AttributeError:
                        prefix = _("Volume/Page:")
                        self.page_or_position = (
                            line[len(prefix) :].strip()
                            if line.startswith(prefix)
                            else line.strip()
                        )
                elif line.startswith(_("Confidence:")):
                    try:
                        self.confidence_label = line.removeprefix(
                            _("Confidence:")
                        ).strip()
                    except AttributeError:
                        prefix = _("Confidence:")
                        self.confidence_label = (
                            line[len(prefix) :].strip()
                            if line.startswith(prefix)
                            else line.strip()
                        )

        self.source_title = (
            (self.source_title or "").strip()
            or (self.citation_title or "").strip()
            or "FamilySearch"
        )

        if hasattr(fs_sd, "_date") and fs_sd._date:
            self.date = fs_sd._date

    def from_gramps(self, db, citation):
        """Fill this object from an existing Gramps citation."""
        self.id = fs_utilities.get_fsftid(citation)
        self.repository_name = None
        self.source_title = None
        self.citation_title = None
        self.page_or_position = citation.page
        self.confidence_label = None
        self.url = fs_utilities.get_internet_address(citation)
        str_formal = fs_utilities.gramps_date_to_formal(citation.date)
        self.date = deserialize.DateFormal(str_formal)
        self.note_text = ""
        self.collection = None
        self.collection_url = None

        if citation.source_handle:
            s = db.get_source_from_handle(citation.source_handle)
            if s:
                self.source_title = s.title
                if len(s.reporef_list) > 0:
                    dh = s.reporef_list[0].ref
                    d = db.get_repository_from_handle(dh)
                    if d:
                        self.repository_name = d.name

        conf = citation.get_confidence_level()
        if conf == Citation.CONF_VERY_HIGH:
            self.confidence_label = _("Very High")
        elif conf == Citation.CONF_HIGH:
            self.confidence_label = _("High")
        elif conf == Citation.CONF_NORMAL:
            self.confidence_label = _("Normal")
        elif conf == Citation.CONF_LOW:
            self.confidence_label = _("Low")
        elif conf == Citation.CONF_VERY_LOW:
            self.confidence_label = _("Very Low")

        title_note_handle = None
        for nh in citation.note_list:
            n = db.get_note_from_handle(nh)
            if n.type == NoteType.CITATION:
                title_note_handle = nh
                text = n.get()
                pos = text.find("\n")
                if pos > 0:
                    self.note_text = text[pos + 1 :].strip(" \n")
                    self.citation_title = text[:pos]
                else:
                    self.citation_title = text
                break

        for nh in citation.note_list:
            if nh == title_note_handle:
                continue
            n = db.get_note_from_handle(nh)
            self.note_text += n.get()

    def _find_citation(self, db: DbReadBase) -> Citation | None:
        """Return the citation already imported from this FamilySearch source.

        :param db: The database to search.
        :returns: The existing citation, or ``None`` if there is none.
        """
        for handle in db.get_citation_handles():
            citation = db.get_citation_from_handle(handle)
            for attr in citation.get_attribute_list():
                if attr.get_type() == "_FSFTID" and attr.get_value() == self.id:
                    LOG.debug("Citation found for _FSFTID=%s", self.id)
                    return citation
        return None

    def _find_or_create_source(self, db: DbWriteBase, txn: DbTxn) -> Source | None:
        """Return the Gramps source for a citation, creating it when needed.

        :param db: The destination database.
        :param txn: The active import transaction.
        :returns: The source, or ``None`` without a source title.
        """
        repo_handle = None
        if self.repository_name:
            repo_handle = _find_repository_handle_by_name(db, self.repository_name)

            if not repo_handle:
                r = Repository()
                r.set_name(self.repository_name)
                rtype = RepositoryType()
                rtype.set(RepositoryType.WEBSITE)
                r.set_type(rtype)
                if self.repository_name == "FamilySearch":
                    url = Url()
                    url.path = "https://www.familysearch.org/"
                    url.set_type(UrlType.WEB_HOME)
                    r.add_url(url)
                db.add_repository(r, txn)
                db.commit_repository(r, txn)
                repo_handle = r.handle

                # cache it so the next citation does not rescan the db.
                try:
                    _db_cache_get(db, "_grampsfs_repo_by_name_cache")[
                        self.repository_name
                    ] = repo_handle
                except Exception:
                    pass

        src = None
        if self.source_title and not src and self.collection:
            src = db.get_source_from_gramps_id("FS_coll_" + self.collection)

        if not src and self.source_title:
            h = _find_source_handle_by_title(db, self.source_title)
            if h:
                try:
                    src = db.get_source_from_handle(h)
                except Exception:
                    src = None

        if not src and self.source_title:
            src = Source()
            if self.collection:
                src.gramps_id = "FS_coll_" + self.collection
            src.set_title(self.source_title)
            if self.collection:
                attr = SrcAttribute()
                attr.set_type(_("Internet Address"))
                attr.set_value(self.collection_url)
                src.add_attribute(attr)
            db.add_source(src, txn)
            db.commit_source(src, txn)
            if repo_handle:
                rr = RepoRef()
                rr.ref = repo_handle
                rr.set_media_type(SourceMediaType.ELECTRONIC)
                src.add_repo_reference(rr)
            db.commit_source(src, txn)

            # avoid another full scan
            try:
                _db_cache_get(db, "_grampsfs_source_by_title_cache")[
                    self.source_title
                ] = src.handle
            except Exception:
                pass

        return src

    def to_gramps(self, db: DbWriteBase, txn: DbTxn, obj: Person | Family) -> Citation:
        """Attach the matching citation to an object, creating it when needed.

        A citation that was imported before may have been edited since, so only
        its empty fields are filled in.

        :param db: The destination database.
        :param txn: The active import transaction.
        :param obj: The person or family receiving the citation.
        :returns: The new or existing citation.
        """
        citation = self._find_citation(db)
        is_new = citation is None
        if citation is None:
            LOG.debug("Citation not found for _FSFTID=%s; creating", self.id)
            citation = Citation()
            attr = SrcAttribute()
            attr.set_type("_FSFTID")
            attr.set_value(self.id)
            attr.set_privacy(True)
            citation.add_attribute(attr)
            db.add_citation(citation, txn)

        if self.page_or_position and not citation.get_page():
            citation.set_page(self.page_or_position)

        # Every citation has a confidence level, so an existing one is never "empty".
        if is_new and self.confidence_label:
            if self.confidence_label == _("Very High"):
                citation.set_confidence_level(Citation.CONF_VERY_HIGH)
            elif self.confidence_label == _("High"):
                citation.set_confidence_level(Citation.CONF_HIGH)
            elif self.confidence_label == _("Normal"):
                citation.set_confidence_level(Citation.CONF_NORMAL)
            elif self.confidence_label == _("Low"):
                citation.set_confidence_level(Citation.CONF_LOW)
            elif self.confidence_label == _("Very Low"):
                citation.set_confidence_level(Citation.CONF_VERY_LOW)

        if self.date and citation.get_date_object().is_empty():
            citation.date = fs_date_to_gramps_date(self.date)

        if not citation.get_reference_handle():
            src = self._find_or_create_source(db, txn)
            if src:
                citation.set_reference_handle(src.get_handle())

        if self.url:
            u0 = fs_utilities.get_internet_address(citation)
            if not u0:
                attr = SrcAttribute()
                attr.set_type(_("Internet Address"))
                attr.set_value(self.url)
                citation.add_attribute(attr)

        db.commit_citation(citation, txn)

        if self.citation_title or len(self.note_text or ""):
            note = None
            for nh in citation.note_list:
                n = db.get_note_from_handle(nh)
                if n.type == NoteType.CITATION:
                    note = n
            if not note:
                n = Note()
                tags = []
                n.set_type(NoteType(NoteType.CITATION))
                n.append(self.citation_title or "")
                n.append("\n\n")
                tags.append(
                    StyledTextTag(
                        StyledTextTagType.BOLD,
                        True,
                        [(0, len(self.citation_title or ""))],
                    )
                )
                n.append(self.note_text or "")
                n.text.set_tags(tags)
                db.add_note(n, txn)
                db.commit_note(n, txn)
                citation.add_note(n.handle)

        db.commit_citation(citation, txn)

        for ch in obj.citation_list:
            if ch == citation.handle:
                return citation
        obj.add_citation(citation.handle)
        return citation


def attach_citation_to_events(
    db: DbWriteBase,
    txn: DbTxn,
    obj: Person | Family,
    sd_id: str,
    citation: Citation,
) -> None:
    """Attach a citation to imported events explicitly supported by its source.

    :param db: The destination database.
    :param txn: The active import transaction.
    :param obj: The person or family whose events are considered.
    :param sd_id: The FamilySearch source description ID.
    :param citation: The existing citation to attach.
    """
    fs_id = fs_utilities.get_fsftid(obj)
    fs_obj: deserialize.Person | deserialize.Relationship | None
    if isinstance(obj, Person):
        fs_obj = deserialize.Person.index.get(fs_id)
    else:
        fs_obj = deserialize.Relationship._index.get(fs_id)
    if fs_obj is None:
        return

    facts = list(fs_obj.facts)
    cited_ids = {
        fact.id
        for fact in facts
        if fact.id and any(ref.descriptionId == sd_id for ref in fact.sources)
    }
    for ref in fs_obj.sources:
        if ref.descriptionId != sd_id:
            continue
        for tag in ref.tags:
            if tag.conclusionId:
                conclusion_id = tag.conclusionId.removeprefix("#")
                if conclusion_id:
                    cited_ids.add(conclusion_id)
            elif tag.resource:
                matches = [fact for fact in facts if fact.type == tag.resource]
                if len(matches) == 1 and matches[0].id:
                    cited_ids.add(matches[0].id)

    for event_ref in obj.get_event_ref_list():
        event = db.get_event_from_handle(event_ref.ref)
        if (
            event is not None
            and fs_utilities.get_fsftid(event) in cited_ids
            and citation.handle not in event.get_citation_list()
        ):
            event.add_citation(citation.handle)
            db.commit_event(event, txn)


def add_source(
    db: DbWriteBase,
    txn: DbTxn,
    sd_id: str,
    obj: Person | Family,
    existing_citation_handles: Iterable[CitationHandle],
) -> Citation | None:
    """Create a citation and attach it to its owner and supported events.

    :param db: The destination database.
    :param txn: The active import transaction.
    :param sd_id: The FamilySearch source description ID.
    :param obj: The person or family receiving the citation.
    :param existing_citation_handles: The owner's current citation handles.
    :returns: The imported citation, or ``None`` without a source description.
    """
    # `existing_citation_handles` is passed in by callers
    fs_sd = deserialize.SourceDescription._index.get(sd_id)
    if not fs_sd:
        return None
    isrc = IntermediateSource()
    isrc.from_fs(fs_sd, None)
    citation = isrc.to_gramps(db, txn, obj)
    attach_citation_to_events(db, txn, obj, sd_id, citation)
    return citation
