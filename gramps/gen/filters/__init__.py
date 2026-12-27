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
Package providing filtering framework for Gramps.
"""

from ..db.base import DbReadBase
from ._filterlist import FilterList
from ._dbfilterlist import DbFilterList, import_legacy_filters
from ._genericfilter import (
    GenericFilter,
    GenericFilterFactory,
    DeferredFilter,
    DeferredFamilyFilter,
)
from ._paramfilter import ParamFilter
from ._searchfilter import SearchFilter, ExactSearchFilter


# The custom filters of the open family tree. This is rebound whenever they are
# reloaded, so look it up when needed rather than importing it at module level.
CustomFilters = FilterList("")


def reload_custom_filters(db: DbReadBase) -> None:
    """
    Make the custom filters stored in a family tree the current ones.

    :param db: The database to read the custom filters from.
    :type db: DbReadBase
    """
    global CustomFilters
    CustomFilters = DbFilterList(db)
    CustomFilters.load()


def set_custom_filters(filter_list):
    global CustomFilters
    CustomFilters = filter_list
