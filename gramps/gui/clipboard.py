#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
#
# This program is free software; you can redistribute it and/or modiy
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

# ------------------------------------------------------------------------
#
# standard python modules
#
# ------------------------------------------------------------------------
import pickle
from secrets import token_bytes
import os
import unicodedata
import logging
from copy import deepcopy
from collections.abc import Callable, Iterator, Sequence
from typing import Any
from xml.sax.saxutils import escape
from time import monotonic
from gramps.gen.config import config

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import GObject
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import GdkPixbuf
from gi.repository import Pango
import cairo

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import IMAGE_DIR, URL_MANUAL_PAGE
from gramps.gen.lib import NoteType
from gramps.gen.lib.serialize import read_native_value
from gramps.gen.datehandler import get_date, displayer as date_displayer
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gen.errors import WindowActiveError, HandleError
from gramps.gen.types import AnyGrampsID, AnyHandle
from .display import display_help
from .managedwindow import ManagedWindow
from .glade import Glade
from .ddtargets import DdTargets
from .makefilter import make_filter
from .utils import is_right_click, no_match_primary_mask
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gui.widgets.multitreeview import MultiTreeView

_ = glocale.translation.sgettext

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Navigation" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Using_the_Clipboard", "manual")
clipdb = None  # current db to avoid different transient dbs during db change
LOG = logging.getLogger(".Clipboard")

# -------------------------------------------------------------------------
#
# icons used in the object listing
#
# -------------------------------------------------------------------------

theme = Gtk.IconTheme.get_default()
theme.prepend_search_path(IMAGE_DIR)
LINK_PIC = GdkPixbuf.Pixbuf.new_from_file(os.path.join(IMAGE_DIR, "stock_link.png"))
OBJ2ICON = {
    "media": "gramps-media",
    "note": "gramps-notes",
    "person": "gramps-person",
    "place": "gramps-place",
    "address": "gramps-address",
    "attribute": "gramps-attribute",
    "event": "gramps-event",
    "family": "gramps-family",
    "location": "geo-place-link",
    "name": "geo-show-person",
    "repository": "gramps-repository",
    "source": "gramps-source",
    "citation": "gramps-citation",
    "dnatest": "gramps-dna-test",
    "text": "gramps-font",
    "url": "gramps-geo",
}


def obj2icon(target):
    return OBJ2ICON[target] if target in OBJ2ICON else None


ICONS = {}
for name, icon in OBJ2ICON.items():
    ICONS[name] = theme.load_icon(icon, 16, 0)


# -------------------------------------------------------------------------
#
# Local functions
#
# -------------------------------------------------------------------------
def map2class(target):
    _d_ = {
        "person-link": ClipPersonLink,
        "family-link": ClipFamilyLink,
        "personref": ClipPersonRef,
        "childref": ClipChildRef,
        "source-link": ClipSourceLink,
        "citation-link": ClipCitation,
        "dnatest-link": ClipDNATest,
        "repo-link": ClipRepositoryLink,
        "pevent": ClipEvent,
        "eventref": ClipEventRef,
        "media": ClipMediaObj,
        "mediaref": ClipMediaRef,
        "place-link": ClipPlace,
        "placeref": ClipPlaceRef,
        "note-link": ClipNote,
        "TEXT": ClipText,
        "paddr": ClipAddress,
        "pattr": ClipAttribute,
        "fattr": ClipFamilyAttribute,
        "fevent": ClipFamilyEvent,
        "location": ClipLocation,
        "url": ClipUrl,
        "name": ClipName,
        "placename": ClipPlaceName,
        "surname": ClipSurname,
        "reporef": ClipRepoRef,
        "sattr": ClipSourceAttribute,
        "dnaattr": ClipDNAAttribute,
        "sharedancestor": ClipSharedAncestor,
    }
    return _d_[target] if target in _d_ else None


def obj2class(target):
    _d_ = {
        "Person": ClipPersonLink,
        "Family": ClipFamilyLink,
        "Source": ClipSourceLink,
        "Citation": ClipCitation,
        "DNATest": ClipDNATest,
        "Repository": ClipRepositoryLink,
        "Event": ClipEvent,
        "Media": ClipMediaObj,
        "Place": ClipPlace,
        "Note": ClipNote,
    }
    return _d_[target] if target in _d_ else None


OBJ2TARGET = {
    "Person": Gdk.atom_intern("person-link", False),
    "Family": Gdk.atom_intern("family-link", False),
    "Source": Gdk.atom_intern("source-link", False),
    "Citation": Gdk.atom_intern("citation-link", False),
    "Repository": Gdk.atom_intern("repo-link", False),
    "Event": Gdk.atom_intern("pevent", False),
    "Media": Gdk.atom_intern("media", False),
    "Place": Gdk.atom_intern("place-link", False),
    "Note": Gdk.atom_intern("note-link", False),
    "DNATest": Gdk.atom_intern("dnatest-link", False),
}


def obj2target(target):
    return OBJ2TARGET[target] if target in OBJ2TARGET else None


def model_contains(model, data):
    """
    Returns True if data is a row in model.
    """
    # check type and value
    # data[0] is type of drop item, data[1] is Clip object
    for row in model:
        if isinstance(data[1], ClipObjWrapper):
            # Separate reference snapshots may share the same visible summary.
            same = False
        elif data[0] == "TEXT":
            same = (row[0] == data[0]) and (row[1]._value == data[1]._value)
        else:
            # FIXME: too restrictive, birth and death won't both copy
            same = (
                (row[0] == data[0])
                and (row[1]._title == data[1]._title)
                and (row[1]._handle == data[1]._handle)
                and (row[3] == data[3])
                and (row[4] == data[4])
                and (row[1]._origin_db is data[1]._origin_db)
            )
        if same:
            return True
    return False


def copied_reading_lines(value: Any) -> Iterator[str]:
    """Read detached saved state with ordered nested fields and literal links."""
    stack: list[tuple[Any, str, int, frozenset[int]]] = [
        (value, _("Copied data"), 0, frozenset())
    ]
    while stack:
        current, label, depth, ancestors = stack.pop()
        prefix = "  " * depth
        if isinstance(current, (dict, list, tuple)) or hasattr(
            current, "get_object_state"
        ):
            if id(current) in ancestors:
                yield prefix + label + ": " + _("Cycle in copied value")
                continue
            lineage = ancestors | {id(current)}
            schema = {}
            if hasattr(current, "get_object_state"):
                kind = current.__class__.__name__
                from gramps.gen.lib import Date, GrampsType

                display = (
                    date_displayer.display(current)
                    if isinstance(current, Date)
                    else str(current) if isinstance(current, GrampsType) else _(kind)
                )
                yield prefix + label + ": " + display
                if hasattr(current, "get_schema"):
                    schema = current.get_schema().get("properties", {})
                current = current.get_object_state()
            elif isinstance(current, (list, tuple)):
                yield prefix + label + ": " + (_("Empty list") if not current else "")
            else:
                yield prefix + label + ":"
            if isinstance(current, dict):
                children = [
                    (item, schema.get(key, {}).get("title", key), depth + 1, lineage)
                    for key, item in current.items()
                ]
            else:
                children = [
                    (item, _("Occurrence %d") % (index + 1), depth + 1, lineage)
                    for index, item in enumerate(current)
                ]
            stack.extend(reversed(children))
        else:
            rendered = _("Not set") if current is None else str(current)
            yield prefix + label + ": " + rendered


# -------------------------------------------------------------------------
#
# wrapper classes to provide object specific listing in the ListView
#
# -------------------------------------------------------------------------
class ClipWrapper:
    UNAVAILABLE_ICON = "dialog-error"

    def __init__(self, obj):
        self._obj = obj
        self._pickle = obj
        self._type = _("Unknown")
        self._objclass = None
        self._handle = None
        self._title = _("Unavailable")
        self._value = _("Unavailable")
        self._origin_db = clipdb
        self._dbid = clipdb.get_dbid() if clipdb is not None else None
        self._dbname = clipdb.get_dbname() if clipdb is not None else ""
        self._available = False
        self._status = _("Unavailable")
        self._snapshot = None
        self._deleted_refs = set()

    def get_type(self):
        return self._type

    def get_title(self):
        return self._title

    def get_value(self):
        return self._value

    def get_dbname(self):
        return self._dbname

    def pack(self):
        """
        Return a byte string that can be packed in a GtkSelectionData
        structure
        """
        if not self.is_valid():
            raise ValueError(
                _("This clipboard item cannot be reused in the current tree.")
            )
        if self._objclass:
            data = list(read_native_value(self._pickle))
            data[1], data[2], data[3] = id(self), self._handle, -1
            return pickle.dumps(tuple(data))
        if isinstance(self._obj, bytes):
            return self._obj
        # don't know if this happens in Gramps, theoretically possible
        asuni = str(self._obj)
        return asuni.encode("utf-8")

    def is_valid(self):
        """Resolve primary links only in the exact captured database session."""
        if not self._objclass:
            self._available, self._status = True, _("Available")
            return True
        if not self.has_current_origin():
            self._available, self._status = False, _(
                "Another tree or previous tree session"
            )
            return False
        return self.references_available([(self._objclass, self._handle)])

    def has_current_origin(self) -> bool:
        """Keep retained handles distinct even when another tree reuses them."""
        return (
            self._origin_db is clipdb
            and self._origin_db is not None
            and self._origin_db.is_open()
            and self._dbid == self._origin_db.get_dbid()
        )

    def references_available(self, references: Any) -> bool:
        """Distinguish absent links, unsupported lookups and failed reads."""
        try:
            for kind, handle in references:
                if kind == "Tag":
                    continue  # Preserve the native copied-secondary Tag policy.
                if (kind, handle) in self._deleted_refs:
                    self._available, self._status = False, _(
                        "Referenced record was removed"
                    )
                    return False
                getter = self._origin_db.method("get_%s_from_handle", kind)
                if getter is None:
                    self._available, self._status = False, _(
                        "Record type cannot be resolved"
                    )
                    return False
                if not handle or getter(handle) is None:
                    self._available, self._status = False, _(
                        "Referenced record is unavailable"
                    )
                    return False
        except HandleError:
            self._available, self._status = False, _("Referenced record is unavailable")
            return False
        except Exception:
            self._available, self._status = False, _("Record could not be read")
            LOG.warning("Could not resolve a retained clipboard reference")
            return False
        self._available, self._status = True, _("Available")
        return True

    def refresh(self) -> None:
        """Require a concrete label reader for each supported record type."""
        raise NotImplementedError

    def refresh_reading(self) -> None:
        """Keep the last complete reading when linked data or labels fail."""
        previous = self._title, self._value, self._snapshot
        try:
            if not self.is_valid():
                return
            if self._objclass:
                record = self._origin_db.method("get_%s_from_handle", self._objclass)(
                    self._handle
                )
                self._snapshot = deepcopy(record)
            self.refresh()
        except Exception:
            self._title, self._value, self._snapshot = previous
            self._status = _("Label could not be refreshed; retained reading")
            LOG.warning("Could not refresh a retained clipboard label")


class ClipHandleWrapper(ClipWrapper):
    def __init__(self, obj):
        super(ClipHandleWrapper, self).__init__(obj)
        # unpack object
        drag_type, idval, data, val = read_native_value(obj)
        if isinstance(data, dict):
            self.set_data(data)
        else:
            self._handle = data

    def set_data(self, data):
        for item in (
            "_obj",
            "_pickle",
            "_type",
            "_handle",
            "_objclass",
            "_title",
            "_value",
            "_dbid",
            "_dbname",
        ):
            if item in data:
                setattr(self, item, data[item])
        # Legacy dictionaries carry a tree name/id but no provable live session.
        self._origin_db = None


class ClipObjWrapper(ClipWrapper):
    def __init__(self, obj):
        super(ClipObjWrapper, self).__init__(obj)
        # unpack object
        drag_type, idval, self._obj, val = read_native_value(obj)
        self._pickle = obj

    def pack(self):
        """Publish a native copy tuple that cannot impersonate editor reordering."""
        if not self.is_valid():
            raise ValueError(_("This clipboard item has unavailable linked records."))
        data = list(read_native_value(self._pickle))
        data[1], data[3] = id(self), -1
        return pickle.dumps(tuple(data))

    def is_valid(self):
        """Validate embedded links without modifying the complete copied object."""
        if self._obj is None:
            self._available, self._status = False, _("Copied detail is unavailable")
            return False
        references = [
            (kind, handle)
            for kind, handle in self._obj.get_referenced_handles_recursively()
            if kind != "Tag"
        ]
        if references and not self.has_current_origin():
            self._available, self._status = False, _(
                "Linked detail belongs to another tree or previous session"
            )
            return False
        return self.references_available(references)


class ClipAddress(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.ADDRESS]
    DRAG_TARGET = DdTargets.ADDRESS
    ICON = ICONS["address"]

    def __init__(self, obj):
        super(ClipAddress, self).__init__(obj)
        self._type = _("Address")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = get_date(self._obj)
            self._value = "%s %s %s %s" % (
                self._obj.get_street(),
                self._obj.get_city(),
                self._obj.get_state(),
                self._obj.get_country(),
            )


class ClipLocation(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.LOCATION]
    DRAG_TARGET = DdTargets.LOCATION
    ICON = ICONS["location"]

    def __init__(self, obj):
        super(ClipLocation, self).__init__(obj)
        self._type = _("Location")
        self.refresh_reading()

    def refresh(self):
        self._value = "%s %s %s" % (
            self._obj.get_city(),
            self._obj.get_state(),
            self._obj.get_country(),
        )


class ClipEvent(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.EVENT]
    DRAG_TARGET = DdTargets.EVENT
    ICON = ICONS["event"]

    def __init__(self, obj):
        super(ClipEvent, self).__init__(obj)
        self._type = _("Event")
        self._objclass = "Event"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            value = self._origin_db.get_event_from_handle(self._handle)
            if value:
                self._title = str(value.get_type())
                self._value = value.get_description()


class ClipPlace(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.PLACE_LINK]
    DRAG_TARGET = DdTargets.PLACE_LINK
    ICON = ICONS["place"]

    def __init__(self, obj):
        super(ClipPlace, self).__init__(obj)
        self._type = _("Place")
        self._objclass = "Place"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            value = self._origin_db.get_place_from_handle(self._handle)
            if value:
                self._title = value.gramps_id
                self._value = place_displayer.display(self._origin_db, value)


class ClipNote(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.NOTE_LINK]
    DRAG_TARGET = DdTargets.NOTE_LINK
    ICON = ICONS["note"]

    def __init__(self, obj):
        super(ClipNote, self).__init__(obj)
        self._type = _("Note")
        self._objclass = "Note"
        self.refresh_reading()

    def refresh(self):
        value = self._origin_db.get_note_from_handle(self._handle)
        if value:
            self._title = value.get_gramps_id()
            self._value = value.get_preview()


class ClipFamilyEvent(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.FAMILY_EVENT]
    DRAG_TARGET = DdTargets.FAMILY_EVENT
    ICON = ICONS["family"]

    def __init__(self, obj):
        super(ClipFamilyEvent, self).__init__(obj)
        self._type = _("Family Event")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = str(self._obj.get_type())
            self._value = self._obj.get_description()


class ClipUrl(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.URL]
    DRAG_TARGET = DdTargets.URL
    ICON = ICONS["url"]

    def __init__(self, obj):
        super(ClipUrl, self).__init__(obj)
        self._type = _("Url")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = self._obj.get_path()
            self._value = self._obj.get_description()


class ClipAttribute(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.ATTRIBUTE]
    DRAG_TARGET = DdTargets.ATTRIBUTE
    ICON = ICONS["attribute"]

    def __init__(self, obj):
        super(ClipAttribute, self).__init__(obj)
        self._type = _("Attribute")
        self.refresh_reading()

    def refresh(self):
        self._title = str(self._obj.get_type())
        self._value = self._obj.get_value()


class ClipFamilyAttribute(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.FAMILY_ATTRIBUTE]
    DRAG_TARGET = DdTargets.FAMILY_ATTRIBUTE
    ICON = ICONS["attribute"]

    def __init__(self, obj):
        super(ClipFamilyAttribute, self).__init__(obj)
        self._type = _("Family Attribute")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = str(self._obj.get_type())
            self._value = self._obj.get_value()


# -------------------------------------------------------------------------
# ClipSourceAttribute
# -------------------------------------------------------------------------
class ClipSourceAttribute(ClipAttribute):
    """Retain native Source/Citation attribute data under its original target."""

    DROP_TARGETS = [DdTargets.SRCATTRIBUTE]
    DRAG_TARGET = DdTargets.SRCATTRIBUTE

    def __init__(self, obj: bytes) -> None:
        """Capture the native Source/Citation attribute with its distinct label."""
        super().__init__(obj)
        self._type = _("Source attribute")


# -------------------------------------------------------------------------
# ClipDNAAttribute
# -------------------------------------------------------------------------
class ClipDNAAttribute(ClipAttribute):
    """Retain native DNA attribute data without changing its copy semantics."""

    DROP_TARGETS = [DdTargets.DNAATTRIBUTE]
    DRAG_TARGET = DdTargets.DNAATTRIBUTE

    def __init__(self, obj: bytes) -> None:
        """Capture the native DNA attribute with its distinct label."""
        super().__init__(obj)
        self._type = _("DNA attribute")


# -------------------------------------------------------------------------
# ClipSharedAncestor
# -------------------------------------------------------------------------
class ClipSharedAncestor(ClipObjWrapper):
    """Retain copied shared-ancestor evidence without inferring a relationship."""

    DROP_TARGETS = [DdTargets.SHAREDANCESTOR]
    DRAG_TARGET = DdTargets.SHAREDANCESTOR
    ICON = LINK_PIC

    def __init__(self, obj: bytes) -> None:
        """Capture the complete native evidence object before rendering its summary."""
        super().__init__(obj)
        self._type = _("Shared ancestor")
        self.refresh_reading()

    def refresh(self) -> None:
        """Render copied description and literal Person link without live inference."""
        self._title = self._obj.get_description()
        self._value = self._obj.get_person_handle() or _("No linked Person")


class ClipCitation(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.CITATION_LINK]
    DRAG_TARGET = DdTargets.CITATION_LINK
    ICON = ICONS["citation"]

    def __init__(self, obj):
        super(ClipCitation, self).__init__(obj)
        self._type = _("Citation")
        self._objclass = "Citation"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            citation = self._origin_db.get_citation_from_handle(self._handle)
            if citation:
                self._title = citation.get_gramps_id()
                srctxtlist = []
                for handle in citation.get_note_list():
                    try:
                        note = self._origin_db.get_note_from_handle(handle)
                    except HandleError:
                        note = None
                    if note is not None and note.get_type() == NoteType.SOURCE_TEXT:
                        srctxtlist.append(note)
                page = citation.get_page() or _("NA", "not available")
                text = " ".join(srctxtlist[0].get().split()) if srctxtlist else ""
                if len(text) > 60:
                    text = text[:60] + "..."
                self._value = _("Volume/Page: %(pag)s -- %(sourcetext)s") % {
                    "pag": page,
                    "sourcetext": text,
                }


class ClipDNATest(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.DNATEST_LINK]
    DRAG_TARGET = DdTargets.DNATEST_LINK
    ICON = ICONS["dnatest"]

    def __init__(self, obj):
        super(ClipDNATest, self).__init__(obj)
        self._type = _("DNA Test")
        self._objclass = "DNATest"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            test = self._origin_db.get_dnatest_from_handle(self._handle)
            if test:
                self._title = test.get_gramps_id()
                provider = str(test.get_provider())
                person_handle = test.get_person_handle()
                if person_handle:
                    person = self._origin_db.get_person_from_handle(person_handle)
                    if person:
                        label = name_displayer.display(person)
                    else:
                        label = test.get_account_name()
                else:
                    label = test.get_account_name()
                self._value = "%s (%s)" % (label, provider) if provider else label


class ClipRepoRef(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.REPOREF]
    DRAG_TARGET = DdTargets.REPOREF
    ICON = LINK_PIC

    def __init__(self, obj):
        super(ClipRepoRef, self).__init__(obj)
        self._type = _("Repository ref")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            base = self._origin_db.get_repository_from_handle(self._obj.ref)
            if base:
                self._title = str(base.get_type())
                self._value = base.get_name()


class ClipEventRef(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.EVENTREF]
    DRAG_TARGET = DdTargets.EVENTREF
    ICON = LINK_PIC

    def __init__(self, obj):
        super(ClipEventRef, self).__init__(obj)
        self._type = _("Event ref")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            base = self._origin_db.get_event_from_handle(self._obj.ref)
            if base:
                self._title = base.gramps_id
                self._value = str(base.get_type())


class ClipPlaceRef(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.PLACEREF]
    DRAG_TARGET = DdTargets.PLACEREF
    ICON = LINK_PIC

    def __init__(self, obj):
        super(ClipPlaceRef, self).__init__(obj)
        self._type = _("Place ref")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            base = self._origin_db.get_place_from_handle(self._obj.ref)
            if base:
                self._title = base.gramps_id
                self._value = place_displayer.display(self._origin_db, base)


class ClipName(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.NAME]
    DRAG_TARGET = DdTargets.NAME
    ICON = ICONS["name"]

    def __init__(self, obj):
        super(ClipName, self).__init__(obj)
        self._type = _("Name")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = str(self._obj.get_type())
            self._value = self._obj.get_name()


class ClipPlaceName(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.PLACENAME]
    DRAG_TARGET = DdTargets.PLACENAME
    ICON = ICONS["name"]

    def __init__(self, obj):
        super(ClipPlaceName, self).__init__(obj)
        self._type = _("Place Name")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = get_date(self._obj)
            self._value = self._obj.get_value()


class ClipSurname(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.SURNAME]
    DRAG_TARGET = DdTargets.SURNAME
    ICON = ICONS["name"]

    def __init__(self, obj):
        super(ClipSurname, self).__init__(obj)
        self._type = _("Surname")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            self._title = self._obj.get_surname()
            self._value = self._obj.get_surname()


class ClipText(ClipWrapper):
    DROP_TARGETS = DdTargets.all_text()
    DRAG_TARGET = DdTargets.TEXT
    ICON = ICONS["text"]

    def __init__(self, obj):
        super(ClipText, self).__init__(obj)
        self._type = _("Text")
        if isinstance(self._obj, bytes):
            self._pickle = str(self._obj, "utf-8")
        else:
            self._pickle = self._obj
        self.refresh_reading()

    def refresh(self):
        self._title = _("Text")
        if isinstance(self._obj, bytes):
            self._value = str(self._obj, "utf-8")
        else:
            self._value = self._obj


class ClipMediaObj(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.MEDIAOBJ]
    DRAG_TARGET = DdTargets.MEDIAOBJ
    ICON = ICONS["media"]

    def __init__(self, obj):
        super(ClipMediaObj, self).__init__(obj)
        self._type = _("Media")
        self._objclass = "Media"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            obj = self._origin_db.get_media_from_handle(self._handle)
            if obj:
                self._title = obj.get_description()
                self._value = obj.get_path()


class ClipMediaRef(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.MEDIAREF]
    DRAG_TARGET = DdTargets.MEDIAREF
    ICON = LINK_PIC

    def __init__(self, obj):
        super(ClipMediaRef, self).__init__(obj)
        self._type = _("Media ref")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            base = self._origin_db.get_media_from_handle(
                self._obj.get_reference_handle()
            )
            if base:
                self._title = base.get_description()
                self._value = base.get_path()


class ClipPersonRef(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.PERSONREF]
    DRAG_TARGET = DdTargets.PERSONREF
    ICON = LINK_PIC

    def __init__(self, obj):
        super(ClipPersonRef, self).__init__(obj)
        self._type = _("Person ref")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            person = self._origin_db.get_person_from_handle(
                self._obj.get_reference_handle()
            )
            if person:
                self._title = self._obj.get_relation()
                self._value = person.get_primary_name().get_name()


class ClipChildRef(ClipObjWrapper):
    DROP_TARGETS = [DdTargets.CHILDREF]
    DRAG_TARGET = DdTargets.CHILDREF
    ICON = LINK_PIC

    def __init__(self, obj):
        super(ClipChildRef, self).__init__(obj)
        self._type = _("Child ref")
        self.refresh_reading()

    def refresh(self):
        if self._obj:
            person = self._origin_db.get_person_from_handle(
                self._obj.get_reference_handle()
            )
            if person:
                frel = str(self._obj.get_father_relation())
                mrel = str(self._obj.get_mother_relation())
                self._title = _("%(frel)s %(mrel)s") % {"frel": frel, "mrel": mrel}
                self._value = person.get_primary_name().get_name()


class ClipPersonLink(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.PERSON_LINK]
    DRAG_TARGET = DdTargets.PERSON_LINK
    ICON = ICONS["person"]

    def __init__(self, obj):
        super(ClipPersonLink, self).__init__(obj)
        self._type = _("Person")
        self._objclass = "Person"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            person = self._origin_db.get_person_from_handle(self._handle)
            if person:
                self._title = person.gramps_id
                self._value = person.get_primary_name().get_name()


class ClipFamilyLink(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.FAMILY_LINK]
    DRAG_TARGET = DdTargets.FAMILY_LINK
    ICON = ICONS["family"]

    def __init__(self, obj):
        super(ClipFamilyLink, self).__init__(obj)
        self._type = _("Family")
        self._objclass = "Family"
        self.refresh_reading()

    def refresh(self):
        from gramps.gen.simple import SimpleAccess

        if self._handle:
            family = self._origin_db.get_family_from_handle(self._handle)
            if family:
                _sa = SimpleAccess(self._origin_db)
                self._title = family.gramps_id
                self._value = _sa.describe(family)


class ClipSourceLink(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.SOURCE_LINK]
    DRAG_TARGET = DdTargets.SOURCE_LINK
    ICON = ICONS["source"]

    def __init__(self, obj):
        super(ClipSourceLink, self).__init__(obj)
        self._type = _("Source")
        self._objclass = "Source"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            source = self._origin_db.get_source_from_handle(self._handle)
            if source:
                self._title = source.get_gramps_id()
                self._value = source.get_title()


class ClipRepositoryLink(ClipHandleWrapper):
    DROP_TARGETS = [DdTargets.REPO_LINK]
    DRAG_TARGET = DdTargets.REPO_LINK
    ICON = ICONS["repository"]

    def __init__(self, obj):
        super(ClipRepositoryLink, self).__init__(obj)
        self._type = _("Repository")
        self._objclass = "Repository"
        self.refresh_reading()

    def refresh(self):
        if self._handle:
            source = self._origin_db.get_repository_from_handle(self._handle)
            if source:
                self._title = str(source.get_type())
                self._value = source.get_name()


# -------------------------------------------------------------------------
#
# Wrapper classes to deal with lists of objects
#
# -------------------------------------------------------------------------


class ClipDropList:
    DROP_TARGETS = [DdTargets.LINK_LIST]
    DRAG_TARGET = None

    def __init__(self, obj_list):
        # ('link-list', id, (('person-link', handle),
        #                    ('person-link', handle), ...), 0)
        self._obj_list = read_native_value(obj_list)

    def get_objects(self):
        list_type, _id, handles, timestamp = self._obj_list
        retval = []
        for target, handle in handles:
            _class = self.wrapper_class(target)
            if _class is None or issubclass(_class, ClipDropList):
                raise ValueError(
                    _("The dragged list does not identify each record type.")
                )
            retval.append(_class(pickle.dumps((target, _id, handle, timestamp))))
        return retval

    def wrapper_class(self, target: str) -> Any:
        """Use the receiving clipboard's full catalogue, including add-ons."""
        catalogue = getattr(self, "_wrapper_catalogue", None)
        return catalogue.get(target) if catalogue is not None else map2class(target)


class ClipDropRawList(ClipDropList):
    DROP_TARGETS = [DdTargets.RAW_LIST]
    DRAG_TARGET = None

    def __init__(self, obj_list):
        # ('raw-list', id, (ClipObject, ClipObject, ...), 0)
        self._obj_list = read_native_value(obj_list)
        if (
            isinstance(self._obj_list, tuple)
            and len(self._obj_list) == 4
            and self._obj_list[0] == "raw-list"
        ):
            self._obj_list = self._obj_list[2]

    def get_objects(self):
        retval = []
        for item in self._obj_list:
            if item is None:
                continue
            decoded = read_native_value(item)
            target = decoded[0]
            _class = self.wrapper_class(target)
            if _class is None or issubclass(_class, ClipDropList):
                raise ValueError(_("A clipboard item type is not supported."))
            retval.append(_class(decoded[2] if issubclass(_class, ClipText) else item))
        return retval


class ClipDropHandleList(ClipDropList):
    DROP_TARGETS = [DdTargets.HANDLE_LIST]
    DRAG_TARGET = None

    def __init__(self, obj_list):
        # incoming:
        # ('handle-list', id, (('Person', '2763526751235'),
        #                      ('Source', '3786234743978'), ...), 0)
        self._obj_list = read_native_value(obj_list)
        if (
            isinstance(self._obj_list, tuple)
            and len(self._obj_list) == 4
            and self._obj_list[0] == "handle-list"
        ):
            self._obj_list = self._obj_list[2]

    def get_objects(self):
        retval = []
        for objclass, handle in self._obj_list:
            atom = obj2target(objclass)
            if atom is None:
                raise ValueError(_("A dragged record type is not supported."))
            target = atom.name()
            _class = self.wrapper_class(target)
            if _class is None:
                raise ValueError(_("A dragged record type is not supported."))
            # outgoing:
            data = (target, id(self), handle, 0)
            obj = _class(pickle.dumps(data))
            retval.append(obj)
        return retval


# FIXME: add family


# -------------------------------------------------------------------------
#
# ClipboardListModel class
#
# -------------------------------------------------------------------------
class ClipboardListModel(Gtk.ListStore):
    def __init__(self):
        Gtk.ListStore.__init__(
            self,
            str,  # 0: object type
            object,  # 1: object
            object,  # 2: tooltip callback
            str,  # 3: type
            str,  # 4: value
            str,  # 5: unique database id (dbid)
            str,
        )  # 6: db name (may be old)


# -------------------------------------------------------------------------
#
# ClipboardListView class
#
# -------------------------------------------------------------------------
class ClipboardListView:
    LOCAL_DRAG_TYPE = "MY_TREE_MODEL_ROW"
    LOCAL_DRAG_TARGET = Gtk.TargetEntry.new(
        LOCAL_DRAG_TYPE, Gtk.TargetFlags.SAME_WIDGET, 0
    )

    def __init__(self, dbstate, widget):
        self._widget = widget
        self.dbstate = dbstate
        self._database = None
        self._database_connections = []
        self._widget_connections = []
        self._selection_connection = None
        self._drag_capture = None
        self._disposed = False
        self._state_connections = [
            self.dbstate.connect("database-changed", self.database_changed),
            self.dbstate.connect("no-database", self.cb_no_database),
        ]
        self.database_changed(dbstate.db)

        self._target_type_to_wrapper_class_map = {}
        self._drop_target_entries = {}
        self._previous_drop = None

        # Create the tree columns
        self._col1 = Gtk.TreeViewColumn(_("Type"))
        self._col1.set_property("resizable", True)
        self._col1.set_sort_column_id(0)
        self._col2 = Gtk.TreeViewColumn(_("Title"))
        self._col2.set_property("resizable", True)
        self._col2.set_sort_column_id(3)
        self._col3 = Gtk.TreeViewColumn(_("Value"))
        self._col3.set_property("resizable", True)
        self._col3.set_sort_column_id(4)
        self._col4 = Gtk.TreeViewColumn(_("Family Tree"))
        self._col4.set_property("resizable", True)
        self._col4.set_sort_column_id(6)
        self._status_column = Gtk.TreeViewColumn(_("Status"))
        self._status_column.set_property("resizable", True)

        # Add columns
        self._widget.append_column(self._col1)
        self._widget.append_column(self._col2)
        self._widget.append_column(self._col3)
        self._widget.append_column(self._col4)
        self._widget.append_column(self._status_column)

        # Create cell renders
        self._col1_cellpb = Gtk.CellRendererPixbuf()
        self._col1_cell = Gtk.CellRendererText()
        self._col2_cell = Gtk.CellRendererText()
        self._col3_cell = Gtk.CellRendererText()
        self._col4_cell = Gtk.CellRendererText()
        self._status_cell = Gtk.CellRendererText()

        # Add cells to view
        self._col1.pack_start(self._col1_cellpb, False)
        self._col1.pack_start(self._col1_cell, True)
        self._col2.pack_start(self._col2_cell, True)
        self._col3.pack_start(self._col3_cell, True)
        self._col4.pack_start(self._col4_cell, True)
        self._status_column.pack_start(self._status_cell, True)

        # Setup the cell data callback funcs
        self._col1.set_cell_data_func(self._col1_cellpb, self.object_pixbuf)
        self._col1.set_cell_data_func(self._col1_cell, self.object_type)
        self._col2.set_cell_data_func(self._col2_cell, self.object_title)
        self._col3.set_cell_data_func(self._col3_cell, self.object_value)
        self._col4.set_cell_data_func(self._col4_cell, self.get_dbname)
        self._status_column.set_cell_data_func(self._status_cell, self.cb_status_cell)

        # Set the column that inline searching will use.
        self._widget.set_enable_search(True)
        # self._widget.set_search_column(3)

        targ_data = (ClipboardListView.LOCAL_DRAG_TARGET,) + DdTargets.all_targets()
        self._widget.drag_dest_set(Gtk.DestDefaults.ALL, targ_data, Gdk.DragAction.COPY)

        self._widget_connections = [
            self._widget.connect("drag-data-get", self.object_drag_data_get),
            self._widget.connect("drag-begin", self.object_drag_begin),
            self._widget.connect_after("drag-begin", self.object_after_drag_begin),
            self._widget.connect("drag-data-received", self.object_drag_data_received),
            self._widget.connect("drag-end", self.object_drag_end),
        ]

        self.register_wrapper_classes()

    def disconnect_database(self) -> None:
        """Release all observers and captured drags from the previous tree."""
        for owner, key in self._database_connections:
            owner.disconnect(key)
        self._database_connections = []
        self._database = None
        self._drag_capture = None
        self._previous_drop = None
        if hasattr(self._widget, "retire_actions"):
            self._widget.retire_actions()

    def cb_no_database(self, *args: Any) -> None:
        """Keep retained content while retiring actions from a closed tree."""
        global clipdb
        self.disconnect_database()
        clipdb = None
        self.refresh_objects()

    def database_changed(self, db: Any) -> None:
        """Bind saved-record observers to the exact current tree session."""
        global clipdb
        self.disconnect_database()
        clipdb = db if db.is_open() else None
        if self._disposed or not db.is_open():
            self.refresh_objects()
            return
        self._database = db
        for kind in (
            "Person",
            "Family",
            "Event",
            "Place",
            "Source",
            "Citation",
            "Repository",
            "Media",
            "Note",
            "DNATest",
            "DNAMatch",
        ):
            for event in ("add", "update", "rebuild"):

                def cb_saved(*args: Any, database: Any = db) -> None:
                    """Ignore queued callbacks from a retired session."""
                    if (
                        not self._disposed
                        and self._database is database
                        and self.dbstate.db is database
                    ):
                        self.refresh_objects()

                self._database_connections.append(
                    (db, db.connect("%s-%s" % (kind.lower(), event), cb_saved))
                )

            def cb_deleted(handles: Any, kind: str = kind, database: Any = db) -> None:
                """Mark links unavailable before the backend emits its actual removal."""
                if (
                    not self._disposed
                    and self._database is database
                    and self.dbstate.db is database
                ):
                    self.mark_removed(kind, handles)

            self._database_connections.append(
                (db, db.connect("%s-delete" % kind.lower(), cb_deleted))
            )
        uistate = getattr(self._widget, "uistate", None)
        if uistate is not None:
            self._database_connections.append(
                (
                    uistate,
                    uistate.connect("nameformat-changed", self.cb_reading_preferences),
                )
            )
        for key in (
            "preferences.date-format",
            "preferences.invalid-date-format",
            "preferences.place-format",
        ):
            self._database_connections.append(
                (config, config.connect(key, self.cb_reading_preferences))
            )
        self.refresh_objects()

    def cb_reading_preferences(self, *args: Any) -> None:
        """Refresh saved labels without interpreting preference values as tree IDs."""
        if not self._disposed:
            self.refresh_objects()

    def refresh_objects(
        self,
        dummy: Any = None,
        source_dbid: str | None = None,
        source_origin: Any = None,
    ) -> None:
        """Retain unavailable rows and their last complete reading."""
        if self._disposed:
            return
        if source_origin is not None and source_origin is not self._database:
            return
        if source_dbid is not None and (
            self._database is None or source_dbid != self._database.get_dbid()
        ):
            return
        model = self._widget.get_model()
        if model is None:
            return
        sort_column, sort_order = model.get_sort_column_id()
        if sort_column in (0, 3):
            model.set_sort_column_id(
                Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID, sort_order
            )
        try:
            for row in model:
                item = row[1]
                if self._is_current_tree_item(item):
                    item._deleted_refs.clear()
                item.refresh_reading()
                row[3], row[4] = item.get_type(), item.get_value()
        finally:
            if sort_column in (0, 3):
                model.set_sort_column_id(sort_column, sort_order)
        self._widget.queue_draw()

    def _is_current_tree_item(self, item: ClipWrapper) -> bool:
        """Return whether the retained item belongs to this exact session."""
        return item._origin_db is self._database and item.has_current_origin()

    def mark_removed(self, kind: str, handles: Any) -> None:
        """Retain primary and copied-secondary readings after link removal."""
        model = self._widget.get_model()
        if model is None:
            return
        removed = {(kind, handle) for handle in handles}
        for row in model:
            item = row[1]
            if not self._is_current_tree_item(item):
                continue
            if isinstance(item, ClipObjWrapper):
                references = set(item._obj.get_referenced_handles_recursively())
            else:
                references = (
                    {(item._objclass, item._handle)} if item._objclass else set()
                )
            affected = references & removed
            if affected:
                item._deleted_refs.update(affected)
                item._available, item._status = False, _(
                    "Referenced record was removed"
                )
        self._widget.queue_draw()

    def delete_object(
        self,
        handle_list: list[AnyHandle],
        link_type: str,
        source_dbid: str | None = None,
        source_origin: Any = None,
    ) -> None:
        """Preserve the native deletion hook while retaining its reading."""
        if source_origin is not None and source_origin is not self._database:
            return
        if source_dbid is not None and (
            self._database is None or source_dbid != self._database.get_dbid()
        ):
            return
        wrapper = self._target_type_to_wrapper_class_map.get(link_type)
        for row in self._widget.get_model() or ():
            item = row[1]
            if (
                wrapper is not None
                and isinstance(item, wrapper)
                and self._is_current_tree_item(item)
            ):
                if item._handle in handle_list:
                    item._available, item._status = False, _(
                        "Referenced record was removed"
                    )
                    item._deleted_refs.add((item._objclass, item._handle))
        self._widget.queue_draw()

    def delete_object_ref(
        self,
        handle_list: list[AnyHandle],
        link_type: str,
        source_dbid: str | None = None,
        source_origin: Any = None,
    ) -> None:
        """Retain copied details when the legacy reference deletion hook fires."""
        if source_origin is not None and source_origin is not self._database:
            return
        if source_dbid is not None and (
            self._database is None or source_dbid != self._database.get_dbid()
        ):
            return
        for row in self._widget.get_model() or ():
            item = row[1]
            if (
                row[0] == link_type
                and isinstance(item, ClipObjWrapper)
                and self._is_current_tree_item(item)
            ):
                for kind, handle in item._obj.get_referenced_handles_recursively():
                    if handle in handle_list:
                        item._deleted_refs.add((kind, handle))
                        item._available, item._status = False, _(
                            "Referenced record was removed"
                        )
        self._widget.queue_draw()

    def dispose(self) -> None:
        """Release window observers while retaining intentional clipboard content."""
        if self._disposed:
            return
        self.disconnect_database()
        for key in self._state_connections:
            self.dbstate.disconnect(key)
        self._state_connections = []
        if self._selection_connection is not None:
            self._widget.get_selection().disconnect(self._selection_connection)
            self._selection_connection = None
        for key in self._widget_connections:
            self._widget.disconnect(key)
        self._widget_connections = []
        self._disposed = True

    # Method to manage the wrapper classes.

    def register_wrapper_classes(self):
        self.register_wrapper_class(ClipAddress)
        self.register_wrapper_class(ClipLocation)
        self.register_wrapper_class(ClipEvent)
        self.register_wrapper_class(ClipPlace)
        self.register_wrapper_class(ClipEventRef)
        self.register_wrapper_class(ClipPlaceRef)
        self.register_wrapper_class(ClipRepoRef)
        self.register_wrapper_class(ClipFamilyEvent)
        self.register_wrapper_class(ClipUrl)
        self.register_wrapper_class(ClipAttribute)
        self.register_wrapper_class(ClipFamilyAttribute)
        self.register_wrapper_class(ClipSourceAttribute)
        self.register_wrapper_class(ClipDNAAttribute)
        self.register_wrapper_class(ClipSharedAncestor)
        self.register_wrapper_class(ClipName)
        self.register_wrapper_class(ClipPlaceName)
        self.register_wrapper_class(ClipSurname)
        self.register_wrapper_class(ClipRepositoryLink)
        self.register_wrapper_class(ClipMediaObj)
        self.register_wrapper_class(ClipMediaRef)
        self.register_wrapper_class(ClipSourceLink)
        self.register_wrapper_class(ClipCitation)
        self.register_wrapper_class(ClipPersonLink)
        self.register_wrapper_class(ClipFamilyLink)
        self.register_wrapper_class(ClipDropList)
        self.register_wrapper_class(ClipDropRawList)
        self.register_wrapper_class(ClipDropHandleList)
        self.register_wrapper_class(ClipPersonRef)
        self.register_wrapper_class(ClipChildRef)
        self.register_wrapper_class(ClipText)
        self.register_wrapper_class(ClipNote)
        self.register_wrapper_class(ClipDNATest)

    def register_wrapper_class(self, wrapper_class):
        for drop_target in wrapper_class.DROP_TARGETS:
            self._target_type_to_wrapper_class_map[drop_target.drag_type] = (
                wrapper_class
            )
            self._drop_target_entries[drop_target.drag_type] = drop_target.target()
        # Some native/add-on targets are absent from the original common list.
        catalogue_targets = [
            ClipboardListView.LOCAL_DRAG_TARGET,
            *self._drop_target_entries.values(),
        ]
        self._widget.drag_dest_set(
            Gtk.DestDefaults.ALL, catalogue_targets, Gdk.DragAction.COPY
        )

    # Methods for rendering the cells.

    def object_pixbuf(self, column, cell, model, node, user_data=None):
        _ob = model.get_value(node, 1)
        if not _ob._available:
            cell.set_property("pixbuf", None)
            if isinstance(_ob.__class__.UNAVAILABLE_ICON, str):
                cell.set_property("icon-name", _ob.__class__.UNAVAILABLE_ICON)
            else:
                cell.set_property("pixbuf", _ob.__class__.UNAVAILABLE_ICON)
        else:
            cell.set_property("icon-name", None)
            cell.set_property("pixbuf", _ob.__class__.ICON)

    def cb_status_cell(
        self, column: Any, cell: Any, model: Any, node: Any, user_data: Any = None
    ) -> None:
        """Expose availability separately from the retained title and content."""
        cell.set_property("text", model.get_value(node, 1)._status)

    def object_type(self, column, cell, model, node, user_data=None):
        _ob = model.get_value(node, 1)
        cell.set_property("text", _ob.get_type())

    def object_title(self, column, cell, model, node, user_data=None):
        _ob = model.get_value(node, 1)
        cell.set_property("text", _ob.get_title())

    def object_value(self, column, cell, model, node, user_data=None):
        _ob = model.get_value(node, 1)
        cell.set_property("text", _ob.get_value())

    def get_dbname(self, column, cell, model, node, user_data=None):
        _ob = model.get_value(node, 1)
        cell.set_property("text", _ob.get_dbname())

    # handlers for the drag and drop events.

    def on_object_select_row(self, obj):
        tree_selection = self._widget.get_selection()
        model, paths = tree_selection.get_selected_rows()
        if len(paths) > 1:
            targets = [DdTargets.RAW_LIST.target(), ClipboardListView.LOCAL_DRAG_TARGET]
        else:
            targets = [ClipboardListView.LOCAL_DRAG_TARGET]
        for path in paths:
            node = model.get_iter(path)
            if node is not None:
                _ob = model.get_value(node, 1)
                if len(paths) == 1 and _ob._available:
                    targets += [
                        target.target() for target in _ob.__class__.DROP_TARGETS
                    ]

        self._widget.enable_model_drag_source(
            Gdk.ModifierType.BUTTON1_MASK,
            targets,
            Gdk.DragAction.COPY | Gdk.DragAction.MOVE,
        )

    def object_drag_begin(self, widget, drag_context):
        """Handle the beginning of a drag operation."""
        self._drag_capture = None
        model, paths = widget.get_selection().get_selected_rows()
        if not paths or self._disposed:
            return
        items = tuple(model.get_value(model.get_iter(path), 1) for path in paths)
        payloads = []
        for item in items:
            try:
                payloads.append(self.copy_payload(item))
            except Exception:
                payloads.append(None)
        self._drag_capture = (self._database, model, items, payloads, token_bytes(32))

    def copy_payload(self, item: ClipWrapper) -> bytes:
        """Retain add-on pack hooks while removing original editor reorder identity."""
        if not item.is_valid():
            raise ValueError(item._status)
        payload = item.pack()
        if isinstance(item, ClipText):
            return payload
        data = list(read_native_value(payload))
        if len(data) != 4:
            raise ValueError(_("The clipboard copy format is unavailable."))
        data[1], data[3] = id(item), -1
        return pickle.dumps(tuple(data))

    def object_after_drag_begin(self, widget, drag_context):
        if self._drag_capture is not None and len(self._drag_capture[2]) == 1:
            item = self._drag_capture[2][0]
            if isinstance(item, ClipText):
                layout = widget.create_pango_layout(item.get_value())
                layout.set_alignment(Pango.Alignment.CENTER)
                width, height = layout.get_pixel_size()
                surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
                ctx = cairo.Context(surface)
                style_ctx = self._widget.get_style_context()
                Gtk.render_background(style_ctx, ctx, 0, 0, width, height)
                ctx.save()
                Gtk.render_layout(style_ctx, ctx, 0, 0, layout)
                ctx.restore()
                Gtk.drag_set_icon_surface(drag_context, surface)
            else:
                try:
                    Gtk.drag_set_icon_pixbuf(drag_context, item.__class__.ICON, 0, 0)
                except Exception:
                    Gtk.drag_set_icon_default(drag_context)

    def object_drag_end(self, widget, drag_context):
        """Handle the end of a drag operation."""
        self._drag_capture = None

    def object_drag_data_get(self, widget, context, sel_data, info, time):
        """Serve only the requested atom from the captured ordered selection."""
        capture = self._drag_capture
        if capture is None or self._disposed:
            return
        database, model, items, payloads, reorder_token = capture
        if database is not self._database or model is not widget.get_model():
            return
        present = tuple(row[1] for row in model)
        if any(not any(row is item for row in present) for item in items):
            return
        requested = sel_data.get_target().name()
        if requested == self.LOCAL_DRAG_TYPE:
            sel_data.set(sel_data.get_target(), 8, reorder_token)
            return
        if any(payload is None for payload in payloads) or any(
            not item.is_valid() for item in items
        ):
            return
        if requested == DdTargets.RAW_LIST.drag_type:
            raw_list = [
                (
                    pickle.dumps(("TEXT", id(item), item.get_value(), -1))
                    if isinstance(item, ClipText)
                    else payload
                )
                for item, payload in zip(items, payloads)
            ]
            sel_data.set(sel_data.get_target(), 8, pickle.dumps(raw_list))
        elif len(items) == 1:
            item = items[0]
            if requested not in [target.drag_type for target in item.DROP_TARGETS]:
                return
            if isinstance(item, ClipText):
                sel_data.set_text(item.get_value(), -1)
            else:
                sel_data.set(sel_data.get_target(), 8, payloads[0])

    def object_drag_data_received(
        self,
        widget,
        context,
        x,
        y,
        selection,
        info,
        time,
        title=None,
        value=None,
        dbid=None,
        dbname=None,
    ):
        """Decode and stage a complete native copy batch before publishing rows."""
        if self._disposed:
            return []
        model = widget.get_model()
        database = self._database
        payload = selection.get_data()
        try:
            requested = selection.get_target().name()
        except AttributeError:
            targets = context.list_targets()
            requested = targets[0].name() if len(targets) == 1 else None
        if requested == self.LOCAL_DRAG_TYPE:
            return self.cb_reorder_capture(widget, context, x, y, selection, time)
        if (
            time != -1
            and not DdTargets.is_text_type(requested)
            and (not context or Gtk.drag_get_source_widget(context) is None)
        ):
            return []
        wrapper_class = self._target_type_to_wrapper_class_map.get(requested)
        if wrapper_class is None or model is None:
            return []
        token = (id(context), requested, time, payload)
        now = monotonic()
        if time != -1 and self._previous_drop is not None:
            previous, started = self._previous_drop
            if token == previous and now - started < 0.5:
                return []
        inserted = []
        try:
            wrapper = wrapper_class(payload)
            if isinstance(wrapper, ClipDropList):
                wrapper._wrapper_catalogue = self._target_type_to_wrapper_class_map
                objects = wrapper.get_objects()
            else:
                objects = [wrapper]
            staged = []
            for item in objects:
                if item.DRAG_TARGET is None:
                    raise ValueError(_("The clipboard item cannot be retained."))
                if isinstance(item, ClipHandleWrapper) and (
                    not isinstance(item._handle, str) or not item._handle
                ):
                    raise ValueError(_("Select individual records before copying."))
                if title is not None:
                    item._title = title
                if value is not None:
                    item._value = value
                if dbid is not None:
                    item._dbid = dbid
                if dbname is not None:
                    item._dbname = dbname
                if item._dbid is not None and (
                    database is None or item._dbid != database.get_dbid()
                ):
                    item._origin_db = None
                item.refresh_reading()
                if isinstance(item, ClipHandleWrapper) and not item.is_valid():
                    raise ValueError(
                        _("A selected record is unavailable in the captured tree.")
                    )
                row = [
                    item.DRAG_TARGET.drag_type,
                    item,
                    None,
                    item.get_type(),
                    item.get_value(),
                    item._dbid,
                    item._dbname,
                ]
                if model_contains(model, row) or model_contains(staged, row):
                    continue
                staged.append(row)
            if database is not self._database or widget.get_model() is not model:
                return []
            drop_info = widget.get_dest_row_at_pos(x, y) if time != -1 else None
            anchor = model.get_iter(drop_info[0]) if drop_info else None
            before = bool(
                drop_info
                and drop_info[1]
                in (
                    Gtk.TreeViewDropPosition.BEFORE,
                    Gtk.TreeViewDropPosition.INTO_OR_BEFORE,
                )
            )
            for row in staged:
                if database is not self._database or widget.get_model() is not model:
                    raise ValueError(_("The clipboard tree changed during capture."))
                if anchor is None:
                    node = model.append(row)
                elif before:
                    node = model.insert_before(anchor, row)
                else:
                    node = model.insert_after(anchor, row)
                    anchor = node
                inserted.append(row[1])
            self._previous_drop = token, now
            if time != -1:
                context.finish(bool(inserted), False, time)
            self.on_object_select_row(widget.get_selection())
            return inserted
        except Exception as error:
            # Roll back only this batch; existing retained rows are untouched.
            for row in list(model):
                if any(row[1] is item for item in inserted):
                    model.remove(row.iter)
            LOG.warning("Could not capture the complete clipboard batch")
            if getattr(widget, "uistate", None) is not None:
                widget.uistate.push_message(
                    self.dbstate,
                    _("The clipboard batch was not captured: %s") % str(error),
                )
            if time != -1:
                context.finish(False, False, time)
            return []

    def cb_reorder_capture(
        self, widget: Any, context: Any, x: int, y: int, selection: Any, time: int
    ) -> list[ClipWrapper]:
        """Move exact retained rows locally without deleting native source records."""
        capture = self._drag_capture
        if capture is None or self._disposed:
            return []
        database, model, items, _payloads, reorder_token = capture
        if (
            selection.get_data() != reorder_token
            or widget is not self._widget
            or database is not self._database
            or model is not widget.get_model()
        ):
            context.finish(False, False, time)
            return []
        sort_column, _order = model.get_sort_column_id()
        if sort_column is not None and sort_column >= 0:
            context.finish(False, False, time)
            return []
        destination = widget.get_dest_row_at_pos(x, y)
        anchor = model.get_iter(destination[0]) if destination else None
        if anchor is not None and any(
            model.get_value(anchor, 1) is item for item in items
        ):
            context.finish(True, False, time)
            return list(items)
        before = destination is None or destination[1] in (
            Gtk.TreeViewDropPosition.BEFORE,
            Gtk.TreeViewDropPosition.INTO_OR_BEFORE,
        )
        nodes = []
        for item in items:
            node = next((row.iter for row in model if row[1] is item), None)
            if node is None:
                context.finish(False, False, time)
                return []
            nodes.append(node)
        for node in nodes:
            if before:
                model.move_before(node, anchor)
            else:
                model.move_after(node, anchor)
                anchor = node
        context.finish(True, False, time)
        return list(items)

    # proxy methods to provide access to the real widget functions.

    def set_model(self, model: Gtk.TreeModel | None = None) -> None:
        if self._selection_connection is not None:
            self._widget.get_selection().disconnect(self._selection_connection)
        self._widget.set_model(model)
        if hasattr(self._widget, "bind_model"):
            self._widget.bind_model(model)
        if model is not None:
            model.set_sort_func(0, self.sort_by_type, None)
            model.set_sort_func(3, self.sort_by_title, None)
            self._widget.set_search_column(3)
            self._widget.set_search_equal_func(self.search_by_visible_text, None)
        self._selection_connection = self._widget.get_selection().connect(
            "changed", self.on_object_select_row
        )
        self._widget.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)

    def sort_by_title(
        self,
        model: Gtk.TreeModel,
        iter_a: Gtk.TreeIter,
        iter_b: Gtk.TreeIter,
        user_data: Any = None,
    ) -> int:
        """Compare clipboard rows by the title rendered in the Title column."""
        title_a = str(model.get_value(iter_a, 1).get_title()).casefold()
        title_b = str(model.get_value(iter_b, 1).get_title()).casefold()
        return (title_a > title_b) - (title_a < title_b)

    def sort_by_type(
        self,
        model: Gtk.TreeModel,
        iter_a: Gtk.TreeIter,
        iter_b: Gtk.TreeIter,
        user_data: Any = None,
    ) -> int:
        """Compare clipboard rows by the translated type shown to users."""
        type_a = str(model.get_value(iter_a, 1).get_type()).casefold()
        type_b = str(model.get_value(iter_b, 1).get_type()).casefold()
        return (type_a > type_b) - (type_a < type_b)

    def search_by_visible_text(
        self,
        model: Gtk.TreeModel,
        column: int,
        key: str,
        tree_iter: Gtk.TreeIter,
        user_data: Any = None,
    ) -> bool:
        """Match keyboard searches against the title and value shown to users."""
        wrapper = model.get_value(tree_iter, 1)
        visible_text = " ".join((wrapper.get_title(), wrapper.get_value()))
        normalized_key = unicodedata.normalize("NFC", key).casefold()
        normalized_text = unicodedata.normalize("NFC", visible_text).casefold()
        return normalized_key not in normalized_text

    def get_model(self):
        return self._widget.get_model()

    def get_selection(self):
        return self._widget.get_selection()

    def set_search_column(self, col):
        return self._widget.set_search_column(col)


# -------------------------------------------------------------------------
#
# ClipboardWindow class
#
# -------------------------------------------------------------------------
class ClipboardWindow(ManagedWindow):
    """
    The Clipboard provides a temporary area to hold objects that can
    be reused accross multiple Person records. The pad provides a window
    onto which objects can be dropped and then dragged into new Person
    dialogs. The objects are stored as the pickles that are built by the
    origininating widget. The objects are only unpickled in order to
    provide the text in the display.

        Primary links retain their original database session. Copied native
        objects retain complete snapshots and freshly validate embedded links
        before reuse. Outbound copies cannot enter an original editor's reorder
        path. Destination editors keep their own native safeguards.
    """

    # Class attribute used to hold the content of the Clipboard.
    # A class attribute is used so that the content
    # it preserved even when the Clipboard window is closed.
    # As there is only ever one Clipboard we do not need to
    # maintain a list of these.
    otree = None

    def __init__(self, dbstate, uistate):
        """Initialize the ClipboardWindow class, and display the window"""

        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.dbstate = dbstate
        self._connections = []

        self.database_changed(self.dbstate.db)
        self._connections.append(
            (
                self.dbstate,
                self.dbstate.connect("database-changed", self.database_changed),
            )
        )

        self.top = Glade()
        self.set_window(self.top.toplevel, None, None, msg=_("Clipboard"))
        self.setup_configs("interface.clipboard", 500, 300)
        if not config.get("behavior.immediate-warn"):
            self.get_window().set_tooltip_text(_("Any changes are saved immediately"))

        self.clear_all_btn = self.top.get_object("btn_clear_all")
        self.clear_btn = self.top.get_object("btn_clear")
        objectlist = self.top.get_object("objectlist")
        mtv = ClipboardMultiTreeView(self.dbstate, self.uistate, _("Clipboard"))
        scrolledwindow = self.top.get_object("scrolledwindow86")
        scrolledwindow.remove(objectlist)
        scrolledwindow.add(mtv)
        self.object_list = ClipboardListView(self.dbstate, mtv)
        selection = self.object_list.get_selection()
        self._connections.append(
            (selection, selection.connect("changed", self.set_clear_btn_sensitivity))
        )
        self.object_list.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.set_clear_btn_sensitivity(sel=self.object_list.get_selection())

        if ClipboardWindow.otree is None:
            ClipboardWindow.otree = ClipboardListModel()

        self.set_clear_all_btn_sensitivity(treemodel=ClipboardWindow.otree)
        for signal in ("row-deleted", "row-inserted"):
            self._connections.append(
                (
                    ClipboardWindow.otree,
                    ClipboardWindow.otree.connect(
                        signal, self.set_clear_all_btn_sensitivity
                    ),
                )
            )

        self.object_list.set_model(ClipboardWindow.otree)

        # Database might have changed, objects might have been removed,
        # we need to reevaluate if all data is valid
        self.object_list.refresh_objects()

        self.top.connect_signals(
            {
                "on_close_clipboard": self.close,
                "on_clear_clicked": self.on_clear_clicked,
                "on_help_clicked": self.on_help_clicked,
            }
        )

        self.clear_all_btn.connect_object(
            "clicked", Gtk.ListStore.clear, ClipboardWindow.otree
        )

        mtv.restore_column_size()
        self.show()

    def clean_up(self) -> None:
        """Close observers and readers while retaining session clipboard rows."""
        self.object_list.dispose()
        self.object_list._widget.dispose()
        for owner, key in self._connections:
            owner.disconnect(key)
        self._connections = []

    def build_menu_names(self, obj):
        return (_("Clipboard"), None)

    def database_changed(self, database):
        self.db = database

    def set_clear_all_btn_sensitivity(
        self, treemodel=None, path=None, node=None, user_param1=None
    ):
        if treemodel:
            self.clear_all_btn.set_sensitive(True)
        else:
            self.clear_all_btn.set_sensitive(False)

    def set_clear_btn_sensitivity(self, sel=None, user_param1=None):
        if sel.count_selected_rows() == 0:
            self.clear_btn.set_sensitive(False)
        else:
            self.clear_btn.set_sensitive(True)

    def on_help_clicked(self, obj):
        """Display the relevant portion of Gramps manual"""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def on_clear_clicked(self, obj):
        """Remove selected rows from the Clipboard model only."""
        selection = self.object_list.get_selection()
        model, paths = selection.get_selected_rows()
        paths.reverse()
        for path in paths:
            node = model.get_iter(path)
            if node:
                model.remove(node)


# -------------------------------------------------------------------------
#
# ClipboardMultiTreeView class
#
# -------------------------------------------------------------------------
class ClipboardMultiTreeView(MultiTreeView):
    """
    TreeView that captures mouse events to make drag and drop work properly
    """

    def __init__(self, dbstate, uistate, title=None):
        super().__init__(uistate, "clipboard")
        self.dbstate = dbstate
        self.title = title if title else _("Clipboard")
        self._popup_connection = self.connect("popup-menu", self.on_popup_menu)
        self._reading_model = None
        self._model_connections = []
        self._readers = {}
        self.newmenu = None
        self._menu_generation = 0
        self._disposed = False

    def bind_model(self, model: Any) -> None:
        """Own subscriptions to the intentionally retained clipboard model."""
        for key in self._model_connections:
            self._reading_model.disconnect(key)
        self._model_connections = []
        self._reading_model = model
        if model is not None:
            self._model_connections = [
                model.connect(signal, self.cb_rows_changed)
                for signal in ("row-deleted", "row-inserted")
            ]

    def item_present(self, item: ClipWrapper) -> bool:
        """Check the exact retained wrapper, independent of current selection."""
        return (
            not self._disposed
            and self.get_model() is not None
            and any(row[1] is item for row in self.get_model())
        )

    def retire_menu(self) -> None:
        """Erase callbacks and their private captured menu state."""
        self._menu_generation += 1
        if self.newmenu is not None:
            self.newmenu.destroy()
            self.newmenu = None

    def retire_actions(self) -> None:
        """Close private readers and menus when their tree or window retires."""
        self.retire_menu()
        for dialog in tuple(self._readers):
            dialog.destroy()
        self._readers.clear()

    def cb_rows_changed(self, *args: Any) -> None:
        """Retire removed items while preserving readers of surviving copies."""
        self.retire_menu()
        for dialog, item in tuple(self._readers.items()):
            if not self.item_present(item):
                dialog.destroy()

    def dispose(self) -> None:
        """Release class-model and popup callbacks when the clipboard closes."""
        if self._disposed:
            return
        self.retire_actions()
        self.bind_model(None)
        self.disconnect(self._popup_connection)
        self._disposed = True

    def cb_read_retained(self, item: ClipWrapper) -> None:
        """Read complete detached data without resolving links or editing its copy."""
        if not self.item_present(item):
            return
        from gramps.gui.recordworkspace import note_preview
        from gramps.gen.lib import Note

        value = deepcopy(
            item._obj if isinstance(item, ClipObjWrapper) else item._snapshot
        )
        if value is None and not isinstance(item, ClipText):
            return
        dialog = Gtk.Dialog(
            title=_("Retained clipboard reading"), transient_for=self.get_toplevel()
        )
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        dialog.set_default_size(650, 550)
        box = dialog.get_content_area()
        heading = Gtk.Label(
            label=_("%(type)s — %(tree)s\nAvailability when opened: %(status)s")
            % {
                "type": item.get_type(),
                "tree": item.get_dbname(),
                "status": item._status,
            }
        )
        heading.set_selectable(True)
        heading.set_line_wrap(True)
        box.pack_start(heading, False, False, 8)
        meaning = Gtk.Label(
            label=(
                _("Copied detail: a detached snapshot")
                if isinstance(item, ClipObjWrapper)
                else (
                    _("Last complete reading of the linked record")
                    if item._objclass
                    else _("Retained text")
                )
            )
        )
        meaning.set_line_wrap(True)
        box.pack_start(meaning, False, False, 4)
        styled_buffer = None
        if isinstance(value, Note):
            styled = Gtk.ScrolledWindow()
            styled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            preview = note_preview(value)
            styled_buffer = preview.get_buffer()
            styled.add(preview)
            box.pack_start(styled, True, True, 4)
        text = Gtk.TextView()
        text.set_editable(False)
        text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text.get_accessible().set_name(_("Complete copied fields"))
        if isinstance(item, ClipText):
            reading = item.get_value()
        else:
            reading = "\n".join(copied_reading_lines(value))
            reading += "\n\n" + _("Native saved data") + "\n" + repr(value.serialize())
        text.get_buffer().set_text(reading)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(text)
        box.pack_start(scrolled, True, True, 4)
        self._readers[dialog] = item

        def cb_close(widget: Any, *args: Any) -> None:
            """Erase the detached reading and its exact owner registration."""
            text.get_buffer().set_text("")
            if styled_buffer is not None:
                styled_buffer.delete(
                    styled_buffer.get_start_iter(), styled_buffer.get_end_iter()
                )
            self._readers.pop(dialog, None)

        dialog.connect("destroy", cb_close)
        dialog.connect("response", lambda widget, response: widget.destroy())
        dialog.show_all()

    def on_button_press(self, widget, event):
        # Here we intercept mouse clicks on selected items so that we can
        # drag multiple items without the click selecting only one
        target = self.get_path_at_pos(int(event.x), int(event.y))
        if is_right_click(event):
            if target is None or target[0] is None:
                return True
            self._show_context_menu(widget.get_selection(), event, target[0])
            return True
        elif event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            model, paths = self.get_selection().get_selected_rows()
            for path in paths:
                node = model.get_iter(path)
                if node is not None:
                    _ob = model.get_value(node, 1)
                    objclass = _ob._objclass
                    handle = _ob._handle
                    if isinstance(_ob, (ClipObjWrapper, ClipText, ClipNote)):
                        self.cb_read_retained(_ob)
                    elif not self._is_current_tree_item(_ob, objclass):
                        if not _ob.has_current_origin():
                            self._show_foreign_tree_message()
                    else:
                        self.edit_obj(objclass, handle, _ob)
            return True
        # otherwise:
        super().on_button_press(widget, event)

    def on_popup_menu(self, widget) -> bool:
        """Open the clipboard context menu for the focused row."""
        path, focus_column = self.get_cursor()
        if path is None:
            return False
        return self._show_context_menu(
            self.get_selection(), None, path, True, focus_column
        )

    def _show_context_menu(
        self, selection, event, clicked_path, keyboard=False, focus_column=None
    ) -> bool:
        """Build the shared mouse and keyboard context menu for one row."""
        if clicked_path is None:
            return False
        if not selection.path_is_selected(clicked_path):
            selection.unselect_all()
            selection.select_path(clicked_path)
        store, paths = selection.get_selected_rows()
        if not paths:
            return False
        node = store.get_iter(clicked_path)
        item = store.get_value(node, 1) if node else None
        self.retire_menu()
        self.newmenu = Gtk.Menu()
        popup = self.newmenu
        generation = self._menu_generation
        database = self.dbstate.db

        def cb_dispatch(callback: Any) -> Any:
            """Bind each menu route to its exact model, item, tree and generation."""

            def cb_activate(widget: Any) -> None:
                """Ignore an action after its captured ownership was retired."""
                if (
                    self._menu_generation == generation
                    and self.dbstate.db is database
                    and self.get_model() is store
                    and item is not None
                    and self.item_present(item)
                ):
                    callback()

            return cb_activate

        if item is not None and (
            isinstance(item, (ClipObjWrapper, ClipText)) or item._snapshot is not None
        ):
            menu_item = Gtk.MenuItem(label=_("Read retained details"))
            menu_item.connect(
                "activate", cb_dispatch(lambda: self.cb_read_retained(item))
            )
            popup.append(menu_item)
            menu_item.show()
        if item is not None:
            objclass, handle = item._objclass, item._handle
        else:
            objclass, handle = None, None
        if item is not None and obj2class(objclass):
            if self._is_current_tree_item(item, objclass):
                menu_item = Gtk.MenuItem(
                    label=_("See %s details", "the object")
                    % glocale.trans_objclass(objclass)
                )
                menu_item.connect(
                    "activate",
                    cb_dispatch(
                        lambda: self._show_item_details(objclass, handle, item)
                    ),
                )
                popup.append(menu_item)
                menu_item.show()
                menu_item = Gtk.MenuItem(
                    label=_("Make %s active", "the object")
                    % glocale.trans_objclass(objclass)
                )
                menu_item.connect(
                    "activate",
                    cb_dispatch(lambda: self._make_item_active(objclass, item)),
                )
                popup.append(menu_item)
                menu_item.show()
            elif not item.has_current_origin():
                menu_item = Gtk.MenuItem(
                    label=_("This item belongs to another family tree")
                )
                menu_item.set_sensitive(False)
                popup.append(menu_item)
                menu_item.show()

            filter_items = []
            for path in paths:
                node = store.get_iter(path)
                if node:
                    selected_item = store.get_value(node, 1)
                    if selected_item._objclass == objclass:
                        filter_items.append(selected_item)
            gids = self._get_current_tree_gramps_ids(objclass, filter_items)
            if gids:
                menu_item = Gtk.MenuItem(
                    label=_("Create Filter from %s selected...", "the object")
                    % glocale.trans_objclass(objclass)
                )
                menu_item.connect(
                    "activate",
                    cb_dispatch(
                        lambda: self._make_current_tree_filter(
                            objclass, tuple(filter_items)
                        )
                    ),
                )
                popup.append(menu_item)
                menu_item.show()

        if not popup.get_children():
            return False
        if keyboard:
            popup.connect("deactivate", self._restore_keyboard_focus)
            column = focus_column or self.get_column(0)
            cell_area = self.get_cell_area(clicked_path, column)
            popup.popup_at_rect(
                self.get_bin_window(),
                cell_area,
                Gdk.Gravity.SOUTH_WEST,
                Gdk.Gravity.NORTH_WEST,
                None,
            )
        else:
            popup.popup_at_pointer(event)
        return True

    def _restore_keyboard_focus(self, menu) -> None:
        """Return keyboard focus to the clipboard after dismissing its menu."""
        self.grab_focus()

    def _is_current_tree_item(self, item: ClipWrapper, objclass: str) -> bool:
        """Return whether a clipboard item identifies a record in the open tree."""
        db = self.dbstate.db
        return bool(
            self.item_present(item)
            and item._origin_db is db
            and item._objclass == objclass
            and obj2class(objclass)
            and item.is_valid()
        )

    def _show_foreign_tree_message(self) -> None:
        """Explain why an action for another tree cannot be performed."""
        dialog = Gtk.MessageDialog(
            parent=self.get_toplevel(),
            flags=Gtk.DialogFlags.MODAL,
            type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.CLOSE,
            message_format=_(
                "This item belongs to another family tree or a previous tree session"
            ),
        )
        dialog.run()
        dialog.destroy()

    def _make_item_active(self, objclass: str, item: ClipWrapper) -> None:
        """Set the active record only when its source tree is still open."""
        if self._is_current_tree_item(item, objclass):
            self.uistate.set_active(item._handle, objclass)
        elif not item.has_current_origin():
            self._show_foreign_tree_message()

    def _show_item_details(
        self, objclass: str, handle: AnyHandle, item: ClipWrapper
    ) -> None:
        """Open details only while the clipboard item still resolves safely."""
        if self._is_current_tree_item(item, objclass) and item._handle == handle:
            self.edit_obj(objclass, handle, item)
        elif not item.has_current_origin():
            self._show_foreign_tree_message()

    def _get_current_tree_gramps_ids(
        self, objclass: str, items: Sequence[ClipWrapper]
    ) -> set[AnyGrampsID]:
        """Return IDs for selected clipboard records from the open tree."""
        db = self.dbstate.db
        ids = set()
        for item in items:
            if item._origin_db is not db:
                continue
            if not self._is_current_tree_item(item, objclass):
                return set()
            try:
                record = db.method("get_%s_from_handle", objclass)(item._handle)
            except Exception:
                return set()
            if record is None:
                return set()
            ids.add(record.gramps_id)
        return ids

    def _make_current_tree_filter(
        self, objclass: str, items: Sequence[ClipWrapper]
    ) -> None:
        """Create a filter from records that still belong to the open tree."""
        gids = self._get_current_tree_gramps_ids(objclass, items)
        if gids:
            make_filter(self.dbstate, self.uistate, objclass, gids, title=self.title)
        elif any(not item.has_current_origin() for item in items):
            self._show_foreign_tree_message()

    def edit_obj(
        self, objclass: str, handle: AnyHandle, item: ClipWrapper | None = None
    ) -> None:
        from .editors import (
            EditPerson,
            EditEvent,
            EditFamily,
            EditSource,
            EditPlace,
            EditRepository,
            EditNote,
            EditMedia,
            EditCitation,
            EditDNATest,
            EditDNAMatch,
        )

        if obj2class(objclass):  # make sure it is an editable object
            if item is None:
                return
            if self._is_current_tree_item(item, objclass) and item._handle == handle:
                g_object = self.dbstate.db.method("get_%s_from_handle", objclass)(
                    handle
                )
                try:
                    locals()["Edit" + objclass](
                        self.dbstate, self.uistate, [], g_object
                    )
                except WindowActiveError:
                    pass
            elif not item.has_current_origin():
                self._show_foreign_tree_message()


def short(val, size=60):
    if len(val) > size:
        return "%s..." % val[0:size]
    return val


def place_title(db, event):
    return place_displayer.display_event(db, event)


def gen_refresh_obj(func: Callable[..., Any], source_dbid: str) -> Callable[..., Any]:
    """Bind a refresh signal to the tree that emitted it."""
    return lambda dummy=None: func(dummy, source_dbid)


def gen_del_obj(
    func: Callable[..., Any], t: str, source_dbid: str
) -> Callable[..., Any]:
    """Bind a deletion signal to the tree that emitted it."""
    return lambda handle_list: func(handle_list, t, source_dbid)


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
def Clipboard(database, person, callback, parent=None):
    ClipboardWindow(database, parent)
