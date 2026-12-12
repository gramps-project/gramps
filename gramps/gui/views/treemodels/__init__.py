# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009  Benny Malengier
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
Package init for the treemodels package.
"""

from .peoplemodel import (
    PeopleBaseModel as PeopleBaseModel,
    PersonListModel,
    PersonTreeModel as PersonTreeModel,
)
from .familymodel import FamilyModel as FamilyModel
from .eventmodel import EventModel as EventModel
from .sourcemodel import SourceModel as SourceModel
from .placemodel import PlaceBaseModel, PlaceListModel, PlaceTreeModel
from .mediamodel import MediaModel as MediaModel
from .repomodel import RepositoryModel as RepositoryModel
from .notemodel import NoteModel as NoteModel
from .citationbasemodel import CitationBaseModel
from .citationlistmodel import CitationListModel
from .citationtreemodel import CitationTreeModel as CitationTreeModel
from .dnatestmodel import DNATestModel as DNATestModel
from .dnamatchmodel import DNAMatchModel as DNAMatchModel
