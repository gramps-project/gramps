#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
# Copyright (C) 2007       Brian G. Matherly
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

from ._allnotes import AllNotes as AllNotes
from ._hasidof import HasIdOf as HasIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._matchesregexpof import MatchesRegexpOf as MatchesRegexpOf
from ._matchessubstringof import MatchesSubstringOf
from ._hasreferencecountof import HasReferenceCountOf as HasReferenceCountOf
from ._noteprivate import NotePrivate as NotePrivate
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._hasnote import HasNote as HasNote
from ._changedsince import ChangedSince as ChangedSince
from ._hastag import HasTag as HasTag
from ._hastype import HasType as HasType

editor_rule_list = [
    AllNotes,
    HasIdOf,
    RegExpIdOf,
    HasNote,
    MatchesRegexpOf,
    HasReferenceCountOf,
    NotePrivate,
    MatchesFilter,
    ChangedSince,
    HasTag,
    HasType,
]
