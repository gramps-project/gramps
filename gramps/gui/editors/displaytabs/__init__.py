#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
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


# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

log = logging.getLogger("gui.editors.displaytabs")

# first import models
from .childmodel import ChildModel as ChildModel

# Then import tab classes
from .grampstab import GrampsTab as GrampsTab
from .embeddedlist import (
    EmbeddedList as EmbeddedList,
    TEXT_COL as TEXT_COL,
    MARKUP_COL as MARKUP_COL,
    ICON_COL as ICON_COL,
)
from .addrembedlist import AddrEmbedList as AddrEmbedList
from .attrembedlist import AttrEmbedList as AttrEmbedList
from .backreflist import BackRefList
from .eventattrembedlist import EventAttrEmbedList as EventAttrEmbedList
from .eventbackreflist import EventBackRefList as EventBackRefList
from .eventembedlist import EventEmbedList as EventEmbedList
from .familyattrembedlist import FamilyAttrEmbedList as FamilyAttrEmbedList
from .familybackreflist import FamilyBackRefList as FamilyBackRefList
from .familyldsembedlist import FamilyLdsEmbedList as FamilyLdsEmbedList
from .gallerytab import GalleryTab as GalleryTab
from .ldsembedlist import LdsEmbedList as LdsEmbedList
from .locationembedlist import LocationEmbedList as LocationEmbedList
from .mediaattrembedlist import MediaAttrEmbedList as MediaAttrEmbedList
from .mediabackreflist import MediaBackRefList as MediaBackRefList
from .nameembedlist import NameEmbedList as NameEmbedList
from .notebackreflist import NoteBackRefList as NoteBackRefList
from .notetab import NoteTab as NoteTab
from .citationbackreflist import CitationBackRefList as CitationBackRefList
from .citationembedlist import CitationEmbedList as CitationEmbedList
from .personeventembedlist import PersonEventEmbedList as PersonEventEmbedList
from .personrefembedlist import PersonRefEmbedList as PersonRefEmbedList
from .personbackreflist import PersonBackRefList as PersonBackRefList
from .placebackreflist import PlaceBackRefList as PlaceBackRefList
from .placenameembedlist import PlaceNameEmbedList as PlaceNameEmbedList
from .placerefembedlist import PlaceRefEmbedList as PlaceRefEmbedList
from .repoembedlist import RepoEmbedList as RepoEmbedList
from .surnametab import SurnameTab as SurnameTab
from .sourcebackreflist import SourceBackRefList as SourceBackRefList
from .srcattrembedlist import SrcAttrEmbedList as SrcAttrEmbedList
from .webembedlist import WebEmbedList as WebEmbedList
from .dnatestbackreflist import DNATestBackRefList
from .predictedrelationshipembedlist import PredictedRelationshipEmbedList
from .sharedancestorembedlist import SharedAncestorEmbedList
from .dnasegmentembedlist import DNASegmentEmbedList
from .dnatestattr import DNATestAttrEmbedList as DNATestAttrEmbedList
from .dnamatchattr import DNAMatchAttrEmbedList as DNAMatchAttrEmbedList
