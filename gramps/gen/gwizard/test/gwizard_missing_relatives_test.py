#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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
Tests for adding the relatives a tree lacks as new people.

The incoming file holds Thomas Baker (born 1753), his parents Joseph Baker
and Ruth Hale, his wife Mary Cole and their son William Baker. The tree
holds Thomas, and sometimes Mary. With ``add_missing_relatives`` a merge
adds the parents, spouses and children the tree has nobody for and links
them; without it, it leaves them out as before.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import os
import tempfile
import unittest
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db.utils import import_as_dict
from gramps.gen.gwizard.gwizardgedcom import GedGWizard
from gramps.gen.lib import EventType
from gramps.gen.user import User
from gramps.gen.types import PersonHandle

HEADER = "0 HEAD\n1 CHAR UTF-8\n"
TRLR = "0 TRLR\n"


def source_ged(father_birth: str = "1728") -> str:
    """The incoming family of Thomas Baker."""
    return (
        HEADER
        + "0 @I1@ INDI\n1 NAME Thomas /Baker/\n1 SEX M\n"
        + "1 BIRT\n2 DATE 10 MAR 1753\n1 FAMC @F1@\n1 FAMS @F2@\n"
        + "0 @I2@ INDI\n1 NAME Joseph /Baker/\n1 SEX M\n"
        + "1 BIRT\n2 DATE %s\n1 FAMS @F1@\n" % father_birth
        + "0 @I3@ INDI\n1 NAME Ruth /Hale/\n1 SEX F\n"
        + "1 BIRT\n2 DATE 1730\n1 FAMS @F1@\n"
        + "0 @I4@ INDI\n1 NAME Mary /Cole/\n1 SEX F\n"
        + "1 BIRT\n2 DATE 1755\n1 FAMS @F2@\n"
        + "0 @I5@ INDI\n1 NAME William /Baker/\n1 SEX M\n"
        + "1 BIRT\n2 DATE 1780\n1 FAMC @F2@\n"
        + "0 @F1@ FAM\n1 HUSB @I2@\n1 WIFE @I3@\n1 CHIL @I1@\n"
        + "1 MARR\n2 DATE 1750\n"
        + "0 @F2@ FAM\n1 HUSB @I1@\n1 WIFE @I4@\n1 CHIL @I5@\n"
        + "1 MARR\n2 DATE 1777\n"
        + TRLR
    )


THOMAS = "0 @I1@ INDI\n1 NAME Thomas /Baker/\n1 SEX M\n1 BIRT\n2 DATE 10 MAR 1753\n"
MARY = "0 @I4@ INDI\n1 NAME Mary /Cole/\n1 SEX F\n1 BIRT\n2 DATE 1755\n"


# ------------------------------------------------------------
#
# _MergeTreeTestCase
#
# ------------------------------------------------------------
class _MergeTreeTestCase(unittest.TestCase):
    """Temporary GEDCOM files and an open tree, shared by the tests below."""

    def setUp(self) -> None:
        """Prepare the fixtures for each test."""
        self._paths: list[str] = []
        self.db: Any = None
        self._wizards: list[GedGWizard] = []

    def tearDown(self) -> None:
        """Close the databases and delete the temporary files."""
        for gwizard in self._wizards:
            source_db = gwizard.context.get("source_db")
            if source_db is not None:
                source_db.close()
        if self.db is not None:
            self.db.close()
        for path in self._paths:
            if os.path.exists(path):
                os.remove(path)

    def _write(self, text: str) -> str:
        """Write GEDCOM text to a temporary file and return its path."""
        with tempfile.NamedTemporaryFile(
            suffix=".ged", mode="w", encoding="utf-8", delete=False
        ) as handle:
            handle.write(text)
        self._paths.append(handle.name)
        return handle.name

    def _people(self, db: Any, first: str, surname: str) -> list[Any]:
        """Return the people in ``db`` with this name."""
        return [
            person
            for person in db.iter_people()
            if person.get_primary_name().first_name == first
            and person.get_primary_name().get_surname() == surname
        ]

    def _one(self, db: Any, first: str, surname: str) -> Any:
        """Return the one person in ``db`` with this name."""
        found = self._people(db, first, surname)
        self.assertEqual(len(found), 1, "%s %s" % (first, surname))
        return found[0]

    def _open_tree(self, tree_records: str) -> None:
        """Load a tree made of these records."""
        self.db = import_as_dict(self._write(HEADER + tree_records + TRLR), User())


# ------------------------------------------------------------
#
# MissingRelativesTest
#
# ------------------------------------------------------------
class MissingRelativesTest(_MergeTreeTestCase):
    """Adding the relatives the tree has nobody for."""

    def _wizard(self, father_birth: str = "1728") -> GedGWizard:
        """Return a wizard loaded with the incoming family."""
        gwizard = GedGWizard(self.db)
        self._wizards.append(gwizard)
        self.assertTrue(
            gwizard.run_step(
                "connect", gedcom_path=self._write(source_ged(father_birth))
            )
        )
        gwizard.run_step("load")
        return gwizard

    def _merge(
        self,
        resolutions: dict[str, str] | None = None,
        add: bool = True,
        father_birth: str = "1728",
    ) -> GedGWizard:
        """Merge the incoming Thomas into the tree's Thomas."""
        gwizard = self._wizard(father_birth)
        source_db = gwizard.context["source_db"]
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._one(source_db, "Thomas", "Baker").handle,
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions=(
                    {"link_families": "source"} if resolutions is None else resolutions
                ),
                add_missing_relatives=add,
            )
        )
        return gwizard

    def _source_handle(
        self, gwizard: GedGWizard, first: str, surname: str
    ) -> PersonHandle:
        """Return the handle of the incoming person with this name."""
        return self._one(gwizard.context["source_db"], first, surname).handle

    def _parents(self, person: Any) -> tuple[Any, Any, Any]:
        """Return (family, father, mother) of a person's only parent family."""
        families = person.get_parent_family_handle_list()
        self.assertEqual(len(families), 1)
        family = self.db.get_family_from_handle(families[0])
        return (
            family,
            self.db.get_person_from_handle(family.get_father_handle()),
            self.db.get_person_from_handle(family.get_mother_handle()),
        )

    def _marriage_years(self, family: Any) -> list[int]:
        """Return the years of a family's marriages."""
        years = []
        for ref in family.get_event_ref_list():
            event = self.db.get_event_from_handle(ref.ref)
            if event.get_type() == EventType.MARRIAGE:
                years.append(event.get_date_object().get_year())
        return years

    def _added(self, gwizard: GedGWizard) -> list[str]:
        """Return the details of the people the merge added."""
        return [
            entry["detail"]
            for entry in gwizard.context["link_summary"]
            if entry["status"] == "added"
        ]

    # ------------------------------------------------------------------
    # Whole-family linking
    # ------------------------------------------------------------------
    def test_missing_parents_wife_and_son_are_added_and_linked(self) -> None:
        """Joseph, Ruth and William are added; Mary, already there, is linked."""
        self._open_tree(THOMAS + MARY)
        gwizard = self._merge()
        self.assertEqual(self.db.get_number_of_people(), 5)
        thomas = self._one(self.db, "Thomas", "Baker")
        family, father, mother = self._parents(thomas)
        self.assertEqual(father.get_primary_name().first_name, "Joseph")
        self.assertEqual(mother.get_primary_name().first_name, "Ruth")
        self.assertEqual(self._marriage_years(family), [1750])
        self.assertIn(family.handle, father.get_family_handle_list())
        self.assertIn(family.handle, mother.get_family_handle_list())

        own = [
            self.db.get_family_from_handle(h) for h in thomas.get_family_handle_list()
        ]
        self.assertEqual(len(own), 1)
        mary = self._one(self.db, "Mary", "Cole")
        self.assertEqual(own[0].get_mother_handle(), mary.handle)
        william = self._one(self.db, "William", "Baker")
        self.assertEqual([r.ref for r in own[0].get_child_ref_list()], [william.handle])
        self.assertEqual(self._marriage_years(own[0]), [1777])
        self.assertEqual(
            sorted(self._added(gwizard)),
            [
                "Baker, Joseph added as a new person",
                "Baker, William added as a new person",
                "Hale, Ruth added as a new person",
            ],
        )

    def test_without_the_option_nobody_is_added(self) -> None:
        """Off, the merge only links the people the tree already has."""
        self._open_tree(THOMAS + MARY)
        gwizard = self._merge(add=False)
        self.assertEqual(self.db.get_number_of_people(), 2)
        self.assertEqual(self._added(gwizard), [])
        thomas = self._one(self.db, "Thomas", "Baker")
        self.assertEqual(thomas.get_parent_family_handle_list(), [])

    def test_merging_again_adds_nobody_twice(self) -> None:
        """A second merge finds the relatives the first one added."""
        self._open_tree(THOMAS)
        self._merge()
        self.assertEqual(self.db.get_number_of_people(), 5)
        families = self.db.get_number_of_families()
        gwizard = self._merge()
        self.assertEqual(self.db.get_number_of_people(), 5)
        self.assertEqual(self.db.get_number_of_families(), families)
        self.assertEqual(self._added(gwizard), [])

    # ------------------------------------------------------------------
    # Relatives chosen one by one in the merge dialog
    # ------------------------------------------------------------------
    def test_chosen_parents_are_added_into_one_family(self) -> None:
        """The Father and Mother rows add both parents to one family."""
        self._open_tree(THOMAS)
        gwizard = self._wizard()
        father = self._source_handle(gwizard, "Joseph", "Baker")
        mother = self._source_handle(gwizard, "Ruth", "Hale")
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._source_handle(gwizard, "Thomas", "Baker"),
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions={
                    "father:" + father: "source",
                    "mother:" + mother: "source",
                },
                add_missing_relatives=True,
            )
        )
        self.assertEqual(self.db.get_number_of_people(), 3)
        self.assertEqual(self.db.get_number_of_families(), 1)
        family, joseph, ruth = self._parents(self._one(self.db, "Thomas", "Baker"))
        self.assertEqual(joseph.get_primary_name().first_name, "Joseph")
        self.assertEqual(ruth.get_primary_name().first_name, "Ruth")
        self.assertEqual(self._marriage_years(family), [1750])

    def test_chosen_wife_and_son_are_added(self) -> None:
        """The Spouse and Children rows add Mary and William to one family."""
        self._open_tree(THOMAS)
        gwizard = self._wizard()
        mary = self._source_handle(gwizard, "Mary", "Cole")
        william = self._source_handle(gwizard, "William", "Baker")
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._source_handle(gwizard, "Thomas", "Baker"),
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions={"spouse:" + mary: "source", "child:" + william: "source"},
                add_missing_relatives=True,
            )
        )
        thomas = self._one(self.db, "Thomas", "Baker")
        own = [
            self.db.get_family_from_handle(h) for h in thomas.get_family_handle_list()
        ]
        self.assertEqual(len(own), 1)
        self.assertEqual(
            own[0].get_mother_handle(), self._one(self.db, "Mary", "Cole").handle
        )
        self.assertEqual(
            [r.ref for r in own[0].get_child_ref_list()],
            [self._one(self.db, "William", "Baker").handle],
        )
        self.assertEqual(self._marriage_years(own[0]), [1777])

    def test_unchosen_relatives_are_not_added(self) -> None:
        """Only the rows the user chose bring relatives in."""
        self._open_tree(THOMAS)
        gwizard = self._wizard()
        father = self._source_handle(gwizard, "Joseph", "Baker")
        gwizard.run_step(
            "apply",
            source_person_handle=self._source_handle(gwizard, "Thomas", "Baker"),
            target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
            resolutions={"father:" + father: "source"},
            add_missing_relatives=True,
        )
        self.assertEqual(self._people(self.db, "Ruth", "Hale"), [])
        self.assertEqual(self._people(self.db, "Mary", "Cole"), [])
        self.assertEqual(len(self._people(self.db, "Joseph", "Baker")), 1)

    # ------------------------------------------------------------------
    # Relatives that are not added
    # ------------------------------------------------------------------
    def test_a_birth_year_refusal_is_not_added(self) -> None:
        """A Joseph Baker in the tree born far from 1728 may still be him."""
        self._open_tree(
            THOMAS + "0 @I9@ INDI\n1 NAME Joseph /Baker/\n1 SEX M\n"
            "1 BIRT\n2 DATE 1700\n"
        )
        gwizard = self._merge()
        self.assertEqual(len(self._people(self.db, "Joseph", "Baker")), 1)
        details = [
            entry["detail"]
            for entry in gwizard.context["link_summary"]
            if entry["status"] == "conflict"
        ]
        self.assertTrue(any("1700" in text for text in details), details)

    def test_a_parent_born_too_late_is_not_added(self) -> None:
        """A father born three years before his son is not added."""
        self._open_tree(THOMAS)
        gwizard = self._merge(father_birth="1750")
        self.assertEqual(self._people(self.db, "Joseph", "Baker"), [])
        details = [
            entry["detail"]
            for entry in gwizard.context["link_summary"]
            if entry["status"] == "conflict"
        ]
        self.assertTrue(any("was not added" in text for text in details), details)
        # The mother still is.
        self.assertEqual(len(self._people(self.db, "Ruth", "Hale")), 1)

    def test_a_conflicting_birth_is_added_once(self) -> None:
        """Merging again does not add the other birth a second time."""
        for choice in ("source", "alternate"):
            with self.subTest(choice=choice):
                if self.db is not None:
                    self.db.close()
                self._open_tree(THOMAS.replace("1753", "1760"))
                for _time in range(3):
                    self._merge({"birth_event": choice}, add=False)
                thomas = self._one(self.db, "Thomas", "Baker")
                years = [
                    self.db.get_event_from_handle(ref.ref).get_date_object().get_year()
                    for ref in thomas.get_event_ref_list()
                ]
                self.assertEqual(years, [1760, 1753])

    # ------------------------------------------------------------------
    # A parent's place that is already taken
    # ------------------------------------------------------------------
    def _tree_with_parent(self, first: str, surname: str, sex: str, tag: str) -> None:
        """Open a tree where Thomas already has this one parent."""
        self._open_tree(
            THOMAS
            + "1 FAMC @F9@\n"
            + "0 @I9@ INDI\n1 NAME %s /%s/\n1 SEX %s\n" % (first, surname, sex)
            + "1 BIRT\n2 DATE 1725\n1 FAMS @F9@\n"
            + "0 @F9@ FAM\n1 %s @I9@\n1 CHIL @I1@\n" % tag
        )

    def _choose(self, *rows: tuple[str, str, str], add: bool = True) -> GedGWizard:
        """Merge Thomas with these (role, first name, surname) rows chosen."""
        gwizard = self._wizard()
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._source_handle(gwizard, "Thomas", "Baker"),
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions={
                    role + ":" + self._source_handle(gwizard, first, surname): "source"
                    for role, first, surname in rows
                },
                add_missing_relatives=add,
            )
        )
        return gwizard

    def _conflicts(self, gwizard: GedGWizard) -> list[str]:
        """Return the details of what the merge could not link."""
        return [
            entry["detail"]
            for entry in gwizard.context["link_summary"]
            if entry["status"] == "conflict"
        ]

    def test_chosen_relatives_left_out_are_reported(self) -> None:
        """With adding turned off, each one the tree lacks is named."""
        self._open_tree(THOMAS)
        gwizard = self._choose(
            ("father", "Joseph", "Baker"),
            ("mother", "Ruth", "Hale"),
            ("spouse", "Mary", "Cole"),
            ("child", "William", "Baker"),
            add=False,
        )
        self.assertEqual(self.db.get_number_of_people(), 1)
        conflicts = self._conflicts(gwizard)
        self.assertEqual(len(conflicts), 4, conflicts)
        for name, text in zip(
            ("Baker, Joseph", "Hale, Ruth", "Cole, Mary", "Baker, William"), conflicts
        ):
            self.assertIn(name, text)
            self.assertIn("turned off", text)

    def test_a_chosen_birth_year_refusal_is_reported_once(self) -> None:
        """Joseph's namesake, born 1700, is named once, though Ruth is added."""
        self._open_tree(
            THOMAS + "0 @I9@ INDI\n1 NAME Joseph /Baker/\n1 SEX M\n"
            "1 BIRT\n2 DATE 1700\n"
        )
        gwizard = self._choose(
            ("father", "Joseph", "Baker"), ("mother", "Ruth", "Hale")
        )
        conflicts = self._conflicts(gwizard)
        self.assertEqual(len(conflicts), 1, conflicts)
        self.assertIn("1700", conflicts[0])

    def test_an_impossible_parent_is_reported_once(self) -> None:
        """A chosen father born three years before his son is named once."""
        self._open_tree(THOMAS)
        gwizard = self._wizard(father_birth="1750")
        key = "father:" + self._source_handle(gwizard, "Joseph", "Baker")
        gwizard.run_step(
            "apply",
            source_person_handle=self._source_handle(gwizard, "Thomas", "Baker"),
            target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
            resolutions={key: "source"},
            add_missing_relatives=True,
        )
        self.assertEqual(len(self._conflicts(gwizard)), 1)

    def test_a_second_father_is_not_added(self) -> None:
        """Thomas has a father: Joseph is reported, not added unlinked."""
        self._tree_with_parent("Albert", "Baker", "M", "HUSB")
        gwizard = self._choose(("father", "Joseph", "Baker"))
        self.assertEqual(self.db.get_number_of_people(), 2)
        self.assertEqual(self.db.get_number_of_families(), 1)
        self.assertEqual(self._added(gwizard), [])
        conflicts = self._conflicts(gwizard)
        self.assertEqual(len(conflicts), 1, conflicts)
        self.assertIn("Baker, Joseph", conflicts[0])
        self.assertIn("Baker, Albert", conflicts[0])

    def test_a_second_mother_is_not_added(self) -> None:
        """Thomas has a mother: Ruth is reported, not added unlinked."""
        self._tree_with_parent("Susan", "Green", "F", "WIFE")
        gwizard = self._choose(("mother", "Ruth", "Hale"))
        self.assertEqual(self.db.get_number_of_people(), 2)
        self.assertEqual(self.db.get_number_of_families(), 1)
        self.assertEqual(len(self._conflicts(gwizard)), 1)

    def test_a_mother_joins_the_family_of_another_father(self) -> None:
        """Ruth fills the empty place, and no second family is made for her."""
        self._tree_with_parent("Albert", "Baker", "M", "HUSB")
        gwizard = self._choose(("mother", "Ruth", "Hale"))
        self.assertEqual(self.db.get_number_of_families(), 1)
        family, father, mother = self._parents(self._one(self.db, "Thomas", "Baker"))
        self.assertEqual(father.get_primary_name().first_name, "Albert")
        self.assertEqual(mother.get_primary_name().first_name, "Ruth")
        self.assertEqual(mother.get_family_handle_list(), [family.handle])
        self.assertEqual(self._conflicts(gwizard), [])

    def test_both_parents_chosen_with_one_place_taken(self) -> None:
        """Ruth is linked; only Joseph is reported, whatever the row order."""
        rows = (("father", "Joseph", "Baker"), ("mother", "Ruth", "Hale"))
        for order in (rows, rows[::-1]):
            with self.subTest(first=order[0][0]):
                if self.db is not None:
                    self.db.close()
                self._tree_with_parent("Albert", "Baker", "M", "HUSB")
                gwizard = self._choose(*order)
                self.assertEqual(self._people(self.db, "Joseph", "Baker"), [])
                self.assertEqual(self.db.get_number_of_families(), 1)
                self.assertEqual(len(self._conflicts(gwizard)), 1)

    def test_whole_family_linking_adds_no_second_father(self) -> None:
        """Linking every family at once leaves the second father out too."""
        self._tree_with_parent("Albert", "Baker", "M", "HUSB")
        gwizard = self._merge()
        self.assertEqual(self._people(self.db, "Joseph", "Baker"), [])
        for family in self.db.iter_families():
            members = [family.get_father_handle(), family.get_mother_handle()]
            members += [ref.ref for ref in family.get_child_ref_list()]
            self.assertGreaterEqual(len([m for m in members if m]), 2)
        self.assertTrue(self._conflicts(gwizard))

    # ------------------------------------------------------------------
    # Adding the incoming person as new
    # ------------------------------------------------------------------
    def test_add_as_new_brings_the_relatives(self) -> None:
        """Adding Thomas as new, with the option, adds his whole family."""
        self._open_tree(MARY)
        gwizard = self._wizard()
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._source_handle(gwizard, "Thomas", "Baker"),
                target_person_handle=None,
                resolutions={},
                link_families=True,
                add_missing_relatives=True,
            )
        )
        self.assertEqual(self.db.get_number_of_people(), 5)
        thomas = self._one(self.db, "Thomas", "Baker")
        _family, joseph, _ruth = self._parents(thomas)
        self.assertEqual(joseph.get_primary_name().first_name, "Joseph")
        own = self.db.get_family_from_handle(thomas.get_family_handle_list()[0])
        self.assertEqual(
            own.get_mother_handle(), self._one(self.db, "Mary", "Cole").handle
        )


# ------------------------------------------------------------
#
# RightFamilyTest
#
# ------------------------------------------------------------
class RightFamilyTest(_MergeTreeTestCase):
    """Children and spouses chosen one by one go in the right family."""

    COUPLES = (
        "0 @I1@ INDI\n1 NAME Thomas /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1750\n"
        "1 FAMS @F1@\n1 FAMS @F2@\n"
        "0 @I2@ INDI\n1 NAME Mary /Cole/\n1 SEX F\n1 BIRT\n2 DATE 1752\n"
        "1 FAMS @F1@\n"
        "0 @I3@ INDI\n1 NAME Ann /Webb/\n1 SEX F\n1 BIRT\n2 DATE 1760\n"
        "1 FAMS @F2@\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n"
        "0 @F2@ FAM\n1 HUSB @I1@\n1 WIFE @I3@\n"
    )
    WILLIAM = (
        "0 @I4@ INDI\n1 NAME William /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1785\n"
        "1 FAMC @F%d@\n"
    )
    THOMAS = (
        "0 @I1@ INDI\n1 NAME Thomas /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1750\n"
        "1 FAMS @F1@\n"
    )

    def _merge(self, incoming: str, *rows: tuple[str, str, str]) -> GedGWizard:
        """Merge the incoming Thomas with these rows chosen."""
        gwizard = GedGWizard(self.db)
        self._wizards.append(gwizard)
        gwizard.run_step("connect", gedcom_path=self._write(HEADER + incoming + TRLR))
        gwizard.run_step("load")
        source_db = gwizard.context["source_db"]
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._one(source_db, "Thomas", "Baker").handle,
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions={
                    role + ":" + self._one(source_db, first, surname).handle: "source"
                    for role, first, surname in rows
                },
                add_missing_relatives=True,
            )
        )
        return gwizard

    def _families(self) -> dict[tuple[str, str], list[str]]:
        """Return the tree's families as {(father, mother): children}."""

        def first(handle: PersonHandle | None) -> str:
            """Return a person's given name, '' for nobody."""
            if not handle:
                return ""
            person = self.db.get_person_from_handle(handle)
            return person.get_primary_name().first_name

        return {
            (first(f.get_father_handle()), first(f.get_mother_handle())): [
                first(ref.ref) for ref in f.get_child_ref_list()
            ]
            for f in self.db.iter_families()
        }

    def test_a_child_goes_to_the_right_mother(self) -> None:
        """William is Ann's son, so he does not join Mary's family."""
        self._open_tree(self.COUPLES)
        incoming = self.COUPLES + "1 CHIL @I4@\n" + self.WILLIAM % 2
        self._merge(incoming, ("child", "William", "Baker"))
        self.assertEqual(
            self._families(),
            {("Thomas", "Mary"): [], ("Thomas", "Ann"): ["William"]},
        )

    def test_a_daughter_is_not_made_a_wife(self) -> None:
        """The file's wife Ann matches Thomas's daughter Ann: not married."""
        daughter = (
            "0 @I7@ INDI\n1 NAME Ann /Webb/\n1 SEX F\n1 BIRT\n2 DATE 1775\n"
            "1 FAMC @F1@\n"
        )
        self._open_tree(
            self.THOMAS + daughter + "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I7@\n"
        )
        gwizard = self._merge(
            self.THOMAS
            + "0 @I3@ INDI\n1 NAME Ann /Webb/\n1 SEX F\n1 FAMS @F1@\n"
            + "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I3@\n",
            ("spouse", "Ann", "Webb"),
        )
        self.assertEqual(self._families(), {("Thomas", ""): ["Ann"]})
        details = [
            entry["detail"]
            for entry in gwizard.context["link_summary"]
            if entry["status"] == "conflict"
        ]
        self.assertEqual(len(details), 1, details)
        self.assertIn("already related", details[0])

    def test_nobody_becomes_their_own_father(self) -> None:
        """Thomas is a child in the family his own children match: he stays one."""
        william = self.WILLIAM % 1
        self._open_tree(
            self.THOMAS.replace("FAMS", "FAMC")
            + william
            + "0 @F1@ FAM\n1 CHIL @I1@\n1 CHIL @I4@\n"
        )
        gwizard = GedGWizard(self.db)
        self._wizards.append(gwizard)
        incoming = self.THOMAS + william + "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I4@\n"
        gwizard.run_step("connect", gedcom_path=self._write(HEADER + incoming + TRLR))
        gwizard.run_step("load")
        source_db = gwizard.context["source_db"]
        thomas = self._one(source_db, "Thomas", "Baker")
        gwizard.run_step(
            "apply",
            source_person_handle=thomas.handle,
            target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
            resolutions={"family:" + thomas.get_family_handle_list()[0]: "source"},
        )
        self.assertEqual(self._families(), {("", ""): ["Thomas", "William"]})
        self.assertIn("another role", str(gwizard.context["link_summary"]))

    def test_a_child_of_an_unknown_mother_joins_no_wife(self) -> None:
        """With two wives in the tree and no mother named, none is guessed."""
        self._open_tree(self.COUPLES)
        incoming = (
            self.THOMAS + self.WILLIAM % 1 + "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I4@\n"
        )
        self._merge(incoming, ("child", "William", "Baker"))
        families = self._families()
        self.assertEqual(families[("Thomas", "Mary")], [])
        self.assertEqual(families[("Thomas", "Ann")], [])

    def test_a_child_with_other_parents_is_left_and_reported(self) -> None:
        """William keeps his parents in the tree."""
        self._open_tree(
            self.THOMAS.replace("1 FAMS @F1@\n", "")
            + self.WILLIAM % 9
            + "0 @I5@ INDI\n1 NAME Henry /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1755\n"
            + "1 FAMS @F9@\n0 @F9@ FAM\n1 HUSB @I5@\n1 CHIL @I4@\n"
        )
        gwizard = self._merge(
            self.THOMAS + self.WILLIAM % 1 + "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I4@\n",
            ("child", "William", "Baker"),
        )
        self.assertEqual(self._families(), {("Henry", ""): ["William"]})
        conflicts = [
            entry["detail"]
            for entry in gwizard.context["link_summary"]
            if entry["status"] == "conflict"
        ]
        self.assertEqual(len(conflicts), 1, conflicts)
        self.assertIn("Baker, William", conflicts[0])

    def test_a_wife_is_not_made_mother_of_other_children(self) -> None:
        """Ann gets her own family, not the one with Henry's unknown mother."""
        self._open_tree(
            self.THOMAS
            + "0 @I6@ INDI\n1 NAME Henry /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1775\n"
            + "1 FAMC @F1@\n0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I6@\n"
        )
        incoming = (
            self.THOMAS
            + "0 @I3@ INDI\n1 NAME Ann /Webb/\n1 SEX F\n1 BIRT\n2 DATE 1760\n"
            + "1 FAMS @F1@\n"
            + self.WILLIAM % 1
            + "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I3@\n1 CHIL @I4@\n"
        )
        rows = (("child", "William", "Baker"), ("spouse", "Ann", "Webb"))
        self._merge(incoming, *rows)
        expected = {("Thomas", ""): ["Henry"], ("Thomas", "Ann"): ["William"]}
        self.assertEqual(self._families(), expected)

    def test_a_merged_family_is_not_given_other_children(self) -> None:
        """The same, when every family is merged at once."""
        self._open_tree(
            self.THOMAS
            + "0 @I6@ INDI\n1 NAME Henry /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1775\n"
            + "1 FAMC @F1@\n0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I6@\n"
        )
        gwizard = GedGWizard(self.db)
        self._wizards.append(gwizard)
        incoming = (
            self.THOMAS
            + "0 @I3@ INDI\n1 NAME Ann /Webb/\n1 SEX F\n1 BIRT\n2 DATE 1760\n"
            + "1 FAMS @F1@\n0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I3@\n"
        )
        gwizard.run_step("connect", gedcom_path=self._write(HEADER + incoming + TRLR))
        gwizard.run_step("load")
        source_db = gwizard.context["source_db"]
        gwizard.run_step(
            "apply",
            source_person_handle=self._one(source_db, "Thomas", "Baker").handle,
            target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
            resolutions={"link_families": "source"},
            add_missing_relatives=True,
        )
        expected = {("Thomas", ""): ["Henry"], ("Thomas", "Ann"): []}
        self.assertEqual(self._families(), expected)


# ------------------------------------------------------------
#
# ChildOrderTest
#
# ------------------------------------------------------------
class ChildOrderTest(_MergeTreeTestCase):
    """Children added by a merge go in birth order among the tree's children."""

    # Thomas and Mary with their son Henry (born 1785) in the tree; the
    # incoming family also has John (1778) and Peter (1790).
    TREE = (
        "0 @I1@ INDI\n1 NAME Thomas /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1753\n"
        "1 FAMS @F1@\n"
        "0 @I4@ INDI\n1 NAME Mary /Cole/\n1 SEX F\n1 BIRT\n2 DATE 1755\n"
        "1 FAMS @F1@\n"
        "0 @I6@ INDI\n1 NAME Henry /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1785\n"
        "1 FAMC @F1@\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I4@\n1 CHIL @I6@\n"
    )
    SOURCE = (
        HEADER + "0 @I1@ INDI\n1 NAME Thomas /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1753\n"
        "1 FAMS @F2@\n"
        "0 @I4@ INDI\n1 NAME Mary /Cole/\n1 SEX F\n1 BIRT\n2 DATE 1755\n"
        "1 FAMS @F2@\n"
        "0 @I7@ INDI\n1 NAME John /Baker/\n1 SEX M\n1 BIRT\n2 DATE ABT 1778\n"
        "1 FAMC @F2@\n"
        "0 @I6@ INDI\n1 NAME Henry /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1785\n"
        "1 FAMC @F2@\n"
        "0 @I8@ INDI\n1 NAME Peter /Baker/\n1 SEX M\n1 BIRT\n2 DATE 1790\n"
        "1 FAMC @F2@\n"
        "0 @F2@ FAM\n1 HUSB @I1@\n1 WIFE @I4@\n1 CHIL @I7@\n1 CHIL @I6@\n"
        "1 CHIL @I8@\n" + TRLR
    )

    def _children(self) -> list[str]:
        """Return Thomas Baker's children in family order."""
        thomas = self._one(self.db, "Thomas", "Baker")
        (handle,) = thomas.get_family_handle_list()
        family = self.db.get_family_from_handle(handle)
        return [
            self.db.get_person_from_handle(ref.ref).get_primary_name().first_name
            for ref in family.get_child_ref_list()
        ]

    def _apply(self, rows: list[str]) -> None:
        """Merge the incoming Thomas with these rows chosen."""
        gwizard = GedGWizard(self.db)
        self._wizards.append(gwizard)
        gwizard.run_step("connect", gedcom_path=self._write(self.SOURCE))
        gwizard.run_step("load")
        source_db = gwizard.context["source_db"]
        resolutions = {}
        for row in rows:
            first = row.split(":", 1)[1]
            resolutions[
                row.split(":", 1)[0] + ":" + self._one(source_db, first, "Baker").handle
            ] = "source"
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._one(source_db, "Thomas", "Baker").handle,
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions=resolutions,
                add_missing_relatives=True,
            )
        )

    def test_children_chosen_one_by_one_go_in_birth_order(self) -> None:
        """Children chosen one by one go in birth order."""
        self._open_tree(self.TREE)
        self._apply(["child:Peter", "child:John"])
        self.assertEqual(self._children(), ["John", "Henry", "Peter"])

    def test_whole_family_goes_in_birth_order(self) -> None:
        """Whole family goes in birth order."""
        self._open_tree(self.TREE)
        gwizard = GedGWizard(self.db)
        self._wizards.append(gwizard)
        gwizard.run_step("connect", gedcom_path=self._write(self.SOURCE))
        gwizard.run_step("load")
        source_db = gwizard.context["source_db"]
        self.assertTrue(
            gwizard.run_step(
                "apply",
                source_person_handle=self._one(source_db, "Thomas", "Baker").handle,
                target_person_handle=self._one(self.db, "Thomas", "Baker").handle,
                resolutions={"link_families": "source"},
                add_missing_relatives=True,
            )
        )
        self.assertEqual(self._children(), ["John", "Henry", "Peter"])


if __name__ == "__main__":
    unittest.main()
