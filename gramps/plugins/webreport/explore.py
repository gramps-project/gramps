# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2007       Johan Gonqvist <johan.gronqvist@gmail.com>
# Copyright (C) 2007-2009  Gary Burton <gary.burton@zen.co.uk>
# Copyright (C) 2007-2009  Stephane Charette <stephanecharette@gmail.com>
# Copyright (C) 2008-2009  Brian G. Matherly
# Copyright (C) 2008       Jason M. Simanek <jason@bohemianalps.com>
# Copyright (C) 2008-2011  Rob G. Healey <robhealey1@gmail.com>
# Copyright (C) 2010       Doug Blank <doug.blank@gmail.com>
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2010-      Serge Noiraud
# Copyright (C) 2011       Tim G L Lyons
# Copyright (C) 2013       Benny Malengier
# Copyright (C) 2016       Allen Crider
# Copyright (C) 2018       Theo van Rijn
# Copyright (C) 2026       Bob Hutzel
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

"""
Narrative Web Page generator.

Classe:
    ExplorePage - Interactive family tree explorer tab
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import gettext
import json
import logging
from typing import Literal, TypedDict, cast

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.lib import Family, Person
from gramps.gen.lib.nametype import NameType
from gramps.gen.types import PersonHandle
from gramps.gen.utils.db import get_birth_or_fallback, get_death_or_fallback
from gramps.plugins.lib.libhtml import Html
from gramps.plugins.webreport.basepage import BasePage
from gramps.plugins.webreport.common import FULLCLEAR

_ = glocale.translation.sgettext
LOG = logging.getLogger(".NarrativeWeb")


class PersonDatasetEntry(TypedDict):
    """
    One person's entry in the explore dataset.
    """

    fullName: str
    birthYear: str | None
    deathYear: str | None
    parents: list[PersonHandle]
    children: list[PersonHandle]
    maxAncestorGenerations: int
    maxDescendantGenerations: int


class PersonDatasetEntryWithLabels(PersonDatasetEntry, total=False):
    """
    Optional generation-count labels appended after depth computation.

    An absent key means the explorer UI does not show the corresponding
    info node; depth-0 entries therefore omit the key entirely.
    """

    ancestorInfoLabel: str | None
    descendantInfoLabel: str | None


class ExploreDataset(TypedDict):
    """
    Top-level explore_dataset.json document.
    """

    people: dict[PersonHandle, PersonDatasetEntryWithLabels]


def _compute_generation_depth(
    handle: PersonHandle,
    people: dict[PersonHandle, PersonDatasetEntryWithLabels],
    relative_key: Literal["parents", "children"],
    cache: dict[PersonHandle, int],
    visiting: set[PersonHandle],
) -> int:
    """
    Recursively compute the max generation depth for a person along
    "parents" or "children", memoized in cache.

    A handle re-encountered while still on the recursion stack (a
    data-entry cycle) is treated as depth 0 for that back-edge and logged,
    rather than recursing forever.

    :param relative_key: "parents" or "children" -- which relation to walk
    :returns: 0 if the person has no relatives of the given kind, else
        1 + the max depth among those relatives
    """
    if handle in cache:
        return cache[handle]
    if handle in visiting:
        LOG.warning(
            "Cycle detected while computing %s generation depth at %s",
            relative_key,
            handle,
        )
        return 0

    entry = cast(dict[str, list[PersonHandle]], people[handle])
    relative_handles = entry[relative_key]
    if not relative_handles:
        depth = 0
    else:
        visiting.add(handle)
        depth = 1 + max(
            _compute_generation_depth(h, people, relative_key, cache, visiting)
            for h in relative_handles
        )
        visiting.discard(handle)

    cache[handle] = depth
    return depth


def _compute_all_generation_depths(
    people: dict[PersonHandle, PersonDatasetEntryWithLabels],
) -> None:
    """
    Fill in maxAncestorGenerations and maxDescendantGenerations in-place
    for every entry in people, using two independent memoized depth-first
    traversals (one over "parents", one over "children").
    """
    ancestor_cache: dict[PersonHandle, int] = {}
    descendant_cache: dict[PersonHandle, int] = {}
    for handle, entry in people.items():
        entry["maxAncestorGenerations"] = _compute_generation_depth(
            handle, people, "parents", ancestor_cache, set()
        )
        entry["maxDescendantGenerations"] = _compute_generation_depth(
            handle, people, "children", descendant_cache, set()
        )


def _generation_info_label(translation: gettext.NullTranslations, depth: int) -> str:
    """
    Build the translated "+N generation(s)" label shown on the
    ancestor/descendant info nodes of the explorer graph.

    :param translation: translation object of the report's locale
    :param depth: number of generations; must be greater than 0
    :returns: the translated label, e.g. "+3 generations"
    """
    return translation.ngettext(
        "+%(num)d generation", "+%(num)d generations", depth
    ) % {"num": depth}


class ExplorePage(BasePage):
    """
    This class is responsible for the 'Explore' tab of the Narrative Web
    report. It renders an interactive family tree explorer, backed by a
    JSON dataset built from the people and families the report includes.
    """

    def __init__(self, report, the_lang, the_title):
        BasePage.__init__(self, report, the_lang, the_title)

    def display_pages(self, the_lang, the_title):
        BasePage.__init__(self, self.report, the_lang, the_title)

        output_file, sio = self.report.create_file("explore")
        result = self.write_header(self._("Explore"))
        page, head, dummy_body, outerwrapper = result

        # Add script tag for explore report. In multi-language mode the
        # page lives under <lang>/, so the shared scripts directory must
        # be reached through an uplink (same convention as the css links
        # built in write_header).
        script_fname = "scripts/report-navwebpage-explore.js"
        if not self.report.usecms and self.the_lang:
            script_fname = "../" + script_fname
        script_url = self.report.build_url_fname(script_fname, None, self.uplink)
        script_tag = Html("script", type="module", src=script_url)
        head += script_tag

        with Html("div", class_="content", id="Explore") as content:
            outerwrapper += content
            content += Html("div", id="root")

        footer = self.write_footer(0)
        outerwrapper += (FULLCLEAR, footer)
        self.xhtml_writer(page, output_file, sio, 0)

        # Write explore_dataset.json next to the explore page itself, so
        # each language variant gets its own translated dataset (the
        # explorer JS fetches it relative to the page URL). Scoped to the
        # report's included people/families (respects privacy/living/
        # pruning filter options)
        dataset = self._build_explore_dataset()
        self._write_explore_dataset(dataset)

    def _write_explore_dataset(self, dataset: ExploreDataset) -> None:
        """
        Serialize the dataset next to the explore page itself.

        Uses report.create_file, so the JSON file is placed in the same
        per-language directory as the explore page (and is added to the
        report archive when one is used). The explorer JS fetches the
        file relative to the page URL, which keeps every layout working.
        """
        json_file, json_io = self.report.create_file("explore_dataset", ext=".json")
        json.dump(dataset, json_file, indent=4)
        self.report.close_file(json_file, json_io, 0)

    def _get_person_full_name(self, person: Person) -> str:
        """
        Build the display full name for a person using married/birth name
        preference.

        Prefers a Married Name as the person's "current" first/surname; if
        the Birth Name's surname differs from that, it is shown
        parenthesized. Falls back to the Birth Name's first/surname alone
        when the person has no Married Name at all.
        """
        primary_name = person.get_primary_name()
        all_names = [primary_name] + list(person.get_alternate_names())

        birth_name = None
        married_names = []
        for name in all_names:
            name_type = name.get_type()
            if name_type == NameType.BIRTH and birth_name is None:
                birth_name = name
            elif name_type == NameType.MARRIED:
                married_names.append(name)

        if birth_name is None:
            birth_name = primary_name
        birth_surname = birth_name.get_surname()

        if married_names:
            married_name = next(
                (name for name in married_names if name is primary_name),
                married_names[0],
            )
            married_first = married_name.get_first_name()
            married_surname = married_name.get_surname()
        else:
            married_first = birth_name.get_first_name()
            married_surname = birth_surname

        show_birth_surname = bool(birth_surname) and birth_surname != married_surname
        if show_birth_surname:
            return f"{married_first} ({birth_surname}) {married_surname}"
        return f"{married_first} {married_surname}".strip()

    def _get_person_years(self, person: Person) -> tuple[str | None, str | None]:
        """
        Compute (birthYear, deathYear) strings for a person, or None when
        the year is unknown.

        :returns: a 2-tuple of birth year and death year, each either a
            string like "1937" or None
        """
        birth_event = get_birth_or_fallback(self.r_db, person)
        death_event = get_death_or_fallback(self.r_db, person)

        birth_year = birth_event.get_date_object().get_year() if birth_event else 0
        death_year = death_event.get_date_object().get_year() if death_event else 0

        return (
            str(birth_year) if birth_year != 0 else None,
            str(death_year) if death_year != 0 else None,
        )

    def _get_person_parents(self, person: Person) -> list[PersonHandle]:
        """
        Collect parent handles across every child-of family the person
        belongs to.

        :returns: list of parent person handles, possibly containing
            duplicates if the person has more than one child-of family
        """
        parents: list[PersonHandle] = []
        for family_handle in person.get_parent_family_handle_list():
            family: Family | None = self.r_db.get_family_from_handle(family_handle)
            if family is None:
                continue
            father_handle = family.get_father_handle()
            mother_handle = family.get_mother_handle()
            if father_handle is not None:
                parents.append(PersonHandle(father_handle))
            if mother_handle is not None:
                parents.append(PersonHandle(mother_handle))
        return parents

    def _get_person_children(self, person: Person) -> list[PersonHandle]:
        """
        Collect the de-duplicated, order-preserving list of a person's
        children across every family in which they are a parent.

        :returns: list of unique child person handles, in first-seen order
        """
        children: list[PersonHandle] = []
        seen: set[PersonHandle] = set()
        for family_handle in person.get_family_handle_list():
            family: Family | None = self.r_db.get_family_from_handle(family_handle)
            if family is None:
                continue
            for child_ref in family.get_child_ref_list():
                child_handle = PersonHandle(child_ref.ref)
                if child_handle not in seen:
                    seen.add(child_handle)
                    children.append(child_handle)
        return children

    def _build_person_entry(self, person: Person) -> PersonDatasetEntryWithLabels:
        """
        Build a person's dataset entry.

        maxAncestorGenerations/maxDescendantGenerations are initialized to
        0 here, filled in afterward by _compute_all_generation_depths, and
        the translated info labels are then attached by _add_info_labels.
        """
        birth_year, death_year = self._get_person_years(person)
        return {
            "fullName": self._get_person_full_name(person),
            "birthYear": birth_year,
            "deathYear": death_year,
            "parents": self._get_person_parents(person),
            "children": self._get_person_children(person),
            "maxAncestorGenerations": 0,
            "maxDescendantGenerations": 0,
        }

    def _add_info_labels(
        self, people: dict[PersonHandle, PersonDatasetEntryWithLabels]
    ) -> None:
        """
        Attach translated "+N generation(s)" info labels to every entry
        with at least one ancestor or descendant generation, using the
        locale set for this report. Depth-0 sides get no key at all, which
        tells the explorer UI not to show an info node.
        """
        for entry in people.values():
            if entry["maxAncestorGenerations"] > 0:
                entry["ancestorInfoLabel"] = _generation_info_label(
                    self.rlocale.translation, entry["maxAncestorGenerations"]
                )
            if entry["maxDescendantGenerations"] > 0:
                entry["descendantInfoLabel"] = _generation_info_label(
                    self.rlocale.translation, entry["maxDescendantGenerations"]
                )

    def _build_explore_dataset(self) -> ExploreDataset:
        """
        Build the full explore_dataset.json payload, scoped to exactly the
        people the report has included (report.obj_dict[Person]), honoring
        whatever privacy/living-person/pruning filters the user configured
        for the report.

        :returns: the dataset dict, ready for json.dump
        """
        people: dict[PersonHandle, PersonDatasetEntryWithLabels] = {}
        for person_handle in self.report.obj_dict[Person]:
            person = self.r_db.get_person_from_handle(person_handle)
            if person is None:
                continue
            people[PersonHandle(person_handle)] = self._build_person_entry(person)

        # Only reference handles that also have their own entry in this
        # dataset, so every parent/child reference is guaranteed to
        # resolve and out-of-scope (e.g. living) people aren't leaked.
        for entry in people.values():
            entry["parents"] = [h for h in entry["parents"] if h in people]
            entry["children"] = [h for h in entry["children"] if h in people]

        _compute_all_generation_depths(people)
        self._add_info_labels(people)
        return {"people": people}
