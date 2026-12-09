#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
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

"""Tools/Database Processing/Fix Capitalization of Family Names"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
#
# gnome/gtk
#
# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import find_surname_name
from gramps.gen.errors import HandleError
from gramps.gen.const import URL_MANUAL_PAGE

from gramps.gui.plug import tool
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext

# -------------------------------------------------------------------------
#
# constants
#
# -------------------------------------------------------------------------

prefix_list = [
    "de",
    "van",
    "von",
    "di",
    "le",
    "du",
    "dela",
    "della",
    "des",
    "vande",
    "ten",
    "da",
    "af",
    "den",
    "das",
    "dello",
    "del",
    "en",
    "ein",
    "el" "et",
    "les",
    "lo",
    "los",
    "un",
    "um",
    "una",
    "uno",
]

WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Fix_Capitalization_of_Family_Names", "manual")


# -------------------------------------------------------------------------
#
# ChangeNames
#
# -------------------------------------------------------------------------
from gramps.plugins.tool.namereview import NameBatchReview


class ChangeNames(NameBatchReview):
    """Retain original surname-group selection and every affected Name slot."""

    help_page = WIKI_HELP_PAGE
    help_section = WIKI_HELP_SEC

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Keep native catalogue choices and add their complete affected Names."""
        super().__init__(
            dbstate,
            user,
            options_class,
            name,
            callback,
            _("Capitalization changes"),
            "interface.changenames",
            500,
            450,
        )
        if self.fail:
            return
        self.description.set_text(
            _(
                "Original surname-catalogue groups remain the selection authority. "
                "Affected rows show exact primary/alternate Names matched by the "
                "native joined non-patronymic/non-matronymic surname key. Once a "
                "Name matches, every surname component is capitalised by the original "
                "rules, including patronymic components. Select or clear a group "
                "from any of its rows; all occurrences share that choice. Blank "
                "components are retained. Accept compares the complete inventory."
            )
        )
        self.show()
        self.start_read()

    @staticmethod
    def needs_change(name: str) -> bool:
        """Retain original catalogue detection without changing literal strings."""
        spaces = name.split()
        hyphens = name.split("-")
        if not spaces:
            return False
        if len(spaces) == len(hyphens) == 1:
            return name != name.capitalize()
        if len(spaces) > 1 and len(hyphens) == 1:
            start = 1 if spaces[0].lower() in prefix_list else 0
            return any(value != value.capitalize() for value in spaces[start:])
        if len(hyphens) > 1:
            if spaces[0].lower() in prefix_list:
                hyphens[0] = hyphens[0].replace(spaces[0], "").strip()
            return any(value != value.capitalize() for value in hyphens)
        return False

    def prepare(self, run: dict[str, Any]) -> Iterator[None]:
        """Retain catalogue discovery order and native matching across all Names."""
        catalogue = tuple(self.db.get_surname_list())
        run["catalogue"] = catalogue
        groups = []
        run["affected"] = {}
        for original in catalogue:
            if self.needs_change(original):
                groups.append(original)
                run["rows"].append(
                    {
                        "key": original,
                        "handle": None,
                        "position": None,
                        "id": original,
                        "name": original,
                        "type": _("Original surname group"),
                        "before": original,
                        "after": self.name_cap(original),
                    }
                )
                run["affected"][original] = []
            yield None
        group_set = set(groups)
        for handle in self.db.get_person_handles(False):
            person = self.db.get_person_from_handle(handle)
            if person is None:
                raise HandleError(
                    _("A capitalisation-review Person became unavailable.")
                )
            run["inventory"].append((handle, self.signature(person)))
            occurrences = []
            for position, name in enumerate(
                [person.get_primary_name()] + person.get_alternate_names()
            ):
                group = find_surname_name(name.get_surname_list())
                if group in group_set:
                    occurrences.append((position, group))
                    proposed = deepcopy(name)
                    for component in proposed.get_surname_list():
                        component.set_surname(self.name_cap(component.get_surname()))
                        yield None
                    run["rows"].append(
                        {
                            "key": group,
                            "handle": handle,
                            "position": position,
                            "id": person.get_gramps_id(),
                            "name": name.get_name(),
                            "type": (
                                _("Primary Name")
                                if position == 0
                                else _("Alternate Name %d") % position
                            ),
                            "before": name.get_name(),
                            "after": proposed.get_name(),
                        }
                    )
                    run["affected"][group].append((handle, position))
                yield None
            if occurrences:
                run["records"][handle] = deepcopy(person)
            yield None

    def proposed(
        self, run: dict[str, Any], handle: Any, marks: dict[Any, bool]
    ) -> Any | None:
        """Capitalise all components of matched Names and commit each Person once."""
        person = deepcopy(run["records"][handle])
        changed = False
        for name in [person.get_primary_name()] + person.get_alternate_names():
            group = find_surname_name(name.get_surname_list())
            if group in run["affected"] and marks.get(group, True):
                changed = True
                for surname in name.get_surname_list():
                    surname.set_surname(self.name_cap(surname.get_surname()))
        return person if changed else None

    def inspect(self, run: dict[str, Any], row: dict[str, Any]) -> str:
        """Explain actual group matching and every selected Name's full fields."""
        group = row["key"]
        selected = self._marks.get(group, True)
        summary = _(
            "Original catalogue group: [%(group)s]\nSelected for Apply: %(selected)s\nAffected Name occurrences: %(count)d\nNative matching joins non-patronymic/non-matronymic components. A matched Name capitalises all components. One Person commit covers all selected primary/alternate Names."
        ) % {
            "group": group,
            "selected": _("Yes") if selected else _("No"),
            "count": len(run["affected"][group]),
        }
        handle = row["handle"]
        if handle is None:
            return (
                summary
                + "\n"
                + _(
                    "Select an affected Name row below to read its exact component fields and open its native Person."
                )
            )
        person = run["records"][handle]
        before = ([person.get_primary_name()] + person.get_alternate_names())[
            row["position"]
        ]
        proposed = self.proposed(run, handle, self._marks) or person
        after = ([proposed.get_primary_name()] + proposed.get_alternate_names())[
            row["position"]
        ]
        return (
            summary
            + "\n\n"
            + _(
                "Exact Person handle: %(handle)s\nPerson ID: %(id)s\nName slot: %(slot)s\n\nBefore:\n%(before)s\n\nCombined selected result:\n%(after)s"
            )
            % {
                "handle": handle,
                "id": row["id"],
                "slot": row["type"],
                "before": self.name_text(before),
                "after": self.name_text(after),
            }
        )

    def name_cap(self, name: str) -> str:
        """Retain native prefix/hyphen rules and preserve blank components."""
        if not name.split():
            return name
        namesplitSP = name.split()
        lSP = len(namesplitSP)
        lHY = len(name.split("-"))
        namesep = " "
        if lHY > 1:
            namesep = "-"
            namesplitSP = name.replace(namesep, " ").split()
            lSP = len(namesplitSP)
            if not namesplitSP:
                return name
        if lSP == lHY == 1:
            # if name != name.capitalize():
            # Single surname without space(s) or hyphen(s), normal case
            return name.capitalize()
        else:
            # more than one string in surname but no hyphen
            # check if first string is in prefix_list, if so CAP the rest
            # Names like (von) Kohl(-)Brandt
            result = ""
            s1 = 0
            if namesplitSP[0].lower() in prefix_list:
                s1 = 1
                result = namesplitSP[0].lower() + " "
            for x in range(lSP - s1):
                # CAP all subsurnames
                result = result + namesplitSP[s1 + x].capitalize() + namesep
            return result[:-1]


# -------------------------------------------------------------------------
# ChangeNamesOptions
# -------------------------------------------------------------------------
class ChangeNamesOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name: str, person_id: Any = None) -> None:
        """Initialise the original native capitalisation options."""
        tool.ToolOptions.__init__(self, name, person_id)
