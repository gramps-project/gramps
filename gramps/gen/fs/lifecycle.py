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
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Bound volatile provider data to one authorisation and local database context."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any, Callable
from weakref import WeakMethod, WeakSet, WeakValueDictionary

_mappings: list[dict[Any, Any]] = []
_caches: WeakValueDictionary[int, Any] = WeakValueDictionary()
_states: WeakSet[Any] = WeakSet()
_session: Any = None
_epoch: Any = None
_database: Any = None
generation = 0
_observers: dict[int, WeakMethod[Callable[[], None]]] = {}


def observe(callback: Callable[[], None]) -> int:
    """Keep a weak lifetime observer without retaining native windows."""
    reference = WeakMethod(callback)
    token = id(reference)
    _observers[token] = reference
    return token


def unobserve(token: int) -> None:
    """Release a retired native view's lifecycle observer."""
    _observers.pop(token, None)


def register_mapping(mapping: dict[Any, Any]) -> None:
    """Register a static index without replacing aliases held by existing add-ons."""
    if not any(item is mapping for item in _mappings):
        _mappings.append(mapping)


def register_cache(cache: Any) -> None:
    """Track a volatile cache without extending its lifetime."""
    _caches[id(cache)] = cache


def invalidate() -> None:
    """Erase cached data synchronously before an account or tree can be reused."""
    global generation
    generation += 1
    if _database is not None:
        for name in ("_grampsfs_repo_by_name_cache", "_grampsfs_source_by_title_cache"):
            if hasattr(_database, name):
                delattr(_database, name)
    for mapping in _mappings:
        mapping.clear()
    for cache in list(_caches.values()):
        cache.clear_cache()
    for token, reference in list(_observers.items()):
        callback = reference()
        if callback is None:
            _observers.pop(token, None)
        else:
            callback()


def bind_context(session: Any, database: Any = None) -> None:
    """Invalidate shared indexes on session, authorisation or local-tree changes."""
    global _session, _epoch, _database
    epoch = getattr(session, "authorization_epoch", 0)
    if (
        session is not _session
        or epoch != _epoch
        or (database is not None and database is not _database)
    ):
        invalidate()
    _session, _epoch = session, epoch
    if database is not None:
        _database = database
    check_connection(session)


def check_connection(session: Any) -> None:
    """Apply tree-specific request policy without exposing another tree's data."""
    if session is _session and _database is not None and _database.is_open():
        from gramps.gen.fs.policy import require_tree_connection

        require_tree_connection(session, _database)


def cache_summary() -> tuple[int, int]:
    """Count volatile records for a deliberate, non-destructive cache preview."""
    return (
        sum(len(mapping) for mapping in _mappings),
        sum(len(getattr(cache, "mem", {})) for cache in list(_caches.values())),
    )


def cb_database_changed(*args: Any) -> None:
    """Drop all old-tree provider references when the native database changes."""
    global _database
    invalidate()
    _database = args[0] if args else None


def watch_database(dbstate: Any) -> None:
    """Subscribe once to each native database state's close and switch signals."""
    if dbstate not in _states:
        dbstate.connect("no-database", cb_database_changed)
        dbstate.connect("database-changed", cb_database_changed)
        _states.add(dbstate)
