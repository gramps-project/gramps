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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Protect detached add-on drafts and exact native component lifetimes."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import FrozenInstanceError, replace
import gc
from types import SimpleNamespace
from typing import Any, cast
import unittest
from unittest.mock import Mock
import weakref

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gui.taskstate import (
    MAX_BYTES,
    MAX_NODES,
    TaskDraftContext,
    TaskDraftRegistry,
    copy_draft,
)


# -------------------------------------------------------------------------
# DraftObject
# -------------------------------------------------------------------------
class DraftObject(SimpleNamespace):
    """Weak-referenceable fictional view or database."""


# -------------------------------------------------------------------------
# DraftOwner
# -------------------------------------------------------------------------
class DraftOwner:
    """An explicitly participating add-on with no persistence or execution."""

    def __init__(self) -> None:
        """Keep nested draft data and observers independent of the host."""
        self.data: dict[str, Any] = {"fields": ["draft", {"checked": True}]}
        self.alive = True
        self.capture_calls = 0
        self.restore_calls = 0
        self.on_save = Mock()
        self.execute = Mock()

    def task_draft_is_current(
        self, owner: Any, page: Any, context: TaskDraftContext
    ) -> bool:
        """Represent the add-on's explicit current-owner contract."""
        return owner is self and self.alive

    def capture_task_draft(self, context: TaskDraftContext) -> dict[str, Any]:
        """Return borrowed data to verify host detachment."""
        self.capture_calls += 1
        return self.data

    def restore_task_draft(
        self, payload: dict[str, Any], context: TaskDraftContext
    ) -> None:
        """Keep the supplied copy to verify it cannot alias another task."""
        self.restore_calls += 1
        self.data = payload


# -------------------------------------------------------------------------
# TaskDraftTest
# -------------------------------------------------------------------------
class TaskDraftTest(unittest.TestCase):
    """Verify value bounds, lifecycle isolation and failure containment."""

    def setUp(self) -> None:
        """Provide one page, tree lifetime and opt-in live participant."""
        self.page, self.database = DraftObject(), DraftObject()
        self.registry = TaskDraftRegistry(self.page)
        self.context = TaskDraftContext(object(), object(), "view", "Person", 0, "p")
        self.owner = DraftOwner()
        self.token = self.registry.register(self.owner, "example.draft", 1)

    def capture(self) -> list:
        """Capture the current fictional task."""
        return self.registry.capture(self.context, self.database, lambda: True)

    def restore(self, drafts: list) -> None:
        """Restore the current fictional task."""
        self.registry.restore(drafts, self.context, self.database, lambda: True)

    def test_capture_restore_and_pin_detach_nested_values(self) -> None:
        """Borrowed data, pinned copies and restore arguments cannot alias."""
        drafts = self.capture()
        pinned = drafts[0].clone(object())
        self.owner.data["fields"][1]["checked"] = False
        self.assertTrue(drafts[0].payload["fields"][1]["checked"])
        pinned.payload["fields"][0] = "other task"
        self.restore(drafts)
        self.owner.data["fields"][0] = "changed after restore"
        self.assertEqual(drafts[0].payload["fields"][0], "draft")
        self.assertEqual(pinned.payload["fields"][0], "other task")
        self.owner.on_save.assert_not_called()
        self.owner.execute.assert_not_called()

    def test_primitive_types_and_context(self) -> None:
        """All documented primitives survive; context is immutable."""
        payload: dict[str, Any] = {
            "none": None,
            "bool": False,
            "int": -7,
            "float": 1.2,
            "text": "Björk",
            "list": [None, {"nested": []}],
        }
        self.assertEqual(copy_draft(payload), payload)
        with self.assertRaises(FrozenInstanceError):
            setattr(self.context, "handle", "changed")

    def test_invalid_and_oversized_values_are_rejected(self) -> None:
        """Never invoke copying hooks or retain live objects and cyclic values."""
        cycle: list = []
        cycle.append(cycle)
        deep: dict = {}
        for _ in range(20):
            deep = {"nested": deep}
        hook = Mock()
        values = [
            hook,
            (1, 2),
            {1: "key"},
            cycle,
            deep,
            float("nan"),
            float("inf"),
            2**65,
            "x" * (MAX_BYTES + 1),
            [None] * (MAX_NODES + 1),
            {"a": "x" * 40000, "b": "x" * 40000},
        ]
        for value in values:
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    copy_draft({"value": value})
        with self.assertRaises(ValueError):
            copy_draft([])
        self.assertEqual(hook.mock_calls, [])

    def test_same_component_multiple_instances_stay_distinct(self) -> None:
        """A component namespace is not an instance identity."""
        other = DraftOwner()
        other.data = {"fields": ["second"]}
        self.registry.register(other, "example.draft", 1)
        drafts = self.capture()
        self.owner.data, other.data = {}, {}
        self.restore(drafts)
        self.assertEqual(self.owner.data["fields"][0], "draft")
        self.assertEqual(other.data["fields"], ["second"])

    def test_removed_replaced_and_dead_owners_erase_snapshots(self) -> None:
        """Registration replacement and garbage collection cannot revive drafts."""
        draft = self.capture()[0]
        self.registry.unregister(self.token)
        self.assertEqual(draft.payload, {})
        self.registry.register(self.owner, "example.draft", 2)
        self.restore([draft])
        self.assertEqual(self.owner.restore_calls, 0)
        draft = self.capture()[0]
        self.registry.register(self.owner, "example.draft", 3)
        self.assertEqual(draft.payload, {})
        draft = self.capture()[0]
        reference = weakref.ref(self.owner)
        del self.owner
        gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(draft.payload, {})

    def test_tree_page_database_task_target_and_version_must_match(self) -> None:
        """Reopening the same database object requires a new lifetime token."""
        drafts = self.capture()
        for changed in (
            replace(self.context, tree_token=object()),
            replace(self.context, task_token=object()),
            replace(self.context, handle="other"),
            replace(self.context, nav_group=1),
            replace(self.context, view_id="replacement"),
        ):
            self.registry.restore(drafts, changed, self.database, lambda: True)
        self.registry.restore(drafts, self.context, DraftObject(), lambda: True)
        other = TaskDraftRegistry(DraftObject())
        other.restore(drafts, self.context, self.database, lambda: True)
        drafts[0].version = 42
        self.restore(drafts)
        self.assertEqual(self.owner.restore_calls, 0)

    def test_failed_capture_or_restore_leaves_other_participants_usable(self) -> None:
        """Plugin exceptions never disclose payloads or abort native navigation."""
        other = DraftOwner()
        self.registry.register(other, "second.draft", 1)
        cast(Any, self.owner).capture_task_draft = Mock(
            side_effect=RuntimeError("secret")
        )
        with self.assertLogs("gramps.gui.taskstate", level="WARNING") as logs:
            drafts = self.capture()
        self.assertNotIn("secret", str(logs.output))
        self.assertEqual(len(drafts), 1)
        cast(Any, self.owner).capture_task_draft = Mock(return_value={})
        drafts = self.capture()
        cast(Any, self.owner).restore_task_draft = Mock(
            side_effect=RuntimeError("secret")
        )
        with self.assertLogs("gramps.gui.taskstate", level="WARNING"):
            self.restore(drafts)
        self.assertEqual(other.restore_calls, 1)

    def test_callback_invalidating_task_cannot_publish_or_restore_more(self) -> None:
        """Ownership is checked again after every extension callback."""
        valid = [True]

        def capture(context: TaskDraftContext) -> dict:
            """Simulate a callback switching trees."""
            valid[0] = False
            return {"stale": True}

        drafts = self.capture()
        cast(Any, self.owner).capture_task_draft = capture
        self.assertEqual(
            self.registry.capture(self.context, self.database, lambda: valid[0]), []
        )
        valid[0] = True
        other = DraftOwner()
        self.registry.register(other, "second.draft", 1)
        other_drafts = self.registry.capture(self.context, self.database, lambda: True)

        def restore(payload: dict, context: TaskDraftContext) -> None:
            """Simulate closing the current task while restoring."""
            valid[0] = False

        cast(Any, self.owner).restore_task_draft = restore
        valid[0] = True
        self.registry.restore(
            drafts + other_drafts, self.context, self.database, lambda: valid[0]
        )
        self.assertEqual(other.restore_calls, 0)

    def test_invalid_guard_removal_cannot_reappear(self) -> None:
        """Reparenting/removal invalidates the registration permanently."""
        drafts = self.capture()
        self.owner.alive = False
        self.restore(drafts)
        self.owner.alive = True
        self.restore(drafts)
        self.assertEqual(self.owner.restore_calls, 0)
        self.assertEqual(drafts[0].payload, {})

    def test_guard_cannot_unregister_then_allow_a_callback(self) -> None:
        """A guard that changes registration must not permit stale capture."""

        def guard(owner: Any, page: Any, context: TaskDraftContext) -> bool:
            """Model removal during an add-on ownership check."""
            self.registry.unregister(self.token)
            return True

        cast(Any, self.owner).task_draft_is_current = guard
        self.assertEqual(self.capture(), [])
        self.assertEqual(self.owner.capture_calls, 0)

    def test_task_scoped_participant_is_not_captured_by_another_task(self) -> None:
        """Tool drafts stay with their origin without invalidation by other tabs."""
        self.registry.unregister(self.token)
        self.registry.register(
            self.owner, "example.tool", 1, task_token=self.context.task_token
        )
        different = replace(self.context, task_token=object())
        self.assertEqual(
            self.registry.capture(different, self.database, lambda: True), []
        )
        self.assertEqual(len(self.capture()), 1)

    def test_invalid_registration_and_unregistered_objects(self) -> None:
        """Opt-in requires named methods, a namespace and an explicit version."""
        for key, version in (("plain", 1), ("example.key", True), ("example.key", 0)):
            with self.assertRaises(ValueError):
                self.registry.register(self.owner, key, version)
        with self.assertRaises(ValueError):
            self.registry.register(self.owner, "example.bad", 1, capture="absent")
        secret_controls = Mock()
        self.capture()
        secret_controls.assert_not_called()
