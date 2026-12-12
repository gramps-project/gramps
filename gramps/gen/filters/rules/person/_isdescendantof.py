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

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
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
from ....lib import Person
from ....db import Database
from ....errors import HandleError
from ....types import PersonHandle
from ....user import User


def descendant_handles(
    database: Database,
    root: Person | None,
    *,
    minimum: int = 1,
    maximum: int | None = None,
    generation: int = 0,
) -> set[PersonHandle]:
    """Walk assigned links iteratively, retaining qualifying alternative paths.

    A minimum needs the longest path up to its threshold. A maximum needs
    the shortest. Never count a return to an ancestor on the current path.
    """
    if not root or not root.handle:
        return set()
    selected: set[PersonHandle] = set()
    active: set[PersonHandle] = set()
    best: dict[PersonHandle, int] = {}
    children: dict[PersonHandle, list[PersonHandle]] = {}
    stack: list[tuple[PersonHandle, int, bool]] = [(root.handle, generation, False)]
    while stack:
        handle, depth, leaving = stack.pop()
        if leaving:
            active.remove(handle)
            continue
        if handle in active or (maximum is not None and depth > maximum):
            continue
        score = min(depth, minimum) if maximum is None else -depth
        if handle in best and best[handle] >= score:
            continue
        best[handle] = score
        if handle not in children:
            person = (
                root
                if handle == root.handle
                else database.get_person_from_handle(handle)
            )
            if not person:
                continue
            links: list[PersonHandle] = []
            if depth != maximum:
                for family_handle in person.family_list:
                    family = database.get_family_from_handle(family_handle)
                    if family:
                        links.extend(family.iter_child_handles())
                children[handle] = links
        if depth >= minimum:
            selected.add(handle)
        if depth != maximum and children[handle]:
            active.add(handle)
            stack.append((handle, depth, True))
            stack.extend(
                (child, depth + 1, False) for child in reversed(children[handle])
            )
    return selected


# -------------------------------------------------------------------------
#
# IsDescendantOf
#
# -------------------------------------------------------------------------
class IsDescendantOf(Rule):
    """Rule that checks for a person that is a descendant
    of a specified person"""

    labels = [_("ID:"), _("Inclusive:")]
    name = _("Descendants of <person>")
    category = _("Descendant filters")
    description = _("Matches all descendants for the specified person")

    def prepare(self, db: Database, user: User | None) -> None:
        """Resolve the root through the active database or privacy proxy."""
        self.db = db
        self.selected_handles: set[str] = set()
        try:
            first = False if int(self.list[1]) else True
        except IndexError:
            first = True
        try:
            root_person = db.get_person_from_gramps_id(self.list[0])
            self.init_list(root_person, first)
        except HandleError:
            return

    def reset(self):
        self.selected_handles.clear()

    def apply_to_one(self, db: Database, person: Person) -> bool:
        return person.handle in self.selected_handles

    def init_list(self, person: Person | None, first: bool) -> None:
        """Respect the root inclusion setting for each selected branch."""
        self.selected_handles.update(
            descendant_handles(self.db, person, minimum=int(first))
        )
