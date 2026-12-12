#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2007  Donald N. Allingham
# Copyright (C) 2007-2008  Brian G. Matherly
# Copyright (C) 2017-      Serge Noiraud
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

from ._allplaces import AllPlaces as AllPlaces
from ._hascitation import HasCitation as HasCitation
from ._hasgallery import HasGallery as HasGallery
from ._hasidof import HasIdOf as HasIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._hasnote import HasNote as HasNote
from ._hasnoteregexp import HasNoteRegexp as HasNoteRegexp
from ._hasnotematchingsubstringof import HasNoteMatchingSubstringOf
from ._hasnotetag import HasNoteTag
from ._hasnotetype import HasNoteType
from ._hasreferencecountof import HasReferenceCountOf as HasReferenceCountOf
from ._hassourcecount import HasSourceCount as HasSourceCount
from ._hassourceof import HasSourceOf as HasSourceOf
from ._placeprivate import PlacePrivate as PlacePrivate
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._hasplace import HasPlace as HasPlace
from ._hasdata import HasData as HasData
from ._hasnolatorlon import HasNoLatOrLon as HasNoLatOrLon
from ._inlatlonneighborhood import InLatLonNeighborhood as InLatLonNeighborhood
from ._isenclosedby import IsEnclosedBy as IsEnclosedBy
from ._matcheseventfilter import MatchesEventFilter
from ._matchessourceconfidence import MatchesSourceConfidence as MatchesSourceConfidence
from ._changedsince import ChangedSince as ChangedSince
from ._hastag import HasTag as HasTag
from ._hastitle import HasTitle as HasTitle
from ._withinarea import WithinArea as WithinArea

editor_rule_list = [
    AllPlaces,
    HasCitation,
    HasGallery,
    HasIdOf,
    RegExpIdOf,
    HasNote,
    HasNoteRegexp,
    HasNoteTag,
    HasNoteType,
    HasReferenceCountOf,
    HasSourceCount,
    HasSourceOf,
    PlacePrivate,
    MatchesFilter,
    MatchesSourceConfidence,
    HasData,
    HasNoLatOrLon,
    InLatLonNeighborhood,
    MatchesEventFilter,
    ChangedSince,
    HasTag,
    HasTitle,
    WithinArea,
    IsEnclosedBy,
]
