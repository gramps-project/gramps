#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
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

from ._allrepos import AllRepos as AllRepos
from ._hasidof import HasIdOf as HasIdOf
from ._regexpidof import RegExpIdOf as RegExpIdOf
from ._hasattribute import HasAttribute
from ._hasnoteregexp import HasNoteRegexp as HasNoteRegexp
from ._hasnotematchingsubstringof import HasNoteMatchingSubstringOf
from ._hasnotetype import HasNoteType
from ._hasnotetag import HasNoteTag
from ._hasreferencecountof import HasReferenceCountOf as HasReferenceCountOf
from ._repoprivate import RepoPrivate as RepoPrivate
from ._matchesfilter import MatchesFilter as MatchesFilter
from ._hasrepo import HasRepo as HasRepo
from ._changedsince import ChangedSince as ChangedSince
from ._matchesnamesubstringof import MatchesNameSubstringOf as MatchesNameSubstringOf
from ._hastag import HasTag as HasTag

editor_rule_list = [
    AllRepos,
    HasAttribute,
    HasIdOf,
    RegExpIdOf,
    HasNoteRegexp,
    HasNoteType,
    HasNoteTag,
    HasReferenceCountOf,
    RepoPrivate,
    MatchesFilter,
    ChangedSince,
    MatchesNameSubstringOf,
    HasTag,
    HasRepo,
]
