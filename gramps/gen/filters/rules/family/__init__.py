#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2007  Donald N. Allingham
# Copyright (C) 2007-2008  Brian G. Matherly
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

"""
Package providing filter rules for Gramps.
"""

from ._searchfathername import SearchFatherName
from ._searchmothername import SearchMotherName
from ._searchchildname import SearchChildName
from ._regexpfathername import RegExpFatherName as RegExpFatherName
from ._regexpmothername import RegExpMotherName as RegExpMotherName
from ._regexpchildname import RegExpChildName as RegExpChildName

from ._hasreltype import HasRelType as HasRelType
from ._allfamilies import AllFamilies as AllFamilies
from ._hasgallery import HasGallery as HasGallery
from ._hasidof import HasIdOf as HasIdOf
from ._haslds import HasLDS as HasLDS
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._hasnote import HasNote as HasNote
from ._hasnoteregexp import HasNoteRegexp as HasNoteRegexp
from ._hasnotematchingsubstringof import HasNoteMatchingSubstringOf
from ._hasnotetag import HasNoteTag
from ._hasnotetype import HasNoteType
from ._hassourcecount import HasSourceCount as HasSourceCount
from ._hassourceof import HasSourceOf as HasSourceOf
from ._hasreferencecountof import HasReferenceCountOf as HasReferenceCountOf
from ._hascitation import HasCitation as HasCitation
from ._familyprivate import FamilyPrivate as FamilyPrivate
from ._hasattribute import HasAttribute as HasAttribute
from ._hasevent import HasEvent as HasEvent
from ._isbookmarked import IsBookmarked as IsBookmarked
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._matchessourceconfidence import MatchesSourceConfidence as MatchesSourceConfidence
from ._fatherhasnameof import FatherHasNameOf as FatherHasNameOf
from ._fatherhasidof import FatherHasIdOf as FatherHasIdOf
from ._motherhasnameof import MotherHasNameOf as MotherHasNameOf
from ._motherhasidof import MotherHasIdOf as MotherHasIdOf
from ._childhasnameof import ChildHasNameOf as ChildHasNameOf
from ._childhasidof import ChildHasIdOf as ChildHasIdOf
from ._changedsince import ChangedSince as ChangedSince
from ._hastag import HasTag as HasTag
from ._hastwins import HasTwins as HasTwins
from ._isancestorof import IsAncestorOf as IsAncestorOf
from ._isdescendantof import IsDescendantOf as IsDescendantOf

editor_rule_list = [
    AllFamilies,
    HasRelType,
    HasGallery,
    HasIdOf,
    HasLDS,
    HasNote,
    HasNoteTag,
    HasNoteType,
    RegExpIdOf,
    HasNoteRegexp,
    HasReferenceCountOf,
    HasSourceCount,
    HasSourceOf,
    HasCitation,
    FamilyPrivate,
    HasEvent,
    HasAttribute,
    IsBookmarked,
    MatchesFilter,
    MatchesSourceConfidence,
    FatherHasNameOf,
    FatherHasIdOf,
    MotherHasNameOf,
    MotherHasIdOf,
    ChildHasNameOf,
    ChildHasIdOf,
    ChangedSince,
    HasTag,
    HasTwins,
    IsAncestorOf,
    IsDescendantOf,
]
