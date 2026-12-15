# gramps/gui/fs/manager.py
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2024-2026  Gabriel Rios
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
from __future__ import annotations

import os
import logging
from types import ModuleType
from typing import Any

from gramps.gen.config import config as _config
from gramps.gen.fs.credentials import configuration_identity, resolve_access_code
from gramps.gen.fs.session import Session as CoreSession, release_session

grampsgui: ModuleType | None
try:
    from gramps.gui import grampsgui as _grampsgui
except Exception:
    grampsgui = None
else:
    grampsgui = _grampsgui

from .session import Session, get_active_session

logger = logging.getLogger(__name__)

_SESSION: CoreSession | None = None


def _direct_mode_enabled() -> bool:
    return os.environ.get("GRAMPS_FS_ENABLE_DIRECT", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _discover_from_grampsgui() -> tuple[Any, Any]:
    """Find the optional native context when called by an add-on."""
    try:
        return getattr(grampsgui, "dbstate", None), getattr(grampsgui, "uistate", None)
    except Exception:
        return None, None


def _best_effort_track(uistate: Any) -> Any:
    """Accept either supported spelling of the window track."""
    if not uistate:
        return None
    return getattr(uistate, "track", None) or getattr(uistate, "_track", None)


def _bind_session_context(
    sess: CoreSession, dbstate: Any = None, uistate: Any = None
) -> None:
    """Associate the active session with the current desktop context."""
    if not sess:
        return

    if dbstate is None or uistate is None:
        gd, gu = _discover_from_grampsgui()
        dbstate = dbstate or gd
        uistate = uistate or gu

    fn = getattr(sess, "bind_context", None)
    if not callable(fn):
        return

    try:
        fn(dbstate=dbstate, uistate=uistate, track=_best_effort_track(uistate))
    except Exception:
        pass


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    """Use a fallback when an older configuration lacks a setting."""
    if not config:
        return default
    try:
        return config.get(key)
    except Exception:
        return default


def needs_access_code() -> bool:
    """Return whether foundation middleware is configured but missing its access code."""
    auth_provider = os.environ.get("GRAMPS_FS_AUTH_PROVIDER", "").strip().lower()
    if not auth_provider:
        auth_provider = (
            (
                _cfg_get(_config, "familysearch.auth-provider", "foundation")
                or "foundation"
            )
            .strip()
            .lower()
        )

    if auth_provider == "direct" and not _direct_mode_enabled():
        auth_provider = "foundation"
    if auth_provider != "foundation":
        return False

    return not bool(resolve_access_code(_config).value)


def get_session(dbstate: Any = None, uistate: Any = None) -> CoreSession | None:
    """Return a session for the current configuration without starting sign-in."""
    global _SESSION

    if not bool(_cfg_get(_config, "familysearch.enable", True)):
        _SESSION = None
        return None

    sess = _SESSION or get_active_session()
    identity = configuration_identity(_config)
    if sess is not None:
        previous = getattr(sess, "configuration_identity", None)
        if getattr(sess, "_credentials_invalidated", False) is True or (
            isinstance(previous, tuple) and previous != identity
        ):
            sess.begin_logout()
            release_session(sess)
            _SESSION = None
            sess = None
    if sess is not None:
        _SESSION = sess
        _bind_session_context(sess, dbstate=dbstate, uistate=uistate)
        return sess

    config = _config

    app_key = (_cfg_get(config, "familysearch.app-key", "") or "").strip()
    redirect = (_cfg_get(config, "familysearch.redirect", "") or "").strip()
    auth_provider = (
        (_cfg_get(config, "familysearch.auth-provider", "foundation") or "foundation")
        .strip()
        .lower()
    )
    foundation_base_url = (
        _cfg_get(config, "familysearch.middleware.base-url", "") or ""
    ).strip()
    foundation_access_code = resolve_access_code(config).value
    server_raw = _cfg_get(config, "familysearch.server", 0)

    try:
        server = int(server_raw or 0)
    except Exception:
        server = 0

    # env overrides
    env_app_key = os.environ.get("GRAMPS_FS_APP_KEY", "").strip()
    env_redirect = os.environ.get("GRAMPS_FS_REDIRECT", "").strip()
    env_server = os.environ.get("GRAMPS_FS_SERVER", "").strip()
    env_auth_provider = os.environ.get("GRAMPS_FS_AUTH_PROVIDER", "").strip().lower()
    env_foundation_base_url = os.environ.get(
        "GRAMPS_FS_FOUNDATION_BASE_URL", ""
    ).strip()

    if env_app_key:
        app_key = env_app_key
    if env_redirect:
        redirect = env_redirect
    if env_auth_provider:
        auth_provider = env_auth_provider
    if env_foundation_base_url:
        foundation_base_url = env_foundation_base_url
    if env_server:
        try:
            server = int(env_server)
        except Exception:
            logger.debug(
                "Invalid FamilySearch server override; using configured server"
            )

    if auth_provider == "direct" and not _direct_mode_enabled():
        auth_provider = "foundation"
        try:
            config.set("familysearch.auth-provider", "foundation")
        except Exception:
            pass

    if auth_provider == "foundation":
        if not foundation_base_url or not foundation_access_code:
            return None
    elif not app_key or not redirect:
        return None

    sess = Session(server=server, app_key=app_key, redirect=redirect)
    _SESSION = sess
    _bind_session_context(sess, dbstate=dbstate, uistate=uistate)
    return sess
