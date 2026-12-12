#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2007  Donald N. Allingham
# Copyright (C) 2007-2008   Brian G. Matherly
# Copyright (C) 2011       Tim G L Lyons
# Copyright (C) 2011       Doug Blank <doug.blank@gmail.com>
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
Package providing filter rules for Gramps.
"""

from ._disconnected import Disconnected as Disconnected
from ._everyone import Everyone as Everyone
from ._familywithincompleteevent import (
    FamilyWithIncompleteEvent as FamilyWithIncompleteEvent,
)
from ._hasaddress import HasAddress as HasAddress
from ._hasaddresstext import HasAddressText
from ._hasalternatename import HasAlternateName as HasAlternateName
from ._hasassociation import HasAssociation as HasAssociation
from ._hasattribute import HasAttribute as HasAttribute
from ._hasbirth import HasBirth as HasBirth
from ._hascitation import HasCitation
from ._hascommonancestorwith import HasCommonAncestorWith as HasCommonAncestorWith
from ._hascommonancestorwithfiltermatch import (
    HasCommonAncestorWithFilterMatch as HasCommonAncestorWithFilterMatch,
)
from ._hasdeath import HasDeath as HasDeath
from ._hasevent import HasEvent as HasEvent
from ._hasfamilyattribute import HasFamilyAttribute as HasFamilyAttribute
from ._hasfamilyevent import HasFamilyEvent as HasFamilyEvent
from ._hasgallery import HavePhotos as HavePhotos
from ._hasidof import HasIdOf as HasIdOf
from ._haslds import HasLDS as HasLDS
from ._hasnameof import HasNameOf as HasNameOf
from ._hasnameorigintype import HasNameOriginType as HasNameOriginType
from ._hasnametype import HasNameType as HasNameType
from ._hasnickname import HasNickname as HasNickname
from ._hasnote import HasNote
from ._hasnotematchingsubstringof import HasNoteMatchingSubstringOf
from ._hasnoteregexp import HasNoteRegexp as HasNoteRegexp
from ._hasnotetag import HasNoteTag as HasNoteTag
from ._hasnotetype import HasNoteType
from ._hasothergender import HasOtherGender as HasOtherGender
from ._hasrelationship import HasRelationship as HasRelationship
from ._hassourcecount import HasSourceCount
from ._hassourceof import HasSourceOf as HasSourceOf
from ._hastag import HasTag as HasTag
from ._hasdnatest import HasDNATest
from ._hasdnatestwithtag import HasDNATestWithTag
from ._hasdnatestwithattribute import HasDNATestWithAttribute
from ._hasyhaplogroup import HasYHaplogroup
from ._hasmthaplogroup import HasMtHaplogroup
from ._hasdnamatch import HasDNAMatch
from ._hasdnamatchwithsharedancestor import HasDNAMatchWithSharedAncestor
from ._issharedancestor import IsSharedAncestor
from ._issharedancestorindnamatchesof import IsSharedAncestorInDNAMatchesOf
from ._hastextmatchingregexpof import HasTextMatchingRegexpOf as HasTextMatchingRegexpOf
from ._hastextmatchingsubstringof import (
    HasTextMatchingSubstringOf as HasTextMatchingSubstringOf,
)
from ._hasunknowngender import HasUnknownGender as HasUnknownGender
from ._havealtfamilies import HaveAltFamilies as HaveAltFamilies
from ._havechildren import HaveChildren as HaveChildren
from ._incompletenames import IncompleteNames as IncompleteNames
from ._isancestorof import IsAncestorOf as IsAncestorOf
from ._isancestoroffiltermatch import IsAncestorOfFilterMatch as IsAncestorOfFilterMatch
from ._isbookmarked import IsBookmarked as IsBookmarked
from ._ischildoffiltermatch import IsChildOfFilterMatch as IsChildOfFilterMatch
from ._isdefaultperson import IsDefaultPerson as IsDefaultPerson
from ._isdescendantfamilyof import IsDescendantFamilyOf as IsDescendantFamilyOf
from ._isdescendantfamilyoffiltermatch import (
    IsDescendantFamilyOfFilterMatch as IsDescendantFamilyOfFilterMatch,
)
from ._isdescendantof import IsDescendantOf as IsDescendantOf
from ._isdescendantoffiltermatch import (
    IsDescendantOfFilterMatch as IsDescendantOfFilterMatch,
)
from ._isduplicatedancestorof import IsDuplicatedAncestorOf as IsDuplicatedAncestorOf
from ._isfemale import IsFemale as IsFemale
from ._islessthannthgenerationancestorof import (
    IsLessThanNthGenerationAncestorOf as IsLessThanNthGenerationAncestorOf,
)
from ._islessthannthgenerationancestorofbookmarked import (
    IsLessThanNthGenerationAncestorOfBookmarked as IsLessThanNthGenerationAncestorOfBookmarked,
)
from ._islessthannthgenerationancestorofdefaultperson import (
    IsLessThanNthGenerationAncestorOfDefaultPerson as IsLessThanNthGenerationAncestorOfDefaultPerson,
)
from ._islessthannthgenerationdescendantof import (
    IsLessThanNthGenerationDescendantOf as IsLessThanNthGenerationDescendantOf,
)
from ._ismale import IsMale as IsMale
from ._ismorethannthgenerationancestorof import (
    IsMoreThanNthGenerationAncestorOf as IsMoreThanNthGenerationAncestorOf,
)
from ._ismorethannthgenerationdescendantof import (
    IsMoreThanNthGenerationDescendantOf as IsMoreThanNthGenerationDescendantOf,
)
from ._isparentoffiltermatch import IsParentOfFilterMatch as IsParentOfFilterMatch
from ._issiblingoffiltermatch import IsSiblingOfFilterMatch as IsSiblingOfFilterMatch
from ._isspouseoffiltermatch import IsSpouseOfFilterMatch as IsSpouseOfFilterMatch
from ._iswitness import IsWitness as IsWitness
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._matcheseventfilter import MatchesEventFilter
from ._matchessourceconfidence import MatchesSourceConfidence
from ._missingparent import MissingParent as MissingParent
from ._multiplemarriages import MultipleMarriages as MultipleMarriages
from ._nevermarried import NeverMarried as NeverMarried
from ._nobirthdate import NoBirthdate as NoBirthdate
from ._nodeathdate import NoDeathdate as NoDeathdate
from ._peopleprivate import PeoplePrivate as PeoplePrivate
from ._peoplepublic import PeoplePublic as PeoplePublic
from ._personwithincompleteevent import (
    PersonWithIncompleteEvent as PersonWithIncompleteEvent,
)
from ._probablyalive import ProbablyAlive as ProbablyAlive
from ._relationshippathbetween import RelationshipPathBetween as RelationshipPathBetween
from ._deeprelationshippathbetween import (
    DeepRelationshipPathBetween as DeepRelationshipPathBetween,
)
from ._relationshippathbetweenbookmarks import (
    RelationshipPathBetweenBookmarks as RelationshipPathBetweenBookmarks,
)
from ._searchname import SearchName as SearchName
from ._regexpname import RegExpName as RegExpName
from ._matchidof import MatchIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._changedsince import ChangedSince
from ._isrelatedwith import IsRelatedWith as IsRelatedWith
from ._hassoundexname import HasSoundexName as HasSoundexName

# -------------------------------------------------------------------------
#
# This is used by Custom Filter Editor tool
#
# -------------------------------------------------------------------------
editor_rule_list = [
    Everyone,
    IsFemale,
    IsMale,
    HasOtherGender,
    HasUnknownGender,
    IsDefaultPerson,
    IsBookmarked,
    HasAlternateName,
    HasAddress,
    HasAddressText,
    HasAssociation,
    HasIdOf,
    HasLDS,
    HasNameOf,
    HasNameOriginType,
    HasNameType,
    HasNickname,
    HasRelationship,
    HasDeath,
    HasBirth,
    HasCitation,
    HasEvent,
    HasFamilyEvent,
    HasAttribute,
    HasFamilyAttribute,
    HasTag,
    HasDNATest,
    HasDNATestWithTag,
    HasDNATestWithAttribute,
    HasYHaplogroup,
    HasMtHaplogroup,
    HasDNAMatch,
    HasDNAMatchWithSharedAncestor,
    IsSharedAncestor,
    IsSharedAncestorInDNAMatchesOf,
    HasSourceCount,
    HasSourceOf,
    HaveAltFamilies,
    HavePhotos,
    HaveChildren,
    IncompleteNames,
    NeverMarried,
    MultipleMarriages,
    NoBirthdate,
    NoDeathdate,
    PersonWithIncompleteEvent,
    FamilyWithIncompleteEvent,
    ProbablyAlive,
    PeoplePrivate,
    PeoplePublic,
    IsWitness,
    IsDescendantOf,
    IsDescendantFamilyOf,
    IsDescendantFamilyOfFilterMatch,
    IsLessThanNthGenerationAncestorOfDefaultPerson,
    IsDescendantOfFilterMatch,
    IsDuplicatedAncestorOf,
    IsLessThanNthGenerationDescendantOf,
    IsMoreThanNthGenerationDescendantOf,
    IsAncestorOf,
    IsAncestorOfFilterMatch,
    IsLessThanNthGenerationAncestorOf,
    IsLessThanNthGenerationAncestorOfBookmarked,
    IsMoreThanNthGenerationAncestorOf,
    HasCommonAncestorWith,
    HasCommonAncestorWithFilterMatch,
    MatchesFilter,
    MatchesEventFilter,
    MatchesSourceConfidence,
    MissingParent,
    IsChildOfFilterMatch,
    IsParentOfFilterMatch,
    IsSpouseOfFilterMatch,
    IsSiblingOfFilterMatch,
    RelationshipPathBetween,
    DeepRelationshipPathBetween,
    RelationshipPathBetweenBookmarks,
    HasTextMatchingSubstringOf,
    HasNote,
    HasNoteTag,
    HasNoteType,
    HasNoteRegexp,
    RegExpIdOf,
    RegExpName,
    Disconnected,
    ChangedSince,
    IsRelatedWith,
    HasSoundexName,
]
