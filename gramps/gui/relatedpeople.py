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

"""Incremental read-only native family-graph discovery for Not Related."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Iterator

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.base import DbReadBase
from gramps.gen.errors import HandleError
from gramps.gen.lib import Person, Family
from gramps.gen.plug.report import utils
from gramps.gen.types import PersonHandle, FamilyHandle

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# RelatedPeopleScan
#
# -------------------------------------------------------------------------
class RelatedPeopleScan:
    """Yield between native relationship reads without publishing partial results."""

    def __init__(self, database: DbReadBase, root: PersonHandle) -> None:
        """Keep discovery state separate from the native tool's completed review."""
        self.database = database
        self.root = root
        self.connected: set[PersonHandle] = set()
        self.unrelated: list[PersonHandle] = []
        self.total = database.get_number_of_people()

    def person(self, handle: PersonHandle) -> Person:
        """Require an existing native Person instead of treating a broken link as absent."""
        person = self.database.get_person_from_handle(handle)
        if person is None:
            raise HandleError(
                _("A Person needed by the relationship search is missing.")
            )
        return person

    def family(self, handle: FamilyHandle) -> Family:
        """Require the exact referenced native Family."""
        family = self.database.get_family_from_handle(handle)
        if family is None:
            raise HandleError(
                _("A Family needed by the relationship search is missing.")
            )
        return family

    def scan(self) -> Iterator[tuple[str, object]]:
        """Read connected people, the complement, then complete native display rows."""
        frontier = {self.root}
        yield "phase", "connected"
        while frontier:
            handle = frontier.pop()
            if handle in self.connected:
                continue
            person = self.person(handle)
            self.connected.add(handle)
            yield "work", None
            for family_handle in person.get_family_handle_list():
                family = self.family(family_handle)
                spouse = utils.find_spouse(person, family)
                if spouse and spouse not in self.connected:
                    frontier.add(spouse)
                yield "work", None
                for reference in family.get_child_ref_list():
                    if reference.ref and reference.ref not in self.connected:
                        frontier.add(reference.ref)
                    yield "work", None
            for family_handle in person.get_parent_family_handle_list():
                family = self.family(family_handle)
                for parent in (family.get_father_handle(), family.get_mother_handle()):
                    if parent and parent not in self.connected:
                        frontier.add(parent)
                yield "work", None
                for reference in family.get_child_ref_list():
                    if reference.ref and reference.ref not in self.connected:
                        frontier.add(reference.ref)
                    yield "work", None

        yield "phase", "complement"
        people = iter(self.database.iter_person_handles())
        try:
            for handle in people:
                if handle not in self.connected:
                    self.unrelated.append(handle)
                yield "work", None
        finally:
            close = getattr(people, "close", None)
            if close is not None:
                close()

        yield "phase", "rows"
        for handle in self.unrelated:
            person = self.person(handle)
            tags = []
            for tag_handle in person.get_tag_list():
                tag = self.database.get_tag_from_handle(tag_handle)
                if tag is None:
                    raise HandleError(
                        _("A Tag needed by the relationship search is missing.")
                    )
                tags.append(tag.get_name())
                yield "work", None
            tags.sort(key=glocale.sort_key)
            family_handle = person.get_main_parents_family_handle()
            family_id = ""
            parent_names = []
            if family_handle:
                family = self.family(family_handle)
                family_id = family.get_gramps_id()
                yield "work", None
                for parent in (family.get_father_handle(), family.get_mother_handle()):
                    if parent:
                        parent_name = (
                            self.person(parent).get_primary_name().get_first_name()
                        )
                        if parent_name:
                            parent_names.append(parent_name)
                        yield "work", None
            name = person.get_primary_name()
            yield "row", (
                name.get_surname(),
                name.get_name(),
                person.get_gramps_id(),
                " & ".join(parent_names),
                ", ".join(tags),
                family_id,
                handle,
                family_handle or "",
            )
