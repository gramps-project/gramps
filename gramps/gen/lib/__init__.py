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

"""The core library of Gramps objects"""

# Dates
from .date import Date as Date, DateError as DateError, Span as Span

# Secondary objects
from .secondaryobj import SecondaryObject
from .address import Address as Address
from .location import Location as Location
from .attribute import Attribute as Attribute
from .srcattribute import SrcAttribute as SrcAttribute
from .dnaattr import DNAAttribute as DNAAttribute
from .eventref import EventRef as EventRef
from .ldsord import LdsOrd as LdsOrd
from .mediaref import MediaRef as MediaRef
from .name import Name as Name
from .placename import PlaceName as PlaceName
from .placeref import PlaceRef as PlaceRef
from .reporef import RepoRef as RepoRef
from .surname import Surname as Surname
from .url import Url as Url
from .childref import ChildRef as ChildRef

# Primary objects
from .primaryobj import PrimaryObject as PrimaryObject
from .person import Person as Person
from .personref import PersonRef as PersonRef
from .family import Family as Family
from .event import Event as Event
from .place import Place as Place
from .src import Source as Source
from .media import Media as Media
from .repo import Repository as Repository
from .note import Note as Note
from .citation import Citation as Citation

# Table objects
from .tag import Tag as Tag

# These are actually metadata
from .genderstats import GenderStats
from .researcher import Researcher as Researcher

# Type classes
from .grampstype import GrampsType as GrampsType
from .nametype import NameType as NameType
from .attrtype import AttributeType as AttributeType
from .srcattrtype import SrcAttributeType as SrcAttributeType
from .dnaattrtype import DNAAttributeType as DNAAttributeType
from .urltype import UrlType as UrlType
from .childreftype import ChildRefType as ChildRefType
from .repotype import RepositoryType as RepositoryType
from .eventtype import EventType as EventType
from .familyreltype import FamilyRelType as FamilyRelType
from .srcmediatype import SourceMediaType as SourceMediaType
from .eventroletype import EventRoleType as EventRoleType
from .markertype import MarkerType as MarkerType
from .nameorigintype import NameOriginType as NameOriginType
from .notetype import NoteType as NoteType
from .styledtexttagtype import StyledTextTagType as StyledTextTagType
from .placetype import PlaceType as PlaceType
from .dnaprovidertype import DNAProviderType as DNAProviderType
from .dnatesttype import DNATestType as DNATestType
from .dnagenomebuildtype import DNAGenomeBuildType as DNAGenomeBuildType
from .dnatest import DNATest as DNATest
from .dnasegment import DNASegment as DNASegment
from .sharedancestor import SharedAncestor as SharedAncestor
from .predictedrelationship import PredictedRelationship as PredictedRelationship
from .dnamatch import DNAMatch as DNAMatch

# Text
from .styledtexttag import StyledTextTag as StyledTextTag
from .styledtext import StyledText as StyledText

# Familysearch
from .fs.familysearchsync import FamilySearchSync as FamilySearchSync
