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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Stage classic Relationships-view links through native family review."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import copy
import unittest
from functools import partial
from types import SimpleNamespace
from collections.abc import Callable
from unittest.mock import Mock, patch
from typing import Any, cast

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbReadBase
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError
from gramps.gen.lib import ChildRef, ChildRefType, Family, Person
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gen.lib.primaryobj import BasicPrimaryObject
from gramps.gui.editors.editfamily import EditFamily
from gramps.plugins.db.dbapi.sqlite import SQLite
from gramps.plugins.view.relview import RelationshipView, button_activated


class RelationshipViewFixture(unittest.TestCase):
    """Build an isolated lookup-only tree with fictional people and families."""

    def setUp(self) -> None:
        self.records: dict[tuple[str, str], BasicPrimaryObject] = {}
        self.database = Mock(spec=DbReadBase)
        self.database.is_open.return_value = True
        self.database.readonly = False
        self.database.commit_person = Mock()
        self.database.commit_family = Mock()
        self.database.add_child_to_family = Mock()
        for kind in ("Person", "Family"):
            getattr(self.database, "get_%s_from_handle" % kind.lower()).side_effect = (
                partial(self.lookup, kind)
            )
        self.dbstate = SimpleNamespace(db=self.database, is_open=lambda: True)
        self.view = RelationshipView.__new__(RelationshipView)
        self.view.dbstate = self.dbstate
        self.view.uistate = Mock()
        self.active_mock = Mock()
        cast(Any, self.view).get_active = self.active_mock

        self.child = self.person("I003", "Fictional Child")
        self.other_child = self.person("I004", "Other Child")
        self.father = self.person("I001", "Fictional Father", Person.MALE)
        self.mother = self.person("I002", "Fictional Mother", Person.FEMALE)
        self.family = Family()
        self.family.handle = FamilyHandle("F002")
        self.family.gramps_id = "F002"
        self.family.set_father_handle(self.father.handle)
        self.family.set_mother_handle(self.mother.handle)
        self.records["Family", self.family.handle] = self.family

    def lookup(self, kind: str, handle: str) -> BasicPrimaryObject:
        """Return the requested fictional record or the native missing error."""
        try:
            return self.records[kind, handle]
        except KeyError as error:
            raise HandleError(handle) from error

    def person(
        self, gramps_id: str, first_name: str, gender: int = Person.UNKNOWN
    ) -> Person:
        """Create and register one fictional person."""
        person = Person()
        person.handle = PersonHandle(gramps_id)
        person.gramps_id = gramps_id
        person.gender = gender
        person.get_primary_name().set_first_name(first_name)
        self.records["Person", person.handle] = person
        return person

    def family_selector(
        self,
        selected: Family | None,
        on_run: Callable[[], Family | None] | None = None,
    ) -> tuple[Any, Any]:
        """Return a selector factory with an optional modal-time side effect."""
        dialog: Any = Mock()
        dialog.run.side_effect = on_run or Mock(return_value=selected)
        selector: Any = Mock(return_value=dialog)
        return selector, dialog

    def child_selector(
        self,
        selected: Person | None,
        on_run: Callable[[], Person | None] | None = None,
    ) -> tuple[Any, Any]:
        """Return a person selector factory with an optional modal-time side effect."""
        dialog: Any = Mock()
        dialog.run.side_effect = on_run or Mock(return_value=selected)
        selector: Any = Mock(return_value=dialog)
        return selector, dialog


class RelationshipViewStagingTest(RelationshipViewFixture):
    """Verify selectors stage the exact selected records for family review."""

    def test_select_child_stages_in_target_family_without_database_writes(self) -> None:
        before = copy.deepcopy(self.family.serialize())
        selector, dialog = self.child_selector(self.child)
        with (
            patch("gramps.plugins.view.relview.SelectorFactory", return_value=selector),
            patch("gramps.plugins.view.relview.EditFamily") as editor,
            patch("gramps.plugins.view.relview.button_activated", return_value=True),
        ):
            self.view.sel_child_to_fam(None, None, self.family.handle)

        editor.assert_called_once_with(self.dbstate, self.view.uistate, [], self.family)
        editor.return_value.child_list.new_child_added.assert_called_once_with(
            self.child
        )
        self.assertEqual(self.family.serialize(), before)
        self.database.commit_person.assert_not_called()
        self.database.commit_family.assert_not_called()
        self.database.add_child_to_family.assert_not_called()
        dialog.run.assert_called_once()

    def test_select_family_keeps_original_active_child_if_navigation_changes(
        self,
    ) -> None:
        selected = copy.deepcopy(self.family)
        self.active_mock.side_effect = [self.child.handle, self.other_child.handle]
        selector, dialog = self.family_selector(selected, on_run=lambda: selected)
        with (
            patch("gramps.plugins.view.relview.SelectorFactory", return_value=selector),
            patch("gramps.plugins.view.relview.EditFamily") as editor,
            patch("gramps.plugins.view.relview.button_activated", return_value=True),
        ):
            self.view.select_family(None, None, None)

        editor.assert_called_once_with(self.dbstate, self.view.uistate, [], self.family)
        editor.return_value.child_list.new_child_added.assert_called_once_with(
            self.child
        )
        self.active_mock.assert_called_once_with()
        self.database.add_child_to_family.assert_not_called()
        dialog.run.assert_called_once()

    def test_select_parents_stages_same_child_in_reviewed_family(self) -> None:
        selected = copy.deepcopy(self.family)
        self.active_mock.return_value = self.child.handle
        selector, _dialog = self.family_selector(selected)
        with (
            patch("gramps.plugins.view.relview.SelectorFactory", return_value=selector),
            patch("gramps.plugins.view.relview.EditFamily") as editor,
        ):
            self.view.select_parents()

        editor.return_value.child_list.new_child_added.assert_called_once_with(
            self.child
        )
        self.database.add_child_to_family.assert_not_called()

    def test_cancel_readonly_tree_switch_and_stale_family_make_no_editor(self) -> None:
        cases = (
            "cancel",
            "readonly",
            "tree",
            "parent-change",
            "duplicate",
            "child-linked",
            "self-parent",
        )
        for case in cases:
            with self.subTest(case=case):
                self.dbstate.db = self.database
                self.database.readonly = False
                selected = copy.deepcopy(self.family)

                def finish_selection() -> Person | None:
                    if case == "readonly":
                        self.database.readonly = True
                    elif case == "tree":
                        self.dbstate.db = Mock()
                    elif case == "parent-change":
                        self.family.set_father_handle(self.other_child.handle)
                    elif case == "duplicate":
                        ref = ChildRef()
                        ref.ref = self.child.handle
                        self.family.add_child_ref(ref)
                    elif case == "child-linked":
                        self.child.add_parent_family_handle(self.family.handle)
                    return (
                        None
                        if case == "cancel"
                        else self.father if case == "self-parent" else self.child
                    )

                selector, _dialog = self.child_selector(None, on_run=finish_selection)
                self.family.set_father_handle(self.father.handle)
                self.family.set_child_ref_list([])
                with (
                    patch(
                        "gramps.plugins.view.relview.SelectorFactory",
                        return_value=selector,
                    ),
                    patch("gramps.plugins.view.relview.EditFamily") as editor,
                    patch(
                        "gramps.plugins.view.relview.button_activated",
                        return_value=True,
                    ),
                ):
                    self.view.sel_child_to_fam(None, None, self.family.handle)
                editor.assert_not_called()
                self.database.add_child_to_family.assert_not_called()
                self.database.commit_person.assert_not_called()
                self.database.commit_family.assert_not_called()

    def test_relationship_keyboard_activators_remain_supported(self) -> None:
        for key in ("Return", "KP_Enter", "space"):
            event = SimpleNamespace(
                type=Gdk.EventType.KEY_PRESS, keyval=Gdk.keyval_from_name(key)
            )
            self.assertTrue(button_activated(event, 1))

    def test_stale_missing_child_or_family_is_ignored(self) -> None:
        self.records.pop(("Person", self.child.handle))
        self.view._stage_existing_child(
            self.database,
            self.child.handle,
            self.family.handle,
            (self.father.handle, self.mother.handle),
        )
        self.records["Person", self.child.handle] = self.child
        self.records.pop(("Family", self.family.handle))
        with patch("gramps.plugins.view.relview.EditFamily") as editor:
            self.view._stage_existing_child(
                self.database,
                self.child.handle,
                self.family.handle,
                (self.father.handle, self.mother.handle),
            )
        editor.assert_not_called()


class RelationshipFamilySaveTest(unittest.TestCase):
    """Verify staged existing-child links use native family Save and Undo."""

    def test_existing_family_save_and_one_undo_update_both_records(self) -> None:
        database = SQLite()
        database.load(":memory:")
        try:
            father = Person()
            father.set_gramps_id("I001")
            father.get_primary_name().set_first_name("Fictional Father")
            mother = Person()
            mother.set_gramps_id("I002")
            mother.get_primary_name().set_first_name("Fictional Mother")
            child = Person()
            child.set_gramps_id("I003")
            child.get_primary_name().set_first_name("Fictional Child")
            with DbTxn("Create fictional family records", database) as transaction:
                father_handle = database.add_person(father, transaction)
                mother_handle = database.add_person(mother, transaction)
                child_handle = database.add_person(child, transaction)
                family = Family()
                family.set_father_handle(father_handle)
                family.set_mother_handle(mother_handle)
                family_handle = database.add_family(family, transaction)
                for handle in (father_handle, mother_handle):
                    parent = database.get_person_from_handle(handle)
                    parent.add_family_handle(family_handle)
                    database.commit_person(parent, transaction)

            selected = database.get_family_from_handle(family_handle)
            expected_parents = (
                selected.get_father_handle(),
                selected.get_mother_handle(),
            )
            dbstate = SimpleNamespace(db=database, is_open=lambda: True)
            view = RelationshipView.__new__(RelationshipView)
            view.dbstate = dbstate
            view.uistate = Mock()
            editor_state = {}

            def open_editor(_dbstate, _uistate, _track, staged_family):
                editor_state["family"] = staged_family

                def stage_child(person: Person) -> None:
                    reference = ChildRef()
                    reference.ref = person.handle
                    reference.set_father_relation(ChildRefType.ADOPTED)
                    reference.set_mother_relation(ChildRefType.BIRTH)
                    staged_family.add_child_ref(reference)

                editor_state["editor"] = SimpleNamespace(
                    child_list=SimpleNamespace(
                        new_child_added=Mock(side_effect=stage_child)
                    )
                )
                return editor_state["editor"]

            with patch(
                "gramps.plugins.view.relview.EditFamily", side_effect=open_editor
            ) as open_family:
                view._stage_existing_child(
                    database, child_handle, family_handle, expected_parents
                )

            open_family.assert_called_once()
            staged_family = editor_state["family"]
            child_editor = editor_state["editor"].child_list.new_child_added
            child_editor.assert_called_once_with(
                database.get_person_from_handle(child_handle)
            )
            persisted_family = database.get_family_from_handle(family_handle)
            self.assertEqual(persisted_family.get_child_ref_list(), [])
            self.assertNotIn(
                family_handle,
                database.get_person_from_handle(
                    child_handle
                ).get_parent_family_handle_list(),
            )
            reference = staged_family.get_child_ref_list()[0]
            self.assertEqual(reference.get_father_relation(), ChildRefType.ADOPTED)
            self.assertEqual(reference.get_mother_relation(), ChildRefType.BIRTH)

            native_editor: Any = EditFamily.__new__(EditFamily)
            native_editor.db = database
            native_editor.obj = staged_family
            native_editor.added = False
            native_editor.callback = None
            native_editor.ok_button = Mock()
            native_editor.data_has_changed = Mock(return_value=True)
            native_editor._uses_duplicate_id = Mock(return_value=(False, None))
            native_editor._cleanup_callbacks = Mock()
            native_editor._do_close = Mock()
            native_editor.fix_parent_handles = Mock()
            native_editor.save()

            self.assertEqual(
                database.get_family_from_handle(family_handle)
                .get_child_ref_list()[0]
                .ref,
                child_handle,
            )
            self.assertIn(
                family_handle,
                database.get_person_from_handle(
                    child_handle
                ).get_parent_family_handle_list(),
            )

            database.undo()

            self.assertEqual(
                database.get_family_from_handle(family_handle).get_child_ref_list(), []
            )
            self.assertNotIn(
                family_handle,
                database.get_person_from_handle(
                    child_handle
                ).get_parent_family_handle_list(),
            )
        finally:
            database.close()


if __name__ == "__main__":
    unittest.main()
