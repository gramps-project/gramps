#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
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
Unit tests for the export of families with unknown parents to GeneWeb.
"""

# ------------------------
# Python modules
# ------------------------
import os
import tempfile
import unittest

# ------------------------
# Gramps modules
# ------------------------
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.lib import ChildRef, Family, Name, Note, Person, Surname
from gramps.gen.types import PersonHandle
from gramps.gen.user import User
from gramps.plugins.export.exportgeneweb import exportData
from gramps.plugins.importer.importgeneweb import importData


# ------------------------------------------------------------
#
# UnknownParentTest
#
# ------------------------------------------------------------
class UnknownParentTest(unittest.TestCase):
    """
    Test the export of families where one or both parents are unknown.
    """

    def setUp(self) -> None:
        """
        Create an empty in-memory database and a name for the exported file.
        """
        self.db = make_database("sqlite")
        self.db.load(":memory:")
        self.addCleanup(self.db.close)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.filename = os.path.join(tmpdir.name, "test.gw")

    def _add_person(
        self, first_name: str, surname: str, gender: int, note: str = ""
    ) -> PersonHandle:
        """
        Add a person to the database.

        :param first_name: The first name of the person.
        :type first_name: str
        :param surname: The surname of the person.
        :type surname: str
        :param gender: The gender of the person.
        :type gender: int
        :param note: The text of a note to attach to the person.
        :type note: str
        :returns: The handle of the new person.
        :rtype: PersonHandle
        """
        name = Name()
        name.set_first_name(first_name)
        surname_obj = Surname()
        surname_obj.set_surname(surname)
        name.add_surname(surname_obj)
        person = Person()
        person.set_primary_name(name)
        person.set_gender(gender)
        with DbTxn("Add person", self.db) as trans:
            if note:
                person.add_note(self.db.add_note(Note(note), trans))
            return self.db.add_person(person, trans)

    def _add_family(
        self,
        father: PersonHandle | None,
        mother: PersonHandle | None,
        children: list[PersonHandle],
    ) -> None:
        """
        Add a family to the database.

        :param father: The handle of the father, or ``None`` if unknown.
        :type father: PersonHandle | None
        :param mother: The handle of the mother, or ``None`` if unknown.
        :type mother: PersonHandle | None
        :param children: The handles of the children.
        :type children: list[PersonHandle]
        """
        family = Family()
        family.set_father_handle(father)
        family.set_mother_handle(mother)
        for child in children:
            child_ref = ChildRef()
            child_ref.set_reference_handle(child)
            family.add_child_ref(child_ref)
        with DbTxn("Add family", self.db) as trans:
            handle = self.db.add_family(family, trans)
            for parent in (father, mother):
                if parent:
                    person = self.db.get_person_from_handle(parent)
                    person.add_family_handle(handle)
                    self.db.commit_person(person, trans)
            for child in children:
                person = self.db.get_person_from_handle(child)
                person.add_parent_family_handle(handle)
                self.db.commit_person(person, trans)

    def _export(self) -> list[str]:
        """
        Export the database to GeneWeb.

        :returns: The lines of the exported file that are not empty.
        :rtype: list[str]
        """
        self.assertTrue(exportData(self.db, self.filename, User()))
        with open(self.filename, encoding="iso-8859-1") as file:
            return [line.rstrip() for line in file if line.strip()]

    def test_unknown_father(self) -> None:
        """
        A mother and her children are exported when the father is unknown.
        """
        rosa = self._add_person("Rosa", "Lopez", Person.FEMALE, "Raised two children")
        eva = self._add_person("Eva", "Lopez", Person.FEMALE)
        luis = self._add_person("Luis", "Lopez", Person.MALE, "Emigrated")
        self._add_family(None, rosa, [eva, luis])

        lines = self._export()

        self.assertTrue(lines, "The family is missing from the exported file")
        self.assertRegex(lines[0], r"^fam \? \? \+.* Lopez Rosa\.0( |$)")
        self.assertEqual(lines[1], "beg")
        self.assertRegex(lines[2], r"^- f Eva\.1 Lopez( |$)")
        self.assertRegex(lines[3], r"^- h Luis\.2 Lopez( |$)")
        self.assertEqual(lines[4], "end")
        self.assertIn("notes Lopez Rosa.0", lines)
        self.assertIn("Raised two children", lines)
        self.assertIn("notes Lopez Luis.2", lines)

    def test_unknown_mother(self) -> None:
        """
        A father and his child are exported when the mother is unknown.
        """
        karl = self._add_person("Karl", "Berg", Person.MALE)
        tom = self._add_person("Tom", "Berg", Person.MALE)
        self._add_family(karl, None, [tom])

        lines = self._export()

        self.assertTrue(lines, "The family is missing from the exported file")
        self.assertRegex(lines[0], r"^fam Berg Karl\.0 .*\+.* \? \?$")
        self.assertRegex(lines[2], r"^- h Tom\.1( |$)")

    def test_unknown_parents(self) -> None:
        """
        Siblings are exported when both parents are unknown.
        """
        eva = self._add_person("Eva", "Lopez", Person.FEMALE)
        luis = self._add_person("Luis", "Lopez", Person.MALE)
        self._add_family(None, None, [eva, luis])

        lines = self._export()

        self.assertTrue(lines, "The family is missing from the exported file")
        self.assertRegex(lines[0], r"^fam \? \? \+.* \? \?$")
        self.assertRegex(lines[2], r"^- f Eva\.0 Lopez( |$)")
        self.assertRegex(lines[3], r"^- h Luis\.1 Lopez( |$)")

    def test_child_with_other_parents(self) -> None:
        """
        A child of a single mother and of adoptive parents is written once.

        GeneWeb refuses a file in which a person is a child of two families.
        """
        rosa = self._add_person("Rosa", "Lopez", Person.FEMALE)
        karl = self._add_person("Karl", "Berg", Person.MALE)
        ana = self._add_person("Ana", "Diaz", Person.FEMALE)
        eva = self._add_person("Eva", "Lopez", Person.FEMALE, "Adopted in 1970")
        luis = self._add_person("Luis", "Lopez", Person.MALE)
        self._add_family(None, rosa, [eva, luis])
        self._add_family(karl, ana, [eva])

        lines = self._export()

        family = ""
        parents: dict[str, list[str]] = {}
        for line in lines:
            if line.startswith("fam "):
                family = line
            elif line.startswith("- "):
                name = line.split()[2].split(".")[0]
                parents.setdefault(name, []).append(family)
        self.assertEqual(sorted(parents), ["Eva", "Luis"])
        self.assertEqual(len(parents["Eva"]), 1)
        self.assertIn("Berg Karl", parents["Eva"][0])
        self.assertIn("Lopez Rosa", parents["Luis"][0])
        self.assertEqual(len([line for line in lines if line.startswith("fam ")]), 2)
        self.assertEqual(lines.count("Adopted in 1970"), 1)

    def test_child_of_two_single_parents(self) -> None:
        """
        A child is written once if each parent has a family of their own.
        """
        rosa = self._add_person("Rosa", "Lopez", Person.FEMALE)
        karl = self._add_person("Karl", "Berg", Person.MALE)
        eva = self._add_person("Eva", "Lopez", Person.FEMALE)
        self._add_family(None, rosa, [eva])
        self._add_family(karl, None, [eva])

        lines = self._export()

        self.assertEqual(len([line for line in lines if line.startswith("fam ")]), 2)
        self.assertEqual(len([line for line in lines if line.startswith("- ")]), 1)

    def test_empty_family(self) -> None:
        """
        A family without any members is not exported.
        """
        self._add_family(None, None, [])

        self.assertEqual(self._export(), [])

    def test_round_trip(self) -> None:
        """
        A family with an unknown father survives an export and an import.
        """
        rosa = self._add_person("Rosa", "Lopez", Person.FEMALE)
        eva = self._add_person("Eva", "Lopez", Person.FEMALE)
        luis = self._add_person("Luis", "Lopez", Person.MALE)
        self._add_family(None, rosa, [eva, luis])
        self._export()

        imported = make_database("sqlite")
        imported.load(":memory:")
        self.addCleanup(imported.close)
        importData(imported, self.filename, User())

        families = list(imported.iter_families())
        self.assertEqual(len(families), 1)
        members = [families[0].get_mother_handle()]
        members += [ref.ref for ref in families[0].get_child_ref_list()]
        names = [
            imported.get_person_from_handle(handle).get_primary_name()
            for handle in members
        ]
        self.assertEqual(
            [(name.get_surname(), name.get_first_name()) for name in names],
            [("Lopez", "Rosa.0"), ("Lopez", "Eva.1"), ("Lopez", "Luis.2")],
        )


if __name__ == "__main__":
    unittest.main()
