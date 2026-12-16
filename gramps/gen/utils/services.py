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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Service directory: local file routes are never remote account permissions."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass
from enum import Enum, Flag, auto
from unicodedata import combining, normalize
from urllib.parse import urlsplit

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.utils.recordsearch import KEYED_METHODS

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# Transfer
# -------------------------------------------------------------------------
class Transfer(Flag):
    """Directions are from the desktop user's perspective."""

    NONE = 0
    IMPORT = auto()
    EXPORT = auto()
    BOTH = IMPORT | EXPORT


# -------------------------------------------------------------------------
# ServiceTask
# -------------------------------------------------------------------------
class ServiceTask(Enum):
    """Desktop actions, never a claim of external account or plan eligibility."""

    ALL = "all"
    SEARCH = "search"
    NO_KEY = "no-key"
    KEY = "key"
    ACCOUNT = "account"
    HINTS = "hints"
    PROFILE = "profile"
    COMPARE = "compare"
    EXCHANGE = "exchange"
    INDEX = "index"
    GEDCOM = "gedcom"
    XML = "xml"
    PUBLISH = "publish"
    CONDITIONAL = "conditional"


# -------------------------------------------------------------------------
# Service
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class Service:
    """Only offer a local action when it has a known desktop implementation."""

    name: str
    site: str
    files: Transfer = Transfer.NONE
    guidance: str = ""
    search: str = ""
    conditional: bool = False
    xml: bool = False
    local_index: bool = False
    publish: bool = False
    additional_searches: tuple[str, ...] = ()
    sections: tuple[ServiceTask, ...] = ()

    @property
    def methods(self) -> tuple[str, ...]:
        """List actual search destinations, in the order shown on both cards."""
        return (self.search, *self.additional_searches) if self.search else ()

    @property
    def tasks(self) -> frozenset[ServiceTask]:
        """Derive the directory filters from the routes offered for this entry."""
        if self.conditional:
            return frozenset((ServiceTask.ALL, ServiceTask.CONDITIONAL))
        tasks = {ServiceTask.ALL, *self.sections}
        for method in self.methods:
            tasks.add(ServiceTask.SEARCH)
            tasks.add(
                ServiceTask.KEY if method in KEYED_METHODS else ServiceTask.NO_KEY
            )
            if method == "match":
                tasks.add(ServiceTask.HINTS)
            if method in ("wiki_id", "geni"):
                tasks.add(ServiceTask.PROFILE)
        if Transfer.IMPORT in self.files:
            tasks.add(ServiceTask.COMPARE)
        if Transfer.BOTH in self.files:
            tasks.add(ServiceTask.EXCHANGE)
        if self.local_index:
            tasks.add(ServiceTask.INDEX)
        if self.publish:
            tasks.add(ServiceTask.PUBLISH)
        if Transfer.EXPORT in self.files:
            tasks.add(ServiceTask.GEDCOM)
            if self.xml:
                tasks.add(ServiceTask.XML)
        return frozenset(tasks)


def _fold(value: str) -> str:
    """Match names and hosts independently of case and combining accents."""
    return "".join(
        letter
        for letter in normalize("NFKD", value.casefold())
        if not combining(letter)
    )


def matching_services(query: str, task: ServiceTask) -> tuple[Service, ...]:
    """Combine local name or hostname terms and one task without any requests."""
    query = query.strip()
    address = query.lower().startswith(("https://", "http://", "//"))
    if address:
        try:
            parts = urlsplit(query)
            host = parts.hostname
            if not host or parts.username is not None:
                return ()
            query = host.removeprefix("www.").rstrip(".")
        except ValueError:
            return ()
    terms = _fold(query).split()
    matches: list[Service] = []
    for service in SERVICES:
        if task not in service.tasks:
            continue
        hostname = service.site.partition("/")[0]
        if address:
            if query == hostname.lower().removeprefix("www."):
                matches.append(service)
            continue
        text = _fold(service.name + " " + hostname)
        if all(term in text for term in terms):
            matches.append(service)
    return tuple(sorted(matches, key=lambda item: _fold(item.name)))


_ACCOUNT = _(
    "Use the provider's own account controls. No automatic hints or synchronisation here."
)
_ARCHIVE = _(
    "Search the catalogue on the website. No direct desktop search is configured."
)
_DNA = _("No DNA files are read or transmitted. A DNA test file is not a GEDCOM tree.")
_HOST = _("Check the version, extensions and permissions on your own server.")
_CONDITIONAL = _(
    "Connection not confirmed. Verify current service availability and file support first."
)
_BOTH = Transfer.BOTH
_IN = Transfer.IMPORT
_OUT = Transfer.EXPORT

SERVICES = (
    Service(
        "Ancestry",
        "www.ancestry.com.au",
        _BOTH,
        _(
            "Use a tree you own. Online hints, media and account access are not transferred with a GEDCOM."
        ),
    ),
    Service(
        "MyHeritage",
        "www.myheritage.com",
        _BOTH,
        _(
            "Check tree ownership and plan limits. Smart Matches are not imported through this route."
        ),
    ),
    Service(
        "FamilySearch",
        "www.familysearch.org",
        _OUT,
        _(
            "Manage sign-in or review a linked profile. Historical record hints require approved access. Uploading a file does not synchronise Family Tree."
        ),
        sections=(ServiceTask.ACCOUNT, ServiceTask.HINTS),
    ),
    Service(
        "Findmypast",
        "www.findmypast.com.au",
        _BOTH,
        _(
            "Review the selected tree and living-person options. Provider hints remain on the website."
        ),
    ),
    Service(
        "Geneanet",
        "en.geneanet.org",
        _BOTH,
        _(
            "Check whether an upload will replace your existing online tree before proceeding."
        ),
    ),
    Service("TheGenealogist / TreeView", "www.thegenealogist.co.uk", _BOTH, _ACCOUNT),
    Service(
        "Genes Reunited",
        "www.genesreunited.co.uk",
        _BOTH,
        _("Back up your online tree before replacing it with an uploaded file."),
    ),
    Service("Filae", "www.filae.com", _BOTH, _ACCOUNT),
    Service("Storied", "storied.com", _OUT, _ACCOUNT),
    Service("ArkivDigital", "www.arkivdigital.net", _BOTH, _ACCOUNT),
    Service(
        "Geni",
        "www.geni.com",
        _BOTH,
        _(
            "Search by name or numeric profile ID with an authorised Geni access token. Compare birth and death details for public profiles marked deceased. No tree writes or automatic merges."
        ),
        search="geni",
        additional_searches=("geni_search",),
    ),
    Service(
        "WikiTree",
        "www.wikitree.com",
        _BOTH,
        _(
            "Search by name or WikiTree ID, then choose relatives or trace a branch. Only public or open profiles marked non-living are shown. No automatic suggestions or tree updates."
        ),
        "wiki",
        additional_searches=("wiki_id",),
    ),
    Service(
        "WeRelate",
        "www.werelate.org",
        _BOTH,
        _("Review shared-tree changes and the scope of downloaded records."),
    ),
    Service("RootsFinder", "www.rootsfinder.com", _BOTH, _ACCOUNT),
    Service("MyTrees.com", "www.mytrees.com", _BOTH, _ACCOUNT),
    Service(
        "Family Echo",
        "www.familyecho.com",
        _BOTH,
        _("Select GEDCOM rather than FamilyScript or an HTML copy."),
    ),
    Service(
        "Genealogy Online / Genealogie Online",
        "www.genealogieonline.nl/en/",
        _BOTH,
        _(
            "Search people by name, or download an authorised GEDCOM into memory and filter it on this computer. Each operation needs a Genealogy Online access token. Neither fetches website hints nor publishes your tree."
        ),
        search="publication_people",
        additional_searches=("genealogy_online",),
    ),
    Service("Heredis Online", "online.heredis.com", _OUT, _ACCOUNT),
    Service(
        "GEDBAS",
        "gedbas.genealogy.net",
        _BOTH,
        _(
            "Publish a reviewed branch with your GEDBAS API key, or use the separate local file assistants. Publishing is not synchronisation."
        ),
        publish=True,
    ),
    Service(
        "MyRootsMagic",
        "sites.rootsmagic.com",
        guidance=_("Use the publisher's desktop software for website publication."),
    ),
    Service("Famberry", "www.famberry.com", _IN, _ACCOUNT),
    Service("Treemily", "treemily.com", _BOTH, _ACCOUNT),
    Service(
        "ZoomPast",
        "www.zoompast.com",
        _BOTH,
        _("Select an extracted GEDCOM, not an unreviewed website archive."),
    ),
    Service("FamTwig", "famtwig.com", _BOTH, _ACCOUNT),
    Service("Generation Archives", "www.generationarchives.com", _BOTH, _ACCOUNT),
    Service("MyRooots / My rOoOts", "myrooots.app", _BOTH, _ACCOUNT),
    Service("Roots", "rootsfamily.org/en/", _OUT, _ACCOUNT),
    Service(
        "Leaves",
        "leaves.family",
        _BOTH,
        _(
            "A remote AI connection is distinct from file exchange. No AI access is granted here."
        ),
    ),
    Service(
        "Gramps Web",
        "www.grampsweb.org",
        _BOTH,
        _(
            "Prefer native Gramps XML. Manage synchronisation through the Gramps Web add-on for your own server."
        ),
        xml=True,
    ),
    Service("webtrees", "webtrees.net", _BOTH, _HOST),
    Service(
        "TNG / The Next Generation of Genealogy Sitebuilding",
        "tngsitebuilding.com",
        _BOTH,
        _HOST,
    ),
    Service("HuMo-genealogy", "github.com/HuubMons/HuMo-genealogy", _BOTH, _HOST),
    Service("GeneWeb", "geneweb.tuxfamily.org/wiki/GeneWeb", _BOTH, _HOST),
    Service(
        "Betty",
        "betty.readthedocs.io/stable/",
        _OUT,
        _("Review the publication scope before generating a public site."),
        xml=True,
    ),
    Service(
        "Genea.app",
        "www.genea.app",
        _BOTH,
        _("Review repository visibility before using any separate Git connection."),
    ),
    Service(
        "MapMyRoots",
        "mapmyroots.com",
        _BOTH,
        _(
            "Check for missing sources, citations and media after conversion. Keep the original."
        ),
    ),
    Service(
        "Trove",
        "trove.nla.gov.au",
        guidance=_(
            "Search newspaper and gazette listings with your own approved Trove API key. Citations keep the article link, not the listing text."
        ),
        search="trove",
    ),
    Service(
        "Open Archives / Open Archieven",
        "www.openarchieven.nl/en/",
        guidance=_(
            "Find matches, births, marriages or deaths. Compare participants separately. Browse collections and inventories without sending a name, search transcriptions or read a page by ID."
        ),
        search="archives",
        additional_searches=(
            "match",
            "archive_births",
            "archive_marriages",
            "archive_deaths",
            "archive_record",
            "transcriptions",
            "transcription_page",
        ),
    ),
    Service(
        "FreeBMD",
        "www.freebmd.org.uk",
        _IN,
        _(
            "Review downloaded CSV or TSV results locally. Use Import only for a GEDCOM file, not a results spreadsheet."
        ),
        local_index=True,
    ),
    Service(
        "UK National Archives / Discovery",
        "discovery.nationalarchives.gov.uk",
        guidance=_(
            "Search catalogue descriptions and references. Digitised content may be held separately."
        ),
        search="discovery",
    ),
    Service(
        "US National Archives Catalog / NARA",
        "catalog.archives.gov",
        guidance=_(
            "Search archival descriptions with your own National Archives Catalog API key. No images or files are downloaded."
        ),
        search="nara",
    ),
    Service(
        "Library of Congress",
        "www.loc.gov",
        guidance=_(
            "Item catalogue search. Requests may be refused or rate limited. No images are downloaded."
        ),
        search="library",
    ),
    Service(
        "Digital Public Library of America / DPLA",
        "dp.la",
        guidance=_(
            "Search item titles and holding institutions with your DPLA API key. Follow the item link to check the original and its rights."
        ),
        search="dpla",
    ),
    Service(
        "Europeana",
        "www.europeana.eu",
        guidance=_(
            "Search collection titles and contributing institutions with your own Europeana API key. Check rights on the item page."
        ),
        search="europeana",
    ),
    Service(
        "Archives Portal Europe",
        "www.archivesportaleurope.net",
        guidance=_(
            "Search archival descriptions or names of people, families and organisations with your portal API key. Check the repository and reference in the portal before citing."
        ),
        search="ape_records",
        additional_searches=("ape_names",),
    ),
    Service(
        "Gallica / Bibliothèque nationale de France",
        "gallica.bnf.fr",
        guidance=_(
            "Search Gallica metadata by keywords, title or creator. Open the original to check the document and its rights. No scans are downloaded."
        ),
        search="gallica",
    ),
    Service(
        "Internet Archive",
        "archive.org",
        guidance=_(
            "Find item titles and identifiers. No books or media are downloaded."
        ),
        search="archive",
    ),
    Service(
        "DigitalNZ",
        "digitalnz.org",
        guidance=_(
            "Search public metadata. Check rights and attribution with the holding institution."
        ),
        search="digitalnz",
    ),
    Service(
        "Papers Past",
        "paperspast.natlib.govt.nz",
        guidance=_(
            "Search the Papers Past subset available through DigitalNZ. This does not search the full website."
        ),
        search="paperspast",
    ),
    Service(
        "Riksarkivet / Swedish National Archives",
        "riksarkivet.se",
        guidance=_(
            "Search public descriptions and register entries. Only an explicitly identified child is compared by name."
        ),
        search="riksarkivet",
    ),
    Service(
        "Finna",
        "www.finna.fi",
        guidance=_(
            "Search collection titles and institutions. If the API refuses access, use the website."
        ),
        search="finna",
    ),
    Service("FamilyTreeDNA", "www.familytreedna.com", guidance=_DNA),
    Service("GEDmatch", "www.gedmatch.com", _OUT, _DNA),
    Service("Living DNA", "livingdna.com", guidance=_DNA),
    Service("23andMe", "www.23andme.org", guidance=_DNA),
    Service("Find a Grave", "www.findagrave.com", guidance=_ARCHIVE),
    Service("BillionGraves", "billiongraves.com", guidance=_ARCHIVE),
    Service(
        "TribalPages", "www.tribalpages.com", guidance=_CONDITIONAL, conditional=True
    ),
    Service(
        "OneGreatFamily",
        "www.onegreatfamily.com",
        guidance=_CONDITIONAL,
        conditional=True,
    ),
    Service("Treelines", "www.treelines.com", guidance=_CONDITIONAL, conditional=True),
)

SERVICES_BY_NAME = {service.name: service for service in SERVICES}
