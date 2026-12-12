#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Ian Davis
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
Package providing filter rules for DNA matches.
"""

from ._alldnamatches import AllDNAMatches as AllDNAMatches
from ._hasidof import HasIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._hastag import HasTag as HasTag
from ._dnamatchprivate import DNAMatchPrivate
from ._changedsince import ChangedSince
from ._hasnote import HasNote
from ._hasnoteregexp import HasNoteRegexp
from ._hasnotetag import HasNoteTag
from ._hasgallery import HasGallery
from ._hasreferencecountof import HasReferenceCountOf
from ._hasattribute import HasAttribute
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._hassubjectaccountname import HasSubjectAccountName as HasSubjectAccountName
from ._hasmatchaccountname import HasMatchAccountName as HasMatchAccountName
from ._hassubjectpersonname import HasSubjectPersonName as HasSubjectPersonName
from ._hasmatchpersonname import HasMatchPersonName as HasMatchPersonName
from ._hasprovider import HasProvider as HasProvider
from ._hassharedcm import HasSharedCm as HasSharedCm
from ._hassegment import HasSegment
from ._hasmatchperson import HasMatchPerson
from ._hassubjectperson import HasSubjectPerson
from ._hassharedancestor import HasSharedAncestor
from ._hasnosharedancestors import HasNoSharedAncestors
from ._matchessubjecttestfilter import MatchesSubjectTestFilter
from ._matchesmatchtestfilter import MatchesMatchTestFilter
from ._sharessegmentwithmatch import SharesSegmentWithMatch
from ._hassegmentoverlapping import HasSegmentOverlapping

editor_rule_list: list[type] = [
    AllDNAMatches,
    HasIdOf,
    RegExpIdOf,
    HasTag,
    DNAMatchPrivate,
    ChangedSince,
    HasNote,
    HasNoteRegexp,
    HasNoteTag,
    HasGallery,
    HasReferenceCountOf,
    HasAttribute,
    MatchesFilter,
    HasProvider,
    HasSharedCm,
    HasSegment,
    HasMatchPerson,
    HasSubjectPerson,
    HasSharedAncestor,
    HasNoSharedAncestors,
    MatchesSubjectTestFilter,
    MatchesMatchTestFilter,
    SharesSegmentWithMatch,
    HasSegmentOverlapping,
]
