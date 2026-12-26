#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Doug Blank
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

"""
Unittest for relationship.py: relatives through half siblings
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from unittest.mock import Mock

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ...plugins.quickview.all_relations import AllRelReport
from ...plugins.rel import rel_de
from ..db import DbTxn
from ..db.utils import make_database
from ..lib import ChildRef, ChildRefType, Family, Person
from ..relationship import RelationshipCalculator

M, F, U = Person.MALE, Person.FEMALE, Person.UNKNOWN

PEOPLE = {
    # john had richard with mary, thomas with ann, and full siblings of
    # richard and thomas
    "john": M,
    "mary": F,
    "ann": F,
    "richard": M,
    "rose": F,
    "thomas": M,
    "tina": F,
    "tex": U,
    # richard's line
    "richard_wife": F,
    "james": M,
    "jo": U,
    "james_wife": F,
    "jack": M,
    "jack_wife": F,
    "jill": F,
    # rose's and thomas's children
    "rose_husband": M,
    "rory": M,
    "thomas_wife": F,
    "emily": F,
    "emily_husband": M,
    "ella": F,
    # adopted by thomas
    "adam": M,
    # zoe had children in two families: only one father is recorded
    "zoe": F,
    "zoe_husband": M,
    "zack": M,
    "zelda": F,
    "zack_wife": F,
    "zane": M,
    "zelda_husband": M,
    "zara": F,
    # a family with only a mother
    "wanda": F,
    "will": M,
    "wes": M,
    "will_wife": F,
    "walt": M,
}

ADOPTED = ChildRefType.ADOPTED

FAMILIES = [
    ("john", "mary", ["richard", "rose"]),
    ("john", "ann", ["thomas", "tina", "tex"]),
    ("richard", "richard_wife", ["james", "jo"]),
    ("james", "james_wife", ["jack"]),
    ("jack", "jack_wife", ["jill"]),
    ("rose_husband", "rose", ["rory"]),
    ("thomas", "thomas_wife", ["emily", ("adam", ADOPTED)]),
    ("emily_husband", "emily", ["ella"]),
    ("zoe_husband", "zoe", ["zack"]),
    (None, "zoe", ["zelda"]),
    ("zack", "zack_wife", ["zane"]),
    ("zelda_husband", "zelda", ["zara"]),
    (None, "wanda", ["will", "wes"]),
    ("will", "will_wife", ["walt"]),
]


# -------------------------------------------------------------------------
#
# HalfRelationshipTest
#
# -------------------------------------------------------------------------
class HalfRelationshipTest(unittest.TestCase):
    """
    Relationships through half siblings are described as half.
    """

    @classmethod
    def setUpClass(cls):
        cls.db = make_database("sqlite")
        cls.db.load(":memory:")
        cls.people = {}
        with DbTxn("Add test people", cls.db) as trans:
            for name, gender in PEOPLE.items():
                person = Person()
                person.set_gender(gender)
                person.get_primary_name().set_first_name(name)
                cls.db.add_person(person, trans)
                cls.people[name] = person
            for father, mother, children in FAMILIES:
                family = Family()
                if father:
                    family.set_father_handle(cls.people[father].handle)
                if mother:
                    family.set_mother_handle(cls.people[mother].handle)
                for child in children:
                    name, rel = (
                        child
                        if isinstance(child, tuple)
                        else (child, ChildRefType.BIRTH)
                    )
                    ref = ChildRef()
                    ref.ref = cls.people[name].handle
                    ref.set_father_relation(ChildRefType(rel))
                    ref.set_mother_relation(ChildRefType(rel))
                    family.add_child_ref(ref)
                cls.db.add_family(family, trans)
                for parent in (father, mother):
                    if parent:
                        cls.people[parent].add_family_handle(family.handle)
                for ref in family.get_child_ref_list():
                    child = next(p for p in cls.people.values() if p.handle == ref.ref)
                    child.add_parent_family_handle(family.handle)
            for person in cls.people.values():
                cls.db.commit_person(person, trans)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def check(self, expected, calc=None):
        """
        Check what the second person is to the first, both as the most
        relevant and as the only relationship.
        """
        calc = calc or RelationshipCalculator()
        for (name1, name2), relationship in expected.items():
            with self.subTest(orig=name1, other=name2):
                person1, person2 = self.people[name1], self.people[name2]
                self.assertEqual(
                    calc.get_one_relationship(self.db, person1, person2),
                    relationship,
                )
                self.assertEqual(
                    calc.get_all_relationships(self.db, person1, person2)[0],
                    [relationship],
                )

    def test_half(self):
        """
        Two people whose lines meet in one parent of half siblings.
        """
        self.check(
            {
                ("richard", "thomas"): "half-brother",
                ("james", "thomas"): "half-uncle",
                ("james", "tina"): "half-aunt",
                ("james", "tex"): "half-uncle/aunt",
                ("jack", "thomas"): "half-granduncle",
                ("jill", "tina"): "half great grandaunt",
                ("thomas", "james"): "half-nephew",
                ("thomas", "jo"): "half-nephew or half-niece",
                ("richard", "emily"): "half-niece",
                ("thomas", "jack"): "half-grandnephew",
                ("tina", "jill"): "half great grandniece",
                ("james", "emily"): "half first cousin",
                ("jack", "ella"): "half second cousin",
                ("jack", "emily"): "half first cousin once removed (up)",
                ("emily", "jill"): "half first cousin twice removed (down)",
            }
        )

    def test_full(self):
        """
        Full siblings, their descendants and direct lines are not half.
        """
        self.check(
            {
                ("richard", "rose"): "sister",
                ("james", "rose"): "aunt",
                ("rose", "james"): "nephew",
                ("james", "rory"): "first cousin",
                ("jack", "rory"): "first cousin once removed (up)",
                ("james", "john"): "grandfather",
                ("john", "james"): "grandson",
            }
        )

    def test_unknown_parent(self):
        """
        Without knowing both parents of both siblings nothing says that they
        are half siblings, so their relatives are not half either.
        """
        expected = {
            # another family of zoe, with an unknown father
            ("zack", "zelda"): "sister",
            ("zane", "zelda"): "aunt",
            ("zelda", "zane"): "nephew",
            ("zane", "zara"): "first cousin",
            # one family with an unknown father
            ("will", "wes"): "brother",
            ("walt", "wes"): "uncle",
            ("wes", "walt"): "nephew",
        }
        self.check(expected)

    def test_not_by_birth(self):
        """
        A line that is not by birth is described as step, as before.
        """
        self.check(
            {
                ("richard", "adam"): "stepnephew",
                ("james", "adam"): "first stepcousin",
            }
        )

    def test_german(self):
        """
        The German calculator, which has its own half relationships, no longer
        uses them when a parent is unknown.
        """
        self.check(
            {
                ("james", "thomas"): "Halbonkel",
                ("james", "emily"): "Halbcousine",
                ("james", "rose"): "Tante",
                ("walt", "wes"): "Onkel",
                ("zane", "zara"): "Cousine",
            },
            rel_de.RelationshipCalculator(),
        )

    def test_all_relations_report(self):
        """
        The report describes half relatives and half in-laws, too.
        """
        for home, person, relationship in (
            ("james", "emily", "half first cousin"),
            ("james", "rory", "first cousin"),
            ("walt", "wes", "uncle"),
            ("james", "thomas_wife", "half-aunt-in-law"),
            ("richard", "thomas_wife", "half-sister-in-law"),
        ):
            with self.subTest(home=home, person=person):
                self.db.set_default_person_handle(self.people[home].handle)
                document = Mock()
                AllRelReport(self.db, document, self.people[person]).run()
                texts = [call.args[0] for call in document.write_text.call_args_list]
                self.assertTrue(
                    any(text.rstrip().endswith(f" {relationship}") for text in texts),
                    texts,
                )


if __name__ == "__main__":
    unittest.main()
