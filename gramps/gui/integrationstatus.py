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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Non-secret integration status and explicit native workflow dispatch."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any
import os
import logging

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GdkPixbuf, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import IMAGE_DIR, GRAMPS_LOCALE as glocale
from gramps.gen.dbstate import DbState
from gramps.gen.errors import HandleError
from gramps.gen.fs.session import AccountIdentity
from gramps.gen.fs.utils import get_fsftid
from gramps.gen.plug import BasePluginManager
from gramps.gen.types import PersonHandle
from gramps.gui.displaystate import DisplayState
from gramps.gui.fs.session import get_active_session

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def provider_icon(provider: str, size: int = 44) -> Gtk.Widget:
    """Render bundled provider artwork offline, with a safe text fallback."""
    filename = {
        "FamilySearch": "fs_logo.png",
        "Geni": "provider-geni.png",
        "MyHeritage": "provider-myheritage.png",
        "Gramps Web": "gramps-workspace-cloud-symbolic.svg",
    }.get(provider)
    icon: Gtk.Widget | None = None
    if filename:
        try:
            if provider == "FamilySearch":
                artwork = GdkPixbuf.Pixbuf.new_from_file(
                    os.path.join(IMAGE_DIR, filename)
                )
                if (
                    artwork is None
                    or artwork.get_width() < 172
                    or artwork.get_height() < 234
                ):
                    raise ValueError("Invalid provider artwork dimensions")
                emblem = artwork.new_subpixbuf(0, 0, 172, 234)
                artwork = emblem.scale_simple(
                    round(size * 172 / 234), size, GdkPixbuf.InterpType.BILINEAR
                )
            else:
                artwork = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    os.path.join(IMAGE_DIR, filename), size, size, True
                )
            if artwork is not None:
                icon = Gtk.Image.new_from_pixbuf(artwork)
        except (GLib.Error, OSError, ValueError):
            LOG.debug("Bundled provider artwork unavailable: %s", filename)
    if icon is None:
        icon = Gtk.Label(label=provider[:1])
        icon.get_style_context().add_class("gramps-provider-mark")
        icon.get_style_context().add_class(
            "provider-" + provider.lower().replace(" ", "-")
        )
    icon.set_size_request(size, size)
    icon.set_halign(Gtk.Align.CENTER)
    icon.set_valign(Gtk.Align.CENTER)
    icon.get_accessible().set_name(provider)
    icon.set_tooltip_text(provider)
    return icon


def familysearch_status() -> tuple[str, bool]:
    """Read existing state without creating a session or making a network request."""
    session = get_active_session()
    logged = bool(session and session.logged)
    if not config.get("familysearch.enable"):
        return _("Disabled in settings"), logged
    if session is None or not session.logged:
        return _("Sign-in required"), False
    if session.connected:
        return _("Signed in · last connection check succeeded"), True
    return _("Session present · connection not verified"), True


def familysearch_account() -> str:
    """Display verified account metadata without requesting or guessing identity."""
    session = get_active_session()
    if session is None or not session.logged:
        return _("Not signed in")
    identity = getattr(session, "account_identity", None)
    if not isinstance(identity, AccountIdentity):
        return _("Signed in · account identity not verified")
    return (
        _("%(name)s · %(identifier)s")
        % {"name": identity.label, "identifier": identity.identifier}
        if identity.label
        else _("Account %s") % identity.identifier
    )


def desktop_bridge_status() -> str:
    """Describe add-on load state without reading bridge credentials or records."""
    manager = BasePluginManager.get_instance()
    plugin = manager.get_plugin("Desktop MCP Control")
    if plugin is None:
        return _("Gramps AI Desktop add-on is not registered")
    if manager.is_loaded(plugin.id):
        return _("Gramps AI Desktop add-on loaded · client connection not verified")
    return _("Gramps AI Desktop add-on registered but not loaded")


def linked_familysearch_id(dbstate: DbState, handle: PersonHandle | None) -> str:
    """Resolve the current record's provider link without mutating it."""
    if not dbstate.is_open() or not handle:
        return ""
    try:
        person = dbstate.db.get_person_from_handle(handle)
    except HandleError:
        return ""
    return get_fsftid(person) if person else ""


def comparison_status_label() -> Gtk.Label:
    """Create hidden, selectable feedback for a captured comparison action."""
    label = Gtk.Label(label="")
    label.set_halign(Gtk.Align.START)
    label.set_line_wrap(True)
    label.set_selectable(True)
    label.set_no_show_all(True)
    return label


def show_stale_comparison(label: Gtk.Label | None) -> None:
    """Show stale-target guidance only while its owning control is attached."""
    if label is None or label.get_parent() is None:
        return
    label.set_text(
        _("This comparison target changed. Refresh the person's Connections section.")
    )
    label.show()


def _comparison_person(
    dbstate: DbState,
    handle: PersonHandle | None,
    expected_database: Any | None,
    expected_fsid: str | None,
    on_stale: Any = None,
) -> tuple[Any, Any] | None:
    """Resolve a person only while the captured tree and provider link still match."""
    if not dbstate.is_open():
        if expected_database is not None and on_stale is not None:
            on_stale()
        return None
    database = dbstate.db
    if expected_database is not None and database is not expected_database:
        if on_stale is not None:
            on_stale()
        return None
    if database.readonly or not handle:
        return None
    try:
        person = database.get_person_from_handle(handle)
    except HandleError:
        person = None
    if person is None:
        if expected_fsid is not None and on_stale is not None:
            on_stale()
        return None
    if expected_fsid is not None and get_fsftid(person) != expected_fsid:
        if on_stale is not None:
            on_stale()
        return None
    return database, person


def open_familysearch_comparison(
    dbstate: DbState,
    uistate: DisplayState,
    handle: PersonHandle | None,
    expected_database: Any | None = None,
    expected_fsid: str | None = None,
    on_stale: Any = None,
) -> Any:
    """Open native comparison only for a fresh writable record and existing login."""
    if not config.get("familysearch.enable") or not familysearch_status()[1]:
        return None
    target = _comparison_person(
        dbstate, handle, expected_database, expected_fsid, on_stale
    )
    if target is None:
        return None
    database, person = target
    from gramps.gui.fs.actions import compare_person
    from gramps.gui.fs.manager import get_session

    session = get_session(dbstate, uistate)
    if session is None or not session.logged:
        return None
    target = _comparison_person(dbstate, handle, database, expected_fsid, on_stale)
    if target is None:
        return None
    current_database, person = target
    if (
        current_database is not database
        or dbstate.db is not database
        or database.readonly
        or not config.get("familysearch.enable")
        or not session.logged
    ):
        if dbstate.db is not database and on_stale is not None:
            on_stale()
        return None
    compare_person(dbstate, uistate, [], person, session, uistate.window, editor=None)
