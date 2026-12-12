#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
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

from ._hastype import HasType as HasType
from ._allevents import AllEvents as AllEvents
from ._hasgallery import HasGallery as HasGallery
from ._hasidof import HasIdOf as HasIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._hascitation import HasCitation as HasCitation
from ._hasevent import HasEvent as HasEvent
from ._hasnote import HasNote as HasNote
from ._hasnoteregexp import HasNoteRegexp as HasNoteRegexp
from ._hasnotematchingsubstringof import HasNoteMatchingSubstringOf
from ._hasnotetag import HasNoteTag
from ._hasnotetype import HasNoteType
from ._hasreferencecountof import HasReferenceCountOf as HasReferenceCountOf
from ._hassourcecount import HasSourceCount as HasSourceCount
from ._eventprivate import EventPrivate as EventPrivate
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._matchespersonfilter import MatchesPersonFilter
from ._matchessourceconfidence import MatchesSourceConfidence as MatchesSourceConfidence
from ._matchessourcefilter import MatchesSourceFilter
from ._hasattribute import HasAttribute as HasAttribute
from ._hasdata import HasData as HasData
from ._changedsince import ChangedSince as ChangedSince
from ._hastag import HasTag as HasTag
from ._matchesplacefilter import MatchesPlaceFilter
from ._hasdayofweek import HasDayOfWeek as HasDayOfWeek

editor_rule_list = [
    AllEvents,
    HasType,
    HasIdOf,
    HasGallery,
    RegExpIdOf,
    HasCitation,
    HasNote,
    HasNoteRegexp,
    HasNoteTag,
    HasNoteType,
    HasReferenceCountOf,
    HasSourceCount,
    EventPrivate,
    MatchesFilter,
    MatchesPersonFilter,
    MatchesSourceConfidence,
    MatchesSourceFilter,
    HasAttribute,
    HasData,
    ChangedSince,
    HasTag,
    MatchesPlaceFilter,
    HasDayOfWeek,
]
