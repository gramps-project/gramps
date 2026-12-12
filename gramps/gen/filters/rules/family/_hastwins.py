#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013    Nick Hall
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

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .. import Rule
from ....lib.childreftype import ChildRefType
from ....const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# Typing modules
#
# -------------------------------------------------------------------------
from ....lib import Family
from ....db import Database


# -------------------------------------------------------------------------
#
# HasTwins
#
# -------------------------------------------------------------------------
class HasTwins(Rule):
    """Rule that checks for a family with twins"""

    name = _("Families with twins")
    description = _("Matches families with twins")
    category = _("Child filters")

    def apply_to_one(self, db: Database, family: Family) -> bool:
        """Find repeated non-empty birth dates among maternal birth children."""
        dates: set[int] = set()
        for childref in family.child_ref_list:
            if not childref.ref or int(childref.mrel.value) != ChildRefType.BIRTH:
                continue
            child = db.get_person_from_handle(childref.ref)
            reference = child.get_birth_ref() if child else None
            if not reference or not reference.ref:
                continue
            birth = db.get_event_from_handle(reference.ref)
            if not birth or not birth.date:
                continue
            sortval = birth.date.get_sort_value()
            if sortval:
                if sortval in dates:
                    return True
                dates.add(sortval)
        return False
