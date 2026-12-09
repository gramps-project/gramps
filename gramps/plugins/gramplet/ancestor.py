#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013-2014  Nick Hall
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

"""Ancestors Gramplet with exact main-parent Family and parent-slot paths."""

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
# Ancestor
# -------------------------------------------------------------------------
class Ancestor(LineageGramplet):
    """Read recorded main-parent paths within the original global depth."""

    ancestors = True

    def get_has_data(self, active_handle: PersonHandle | None) -> bool:
        """Retain parent-slot presence in the Person's main parent Family."""
        if not self.dbstate.is_open():
            return False
        person = self.record(self.dbstate.db, "Person", active_handle)
        if person is None:
            return False
        family = self.record(
            self.dbstate.db, "Family", person.get_main_parents_family_handle()
        )
        return bool(
            family is not None
            and (family.get_father_handle() or family.get_mother_handle())
        )

    def read_edges(self, db: Any, person: Any) -> Iterator[dict[str, Any] | None]:
        """Keep father-first main-parent traversal and every matching ChildRef."""
        family_handle = person.get_main_parents_family_handle()
        if not family_handle:
            return
        family = self.record(db, "Family", family_handle)
        yield None
        if family is None:
            yield {
                "handle": None,
                "key": ("missing-family", family_handle),
                "label": _("Missing main parent Family: %s") % family_handle,
                "detail": _(
                    "Traversed child lists main parent Family %(handle)s, which is unavailable."
                )
                % {"handle": family_handle},
                "targets": {"Parent": person.handle},
            }
            return
        references = []
        for position, reference in enumerate(family.get_child_ref_list()):
            if reference.ref == person.handle:
                references.append(
                    (
                        position,
                        deepcopy(reference.serialize()),
                        _(
                            "ChildRef position %(position)d: paternal %(paternal)s; maternal %(maternal)s; private %(private)s; %(citations)d citations; %(notes)d notes."
                        )
                        % {
                            "position": position + 1,
                            "paternal": str(reference.get_father_relation()),
                            "maternal": str(reference.get_mother_relation()),
                            "private": _("Yes") if reference.get_privacy() else _("No"),
                            "citations": len(reference.get_citation_list()),
                            "notes": len(reference.get_note_list()),
                        },
                    )
                )
            yield None
        detail = _(
            "Traversed child: %(name)s [%(id)s]\nMain parent Family: [%(family_id)s]\nFamily handle: %(family_handle)s\nOnly this main parent Family determines the native Ancestor traversal."
        ) % {
            "name": name_displayer.display(person),
            "id": person.get_gramps_id(),
            "family_id": family.get_gramps_id(),
            "family_handle": family_handle,
        }
        if references:
            detail += "\n" + "\n".join(item[2] for item in references)
        else:
            detail += "\n" + _(
                "No matching ChildRef exists for this child. The recorded main-parent path is retained; no biological or other child relationship is inferred."
            )
        reference_key = tuple(
            (position, repr(signature)) for position, signature, _text in references
        )
        for slot, parent_handle in (
            ("father", family.get_father_handle()),
            ("mother", family.get_mother_handle()),
        ):
            if parent_handle:
                yield {
                    "handle": parent_handle,
                    "key": (
                        "parent",
                        family_handle,
                        slot,
                        parent_handle,
                        reference_key,
                    ),
                    "references": references,
                    "detail": detail
                    + "\n"
                    + _("Recorded parent slot: %s")
                    % (_("Father") if slot == "father" else _("Mother")),
                    "targets": {"Parent": person.handle, "Family": family_handle},
                }
            else:
                yield None
