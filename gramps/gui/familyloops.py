#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps project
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#

"""Explicit native descendant paths for cancellable family-loop discovery."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Generator, Iterator
from dataclasses import dataclass

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.base import DbReadBase
from gramps.gen.display.name import displayer as name_display
from gramps.gen.errors import HandleError
from gramps.gen.lib import Person
from gramps.gen.types import PersonHandle, FamilyHandle

_ = glocale.translation.gettext
Edge = tuple[PersonHandle, PersonHandle, FamilyHandle]


# -------------------------------------------------------------------------
#
# LoopFrame
#
# -------------------------------------------------------------------------
@dataclass
class LoopFrame:
    """Keep one actual descendant path and its incoming native family edge."""

    person: Person
    edges: Generator[Edge | None, None, None]
    incoming: Edge | None
    contains_loop: bool = False


# -------------------------------------------------------------------------
#
# FamilyLoopScan
#
# -------------------------------------------------------------------------
class FamilyLoopScan:
    """Retain native root/edge order and closing-edge deduplication without recursion."""

    def __init__(self, database: DbReadBase) -> None:
        """Keep a separate unpublished loop inventory for one read-only search."""
        self.database = database
        self.total = database.get_number_of_people()
        self.roots = 0
        self.links = 0
        self.loops = 0
        self.done: set[PersonHandle] = set()
        self.closing_edges: set[Edge] = set()
        self.frames: list[LoopFrame] = []

    def person(self, handle: PersonHandle) -> Person:
        """Require the exact native Person reached by a recorded child edge."""
        person = self.database.get_person_from_handle(handle)
        if person is None:
            raise HandleError(_("A Person needed by the loop search is missing."))
        return person

    def edges(self, person: Person) -> Generator[Edge | None, None, None]:
        """Yield between native family reads and individual child references."""
        for family_handle in person.get_family_handle_list():
            family = self.database.get_family_from_handle(family_handle)
            yield None
            if family is None:
                # Existing effective databases can omit a family through their
                # privacy/living-person proxies. Keep the native tool's rule.
                continue
            for reference in family.get_child_ref_list():
                if not reference.ref:
                    raise HandleError(
                        _("A child link needed by the loop search is missing.")
                    )
                yield person.get_handle(), reference.ref, family_handle

    def display_edge(self, edge: Edge, closing: Edge) -> tuple[str, ...]:
        """Render the exact traversed Family rather than choosing another shared family."""
        parent_handle, child_handle, family_handle = edge
        parent = self.person(parent_handle)
        child = self.person(child_handle)
        family = self.database.get_family_from_handle(family_handle)
        if family is None:
            raise HandleError(_("A Family needed by the loop result is missing."))
        return (
            parent.get_gramps_id() or "",
            name_display.display(parent),
            child.get_gramps_id() or "",
            name_display.display(child),
            family.get_gramps_id() or "",
            str(self.loops),
            family_handle,
            parent_handle,
            child_handle,
            closing[2],
            closing[0],
            closing[1],
        )

    def scan(self) -> Iterator[tuple[str, object]]:
        """Stage complete native loop paths in the original all-Person search order."""
        people = self.database.get_person_handles()
        self.total = len(people)
        positions: dict[PersonHandle, int] = {}
        try:
            for root in people:
                if root not in self.done:
                    person = self.person(root)
                    self.frames.append(LoopFrame(person, self.edges(person), None))
                    positions[root] = 0
                    yield "work", None
                    while self.frames:
                        frame = self.frames[-1]
                        try:
                            edge = next(frame.edges)
                        except StopIteration:
                            self.frames.pop()
                            handle = frame.person.get_handle()
                            del positions[handle]
                            if not frame.contains_loop:
                                self.done.add(handle)
                            if self.frames:
                                self.frames[-1].contains_loop |= frame.contains_loop
                            yield "work", None
                            continue
                        if edge is None:
                            yield "work", None
                            continue
                        self.links += 1
                        child_handle = edge[1]
                        if child_handle in self.done:
                            yield "work", None
                            continue
                        if child_handle in positions:
                            frame.contains_loop = True
                            if edge not in self.closing_edges:
                                self.closing_edges.add(edge)
                                self.loops += 1
                                # Native output starts at the closing edge, then
                                # follows the path from its repeated child.
                                yield "row", self.display_edge(edge, edge)
                                for index in range(
                                    positions[child_handle] + 1, len(self.frames)
                                ):
                                    incoming = self.frames[index].incoming
                                    if incoming is not None:
                                        yield "row", self.display_edge(incoming, edge)
                            yield "work", None
                            continue
                        person = self.person(child_handle)
                        positions[child_handle] = len(self.frames)
                        self.frames.append(LoopFrame(person, self.edges(person), edge))
                        yield "work", None
                self.roots += 1
                yield "root", self.roots
        finally:
            for frame in self.frames:
                frame.edges.close()
            self.frames.clear()
