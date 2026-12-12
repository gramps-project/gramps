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

CustomFilters = None

from ..const import CUSTOM_FILTERS
from ._filterlist import FilterList as FilterList
from ._genericfilter import (
    GenericFilter as GenericFilter,
    GenericFilterFactory as GenericFilterFactory,
    DeferredFilter as DeferredFilter,
    DeferredFamilyFilter as DeferredFamilyFilter,
)
from ._paramfilter import ParamFilter
from ._searchfilter import (
    SearchFilter as SearchFilter,
    ExactSearchFilter as ExactSearchFilter,
)


def reload_custom_filters():
    global CustomFilters
    replacement = FilterList(CUSTOM_FILTERS)
    replacement.load()
    if replacement.load_error is None or CustomFilters is None:
        CustomFilters = replacement


def set_custom_filters(filter_list):
    global CustomFilters
    CustomFilters = filter_list


# if not CustomFilters:  # moved to viewmanager
# reload_custom_filters()
