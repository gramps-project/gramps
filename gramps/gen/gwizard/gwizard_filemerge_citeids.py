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
What a citation already says about where its record is, read without any
request to a site: for the GWizard Multi-Archive Citation Scan.

Gaps
----
Every citation falls in one gap (``gap_kind``):

* dangling -- it has an image, but the file is missing on disk (a family
  tree shared without its pictures);
* bare -- it has no image at all;
* thin -- it has an image, but a vague page, date or source;
* none -- nothing to look for.

Record identifiers
------------------
``extract_ids`` finds record identifiers in a citation's page, notes,
attributes, source title and the paths and descriptions of its images:
FamilySearch ARKs and tree person IDs, NARA NAIDs, Chronicling America
pages, Internet Archive items, DPLA and Europeana items, WikiTree and Geni
profiles, Find a Grave memorials and Ancestry collection/record numbers. An
identifier of an installed record source is a record the citation already
cites, so it can be opened (or fetched) directly instead of searched for.

Record types and routing
------------------------
``record_type`` guesses what kind of record a citation is (census,
military, newspaper, ...) from the same text, and ``route`` says which
record sources are worth searching for that kind of record (ROUTE_YES,
ROUTE_MAYBE, ROUTE_NO), so a scan does not spend a site's requests on
citations it cannot help with.

This module has no GTK dependency and reads nothing from the database
itself.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import ntpath
import re
from dataclasses import dataclass
from typing import Iterable

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext

# ------------------------------------------------------------
#
# Gaps
#
# ------------------------------------------------------------
GAP_DANGLING = "dangling"
GAP_BARE = "bare"
GAP_THIN = "thin"
GAP_NONE = "none"
GAPS = (GAP_DANGLING, GAP_BARE, GAP_THIN, GAP_NONE)

# Issue codes (gwizard_filemerge_citationscan) that make a citation "thin".
THIN_CODES = frozenset(
    {
        "no_page",
        "page_fragment",
        "page_source_text",
        "no_date",
        "low_confidence",
        "source_placeholder",
        "source_not_title",
    }
)


def gap_kind(issue_codes: Iterable[str], media_count: int) -> str:
    """
    Return the gap of a citation from its issue codes and how many images
    it has: dangling, bare, thin or none.
    """
    codes = set(issue_codes)
    if "media_missing" in codes:
        return GAP_DANGLING
    if media_count == 0 and codes & {"no_media", "record_no_media"}:
        return GAP_BARE
    if codes & THIN_CODES:
        return GAP_THIN
    return GAP_NONE


def gap_text(gap: str) -> str:
    """Return the name of a gap for the list."""
    return {
        GAP_DANGLING: _("Missing file"),
        GAP_BARE: _("No image"),
        GAP_THIN: _("Thin"),
        GAP_NONE: "",
    }.get(gap, gap)


# ------------------------------------------------------------
#
# Record identifiers
#
# ------------------------------------------------------------
# Kinds of identifier, and the record source (source_id) that knows them.
ID_FS_RECORD = "fs_record"
ID_FS_IMAGE = "fs_image"
ID_FS_PERSON = "fs_person"
ID_NARA = "nara"
ID_LOC_PAGE = "loc_page"
ID_LOC_TITLE = "loc_title"
ID_IA = "ia"
ID_DPLA = "dpla"
ID_EUROPEANA = "europeana"
ID_WIKITREE = "wikitree"
ID_GENI = "geni"
ID_FINDAGRAVE = "findagrave"
ID_BILLIONGRAVES = "billiongraves"
ID_ANCESTRY = "ancestry"

ID_SOURCES: dict[str, str] = {
    ID_FS_RECORD: "familysearch",
    ID_FS_IMAGE: "familysearch",
    ID_FS_PERSON: "familysearch",
    ID_NARA: "nara",
    ID_LOC_PAGE: "loc",
    ID_LOC_TITLE: "loc",
    ID_IA: "ia",
    ID_DPLA: "dpla",
    ID_EUROPEANA: "europeana",
    ID_WIKITREE: "wikitree",
    ID_GENI: "geni",
    ID_FINDAGRAVE: "familysearch",
    ID_BILLIONGRAVES: "familysearch",
    ID_ANCESTRY: "",
}

# Kinds whose key a record source's citation adapter treats as a record the
# citation cites (its record_keys). A FamilySearch record or image ARK is
# not a tree person, which is what the FamilySearch adapter's keys are.
CITED_KINDS = frozenset(
    {
        ID_FS_PERSON,
        ID_NARA,
        ID_LOC_PAGE,
        ID_LOC_TITLE,
        ID_IA,
        ID_DPLA,
        ID_EUROPEANA,
        ID_WIKITREE,
        ID_GENI,
    }
)


# ------------------------------------------------------------
#
# RecordId
#
# ------------------------------------------------------------
@dataclass(frozen=True)
class RecordId:
    """
    One record identifier found in a citation.

    ``key`` is what the record source (``source_id``) is given to open or
    fetch the record; ``url`` is a web address for it, when one can be
    made; ``where`` says where in the citation it was found.
    """

    kind: str
    value: str
    key: str
    url: str = ""
    where: str = ""

    @property
    def source_id(self) -> str:
        """The record source that knows this identifier ('' none)."""
        return ID_SOURCES.get(self.kind, "")

    def label(self) -> str:
        """Return a short description, such as 'NARA NAID 123'."""
        names = {
            ID_FS_RECORD: _("FamilySearch record"),
            ID_FS_IMAGE: _("FamilySearch image"),
            ID_FS_PERSON: _("FamilySearch person"),
            ID_NARA: _("NARA NAID"),
            ID_LOC_PAGE: _("Chronicling America page"),
            ID_LOC_TITLE: _("Newspaper LCCN"),
            ID_IA: _("Internet Archive item"),
            ID_DPLA: _("DPLA item"),
            ID_EUROPEANA: _("Europeana item"),
            ID_WIKITREE: _("WikiTree profile"),
            ID_GENI: _("Geni profile"),
            ID_FINDAGRAVE: _("Find a Grave memorial"),
            ID_BILLIONGRAVES: _("BillionGraves record"),
            ID_ANCESTRY: _("Ancestry record"),
        }
        return f"{names.get(self.kind, self.kind)} {self.value}"


_FS_ARK_RE = re.compile(
    r"ark:/61903/([1-4]):([1-3]):([A-Z0-9]{4}(?:-[A-Z0-9]{2,5}){1,3})", re.I
)
_FS_PERSON_RE = re.compile(
    r"familysearch\.org/(?:tree/person/(?:details/|about/|sources/|memories/)?"
    r"|tree/pedigree/[a-z]+/)([A-Z0-9]{4}-[A-Z0-9]{3,4})\b",
    re.I,
)
# A FamilySearch tree person named in words, as FamilySearch's own citations
# of its tree do: "entry for John Smith, person ID KWQS-BBZ".
_FS_PERSON_ID_RE = re.compile(
    r"\bperson\s+ID[:#]?\s*([A-Z0-9]{4}-[A-Z0-9]{3,4})\b", re.I
)
_NARA_RE = (
    re.compile(r"catalog\.archives\.gov/(?:id|OpaAPI/media)/(\d{3,12})", re.I),
    re.compile(
        r"\b(?:NAID|National\s+Archives\s+Identifier)\s*(?:no\.?|#|:)?\s*(\d{3,12})\b",
        re.I,
    ),
)
_LOC_PAGE_RE = re.compile(
    r"(?:https?://)?chroniclingamerica\.loc\.gov/lccn/"
    r"((?:sn|sf|ca|n)\d{8,10})/(\d{4}-\d{2}-\d{2})/ed-(\d+)(?:/seq-(\d+))?",
    re.I,
)
_LOC_RESOURCE_RE = re.compile(
    r"(?:https?://)?(?:www\.)?loc\.gov/resource/((?:sn|sf|ca|n)\d{8,10})/"
    r"(\d{4}-\d{2}-\d{2})/ed-(\d+)/?(?:\?sp=(\d+))?",
    re.I,
)
_LOC_TITLE_RE = (
    re.compile(
        r"(?:chroniclingamerica\.loc\.gov/lccn/|loc\.gov/item/)((?:sn|sf|ca)\d{8,10})\b",
        re.I,
    ),
    re.compile(r"\bLCCN\s*(?::|#|no\.?)?\s*((?:sn|sf|ca)\s?\d{8,10})\b", re.I),
)
_IA_RE = re.compile(
    r"archive\.org/(?:details|download|stream|embed)/([A-Za-z0-9][A-Za-z0-9._-]{2,99})",
    re.I,
)
_DPLA_RE = re.compile(r"dp\.la/item/([0-9a-f]{32})\b", re.I)
_EUROPEANA_RE = re.compile(
    r"europeana\.eu/(?:portal/)?(?:[a-z]{2}/)?(?:item|record)/(\d+/[A-Za-z0-9_.-]+?)"
    r"(?:\.html)?(?=[\s?#\"'<>)]|$)",
    re.I,
)
_WIKITREE_RE = (
    re.compile(r"wikitree\.com/wiki/(?:Profile:)?([A-Z][A-Za-z'_-]*-\d+)\b"),
    re.compile(r"\bWikiTree(?:\s+(?:ID|profile))?\s*[:#]?\s+([A-Z][A-Za-z'_]*-\d+)\b"),
)
_GENI_RE = re.compile(
    r"geni\.com/(?:people/[^/\s]+/|people/|profile/index/|api/profile-g?)(\d{6,})\b",
    re.I,
)
_FINDAGRAVE_RE = (
    re.compile(
        r"findagrave\.com/(?:memorial/|cgi-bin/fg\.cgi\?[^\s]*id=)(\d{2,12})", re.I
    ),
    re.compile(
        r"Find\s*a\s*Grave[^\n]{0,60}?(?:memorial|ID)\s*(?:ID|#|no\.?)?\s*[:#]?\s*(\d{3,12})\b",
        re.I,
    ),
)
_BILLIONGRAVES_RE = (
    re.compile(
        r"billiongraves\.com/(?:grave/(?:[^/\s]+/)?|record/(?:[^/\s]+/)?|cemetery-record/)(\d+)",
        re.I,
    ),
    re.compile(
        r"Billion\s*Graves[^\n]{0,60}?(?:record|grave|memorial|ID)\s*(?:ID|#|no\.?)?\s*[:#]?\s*(\d{3,12})\b",
        re.I,
    ),
)
_ANCESTRY_RE = (
    re.compile(
        r"ancestry\.[a-z.]+/(?:discoveryui-content/view|search/collections/\d+/records?)"
        r"/(\d+)[:/](\d+)",
        re.I,
    ),
    re.compile(r"\bdbid=(\d+)[^\s]*?\bh=(\d+)", re.I),
    re.compile(r"\b1,(\d{2,6})::(\d{1,12})\b"),
    re.compile(r"ancestry\.[a-z.]+/search/collections/(\d+)(?!/)", re.I),
)


def _add(found: dict[tuple[str, str], RecordId], rid: RecordId) -> None:
    """Keep the first identifier of each (kind, value)."""
    found.setdefault((rid.kind, rid.value.casefold()), rid)


def extract_ids(text: str, where: str = "") -> list[RecordId]:
    """Return the record identifiers in a text, in the order found."""
    found: dict[tuple[str, str], RecordId] = {}
    text = text or ""
    for match in _FS_ARK_RE.finditer(text):
        first, _second, ident = match.groups()
        ark = f"ark:/61903/{match.group(1)}:{match.group(2)}:{ident.upper()}"
        kind = {"3": ID_FS_IMAGE, "4": ID_FS_PERSON}.get(first, ID_FS_RECORD)
        value = ident.upper() if kind == ID_FS_PERSON else ark
        key = value
        _add(
            found,
            RecordId(kind, value, key, f"https://www.familysearch.org/{ark}", where),
        )
    for match in [*_FS_PERSON_RE.finditer(text), *_FS_PERSON_ID_RE.finditer(text)]:
        pid = match.group(1).upper()
        url = f"https://www.familysearch.org/tree/person/details/{pid}"
        _add(found, RecordId(ID_FS_PERSON, pid, pid, url, where))
    for regex in _NARA_RE:
        for match in regex.finditer(text):
            naid = match.group(1)
            url = f"https://catalog.archives.gov/id/{naid}"
            _add(found, RecordId(ID_NARA, naid, naid, url, where))
    for regex in (_LOC_PAGE_RE, _LOC_RESOURCE_RE):
        for match in regex.finditer(text):
            lccn, day, edition, seq = match.groups()
            lccn = lccn.lower()
            url = (
                f"https://chroniclingamerica.loc.gov/lccn/{lccn}/{day}/ed-{edition}/"
                + (f"seq-{seq}/" if seq else "")
            )
            value = f"{lccn} {day} ed-{edition}" + (f" seq-{seq}" if seq else "")
            _add(found, RecordId(ID_LOC_PAGE, value, url, url, where))
    pages = {rid.value.split()[0] for rid in found.values() if rid.kind == ID_LOC_PAGE}
    for regex in _LOC_TITLE_RE:
        for match in regex.finditer(text):
            lccn = match.group(1).replace(" ", "").lower()
            if lccn in pages:
                continue
            url = f"https://chroniclingamerica.loc.gov/lccn/{lccn}/"
            _add(found, RecordId(ID_LOC_TITLE, lccn, lccn, url, where))
    for match in _IA_RE.finditer(text):
        ident = match.group(1).rstrip(".")
        url = f"https://archive.org/details/{ident}"
        _add(found, RecordId(ID_IA, ident, ident, url, where))
    for match in _DPLA_RE.finditer(text):
        ident = match.group(1).lower()
        _add(
            found, RecordId(ID_DPLA, ident, ident, f"https://dp.la/item/{ident}", where)
        )
    for match in _EUROPEANA_RE.finditer(text):
        ident = "/" + match.group(1)
        url = f"https://www.europeana.eu/item{ident}"
        _add(found, RecordId(ID_EUROPEANA, ident, ident, url, where))
    for regex in _WIKITREE_RE:
        for match in regex.finditer(text):
            ident = match.group(1)
            url = f"https://www.wikitree.com/wiki/{ident}"
            _add(found, RecordId(ID_WIKITREE, ident, ident, url, where))
    for match in _GENI_RE.finditer(text):
        ident = match.group(1)
        url = f"https://www.geni.com/people/{ident}"
        _add(found, RecordId(ID_GENI, ident, ident, url, where))
    for regex in _FINDAGRAVE_RE:
        for match in regex.finditer(text):
            ident = match.group(1)
            url = f"https://www.findagrave.com/memorial/{ident}"
            _add(found, RecordId(ID_FINDAGRAVE, ident, ident, url, where))
    for regex in _BILLIONGRAVES_RE:
        for match in regex.finditer(text):
            ident = match.group(1)
            url = f"https://billiongraves.com/grave/{ident}"
            _add(found, RecordId(ID_BILLIONGRAVES, ident, ident, url, where))
    for regex in _ANCESTRY_RE:
        for match in regex.finditer(text):
            groups = match.groups()
            value = ":".join(g for g in groups if g)
            _add(found, RecordId(ID_ANCESTRY, value, value, "", where))
    # A collection alone ("dbid 2442") when the same collection has a record.
    ancestry = [rid for rid in found.values() if rid.kind == ID_ANCESTRY]
    for rid in ancestry:
        if ":" not in rid.value and any(
            other.value.startswith(rid.value + ":") for other in ancestry
        ):
            found.pop((ID_ANCESTRY, rid.value.casefold()), None)
    return list(found.values())


def merge_ids(*groups: Iterable[RecordId]) -> list[RecordId]:
    """Return identifiers from several texts, without repeats."""
    found: dict[tuple[str, str], RecordId] = {}
    for group in groups:
        for rid in group:
            _add(found, rid)
    return list(found.values())


def cited_keys(ids: Iterable[RecordId]) -> dict[str, list[str]]:
    """
    Return, per record source, the keys of the records the identifiers name
    that its citation adapter treats as cited (see CITED_KINDS).
    """
    keys: dict[str, list[str]] = {}
    for rid in ids:
        if rid.kind in CITED_KINDS and rid.source_id:
            listed = keys.setdefault(rid.source_id, [])
            if rid.key not in listed:
                listed.append(rid.key)
    return keys


def ancestry_collection(rid: RecordId) -> str:
    """Return the Ancestry collection number (dbid) of an Ancestry identifier."""
    return rid.value.split(":", 1)[0] if rid.kind == ID_ANCESTRY else ""


# ------------------------------------------------------------
#
# File names
#
# ------------------------------------------------------------
_DATE_IN_NAME_RE = re.compile(r"(1[6-9]\d\d|20[0-4]\d)[-_.](\d\d)[-_.](\d\d)")


def file_name(path: str) -> str:
    """Return the name of a file from a Windows or POSIX path."""
    return ntpath.basename((path or "").replace("/", "\\"))


def file_folder(path: str) -> str:
    """Return the folder of a Windows or POSIX path, as written."""
    text = (path or "").strip()
    if not text:
        return ""
    cut = max(text.rfind("\\"), text.rfind("/"))
    return text[:cut] if cut > 0 else ""


def name_date(text: str) -> str:
    """
    Return an ISO date (YYYY-MM-DD) written in a file name or text, such as
    "Sun_1843-05-01_2.pdf", or ''.
    """
    match = _DATE_IN_NAME_RE.search(text or "")
    if not match:
        return ""
    year, month, day = match.groups()
    if not (1 <= int(month) <= 12 and 1 <= int(day) <= 31):
        return ""
    return f"{year}-{month}-{day}"


# ------------------------------------------------------------
#
# Dates written in a citation's text
#
# ------------------------------------------------------------
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_YEAR = r"(1[5-9]\d\d|20[0-4]\d)"
# "Publication Date: 26/ Apr/ 1898", "Date: 31 Jul 1994", "26 Apr 1898"
_DAY_MONTH_YEAR_RE = re.compile(
    r"\b(\d{1,2})\s*[/ .-]\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
    r"\s*[/ .,-]\s*" + _YEAR + r"\b",
    re.I,
)
# "Year: 1870", "Residence Date: 1850", "Date: 1910", "Publication Year: 1907"
_LABELLED_YEAR_RE = re.compile(
    r"\b(?:year|residence date|publication date|date|event date)\s*:\s*"
    + _YEAR
    + r"\b(?!\s*[-–]\s*\d)",
    re.I,
)
# A year standing alone: not one end of a range ("1906-1967", "1800s-current").
# A span of years ("1906-1967", "1773 - 2007", "ca. 1949-ca. 1949",
# "1930-Current"), removed before looking for a lone year.
_RANGE_RE = re.compile(
    r"(?:ca\.?\s*)?\b"
    + _YEAR
    + r"s?\s*[-–]\s*(?:ca\.?\s*)?(?:"
    + _YEAR[1:-1]
    + r"|current|present)\b",
    re.I,
)
_LONE_YEAR_RE = re.compile(
    r"(?<![\d\-–/])\b"
    + _YEAR
    + r"\b(?!s)(?![-–/]\d)(?!\s*[-–]\s*(?:\d|current|present))",
    re.I,
)


def text_date(*texts: str) -> str:
    """
    Return the date a citation's text gives (its page first, then its
    source title): an ISO date (YYYY-MM-DD) when day and month are
    written, else a year (YYYY), else ''. Collection ranges such as
    "1906-1967" are not dates.
    """
    for text in texts:
        text = text or ""
        match = _DAY_MONTH_YEAR_RE.search(text)
        if match:
            day, month, year = match.groups()
            if 1 <= int(day) <= 31:
                return f"{year}-{_MONTHS[month[:3].lower()]:02d}-{int(day):02d}"
        match = _LABELLED_YEAR_RE.search(text)
        if match:
            return match.group(1)
        iso = name_date(text)
        if iso:
            return iso
    for text in texts:
        text = _RANGE_RE.sub(" ", text or "")
        years = {m.group(1) for m in _LONE_YEAR_RE.finditer(text)}
        if len(years) == 1:
            return years.pop()
    return ""


def years_in(text: str) -> list[int]:
    """Return every year written in a text (ranges give both ends)."""
    return [int(y) for y in re.findall(r"\b" + _YEAR + r"\b", text or "")]


# ------------------------------------------------------------
#
# Record types
#
# ------------------------------------------------------------
TYPE_CENSUS = "census"
TYPE_MILITARY = "military"
TYPE_NEWSPAPER = "newspaper"
TYPE_VITAL = "vital"
TYPE_CHURCH = "church"
TYPE_IMMIGRATION = "immigration"
TYPE_LAND = "land"
TYPE_CEMETERY = "cemetery"
TYPE_DIRECTORY = "directory"
TYPE_PHOTO = "photo"
TYPE_BOOK = "book"
TYPE_TREE = "tree"
TYPE_OTHER = "other"

# Checked in this order; the first that matches is the type.
_TYPE_WORDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        TYPE_TREE,
        re.compile(
            r"\b(member trees?|public member|family ?tree(?! maker)|wikitree|geni\b|"
            r"family ?search family tree|world ?tree|one ?world ?tree)",
            re.I,
        ),
    ),
    (TYPE_CENSUS, re.compile(r"\b(census|enumeration district|schedule)\b", re.I)),
    (
        TYPE_MILITARY,
        re.compile(
            r"\b(military|army|navy|marine|soldiers?|sailors?|regiment|volunteers?|"
            r"civil war|revolutionary war|war of 1812|world war|wwi+|draft|"
            r"enlistment|service records?|service number|pension|veterans?|muster|"
            r"bounty land|infantry|cavalry|artillery|battalion|militia)\b",
            re.I,
        ),
    ),
    (
        TYPE_NEWSPAPER,
        re.compile(
            r"\b(newspapers?|obituar(?:y|ies)|gazette|herald|tribune|chronicle|"
            r"courier|daily|weekly|journal|times|sun|post|chroniclingamerica|"
            r"death notice|funeral notice)\b",
            re.I,
        ),
    ),
    (
        TYPE_IMMIGRATION,
        re.compile(
            r"\b(passengers?|immigra\w*|emigra\w*|naturali[sz]\w*|ship manifests?|alien|"
            r"arrivals?|passports?|border crossings?|declaration of intention)\b",
            re.I,
        ),
    ),
    (
        TYPE_CHURCH,
        re.compile(
            r"\b(church|parish|baptisms?|christenings?|burials? register|"
            r"kirchenbuch|registri|parrocchi\w*|diocese|synagogue|congregation)\b",
            re.I,
        ),
    ),
    (
        TYPE_VITAL,
        re.compile(
            r"\b(birth|marriage|death|divorce)s?\b.{0,30}\b(certificates?|records?|"
            r"registers?|index|licen[cs]es?|returns?)\b|\bvital records?\b|"
            r"\bcivil registration\b|\bstato civile\b|\bsocial security\b",
            re.I,
        ),
    ),
    (
        TYPE_CEMETERY,
        re.compile(
            r"\b(cemeter(?:y|ies)|graves?|gravestones?|headstones?|burials?|"
            r"interments?|find ?a ?grave|billiongraves|tombstones?)\b",
            re.I,
        ),
    ),
    (
        TYPE_LAND,
        re.compile(
            r"\b(land|deeds?|probate|last will|will books?|estates?|court|tax|homestead|patents?|"
            r"guardianship|affidavits?|affadavits?)\b",
            re.I,
        ),
    ),
    (
        TYPE_DIRECTORY,
        re.compile(
            r"\b(directory|directories|yearbooks?|city dir\w*|rosters?)\b", re.I
        ),
    ),
    (
        TYPE_PHOTO,
        re.compile(
            r"\b(photos?|photographs?|portraits?|pictures?|snapshots?|tintypes?|"
            r"daguerreotypes?)\b",
            re.I,
        ),
    ),
    (
        TYPE_BOOK,
        re.compile(
            r"\b(books?|histor(?:y|ies)|genealog(?:y|ies)|biograph\w*|memoirs?|"
            r"family stories|stories of|published|volume|vol\.)\b",
            re.I,
        ),
    ),
)

# Ancestry collections (dbid) whose record type is known, for citations that
# give only an Ancestry record. Extend as needed.
ANCESTRY_TYPES: dict[str, str] = {
    "8054": TYPE_CENSUS,  # 1850 US census
    "7667": TYPE_CENSUS,  # 1860
    "7163": TYPE_CENSUS,  # 1870
    "6742": TYPE_CENSUS,  # 1880
    "7602": TYPE_CENSUS,  # 1900
    "7884": TYPE_CENSUS,  # 1910
    "6061": TYPE_CENSUS,  # 1920
    "6224": TYPE_CENSUS,  # 1930
    "2442": TYPE_CENSUS,  # 1940
    "6482": TYPE_MILITARY,  # WWI draft registration cards
    "4654": TYPE_MILITARY,  # Civil War pension index
    "3693": TYPE_VITAL,  # Social Security Death Index
    "60525": TYPE_CEMETERY,  # Find a Grave index
    "2469": TYPE_DIRECTORY,  # US city directories
}

_ID_TYPES: dict[str, str] = {
    ID_FS_PERSON: TYPE_TREE,
    ID_WIKITREE: TYPE_TREE,
    ID_GENI: TYPE_TREE,
    ID_LOC_PAGE: TYPE_NEWSPAPER,
    ID_LOC_TITLE: TYPE_NEWSPAPER,
    ID_FINDAGRAVE: TYPE_CEMETERY,
    ID_BILLIONGRAVES: TYPE_CEMETERY,
}

# Sources whose records are people in an online tree (profiles), not records.
TREE_SOURCES = frozenset(
    source
    for kind, kind_type in _ID_TYPES.items()
    if kind_type == TYPE_TREE and (source := ID_SOURCES.get(kind))
)


def record_type(text: str, ids: Iterable[RecordId] = ()) -> str:
    """
    Return the kind of record a citation is, from its text (source title,
    page, image descriptions and file names) and its identifiers.
    """
    # "Sun_1843-05-01" is a file name: underscores separate its words.
    text = (text or "").replace("_", " ")
    for regex_type, regex in _TYPE_WORDS:
        if regex.search(text):
            return regex_type
    for rid in ids:
        if rid.kind in _ID_TYPES:
            return _ID_TYPES[rid.kind]
        if rid.kind == ID_ANCESTRY:
            found = ANCESTRY_TYPES.get(ancestry_collection(rid))
            if found:
                return found
    return TYPE_OTHER


def citation_record_type(
    title: str, page: str, media_texts: Iterable[str] = (), ids: Iterable[RecordId] = ()
) -> str:
    """
    Return the kind of record a citation is: from its source title and page
    first; only when those say nothing, from its images' descriptions and
    file names (never the folders they were in: a folder called "Family
    Tree" says nothing about the record), then from its identifiers.
    """
    ids = list(ids)
    kind = record_type("\n".join((title or "", page or "")))
    if kind != TYPE_OTHER:
        return kind
    names = "\n".join(file_name(text) for text in media_texts if text)
    return record_type(names, ids)


def type_text(kind: str) -> str:
    """Return the name of a record type for the list."""
    return {
        TYPE_CENSUS: _("Census"),
        TYPE_MILITARY: _("Military"),
        TYPE_NEWSPAPER: _("Newspaper"),
        TYPE_VITAL: _("Vital"),
        TYPE_CHURCH: _("Church"),
        TYPE_IMMIGRATION: _("Immigration"),
        TYPE_LAND: _("Land/court"),
        TYPE_CEMETERY: _("Cemetery"),
        TYPE_DIRECTORY: _("Directory"),
        TYPE_PHOTO: _("Photo"),
        TYPE_BOOK: _("Book"),
        TYPE_TREE: _("Tree"),
        TYPE_OTHER: _("Other"),
    }.get(kind, kind)


# ------------------------------------------------------------
#
# Routing
#
# ------------------------------------------------------------
ROUTE_YES = "yes"
ROUTE_MAYBE = "maybe"
ROUTE_NO = "no"

# Record type -> record sources worth searching, and how strongly. A source
# not named is ROUTE_NO for that type; a type not named (TYPE_OTHER) is
# ROUTE_MAYBE for every source.
ROUTES: dict[str, dict[str, str]] = {
    TYPE_CENSUS: {"familysearch": ROUTE_YES, "nara": ROUTE_MAYBE, "ia": ROUTE_MAYBE},
    TYPE_MILITARY: {
        "nara": ROUTE_YES,
        "familysearch": ROUTE_YES,
        "ia": ROUTE_MAYBE,
        "dpla": ROUTE_MAYBE,
        "loc": ROUTE_MAYBE,
    },
    TYPE_NEWSPAPER: {
        "loc": ROUTE_YES,
        "dpla": ROUTE_MAYBE,
        "ia": ROUTE_MAYBE,
        "europeana": ROUTE_MAYBE,
    },
    TYPE_VITAL: {
        "familysearch": ROUTE_YES,
        "europeana": ROUTE_MAYBE,
        "dpla": ROUTE_MAYBE,
        "ia": ROUTE_MAYBE,
    },
    TYPE_CHURCH: {"familysearch": ROUTE_YES, "europeana": ROUTE_YES, "ia": ROUTE_MAYBE},
    TYPE_IMMIGRATION: {
        "familysearch": ROUTE_YES,
        "nara": ROUTE_YES,
        "europeana": ROUTE_MAYBE,
    },
    TYPE_LAND: {
        "familysearch": ROUTE_YES,
        "nara": ROUTE_MAYBE,
        "dpla": ROUTE_MAYBE,
        "ia": ROUTE_MAYBE,
    },
    TYPE_CEMETERY: {
        "familysearch": ROUTE_MAYBE,
        "wikitree": ROUTE_MAYBE,
        "geni": ROUTE_MAYBE,
        "dpla": ROUTE_MAYBE,
    },
    TYPE_DIRECTORY: {"ia": ROUTE_YES, "dpla": ROUTE_YES, "loc": ROUTE_MAYBE},
    TYPE_PHOTO: {
        "wikitree": ROUTE_YES,
        "geni": ROUTE_YES,
        "dpla": ROUTE_YES,
        "europeana": ROUTE_YES,
        "loc": ROUTE_MAYBE,
        "ia": ROUTE_MAYBE,
    },
    TYPE_BOOK: {
        "ia": ROUTE_YES,
        "dpla": ROUTE_YES,
        "loc": ROUTE_MAYBE,
        "europeana": ROUTE_MAYBE,
    },
    TYPE_TREE: {"wikitree": ROUTE_YES, "geni": ROUTE_YES, "familysearch": ROUTE_YES},
}


# The record sources the table knows; any other is ROUTE_MAYBE for every type.
ROUTED_SOURCES = frozenset(sid for table in ROUTES.values() for sid in table)


def route(kind: str, source_id: str, ids: Iterable[RecordId] = ()) -> str:
    """
    Return whether a record source is worth searching for a citation of this
    record type: ROUTE_YES, ROUTE_MAYBE or ROUTE_NO. A citation naming one
    of the source's records is always ROUTE_YES; a source the table does not
    know (a new archive) is ROUTE_MAYBE.
    """
    if any(rid.source_id == source_id for rid in ids):
        return ROUTE_YES
    table = ROUTES.get(kind)
    if table is None or source_id not in ROUTED_SOURCES:
        return ROUTE_MAYBE
    return table.get(source_id, ROUTE_NO)


def route_text(level: str) -> str:
    """Return how a route reads in a tooltip."""
    return {
        ROUTE_YES: _("a good place to look"),
        ROUTE_MAYBE: _("worth a look"),
        ROUTE_NO: _("unlikely to have this kind of record"),
    }.get(level, level)
