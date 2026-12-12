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
from ...const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from . import Rule
from ._rule import resolve_link

# -------------------------------------------------------------------------
#
# Typing modules
#
# -------------------------------------------------------------------------
from ...lib.citationbase import CitationBase
from ...db import Database


# -------------------------------------------------------------------------
#
# HasSourceOf
#
# -------------------------------------------------------------------------
class HasSourceOfBase(Rule):
    """Rule that checks for objects that have a particular source."""

    labels = [_("Source ID:")]
    name = "Object with the <source>"
    category = _("Citation/source filters")
    description = "Matches objects who have a particular source"

    def prepare(self, db: Database, user: object) -> None:
        """Resolve a supplied source once; a missing ID is not an empty filter."""
        self.nosource = self.list[0] == ""
        if self.nosource:
            self.source_handle = None
        else:
            source = db.get_source_from_gramps_id(self.list[0])
            self.source_handle = source.handle if source else None

    def apply_to_one(self, db: Database, object: CitationBase) -> bool:
        """Inspect a snapshot and keep looking past unavailable evidence links."""
        if not self.source_handle:
            return self.nosource and not object.get_all_citation_lists()
        seen = set()
        for citation_handle in object.get_all_citation_lists():
            if not isinstance(citation_handle, str) or citation_handle in seen:
                continue
            seen.add(citation_handle)
            citation = resolve_link(db.get_citation_from_handle, citation_handle)
            if citation is not None and citation.source_handle == self.source_handle:
                return True
        return False
