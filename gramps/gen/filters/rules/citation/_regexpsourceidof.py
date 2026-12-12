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

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from ....const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .._regexpidbase import RegExpIdBase
from .._rule import resolve_link

# -------------------------------------------------------------------------
#
# Typing modules
#
# -------------------------------------------------------------------------
from ....lib import Citation
from ....lib.primaryobj import PrimaryObject
from ....db import Database


# -------------------------------------------------------------------------
#
# HasIdOf
#
# -------------------------------------------------------------------------
class RegExpSourceIdOf(RegExpIdBase):
    """
    Rule that checks for a citation  whose Gramps ID
    matches regular expression.
    """

    name = _("Citations with Source Id containing <text>")
    description = _(
        "Matches citations whose source has a Record ID that "
        "matches the regular expression"
    )
    category = _("Source filters")

    def apply_to_one(self, dbase: Database, citation: PrimaryObject) -> bool:
        """Do not match an absent or hidden source as an empty ID."""
        if not isinstance(citation, Citation):
            return False
        source = resolve_link(dbase.get_source_from_handle, citation.source_handle)
        return source is not None and super().apply_to_one(dbase, source)
