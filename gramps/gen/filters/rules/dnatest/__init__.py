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
Package providing filter rules for DNA tests.
"""

from ._alldnatests import AllDNATests as AllDNATests
from ._hasidof import HasIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._hastag import HasTag as HasTag
from ._dnatestprivate import DNATestPrivate
from ._changedsince import ChangedSince
from ._hasnote import HasNote
from ._hasnoteregexp import HasNoteRegexp
from ._hasnotetag import HasNoteTag
from ._hasgallery import HasGallery
from ._hasreferencecountof import HasReferenceCountOf
from ._hasattribute import HasAttribute
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._matchespersonfilter import MatchesPersonFilter
from ._hasdnatest import HasDNATest as HasDNATest
from ._hasperson import HasPerson
from ._hasprovider import HasProvider as HasProvider
from ._hastesttype import HasTestType as HasTestType
from ._hasyhaplogroup import HasYHaplogroup
from ._hasmthaplogroup import HasMtHaplogroup
from ._isunidentified import IsUnidentified as IsUnidentified
from ._matchesbothtestsof import MatchesBothTestsOf

editor_rule_list: list[type] = [
    AllDNATests,
    HasIdOf,
    RegExpIdOf,
    HasTag,
    DNATestPrivate,
    ChangedSince,
    HasNote,
    HasNoteRegexp,
    HasNoteTag,
    HasGallery,
    HasReferenceCountOf,
    HasAttribute,
    MatchesFilter,
    MatchesPersonFilter,
    MatchesBothTestsOf,
    HasPerson,
    HasProvider,
    HasTestType,
    HasYHaplogroup,
    HasMtHaplogroup,
    IsUnidentified,
]
