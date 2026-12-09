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
"""Explicit, memory-only draft state for trusted native add-on instances."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from dataclasses import dataclass, field, replace
import logging
import math
from typing import Any
import weakref

LOG = logging.getLogger(__name__)
MAX_NODES = 4096
MAX_BYTES = 65536
MAX_DEPTH = 16


def copy_draft(payload: object) -> dict[str, Any]:
    """Detach bounded exact primitives without invoking object copying hooks."""
    remaining = [MAX_NODES, MAX_BYTES]
    ancestors: set[int] = set()

    def visit(value: Any, depth: int) -> Any:
        """Reject live objects, cycles and oversized values before copying."""
        remaining[0] -= 1
        if remaining[0] < 0 or depth > MAX_DEPTH:
            raise ValueError("Draft exceeds structural limits")
        kind = type(value)
        if kind is str:
            if len(value) > MAX_BYTES:
                raise ValueError("Draft string exceeds size limit")
            remaining[1] -= len(value.encode("utf-8"))
        elif kind is int:
            if value.bit_length() > 64:
                raise ValueError("Draft integer exceeds size limit")
            remaining[1] -= 8
        elif kind is float:
            if not math.isfinite(value):
                raise ValueError("Draft number must be finite")
            remaining[1] -= 8
        elif kind not in (type(None), bool, list, dict):
            raise ValueError("Draft contains a non-primitive value")
        if remaining[1] < 0:
            raise ValueError("Draft exceeds size limit")
        if kind not in (list, dict):
            return value
        if id(value) in ancestors or len(value) > MAX_NODES:
            raise ValueError("Draft is cyclic or exceeds size limit")
        ancestors.add(id(value))
        try:
            if kind is list:
                return [visit(item, depth + 1) for item in value]
            result = {}
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError("Draft keys must be strings")
                result[visit(key, depth + 1)] = visit(item, depth + 1)
            return result
        finally:
            ancestors.remove(id(value))

    if type(payload) is not dict:
        raise ValueError("Draft must be a dictionary")
    return visit(payload, 0)


# -------------------------------------------------------------------------
# TaskDraftContext
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class TaskDraftContext:
    """Immutable identity of one task and one open-tree lifetime."""

    task_token: object
    tree_token: object
    view_id: str
    nav_type: str | None
    nav_group: int
    handle: str | None


# -------------------------------------------------------------------------
# DraftRegistration
# -------------------------------------------------------------------------
@dataclass(eq=False)
class DraftRegistration:
    """Weak live participant references; never retain bound add-on callbacks."""

    owner: weakref.ReferenceType[Any]
    host: weakref.ReferenceType[Any]
    component: str
    version: int
    capture: str
    restore: str
    guard: str
    task_token: object | None = None
    active: bool = True
    snapshots: weakref.WeakSet = field(default_factory=weakref.WeakSet)

    def discard(self) -> None:
        """Invalidate and erase all snapshots for this registration."""
        self.active = False
        for snapshot in list(self.snapshots):
            snapshot.payload.clear()
        self.snapshots.clear()


# -------------------------------------------------------------------------
# TaskDraft
# -------------------------------------------------------------------------
@dataclass(eq=False)
class TaskDraft:
    """Detached values bound to exact page, database and registration objects."""

    registration: DraftRegistration
    context: TaskDraftContext
    page: weakref.ReferenceType[Any]
    database: weakref.ReferenceType[Any]
    version: int
    payload: dict[str, Any]

    def clone(self, task_token: object) -> "TaskDraft":
        """Fork a pinned task without aliasing any participant values."""
        draft = replace(
            self,
            context=replace(self.context, task_token=task_token),
            payload=copy_draft(self.payload),
        )
        self.registration.snapshots.add(draft)
        return draft


# -------------------------------------------------------------------------
# TaskDraftRegistry
# -------------------------------------------------------------------------
class TaskDraftRegistry:
    """Opt-in draft exchange; callbacks must restore controls without side effects."""

    def __init__(self, page: Any) -> None:
        """Keep the host weak so registrations cannot prolong a closed view."""
        self.page = weakref.ref(page)
        self.registrations: dict[object, DraftRegistration] = {}

    def register(
        self,
        owner: Any,
        component: str,
        version: int,
        *,
        capture: str = "capture_task_draft",
        restore: str = "restore_task_draft",
        guard: str = "task_draft_is_current",
        host: Any = None,
        task_token: object | None = None,
    ) -> object:
        """Register named methods and a mandatory live-owner guard; return a token."""
        if (
            type(component) is not str
            or not 3 <= len(component) <= 200
            or "." not in component
            or type(version) is not int
            or version < 1
        ):
            raise ValueError("Draft registration requires a namespace and version")
        host = owner if host is None else host
        for target, name in ((owner, capture), (owner, restore), (host, guard)):
            if type(name) is not str or not callable(getattr(target, name, None)):
                raise ValueError("Draft registration requires named methods")
        for token, existing in list(self.registrations.items()):
            if existing.owner() is owner and existing.component == component:
                self.unregister(token)
        token = object()
        registration = DraftRegistration(
            weakref.ref(owner),
            weakref.ref(host),
            component,
            version,
            capture,
            restore,
            guard,
            task_token,
        )
        reference = weakref.ref(registration)

        def cb_owner_gone(unused: Any) -> None:
            """Erase private drafts as soon as either live owner disappears."""
            current = reference()
            if current is not None:
                current.discard()

        registration.owner = weakref.ref(owner, cb_owner_gone)
        registration.host = weakref.ref(host, cb_owner_gone)
        self.registrations[token] = registration
        return token

    def unregister(self, token: object) -> None:
        """Remove a participant and erase its captured drafts immediately."""
        registration = self.registrations.pop(token, None)
        if registration is not None:
            registration.discard()

    def _live(self, registration: DraftRegistration, context: TaskDraftContext) -> bool:
        """Require exact current ownership before and after any add-on callback."""
        owner, host, page = registration.owner(), registration.host(), self.page()
        if not registration.active or owner is None or host is None or page is None:
            registration.discard()
            return False
        if getattr(host, registration.guard)(owner, page, context) is not True:
            registration.discard()
            return False
        return (
            registration.active
            and registration.owner() is owner
            and registration.host() is host
            and self.page() is page
        )

    def capture(
        self, context: TaskDraftContext, database: Any, valid: Callable[[], bool]
    ) -> list[TaskDraft]:
        """Collect isolated drafts only while the outgoing task still owns the view."""
        result = []
        for registration in list(self.registrations.values()):
            if not valid():
                return []
            if registration.task_token not in (None, context.task_token):
                continue
            try:
                if not self._live(registration, context) or not valid():
                    continue
                owner = registration.owner()
                payload = copy_draft(getattr(owner, registration.capture)(context))
                if not valid():
                    return []
                if self._live(registration, context) and valid():
                    draft = TaskDraft(
                        registration,
                        context,
                        self.page,
                        weakref.ref(database),
                        registration.version,
                        payload,
                    )
                    registration.snapshots.add(draft)
                    result.append(draft)
            except Exception:
                # Trusted add-on failures must not break native navigation.
                LOG.warning("Could not capture an add-on task draft")
        return result if valid() else []

    def restore(
        self,
        drafts: list[TaskDraft],
        context: TaskDraftContext,
        database: Any,
        valid: Callable[[], bool],
    ) -> None:
        """Restore matching live instances with fresh copies, isolating failures."""
        for draft in drafts:
            if not valid():
                return
            registration = draft.registration
            if (
                draft.context != context
                or draft.page() is not self.page()
                or draft.database() is not database
                or draft.version != registration.version
                or not registration.active
                or registration.task_token not in (None, context.task_token)
                or not any(item is registration for item in self.registrations.values())
            ):
                continue
            try:
                if not self._live(registration, context) or not valid():
                    continue
                getattr(registration.owner(), registration.restore)(
                    copy_draft(draft.payload), context
                )
                if not valid():
                    return
                self._live(registration, context)
            except Exception:
                LOG.warning("Could not restore an add-on task draft")
