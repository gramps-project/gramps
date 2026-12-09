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

"""User-controlled authorisation for native FamilySearch website mutations."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from urllib.parse import unquote, urlsplit
from typing import Any

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError

_ = glocale.translation.gettext
WEBSITE_WRITES_KEY = "familysearch.website-writes"
ORIGIN_TAG = "FamilySearch · AI restricted"


def mark_transaction_origin(database: Any, transaction: Any) -> None:
    """Carry conservative restricted origin with native objects and their copies."""
    from gramps.gen.db import KEY_TO_CLASS_MAP, TXNDEL
    from gramps.gen.lib import Tag

    changed = {
        (KEY_TO_CLASS_MAP[kind], handle)
        for (kind, operation), values in list(transaction.items())
        if kind in KEY_TO_CLASS_MAP
        and KEY_TO_CLASS_MAP[kind] != "Tag"
        and operation != TXNDEL
        for handle, data in values
        if data is not None
    }
    if not changed:
        return
    tag = database.get_tag_from_name(ORIGIN_TAG)
    if tag is None:
        tag = Tag()
        tag.set_name(ORIGIN_TAG)
        database.add_tag(tag, transaction)
    for kind, handle in sorted(changed):
        record = database.method("get_%s_from_handle", kind)(handle)
        if record is not None and tag.handle not in record.get_tag_list():
            record.add_tag(tag.handle)
            database.method("commit_%s", kind)(record, transaction)


def restricted_origin(database: Any, record: Any) -> bool:
    """Expose a conservative origin signal for integrations before disclosure."""
    for handle in record.get_tag_list():
        tag = database.get_tag_from_handle(handle)
        if tag and tag.get_name() == ORIGIN_TAG:
            return True
    return False


def require_tree_connection(session: Any, database: Any) -> None:
    """Stop native data access for an explicitly disconnected tree/account."""
    from gramps.gen.fs.hints import review_history

    try:
        connected = review_history(database, session).connected()
    except (OSError, ValueError, TypeError) as error:
        raise ValidationError(
            _(
                "The tree's FamilySearch connection policy could not be read. "
                "Reconnect through Connections before requesting provider data."
            )
        ) from error
    if not connected:
        raise ValidationError(
            _(
                "This tree is disconnected from this FamilySearch account. "
                "Reconnect it in Connections to resume native requests."
            )
        )


def website_mutation(method: str, url: str) -> bool:
    """Identify native data requests while leaving authentication POSTs alone."""
    if method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return False
    parsed = urlsplit(url)
    path = unquote(parsed.path)
    return (
        not parsed.netloc
        or path == "/platform"
        or path.startswith("/platform/")
        or "/v1/fs/proxy/" in path
        or path.endswith("/v1/fs/proxy-abs")
    )


def require_website_writes() -> None:
    """Reject a native provider mutation before contacting any transport."""
    if not config.get(WEBSITE_WRITES_KEY):
        raise ValidationError(
            _(
                "FamilySearch website writes are off. Enable them in Connections or Integration settings before using the native push or export tools."
            )
        )
