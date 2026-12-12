#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2007  Donald N. Allingham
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
from .. import Rule

# -------------------------------------------------------------------------
#
# Typing modules
#
# -------------------------------------------------------------------------
from collections import deque
from ._isdescendantof import descendant_handles
from ....lib import Person
from ....db import Database
from ....types import PersonHandle
from ....user import User


# -------------------------------------------------------------------------
#
# RelationshipPathBetween
#
# -------------------------------------------------------------------------
class RelationshipPathBetween(Rule):
    """Rule that checks for a person that is a descendant of a specified person
    not more than N generations away"""

    labels = [_("ID:"), _("ID:")]
    name = _("Relationship path between <persons>")
    category = _("Relationship filters")
    description = _(
        "Matches the ancestors of two persons back "
        "to a common ancestor, producing the relationship "
        "path between two persons."
    )

    def prepare(self, db: Database, user: User | None) -> None:
        """Start a fresh relationship search for the two selected people."""
        self.db = db
        self.selected_handles: set[PersonHandle] = set()
        root1 = db.get_person_from_gramps_id(self.list[0])
        root2 = db.get_person_from_gramps_id(self.list[1])
        if root1 and root2:
            self.init_list(root1.handle, root2.handle)

    def reset(self):
        self.selected_handles.clear()

    def desc_list(
        self, handle: PersonHandle, map: set[PersonHandle], first: bool
    ) -> None:
        """Collect descendants without following a malformed loop indefinitely."""
        root = self.db.get_person_from_handle(handle)
        map.update(descendant_handles(self.db, root, minimum=int(first)))

    def apply_filter(
        self,
        rank: int,
        handle: PersonHandle | None,
        plist: set[PersonHandle],
        pmap: dict[PersonHandle, int],
    ) -> None:
        """Retain the shortest rank and stop on missing or cyclic parent links."""
        pending = deque([(handle, rank)])
        while pending:
            current, depth = pending.popleft()
            if not current or (current in pmap and pmap[current] <= depth):
                continue
            person = self.db.get_person_from_handle(current)
            if person is None:
                continue
            plist.add(current)
            pmap[current] = depth
            parent_family = person.get_main_parents_family_handle()
            if parent_family:
                family = self.db.get_family_from_handle(parent_family)
                if family:
                    pending.append((family.father_handle, depth + 1))
                    pending.append((family.mother_handle, depth + 1))

    def apply_to_one(self, db: Database, person: Person) -> bool:
        return person.handle in self.selected_handles

    def init_list(self, p1_handle: PersonHandle, p2_handle: PersonHandle) -> None:
        """Combine paths through the nearest shared ancestors of the first root."""
        firstMap: dict[PersonHandle, int] = {}
        firstSet: set[PersonHandle] = set()
        secondMap: dict[PersonHandle, int] = {}
        secondSet: set[PersonHandle] = set()
        common: list[PersonHandle] = []
        rank = 9999999

        self.apply_filter(0, p1_handle, firstSet, firstMap)
        self.apply_filter(0, p2_handle, secondSet, secondMap)

        for person_handle in firstSet & secondSet:
            new_rank = firstMap[person_handle]
            if new_rank < rank:
                rank = new_rank
                common = [person_handle]
            elif new_rank == rank:
                common.append(person_handle)

        path1 = set([p1_handle])
        path2 = set([p2_handle])

        for person_handle in common:
            new_map: set[PersonHandle] = set()
            self.desc_list(person_handle, new_map, True)
            path1.update(new_map.intersection(firstMap))
            path2.update(new_map.intersection(secondMap))
        self.selected_handles.update(path1, path2, common)
