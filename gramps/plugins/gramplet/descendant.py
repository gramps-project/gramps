#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013       Nick Hall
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

"""Descendants Gramplet with exact recorded Family/ChildRef occurrences."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.types import PersonHandle
from gramps.plugins.gramplet.lineage import LineageGramplet

_ = glocale.translation.sgettext


# -------------------------------------------------------------------------
# Descendant
# -------------------------------------------------------------------------
class Descendant(LineageGramplet):
    """Read every recorded descendant occurrence without a generation limit."""

    def get_has_data(self, active_handle: PersonHandle | None) -> bool:
        """Retain child-reference presence across all recorded partner Families."""
        if not self.dbstate.is_open():
            return False
        person = self.record(self.dbstate.db, "Person", active_handle)
        if person is not None:
            for handle in person.get_family_handle_list():
                family = self.record(self.dbstate.db, "Family", handle)
                if family is not None and family.get_child_ref_list():
                    return True
        return False

    def read_edges(self, db: Any, person: Any) -> Iterator[dict[str, Any] | None]:
        """Retain every Family and ChildRef slot, relationship and repeated path."""
        for family_position, family_handle in enumerate(
            person.get_family_handle_list()
        ):
            family = self.record(db, "Family", family_handle)
            yield None
            family_key = (family_position, family_handle)
            if family is None:
                yield {
                    "handle": None,
                    "key": ("missing-family", family_key),
                    "label": _("Missing Family: %s") % family_handle,
                    "detail": _(
                        "Traversed Person's partner-Family position: %(position)d\nUnavailable Family handle: %(handle)s"
                    )
                    % {"position": family_position + 1, "handle": family_handle},
                    "targets": {"Parent": person.handle},
                }
                continue
            father = family.get_father_handle()
            mother = family.get_mother_handle()
            for child_position, child_ref in enumerate(family.get_child_ref_list()):
                signature = deepcopy(child_ref.serialize())
                detail = _(
                    "Traversed Person: %(name)s [%(id)s]\nPartner-Family position: %(family_position)d\nFamily: [%(family_id)s]\nFamily handle: %(family_handle)s\nChildRef position: %(child_position)d (one-based)"
                ) % {
                    "name": name_displayer.display(person),
                    "id": person.get_gramps_id(),
                    "family_position": family_position + 1,
                    "family_id": family.get_gramps_id(),
                    "family_handle": family_handle,
                    "child_position": child_position + 1,
                }
                detail += "\n" + _(
                    "Saved father handle: %(father)s\nSaved mother handle: %(mother)s\nPaternal relationship: %(paternal)s\nMaternal relationship: %(maternal)s\nPrivate ChildRef: %(private)s\nReference citations: %(citations)d; notes: %(notes)d"
                ) % {
                    "father": father or _("Not recorded"),
                    "mother": mother or _("Not recorded"),
                    "paternal": str(child_ref.get_father_relation()),
                    "maternal": str(child_ref.get_mother_relation()),
                    "private": _("Yes") if child_ref.get_privacy() else _("No"),
                    "citations": len(child_ref.get_citation_list()),
                    "notes": len(child_ref.get_note_list()),
                }
                if person.handle not in (father, mother):
                    detail += "\n" + _(
                        "The traversed Person lists this Family but occupies neither recorded parent slot. The saved path is shown without inferring a parent relationship."
                    )
                yield {
                    "handle": child_ref.ref,
                    "key": (
                        "child",
                        family_key,
                        child_position,
                        child_ref.ref,
                        repr(signature),
                    ),
                    "signature": signature,
                    "detail": detail,
                    "targets": {"Parent": person.handle, "Family": family_handle},
                }
