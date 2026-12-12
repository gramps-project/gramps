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
import logging
from xml.sax import handler

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ._genericfilter import GenericFilterFactory
from . import rules

LOG = logging.getLogger(__name__)


def resolve_rule(namespace: str, saved_name: str) -> type[rules.Rule] | None:
    """Look up historical names and registered rules without evaluating XML."""
    if saved_name in old_names_2_class:
        return old_names_2_class[saved_name]
    parts = saved_name.split(".")
    if not all(part.isidentifier() for part in parts):
        return None
    name = parts[-1]
    if name.startswith("__"):
        return None
    module = vars(rules).get(namespace.lower())
    if module is None:
        return None
    candidate = vars(module).get(name)
    if candidate is None and parts[:-1] == ["rules"]:
        candidate = vars(rules).get(name)
    if isinstance(candidate, type) and issubclass(candidate, rules.Rule):
        return candidate
    return None


# -------------------------------------------------------------------------
#
# FilterParser
#
# -------------------------------------------------------------------------
class FilterParser(handler.ContentHandler):
    """Parses the XML file and builds the list of filters"""

    def __init__(self, gfilter_list):
        handler.ContentHandler.__init__(self)
        self.gfilter_list = gfilter_list
        self.f = None
        self.r = None
        self.a = []
        self.cname = None
        self.namespace = "Person"
        self.use_regex = False
        self.use_case = False
        self.errors = []

    def setDocumentLocator(self, locator):
        self.locator = locator

    def startElement(self, tag, attrs):
        if tag == "object":
            if "type" in attrs:
                self.namespace = attrs["type"]
            else:
                self.namespace = "generic"
            if self.namespace == "MediaObject":
                # deals with older custom filters
                self.namespace = "Media"
        elif tag == "filter":
            self.f = GenericFilterFactory(self.namespace)()
            self.f.set_name(attrs["name"])
            if "function" in attrs:
                try:
                    if int(attrs["function"]):
                        op = "or"
                    else:
                        op = "and"
                except ValueError:
                    op = attrs["function"]
                    if op == "xor":  # Synonym for "one" removed in v6.0
                        op = "one"
                if op == "sequence":
                    # Retain legacy definitions for explicit repair in the editor.
                    self.f.logical_op = op
                else:
                    self.f.set_logical_op(op)
            if "invert" in attrs:
                self.f.set_invert(attrs["invert"])
            if "comment" in attrs:
                self.f.set_comment(attrs["comment"])
            self.gfilter_list.add(self.namespace, self.f)
        elif tag == "rule":
            if "use_regex" in attrs:
                self.use_regex = attrs["use_regex"] == "True"
            else:
                self.use_regex = False
            if "use_case" in attrs:
                self.use_case = attrs["use_case"] == "True"
            else:
                self.use_case = False
            save_name = attrs["class"]
            self.a = []
            self.r = resolve_rule(self.namespace, save_name)
            if self.r is None:
                self.errors.append(save_name)
        elif tag == "arg":
            self.a.append(attrs["value"])

    def endElement(self, tag):
        if tag == "rule" and self.r is not None:
            if len(self.r.labels) != len(self.a):
                self.__upgrade()
            if len(self.r.labels) < len(self.a):
                self.errors.append(self.r.__name__)
                LOG.warning("Too many arguments for custom filter rule")
                nargs = len(self.r.labels)
                rule = self.r(self.a[0:nargs], self.use_regex, self.use_case)
                self.f.add_rule(rule)
            else:
                if len(self.r.labels) > len(self.a):
                    LOG.warning("Too few arguments for custom filter rule")
                try:
                    rule = self.r(self.a, self.use_regex, self.use_case)
                except AssertionError:
                    self.errors.append(self.r.__name__)
                    LOG.warning("Could not load custom filter rule")
                    return

                self.f.add_rule(rule)

    def characters(self, data):
        pass

    def __upgrade(self):
        """
        Upgrade argument lists to latest version.
        """
        # HasPlace rule has extra locality field in v3.3
        if self.r == rules.place.HasPlace and len(self.a) == 8:
            self.a = self.a[0:2] + [""] + self.a[4:8] + [self.a[3]] + [self.a[2]]
        # HasNameOf rule has new fields for surnames in v3.3
        if self.r == rules.person.HasNameOf and len(self.a) == 7:
            self.a = (
                self.a[0:2]
                + [self.a[3]]
                + [self.a[2]]
                + [self.a[6]]
                + [""]
                + [self.a[4]]
                + ["", ""]
                + [self.a[5]]
                + ["", "0"]
            )
        # New regular expression code in v3.4
        if (
            self.r
            in (
                rules.person.HasNameOf,
                rules.family.FatherHasNameOf,
                rules.family.MotherHasNameOf,
                rules.family.ChildHasNameOf,
            )
            and len(self.a) == 12
        ):
            self.use_regex = self.a[11] == "1"
            self.a = self.a[:11]
        if self.r == rules.person.HasTextMatchingSubstringOf and len(self.a) == 3:
            self.use_regex = self.a[2] == "1"
            self.a = self.a[:2]
        # HasEvent rule has extra primary role field in v3.4.7
        if self.r == rules.person.HasEvent and len(self.a) == 5:
            self.a.append("1")
        # IsEnclosedBy rule has extra inclusive field in v4.2.4
        if self.r == rules.place.IsEnclosedBy and len(self.a) == 1:
            self.a.append("0")


# -------------------------------------------------------------------------
#
# Name to class mappings
#
# -------------------------------------------------------------------------
# This dict is mapping from old names to new names, so that the existing
# custom_filters.xml will continue working
old_names_2_class = {
    "Everyone": rules.person.Everyone,
    "Is default person": rules.person.IsDefaultPerson,
    "Is bookmarked person": rules.person.IsBookmarked,
    "Has the Id": rules.person.HasIdOf,
    "Has a name": rules.person.HasNameOf,
    "Has the relationships": rules.person.HasRelationship,
    "Has the death": rules.person.HasDeath,
    "Has the birth": rules.person.HasBirth,
    "Is a descendant of": rules.person.IsDescendantOf,
    "Is a descendant family member of": rules.person.IsDescendantFamilyOf,
    "Is a descendant of filter match": rules.person.IsDescendantOfFilterMatch,
    "Is a descendant of person not more than N generations away": rules.person.IsLessThanNthGenerationDescendantOf,
    "Is a descendant of person at least N generations away": rules.person.IsMoreThanNthGenerationDescendantOf,
    "Is an descendant of person at least N generations away": rules.person.IsMoreThanNthGenerationDescendantOf,
    "Is a child of filter match": rules.person.IsChildOfFilterMatch,
    "Is an ancestor of": rules.person.IsAncestorOf,
    "Is an ancestor of filter match": rules.person.IsAncestorOfFilterMatch,
    "Is an ancestor of person not more than N generations away": rules.person.IsLessThanNthGenerationAncestorOf,
    "Is an ancestor of person at least N generations away": rules.person.IsMoreThanNthGenerationAncestorOf,
    "Is a parent of filter match": rules.person.IsParentOfFilterMatch,
    "Has a common ancestor with": rules.person.HasCommonAncestorWith,
    "Has a common ancestor with filter match": rules.person.HasCommonAncestorWithFilterMatch,
    "Is a female": rules.person.IsFemale,
    "Is a male": rules.person.IsMale,
    "Has the personal event": rules.person.HasEvent,
    "Has the family event": rules.person.HasFamilyEvent,
    "Has the personal attribute": rules.person.HasAttribute,
    "Has the family attribute": rules.person.HasFamilyAttribute,
    "Has source of": rules.person.HasSourceOf,
    "Matches the filter named": rules.person.HasSourceOf,
    "Is spouse of filter match": rules.person.IsSpouseOfFilterMatch,
    "Is a sibling of filter match": rules.person.IsSiblingOfFilterMatch,
    "Relationship path between two people": rules.person.RelationshipPathBetween,
    "Relationship paths between a person and a list of people": rules.person.DeepRelationshipPathBetween,
    "People who were adopted": rules.person.HaveAltFamilies,
    "People who have images": rules.person.HavePhotos,
    "People with children": rules.person.HaveChildren,
    "People with incomplete names": rules.person.IncompleteNames,
    "People with no marriage records": rules.person.NeverMarried,
    "People with multiple marriage records": rules.person.MultipleMarriages,
    "People without a birth date": rules.person.NoBirthdate,
    "People with incomplete events": rules.person.PersonWithIncompleteEvent,
    "Families with incomplete events": rules.person.FamilyWithIncompleteEvent,
    "People probably alive": rules.person.ProbablyAlive,
    "People marked private": rules.person.PeoplePrivate,
    "People marked public": rules.person.PeoplePublic,
    "Witnesses": rules.person.IsWitness,
    "Has text matching substring of": rules.person.HasTextMatchingSubstringOf,
}
