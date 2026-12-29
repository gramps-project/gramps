from __future__ import annotations

# ------------------------
# Python modules
# ------------------------
from concurrent.futures import (
    FIRST_COMPLETED,
    Future,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
from typing import Any, Callable, Iterable, Iterator, TypeVar

# ------------------------
# Gramps specific
# ------------------------

from .attributes import get_fsftid, get_internet_address
from .dates import fs_date_to_gramps_date, gramps_date_to_formal
from .events import get_event_place_text, get_fs_fact, get_gramps_event
from .index import FS_INDEX_PEOPLE, FS_INDEX_PLACES
from .linking import link_gramps_fs_id, link_gramps_fs_id_by_handle

__all__ = [
    "FS_INDEX_PEOPLE",
    "FS_INDEX_PLACES",
    "fs_date_to_gramps_date",
    "gramps_date_to_formal",
    "get_event_place_text",
    "get_fs_fact",
    "get_fsftid",
    "get_gramps_event",
    "get_internet_address",
    "link_gramps_fs_id",
    "link_gramps_fs_id_by_handle",
    "iter_completed",
    "call_with_events",
]


_Result = TypeVar("_Result")


def iter_completed(
    futures: Iterable[Future[_Result]],
    wait_callback: Callable[[], None] | None = None,
) -> Iterator[Future[_Result]]:
    """
    Yield completed downloads while allowing the caller to handle events.

    :param futures: The submitted download tasks.
    :param wait_callback: Optional callback run on the calling thread while
        waiting, independently of completed-download progress callbacks.
    :returns: Each completed future once, including failed tasks.
    """
    if wait_callback is None:
        yield from as_completed(futures)
        return
    pending = set(futures)
    while pending:
        completed, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
        wait_callback()
        yield from completed


def call_with_events(
    request: Callable[..., _Result],
    wait_callback: Callable[[], None] | None,
    *args: Any,
    **kwargs: Any,
) -> _Result:
    """
    Run a blocking read while the calling thread handles pending events.

    :param request: The read to perform, without database or UI changes.
    :param wait_callback: Optional event callback run on the calling thread.
        Without a callback, the read runs directly as before.
    :param args: Positional arguments passed to the read.
    :param kwargs: Keyword arguments passed to the read.
    :returns: The read result; exceptions propagate to the caller.
    """
    if wait_callback is None:
        return request(*args, **kwargs)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(request, *args, **kwargs)
        return next(iter_completed([future], wait_callback)).result()
