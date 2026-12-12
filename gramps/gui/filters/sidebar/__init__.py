#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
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
Package providing sidebar filters for Gramps.
"""

from ._sidebarfilter import SidebarFilter as SidebarFilter
from ._personsidebarfilter import PersonSidebarFilter as PersonSidebarFilter
from ._familysidebarfilter import FamilySidebarFilter as FamilySidebarFilter
from ._eventsidebarfilter import EventSidebarFilter as EventSidebarFilter
from ._sourcesidebarfilter import SourceSidebarFilter as SourceSidebarFilter
from ._citationsidebarfilter import CitationSidebarFilter as CitationSidebarFilter
from ._placesidebarfilter import PlaceSidebarFilter as PlaceSidebarFilter
from ._mediasidebarfilter import MediaSidebarFilter as MediaSidebarFilter
from ._reposidebarfilter import RepoSidebarFilter as RepoSidebarFilter
from ._notesidebarfilter import NoteSidebarFilter as NoteSidebarFilter
from ._dnatestsidebarfilter import DNATestSidebarFilter as DNATestSidebarFilter
from ._dnamatchsidebarfilter import DNAMatchSidebarFilter as DNAMatchSidebarFilter
